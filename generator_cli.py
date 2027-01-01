#!/usr/bin/env python3
"""Append a generator panel reading for the Boat dashboard Engines tab.

Readings live in state/generator-readings.csv (gitignored). The first write
copies data/generator-readings.seed.csv. There is no HTTP write endpoint.

  python3 generator_cli.py list
  python3 generator_cli.py add --hours 1317.6 --note "After shutdown"
  python3 generator_cli.py add --hours 1317.6 --coolant-f 170 --oil-psi 42 --panel-batt-v 13.1
  python3 generator_cli.py add --time 2026-12-29T14:00:00-05:00 --hours 1317.6 --note "Running"

CSV columns: time_et,hours,coolant_f,oil_psi,panel_batt_v,note
"""
import argparse
import csv
import os
import shutil
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import generator_ext

ET = ZoneInfo("America/Nassau")
BASE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(BASE, "state", "generator-readings.csv")
SEED = os.path.join(BASE, "data", "generator-readings.seed.csv")


def ensure_runtime():
    os.makedirs(os.path.dirname(RUNTIME), exist_ok=True)
    if os.path.isfile(RUNTIME):
        return RUNTIME
    if not os.path.isfile(SEED):
        raise SystemExit("seed readings missing: " + SEED)
    shutil.copyfile(SEED, RUNTIME)
    os.chmod(RUNTIME, 0o644)
    return RUNTIME


def cmd_list(_args):
    path = generator_ext.readings_path(BASE)
    rows = generator_ext.load_readings(path)
    print("source:", path)
    if not rows:
        print("(no readings)")
        return 0
    print(",".join(generator_ext.READINGS_HEADER))
    for r in rows:
        print(",".join([
            r["time_et"],
            "" if r["hours"] is None else str(r["hours"]),
            "" if r["coolant_f"] is None else str(r["coolant_f"]),
            "" if r["oil_psi"] is None else str(r["oil_psi"]),
            "" if r["panel_batt_v"] is None else str(r["panel_batt_v"]),
            r["note"],
        ]))
    return 0


def cmd_add(args):
    hours = generator_ext.fnum(args.hours)
    if hours is None:
        raise SystemExit("--hours is required and must be a number")
    if args.time:
        t = generator_ext.parse_ts(args.time)
        if t is None:
            raise SystemExit("could not parse --time")
    else:
        t = datetime.now(ET)
    path = ensure_runtime()
    row = {
        "time_et": t.isoformat(),
        "hours": hours,
        "coolant_f": "" if generator_ext.fnum(args.coolant_f) is None else generator_ext.fnum(args.coolant_f),
        "oil_psi": "" if generator_ext.fnum(args.oil_psi) is None else generator_ext.fnum(args.oil_psi),
        "panel_batt_v": "" if generator_ext.fnum(args.panel_batt_v) is None else generator_ext.fnum(args.panel_batt_v),
        "note": (args.note or "").strip(),
    }
    new_file = not os.path.isfile(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=generator_ext.READINGS_HEADER)
        if new_file:
            w.writeheader()
        w.writerow(row)
    print("appended", row["time_et"], "hours", hours, "->", path)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Add or list generator panel readings")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="print the readings the app will use")
    add = sub.add_parser("add", help="append one panel reading")
    add.add_argument("--hours", required=True, help="generator hours from the panel photo")
    add.add_argument("--time", help="reading time, ISO with offset; default now ET")
    add.add_argument("--coolant-f", dest="coolant_f", help="coolant temperature °F")
    add.add_argument("--oil-psi", dest="oil_psi", help="oil pressure psi")
    add.add_argument("--panel-batt-v", dest="panel_batt_v", help="panel battery voltage")
    add.add_argument("--note", default="", help="short note, e.g. Running / After shutdown")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "add":
        return cmd_add(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
