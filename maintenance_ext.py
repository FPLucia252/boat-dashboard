"""Owner-only Maintenance tab for Boat dashboard.

Runtime data lives in state/maintenance.json (gitignored). Hours come from the
same sources as the Engines tab: static/engine-hours.json (physical port/stbd)
and generator_ext.snapshot(). No background timers; compute on request.
"""
from __future__ import annotations

import base64
import csv
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import maintenance_import
import maintenance_pdf

BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
_LOCK = threading.RLock()
MAX_UPLOAD = 1500 * 1024
ALLOWED_UPLOAD = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}
SOON_HOURS = 25.0
SOON_DAYS = 30
NOTE_MAX = 2000
TITLE_MAX = 160

EMPTY = {
    "schema_version": 1,
    "equipment": [],
    "logs": [],
    "intervals": [],
    "inventory": [],
    "spares": [],
    "faults": [],
    "issues": [],
    "job_cards": {},
    "expiry": [],
    "haul_out": [],
    "tasks": [],
    "files": [],
}


def _home():
    return os.path.expanduser("~")


def store_path(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "maintenance.json")


def uploads_dir(app_dir=None):
    return os.path.join(app_dir or BASE, "state", "maintenance-uploads")


def _fnum(v):
    try:
        if v is None or str(v).strip() == "":
            return None
        x = float(v)
        return None if x != x else x
    except Exception:
        return None


def _today():
    return datetime.now(ET).date()


def parse_date(s):
    if not s:
        return None
    t = str(s).strip()[:10]
    try:
        return date.fromisoformat(t)
    except Exception:
        return None


def date_label(d):
    if d is None:
        return None
    if isinstance(d, str):
        parsed = parse_date(d)
        if parsed is None:
            return d
        d = parsed
    return d.strftime("%b ") + str(d.day) + d.strftime(", %Y")


FRIENDLY_LABELS = {
    "(stbd) inboard": "Starboard engine",
    "(starboard) inboard": "Starboard engine",
    "(port) inboard": "Port engine",
    "(center) generator": "Generator",
    "(port) transmission": "Port saildrive",
    "(stbd) transmission": "Starboard saildrive",
    "(starboard) transmission": "Starboard saildrive",
}


def friendly_label(value):
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    mapped = FRIENDLY_LABELS.get(raw.lower())
    return mapped or raw


def friendly_system(value):
    if value is None or str(value).strip() == "":
        return "Other"
    raw = str(value).strip()
    return raw[:1].upper() + raw[1:]


def month_label(d):
    if d is None:
        return None
    if isinstance(d, str):
        d = parse_date(d)
    if d is None:
        return None
    return d.strftime("%b %Y")


def add_months(d, months):
    if d is None or months is None:
        return None
    m0 = d.month - 1 + int(months)
    year = d.year + m0 // 12
    month = m0 % 12 + 1
    day = min(d.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day)


def _refuse(path):
    try:
        import live_paths
        live_paths.refuse_live_write(path)
    except ImportError:
        pass


def _atomic_write(path, data, mode=0o644):
    _refuse(path)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".maint-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_store(app_dir=None):
    path = store_path(app_dir)
    data = json.loads(json.dumps(EMPTY))
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                data.update(raw)
        except Exception:
            pass
    for k, v in EMPTY.items():
        data.setdefault(k, json.loads(json.dumps(v)))
    if not isinstance(data.get("job_cards"), dict):
        data["job_cards"] = {}
    return data


def save_store(store, app_dir=None):
    path = store_path(app_dir)
    blob = json.dumps(store, indent=1, ensure_ascii=False).encode("utf-8") + b"\n"
    _atomic_write(path, blob)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def live_hours(app_dir=None, home=None):
    """Physical port/starboard hours and generator hours. Never reads Signal K."""
    app_dir = app_dir or BASE
    home = home or _home()
    out = {
        "port": None, "starboard": None, "generator": None,
        "port_src": None, "starboard_src": None, "generator_src": None,
        "generator_estimated": False,
    }
    eh = _read_json(os.path.join(app_dir, "static", "engine-hours.json")) or {}
    port = eh.get("port") or {}
    stbd = eh.get("stbd") or {}
    if _fnum(port.get("hours")) is not None:
        out["port"] = round(float(port["hours"]), 1)
        out["port_src"] = port.get("hours_src") or "engine-hours"
    if _fnum(stbd.get("hours")) is not None:
        out["starboard"] = round(float(stbd["hours"]), 1)
        out["starboard_src"] = stbd.get("hours_src") or "engine-hours"
    try:
        import generator_ext
        snap = generator_ext.snapshot(home=home, app_dir=app_dir)
        if _fnum(snap.get("hours")) is not None:
            out["generator"] = round(float(snap["hours"]), 1)
            out["generator_src"] = "generator_card"
            out["generator_estimated"] = bool(snap.get("hours_estimated"))
            out["generator_basis"] = snap.get("hours_basis_label")
    except Exception:
        pass
    return out


def oil_baselines(app_dir=None):
    app_dir = app_dir or BASE
    oil = _read_json(os.path.join(app_dir, "static", "engine-oil.json")) or {}
    try:
        import generator_ext
        g_oil = generator_ext.load_config(
            os.path.join(app_dir, "data", "generator.json"), app_dir=app_dir)
    except Exception:
        gen = _read_json(os.path.join(app_dir, "data", "generator.json")) or {}
        g_oil = gen.get("oil") or {}
    return {
        "interval_h": _fnum(oil.get("interval_h")),
        "port_h": _fnum((oil.get("port") or {}).get("last_change_h")),
        "starboard_h": _fnum((oil.get("stbd") or {}).get("last_change_h")),
        "engine_date": oil.get("last_change_date"),
        "generator_h": _fnum(g_oil.get("last_change_h")),
        "generator_date": g_oil.get("last_change_date"),
        "generator_interval_h": _fnum(g_oil.get("interval_h")),
    }


def meter_hours(hours, meter):
    if meter == "port":
        return hours.get("port")
    if meter in ("starboard", "stbd"):
        return hours.get("starboard")
    if meter == "generator":
        return hours.get("generator")
    return None


