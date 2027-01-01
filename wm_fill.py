"""Fill Tank run records / margin learning (no app-side Stop since Dec 20, 2026) and the Auto Fill toggle for the Boat dashboard app.

The owner approved (voice), Dec 15, 2026: margin learning 5:10 PM ET; Auto Fill toggle 5:13-5:15 PM ET.

Files (app state dir ~/boat-dashboard-app/state/):
  fill_runs.jsonl        one record per Fill Tank run the app started (button or Auto Fill)
  fill_active.json       the run being followed right now (survives restarts)
  fill_margin.json       learned margin: {"margin_min": 30, ...}; 30 min until the first run that qualifies
  auto_fill.json         Auto Fill toggle {"on": false}
Every decision goes to ~/boat-dashboard-app/wm-commands.log.

Margin: next margin_min = (flush drop gal / rate gph * 60) * 1.10, clamped 30-90 min.
Dec 20, 2026 (the owner, "get rid of the full plus 30"): the app-side timed Stop at full + margin is removed.
The follower only records the run (full, stop, flush, settling) for learning; it never sends a Stop. Boat dashboard's main
watermaker controller stops every run, Fill Tank / Auto Fill runs included, at tank full + 60 min.
Never touches the scheduler (~/bin/sk-wm-control.py, ~/wm-control/*), only reads plan.json / state.json / config.json.
"""
import csv, gzip, json, math, os, statistics, threading, time
from datetime import datetime, timezone, timedelta

import wm_controls as wc

H = os.path.expanduser("~")
STATE_DIR = H + "/boat-dashboard-app/state"
RUNS_PATH = STATE_DIR + "/fill_runs.jsonl"
ACTIVE_PATH = STATE_DIR + "/fill_active.json"
MARGIN_PATH = STATE_DIR + "/fill_margin.json"
AUTOFILL_PATH = STATE_DIR + "/auto_fill.json"
WATER_DIR = H + "/water"
PLAN_PATH = H + "/wm-control/plan.json"
SCHED_STATE_PATH = H + "/wm-control/state.json"

MARGIN_START_MIN = 30.0
MARGIN_MIN_MIN = 30.0
MARGIN_MAX_MIN = 90.0
MARGIN_FACTOR = 1.10
SETTLE_MIN = 10.0            # post-flush settling before the settled level is read
SETTLE_WINDOW_MIN = 15.0     # readings from settle to settle+15 min (5-min tank samples -> ~3 readings)
FLUSH_WAIT_MAX_MIN = 30.0    # a post-run flush starts within seconds; give up after this
MAX_DROP_MIN = 90.0          # a drop bigger than 90 min worth of production is household use, not flush-sized
MAX_DROP_GAL = 8.0
AUTOFILL_LEAD_MIN = 30.0     # Auto Fill starts at flush time - estimated run hours - 30 min
AUTOFILL_SOC_MIN = 25.0
AUTOFILL_MIN_ROOM_GAL = 10.0  # "tank too full / nearly full": less than 10 gal of room to full
TICK_S = 30

_lock = threading.RLock()
ET = timezone(timedelta(hours=-5))


def _now():
    return datetime.now(timezone.utc)


def _iso(t):
    return None if t is None else t.astimezone(ET).isoformat(timespec="seconds")


