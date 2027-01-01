"""Power page data for the Boat dashboard app (read only).

Reads the Pi power logger (~/power/YYYY-MM-DD.csv[.gz]) and ~/sbs-reader/latest.json.
Never writes anything. Standard library only.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import bisect, csv, gzip, json, math, os, threading, time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

H = os.path.expanduser("~")
ET = ZoneInfo("America/Nassau")
BANK_AH = 1200.0
FLOOR = 25.0          # safe floor the watermaker scheduler uses
TARGET_SOC = 95.5
SUN_LAT, SUN_LON = float(_boat_config.get("BOAT_DEFAULT_LAT")), float(_boat_config.get("BOAT_DEFAULT_LON"))

# Generator charge scheme: every 3 days, evening as it cools, to 95.5% SOC.
# Comparisons use scheme runs only. Trials (Nov 26, 27, 30, Dec 2) don't count; Dec 11 is excluded.
SCHEME_RUNS = [
    {"id": "2026-12-05", "start": "2026-12-05T18:34:05-05:00", "stop": "2026-12-05T21:43:40-05:00"},
    {"id": "2026-12-08", "start": "2026-12-08T17:19:35-05:00", "stop": "2026-12-08T20:05:30-05:00"},
    {"id": "2026-12-14", "start": "2026-12-14T18:43:40-05:00", "stop": "2026-12-14T21:37:05-05:00"},
]
EXCLUDED_RUNS = [{"id": "2026-12-11", "start": "2026-12-11T17:51:40-05:00", "stop": "2026-12-11T21:17:35-05:00"}]
# chargerun cycle.py drop_per_day for intervals between scheme runs (previous stop -> this start)
SCHEME_DROPS = [{"from": "2026-12-05", "to": "2026-12-08", "drop_per_day": 23.8, "days": 2.82}]


def _f(x):
    try:
        if x is None or x == "":
            return None
        v = float(x)
        return None if math.isnan(v) else v
    except Exception:
        return None


def _ts(s):
    try:
        s = s.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _open(p):
    return gzip.open(p, "rt", newline="") if p.endswith(".gz") else open(p, newline="")


import array

_rows_cache = {}
_lock = threading.Lock()

# compact rows (memory fix, Dec 15, 2026): each UTC day is stored as typed arrays instead of a list of
# Python tuples/floats. Values are the same floats parsed from the CSV; None is stored as NaN.
COLS = ("batt_v", "batt_a", "soc_pct", "solar_a", "alt_port_a", "alt_stbd_a", "house_load_a", "ac1_total_w", "orion_in_v",
        "quattro_dc_a", "phoenix_port_a", "phoenix_stbd_a")  # charger DC outputs, for true-load Day/Night
_LQ = {"": 0, "ok": 1, "glitch": 2}
_LQN = {v: k for k, v in _LQ.items()}
_NAN = float("nan")


class _Row(tuple):
    """A cached row: same tuple contents as before (ts, *9 values, lq, om, wm)."""
    __slots__ = ()


class DayRows:
    __slots__ = ("ts", "cols", "lq", "om", "wm")

    def __init__(self):
        self.ts = array.array("d")
        self.cols = [array.array("d") for _ in COLS]
        self.lq = array.array("b")
        self.om = []
        self.wm = bytearray()

    def append(self, ts, vals, lq, om, wm):
        self.ts.append(ts)
        for a, v in zip(self.cols, vals):
            a.append(_NAN if v is None else v)
        self.lq.append(lq)
        self.om.append(sys.intern(om) if isinstance(om, str) else om)
        self.wm.append(wm)

    def __len__(self):
        return len(self.ts)

    def __iter__(self):
        ts, cols, lq, om, wm = self.ts, self.cols, self.lq, self.om, self.wm
        isnan = math.isnan
        for i in range(len(ts)):
            yield _Row((ts[i], *((None if isnan(c[i]) else c[i]) for c in cols), lq[i], om[i], wm[i]))


import sys


class R:
    __slots__ = ("_ts", "batt_v", "batt_a", "soc_pct", "solar_a", "alt_port_a", "alt_stbd_a", "house_load_a",
                 "ac1_total_w", "orion_in_v", "quattro_dc_a", "phoenix_port_a", "phoenix_stbd_a",
                 "load_quality", "orion_mode", "wm_state")

    def __init__(self, tp):
        (ts, self.batt_v, self.batt_a, self.soc_pct, self.solar_a, self.alt_port_a, self.alt_stbd_a,
         self.house_load_a, self.ac1_total_w, self.orion_in_v,
         self.quattro_dc_a, self.phoenix_port_a, self.phoenix_stbd_a, lq, self.orion_mode, wm) = tp
        self._ts = ts
        self.load_quality = _LQN.get(lq, "bad")
        self.wm_state = "running" if wm else ""

    @property
    def t(self):
        # built on access (same value as before) instead of kept for every row
        return datetime.fromtimestamp(self._ts, timezone.utc)


def _day_rows(day):
    """Compact rows for one UTC date, cached by mtime (today re-read at most every 60 s)."""
    p = H + "/power/" + day.isoformat() + ".csv"
    if not os.path.exists(p):
        p += ".gz"
        if not os.path.exists(p):
            return DayRows()
    mt = os.path.getmtime(p)
    c = _rows_cache.get(day)
    if c and c[0] == mt and (day < datetime.now(timezone.utc).date() or time.time() - c[2] < 60):
        return c[1]
    out = DayRows()
    try:
        with _open(p) as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None)
            if not hdr:
                return DayRows()
            ix = {k: i for i, k in enumerate(hdr)}
            it = ix.get("time_utc", 0)
            ci = [ix.get(k) for k in COLS]
            li, oi, wi = ix.get("load_quality"), ix.get("orion_mode"), ix.get("wm_state")
            n = len(hdr)
            for row in rd:
                if len(row) < n:
                    continue
                t = _ts(row[it])
                if t is None:
                    continue
                vals = [_f(row[i]) if i is not None else None for i in ci]
                lq = _LQ.get(row[li], 3) if li is not None else 0
                om = row[oi] if oi is not None else ""
                wm = 1 if wi is not None and row[wi] == "running" else 0
                out.append(t.timestamp(), vals, lq, om, wm)
    except Exception:
        return c[1] if c else DayRows()
    _rows_cache[day] = (mt, out, time.time())
    return out


def load_rows(t0, t1):
    rows = []
    d = t0.astimezone(timezone.utc).date()
    end = t1.astimezone(timezone.utc).date()
    a, b = t0.timestamp(), t1.timestamp()
    while d <= end:
        rows.extend(r for r in _day_rows(d) if a <= r[0] <= b)
        d += timedelta(days=1)
    rows.sort(key=lambda r: r[0])
    return [R(r) for r in rows]


def _charging(r):
    return (r.ac1_total_w or 0) > 1000 and (r.batt_a or 0) > 50


def _dt_h(rows, i):
    if i + 1 < len(rows):
        a_, b_ = rows[i], rows[i + 1]
        if type(a_) is R and type(b_) is R:  # same seconds, without building two datetimes per row (stall fix, Dec 16, 2026)
            s = b_._ts - a_._ts
        else:
            s = (b_.t - a_.t).total_seconds()
    else:
        s = 5.0
    return min(max(s, 0), 600) / 3600


def _load_ah(rows):
    tot = 0.0
    for i, r in enumerate(rows):
        v = r.house_load_a if r.load_quality in ("ok", "glitch", "") else None
        tot += (v or 0) * _dt_h(rows, i)
    return tot


def _cons_a(r):
    """True load, A: solar MPPT battery-side A + charger DC output A
    (Quattro and both Phoenix, positive output only; Quattro DC is negative while inverting)
    - house battery A (battery A positive when charging)."""
    ch = sum(max(v, 0.0) for v in (r.quattro_dc_a, r.phoenix_port_a, r.phoenix_stbd_a) if v is not None)
    return max(r.solar_a or 0.0, 0.0) + ch - (r.batt_a or 0.0)


def _cons_ah(rows):
    return sum(_cons_a(r) * _dt_h(rows, i) for i, r in enumerate(rows))


def _sol_ah(rows):
    return sum(max(r.solar_a or 0, 0) * _dt_h(rows, i) for i, r in enumerate(rows))


def _idx(rows, t):
    return bisect.bisect_left(rows, t.timestamp(), key=lambda r: r.t.timestamp())


def _soc_mean(rows, a, b):
    v = [r.soc_pct for r in rows[_idx(rows, a):_idx(rows, b) + 1] if r.soc_pct is not None]
    return sum(v) / len(v) if v else None


def _between(rows, a, b):
    return rows[_idx(rows, a):_idx(rows, b) + 1]


def quiet_nights(rows):
    """10 PM-7 AM windows with no AC charging and no engine alternators (conditions card definition)."""
    if not rows:
        return []
    out = []
    first = rows[0].t.astimezone(ET)
    t = first.replace(hour=7, minute=0, second=0, microsecond=0) + timedelta(days=1)
    last = rows[-1].t
    while t <= last:
        a, b = t - timedelta(hours=9), t
        g = _between(rows, a, b)
        t = t + timedelta(days=1)
        if len(g) < 4000:
            continue
        ac_min = sum(_dt_h(g, i) * 60 for i, r in enumerate(g) if _charging(r))
        alt_min = sum(_dt_h(g, i) * 60 for i, r in enumerate(g) if ((r.alt_port_a or 0) + (r.alt_stbd_a or 0)) > 3)
        if ac_min >= 5 or alt_min >= 5:
            continue
        s0 = _soc_mean(rows, a - timedelta(minutes=10), a + timedelta(minutes=10))
        s1 = _soc_mean(rows, b - timedelta(minutes=10), b + timedelta(minutes=10))
        if s0 is None or s1 is None:
            continue
        la = _load_ah(g)
        if la <= 0:
            continue
        ca = _cons_ah(g)
        out.append({"start": a.isoformat(), "soc_a": round(s0, 1), "soc_b": round(s1, 1), "load_ah": round(la, 1), "cons_ah": round(ca, 1)})
    return out


def afternoon_samples(rows, now, start_hour=None):
    """Same clock time to 10 PM, earlier days with no AC charging and no watermaker run (conditions card)."""
    out = []
    if not rows:
        return [], []
    nl = now.astimezone(ET)
    day = rows[0].t.astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0)
    lastday = (nl - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= lastday:
        a = day.replace(hour=nl.hour, minute=nl.minute, second=nl.second) if start_hour is None else day.replace(hour=start_hour, minute=0, second=0, microsecond=0)
        b = day.replace(hour=22)
        day = day + timedelta(days=1)
        if b <= a:
            continue
        g = _between(rows, a, b)
        if not g or len(g) < 200 or (g[0].t - a) > timedelta(minutes=20):
            continue
        if any(_charging(r) for r in g) or any(r.wm_state == "running" for r in g):
            continue
        la, sa = _load_ah(g), _sol_ah(g)
        out.append({"day": a.date().isoformat(), "load": la, "sol": sa, "net": la - sa, "cons": _cons_ah(g)})
    if not out:
        return [], []
    ls = sorted(r["load"] for r in out)
    n = len(ls)
    med = ls[n // 2] if n % 2 else (ls[n // 2 - 1] + ls[n // 2]) / 2
    keep = []
    for r in out:
        r["outlier"] = bool(r["load"] <= 0 or (med > 0 and r["load"] > 1.5 * med))
        if not r["outlier"]:
            keep.append(r)
    return keep, out


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def sun_event(day, rise=False):
    """Sunrise/sunset (NOAA approximation) for Example harbor, returned in ET."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + (12 - 12) / 24)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = 0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    lat = math.radians(SUN_LAT)
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(decl)) - math.tan(lat) * math.tan(decl)))
    minutes = 720 - 4 * (SUN_LON + (ha if rise else -ha)) - eq   # UTC minutes
    base = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return (base + timedelta(minutes=minutes)).astimezone(ET)


