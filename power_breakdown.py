"""Per-load battery consumption breakdown for the Power Day/Night detail views.

Computed on demand when a detail view opens, then cached. Standard library only.
Reads power, refrigeration-hour, Starlink, vebus and watermaker logs. The only
write is its own day cache under the app state directory. Never commands equipment.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import power_ext

ET = ZoneInfo("America/Nassau")
FRIDGE_A = 4.3
FREEZER_A = 4.4
CHEST_A = 2.7
WM_A = 10.7
INV_LOSS = 1.20
STARLINK_MAX_GAP_S = 10.0
AC_IDLE_W = 80.0
AC_COOK_W = 300.0
AC_GAP_S = 90.0
OVEN_GAP_S = 12 * 60
CACHE_TTL_S = 60.0
LABELS = ("induction", "oven", "water_heater", "everything_else")
LABEL_NAME = {
    "induction": "Induction cooking",
    "oven": "Oven",
    "water_heater": "Water heater",
    "everything_else": "Everything else",
}
CATS = (
    ("fridge", "Fridge", True),
    ("main_freezer", "Main freezer", True),
    ("chest_freezer", "Chest freezer", True),
    ("starlink", "Starlink", True),
    ("watermaker", "Watermaker", True),
    ("induction", "Induction cooking", True),
    ("oven", "Oven", True),
    ("water_heater", "Water heater", True),
    ("everything_else", "Everything else", False),
)

_lock = threading.Lock()
_cache = {"key": None, "t": 0.0, "data": None}
_bg = {"running": False}
_charge = {"t": 0.0, "end": None, "src": None}
_sl_days = {}
_ac_days = {}


def _home():
    return os.environ.get("BOAT_HOME") or os.path.expanduser("~")


def _app_dir():
    return os.environ.get("BOAT_APP_DIR") or os.path.dirname(os.path.abspath(__file__))


def _state_dir():
    return os.environ.get("BOAT_BREAKDOWN_STATE") or os.path.join(_app_dir(), "state")


def _power_dir():
    return os.environ.get("BOAT_POWER_DIR") or os.path.join(_home(), "power")


def _starlink_dir():
    return os.environ.get("BOAT_STARLINK_DIR") or os.path.join(_home(), "starlink-log")


def _vebus_dir():
    return os.environ.get("BOAT_VEBUS_DIR") or os.path.join(_home(), "vebus-watch")


def _f(x):
    try:
        if x is None or x == "":
            return None
        v = float(x)
        return None if math.isnan(v) else v
    except Exception:
        return None


def _open(path):
    return gzip.open(path, "rt", newline="") if path.endswith(".gz") else open(path, newline="")


def _parse_utc(s):
    try:
        s = (s or "").strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _parse_et_naive(s):
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
    except Exception:
        return None


def _is_day(dt):
    h = dt.astimezone(ET).hour
    return 7 <= h < 22


def _part_of(dt):
    return "day" if _is_day(dt) else "night"


def _fmt_when(dt):
    t = dt.astimezone(ET)
    h = t.hour % 12 or 12
    return "%s %s %d, %d:%02d %s ET" % (
        t.strftime("%a"), t.strftime("%b"), t.day, h, t.minute, "AM" if t.hour < 12 else "PM"
    )


def _fmt_clock(dt):
    t = dt.astimezone(ET)
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def _days_et(a, b):
    d = a.astimezone(ET).date()
    end = b.astimezone(ET).date()
    out = []
    while d <= end:
        out.append(d)
        d += timedelta(days=1)
    return out


def _mtime_sig(paths):
    sig = []
    for p in paths:
        try:
            st = os.stat(p)
            sig.append((p, int(st.st_mtime), st.st_size))
        except OSError:
            sig.append((p, 0, 0))
    return tuple(sig)


def _read_json(path, default=None):
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return default


def _with_power_home(fn):
    old_h = power_ext.H
    power_ext.H = _power_dir_parent()
    try:
        return fn()
    finally:
        power_ext.H = old_h


def _last_charge_end(now):
    """End of the most recent finished generator charge."""
    if _charge["end"] is not None and time.time() - _charge["t"] < CACHE_TTL_S:
        return _charge["end"], _charge["src"]
    end, src = _last_charge_end_compute(now)
    _charge.update(t=time.time(), end=end, src=src)
    return end, src


def _page_last_stop():
    """Reuse the Power page's already computed last charge, when it is in memory."""
    try:
        page = power_ext._cache.get("data") or {}
        stop = ((page.get("projection") or {}).get("last_run") or {}).get("stop_et")
        if not stop:
            return None
        dt = datetime.fromisoformat(stop)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ET)
        return dt
    except Exception:
        return None


