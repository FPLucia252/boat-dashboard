"""Refrigeration tab freezer (Isotherm CR90F) dial setting, recorded by hand (the owner asked, Dec 16, 2026 6:05 AM ET).

GET  /api/freezer-setting  recorded dial setting 0-7 (0 = off, 7 = max cold), visible to everyone
POST /api/freezer-setting  owner tier + CSRF only: records the dial position the owner reads off the freezer.
This only writes state/freezer_setting.json and a log line. It does not touch the freezer or any other equipment."""
import json, os, threading
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SETTING_F = os.path.join(HERE, "state", "freezer_setting.json")
LOG_F = os.path.join(HERE, "freezer-setting.log")
ET = ZoneInfo("America/Nassau")
DEFAULT = 5  # the owner set the dial to 5 at about 6:02 AM ET Dec 16, 2026
_LOCK = threading.Lock()


def _log(msg):
    try:
        with open(LOG_F, "a") as f:
            f.write("%s %s\n" % (datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S %Z"), msg))
    except Exception:
        pass


def _label(v):
    return "Off" if v == 0 else "Max cold" if v == 7 else "Setting %d of 7" % v


def _load():
    try:
        s = json.load(open(SETTING_F))
        if isinstance(s, dict) and s.get("history"):
            return s
    except Exception:
        pass
    return None


def _current(s):
    if not s:
        return {"value": DEFAULT, "since_et": None, "by": "default"}
    cur = sorted(s["history"], key=lambda h: h["from_et"])[-1]
    return {"value": int(cur["value"]), "since_et": cur.get("from_et"), "by": cur.get("by")}


def status():
    with _LOCK:
        c = _current(_load())
    c["label"] = _label(c["value"])
    c["min"] = 0
    c["max"] = 7
    return {"available": True, "setting": c}


def set_value(body, who):
    v = (body or {}).get("value")
    if isinstance(v, bool):
        return 400, {"error": "value must be 0-7"}
    try:
        if isinstance(v, float) and v != int(v):
            raise ValueError
        v = int(v)
    except Exception:
        return 400, {"error": "value must be 0-7"}
    if v < 0 or v > 7:
        return 400, {"error": "value must be 0-7"}
    with _LOCK:
        s = _load()
        if not s:
            s = {"note": "Isotherm CR90F freezer dial, recorded by hand. 0 = off, 7 = max cold.",
                 "history": [{"from_et": "2026-12-16 06:02", "value": DEFAULT, "by": "seed: the owner set the dial to 5"}]}
        cur = sorted(s["history"], key=lambda h: h["from_et"])[-1]
        if int(cur["value"]) != v:
            s["history"].append({"from_et": datetime.now(ET).strftime("%Y-%m-%d %H:%M"), "value": v, "by": who})
            os.makedirs(os.path.dirname(SETTING_F), exist_ok=True)
            tmp = SETTING_F + ".tmp"
            with open(tmp, "w") as f:
                json.dump(s, f, indent=1)
            os.replace(tmp, SETTING_F)
            _log("dial %s -> %s by %s" % (cur["value"], v, who))
        else:
            _log("dial %s confirmed (unchanged) by %s" % (v, who))
    return 200, status()
