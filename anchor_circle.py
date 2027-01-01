#!/usr/bin/env python3
"""Cumulative taut circle fit and hybrid combination with the heading-ray fitter.

Pure Python. Uses the same bow-roller taut samples as the heading-ray method
(apparent wind >= 10 kn). Circle lock uses the app's 60 deg arc floor, plus
RMS, sagitta, heading-side, and radius gates. A blended joint objective is
not used: replay showed it inherits heading-ray yaw bias.
"""
from __future__ import annotations

import math

HUBER_FT = 8.0
MIN_TAUT = 40
ARC_MIN_DEG = 60.0
RMS_MAX_FT = 13.0
SAGITTA_MULT = 3.0
RADIUS_MIN_FT = 28.0
RADIUS_MAX_FT = 250.0
AGREE_FT = 20.0
VETO_DISAGREE_FT = 25.0
HEADING_AHEAD_FT = 8.0
PM_FLOOR_FT = 9.0
GN_ITERS = 15


def _pct(xs, q):
    if not xs:
        return None
    ys = sorted(xs)
    i = min(len(ys) - 1, max(0, int(round(q * (len(ys) - 1)))))
    return ys[i]


def _solve3(H, g):
    """Gaussian elimination for a 3x3 system. Returns None if singular."""
    a = [row[:] + [g[i]] for i, row in enumerate(H)]
    for col in range(3):
        piv = col
        best = abs(a[col][col])
        for r in range(col + 1, 3):
            if abs(a[r][col]) > best:
                best = abs(a[r][col])
                piv = r
        if best < 1e-12:
            return None
        if piv != col:
            a[col], a[piv] = a[piv], a[col]
        div = a[col][col]
        for c in range(col, 4):
            a[col][c] /= div
        for r in range(3):
            if r == col:
                continue
            f = a[r][col]
            for c in range(col, 4):
                a[r][c] -= f * a[col][c]
    return [a[0][3], a[1][3], a[2][3]]


def kasa_circle(pts):
    """Algebraic circle fit. pts: list of (n, e)."""
    n = len(pts)
    if n < 3:
        return None
    xm = sum(p[0] for p in pts) / n
    ym = sum(p[1] for p in pts) / n
    suu = svv = suv = suuu = svvv = suvv = svuu = 0.0
    for x, y in pts:
        u = x - xm
        v = y - ym
        suu += u * u
        svv += v * v
        suv += u * v
        suuu += u * u * u
        svvv += v * v * v
        suvv += u * v * v
        svuu += v * u * u
    det = suu * svv - suv * suv
    if abs(det) < 1e-9:
        return None
    rhs1 = 0.5 * (suuu + suvv)
    rhs2 = 0.5 * (svvv + svuu)
    uc = (svv * rhs1 - suv * rhs2) / det
    vc = (suu * rhs2 - suv * rhs1) / det
    R = math.sqrt(max(1e-6, uc * uc + vc * vc + (suu + svv) / n))
    return xm + uc, ym + vc, R


def fit_circle(pts, huber_ft=HUBER_FT, max_iter=GN_ITERS):
    """Kasa start, then Huber Gauss-Newton on the geometric residual."""
    init = kasa_circle(pts)
    if init is None:
        return None
    cx, cy, R = init
    if (not math.isfinite(R)) or R > 2000.0:
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        R = 80.0
    for _ in range(max_iter):
        H = [[1e-4, 0.0, 0.0], [0.0, 1e-4, 0.0], [0.0, 0.0, 1e-4]]
        g = [0.0, 0.0, 0.0]
        for x, y in pts:
            dx = x - cx
            dy = y - cy
            d = math.hypot(dx, dy)
            d_safe = d if d > 1e-6 else 1e-6
            r = d - R
            ar = abs(r)
            w = 1.0 if ar <= huber_ft else huber_ft / max(ar, 1e-6)
            j0 = -dx / d_safe
            j1 = -dy / d_safe
            j2 = -1.0
            H[0][0] += w * j0 * j0
            H[0][1] += w * j0 * j1
            H[0][2] += w * j0 * j2
            H[1][1] += w * j1 * j1
            H[1][2] += w * j1 * j2
            H[2][2] += w * j2 * j2
            g[0] -= w * j0 * r
            g[1] -= w * j1 * r
            g[2] -= w * j2 * r
        H[1][0] = H[0][1]
        H[2][0] = H[0][2]
        H[2][1] = H[1][2]
        delta = _solve3(H, g)
        if delta is None:
            break
        step = math.sqrt(delta[0] ** 2 + delta[1] ** 2 + delta[2] ** 2)
        if step > 200.0:
            scale = 200.0 / step
            delta = [v * scale for v in delta]
            step = 200.0
        cx += delta[0]
        cy += delta[1]
        R = max(1.0, R + delta[2])
        if step < 1e-3:
            break
    dists = [math.hypot(x - cx, y - cy) for x, y in pts]
    resid = [d - R for d in dists]
    rms = math.sqrt(sum(v * v for v in resid) / len(resid))
    return {"n": cx, "e": cy, "R": R, "rms": rms, "dists": dists}


