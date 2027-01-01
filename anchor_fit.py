#!/usr/bin/env python3
"""On-Pi refined-anchor fitter for the current anchoring only.

Heading-ray intersection of the bow-roller track during taut periods
(apparent wind >= 10 kn), with robust reweighting, plus a cumulative
circle fit on the same taut samples. Antenna to bow roller:
+1 ft forward, +5 ft starboard. Writes ~/aquamap-relay/refined_anchor.json
atomically. Never reads or writes ~/aquamap-relay/anchor.json.
BOAT_CIRCLE_FIT=live (default) lets the hybrid move the pin.
BOAT_CIRCLE_FIT=log records the hybrid without moving the pin.
BOAT_CIRCLE_FIT=off keeps the heading-ray fitter alone.

A seed (seed: true) is a prior, not a confident fit. An external confident
fix for the current anchoring is kept until this fitter has a stable
replacement. A fix whose first_fix_et is before the current anchoring is
ignored.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import anchor_helm

H = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
FT = 111320.0 * 3.280839895
ANT_FWD_FT = 1.0
ANT_STBD_FT = 5.0
AWS_TAUT_KN = 10.0
FIT_WAIT_S = float(os.environ.get("BOAT_FIT_WAIT_S", str(20 * 60)))
FIT_LOCK_S = float(os.environ.get("BOAT_FIT_LOCK_S", str(3 * 3600)))
MIN_NEW_TAUT = 30
MAX_FIT_SAMPLES = 2400
MIN_TAUT = 40
HUBER_FT = 8.0
PUBLISH_MOVE_FT = 3.0
STABLE_MOVE_FT = 8.0
PM_CHANGE_FT = 3.0
PM_FLOOR_FT = 9.0
PUBLISH_REFRESH_S = float(os.environ.get("BOAT_REFINED_REFRESH_S", str(8 * 3600)))
AUTO_PIN_REACH_FT = 250.0
RODE_MAX_FT = 250.0  # 150 ft chain + 100 ft rope
# Horizontal chain reach from the bow roller. A pin is accepted only when every
# logged bow fix since this anchoring began sits inside this circle.
CHAIN_REACH_FT = float(os.environ.get("BOAT_CHAIN_REACH_FT", "111"))
# GPS and heading residual on the bow-roller lever. The drawn circle stays at
# CHAIN_REACH_FT; the gate allows this slack so a real ~108 ft swing still locks.
CHAIN_REACH_GPS_SLACK_FT = float(os.environ.get("BOAT_CHAIN_REACH_GPS_SLACK_FT", "5"))

def _refined_path():
    return os.environ.get("BOAT_REFINED_ANCHOR", H + "/aquamap-relay/refined_anchor.json")


def _fit_state_path():
    return os.environ.get("ANCHOR_FIT_STATE", os.path.join(BASE, "state", "anchor_fit.json"))


REFINED = _refined_path()
FIT_STATE = _fit_state_path()

_last_run = {"t": 0.0}


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def dist_ft(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None
    n = (float(lat1) - float(lat2)) * FT
    e = (float(lon1) - float(lon2)) * FT * math.cos(math.radians(float(lat2)))
    return math.hypot(n, e)


def ne(lat, lon, lat0, lon0):
    return (lat - lat0) * FT, (lon - lon0) * FT * math.cos(math.radians(lat0))


def ll_from_ne(n, e, lat0, lon0):
    lat = lat0 + n / FT
    lon = lon0 + e / (FT * math.cos(math.radians(lat0)))
    return lat, lon


def roller_ne(lat, lon, hdg, lat0, lon0):
    """Antenna -> bow roller: +1 ft forward, +5 ft starboard."""
    n, e = ne(lat, lon, lat0, lon0)
    th = math.radians(hdg)
    # starboard is 90 deg clockwise from heading: north -sin, east +cos
    rn = n + ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
    re = e + ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
    return rn, re


def _pt_hdg(p):
    if p is None or len(p) < 5:
        return None
    return _f(p[4])


def bow_points_ne(track_pts, lat0, lon0):
    """Bow-roller positions in feet north/east of (lat0, lon0).

    Helm rows are GPS-antenna fixes. The existing antenna-to-roller shift is
    applied once here. Engines-on rows are skipped, matching the fitter.
    """
    out = []
    for p in track_pts or []:
        if p is None or len(p) < 2:
            continue
        try:
            if anchor_helm.point_engines_on(p):
                continue
        except Exception:
            pass
        lat, lon = _f(p[0]), _f(p[1])
        if lat is None or lon is None:
            continue
        hdg = _pt_hdg(p)
        if hdg is None:
            n, e = ne(lat, lon, lat0, lon0)
        else:
            n, e = roller_ne(lat, lon, hdg, lat0, lon0)
        out.append((n, e))
    return out


def max_bow_reach_ft(lat, lon, track_pts):
    """Farthest bow-roller distance from (lat, lon), or None if there is no track."""
    if lat is None or lon is None:
        return None
    pts = bow_points_ne(track_pts, float(lat), float(lon))
    if not pts:
        return None
    return max(math.hypot(n, e) for n, e in pts)


def pin_within_chain_reach(lat, lon, track_pts, reach_ft=None):
    """True when every current-stay bow fix is within chain reach of the pin.

    An empty track cannot reject a pin: there is nothing to test yet.
    """
    reach = CHAIN_REACH_FT if reach_ft is None else float(reach_ft)
    mx = max_bow_reach_ft(lat, lon, track_pts)
    if mx is None:
        return True
    return mx <= reach + CHAIN_REACH_GPS_SLACK_FT + 1e-6


def _circle_two(a, b):
    cx = 0.5 * (a[0] + b[0])
    cy = 0.5 * (a[1] + b[1])
    return cx, cy, math.hypot(a[0] - cx, a[1] - cy)


def _circle_three(a, b, c):
    d = 2.0 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-12:
        cands = (_circle_two(a, b), _circle_two(a, c), _circle_two(b, c))
        return max(cands, key=lambda t: t[2])
    a2 = a[0] * a[0] + a[1] * a[1]
    b2 = b[0] * b[0] + b[1] * b[1]
    c2 = c[0] * c[0] + c[1] * c[1]
    ux = (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d
    uy = (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d
    return ux, uy, math.hypot(a[0] - ux, a[1] - uy)


def _in_circle(p, circ, eps=1e-7):
    if circ is None:
        return False
    return math.hypot(p[0] - circ[0], p[1] - circ[1]) <= circ[2] + eps


def min_enclosing_circle(pts):
    """Welzl minimum enclosing circle. pts: (n, e). Returns (n, e, radius_ft)."""
    pts = [(float(p[0]), float(p[1])) for p in (pts or [])]
    if not pts:
        return None
    if len(pts) == 1:
        return pts[0][0], pts[0][1], 0.0
    # Deterministic order keeps tests stable.
    pts = sorted(pts)
    circ = None
    for i, p in enumerate(pts):
        if _in_circle(p, circ):
            continue
        circ = (p[0], p[1], 0.0)
        for j in range(i):
            q = pts[j]
            if _in_circle(q, circ):
                continue
            circ = _circle_two(p, q)
            for k in range(j):
                r = pts[k]
                if _in_circle(r, circ):
                    continue
                circ = _circle_three(p, q, r)
    return circ


def feasible_center_from_track(track_pts, lat0, lon0, reach_ft=None):
    """MEC center of bow fixes when that circle's radius is within chain reach.

    The MEC center is inside every bow-fix disk of radius `reach` precisely
    when the MEC radius is <= reach, so it is a feasible pin.
    """
    reach = CHAIN_REACH_FT if reach_ft is None else float(reach_ft)
    bows = bow_points_ne(track_pts, lat0, lon0)
    if len(bows) < 2:
        return None
    circ = min_enclosing_circle(bows)
    if circ is None or circ[2] > reach + 1e-6:
        return None
    lat, lon = ll_from_ne(circ[0], circ[1], lat0, lon0)
    return {
        "lat": lat,
        "lon": lon,
        "n": circ[0],
        "e": circ[1],
        "radius_ft": circ[2],
        "fit_method": "feasible-center",
    }


def choose_chain_reach_pin(result, track_pts, lat0, lon0, prev=None, reach_ft=None):
    """Pick a pin that every bow fix can reach, or keep the previous accepted pin.

    A new fit is accepted only when it passes the chain-reach gate. When the
    fit fails, the feasible-region center is used if it passes and there is no
    previous accepted pin. Otherwise the previous pin stays.
    """
    reach = CHAIN_REACH_FT if reach_ft is None else float(reach_ft)
    prev_ok = bool(
        prev and prev.get("lat") is not None and not prev.get("seed")
        and pin_within_chain_reach(prev.get("lat"), prev.get("lon"), track_pts, reach)
    )
    fit_ok = bool(
        result and result.get("ok") and result.get("lat") is not None
        and pin_within_chain_reach(result.get("lat"), result.get("lon"), track_pts, reach)
    )
    feasible = feasible_center_from_track(track_pts, lat0, lon0, reach)
    feas_ok = bool(
        feasible and pin_within_chain_reach(feasible["lat"], feasible["lon"], track_pts, reach)
    )

    if fit_ok:
        out = dict(result)
        out["chain_reach_ft"] = reach
        out["chain_reach_ok"] = True
        # Prefer the feasible-region center only when the fit itself is not a
        # usable candidate. A passing swing fit stays the published pin.
        return out, None

    why_ft = None
    if result and result.get("lat") is not None:
        why_ft = max_bow_reach_ft(result.get("lat"), result.get("lon"), track_pts)
    reason = "chain_reach"
    if why_ft is not None:
        reason = "chain_reach: bow fix %.1f ft from candidate, reach %.0f ft" % (why_ft, reach)

    if prev_ok:
        kept = dict(result) if result else {"ok": False}
        kept["ok"] = False
        kept["reason"] = reason
        kept["kept_previous"] = True
        kept["published"] = False
        kept["chain_reach_ft"] = reach
        kept["chain_reach_ok"] = False
        kept["max_bow_ft"] = None if why_ft is None else round(why_ft, 1)
        return kept, reason

    if feas_ok:
        out = dict(result) if result else {}
        out.update({
            "ok": True,
            "lat": feasible["lat"],
            "lon": feasible["lon"],
            "n": feasible["n"],
            "e": feasible["e"],
            "fit_method": "feasible-center",
            "chain_reach_ft": reach,
            "chain_reach_ok": True,
            "pm_ft": out.get("pm_ft") if out.get("pm_ft") is not None else 12.0,
            "arc_deg": out.get("arc_deg"),
            "n_taut": out.get("n_taut"),
        })
        return out, None

    kept = dict(result) if result else {"ok": False}
    kept["ok"] = False
    kept["reason"] = reason
    kept["kept_previous"] = bool(prev and prev.get("lat") is not None)
    kept["published"] = False
    kept["chain_reach_ft"] = reach
    kept["chain_reach_ok"] = False
    kept["max_bow_ft"] = None if why_ft is None else round(why_ft, 1)
    return kept, reason


def ddm(lat, lon):
    def one(v, pos, neg):
        hemi = pos if v >= 0 else neg
        av = abs(v)
        deg = int(av)
        minutes = (av - deg) * 60.0
        return "%02d°%06.3f'%s" % (deg, minutes, hemi)
    return "%s %s" % (one(lat, "N", "S"), one(lon, "E", "W"))


def _read_json(path):
    try:
        with open(path) as f:
            j = json.load(f)
        return j if isinstance(j, dict) else None
    except Exception:
        return None


def _atomic_write(path, obj):
    import live_paths
    live_paths.refuse_live_write(path)
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".refined-anchor.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def read_fit_state():
    s = _read_json(_fit_state_path())
    return s if isinstance(s, dict) else {}


def write_fit_state(s):
    path = _fit_state_path()
    import live_paths
    live_paths.refuse_live_write(path)
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".anchor-fit.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(s, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def refined_belongs_to_anchoring(refined, anchored_since):
    """False when the file is from a previous stay."""
    if not refined:
        return False
    if anchored_since is None:
        return True
    first = _parse_iso(refined.get("first_fix_et") or refined.get("updated_iso"))
    if first is None:
        return True
    # Allow a seed written at reset, a few minutes before settle.
    return first + 180 >= float(anchored_since)


def _heading_ray_fit(pts):
    """Least-squares intersection of heading rays with Huber reweighting.

    pts: list of (n, e, hdg). Bow points at the anchor, so the ray leaves the
    bow along the heading.
    """
    if len(pts) < 12:
        return None
    w = [1.0] * len(pts)
    x = y = 0.0
    A00 = A01 = A11 = 0.0
    for _ in range(14):
        A00 = A01 = A11 = b0 = b1 = 0.0
        for (n, e, hdg), wi in zip(pts, w):
            th = math.radians(hdg)
            un, ue = math.cos(th), math.sin(th)
            nn, ne_ = -ue, un
            A00 += wi * nn * nn
            A01 += wi * nn * ne_
            A11 += wi * ne_ * ne_
            rhs = nn * n + ne_ * e
            b0 += wi * nn * rhs
            b1 += wi * ne_ * rhs
        det = A00 * A11 - A01 * A01
        if abs(det) < 1e-9:
            return None
        x = (A11 * b0 - A01 * b1) / det
        y = (A00 * b1 - A01 * b0) / det
        for i, (n, e, hdg) in enumerate(pts):
            th = math.radians(hdg)
            un, ue = math.cos(th), math.sin(th)
            nn, ne_ = -ue, un
            res = abs(nn * (x - n) + ne_ * (y - e))
            w[i] = 1.0 if res <= HUBER_FT else HUBER_FT / max(res, 1e-6)
    return x, y, w, (A00, A01, A11)


def _residuals(pts, x, y):
    out = []
    for n, e, hdg in pts:
        th = math.radians(hdg)
        un, ue = math.cos(th), math.sin(th)
        nn, ne_ = -ue, un
        out.append(nn * (x - n) + ne_ * (y - e))
    return out


def _arc_deg(pts, x, y):
    brgs = []
    for n, e, _hdg in pts:
        if math.hypot(n - x, e - y) < 20.0:
            continue
        brgs.append((math.degrees(math.atan2(e - y, n - x)) + 360.0) % 360.0)
    if len(brgs) < 8:
        return 0.0
    sx = sum(math.sin(math.radians(b)) for b in brgs)
    sy = sum(math.cos(math.radians(b)) for b in brgs)
    mean = (math.degrees(math.atan2(sx, sy)) + 360.0) % 360.0
    deltas = sorted(((b - mean + 180.0) % 360.0) - 180.0 for b in brgs)
    # Central 90% span: one wild bearing must not inflate the arc.
    lo = deltas[int(0.05 * (len(deltas) - 1))]
    hi = deltas[int(0.95 * (len(deltas) - 1))]
    return float(hi - lo)


def _quadrants(pts, x, y):
    q = set()
    for n, e, _hdg in pts:
        if math.hypot(n - x, e - y) < 20.0:
            continue
        b = (math.degrees(math.atan2(e - y, n - x)) + 360.0) % 360.0
        q.add(int(b // 45.0))
    return len(q)


def _pct(xs, q):
    if not xs:
        return None
    ys = sorted(xs)
    i = min(len(ys) - 1, max(0, int(round(q * (len(ys) - 1)))))
    return ys[i]


def _cap_samples(pts, n=MAX_FIT_SAMPLES):
    if len(pts) <= n:
        return pts
    step = int(math.ceil(len(pts) / float(n)))
    out = pts[::step]
    if out[-1] is not pts[-1]:
        out.append(pts[-1])
    return out


def fit_heading_ray_points(track_pts, lat0, lon0, rode_ft=None):
    """Heading-ray fit only. Kept as the fallback and the log-only publisher."""
    return _fit_heading_ray_points(track_pts, lat0, lon0, rode_ft=rode_ft)


def _collect_taut(track_pts, lat0, lon0):
    taut = []
    all_roller = []
    first_t = last_t = None
    for p in track_pts:
        lat, lon, ts, _sog, hdg, aws = p[:6]
        if anchor_helm.point_engines_on(p):
            continue
        if hdg is None:
            continue
        rn, re = roller_ne(lat, lon, hdg, lat0, lon0)
        all_roller.append((rn, re, hdg, ts))
        if first_t is None:
            first_t = ts
        last_t = ts
        if aws is not None and aws >= AWS_TAUT_KN:
            taut.append((rn, re, hdg, ts))
    return _cap_samples(taut), all_roller, first_t, last_t


def fit_points(track_pts, lat0, lon0, rode_ft=None):
    """Fit the current anchoring. track_pts: (lat, lon, ts, sog, hdg, aws).

    Runs the heading-ray fitter and, unless circle fitting is off, a
    cumulative taut circle fit. Combination never raises: a circle error
    falls back to the heading-ray result.
    """
    ray = _fit_heading_ray_points(track_pts, lat0, lon0, rode_ft=rode_ft)
    try:
        import anchor_circle
        mode = anchor_circle.circle_mode()
    except Exception:
        if ray and ray.get("ok"):
            ray = dict(ray)
            ray["fit_method"] = "heading-ray"
        return ray
    if mode == "off":
        if ray and ray.get("ok"):
            ray = dict(ray)
            ray["fit_method"] = "heading-ray"
        return ray
    try:
        taut, _all_roller, first_t, last_t = _collect_taut(track_pts, lat0, lon0)
        circ = anchor_circle.evaluate_circle(taut, _arc_deg)
        if ray and first_t is not None:
            ray = dict(ray)
            ray.setdefault("first_t", first_t)
            ray.setdefault("last_t", last_t)
        combined = anchor_circle.combine(ray, circ, lat0, lon0, ll_from_ne)
        if combined is None:
            combined = ray
        if combined and combined.get("ok") and combined.get("fit_method") is None:
            combined = dict(combined)
            combined["fit_method"] = "heading-ray"
        if mode == "log" and combined:
            combined = dict(combined)
            combined["circle_mode"] = "log"
            combined["shadow"] = {
                "fit_method": combined.get("fit_method"),
                "lat": combined.get("lat"),
                "lon": combined.get("lon"),
                "pm_ft": combined.get("pm_ft"),
                "vetoed": combined.get("vetoed"),
            }
            # Log-only: the live pin still follows the heading-ray fitter.
            live = dict(ray) if ray else {"ok": False, "reason": "no_fit"}
            if live.get("ok"):
                live["fit_method"] = "heading-ray"
            live["circle_mode"] = "log"
            live["shadow"] = combined.get("shadow")
            live["ray"] = combined.get("ray")
            live["circle"] = combined.get("circle")
            return live
        return combined
    except Exception:
        if ray and ray.get("ok"):
            ray = dict(ray)
            ray["fit_method"] = "heading-ray"
            ray["circle_error"] = True
        return ray


def _fit_heading_ray_points(track_pts, lat0, lon0, rode_ft=None):
    """Fit the current anchoring. track_pts: (lat, lon, ts, sog, hdg, aws).

    Returns a result dict or None if there is not enough usable data.
    result['ok'] is False when the fit is rejected as implausible.
    """
    taut = []
    all_roller = []
    first_t = last_t = None
    for p in track_pts:
        lat, lon, ts, _sog, hdg, aws = p[:6]
        if anchor_helm.point_engines_on(p):
            continue
        if hdg is None:
            continue
        rn, re = roller_ne(lat, lon, hdg, lat0, lon0)
        all_roller.append((rn, re, hdg, ts))
        if first_t is None:
            first_t = ts
        last_t = ts
        if aws is not None and aws >= AWS_TAUT_KN:
            taut.append((rn, re, hdg, ts))
    taut = _cap_samples(taut)
    if len(taut) < MIN_TAUT:
        return {"ok": False, "reason": "waiting", "n_taut": len(taut),
                "n": len(all_roller), "first_t": first_t, "last_t": last_t}

    taut_xy = [(n, e, hdg) for n, e, hdg, _ts in taut]
    fitted = _heading_ray_fit(taut_xy)
    if fitted is None:
        return {"ok": False, "reason": "singular", "n_taut": len(taut)}
    x, y, _w, _A = fitted
    dists = [math.hypot(n - x, e - y) for n, e, _h in taut_xy]
    med_d = _pct(dists, 0.5)
    p95_d = _pct(dists, 0.95)
    arc = _arc_deg(taut_xy, x, y)
    quads = _quadrants(taut_xy, x, y)
    res = [abs(v) for v in _residuals(taut_xy, x, y)]
    res_p90 = _pct(res, 0.90) or 0.0

    # Reach limits follow the rode aboard (chain plus rope), not a captain guess.
    # A short guess must not reject a good fit. rode_ft is kept for call compatibility.
    min_med = 28.0
    max_reach = RODE_MAX_FT
    # Collapse: yawing / slack chain pulls the intersection into the boat cloud.
    if med_d is None or med_d < min_med:
        return {"ok": False, "reason": "collapse", "n_taut": len(taut),
                "med_reach_ft": med_d, "arc_deg": arc, "lat0": lat0, "lon0": lon0}
    if p95_d is not None and p95_d > max_reach:
        return {"ok": False, "reason": "reach", "n_taut": len(taut),
                "med_reach_ft": med_d, "p95_reach_ft": p95_d}

    # Uncertainty from residual scatter, swing geometry, and split disagreement.
    # Weak one-sided geometry must report a wide pm, not sit just over 15 ft.
    mid = len(taut_xy) // 2
    a = _heading_ray_fit(taut_xy[:mid])
    b = _heading_ray_fit(taut_xy[mid:])
    split = None
    if a and b:
        split = math.hypot(a[0] - b[0], a[1] - b[1])
    sigma = _pct(res, 0.68) or 4.0
    n_eff = max(8.0, len(taut_xy) / 8.0)
    se = sigma / math.sqrt(n_eff)
    geom = max(1.0, 70.0 / max(arc, 20.0))
    if quads < 3:
        geom *= 1.8
    elif quads < 4:
        geom *= 1.35
    pm = 4.0 + 2.2 * se * geom
    # Along-ray error grows quickly when headings cover only a narrow fan.
    if med_d and arc < 100.0:
        half = max(arc, 8.0) / 2.0
        weak = med_d * math.sin(math.radians(4.0)) / max(math.sin(math.radians(half)), 0.08)
        pm = max(pm, weak)
    # Split halves of a long stay disagree after a wind shift even when the
    # combined fit is good. Count that disagreement while the swing is still thin.
    if split is not None and (arc < 100.0 or quads < 4):
        pm = max(pm, 0.85 * split)
    if arc < 45.0 or quads < 3:
        pm = max(pm, 32.0)
    elif arc < 60.0 or quads < 4:
        pm = max(pm, 24.0)
    # If the last 6 h of taut data still move the fit, the solution is not settled.
    if taut and taut[-1][3] is not None:
        cut = taut[-1][3] - 6 * 3600
        older = [(n, e, hdg) for n, e, hdg, ts in taut if ts is not None and ts <= cut]
        if len(older) >= MIN_TAUT:
            prev_fit = _heading_ray_fit(older)
            if prev_fit is not None:
                moved = math.hypot(prev_fit[0] - x, prev_fit[1] - y)
                if moved > 10.0:
                    pm = max(pm, moved, 16.0)
    pm_report = min(60.0, max(PM_FLOOR_FT, pm))

    lat, lon = ll_from_ne(x, y, lat0, lon0)
    hours = None
    if first_t is not None and last_t is not None:
        hours = round((last_t - first_t) / 3600.0, 2)
    return {
        "ok": True,
        "lat": lat,
        "lon": lon,
        "n": x,
        "e": y,
        "pm_ft": pm_report,
        "arc_deg": round(arc, 1),
        "quads": quads,
        "n_taut": len(taut),
        "med_reach_ft": None if med_d is None else round(med_d, 1),
        "p95_reach_ft": None if p95_d is None else round(p95_d, 1),
        "res_p90_ft": round(res_p90, 1),
        "split_ft": None if split is None else round(split, 1),
        "hours_used": hours,
        "first_t": first_t,
        "last_t": last_t,
        "lat0": lat0,
        "lon0": lon0,
        "fit_method": "heading-ray",
    }


def _iso_et(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(ET).isoformat(timespec="seconds")


def _utc_iso(now=None):
    if now is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        dt = now.astimezone(timezone.utc)
    else:
        dt = datetime.fromtimestamp(float(now), timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def write_seed(lat, lon, name=None, first_fix_et=None, note=None, keep_rode_from=None, now=None):
    """Write an unconfident pin so other tools stop using the previous stay."""
    prev = keep_rode_from
    if prev is None:
        prev = _read_json(_refined_path())
        if prev and "refined_anchor" in prev:
            prev = prev["refined_anchor"]
    out = {
        "lat": round(float(lat), 7),
        "lon": round(float(lon), 7),
        "pm_ft": 60,
        "updated_iso": _utc_iso(now),
        "method": note or "Seed pin for the current anchoring. Not a swing fit.",
        "ddm": ddm(lat, lon),
        "name": name or "Boat dashboard anchorage",
        "source": "seed",
        "seed": True,
        "first_fix_et": first_fix_et or datetime.now(timezone.utc).astimezone(ET).isoformat(timespec="seconds"),
    }
    # Same-anchoring captain rode must survive a seed rewrite or pin nudge.
    since = _parse_iso(out["first_fix_et"])
    kept = _captain_rode(prev, since)
    if kept is not None:
        out["rode_ft"] = kept
        out["rode_source"] = (prev or {}).get("rode_source") or "captain"
        out["rode_known"] = True
        if (prev or {}).get("name") and not name:
            out["name"] = prev.get("name")
    _atomic_write(_refined_path(), out)
    return out


def sync_seed_to_pin(lat, lon, first_fix_et=None, note=None):
    """Keep an unconfident seed on the captain's current manual pin."""
    prev = _read_json(_refined_path())
    if prev and "refined_anchor" in prev:
        prev = prev["refined_anchor"]
    if prev and not prev.get("seed"):
        return prev
    return write_seed(
        lat, lon,
        name=(prev or {}).get("name") if prev and prev.get("seed") else None,
        first_fix_et=first_fix_et or (prev or {}).get("first_fix_et"),
        note=note or "Seed pin kept with the captain's manual position.",
        keep_rode_from=prev,
    )


