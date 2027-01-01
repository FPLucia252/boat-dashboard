"""Aqua Map screenshot -> georeferenced depth contour + soundings (generalized from the Example anchorage B tools).

Each screenshot needs a small sidecar JSON next to it (<png>.json), written by whoever looks at the image:
  {"time_et": "2026-11-22 20:02",            # when it was taken (status-bar clock)
   "px": "display",                           # "display" = coords in a 1024-px-wide view, or "full"
   "points": {"BOAT DASHBOARD": [478, 382], "NEIGHBOR 16": [379, 344]},   # icon centres (Boat dashboard = GPS point of the arrow)
   "contour_ft": 4.9,                         # value of the gray contour line(s) on this chart
   "soundings": {"2.9": [497, 315.5]},        # optional spot soundings to carry over
   "north_up": true}
Georeference: similarity fit (scale, rotation, shift) to Boat dashboard's GPS fix and the AIS fixes of the named boats at
that time; with a single point, north-up + scale come from overlap with an earlier screenshot's trace (fit of the
gray line where they overlap). Trace: gray (R~G~B, 85-150) pixels outside UI panels -> skeleton -> ordered
polylines; pieces less than 40 display px apart are joined (labels / icons on the line). Bridging: a remaining
break between two pieces is filled along the shading edge the line follows on both sides (the edge whose offset to
the line is most constant), offset interpolated end to end; the bridge is stored separately and noted."""
import json, math
from pathlib import Path
import numpy as np, pandas as pd
from PIL import Image
from scipy.spatial import cKDTree
from scipy.optimize import least_squares
from skimage.morphology import skeletonize, disk
from skimage.measure import label as cc_label
from shapely.geometry import LineString, Point

FT = 3.280839895; R_E = 6371008.8; ET = "America/Nassau"


class Grid:
    def __init__(self, lat0, lon0): self.lat0, self.lon0 = lat0, lon0
    def xy(self, lat, lon):
        return (np.radians(np.asarray(lon, float) - self.lon0) * R_E * math.cos(math.radians(self.lat0)) * FT,
                np.radians(np.asarray(lat, float) - self.lat0) * R_E * FT)
    def ll(self, x, y):
        return (self.lat0 + np.degrees(np.asarray(y) / FT / R_E), self.lon0 + np.degrees(np.asarray(x) / FT / R_E / math.cos(math.radians(self.lat0))))


def load_shot(png):
    side = json.loads(Path(str(png) + ".json").read_text())
    im = np.array(Image.open(png).convert("RGB")).astype(int)
    k = im.shape[1] / 1024.0 if side.get("px", "display") == "display" else 1.0
    return im, side, k


# ------------------------------------------------------------------ georeference
def positions_at(t, H, A):
    """Boat dashboard GPS (antenna) from the helm cache and each AIS boat's fix nearest t (within 6 min)."""
    out = {}
    h = H.dropna(subset=["lat", "lon"]); i = (h.t - t).abs().idxmin()
    if abs((h.t[i] - t).total_seconds()) < 120: out["BOAT DASHBOARD"] = (float(h.lat[i]), float(h.lon[i]))
    for nm, g in A.dropna(subset=["name"]).groupby("name"):
        j = (g.t - t).abs().idxmin()
        if abs((g.t[j] - t).total_seconds()) < 360: out[nm] = (float(g.lat[j]), float(g.lon[j]))
    return out


def fit_similarity(P, Wxy, north_up=False):
    """P full-res px (N,2), W local ft (N,2) -> complex a, b with w = a*conj-y(p) + b; residuals ft."""
    p = P[:, 0] - 1j * P[:, 1]; w = Wxy[:, 0] + 1j * Wxy[:, 1]
    if len(P) >= 2 and not north_up:
        A_ = np.c_[p, np.ones_like(p)]; (a, b), *_ = np.linalg.lstsq(A_, w, rcond=None)
    elif len(P) >= 2:
        def f(q): return np.r_[(q[0] * p + q[1] + 1j * q[2] - w).real, (q[0] * p + q[1] + 1j * q[2] - w).imag]
        q = least_squares(f, [1.0, 0, 0]).x; a, b = q[0] + 0j, q[1] + 1j * q[2]
    else:
        return None, None, None
    return a, b, np.abs(a * p + b - w)


