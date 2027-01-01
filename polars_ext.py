"""Polars tab, read-only (the owner approved, Dec 21, 2026).

polars_payload(live_data=None) -> dict served at GET /api/polars.
Static part (baseline + recorded polar, coverage, VMG, points of sail) is rebuilt only when a source
file under state/polar/ changes; the live sailing context is re-read from Signal K at most every 5 s.
"""
import json, math, os, threading, time, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
PDIR = os.path.join(BASE, "state", "polar")
SK = "http://localhost:3000/signalk/v1/api/vessels/self/"
FILES = {
    "b100": "Boat_baseline_polar.txt",
    "b88": "Boat_baseline_polar_88pct.txt",
    "med": "Boat_observed_polar_median.txt",
    "p75": "Boat_observed_polar_p75.txt",
    "cnt": "Boat_observed_polar_counts.txt",
}
ROWS = list(range(40, 181, 10))
COLS = [6, 8, 10, 12, 14, 16, 18, 20]
SOLID, THIN = 15, 5
POS = [("Close-hauled", "40\u201355\u00b0", [40, 50]), ("Close reach", "60\u201370\u00b0", [60, 70]),
       ("Beam reach", "80\u2013100\u00b0", [80, 90, 100]), ("Broad reach", "110\u2013150\u00b0", [110, 120, 130, 140, 150]),
       ("Run", "160\u2013180\u00b0", [160, 170, 180])]
MS_TO_KN = 1.943844

_lock = threading.Lock()
_static = {"sig": None, "data": None}
_live = {"t": 0, "data": None}
_resp = {"t": 0, "body": None}


def _load(name):
    with open(os.path.join(PDIR, name)) as fh:
        L = [l for l in fh.read().strip().splitlines() if l.strip()]
    tws = [float(x) for x in L[0].split()[1:]]
    g = {}
    for l in L[1:]:
        q = l.split()
        a = int(float(q[0]))
        for i, v in enumerate(q[1:]):
            try:
                g[(a, int(tws[i]))] = float(v)
            except Exception:
                g[(a, int(tws[i]))] = 0.0
    return [int(t) for t in tws], g


def _interp(G, T, A, a, s):
    """Bilinear on a baseline grid; None where any needed corner is missing (0)."""
    if s < T[0] or s > T[-1] or a < A[0] or a > A[-1]:
        return None
    j = min(max(i for i, t in enumerate(T) if t <= s), len(T) - 2)
    i = min(max(k for k, t in enumerate(A) if t <= a), len(A) - 2)
    fs = (s - T[j]) / float(T[j + 1] - T[j])
    fa = (a - A[i]) / float(A[i + 1] - A[i])
    v = [G.get((A[i], T[j]), 0), G.get((A[i + 1], T[j]), 0), G.get((A[i], T[j + 1]), 0), G.get((A[i + 1], T[j + 1]), 0)]
    w = [(1 - fa) * (1 - fs), fa * (1 - fs), (1 - fa) * fs, fa * fs]
    if any(x == 0 and ww > 1e-9 for x, ww in zip(v, w)):
        return None
    return sum(x * ww for x, ww in zip(v, w))


def _sig():
    out = []
    for n in list(FILES.values()) + ["summary.json"]:
        try:
            out.append(os.path.getmtime(os.path.join(PDIR, n)))
        except OSError:
            out.append(None)
    return tuple(out)


def _r(x, n=2):
    return None if x is None else round(x, n)


def _conf(c):
    return "solid" if c >= SOLID else ("thin" if c >= THIN else "none")


