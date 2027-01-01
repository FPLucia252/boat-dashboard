"""Freezer + chest freezer duty cycle for the Refrigeration tab, read-only, /api/freezer-duty (cached 10 min).
Runs freezer_duty.py under ~/frost-venv/bin/python. Reads the Pi power log only; writes nothing."""
import json, os, subprocess
from cache_util import SwrCache

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.expanduser("~/frost-venv/bin/python")
SCRIPT = os.path.join(HERE, "freezer_duty.py")
SNAP_F = os.path.join(HERE, "state", "freezer_duty_cache.json")


def _compute():
    try:
        out = subprocess.run([PY, SCRIPT], capture_output=True, timeout=120, cwd=HERE)
        d = json.loads(out.stdout.decode() or "{}")
        if not isinstance(d, dict) or "available" not in d:
            raise ValueError("bad output")
    except Exception:
        d = {"available": False, "reason": "error"}
    return d


_CACHE = SwrCache(
    ttl_s=600,
    refresh_s=480,
    compute_fn=_compute,
    name="freezer_duty_ext",
    snapshot_path=SNAP_F,
    valid_fn=lambda d: isinstance(d, dict) and bool(d.get("available")),
)


def cached(force=False):
    return _CACHE.get(force=force)


def start_background(period=30):
    _CACHE.start_background(period=period)
