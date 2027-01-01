"""Most current compressor duty cycle for the Boat dashboard Refrigeration cards (the owner, Dec 25, 2026:
"the goal is to show the most current duty cycle, not a total average").

Adds, next to the existing 24 h duty_pct (kept unchanged for the Expected / Normal / Trending comparison,
the hourly caches and the Frost & Efficiency trend):
  current_duty_pct, current_state (Continuous / Cycling / Off), current_window (e.g. "last 3h", "last 3 cycles"),
  current_note ("Continuous · last 3h").
- Chest freezer: chest_f temperature sawtooth. Last 3 completed peak-to-peak cycles (lookback up to 6 h).
  Cooling = peak -> trough, shortened by LAG_DIFF_MIN because the trough lags the compressor switch-off
  more than the peak lags the switch-on (checked against the Dec 24-25 overnight current steps).
  Independent of the house current, so it works during generator charging and heavy loads.
- CR90F freezer: existing temperature-confirmed off-cycle detection (freezer_duty.isotherm_off), measured over
  the most recent 3 h of usable (non-charging, non-heavy-load) time; falls back to the nearest earlier 3 h
  of usable time (up to 12 h back) when charging masks the present.
- Fridge: recorded Jumpered (C & T) -> 100 % Continuous; recorded Off -> 0 % Off; sustained pull-down of
  fridge_f -> 100 % Continuous; steady warming -> 0 % Off; otherwise shunt edges over the most recent 3 h of
  valid time (charging and heavy loads excluded, long runs kept, chest-freezer starts not counted as fridge).
Read-only."""
import json
import numpy as np
import pandas as pd

TZ = "America/Nassau"
LAG_DIFF_MIN = 2.5
CHEST_TH_F = 0.22
HEAVY_A = 45.0


def _et(t):
    return t.tz_convert(TZ).strftime("%Y-%m-%d %H:%M")


def _fmt_h(h):
    return ("%g" % round(h, 1)) + "h"


def zigzag(f, th):
    """Turning points of a 1-min series: list of (time, kind, value); kind +1 peak, -1 trough."""
    v = f.values
    t = f.index
    pts = []
    trend = 0
    hi = lo = None
    ext = None
    for i in range(len(v)):
        if not np.isfinite(v[i]):
            continue
        if hi is None:
            hi = lo = i
            continue
        if trend == 0:
            if v[i] > v[hi]:
                hi = i
            if v[i] < v[lo]:
                lo = i
            if v[hi] - v[i] >= th - 1e-9:
                pts.append((t[hi], 1, v[hi])); trend = -1; ext = i
            elif v[i] - v[lo] >= th - 1e-9:
                pts.append((t[lo], -1, v[lo])); trend = 1; ext = i
        elif trend == 1:
            if v[i] > v[ext]:
                ext = i
            elif v[ext] - v[i] >= th - 1e-9:
                pts.append((t[ext], 1, v[ext])); trend = -1; ext = i
        else:
            if v[i] < v[ext]:
                ext = i
            elif v[i] - v[ext] >= th - 1e-9:
                pts.append((t[ext], -1, v[ext])); trend = 1; ext = i
    return pts


def _pack(duty, state, window, extra=None):
    d = {"current_duty_pct": None if duty is None else round(float(duty), 1),
         "current_state": state, "current_window": window,
         "current_note": (state + " · " + window) if state and window else (state or window or "")}
    if extra:
        d.update(extra)
    return d


