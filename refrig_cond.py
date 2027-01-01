"""Refrigeration baseline / expected-value analytics for the Boat dashboard app (clean rewrite, the owner approved Dec 21, 2026).

Shared by fridge_badge.py, freezer_duty.py and refrig_trend.py (all run under ~/frost-venv/bin/python). Read only apart
from its own cache files in state/ (refrig_amb_hours.json, *_cycles.json, freezer_hours.json written by callers).
Compressor on/off detection lives in fridge_badge.py / freezer_duty.py and is not touched here.

Baseline (one per unit and recorded setting; the chest freezer has no recorded dial):
  * Defrost epochs. Every exclude_et span whose note says "defrost" starts a new epoch at its end. The current setting's
    baseline uses ONLY settled hours after the most recent defrost (never pre-defrost, frosted-up days): hours fully
    inside one setting segment at that setting, at least SETTLE_H after the change, not in any exclude_et span, and
    complete. The earliest BASE_MAX_H such hours are the healthy reference (frost builds after a defrost, so later
    hours are what is being checked, not what is being learned). The current 24 h is allowed while learning.
  * Older (non-current) settings use their most recent epoch that has >= MIN_H clean hours (history lines only).
  * Chest freezer: no dial and no recorded defrost, so the last CHEST_DAYS days before the current 24 h (outages out).
  * Automatic outlier rejection: hours with missing box temperature or < 30 min of duty data, duty outside 0-100%, box
    more than OUTLIER_F above the candidate median, or duty far outside the candidate spread are dropped, so a door
    left open or an unlogged warm recovery never enters a baseline.
  * State: "ready" (>= MIN_H clean hours), "provisional" (>= PROV_H; expected values shown, no status badge) or
    "building" (no expected value). Never a silent fallback to polluted older data.

Expected duty: weighted linear fit duty = a + b * cabin (Inside, hourly) when the clean hours span >= SPREAD_F of
cabin temperature and the slope is physical (0 < b <= 4 %/F); otherwise the clean weighted mean scaled by the heat leak
(cabin - box) against the baseline's own mean cabin and box temperatures (factor 0.6-1.5).

Expected box temperature: box = a + b * cabin EWMA (tau 8 h fridge, 3 h freezer and chest). The slope is always
physical (TEMP_SLOPE_MIN..TEMP_SLOPE_MAX F per F): own fit when the setting has >= SPREAD_F of EWMA spread and a fitted
slope > SLOPE_DEAD; else the pooled within-setting slope when that is physical; else FALLBACK_TEMP_SLOPE. It is never
clamped to 0 (a flat dashed line). Setting monotonicity: at the reference cabin temperature a colder setting never
predicts a warmer box than a warmer setting (the current setting is the anchor; others are shifted if needed).

Status (multi-day, three 24 h blocks ending now; only hours after the last defrost, settled, not excluded, at a
setting whose baseline is ready; a block needs >= 12 such hours):
  Check for frost - 3-block average duty >= 15% over expected AND the last 24 h >= 15% over AND unit frost evidence
  Trending up     - duty >= 8% over expected on the last two blocks, or 3-block average >= 8% over,
                    or 3-block average box temp >= 1.0 F warmer than expected
  Normal          - otherwise
  (no badge)      - the current setting's baseline is provisional or building ("Learning <setting>")
Display only: nothing here switches any equipment."""
import json, math, os
from pathlib import Path
import numpy as np
import pandas as pd

TZ = "America/Nassau"
HERE = Path(os.path.dirname(os.path.abspath(__file__)))
STATE = Path(os.environ.get("FB_STATE", str(HERE / "state")))
POWER = Path(os.environ.get("FB_DATA", str(Path.home() / "power")))
WX = Path.home() / "wx"
AMB_F = STATE / "refrig_amb_hours.json"
FZ_HOURS_F = STATE / "freezer_hours.json"
FR_HOURS_F = STATE / "fridge_hours.json"
MODEL_F = STATE / "refrig_model.json"
TREND_F = STATE / "refrig_trend.json"
CYC_F = {"fridge": STATE / "fridge_cycles.json", "freezer": STATE / "freezer_cycles.json", "chest": STATE / "chest_cycles.json"}

SETTLE_H = 12          # hours after a setting change that are never baseline
SETTLE_H_FRIDGE = 24   # Dec 23, 2026: fridge settles 24 h (post-defrost pull-down ran past 12 h and skewed the expected line)


def settle_h(unit):
    """Settle window (h) after a setting change / defrost back-on for this unit."""
    return SETTLE_H_FRIDGE if unit == "fridge" else SETTLE_H