def _publish(result, prev, anchored_since, name=None, now=None):
    lat, lon = result["lat"], result["lon"]
    pm = int(max(PM_FLOOR_FT, math.ceil(result["pm_ft"])))
    # Stability: do not jitter the published pin by a couple of feet.
    if prev and not prev.get("seed") and refined_belongs_to_anchoring(prev, anchored_since):
        shift = dist_ft(lat, lon, prev.get("lat"), prev.get("lon"))
        if shift is not None and shift < PUBLISH_MOVE_FT:
            lat, lon = float(prev["lat"]), float(prev["lon"])
        elif shift is not None and shift < STABLE_MOVE_FT:
            # Ease toward the new fit so the pin does not jump.
            lat = 0.6 * float(prev["lat"]) + 0.4 * lat
            lon = 0.6 * float(prev["lon"]) + 0.4 * lon
    # Do not rewrite the file when the pin and uncertainty are unchanged.
    if prev and not prev.get("seed") and refined_belongs_to_anchoring(prev, anchored_since):
        same_pin = dist_ft(lat, lon, prev.get("lat"), prev.get("lon"))
        old_pm = _f(prev.get("pm_ft"))
        pm_same = old_pm is not None and abs(old_pm - pm) < PM_CHANGE_FT
        if same_pin is not None and same_pin < PUBLISH_MOVE_FT and pm_same:
            return prev
    first_et = _iso_et(result.get("first_t"))
    last_et = _iso_et(result.get("last_t"))
    fit_method = result.get("fit_method") or "heading-ray"
    if fit_method == "circle":
        method = (
            "Circle fit on the Pi: bow-roller taut track "
            "(apparent wind >= 10 kn, %d fixes), Kasa start with Huber Gauss-Newton. "
            "Current anchoring only. Median bow reach %.0f ft, 95th pct %.0f ft. "
            "Heading-ray kept as a check."
            % (result["n_taut"], result.get("med_reach_ft") or 0, result.get("p95_reach_ft") or 0)
        )
    elif fit_method == "agree":
        method = (
            "Heading-ray and circle fits agreed on the Pi: taut periods only "
            "(apparent wind >= 10 kn, %d fixes). "
            "Current anchoring only. Median bow reach %.0f ft, 95th pct %.0f ft."
            % (result["n_taut"], result.get("med_reach_ft") or 0, result.get("p95_reach_ft") or 0)
        )
    else:
        method = (
            "Heading-ray fit on the Pi: Garmin antenna to bow roller "
            "(+1 ft forward / +5 ft starboard), 15 s samples, taut periods only "
            "(apparent wind >= 10 kn, %d fixes), robust reweighting. "
            "Current anchoring only. Median bow reach %.0f ft, 95th pct %.0f ft. "
            "Uncertainty includes one-sided swing and residual scatter."
            % (result["n_taut"], result.get("med_reach_ft") or 0, result.get("p95_reach_ft") or 0)
        )
    out = {
        "lat": round(lat, 7),
        "lon": round(lon, 7),
        "pm_ft": pm,
        "updated_iso": _utc_iso(now),
        "method": method,
        "ddm": ddm(lat, lon),
        "name": name or (prev or {}).get("name") or "Boat dashboard anchorage",
        "source": "refined",
        "first_fix_et": first_et,
        "last_fix_et": last_et,
        "hours_used": result.get("hours_used"),
        "arc_deg": result.get("arc_deg"),
        "fit_method": fit_method,
    }
    # Track reach under-reads rode when the chain is slack. Publish it as an
    # estimate only; do not write rode_ft, which other tools treat as known.
    if result.get("p95_reach_ft"):
        out["reach_est_ft"] = int(round(result["p95_reach_ft"]))
        out["reach_est_source"] = "track"
    kept = _captain_rode(prev, anchored_since)
    if kept is not None:
        out["rode_ft"] = kept
        out["rode_source"] = (prev or {}).get("rode_source") or "captain"
        out["rode_known"] = True
    _atomic_write(_refined_path(), out)
    return out