def _fmt_day(d):
    return d.strftime("%a %b ") + str(d.day)


def _fmt_clk(d):
    return d.strftime("%-I:%M %p")


def _resample(rows, minutes, fn):
    out = {}
    for r in rows:
        k = int(r.t.timestamp() // (minutes * 60))
        v = fn(r)
        if v is None:
            continue
        out.setdefault(k, []).append(v)
    return sorted((k * minutes * 60, sum(v) / len(v)) for k, v in out.items())


def soc_at(rows, t, win=10):
    return _soc_mean(rows, t - timedelta(minutes=win), t + timedelta(minutes=win))


def soc_stop_at(rows, t):
    """SOC at a charge stop: median of the 5 min right after the stop (the +/-10 min mean mixes in the charging ramp)."""
    v = sorted(r.soc_pct for r in _between(rows, t, t + timedelta(minutes=5)) if r.soc_pct is not None)
    if not v:
        return soc_at(rows, t)
    return v[len(v) // 2]


GEN_HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gen_history.json")


def _charge_runs_from_history():
    """Generator charge runs from the charge-run report's stored runs (gen_history.json, pushed to the Pi after
    each run). Trials before the Dec 5 scheme are left out."""
    out = []
    try:
        with open(GEN_HISTORY) as fh:
            d = json.load(fh)
        for r in d.get("runs", []):
            if r.get("kind") == "trial":
                continue
            out.append({"id": r["id"], "start": r["start"], "stop": r["stop"], "kind": r.get("kind", "scheme"), "src": "gen_history"})
    except Exception:
        pass
    return out


def _charge_runs_detected(rows):
    """Generator charge runs seen in the power log, so a new run (morning, daytime or evening) counts as soon as it
    stops, before gen_history.json is updated. A run is a stretch of battery current over 80 A (gaps up to 30 min
    joined) lasting 45 min or more, ending at 85% SOC or more, with average engine-alternator current under 20 A
    (alternator charging while motoring is not a generator run)."""
    segs = []
    cur = None
    for r in rows:
        if (r.batt_a or 0) > 80:
            if cur is None or (r.t - cur["e"]).total_seconds() > 1800:
                if cur:
                    segs.append(cur)
                cur = {"s": r.t, "e": r.t, "alt": 0.0, "n": 0}
            cur["e"] = r.t
            cur["alt"] += (r.alt_port_a or 0) + (r.alt_stbd_a or 0)
            cur["n"] += 1
    if cur:
        segs.append(cur)
    out = []
    last_t = rows[-1].t if rows else None
    for c in segs:
        if (c["e"] - c["s"]).total_seconds() < 45 * 60:
            continue
        if c["n"] and c["alt"] / c["n"] >= 20:
            continue
        if last_t is not None and (last_t - c["e"]).total_seconds() < 120:
            continue  # still charging
        s_end = soc_stop_at(rows, c["e"])
        if s_end is None or s_end < 85:
            continue
        out.append({"id": c["s"].astimezone(ET).date().isoformat(), "start": c["s"].astimezone(ET).isoformat(timespec="seconds"),
                    "stop": c["e"].astimezone(ET).isoformat(timespec="seconds"), "kind": "detected", "src": "power log"})
    return out


def charge_runs(rows):
    """All known generator charge runs, oldest first, merged from the hardcoded scheme list, gen_history.json and
    the power log (runs starting within 6 h of each other are the same run)."""
    runs = [dict(r, kind="scheme", src="scheme list") for r in SCHEME_RUNS] + [dict(e, kind="excluded", src="scheme list") for e in EXCLUDED_RUNS]
    runs += _charge_runs_from_history()
    runs += [r for r in _charge_runs_detected(rows or []) if r["id"] >= "2026-12-05"]  # trials before the scheme do not count
    runs.sort(key=lambda r: datetime.fromisoformat(r["start"]))
    merged = []
    for r in runs:
        st = datetime.fromisoformat(r["start"])
        if merged and abs((st - datetime.fromisoformat(merged[-1]["start"])).total_seconds()) < 6 * 3600:
            if merged[-1]["src"] == "power log" and r["src"] != "power log":
                merged[-1] = r
            continue
        merged.append(r)
    return merged


def project_7am(hist, now, soc_now):
    """Boat report method (conditions card project_soc): project house SOC at the next 7 AM ET.
    Before 10 PM: typical use from the same clock time to 10 PM on earlier similar days (net of solar before 3 PM,
    load only after 3 PM), then the typical quiet-night use from 10 PM to 7 AM. After 10 PM: the remaining fraction
    of the typical night. Bank 1,200 Ah."""
    if soc_now is None:
        return None
    nights = quiet_nights(hist)
    if len(nights) < 3:
        return None
    na = [n["load_ah"] for n in nights]
    n_med, n_lo, n_hi = _median(na), min(na), max(na)
    nl = now.astimezone(ET)
    target = nl.replace(hour=7, minute=0, second=0, microsecond=0)
    if nl >= target:
        target = target + timedelta(days=1)
    t_night = target - timedelta(hours=9)
    k = 100.0 / BANK_AH
    if nl >= t_night:
        frac = (target - nl).total_seconds() / (9 * 3600)
        pts = [(nl, soc_now), (target, soc_now - n_med * frac * k)]
        lo, hi = soc_now - n_hi * frac * k, soc_now - n_lo * frac * k
        d_med, nd = 0.0, 0
    else:
        keep, _all = afternoon_samples(hist, now)
        after_3pm = nl.hour >= 15
        nets = [r["load"] if after_3pm else r["net"] for r in keep]
        d_med = _median(nets) if nets else 0.0
        d_lo, d_hi = (min(nets), max(nets)) if nets else (0.0, 0.0)
        nd = len(keep)
        s10 = soc_now - d_med * k
        pts = [(nl, soc_now), (t_night, s10), (target, s10 - n_med * k)]
        lo, hi = soc_now - (d_hi + n_hi) * k, soc_now - (d_lo + n_lo) * k
    return {"target": target, "points": [[int(t.timestamp()), round(v, 1)] for t, v in pts],
            "central": pts[-1][1], "lo": lo, "hi": hi, "night_ah": n_med, "day_ah": d_med,
            "n_nights": len(nights), "n_days": nd}


# SOC-based next charge. A skipped calendar charge is not overdue.
# Calibration and empirical heading/shading curve from the Dec 20, 2026 solar planner.
CHARGE_SOLAR = {"system_v":13.5,"clear_panel_w_p75":{"start_hour":6,"w":[0,0,2,8,16,30,60,73,98,98,94,106,124,178,208,274,293,344,358,362,387,399,424,431,433,433,424,420,411,400,385,370,351,331,305,281,251,221,189,158,115,76,46,24,6,0,0,0]},"clear_ghi_wm2_by_hour":{"6":10,"7":142,"8":335,"9":507,"10":623,"11":689,"12":680,"13":610,"14":489,"15":305,"16":111,"17":4},"typical_heading_mult_by_slot":{"29":0.682,"30":0.733,"31":0.749,"32":0.77,"33":0.782,"34":0.794,"35":0.825,"36":0.844,"37":0.876,"38":0.886,"39":0.939,"40":0.96,"41":0.973,"42":0.979,"43":0.983,"44":0.99,"45":0.995,"46":1.003,"47":1.006,"48":1.008,"49":1.007,"50":1.005,"51":1.005,"52":1.004,"53":1.003,"54":1.004,"55":1.007,"56":1.018,"57":1.022,"58":1.036,"59":1.04,"60":1.046,"61":1.05,"62":1.058,"63":1.06,"64":1.07,"65":1.072},"points":[[-165,1.08],[-135,1.12],[-105,1.09],[-15,0.45],[15,0.66],[45,0.97],[75,1.01],[105,1.0],[135,1.07],[165,1.09]]}
CHARGE_SOLAR["points"] = [tuple(x) for x in CHARGE_SOLAR["points"]]
_charge_wx = {"at": 0.0, "hours": {}}


def _charge_json(url, timeout):
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "boat-power-solar"}), timeout=timeout) as fh:
        return json.load(fh)


