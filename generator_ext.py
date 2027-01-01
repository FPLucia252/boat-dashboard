#!/usr/bin/env python3
"""Generator card data for the Engines tab (read-only).

Panel readings come from photos (CSV). Runtime since the latest reading comes
from the existing genbatt-health events and state files. This module never
scans the power logs and never writes boat or app files.
"""
import csv
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/Nassau")
OVERLAP_S = 5 * 60  # ignore a few minutes of runtime after a shutdown photo
READINGS_HEADER = ["time_et", "hours", "coolant_f", "oil_psi", "panel_batt_v", "note"]

BASE = os.path.dirname(os.path.abspath(__file__))
SEED_READINGS = os.path.join(BASE, "data", "generator-readings.seed.csv")
RUNTIME_READINGS = os.path.join(BASE, "state", "generator-readings.csv")
CONFIG_PATH = os.path.join(BASE, "data", "generator.json")
RUNTIME_OIL_NAME = os.path.join("state", "generator-oil.json")


def fnum(x):
    try:
        if x is None or str(x).strip() == "":
            return None
        return float(x)
    except Exception:
        return None


def parse_ts(s):
    if not s:
        return None
    t = str(s).strip()
    if not t:
        return None
    try:
        if t.endswith("Z"):
            t = t[:-1] + "+00:00"
        d = datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=ET)
        return d
    except Exception:
        return None


def date_label(dt):
    if dt is None:
        return None
    d = dt.astimezone(ET)
    return d.strftime("%b ") + str(d.day)


def datetime_label(dt):
    if dt is None:
        return None
    d = dt.astimezone(ET)
    h = d.strftime("%I").lstrip("0") or "12"
    return d.strftime("%b ") + str(d.day) + ", " + h + d.strftime(":%M %p")


def readings_path(app_dir=None):
    base = app_dir or BASE
    runtime = os.path.join(base, "state", "generator-readings.csv")
    seed = os.path.join(base, "data", "generator-readings.seed.csv")
    if os.path.isfile(runtime):
        return runtime
    return seed


def load_readings(path):
    rows = []
    if not path or not os.path.isfile(path):
        return rows
    try:
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                t = parse_ts(r.get("time_et"))
                hours = fnum(r.get("hours"))
                if t is None or hours is None:
                    continue
                rows.append({
                    "time_et": t.isoformat(),
                    "time": t,
                    "hours": hours,
                    "coolant_f": fnum(r.get("coolant_f")),
                    "oil_psi": fnum(r.get("oil_psi")),
                    "panel_batt_v": fnum(r.get("panel_batt_v")),
                    "note": (r.get("note") or "").strip(),
                    "date_label": date_label(t),
                    "when_label": datetime_label(t),
                })
    except Exception:
        return []
    rows.sort(key=lambda x: x["time"])
    return rows


def runtime_oil_path(app_dir=None):
    return os.path.join(app_dir or BASE, RUNTIME_OIL_NAME)


def _oil_from_obj(src):
    oil = {"last_change_h": None, "last_change_date": None, "interval_h": None}
    if not isinstance(src, dict):
        return oil
    oil["last_change_h"] = fnum(src.get("last_change_h"))
    oil["interval_h"] = fnum(src.get("interval_h"))
    day = src.get("last_change_date")
    oil["last_change_date"] = str(day).strip() if day else None
    return oil


def load_config(path=None, app_dir=None):
    path = path or CONFIG_PATH
    oil = {"last_change_h": None, "last_change_date": None, "interval_h": None}
    try:
        with open(path) as fh:
            cfg = json.load(fh)
        src = cfg.get("oil") if isinstance(cfg, dict) else None
        oil = _oil_from_obj(src)
    except Exception:
        pass
    runtime = runtime_oil_path(app_dir)
    try:
        with open(runtime) as fh:
            over = json.load(fh)
        src = over.get("oil") if isinstance(over, dict) else over
        extra = _oil_from_obj(src if isinstance(src, dict) else {})
        for key, val in extra.items():
            if val is not None:
                oil[key] = val
    except Exception:
        pass
    return oil


def load_events(path):
    rows = []
    if not path or not os.path.isfile(path):
        return rows
    try:
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                t = parse_ts(r.get("event_time_et"))
                kind = (r.get("event") or "").strip()
                if t is None or not kind:
                    continue
                rows.append({
                    "time": t,
                    "event": kind,
                    "run_min": fnum(r.get("run_min")),
                })
    except Exception:
        return []
    rows.sort(key=lambda x: x["time"])
    return rows