MIN_H = 18             # clean hours for a ready baseline
PROV_H = 8             # clean hours for a provisional expected value (shown, no status badge)
BASE_MAX_H = 72        # earliest clean post-defrost hours used as the healthy reference
CHEST_DAYS = 14
MIN_DUTY_MIN = 30      # minutes of classified duty data for an hour to count
OUTLIER_F = 3.0        # box more than this above the candidate median = anomaly
SPREAD_F = 3.0
DUTY_SLOPE_MAX = 4.0
TEMP_SLOPE_MIN = 0.10
TEMP_SLOPE_MAX = 1.0
SLOPE_DEAD = 0.05      # fitted temp slopes at or below this are not trusted (fall back, never flat)
REF_CAB_F = 80.0       # reference cabin temperature for setting monotonicity
TAU = {"fridge": 8.0, "freezer": 3.0, "chest": 3.0}
FALLBACK_TEMP_SLOPE = {"fridge": 0.509, "freezer": 0.694, "chest": 0.5}
TREND_PCT = 8.0
FROST_PCT = 15.0
WARM_F = 1.0
BLOCK_MIN_H = 12
KEEP_DAYS = 35
# colder direction: higher fridge step / higher freezer dial = colder
COLDER_IS_HIGHER = {"fridge": True, "freezer": True}
FZ_DEFAULT_EXCLUDE = [
    ["2026-12-18 07:30", "2026-12-18 11:30", "Dec 18 low-SOC BMS cutoff (7:43-8:28 AM) and recovery"],
    ["2026-12-18 11:00", "2026-12-19 03:00", "Dec 18 freezer defrost and pull-down"],
]
UNIT_NAME = {"fridge": "Fridge", "freezer": "Freezer", "chest": "Chest Freezer"}


def _et(s):
    return pd.Timestamp(s).tz_localize(TZ).tz_convert("UTC")


def hkey(h):
    return h.strftime("%Y-%m-%dT%H:00Z")


def jread(p, default=None):
    try:
        with open(p) as fh:
            return json.load(fh)
    except Exception:
        return default


def jwrite(p, obj):
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w") as fh:
        json.dump(obj, fh, separators=(",", ":"))
    os.replace(tmp, p)


def setting_label(unit, v):
    if v is None:
        return ""
    if unit == "fridge":
        if v == 0:
            return "Off"
        return "Max cold" if v == 9 else ("Warmest" if v == 1 else "Step %d" % v)
    if unit == "freezer":
        return "Dial %d" % v
    return ""


def load_setting(unit):
    """(history [{t, v, by}], exclude [(a, b, note)]) in UTC. Chest: no history; outage spans only."""
    if unit == "chest":
        ex = []
        for u in ("fridge", "freezer"):
            for a, b, note in load_setting(u)[1]:
                low = note.lower()
                if ("bms" in low or "cutoff" in low or "outage" in low) and not any(a == x[0] and b == x[1] for x in ex):
                    ex.append((a, b, note))
        return [], ex
    fname, key = ("fridge_setting.json", "step") if unit == "fridge" else ("freezer_setting.json", "value")
    st = jread(STATE / fname, {}) or {}
    hist = []
    for h in st.get("history") or []:
        try:
            hist.append({"t": _et(h["from_et"]), "v": int(h[key]), "by": h.get("by", "")})
        except Exception:
            continue
    hist.sort(key=lambda z: z["t"])
    raw = [list(e) for e in (st.get("exclude_et") or [])]
    if unit == "freezer":
        for e in FZ_DEFAULT_EXCLUDE:
            if not any(x[0] == e[0] and x[1] == e[1] for x in raw):
                raw.append(e)
    ex = []
    for e in raw:
        try:
            ex.append((_et(e[0]), _et(e[1]), str(e[2]) if len(e) > 2 else ""))
        except Exception:
            continue
    if unit == "fridge":
        # Dec 21, 2026: fridge step 0 = Off (switched off for a defrost). Each Off span in the history becomes a
        # defrost span (start -> the time it was switched back on, or far future while still Off), so Off hours are never
        # baseline or status hours and the hours after it is switched back on start a new post-defrost epoch.
        for i, h in enumerate(hist):
            if h["v"] != 0:
                continue
            b = hist[i + 1]["t"] if i + 1 < len(hist) else pd.Timestamp("2100-01-01", tz="UTC")
            if not any(a == h["t"] for a, _, _ in ex):
                ex.append((h["t"], b, "fridge Off (defrost), from the recorded setting"))
        ex.sort(key=lambda x: x[0])
    return hist, ex


def setting_at(hist, t):
    s = None
    for h in hist:
        if h["t"] <= t:
            s = h
        else:
            break
    return s


def excluded(ex, h, e):
    return any(h < xb and e > xa for xa, xb, _ in ex)


# ------------------------------------------------------------------ hourly ambient + box temperatures (cached)
_PCOLS = ("time_utc", "inside_f", "inside_age_s", "fridge_f", "fridge_age_s", "legacy_fridge_f", "freezer_f",
          "freezer_age_s", "legacy_freezer_f", "chest_f", "chest_age_s", "legacy_chest_f")


def _power_day(d):
    for suf in (".csv", ".csv.gz"):
        f = POWER / (d + suf)
        if f.exists():
            try:
                return pd.read_csv(f, usecols=lambda c: c in _PCOLS, low_memory=False)
            except Exception:
                return None
    return None


