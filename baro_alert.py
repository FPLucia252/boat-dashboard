"""Falling-barometer notice for Boat dashboard.

Hosted from the existing attention-history loop (about once a minute) and
throttled to about every 10 minutes. No new timer. One alert per episode,
re-arm hysteresis 0.5 hPa, persisted across restarts. Stays quiet while
underway so it does not duplicate the existing reef-watch barometer alert.

Never sends a real notification when BOAT_TEST_GUARD=1 or when a fake sender
is injected.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import alert_thresholds

BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
HPA_PER_INHG = alert_thresholds.HPA_PER_INHG
WINDOW_H = 3.0
REARM_HPA = 0.5
STALE_S = 15 * 60
MATCH_S = 15 * 60
GLITCH_HPA = 8.0
CHECK_EVERY_S = 10 * 60
PA_MIN, PA_MAX = 87000.0, 108000.0
HPA_MIN, HPA_MAX = 870.0, 1080.0

_LOCK = threading.Lock()
_LAST_CHECK = {"t": 0.0}


def _home():
    return os.path.expanduser("~")


def state_path(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "baro_alert.json")


def log_path(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "baro_alert.log")


def _now():
    return datetime.now(timezone.utc)


def _parse_ts(s):
    if not s:
        return None
    t = str(s).strip()
    try:
        if t.endswith("Z"):
            t = t[:-1] + "+00:00"
        d = datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc)
    except Exception:
        return None


def _fnum(v):
    try:
        if v is None or str(v).strip() == "":
            return None
        x = float(v)
        return None if x != x else x
    except Exception:
        return None


def _open_text(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", newline="")
    return open(path, newline="")


def _day_paths(directory, day):
    plain = os.path.join(directory, day + ".csv")
    gz = plain + ".gz"
    out = []
    if os.path.isfile(plain):
        out.append(plain)
    if os.path.isfile(gz):
        out.append(gz)
    return out


def load_wx_series(home=None, now=None, hours=4.5):
    """Outside-only pressure from ~/wx UTC day files. Returns [(t, hpa), ...]."""
    home = home or _home()
    now = now or _now()
    start = now - timedelta(hours=hours)
    wx = os.path.join(home, "wx")
    rows = []
    seen = set()
    day = start.date()
    last = now.date()
    while day <= last:
        for path in _day_paths(wx, day.isoformat()):
            try:
                with _open_text(path) as fh:
                    for r in csv.DictReader(fh):
                        t = _parse_ts(r.get("time_utc"))
                        pa = _fnum(r.get("pressure"))
                        if t is None or pa is None:
                            continue
                        if t < start - timedelta(minutes=20) or t > now + timedelta(minutes=2):
                            continue
                        if not (PA_MIN < pa < PA_MAX):
                            continue
                        key = t.replace(microsecond=0)
                        if key in seen:
                            continue
                        seen.add(key)
                        rows.append((t, pa / 100.0, "outside"))
            except Exception:
                continue
        day += timedelta(days=1)
    rows.sort(key=lambda x: x[0])
    return _drop_glitches(rows)


def _drop_glitches(rows):
    if not rows:
        return []
    out = [rows[0]]
    for t, hpa, src in rows[1:]:
        prev_t, prev_h, _ = out[-1]
        dt = (t - prev_t).total_seconds()
        if dt <= 0:
            continue
        if abs(hpa - prev_h) > GLITCH_HPA and dt <= 180:
            continue
        out.append((t, hpa, src))
    return out


def nearest(series, target, window_s=MATCH_S):
    best = None
    best_dt = None
    for item in series:
        dt = abs((item[0] - target).total_seconds())
        if dt <= window_s and (best_dt is None or dt < best_dt):
            best, best_dt = item, dt
    return best


def drop_3h(series, now=None):
    """Return dict with drop_hpa (positive = falling), sensor, times. Same sensor only."""
    now = now or _now()
    if not series:
        return {"ok": False, "reason": "no pressure history"}
    latest = series[-1]
    if (now - latest[0]).total_seconds() > STALE_S:
        return {"ok": False, "reason": "pressure stale"}
    sensor = latest[2]
    same = [r for r in series if r[2] == sensor]
    old = nearest(same, now - timedelta(hours=WINDOW_H))
    if old is None:
        return {"ok": False, "reason": "no same-sensor reading 3 h ago"}
    drop = old[1] - latest[1]
    return {
        "ok": True,
        "drop_hpa": drop,
        "now_hpa": latest[1],
        "then_hpa": old[1],
        "now_t": latest[0],
        "then_t": old[0],
        "sensor": sensor,
        "now_inhg": latest[1] / HPA_PER_INHG,
        "drop_inhg": drop / HPA_PER_INHG,
    }


def default_state():
    return {
        "notice_latched": False,
        "strong_latched": False,
        "last_check_utc": None,
        "last_drop_hpa": None,
        "last_fire_utc": None,
        "last_level": None,
        "episode_id": None,
    }


def load_state(path):
    try:
        with open(path) as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError
    except Exception:
        data = {}
    out = default_state()
    out.update({k: data[k] for k in out if k in data})
    return out


def save_state(path, state):
    try:
        import live_paths
        live_paths.refuse_live_write(path)
    except ImportError:
        pass
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".baro-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh, indent=1)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def underway(home=None):
    home = home or _home()
    path = os.path.join(home, "arrival-watch", "state.json")
    try:
        with open(path) as fh:
            data = json.load(fh)
        return str((data or {}).get("phase") or "").upper() == "UNDERWAY"
    except Exception:
        return False


def _log(msg, app_dir=None):
    try:
        path = log_path(app_dir)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as fh:
            fh.write("%s %s\n" % (datetime.now(ET).isoformat(timespec="seconds"), msg))
    except Exception:
        pass


def _fmt_inhg(hpa, digits=3):
    return ("%." + str(digits) + "f") % (hpa / HPA_PER_INHG)


def build_message(level, reading, notice_hpa, strong_hpa):
    drop = reading["drop_hpa"]
    now_inhg = _fmt_inhg(reading["now_hpa"])
    drop_inhg = _fmt_inhg(drop)
    if level == "strong":
        title = "Boat dashboard barometer falling quickly"
        text = ("Pressure dropped %s inHg in 3 hours, to %s inHg. "
                "That is at or past the stronger %s inHg level. Check the forecast."
                % (drop_inhg, now_inhg, _fmt_inhg(strong_hpa)))
        return title, text, 1
    title = "Boat dashboard barometer falling"
    text = ("Pressure dropped %s inHg in 3 hours, to %s inHg. "
            "Notice level is %s inHg. Check the forecast."
            % (drop_inhg, now_inhg, _fmt_inhg(notice_hpa)))
    return title, text, 0


def _send_real(title, message, priority, dry):
    if os.environ.get("BOAT_TEST_GUARD") == "1":
        return True, "test_guard"
    import sys
    p = os.path.expanduser("~/pushover")
    if p not in sys.path:
        sys.path.insert(0, p)
    import pushover_send
    return pushover_send.notify(
        title, message, priority=priority, alert_key="baro:3h", dry_run=dry
    )


def evaluate(state, reading, notice_hpa, strong_hpa):
    """Update latch fields. Return level to fire ('strong'/'notice') or None."""
    drop = reading["drop_hpa"]
    if drop <= notice_hpa - REARM_HPA:
        state["notice_latched"] = False
    if drop <= strong_hpa - REARM_HPA:
        state["strong_latched"] = False
    fire = None
    if drop >= strong_hpa and not state["strong_latched"]:
        fire = "strong"
    elif drop >= notice_hpa and not state["notice_latched"] and not state["strong_latched"]:
        fire = "notice"
    return fire


def check(now=None, home=None, app_dir=None, sender=None, series=None, force=False,
          thresholds=None, underway_fn=None):
    """One evaluation. Safe to call from the attention loop."""
    now = now or _now()
    home = home or _home()
    app_dir = app_dir or BASE
    sender = sender or _send_real
    underway_fn = underway_fn or (lambda: underway(home))
    path = state_path(app_dir)
    result = {"ok": True, "fired": None, "reason": None, "reading": None}

    with _LOCK:
        state = load_state(path)
        values = thresholds or alert_thresholds.effective(app_dir)
        if not values.get("baro_enabled", True):
            result["reason"] = "disabled"
            return result
        if series is None:
            series = load_wx_series(home=home, now=now)
        reading = drop_3h(series, now=now)
        result["reading"] = None if not reading.get("ok") else {
            "drop_hpa": round(reading["drop_hpa"], 3),
            "now_inhg": round(reading["now_inhg"], 3),
            "sensor": reading["sensor"],
        }
        state["last_check_utc"] = now.isoformat(timespec="seconds")
        if not reading.get("ok"):
            result["reason"] = reading.get("reason")
            save_state(path, state)
            return result
        state["last_drop_hpa"] = reading["drop_hpa"]
        notice = float(values["baro_notice_hpa"])
        strong = float(values["baro_strong_hpa"])
        fire = evaluate(state, reading, notice, strong)
        if underway_fn():
            result["reason"] = "underway; reef watch owns the barometer alert"
            # Keep latches in sync with the drop so a later at-anchor check
            # does not fire a duplicate for the same episode.
            if fire:
                if fire == "strong":
                    state["strong_latched"] = True
                    state["notice_latched"] = True
                else:
                    state["notice_latched"] = True
                state["last_level"] = fire
                _log("underway skip %s drop=%.2f hPa" % (fire, reading["drop_hpa"]), app_dir)
            save_state(path, state)
            return result
        if not fire:
            result["reason"] = "no new episode"
            save_state(path, state)
            return result
        title, text, prio = build_message(fire, reading, notice, strong)
        log_only = bool(values.get("baro_log_only"))
        dry = log_only or os.environ.get("BOAT_TEST_GUARD") == "1"
        if log_only:
            ok, why = True, "log_only"
            _log("log-only %s p%s %s | %s" % (fire, prio, title, text), app_dir)
        else:
            try:
                ok, why = sender(title, text, prio, dry)
            except Exception as e:
                ok, why = False, type(e).__name__
            _log("send %s p%s ok=%s %s | %s" % (fire, prio, ok, why, text), app_dir)
        result["message"] = {"title": title, "text": text, "priority": prio, "ok": ok, "reason": why}
        if ok:
            result["fired"] = fire
            state["last_fire_utc"] = now.isoformat(timespec="seconds")
            state["last_level"] = fire
            state["episode_id"] = now.strftime("%Y%m%dT%H%M%SZ")
            if fire == "strong":
                state["strong_latched"] = True
                state["notice_latched"] = True
            else:
                state["notice_latched"] = True
        save_state(path, state)
        return result


def maybe_check(now=None, home=None, app_dir=None, sender=None):
    """Throttle to about every 10 minutes. Never raises."""
    try:
        t = time.time() if now is None else (now.timestamp() if hasattr(now, "timestamp") else time.time())
        if t - _LAST_CHECK["t"] < CHECK_EVERY_S:
            return None
        _LAST_CHECK["t"] = t
        return check(now=now if isinstance(now, datetime) else None, home=home,
                     app_dir=app_dir, sender=sender)
    except Exception as ex:
        try:
            print("baro alert check failed: %r" % ex, flush=True)
        except Exception:
            pass
        return None


def replay(series, notice_hpa=3.6, strong_hpa=6.0, confirm=False):
    """Count episodes on a [(datetime, hpa), ...] or [(datetime, hpa, sensor), ...] series.

    One alert per episode: fire when the 3 h drop reaches the threshold, re-arm
    when the drop falls to 0.5 hPa below it. confirm=True requires three
    consecutive samples at or above the threshold.
    """
    rows = []
    for item in series:
        if len(item) == 2:
            rows.append((item[0], item[1], "outside"))
        else:
            rows.append((item[0], item[1], item[2]))
    rows.sort(key=lambda x: x[0])
    state = default_state()
    notice_n = strong_n = 0
    confirmed_n = confirmed_s = 0
    streak_n = streak_s = 0
    events = []
    for i, (t, hpa, src) in enumerate(rows):
        window = [r for r in rows[: i + 1] if r[0] >= t - timedelta(hours=WINDOW_H + 0.4)]
        reading = drop_3h(window, now=t)
        if not reading.get("ok"):
            streak_n = streak_s = 0
            continue
        drop = reading["drop_hpa"]
        fire = evaluate(state, reading, notice_hpa, strong_hpa)
        if drop >= notice_hpa:
            streak_n += 1
        else:
            streak_n = 0
        if drop >= strong_hpa:
            streak_s += 1
        else:
            streak_s = 0
        if fire:
            if fire == "strong":
                strong_n += 1
                state["strong_latched"] = True
                state["notice_latched"] = True
                if streak_s >= 3:
                    confirmed_s += 1
            else:
                notice_n += 1
                state["notice_latched"] = True
                if streak_n >= 3:
                    confirmed_n += 1
            events.append({"t": t.isoformat(), "level": fire, "drop_hpa": round(drop, 3)})
    return {
        "notice_episodes": notice_n,
        "strong_episodes": strong_n,
        "notice_confirmed": confirmed_n,
        "strong_confirmed": confirmed_s,
        "events": events,
        "samples": len(rows),
    }


def load_replay_csv(path, value_col="pressure_hpa"):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            t = _parse_ts(r.get("time_utc"))
            v = _fnum(r.get(value_col) or r.get("outside_hpa") or r.get("pressure_hpa"))
            if t is None or v is None:
                continue
            if not (HPA_MIN < v < HPA_MAX):
                continue
            rows.append((t, v, "outside"))
    rows.sort(key=lambda x: x[0])
    return rows
