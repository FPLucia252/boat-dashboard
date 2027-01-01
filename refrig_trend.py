"""Refrigeration Health trend for the Boat dashboard app Refrigeration tab (clean rewrite, the owner approved Dec 21, 2026).

Daily (ET) condition-adjusted rows for the fridge, freezer and chest freezer over the last 30 days: duty vs expected
(setting + Inside cabin temperature), box temperature vs expected (cabin EWMA model per setting), cycle health
(median completed on-cycle length and cooling rate), recorded setting, plus markers for recorded defrosts / outages
(exclude_et) and setting changes, and one "health" summary per unit (status badge, plain-English reason, days since
defrost) for the Health Check card. Also writes state/refrig_model.json, the per-setting expected-temperature models
used by server.py (dashed chart lines) and conditions_card.py.
Models and rules: refrig_cond.py (single source of truth). Read only apart from its state files. Prints one JSON object.
Runs under ~/frost-venv/bin/python as a background subprocess of server.py (refrig_trend_ext.py, every 20 min)."""
import json, sys, time
import numpy as np
import pandas as pd
import refrig_cond as rc

TZ = rc.TZ
DAYS = 30
BADGE_MAX_AGE_S = 2400   # use the live tile status (fridge_badge / freezer_duty caches) when this fresh


def backfill_fridge_cycles(end_utc):
    """One-off: completed fridge runs since the setting history starts (fridge_badge.py only keeps the last ~30 h)."""
    meta = rc.jread(rc.STATE / "refrig_trend_meta.json", {}) or {}
    if meta.get("fridge_cycles_backfilled"):
        return
    import fridge_badge as fb
    hist, _ = rc.load_setting("fridge")
    start = (hist[0]["t"] if hist else end_utc - pd.Timedelta(days=DAYS)).floor("D")
    start = max(start, end_utc - pd.Timedelta(days=DAYS + 1))
    d = start
    while d < end_utc - pd.Timedelta(hours=26):
        e = d + pd.Timedelta(days=1)
        try:
            df = fb._load(d - pd.Timedelta(hours=1), e)
            if df is not None and len(df):
                k, valid = fb.runs_and_valid(df, e)
                if k is not None and len(k):
                    tag = fb.tag_series(df)
                    cyc = []
                    for r in k.itertuples():
                        if r.off >= e or r.on < d or r.dur < 1.0:
                            continue
                        rate = rc.cool_rate(tag.dropna(), r.on, r.off)
                        cyc.append((r.on, r.dur, rate))
                    rc.store_cycles("fridge", cyc)
        except Exception as ex:
            sys.stderr.write("refrig_trend: fridge backfill %s: %s\n" % (d.date(), ex))
        d = e
    meta["fridge_cycles_backfilled"] = end_utc.isoformat()
    rc.jwrite(rc.STATE / "refrig_trend_meta.json", meta)


def _med(xs):
    xs = [x for x in xs if x is not None and np.isfinite(x)]
    return round(float(np.median(xs)), 3) if xs else None