def _charge_weather():
    """Prefer the boat's recent PassageBot wind forecast, as used by the briefings.
    Open-Meteo supplies solar radiation and any hours the boat forecast does not cover."""
    wx = _charge_forecast()
    base = os.path.dirname(os.path.abspath(__file__))
    for name in ("weather-in/passagebot_weather.json", "data/passagebot_weather.json"):
        path = os.path.join(base, name)
        if not os.path.isfile(path):
            continue
        try:
            if time.time() - os.path.getmtime(path) > 24 * 3600:
                break
            with open(path) as fh:
                d = json.load(fh)
            out = {k: dict(v) for k, v in wx.items()}
            hourly = {}
            for day in d.get("outlook", []):
                direction = _f(day.get("dir_true"))
                speed = _f(day.get("speed_kt"))
                if speed is None:
                    speed = _f(day.get("wind_kt"))
                if day.get("date") and direction is not None:
                    date = datetime.fromisoformat(day["date"]).replace(tzinfo=ET)
                    for h in range(24):
                        hourly[int(date.replace(hour=h).timestamp())] = (direction, speed)
            for x in d.get("hourly", []):
                direction = _f(x.get("dir_true"))
                if direction is not None and x.get("t_et"):
                    dt = datetime.fromisoformat(x["t_et"]).replace(tzinfo=ET)
                    hourly[int(dt.timestamp())] = (direction, _f(x.get("wind_kt")))
            for ts, (direction, speed) in hourly.items():
                out.setdefault(ts, {}).update(wind=direction, kn=speed)
            return out
        except Exception:
            return wx
    return wx


def _charge_forecast():
    """On-demand forecast, cached for 3 h; retry a failed fetch after 15 min. No timer."""
    t = time.time()
    age = t - _charge_wx["at"]
    if _charge_wx["at"] and age < (3 * 3600 if _charge_wx.get("ok") else 900):
        return _charge_wx["hours"]
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f"
           "&hourly=shortwave_radiation,wind_direction_10m,wind_speed_10m"
           "&wind_speed_unit=kn&timeformat=unixtime&timezone=America%%2FNassau&forecast_days=8" % (SUN_LAT, SUN_LON))
    try:
        h = _charge_json(url, 5)["hourly"]
        hours = {}
        for i, ts in enumerate(h["time"]):
            ts = int(ts)
            hours.setdefault(ts, {}).update(wind=_f(h["wind_direction_10m"][i]), kn=_f(h["wind_speed_10m"][i]))
            # Radiation at HH:00 is the mean of the preceding hour.
            hours.setdefault(ts - 3600, {})["ghi"] = _f(h["shortwave_radiation"][i])
        if not any(v.get("ghi") is not None for v in hours.values()):
            raise ValueError("empty solar forecast")
        _charge_wx.update(at=t, hours=hours, ok=True)
        return hours
    except Exception:
        # Solar then uses recent output; saved boat forecast still supplies wind below.
        hours = _charge_wx["hours"]
        _charge_wx.update(at=t, hours=hours, ok=False)
        return hours


def _charge_heading_mult(rel):
    pts = CHARGE_SOLAR["points"]
    r = ((rel + 180) % 360) - 180
    if r < pts[0][0]:
        a, va = pts[-1][0] - 360, pts[-1][1]
        b, vb = pts[0]
    elif r >= pts[-1][0]:
        a, va = pts[-1]
        b, vb = pts[0][0] + 360, pts[0][1]
    else:
        i = bisect.bisect_right([x[0] for x in pts], r) - 1
        (a, va), (b, vb) = pts[i], pts[i + 1]
    return va + (vb - va) * (r - a) / (b - a)


def _charge_sun(dt):
    """Solar elevation and azimuth for an aware datetime, using UTC so DST does not matter."""
    u = dt.astimezone(timezone.utc)
    minute = u.hour * 60 + u.minute + u.second / 60
    g = 2 * math.pi / 365 * (u.timetuple().tm_yday - 1 + (minute / 60 - 12) / 24)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.radians((minute + eq + 4 * SUN_LON) / 4 - 180)
    la = math.radians(SUN_LAT)
    el = math.degrees(math.asin(max(-1, min(1, math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)))))
    az = (math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la))) + 180) % 360
    return el, az


def _charge_active(rows, now):
    if not rows:
        return False
    r = rows[-1]
    if now.timestamp() - r._ts > 600:
        return False
    alt = max(r.alt_port_a or 0, 0) + max(r.alt_stbd_a or 0, 0)
    charger = sum(max(v or 0, 0) for v in (r.quattro_dc_a, r.phoenix_port_a, r.phoenix_stbd_a))
    return bool(_charging(r) or (charger > 10 and (r.batt_a or 0) > 0)
                or ((r.batt_a or 0) > 80 and alt < 20))