def _last_charge_end_compute(now):
    """End of the most recent finished generator charge."""
    def _runs():
        rows = power_ext.load_rows(now - timedelta(days=16), now)
        return power_ext.charge_runs(rows)

    last = _page_last_stop()
    src = "power-page" if last is not None else "power"
    runs = []
    if last is None:
        try:
            runs = _with_power_home(_runs)
        except Exception:
            runs = []
    else:
        runs = []
    for r in runs:
        try:
            stop = datetime.fromisoformat(r["stop"])
        except Exception:
            continue
        if stop.tzinfo is None:
            stop = stop.replace(tzinfo=ET)
        if stop <= now and (last is None or stop > last):
            last = stop
    # Prefer a later vebus Bulk end when the stored run list is behind.
    vend = None
    for day in _days_et(now - timedelta(days=10), now):
        for rec in _vebus_day(day):
            if rec["state"] == "Bulk":
                vend = rec["t"]
    if vend is not None and vend <= now.astimezone(ET) and (last is None or vend > last.astimezone(ET) + timedelta(minutes=5)):
        return vend.astimezone(timezone.utc), "vebus"
    if last is not None:
        return last.astimezone(timezone.utc), src
    return (now - timedelta(days=3)).astimezone(timezone.utc), "fallback"


def _hour_overlap(hour_start, a, b):
    hs = hour_start
    he = hour_start + timedelta(hours=1)
    s = max(hs, a)
    e = min(he, b)
    if e <= s:
        return 0.0, None
    share = (e - s).total_seconds() / 3600.0
    # Assign the hour to day or night by the hour's own start, matching the mockup method.
    return share, _part_of(hs)