def _wx_day(d):
    f = WX / ("outside-%s.csv" % d)
    if not f.exists():
        return None
    try:
        return pd.read_csv(f, usecols=lambda c: c in ("time_utc", "temp_k"))
    except Exception:
        return None


def _hour_means(df, end_utc):
    df = df.copy()
    df["t"] = pd.to_datetime(df.time_utc, utc=True, format="ISO8601", errors="coerce")
    df = df.dropna(subset=["t"]).set_index("t").sort_index()
    df = df[df.index < end_utc]
    for c in df.columns:
        if c != "time_utc":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    out = pd.DataFrame(index=df.index)
    if "inside_f" in df:
        cab = df["inside_f"]
        if "inside_age_s" in df:
            cab = cab.where(df["inside_age_s"].isna() | (df["inside_age_s"] <= 900))
        out["inside"] = cab.where((cab > 40) & (cab < 120))
    for u, col in (("fridge", "fridge_f"), ("freezer", "freezer_f"), ("chest", "chest_f")):
        if col in df:
            s = df[col]
            if col.replace("_f", "_age_s") in df:
                s = s.where(df[col.replace("_f", "_age_s")] <= 300)
            leg = "legacy_" + col
            if leg in df:
                s = s.fillna(df[leg])
            out[u] = s.where((s > -40) & (s < 110))
    return out.resample("1h").mean()


def amb_hours(end_utc, days=32, update=True):
    """{hour_key: [inside, outside, fridge, freezer, chest, ew_fridge, ew_freezer]} (F, hourly means; ew = cabin EWMA
    on hourly means with tau 8 h / 3 h). Cached in state/refrig_amb_hours.json; recomputes the last 3 h and missing days."""
    cache = jread(AMB_F, {}) or {}
    hrs = cache.get("hours") or {}
    if update:
        start = (end_utc - pd.Timedelta(days=days)).floor("D")
        lastfull = end_utc.floor("h")
        need_days = set()
        h = start
        while h < lastfull:
            k = hkey(h)
            if k not in hrs or h >= lastfull - pd.Timedelta(hours=3):
                need_days.add(h.strftime("%Y-%m-%d"))
            h += pd.Timedelta(hours=1)
        for d in sorted(need_days):
            p = _power_day(d)
            w = _wx_day(d)
            hm = _hour_means(p, end_utc) if p is not None and len(p) else pd.DataFrame()
            om = None
            if w is not None and len(w):
                w["t"] = pd.to_datetime(w.time_utc, utc=True, format="ISO8601", errors="coerce")
                w = w.dropna(subset=["t"]).set_index("t").sort_index()
                w = w[w.index < end_utc]
                om = (pd.to_numeric(w["temp_k"], errors="coerce") - 273.15) * 9 / 5 + 32
                om = om.where((om > 30) & (om < 120)).resample("1h").mean()
            idx = set(hm.index) | (set(om.index) if om is not None else set())
            for t in idx:
                if t >= lastfull:
                    continue
                row = []
                for c in ("inside",):
                    v = hm[c].get(t) if c in hm else None
                    row.append(None if v is None or not np.isfinite(v) else round(float(v), 2))
                v = om.get(t) if om is not None else None
                row.append(None if v is None or not np.isfinite(v) else round(float(v), 2))
                for c in ("fridge", "freezer", "chest"):
                    v = hm[c].get(t) if c in hm else None
                    row.append(None if v is None or not np.isfinite(v) else round(float(v), 3))
                hrs[hkey(t)] = row
        # cabin EWMA on the hourly means (gap > 2 h restarts; first tau after a restart is blank)
        keys = sorted(hrs)
        for j, tau in ((5, TAU["fridge"]), (6, TAU["freezer"])):
            s = None; last = None; valid_from = None
            al = 1 - math.exp(-1.0 / tau)
            for k in keys:
                row = hrs[k]
                while len(row) < 7:
                    row.append(None)
                t = pd.Timestamp(k)
                c = row[0]
                if c is not None:
                    if s is None or last is None or (t - last) > pd.Timedelta(hours=2):
                        s = c; valid_from = t + pd.Timedelta(hours=tau)
                    else:
                        gap_h = (t - last).total_seconds() / 3600
                        s += (c - s) * (1 - math.exp(-gap_h / tau))
                    last = t
                ok = s is not None and last is not None and (t - last) <= pd.Timedelta(hours=2) and t >= valid_from
                row[j] = round(s, 2) if ok else None
        cut = hkey(end_utc - pd.Timedelta(days=KEEP_DAYS))
        hrs = {k: v for k, v in hrs.items() if k >= cut}
        try:
            jwrite(AMB_F, {"hours": hrs, "updated_utc": end_utc.isoformat()})
        except Exception:
            pass
    return hrs


