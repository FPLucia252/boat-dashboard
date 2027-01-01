#!/usr/bin/env python3
"""Add, list, edit or delete Boat dashboard logbook entries from the Pi.

Same store as the owner logbook in the app: state/logbook.json (gitignored).
Missing readings never block a save.

  python3 logbook_cli.py list
  python3 logbook_cli.py add --note "Added 10 gal water from jerry cans"
  python3 logbook_cli.py add --note "Left anchorage" --time 2026-12-23T09:30:00-05:00
  python3 logbook_cli.py edit --id abc123 --note "Corrected note"
  python3 logbook_cli.py delete --id abc123
"""
import argparse
import json
import os
import sys

import logbook_ext


def cmd_list(_args):
    rows = logbook_ext.list_entries(limit=200)
    print("source:", logbook_ext.logbook_path())
    if not rows:
        print("(no entries)")
        return 0
    for e in rows:
        print("%s  %s  %s" % (e.get("id"), e.get("time_et") or e.get("time_utc"), e.get("note")))
    return 0


def cmd_add(args):
    code, payload = logbook_ext.add_entry(args.note, when=args.time, who="cli")
    if code != 200:
        raise SystemExit(payload.get("error") or "could not save")
    e = payload["entry"]
    print("saved", e["id"], e.get("time_et"), e.get("note"))
    stamp = e.get("stamp") or {}
    missing = [k for k, v in stamp.items() if not v]
    if missing:
        print("missing:", ", ".join(missing))
    return 0


def cmd_edit(args):
    code, payload = logbook_ext.edit_entry(args.id, note=args.note, when=args.time,
                                           restamp=bool(args.time), who="cli")
    if code != 200:
        raise SystemExit(payload.get("error") or "could not edit")
    print("updated", payload["entry"]["id"])
    return 0


def cmd_delete(args):
    code, payload = logbook_ext.delete_entry(args.id)
    if code != 200:
        raise SystemExit(payload.get("error") or "could not delete")
    print("deleted", args.id)
    return 0


def cmd_show(args):
    for e in logbook_ext.list_entries(limit=500):
        if e.get("id") == args.id:
            print(json.dumps(e, indent=1))
            return 0
    raise SystemExit("no such entry")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Boat dashboard logbook")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="print recent entries")
    add = sub.add_parser("add", help="stamp and save a note")
    add.add_argument("--note", required=True)
    add.add_argument("--time", help="ISO time; default now. Uses recorded history when backdating.")
    edit = sub.add_parser("edit", help="change a note or time")
    edit.add_argument("--id", required=True)
    edit.add_argument("--note")
    edit.add_argument("--time")
    delete = sub.add_parser("delete", help="remove an entry")
    delete.add_argument("--id", required=True)
    show = sub.add_parser("show", help="print one entry as JSON")
    show.add_argument("--id", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "add":
        return cmd_add(args)
    if args.cmd == "edit":
        return cmd_edit(args)
    if args.cmd == "delete":
        return cmd_delete(args)
    if args.cmd == "show":
        return cmd_show(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