def _interval_view(iv, hours, oil, today, usage):
    rec = dict(iv)
    meter = rec.get("hour_meter")
    current = meter_hours(hours, meter)
    last_h = _fnum(rec.get("last_hours"))
    last_d = parse_date(rec.get("last_date"))
    interval_h = _fnum(rec.get("interval_hours"))
    interval_m = rec.get("interval_months")
    try:
        interval_m = int(interval_m) if interval_m is not None else None
    except Exception:
        interval_m = None
    basis = rec.get("basis") or ""
    baseline = rec.get("oil_baseline")
    if baseline == "port" and oil.get("port_h") is not None:
        last_h = oil["port_h"]
        if oil.get("engine_date"):
            last_d = parse_date(oil["engine_date"]) or last_d
        if oil.get("interval_h") is not None:
            interval_h = oil["interval_h"]
    elif baseline == "starboard" and oil.get("starboard_h") is not None:
        last_h = oil["starboard_h"]
        if oil.get("engine_date"):
            last_d = parse_date(oil["engine_date"]) or last_d
        if oil.get("interval_h") is not None:
            interval_h = oil["interval_h"]
    elif baseline == "generator":
        if oil.get("generator_h") is not None:
            last_h = oil["generator_h"]
        if oil.get("generator_date"):
            last_d = parse_date(oil["generator_date"]) or last_d
        if oil.get("generator_interval_h") is not None:
            interval_h = oil["generator_interval_h"]

    hours_left = None
    hours_due = False
    if interval_h is not None and last_h is not None and current is not None:
        hours_left = round(last_h + interval_h - current, 1)
        hours_due = hours_left <= 0

    cal_due = None
    cal_overdue = False
    days_left = None
    if interval_m and last_d:
        cal_due = add_months(last_d, interval_m)
        days_left = (cal_due - today).days
        cal_overdue = days_left <= 0

    due_once = parse_date(rec.get("due_date"))
    if basis in ("once", "one_off") and due_once:
        cal_due = due_once
        days_left = (cal_due - today).days
        cal_overdue = days_left <= 0
    computed = basis in ("whichever_first", "calendar", "hours", "once", "one_off")
    overdue = False
    soon = False
    if basis == "whichever_first":
        overdue = hours_due or cal_overdue
        soon = (hours_left is not None and 0 < hours_left < SOON_HOURS) or (
            days_left is not None and 0 < days_left <= SOON_DAYS
        )
    elif basis == "calendar":
        overdue = cal_overdue
        soon = days_left is not None and 0 < days_left <= SOON_DAYS
    elif basis == "hours":
        overdue = hours_due
        soon = hours_left is not None and 0 < hours_left < SOON_HOURS
    elif basis in ("once", "one_off"):
        overdue = cal_overdue
        soon = days_left is not None and 0 < days_left <= SOON_DAYS

    predicted = None
    rate = None
    if meter and usage.get(meter if meter != "stbd" else "starboard"):
        rate = usage.get("starboard" if meter in ("starboard", "stbd") else meter)
    if rate and hours_left is not None and hours_left > 0 and rate > 0:
        days = hours_left / rate
        if days < 3650:
            predicted = today + timedelta(days=int(round(days)))
    if cal_due and predicted:
        predicted = min(predicted, cal_due)
    elif cal_due and not predicted:
        predicted = cal_due

    status = "none"
    if basis in ("haul_out", "as_needed", "on_condition"):
        status = basis
    elif overdue:
        status = "overdue"
    elif soon:
        status = "soon"
    elif computed:
        status = "ok"

    rec.update({
        "system_label": friendly_system(iv.get("system")),
        "current_hours": current,
        "last_hours_effective": last_h,
        "last_date_effective": last_d.isoformat() if last_d else rec.get("last_date"),
        "last_date_label": date_label(last_d) if last_d else date_label(rec.get("last_date")),
        "interval_hours_effective": interval_h,
        "hours_left": hours_left,
        "calendar_due": cal_due.isoformat() if cal_due else None,
        "calendar_due_label": date_label(cal_due) if cal_due else None,
        "days_left": days_left,
        "predicted_due": predicted.isoformat() if predicted else None,
        "predicted_due_label": month_label(predicted) if predicted else None,
        "status": status,
        "overdue": overdue,
        "soon": soon,
        "computed": computed,
    })
    return rec


def usage_rates(app_dir=None, home=None, hours=None, store=None, today=None):
    """Hours per day from recent runs, else from hours gained since last service."""
    app_dir = app_dir or BASE
    home = home or _home()
    today = today or _today()
    hours = hours or live_hours(app_dir, home)
    rates = {"port": None, "starboard": None, "generator": None}
    runs_path = os.path.join(home, "engine-runs", "runs.csv")
    if os.path.isfile(runs_path):
        cutoff = datetime.now(timezone.utc) - timedelta(days=60)
        gained = {"port": 0.0, "starboard": 0.0}
        first_t = None
        last_t = None
        try:
            with open(runs_path, newline="") as fh:
                for row in csv.DictReader(fh):
                    end = row.get("end_utc") or row.get("start_utc")
                    try:
                        t = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
                    except Exception:
                        continue
                    if t.tzinfo is None:
                        t = t.replace(tzinfo=timezone.utc)
                    if t < cutoff:
                        continue
                    # Signal K naming: physical port = stbd_hours_*, physical starboard = port_hours_*
                    p0, p1 = _fnum(row.get("stbd_hours_start")), _fnum(row.get("stbd_hours_end"))
                    s0, s1 = _fnum(row.get("port_hours_start")), _fnum(row.get("port_hours_end"))
                    if p0 is not None and p1 is not None and p1 >= p0:
                        gained["port"] += p1 - p0
                    if s0 is not None and s1 is not None and s1 >= s0:
                        gained["starboard"] += s1 - s0
                    first_t = t if first_t is None or t < first_t else first_t
                    last_t = t if last_t is None or t > last_t else last_t
        except Exception:
            first_t = None
        if first_t and last_t:
            span = max((datetime.now(timezone.utc) - first_t).total_seconds() / 86400.0, 1.0)
            if gained["port"] > 0:
                rates["port"] = gained["port"] / span
            if gained["starboard"] > 0:
                rates["starboard"] = gained["starboard"] / span

    # Generator: panel readings over time.
    try:
        import generator_ext
        path = generator_ext.readings_path(app_dir)
        rows = generator_ext.load_readings(path)
        if len(rows) >= 2:
            a, b = rows[0], rows[-1]
            if a.get("time") and b.get("time") and b["hours"] is not None and a["hours"] is not None:
                span = max((b["time"] - a["time"]).total_seconds() / 86400.0, 1.0)
                gained = float(b["hours"]) - float(a["hours"])
                if gained > 0:
                    rates["generator"] = gained / span
    except Exception:
        pass

    store = store or load_store(app_dir)
    for iv in store.get("intervals") or []:
        meter = iv.get("hour_meter")
        key = "starboard" if meter in ("starboard", "stbd") else meter
        if key not in rates or rates[key]:
            continue
        last_h = _fnum(iv.get("last_hours"))
        last_d = parse_date(iv.get("last_date"))
        current = meter_hours(hours, meter)
        if last_h is None or last_d is None or current is None:
            continue
        days = max((today - last_d).days, 1)
        gained = current - last_h
        if gained > 0:
            rates[key] = gained / days
    return rates


