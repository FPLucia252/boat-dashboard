# Maintenance tab

Owner-only replacement for YachtWave. Runtime data stays in gitignored `state/`.
The real YachtWave seed is not committed.

## Deploy

On the Pi, from `~/boat-dashboard-app`:

    git pull
    python3 tests/smoke.py
    systemctl --user restart boat-dashboard-app.service

Then import the seed once (and again later when more YachtWave records arrive):

    python3 maintenance_cli.py import --file /path/to/seed.json

The importer upserts by stable id, then by the natural keys in the seed. Re-running
it does not duplicate records. Records edited or added in the app are left alone.
Imported history does not reschedule jobs.

Copy `seed.json` onto the Pi yourself. Do not put it in `static/` or commit it.

## Hours

Due dates use the same sources as the Engines tab:

- Port and starboard hours: `static/engine-hours.json` (physical sides already mapped)
- Generator hours: `generator_ext.snapshot()` (latest panel reading plus runtime)
- Engine oil baselines: gitignored `static/engine-oil.json`
- Generator oil baseline: local, gitignored `data/generator.json`, overlaid by gitignored
  `state/generator-oil.json` when a generator oil change is completed in Maintenance

Completing an engine oil change updates `static/engine-oil.json`. Completing a
generator oil change writes only `state/generator-oil.json`, so a later `git pull`
does not conflict with `data/generator.json`. The Engines tab reads the overlay.
Hours are read when the tab opens or a job is saved. There is no new timer.

## Seed fields the importer reads

The importer copies every field on each record. These fields are the ones the tab
uses for serial, expiry, cost, manual and parts. Missing values stay missing.

| Record | Field | Use |
|---|---|---|
| `equipment[]` | `serial` or `serial_number` | Serial number on the equipment page |
| `equipment[]` | `manual` | Manual link or file path |
| `inventory[]` | `expiry` | Expiry tracker, ISO date `YYYY-MM-DD` |
| `inventory[]` | `expiry_note` | Kept on the record; shown only if the app later displays it |
| `maintenance_logs[]` | `cost` | Job cost and yearly totals by system |
| `maintenance_logs[]` | `parts` | Parts on that history entry. A list of names, or `{spare_id, qty}` |
| `service_intervals[]` | `last_date`, `last_hours` | Schedule baseline. Imported logs do not change these |
| `spares[]` / `inventory[]` | `target_qty`, `required_qty`, `required_quantity` | Target or required quantity. `required_qty` is stored as `target_qty` |
| `spares[]` / `inventory[]` | `note` or `notes` | Spare notes |
| `spares[]` / `inventory[]` | `location` | Where the spare is kept |
| `job_cards` | dict keyed by schedule id, or a list with `id` / `interval_id` | Job-card steps, tools, lessons and parts for that schedule |
| `job_cards.<id>.steps` | list of strings | Steps shown on the job card |
| `job_cards.<id>.parts` | `{spare_id, qty}` | Linked parts pre-checked when the job is completed |
| `service_intervals[]` | `steps`, `tools`, `lessons`, `parts` | Same job-card fields, stored against that schedule |
| `tasks[]` or `one_off_tasks[]` | `id`, `title` or `item`, `due_date`, `notes`, `location` | One-off task with a due date. Completing it does not create a new interval |

The current seed has no serial numbers, manuals, costs, job-card steps or one-off tasks.
The example inventory item has `expiry: null`. Do not invent those values on import.

## App

Owners open the Maintenance tab (after Engines). Guests and the public Funnel
link cannot see the tab or call `/api/maintenance`.

Sub-pages: Due, Issues, History, Gear, Spares. Dates display as `Oct 30, 2026`.
Gear is a searchable list grouped by system. Completing a job shows linked parts
by name, with quantity and stock before and after, plus a search to add another spare.
Add schedule and Edit schedule set the name, equipment, meter, interval, last done
date and hours, and linked parts.

## CLI

From `~/boat-dashboard-app`:

    python3 maintenance_cli.py import --file seed.json
    python3 maintenance_cli.py due --json
    python3 maintenance_cli.py due-soon --json

    python3 maintenance_cli.py schedule list
    python3 maintenance_cli.py schedule add --item "Raw water strainer" --basis calendar --interval-months 12 --last-date 2026-10-30
    python3 maintenance_cli.py schedule edit --id si-windlass --interval-months 6

    python3 maintenance_cli.py complete --id si-oil-port --hours 2943.7 --note "Done" --cost 180
    python3 maintenance_cli.py complete --id si-oil-port --both --hours-port 2943.7 --hours-starboard 2935.0 --part sp-cav-primary-fuel-filter-inserts:1 --photo-file /tmp/oil.jpg --invoice-file /tmp/invoice.pdf

    python3 maintenance_cli.py log --title "Changed filters" --hours-port 2943.7 --hours-starboard 2935.0 --cost 90 --photo-file /tmp/filters.jpg --invoice-file /tmp/invoice.pdf
    python3 maintenance_cli.py log-edit --id ml-... --cost 420 --note "Yard invoice" --invoice-file /tmp/invoice.pdf

    python3 maintenance_cli.py equipment list
    python3 maintenance_cli.py equipment edit --id eq-port-engine --serial "SERIAL" --manual "https://example/manual.pdf"
    python3 maintenance_cli.py equipment add --item "Spare handheld VHF" --model "Standard Horizon" --location "Nav station"

    python3 maintenance_cli.py spares search --q 3840525 --json
    python3 maintenance_cli.py spares add --item "Oil filter" --part-number 3840525 --quantity 2
    python3 maintenance_cli.py spares edit --id sp-cav-primary-fuel-filter-inserts --quantity 0
    python3 maintenance_cli.py spares edit --id sp-unknown-count --quantity unknown

    python3 maintenance_cli.py expiry list
    python3 maintenance_cli.py expiry add --item "Flares" --date 2027-02-01 --kind safety
    python3 maintenance_cli.py expiry edit --id ex-... --date 2027-08-01

    python3 maintenance_cli.py issue add --title "Hose weep" --note "Port engine" --photo-file /tmp/hose.jpg
    python3 maintenance_cli.py issue fix --id is-...
    python3 maintenance_cli.py job-card --id si-oil-port --steps "Extract oil" "Replace filter" --tools "Filter wrench" --lessons "Pad under the filter" --part sp-...:1

    python3 maintenance_cli.py haul-out --text
    python3 maintenance_cli.py haul-out --pdf --out haul-out.pdf
    python3 maintenance_cli.py haul-add --title "Polish props"
    python3 maintenance_cli.py haul-add --id hl-... --done yes

    python3 maintenance_cli.py export --json
    python3 maintenance_cli.py export --pdf --out service-history.pdf

`due-soon --json` is the feed for the existing boat report. This tab does not add alerts.

Unknown spare quantities stay unknown. The importer does not invent intervals, counts or dates.