def heading_side_ok(cx, cy, taut, ahead_ft=HEADING_AHEAD_FT):
    """True when the center lies ahead of the median bow, along median heading."""
    if not taut:
        return False
    sx = sum(math.sin(math.radians(h)) for _n, _e, h, _ts in taut)
    sy = sum(math.cos(math.radians(h)) for _n, _e, h, _ts in taut)
    mh = math.atan2(sx, sy)
    ns = sorted(p[0] for p in taut)
    es = sorted(p[1] for p in taut)
    mn = ns[len(ns) // 2]
    me = es[len(es) // 2]
    ahead = (cx - mn) * math.cos(mh) + (cy - me) * math.sin(mh)
    return ahead >= ahead_ft


def circle_pm(rms, arc, sag_ratio):
    pm = 4.0 + 18.0 / max(sag_ratio, 1e-6) + 0.35 * rms
    if arc < 60.0:
        pm = max(pm, 24.0)
    elif arc < 90.0:
        pm = max(pm, 12.0)
    return min(60.0, max(PM_FLOOR_FT, pm))


def evaluate_circle(taut, arc_fn):
    """Fit a circle to taut roller points. taut: (n, e, hdg, ts)."""
    if len(taut) < MIN_TAUT:
        return {"ok": False, "reason": "waiting", "n_taut": len(taut), "confident": False}
    xy = [(n, e) for n, e, _h, _ts in taut]
    fitted = fit_circle(xy)
    if fitted is None:
        return {"ok": False, "reason": "singular", "n_taut": len(taut), "confident": False}
    cx, cy, R, rms = fitted["n"], fitted["e"], fitted["R"], fitted["rms"]
    dummy = [(n, e, h) for n, e, h, _ts in taut]
    arc = float(arc_fn(dummy, cx, cy))
    sagitta = R * (1.0 - math.cos(math.radians(min(arc, 180.0)) / 2.0))
    sag_ratio = sagitta / max(rms, 1e-6)
    dists = fitted["dists"]
    med_d = _pct(dists, 0.5)
    p95_d = _pct(dists, 0.95)
    side = heading_side_ok(cx, cy, taut)
    geom = (
        arc >= ARC_MIN_DEG
        and rms <= RMS_MAX_FT
        and sagitta >= SAGITTA_MULT * rms
        and RADIUS_MIN_FT <= R <= RADIUS_MAX_FT
        and side
        and (p95_d is None or p95_d <= RADIUS_MAX_FT)
    )
    pm = circle_pm(rms, arc, sag_ratio)
    return {
        "ok": True,
        "n": cx,
        "e": cy,
        "R": R,
        "rms": rms,
        "arc_deg": arc,
        "sagitta_ft": sagitta,
        "sag_ratio": sag_ratio,
        "med_reach_ft": med_d,
        "p95_reach_ft": p95_d,
        "heading_side": side,
        "geom_ok": geom,
        "pm_ft": pm,
        "n_taut": len(taut),
        "confident": bool(geom and pm <= 15.0),
        "plausible": bool(
            side and rms <= RMS_MAX_FT and 40.0 <= R <= RADIUS_MAX_FT and len(taut) >= MIN_TAUT
        ),
    }


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def combine(ray, circ, lat0, lon0, ll_from_ne):
    """Choose a published candidate from the two independent fits.

    Rules, from replay:
    - Keep heading-ray when it is the only confident fit and the circle does
      not contradict it.
    - Use the circle when it is the only confident fit.
    - When both are confident and agree, average them.
    - When both are confident and disagree, keep the circle: heading-ray yaw
      pulls toward the bow, and a blended joint objective did the same.
    - When heading-ray is confident but a plausible circle sits far away,
      hold rather than publish the yaw-biased ray.
    """
    ray_ok = bool(ray and ray.get("ok"))
    ray_conf = bool(
        ray_ok
        and ray.get("arc_deg") is not None and ray["arc_deg"] >= ARC_MIN_DEG
        and ray.get("pm_ft") is not None and ray["pm_ft"] <= 15.0
    )
    circ_ok = bool(circ and circ.get("ok"))
    circ_conf = bool(circ_ok and circ.get("confident"))

    def from_ray(reason=None):
        out = dict(ray)
        out["fit_method"] = "heading-ray"
        out["ray"] = _brief(ray)
        out["circle"] = _brief(circ)
        if reason:
            out["combine_reason"] = reason
        return out

    def from_circle():
        lat, lon = ll_from_ne(circ["n"], circ["e"], lat0, lon0)
        hours = None if not ray else ray.get("hours_used")
        first_t = None if not ray else ray.get("first_t")
        last_t = None if not ray else ray.get("last_t")
        return {
            "ok": True,
            "lat": lat,
            "lon": lon,
            "n": circ["n"],
            "e": circ["e"],
            "pm_ft": circ["pm_ft"],
            "arc_deg": round(float(circ["arc_deg"]), 1),
            "quads": None if not ray else ray.get("quads"),
            "n_taut": circ.get("n_taut") or (None if not ray else ray.get("n_taut")),
            "med_reach_ft": None if circ.get("med_reach_ft") is None else round(circ["med_reach_ft"], 1),
            "p95_reach_ft": None if circ.get("p95_reach_ft") is None else round(circ["p95_reach_ft"], 1),
            "res_p90_ft": None if circ.get("rms") is None else round(circ["rms"], 1),
            "split_ft": None if not ray else ray.get("split_ft"),
            "hours_used": hours,
            "first_t": first_t,
            "last_t": last_t,
            "lat0": lat0,
            "lon0": lon0,
            "fit_method": "circle",
            "circle_R_ft": round(circ["R"], 1),
            "circle_rms_ft": round(circ["rms"], 1),
            "ray": _brief(ray),
            "circle": _brief(circ),
        }

    def from_agree():
        n = 0.5 * (ray["n"] + circ["n"])
        e = 0.5 * (ray["e"] + circ["e"])
        lat, lon = ll_from_ne(n, e, lat0, lon0)
        pm = min(float(ray["pm_ft"]), float(circ["pm_ft"]))
        out = dict(ray)
        out.update({
            "lat": lat, "lon": lon, "n": n, "e": e, "pm_ft": pm,
            "fit_method": "agree",
            "circle_R_ft": round(circ["R"], 1),
            "circle_rms_ft": round(circ["rms"], 1),
            "ray": _brief(ray),
            "circle": _brief(circ),
        })
        # Reach from the agreed center, using the circle distances as a floor
        # so rode/scope is not shorter than the heading-ray estimate alone.
        if circ.get("p95_reach_ft") is not None:
            ray_p95 = ray.get("p95_reach_ft") or 0.0
            out["p95_reach_ft"] = round(max(ray_p95, circ["p95_reach_ft"]), 1)
        if circ.get("med_reach_ft") is not None:
            ray_med = ray.get("med_reach_ft") or 0.0
            out["med_reach_ft"] = round(max(ray_med, circ["med_reach_ft"]), 1)
        return out

    disag = None
    if ray_ok and circ_ok:
        disag = _dist((ray["n"], ray["e"]), (circ["n"], circ["e"]))

    if ray_conf and circ_conf:
        if disag is not None and disag <= AGREE_FT:
            return from_agree()
        return from_circle()

    if circ_conf and not ray_conf:
        return from_circle()

    if ray_conf and not circ_conf:
        if (
            circ_ok and circ.get("plausible") and disag is not None
            and disag > VETO_DISAGREE_FT
        ):
            held = from_ray("circle_veto")
            held["ok"] = True
            held["vetoed"] = True
            # Keep the ray coordinates as a candidate, but mark unconfident
            # so maybe_run will not publish this yaw-biased lock.
            held["pm_ft"] = max(float(ray.get("pm_ft") or 16.0), 16.0)
            return held
        return from_ray()

    if ray_ok:
        return from_ray()
    if circ_ok and circ.get("geom_ok"):
        weak = from_circle()
        weak["pm_ft"] = max(float(circ.get("pm_ft") or 16.0), 16.0)
        return weak
    return ray if ray is not None else {"ok": False, "reason": "no_fit"}


def _brief(fit):
    if not fit:
        return None
    keys = (
        "ok", "reason", "lat", "lon", "n", "e", "pm_ft", "arc_deg", "n_taut",
        "med_reach_ft", "p95_reach_ft", "R", "rms", "sag_ratio", "confident",
        "geom_ok", "heading_side", "plausible",
    )
    return {k: fit.get(k) for k in keys if k in fit}


def circle_mode():
    """live: hybrid may move the pin. log: compute and record only. off: heading-ray only."""
    import os
    raw = str(os.environ.get("BOAT_CIRCLE_FIT", "live") or "live").strip().lower()
    if raw in ("log", "log-only", "log_only", "shadow"):
        return "log"
    if raw in ("off", "0", "false", "ray"):
        return "off"
    return "live"
