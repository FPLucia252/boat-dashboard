"""Idempotent YachtWave / Boat Manager importer for the Maintenance tab.

Upsert by stable id, then by the natural keys in seed.json. Records marked
origin='app' or edited in the app are left alone. Imported logs are history
and do not reschedule jobs.
"""
from __future__ import annotations

import json
import os

LISTS = (
    "equipment",
    "maintenance_logs",
    "service_intervals",
    "inventory",
    "spares",
    "generator_fault_history",
    "tasks",
    "one_off_tasks",
)

STORE_KEY = {
    "equipment": "equipment",
    "maintenance_logs": "logs",
    "service_intervals": "intervals",
    "inventory": "inventory",
    "spares": "spares",
    "generator_fault_history": "faults",
    "tasks": "tasks",
    "one_off_tasks": "tasks",
}


def _norm(v):
    return " ".join(str(v or "").strip().lower().split())


def natural_key(kind, rec):
    if kind == "maintenance_logs":
        return (_norm(rec.get("date")), _norm(rec.get("title")), _norm(rec.get("equipment_label")))
    if kind == "equipment":
        return (_norm(rec.get("item")),)
    if kind == "service_intervals":
        return (_norm(rec.get("item")),)
    if kind in ("inventory", "spares"):
        return (
            _norm(rec.get("item")),
            _norm(rec.get("manufacturer")),
            _norm(rec.get("part_number")),
            _norm(rec.get("category")),
        )
    if kind == "generator_fault_history":
        return (_norm(rec.get("id")),)
    if kind in ("tasks", "one_off_tasks"):
        return (_norm(rec.get("title") or rec.get("item")), _norm(rec.get("due_date")))
    return (_norm(rec.get("id")),)


def _owner_owned(rec):
    if not rec:
        return False
    if rec.get("origin") == "app":
        return True
    if rec.get("edited"):
        return True
    return False


def _target_qty(rec):
    for key in ("target_qty", "required_qty", "required_quantity", "required"):
        if rec.get(key) is not None and rec.get(key) != "":
            return rec.get(key)
    return rec.get("target_qty")


def _copy_import(rec, kind):
    out = dict(rec)
    out["origin"] = out.get("origin") or "import"
    if kind in ("spares", "inventory"):
        target = _target_qty(out)
        if target is not None:
            out["target_qty"] = target
        if out.get("notes") and not out.get("note"):
            out["note"] = out.get("notes")
        if out.get("note") and not out.get("notes"):
            out["notes"] = out.get("note")
    if kind in ("tasks", "one_off_tasks"):
        out["title"] = out.get("title") or out.get("item")
        out["item"] = out.get("item") or out.get("title")
        if out.get("note") and not out.get("notes"):
            out["notes"] = out.get("note")
        out["done"] = bool(out.get("done"))
        out["one_off"] = True
    if kind == "maintenance_logs":
        out["historical"] = True if out.get("historical") is None else bool(out.get("historical"))
    if kind == "service_intervals":
        iid = out.get("id")
        if iid == "si-oil-port":
            out["oil_baseline"] = "port"
        elif iid == "si-oil-starboard":
            out["oil_baseline"] = "starboard"
        elif iid == "si-gen-annual":
            out["oil_baseline"] = "generator"
        pair = {
            "si-oil-port": "oil",
            "si-oil-starboard": "oil",
            "si-saildrive-port": "saildrive",
            "si-saildrive-starboard": "saildrive",
            "si-impeller-port": "impeller",
            "si-impeller-starboard": "impeller",
        }.get(iid)
        if pair:
            out["pair_group"] = pair
        if out.get("notes") and not out.get("last_note"):
            out["last_note"] = out.get("notes")
        if out.get("due_date") and not out.get("last_date") and out.get("basis") in (None, "", "once", "one_off"):
            out["basis"] = out.get("basis") or "once"
    return out