def unit_trend(unit, end_utc, amb):
    hd = rc.hour_duty(unit)
    an = rc.analyze(unit, end_utc, hd=hd, amb=amb)
    hist, ex = an["_hist"], an["_ex"]
    exp_hour = an["_exp_hour"]
    bi = rc.AMB_IX[unit]
    today = end_utc.tz_convert(TZ).normalize()
    first = today - pd.Timedelta(days=DAYS - 1)
    keys = sorted(set(hd) | set(amb))
    byday = {}
    for k in keys:
        dd = pd.Timestamp(k).tz_convert(TZ).normalize()
        if dd >= first:
            byday.setdefault(dd, []).append(k)
    cyc = rc.load_cycles(unit)
    cyc_day = {}
    for k, v in cyc.items():
        t = pd.Timestamp(k)
        if rc.excluded(ex, t, t + pd.Timedelta(minutes=1)):
            continue
        dd = t.tz_convert(TZ).normalize()
        if dd >= first:
            cyc_day.setdefault(dd, []).append(v)
    rows = []
    d = first
    while d <= today:
        partial = d == today
        need_min = (6 if partial else 12) * 60
        ks = byday.get(d, [])
        on = w = 0.0
        c_on = c_w = e_on = e_w = 0.0
        box, cab, tdr, etl = [], [], [], []
        disturbed = False
        for k in ks:
            h = pd.Timestamp(k)
            r = amb.get(k) or [None] * 7
            if r[bi] is not None:
                box.append(r[bi])
            if r[0] is not None:
                cab.append(r[0])
            exc = rc.excluded(ex, h, h + pd.Timedelta(hours=1))
            disturbed = disturbed or exc
            settling = False
            if unit != "chest":
                s0 = rc.setting_at(hist, h)
                settling = s0 is None or h < s0["t"] + pd.Timedelta(hours=rc.settle_h(unit))
            if k in hd and hd[k][1] >= rc.MIN_DUTY_MIN:
                on += hd[k][0] * hd[k][1]; w += hd[k][1]
            if exc or settling:
                continue
            ed, et = exp_hour(k)
            if k in hd and hd[k][1] >= rc.MIN_DUTY_MIN and ed is not None:
                c_on += hd[k][0] * hd[k][1]; c_w += hd[k][1]; e_on += ed * hd[k][1]; e_w += hd[k][1]
            if et is not None and r[bi] is not None:
                tdr.append(r[bi] - et); etl.append(et)
        s_end = rc.setting_at(hist, min(d + pd.Timedelta(days=1), end_utc + pd.Timedelta(seconds=1)).tz_convert("UTC") - pd.Timedelta(seconds=1)) if hist else None
        cl = cyc_day.get(d, [])
        drift = None
        if e_w >= need_min and e_on / e_w >= 5:
            drift = round(100.0 * ((c_on / c_w) / (e_on / e_w) - 1.0), 1)
        rows.append({
            "date": d.strftime("%Y-%m-%d"),
            "label": d.strftime("%a ") + str(d.day),
            "duty_pct": round(on / w, 1) if w >= 6 * 60 else None,
            "clean_duty_pct": round(c_on / c_w, 1) if c_w >= need_min else None,
            "expected_pct": round(e_on / e_w, 1) if e_w >= need_min else None,
            "duty_drift_pct": drift,
            "temp_f": round(float(np.mean(box)), 2) if len(box) >= 6 else None,
            "expected_temp_f": round(float(np.mean(etl)), 2) if len(etl) >= 6 else None,
            "temp_drift_f": round(float(np.mean(tdr)), 2) if len(tdr) >= 6 else None,
            "cabin_f": round(float(np.mean(cab)), 1) if cab else None,
            "cycles": len(cl),
            "on_min": _med([c[0] for c in cl]) if len(cl) >= 5 else None,
            "cool_f_per_min": _med([c[1] for c in cl]) if len(cl) >= 5 else None,
            "setting": None if s_end is None else rc.setting_label(unit, s_end["v"]),
            "disturbed": disturbed,
            "partial": partial,
        })
        d += pd.Timedelta(days=1)
    markers = []
    for h in hist:
        if first.tz_convert("UTC") <= h["t"] <= end_utc:
            prev = rc.setting_at(hist, h["t"] - pd.Timedelta(seconds=1))
            if prev is not None and prev["v"] == h["v"]:
                continue
            markers.append({"kind": "setting", "t_utc": h["t"].isoformat(), "et": h["t"].tz_convert(TZ).strftime("%Y-%m-%d %H:%M"),
                            "label": rc.setting_label(unit, h["v"])})
    for a, b, note in ex:
        low = note.lower()
        kind = "defrost" if rc.is_defrost(note) else ("outage" if ("bms" in low or "cutoff" in low or "outage" in low) else "excluded")
        if b >= first.tz_convert("UTC") and a <= end_utc:
            markers.append({"kind": kind, "t_utc": a.isoformat(), "end_utc": b.isoformat(),
                            "et": a.tz_convert(TZ).strftime("%Y-%m-%d %H:%M"), "label": note})
    markers.sort(key=lambda m: m["t_utc"])
    dsp = sorted((b, a) for a, b, note in ex if rc.is_defrost(note)) if unit != "chest" else []
    last_defrost = dsp[-1][1] if dsp else None          # start of the most recent recorded defrost
    since = int((today - last_defrost.tz_convert(TZ).normalize()).days) if last_defrost is not None else None   # calendar days, ET
    pub = rc.public(an)
    return {"rows": rows, "markers": markers, "days_since_defrost": since,
            "last_defrost_et": None if last_defrost is None else last_defrost.tz_convert(TZ).strftime("%Y-%m-%d %H:%M"),
            "setting": pub["setting"], "building": pub["building"], "baseline_state": pub["baseline_state"],
            "clean_hours": pub["clean_hours"], "min_hours": pub["min_hours"],
            "baseline_from_et": pub["baseline_from_et"], "baseline_to_et": pub["baseline_to_et"],
            "expected_pct": pub["expected_pct"], "expected_temp_f": pub["expected_temp_f"], "cabin_24h_f": pub["cabin_24h_f"],
            "duty_model": pub["duty_model"], "blocks": pub["blocks"], "temp_models": pub["temp_models"],
            "duty_models": pub["duty_models"]}, an


def _badge(unit):
    """The live tile result for this unit from the fridge_badge / freezer_duty caches, or None when stale/missing."""
    f = rc.STATE / ("fridge_badge_cache.json" if unit == "fridge" else "freezer_duty_cache.json")
    j = rc.jread(f, {}) or {}
    try:
        if time.time() - float(j.get("t") or 0) > BADGE_MAX_AGE_S:
            return None
    except Exception:
        return None
    d = j.get("data") or {}
    if unit != "fridge":
        d = d.get(unit) or {}
    return d if d.get("available") else None


