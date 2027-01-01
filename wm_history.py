"""Watermaker run history for the Boat dashboard app (read only).

Reads the watermaker controller's event log (~/wm-control/events.jsonl) and returns the
completed runs (stopped / stopped_early events). Never writes anything.
"""
import json, os, re, threading, time
from datetime import datetime

H = os.path.expanduser("~")
EVENTS = H + "/wm-control/events.jsonl"
_cache = {"t": 0, "key": None, "data": None}
_lock = threading.Lock()


def _num(s):
    try:
        return float(s)
    except Exception:
        return None


def _spectra(msg):
    m = re.search(r"Spectra Reported Production:\s*([\d.]+)\s*gph\s*\(([\d.]+)\s*gal\)", msg or "")
    if not m:
        return None, None
    return float(m.group(1)), float(m.group(2))


def _lines(msg):
    out = []
    for ln in (msg or "").split("\n"):
        ln = ln.strip()
        if not ln or ln.lower().startswith("watermaker run summary"):
            continue
        if ":" in ln:
            k, v = ln.split(":", 1)
            out.append([k.strip(), v.strip()])
        else:
            out.append(["", ln])
    return out


MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def _key(s):
    # "Wed Nov 25 9:15 PM ET" -> (month, day, minutes)
    m = re.search(r"([A-Z][a-z]{2})\s+(\d+)\s+(\d+):(\d+)\s*(AM|PM)", s or "")
    if not m:
        return (0, 0, 0)
    h = int(m.group(3)) % 12 + (12 if m.group(5) == "PM" else 0)
    return (MONTHS.get(m.group(1), 0), int(m.group(2)), h * 60 + int(m.group(4)))


def _iso(s):
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


RUNS_DIR = H + "/power/watermaker-runs"
SKIP_START_MIN = 5  # leave out the startup minutes before product water is diverted


def _et_dt(s):
    """'Tue Dec 15 9:45 AM ET' -> aware UTC datetime (ET = UTC-5 in Nov/Dec)."""
    from datetime import timezone, timedelta
    m = re.search(r"([A-Z][a-z]{2})\s+(\d+)\s+(\d+):(\d+)\s*(AM|PM)", s or "")
    if not m or m.group(1) not in MONTHS:
        return None
    h = int(m.group(3)) % 12 + (12 if m.group(5) == "PM" else 0)
    et = timezone(timedelta(hours=-5))
    return datetime(2026, MONTHS[m.group(1)], int(m.group(2)), h, int(m.group(4)), tzinfo=et).astimezone(timezone.utc)


_ppm_cache = {"files": None, "rows": None}


def _ppm_rows():
    """All logged product-water PPM samples (wm_product_ppm) from the per-run logs in
    ~/power/watermaker-runs (phase 'run', state running). Read only."""
    import csv, glob, gzip
    files = sorted(glob.glob(RUNS_DIR + "/run-*.csv") + glob.glob(RUNS_DIR + "/run-*.csv.gz"))
    sig = tuple((f, os.path.getmtime(f), os.path.getsize(f)) for f in files)
    if _ppm_cache["files"] == sig:
        return _ppm_cache["rows"]
    rows = {}
    for f in files:
        try:
            fh = gzip.open(f, "rt") if f.endswith(".gz") else open(f)
            with fh:
                for r in csv.DictReader(fh):
                    if r.get("phase") != "run" or r.get("wm_state") != "running":
                        continue
                    p = _num(r.get("wm_product_ppm"))
                    t = _iso((r.get("time_utc") or "").replace("Z", "+00:00"))
                    if p is None or t is None or p <= 0:
                        continue
                    rows[t] = p
        except Exception:
            continue
    out = sorted(rows.items())
    _ppm_cache.update(files=sig, rows=out)
    return out


def _avg_ppm(run):
    a = _et_dt(run.get("start_et")); b = _et_dt(run.get("end_et"))
    if not a or not b:
        return None, 0
    from datetime import timedelta
    a2 = a + timedelta(minutes=SKIP_START_MIN)
    vals = [p for t, p in _ppm_rows() if a2 <= t <= b]
    if len(vals) < 2:
        vals = [p for t, p in _ppm_rows() if a <= t <= b]
    if len(vals) >= 2:
        return round(sum(vals) / len(vals), 1), len(vals)
    return None, len(vals)


def history():
    try:
        stt = os.stat(EVENTS)
        key = (stt.st_mtime, stt.st_size)
    except OSError:
        return {"runs": [], "source": "watermaker controller event log", "available": False}
    with _lock:
        if _cache["data"] is not None and _cache["key"] == key and time.time() - _cache["t"] < 300:
            return _cache["data"]
    runs = []
    with open(EVENTS) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("event") not in ("stopped", "stopped_early") or e.get("dry_run"):
                continue
            msg = e.get("message") or ""
            gph, sgal = _spectra(msg)
            mins = e.get("run_minutes")
            runs.append({
                "start_et": e.get("start_et"), "end_et": e.get("end_et"),
                "minutes": mins,
                "spectra_gph": gph, "spectra_gal": sgal,
                "tank_made_gal": e.get("made_gal"),
                "ppm_end": e.get("ppm"),
                "stop_reason": e.get("reason"),
                "early": e.get("event") == "stopped_early",
                "details": _lines(msg),
                "_sort": _key(e.get("end_et")),
            })
    runs.sort(key=lambda r: r["_sort"], reverse=True)
    for r in runs:
        r.pop("_sort", None)
        try:
            avg, n = _avg_ppm(r)
        except Exception:
            avg, n = None, 0
        if avg is not None:
            r["ppm_avg"] = avg; r["ppm_avg_n"] = n; r["ppm_avg_src"] = "logged"
        else:
            # no logged samples for this run: show the single stored PPM value
            r["ppm_avg"] = r.get("ppm_end"); r["ppm_avg_n"] = n; r["ppm_avg_src"] = "single"
    data = {"runs": runs, "count": len(runs), "available": True,
            "source": "watermaker controller event log (completed runs)"}
    with _lock:
        _cache.update(t=time.time(), key=key, data=data)
    return data
