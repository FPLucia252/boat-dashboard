"""Fridge badge for the Boat dashboard app Refrigeration tab (the owner approved go-live, Dec 16, 2026 4:01 AM ET).

Duty cycle = compressor on-time / valid logged time over the last 24 h, as a percentage.
Run detection is the same as fridge_duty.py (the E2 conditions-card method); fridge_duty.py is not changed.
"Usual" = duty over earlier clean hours at the SAME recorded thermostat setting (not the whole past week):
hours fully inside one setting, skipping the first SETTLE_H hours after a setting change and the known
disturbed spans, and not overlapping the current 24 h window; the most recent USUAL_MAX_H such hours.
Dec 21, 2026 (the owner approved): the card now compares against an EXPECTED duty for the current setting AND the
Inside cabin temperature (refrig_cond.py), and the status is multi-day (three 24 h blocks), see refrig_cond.trend_status.
Old status (kept below for reference, no longer shown):
  Check for frost  - duty 15%+ over usual AND cabin-corrected median run length (last 24 h) is 30%+ over the
                     clean baseline for this setting AND the fridge is not colder than usual at this setting
                     (the owner, Dec 18, 2026 7:20 PM ET: both duty and runs must be up; normal duty = Normal)
  Above usual      - duty 15%+ over usual (runs not long)
  Normal           - otherwise
The thermostat setting is not sensed; it is recorded by hand (state/fridge_setting.json, owner tap in the app).
Display and recorded setting only: nothing here switches any equipment.
Hourly results are cached in state/fridge_hours.json so each call only reads the last ~2 days of power logs.
Reads ~/fridge-frost/state.json (read-only) for the clean run-length baseline measured at max cold.
Runs under ~/frost-venv/bin/python as a subprocess of server.py. Prints one JSON object."""
import json, os, sys, time
from pathlib import Path
import numpy as np
import pandas as pd
import current_duty as cd   # most current duty cycle
import refrig_cond as rc   # condition-based expected duty + multi-day status (the owner approved, Dec 21, 2026 4:21 AM ET)

TZ = "America/Nassau"
HERE = Path(os.path.dirname(os.path.abspath(__file__)))
DATA = Path(os.environ.get("FB_DATA", str(Path.home() / "power")))
STATE = Path(os.environ.get("FB_STATE", str(HERE / "state")))
FROST_STATE = Path(os.environ.get("FB_FROST", str(Path.home() / "fridge-frost" / "state.json")))
SETTING_F = STATE / "fridge_setting.json"
HOURS_F = STATE / "fridge_hours.json"

DUTY_EDGE_MIN, DUTY_EDGE_MAX, DUTY_ON_MIN = 2.9, 7.0, 3.3   # same as fridge_duty.py
CAB_REF_F, CAB_SLOPE = 83.0, 0.34                           # same as the frost monitor
SETTLE_H = 12          # hours after a setting change not used for "usual"
USUAL_MIN_H = 24       # need at least a day of clean hours at this setting
USUAL_MAX_H = 168      # use the most recent week of clean hours at this setting
ABOVE = 1.15           # duty 15%+ over usual
FROST = 1.30           # run length 30%+ over clean baseline
COLDER_F = 0.5         # "colder than usual" margin on the fridge tag
KEEP_DAYS = 45
BACKFILL_FROM_UTC = "2026-12-06"

DEFAULT_SETTING = {
    "note": "Vitrifrigo DW180 thermostat, 9 steps on 5 LEDs: odd step = one LED ((step+1)/2), even step = two LEDs. 9 = LED 5 alone = max cold. Recorded by hand.",
    "history": [
        {"from_et": "2026-12-06 00:00", "step": 9, "by": "seed: max cold since before the Dec 6 defrost"},
        {"from_et": "2026-12-10 01:54", "step": 8, "by": "seed: the owner, one step warmer (LEDs 4+5)"},
        {"from_et": "2026-12-14 18:44", "step": 9, "by": "seed: the owner, back to max cold (LED 5 alone)"},
    ],
    "exclude_et": [
        ["2026-12-06 00:00", "2026-12-07 19:00", "Dec 6 defrost and Dec 7 drawer-slide work"],
        ["2026-12-13 14:00", "2026-12-13 22:00", "Dec 13 defrost and recovery"],
        ["2026-12-18 07:30", "2026-12-18 11:30", "Dec 18 low-SOC BMS cutoff (7:43-8:28 AM) and recovery"],
    ],
}


