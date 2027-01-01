"""Refrigeration tab fridge badge + hand-recorded thermostat setting (the owner approved go-live, Dec 16, 2026 4:01 AM ET).

GET  /api/fridge-badge    duty cycle %, usual % at the same recorded setting, status, recorded setting (cached 10 min)
POST /api/fridge-setting  owner tier + CSRF only: records the thermostat step (1-9, or 0 = Off) the owner reads off the fridge panel,
                          or {"jumpered": true} / {"step": "jumpered"} for the compressor jumpered on terminals C & T (100% duty).
Dec 21, 2026: step 0 = Off, so he can mark the fridge switched off for a defrost. Record only.
This only writes state/fridge_setting.json and a log line. It does not touch the fridge or any other equipment.
Dec 25, 2026: "jumpered" mode. A jumpered history entry keeps a numeric "step" (the thermostat step it was jumpered
from, normally 9) plus "jumpered": true, so every reader that does int(step) (fridge_badge.py, refrig_cond.py,
refrig_trend.py) keeps working unchanged. The badge response gets setting.jumpered added here."""
import json, os, subprocess, threading
from datetime import datetime
from zoneinfo import ZoneInfo
from cache_util import SwrCache

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.expanduser("~/frost-venv/bin/python")
SCRIPT = os.path.join(HERE, "fridge_badge.py")
SETTING_F = os.path.join(HERE, "state", "fridge_setting.json")
LOG_F = os.path.join(HERE, "fridge-setting.log")
SNAP_F = os.path.join(HERE, "state", "fridge_badge_cache.json")
ET = ZoneInfo("America/Nassau")
_SET_LOCK = threading.Lock()


def _log(msg):
    try:
        with open(LOG_F, "a") as f:
            f.write("%s %s\n" % (datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S %Z"), msg))
    except Exception:
        pass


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
    name="fridge_setting_ext",
    snapshot_path=SNAP_F,
    valid_fn=lambda d: isinstance(d, dict) and bool(d.get("available")),
)


def _current_entry():
    try:
        with open(SETTING_F) as f:
            s = json.load(f)
        return sorted(s["history"], key=lambda h: h["from_et"])[-1]
    except Exception:
        return None


def is_jumpered(entry):
    return bool(isinstance(entry, dict) and entry.get("jumpered"))


def badge_cached(force=False):
    d = _CACHE.get(force=force)
    cur = _current_entry()
    j = is_jumpered(cur)
    if isinstance(d, dict):
        d = dict(d)
        st = d.get("setting")
        if isinstance(st, dict):
            st = dict(st)
        elif j:
            st = {"step": 9}
        if isinstance(st, dict):
            st["jumpered"] = j
            if j:
                st["label"] = "Jumpered"
                try:
                    st["since_et"] = cur["from_et"]
                    st["by"] = cur.get("by", "")
                except Exception:
                    pass
            d["setting"] = st
        d["jumpered"] = j
    return d


def start_background(period=30):
    _CACHE.start_background(period=period)


def set_step(body, who):
    body = body or {}
    v = body.get("step")
    want_j = body.get("jumpered") is True or (isinstance(v, str) and v.strip().lower() == "jumpered")
    if not want_j:
        if isinstance(v, bool):
            return 400, {"error": "step must be 0-9 (0 = Off) or jumpered"}
        try:
            if isinstance(v, float) and v != int(v):
                raise ValueError
            if isinstance(v, str) and v.strip().lower() == "off":
                v = 0
            step = int(v)
        except Exception:
            return 400, {"error": "step must be 0-9 (0 = Off) or jumpered"}
        if step < 0 or step > 9:
            return 400, {"error": "step must be 0-9 (0 = Off) or jumpered"}
    with _SET_LOCK:
        try:
            with open(SETTING_F) as f:
                s = json.load(f)
        except Exception:
            s = None
        if not isinstance(s, dict) or not s.get("history"):
            return 503, {"error": "setting history not ready yet, try again in a minute"}
        cur = sorted(s["history"], key=lambda h: h["from_et"])[-1]
        cur_j = is_jumpered(cur)
        now = datetime.now(ET).strftime("%Y-%m-%d %H:%M")
        if want_j:
            if not cur_j:
                try:
                    keep = int(cur["step"])
                except Exception:
                    keep = 9
                if keep < 1 or keep > 9:
                    keep = 9   # jumpered from Off: record the usual max-cold step so numeric readers stay valid
                s["history"].append({"from_et": now, "step": keep, "jumpered": True, "by": who})
                _write(s)
                _log("step %s -> jumpered (C & T, 100%% duty; step %s kept for readers) by %s" % (cur["step"], keep, who))
            else:
                _log("jumpered confirmed (unchanged) by %s" % who)
        elif int(cur["step"]) != step or cur_j:
            ent = {"from_et": now, "step": step, "by": who}
            if step == 0:
                ent["off"] = True   # readable marker; readers key on step == 0
            if cur_j:
                ent["jumpered"] = False   # jumper pulled; back on the thermostat
            s["history"].append(ent)
            _write(s)
            _log("%s -> %s%s by %s" % ("jumpered" if cur_j else "step %s" % cur["step"], step, " (Off)" if step == 0 else "", who))
        else:
            _log("step %s confirmed (unchanged) by %s" % (step, who))
        _CACHE.invalidate()
    return 200, badge_cached(force=True)


def _write(s):
    os.makedirs(os.path.dirname(SETTING_F), exist_ok=True)
    tmp = SETTING_F + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, SETTING_F)
