# Boat dashboard app - watermaker controls

Live, owner tier only (the owner approved, Dec 15, 2026 4:57 PM ET): Fill Tank and Stop.
- Fill Tank: Spectra Auto Run sized to fill the tank (full = 139.3 gal) plus the overfill margin, rounded up to whole hours, after a confirm tap.
- Stop: Spectra stop, only while the Spectra reports running, after a confirm tap.
- Flush button removed entirely. /api/wm-control/flush returns 404 "not found" for everyone.

Fill Tank margin learning, built and active, code in wm_fill.py (background thread inside boat-dashboard-app):
- Margin starts at 30 min. Next margin = flush drop gal / rate gph x 60 x 1.10, clamped 30-90 min.
- The app-side timed Stop ends an app-started Fill Tank run once the tank has read full for margin minutes; Auto Run hours H is the upper bound.
- Records: state/fill_runs.jsonl, state/fill_active.json, state/fill_margin.json.
- Learning skipped for Stop button, early ends, no flush, never full, no measurable drop, or a drop far larger than flush-sized.

Auto Fill toggle, owner only, state/auto_fill.json, default OFF:
- While ON, starts a Fill Tank run at flush time minus estimated run hours (H) minus 30 min, no confirm tap.
- Holds if the scheduler has a run planned before that flush, house SOC under 25% or missing, Spectra not idle, any reading stale, tank nearly full (under 10 gal room), or a Fill Tank run is being followed.

Button row: labels/status left, big Fill Tank, Stop and Auto Fill buttons right.