def load_state(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def state_running(st):
    s = str((st or {}).get("state") or "").upper()
    return s.startswith("RUNNING") or "GENERATOR RUNNING" in s


def pair_runs(events, state, now):
    """Return [(start, stop_or_None), ...] from genbatt events, plus an open run."""
    runs = []
    open_start = None
    for ev in events:
        kind = ev["event"]
        t = ev["time"]
        if kind == "start":
            if open_start is None:
                open_start = t
        elif kind == "stop":
            if open_start is not None:
                runs.append([open_start, t])
                open_start = None
            elif ev.get("run_min"):
                runs.append([t - timedelta(minutes=ev["run_min"]), t])
        elif kind == "stop_retracted":
            if runs and runs[-1][1] is not None:
                open_start = runs[-1][0]
                runs.pop()
    running = state_running(state)
    last_start = parse_ts(((state or {}).get("last_start") or {}).get("time_et"))
    last_stop = parse_ts((state or {}).get("last_stop_time_et"))
    if running:
        start = open_start or last_start
        if start is not None:
            if last_stop is None or start > last_stop:
                open_start = start
    if open_start is not None:
        runs.append([open_start, None])
    # Keep chronological order and drop inverted pairs.
    out = []
    for start, stop in runs:
        if start is None:
            continue
        if stop is not None and stop < start:
            continue
        out.append((start, stop))
    out.sort(key=lambda x: x[0])
    return out


def runtime_after(reading_t, runs, now, overlap_s=OVERLAP_S):
    """Seconds of generator runtime after a panel reading.

    A photo taken mid-run counts only the remainder of that run. A photo taken
    at shutdown may sit a few minutes before the detected stop; that leftover
    is ignored so the hours baseline is not bumped by the same run twice.
    """
    if reading_t is None:
        return 0.0
    added = 0.0
    overlap = timedelta(seconds=overlap_s)
    for start, stop in runs:
        end = stop if stop is not None else now
        if end is None or end <= reading_t:
            continue
        if start < reading_t and stop is not None and (stop - reading_t) <= overlap:
            continue
        slice_start = start if start > reading_t else reading_t
        if end <= slice_start:
            continue
        added += (end - slice_start).total_seconds()
    return added


def latest_with(rows, key):
    found = None
    for r in rows:
        if r.get(key) is not None:
            found = r
    return found


def start_batt_from_state(state):
    v = fnum((state or {}).get("voltage_v"))
    t = parse_ts((state or {}).get("reading_time_et")) or parse_ts((state or {}).get("updated_et"))
    return v, t


def snapshot(now=None, home=None, app_dir=None, readings_file=None, events_file=None,
             state_file=None, config_file=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    home = home or os.path.expanduser("~")
    app_dir = app_dir or BASE
    readings_file = readings_file or readings_path(app_dir)
    events_file = events_file or os.path.join(home, "genbatt-health", "events.csv")
    state_file = state_file or os.path.join(home, "genbatt-health", "state.json")
    config_file = config_file or os.path.join(app_dir, "data", "generator.json")

    rows = load_readings(readings_file)
    events = load_events(events_file)
    state = load_state(state_file)
    oil = load_config(config_file, app_dir=app_dir)
    runs = pair_runs(events, state, now)
    running = state_running(state)
    if not running and runs and runs[-1][1] is None:
        running = True

    latest = rows[-1] if rows else None
    hours = None
    estimated = False
    runtime_h = 0.0
    runtime_available = bool(events) or bool(state)
    if latest:
        added_s = runtime_after(latest["time"], runs, now) if runtime_available else 0.0
        runtime_h = added_s / 3600.0
        hours = latest["hours"] + runtime_h
        estimated = runtime_h >= (1.0 / 60.0)  # at least one minute added

    oil_left = None
    if hours is not None and oil.get("last_change_h") is not None and oil.get("interval_h") is not None:
        oil_left = oil["last_change_h"] + oil["interval_h"] - hours

    cool = latest_with(rows, "coolant_f")
    press = latest_with(rows, "oil_psi")
    batt_v, batt_t = start_batt_from_state(state)

    history = []
    for r in rows:
        history.append({
            "time_et": r["time_et"],
            "when_label": r["when_label"],
            "date_label": r["date_label"],
            "hours": r["hours"],
            "coolant_f": r["coolant_f"],
            "oil_psi": r["oil_psi"],
            "panel_batt_v": r["panel_batt_v"],
            "note": r["note"],
        })

    note = None
    if not rows:
        note = "No generator panel readings yet"
    elif not runtime_available:
        note = "Runtime data unavailable; showing the last panel reading"

    return {
        "ok": True,
        "running": running,
        "hours": None if hours is None else round(hours, 1),
        "hours_estimated": estimated,
        "hours_basis_et": latest["time_et"] if latest else None,
        "hours_basis_label": latest["date_label"] if latest else None,
        "panel_hours": latest["hours"] if latest else None,
        "runtime_h_since_reading": round(runtime_h, 3) if latest else None,
        "runtime_available": runtime_available,
        "oil_hours_left": None if oil_left is None else round(oil_left, 1),
        "oil_last_change_h": oil.get("last_change_h"),
        "oil_last_change_date": oil.get("last_change_date"),
        "oil_interval_h": oil.get("interval_h"),
        "coolant_f": cool["coolant_f"] if cool else None,
        "coolant_label": cool["date_label"] if cool else None,
        "coolant_et": cool["time_et"] if cool else None,
        "oil_psi": press["oil_psi"] if press else None,
        "oil_psi_label": press["date_label"] if press else None,
        "oil_psi_et": press["time_et"] if press else None,
        "start_batt_v": None if batt_v is None else round(batt_v, 2),
        "start_batt_time_et": batt_t.isoformat() if batt_t else None,
        "readings": history,
        "note": note,
        "readings_source": "runtime" if readings_file.endswith("state/generator-readings.csv")
        or readings_file.endswith(os.path.join("state", "generator-readings.csv")) else "seed",
    }


def api_item(now=None):
    try:
        return {"generator_card": snapshot(now=now)}
    except Exception as e:
        return {"generator_card": {
            "ok": False,
            "running": False,
            "hours": None,
            "hours_estimated": False,
            "note": type(e).__name__,
            "readings": [],
        }}
