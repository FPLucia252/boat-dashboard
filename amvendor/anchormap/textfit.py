"""text must NEVER be cut off by, or run past, a box edge.
status_panel(): measured word-wrap of notes and footnotes, panel grows to fit (font shrinks one step only as a last resort).
check_and_fix(fig): after layout, every text is measured against its box (panel / badge / callout bbox / chart axes);
overflowing chart labels are nudged inside, boxed text shrinks; assert_fit() raises if anything still overflows."""
import math, textwrap
import numpy as np
from matplotlib.transforms import Bbox
import matplotlib.pyplot as plt
from matplotlib.text import Text, Annotation

W = 22.0
ROW_H, HEAD_H, TH_H = 0.95, 0.72, 0.85
TOP_PAD, MID_GAP, BOT_PAD = 0.22, 0.14, 0.18
FS_HEAD, FS_TH, FS_ROW, FS_NOTE, FS_FOOT = 6.3, 5.8, 6.3, 4.85, 4.6
X_TRI, X_BOAT, X_RANGE, X_BRG, X_NOTE = 0.85, 1.70, 7.4, 7.9, 12.5
X_RODE, X_NOTE_R = 10.7, 13.6
RIGHT_PAD = 0.35

_meas_fig = None
def text_w_in(s, fs, weight="normal"):
    """Rendered width of s in inches at font size fs (Agg renderer, same fonts as the charts)."""
    global _meas_fig
    if _meas_fig is None:
        _meas_fig = plt.figure(figsize=(4, 1), dpi=150)
    t = _meas_fig.text(0, 0, s, fontsize=fs, fontweight=weight)
    r = _meas_fig.canvas.get_renderer(); w = t.get_window_extent(r).width / 150.0
    t.remove(); return w


def wrap_to(s, fs, avail_in, weight="normal"):
    """Greedy word wrap so every line measures <= avail_in inches."""
    if not s: return [""]
    lines, cur = [], ""
    for w in s.split(" "):
        cand = (cur + " " + w).strip()
        if cur and text_w_in(cand, fs, weight) > avail_in:
            lines.append(cur); cur = w
        else:
            cur = cand
    if cur: lines.append(cur)
    return lines


def layout(header, rows, foot, width_in, fs_scale=1.0):
    """Wrap everything for a panel width_in inches wide; returns (H data units, wrapped dict)."""
    du = W / width_in                       # data units per inch (equal aspect)
    has_rode = any(r.get("rode_txt") for r in rows)
    xn = X_NOTE_R if has_rode else X_NOTE
    note_in = (W - RIGHT_PAD - xn) / du
    foot_in = (W - 0.40 - RIGHT_PAD) / du
    head_in = (W - 0.40 - RIGHT_PAD) / du
    fsn, fsf, fsh = FS_NOTE * fs_scale, FS_FOOT * fs_scale, FS_HEAD * fs_scale
    lh = lambda fs: 1.22 * fs / 72.0 * du   # line height in data units
    # title line one size bigger and bold
    fst = fsh + 1.0
    h0 = wrap_to(header[0], fst, head_in, "bold") if header and header[0] else []
    heads = h0 + [ln for h in header[1:] if h for ln in wrap_to(h, fsh, head_in)]
    notes = [wrap_to(r.get("note") or "", fsn, note_in) for r in rows]
    feet = [ln for f in (foot or []) for ln in wrap_to(f, fsf, foot_in)]
    head_h = max(HEAD_H, lh(fst) * 1.15)
    row_hs = [max(ROW_H, len(nl) * lh(fsn) + 0.30) for nl in notes]
    foot_h = max(0.62, lh(fsf) * 1.05)
    H = TOP_PAD + len(heads) * head_h + MID_GAP + TH_H + (sum(row_hs) if rows else ROW_H) + MID_GAP + 0.55 + foot_h * len(feet) + BOT_PAD
    return H, dict(heads=heads, notes=notes, feet=feet, head_h=head_h, row_hs=row_hs, foot_h=foot_h, xn=xn, has_rode=has_rode,
                   n_title=len(h0), fs=dict(title=fst, head=fsh, note=fsn, foot=fsf, row=FS_ROW * fs_scale, th=FS_TH * fs_scale), lh_note=lh(fsn))