# ------------------------------------------------------------------ chest freezer
def chest_current(chest_f, end_utc):
    try:
        if chest_f is None:
            return {}
        c = chest_f[chest_f.index <= end_utc].dropna()
        if c.empty:
            return {}
        c = c.resample("1min").median().rolling(3, center=True, min_periods=1).median()
        c = c[c.index >= end_utc - pd.Timedelta(hours=6)].dropna()
        if len(c) < 60:
            return {}
        pts = zigzag(c, CHEST_TH_F)
        peaks = [p for p in pts if p[1] == 1]
        troughs = [p for p in pts if p[1] == -1]
        cycles = []
        for p, n in zip(peaks, peaks[1:]):
            tr = [q for q in troughs if p[0] < q[0] < n[0]]
            if not tr:
                continue
            cyc = (n[0] - p[0]).total_seconds() / 60
            cool = (tr[0][0] - p[0]).total_seconds() / 60
            amp = p[2] - tr[0][2]
            if not (25 <= cyc <= 100) or amp < 0.2:
                continue
            cycles.append({"peak": p[0], "next": n[0], "cool": cool, "cyc": cyc, "amp": amp})
        recent = c[c.index >= end_utc - pd.Timedelta(hours=3)]
        net = float(recent.iloc[-1] - recent.iloc[0]) if len(recent) > 10 else 0.0
        last_turn = pts[-1][0] if pts else None
        if len(cycles) >= 2:
            use = cycles[-3:]
            duty = 100 * sum(max(u["cool"] - LAG_DIFF_MIN, 0.0) for u in use) / sum(u["cyc"] for u in use)
            duty = min(max(duty, 0.0), 100.0)
            hrs = (use[-1]["next"] - use[0]["peak"]).total_seconds() / 3600
            state = "Continuous" if duty >= 98 else ("Off" if duty <= 2 else "Cycling")
            # the sawtooth stopped a long time ago: decide from the trend since the last turn
            if last_turn is not None and (end_utc - last_turn) > pd.Timedelta(minutes=100):
                tail = c[c.index >= last_turn]
                dn = float(tail.iloc[-1] - tail.iloc[0]) if len(tail) > 2 else 0.0
                if dn >= 1.5:
                    state, duty = "Off", 0.0
                elif dn <= -1.0:
                    state, duty = "Continuous", 100.0
            win = "last %d cycles" % len(use)
            return _pack(duty, state, win, {
                "current_cycles": [{"peak_et": _et(u["peak"]), "next_peak_et": _et(u["next"]),
                                    "cooling_min": round(u["cool"], 1), "cycle_min": round(u["cyc"], 1),
                                    "duty_pct": round(100 * max(u["cool"] - LAG_DIFF_MIN, 0.0) / u["cyc"], 1)} for u in use],
                "current_span_h": round(hrs, 2), "current_method": "chest_f sawtooth"})
        if net >= 1.5:
            return _pack(0.0, "Off", "last 3h", {"current_method": "chest_f trend, no sawtooth"})
        if net <= -1.0:
            return _pack(100.0, "Continuous", "last 3h", {"current_method": "chest_f trend, no sawtooth"})
        return {}
    except Exception as e:
        return {"current_error": "%s: %s" % (type(e).__name__, e)}


# ------------------------------------------------------------------ CR90F freezer
def _recent_usable_window(use_m, end_utc, hours=3.0, min_frac=0.6, max_back_h=12.0):
    """Latest window [b - hours, b] (b <= end) holding >= min_frac usable share. Returns (a, b) or None."""
    step = pd.Timedelta(minutes=10)
    b = end_utc
    need = hours * 60 * min_frac
    while b >= end_utc - pd.Timedelta(hours=max_back_h):
        a = b - pd.Timedelta(hours=hours)
        seg = use_m[(use_m.index >= a) & (use_m.index < b)]
        if float(seg.sum()) >= need:
            return a, b
        b = b - step
    return None


def freezer_current(fz_off_m, use_m, end_utc, freezer_f=None):
    try:
        w = _recent_usable_window(use_m, end_utc)
        if w is None:
            return {}
        a, b = w
        off = fz_off_m[(fz_off_m.index >= a) & (fz_off_m.index < b)]
        use = use_m[(use_m.index >= a) & (use_m.index < b)]
        usable = float(use.sum())
        off_min = float(off.sum())
        duty = 100 - 100 * off_min / usable if usable > 0 else None
        if duty is None:
            return {}
        duty = min(max(duty, 0.0), 100.0)
        if duty <= 2:
            state = "Off"
        elif duty >= 98 or off_min < 0.5:
            state = "Continuous"
        else:
            state = "Cycling"
        lag_h = (end_utc - b).total_seconds() / 3600
        win = "last 3h" if lag_h < 0.2 else "3h to %s" % b.tz_convert(TZ).strftime("%-I:%M %p")
        return _pack(duty, state, win, {"current_off_min": round(off_min, 1), "current_usable_min": round(usable, 1),
                                        "current_from_et": _et(a), "current_to_et": _et(b),
                                        "current_method": "shunt drops confirmed by freezer_f rise, recent usable 3 h"})
    except Exception as e:
        return {"current_error": "%s: %s" % (type(e).__name__, e)}