def refine_by_overlap(a, b, segs_px, ref_lines, north_up=True, anchor_px=None, anchor_w=None):
    """Fit scale (and keep the anchor point fixed if given) so this shot's traced line sits on an earlier trace."""
    P = np.vstack(segs_px)
    def tf(q):
        s = q[0]
        if anchor_px is not None:
            d = (P[:, 0] - anchor_px[0]) - 1j * (P[:, 1] - anchor_px[1]); return s * d + anchor_w + q[1] + 1j * q[2]
        return s * (P[:, 0] - 1j * P[:, 1]) + b + q[1] + 1j * q[2]
    def res(q):
        W = tf(q); r = []
        for w in W:
            pt = Point(w.real, w.imag); d, L = min(((L.distance(pt), L) for L in ref_lines), key=lambda z: z[0])
            pr = L.project(pt); r.append(d if (1 < pr < L.length - 1 and d < 40) else 0.0)
        return np.array(r)
    q0 = [abs(a), 0.0, 0.0]
    q = least_squares(res, q0, loss="soft_l1", f_scale=3, diff_step=[1e-3, 1e-2, 1e-2]).x
    r = res(q); used = r > 0
    s = q[0]
    if anchor_px is not None:
        a2 = s + 0j; b2 = anchor_w - s * (anchor_px[0] - 1j * anchor_px[1]) + q[1] + 1j * q[2]
    else:
        a2 = s + 0j; b2 = b + q[1] + 1j * q[2]
    return a2, b2, dict(overlap_pts=int(used.sum()), rms_ft=float(np.sqrt(np.mean(r[used] ** 2))) if used.any() else None,
                        max_ft=float(r[used].max()) if used.any() else None)


# ------------------------------------------------------------------ trace
def ui_mask(im):
    """Aqua Map UI panels (navy boxes, popups, buttons) dilated; status bar strip."""
    R, G, B = im[..., 0], im[..., 1], im[..., 2]
    navy = (B - R > 35) & (R < 75) & (G < 110)
    from scipy.ndimage import binary_fill_holes, binary_dilation as bd
    m = bd(navy, structure=disk(9))
    lab = cc_label(m); keep = np.zeros_like(m)
    for i in range(1, lab.max() + 1):
        z = lab == i
        if z.sum() > 3000: keep |= bd(binary_fill_holes(z), structure=disk(4))
    keep[: int(im.shape[0] * 0.035)] = True
    return keep


def gray_mask(im):
    R, G, B = im[..., 0], im[..., 1], im[..., 2]
    return (abs(R - G) < 14) & (abs(G - B) < 16) & (R > 85) & (R < 150)


def _order_path(pix):
    """Longest path through a skeleton component (pixel coords set) -> ordered array."""
    S = {tuple(p) for p in pix}
    nb = lambda p: [(p[0] + dy, p[1] + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy or dx) and (p[0] + dy, p[1] + dx) in S]
    def bfs(src):
        prev = {src: None}; q = [src]; last = src
        while q:
            nq = []
            for p in q:
                for n in nb(p):
                    if n not in prev: prev[n] = p; nq.append(n); last = n
            q = nq
        return last, prev
    a, _ = bfs(next(iter(S))); b, prev = bfs(a)
    path = []; p = b
    while p is not None: path.append(p); p = prev[p]
    return np.array(path)[:, ::-1].astype(float)   # (x, y)


