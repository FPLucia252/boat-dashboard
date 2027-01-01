"""Fridge compressor duty badge (E2), computed exactly as the conditions card does.
Ported read-only from conditions_card.py (fridge_duty and helpers); that file is not modified.
Runs under ~/frost-venv/bin/python (pandas + numpy) as a subprocess of server.py, reading the Pi power logs
~/power/YYYY-MM-DD.csv (UTC days) directly. Prints one small JSON object."""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

TZ = "America/Nassau"
DATA = Path.home() / "power"

DUTY_EDGE_MIN, DUTY_EDGE_MAX = 2.9, 7.0
DUTY_ON_MIN = 3.3
DUTY_GREEN, DUTY_AMBER, DUTY_RED = "#2d8a5e", "#c98a1b", "#b5532f"
DUTY_TINT = {DUTY_GREEN: "#e8f3ed", DUTY_AMBER: "#fbf1dc", DUTY_RED: "#f8e9e3"}
DUTY_MIN_COVER = 0.80          # below this share of valid house-load data in the 8-day window, duty is unavailable


def _duty_load(end):
    end_utc = pd.Timestamp(end).tz_localize(TZ).tz_convert("UTC")
    parts = []
    for k in range(9, -1, -1):
        f = DATA / ((end_utc - pd.Timedelta(days=k)).strftime("%Y-%m-%d") + ".csv")
        if f.exists():
            try:
                parts.append(pd.read_csv(f, usecols=["time_utc", "house_load_a", "load_quality"], low_memory=False))
            except (ValueError, OSError, pd.errors.ParserError):
                continue
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    df["t"] = pd.to_datetime(df.time_utc, utc=True, format="ISO8601", errors="coerce")
    df = df.dropna(subset=["t"]).set_index("t").sort_index().drop(columns="time_utc")
    df = df[~df.index.duplicated(keep="last")]
    df["house_load_a"] = pd.to_numeric(df["house_load_a"], errors="coerce")
    df = df[(df.index <= end_utc) & (df.index >= end_utc - pd.Timedelta(days=9))]
    return df


def fridge_duty(end):
    """Duty stats as of `end` (naive ET), or None when they can't be computed."""
    df = _duty_load(end)
    if df is None or df.empty:
        return None
    x = df["house_load_a"].where(df["load_quality"] == "ok").resample("5s").mean().interpolate(limit=3)
    if x.empty or x.dropna().empty:
        return None
    end_utc = pd.Timestamp(end).tz_localize(TZ).tz_convert("UTC")
    xs = x.loc[end_utc - pd.Timedelta(days=8):]
    cover_all = float(xs.notna().mean()) if len(xs) else 0.0
    if cover_all < DUTY_MIN_COVER:
        return None
    med = x.rolling(25, center=True, min_periods=15).median()
    dd = med.rolling(6).median().shift(-8) - med.rolling(6).median().shift(2)
    vals = dd.abs().values
    sel = np.where((vals >= DUTY_EDGE_MIN) & (vals <= DUTY_EDGE_MAX))[0]
    groups = [g for g in np.split(sel, np.where(np.diff(sel) > 6)[0] + 1) if len(g)]
    ev = [(dd.index[g[np.argmax(vals[g])]], float(dd.values[g[np.argmax(vals[g])]])) for g in groups]
    runs, on = [], None
    for t, dl in ev:
        if on is None:
            if dl >= DUTY_ON_MIN:
                on = t
        elif dl < 0:
            runs.append((on, t)); on = None
    # a run still going at the card time (switch-on with no switch-off yet) counts as on up to `end`
    if on is not None and (end_utc - on) <= pd.Timedelta(minutes=45):
        runs.append((on, end_utc))
    iv = pd.DataFrame(runs, columns=["on", "off"])
    if iv.empty:
        return None
    iv["dur"] = (iv.off - iv.on).dt.total_seconds() / 60
    iv["on_et"] = iv.on.dt.tz_convert(TZ).dt.tz_localize(None)
    iv["off_et"] = iv.off.dt.tz_convert(TZ).dt.tz_localize(None)
    iv = iv.sort_values("on_et").reset_index(drop=True)
    valid = x.notna()
    vi = valid[valid].index
    gaps = [(a, b) for a, b in zip(vi[:-1], vi[1:]) if (b - a) > pd.Timedelta(minutes=2)]
    keep = []
    for i, r in iv.iterrows():
        if any(r.on < gb and r.off > ga for ga, gb in gaps):
            continue
        if r.dur < 3.0:
            prev_off = iv.off_et[i - 1] if i > 0 else None
            nxt_on = iv.on_et[i + 1] if i + 1 < len(iv) else None
            iso = ((prev_off is None or (r.on_et - prev_off) >= pd.Timedelta(minutes=4))
                   and (nxt_on is None or (nxt_on - r.off_et) >= pd.Timedelta(minutes=4)))
            if not iso:
                continue
        keep.append(i)
    k = iv.loc[keep]
    if k.empty:
        return None
    valid.index = valid.index.tz_convert(TZ).tz_localize(None)

    def duty(a, b):
        tot = 0.0
        for r in k.itertuples():
            s, e = max(r.on_et, a), min(r.off_et, b)
            if e > s:
                tot += (e - s).total_seconds() / 60
        seg = valid[(valid.index >= a) & (valid.index < b)]
        cov = float(seg.mean()) if len(seg) else 0.0
        span = (b - a).total_seconds() / 60
        return 100 * tot / (span * cov) if cov > 0.5 else np.nan

    end = pd.Timestamp(end)
    d24 = duty(end - pd.Timedelta(days=1), end)
    prev = [duty(end - pd.Timedelta(days=j + 1), end - pd.Timedelta(days=j)) for j in range(1, 8)]
    prev = [p for p in prev if np.isfinite(p)]
    s24 = k[(k.on_et >= end - pd.Timedelta(days=1)) & (k.on_et < end)]
    if not np.isfinite(d24) or len(prev) < 5:
        return None
    return dict(duty_24h=float(d24), avg_7day=float(np.mean(prev)), prev_days=len(prev),
                median_run_min=float(s24.dur.median()) if len(s24) else None, runs_24h=int(len(s24)),
                cover=round(cover_all, 3))


def badge(st):
    if st is None:
        return {"available": False, "line1": "Compressor runs: unavailable"}
    d24, p7 = st["duty_24h"], st["avg_7day"]
    ratio = d24 / p7 if p7 > 0 else 1.0
    status = "Normal" if ratio < 1.15 else ("Working harder" if ratio < 1.30 else "Much harder")
    level = "normal" if ratio < 1.15 else ("amber" if ratio < 1.30 else "red")
    return {"available": True, "line1": "Compressor runs %.0f min of every hour" % (d24 * 60 / 100),
            "line2": "Usual: %.0f min" % (p7 * 60 / 100), "status": status, "level": level,
            "stats": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in st.items()}}

if __name__ == "__main__":
    if len(sys.argv) > 1:
        end = pd.Timestamp(sys.argv[1])
    else:
        end = pd.Timestamp.now(tz=TZ).tz_localize(None).floor("min")
    try:
        st = fridge_duty(end)
    except Exception as e:
        st = None
        sys.stderr.write("fridge_duty: %s: %s\n" % (type(e).__name__, e))
    out = badge(st)
    out["as_of_et"] = str(end)
    print(json.dumps(out))