def due_payload(app_dir=None, home=None, today=None):
    app_dir = app_dir or BASE
    home = home or _home()
    today = today or _today()
    store = load_store(app_dir)
    hours = live_hours(app_dir, home)
    oil = oil_baselines(app_dir)
    usage = usage_rates(app_dir, home, hours, store, today)
    items = [_interval_view(iv, hours, oil, today, usage) for iv in store.get("intervals") or []]
    for task in store.get("tasks") or []:
        if task.get("done"):
            continue
        view = _interval_view({
            "id": task.get("id"),
            "item": task.get("title") or task.get("item"),
            "system": task.get("system") or "tasks",
            "equipment_ids": task.get("equipment_ids") or [],
            "basis": "once",
            "due_date": task.get("due_date"),
            "interval_text": "One-off",
            "last_note": task.get("notes") or task.get("note"),
            "location": task.get("location"),
            "parts": task.get("parts") or [],
            "one_off": True,
        }, hours, oil, today, usage)
        items.append(view)
    due = [x for x in items if x.get("computed") or x.get("basis") in ("haul_out", "as_needed", "on_condition")]
    due_soon = [x for x in items if x.get("overdue") or x.get("soon")]
    due_soon.sort(key=lambda x: (
        0 if x.get("overdue") else 1,
        x.get("hours_left") if x.get("hours_left") is not None else 9999,
        x.get("days_left") if x.get("days_left") is not None else 9999,
    ))
    return {
        "ok": True,
        "today": today.isoformat(),
        "hours": hours,
        "oil": oil,
        "usage_h_per_day": {k: (None if v is None else round(v, 3)) for k, v in usage.items()},
        "intervals": items,
        "due_soon": due_soon,
        "haul_out": haul_out_items(store, items),
        "issues": [i for i in store.get("issues") or [] if not i.get("fixed")],
        "expiry": expiry_items(store, today),
        "tasks": [t for t in store.get("tasks") or [] if not t.get("done")],
        "imported": bool(store.get("last_import")),
    }


def linked_parts_for(store, interval_id):
    cards = store.get("job_cards") or {}
    card = cards.get(interval_id) or {}
    iv = _find(store.get("intervals") or [], interval_id) or _find(store.get("tasks") or [], interval_id) or {}
    raw = list(card.get("parts") or []) or list(iv.get("parts") or [])
    stock = {s.get("id"): s for s in (store.get("spares") or []) + (store.get("inventory") or [])}
    out = []
    seen = set()
    for part in raw:
        if isinstance(part, str):
            sid = None
            name = part
            qty = 1
            match = None
            for sp in stock.values():
                blob = " ".join(str(sp.get(k) or "") for k in ("item", "part_number", "manufacturer")).lower()
                if part.lower() in blob or (sp.get("part_number") and str(sp.get("part_number")).lower() in part.lower()):
                    match = sp
                    break
            if match:
                sid = match.get("id")
                name = match.get("item") or part
        else:
            sid = part.get("spare_id") or part.get("id")
            qty = part.get("qty") if part.get("qty") is not None else part.get("quantity")
            qty = 1 if qty in (None, "") else qty
            sp = stock.get(sid) or {}
            name = part.get("item") or sp.get("item") or sid
        if sid and sid in seen:
            continue
        if sid:
            seen.add(sid)
        sp = stock.get(sid) or {}
        have = sp.get("quantity")
        try:
            qty_n = float(qty)
        except Exception:
            qty_n = 1
        after = None if have is None else max(0, float(have) - qty_n)
        out.append({
            "spare_id": sid,
            "item": name,
            "part_number": sp.get("part_number"),
            "qty": qty_n,
            "quantity": have,
            "after": after,
            "unknown": have is None,
            "linked": True,
        })
    return out


def default_parts_for_jobs(store, interval_ids):
    totals = {}
    order = []
    for iid in interval_ids or []:
        for part in linked_parts_for(store, iid):
            sid = part.get("spare_id")
            if not sid:
                continue
            if sid not in totals:
                totals[sid] = 0
                order.append(sid)
            totals[sid] += float(part.get("qty") or 0)
    return [{"spare_id": sid, "qty": totals[sid]} for sid in order if totals[sid] > 0]


def expiry_items(store, today=None):
    today = today or _today()
    out = []
    for rec in (store.get("expiry") or []) + (store.get("inventory") or []):
        exp = parse_date(rec.get("expiry"))
        if not exp:
            continue
        days = (exp - today).days
        out.append({
            "id": rec.get("id"),
            "item": rec.get("item"),
            "expiry": exp.isoformat(),
            "expiry_label": date_label(exp),
            "days_left": days,
            "overdue": days < 0,
            "soon": 0 <= days <= 60,
            "kind": rec.get("kind") or rec.get("category"),
            "location": rec.get("location"),
        })
    out.sort(key=lambda x: x.get("expiry") or "")
    return out