def trace(im, k, icons=(), min_len_disp=10, join_disp=60, keep_disp=40):
    m = gray_mask(im) & ~ui_mask(im)
    yy, xx = np.ogrid[:im.shape[0], :im.shape[1]]
    for cx, cy in icons:   # boat icons sit on the line: their glyphs are not contour
        m &= (xx - cx) ** 2 + (yy - cy) ** 2 > (20 * k) ** 2
    sk = skeletonize(m); lab = cc_label(sk, connectivity=2)
    paths = []
    for i in range(1, lab.max() + 1):
        ys, xs = np.nonzero(lab == i)
        if len(ys) < min_len_disp * k: continue
        P = _order_path(np.c_[ys, xs])
        if len(P) < min_len_disp * k: continue
        # smooth + thin to every ~4 display px
        step = max(1, int(4 * k)); P = np.array([P[j:j + step].mean(0) for j in range(0, len(P), step)])
        paths.append(P)
    out = chain(paths, join_disp * k)
    return [P for P in out if len(P) > 1 and LineString(P).length >= keep_disp * k]   # drops stray letters


def _dir(P, end):
    q = P[-1] - P[max(0, len(P) - 6)] if end else P[0] - P[min(len(P) - 1, 5)]
    n = np.hypot(*q); return q / n if n else q


def chain(paths, gap, min_cos=0.5):
    paths = [p for p in paths if len(p) >= 2]
    changed = True
    while changed:
        changed = False; best = None
        for i, A in enumerate(paths):
            for j, B in enumerate(paths):
                if i >= j: continue
                for ea in (0, 1):
                    for eb in (0, 1):
                        pa = A[-1] if ea else A[0]; pb = B[-1] if eb else B[0]
                        d = np.hypot(*(pb - pa))
                        if d > gap: continue
                        da = _dir(A, ea); db = _dir(B, eb); v = (pb - pa) / (d or 1)
                        if d > 3 and (np.dot(da, v) < min_cos or np.dot(db, -v) < min_cos): continue
                        if best is None or d < best[0]: best = (d, i, j, ea, eb)
        if best:
            _, i, j, ea, eb = best; A, B = paths[i], paths[j]
            A = A if ea else A[::-1]; B = B if not eb else B[::-1]
            paths = [p for t, p in enumerate(paths) if t not in (i, j)] + [np.vstack([A, B])]; changed = True
    return paths