def _captain_rode(prev, anchored_since):
    """Keep captain rode only for this anchoring. Never carry a previous stay."""
    if not prev or not refined_belongs_to_anchoring(prev, anchored_since):
        return None
    src = str(prev.get("rode_source") or "").lower()
    if src in ("estimate", "estimated", "track", "fit") or prev.get("rode_known") is False:
        return None
    if src in ("captain", "manual", "given") or prev.get("rode_known") is True:
        return _f(prev.get("rode_ft"))
    # A seed may carry a hand-entered rode_ft with no source yet.
    if prev.get("seed") and _f(prev.get("rode_ft")):
        return _f(prev.get("rode_ft"))
    if prev.get("seed"):
        return None
    return _f(prev.get("rode_ft"))


def pin_distance_limit_ft(pin_source, rode_ft=None):
    """Captain pins stay tight; an auto-placed boat pin may sit a swing away.

    A captain rode guess is not used as a distance cap.
    """
    if str(pin_source or "") == "auto":
        return AUTO_PIN_REACH_FT
    return 55.0


def confident_fit(result, pin, pin_source=None, rode_ft=None):
    """True when a candidate may be published and used for promotion."""
    if not result or not result.get("ok"):
        return False
    if result.get("vetoed"):
        return False
    if _f(result.get("arc_deg")) is None or result["arc_deg"] < 60.0:
        return False
    if _f(result.get("pm_ft")) is None or result["pm_ft"] > 15.0:
        return False
    if pin and pin.get("lat") is not None:
        dist = dist_ft(result.get("lat"), result.get("lon"), pin.get("lat"), pin.get("lon"))
        if dist is not None and dist > pin_distance_limit_ft(pin_source, rode_ft):
            return False
    reach = _f(result.get("p95_reach_ft") or result.get("med_reach_ft"))
    if reach is not None and reach > RODE_MAX_FT + 15.0:
        return False
    return True