def haul_out_items(store, intervals=None):
    items = []
    seen = set()
    for rec in store.get("haul_out") or []:
        items.append(rec)
        seen.add(rec.get("id"))
    source = intervals if intervals is not None else store.get("intervals") or []
    for iv in source:
        if iv.get("basis") != "haul_out":
            continue
        hid = "haul-" + str(iv.get("id"))
        if hid in seen or iv.get("id") in seen:
            continue
        items.append({
            "id": hid,
            "title": iv.get("item"),
            "interval_id": iv.get("id"),
            "done": False,
            "origin": "interval",
            "notes": iv.get("last_note"),
        })
    return items


def shopping_list(store, due):
    upcoming_ids = {x.get("id") for x in (due.get("due_soon") or [])}
    needed = {}
    cards = store.get("job_cards") or {}
    for iv in due.get("intervals") or []:
        if iv.get("id") not in upcoming_ids:
            continue
        card = cards.get(iv.get("id")) or {}
        for part in card.get("parts") or []:
            sid = part.get("spare_id") or part.get("id")
            qty = _fnum(part.get("qty"))
            if not sid or qty is None:
                continue
            needed[sid] = needed.get(sid, 0) + qty
    rows = []
    stock = {s.get("id"): s for s in (store.get("spares") or []) + (store.get("inventory") or [])}
    for sid, qty in needed.items():
        sp = stock.get(sid) or {}
        have = sp.get("quantity")
        buy = None
        if have is None:
            buy = None
        else:
            buy = max(0, qty - float(have))
        if buy == 0:
            continue
        rows.append({
            "id": sid,
            "item": sp.get("item") or sid,
            "part_number": sp.get("part_number"),
            "quantity": have,
            "needed": qty,
            "buy": buy,
            "unknown": have is None,
            "as_of": sp.get("as_of"),
        })
    for sp in (store.get("spares") or []) + (store.get("inventory") or []):
        target = _fnum(sp.get("target_qty"))
        have = sp.get("quantity")
        if target is None:
            continue
        if have is None:
            rows.append({
                "id": sp.get("id"),
                "item": sp.get("item"),
                "part_number": sp.get("part_number"),
                "quantity": None,
                "needed": target,
                "buy": None,
                "unknown": True,
                "as_of": sp.get("as_of"),
                "target_qty": target,
            })
            continue
        if float(have) < target:
            if any(r.get("id") == sp.get("id") for r in rows):
                continue
            rows.append({
                "id": sp.get("id"),
                "item": sp.get("item"),
                "part_number": sp.get("part_number"),
                "quantity": have,
                "needed": target,
                "buy": target - float(have),
                "unknown": False,
                "as_of": sp.get("as_of"),
                "target_qty": target,
                "recorded": sp.get("as_of"),
            })
    return rows


def search_spares(store, q):
    qn = " ".join(str(q or "").strip().lower().split())
    rows = list(store.get("spares") or []) + list(store.get("inventory") or [])
    if not qn:
        return rows
    out = []
    for r in rows:
        blob = " ".join(str(r.get(k) or "") for k in (
            "item", "manufacturer", "part_number", "category", "location", "note"
        )).lower()
        if qn in blob:
            out.append(r)
    return out


def page_payload(app_dir=None, home=None):
    app_dir = app_dir or BASE
    home = home or _home()
    store = load_store(app_dir)
    due = due_payload(app_dir, home)
    logs = [decorate_log(x) for x in sorted(store.get("logs") or [], key=lambda x: (x.get("date") or "", x.get("id") or ""), reverse=True)]
    costs = cost_totals(store.get("logs") or [])
    equipment = []
    for eq in store.get("equipment") or []:
        rec = dict(eq)
        rec["system_label"] = friendly_system(eq.get("system"))
        rec["serial"] = eq.get("serial") or eq.get("serial_number")
        equipment.append(rec)
    spares = []
    for sp in store.get("spares") or []:
        rec = dict(sp)
        rec["as_of_label"] = date_label(sp.get("as_of"))
        rec["category_label"] = friendly_system(sp.get("category") or "Other")
        spares.append(rec)
    issues = []
    for it in store.get("issues") or []:
        rec = dict(it)
        rec["opened_label"] = date_label(it.get("opened"))
        rec["fixed_date_label"] = date_label(it.get("fixed_date"))
        issues.append(rec)
    shopping = shopping_list(store, due)
    for row in shopping:
        row["as_of_label"] = date_label(row.get("as_of") or row.get("recorded"))
    linked = {}
    for iv in due.get("intervals") or []:
        linked[iv.get("id")] = linked_parts_for(store, iv.get("id"))
    for sp in spares:
        sp["note"] = sp.get("note") or sp.get("notes")
        sp["location"] = sp.get("location")
    return {
        "ok": True,
        "hours": due["hours"],
        "due": due,
        "equipment": equipment,
        "logs": logs[:80],
        "log_count": len(store.get("logs") or []),
        "spares": spares,
        "inventory": store.get("inventory") or [],
        "issues": issues,
        "job_cards": store.get("job_cards") or {},
        "linked_parts": linked,
        "tasks": due.get("tasks") or [],
        "expiry": due["expiry"],
        "haul_out": due["haul_out"],
        "shopping": shopping,
        "costs": costs,
        "faults": store.get("faults") or [],
        "files": store.get("files") or [],
        "last_import": store.get("last_import"),
        "empty": not (store.get("intervals") or store.get("equipment") or store.get("logs")),
    }


def decorate_log(log):
    rec = dict(log)
    rec["date_label"] = date_label(log.get("date"))
    rec["equipment_label_friendly"] = friendly_label(log.get("equipment_label")) or friendly_label(log.get("title"))
    rec["system_label"] = friendly_system(log.get("system") or log.get("type"))
    return rec