def _f1(x):
    return ("%.1f" % x).rstrip("0").rstrip(".")


def health(unit, tr, an, end_utc):
    """Status badge + one plain-English reason for the Health Check card (same status as the unit tile)."""
    b = _badge(unit)
    blocks = an["blocks"]
    state = an["baseline_state"]
    lab = an["setting"]["label"] if an.get("setting") else ""
    duty_now = b.get("duty_pct") if b else blocks[0]["duty_pct"]
    exp = an["expected_pct"]
    if b is not None and "status" in b:
        status, level = b.get("status") or "", b.get("level") or ""
    else:
        t2 = [x["temp_drift_f"] for x in blocks[:2] if x["temp_drift_f"] is not None]
        status, level, _ = rc.trend_status(an, frost_evidence=len(t2) == 2 and min(t2) >= rc.WARM_F)
    parts = []
    if an.get("off") or state == "off":
        # Dec 21, 2026: fridge recorded Off (switched off for a defrost): neutral badge, no fault wording.
        badge, level = "Off", "slate"
        parts.append("Fridge switched off (recorded setting Off)")
        if duty_now is not None:
            parts.append("duty %.0f%% over the last 24 h" % duty_now)
    elif state == "building":
        badge, level = (rc.learning_label(an) if lab else "Building"), "neutral"
        parts.append(("Duty %.0f%%" % duty_now) if duty_now is not None else "Duty --")
        parts.append("expected still building at %s" % lab if lab else "expected still building")
        settle_msg = None
        since_s = (an.get("setting") or {}).get("since_et")
        if an["clean_hours"] == 0 and since_s:
            try:
                now_et = pd.Timestamp.now(tz=TZ)
                s_end = pd.Timestamp(since_s).tz_localize(TZ) + pd.Timedelta(hours=rc.settle_h(unit))
                if now_et < s_end:
                    fmt = "%-I:%M %p" if s_end.date() == now_et.date() else "%-I:%M %p %b %-d"
                    settle_msg = "settling until %s" % s_end.strftime(fmt)
            except Exception:
                pass
        parts.append(settle_msg or ("%d of %d clean hours" % (an["clean_hours"], rc.MIN_H)))
    elif state == "provisional":
        badge, level = (rc.learning_label(an) if lab else "Building"), "neutral"
        parts.append("Duty %.0f%% vs ~%.0f%% expected so far" % (duty_now, exp) if duty_now is not None and exp is not None else "Learning")
        parts.append("%d of %d clean hours since %s" % (an["clean_hours"], rc.MIN_H, "the defrost" if an.get("last_defrost_end_et") else "the change"))
    else:
        badge = status or "Normal"
        level = level or "green"
        dv = [x["duty_drift_pct"] for x in blocks]
        days_over = 0
        for x in dv:
            if x is not None and x >= rc.TREND_PCT:
                days_over += 1
            else:
                break
        if badge == "Normal":
            parts.append("Running normally")
            if duty_now is not None and exp is not None:
                parts.append("duty %.0f%% vs expected %.0f%%" % (duty_now, exp))
        else:
            if duty_now is not None and exp is not None:
                parts.append("Duty %.0f%% vs expected %.0f%%%s" % (duty_now, exp,
                             (" for %d days" % days_over) if days_over >= 2 else ""))
            tds = [x["temp_drift_f"] for x in blocks if x["temp_drift_f"] is not None]
            if tds and max(tds) >= 0.5:
                lo, hi = min(tds), max(tds)
                parts.append("box %s°F warmer than expected" % (_f1(hi) if hi - lo < 0.3 else "%s–%s" % (_f1(max(lo, 0)), _f1(hi))))
    # cycle evidence (last 3 days vs the baseline period)
    rows = tr["rows"]
    cool_recent = [r["cool_f_per_min"] for r in rows[-3:] if r["cool_f_per_min"] is not None]
    on_recent = [r["on_min"] for r in rows[-3:] if r["on_min"] is not None]
    base_days = set()
    if an.get("baseline_from_et"):
        b0 = pd.Timestamp(an["baseline_from_et"]).normalize(); b1 = pd.Timestamp(an["baseline_to_et"]).normalize()
        dd = b0
        while dd <= b1:
            base_days.add(dd.strftime("%Y-%m-%d")); dd += pd.Timedelta(days=1)
    cool_base = [r["cool_f_per_min"] for r in rows if r["date"] in base_days and r["cool_f_per_min"] is not None]
    on_base = [r["on_min"] for r in rows if r["date"] in base_days and r["on_min"] is not None]
    if state == "ready" and badge not in ("Normal", "Off"):
        if cool_recent and cool_base and np.median(cool_recent) <= 0.8 * np.median(cool_base):
            parts.append("cooling slower")
        if on_recent and on_base and np.median(on_recent) >= 1.3 * np.median(on_base):
            parts.append("runs longer")
    detail = {}
    r24 = blocks[0]
    tr_rows = [r for r in rows if r["temp_f"] is not None]
    if tr_rows:
        last = tr_rows[-1]
        detail["box_f"] = last["temp_f"]
        detail["box_expected_f"] = last["expected_temp_f"]
    detail["box_now_expected_f"] = an.get("expected_temp_f")
    if on_recent:
        detail["on_min_3d"] = round(float(np.median(on_recent)), 1)
    if on_base:
        detail["on_min_base"] = round(float(np.median(on_base)), 1)
    if cool_recent:
        detail["cool_f_per_min_3d"] = round(float(np.median(cool_recent)), 3)
    if cool_base:
        detail["cool_f_per_min_base"] = round(float(np.median(cool_base)), 3)
    detail["temp_drift_24h_f"] = r24["temp_drift_f"]
    since = tr["days_since_defrost"]
    if since is None:
        since_txt = "No defrost recorded"
    else:
        n = int(since)
        since_txt = "Defrosted today" if n == 0 else ("Defrosted 1 day ago" if n == 1 else "Defrosted %d days ago" % n)
    return {"badge": badge, "level": level, "reason": " · ".join(p for p in parts if p),
            "since": since_txt, "duty_pct": duty_now, "expected_pct": exp, "state": state,
            "setting": lab, "detail": detail}