# ------------------------------------------------------------------ fridge
def fridge_setting_flags(setting_path, end_utc):
    try:
        s = json.load(open(setting_path))
        hist = sorted(s.get("history") or [], key=lambda h: h["from_et"])
        cur = None
        for h in hist:
            if pd.Timestamp(h["from_et"]).tz_localize(TZ).tz_convert("UTC") <= end_utc:
                cur = h
        if cur is None:
            return False, None
        return bool(cur.get("jumpered")), int(cur.get("step", 9))
    except Exception:
        return False, None


def _fridge_edges(x):
    med = x.rolling(25, center=True, min_periods=15).median()
    dd = med.rolling(6).median().shift(-8) - med.rolling(6).median().shift(2)
    vals = dd.abs().values
    sel = np.where((vals >= 2.9) & (vals <= 7.0))[0]
    groups = [g for g in np.split(sel, np.where(np.diff(sel) > 6)[0] + 1) if len(g)]
    return [(dd.index[g[np.argmax(vals[g])]], float(dd.values[g[np.argmax(vals[g])]])) for g in groups]


def fridge_runs_fixed(df, end_utc, chest_f):
    """Fridge runs from shunt edges with the Dec 25 fixes. Returns (runs list of (on, off), valid 5 s mask, x)."""
    x = df["house_load_a"].where(df["load_quality"] == "ok").resample("5s").mean().interpolate(limit=3)
    valid = x.notna() & (x >= 0) & (x <= HEAVY_A)          # charging (< 0) and heavy loads are not usable
    ev = _fridge_edges(x)
    c = None
    if chest_f is not None and chest_f.notna().any():
        c = chest_f.resample("1min").median().rolling(3, center=True, min_periods=1).median()

    def cm(a, b):
        if c is None:
            return np.nan
        s = c[a:b].dropna()
        return float(s.median()) if len(s) else np.nan

    # next off edge after each event
    offs = [t for t, dl in ev if dl < 0]
    runs, on = [], None
    for t, dl in ev:
        xv = x[t - pd.Timedelta(seconds=30):t + pd.Timedelta(seconds=30)].median()
        if not (np.isfinite(xv) and 0 <= xv <= HEAVY_A):
            continue                                         # edge inside charging / heavy load: ignore
        if dl >= 3.3 and on is None:
            chest_like = False
            if c is not None and dl <= 4.8:
                c0 = cm(t - pd.Timedelta(minutes=1), t + pd.Timedelta(minutes=1))
                cb = cm(t - pd.Timedelta(minutes=9), t - pd.Timedelta(minutes=4))
                ca = cm(t + pd.Timedelta(minutes=4), t + pd.Timedelta(minutes=9))
                if np.isfinite(c0) and np.isfinite(cb) and np.isfinite(ca):
                    warming = (c0 - cb) >= 0.15 and (ca - c0) >= -0.05
                    nxt = [o for o in offs if o > t]
                    long_run = (not nxt) or (nxt[0] - t) > pd.Timedelta(minutes=14)
                    chest_like = warming and long_run
            if chest_like:
                continue                                     # chest freezer start, not the fridge
            on = t
        elif dl < 0 and on is not None:
            runs.append((on, t)); on = None
    if on is not None:
        runs.append((on, end_utc))                           # still running: keep it, however long
    # drop runs that span a logging gap > 2 min, and very short isolated blips (as before)
    vi = x.dropna().index
    gaps = [(a, b) for a, b in zip(vi[:-1], vi[1:]) if (b - a) > pd.Timedelta(minutes=2)]
    keep = []
    for i, (a, b) in enumerate(runs):
        if any(a < gb and b > ga for ga, gb in gaps):
            continue
        dur = (b - a).total_seconds() / 60
        if dur < 3.0:
            prev_off = runs[i - 1][1] if i > 0 else None
            nxt_on = runs[i + 1][0] if i + 1 < len(runs) else None
            iso = ((prev_off is None or (a - prev_off) >= pd.Timedelta(minutes=4))
                   and (nxt_on is None or (nxt_on - b) >= pd.Timedelta(minutes=4)))
            if not iso:
                continue
        keep.append((a, b))
    return keep, valid, x