def read_candidate(anchored_since=None):
    st = read_fit_state()
    if anchored_since is not None:
        keyed = _f(st.get("anchored_since_epoch"))
        if keyed is None or abs(keyed - float(anchored_since)) > 2.0:
            return None
    cand = st.get("candidate")
    if not isinstance(cand, dict) or cand.get("lat") is None:
        return None
    return cand


def refresh_refined_timestamp(anchored_since=None, now=None):
    """Touch updated_iso so the Aqua Map relay does not expire a current stay."""
    now = time.time() if now is None else float(now)
    prev = _read_json(_refined_path())
    if prev and "refined_anchor" in prev:
        prev = prev["refined_anchor"]
    if not prev or prev.get("lat") is None:
        return False
    if anchored_since is not None and not refined_belongs_to_anchoring(prev, anchored_since):
        return False
    updated = _parse_iso(prev.get("updated_iso"))
    if updated is not None and (now - updated) < PUBLISH_REFRESH_S:
        return False
    prev = dict(prev)
    prev["updated_iso"] = _utc_iso(now)
    _atomic_write(_refined_path(), prev)
    return True


def _restore_accepted_pin(prev, st, since, track_pts, now=None):
    """Rewrite refined_anchor.json to the last pin that passed the chain-reach gate."""
    cand = None
    accepted = (st or {}).get("accepted_pin") if isinstance(st, dict) else None
    if accepted and accepted.get("lat") is not None and pin_within_chain_reach(
            accepted.get("lat"), accepted.get("lon"), track_pts):
        cand = accepted
    if cand is None:
        try:
            import anchor_mode
            alarm = anchor_mode.read_alarm()
            src = str((alarm or {}).get("source") or "")
            if (
                alarm and alarm.get("lat") is not None
                and ("refined" in src or "auto" in src)
                and pin_within_chain_reach(alarm.get("lat"), alarm.get("lon"), track_pts)
            ):
                cand = {"lat": alarm["lat"], "lon": alarm["lon"]}
        except Exception:
            cand = None
    if cand is None:
        return None
    out = dict(prev or {})
    out["lat"] = round(float(cand["lat"]), 7)
    out["lon"] = round(float(cand["lon"]), 7)
    out["updated_iso"] = _utc_iso(now)
    out["ddm"] = ddm(out["lat"], out["lon"])
    out["method"] = (
        (prev or {}).get("method")
        or "Previous accepted pin kept: later fit failed the chain-reach gate."
    )
    out["chain_reach_restored"] = True
    _atomic_write(_refined_path(), out)
    return {"lat": out["lat"], "lon": out["lon"]}