def cost_totals(logs):
    by = {}
    for log in logs or []:
        cost = _fnum(log.get("cost"))
        if cost is None:
            continue
        year = str(log.get("date") or "")[:4] or "unknown"
        system = friendly_system(log.get("system") or log.get("type") or "Other")
        by.setdefault(system, {})
        by[system][year] = round(by[system].get(year, 0) + cost, 2)
    years = sorted({y for sys in by.values() for y in sys})
    rows = []
    totals = {y: 0.0 for y in years}
    for system in sorted(by):
        row = {"system": system, "years": {}}
        for y in years:
            v = by[system].get(y)
            row["years"][y] = v
            if v:
                totals[y] = round(totals[y] + v, 2)
        rows.append(row)
    return {"years": years, "rows": rows, "totals": totals}


def _new_id(prefix):
    return prefix + "-" + uuid.uuid4().hex[:10]


def _mark_app(rec):
    rec["origin"] = "app"
    rec["edited"] = True
    return rec


def _find(rows, rid):
    for r in rows:
        if r.get("id") == rid:
            return r
    return None


def _clean_text(v, n=NOTE_MAX):
    if v is None:
        return None
    s = str(v).strip()
    return s[:n] if s else None


def save_upload(body, app_dir=None, kind="photo"):
    app_dir = app_dir or BASE
    name = str(body.get("filename") or "upload.bin")
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_UPLOAD:
        return 400, {"ok": False, "error": "Use a JPEG, PNG, WebP or PDF file."}
    raw_b64 = body.get("data") or ""
    if "," in raw_b64 and raw_b64.strip().startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        blob = base64.b64decode(raw_b64, validate=False)
    except Exception:
        return 400, {"ok": False, "error": "Could not read the file."}
    if not blob:
        return 400, {"ok": False, "error": "Empty file."}
    if len(blob) > MAX_UPLOAD:
        return 413, {"ok": False, "error": "File is too large. Keep uploads under 1.5 MB."}
    fid = _new_id("file")
    stored = fid + ext
    path = os.path.join(uploads_dir(app_dir), stored)
    _atomic_write(path, blob)
    with _LOCK:
        store = load_store(app_dir)
        rec = {
            "id": fid,
            "filename": name[:120],
            "stored": stored,
            "kind": kind or body.get("kind") or "photo",
            "content_type": ALLOWED_UPLOAD[ext],
            "bytes": len(blob),
            "added": datetime.now(ET).isoformat(timespec="seconds"),
        }
        store.setdefault("files", []).append(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "file": rec}


def file_path(file_id, app_dir=None):
    store = load_store(app_dir)
    rec = _find(store.get("files") or [], file_id)
    if not rec:
        return None, None
    stored = rec.get("stored") or ""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", stored):
        return None, None
    path = os.path.join(uploads_dir(app_dir), stored)
    if not os.path.isfile(path):
        return None, None
    return path, rec


def _deduct_parts(store, parts):
    used = []
    warnings = []
    for part in parts or []:
        sid = part.get("spare_id") or part.get("id")
        qty = _fnum(part.get("qty") if part.get("qty") is not None else part.get("quantity"))
        if not sid or qty is None or qty <= 0:
            continue
        rec = _find(store.get("spares") or [], sid) or _find(store.get("inventory") or [], sid)
        entry = {"spare_id": sid, "qty": qty, "item": (rec or {}).get("item"), "part_number": (rec or {}).get("part_number")}
        if rec is None:
            warnings.append("No spare matched %s" % sid)
            used.append(entry)
            continue
        have = rec.get("quantity")
        if have is None:
            warnings.append("%s count is unknown; left unknown." % (rec.get("item") or sid))
        else:
            rec["quantity"] = max(0, float(have) - qty)
            rec["as_of"] = _today().isoformat()
            rec["edited"] = True
            rec["origin"] = rec.get("origin") or "import"
            if rec.get("origin") != "app":
                rec["edited"] = True
        used.append(entry)
    return used, warnings


def _write_oil_baseline(app_dir, baseline, hours, day):
    app_dir = app_dir or BASE
    if baseline in ("port", "starboard"):
        path = os.path.join(app_dir, "static", "engine-oil.json")
        data = _read_json(path) or {"interval_h": 200, "port": {}, "stbd": {}}
        key = "port" if baseline == "port" else "stbd"
        data.setdefault(key, {})
        if hours is not None:
            data[key]["last_change_h"] = hours
        if day:
            data["last_change_date"] = day
        if data.get("interval_h") is None:
            data["interval_h"] = 200
        _atomic_write(path, json.dumps(data, indent=1).encode("utf-8") + b"\n")
        # Keep generated engine-hours.json oil block in step when the file exists.
        eh_path = os.path.join(app_dir, "static", "engine-hours.json")
        eh = _read_json(eh_path)
        if isinstance(eh, dict):
            eh.setdefault("oil", {})
            eh["oil"]["interval_h"] = data.get("interval_h")
            eh["oil"].setdefault("port", {})
            eh["oil"].setdefault("stbd", {})
            if data.get("port", {}).get("last_change_h") is not None:
                eh["oil"]["port"]["last_change_h"] = data["port"]["last_change_h"]
            if data.get("stbd", {}).get("last_change_h") is not None:
                eh["oil"]["stbd"]["last_change_h"] = data["stbd"]["last_change_h"]
            _atomic_write(eh_path, json.dumps(eh).encode("utf-8") + b"\n")
    elif baseline == "generator":
        path = os.path.join(app_dir, "state", "generator-oil.json")
        data = _read_json(path) or {"oil": {}}
        data.setdefault("oil", {})
        tracked = _read_json(os.path.join(app_dir, "data", "generator.json")) or {}
        tracked_oil = tracked.get("oil") or {}
        if data["oil"].get("interval_h") is None:
            data["oil"]["interval_h"] = tracked_oil.get("interval_h") or 200
        if hours is not None:
            data["oil"]["last_change_h"] = hours
        if day:
            data["oil"]["last_change_date"] = day
        _atomic_write(path, json.dumps(data, indent=1).encode("utf-8") + b"\n")