AMB_IX = {"inside": 0, "outside": 1, "fridge": 2, "freezer": 3, "chest": 4}
EW_IX = {"fridge": 5, "freezer": 6, "chest": 6}


# ------------------------------------------------------------------ hourly duty per unit
def hour_duty(unit):
    """{hour_key: (duty_pct, weight_min)} from the caches written by fridge_badge.py / freezer_duty.py."""
    out = {}
    if unit == "fridge":
        for k, v in ((jread(FR_HOURS_F, {}) or {}).get("hours") or {}).items():
            if v and v[1] and v[1] >= 1:
                out[k] = (100.0 * v[0] / v[1], float(v[1]))
    else:
        j = 0 if unit == "freezer" else 2
        for k, v in ((jread(FZ_HOURS_F, {}) or {}).get("hours") or {}).items():
            if v and v[j] is not None and v[j + 1]:
                out[k] = (100.0 * v[j], float(v[j + 1]))
    return out


def store_hours_freezer(rows, keep_days=KEEP_DAYS):
    """rows: {hour_key: [freezer_on_frac, freezer_min, chest_on_frac, chest_min]}"""
    c = jread(FZ_HOURS_F, {}) or {}
    h = c.get("hours") or {}
    h.update(rows)
    if h:
        cut = hkey(pd.Timestamp(max(h)) - pd.Timedelta(days=keep_days))
        h = {k: v for k, v in h.items() if k >= cut}
    jwrite(FZ_HOURS_F, {"hours": h, "updated_utc": pd.Timestamp.now(tz="UTC").isoformat()})


def store_cycles(unit, runs, keep_days=KEEP_DAYS):
    """runs: list of (on_utc Timestamp, minutes, cooling_f_per_min or None). Keyed by start minute."""
    f = CYC_F[unit]
    c = jread(f, {}) or {}
    r = c.get("runs") or {}
    for on, dur, rate in runs:
        r[on.strftime("%Y-%m-%dT%H:%MZ")] = [round(float(dur), 2), None if rate is None or not np.isfinite(rate) else round(float(rate), 4)]
    if r:
        cut = (pd.Timestamp(max(r)) - pd.Timedelta(days=keep_days)).strftime("%Y-%m-%dT%H:%MZ")
        r = {k: v for k, v in r.items() if k >= cut}
    jwrite(f, {"runs": r, "updated_utc": pd.Timestamp.now(tz="UTC").isoformat()})


def load_cycles(unit):
    return (jread(CYC_F[unit], {}) or {}).get("runs") or {}


def cool_rate(temp, on, off):
    """Pull-down rate F/min for one on-cycle: highest reading from 1 min before to 3 min after the start minus the
    lowest from 1 min before to 4 min after the end (the RuuviTags lag the compressor by a few minutes), / minutes."""
    try:
        dur = (off - on).total_seconds() / 60
        if dur <= 0:
            return None
        pk = temp[on - pd.Timedelta(minutes=1):on + pd.Timedelta(minutes=3)].max()
        tr = temp[off - pd.Timedelta(minutes=1):off + pd.Timedelta(minutes=4)].min()
        if pk is None or tr is None or not np.isfinite(pk) or not np.isfinite(tr):
            return None
        return (float(pk) - float(tr)) / dur
    except Exception:
        return None


def on_runs_from_state(state_1min, temp_1min=None, min_len=2, max_len=600):
    """Completed on-cycles from a 1-min series (1 on, 0 off, NaN unknown): runs of 1 with an off minute right before
    and right after and no unknown minute inside. Cooling rate = temperature drop over the run / minutes."""
    v = state_1min.values
    t = state_1min.index
    out = []
    n = len(v)
    i = 0
    while i < n:
        if v[i] == 1 and i > 0 and v[i - 1] == 0:
            j = i
            while j + 1 < n and v[j + 1] == 1:
                j += 1
            if j + 1 < n and v[j + 1] == 0:
                L = j - i + 1
                if min_len <= L <= max_len:
                    rate = cool_rate(temp_1min, t[i], t[j] + pd.Timedelta(minutes=1)) if temp_1min is not None else None
                    out.append((t[i], float(L), rate))
            i = j + 1
        else:
            i += 1
    return out


# ------------------------------------------------------------------ baseline selection
def is_defrost(note):
    return "defrost" in (note or "").lower()


def defrost_ends(ex):
    """Sorted end times of the recorded defrost spans (each starts a new epoch)."""
    return sorted(b for a, b, note in ex if is_defrost(note))


def epoch_of(ends, h):
    """Number of defrost spans that ended at or before h."""
    n = 0
    for b in ends:
        if b <= h:
            n += 1
    return n


def _settled_at(hist, h, v, unit=None):
    """True when hour [h, h+1) is fully inside one setting segment at value v and past its settle window."""
    e = h + pd.Timedelta(hours=1)
    s0 = setting_at(hist, h)
    s1 = setting_at(hist, e - pd.Timedelta(seconds=1))
    if s0 is None or s0 is not s1 or s0["v"] != v:
        return False
    return h >= s0["t"] + pd.Timedelta(hours=settle_h(unit))