def reset_fit_state(anchored_since=None):
    write_fit_state({
        "anchored_since_epoch": None if anchored_since is None else float(anchored_since),
        "n_taut": 0,
        "candidate": None,
        "last_result": None,
        "last_run": None,
        "accepted_pin": None,
    })


def maybe_run(mode_state=None, now=None, force=False):
    """Run a fit if the cadence allows. Never raises to the alarm loop."""
    try:
        return _maybe_run(mode_state, now=now, force=force)
    except Exception as e:
        return {"ok": False, "reason": "error", "error": type(e).__name__}


def fit_interval_s(mode_state):
    if mode_state and mode_state.get("locked") and mode_state.get("mode") == "auto":
        return FIT_LOCK_S
    return FIT_WAIT_S


def fit_due(mode_state=None, now=None):
    now = time.time() if now is None else now
    return (now - _last_run["t"]) >= fit_interval_s(mode_state)


def _fit_state_for(since):
    st = read_fit_state()
    keyed = _f(st.get("anchored_since_epoch"))
    if since is None:
        return st
    if keyed is None or abs(keyed - float(since)) > 2.0:
        return {"anchored_since_epoch": float(since), "n_taut": 0, "candidate": None}
    return st


def _candidate_from_result(result, now):
    if not result or not result.get("ok"):
        return None
    return {
        "lat": result["lat"],
        "lon": result["lon"],
        "pm_ft": result.get("pm_ft"),
        "arc_deg": result.get("arc_deg"),
        "n_taut": result.get("n_taut"),
        "med_reach_ft": result.get("med_reach_ft"),
        "p95_reach_ft": result.get("p95_reach_ft"),
        "fit_method": result.get("fit_method") or "heading-ray",
        "updated_iso": _utc_iso(now),
        "source": "candidate",
        "seed": False,
        "first_fix_et": _iso_et(result.get("first_t")),
        "last_fix_et": _iso_et(result.get("last_t")),
    }