def load_setting():
    if not SETTING_F.exists():
        try:
            tmp = str(SETTING_F) + ".tmp"
            json.dump(DEFAULT_SETTING, open(tmp, "w"), indent=1)
            os.replace(tmp, SETTING_F)
        except Exception:
            pass
    try:
        s = json.load(open(SETTING_F))
        if isinstance(s, dict) and s.get("history"):
            return s
    except Exception:
        pass
    return json.loads(json.dumps(DEFAULT_SETTING))


def leds(step):
    if step == 0:
        return []   # Off: no LEDs lit
    return [(step + 1) // 2] if step % 2 else [step // 2, step // 2 + 1]


def label(step):
    if step == 0:
        return "Off"
    return "Max cold" if step == 9 else ("Warmest" if step == 1 else "Step %d of 9" % step)


def _load(start_utc, end_utc):
    parts = []
    d = start_utc.normalize()
    while d <= end_utc:
        f = DATA / (d.strftime("%Y-%m-%d") + ".csv")
        if f.exists():
            try:
                parts.append(pd.read_csv(f, usecols=lambda c_: c_ in ("time_utc", "house_load_a", "load_quality", "inside_f",
                                                     "fridge_f", "fridge_age_s", "legacy_fridge_f", "chest_f"), low_memory=False))
            except (ValueError, OSError, pd.errors.ParserError):
                pass
        d += pd.Timedelta(days=1)
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    df["t"] = pd.to_datetime(df.time_utc, utc=True, format="ISO8601", errors="coerce")
    df = df.dropna(subset=["t"]).set_index("t").sort_index().drop(columns="time_utc")
    df = df[~df.index.duplicated(keep="last")]
    for c in ("house_load_a", "inside_f", "fridge_f", "fridge_age_s", "legacy_fridge_f", "chest_f"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df[(df.index >= start_utc) & (df.index <= end_utc)]


def runs_and_valid(df, end_utc):
    """Same detection and filtering as fridge_duty.py. Returns (runs DataFrame on/off UTC + dur, valid 5 s mask)."""
    x = df["house_load_a"].where(df["load_quality"] == "ok").resample("5s").mean().interpolate(limit=3)
    valid = x.notna()
    if x.dropna().empty:
        return None, valid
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
    if on is not None and (end_utc - on) <= pd.Timedelta(minutes=45):
        runs.append((on, end_utc))
    iv = pd.DataFrame(runs, columns=["on", "off"])
    if iv.empty:
        return iv, valid
    iv["dur"] = (iv.off - iv.on).dt.total_seconds() / 60
    iv = iv.sort_values("on").reset_index(drop=True)
    vi = valid[valid].index
    gaps = [(a, b) for a, b in zip(vi[:-1], vi[1:]) if (b - a) > pd.Timedelta(minutes=2)]
    keep = []
    for i, r in iv.iterrows():
        if any(r.on < gb and r.off > ga for ga, gb in gaps):
            continue
        if r.dur < 3.0:
            prev_off = iv.off[i - 1] if i > 0 else None
            nxt_on = iv.on[i + 1] if i + 1 < len(iv) else None
            iso = ((prev_off is None or (r.on - prev_off) >= pd.Timedelta(minutes=4))
                   and (nxt_on is None or (nxt_on - r.off) >= pd.Timedelta(minutes=4)))
            if not iso:
                continue
        keep.append(i)
    return iv.loc[keep].reset_index(drop=True), valid


def tag_series(df):
    return df["fridge_f"].where(df["fridge_age_s"] <= 300, df["legacy_fridge_f"])


def hour_rows(k, valid, tag, h0, h1):
    """Per-hour [on_min, valid_min, tag_mean] for whole UTC hours in [h0, h1)."""
    out = {}
    h = h0
    while h < h1:
        e = h + pd.Timedelta(hours=1)
        on = 0.0
        for r in k.itertuples():
            s, f = max(r.on, h), min(r.off, e)
            if f > s:
                on += (f - s).total_seconds() / 60
        seg = valid[(valid.index >= h) & (valid.index < e)]
        vmin = float(seg.mean()) * 60 if len(seg) else 0.0
        tg = tag[(tag.index >= h) & (tag.index < e)].dropna()
        out[h.strftime("%Y-%m-%dT%H:00Z")] = [round(on, 2), round(vmin, 2), round(float(tg.mean()), 2) if len(tg) else None]
        h = e
    return out



def _with_current(out, df, end_utc):
    """Dec 25, 2026: add the most current duty cycle beside the 24 h duty_pct (kept for Expected / trend)."""
    if not isinstance(out, dict) or not out.get("available"):
        return out
    try:
        cur = cd.fridge_current(df, end_utc, SETTING_F)
        if cur:
            out.update(cur)
            out["duty_24h_pct"] = out.get("duty_pct")
    except Exception as e:
        sys.stderr.write("fridge_badge: current duty failed: %s: %s\n" % (type(e).__name__, e))
    return out


def main(end_utc):
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        cache = json.load(open(HOURS_F))
    except Exception:
        cache = {"hours": {}}
    hours = cache.get("hours", {})
    newest = max(hours) if hours else None
    if newest:
        start = min(pd.Timestamp(newest) - pd.Timedelta(hours=3), end_utc - pd.Timedelta(hours=30))
    else:
        start = pd.Timestamp(BACKFILL_FROM_UTC, tz="UTC")
    start = max(start, end_utc - pd.Timedelta(days=KEEP_DAYS))
    df = _load(start, end_utc)
    if df is None or df.empty:
        return {"available": False, "reason": "no power log data"}
    k, valid = runs_and_valid(df, end_utc)
    if k is None:
        return {"available": False, "reason": "no house-load data"}
    tag = tag_series(df)
    # cache whole hours from 2 h after the load start to the last whole hour before now
    h0 = (df.index[0] + pd.Timedelta(hours=2)).ceil("h")
    h1 = end_utc.floor("h")
    hours.update(hour_rows(k, valid, tag, h0, h1))
    cut = (end_utc - pd.Timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:00Z")
    hours = {h: v for h, v in hours.items() if h >= cut}
    tmp = str(HOURS_F) + ".tmp"
    json.dump({"hours": hours, "updated_utc": end_utc.isoformat()}, open(tmp, "w"), separators=(",", ":"))
    os.replace(tmp, HOURS_F)
    # completed fridge compressor runs (start, minutes, plate-tag cooling F/min) for the Frost & Efficiency trend
    try:
        cyc = []
        for r in k.itertuples():
            if r.off >= end_utc or r.dur < 1.0:
                continue
            rate = rc.cool_rate(tag.dropna(), r.on, r.off)
            cyc.append((r.on, r.dur, rate))
        rc.store_cycles("fridge", cyc)
    except Exception as e:
        sys.stderr.write("fridge_badge: cycles not stored: %s\n" % e)

    # current 24 h
    a = end_utc - pd.Timedelta(days=1)
    tot = 0.0
    for r in k.itertuples():
        s, f = max(r.on, a), min(r.off, end_utc)
        if f > s:
            tot += (f - s).total_seconds() / 60
    seg = valid[(valid.index >= a) & (valid.index < end_utc)]
    cov = float(seg.mean()) if len(seg) else 0.0
    if cov <= 0.5:
        return {"available": False, "reason": "power log coverage %.0f%% in the last 24 h" % (cov * 100)}
    duty = 100 * tot / (1440 * cov)
    k24 = k[(k.on >= a) & (k.on < end_utc)]

    # setting history
    st = load_setting()
    hist = sorted(({"t": pd.Timestamp(h["from_et"]).tz_localize(TZ).tz_convert("UTC"), "step": int(h["step"]), "by": h.get("by", "")}
                   for h in st["history"]), key=lambda z: z["t"])
    excl = [(pd.Timestamp(e[0]).tz_localize(TZ).tz_convert("UTC"), pd.Timestamp(e[1]).tz_localize(TZ).tz_convert("UTC")) for e in st.get("exclude_et", [])]
    cur = [h for h in hist if h["t"] <= end_utc]
    cur = cur[-1] if cur else hist[0]
    step = cur["step"]
    if step == 0:
        # Dec 21, 2026: fridge recorded Off (e.g. switched off for a defrost). Neutral "Off", no expected values,
        # no frost / trending status. Duty is still the measured last-24 h figure.
        return {
            "available": True, "off": True,
            "duty_pct": round(duty, 1), "usual_pct": None,
            "expected_pct": None, "expected_temp_f": None, "cabin_24h_f": None, "building": False,
            "expected": None, "status_why": "fridge switched off (recorded setting Off)",
            "line1": "Duty cycle %.0f%%" % duty, "line2": "Off (defrost)", "status": "Off", "level": "slate",
            "setting": {"step": 0, "off": True, "leds": [], "label": "Off",
                        "since_et": cur["t"].tz_convert(TZ).strftime("%Y-%m-%d %H:%M"), "by": cur["by"]},
            "stats": {"runs_24h": int(len(k24)), "cover_24h": round(cov, 3)},
        }

    def step_at(t):
        s = None
        for h in hist:
            if h["t"] <= t:
                s = h
        return s

    use = []
    for hs, v in hours.items():
        h = pd.Timestamp(hs)
        e = h + pd.Timedelta(hours=1)
        if e > a or v[1] < 30:
            continue
        s0, s1 = step_at(h), step_at(e - pd.Timedelta(seconds=1))
        if s0 is None or s0 is not s1 or s0["step"] != step:
            continue
        if h < s0["t"] + pd.Timedelta(hours=SETTLE_H):
            continue
        if any(h < xb and e > xa for xa, xb in excl):
            continue
        use.append((hs, v))
    use = sorted(use)[-USUAL_MAX_H:]
    usual = usual_tag = None
    if len(use) >= USUAL_MIN_H:
        usual = 100 * sum(v[0] for _, v in use) / sum(v[1] for _, v in use)
        tg = [v[2] for _, v in use if v[2] is not None]
        usual_tag = float(np.mean(tg)) if tg else None

    # frost check: cabin-corrected median run length vs the clean baseline for this setting
    base = None
    try:
        fs = json.load(open(FROST_STATE))
        b = fs.get("baseline") or {}
        # the frost monitor's settled baseline was measured at max cold (step 9), Dec 8-9
        if step == 9 and b.get("source") in ("settled", "override") and b.get("value"):
            base = float(b["value"])
    except Exception:
        pass
    cab = df["inside_f"]
    corr = []
    for r in k24.itertuples():
        if r.off >= end_utc or not (3.0 <= r.dur <= 40):
            continue
        c = cab[(cab.index >= r.on) & (cab.index <= r.off)].dropna()
        if len(c):
            corr.append(r.dur - CAB_SLOPE * (float(c.mean()) - CAB_REF_F))
    med_corr = float(np.median(corr)) if len(corr) >= 10 else None
    t24 = tag[(tag.index >= a) & (tag.index < end_utc)].dropna()
    tag24 = float(t24.mean()) if len(t24) else None
    long_runs = bool(base and med_corr is not None and med_corr >= FROST * base and usual_tag is not None and tag24 is not None
                     and tag24 >= usual_tag - COLDER_F)
    above = usual is not None and duty >= ABOVE * usual   # old flat rule, kept in stats only

    # ---- Dec 21, 2026: condition-based expected duty (setting + cabin temp) and multi-day status
    c24 = df["inside_f"][(df.index >= a) & (df.index < end_utc)]
    c24 = c24[(c24 > 40) & (c24 < 120)].dropna()
    cabin24 = float(c24.mean()) if len(c24) else None
    an = rc.analyze("fridge", end_utc, cabin24=cabin24)
    if base is None:
        # no frost-monitor baseline at this step: clean median cabin-corrected run length at this setting
        try:
            amb = rc.amb_hours(end_utc, update=False)
            hist_, ex_ = an["_hist"], an["_ex"]
            ck = set(rc.clean_hours("fridge", hist_, ex_, sorted(amb), end_utc, step))
            rr = []
            for kk, v in rc.load_cycles("fridge").items():
                hk = kk[:13] + ":00Z"
                if hk in ck and 3.0 <= v[0] <= 40 and amb.get(hk) and amb[hk][0] is not None:
                    rr.append(v[0] - CAB_SLOPE * (amb[hk][0] - CAB_REF_F))
            if len(rr) >= 30:
                base = round(float(np.median(rr)), 2)
        except Exception:
            pass
    b0 = an["blocks"][0]
    not_colder = (b0["temp_drift_f"] is None or b0["temp_drift_f"] >= -COLDER_F) if b0["temp_drift_f"] is not None else         (usual_tag is None or tag24 is None or tag24 >= usual_tag - COLDER_F)
    long_runs2 = bool(base and med_corr is not None and med_corr >= FROST * base and not_colder)
    # The owner's Dec 18 rule kept: frost needs both elevated (condition-adjusted) duty AND long runs / not colder.
    status, level, why = rc.trend_status(an, frost_evidence=long_runs2)
    frost = status == "Check for frost"
    line2 = rc.card_line2(an)
    if frost and med_corr is not None and base:
        line2 = line2 + " · runs %.1f min" % med_corr
    return {
        "available": True,
        "duty_pct": round(duty, 1), "usual_pct": round(usual, 1) if usual is not None else None,
        "expected_pct": an["expected_pct"], "cabin_24h_f": an["cabin_24h_f"], "building": an["building"],
        "expected": rc.public(an), "status_why": why,
        "line1": "Duty cycle %.0f%%" % duty, "line2": line2, "status": status, "level": level,
        "setting": {"step": step, "leds": leds(step), "label": label(step),
                    "since_et": cur["t"].tz_convert(TZ).strftime("%Y-%m-%d %H:%M"), "by": cur["by"]},
        "stats": {"runs_24h": int(len(k24)), "median_run_min": round(float(k24.dur.median()), 2) if len(k24) else None,
                  "median_corr_min": round(med_corr, 2) if med_corr is not None else None,
                  "frost_baseline_min": base, "tag_24h_f": round(tag24, 2) if tag24 is not None else None,
                  "usual_tag_f": round(usual_tag, 2) if usual_tag is not None else None,
                  "usual_hours": len(use), "usual_from_utc": use[0][0] if use else None, "usual_to_utc": use[-1][0] if use else None,
                  "cover_24h": round(cov, 3)},
    }


if __name__ == "__main__":
    t0 = time.time()
    if len(sys.argv) > 1:
        end = pd.Timestamp(sys.argv[1]).tz_localize(TZ).tz_convert("UTC")
    else:
        end = pd.Timestamp.now(tz="UTC").floor("min")
    try:
        out = main(end)
    except Exception as e:
        sys.stderr.write("fridge_badge: %s: %s\n" % (type(e).__name__, e))
        out = {"available": False, "reason": "error"}
    try:
        _df = _load(end - pd.Timedelta(hours=16), end)
        if _df is not None and not _df.empty:
            out = _with_current(out, _df, end)
    except Exception as e:
        sys.stderr.write("fridge_badge: current duty failed: %s: %s\n" % (type(e).__name__, e))
    out["as_of_et"] = end.tz_convert(TZ).strftime("%Y-%m-%d %H:%M")
    out["runtime_s"] = round(time.time() - t0, 1)
    print(json.dumps(out))