def _parse(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _et(t):
    return "--" if t is None else t.astimezone(ET).strftime("%a %b %-d %-I:%M %p ET")


def _ensure_dir():
    os.makedirs(STATE_DIR, exist_ok=True)


def _load(p, default):
    try:
        with open(p) as fh:
            return json.load(fh)
    except Exception:
        return default


def _save(p, obj):
    _ensure_dir()
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(tmp, p)


def log(line):
    wc._log(line)


# ---------- margin ----------
def margin_state():
    m = _load(MARGIN_PATH, None)
    if not isinstance(m, dict) or wc._f(m.get("margin_min")) is None:
        return {"margin_min": MARGIN_START_MIN, "learned": False, "source": "starting margin (30 min, first run)"}
    return m


def margin_min():
    return max(MARGIN_MIN_MIN, min(MARGIN_MAX_MIN, float(margin_state()["margin_min"])))


def next_margin(drop_gal, rate_gph):
    raw = (drop_gal / rate_gph * 60.0) * MARGIN_FACTOR
    return raw, max(MARGIN_MIN_MIN, min(MARGIN_MAX_MIN, raw))


# ---------- Auto Fill toggle ----------
def auto_fill_on():
    return bool((_load(AUTOFILL_PATH, {}) or {}).get("on"))


def auto_fill_state():
    return _load(AUTOFILL_PATH, {"on": False}) or {"on": False}


def handle_auto_fill(body, who):
    """Toggle Auto Fill. Turning ON needs confirm; turning OFF does not. body may carry dry_run."""
    dry = bool(body.get("dry_run"))
    cur = auto_fill_on()
    want = body.get("on")
    if want is None:
        want = not cur
    want = bool(want)
    if body.get("preview"):
        log("%s auto_fill preview ok=True on=%s want=%s" % (who, cur, want))
        return 200, {"action": "auto_fill", "ok": True, "on": cur, "want": want,
                     "confirm": ("Turn Auto Fill ON? The app will start a Fill Tank run before each scheduled flush."
                                 if want else "Turn Auto Fill OFF?")}
    if want and not body.get("confirm"):
        return 400, {"error": "confirm required"}
    if dry:
        log("%s auto_fill DRY RUN would set Auto Fill %s" % (who, "ON" if want else "OFF"))
        return 200, {"action": "auto_fill", "ok": True, "on": cur, "dry_run": True}
    st = auto_fill_state()
    st.update(on=want, changed=_iso(_now()), by=who)
    _save(AUTOFILL_PATH, st)
    log("%s auto_fill set Auto Fill %s" % (who, "ON" if want else "OFF"))
    return 200, {"action": "auto_fill", "ok": True, "on": want, "message": "Auto Fill is " + ("ON." if want else "OFF.")}


# ---------- run records ----------
def active():
    a = _load(ACTIVE_PATH, None)
    return a if isinstance(a, dict) and a.get("id") else None


def on_fill_sent(plan, who, source="button"):
    """Called after a real Fill Tank start was accepted. Records the estimate at the press."""
    with _lock:
        now = _now()
        rec = {"id": now.strftime("%Y%m%dT%H%M%SZ"), "source": source, "by": who, "started": _iso(now),
               "estimate": {"tank_gal": plan.get("tank_gal"), "need_gal": plan.get("need_gal"),
                            "rate_gph": plan.get("rate_gph"), "rate_source": plan.get("rate_source"),
                            "margin_min": plan.get("margin_min"), "hours_raw": plan.get("hours_raw"),
                            "hours": plan.get("hours")},
               "phase": "starting", "seen_running": False, "first_full": None, "stop_button": False,
               "timed_stop": None, "events": []}
        _save(ACTIVE_PATH, rec)
        log("fill_run %s recorded (%s, margin %s min, H %s)" % (rec["id"], source, plan.get("margin_min"), plan.get("hours")))


def on_stop_sent(who):
    with _lock:
        a = active()
        if a and not a.get("timed_stop"):
            a["stop_button"] = True
            a["stop_button_by"] = who
            _save(ACTIVE_PATH, a)
            log("fill_run %s: Stop button pressed (%s)" % (a["id"], who))


def _finish(a, now):
    _ensure_dir()
    a["finished"] = _iso(now)
    with open(RUNS_PATH, "a") as fh:
        fh.write(json.dumps(a) + "\n")
    try:
        os.remove(ACTIVE_PATH)
    except FileNotFoundError:
        pass


def _tank_samples(t0, t1, cap):
    """5-min tank samples (time, gallons) between t0 and t1 from ~/water/YYYY-MM-DD.csv (UTC days)."""
    out = []
    d = t0.astimezone(timezone.utc).date()
    while d <= t1.astimezone(timezone.utc).date():
        p = os.path.join(WATER_DIR, d.isoformat() + ".csv")
        op = open
        if not os.path.exists(p):
            p += ".gz"; op = gzip.open
        if os.path.exists(p):
            try:
                with op(p, "rt") as fh:
                    for r in csv.DictReader(fh):
                        t = _parse(r.get("time_utc"))
                        g = wc._f(r.get("gallons"))
                        if g is None and wc._f(r.get("level_ratio")) is not None:
                            g = wc._f(r.get("level_ratio")) * cap
                        if t and g is not None and t0 <= t <= t1:
                            out.append((t, g))
            except Exception:
                pass
        d = d + timedelta(days=1)
    return out


def _soc():
    try:
        v, ts = wc._skval(wc._sk("electrical/batteries/0/capacity/stateOfCharge"), "value")
        v = wc._f(v)
        age = wc._age_s(ts) if ts else None
        return (None if v is None else v * 100.0), age
    except Exception:
        return None, None


# ---------- the follower (records + learning; no Stop) ----------
def follow(now, snap, send=True):
    """Advance the active Fill Tank run record. Never sends anything to the Spectra."""
    with _lock:
        a = active()
        if not a:
            return None
        st = snap.get("spectra_state")
        fresh = snap.get("spectra_age_s") is not None and snap["spectra_age_s"] <= 120
        started = _parse(a["started"])
        tank_ok = snap.get("tank_gal") is not None and snap.get("tank_age_s") is not None and snap["tank_age_s"] <= 1800
        full = tank_ok and snap.get("tank_pct") is not None and snap["tank_pct"] >= snap["full_pct"]
        margin = float(a["estimate"].get("margin_min") or MARGIN_START_MIN)

        if a["phase"] in ("starting", "running"):
            if st == "running":
                a["seen_running"] = True
                a["phase"] = "running"
            if full and not a.get("first_full") and a["seen_running"]:
                a["first_full"] = _iso(now)
                log("fill_run %s: tank first read full (%s gal)" % (a["id"], snap.get("tank_gal")))
            # (Dec 20, 2026, the owner: the app-side timed Stop at full + margin (30 min) is removed;
            #  Boat dashboard's main controller ~/bin/sk-wm-control.py stops every run, Fill Tank runs included, at tank full + 60 min.)
            # end of production?
            ended = a["seen_running"] and fresh and st in ("idle", "freshwater_flush")
            if not a["seen_running"] and (now - started).total_seconds() > 15 * 60:
                a["stop_reason"] = "never started producing"
                a["phase"] = "done"
            if ended:
                a["stopped"] = _iso(now)
                a["tank_at_stop_gal"] = snap.get("tank_gal") if tank_ok else None
                a["tank_at_stop_pct"] = snap.get("tank_pct") if tank_ok else None
                a["flush_seen"] = st == "freshwater_flush"
                a["flush_start"] = _iso(now) if st == "freshwater_flush" else None
                a["phase"] = "flushing" if st == "freshwater_flush" else "wait_flush"
                log("fill_run %s: production ended (state %s, tank %s gal)" % (a["id"], st, a["tank_at_stop_gal"]))
        if a["phase"] == "wait_flush":
            if st == "freshwater_flush":
                a["flush_seen"] = True
                a["flush_start"] = _iso(now)
                a["phase"] = "flushing"
            elif (now - _parse(a["stopped"])).total_seconds() > FLUSH_WAIT_MAX_MIN * 60:
                a["phase"] = "done"
        if a["phase"] == "flushing":
            if st != "freshwater_flush" and fresh:
                a["flush_end"] = _iso(now)
                a["phase"] = "settling"
        if a["phase"] == "settling":
            fe = _parse(a["flush_end"])
            if now >= fe + timedelta(minutes=SETTLE_MIN + SETTLE_WINDOW_MIN):
                smp = _tank_samples(fe + timedelta(minutes=SETTLE_MIN), fe + timedelta(minutes=SETTLE_MIN + SETTLE_WINDOW_MIN), snap["cap"])
                a["settled_samples"] = [[_iso(t), g] for t, g in smp]
                a["settled_gal"] = round(statistics.median([g for _, g in smp]), 2) if smp else None
                a["phase"] = "done"
        if a["phase"] == "done":
            _learn(a, now, snap)
            _finish(a, now)
            return a
        _save(ACTIVE_PATH, a)
        return a


def _sched_reason(a):
    try:
        lr = (_load(SCHED_STATE_PATH, {}) or {}).get("last_run") or {}
        e = _parse(lr.get("end_iso"))
        s = _parse(a.get("stopped"))
        if e and s and abs((e - s).total_seconds()) <= 20 * 60:
            return lr.get("stop_reason")
    except Exception:
        pass
    return None


def _learn(a, now, snap):
    reason = None
    if a.get("stop_button"):
        reason = "Stop button"
    elif a.get("timed_stop"):
        reason = "app timed Stop at full + %.0f min" % float(a["estimate"].get("margin_min") or 0)
    else:
        sr = _sched_reason(a)
        if sr:
            reason = "scheduler: " + sr
        elif a.get("stop_reason"):
            reason = a["stop_reason"]
        elif not a.get("first_full"):
            reason = "ended before the tank read full"
        else:
            hrs = a["estimate"].get("hours")
            started = _parse(a["started"]); stopped = _parse(a.get("stopped")) if a.get("stopped") else None
            if hrs and started and stopped and (stopped - started).total_seconds() >= (hrs * 3600 - 10 * 60):
                reason = "Spectra Auto Run hours ended"
            else:
                reason = "ended early (not by the app)"
    a["stop_reason"] = reason
    skip = []
    if a.get("stop_button"):
        skip.append("stopped by the Stop button")
    if not a.get("seen_running"):
        skip.append("never started")
    rl = reason.lower()
    if any(k in rl for k in ("stall", "soc", "intake", "voltage", "alert", "pressure", "flow", "ended early")):
        skip.append("stopped early: " + reason)
    if not a.get("first_full"):
        skip.append("tank never read full")
    if not a.get("flush_seen"):
        skip.append("no post-run flush seen")
    drop = None
    if a.get("tank_at_stop_gal") is not None and a.get("settled_gal") is not None:
        drop = round(a["tank_at_stop_gal"] - a["settled_gal"], 2)
    a["flush_drop_gal"] = drop
    rate = wc._f(a["estimate"].get("rate_gph"))
    if a.get("flush_seen") and drop is None:
        skip.append("no settled tank reading")
    if drop is not None and drop <= 0.3:
        skip.append("no measurable flush drop (%.1f gal)" % drop)
    if drop is not None and rate and drop > max(MAX_DROP_GAL, MAX_DROP_MIN / 60.0 * rate):
        skip.append("drop %.1f gal is far larger than flush-sized (household use)" % drop)
    a["learned"] = False
    if skip:
        a["learn_skipped"] = skip
        log("fill_run %s: learning skipped: %s" % (a["id"], "; ".join(skip)))
        return
    raw, nm = next_margin(drop, rate)
    m = {"margin_min": round(nm, 1), "raw_min": round(raw, 1), "learned": True, "from_run": a["id"],
         "drop_gal": drop, "rate_gph": rate, "updated": _iso(now)}
    _save(MARGIN_PATH, m)
    a["learned"] = True
    a["next_margin_min"] = m["margin_min"]
    log("fill_run %s: learned margin %.1f min (drop %.1f gal / %.2f gph x 1.10 = %.1f, clamped 30-90)" % (a["id"], nm, drop, rate, raw))


# ---------- Auto Fill ----------
def auto_fill_plan(now, snap, plan=None, cfg=None, soc=None, soc_age=None, on=None):
    """Decide whether Auto Fill should start a run now. Returns dict with decision start/hold/wait and why."""
    plan = plan if plan is not None else (_load(PLAN_PATH, {}) or {})
    cfg = cfg if cfg is not None else (_load(wc.CFG_PATH, {}) or {})
    on = auto_fill_on() if on is None else on
    out = {"on": on}
    if not on:
        out.update(decision="off"); return out
    flush = _parse(plan.get("flush_time_iso"))
    out["flush"] = _iso(flush)
    if not flush:
        out.update(decision="hold", why="no scheduled flush time in plan.json"); return out
    if now >= flush:
        out.update(decision="wait", why="flush time has passed; waiting for the next flush time"); return out
    fp = _fill_estimate(snap, cfg)
    out.update(fp)
    if not fp.get("ok"):
        est_h = None
    else:
        est_h = fp["hours"]
    # start time uses the estimated run hours (whole Auto Run hours H); if no estimate, still compute nothing
    if True:
        # H from the Fill Tank estimate; if no estimate is possible (e.g. tank nearly full), assume the longest H (12 h)
        # so the hold is decided and logged inside the window rather than waiting.
        start_at = flush - timedelta(hours=est_h if est_h is not None else 12, minutes=AUTOFILL_LEAD_MIN)
        out["start_at"] = _iso(start_at)
        if now < start_at:
            out.update(decision="wait", why="before start time"); return out
    holds = []
    nrs = _parse(plan.get("next_run_start_iso"))
    nre = _parse(plan.get("next_run_end_iso"))
    # a scheduler run planned before the flush holds Auto Fill, unless the scheduler already recorded that run as
    # skipped (skipped / skipped_by_crew / skipped_tank_full) and that skip belongs to this planned run
    # (plan updated on the planned run's own day).
    upd = _parse(plan.get("updated_iso"))
    skipped = (str(plan.get("status") or "").startswith("skipped") and upd and nrs
               and upd.astimezone(ET).date() == nrs.astimezone(ET).date()
               and (nre is None or upd >= nrs - timedelta(hours=1)))
    if nrs and nrs < flush and (nre is None or nre > now - timedelta(hours=1)) and not skipped:
        holds.append("scheduler has a run planned before the flush (%s, status %s)" % (_et(nrs), plan.get("status")))
    if plan.get("mode") not in (None, "idle") or plan.get("current_run"):
        holds.append("scheduler reports a run in progress")
    if soc is None or soc_age is None or soc_age > 600:
        holds.append("house SOC missing or stale")
    elif soc < AUTOFILL_SOC_MIN:
        holds.append("house SOC %.0f%% under %.0f%%" % (soc, AUTOFILL_SOC_MIN))
    if snap.get("spectra_age_s") is None or snap["spectra_age_s"] > 120:
        holds.append("Spectra data stale")
    elif snap.get("spectra_state") != "idle":
        holds.append("Spectra not idle (%s)" % snap.get("spectra_state"))
    if snap.get("tank_gal") is None or snap.get("tank_age_s") is None or snap["tank_age_s"] > 1800:
        holds.append("tank reading missing or stale")
    elif snap["full_gal"] - snap["tank_gal"] < AUTOFILL_MIN_ROOM_GAL:
        holds.append("tank nearly full (%.1f gal, %.1f gal room)" % (snap["tank_gal"], snap["full_gal"] - snap["tank_gal"]))
    if not fp.get("ok") and fp.get("error"):
        holds.append("Fill Tank plan refused: " + fp["error"])
    if active():
        holds.append("a Fill Tank run is already being followed")
    st = auto_fill_state()
    if st.get("acted_flush") == _iso(flush):
        out.update(decision="wait", why="already started a run for this flush"); return out
    if holds:
        out.update(decision="hold", why="; ".join(holds)); return out
    out.update(decision="start", why="start window reached, no holds")
    return out


def _fill_estimate(snap, cfg):
    """Same sizing as the Fill Tank button, from a given snapshot."""
    return wc.plan_fill(snap=snap)


_last_decision = {}


def auto_fill_tick(now, snap, send=True):
    soc, soc_age = _soc()
    d = auto_fill_plan(now, snap, soc=soc, soc_age=soc_age)
    if d["decision"] == "off":
        return d
    key = (d.get("flush"), d["decision"], d.get("why"))
    if _last_decision.get("key") != key:
        log("auto_fill %s: %s (flush %s, start %s)" % (d["decision"], d.get("why"), d.get("flush"), d.get("start_at")))
        _last_decision["key"] = key
    if d["decision"] == "start":
        p = wc.plan_fill(snap=snap)
        if not p.get("ok"):
            log("auto_fill hold: Fill Tank plan refused: %s" % p.get("error")); return d
        cmd = 'PUT %s %s' % (p["path"], json.dumps(p["value"]))
        if not send:
            log("auto_fill DRY RUN would send %s" % cmd); d["dry_run"] = True; return d
        code, resp = wc._put(p["path"], p["value"])
        ok = code == 200 and '"statusCode":400' not in resp.replace(" ", "")
        log("auto_fill SENT %s -> HTTP %s %s" % (cmd, code, resp.replace("\n", " ")))
        st = auto_fill_state(); st["acted_flush"] = d.get("flush"); _save(AUTOFILL_PATH, st)  # one attempt per flush
        if ok:
            on_fill_sent(p, "auto_fill", source="auto_fill")
    return d


def tick(send=True):
    now = _now()
    snap = wc.snapshot()
    try:
        follow(now, snap, send=send)
    except Exception as e:
        log("fill_run watcher error: %s" % type(e).__name__)
    try:
        auto_fill_tick(now, snap, send=send)
    except Exception as e:
        log("auto_fill watcher error: %s" % type(e).__name__)


def _loop():
    time.sleep(20)
    while True:
        tick(send=True)
        time.sleep(TICK_S)


def start_watcher():
    _ensure_dir()
    if not os.path.exists(MARGIN_PATH):
        _save(MARGIN_PATH, {"margin_min": MARGIN_START_MIN, "learned": False, "source": "starting margin (30 min, first run)", "updated": _iso(_now())})
    if not os.path.exists(AUTOFILL_PATH):
        _save(AUTOFILL_PATH, {"on": False, "changed": _iso(_now()), "by": "deploy default"})
    t = threading.Thread(target=_loop, name="wm-fill-watcher", daemon=True)
    t.start()
    log("fill watcher started (margin %.0f min, Auto Fill %s)" % (margin_min(), "ON" if auto_fill_on() else "OFF"))


def status():
    m = margin_state()
    a = active()
    return {"margin_min": margin_min(), "margin_learned": bool(m.get("learned")),
            "auto_fill": auto_fill_on(),
            "fill_run": None if not a else {"phase": a.get("phase"), "first_full": a.get("first_full"),
                                            "margin_min": a["estimate"].get("margin_min")}}