# ------------------------------------------------------------------ bridge along shading
def _dominant_colors(im, frac=0.02):
    q = (im // 4 * 4).reshape(-1, 3); u, c = np.unique(q, axis=0, return_counts=True)
    keep = u[c > frac * len(q)]
    return [tuple(x) for x in keep if not (x.min() > 245)] + [(252, 252, 252)]


def _edge_points(im, c1, c2, tol=6, nb=3):
    a = np.abs(im - np.array(c1)).max(axis=2) <= tol if c1 != (252, 252, 252) else (im.min(axis=2) >= 248)
    b = np.abs(im - np.array(c2)).max(axis=2) <= tol if c2 != (252, 252, 252) else (im.min(axis=2) >= 248)
    from scipy.ndimage import binary_dilation as bd
    e = a & bd(b, structure=disk(nb))
    ys, xs = np.nonzero(e); return np.c_[xs, ys].astype(float)


def bridge(im, k, P1, P2, ui):
    """Fill the break from the end of P1 to the start of P2 (full-res px) along the best-following shading edge."""
    cols = _dominant_colors(im); best = None
    n_end = int(60 * k / max(1, 4 * k))   # last ~60 display px of each piece
    end1, start2 = P1[-max(3, n_end):], P2[:max(3, n_end)]
    for i in range(len(cols)):
        for j in range(len(cols)):
            if i == j: continue
            E = _edge_points(im, cols[i], cols[j])
            E = E[~ui[E[:, 1].astype(int), E[:, 0].astype(int)]] if len(E) else E
            if len(E) < 200: continue
            T = cKDTree(E)
            d1, _ = T.query(end1); d2, _ = T.query(start2)
            score = (np.std(d1) + np.std(d2) + 0.03 * np.mean(np.r_[d1, d2])) / k   # parallel to the line on both sides, nearer preferred
            if best is None or score < best[0]: best = (score, T, E, float(np.mean(d1[-3:])), float(np.mean(d2[:3])), (cols[i], cols[j]))
    if best is None:
        return None, "no shading edge found"
    _, T, E, oa, ob, pair = best
    a, b = P1[-1], P2[0]; L = np.hypot(*(b - a)); n = max(2, int(L / (4 * k)))
    out = []
    for t in np.linspace(0, 1, n + 2)[1:-1]:
        p = a + t * (b - a); off = oa + t * (ob - oa)
        for _ in range(3):
            _, ix = T.query(p); e = E[ix]; u = p - e; nu = np.hypot(*u)
            if nu < 1e-6: break
            p = e + off * u / nu
        out.append(p)
    return np.array(out), f"bridged along shading edge {pair[0]}/{pair[1]}, offset {oa / k:.0f}->{ob / k:.0f} display px"


# ------------------------------------------------------------------ whole pipeline
def build(pngs, grid, H, A, out_json, note_extra=""):
    """Georeference + trace every screenshot, merge in lat/lon, bridge remaining breaks; write depth_chart.json."""
    lines_w = []; report = []; snd = {}; shots = []; contour_ft = None; bridges = []
    for png in pngs:
        im, side, k = load_shot(png)
        t = pd.Timestamp(side["time_et"], tz=ET)
        pos = positions_at(t, H, A)
        names = [n for n in side["points"] if n in pos]
        P = np.array([[side["points"][n][0] * k, side["points"][n][1] * k] for n in names])
        Wxy = np.array([grid.xy(*pos[n]) for n in names])
        segs = trace(im, k, icons=[(side['points'][n][0] * k, side['points'][n][1] * k) for n in side['points']])
        rep = dict(png=Path(png).name, time_et=side["time_et"], control=names)
        if len(names) >= 2:
            a, b, res = fit_similarity(P, Wxy, north_up=bool(side.get("north_up")) and len(names) < 3)
            rep.update(scale_ft_per_px=round(abs(a), 4), rot_deg=round(math.degrees(np.angle(a)), 2),
                       residuals_ft={n: round(float(r), 1) for n, r in zip(names, res)}, rms_ft=round(float(np.sqrt(np.mean(res ** 2))), 1))
        elif len(names) == 1 and lines_w:
            aw = Wxy[0, 0] + 1j * Wxy[0, 1]
            s0 = side.get("scale_hint_ft_per_px") or 0.25
            a, b, ov = refine_by_overlap(s0 + 0j, 0j, segs, [LineString(l) for l in lines_w], anchor_px=P[0], anchor_w=aw)
            rep.update(scale_ft_per_px=round(abs(a), 4), rot_deg=0.0, control_note=f"{names[0]} + north up + overlap with earlier trace", overlap=ov)
        else:
            rep["error"] = "needs 2+ visible boats, or 1 boat plus an earlier screenshot that overlaps"; report.append(rep); continue
        conv = lambda Q: np.c_[(a * (Q[:, 0] - 1j * Q[:, 1]) + b).real, (a * (Q[:, 0] - 1j * Q[:, 1]) + b).imag]
        for Sg in segs: lines_w.append(conv(Sg))
        for lab, (sx, sy) in (side.get("soundings") or {}).items():
            w = conv(np.array([[sx * k, sy * k]]))[0]; snd[lab] = [float(v) for v in grid.ll(*w)]
        contour_ft = side.get("contour_ft", contour_ft)
        shots.append(dict(im=im, k=k, a=a, b=b, ui=ui_mask(im), t=side["time_et"]))
        report.append(rep)
    merged = merge_lines(lines_w)
    # bridge remaining breaks if one screenshot shows both ends
    final = []; merged = sorted(merged, key=len, reverse=True)
    changed = True
    while changed and len(merged) > 1:
        changed = False
        for i in range(len(merged)):
            for j in range(len(merged)):
                if i == j: continue
                cand = [(merged[i] if ea else merged[i][::-1], merged[j] if eb else merged[j][::-1]) for ea in (1, 0) for eb in (1, 0)]
                cand = [(A_, B_) for A_, B_ in cand if 1 < np.hypot(*(B_[0] - A_[-1])) <= 600
                        and np.dot(_dir(A_, 1), (B_[0] - A_[-1]) / np.hypot(*(B_[0] - A_[-1]))) > 0.3
                        and np.dot(_dir(B_, 0), (A_[-1] - B_[0]) / np.hypot(*(B_[0] - A_[-1]))) > 0.3]
                if not cand: continue
                A_, B_ = min(cand, key=lambda ab: np.hypot(*(ab[1][0] - ab[0][-1])))
                for sh in sorted(shots, key=lambda z: abs(z["a"])):   # highest resolution first
                    inv = lambda W: np.c_[((W[:, 0] + 1j * W[:, 1] - sh["b"]) / sh["a"]).real, -((W[:, 0] + 1j * W[:, 1] - sh["b"]) / sh["a"]).imag]
                    p1, p2 = inv(A_), inv(B_); hgt, wid = sh["im"].shape[:2]
                    inside = lambda q: 0 <= q[0] < wid and 0 <= q[1] < hgt
                    if not (inside(p1[-1]) and inside(p2[0])): continue
                    br, why = bridge(sh["im"], sh["k"], p1[np.array([inside(q) for q in p1])], p2[np.array([inside(q) for q in p2])], sh["ui"])
                    if br is None: continue
                    bw = np.c_[(sh["a"] * (br[:, 0] - 1j * br[:, 1]) + sh["b"]).real, (sh["a"] * (br[:, 0] - 1j * br[:, 1]) + sh["b"]).imag]
                    bridges.append(dict(ft=round(float(LineString(np.vstack([A_[-1:], bw, B_[:1]])).length)), how=why, shot=sh["t"],
                                        pts=[[round(float(u), 7), round(float(v), 7)] for u, v in zip(*grid.ll(bw[:, 0], bw[:, 1]))]))
                    merged = [m for t_, m in enumerate(merged) if t_ not in (i, j)] + [np.vstack([A_, bw, B_])]
                    changed = True; break
                if changed: break
            if changed: break
    tol = lambda Wl: [[round(float(u), 7), round(float(v), 7)] for u, v in zip(*grid.ll(Wl[:, 0], Wl[:, 1]))]
    br_ft = sum(b_["ft"] for b_ in bridges)
    times = " and ".join(pd.Timestamp(s["t"]).strftime("%-I:%M %p") for s in shots)
    note = (f"Depth contour traced from Aqua Map chart screenshot{'s' if len(shots) > 1 else ''} {times}"
            + (f" ({br_ft} ft chart break bridged along the shading)" if br_ft else "") + (f"; {note_extra}" if note_extra else ""))
    D = dict(source="anchormap.chartshot", contour_value_ft=contour_ft, contour_4p9ft=[tol(m) for m in merged if len(m) > 2],
             soundings_ft=snd, bridges=bridges, note=note, shots=report)
    Path(out_json).parent.mkdir(parents=True, exist_ok=True); Path(out_json).write_text(json.dumps(D, indent=0))
    return D


def merge_lines(lines, same_ft=8.0, join_ft=40.0):
    """Union of traced polylines from several screenshots: drop points already covered by a longer line, then chain."""
    lines = sorted([np.asarray(l) for l in lines if len(l) > 1], key=lambda l: -LineString(l).length)
    kept = []
    for l in lines:
        if kept:
            T = [LineString(k_) for k_ in kept]
            cov = np.array([min(t.distance(Point(p)) for t in T) < same_ft for p in l])
            runs = []; cur = []
            for p, c in zip(l, cov):
                if not c: cur.append(p)
                elif cur: runs.append(np.array(cur)); cur = []
            if cur: runs.append(np.array(cur))
            kept += [r for r in runs if len(r) >= 2]
        else:
            kept.append(l)
    return chain(kept, join_ft, min_cos=-0.2)
