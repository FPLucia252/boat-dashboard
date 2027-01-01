"""Frost & Efficiency trend for the Refrigeration tab, read-only, /api/refrig-trend (the owner approved, Dec 21, 2026 4:21 AM ET).
Runs refrig_trend.py under ~/frost-venv/bin/python in the background every REFRESH_S (or immediately when fridge/freezer
settings change); requests are served from the last result (state/refrig_trend.json), so opening the tab never waits on
the computation. Also refreshes state/refrig_model.json (per-setting expected-temperature models used by server.py)."""
import json, os, subprocess, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.expanduser("~/frost-venv/bin/python")
SCRIPT = os.path.join(HERE, "refrig_trend.py")
SNAP_F = os.path.join(HERE, "state", "refrig_trend.json")
SETTING_FILES = (
    os.path.join(HERE, "state", "fridge_setting.json"),
    os.path.join(HERE, "state", "freezer_setting.json"),
)
REFRESH_S = 1200
_C = {"mtime": 0.0, "data": None, "body": None, "last_run": 0.0, "last_err": None}
_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()


def _run():
    if not _RUN_LOCK.acquire(blocking=False):
        return
    try:
        out = subprocess.run([PY, SCRIPT], capture_output=True, timeout=900, cwd=HERE)
        _C["last_err"] = None if out.returncode == 0 else (out.stderr.decode(errors="replace")[-400:] or "exit %d" % out.returncode)
    except Exception as e:
        _C["last_err"] = "%s" % type(e).__name__
    finally:
        _C["last_run"] = time.time()
        _RUN_LOCK.release()


def trigger_refresh():
    """Kick off an immediate background rebuild (e.g. after a fridge/freezer setting change)."""
    threading.Thread(target=_run, daemon=True, name="refrig-trend-now").start()


def _settings_newer_than(snap_mtime):
    for p in SETTING_FILES:
        try:
            if os.stat(p).st_mtime > snap_mtime:
                return True
        except OSError:
            pass
    return False


def cached_body():
    """JSON bytes of the last trend result (reloaded only when the file changes)."""
    try:
        m = os.stat(SNAP_F).st_mtime
    except OSError:
        return json.dumps({"available": False, "reason": "building the trend (first run takes about a minute)"}).encode()
    with _LOCK:
        if _C["body"] is None or m != _C["mtime"]:
            try:
                with open(SNAP_F) as fh:
                    d = json.load(fh)
                d["age_s"] = None
                _C["data"] = d
                _C["mtime"] = m
                _C["body"] = json.dumps(d, separators=(",", ":")).encode()
            except Exception:
                if _C["body"] is None:
                    return json.dumps({"available": False, "reason": "trend file unreadable"}).encode()
        return _C["body"]


def start_background(period=60):
    def loop():
        while True:
            try:
                try:
                    snap_m = os.stat(SNAP_F).st_mtime
                    age = time.time() - snap_m
                except OSError:
                    snap_m = 0.0
                    age = 1e9
                if age >= REFRESH_S or _settings_newer_than(snap_m):
                    _run()
            except Exception:
                pass
            time.sleep(period)
    threading.Thread(target=loop, daemon=True, name="refrig-trend-warm").start()