def complete_job(body, app_dir=None, home=None, who="owner"):
    app_dir = app_dir or BASE
    home = home or _home()
    interval_id = body.get("id") or body.get("interval_id")
    if not interval_id:
        return 400, {"ok": False, "error": "Missing job id."}
    hours_live = live_hours(app_dir, home)
    day = parse_date(body.get("date")) or _today()
    with _LOCK:
        store = load_store(app_dir)
        iv = _find(store.get("intervals") or [], interval_id)
        task = None if iv is not None else _find(store.get("tasks") or [], interval_id)
        if iv is None and task is None:
            return 404, {"ok": False, "error": "No such job."}
        if task is not None:
            task["done"] = True
            task["done_date"] = day.isoformat()
            _mark_app(task)
            parts_used, part_warn = _deduct_parts(store, body.get("parts"))
            log = {
                "id": _new_id("ml"),
                "date": day.isoformat(),
                "type": "Task",
                "system": task.get("system") or "Tasks",
                "title": task.get("title") or task.get("item"),
                "notes": _clean_text(body.get("notes") or body.get("note")) or task.get("notes"),
                "parts": parts_used,
                "photos": body.get("photos") or [],
                "invoices": body.get("invoices") or [],
                "cost": _fnum(body.get("cost")),
                "historical": False,
                "origin": "app",
                "task_id": task.get("id"),
                "recorded_by": who,
            }
            store.setdefault("logs", []).append(log)
            save_store(store, app_dir)
            return 200, {"ok": True, "logs": [log], "warnings": part_warn, "due": due_payload(app_dir, home)}
        pair = iv.get("pair_group")
        sides = body.get("sides")
        targets = [iv]
        if pair and sides:
            wanted = set()
            for s in sides:
                if s in ("port", "starboard", "stbd"):
                    wanted.add("starboard" if s == "stbd" else s)
            targets = []
            for other in store.get("intervals") or []:
                if other.get("pair_group") != pair:
                    continue
                meter = other.get("hour_meter")
                key = "starboard" if meter in ("starboard", "stbd") else meter
                if key in wanted:
                    targets.append(other)
            if not targets:
                targets = [iv]
        hours_in = body.get("hours")
        hours_map = body.get("hours_by_meter") or {}
        logs = []
        warnings = []
        parts = body.get("parts")
        if parts is None:
            parts = default_parts_for_jobs(store, [t.get("id") for t in targets])
        parts_used, part_warn = _deduct_parts(store, parts)
        warnings.extend(part_warn)
        photos = body.get("photos") or body.get("photo_ids") or []
        invoices = body.get("invoices") or body.get("invoice_ids") or []
        note = _clean_text(body.get("notes") or body.get("note"))
        cost = _fnum(body.get("cost"))
        who_did = _clean_text(body.get("who") or body.get("done_by"), 80)
        for target in targets:
            meter = target.get("hour_meter")
            key = "starboard" if meter in ("starboard", "stbd") else meter
            h = None
            if key and isinstance(hours_map, dict) and hours_map.get(key) is not None:
                h = _fnum(hours_map.get(key))
            elif hours_in is not None and len(targets) == 1:
                h = _fnum(hours_in)
            elif key:
                h = meter_hours(hours_live, meter)
            target["last_date"] = day.isoformat()
            if h is not None:
                target["last_hours"] = h
            target["last_note"] = note or target.get("last_note")
            _mark_app(target)
            if target.get("oil_baseline"):
                _write_oil_baseline(app_dir, target["oil_baseline"], h, day.isoformat())
            log = {
                "id": _new_id("ml"),
                "date": day.isoformat(),
                "type": target.get("system") or "Maintenance",
                "system": target.get("system"),
                "title": target.get("item") or "Service",
                "equipment_label": target.get("item"),
                "equipment_ids": list(target.get("equipment_ids") or []),
                "hours": h,
                "hour_meter": meter,
                "notes": note,
                "parts": parts_used,
                "photos": photos,
                "invoices": invoices,
                "cost": (
                    _fnum((body.get("cost_by_meter") or {}).get(key))
                    if isinstance(body.get("cost_by_meter"), dict) and key in (body.get("cost_by_meter") or {})
                    else (cost if len(logs) == 0 else None)
                ),
                "who": who_did,
                "interval_id": target.get("id"),
                "historical": False,
                "origin": "app",
                "recorded_by": who,
            }
            store.setdefault("logs", []).append(log)
            logs.append(log)
        save_store(store, app_dir)
    return 200, {"ok": True, "logs": logs, "warnings": warnings, "due": due_payload(app_dir, home)}


def add_log(body, app_dir=None, who="owner"):
    title = _clean_text(body.get("title"), TITLE_MAX)
    if not title:
        return 400, {"ok": False, "error": "Title is required."}
    day = parse_date(body.get("date")) or _today()
    meters = body.get("hours_by_meter")
    entries = []
    with _LOCK:
        store = load_store(app_dir)
        if isinstance(meters, dict) and meters:
            for meter, h in meters.items():
                key = "starboard" if meter in ("starboard", "stbd") else meter
                log = _log_from_body(body, title, day, who, hour_meter=key, hours=_fnum(h))
                store.setdefault("logs", []).append(log)
                entries.append(log)
        else:
            log = _log_from_body(body, title, day, who)
            store.setdefault("logs", []).append(log)
            entries.append(log)
        if body.get("parts"):
            _deduct_parts(store, body.get("parts"))
        save_store(store, app_dir)
    return 200, {"ok": True, "logs": entries}


def _log_from_body(body, title, day, who, hour_meter=None, hours=None):
    return {
        "id": _new_id("ml"),
        "date": day.isoformat(),
        "type": _clean_text(body.get("type") or body.get("system"), 40) or "Maintenance",
        "system": _clean_text(body.get("system") or body.get("type"), 40),
        "title": title,
        "equipment_label": _clean_text(body.get("equipment_label"), TITLE_MAX),
        "equipment_ids": list(body.get("equipment_ids") or []),
        "hours": hours if hours is not None else _fnum(body.get("hours")),
        "hour_meter": hour_meter or body.get("hour_meter"),
        "notes": _clean_text(body.get("notes") or body.get("note")),
        "parts": body.get("parts") or [],
        "photos": body.get("photos") or [],
        "invoices": body.get("invoices") or [],
        "cost": _fnum(body.get("cost")),
        "who": _clean_text(body.get("who"), 80),
        "historical": False,
        "origin": "app",
        "recorded_by": who,
    }