def _job_card_from(raw, interval_id=None):
    if not isinstance(raw, dict):
        return None, None
    iid = interval_id or raw.get("interval_id") or raw.get("schedule_id") or raw.get("id")
    if not iid:
        return None, None
    card = {
        "steps": raw.get("steps") or [],
        "tools": raw.get("tools") or [],
        "lessons": raw.get("lessons") or raw.get("lessons_learned"),
        "parts": raw.get("parts") or [],
        "manual": raw.get("manual"),
        "origin": "import",
    }
    return iid, card


def import_job_cards(store, seed):
    cards = store.setdefault("job_cards", {})
    incoming = seed.get("job_cards")
    items = []
    if isinstance(incoming, dict):
        for iid, raw in incoming.items():
            items.append((iid, raw if isinstance(raw, dict) else {"steps": raw}))
    elif isinstance(incoming, list):
        for raw in incoming:
            iid, card = _job_card_from(raw)
            if iid:
                items.append((iid, raw))
    for iv in seed.get("service_intervals") or []:
        if not isinstance(iv, dict) or not iv.get("id"):
            continue
        if iv.get("steps") or iv.get("tools") or iv.get("lessons") or iv.get("parts") or iv.get("job_card"):
            raw = dict(iv.get("job_card") or {})
            for key in ("steps", "tools", "lessons", "parts", "manual"):
                if iv.get(key) is not None and raw.get(key) is None:
                    raw[key] = iv.get(key)
            items.append((iv["id"], raw))
    added = updated = skipped = 0
    for iid, raw in items:
        _, card = _job_card_from(raw, iid)
        if not card:
            continue
        existing = cards.get(iid)
        if existing and (existing.get("origin") == "app" or existing.get("edited")):
            skipped += 1
            continue
        if existing == card:
            continue
        cards[iid] = card
        if existing:
            updated += 1
        else:
            added += 1
    return {"added": added, "updated": updated, "skipped_owner": skipped}


def load_seed(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("seed must be a JSON object")
    return data


def import_seed(store, seed, source_name=None):
    """Merge seed into store in place. Returns a summary dict."""
    summary = {"added": 0, "updated": 0, "skipped_owner": 0, "unchanged": 0, "by_list": {}}
    for kind in LISTS:
        incoming = seed.get(kind) or []
        if not isinstance(incoming, list):
            continue
        key = STORE_KEY[kind]
        rows = store.setdefault(key, [])
        by_id = {r.get("id"): r for r in rows if r.get("id")}
        by_nat = {}
        for r in rows:
            by_nat.setdefault(natural_key(kind, r), r)
        added = updated = skipped = unchanged = 0
        for raw in incoming:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            rec = _copy_import(raw, kind)
            existing = by_id.get(rec["id"])
            if existing is None:
                nat = natural_key(kind, rec)
                hit = by_nat.get(nat)
                if hit is not None:
                    existing = hit
                    rec["id"] = hit.get("id") or rec["id"]
            if existing is None:
                rows.append(rec)
                by_id[rec["id"]] = rec
                by_nat[natural_key(kind, rec)] = rec
                added += 1
                continue
            if _owner_owned(existing):
                skipped += 1
                continue
            merged = dict(existing)
            changed = False
            for k, v in rec.items():
                if k in ("origin", "edited"):
                    continue
                if merged.get(k) != v:
                    merged[k] = v
                    changed = True
            merged["origin"] = existing.get("origin") or "import"
            if changed:
                existing.clear()
                existing.update(merged)
                updated += 1
            else:
                unchanged += 1
        summary["added"] += added
        summary["updated"] += updated
        summary["skipped_owner"] += skipped
        summary["unchanged"] += unchanged
        summary["by_list"][kind] = {
            "added": added, "updated": updated, "skipped_owner": skipped, "unchanged": unchanged,
        }
    summary["by_list"]["job_cards"] = import_job_cards(store, seed)
    if seed.get("import_rules"):
        store["import_rules"] = seed.get("import_rules")
    store["last_import"] = {
        "source": source_name or seed.get("dataset") or "seed",
        "generated": seed.get("generated"),
        "schema_version": seed.get("schema_version"),
    }
    # Imported history must not rewrite interval baselines.
    return summary


def import_file(store, path):
    seed = load_seed(path)
    return import_seed(store, seed, source_name=os.path.basename(path))