def _build_static():
    BT, B100 = _load(FILES["b100"])
    BT88, B88 = _load(FILES["b88"])
    _, MED = _load(FILES["med"])
    _, P75 = _load(FILES["p75"])
    _, CNT = _load(FILES["cnt"])
    BA = sorted(set(a for a, _ in B100))
    BA88 = sorted(set(a for a, _ in B88))
    try:
        with open(os.path.join(PDIR, "summary.json")) as fh:
            summ = json.loads(fh.read().replace("NaN", "null"))
    except Exception:
        summ = {}

    def b88(a, s):
        return _interp(B88, BT88, BA88, a, s)

    def b100(a, s):
        return _interp(B100, BT, BA, a, s)

    def obs(a, s):
        c = int(CNT.get((a, s), 0))
        m = MED.get((a, s), 0.0)
        return (m if (c >= THIN and m > 0) else None), c

    cells = []
    for a in ROWS:
        for s in COLS:
            m, c = obs(a, s)
            b = b88(a, s)
            p = P75.get((a, s), 0.0)
            cells.append({"twa": a, "tws": s, "med": _r(m), "p75": _r(p) if (m and p) else None, "min": c,
                          "conf": _conf(c), "b88": _r(b), "b100": _r(b100(a, s)),
                          "ratio88": _r(m / b, 3) if (m and b) else None})
    nsolid = sum(1 for x in cells if x["conf"] == "solid")
    nthin = sum(1 for x in cells if x["conf"] == "thin")
    ntot = len(cells)

    # baseline curves every 2 degrees (for the polar plot)
    curves = {}
    for s in COLS:
        c88, c100 = [], []
        for a in range(40, 181, 2):
            v = b88(a, s)
            if v:
                c88.append([a, round(v, 2)])
            v = b100(a, s)
            if v:
                c100.append([a, round(v, 2)])
        curves[str(s)] = {"b88": c88, "b100": c100}

    # best VMG targets from the 88% baseline (BOAT DASHBOARD has no upwind data yet)
    vmg = {}
    for s in COLS:
        up = max(((b88(a, s) * math.cos(math.radians(a)), a, b88(a, s)) for a in range(40, 91) if b88(a, s)), default=None)
        dn = max(((-b88(a, s) * math.cos(math.radians(a)), a, b88(a, s)) for a in range(110, 181) if b88(a, s)), default=None)
        row = {}
        for key, t in (("up", up), ("down", dn)):
            if t:
                m, c = obs(int(round(t[1] / 10.0) * 10), s)
                row[key] = {"twa": t[1], "stw": round(t[2], 2), "vmg": round(t[0], 2),
                            "boat": _r(m) if c >= THIN else None}
        for key, a in (("beam", 90), ("run", 170)):
            m, c = obs(a, s)
            row[key] = {"twa": a, "boat": _r(m), "min": c, "b88": _r(b88(a, s)), "b100": _r(b100(a, s))}
        vmg[str(s)] = row

    # points of sail
    pos = []
    for name, rng, angs in POS:
        num = den = 0.0
        mins = 0
        nsol = 0
        for a in angs:
            for s in COLS:
                m, c = obs(a, s)
                mins += int(CNT.get((a, s), 0))
                if c >= SOLID:
                    nsol += 1
                b = b88(a, s)
                if m and b:
                    num += c * m / b
                    den += c
        st = "solid" if nsol >= 2 else ("thin" if mins >= THIN else "need")
        pos.append({"name": name, "range": rng, "ratio88": _r(num / den, 2) if den else None, "minutes": mins,
                    "minutes_rated": int(den), "status": st})

    # gaps ("Next time you sail")
    def empty_in(angs, cols):
        return sum(1 for a in angs for s in cols if _conf(int(CNT.get((a, s), 0))) == "none")

    def has_any(angs, cols):
        return any(_conf(int(CNT.get((a, s), 0))) != "none" for a in angs for s in cols)

    def any_solid(angs, cols):
        return any(_conf(int(CNT.get((a, s), 0))) == "solid" for a in angs for s in cols)

    maxtws = summ.get("tws_range", [None, None])[1]
    gaps = []
    up_empty = empty_in([40, 50], COLS)
    gaps.append({"key": "upwind", "title": "Upwind / close-hauled", "detail": "40\u201355\u00b0 \u00b7 every wind speed",
                 "empty": up_empty, "status": "No data" if not has_any([40, 50], COLS) else ("Thin" if not any_solid([40, 50], COLS) else "Solid"),
                 "tip": "Beat for 15+ min at 40\u201355\u00b0 TWA"})
    fr = [60, 70, 80, 90, 100, 110, 120, 130, 140, 150]
    gaps.append({"key": "fresh", "title": "Fresh reaching", "detail": "17 kt+ at 60\u2013150\u00b0" + (" \u00b7 none above %d kt" % int(maxtws) if maxtws else ""),
                 "empty": empty_in(fr, [18, 20]), "status": "No data" if not has_any(fr, [18, 20]) else ("Thin" if not any_solid(fr, [18, 20]) else "Solid"),
                 "tip": "log any 17 kt+ reach"})
    gaps.append({"key": "light", "title": "Light air", "detail": "under 6 kt none \u00b7 6\u20138 kt " + ("thin" if not any_solid(ROWS, [6]) else "partly filled"),
                 "empty": empty_in(ROWS, [6]), "status": "No data" if not has_any(ROWS, [6]) else ("Thin" if not any_solid(ROWS, [6]) else "Solid"),
                 "tip": "sail in under 8 kt when you can"})
    gaps.append({"key": "closereach", "title": "Close reach", "detail": "60\u201370\u00b0 \u00b7 most wind speeds",
                 "empty": empty_in([60, 70], COLS), "status": "No data" if not has_any([60, 70], COLS) else ("Thin" if not any_solid([60, 70], COLS) else "Solid"),
                 "tip": "hold 60\u201370\u00b0 for 15+ min"})
    gaps = [g for g in gaps if g["status"] != "Solid"]
    order = {"No data": 0, "Thin": 1}
    gaps.sort(key=lambda g: order.get(g["status"], 2))
    top = [g for g in gaps if g["status"] == "No data"][:2] or gaps[:2]
    if len(top) >= 2:
        tip = top[0]["tip"] + ", and " + top[1]["tip"] + ". Those two fill the most empty cells."
    elif top:
        tip = top[0]["tip"][0].upper() + top[0]["tip"][1:] + "."
    else:
        tip = "Every cell has some data. Keep sailing to firm up the thin ones."
    tip = tip[0].upper() + tip[1:]
    if any(g["key"] == "light" for g in gaps) and len(top) >= 2 and all(g["key"] != "light" for g in top):
        tip += " Light air under 6 kt is also empty."

    days = sorted((summ.get("days") or {}).keys())
    kept = summ.get("kept") or sum(int(v) for v in CNT.values())

    def mdy(d):
        try:
            import datetime as _dt
            x = _dt.date.fromisoformat(d)
            return x.strftime("%b ") + str(x.day)
        except Exception:
            return d

    span = (mdy(days[0]) + "\u2013" + (str(int(days[-1][-2:])) if days[0][:7] == days[-1][:7] else mdy(days[-1]))) if days else None
    no_data_under = None
    for a in ROWS:
        if any(_conf(int(CNT.get((a, s), 0))) != "none" for s in COLS):
            no_data_under = a
            break
    return {
        "available": True,
        "rows": ROWS, "cols": COLS,
        "thresholds": {"solid_min": SOLID, "thin_min": THIN},
        "cells": cells,
        "curves": curves,
        "vmg": vmg,
        "points_of_sail": pos,
        "gaps": gaps,
        "next_tip": tip,
        "coverage": {"solid": nsolid, "thin": nthin, "empty": ntot - nsolid - nthin, "total": ntot,
                     "filled_pct": int(round(100.0 * (nsolid + nthin) / ntot)) if ntot else 0,
                     "sail_minutes": int(kept), "sail_hours": round(kept / 60.0, 1),
                     "days": len(days), "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
                     "span": span, "no_data_under_twa": no_data_under,
                     "wedge_to_twa": (55 if (no_data_under is None or no_data_under >= 60) else None),
                     "tws_range": summ.get("tws_range"), "twa_range": summ.get("twa_range")},
        "overall": {"ratio88": summ.get("overall_ratio88_median"), "ratio100": summ.get("overall_ratio100_median"),
                    "ratio88_iqr": summ.get("overall_ratio88_iqr"), "tack": summ.get("tack")},
        "recorded_adjustment": summ.get("stw_adjustment"),
        "baseline": {"name": "example catamaran", "source": "Official example catamaran factory polar PDF (polaire_example catamaran.pdf)", "factory_pct": 100, "planning_pct": 88,
                     "planning_note": "88% copy used by PredictWind for routing"},
    }