def _maybe_run(mode_state=None, now=None, force=False):
    now = time.time() if now is None else now
    import anchor_mode
    s = mode_state if mode_state is not None else anchor_mode.read_state()
    since = _f(s.get("anchored_since_epoch"))
    refresh_refined_timestamp(since, now=now)
    if not force and not fit_due(s, now):
        return {"ok": False, "reason": "cadence"}
    _last_run["t"] = now

    if s.get("left"):
        return {"ok": False, "reason": "left"}
    pin = s.get("manual_pin") or s.get("anchorage_pin") or {}
    lat0, lon0 = _f(pin.get("lat")), _f(pin.get("lon"))
    if lat0 is None or lon0 is None:
        return {"ok": False, "reason": "no_pin"}

    pts, _latest = anchor_helm.load_points(now=now, since=since)
    if since is not None:
        pts = anchor_helm.points_since(pts, since)
    n_taut = sum(
        1 for p in pts
        if len(p) > 5 and p[5] is not None and p[5] >= AWS_TAUT_KN and not anchor_helm.point_engines_on(p)
    )
    prev_fit = _fit_state_for(since)
    if not force and prev_fit.get("n_taut") is not None and n_taut - int(prev_fit.get("n_taut") or 0) < MIN_NEW_TAUT:
        return {"ok": False, "reason": "little_new_data"}
    prev_now = _read_json(_refined_path())
    if prev_now and "refined_anchor" in prev_now:
        prev_now = prev_now["refined_anchor"]
    rode = _captain_rode(prev_now, since)
    result = fit_points(pts, lat0, lon0, rode_ft=rode)
    # Circle / agree locks wait until the center has held still for one cycle.
    if result and result.get("ok") and result.get("fit_method") in ("circle", "agree"):
        prev_c = prev_fit.get("circle_center") if isinstance(prev_fit, dict) else None
        if isinstance(prev_c, dict) and prev_c.get("lat") is not None:
            moved = dist_ft(result.get("lat"), result.get("lon"), prev_c.get("lat"), prev_c.get("lon"))
            if moved is not None and moved > 10.0:
                result = dict(result)
                result["pm_ft"] = max(float(result.get("pm_ft") or 16.0), 16.0)
                result["circle_unstable"] = True
        # First confident circle cycle may publish; later jumps over 10 ft wait.
    st = _fit_state_for(since)
    st["anchored_since_epoch"] = None if since is None else float(since)
    st["last_run"] = now
    st["n_taut"] = n_taut
    st["last_result"] = {k: result.get(k) for k in (
        "ok", "reason", "pm_ft", "arc_deg", "n_taut", "med_reach_ft", "lat", "lon",
        "fit_method", "circle_mode", "vetoed",
    ) if result and (k in result or result.get(k) is not None)}
    if result and result.get("shadow"):
        st["shadow"] = result.get("shadow")
    if result and result.get("circle"):
        st["circle"] = result.get("circle")
    if result and result.get("ray"):
        st["ray"] = result.get("ray")
    if result and result.get("ok"):
        st["candidate"] = _candidate_from_result(result, now)
    circ = (result or {}).get("circle") or {}
    if circ.get("n") is not None and circ.get("e") is not None:
        clat, clon = ll_from_ne(circ["n"], circ["e"], lat0, lon0)
        st["circle_center"] = {"lat": clat, "lon": clon}
    elif result and result.get("fit_method") in ("circle", "agree") and result.get("lat") is not None:
        st["circle_center"] = {"lat": result["lat"], "lon": result["lon"]}
    write_fit_state(st)

    prev = _read_json(_refined_path())
    if prev and "refined_anchor" in prev:
        prev = prev["refined_anchor"]

    pin_source = s.get("pin_source")
    confident = confident_fit(result, pin, pin_source=pin_source, rode_ft=rode)

    prev_gate = prev if prev and refined_belongs_to_anchoring(prev, since) else None
    # A published pin that fails the gate must leave the map even when this
    # cycle has no new confident fit.
    if prev_gate and not prev_gate.get("seed") and pts and not pin_within_chain_reach(
            prev_gate.get("lat"), prev_gate.get("lon"), pts):
        restored = _restore_accepted_pin(prev_gate, st, since, pts, now=now)
        if restored:
            prev = _read_json(_refined_path())
            if prev and "refined_anchor" in prev:
                prev = prev["refined_anchor"]
            prev_gate = prev
    gated, gate_reason = (None, None)
    if result and result.get("ok") and result.get("lat") is not None:
        gated, gate_reason = choose_chain_reach_pin(result, pts, lat0, lon0, prev=prev_gate)
    if gate_reason:
        st["chain_reach_reject"] = {
            "reason": gate_reason,
            "kept_previous": bool(gated.get("kept_previous")),
            "max_bow_ft": gated.get("max_bow_ft"),
            "chain_reach_ft": CHAIN_REACH_FT,
        }
        write_fit_state(st)
        if result:
            result = dict(result)
            result.update(gated)
            result["published"] = False
        return result or gated
    if gated and gated.get("ok") and gated.get("fit_method") == "feasible-center":
        # Keep the swing-fit certainty; only the published center moves to the
        # feasible-region pin. A weak swing still waits.
        if not confident:
            if result:
                result = dict(result)
                result["published"] = False
            return result or {"ok": False, "reason": "waiting"}
        kept_pm = result.get("pm_ft")
        kept_arc = result.get("arc_deg")
        kept_taut = result.get("n_taut")
        result = dict(result)
        result.update(gated)
        result["pm_ft"] = kept_pm
        result["arc_deg"] = kept_arc
        result["n_taut"] = kept_taut
    elif gated and gated.get("ok"):
        result = gated

    if not result or not result.get("ok") or not confident:
        # Keep a current-anchoring seed. Never publish a weak candidate.
        belongs = bool(prev and refined_belongs_to_anchoring(prev, since))
        published_here = belongs and not prev.get("seed")
        if not belongs:
            write_seed(lat0, lon0, first_fix_et=_iso_et(since), now=now,
                       note="Seed pin after a new anchoring. Waiting for swing data.")
        elif prev.get("seed"):
            shift = dist_ft(prev.get("lat"), prev.get("lon"), lat0, lon0)
            if shift is not None and shift > 1.0:
                write_seed(lat0, lon0, name=prev.get("name"),
                           first_fix_et=prev.get("first_fix_et") or _iso_et(since),
                           now=now, note=prev.get("method"), keep_rode_from=prev)
        elif published_here:
            pass
        if result:
            result["published"] = False
        return result or {"ok": False, "reason": "no_fit"}

    # External confident fix for this anchoring: keep it until our fit is stable
    # and at least as tight, unless the external file is a seed.
    if prev and not prev.get("seed") and refined_belongs_to_anchoring(prev, since):
        src = str(prev.get("source") or "")
        external = src not in ("refined", "seed", "")
        if external and _f(prev.get("pm_ft")) is not None and prev["pm_ft"] <= 15:
            shift = dist_ft(result["lat"], result["lon"], prev.get("lat"), prev.get("lon"))
            if shift is not None and shift > 25 and result["pm_ft"] > 12:
                return {"ok": True, "reason": "kept_external", "published": False}

    keep_name = None
    if prev and refined_belongs_to_anchoring(prev, since):
        keep_name = prev.get("name")
    published = _publish(result, prev, since, name=keep_name, now=now)
    if published and published.get("lat") is not None and not published.get("seed"):
        if pin_within_chain_reach(published.get("lat"), published.get("lon"), pts):
            st = read_fit_state()
            st["accepted_pin"] = {
                "lat": published["lat"],
                "lon": published["lon"],
                "updated_iso": published.get("updated_iso"),
            }
            st.pop("chain_reach_reject", None)
            write_fit_state(st)
        else:
            # Easing must not publish a pin the bow track cannot reach.
            if prev and not prev.get("seed"):
                _atomic_write(_refined_path(), prev)
                published = prev
            result["published"] = False
            result["reason"] = "chain_reach"
            return result
    result["published"] = True
    result["written"] = published
    return result


def reset_runtime():
    _last_run["t"] = 0.0


_fit_thread = {"t": None}


def maybe_run_async():
    """Start a fit on a daemon thread only when the cadence says it is due."""
    import threading
    try:
        import anchor_mode
        s = anchor_mode.read_state()
    except Exception:
        s = None
    try:
        refresh_refined_timestamp((s or {}).get("anchored_since_epoch"))
    except Exception:
        pass
    if not fit_due(s):
        return False
    t = _fit_thread["t"]
    if t is not None and t.is_alive():
        return False
    th = threading.Thread(target=maybe_run, name="anchor-fit", daemon=True)
    _fit_thread["t"] = th
    th.start()
    return True