def draw_panel(ins, H, L, rows, draw_triangle):
    ins.set_xlim(0, W); ins.set_ylim(0, H); ins.set_xticks([]); ins.set_yticks([])
    for sp in ins.spines.values(): sp.set_color("#3a3224"); sp.set_linewidth(0.6)
    ins.set_facecolor("#f7f1e4"); ins._am_box = "panel"
    fs = L["fs"]; y = H - TOP_PAD
    for i, ln in enumerate(L["heads"]):
        title = i < L.get("n_title", 0)
        ins.text(0.40, y - 0.5 * L["head_h"], ln, fontsize=fs["title"] if title else fs["head"], fontweight="bold" if title else "normal",
                 color="#1a1408" if title else "#2a2418", ha="left", va="center"); y -= L["head_h"]
    y -= MID_GAP
    hy = y - 0.45 * TH_H; xn = L["xn"]
    ins.text(X_BOAT, hy, "Boat", fontsize=fs["th"], fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.text(X_RANGE, hy, "Range (ft)", fontsize=fs["th"], fontweight="bold", color="#3a3224", ha="right", va="center")
    ins.text(X_BRG, hy, "Bearing (°)", fontsize=fs["th"], fontweight="bold", color="#3a3224", ha="left", va="center")
    if L["has_rode"]: ins.text(X_RODE, hy, "Est. rode (ft)", fontsize=fs["th"], fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.text(xn, hy, "Note", fontsize=fs["th"], fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.plot([0.35, W - 0.35], [y - TH_H + 0.08, y - TH_H + 0.08], color="#3a3224", lw=0.5, solid_capstyle="butt")
    y -= TH_H
    if not rows:
        ins.text(X_BOAT, y - 0.5 * ROW_H, "No nearby boats", fontsize=fs["row"], color="#4a4030", ha="left", va="center"); y -= ROW_H
    for r, nl, rh in zip(rows, L["notes"], L["row_hs"]):
        cy = y - 0.5 * ROW_H
        if r.get("silent"):
            ins.plot([X_TRI], [cy], marker="o", ms=5.5, mfc="white", mec=r["color"], mew=1.5, zorder=3)
        else:
            draw_triangle(ins, X_TRI, cy, 0, 0.72, r["color"], heading_line=False, z=3)
        ins.text(X_BOAT, cy, r["name"], fontsize=fs["row"], fontweight="bold", color="#2a2418", ha="left", va="center")
        ins.text(X_RANGE, cy, f"{r['range_ft']:.0f}" if r.get("range_ft") is not None else "–", fontsize=fs["row"], color="#2a2418", ha="right", va="center")
        ins.text(X_BRG, cy, r.get("bearing_txt", ""), fontsize=fs["row"], color="#2a2418", ha="left", va="center")
        if L["has_rode"] and r.get("rode_txt"):
            ins.text(X_RODE, cy, r["rode_txt"], fontsize=fs["row"], color="#2a2418", ha="left", va="center")
        for j, ln in enumerate(nl):
            ins.text(xn, cy - j * L["lh_note"], ln, fontsize=fs["note"], color="#2a2418", ha="left", va="center")
        y -= rh
    y -= MID_GAP
    ins.plot([0.35, W - 0.35], [y + 0.12, y + 0.12], color="#c5bba8", lw=0.4, solid_capstyle="butt")
    y -= 0.15
    for i, ln in enumerate(L["feet"]):
        ins.text(0.40, y - 0.36 - L["foot_h"] * i, ln, fontsize=fs["foot"], color="#4a4030", ha="left", va="center")


# ------------------------------------------------------------------ the check
def _container(t, fig, rend):
    """Box a text must stay inside: its own bbox patch (callouts) is checked against the chart axes;
    text in a framed inset (panel, badge) against that inset; text in a frameless inset (rose) or the chart against the chart axes."""
    ax = t.axes
    if ax is None: return fig.bbox
    if ax.axison or getattr(ax, "_am_box", None) is not None: return ax.get_window_extent(rend)
    return getattr(fig, "_am_chart", ax).get_window_extent(rend)


def overflows(fig, tol=0.5):
    fig.canvas.draw(); rend = fig.canvas.get_renderer(); bad = []
    for ax in fig.axes:
        for t in list(ax.texts):
            if not t.get_visible() or not t.get_text().strip(): continue
            if isinstance(t, Annotation) and not t._check_xy(rend): continue   # point off the chart: matplotlib doesn't draw it
            e = t.get_window_extent(rend)
            if t.get_bbox_patch() is not None:
                e = t.get_bbox_patch().get_window_extent(rend)
            box = _container(t, fig, rend)
            over = max(box.x0 - e.x0, e.x1 - box.x1, box.y0 - e.y0, e.y1 - box.y1)
            if over > tol: bad.append((t, over, e, box))
    return bad


def check_and_fix(fig, max_rounds=10):
    """Nudge chart labels inside the chart; shrink boxed text 0.4 pt per round (never below 3.8 pt). Returns remaining problems."""
    for _ in range(max_rounds):
        bad = overflows(fig)
        if not bad: return []
        for t, over, e, box in bad:
            ax = t.axes
            boxed = ax is not None and ax is not getattr(fig, "_am_chart", None) and ax.axison
            if not boxed and not isinstance(t, Annotation) and ax is not None:
                # move inside: shift the anchor by the overflow (display px -> data)
                dx = (box.x0 - e.x0 + 2 if e.x0 < box.x0 else (box.x1 - e.x1 - 2 if e.x1 > box.x1 else 0))
                dy = (box.y0 - e.y0 + 2 if e.y0 < box.y0 else (box.y1 - e.y1 - 2 if e.y1 > box.y1 else 0))
                inv = t.get_transform().inverted(); x0, y0 = t.get_transform().transform(t.get_position())
                t.set_position(inv.transform((x0 + dx, y0 + dy)))
            elif isinstance(t, Annotation) and not boxed:
                dx = (box.x0 - e.x0 + 2 if e.x0 < box.x0 else (box.x1 - e.x1 - 2 if e.x1 > box.x1 else 0))
                dy = (box.y0 - e.y0 + 2 if e.y0 < box.y0 else (box.y1 - e.y1 - 2 if e.y1 > box.y1 else 0))
                try:   # shift the label (not the arrow tip) by the overflow, whatever its coordinate system
                    rend = fig.canvas.get_renderer(); tr = t._get_xy_transform(rend, t.anncoords)
                    px, py = tr.transform(t.xyann); t.xyann = tuple(tr.inverted().transform((px + dx, py + dy)))
                except Exception:
                    t.set_fontsize(max(3.8, t.get_fontsize() - 0.4))
            else:
                t.set_fontsize(max(3.8, t.get_fontsize() - 0.4))
    return overflows(fig)


def assert_fit(fig, where=""):
    bad = check_and_fix(fig)
    if bad:
        msg = "; ".join(f"'{t.get_text()[:40]}' over by {o:.1f}px" for t, o, _, _ in bad[:8])
        raise AssertionError(f"text runs past its box{(' in ' + where) if where else ''}: {msg}")
    ax = getattr(fig, "_am_chart", None)
    if ax is not None:   # rose always drawn; scale bar always at the chart's bottom edge
        if not getattr(ax, "_am_rose", False) or not ax.child_axes:
            raise AssertionError(f"no compass rose{(' in ' + where) if where else ''}")
        sb = getattr(ax, "_am_scalebar", None); y0, y1 = ax.get_ylim()
        if sb is None or sb[3] > min(y0, y1) + 0.12 * abs(y1 - y0):
            raise AssertionError(f"scale bar not in the bottom 12% of the chart{(' in ' + where) if where else ''}")
    if ax is not None:   # every boat with any part in the frame carries her name
        have = {getattr(t, "_am_boat", None) for t in ax.texts if t.get_visible() and t.get_text().strip()}
        miss = sorted(getattr(fig, "_am_boats", set()) - have)
        if miss: raise AssertionError(f"boats in frame without a label{(' in ' + where) if where else ''}: {miss}")
    lp = boat_label_problems(fig)
    if lp:
        try: fig.savefig("/tmp/anchormap_failed_" + (where or "render"), dpi=fig.dpi)
        except Exception: pass
        raise AssertionError(f"boat label placement{(' in ' + where) if where else ''}: " + "; ".join(lp[:8]))
    if ax is not None and collisions(fig):
        separate_offchart_labels(fig)
    col = collisions(fig)
    if col:
        try: fig.savefig("/tmp/anchormap_failed_" + (where or "render"), dpi=fig.dpi)
        except Exception: pass
        raise AssertionError(f"text overlaps{(' in ' + where) if where else ''}: " + "; ".join(f"'{a}' x '{b}'" for a, b in col[:8]))
    return True


# ------------------------------------------------------------------ chart label placement
# Movable labels carry t._am_anchor = (x, y) in data coords (the boat / point they name). After everything else is
# drawn (rose, scale bar, wind badge, panel, callouts), each is re-placed at the candidate offset that touches the
# fewest tracks, circles, icons and the least text / rose / scale bar / badge.
def _keepouts(ax, rend):
    """Display boxes nothing may overlap: every inset on the chart (rose, wind badge, zoom panel) + registered boxes (scale bar)."""
    ks = [c.get_window_extent(rend) for c in ax.child_axes if c.get_visible()]
    for (x0, y0, x1, y1) in getattr(ax, "_am_keepout_data", []):
        (a, b), (c, d) = ax.transData.transform([(x0, y0), (x1, y1)])
        ks.append(Bbox.from_extents(min(a, c), min(b, d), max(a, c), max(b, d)))
    return ks


def _obstacle_pts(ax):
    pts = []
    for ln in ax.lines:
        xy = ln.get_xydata()
        if xy is None or len(xy) < 1: continue
        d = ln.get_transform().transform(np.asarray(xy, float)); d = d[np.all(np.isfinite(d), axis=1)] if len(d) else d
        for a_, b_ in zip(d[:-1], d[1:]):
            k = max(2, int(np.hypot(*(b_ - a_)) / 3)); pts.append(np.linspace(a_, b_, min(k, 400)))
        pts.append(d)
    lp = np.vstack([q for q in pts if len(q)]) if pts else np.empty((0, 2))
    pp = []   # patches (circles, ovals, icons) count at a fifth of a track point: crossing a dashed circle is fine
    for pa in ax.patches:
        try:
            v = pa.get_transform().transform(pa.get_path().interpolated(30).vertices)
            if v.shape[0] and (v.max(0) - v.min(0)).max() < 4000: pp.append(v)
        except Exception: pass
    return lp, (np.vstack(pp) if pp else np.empty((0, 2)))


def place_labels(fig, ax):
    fig.canvas.draw(); rend = fig.canvas.get_renderer()
    mov = [t for t in ax.texts if getattr(t, "_am_anchor", None) is not None and t.get_visible()]
    if not mov: return
    P, PP = _obstacle_pts(ax); K = _keepouts(ax, rend); bb = ax.get_window_extent(rend)
    placed = [t.get_window_extent(rend).expanded(1.04, 1.1) for t in ax.texts if t.get_visible() and t.get_text().strip() and t not in mov]
    IC = _icon_pts(ax)
    for t in sorted(mov, key=lambda t: getattr(t, "_am_prio", 5)):
        ax0, ay0 = ax.transData.transform(t._am_anchor)
        best = None; own = getattr(t, "_am_boat", None)
        for r in [r_ for r_ in (10, 16, 24, 34, 48, 66, 90) if r_ <= getattr(t, "_am_maxr", 90)]:
            for ang in range(0, 360, 20):
                dx, dy = r * math.cos(math.radians(ang)) * fig.dpi / 72, r * math.sin(math.radians(ang)) * fig.dpi / 72
                ha = "left" if dx > 3 else ("right" if dx < -3 else "center")
                t.set_ha(ha); t.set_va("center"); t.set_position(ax.transData.inverted().transform((ax0 + dx, ay0 + dy)))
                e = t.get_window_extent(rend).expanded(1.04, 1.12)
                if not (bb.x0 + 2 <= e.x0 and e.x1 <= bb.x1 - 2 and bb.y0 + 2 <= e.y0 and e.y1 <= bb.y1 - 2): continue
                cost = int(np.sum((P[:, 0] >= e.x0) & (P[:, 0] <= e.x1) & (P[:, 1] >= e.y0) & (P[:, 1] <= e.y1))) if len(P) else 0
                cost += 0.2 * (int(np.sum((PP[:, 0] >= e.x0) & (PP[:, 0] <= e.x1) & (PP[:, 1] >= e.y0) & (PP[:, 1] <= e.y1))) if len(PP) else 0)
                cost += 5000 * sum(1 for k in K if k.overlaps(e)) + 3000 * sum(1 for p in placed if p.overlaps(e)) + 4.0 * r   # stay close to the boat
                # Nov 24 2026: a boat's name never sits on another boat's icon (NEIGHBOR 5's label was on NEIGHBOR 26)
                cost += 4000 * sum(1 for nm_, px_, py_ in IC if own and nm_ != own and e.expanded(1.25, 1.6).contains(px_, py_))
                if best is None or cost < best[0]: best = (cost, t.get_position(), ha)
        if best:
            t.set_position(best[1]); t.set_ha(best[2])
        placed.append(t.get_window_extent(rend).expanded(1.04, 1.1))


def _icon_pts(ax):
    """Display coords of every boat icon on the chart: [(name, x, y)] (registered by core.draw as ax._am_icon_pts)."""
    out = []
    for nm, x, y in getattr(ax, "_am_icon_pts", []):
        px, py = ax.transData.transform((x, y)); out.append((nm, float(px), float(py)))
    return out


def boat_label_problems(fig):
    """labels sit next to their own boat. Fails if a boat label covers another boat's icon,
    or if an off-chart boat's label is not an edge label (its arrow tip within 6% of the chart edge)."""
    ax = getattr(fig, "_am_chart", None)
    if ax is None: return []
    fig.canvas.draw(); rend = fig.canvas.get_renderer(); bb = ax.get_window_extent(rend); bad = []
    IC = _icon_pts(ax)
    (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
    for t in ax.texts:
        own = getattr(t, "_am_boat", None)
        if not own or not t.get_visible() or not t.get_text().strip(): continue
        e = t.get_window_extent(rend)
        for nm, px, py in IC:
            if nm != own and bb.contains(px, py) and e.contains(px, py):
                bad.append(f"label '{own}' sits on {nm}'s icon")
        ix = [(x, y) for nm, x, y in getattr(ax, "_am_icon_pts", []) if nm == own]
        off = bool(ix) and not (min(x0, x1) < ix[0][0] < max(x0, x1) and min(y0, y1) < ix[0][1] < max(y0, y1))
        if off:
            tip = getattr(t, "_am_offchart", None)
            W, H = abs(x1 - x0), abs(y1 - y0)
            if tip is None or not (min(tip[0] - min(x0, x1), max(x0, x1) - tip[0]) < 0.06 * W or min(tip[1] - min(y0, y1), max(y0, y1) - tip[1]) < 0.06 * H):
                bad.append(f"'{own}' is off the chart but has a label inside it (no edge arrow)")
    return bad


def separate_offchart_labels(fig):
    """Dec 7 2026: two off-chart boats whose edge arrows land close together (NEIGHBOR 68 / NEIGHBOR 110, zoom) got overlapping
    edge labels. Slide an overlapping off-chart label along its chart edge (arrow tip unchanged) until it is clear."""
    ax = getattr(fig, "_am_chart", None)
    if ax is None: return
    fig.canvas.draw(); rend = fig.canvas.get_renderer(); bb = ax.get_window_extent(rend)
    texts = [t for t in ax.texts if t.get_visible() and t.get_text().strip() and not getattr(t, "_am_part", False)]
    def ext(t): return (t.get_bbox_patch() or t).get_window_extent(rend).shrunk(0.96, 0.85)
    def shift_px(t, dx, dy):
        tr = t._get_xy_transform(rend, t.anncoords) if isinstance(t, Annotation) else t.get_transform()
        if isinstance(t, Annotation):
            px, py = tr.transform(t.xyann); t.xyann = tuple(tr.inverted().transform((px + dx, py + dy)))
        else:
            px, py = tr.transform(t.get_position()); t.set_position(tuple(tr.inverted().transform((px + dx, py + dy))))
    for t in texts:
        if getattr(t, "_am_offchart", None) is None: continue
        for _ in range(40):
            e = ext(t)
            hit = [o for o in texts if o is not t and ext(o).overlaps(e)]
            if not hit: break
            # edge direction: horizontal edge (top/bottom) -> slide sideways; vertical edge -> slide up/down
            px, py = ax.transData.transform(t._am_offchart)
            d_h = min(abs(py - bb.y0), abs(py - bb.y1)); d_v = min(abs(px - bb.x0), abs(px - bb.x1))
            step = 6.0
            if d_h <= d_v:
                # prefer the direction away from the overlapped label
                oc = ext(hit[0]); sgn = -1 if (oc.x0 + oc.x1) / 2 > (e.x0 + e.x1) / 2 else 1
                shift_px(t, sgn * step, 0)
            else:
                oc = ext(hit[0]); sgn = -1 if (oc.y0 + oc.y1) / 2 > (e.y0 + e.y1) / 2 else 1
                shift_px(t, 0, sgn * step)
            fig.canvas.draw()


def collisions(fig):
    """Text on the chart that overlaps other text, or the rose / scale bar / wind badge / panel insets."""
    ax = getattr(fig, "_am_chart", None)
    if ax is None: return []
    fig.canvas.draw(); rend = fig.canvas.get_renderer(); K = _keepouts(ax, rend); bad = []
    T = []
    for t in ax.texts:
        if not t.get_visible() or not t.get_text().strip() or getattr(t, "_am_part", False): continue
        if isinstance(t, Annotation) and not t._check_xy(rend): continue
        e = (t.get_bbox_patch() or t).get_window_extent(rend).shrunk(0.96, 0.85)
        T.append((t, e))
        for ki, k in enumerate(K):
            if k.overlaps(e): bad.append((t.get_text()[:30], f"keepout{ki} {k.x0:.0f},{k.y0:.0f},{k.x1:.0f},{k.y1:.0f} vs text {e.x0:.0f},{e.y0:.0f},{e.x1:.0f},{e.y1:.0f}"))
    for i in range(len(T)):
        for j in range(i + 1, len(T)):
            if T[i][1].overlaps(T[j][1]): bad.append((T[i][0].get_text()[:30], T[j][0].get_text()[:30]))
    return bad