def _sk(path):
    try:
        with urllib.request.urlopen(SK + path, timeout=2) as r:
            j = json.loads(r.read().decode())
        return j.get("value"), j.get("timestamp")
    except Exception:
        return None, None


def _fresh(ts, max_s=60):
    if not ts:
        return False
    try:
        from datetime import datetime, timezone
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - d).total_seconds() <= max_s
    except Exception:
        return False


def _live_ctx(live_data, st):
    now = time.time()
    if _live["data"] is not None and now - _live["t"] < 5:
        return _live["data"]
    mode = None
    engines = None
    try:
        ld = live_data or {}
        m = ld.get("mode") or (ld.get("data") or {}).get("mode") or {}
        mode = m.get("detected")
        engines = m.get("engines_running")
    except Exception:
        pass
    out = {"mode": mode, "at_anchor": mode != "underway", "sailing": False, "motoring": bool(mode == "underway" and engines)}
    if mode == "underway":
        tws, tt = _sk("environment/wind/speedTrue")
        twa, ta = _sk("environment/wind/angleTrueWater")
        if tws is None or not _fresh(tt):
            tws, tt = _sk("environment/wind/speedOverGround")
        if twa is None or not _fresh(ta):
            twa, ta = _sk("environment/wind/angleTrueGround")
        stw, ts = _sk("navigation/speedThroughWater")
        ok = all(v is not None for v in (tws, twa, stw)) and _fresh(tt) and _fresh(ta) and _fresh(ts)
        if ok:
            tws_kn = float(tws) * MS_TO_KN
            twa_deg = abs(math.degrees(float(twa)))
            if twa_deg > 180:
                twa_deg = 360 - twa_deg
            stw_kn = float(stw) * MS_TO_KN
            BT88, B88 = _load(FILES["b88"])
            BA88 = sorted(set(a for a, _ in B88))
            tgt = _interp(B88, BT88, BA88, twa_deg, tws_kn)
            # BOAT DASHBOARD recorded median in the nearest cell, when it has data
            ca = int(min(180, max(40, round(twa_deg / 10.0) * 10)))
            cs = int(min(20, max(6, round(tws_kn / 2.0) * 2)))
            cell = next((c for c in st["cells"] if c["twa"] == ca and c["tws"] == cs), None)
            out.update({"sailing": not engines, "tws_kn": round(tws_kn, 1), "twa_deg": round(twa_deg),
                        "tack": ("port" if float(twa) < 0 else "starboard"), "stw_kn": round(stw_kn, 2),
                        "target_kn": _r(tgt), "pct_of_polar": int(round(100 * stw_kn / tgt)) if tgt else None,
                        "boat_cell_kn": cell["med"] if cell else None, "cell": [ca, cs]})
        else:
            out["note"] = "Live wind or boat speed not available"
    _live["data"] = out
    _live["t"] = now
    return out