def _hour_ok(hd, amb, unit, k):
    """Completeness: duty from >= MIN_DUTY_MIN minutes and a box temperature."""
    d = hd.get(k)
    r = amb.get(k)
    if d is None or d[1] < MIN_DUTY_MIN or not (0.0 <= d[0] <= 100.0):
        return False
    if not r or len(r) <= AMB_IX[unit] or r[AMB_IX[unit]] is None:
        return False
    return True


def reject_outliers(unit, keys, hd, amb):
    """(kept, rejected) - drop hours whose box temperature is > OUTLIER_F above the median of the candidates, or whose
    duty is far outside their spread (robust: > max(30 points, 4 MADs) from the median)."""
    if not keys:
        return [], []
    bi = AMB_IX[unit]
    box = np.array([amb[k][bi] for k in keys], float)
    duty = np.array([hd[k][0] for k in keys], float)
    bmed = float(np.median(box))
    dmed = float(np.median(duty))
    mad = float(np.median(np.abs(duty - dmed))) * 1.4826
    dlim = max(30.0, 4.0 * mad)
    kept, rej = [], []
    for k, b, d in zip(keys, box, duty):
        if b > bmed + OUTLIER_F or abs(d - dmed) > dlim:
            rej.append(k)
        else:
            kept.append(k)
    return kept, rej


def baseline_hours(unit, hist, ex, keys, end_utc, v, hd, amb, current=False):
    """Clean baseline hour keys for setting v -> (keys, info). See the module docstring."""
    last_full = end_utc.floor("h")
    a24 = end_utc - pd.Timedelta(days=1)
    info = {"epoch_from_utc": None, "rejected": 0, "candidates": 0}
    if unit == "chest":
        cand = []
        for k in keys:
            h = pd.Timestamp(k)
            e = h + pd.Timedelta(hours=1)
            if e > a24 or h < a24 - pd.Timedelta(days=CHEST_DAYS):
                continue
            if excluded(ex, h, e) or not _hour_ok(hd, amb, unit, k):
                continue
            cand.append(k)
        kept, rej = reject_outliers(unit, sorted(cand), hd, amb)
        info.update(rejected=len(rej), candidates=len(cand))
        return kept, info
    ends = defrost_ends(ex)
    by_epoch = {}
    for k in keys:
        h = pd.Timestamp(k)
        e = h + pd.Timedelta(hours=1)
        if e > last_full + pd.Timedelta(seconds=1):
            continue
        if not _settled_at(hist, h, v, unit):
            continue
        if excluded(ex, h, e) or not _hour_ok(hd, amb, unit, k):
            continue
        by_epoch.setdefault(epoch_of(ends, h), []).append(k)
    cur_ep = len(ends)
    if current:
        eps = [cur_ep]
    else:
        eps = sorted(by_epoch, reverse=True)
    for ep in eps:
        cand = sorted(by_epoch.get(ep, []))
        kept, rej = reject_outliers(unit, cand, hd, amb)
        kept = kept[:BASE_MAX_H]
        if current or len(kept) >= MIN_H:
            info.update(rejected=len(rej), candidates=len(cand),
                        epoch_from_utc=(ends[ep - 1].isoformat() if ep > 0 else None))
            return kept, info
    return [], info


def clean_hours(unit, hist, ex, keys, end_utc, v, hd=None, amb=None):
    """Backward-compatible: the baseline hour keys for setting v (used by fridge_badge.py for its run-length base)."""
    if hd is None:
        hd = hour_duty(unit)
    if amb is None:
        amb = amb_hours(end_utc, update=False)
    cur = setting_at(hist, end_utc) if hist else None
    ks = sorted(set(hd) | set(amb))
    return baseline_hours(unit, hist, ex, ks, end_utc, v, hd, amb, current=(cur is not None and cur["v"] == v))[0]


# ------------------------------------------------------------------ models
def _wfit(x, y, w):
    x = np.asarray(x, float); y = np.asarray(y, float); w = np.asarray(w, float)
    W = w.sum()
    xm = (w * x).sum() / W; ym = (w * y).sum() / W
    vx = (w * (x - xm) ** 2).sum()
    b = (w * (x - xm) * (y - ym)).sum() / vx if vx > 0 else 0.0
    return xm, ym, b