def add_issue(body, app_dir=None, who="owner"):
    title = _clean_text(body.get("title"), TITLE_MAX)
    if not title:
        return 400, {"ok": False, "error": "Title is required."}
    rec = {
        "id": _new_id("is"),
        "title": title,
        "notes": _clean_text(body.get("notes") or body.get("note")),
        "photos": body.get("photos") or [],
        "opened": (parse_date(body.get("date")) or _today()).isoformat(),
        "fixed": False,
        "origin": "app",
        "recorded_by": who,
    }
    with _LOCK:
        store = load_store(app_dir)
        store.setdefault("issues", []).append(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "issue": rec}


def fix_issue(body, app_dir=None, who="owner"):
    iid = body.get("id")
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("issues") or [], iid)
        if rec is None:
            return 404, {"ok": False, "error": "No such issue."}
        rec["fixed"] = True
        rec["fixed_date"] = (parse_date(body.get("date")) or _today()).isoformat()
        rec["fix_notes"] = _clean_text(body.get("notes") or body.get("note"))
        rec["edited"] = True
        log = {
            "id": _new_id("ml"),
            "date": rec["fixed_date"],
            "type": "Issue",
            "system": "Issues",
            "title": rec.get("title"),
            "notes": rec.get("fix_notes") or rec.get("notes"),
            "photos": rec.get("photos") or [],
            "historical": False,
            "origin": "app",
            "issue_id": rec.get("id"),
            "recorded_by": who,
        }
        store.setdefault("logs", []).append(log)
        save_store(store, app_dir)
    return 200, {"ok": True, "issue": rec, "log": log}


def save_job_card(body, app_dir=None):
    iid = body.get("id") or body.get("interval_id")
    if not iid:
        return 400, {"ok": False, "error": "Missing job id."}
    card = {
        "steps": body.get("steps") or [],
        "tools": body.get("tools") or [],
        "lessons": _clean_text(body.get("lessons")),
        "parts": body.get("parts") or [],
        "manual": _clean_text(body.get("manual"), 300),
        "edited": True,
        "origin": "app",
    }
    with _LOCK:
        store = load_store(app_dir)
        store.setdefault("job_cards", {})[iid] = card
        save_store(store, app_dir)
    return 200, {"ok": True, "card": card}


def save_interval(body, app_dir=None):
    iid = body.get("id")
    item = _clean_text(body.get("item"), TITLE_MAX)
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("intervals") or [], iid) if iid else None
        if rec is None:
            if not item:
                return 400, {"ok": False, "error": "Item is required."}
            rec = {"id": iid or _new_id("si"), "item": item, "origin": "app"}
            store.setdefault("intervals", []).append(rec)
        for key in ("item", "system", "interval_text", "basis", "hour_meter", "last_date",
                    "last_note", "interval_source", "notes", "location", "due_date"):
            if key in body:
                rec[key] = body.get(key)
        if "parts" in body:
            rec["parts"] = body.get("parts") or []
        if "interval_hours" in body:
            rec["interval_hours"] = None if body.get("interval_hours") in (None, "") else _fnum(body.get("interval_hours"))
        if "interval_months" in body:
            try:
                rec["interval_months"] = None if body.get("interval_months") in (None, "") else int(body.get("interval_months"))
            except Exception:
                rec["interval_months"] = None
        if "last_hours" in body:
            rec["last_hours"] = None if body.get("last_hours") in (None, "") else _fnum(body.get("last_hours"))
        if "equipment_ids" in body:
            rec["equipment_ids"] = list(body.get("equipment_ids") or [])
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "interval": rec}


def edit_log(body, app_dir=None):
    lid = body.get("id")
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("logs") or [], lid)
        if rec is None:
            return 404, {"ok": False, "error": "No such history entry."}
        for key in ("title", "notes", "system", "type", "equipment_label", "hour_meter", "who"):
            if key in body:
                rec[key] = body.get(key)
        if "date" in body and body.get("date"):
            day = parse_date(body.get("date"))
            if day:
                rec["date"] = day.isoformat()
        if "hours" in body:
            rec["hours"] = None if body.get("hours") in (None, "") else _fnum(body.get("hours"))
        if "cost" in body:
            rec["cost"] = None if body.get("cost") in (None, "") else _fnum(body.get("cost"))
        if "photos" in body:
            rec["photos"] = list(body.get("photos") or [])
        if "invoices" in body:
            rec["invoices"] = list(body.get("invoices") or [])
        if "parts" in body:
            rec["parts"] = body.get("parts") or []
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "log": decorate_log(rec)}


def save_equipment(body, app_dir=None):
    eid = body.get("id")
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("equipment") or [], eid) if eid else None
        if rec is None:
            rec = {"id": eid or _new_id("eq"), "origin": "app"}
            store.setdefault("equipment", []).append(rec)
        for key in ("item", "model", "serial", "serial_number", "location", "system", "manual", "note", "hour_meter"):
            if key in body:
                rec[key] = body.get(key)
        if body.get("serial_number") and not rec.get("serial"):
            rec["serial"] = body.get("serial_number")
        if "part_numbers" in body:
            rec["part_numbers"] = body.get("part_numbers")
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "equipment": rec}


def save_spare(body, app_dir=None):
    sid = body.get("id")
    with _LOCK:
        store = load_store(app_dir)
        kind = body.get("kind") or "spare"
        bucket = "inventory" if kind == "inventory" else "spares"
        rec = _find(store.get(bucket) or [], sid) if sid else None
        if rec is None:
            rec = {"id": sid or _new_id("sp" if bucket == "spares" else "inv"), "kind": kind, "origin": "app"}
            store.setdefault(bucket, []).append(rec)
        for key in ("item", "manufacturer", "part_number", "category", "location", "condition",
                    "note", "notes", "unit", "expiry", "expiry_note"):
            if key in body:
                rec[key] = body.get(key)
        if body.get("notes") and not rec.get("note"):
            rec["note"] = body.get("notes")
        if "quantity" in body:
            rec["quantity"] = None if body.get("quantity") in (None, "") else _fnum(body.get("quantity"))
        if "target_qty" in body or "required_qty" in body:
            raw_t = body.get("target_qty") if "target_qty" in body else body.get("required_qty")
            rec["target_qty"] = None if raw_t in (None, "") else _fnum(raw_t)
        rec["as_of"] = body.get("as_of") or _today().isoformat()
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "spare": rec}


