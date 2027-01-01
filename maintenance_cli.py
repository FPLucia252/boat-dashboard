#!/usr/bin/env python3
"""Maintenance records for Boat dashboard, from the Pi or another machine.

Same store as the owner Maintenance tab: state/maintenance.json (gitignored).

  python3 maintenance_cli.py import --file seed.json
  python3 maintenance_cli.py due --json
  python3 maintenance_cli.py due-soon --json
  python3 maintenance_cli.py complete --id si-oil-port --hours 2943.7 --part sp-...:1
  python3 maintenance_cli.py complete --id si-oil-port --both --hours-port 2943.7 --hours-starboard 2935.0
  python3 maintenance_cli.py log --title "Changed filters" --hours-port 2943.7 --hours-starboard 2935.0
  python3 maintenance_cli.py issue add --title "Weep at hose" --note "Port engine"
  python3 maintenance_cli.py issue fix --id is-...
  python3 maintenance_cli.py spares search --q 3840525 --json
  python3 maintenance_cli.py export --json
  python3 maintenance_cli.py export --pdf --out history.pdf
  python3 maintenance_cli.py haul-out --text
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import maintenance_ext


def _print(obj, as_json):
    if as_json:
        print(json.dumps(obj, indent=1, default=str))
    else:
        print(obj)


def _parts(values):
    out = []
    for raw in values or []:
        if ":" in raw:
            sid, qty = raw.split(":", 1)
            out.append({"spare_id": sid, "qty": qty})
        else:
            out.append({"spare_id": raw, "qty": 1})
    return out


def cmd_import(args):
    summary = maintenance_ext.import_seed_file(args.file)
    _print(summary, True)
    return 0


def cmd_due(args):
    due = maintenance_ext.due_payload()
    if args.json:
        _print(due, True)
        return 0
    hours = due.get("hours") or {}
    print("port %s  starboard %s  generator %s" % (
        hours.get("port"), hours.get("starboard"), hours.get("generator")))
    for iv in due.get("intervals") or []:
        bits = [iv.get("item") or iv.get("id"), iv.get("status")]
        if iv.get("hours_left") is not None:
            bits.append("%s h left" % iv["hours_left"])
        if iv.get("calendar_due_label"):
            bits.append(iv["calendar_due_label"])
        print("  " + " · ".join(str(b) for b in bits if b))
    return 0


def cmd_due_soon(args):
    due = maintenance_ext.due_payload()
    payload = {"ok": True, "today": due.get("today"), "hours": due.get("hours"), "due_soon": due.get("due_soon")}
    if args.json:
        _print(payload, True)
        return 0
    for iv in payload["due_soon"]:
        print("%s  %s" % (iv.get("id"), iv.get("item")))
    if not payload["due_soon"]:
        print("(none due soon)")
    return 0


def cmd_complete(args):
    body = {
        "id": args.id,
        "date": args.date,
        "notes": args.note,
        "cost": args.cost,
        "who": args.who,
        "photos": args.photo or [],
        "invoices": args.invoice or [],
    }
    if args.part:
        body["parts"] = _parts(args.part)
    if args.both:
        body["sides"] = ["port", "starboard"]
        body["hours_by_meter"] = {}
        if args.hours_port is not None:
            body["hours_by_meter"]["port"] = args.hours_port
        if args.hours_starboard is not None:
            body["hours_by_meter"]["starboard"] = args.hours_starboard
    elif args.hours is not None:
        body["hours"] = args.hours
    if args.photo_file:
        for path in args.photo_file:
            code, out = _upload_path(path, "photo")
            if code != 200:
                raise SystemExit(out.get("error") or "upload failed")
            body.setdefault("photos", []).append(out["file"]["id"])
    code, out = maintenance_ext.complete_job(body, who="cli")
    if code != 200:
        raise SystemExit(out.get("error") or "could not complete")
    _print(out if args.json else "completed %s" % args.id, args.json or False)
    if not args.json:
        for w in out.get("warnings") or []:
            print("warning:", w)
    return 0


def _upload_path(path, kind):
    import base64
    with open(path, "rb") as fh:
        data = base64.b64encode(fh.read()).decode("ascii")
    return maintenance_ext.save_upload({"filename": os.path.basename(path), "data": data, "kind": kind})


def cmd_log(args):
    body = {
        "title": args.title,
        "date": args.date,
        "notes": args.note,
        "cost": args.cost,
        "system": args.system,
        "parts": _parts(args.part),
        "photos": args.photo or [],
        "invoices": args.invoice or [],
    }
    meters = {}
    if args.hours_port is not None:
        meters["port"] = args.hours_port
    if args.hours_starboard is not None:
        meters["starboard"] = args.hours_starboard
    if args.hours_generator is not None:
        meters["generator"] = args.hours_generator
    if meters:
        body["hours_by_meter"] = meters
    elif args.hours is not None:
        body["hours"] = args.hours
        body["hour_meter"] = args.meter
    if args.photo_file:
        for path in args.photo_file:
            code, out = _upload_path(path, "photo")
            if code != 200:
                raise SystemExit(out.get("error") or "upload failed")
            body.setdefault("photos", []).append(out["file"]["id"])
    if getattr(args, "invoice_file", None):
        for path in args.invoice_file:
            code, out = _upload_path(path, "invoice")
            if code != 200:
                raise SystemExit(out.get("error") or "upload failed")
            body.setdefault("invoices", []).append(out["file"]["id"])
    code, out = maintenance_ext.add_log(body, who="cli")
    if code != 200:
        raise SystemExit(out.get("error") or "could not save")
    _print(out if args.json else "saved %s" % ", ".join(x["id"] for x in out["logs"]), bool(args.json))
    return 0


def cmd_issue(args):
    if args.issue_cmd == "add":
        photos = list(args.photo or [])
        if args.photo_file:
            for path in args.photo_file:
                code, out = _upload_path(path, "photo")
                if code != 200:
                    raise SystemExit(out.get("error") or "upload failed")
                photos.append(out["file"]["id"])
        code, out = maintenance_ext.add_issue({"title": args.title, "notes": args.note, "photos": photos}, who="cli")
    elif args.issue_cmd == "fix":
        code, out = maintenance_ext.fix_issue({"id": args.id, "notes": args.note, "date": args.date}, who="cli")
    elif args.issue_cmd == "list":
        store = maintenance_ext.load_store()
        rows = store.get("issues") or []
        if args.json:
            _print(rows, True)
            return 0
        for r in rows:
            print("%s  %s  %s" % (r.get("id"), "fixed" if r.get("fixed") else "open", r.get("title")))
        return 0
    else:
        raise SystemExit("unknown issue command")
    if code != 200:
        raise SystemExit(out.get("error") or "issue command failed")
    _print(out, True)
    return 0


def cmd_spares(args):
    store = maintenance_ext.load_store()
    if args.spares_cmd == "search":
        rows = maintenance_ext.search_spares(store, args.q)
    else:
        rows = (store.get("spares") or []) + (store.get("inventory") or [])
    if args.json:
        _print(rows, True)
        return 0
    for r in rows:
        qty = "unknown" if r.get("quantity") is None else r.get("quantity")
        print("%s  %s  %s  qty %s  as of %s" % (
            r.get("id"), r.get("item"), r.get("part_number") or "", qty,
            maintenance_ext.date_label(r.get("as_of")) or ""))
    return 0


def cmd_export(args):
    if args.pdf:
        blob = maintenance_ext.history_pdf()
        path = args.out or "service-history.pdf"
        with open(path, "wb") as fh:
            fh.write(blob)
        print(path)
        return 0
    payload = maintenance_ext.export_json()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, default=str)
            fh.write("\n")
        print(args.out)
        return 0
    _print(payload, True)
    return 0


def cmd_haul(args):
    if args.pdf:
        blob = maintenance_ext.haul_out_pdf()
        path = args.out or "haul-out.pdf"
        with open(path, "wb") as fh:
            fh.write(blob)
        print(path)
        return 0
    text = maintenance_ext.haul_out_text()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(args.out)
        return 0
    print(text, end="")
    return 0


def _ids_from_files(paths, kind):
    ids = []
    for path in paths or []:
        code, out = _upload_path(path, kind)
        if code != 200:
            raise SystemExit(out.get("error") or "upload failed")
        ids.append(out["file"]["id"])
    return ids


def cmd_log_edit(args):
    body = {"id": args.id}
    if args.title is not None:
        body["title"] = args.title
    if args.date is not None:
        body["date"] = args.date
    if args.note is not None:
        body["notes"] = args.note
    if args.cost is not None:
        body["cost"] = args.cost
    if args.system is not None:
        body["system"] = args.system
    photos = list(args.photo or [])
    invoices = list(args.invoice or [])
    photos.extend(_ids_from_files(args.photo_file, "photo"))
    invoices.extend(_ids_from_files(args.invoice_file, "invoice"))
    if photos:
        body["photos"] = photos
    if invoices:
        body["invoices"] = invoices
    if args.part:
        body["parts"] = _parts(args.part)
    code, out = maintenance_ext.edit_log(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not edit")
    _print(out, True)
    return 0


def cmd_schedule(args):
    if args.schedule_cmd == "list":
        rows = maintenance_ext.load_store().get("intervals") or []
        if args.json:
            _print(rows, True)
            return 0
        for r in rows:
            print("%s  %s  %s" % (r.get("id"), r.get("item"), r.get("interval_text") or r.get("basis") or ""))
        return 0
    body = {"id": args.id} if getattr(args, "id", None) else {}
    for key in ("item", "system", "interval_text", "basis", "hour_meter", "last_date", "last_note"):
        val = getattr(args, key, None)
        if val is not None:
            body[key] = val
    if getattr(args, "interval_hours", None) is not None:
        body["interval_hours"] = args.interval_hours
    if getattr(args, "interval_months", None) is not None:
        body["interval_months"] = args.interval_months
    if getattr(args, "last_hours", None) is not None:
        body["last_hours"] = args.last_hours
    code, out = maintenance_ext.save_interval(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save schedule")
    _print(out, True)
    return 0


def cmd_equipment(args):
    if args.equipment_cmd == "list":
        rows = maintenance_ext.load_store().get("equipment") or []
        if args.json:
            _print(rows, True)
            return 0
        for r in rows:
            print("%s  %s  %s  serial %s" % (
                r.get("id"), r.get("item"), r.get("model") or "", r.get("serial") or r.get("serial_number") or ""))
        return 0
    body = {}
    if args.id:
        body["id"] = args.id
    for key in ("item", "model", "serial", "location", "system", "manual", "note", "hour_meter"):
        val = getattr(args, key, None)
        if val is not None:
            body[key] = val
    code, out = maintenance_ext.save_equipment(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save equipment")
    _print(out, True)
    return 0


def cmd_spare_save(args):
    body = {"kind": args.kind or "spare"}
    if args.id:
        body["id"] = args.id
    for key in ("item", "manufacturer", "part_number", "category", "location", "note"):
        val = getattr(args, key, None)
        if val is not None:
            body[key] = val
    if args.quantity is not None:
        body["quantity"] = None if args.quantity == "unknown" else args.quantity
    if args.target is not None:
        body["target_qty"] = args.target
    if args.expiry is not None:
        body["expiry"] = args.expiry
    code, out = maintenance_ext.save_spare(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save spare")
    _print(out, True)
    return 0


def cmd_expiry(args):
    if args.expiry_cmd == "list":
        due = maintenance_ext.due_payload()
        rows = due.get("expiry") or []
        if args.json:
            _print(rows, True)
            return 0
        for r in rows:
            print("%s  %s  %s" % (r.get("id"), r.get("item"), r.get("expiry_label") or ""))
        return 0
    body = {}
    if args.id:
        body["id"] = args.id
    if args.item:
        body["item"] = args.item
    if args.date is not None:
        body["expiry"] = args.date
    if args.kind:
        body["kind"] = args.kind
    code, out = maintenance_ext.save_expiry(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save expiry")
    _print(out, True)
    return 0


def cmd_haul_edit(args):
    body = {}
    if args.id:
        body["id"] = args.id
    if args.title:
        body["title"] = args.title
    if args.note is not None:
        body["notes"] = args.note
    if args.done is not None:
        body["done"] = args.done == "yes"
    code, out = maintenance_ext.save_haul_item(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save haul-out item")
    _print(out, True)
    return 0


def cmd_job_card(args):
    body = {"id": args.id}
    if args.steps:
        body["steps"] = args.steps
    if args.tools:
        body["tools"] = args.tools
    if args.lessons is not None:
        body["lessons"] = args.lessons
    if getattr(args, "part", None):
        body["parts"] = _parts(args.part)
    code, out = maintenance_ext.save_job_card(body)
    if code != 200:
        raise SystemExit(out.get("error") or "could not save job card")
    _print(out, True)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Boat dashboard maintenance")
    sub = ap.add_subparsers(dest="cmd", required=True)

    imp = sub.add_parser("import", help="idempotent import of seed.json")
    imp.add_argument("--file", required=True)

    due = sub.add_parser("due", help="due list from live hours")
    due.add_argument("--json", action="store_true")

    soon = sub.add_parser("due-soon", help="due-soon items for the boat report")
    soon.add_argument("--json", action="store_true")

    comp = sub.add_parser("complete", help="mark a scheduled job done")
    comp.add_argument("--id", required=True)
    comp.add_argument("--date")
    comp.add_argument("--hours", type=float)
    comp.add_argument("--both", action="store_true", help="apply to both engines")
    comp.add_argument("--hours-port", type=float)
    comp.add_argument("--hours-starboard", type=float)
    comp.add_argument("--note")
    comp.add_argument("--cost", type=float)
    comp.add_argument("--who")
    comp.add_argument("--part", action="append", help="spare-id:qty")
    comp.add_argument("--photo", action="append", help="already uploaded file id")
    comp.add_argument("--photo-file", action="append")
    comp.add_argument("--invoice", action="append")
    comp.add_argument("--json", action="store_true")

    log = sub.add_parser("log", help="add a history entry")
    log.add_argument("--title", required=True)
    log.add_argument("--date")
    log.add_argument("--note")
    log.add_argument("--cost", type=float)
    log.add_argument("--system")
    log.add_argument("--hours", type=float)
    log.add_argument("--meter", choices=["port", "starboard", "generator"])
    log.add_argument("--hours-port", type=float)
    log.add_argument("--hours-starboard", type=float)
    log.add_argument("--hours-generator", type=float)
    log.add_argument("--part", action="append")
    log.add_argument("--photo", action="append")
    log.add_argument("--photo-file", action="append")
    log.add_argument("--invoice", action="append")
    log.add_argument("--invoice-file", action="append")
    log.add_argument("--json", action="store_true")

    ledit = sub.add_parser("log-edit", help="edit a history entry, cost, photos, invoices")
    ledit.add_argument("--id", required=True)
    ledit.add_argument("--title")
    ledit.add_argument("--date")
    ledit.add_argument("--note")
    ledit.add_argument("--cost", type=float)
    ledit.add_argument("--system")
    ledit.add_argument("--part", action="append")
    ledit.add_argument("--photo", action="append")
    ledit.add_argument("--photo-file", action="append")
    ledit.add_argument("--invoice", action="append")
    ledit.add_argument("--invoice-file", action="append")

    issue = sub.add_parser("issue", help="open or fix an issue")
    isub = issue.add_subparsers(dest="issue_cmd", required=True)
    ia = isub.add_parser("add")
    ia.add_argument("--title", required=True)
    ia.add_argument("--note")
    ia.add_argument("--photo", action="append")
    ia.add_argument("--photo-file", action="append")
    iff = isub.add_parser("fix")
    iff.add_argument("--id", required=True)
    iff.add_argument("--note")
    iff.add_argument("--date")
    il = isub.add_parser("list")
    il.add_argument("--json", action="store_true")

    sp = sub.add_parser("spares", help="list or search spares")
    sps = sp.add_subparsers(dest="spares_cmd", required=True)
    sl = sps.add_parser("list")
    sl.add_argument("--json", action="store_true")
    ss = sps.add_parser("search")
    ss.add_argument("--q", required=True)
    ss.add_argument("--json", action="store_true")
    sa = sps.add_parser("add", help="add a spare or inventory item")
    sa.add_argument("--item", required=True)
    sa.add_argument("--id")
    sa.add_argument("--manufacturer")
    sa.add_argument("--part-number")
    sa.add_argument("--category")
    sa.add_argument("--location")
    sa.add_argument("--note")
    sa.add_argument("--quantity", help="number, or unknown")
    sa.add_argument("--target", type=float)
    sa.add_argument("--expiry")
    sa.add_argument("--kind", choices=["spare", "inventory"], default="spare")
    se = sps.add_parser("edit", help="edit a spare count or details")
    se.add_argument("--id", required=True)
    se.add_argument("--item")
    se.add_argument("--manufacturer")
    se.add_argument("--part-number")
    se.add_argument("--category")
    se.add_argument("--location")
    se.add_argument("--note")
    se.add_argument("--quantity", help="number, or unknown")
    se.add_argument("--target", type=float)
    se.add_argument("--expiry")
    se.add_argument("--kind", choices=["spare", "inventory"], default="spare")

    ex = sub.add_parser("export", help="full JSON export or history PDF")
    ex.add_argument("--json", action="store_true")
    ex.add_argument("--pdf", action="store_true")
    ex.add_argument("--out")

    haul = sub.add_parser("haul-out", help="haul-out list as text or PDF")
    haul.add_argument("--text", action="store_true")
    haul.add_argument("--pdf", action="store_true")
    haul.add_argument("--out")
    haul.add_argument("--id")
    haul.add_argument("--title")
    haul.add_argument("--note")
    haul.add_argument("--done", choices=["yes", "no"])

    hadd = sub.add_parser("haul-add", help="add or edit a haul-out item")
    hadd.add_argument("--id")
    hadd.add_argument("--title")
    hadd.add_argument("--note")
    hadd.add_argument("--done", choices=["yes", "no"])

    card = sub.add_parser("job-card", help="edit steps, tools, lessons, parts")
    card.add_argument("--id", required=True)
    card.add_argument("--steps", nargs="*")
    card.add_argument("--tools", nargs="*")
    card.add_argument("--lessons")
    card.add_argument("--part", action="append", help="spare-id:qty")

    sch = sub.add_parser("schedule", help="list, add or edit a service schedule")
    schs = sch.add_subparsers(dest="schedule_cmd", required=True)
    schs.add_parser("list").add_argument("--json", action="store_true")
    for name in ("add", "edit"):
        spx = schs.add_parser(name)
        if name == "edit":
            spx.add_argument("--id", required=True)
        else:
            spx.add_argument("--id")
            spx.add_argument("--item", required=True)
        if name == "edit":
            spx.add_argument("--item")
        spx.add_argument("--system")
        spx.add_argument("--interval-text")
        spx.add_argument("--interval-hours", type=float)
        spx.add_argument("--interval-months", type=int)
        spx.add_argument("--basis")
        spx.add_argument("--hour-meter", choices=["port", "starboard", "generator"])
        spx.add_argument("--last-date")
        spx.add_argument("--last-hours", type=float)
        spx.add_argument("--last-note")

    eq = sub.add_parser("equipment", help="list, add or edit equipment")
    eqs = eq.add_subparsers(dest="equipment_cmd", required=True)
    eqs.add_parser("list").add_argument("--json", action="store_true")
    for name in ("add", "edit"):
        ep = eqs.add_parser(name)
        if name == "edit":
            ep.add_argument("--id", required=True)
        else:
            ep.add_argument("--id")
            ep.add_argument("--item", required=True)
        if name == "edit":
            ep.add_argument("--item")
        ep.add_argument("--model")
        ep.add_argument("--serial")
        ep.add_argument("--location")
        ep.add_argument("--system")
        ep.add_argument("--manual")
        ep.add_argument("--note")
        ep.add_argument("--hour-meter", choices=["port", "starboard", "generator"])

    exp = sub.add_parser("expiry", help="list, add or edit expiry items")
    exps = exp.add_subparsers(dest="expiry_cmd", required=True)
    exps.add_parser("list").add_argument("--json", action="store_true")
    ea = exps.add_parser("add")
    ea.add_argument("--item", required=True)
    ea.add_argument("--date", required=True, help="YYYY-MM-DD")
    ea.add_argument("--kind")
    ea.add_argument("--id")
    ee = exps.add_parser("edit")
    ee.add_argument("--id", required=True)
    ee.add_argument("--item")
    ee.add_argument("--date")
    ee.add_argument("--kind")

    args = ap.parse_args(argv)
    if args.cmd == "import":
        return cmd_import(args)
    if args.cmd == "due":
        return cmd_due(args)
    if args.cmd == "due-soon":
        return cmd_due_soon(args)
    if args.cmd == "complete":
        return cmd_complete(args)
    if args.cmd == "log":
        return cmd_log(args)
    if args.cmd == "log-edit":
        return cmd_log_edit(args)
    if args.cmd == "issue":
        return cmd_issue(args)
    if args.cmd == "spares":
        if args.spares_cmd in ("add", "edit"):
            return cmd_spare_save(args)
        return cmd_spares(args)
    if args.cmd == "export":
        return cmd_export(args)
    if args.cmd == "haul-out":
        return cmd_haul(args)
    if args.cmd == "haul-add":
        return cmd_haul_edit(args)
    if args.cmd == "job-card":
        return cmd_job_card(args)
    if args.cmd == "schedule":
        return cmd_schedule(args)
    if args.cmd == "equipment":
        return cmd_equipment(args)
    if args.cmd == "expiry":
        return cmd_expiry(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