def soc_charge_plan(rows, now, soc_now, series_until=None):
    """Project recent hourly usage less heading-adjusted solar; choose the last safe sunset."""
    now = now.astimezone(timezone.utc)
    nl = now.astimezone(ET)
    today = nl.date()
    sunsets = [sun_event(today + timedelta(days=i)) for i in range(0, 7)]
    sunsets = [x for x in sunsets if x > now]
    horizon = sunsets[-1]
    result = {"status": "unavailable", "when": None, "cross_et": None, "horizon_et": horizon.isoformat(),
              "note": "Next charge unavailable: battery or usage data are missing.", "soc_at_charge": None}
    if _charge_active(rows, now):
        result.update(status="charging", note="Charge underway.")
        return result
    if soc_now is None:
        return result

    # Recent 3 days: true house consumption, excluding engine-alternator periods.
    sums, weights = [0.0] * 24, [0.0] * 24
    clear = CHARGE_SOLAR["clear_panel_w_p75"]["w"]

    def clear_w(local):
        k = (local.hour - 6) * 4 + local.minute // 15
        return float(clear[k]) if 0 <= k < len(clear) else 0.0

    start = now.timestamp() - 3 * 86400
    i0 = bisect.bisect_left(rows, start, key=lambda r: r._ts)
    hour_labels = {}
    for i in range(i0, len(rows)):
        r = rows[i]
        ts = r._ts
        if ts > now.timestamp():
            break
        dt = (rows[i + 1]._ts - ts) if i + 1 < len(rows) else 5.0
        dt = min(max(dt, 0.0), 60.0) / 3600
        if not dt:
            continue
        hk = int(ts // 3600)
        if hk not in hour_labels:
            hour_labels[hk] = datetime.fromtimestamp(ts, ET).hour
        hh = hour_labels[hk]
        alt = max(r.alt_port_a or 0, 0) + max(r.alt_stbd_a or 0, 0)
        if r.batt_a is not None and alt <= 3:
            load = _cons_a(r)
            if 0 <= load <= 200:
                sums[hh] += load * dt
                weights[hh] += dt

    total_w = sum(weights)
    if total_w < 1 and soc_now >= FLOOR:
        return result
    avg = sum(sums) / total_w if total_w else 0.0
    loads = [sums[h] / weights[h] if weights[h] >= 0.25 else avg for h in range(24)]
    result["recent_load_a"] = round(avg, 1)

    wx = _charge_weather()
    heading = None
    try:
        hv = _charge_json("http://127.0.0.1:3000/signalk/v1/api/vessels/self/navigation/headingTrue", 2).get("value")
        if isinstance(hv, (int, float)):
            heading = math.degrees(hv) % 360
    except Exception:
        pass

    # If the live forecast lacks solar data, scale the clear curve by recent measured solar.
    fallback_factor = None

    def fallback():
        nonlocal fallback_factor
        if fallback_factor is None:
            actual = expected = 0.0
            for i in range(i0, len(rows), 12):  # about one sample per minute
                r = rows[i]
                local = r.t.astimezone(ET)
                cw = clear_w(local)
                if cw >= 30 and r.solar_a is not None:
                    actual += max(r.solar_a, 0) * (r.batt_v or CHARGE_SOLAR["system_v"])
                    expected += cw
            fallback_factor = min(1.0, actual / expected) if expected > 0 else 0.7
        return fallback_factor

    # Limit the horizon to the available forecast when the forecast ends earlier.
    have_forecast = any(v.get("ghi") is not None for k, v in wx.items() if now.timestamp() - 3600 <= k <= now.timestamp() + 86400)
    if have_forecast:
        available = [k for k, v in wx.items() if v.get("ghi") is not None]
        last_forecast = max(available) + 3600
        covered = [x for x in sunsets if x.timestamp() <= last_forecast]
        if covered:
            sunsets = covered
            horizon = sunsets[-1]
            result["horizon_et"] = horizon.isoformat()

    cg = CHARGE_SOLAR["clear_ghi_wm2_by_hour"]
    typical = CHARGE_SOLAR["typical_heading_mult_by_slot"]
    soc = float(soc_now)
    t = now
    end = horizon.astimezone(timezone.utc)
    crossing = None
    sunset_values = {}
    sunset_map = {x.timestamp(): x for x in sunsets}
    used_fallback = False
    # Chart/report series: same hourly steps, recorded to series_until (next 7 AM) even when the
    # plan stops early at a floor crossing. Recording only; the charge decision below is unchanged.
    series = [[int(now.timestamp()), round(float(soc_now), 1)]] if series_until is not None else None
    loop_end = end if series_until is None else max(end, series_until.astimezone(timezone.utc))
    plan_done = False
    src_at_done = None

    while t < loop_end:
        ts = t.timestamp()
        # Step on 15-minute boundaries and stop exactly at each sunset.
        step_end = min((math.floor(ts / 900) + 1) * 900, loop_end.timestamp())
        for st in sunset_map:
            if ts < st < step_end:
                step_end = st
                break
        mid = datetime.fromtimestamp((ts + step_end) / 2, ET)
        hours = (step_end - ts) / 3600
        solar = 0.0
        cw = clear_w(mid)
        if cw > 0:
            w = wx.get(int(((ts + step_end) / 2) // 3600) * 3600, {})
            clear_ghi = float(cg.get(str(mid.hour), 0))
            ghi = w.get("ghi")
            if ghi is not None and clear_ghi >= 20:
                factor = max(0.0, min(1.25, ghi / clear_ghi))
            elif have_forecast and clear_ghi < 20:
                factor = 1.0
            else:
                factor = fallback()
                if not plan_done:
                    used_fallback = True
            wd, kn = w.get("wind"), w.get("kn")
            hdg = wd if wd is not None and (kn is None or kn >= 4) else heading
            ratio = 1.0
            el, az = _charge_sun(mid)
            if hdg is not None and el >= 5:
                typ = float(typical.get(str(mid.hour * 4 + mid.minute // 15), 1.0))
                ratio = max(0.5, min(1.6, _charge_heading_mult(az - hdg) / typ))
            solar = cw * factor * ratio / CHARGE_SOLAR["system_v"]
        nxt = min(100.0, soc + (solar - loads[mid.hour]) * hours * 100.0 / BANK_AH)
        if crossing is None and (soc < FLOOR or nxt < FLOOR):
            if soc < FLOOR:
                crossing = t
            else:
                frac = (soc - FLOOR) / (soc - nxt) if soc != nxt else 0.0
                crossing = datetime.fromtimestamp(ts + frac * (step_end - ts), timezone.utc)
        soc = nxt
        t = datetime.fromtimestamp(step_end, timezone.utc)
        if series is not None and step_end <= series_until.timestamp() + 1:
            series.append([int(step_end), round(soc, 1)])
        if not plan_done:
            if step_end in sunset_map:
                sunset_values[step_end] = soc
            if crossing is not None:
                if series is None:
                    break  # no later sunset can be safe, even if solar restores SOC afterward
                plan_done = True
                src_at_done = used_fallback
            elif step_end >= end.timestamp():
                plan_done = True
                src_at_done = used_fallback
    if series is not None:
        result["series"] = series
        if src_at_done is not None:
            used_fallback = src_at_done

    result["solar_source"] = "history" if used_fallback or not have_forecast else "forecast"
    if crossing is not None:
        result["cross_et"] = crossing.astimezone(ET).isoformat(timespec="minutes")
    safe = [x for x in sunsets if soc_now >= FLOOR and (crossing is None or x.timestamp() <= crossing.timestamp())
            and x.timestamp() in sunset_values]
    suffix = " Solar estimate uses recent output; forecast unavailable." if result["solar_source"] == "history" else ""
    if safe and crossing is None:
        result.update(status="not_needed", note="No charge needed through %s sunset: projected to stay at or above %d%%." % (_fmt_day(horizon), FLOOR) + suffix)
    elif safe:
        chosen = safe[-1]
        value = sunset_values[chosen.timestamp()]
        result.update(status="sunset", when=chosen, soc_at_charge=round(value, 1),
                      note="Next charge: %s at sunset (%s ET), projected about %d%%." % (_fmt_day(chosen), _fmt_clk(chosen), round(value)) + suffix)
    else:
        evening = nl >= sun_event(today) and nl.hour < 22
        if soc_now < FLOOR:
            reason = "battery is at %.0f%%, below %d%%" % (soc_now, FLOOR)
        else:
            ct = crossing.astimezone(ET)
            reason = "projected below %d%% around %s, %s ET" % (FLOOR, _fmt_day(ct), _fmt_clk(ct))
        if evening:
            result.update(status="this_evening", when=nl, note="Charge this evening: %s." % reason + suffix)
        else:
            result.update(status="now", when=nl, note="Charge now: %s." % reason + suffix)
    return result


def _series_at(pts, when):
    """Linear interpolation of a [[unix, soc], ...] series at an aware datetime; None if outside."""
    if not pts or when is None:
        return None
    ts = when.timestamp()
    if ts < pts[0][0] or ts > pts[-1][0]:
        return None
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t0 <= ts <= t1:
            v = v0 if t1 == t0 else v0 + (v1 - v0) * (ts - t0) / (t1 - t0)
            return {"et": when.astimezone(ET).isoformat(timespec="minutes"), "soc": round(v, 1)}
    return None


def _charge_underway(proj):
    """Replace a recommendation when the generator is running; keep the 7 AM chart note."""
    if not proj:
        return proj
    suffix = proj.get("chart_note", "")
    p = dict(proj)
    p.update(note="Charge underway." + suffix, next_et=None, next_label="Charge underway",
             sunset_et=None, hours_to_next=None, charge_status="charging", charge_soc=None)
    return p


def projection(rows, now, soc_now):
    runs = charge_runs(rows)
    scheme = [r for r in runs if r["kind"] != "excluded"] or runs
    last = scheme[-1]
    stop = datetime.fromisoformat(last["stop"])
    soc_stop = soc_stop_at(rows, stop) if rows else None
    if soc_stop is None:
        soc_stop = TARGET_SOC
    # next scheme evening: 3 days after the last charge run's day, at sunset
    nd = (stop.astimezone(ET) + timedelta(days=3)).date()
    while True:
        sunset = sun_event(nd)
        if sunset > now:
            break
        nd = nd + timedelta(days=3)
    # scheme-period drop rate: intervals between scheme runs, skipping any that touch an excluded run
    rates = []
    excl = [r for r in runs if r["kind"] == "excluded"]
    for i in range(1, len(scheme)):
        prev, cur = scheme[i - 1], scheme[i]
        pstop, cstart = datetime.fromisoformat(prev["stop"]), datetime.fromisoformat(cur["start"])
        if any(pstop <= datetime.fromisoformat(e["start"]) <= cstart for e in excl):
            continue
        s0, s1 = soc_stop_at(rows, pstop), soc_at(rows, cstart)
        days = (cstart - pstop).total_seconds() / 86400
        if s0 is not None and s1 is not None and days > 0:
            rates.append({"from": prev["id"], "to": cur["id"], "drop_per_day": round((s0 - s1) / days, 1), "days": round(days, 2),
                          "soc_prev_stop": round(s0, 1), "soc_this_start": round(s1, 1)})
    if not rates:
        rates = [dict(x, fallback=True) for x in SCHEME_DROPS]
    scheme_rate = sum(r["drop_per_day"] for r in rates) / len(rates)
    hrs = (now - stop).total_seconds() / 3600
    recent = ((soc_stop - soc_now) / hrs * 24) if (soc_now is not None and hrs > 1) else None
    h_to = (sunset - now).total_seconds() / 3600
    # chart projection: match the boat report, dashed line from now to 7 AM tomorrow
    hist = _between(rows, now - timedelta(days=16), now) if rows else []
    p7 = project_7am(hist, now, soc_now)
    if p7 is not None:
        pts = p7["points"]
        proj = p7["central"]
        chart_end = p7["target"]
    else:
        proj = soc_now - scheme_rate / 24 * h_to if soc_now is not None else None
        pts = [[int(now.timestamp()), round(soc_now, 1)], [int(sunset.timestamp()), round(proj, 1)]] if soc_now is not None else []
        chart_end = sunset
    # the dashed chart line and the 7 AM figure use the forecast-based hourly projection
    # (soc_charge_plan: last 3 days of usage, heading-adjusted forecast solar), from now to the next 7 AM ET.
    # The old median-of-past-days method (project_7am) stays only as a fallback.
    nl7 = now.astimezone(ET)
    target7 = nl7.replace(hour=7, minute=0, second=0, microsecond=0)
    if nl7 >= target7:
        target7 = target7 + timedelta(days=1)
    sunset7 = sun_event(target7.date() - timedelta(days=1))
    try:
        plan = soc_charge_plan(rows, now, soc_now, series_until=target7)
    except Exception:
        plan = soc_charge_plan(rows, now, soc_now)
    fpts = plan.get("series") or []
    forecast_ok = (soc_now is not None and len(fpts) >= 2 and plan.get("recent_load_a") is not None
                   and fpts[-1][0] >= int(target7.timestamp()) - 60)
    old_p7 = p7
    if forecast_ok:
        pts = [list(q) for q in fpts]
        proj = pts[-1][1]
        chart_end = target7
        p7 = dict(old_p7 or {}, target=target7, central=proj, points=pts)
        proj_method = "forecast"
    else:
        proj_method = "median_fallback" if p7 is not None else "scheme_fallback"
    sunset = plan["when"]
    chart_note = ""
    if p7 is not None and proj is not None:
        chart_note = " Chart: projected about %d%% at 7 AM%s." % (round(proj), " tomorrow" if p7["target"].date() > now.astimezone(ET).date() else "")
    note = plan["note"] + chart_note
    if plan["status"] == "not_needed":
        label = "No charge needed"
    elif plan["status"] == "charging":
        label = "Charge underway"
    elif plan["status"] == "now":
        label = "Charge now"
    elif plan["status"] == "this_evening":
        label = "Charge this evening"
    elif sunset is not None:
        label = _fmt_day(sunset)
    else:
        label = "Unavailable"
    return {
        "chart_note": chart_note, "charge_status": plan["status"], "charge_soc": plan["soc_at_charge"],
        "floor_cross_et": plan["cross_et"], "charge_horizon_et": plan["horizon_et"],
        "charge_solar_source": plan.get("solar_source"), "charge_recent_load_a": plan.get("recent_load_a"),
        "last_run": {"id": last["id"], "start_et": datetime.fromisoformat(last["start"]).astimezone(ET).isoformat(),
                     "stop_et": stop.astimezone(ET).isoformat(), "soc_stop": round(soc_stop, 1), "source": last["src"]},
        "runs": [{"id": r["id"], "kind": r["kind"], "src": r["src"]} for r in runs],
        "next_et": sunset.isoformat() if sunset is not None else None, "next_label": label,
        "sunset_et": _fmt_clk(sunset) if plan["status"] == "sunset" else None,
        "hours_since_last": round(hrs, 1),
        "hours_to_next": round((sunset - now).total_seconds() / 3600, 1) if sunset is not None else None,
        "scheme_rate_per_day": round(scheme_rate, 1), "scheme_intervals": rates,
        "recent_rate_per_day": None if recent is None else round(recent, 1),
        "soc_now": None if soc_now is None else round(soc_now, 1),
        "projected_soc": None if proj is None else round(proj, 1),
        "projected_to": "7am" if p7 is not None else "next_charge",
        "proj_end_et": chart_end.isoformat(),
        "proj_method": proj_method,
        "proj_sunset": _series_at(pts, sunset7) if forecast_ok else None,
        "proj_7am": None if p7 is None else dict(
            {"target_et": p7["target"].isoformat(), "central": round(p7["central"], 1), "method": proj_method},
            **({} if forecast_ok or "lo" not in p7 else
               {"lo": round(p7["lo"], 1), "hi": round(p7["hi"], 1),
                "night_ah_med": round(p7["night_ah"], 1), "day_ah_med": round(p7["day_ah"], 1),
                "n_nights": p7["n_nights"], "n_days": p7["n_days"]})),
        "proj_7am_median_fallback": None if old_p7 is None else round(old_p7["central"], 1),
        "target": TARGET_SOC, "points": pts, "note": note,
        "excluded": "Dec 11 excluded; trials Nov 26, 27, 30 and Dec 2 not counted",
    }


def day_night(rows, now, soc_now):
    nights = quiet_nights(rows)
    na = [n["load_ah"] for n in nights]
    nc = [n.get("cons_ah", n["load_ah"]) for n in nights]
    # Day is the fixed 7 AM-10 PM window (complement of Night), net of solar over the whole window.
    keep, allr = afternoon_samples(rows, now, start_hour=7)
    nl = now.astimezone(ET)
    after_3pm = False
    nets = [r["net"] for r in keep]
    last = nights[-1] if nights else None
    # last night SOC at 10 PM and 7 AM as the card reports
    ln = None
    if last:
        ln = [last["soc_a"], last["soc_b"]]
    in_night = nl.hour >= 22 or nl.hour < 7
    return {
        "day": {"from_et": "7:00 AM", "to": "10 PM", "window": "7 AM to 10 PM", "hours": 15, "n": len(keep),
                "net_ah": None if not nets else round(_median(nets), 1),
                "lo": None if not nets else round(min(nets), 1), "hi": None if not nets else round(max(nets), 1),
                "solar_ah": None if not keep else round(_median([r["sol"] for r in keep]), 1),
                "load_ah": None if not keep else round(_median([r["load"] for r in keep]), 1),
                "cons_ah": None if not keep else round(_median([r["cons"] for r in keep]), 1),
                "days": [r["day"] for r in keep],
                "after_3pm": after_3pm, "in_night": False},

        "night": {"window": "10 PM to 7 AM", "n": len(nights),
                  "ah": None if not na else round(_median(na), 1),
                  "cons_ah": None if not nc else round(_median(nc), 1),
                  "nights": [n["start"] for n in nights],
                  "lo": None if not na else round(min(na), 1), "hi": None if not na else round(max(na), 1),
                  "last_night": ln,
                  "last_night_ah": None if not last else last["load_ah"]},
    }


def solar_ranges(rows_all, now):
    out = {}
    nl = now.astimezone(ET)
    today0 = nl.replace(hour=0, minute=0, second=0, microsecond=0)
    first_t = rows_all[0].t if rows_all else None

    def w(r):
        if r.solar_a is None or r.batt_v is None:
            return None
        return max(r.solar_a * r.batt_v, 0)

    def cover(start):
        return first_t is None or first_t <= start + timedelta(minutes=30)

    def _span(a, b):
        return rows_all[_idx(rows_all, a):_idx(rows_all, b)]   # a <= t < b

    def _mid(d):
        d = d.astimezone(ET)
        return datetime(d.year, d.month, d.day, tzinfo=ET)

    def energy_kwh(a, b):
        g = _span(a, b)
        return sum((w(r) or 0) * _dt_h(g, j) for j, r in enumerate(g)) / 1000

    def peak_w(a, b):
        # true peak = max of the 5-min mean solar A x battery V points in the range
        ser = _resample(_span(a, b), 5, w)
        return round(max(v for _, v in ser)) if ser else None

    # today: ET midnight to now, 15-min mean W
    g = _span(today0, now)
    ser = _resample(g, 15, w)
    out["today"] = {"start": int(today0.timestamp()), "end": int(now.timestamp()), "bucket_min": 15, "unit": "W",
                    "bars": [[int(t), round(v, 0)] for t, v in ser],
                    "total_kwh": round(energy_kwh(today0, now), 2), "covered": cover(today0) and len(g) > 0, "label": "Today", "peak_w": peak_w(today0, now)}
    # yesterday: previous ET calendar day, midnight to midnight, 15-min mean W
    yp = today0 - timedelta(days=1)
    y0 = datetime(yp.year, yp.month, yp.day, tzinfo=ET)
    g = _span(y0, today0)
    ser = _resample(g, 15, w)
    out["yesterday"] = {"start": int(y0.timestamp()), "end": int(today0.timestamp()), "bucket_min": 15, "unit": "W",
                        "bars": [[int(t), round(v, 0)] for t, v in ser],
                        "total_kwh": round(energy_kwh(y0, today0), 2), "covered": cover(y0) and len(g) > 100, "label": "Yesterday", "peak_w": peak_w(y0, today0)}
    # last 3 days: the previous 3 full ET calendar days, excluding today, hourly mean W
    p3 = today0 - timedelta(days=3)
    d3 = datetime(p3.year, p3.month, p3.day, tzinfo=ET)
    ser = _resample(_span(d3, today0), 60, w)
    out["3days"] = {"start": int(d3.timestamp()), "end": int(today0.timestamp()), "bucket_min": 60, "unit": "W",
                    "bars": [[int(t), round(v, 0)] for t, v in ser],
                    "total_kwh": round(energy_kwh(d3, today0), 2),
                    "covered": cover(d3) and len(_span(d3, today0)) > 300, "label": "Last 3 days", "peak_w": peak_w(d3, today0)}
    # last 7 days: previous 7 full ET calendar days, excluding today; daily kWh bars
    wk_end = today0
    wk_start = _mid(today0 - timedelta(days=7))
    # last 30 days: previous 30 full ET calendar days, excluding today; daily kWh bars
    mo_end = today0
    mo_start = _mid(today0 - timedelta(days=30))
    for key, st, en, lab in (("week", wk_start, wk_end, "Last 7 days"), ("month", mo_start, mo_end, "Last 30 days")):
        days = []
        a = st
        while a < en:
            nx = a + timedelta(days=1)
            b = min(_mid(nx) if nx.astimezone(ET).hour else nx, en)
            g = _span(a, b)
            days.append({"date": a.date().isoformat(), "label": a.strftime("%a ") + str(a.day) if key == "week" else a.strftime("%b ") + str(a.day),
                         "kwh": round(energy_kwh(a, b), 2), "partial": False,
                         "covered": cover(a) and len(g) > 100})
            # Dec 20, 2026: per-day details for tapping a bar (Ah, peak 5-min W and its time)
            if days[-1]["covered"]:
                ser_d = _resample(g, 5, w)
                days[-1]["ah"] = round(sum(max(r.solar_a or 0, 0) * _dt_h(g, j) for j, r in enumerate(g)), 1)
                if ser_d:
                    tp, vp = max(ser_d, key=lambda x: x[1])
                    days[-1]["peak_w"] = round(vp)
                    days[-1]["peak_t"] = int(tp) + 150   # middle of the 5-min bucket
            a = b
        out[key] = {"unit": "kWh", "days": days, "total_kwh": round(sum(d["kwh"] for d in days), 2),
                    "covered": all(d["covered"] for d in days), "label": lab, "peak_w": peak_w(st, en),
                    "from": st.date().isoformat(), "to": (en - timedelta(days=1)).date().isoformat()}
    out["source"] = "Pi power logger, single SmartSolar MPPT (solar A x battery V, as the conditions card)"
    if first_t:
        out["log_from"] = first_t.astimezone(ET).date().isoformat()
    return out


def start_batteries():
    out = {}
    try:
        sbs = json.load(open(H + "/sbs-reader/latest.json"))
        dev = sbs.get("devices") or {}
        for nm, key in (("Port Start Batt", "port"), ("Starboard Start Batt", "stbd"), ("Generator Start Batt", "generator")):
            d = dev.get(nm) or {}
            out[key] = {"v": _f(d.get("voltage_v")), "temp_f": _f(d.get("sensor_temp_f")), "t": d.get("timestamp_et"),
                        "age_s": d.get("age_s")}
        out["source"] = "sbs-reader"
    except Exception:
        out["source"] = "unavailable"
    return out


_cache = {"t": 0, "data": None}


# Stall fix, Dec 16, 2026 1 PM ET: a rebuild takes ~20-45 s of CPU on the Pi, and the first request after the
# 60 s cache went stale used to run it inside the request. Now requests always get the last good page at once,
# and a stale page kicks a single background rebuild. The last page is also kept on disk so a restart answers at once.
_PP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "power_page_cache.json")
_bg = {"running": False, "build_s": None, "err": None, "done_t": 0.0}
_bg_lock = threading.Lock()


def _pp_load_disk():
    try:
        with open(_PP_FILE) as fh:
            d = json.load(fh)
        if isinstance(d, dict) and _cache["data"] is None:
            _cache["data"] = d
            _cache["t"] = 0  # stale: refresh right away
    except Exception:
        pass


def _pp_save_disk(d):
    try:
        tmp = _PP_FILE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(d, fh, separators=(",", ":"), default=str)
        os.replace(tmp, _PP_FILE)
    except Exception:
        pass


def _pp_bg_build():
    try:
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)  # this thread only
        except Exception:
            pass
        t0 = time.time()
        try:
            d = _build_via_worker()
        except Exception as e:
            _bg["worker_err"] = type(e).__name__ + ": " + str(e)[:200]
            d = _power_page_build()  # fallback: build in this thread, as before
        _bg["build_s"] = round(time.time() - t0, 1)
        _bg["err"] = None
        _pp_save_disk(d)
    except Exception as e:
        _bg["err"] = type(e).__name__ + ": " + str(e)[:200]
    finally:
        _bg["done_t"] = time.time()
        with _bg_lock:
            _bg["running"] = False


# The rebuild runs in a separate worker process (python3 power_ext.py --worker) so its ~20-45 s of CPU never
# holds the web server's GIL. Same function, same data; the worker sends the page back as one JSON line.
_worker = {"proc": None}


def _build_via_worker(timeout=240):
    import select, subprocess, sys as _sys
    pr = _worker["proc"]
    if pr is None or pr.poll() is not None:
        pr = subprocess.Popen([_sys.executable, os.path.abspath(__file__), "--worker"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, cwd=os.path.dirname(os.path.abspath(__file__)))
        _worker["proc"] = pr
    try:
        pr.stdin.write(b"build\n")
        pr.stdin.flush()
        r, _, _ = select.select([pr.stdout], [], [], timeout)
        if not r:
            raise TimeoutError("power worker took over %d s" % timeout)
        line = pr.stdout.readline()
        if not line:
            raise IOError("power worker exited")
        msg = json.loads(line)
        if "error" in msg:
            raise RuntimeError(msg["error"])
        d = msg["data"]
    except Exception:
        try:
            pr.kill()
        except Exception:
            pass
        _worker["proc"] = None
        raise
    _cache["data"] = d
    _cache["t"] = time.time()
    return d


def _worker_main():
    try:
        os.nice(10)
    except Exception:
        pass
    out = sys.stdout.buffer
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            _cache["t"] = 0
            msg = {"data": _power_page_build()}
        except Exception as e:
            msg = {"error": type(e).__name__ + ": " + str(e)[:300]}
        out.write(json.dumps(msg, separators=(",", ":"), default=str).encode() + b"\n")
        out.flush()


def _pp_kick():
    with _bg_lock:
        if _bg["running"]:
            return False
        _bg["running"] = True
    threading.Thread(target=_pp_bg_build, name="power-page-refresh", daemon=True).start()
    return True


def power_page(soc_now_hint=None):
    if _cache["data"] is None:
        _pp_load_disk()
    if _cache["data"] is None or time.time() - _cache["t"] >= 60:
        _pp_kick()
    d = _cache["data"]
    if d is not None:
        return d
    deadline = time.time() + 25  # very first build after install only (no page on disk yet)
    while _cache["data"] is None and time.time() < deadline and _bg["running"]:
        time.sleep(0.2)
    return _cache["data"] if _cache["data"] is not None else {"loading": True}


def _power_page_build(soc_now_hint=None):
    with _lock:
        if _cache["data"] is not None and time.time() - _cache["t"] < 60:
            return _cache["data"]
        now = datetime.now(timezone.utc)
        rows = load_rows(now - timedelta(days=31), now)
        hist = _between(rows, now - timedelta(days=16), now)
        soc_now = None
        for r in reversed(rows):
            if r.soc_pct is not None:
                soc_now = r.soc_pct
                soc_t = r.t
                break
        # 3-day SOC chart, 5-min medians, like the card
        st = now - timedelta(days=3)
        soc_ser = _resample(_between(rows, st, now), 5, lambda r: r.soc_pct)
        sol_ser = _resample(_between(rows, st, now), 5, lambda r: None if r.solar_a is None or r.batt_v is None else max(r.solar_a * r.batt_v, 0))
        ac = _resample(_between(rows, st, now), 5, lambda r: 1.0 if _charging(r) else 0.0)
        # night spans (sunset to sunrise)
        spans = []
        d0 = st.astimezone(ET).date() - timedelta(days=1)
        for i in range(6):
            dd = d0 + timedelta(days=i)
            ss = sun_event(dd)
            sr = sun_event(dd + timedelta(days=1), rise=True)
            spans.append([int(ss.timestamp()), int(sr.timestamp())])
        proj = projection(rows, now, soc_now)
        dn = day_night(hist, now, soc_now)
        # solar now and kWh by day (card figures)
        sol_now = None
        for r in reversed(rows[-60:]):
            if r.solar_a is not None and r.batt_v is not None:
                sol_now = max(r.solar_a * r.batt_v, 0)
                break
        kwh = []
        t0 = now.astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=3)
        for i in range(4):
            a = t0 + timedelta(days=i)
            g = _between(rows, a, min(a + timedelta(days=1), now))
            kwh.append([a.date().isoformat(), round(sum((0 if r.solar_a is None or r.batt_v is None else max(r.solar_a * r.batt_v, 0)) * _dt_h(g, j) for j, r in enumerate(g)) / 1000, 2)])
        orion = None
        for r in reversed(rows[-60:]):
            if r.orion_mode:
                orion = {"mode": r.orion_mode, "in_v": r.orion_in_v, "t": int(r.t.timestamp())}
                break
        sb = start_batteries()
        gen = generator_run(now)
        if gen.get("start_et"):
            proj = _charge_underway(proj)
        data = {
            "generated_et": now.astimezone(ET).isoformat(),
            "soc_now": soc_now,
            "soc_series": [[int(t), round(v, 1)] for t, v in soc_ser],
            "solar_series": [[int(t), round(v, 0)] for t, v in sol_ser],
            "ac_series": [[int(t), int(v)] for t, v in ac if v],
            "chart_start": int(st.timestamp()), "chart_end": int(now.timestamp()),
            "night_spans": spans,
            "projection": proj, "day_night": dn,
            "solar_now_w": None if sol_now is None else round(sol_now), "kwh_by_day": kwh,
            "solar": solar_ranges(rows, now),
            "start_batteries": sb, "orion": orion,
            "generator_run": gen,
        }
        _cache["t"] = time.time()
        _cache["data"] = data
        return data


def generator_run(now=None):
    """Current generator run, read only: start = first power-log sample with generator start
    battery >= 13.3 V after an off period (last 24 h of ~/power CSV)."""
    now = now or datetime.now(timezone.utc)
    out = {"start_et": None, "elapsed_s": None, "batt_a": None, "solar_a": None, "gen_charge_a": None,
           "phoenix_port_a": None, "phoenix_stbd_a": None}
    rows = []
    try:
        d = (now - timedelta(hours=24)).astimezone(timezone.utc).date()
        end = now.astimezone(timezone.utc).date()
        while d <= end:
            p = H + "/power/" + d.isoformat() + ".csv"
            if not os.path.exists(p):
                p += ".gz"
            if os.path.exists(p):
                with _open(p) as fh:
                    rd = csv.DictReader(fh)
                    for r in rd:
                        t = _ts(r.get("time_utc"))
                        if t is None or t < now - timedelta(hours=24) or t > now:
                            continue
                        rows.append((t, r))
            d += timedelta(days=1)
    except Exception:
        return out
    rows.sort(key=lambda x: x[0])
    start = None
    prev_on = False
    for t, r in rows:
        v = _f(r.get("generator_start_v"))
        if v is None:
            continue
        on = v >= 13.3
        if on and not prev_on:
            start = t
        prev_on = on
    if start is not None and prev_on:
        out["start_utc"] = start.isoformat()
        out["start_et"] = start.astimezone(ET).strftime("%-I:%M %p")
        out["elapsed_s"] = int((now - start).total_seconds())
    if rows:
        last = rows[-1][1]
        ba, sa = _f(last.get("batt_a")), _f(last.get("solar_a"))
        out["batt_a"] = ba
        out["solar_a"] = sa
        if ba is not None:
            out["gen_charge_a"] = round(ba - (sa or 0), 1)
        out["phoenix_port_a"] = _f(last.get("phoenix_port_a"))
        out["phoenix_stbd_a"] = _f(last.get("phoenix_stbd_a"))
        out["soc_pct"] = _f(last.get("soc_pct"))
    return out



# ---------- Generator card per-charger sparklines (Option 1; the owner, Dec 21, 2026 5:16 PM ET) ----------
# Read-only: Quattro DC charge A, Port Phoenix A and Starboard Phoenix A from the current generator run's
# start (generator_start_v >= 13.3 V, same rule as generator_run) to now, from ~/power/YYYY-MM-DD.csv
# (UTC days; yesterday's file too when the run started before midnight UTC / 7 PM ET). Cached 20 s.
_SPARK_CACHE = {"t": 0.0, "data": None}
_SPARK_LOCK = threading.Lock()
_SPARK_COLS = (("quattro", "quattro_dc_a"), ("phoenix_port", "phoenix_port_a"), ("phoenix_stbd", "phoenix_stbd_a"))


def _spark_tail_lines(p, max_bytes=6_000_000):
    """Yield decoded lines of the tail of a plain CSV (enough for 24 h at 5 s), skipping a partial first line."""
    size = os.path.getsize(p)
    with open(p, "rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
            fh.readline()
        for b in fh:
            yield b.decode("utf-8", "replace")


def _spark_lines(day):
    p = H + "/power/" + day.isoformat() + ".csv"
    if os.path.exists(p):
        return _spark_tail_lines(p)
    if os.path.exists(p + ".gz"):
        return gzip.open(p + ".gz", "rt", newline="")
    return []


def _spark_down(pts, n=120):
    if len(pts) <= n:
        return pts
    last = len(pts) - 1
    idx = sorted(set(int(round(k * last / (n - 1))) for k in range(n)))
    return [pts[i] for i in idx]


def _run_sparklines_build(now):
    t_from = now - timedelta(hours=24)
    rows = []
    d = t_from.astimezone(timezone.utc).date()
    end = now.astimezone(timezone.utc).date()
    while d <= end:
        try:
            lines = _spark_lines(d)
            it = iter(lines)
            hdr = None
            hp = H + "/power/" + d.isoformat() + ".csv"
            if not os.path.exists(hp):
                hp += ".gz"
            if os.path.exists(hp):
                with _open(hp) as hf:  # header from the top of the file (the tail below may skip it)
                    hdr = hf.readline()
                if hdr and hdr.startswith("time_utc"):
                    names = next(csv.reader([hdr.strip()]))
                    ix = {k: i for i, k in enumerate(names)}
                    ti, gi = ix.get("time_utc", 0), ix.get("generator_start_v")
                    ci = [ix.get(c) for _, c in _SPARK_COLS]
                    need = max([i for i in [ti, gi] + ci if i is not None])
                    for line in it:
                        row = line.rstrip("\r\n").split(",")
                        if len(row) <= need:
                            continue
                        t = _ts(row[ti])
                        if t is None or t < t_from or t > now:
                            continue
                        rows.append((t, _f(row[gi]) if gi is not None else None,
                                     [(_f(row[i]) if i is not None else None) for i in ci]))
        except Exception:
            pass
        d += timedelta(days=1)
    if not rows:
        return None
    rows.sort(key=lambda x: x[0])
    start, prev_on, last_on = None, False, False
    for t, gv, _ in rows:
        if gv is None:
            continue
        on = gv >= 13.3
        if on and not prev_on:
            start = t
        prev_on = on
        last_on = on
    if start is None or not last_on:
        return None  # generator off
    out = {"running": True, "start_ms": int(start.timestamp() * 1000),
           "start_et": start.astimezone(ET).strftime("%-I:%M %p"),
           "end_ms": int(now.timestamp() * 1000), "series": {}}
    st = start.timestamp()
    for j, (key, _) in enumerate(_SPARK_COLS):
        pts, seen = [], False
        for t, _, vals in rows:
            if t.timestamp() < st:
                continue
            v = vals[j]
            if v is None:
                continue
            if not seen and v <= 0.5:
                continue  # leading pre-startup gap (charger not reporting / not yet on)
            seen = True
            pts.append([int(t.timestamp() * 1000), round(v, 1)])
        out["series"][key] = _spark_down(pts, 120)
        if pts:
            vals_ = [p[1] for p in pts]
            out.setdefault("stats", {})[key] = {"first": pts[0][1], "first_ms": pts[0][0], "last": pts[-1][1],
                                                "last_ms": pts[-1][0], "min": min(vals_), "max": max(vals_),
                                                "n_raw": len(pts)}
    return out


def _spark_refresh():
    try:
        data = _run_sparklines_build(datetime.now(timezone.utc))
    except Exception:
        data = None
    with _SPARK_LOCK:
        if data is not None or _SPARK_CACHE["data"] is None:
            _SPARK_CACHE["data"] = data
        _SPARK_CACHE["t"] = time.time()
        _SPARK_CACHE["busy"] = False
    return data


def run_sparklines(max_age=20):
    now = time.time()
    with _SPARK_LOCK:
        if _SPARK_CACHE["t"] > 0:
            if now - _SPARK_CACHE["t"] >= max_age and not _SPARK_CACHE.get("busy"):
                _SPARK_CACHE["busy"] = True
                threading.Thread(target=_spark_refresh, daemon=True, name="power-sparklines").start()
            return _SPARK_CACHE["data"]
        if _SPARK_CACHE.get("busy"):
            return _SPARK_CACHE["data"]
        _SPARK_CACHE["busy"] = True
    return _spark_refresh()


# Battery chart "Last 30 Days" history. Read only, served lazily from
# /api/power/soc30 so /api/power and /api/data stay unchanged. Built in a background thread at low
# priority; past UTC days are downsampled once and kept (re-read only if the file changes), and only
# today's file is re-read, at most every 5 min. 30-min buckets keep each bucket's lowest and highest
# SOC (in time order) so charge peaks and lows survive; a break longer than 20 min is sent as a gap.
_S30_BUCKET = 1800
_S30_GAP = 1200
_S30_TTL = 300
_S30 = {"days": {}, "data": None, "t": 0.0, "busy": False, "err": None, "build_s": None}
_S30_LOCK = threading.Lock()


def _s30_day_path(day):
    p = H + "/power/" + day.isoformat() + ".csv"
    if not os.path.exists(p):
        p += ".gz"
        if not os.path.exists(p):
            return None
    return p


def _s30_day(day, a, b):
    """Downsampled SOC for one UTC day file, samples within [a, b]. Returns dict."""
    p = _s30_day_path(day)
    res = {"pts": [], "first": None, "last": None, "min": None, "max": None}
    if p is None:
        return res
    soc_i = None
    buckets = {}
    order = []
    prev = None
    try:
        with _open(p) as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None)
            if not hdr:
                return res
            it = hdr.index("time_utc") if "time_utc" in hdr else 0
            if "soc_pct" not in hdr:
                return res
            soc_i = hdr.index("soc_pct")
            n = len(hdr)
            for row in rd:
                if len(row) < n:
                    continue
                v = _f(row[soc_i])
                if v is None:
                    continue
                t = _ts(row[it])
                if t is None:
                    continue
                ts = t.timestamp()
                if ts < a or ts > b:
                    continue
                if prev is not None and ts - prev > _S30_GAP:
                    order.append(None)  # gap marker
                prev = ts
                if res["first"] is None:
                    res["first"] = ts
                res["last"] = ts
                k = int(ts // _S30_BUCKET)
                bk = buckets.get(k)
                if bk is None:
                    buckets[k] = bk = [(ts, v), (ts, v)]
                    order.append(bk)
                else:
                    if v < bk[0][1]:
                        bk[0] = (ts, v)
                    if v > bk[1][1]:
                        bk[1] = (ts, v)
                if res["min"] is None or v < res["min"][1]:
                    res["min"] = (ts, v)
                if res["max"] is None or v > res["max"][1]:
                    res["max"] = (ts, v)
    except Exception:
        return res
    for item in order:
        if item is None:
            res["pts"].append(None)
            continue
        lo, hi = item
        if lo[0] == hi[0]:
            res["pts"].append([int(lo[0]), round(lo[1], 1)])
        elif lo[0] < hi[0]:
            res["pts"].append([int(lo[0]), round(lo[1], 1)])
            res["pts"].append([int(hi[0]), round(hi[1], 1)])
        else:
            res["pts"].append([int(hi[0]), round(hi[1], 1)])
            res["pts"].append([int(lo[0]), round(lo[1], 1)])
    return res


def _s30_build():
    t_start = time.time()
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=30)
    a, b = start.timestamp(), now.timestamp()
    today = now.date()
    days = []
    d = start.date()
    while d <= today:
        days.append(d)
        d += timedelta(days=1)
    cache = _S30["days"]
    parts = []
    for d in days:
        p = _s30_day_path(d)
        mt = os.path.getmtime(p) if p else None
        c = cache.get(d)
        fresh_ok = c is not None and c[0] == mt and c[1] == (d == start.date())
        if d == today:
            fresh_ok = fresh_ok and time.time() - c[3] < _S30_TTL
        if not fresh_ok:
            # the first day is clipped at "now - 30 days"; recompute it when the window moves (cheap, cached file)
            r = _s30_day(d, a if d == start.date() else 0, b)
            c = (mt, d == start.date(), r, time.time())
            if d != today:
                cache[d] = c
            else:
                cache[d] = c
        parts.append((d, c[2]))
    for k in [k for k in cache if k < start.date() - timedelta(days=1)]:
        del cache[k]
    pts = []
    prev_last = None
    first = last = None
    mn = mx = None
    for d, r in parts:
        if r["first"] is None:
            continue
        if prev_last is not None and r["first"] - prev_last > _S30_GAP:
            pts.append(None)
        if prev_last is None and r["first"] - a > _S30_GAP:
            pass  # leading gap: the line simply starts at the first recorded sample
        pts.extend(r["pts"])
        prev_last = r["last"]
        if first is None:
            first = r["first"]
        last = r["last"]
        if r["min"] is not None and (mn is None or r["min"][1] < mn[1]):
            mn = r["min"]
        if r["max"] is not None and (mx is None or r["max"][1] > mx[1]):
            mx = r["max"]
    data = {
        "start": int(a), "end": int(b),
        "first": None if first is None else int(first),
        "last": None if last is None else int(last),
        "points": pts,
        "min": None if mn is None else [int(mn[0]), round(mn[1], 1)],
        "max": None if mx is None else [int(mx[0]), round(mx[1], 1)],
        "bucket_s": _S30_BUCKET, "gap_s": _S30_GAP,
        "source": "Pi power logger (~/power daily CSV), recorded SOC",
        "generated_et": now.astimezone(ET).isoformat(timespec="seconds"),
    }
    _S30["data"] = data
    _S30["t"] = time.time()
    _S30["build_s"] = round(time.time() - t_start, 2)
    return data


def _s30_bg():
    try:
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 15)
        except Exception:
            pass
        _s30_build()
        _S30["err"] = None
    except Exception as e:
        _S30["err"] = type(e).__name__ + ": " + str(e)[:200]
    finally:
        with _S30_LOCK:
            _S30["busy"] = False


def soc_history_30d():
    """Cached 30-day SOC history; never blocks the request on a log read."""
    with _S30_LOCK:
        stale = _S30["data"] is None or time.time() - _S30["t"] >= _S30_TTL
        if stale and not _S30["busy"]:
            _S30["busy"] = True
            threading.Thread(target=_s30_bg, name="soc30-history", daemon=True).start()
    d = _S30["data"]
    if d is None:
        return {"loading": True, "error": _S30["err"]}
    out = dict(d)
    out["build_s"] = _S30["build_s"]
    if _S30["err"]:
        out["error"] = _S30["err"]
    return out

if __name__ == "__main__" and "--worker" in sys.argv:
    _worker_main()