def _refrig(a, b):
    out = {
        "day": {"fridge": 0.0, "main_freezer": 0.0, "chest_freezer": 0.0},
        "night": {"fridge": 0.0, "main_freezer": 0.0, "chest_freezer": 0.0},
        "ok": {"fridge": False, "main_freezer": False, "chest_freezer": False},
        "notes": [],
    }
    state = _state_dir()
    fridge = _read_json(os.path.join(state, "fridge_hours.json"), {}) or {}
    freezer = _read_json(os.path.join(state, "freezer_hours.json"), {}) or {}
    fh = fridge.get("hours") if isinstance(fridge, dict) else None
    zh = freezer.get("hours") if isinstance(freezer, dict) else None

    def add_fridge():
        if not isinstance(fh, dict):
            out["notes"].append("Fridge run hours unavailable")
            return
        on = {"day": 0.0, "night": 0.0}
        cov = span = 0.0
        for key, val in fh.items():
            if not isinstance(val, (list, tuple)) or len(val) < 2 or val[0] is None:
                continue
            t = _parse_utc(key.replace("Z", "+00:00") if key.endswith("Z") else key)
            if t is None:
                try:
                    t = datetime.strptime(key, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
                except Exception:
                    continue
            share, part = _hour_overlap(t, a, b)
            if not share:
                continue
            valid = float(val[1] or 0.0)
            on[part] += float(val[0]) * share
            cov += valid * share
            span += share * 60.0
        if cov <= 0:
            out["notes"].append("Fridge run hours unavailable")
            return
        scale = span / cov if cov else 1.0
        for part in ("day", "night"):
            out[part]["fridge"] = on[part] * scale / 60.0 * FRIDGE_A
        out["ok"]["fridge"] = True

    def add_freezer():
        if not isinstance(zh, dict):
            out["notes"].append("Freezer run hours unavailable")
            return
        got_f = got_c = False
        acc = {
            "main_freezer": {"day": 0.0, "night": 0.0, "cov": 0.0, "span": 0.0},
            "chest_freezer": {"day": 0.0, "night": 0.0, "cov": 0.0, "span": 0.0},
        }
        for key, val in zh.items():
            if not isinstance(val, (list, tuple)) or len(val) < 4:
                continue
            t = _parse_utc(key.replace("Z", "+00:00") if str(key).endswith("Z") else key)
            if t is None:
                try:
                    t = datetime.strptime(key, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
                except Exception:
                    continue
            share, part = _hour_overlap(t, a, b)
            if not share:
                continue
            # [freezer duty fraction, freezer sample count, chest duty fraction, chest sample count]
            if val[0] is not None and val[1]:
                duty = max(0.0, min(1.0, float(val[0])))
                n = float(val[1])
                acc["main_freezer"][part] += duty * n * share
                acc["main_freezer"]["cov"] += n * share
                acc["main_freezer"]["span"] += share * 60.0
                got_f = True
            if val[2] is not None and val[3]:
                duty = max(0.0, min(1.0, float(val[2])))
                n = float(val[3])
                acc["chest_freezer"][part] += duty * n * share
                acc["chest_freezer"]["cov"] += n * share
                acc["chest_freezer"]["span"] += share * 60.0
                got_c = True
        if got_f and acc["main_freezer"]["cov"] > 0:
            scale = acc["main_freezer"]["span"] / acc["main_freezer"]["cov"]
            for part in ("day", "night"):
                out[part]["main_freezer"] = acc["main_freezer"][part] * scale / 60.0 * FREEZER_A
            out["ok"]["main_freezer"] = True
        else:
            out["notes"].append("Main freezer run hours unavailable")
        if got_c and acc["chest_freezer"]["cov"] > 0:
            scale = acc["chest_freezer"]["span"] / acc["chest_freezer"]["cov"]
            for part in ("day", "night"):
                out[part]["chest_freezer"] = acc["chest_freezer"][part] * scale / 60.0 * CHEST_A
            out["ok"]["chest_freezer"] = True
        else:
            out["notes"].append("Chest freezer run hours unavailable")

    add_fridge()
    add_freezer()
    return out


def _house(a, b):
    rows = _with_power_home(lambda: power_ext.load_rows(a, b))
    tot = {"day": 0.0, "night": 0.0}
    hours = {"day": 0.0, "night": 0.0}
    wm = {"day": 0.0, "night": 0.0}
    volts = []
    missing = not rows
    for i, r in enumerate(rows):
        dt = power_ext._dt_h(rows, i)
        part = _part_of(r.t)
        tot[part] += power_ext._cons_a(r) * dt
        hours[part] += dt
        if r.wm_state == "running":
            wm[part] += WM_A * dt
        if r.batt_v:
            volts.append(r.batt_v)
    vmed = sorted(volts)[len(volts) // 2] if volts else 13.1
    return {
        "ah": tot,
        "hours": hours,
        "wm_ah": wm,
        "v": vmed,
        "rows": rows,
        "missing": missing,
    }


def _power_dir_parent():
    # power_ext reads H + "/power/..."
    p = _power_dir()
    if os.path.basename(p.rstrip("/")) == "power":
        return os.path.dirname(p.rstrip("/"))
    return _home()


def _starlink_day(day):
    path = os.path.join(_starlink_dir(), "hist-%s.csv" % day.isoformat())
    if not os.path.exists(path):
        gz = path + ".gz"
        path = gz if os.path.exists(gz) else None
    if not path:
        return []
    try:
        st = os.stat(path)
    except OSError:
        return []
    hit = _sl_days.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    samples = []
    try:
        with _open(path) as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None) or []
            try:
                iu, iw = hdr.index("utc"), hdr.index("power_w")
            except ValueError:
                return []
            for row in rd:
                if len(row) <= max(iu, iw):
                    continue
                t = _parse_utc(row[iu])
                w = _f(row[iw])
                if t is None or w is None:
                    continue
                samples.append((t, w))
    except Exception:
        return hit[2] if hit else []
    _sl_days[path] = (st.st_mtime, st.st_size, samples)
    return samples


def _starlink(a, b, fallback_v):
    wh = {"day": 0.0, "night": 0.0}
    cover = 0.0
    n = 0
    samples = []
    for day in _days_et(a - timedelta(hours=5), b + timedelta(hours=5)):
        samples.extend(_starlink_day(day))
    samples.sort()
    for i, (t, w) in enumerate(samples):
        if t < a or t >= b:
            continue
        if i + 1 < len(samples):
            sec = (samples[i + 1][0] - t).total_seconds()
        else:
            sec = 1.0
        sec = min(max(sec, 0.0), STARLINK_MAX_GAP_S)
        part = _part_of(t)
        wh[part] += w * sec / 3600.0
        cover += sec
        n += 1
    span = max((b - a).total_seconds(), 1.0)
    v = fallback_v or 13.1
    return {
        "ah": {k: wh[k] / v for k in wh},
        "cover": cover / span,
        "ok": n > 0,
        "n": n,
    }


_vebus_cache = {}


def _vebus_day(day):
    path = os.path.join(_vebus_dir(), day.isoformat() + ".csv")
    if not os.path.exists(path):
        gz = path + ".gz"
        path = gz if os.path.exists(gz) else None
    if not path:
        return []
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return []
    hit = _vebus_cache.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    rows = []
    try:
        with _open(path) as fh:
            for row in csv.DictReader(fh):
                t = _parse_et_naive(row.get("time_et") or "")
                if t is None:
                    continue
                rows.append({
                    "t": t,
                    "state": (row.get("vebus_state_name") or "").strip(),
                    "w": _f(row.get("ac_out_w")),
                    "v": _f(row.get("batt_v")),
                    "kind": row.get("kind") or "",
                })
    except Exception:
        return []
    rows.sort(key=lambda r: r["t"])
    # Keep the last sample of each timestamp.
    dedup = []
    for r in rows:
        if dedup and dedup[-1]["t"] == r["t"]:
            dedup[-1] = r
        else:
            dedup.append(r)
    _vebus_cache[path] = (mt, dedup)
    return dedup


def _vebus_range(a, b):
    rows = []
    start = (a - timedelta(hours=2)).astimezone(ET)
    end = (b + timedelta(hours=1)).astimezone(ET)
    for day in _days_et(start, end):
        rows.extend(_vebus_day(day))
    rows.sort(key=lambda r: r["t"])
    return rows


def _session_id(t0):
    return t0.astimezone(ET).strftime("%Y-%m-%dT%H:%M:%S")


def _median(vals):
    if not vals:
        return None
    s = sorted(vals)
    return s[len(s) // 2]


def _std(vals):
    if len(vals) < 2:
        return 0.0
    m = sum(vals) / len(vals)
    return math.sqrt(sum((x - m) ** 2 for x in vals) / len(vals))


def _features(pts):
    ws = [p[1] for p in pts]
    t0, t1 = pts[0][0], pts[-1][0]
    dur_min = max((t1 - t0).total_seconds() / 60.0, 0.0)
    steps = sum(1 for a, b in zip(ws, ws[1:]) if abs(b - a) >= 150)
    hi = sum(1 for w in ws if w >= 1300)
    mid = sum(1 for w in ws if 700 <= w < 1300)
    lo = sum(1 for w in ws if 350 <= w < 700)
    bursts = 1
    for a, b in zip(pts, pts[1:]):
        if (b[0] - a[0]).total_seconds() > AC_GAP_S:
            bursts += 1
    return {
        "n": len(ws),
        "min": min(ws),
        "max": max(ws),
        "med": _median(ws),
        "avg": sum(ws) / len(ws),
        "std": _std(ws),
        "dur_min": dur_min,
        "steps": steps,
        "bursts": bursts,
        "hi_frac": hi / len(ws),
        "mid_frac": mid / len(ws),
        "lo_frac": lo / len(ws),
        "hour": t0.astimezone(ET).hour,
    }


def _classify_auto(feat):
    """Best-effort battery inverter label. Never returns water_heater.

    Empava EMPV-13EC09: power mode is 18 steady levels, 100-1800 W in 100 W steps,
    default 900 W. Output is continuous from 300 W up. Only 100 W and 200 W pulse.
    Two burners share 1800 W. A steady plateau is normal induction, not the oven.
    """
    dur = feat["dur_min"]
    med = feat["med"] or 0
    mx = feat["max"] or 0
    bursts = feat.get("bursts") or 1
    # Oven / air fryer: elements cycle on and off. Shorter sessions count.
    # Broil, warm and dehydrate can draw less than the 1800 W rating.
    if bursts >= 3 and mx >= 700 and dur >= 8:
        return "oven"
    if bursts >= 2 and mx >= 1200 and dur >= 8:
        return "oven"
    # Induction: any steady cooktop level from 300 W to the 1800 W shared max.
    # Level changes and pulsing are not required.
    if 280 <= med <= 1850 and dur >= 2:
        return "induction"
    # Low pulse modes (100 W / 200 W) can sit under 300 W, but only for a short cook.
    # A long ~160 W plateau is ordinary inverter load, not the cooktop.
    if 80 <= med <= 280 and mx <= 400 and 3 <= dur <= 20:
        return "induction"
    return "everything_else"


def _power_ac_day(day):
    path = os.path.join(_power_dir(), day.isoformat() + ".csv")
    if not os.path.exists(path):
        gz = path + ".gz"
        path = gz if os.path.exists(gz) else None
    if not path:
        return []
    try:
        st = os.stat(path)
    except OSError:
        return []
    hit = _ac_days.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    rows = []
    try:
        with _open(path) as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None) or []
            ix = {k: i for i, k in enumerate(hdr)}
            if "time_utc" not in ix or "ac0_total_w" not in ix:
                _ac_days[path] = (st.st_mtime, st.st_size, [])
                return []
            it, iw = ix["time_utc"], ix["ac0_total_w"]
            ib, ia, iv = ix.get("batt_a"), ix.get("ac1_total_w"), ix.get("batt_v")
            for row in rd:
                if len(row) <= max(it, iw):
                    continue
                t = _parse_utc(row[it])
                w = _f(row[iw])
                if t is None or w is None:
                    continue
                batt_a = _f(row[ib]) if ib is not None and ib < len(row) else None
                ac1 = (_f(row[ia]) if ia is not None and ia < len(row) else None) or 0.0
                if ac1 > 1000 and (batt_a or 0) > 50:
                    continue
                if batt_a is not None and batt_a > 20:
                    continue
                rows.append({
                    "t": t.astimezone(ET),
                    "state": "Inverting",
                    "w": w,
                    "v": _f(row[iv]) if iv is not None and iv < len(row) else None,
                    "kind": "power5s",
                })
    except Exception:
        return hit[2] if hit else []
    _ac_days[path] = (st.st_mtime, st.st_size, rows)
    return rows


def _power_ac_samples(a, b):
    """5 s AC output from the power log (ac0_total_w), battery-powered only."""
    out = []
    start = a.astimezone(timezone.utc) - timedelta(minutes=2)
    end = b.astimezone(timezone.utc) + timedelta(minutes=2)
    day = start.date()
    last = end.date()
    while day <= last:
        for rec in _power_ac_day(day):
            t = rec["t"].astimezone(timezone.utc)
            if start <= t <= end:
                out.append(rec)
        day += timedelta(days=1)
    out.sort(key=lambda r: r["t"])
    return out


def oven_cycle_label(samples):
    """Return 'oven' when 5 s AC shows heating-element cycling.

    Cosori CS130-AO cycles in every mode. Preheat is a few minutes near 1670 W,
    then the elements switch on and off. Broil, warm and dehydrate can sit lower.
    An overlapping steady load raises both the on and off levels.
    samples: list of (aware datetime, watts).
    """
    if len(samples) < 36:
        return None
    ws = [w for _, w in samples if w is not None]
    if len(ws) < 36:
        return None
    hi = sorted(ws)[int(0.85 * (len(ws) - 1))]
    lo = sorted(ws)[int(0.20 * (len(ws) - 1))]
    if hi < 700:
        return None
    # Off level may be idle or an overlapping load.
    if hi - lo < 500:
        return None
    thresh = lo + 0.55 * (hi - lo)
    runs = []
    on = False
    start = None
    for t, w in samples:
        hot = w is not None and w >= thresh
        if hot and not on:
            on = True
            start = t
        elif on and not hot:
            runs.append((start, t))
            on = False
    if on and start is not None:
        runs.append((start, samples[-1][0]))
    # Keep element-on runs of at least 20 s.
    runs = [r for r in runs if (r[1] - r[0]).total_seconds() >= 20]
    if len(runs) < 3:
        return None
    span = (samples[-1][0] - samples[0][0]).total_seconds()
    if span < 8 * 60:
        return None
    # Gaps between on-runs should look like element-off, not one steady cook.
    gaps = [(runs[i][0] - runs[i - 1][1]).total_seconds() for i in range(1, len(runs))]
    good_gaps = [g for g in gaps if 15 <= g <= 8 * 60]
    if len(good_gaps) < 2:
        return None
    return "oven"


def _battery_sessions(a, b):
    power_rows = _power_ac_samples(a, b)
    # Prefer the 5 s power log when it actually carries AC output.
    use_power = sum(1 for r in power_rows if (r["w"] or 0) >= AC_IDLE_W) >= 12
    rows = power_rows if use_power else _vebus_range(a, b)
    sample_s = 5.0 if use_power else 60.0
    # Oven off periods can last a few minutes; keep those inside one 5 s session.
    gap_s = 240.0 if use_power else AC_GAP_S
    sessions = []
    cur = None

    def _flush():
        nonlocal cur
        if cur:
            sessions.append(cur)
            cur = None

    for r in rows:
        w = r["w"]
        cooking = r["state"] == "Inverting" and w is not None and w >= AC_COOK_W
        low = r["state"] == "Inverting" and w is not None and AC_IDLE_W <= w < AC_COOK_W
        if cooking or low:
            kind = "cook" if cooking else "low"
            if cur is None:
                cur = {"t0": r["t"], "t1": r["t"], "pts": [(r["t"], w, r["v"])], "kind": kind}
            elif cur["kind"] == kind and (r["t"] - cur["t1"]).total_seconds() <= gap_s:
                cur["t1"] = r["t"]
                cur["pts"].append((r["t"], w, r["v"]))
            else:
                _flush()
                cur = {"t0": r["t"], "t1": r["t"], "pts": [(r["t"], w, r["v"])], "kind": kind}
        elif cur and (r["t"] - cur["t1"]).total_seconds() > gap_s:
            _flush()
    _flush()
    # Join oven-like high bursts separated by a short off gap into one session.
    merged = []
    for s in sessions:
        if (merged and s.get("kind") == "cook" and merged[-1].get("kind") == "cook"
                and (s["t0"] - merged[-1]["t1"]).total_seconds() <= OVEN_GAP_S):
            prev_med = _median([p[1] for p in merged[-1]["pts"]]) or 0
            this_med = _median([p[1] for p in s["pts"]]) or 0
            if prev_med >= 1200 and this_med >= 1200:
                merged[-1]["t1"] = s["t1"]
                merged[-1]["pts"].extend(s["pts"])
                continue
        merged.append(s)
    sessions = merged

    built = []
    for s in sessions:
        # Keep sessions that overlap the requested window.
        if s["t1"] < a.astimezone(ET) or s["t0"] >= b.astimezone(ET):
            continue
        feat = _features(s["pts"])
        sid = _session_id(s["t0"])
        built.append({"id": sid, "t0": s["t0"], "t1": s["t1"], "pts": s["pts"], "feat": feat})

    out = []
    ah = {
        "day": {"induction": 0.0, "oven": 0.0, "water_heater": 0.0, "everything_else": 0.0},
        "night": {"induction": 0.0, "oven": 0.0, "water_heater": 0.0, "everything_else": 0.0},
    }
    for s in built:
        feat = s["feat"]
        cyc = oven_cycle_label([(p[0], p[1]) for p in s["pts"]]) if use_power else None
        label = cyc or _classify_auto(feat)
        source = "auto"
        # Energy from battery: integrate W / V * 1.2, split at day/night and window edges.
        e_ah = {"day": 0.0, "night": 0.0}
        other_ah = {"day": 0.0, "night": 0.0}
        pts = s["pts"]
        off_w = 0.0
        if label == "oven" and pts:
            ws = sorted(p[1] for p in pts)
            lo = ws[0]
            hi = ws[int(0.85 * (len(ws) - 1))]
            # Split an overlapping steady load only when the off level is actually in the samples.
            if hi - lo >= 500 and lo >= 80:
                off_w = ws[int(0.20 * (len(ws) - 1))]
        for i, (t, w, v) in enumerate(pts):
            # Hold each sample only for its own interval, not across an element-off gap.
            t1 = t + timedelta(seconds=sample_s)
            if i + 1 < len(pts):
                t1 = min(t1, pts[i + 1][0])
            # Clip to [a, b)
            s0 = max(t, a.astimezone(ET))
            s1 = min(t1, b.astimezone(ET))
            if s1 <= s0:
                continue
            volt = v if v and v > 10 else 13.1
            oven_w = w
            rest_w = 0.0
            if label == "oven" and off_w:
                rest_w = min(w, off_w)
                oven_w = max(0.0, w - rest_w)
            # Walk hour boundaries so day/night split is exact.
            cur = s0
            while cur < s1:
                nxt = min(s1, cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
                part = _part_of(cur)
                dt_h = (nxt - cur).total_seconds() / 3600.0
                e_ah[part] += (oven_w / volt) * INV_LOSS * dt_h
                other_ah[part] += (rest_w / volt) * INV_LOSS * dt_h
                cur = nxt
        for part in ("day", "night"):
            ah[part][label] += e_ah[part]
            ah[part]["everything_else"] += other_ah[part]
        out.append({
            "id": s["id"],
            "start_et": _fmt_when(s["t0"]),
            "start_clock": _fmt_clock(s["t0"]),
            "end_clock": _fmt_clock(s["t1"]),
            "day": s["t0"].astimezone(ET).strftime("%a %b %-d") if hasattr(s["t0"], "strftime") else "",
            "typical_w": None if feat["med"] is None else round(feat["med"]),
            "ah": round(e_ah["day"] + e_ah["night"] + other_ah["day"] + other_ah["night"], 2),
            "ah_day": round(e_ah["day"] + other_ah["day"], 2),
            "ah_night": round(e_ah["night"] + other_ah["night"], 2),
            "label": label,
            "label_name": LABEL_NAME[label],
            "source": source,
            "part": "day" if e_ah["day"] >= e_ah["night"] else "night",
        })
    return out, ah, bool(rows)


def _minute_medians(samples):
    buckets = {}
    for t, w in samples:
        k = t.replace(second=0, microsecond=0)
        buckets.setdefault(k, []).append(w)
    out = []
    for k in sorted(buckets):
        out.append((k, _median(buckets[k])))
    return out


def detect_generator_water_heater(samples):
    """Conservative water-heater detect on generator AC output.

    Looks for one steady rise of about 700-850 W that lasts at least 10 minutes.
    Returns None when nothing clear is found.
    samples: list of (aware datetime, watts) during a generator run.
    """
    mins = [(t, w) for t, w in _minute_medians(samples) if w is not None and w >= 400]
    if len(mins) < 12:
        return None
    best = None
    i = 0
    while i < len(mins) - 10:
        # Baseline: median of the previous 6 minutes, if they are steady.
        if i < 6:
            i += 1
            continue
        base_vals = [mins[j][1] for j in range(i - 6, i)]
        if max(base_vals) - min(base_vals) > 80:
            i += 1
            continue
        base = _median(base_vals)
        # Candidate plateau starts here.
        j = i
        while j < len(mins) and 680 <= (mins[j][1] - base) <= 900:
            j += 1
        dur = j - i
        if dur >= 10:
            plat = [mins[k][1] for k in range(i, j)]
            if max(plat) - min(plat) <= 70:
                extra = _median(plat) - base
                if 700 <= extra <= 860:
                    # Include later cycles of the same step after the first heat.
                    kwh = extra * dur / 60.0 / 1000.0
                    t0, t1 = mins[i][0], mins[j - 1][0] + timedelta(minutes=1)
                    # Look ahead for thermostat cycles: same step, shorter ok.
                    c = j
                    while c < len(mins):
                        # gap back at baseline
                        if abs(mins[c][1] - base) <= 80:
                            c += 1
                            continue
                        d = c
                        while d < len(mins) and 680 <= (mins[d][1] - base) <= 900:
                            d += 1
                        if d - c >= 3:
                            plat2 = [mins[k][1] for k in range(c, d)]
                            if max(plat2) - min(plat2) <= 70:
                                extra2 = _median(plat2) - base
                                kwh += extra2 * (d - c) / 60.0 / 1000.0
                                t1 = mins[d - 1][0] + timedelta(minutes=1)
                                c = d
                                continue
                        break
                    cand = {
                        "start": t0,
                        "end": t1,
                        "minutes": max(1, int(round((t1 - t0).total_seconds() / 60.0))),
                        "kwh": round(kwh, 2),
                        "extra_w": round(extra),
                    }
                    if best is None or cand["kwh"] > best["kwh"]:
                        best = cand
                    i = max(j, i + 1)
                    continue
        i += 1
    return best


def _generator_water_heater(now):
    """Most recent generator run only. Hidden unless a clear heater step is found."""
    try:
        rows = _with_power_home(lambda: power_ext.load_rows(now - timedelta(days=16), now))
        runs = power_ext.charge_runs(rows)
    except Exception:
        runs = []
    last = None
    for r in runs:
        try:
            start = datetime.fromisoformat(r["start"])
            stop = datetime.fromisoformat(r["stop"])
        except Exception:
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=ET)
        if stop.tzinfo is None:
            stop = stop.replace(tzinfo=ET)
        if stop <= now and (last is None or stop > last[1]):
            last = (start, stop)
    # If vebus shows a later generator run, use that stretch.
    vend = vstart = None
    for day in _days_et(now - timedelta(days=10), now):
        for rec in _vebus_day(day):
            if rec["state"] == "Bulk":
                if vstart is None or (vend is not None and (rec["t"] - vend).total_seconds() > 180):
                    vstart = rec["t"]
                vend = rec["t"]
    if vend is not None and (last is None or vend > last[1].astimezone(ET) + timedelta(minutes=5)):
        last = (vstart, vend)
    if last is None:
        # Fallback to last Bulk stretch.
        bulk = []
        for day in _days_et(now - timedelta(days=10), now):
            for rec in _vebus_day(day):
                if rec["state"] == "Bulk" and rec["w"] is not None:
                    bulk.append((rec["t"], rec["w"]))
        if not bulk:
            return None
        # Take the last contiguous Bulk stretch.
        stretch = [bulk[-1]]
        for rec in reversed(bulk[:-1]):
            if (stretch[0][0] - rec[0]).total_seconds() <= 180:
                stretch.insert(0, rec)
            else:
                break
        hit = detect_generator_water_heater(stretch)
        if not hit:
            return None
        return {
            "start_et": _fmt_when(hit["start"]),
            "end_et": _fmt_clock(hit["end"]),
            "minutes": hit["minutes"],
            "kwh": hit["kwh"],
            "run_end_et": _fmt_when(stretch[-1][0]),
        }
    start, stop = last
    samples = []
    for rec in _vebus_range(start.astimezone(timezone.utc), stop.astimezone(timezone.utc)):
        if rec["state"] == "Bulk" and rec["w"] is not None and start <= rec["t"] <= stop + timedelta(minutes=2):
            samples.append((rec["t"], rec["w"]))
    hit = detect_generator_water_heater(samples)
    if not hit:
        return None
    return {
        "start_et": _fmt_when(hit["start"]),
        "end_et": _fmt_clock(hit["end"]),
        "minutes": hit["minutes"],
        "kwh": hit["kwh"],
        "run_end_et": _fmt_when(stop),
    }


def _slice_list(part_ah, total):
    known = 0.0
    items = []
    for key, name, est in CATS:
        if key == "everything_else":
            continue
        v = max(0.0, float(part_ah.get(key) or 0.0))
        known += v
        items.append((key, name, v, est))
    remainder = float(total) - known
    note = None
    if remainder < -0.5:
        note = "Estimated loads add up to more than the measured total, so Everything else is shown as 0 Ah."
        remainder = 0.0
    elif remainder < 0:
        remainder = 0.0
    items.append(("everything_else", "Everything else", remainder, False))
    # Drop empty estimated slices so the donut stays readable, but keep Everything else.
    # Largest share first; Everything else always last.
    shown = []
    rest = None
    for key, name, v, est in items:
        if key != "everything_else" and v < 0.05:
            continue
        row = {
            "key": key,
            "name": name,
            "ah": round(v, 1),
            "pct": 0 if total <= 0 else int(round(100.0 * v / total)),
            "est": est,
        }
        if key == "everything_else":
            rest = row
        else:
            shown.append(row)
    shown.sort(key=lambda s: (-s["ah"], s["name"]))
    if rest is not None:
        shown.append(rest)
    # Fix percent rounding so the shown slices add to 100 when total > 0.
    if total > 0 and shown:
        drift = 100 - sum(s["pct"] for s in shown)
        shown[-1]["pct"] = max(0, shown[-1]["pct"] + drift)
    return shown, note, remainder


def _source_paths(a, b):
    paths = [
        os.path.join(_state_dir(), "fridge_hours.json"),
        os.path.join(_state_dir(), "freezer_hours.json"),
    ]
    for day in _days_et(a - timedelta(days=1), b + timedelta(days=1)):
        paths.append(os.path.join(_power_dir(), day.isoformat() + ".csv"))
        paths.append(os.path.join(_starlink_dir(), "hist-%s.csv" % day.isoformat()))
        paths.append(os.path.join(_vebus_dir(), day.isoformat() + ".csv"))
    return paths


def build(now=None, use_cache=True):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    start, src = _last_charge_end(now)
    # Today's logs change every few seconds. A minute bucket is enough; day caches
    # already notice a changed completed file by mtime.
    key = (int(start.timestamp()), int(now.timestamp()) // 60)
    if use_cache:
        with _lock:
            if _cache["data"] is not None and _cache["key"] == key and time.time() - _cache["t"] < CACHE_TTL_S:
                return _cache["data"]
    house = _house(start, now)
    refrig = _refrig(start, now)
    star = _starlink(start, now, house["v"])
    sessions, ac_ah, vebus_ok = _battery_sessions(start, now)
    notes = list(refrig["notes"])
    if house["missing"]:
        notes.append("Power log unavailable for this period")
    if not star["ok"]:
        notes.append("Starlink power log unavailable")
    if not vebus_ok:
        notes.append("Inverter log unavailable")

    parts = {}
    for part in ("day", "night"):
        raw = {
            "fridge": refrig[part]["fridge"],
            "main_freezer": refrig[part]["main_freezer"],
            "chest_freezer": refrig[part]["chest_freezer"],
            "starlink": star["ah"][part],
            "watermaker": house["wm_ah"][part],
            "induction": ac_ah[part]["induction"],
            "oven": ac_ah[part]["oven"],
            "water_heater": ac_ah[part]["water_heater"],
        }
        total = house["ah"][part]
        slices, rem_note, rem = _slice_list(raw, total)
        if rem_note:
            notes.append(rem_note)
        hours = house["hours"][part]
        parts[part] = {
            "total_ah": round(total, 1),
            "hours": round(hours, 2),
            "avg_a": None if hours < 0.25 else round(total / hours, 1),
            "slices": slices,
            "window": "7 AM to 10 PM" if part == "day" else "10 PM to 7 AM",
        }

    wh = _generator_water_heater(now)
    data = {
        "ok": True,
        "period_start_et": _fmt_when(start),
        "period_end_et": _fmt_when(now),
        "period_source": src,
        "period_label": "Since generator charge ended %s, to %s" % (_fmt_when(start), _fmt_when(now)),
        "day": parts["day"],
        "night": parts["night"],
        "water_heater": wh,  # None when no use detected
        "notes": notes,
        "estimates": True,
        "voltage_v": round(house["v"], 2),
    }
    with _lock:
        _cache.update(key=key, t=time.time(), data=data)
    _save_last(data)
    return data


def _last_path():
    return os.path.join(_state_dir(), "power_breakdown_last.json")


def _save_last(data):
    path = _last_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh, separators=(",", ":"))
        os.replace(tmp, path)
    except Exception:
        pass


def _load_last():
    data = _read_json(_last_path(), None)
    return data if isinstance(data, dict) and data.get("day") else None


def _kick():
    with _lock:
        if _bg["running"]:
            return
        _bg["running"] = True

    def run():
        try:
            build(use_cache=False)
        except Exception:
            pass
        finally:
            with _lock:
                _bg["running"] = False

    threading.Thread(target=run, name="power-breakdown", daemon=True).start()


def response():
    """Return the last breakdown immediately. Refresh in the background when stale.

    A cold first call starts the work off the request thread and returns loading,
    so the detail view can wait without the 25 s browser abort.
    """
    with _lock:
        data = _cache["data"]
        age = time.time() - _cache["t"] if data is not None else None
    if data is None:
        data = _load_last()
        if data is not None:
            with _lock:
                if _cache["data"] is None:
                    _cache.update(key=None, t=0.0, data=data)
            age = CACHE_TTL_S
    if data is not None:
        if age is None or age >= CACHE_TTL_S:
            _kick()
        out = dict(data)
        out["loading"] = False
        return out
    _kick()
    return {"ok": True, "loading": True}


def classify_history(vebus_dir):
    """Label every battery inverter session in a vebus directory. For reports and tests."""
    old = os.environ.get("BOAT_VEBUS_DIR")
    os.environ["BOAT_VEBUS_DIR"] = vebus_dir
    try:
        # Wide window covering the supplied history.
        a = datetime(2026, 11, 28, tzinfo=ET).astimezone(timezone.utc)
        b = datetime(2026, 12, 31, tzinfo=ET).astimezone(timezone.utc)
        sessions, _ah, _ok = _battery_sessions(a, b)
        # Generator water heater by run.
        heaters = []
        days = []
        for name in sorted(os.listdir(vebus_dir)):
            if name.endswith(".csv"):
                days.append(name[:10])
        # Reconstruct Bulk stretches.
        rows = []
        for d in days:
            rows.extend(_vebus_day(datetime.strptime(d, "%Y-%m-%d").date()))
        stretch = []
        runs = []
        for r in rows:
            if r["state"] == "Bulk" and r["w"] is not None:
                if stretch and (r["t"] - stretch[-1][0]).total_seconds() > 180:
                    runs.append(stretch)
                    stretch = []
                stretch.append((r["t"], r["w"]))
            elif stretch:
                runs.append(stretch)
                stretch = []
        if stretch:
            runs.append(stretch)
        for run in runs:
            hit = detect_generator_water_heater(run)
            heaters.append({
                "run_start": _fmt_when(run[0][0]),
                "run_end": _fmt_when(run[-1][0]),
                "detected": bool(hit),
                "detail": None if not hit else {
                    "start_et": _fmt_when(hit["start"]),
                    "end_clock": _fmt_clock(hit["end"]),
                    "minutes": hit["minutes"],
                    "kwh": hit["kwh"],
                    "extra_w": hit["extra_w"],
                },
            })
        return {"sessions": sessions, "generator_water_heater": heaters}
    finally:
        if old is None:
            os.environ.pop("BOAT_VEBUS_DIR", None)
        else:
            os.environ["BOAT_VEBUS_DIR"] = old