def fit_duty(pts, min_n=PROV_H):
    """pts: [(cabin, duty, weight, box)] -> model dict or None (< min_n hours).
    ambient   : weighted linear fit duty = a + b * cabin (>= MIN_H hours, >= SPREAD_F cabin spread, 0 < b <= 4 %/F)
    heat-leak : otherwise the clean weighted mean, scaled with the heat leak (cabin - box) relative to the baseline's
                own mean cabin and box temperatures (factor 0.6-1.5), so the expected duty still follows the cabin
    mean      : no cabin / box data"""
    if len(pts) < min_n:
        return None
    w = np.array([p[2] for p in pts], float)
    y = np.array([p[1] for p in pts], float)
    mean = float((w * y).sum() / w.sum())
    xs = [p for p in pts if p[0] is not None]
    m = {"mode": "mean", "a": round(mean, 3), "b": 0.0, "hours": len(pts), "mean_pct": round(mean, 2), "spread_f": None,
         "cab_lo": None, "cab_hi": None, "cab_ref": None, "box_ref": None}
    if len(xs) >= min_n:
        x = np.array([p[0] for p in xs], float)
        ww = np.array([p[2] for p in xs], float)
        lo, hi = float(np.percentile(x, 10)), float(np.percentile(x, 90))
        m.update(spread_f=round(hi - lo, 2), cab_lo=round(float(x.min()), 2), cab_hi=round(float(x.max()), 2))
        bx = [p[3] for p in xs if len(p) > 3 and p[3] is not None]
        if len(bx) >= min_n:
            cab_ref = float((ww * x).sum() / ww.sum()); box_ref = float(np.mean(bx))
            if cab_ref - box_ref >= 10:
                m.update(mode="heat-leak", cab_ref=round(cab_ref, 2), box_ref=round(box_ref, 2))
        if hi - lo >= SPREAD_F and len(xs) >= MIN_H:
            xm, ym, b = _wfit(x, [p[1] for p in xs], ww)
            if b > 0:   # a negative fit (more cabin heat, less duty) is not physical: keep the heat-leak mean
                b = min(b, DUTY_SLOPE_MAX)
                m.update(mode="ambient", a=round(ym - b * xm, 3), b=round(b, 4))
    return m


def eval_duty(m, cab):
    if m is None:
        return None
    if m["mode"] == "ambient":
        if cab is None:
            cab = (m["cab_lo"] + m["cab_hi"]) / 2
        x = min(max(cab, m["cab_lo"] - 3), m["cab_hi"] + 3)
        return min(max(m["a"] + m["b"] * x, 0.0), 100.0)
    if m["mode"] == "heat-leak" and cab is not None:
        f = (cab - m["box_ref"]) / (m["cab_ref"] - m["box_ref"])
        return min(max(m["mean_pct"] * min(max(f, 0.6), 1.5), 0.0), 100.0)
    return min(max(m["mean_pct"], 0.0), 100.0)


def _phys_slope(b):
    return min(max(b, TEMP_SLOPE_MIN), TEMP_SLOPE_MAX)


def fit_temp(unit, by_setting_pts, min_n=PROV_H):
    """by_setting_pts: {v: [(ew, box)]} -> {v: model or None}. The slope is always physical (never 0)."""
    num = den = 0.0
    npts = 0
    for v, pts in by_setting_pts.items():
        if len(pts) < MIN_H:
            continue
        x = np.array([p[0] for p in pts]); y = np.array([p[1] for p in pts])
        num += ((x - x.mean()) * (y - y.mean())).sum(); den += ((x - x.mean()) ** 2).sum(); npts += len(pts)
    pooled = None
    if den > 0 and npts >= 2 and math.sqrt(den / npts) >= 1.0:
        p = num / den
        if p > SLOPE_DEAD:
            pooled = _phys_slope(p)
    out = {}
    for v, pts in by_setting_pts.items():
        if len(pts) < min_n:
            out[v] = None
            continue
        x = np.array([p[0] for p in pts]); y = np.array([p[1] for p in pts])
        lo, hi = float(np.percentile(x, 10)), float(np.percentile(x, 90))
        xm, ym = float(x.mean()), float(y.mean())
        b = None
        mode = ""
        if hi - lo >= SPREAD_F and len(pts) >= MIN_H:
            _, _, bf = _wfit(x, y, np.ones(len(x)))
            if bf > SLOPE_DEAD:
                b, mode = _phys_slope(bf), "setting slope"
        if b is None and pooled is not None:
            b, mode = pooled, "setting intercept, pooled slope"
        if b is None:
            b, mode = FALLBACK_TEMP_SLOPE[unit], "setting intercept, default slope"
        resid = y - (ym + b * (x - xm))
        out[v] = {"a": round(ym - b * xm, 3), "b": round(b, 4), "mode": mode, "hours": len(pts),
                  "spread_f": round(hi - lo, 2), "resid_sd_f": round(float(resid.std()), 3), "box_mean_f": round(ym, 2),
                  "ew_mean_f": round(xm, 2)}
    return out