def save_expiry(body, app_dir=None):
    eid = body.get("id")
    item = _clean_text(body.get("item"), TITLE_MAX)
    if not item and not eid:
        return 400, {"ok": False, "error": "Item is required."}
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("expiry") or [], eid) if eid else None
        if rec is None:
            rec = {"id": eid or _new_id("ex"), "origin": "app"}
            store.setdefault("expiry", []).append(rec)
        if item:
            rec["item"] = item
        if "expiry" in body:
            rec["expiry"] = body.get("expiry") or None
        if "kind" in body:
            rec["kind"] = body.get("kind")
        if "location" in body:
            rec["location"] = body.get("location")
        if "notes" in body:
            rec["notes"] = _clean_text(body.get("notes"))
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "item": rec}


def save_haul_item(body, app_dir=None):
    hid = body.get("id")
    with _LOCK:
        store = load_store(app_dir)
        rec = _find(store.get("haul_out") or [], hid) if hid else None
        if rec is None:
            title = _clean_text(body.get("title"), TITLE_MAX)
            if not title:
                return 400, {"ok": False, "error": "Title is required."}
            rec = {"id": hid or _new_id("hl"), "title": title, "done": False, "origin": "app"}
            store.setdefault("haul_out", []).append(rec)
        if "title" in body and body.get("title"):
            rec["title"] = _clean_text(body.get("title"), TITLE_MAX)
        if "done" in body:
            rec["done"] = bool(body.get("done"))
        if "notes" in body:
            rec["notes"] = _clean_text(body.get("notes"))
        _mark_app(rec)
        save_store(store, app_dir)
    return 200, {"ok": True, "item": rec}


def history_lines(store):
    lines = []
    logs = sorted(store.get("logs") or [], key=lambda x: (x.get("date") or "", x.get("id") or ""), reverse=True)
    for log in logs:
        bits = [date_label(log.get("date")) or "", log.get("title") or ""]
        label = friendly_label(log.get("equipment_label"))
        if label:
            bits.append(label)
        if log.get("hours") is not None:
            bits.append("%s h" % log["hours"])
        if log.get("cost") is not None:
            bits.append("$%s" % log["cost"])
        lines.append(" · ".join(b for b in bits if b))
        if log.get("notes"):
            lines.append("    " + str(log["notes"]).replace("\n", " "))
    return lines


def history_pdf(app_dir=None):
    store = load_store(app_dir)
    lines = history_lines(store)
    if not lines:
        lines = ["No service history recorded."]
    return maintenance_pdf.build_pdf("Boat dashboard service history", lines, subtitle="Exported " + (date_label(_today()) or ""))


def haul_out_text(app_dir=None):
    store = load_store(app_dir)
    items = haul_out_items(store)
    lines = ["Boat dashboard haul-out list", ""]
    if not items:
        lines.append("No haul-out items recorded.")
    for it in items:
        mark = "[x]" if it.get("done") else "[ ]"
        lines.append("%s %s" % (mark, it.get("title") or ""))
        if it.get("notes"):
            lines.append("    " + str(it["notes"]))
    return "\n".join(lines) + "\n"


def haul_out_pdf(app_dir=None):
    text = haul_out_text(app_dir)
    return maintenance_pdf.build_pdf("Boat dashboard haul-out list", text.splitlines()[2:], subtitle=date_label(_today()))


def export_json(app_dir=None, home=None):
    store = load_store(app_dir)
    due = due_payload(app_dir, home)
    return {
        "exported": datetime.now(ET).isoformat(timespec="seconds"),
        "store": store,
        "due": due,
        "shopping": shopping_list(store, due),
        "costs": cost_totals(store.get("logs") or []),
    }


def import_seed_file(path, app_dir=None):
    with _LOCK:
        store = load_store(app_dir)
        summary = maintenance_import.import_file(store, path)
        save_store(store, app_dir)
    summary["ok"] = True
    summary["path"] = store_path(app_dir)
    return summary


def handle(path, body, app_dir=None, home=None, who="owner", query=None):
    body = body if isinstance(body, dict) else {}
    query = query or {}
    if path == "/api/maintenance":
        return 200, page_payload(app_dir, home)
    if path == "/api/maintenance/due":
        return 200, due_payload(app_dir, home)
    if path == "/api/maintenance/due-soon":
        due = due_payload(app_dir, home)
        return 200, {"ok": True, "hours": due["hours"], "due_soon": due["due_soon"], "today": due["today"]}
    if path == "/api/maintenance/complete":
        return complete_job(body, app_dir, home, who)
    if path == "/api/maintenance/log":
        return add_log(body, app_dir, who)
    if path == "/api/maintenance/issue":
        return add_issue(body, app_dir, who)
    if path == "/api/maintenance/issue/fix":
        return fix_issue(body, app_dir, who)
    if path == "/api/maintenance/job-card":
        return save_job_card(body, app_dir)
    if path == "/api/maintenance/interval":
        return save_interval(body, app_dir)
    if path == "/api/maintenance/log/edit":
        return edit_log(body, app_dir)
    if path == "/api/maintenance/equipment":
        return save_equipment(body, app_dir)
    if path == "/api/maintenance/spare":
        return save_spare(body, app_dir)
    if path == "/api/maintenance/expiry":
        return save_expiry(body, app_dir)
    if path == "/api/maintenance/haul-out":
        return save_haul_item(body, app_dir)
    if path == "/api/maintenance/upload":
        return save_upload(body, app_dir, kind=body.get("kind") or "photo")
    if path == "/api/maintenance/spares":
        q = (query.get("q") or [""])[0] if isinstance(query.get("q"), list) else query.get("q")
        store = load_store(app_dir)
        return 200, {"ok": True, "results": search_spares(store, q)}
    if path == "/api/maintenance/export":
        return 200, export_json(app_dir, home)
    return 404, {"ok": False, "error": "not found"}
