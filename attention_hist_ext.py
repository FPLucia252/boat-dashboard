"""Past alerts history for the Home attention chip (the owner approved, Dec 16, 2026 4:20 PM ET).

A background thread checks the same /api/data payload the Home chip uses about once a minute and
records, per reading, when "X: data is stale or unavailable" appears and when it clears.
Rules ported from attention() in static/index.html (after the Dec 15 9:17 PM filter, the chip keeps
only data-status items):
  names = soc Charge, voltage Voltage, current Current, solar Solar, inverter Inverter,
          generator Generator, wind Wind, baro Barometer, depth Depth, anchor Anchor, fridge Fridge,
          freezer Freezer, chest Chest freezer, outside Outside air, sea Sea, fresh_water Fresh water,
          fuel Fuel, watermaker Watermaker
  a name is stale when d[k] exists and (d[k].stale is truthy or value is null/undefined)
  start_batteries port/stbd/generator: "Start batteries" when that entry exists and is stale
Only the data-status items are recorded; fridge/freezer/chest limits and anchor distance are shown
next to their equipment, not in the chip, so they are not recorded.
Stored in data/attention_history.json, kept 30 days. Read-only GET /api/attention-history.
"""
import json, os, threading, time
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(BASE, "data", "attention_history.json")
ET = ZoneInfo("America/Nassau")
KEEP_S = 30 * 86400
EVERY_S = 60

NAMES = [("soc", "Charge"), ("voltage", "Voltage"), ("current", "Current"), ("solar", "Solar"),
         ("inverter", "Inverter"), ("generator", "Generator"), ("wind", "Wind"), ("baro", "Barometer"),
         ("depth", "Depth"), ("anchor", "Anchor"), ("fridge", "Fridge"), ("freezer", "Freezer"),
         ("chest", "Chest freezer"), ("outside", "Outside air"), ("sea", "Sea"),
         ("fresh_water", "Fresh water"), ("fuel", "Fuel"), ("watermaker", "Watermaker")]

_lock = threading.Lock()
_state = None


def _js_truthy(v):
    if v is None or v is False:
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v != 0 and v == v
    if isinstance(v, str):
        return v != ""
    return True


def chip_items(d):
    """Names shown by the Home attention chip for payload data d, in chip order, de-duplicated."""
    stale = []
    for k, name in NAMES:
        o = d.get(k) if isinstance(d, dict) else None
        if o and isinstance(o, dict) and (_js_truthy(o.get("stale")) or ("value" in o and o.get("value") is None) or "value" not in o):
            stale.append(name)
        elif o and not isinstance(o, dict):
            pass
    sb = d.get("start_batteries") if isinstance(d, dict) else None
    sb = sb or {}
    if isinstance(sb, dict):
        for k in ("port", "stbd", "generator"):
            v = sb.get(k)
            if v and isinstance(v, dict) and _js_truthy(v.get("stale")):
                stale.append("Start batteries")
    out = []
    for x in stale:
        if x not in out:
            out.append(x)
    return out


def _load():
    global _state
    if _state is not None:
        return _state
    try:
        with open(PATH) as f:
            s = json.load(f)
        if not isinstance(s, dict) or "since" not in s:
            raise ValueError("bad history")
    except Exception:
        s = {"since": None, "events": []}
    s.setdefault("events", [])
    _state = s
    return s


def _save(s):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, separators=(",", ":"))
    os.replace(tmp, PATH)


def step(payload, now=None):
    """One check. payload is the /api/data dict."""
    now = time.time() if now is None else now
    d = (payload or {}).get("data")
    if not isinstance(d, dict) or not d:
        return
    cur = chip_items(d)
    with _lock:
        s = _load()
        changed = False
        if s.get("since") is None:
            s["since"] = now
            changed = True
        active = {e["name"]: e for e in s["events"] if e.get("clear") is None}
        for name in cur:
            if name not in active:
                s["events"].append({"name": name, "item": name + ": data is stale or unavailable",
                                    "start": now, "clear": None})
                changed = True
        for name, e in active.items():
            if name not in cur:
                e["clear"] = now
                changed = True
        keep = []
        for e in s["events"]:
            if e.get("clear") is None or e["clear"] >= now - KEEP_S:
                keep.append(e)
        if len(keep) != len(s["events"]):
            s["events"] = keep
            changed = True
        if s.get("since") is not None and s["since"] < now - KEEP_S and not any(e["start"] < now - KEEP_S for e in s["events"]):
            pass  # "since" stays the true start of recording
        if changed:
            _save(s)


def _et(t):
    return datetime.fromtimestamp(t, ET).isoformat(timespec="seconds")


def history():
    with _lock:
        s = _load()
        now = time.time()
        evs = []
        for e in s["events"]:
            end = e["clear"] if e.get("clear") is not None else now
            evs.append({"item": e.get("item") or e["name"], "name": e["name"],
                        "start": e["start"], "start_et": _et(e["start"]),
                        "clear": e.get("clear"), "clear_et": _et(e["clear"]) if e.get("clear") is not None else None,
                        "active": e.get("clear") is None,
                        "duration_s": int(max(0, end - e["start"]))})
        evs.sort(key=lambda x: x["start"], reverse=True)
        return {"since": s.get("since"), "since_et": _et(s["since"]) if s.get("since") else None,
                "now": now, "events": evs}


def grok_usage():
    try:
        with open(os.path.join(BASE, "data", "grok_usage.json")) as f:
            j = json.load(f)
        return j if isinstance(j, dict) else {}
    except Exception:
        return {}


def _loop(get_payload):
    time.sleep(5)
    while True:
        try:
            body = get_payload()
            payload = json.loads(body) if isinstance(body, (bytes, str)) else body
            step(payload)
        except Exception as ex:
            print("attention history check failed: %r" % ex, flush=True)
        try:
            import baro_alert
            baro_alert.maybe_check()
        except Exception as ex:
            print("baro alert check failed: %r" % ex, flush=True)
        time.sleep(EVERY_S)


def start(get_payload):
    threading.Thread(target=_loop, args=(get_payload,), name="attention-history", daemon=True).start()