def enforce_monotonic(unit, temp_models, cur_v, ref=REF_CAB_F):
    """A colder setting never predicts a warmer box than a warmer one at the reference cabin temperature.
    The current setting is the anchor; others are shifted (intercept only) if they break the order."""
    if unit not in COLDER_IS_HIGHER:
        return temp_models
    vs = sorted(v for v, m in temp_models.items() if m is not None and v is not None)
    if not vs:
        return temp_models
    pred = {v: temp_models[v]["a"] + temp_models[v]["b"] * ref for v in vs}
    anchor = cur_v if cur_v in pred else vs[-1]
    i0 = vs.index(anchor)
    # colder side (higher v): each must be <= the next warmer one
    for i in range(i0 + 1, len(vs)):
        lim = pred[vs[i - 1]]
        if pred[vs[i]] > lim:
            d = pred[vs[i]] - lim
            pred[vs[i]] = lim
            m = temp_models[vs[i]]; m["a"] = round(m["a"] - d, 3); m["mode"] += ", shifted for setting order"
    # warmer side (lower v): each must be >= the next colder one
    for i in range(i0 - 1, -1, -1):
        lim = pred[vs[i + 1]]
        if pred[vs[i]] < lim:
            d = lim - pred[vs[i]]
            pred[vs[i]] = lim
            m = temp_models[vs[i]]; m["a"] = round(m["a"] + d, 3); m["mode"] += ", shifted for setting order"
    return temp_models


def _fmt_et(t):
    return None if t is None else pd.Timestamp(t).tz_convert(TZ).strftime("%Y-%m-%d %H:%M")


def analyze(unit, end_utc, hd=None, amb=None, cabin24=None):
    """Baselines, current expected values and the three 24 h status blocks for one unit."""
    if hd is None:
        hd = hour_duty(unit)
    if amb is None:
        amb = amb_hours(end_utc, update=False)
    hist, ex = load_setting(unit)
    keys = sorted(set(hd) | set(amb))
    cur = setting_at(hist, end_utc) if hist else None
    if hist and cur is None:
        cur = hist[0]
    cur_v = cur["v"] if cur else None
    a24 = end_utc - pd.Timedelta(days=1)
    ends = defrost_ends(ex) if unit != "chest" else []
    last_def = ends[-1] if ends else None
    vals = sorted({h["v"] for h in hist}) if unit != "chest" else [None]
    vals = [v for v in vals if not (unit == "fridge" and v == 0)]   # Off is never a baseline setting
    is_off = unit == "fridge" and cur_v == 0
    bi, ei = AMB_IX[unit], EW_IX[unit]
    duty_models, temp_pts, base_keys, base_info = {}, {}, {}, {}
    for v in vals:
        ck, info = baseline_hours(unit, hist, ex, keys, end_utc, v, hd, amb, current=(unit == "chest" or v == cur_v))
        base_keys[v] = ck
        base_info[v] = info
        duty_models[v] = fit_duty([((amb.get(k) or [None])[0], hd[k][0], hd[k][1], (amb.get(k) or [None] * 7)[bi]) for k in ck])
        temp_pts[v] = [(amb[k][ei], amb[k][bi]) for k in ck if len(amb.get(k) or []) > ei and amb[k][ei] is not None]
    temp_models = enforce_monotonic(unit, fit_temp(unit, temp_pts), cur_v)
    n_cur = len(base_keys.get(cur_v, []))
    state = "ready" if n_cur >= MIN_H else ("provisional" if n_cur >= PROV_H else "building")
    if is_off:
        state = "off"
    ready_v = {v for v in vals if len(base_keys.get(v, [])) >= MIN_H}

    def setting_v(h):
        if unit == "chest":
            return None
        s = setting_at(hist, h)
        return s["v"] if s else None

    def exp_hour(k):
        """(expected duty, expected temp) for one hour, at the setting in force then (any learned model)."""
        h = pd.Timestamp(k)
        v = setting_v(h)
        if unit != "chest" and v is None:
            return None, None
        r = amb.get(k) or [None] * 7
        ed = eval_duty(duty_models.get(v), r[0])
        tm = temp_models.get(v)
        et = (tm["a"] + tm["b"] * r[ei]) if tm and len(r) > ei and r[ei] is not None else None
        return ed, et

    if cabin24 is None:
        cv = [amb[k][0] for k in keys if k in amb and amb[k][0] is not None and pd.Timestamp(k) >= a24.floor("h")]
        cabin24 = float(np.mean(cv)) if cv else None
    cur_model = duty_models.get(cur_v)
    expected = None if is_off else eval_duty(cur_model, cabin24)
    # current expected box temperature from the latest cabin EWMA
    exp_temp = None
    tm = None if is_off else temp_models.get(cur_v)
    if tm:
        for k in reversed(keys):
            r = amb.get(k)
            if r and len(r) > ei and r[ei] is not None:
                exp_temp = round(tm["a"] + tm["b"] * r[ei], 2)
                break
    blocks = []
    for b in range(3):
        e = end_utc - pd.Timedelta(days=b); s = e - pd.Timedelta(days=1)
        act_on = act_w = exp_on = exp_w = 0.0
        td = []
        nmod = 0
        for k in keys:
            h = pd.Timestamp(k)
            if h < s.floor("h") or h + pd.Timedelta(hours=1) > e.ceil("h"):
                continue
            if excluded(ex, h, h + pd.Timedelta(hours=1)):
                continue
            if last_def is not None and h < last_def:
                continue   # never judge the unit on pre-defrost hours
            v = setting_v(h)
            if unit != "chest":
                if v is None or not _settled_at(hist, h, v, unit):
                    continue
            if v not in ready_v:
                continue   # no status from provisional / building baselines
            ed, et = exp_hour(k)
            if k in hd and hd[k][1] >= MIN_DUTY_MIN:
                act_on += hd[k][0] * hd[k][1]; act_w += hd[k][1]
                if ed is not None:
                    exp_on += ed * hd[k][1]; exp_w += hd[k][1]; nmod += 1
            r = amb.get(k)
            if et is not None and r and r[bi] is not None:
                td.append(r[bi] - et)
        duty = act_on / act_w if act_w else None
        expd = exp_on / exp_w if exp_w else None
        drift = None
        if nmod >= BLOCK_MIN_H and duty is not None and expd is not None and expd >= 5:
            drift = 100.0 * (duty / expd - 1.0)
        blocks.append({"from_utc": s.isoformat(), "to_utc": e.isoformat(),
                       "duty_pct": None if duty is None else round(duty, 1),
                       "expected_pct": None if expd is None else round(expd, 1),
                       "duty_drift_pct": None if drift is None else round(drift, 1),
                       "temp_drift_f": round(float(np.mean(td)), 2) if len(td) >= BLOCK_MIN_H else None,
                       "hours": nmod})
    bk = base_keys.get(cur_v, [])
    return {"unit": unit, "off": bool(is_off),
            "setting": None if cur is None else {"value": cur_v, "label": setting_label(unit, cur_v), "since_et": _fmt_et(cur["t"])},
            "expected_pct": None if expected is None else round(expected, 1),
            "expected_temp_f": exp_temp,
            "cabin_24h_f": None if cabin24 is None else round(cabin24, 1),
            "duty_model": cur_model, "duty_models": {str(k): m for k, m in duty_models.items()},
            "temp_models": {str(k): m for k, m in temp_models.items()},
            "clean_hours": n_cur, "min_hours": MIN_H, "prov_hours": PROV_H,
            "baseline_state": state, "building": state != "ready",
            "baseline_from_et": _fmt_et(pd.Timestamp(bk[0])) if bk else None,
            "baseline_to_et": _fmt_et(pd.Timestamp(bk[-1]) + pd.Timedelta(hours=1)) if bk else None,
            "baseline_rejected": (base_info.get(cur_v) or {}).get("rejected", 0),
            "last_defrost_end_et": _fmt_et(last_def),
            "blocks": blocks, "_exp_hour": exp_hour, "_hist": hist, "_ex": ex, "_base_keys": base_keys}