def model_file(units, end_utc):
    out = {"updated_utc": end_utc.isoformat()}
    for unit, (tr, an) in units.items():
        hist = an["_hist"]
        cur = tr["setting"]
        tm = an["temp_models"]
        key = str(cur["value"]) if cur else "None"
        cur_ok = tm.get(key) is not None
        st = an["baseline_state"]
        note = ""
        if an.get("off"):
            note = "Off (defrost)"
        elif cur and not cur_ok:
            note = "expected: learning %s" % cur["label"]
        elif cur and st == "provisional":
            note = "expected: provisional, learning %s (%d of %d h)" % (cur["label"], an["clean_hours"], rc.MIN_H)
        out[unit] = {"tau_h": rc.TAU[unit],
                     "by_setting": {k: ({"a": m["a"], "b": m["b"], "mode": m["mode"], "hours": m["hours"]} if m else None) for k, m in tm.items()},
                     "history": [[h["t"].isoformat(), h["v"]] for h in hist],
                     "current": {"value": cur["value"] if cur else None, "label": cur["label"] if cur else "", "ok": bool(cur_ok) and not an.get("off"),
                                 "off": bool(an.get("off")),
                                 "state": st, "clean_hours": an["clean_hours"], "note": note,
                                 "expected_pct": an["expected_pct"], "expected_temp_f": an["expected_temp_f"],
                                 "baseline_from_et": an["baseline_from_et"], "defrost_end_et": an["last_defrost_end_et"]}}
    rc.jwrite(rc.MODEL_F, out)
    return out


def main(end_utc):
    try:
        backfill_fridge_cycles(end_utc)
    except Exception as e:
        sys.stderr.write("refrig_trend: backfill failed: %s\n" % e)
    amb = rc.amb_hours(end_utc, days=DAYS + 2, update=True)
    units = {}
    for u in ("fridge", "freezer", "chest"):
        units[u] = unit_trend(u, end_utc, amb)
    mf = model_file(units, end_utc)
    for u, (tr, an) in units.items():
        try:
            tr["health"] = health(u, tr, an, end_utc)
        except Exception as e:
            sys.stderr.write("refrig_trend: health %s: %s: %s\n" % (u, type(e).__name__, e))
            tr["health"] = None
    res = {"available": True, "days": DAYS, "as_of_utc": end_utc.isoformat(),
           "as_of_et": end_utc.tz_convert(TZ).strftime("%Y-%m-%d %H:%M"),
           "units": {u: v[0] for u, v in units.items()},
           "expected_notes": {u: mf[u]["current"]["note"] for u in units}}
    rc.jwrite(rc.TREND_F, res)
    return res


if __name__ == "__main__":
    t0 = time.time()
    end = pd.Timestamp(sys.argv[1]).tz_localize(TZ).tz_convert("UTC") if len(sys.argv) > 1 and sys.argv[1] else pd.Timestamp.now(tz="UTC").floor("min")
    try:
        out = main(end)
    except Exception as e:
        import traceback
        traceback.print_exc()
        out = {"available": False, "reason": "error: %s" % type(e).__name__}
    out["runtime_s"] = round(time.time() - t0, 1)
    print(json.dumps(out, separators=(",", ":")))