def polars_payload(live_data=None):
    with _lock:
        sig = _sig()
        if _static["data"] is None or _static["sig"] != sig:
            try:
                _static["data"] = _build_static()
            except Exception as e:
                _static["data"] = {"available": False, "error": type(e).__name__ + ": " + str(e)[:200]}
            _static["sig"] = sig
        st = _static["data"]
    out = dict(st)
    if st.get("available"):
        try:
            out["live"] = _live_ctx(live_data, st)
        except Exception as e:
            out["live"] = {"at_anchor": True, "sailing": False, "error": type(e).__name__}
    return out


def polars_body(live_data_fn=None):
    """JSON bytes cached 5 s (static part is cached until source files change)."""
    now = time.time()
    if _resp["body"] is not None and now - _resp["t"] < 5:
        return _resp["body"]
    ld = None
    if live_data_fn is not None:
        try:
            ld = live_data_fn()
        except Exception:
            ld = None
    body = json.dumps(polars_payload(ld), separators=(",", ":")).encode()
    _resp["body"] = body
    _resp["t"] = now
    return body


if __name__ == "__main__":
    p = polars_payload({"mode": {"detected": "anchor"}})
    print(json.dumps({k: p[k] for k in ("coverage", "overall", "points_of_sail", "next_tip")}, indent=1))
    print(json.dumps(p["vmg"]["12"]), len(json.dumps(p)))