def learning_label(an):
    if an.get("off"):
        return "Off"
    s = an.get("setting")
    return "Learning %s" % s["label"] if s and s.get("label") else "Building"


def trend_status(an, frost_evidence=False):
    """(status, level, why) from analyze() blocks. frost_evidence: the unit-specific second condition."""
    if an.get("off") or an["baseline_state"] == "off":
        return "Off", "slate", "fridge switched off (recorded setting Off)"
    if an["baseline_state"] != "ready":
        return "", "", "%s baseline (%d of %d clean hours)" % (an["baseline_state"], an["clean_hours"], MIN_H)
    d = [b["duty_drift_pct"] for b in an["blocks"]]
    t = [b["temp_drift_f"] for b in an["blocks"]]
    dv = [x for x in d if x is not None]
    tv = [x for x in t if x is not None]
    d3 = float(np.mean(dv)) if len(dv) >= 2 else None
    t3 = float(np.mean(tv)) if len(tv) >= 2 else None
    if d3 is not None and d3 >= FROST_PCT and d[0] is not None and d[0] >= FROST_PCT and frost_evidence:
        return "Check for frost", "amber", "duty %.0f%% over expected for 3 days and frost evidence" % d3
    if (d[0] is not None and d[1] is not None and d[0] >= TREND_PCT and d[1] >= TREND_PCT) or (d3 is not None and d3 >= TREND_PCT):
        return "Trending up", "neutral", "duty above expected over several days"
    if t3 is not None and t3 >= WARM_F:
        return "Trending up", "neutral", "box %.1f F warmer than expected over several days" % t3
    return "Normal", "green", "within expected range"


def card_line2(an):
    if an.get("off"):
        return "Off (defrost)"
    st = an["baseline_state"]
    lab = an["setting"]["label"] if an.get("setting") else ""
    if st == "building":
        return ("Expected: building at %s" % lab) if lab else "Expected: building"
    if an["expected_pct"] is None:
        return ""
    if st == "provisional":
        return "Expected ~%.0f%% · learning" % an["expected_pct"]
    return "Expected %.0f%%" % an["expected_pct"]


def public(an):
    return {k: v for k, v in an.items() if not k.startswith("_")}