def _fridge_window(valid, end_utc):
    v = valid.astype(float)
    w = _recent_usable_window(v.resample("1min").mean(), end_utc, hours=3.0, min_frac=0.5, max_back_h=12.0)
    return w


def fridge_current(df, end_utc, setting_path):
    try:
        jumpered, step = fridge_setting_flags(setting_path, end_utc)
        tag = df["fridge_f"]
        if "fridge_age_s" in df.columns and "legacy_fridge_f" in df.columns:
            tag = tag.where(df["fridge_age_s"] <= 300, df["legacy_fridge_f"])
        tag = tag[tag.index <= end_utc].dropna().resample("1min").median().rolling(5, center=True, min_periods=1).median()
        rec = tag[tag.index >= end_utc - pd.Timedelta(hours=3)].dropna()
        net = float(rec.iloc[-1] - rec.iloc[0]) if len(rec) > 20 else None
        bump = None
        if len(rec) > 20:
            bump = float((rec - rec.cummin()).max())
        if step == 0 and not jumpered:
            return _pack(0.0, "Off", "last 3h")
        if jumpered:
            return _pack(100.0, "Continuous", "last 3h", {"current_method": "recorded jumper on compressor terminals C & T"})
        if net is not None and net <= -1.5 and bump is not None and bump <= 0.4:
            return _pack(100.0, "Continuous", "last 3h", {"current_method": "fridge_f sustained pull-down"})
        chest = df["chest_f"] if "chest_f" in df.columns else None
        runs, valid, x = fridge_runs_fixed(df, end_utc, chest)
        w = _fridge_window(valid, end_utc)
        if w is None:
            if net is not None and net >= 1.5:
                return _pack(0.0, "Off", "last 3h", {"current_method": "fridge_f steady warming"})
            return {}
        a, b = w
        vm = valid.astype(float).resample("1min").mean()
        seg = vm[(vm.index >= a) & (vm.index < b)]
        valid_min = float(seg.sum())
        on_min = 0.0
        for ra, rb in runs:
            s, f = max(ra, a), min(rb, b)
            if f > s:
                # only count the part that is valid time (approx: share of valid minutes in the run)
                sub = vm[(vm.index >= s.floor("min")) & (vm.index < f)]
                frac = float(sub.mean()) if len(sub) else 1.0
                on_min += (f - s).total_seconds() / 60 * frac
        duty = 100 * on_min / valid_min if valid_min > 0 else None
        if duty is None:
            return {}
        duty = min(max(duty, 0.0), 100.0)
        if net is not None and net >= 1.5 and duty < 10:
            duty, state = 0.0, "Off"
        elif duty >= 95:
            state = "Continuous"
        elif duty <= 2:
            state = "Off" if (net is not None and net > 0.3) else "Cycling"
        else:
            state = "Cycling"
        lag_h = (end_utc - b).total_seconds() / 3600
        win = "last 3h" if lag_h < 0.2 else "3h to %s" % b.tz_convert(TZ).strftime("%-I:%M %p")
        return _pack(duty, state, win, {"current_from_et": _et(a), "current_to_et": _et(b),
                                        "current_valid_min": round(valid_min, 1), "current_on_min": round(on_min, 1),
                                        "current_method": "shunt edges, charging/heavy loads excluded, chest starts excluded"})
    except Exception as e:
        return {"current_error": "%s: %s" % (type(e).__name__, e)}
