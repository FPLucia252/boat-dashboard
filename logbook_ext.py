"""Self-filling vessel logbook for Boat dashboard.

The owner types a short note; the entry is stamped once from recorded data.
Missing readings stay missing. Nothing is guessed. Backdating uses history.
Owner-only. Stored in state/logbook.json (gitignored), never under static/.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
M_TO_FT = 3.280839895
MS_TO_KN = 1.943844
PA_PER_INHG = 3386.389
NOTE_MAX = 400
KEEP_ENTRIES = 2000
_LOCK = threading.RLock()

SKIP_ALARM_MARKERS = ("preheatindicator", "shuttingdown", "preheat indicator", "shutting down")


def _home():
    return os.path.expanduser("~")


def logbook_path(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "logbook.json")


def checks_path(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "logbook_checks.json")


def _fnum(v):
    try:
        if v is None or str(v).strip() == "":
            return None
        x = float(v)
        return None if x != x else x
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


def iso_utc(d):
    if d is None:
        return None
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def et_label(d):
    if d is None:
        return None
    x = d.astimezone(ET)
    h = x.strftime("%I").lstrip("0") or "12"
    return x.strftime("%a %b ") + str(x.day) + ", " + h + x.strftime(":%M %p ET")


def _open_text(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", newline="", errors="replace")
    return open(path, newline="", errors="replace")


def day_files(directory, day, prefix="", suffix=".csv"):
    """Prefer plain CSV, also read .gz; skip duplicates of the same day."""
    plain = os.path.join(directory, "%s%s%s" % (prefix, day, suffix))
    gz = plain + ".gz"
    out = []
    if os.path.isfile(plain):
        out.append(plain)
    elif os.path.isfile(gz):
        out.append(gz)
    return out


def _iter_csv(path, comment_ok=False):
    try:
        with _open_text(path) as fh:
            if comment_ok:
                first = fh.readline()
                if not first.startswith("#"):
                    fh.seek(0)
            reader = csv.DictReader(fh)
            for row in reader:
                if not row:
                    continue
                yield row
    except Exception:
        return


def _closest(rows, target, max_s, time_key="t"):
    best = None
    best_dt = None
    for row in rows:
        t = row.get(time_key)
        if t is None:
            continue
        dt = abs((t - target).total_seconds())
        if dt <= max_s and (best_dt is None or dt < best_dt):
            best, best_dt = row, dt
    return best


def _at_or_before(rows, target, time_key="t"):
    best = None
    for row in rows:
        t = row.get(time_key)
        if t is None or t > target:
            continue
        if best is None or t > best[time_key]:
            best = row
    return best


def _stamp_field(value, source_t, unit=None, extra=None):
    if value is None:
        return None
    out = {"value": value, "time_utc": iso_utc(source_t) if source_t else None}
    if unit:
        out["unit"] = unit
    if extra:
        out.update(extra)
    return out


def _wx_rows(home, day):
    rows = []
    for path in day_files(os.path.join(home, "wx"), day):
        for r in _iter_csv(path):
            t = parse_ts(r.get("time_utc"))
            if t is None:
                continue
            tw = _fnum(r.get("tw_speed"))
            td = _fnum(r.get("tw_dir"))
            pa = _fnum(r.get("pressure"))
            rows.append({
                "t": t,
                "lat": _fnum(r.get("lat")),
                "lon": _fnum(r.get("lon")),
                "wind_kn": None if tw is None else tw * MS_TO_KN,
                "wind_deg": None if td is None else (math.degrees(td) + 360.0) % 360.0,
                "baro_inhg": None if pa is None else pa / PA_PER_INHG,
            })
    return rows


def _helm_depth_rows(home, day):
    rows = []
    for path in day_files(os.path.join(home, "helm-log"), day):
        for r in _iter_csv(path):
            t = parse_ts(r.get("utc") or r.get("time_utc"))
            d = _fnum(r.get("depth_bk_ft"))
            if t is None:
                continue
            rows.append({"t": t, "depth_ft": d, "lat": _fnum(r.get("lat")), "lon": _fnum(r.get("lon"))})
    return rows


def _engine_hour_rows(home, day):
    rows = []
    name = day + "-engine-temps"
    directory = os.path.join(home, "engine", "raw")
    paths = day_files(directory, name)
    if not paths:
        # files are named YYYY-MM-DD-engine-temps.csv
        plain = os.path.join(directory, day + "-engine-temps.csv")
        gz = plain + ".gz"
        if os.path.isfile(plain):
            paths = [plain]
        elif os.path.isfile(gz):
            paths = [gz]
    for path in paths:
        for r in _iter_csv(path, comment_ok=True):
            t = parse_ts(r.get("time_utc"))
            if t is None:
                continue
            rows.append({
                "t": t,
                "port": _fnum(r.get("port_hours")),
                "stbd": _fnum(r.get("stbd_hours")),
            })
    return rows


def _power_rows(home, day):
    rows = []
    for path in day_files(os.path.join(home, "power"), day):
        for r in _iter_csv(path):
            t = parse_ts(r.get("time_utc"))
            if t is None:
                continue
            rows.append({
                "t": t,
                "soc": _fnum(r.get("soc_pct")),
                "fuel": _fnum(r.get("fuel_pct")),
            })
    return rows


def _water_rows(home, day):
    rows = []
    for path in day_files(os.path.join(home, "water"), day):
        for r in _iter_csv(path):
            t = parse_ts(r.get("time_utc"))
            if t is None:
                continue
            gal = _fnum(r.get("gallons"))
            ratio = _fnum(r.get("level_ratio"))
            rows.append({
                "t": t,
                "gallons": gal,
                "pct": None if ratio is None else ratio * 100.0,
            })
    return rows


def _live_json(path):
    try:
        with open(path) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def stamp(when=None, home=None, app_dir=None, live=True):
    """Best-effort stamp. Each field independently null when missing."""
    home = home or _home()
    app_dir = app_dir or BASE
    now = datetime.now(timezone.utc)
    target = when or now
    if target.tzinfo is None:
        target = target.replace(tzinfo=ET)
    target_utc = target.astimezone(timezone.utc)
    day = target_utc.strftime("%Y-%m-%d")
    prev = (target_utc - timedelta(days=1)).strftime("%Y-%m-%d")
    nxt = (target_utc + timedelta(days=1)).strftime("%Y-%m-%d")
    days = [prev, day, nxt]
    backdated = abs((now - target_utc).total_seconds()) > 120

    wx = []
    helm = []
    eng = []
    power = []
    water = []
    for d in days:
        wx.extend(_wx_rows(home, d))
        helm.extend(_helm_depth_rows(home, d))
        eng.extend(_engine_hour_rows(home, d))
        power.extend(_power_rows(home, d))
        water.extend(_water_rows(home, d))

    out = {
        "position": None,
        "wind": None,
        "barometer": None,
        "depth": None,
        "port_engine_hours": None,
        "starboard_engine_hours": None,
        "generator_hours": None,
        "soc": None,
        "fuel": None,
        "water": None,
    }

    use_live = live and not backdated

    if use_live:
        wxj = _live_json(os.path.join(home, "wx", "status.json")) or {}
        latest = wxj.get("latest") if isinstance(wxj.get("latest"), dict) else {}
        t = parse_ts(latest.get("time_utc") or wxj.get("last_poll"))
        if t and (now - t.astimezone(timezone.utc)).total_seconds() <= 900:
            lat, lon = _fnum(latest.get("lat")), _fnum(latest.get("lon"))
            if lat is not None and lon is not None:
                out["position"] = _stamp_field(
                    {"lat": round(lat, 5), "lon": round(lon, 5)}, t)
            tw = _fnum(latest.get("tw_speed"))
            td = _fnum(latest.get("tw_dir"))
            if tw is not None:
                extra = {}
                if td is not None:
                    extra["dir_deg"] = round((math.degrees(td) + 360.0) % 360.0)
                out["wind"] = _stamp_field(round(tw * MS_TO_KN, 1), t, "kn", extra)
            pa = _fnum(latest.get("pressure"))
            if pa is not None:
                out["barometer"] = _stamp_field(round(pa / PA_PER_INHG, 3), t, "inHg")

        engj = _live_json(os.path.join(home, "engine", "status.json")) or {}
        t_e = parse_ts(engj.get("updated"))
        port_h = _fnum((engj.get("port") or {}).get("hours"))
        stbd_h = _fnum((engj.get("stbd") or {}).get("hours"))
        if port_h is not None:
            out["port_engine_hours"] = _stamp_field(round(port_h, 1), t_e, "h",
                                                    {"label": "Port engine"})
        if stbd_h is not None:
            out["starboard_engine_hours"] = _stamp_field(round(stbd_h, 1), t_e, "h",
                                                         {"label": "Starboard engine"})

        pw = _live_json(os.path.join(home, "power", "status.json")) or {}
        plat = pw.get("latest") if isinstance(pw.get("latest"), dict) else {}
        t_p = parse_ts(plat.get("time_utc") or pw.get("last_poll"))
        soc = _fnum(plat.get("soc_pct"))
        fuel = _fnum(plat.get("fuel_pct"))
        if soc is not None:
            out["soc"] = _stamp_field(round(soc, 1), t_p, "%")
        if fuel is not None:
            out["fuel"] = _stamp_field(round(fuel, 1), t_p, "%")

        wj = _live_json(os.path.join(home, "water", "status.json")) or {}
        wl = wj.get("latest") if isinstance(wj.get("latest"), dict) else {}
        t_w = parse_ts(wl.get("time_utc") or wj.get("last_poll"))
        gal = _fnum(wl.get("gallons"))
        ratio = _fnum(wl.get("level_ratio"))
        if gal is not None or ratio is not None:
            extra = {}
            if ratio is not None:
                extra["pct"] = round(ratio * 100.0, 1)
            out["water"] = _stamp_field(None if gal is None else round(gal, 1), t_w, "gal", extra)

        # Depth: helm log is the app convention (below keel, ft).
        if helm:
            near = _closest([r for r in helm if r.get("depth_ft") is not None], target_utc, 180)
            if near:
                out["depth"] = _stamp_field(round(near["depth_ft"], 1), near["t"], "ft",
                                            {"note": "below keel"})

        try:
            import generator_ext
            snap = generator_ext.snapshot(now=now, home=home, app_dir=app_dir)
            if snap.get("hours") is not None:
                extra = {"label": "generator hours"}
                if snap.get("hours_estimated"):
                    extra["estimated"] = True
                out["generator_hours"] = _stamp_field(snap["hours"], now, "h", extra)
        except Exception:
            pass

    # History fills any field still missing, and is the only source when backdating.
    wx_hit = _closest(wx, target_utc, 15 * 60)
    if wx_hit:
        if out["position"] is None and wx_hit.get("lat") is not None and wx_hit.get("lon") is not None:
            out["position"] = _stamp_field(
                {"lat": round(wx_hit["lat"], 5), "lon": round(wx_hit["lon"], 5)}, wx_hit["t"])
        if out["wind"] is None and wx_hit.get("wind_kn") is not None:
            extra = {}
            if wx_hit.get("wind_deg") is not None:
                extra["dir_deg"] = round(wx_hit["wind_deg"])
            out["wind"] = _stamp_field(round(wx_hit["wind_kn"], 1), wx_hit["t"], "kn", extra)
        if out["barometer"] is None and wx_hit.get("baro_inhg") is not None:
            out["barometer"] = _stamp_field(round(wx_hit["baro_inhg"], 3), wx_hit["t"], "inHg")

    if out["depth"] is None:
        near = _closest([r for r in helm if r.get("depth_ft") is not None], target_utc, 15 * 60)
        if near:
            out["depth"] = _stamp_field(round(near["depth_ft"], 1), near["t"], "ft",
                                        {"note": "below keel"})
        if out["position"] is None and near and near.get("lat") is not None:
            out["position"] = _stamp_field(
                {"lat": round(near["lat"], 5), "lon": round(near["lon"], 5)}, near["t"])

    # Engine hours do not change with the engine off: last value at or before.
    eng_hit = _at_or_before(eng, target_utc)
    if eng_hit:
        if out["port_engine_hours"] is None and eng_hit.get("port") is not None:
            out["port_engine_hours"] = _stamp_field(round(eng_hit["port"], 1), eng_hit["t"], "h",
                                                    {"label": "Port engine"})
        if out["starboard_engine_hours"] is None and eng_hit.get("stbd") is not None:
            out["starboard_engine_hours"] = _stamp_field(round(eng_hit["stbd"], 1), eng_hit["t"], "h",
                                                         {"label": "Starboard engine"})

    pw_hit = _closest(power, target_utc, 10 * 60)
    if pw_hit:
        if out["soc"] is None and pw_hit.get("soc") is not None:
            out["soc"] = _stamp_field(round(pw_hit["soc"], 1), pw_hit["t"], "%")
        if out["fuel"] is None and pw_hit.get("fuel") is not None:
            out["fuel"] = _stamp_field(round(pw_hit["fuel"], 1), pw_hit["t"], "%")

    wa_hit = _closest(water, target_utc, 20 * 60)
    if wa_hit and out["water"] is None:
        extra = {}
        if wa_hit.get("pct") is not None:
            extra["pct"] = round(wa_hit["pct"], 1)
        if wa_hit.get("gallons") is not None or extra:
            out["water"] = _stamp_field(
                None if wa_hit.get("gallons") is None else round(wa_hit["gallons"], 1),
                wa_hit["t"], "gal", extra)

    if out["generator_hours"] is None:
        try:
            import generator_ext
            path = generator_ext.readings_path(app_dir)
            rows = generator_ext.load_readings(path)
            prior = [r for r in rows if r.get("time") and r["time"] <= target]
            if prior:
                last = prior[-1]
                extra = {"label": "generator hours", "from_panel": True}
                hours = last["hours"]
                # Runtime after the panel reading, up to the requested time, labeled estimate.
                try:
                    events = generator_ext.load_events(os.path.join(home, "genbatt-health", "events.csv"))
                    state = generator_ext.load_state(os.path.join(home, "genbatt-health", "state.json"))
                    runs = generator_ext.pair_runs(events, state, target)
                    added = generator_ext.runtime_after(last["time"], runs, target) / 3600.0
                    if added >= (1.0 / 60.0):
                        hours = hours + added
                        extra["estimated"] = True
                except Exception:
                    pass
                out["generator_hours"] = _stamp_field(round(hours, 1), last["time"], "h", extra)
        except Exception:
            pass

    return out


def _empty_store():
    return {"entries": []}


def load_store(app_dir=None):
    path = logbook_path(app_dir)
    try:
        with open(path) as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            raise ValueError
        return data
    except Exception:
        return _empty_store()


def save_store(store, app_dir=None):
    path = logbook_path(app_dir)
    try:
        import live_paths
        live_paths.refuse_live_write(path)
    except ImportError:
        pass
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".logbook-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(store, fh, indent=1)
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


def _clean_note(note):
    text = " ".join(str(note or "").split())
    if not text:
        return None, "Type a short note."
    if len(text) > NOTE_MAX:
        return None, "Keep the note under %d characters." % NOTE_MAX
    return text, None


def add_entry(note, when=None, home=None, app_dir=None, who="owner"):
    text, err = _clean_note(note)
    if err:
        return 400, {"ok": False, "error": err}
    target = parse_ts(when) if when else datetime.now(timezone.utc)
    if when and target is None:
        return 400, {"ok": False, "error": "Could not read that time."}
    stamps = stamp(when=target, home=home, app_dir=app_dir, live=True)
    entry = {
        "id": uuid.uuid4().hex[:12],
        "note": text,
        "time_utc": iso_utc(target),
        "time_et": et_label(target),
        "created_utc": iso_utc(datetime.now(timezone.utc)),
        "who": who,
        "stamp": stamps,
        "edited": False,
    }
    with _LOCK:
        store = load_store(app_dir)
        store["entries"].append(entry)
        store["entries"] = store["entries"][-KEEP_ENTRIES:]
        save_store(store, app_dir)
    return 200, {"ok": True, "entry": public_entry(entry)}


def edit_entry(entry_id, note=None, when=None, restamp=False, home=None, app_dir=None, who="owner"):
    with _LOCK:
        store = load_store(app_dir)
        found = None
        for e in store["entries"]:
            if e.get("id") == entry_id:
                found = e
                break
        if found is None:
            return 404, {"ok": False, "error": "No such log entry."}
        if note is not None:
            text, err = _clean_note(note)
            if err:
                return 400, {"ok": False, "error": err}
            found["note"] = text
        if when:
            target = parse_ts(when)
            if target is None:
                return 400, {"ok": False, "error": "Could not read that time."}
            found["time_utc"] = iso_utc(target)
            found["time_et"] = et_label(target)
            restamp = True
        if restamp:
            target = parse_ts(found.get("time_utc"))
            found["stamp"] = stamp(when=target, home=home, app_dir=app_dir, live=True)
        found["edited"] = True
        found["edited_utc"] = iso_utc(datetime.now(timezone.utc))
        found["who"] = who
        save_store(store, app_dir)
        return 200, {"ok": True, "entry": public_entry(found)}


def delete_entry(entry_id, app_dir=None):
    with _LOCK:
        store = load_store(app_dir)
        before = len(store["entries"])
        store["entries"] = [e for e in store["entries"] if e.get("id") != entry_id]
        if len(store["entries"]) == before:
            return 404, {"ok": False, "error": "No such log entry."}
        save_store(store, app_dir)
        return 200, {"ok": True}


def public_entry(e):
    return {
        "id": e.get("id"),
        "note": e.get("note"),
        "time_utc": e.get("time_utc"),
        "time_et": e.get("time_et"),
        "stamp": e.get("stamp") or {},
        "edited": bool(e.get("edited")),
        "kind": e.get("kind") or "note",
    }


def list_entries(app_dir=None, limit=80):
    store = load_store(app_dir)
    entries = list(store.get("entries") or [])
    entries.sort(key=lambda e: e.get("time_utc") or "", reverse=True)
    return [public_entry(e) for e in entries[:limit]]


def _load_checks(app_dir=None):
    try:
        with open(checks_path(app_dir)) as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data.setdefault("dismissed", [])
            data.setdefault("kept", [])
            return data
    except Exception:
        pass
    return {"dismissed": [], "kept": []}


def _save_checks(data, app_dir=None):
    path = checks_path(app_dir)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".lbchk-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=1)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _alarm_rows(home, start, end):
    rows = []
    day = start.astimezone(timezone.utc).date()
    last = end.astimezone(timezone.utc).date()
    directory = os.path.join(home, "alarms")
    while day <= last:
        name = "events-" + day.isoformat()
        paths = []
        plain = os.path.join(directory, name + ".csv")
        gz = plain + ".gz"
        if os.path.isfile(plain):
            paths.append(plain)
        if os.path.isfile(gz) and not os.path.isfile(plain):
            paths.append(gz)
        elif os.path.isfile(gz) and os.path.isfile(plain):
            pass
        for path in paths:
            try:
                with _open_text(path) as fh:
                    raw = fh.read().replace("\x00", "")
                reader = csv.DictReader(raw.splitlines())
                for r in reader:
                    t = parse_ts(r.get("time_utc"))
                    if t is None:
                        continue
                    tu = t.astimezone(timezone.utc)
                    if tu < start or tu > end:
                        continue
                    rows.append({
                        "t": tu,
                        "path": r.get("path") or "",
                        "physical": (r.get("physical") or "").strip(),
                        "state": (r.get("state") or "").strip(),
                        "message": r.get("message") or "",
                    })
            except Exception:
                continue
        day += timedelta(days=1)
    return rows


def _is_engine_alarm(row):
    path = (row.get("path") or "").lower()
    phys = row.get("physical") or ""
    if phys not in ("port", "stbd"):
        if "propulsion." not in path:
            return False
    blob = path + " " + (row.get("message") or "").lower()
    for marker in SKIP_ALARM_MARKERS:
        if marker in blob.replace(" ", "").lower() or marker in blob:
            return False
    state = (row.get("state") or "").lower()
    if state in ("", "normal", "null"):
        return False
    return True


def _engine_label(physical):
    if physical == "port":
        return "Port engine"
    if physical == "stbd":
        return "Starboard engine"
    return "Engine"


def last_passage(home=None):
    """Most recent completed passage from arrival-watch events, deduped."""
    home = home or _home()
    path = os.path.join(home, "arrival-watch", "events.jsonl")
    events = []
    seen = set()
    if not os.path.isfile(path):
        return None
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                payload = rec.get("payload") if isinstance(rec, dict) else None
                if not isinstance(payload, dict):
                    continue
                ev = payload.get("event")
                if ev not in ("departed", "arrived"):
                    continue
                eid = payload.get("event_id")
                if eid:
                    if eid in seen:
                        continue
                    seen.add(eid)
                events.append(payload)
    except Exception:
        return None
    arrived = [e for e in events if e.get("event") == "arrived"]
    if not arrived:
        return None
    last = arrived[-1]
    start = parse_ts((last.get("leg") or {}).get("start_utc") or last.get("departure_utc"))
    end = parse_ts(last.get("time_utc"))
    if start is None or end is None:
        return None
    # Widen to engine start before departure and shutdown after arrival when known.
    start_u = start.astimezone(timezone.utc) - timedelta(minutes=20)
    end_u = end.astimezone(timezone.utc) + timedelta(minutes=30)
    engines = last.get("engines") or {}
    for key in ("port_engine", "starboard_engine"):
        on_et = (engines.get(key) or {}).get("on_et")
        # on_et is a label, not ISO; skip if unparsable
        t = parse_ts(on_et) if on_et and "T" in str(on_et) else None
        if t and t.astimezone(timezone.utc) < start_u:
            start_u = t.astimezone(timezone.utc)
    return {
        "event_id": last.get("event_id"),
        "start_utc": iso_utc(start_u),
        "end_utc": iso_utc(end_u),
        "arrive_utc": iso_utc(end),
        "place": last.get("place") or last.get("position_ddm"),
    }


def suggested_checks(home=None, app_dir=None):
    home = home or _home()
    passage = last_passage(home)
    if not passage:
        return []
    start = parse_ts(passage["start_utc"])
    end = parse_ts(passage["end_utc"])
    rows = _alarm_rows(home, start.astimezone(timezone.utc), end.astimezone(timezone.utc))
    groups = {}
    for row in rows:
        if not _is_engine_alarm(row):
            continue
        phys = row.get("physical") or ""
        if phys not in ("port", "stbd"):
            path = row.get("path") or ""
            # SK labels are swapped: propulsion.starboard = physical port.
            if "propulsion.starboard." in path:
                phys = "port"
            elif "propulsion.port." in path:
                phys = "stbd"
            else:
                continue
        key = phys + "|" + (row.get("path") or "")
        g = groups.get(key)
        if g is None:
            groups[key] = {
                "id": passage["event_id"] + ":" + key,
                "physical": phys,
                "engine": _engine_label(phys),
                "path": row.get("path"),
                "message": row.get("message") or row.get("path"),
                "count": 1,
                "first_utc": iso_utc(row["t"]),
                "last_utc": iso_utc(row["t"]),
                "passage": passage,
            }
        else:
            g["count"] += 1
            g["last_utc"] = iso_utc(row["t"])
    checks = _load_checks(app_dir)
    hidden = set(checks.get("dismissed") or []) | set(checks.get("kept") or [])
    out = [g for g in groups.values() if g["id"] not in hidden]
    out.sort(key=lambda x: x.get("first_utc") or "")
    return out


def keep_check(check_id, home=None, app_dir=None, who="owner"):
    items = suggested_checks(home=home, app_dir=app_dir)
    found = next((c for c in items if c["id"] == check_id), None)
    if not found:
        # Maybe already kept; still 404 if unknown.
        return 404, {"ok": False, "error": "No such suggested check."}
    note = "Check %s: %s" % (found["engine"], found["message"] or found["path"])
    code, payload = add_entry(note, when=found.get("last_utc"), home=home, app_dir=app_dir, who=who)
    if code != 200:
        return code, payload
    with _LOCK:
        data = _load_checks(app_dir)
        if check_id not in data["kept"]:
            data["kept"].append(check_id)
        _save_checks(data, app_dir)
    payload["check"] = found
    return 200, payload


def dismiss_check(check_id, app_dir=None):
    with _LOCK:
        data = _load_checks(app_dir)
        if check_id not in data["dismissed"]:
            data["dismissed"].append(check_id)
        _save_checks(data, app_dir)
    return 200, {"ok": True}


def page_payload(home=None, app_dir=None):
    try:
        checks = suggested_checks(home=home, app_dir=app_dir)
    except Exception:
        checks = []
    return {
        "ok": True,
        "entries": list_entries(app_dir),
        "checks": checks,
    }


def handle(path, body, home=None, app_dir=None, who="owner"):
    body = body if isinstance(body, dict) else {}
    if path == "/api/logbook":
        return 200, page_payload(home=home, app_dir=app_dir)
    if path == "/api/logbook/add":
        return add_entry(body.get("note"), when=body.get("time"), home=home, app_dir=app_dir, who=who)
    if path == "/api/logbook/edit":
        return edit_entry(body.get("id"), note=body.get("note"), when=body.get("time"),
                          restamp=bool(body.get("restamp")), home=home, app_dir=app_dir, who=who)
    if path == "/api/logbook/delete":
        return delete_entry(body.get("id"), app_dir=app_dir)
    if path == "/api/logbook/keep-check":
        return keep_check(body.get("id"), home=home, app_dir=app_dir, who=who)
    if path == "/api/logbook/dismiss-check":
        return dismiss_check(body.get("id"), app_dir=app_dir)
    return 404, {"ok": False, "error": "not found"}
