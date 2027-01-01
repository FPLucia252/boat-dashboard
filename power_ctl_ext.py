"""Owner power controls for the Boat dashboard app (the owner approved live, Dec 15, 2026 7:02 PM ET, by voice).

Four Power tab buttons, owner tier only, confirm tap, readback of the real resulting state, one log line per command
in ~/boat-dashboard-app/power-commands.log:
  Quattro  - mode list (the owner, Dec 16, 2026 4:44 AM ET: "Use a list of all four modes, including Off"):
             the app shows Off (4), Charger only (1), Inverter only (2), On (3); the owner picks one and confirms.
             An explicit target of 1, 2, 3 or 4 is accepted. Requests without a target keep the old cycle
             Charger only (1) -> Inverter only (2) -> On (3) -> Charger only ...; from Off (4) the next state is On (3).
             Path: Signal K PUT electrical/chargers/276/modeNumber (signalk-venus-plugin -> dbus com.victronenergy.vebus /Mode),
             the same path ~/inverter-ctl/inverter_ctl.py uses for On/Off.
             Safeguard: Inverter only is refused while AC input (generator or shore) is present or cannot be ruled out.
  Phoenix port (VE 291, "Port Phoenix R2NVM") / starboard (VE 290, "Stbd Phoenix DAZAY") - On/Off.
             Path: Signal K PUT electrical/chargers/<id>/modeNumber -> dbus com.victronenergy.charger /Mode (0=Off, 1=On;
             the plugin's own charger mode map, matching Cerbo Modbus register 2317). Refused while the charger is offline
             (no fresh data: the Phoenix units only report while they have AC power).
  Orion    - On/Off. Path: Cerbo Modbus TCP cerbo.local:502, unit 239, holding register 4807 /Mode (1=On, 4=Off), the
             method the owner approved Nov 30 (same as orion_mode_write.py). Refused unless 4807 reads 1 or 4 first.

The Signal K token is read from ~/wm-control/sk-token and never logged or returned.
dry_run (request body or BOAT_POWER_DRYRUN=1 in the environment) computes and logs but sends nothing.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import json, math, os, socket, struct, threading, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

H = os.path.expanduser("~")
SK = "http://127.0.0.1:3000/signalk/v1/api/vessels/self/"
TOKEN_PATH = H + "/wm-control/sk-token"
LOG_PATH = H + "/boat-dashboard-app/power-commands.log"
POWER_STATUS = H + "/power/status.json"
CERBO = (_boat_config.get("BOAT_CERBO_HOST"), 502)
ORION_UNIT, ORION_REG = 239, 4807
FRESH_S = 60
READBACK_S = 5.0
ET = ZoneInfo("America/Nassau")  # boat time zone (EST/EDT)
_lock = threading.Lock()
_cache = {"t": 0.0, "data": None}

QMODES = {1: "Charger only", 2: "Inverter only", 3: "On", 4: "Off"}
QNEXT = {1: 2, 2: 3, 3: 1}
PHOENIX = {"phoenix_port": ("291", "Phoenix Charger port"), "phoenix_stbd": ("290", "Phoenix Charger starboard")}
LABELS = {"quattro": "Quattro", "phoenix_port": "Phoenix Charger port", "phoenix_stbd": "Phoenix Charger starboard", "orion": "Orion"}


def _log(line):
    try:
        with open(LOG_PATH, "a") as fh:
            fh.write(datetime.now(ET).isoformat(timespec="seconds") + " " + line + "\n")
    except Exception:
        pass


def _f(x):
    try:
        if isinstance(x, bool):
            return None
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _sk_get(path):
    with urllib.request.urlopen(SK + path, timeout=6) as r:
        return json.loads(r.read().decode())


def _leaf(o, *keys):
    for k in keys:
        if not isinstance(o, dict):
            return None, None
        o = o.get(k)
    if isinstance(o, dict) and "value" in o:
        ts = o.get("timestamp")
        age = None
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds()
        except Exception:
            pass
        return o.get("value"), age
    return None, None


def _fresh(v, age):
    return v if (age is not None and age <= FRESH_S) else None


def _sk_put(path, value):
    with open(TOKEN_PATH) as fh:
        tok = fh.read().strip()
    req = urllib.request.Request(SK + path, data=json.dumps({"value": value}).encode(), method="PUT",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode(errors="replace").replace("\n", " ")[:200]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace").replace("\n", " ")[:200]
    except Exception as e:
        return None, type(e).__name__


# ---- minimal Modbus TCP (function 3 read holding, function 6 write single) ----
def _mb(pdu, unit, tid=None):
    tid = tid if tid is not None else (int(time.time() * 1000) & 0xFFFF)
    msg = struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu
    with socket.create_connection(CERBO, timeout=6) as s:
        s.settimeout(6)
        s.sendall(msg)
        hdr = b""
        while len(hdr) < 7:
            ch = s.recv(7 - len(hdr))
            if not ch:
                raise IOError("modbus closed")
            hdr += ch
        rtid, _, ln, runit = struct.unpack(">HHHB", hdr)
        body = b""
        while len(body) < ln - 1:
            ch = s.recv(ln - 1 - len(body))
            if not ch:
                raise IOError("modbus closed")
            body += ch
    if rtid != tid:
        raise IOError("modbus tid mismatch")
    if body[0] & 0x80:
        raise IOError("modbus exception %d" % body[1])
    return body


def _mb_read(unit, reg):
    b = _mb(struct.pack(">BHH", 3, reg, 1), unit)
    return struct.unpack(">H", b[2:4])[0]


def _mb_write(unit, reg, value):
    b = _mb(struct.pack(">BHH", 6, reg, value), unit)
    return struct.unpack(">HH", b[1:5]) == (reg, value)


def _ps_latest():
    try:
        with open(POWER_STATUS) as fh:
            return (json.load(fh) or {}).get("latest") or {}
    except Exception:
        return {}


def _stage(s):
    if not s or not isinstance(s, str) or s.lower() in ("unknown",):
        return None
    return s[:1].upper() + s[1:]


def _read_all():
    d = {}
    for k, p in (("q", "electrical/chargers/276"), ("inv", "electrical/inverters/276"), ("p291", "electrical/chargers/291"),
                 ("p290", "electrical/chargers/290"), ("orion", "electrical/dcdc/288"), ("alt", "electrical/alternator"),
                 ("venus", "electrical/venus")):
        try:
            d[k] = _sk_get(p)
        except Exception:
            d[k] = None
    return d


def ac_input_state(raw, ps):
    """True = AC input present (any positive sign), False = proven absent, None = unknown."""
    inv = raw.get("inv") or {}
    v1 = _f(_fresh(*_leaf(inv, "acin", "voltage")))
    v2 = _f(_fresh(*_leaf(inv, "acin2", "voltage")))
    av = _f(_fresh(*_leaf(inv, "acState", "acIn1Available")))
    src = _f(_fresh(*_leaf(raw.get("venus") or {}, "acSourceNumber")))
    gsv = _f(ps.get("generator_start_v"))
    ac0 = _f(ps.get("ac0_a_v"))
    if (v1 or 0) > 50 or (v2 or 0) > 50 or (av or 0) > 0 or src in (1, 2, 3) or (gsv or 0) >= 13.3 or (ac0 or 0) > 50:
        return True
    if (src == 240 or av == 0) and v1 is not None and v1 < 50:
        return False
    return None


def _sum(*xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs), 1) if xs else None


def status(raw=None, ps=None):
    raw = raw if raw is not None else _read_all()
    ps = ps if ps is not None else _ps_latest()
    out = {"generated": datetime.now(ET).isoformat(timespec="seconds")}
    q = raw.get("q") or {}
    inv = raw.get("inv") or {}
    mode = _f(_fresh(*_leaf(q, "modeNumber")))
    mode = int(mode) if mode is not None else None
    dc_a = _f(_fresh(*_leaf(q, "current")))
    ac_in = ac_input_state(raw, ps)
    out_a = _sum(_f(_fresh(*_leaf(inv, "acout", "current"))), _f(_fresh(*_leaf(inv, "acout2", "current"))))
    out_w = _sum(_f(_fresh(*_leaf(inv, "acout", "power"))), _f(_fresh(*_leaf(inv, "acout2", "power"))))
    stage = _stage(_fresh(*_leaf(q, "chargingMode")))
    nxt = QNEXT.get(mode, 3) if mode is not None else None
    qd = {"label": "Quattro", "mode": mode, "state": QMODES.get(mode, "--") if mode is not None else "--",
          "stage": stage, "dc_charge_a": round(dc_a, 1) if dc_a is not None and dc_a > 0 else None,
          "ac_out_a": out_a, "ac_out_w": None if out_w is None else round(out_w), "ac_input": ac_in,
          "next": nxt, "next_label": QMODES.get(nxt) if nxt else None, "can": mode is not None}
    if mode is None:
        qd["why"] = "Quattro mode not available"
    elif nxt == 2 and ac_in is not False:
        qd["can"] = False
        qd["why"] = ("Inverter only is blocked while AC input is connected (generator or shore)" if ac_in
                     else "Inverter only is blocked: AC input can't be ruled out")
    out["quattro"] = qd
    for key, (vid, lab) in PHOENIX.items():
        c = raw.get("p" + vid) or {}
        mv, age = _leaf(c, "modeNumber")
        online = age is not None and age <= FRESH_S
        m = _f(mv) if online else None
        m = int(m) if m is not None else None
        a = _f(_fresh(*_leaf(c, "current")))
        v = _f(_fresh(*_leaf(c, "voltage")))
        on = m == 1
        dd = {"label": lab, "ve_id": vid, "online": online, "mode": m,
              "state": ("On" if m == 1 else "Off" if m == 0 else "--") if online else "Offline",
              "stage": _stage(_fresh(*_leaf(c, "chargingMode"))) if online else None,
              "a": round(a, 1) if on and a is not None and a > 1 else None,
              "w": round(a * v) if on and a is not None and a > 1 and v is not None else None,
              "next": (0 if m == 1 else 1) if m in (0, 1) else None, "can": online and m in (0, 1)}
        dd["next_label"] = {0: "Off", 1: "On"}.get(dd["next"])
        if not online:
            dd["why"] = "Charger offline (it only reports while it has AC power)"
        elif m not in (0, 1):
            dd["why"] = "Charger mode not On or Off"
        out[key] = dd
    o = raw.get("orion") or {}
    om = _f(_fresh(*_leaf(o, "modeNumber")))
    om = int(om) if om is not None else None
    oa = _f(_fresh(*_leaf(o, "current")))
    ov = _f(_fresh(*_leaf(o, "voltage")))
    opw = _f(_fresh(*_leaf(o, "power")))
    oon = om == 1
    prod = oon and oa is not None and oa > 1
    out["orion"] = {"label": "Orion", "mode": om, "state": {1: "On", 4: "Off"}.get(om, "--"),
                    "stage": _stage(_fresh(*_leaf(o, "chargingMode"))),
                    "a": round(oa, 1) if prod else None,
                    "w": (round(opw) if prod and opw is not None and opw > 0 else (round(oa * ov) if prod and ov is not None else None)),
                    "next": {1: 4, 4: 1}.get(om), "can": om in (1, 4)}
    out["orion"]["next_label"] = {1: "On", 4: "Off"}.get(out["orion"]["next"])
    if om not in (1, 4):
        out["orion"]["why"] = "Orion mode not available"
    alt = raw.get("alt") or {}
    for k, i in (("alt_port_a", "0"), ("alt_stbd_a", "1")):
        a = _f(_fresh(*_leaf(alt, i, "current")))
        out[k] = round(a, 1) if a is not None and a > 1 else None
    return out


_refresh = {"running": False}


def _bg_refresh():
    try:
        s = status()
        with _lock:
            _cache["t"] = time.time()
            _cache["data"] = s
    except Exception:
        pass
    finally:
        with _lock:
            _refresh["running"] = False


def cached_status():
    # Stall fix, Dec 16, 2026: never make a GET wait on Signal K; serve the last status and refresh it in the background.
    start = False
    with _lock:
        d = _cache["data"]
        if d is not None and time.time() - _cache["t"] < 3:
            return d
        if d is not None and not _refresh["running"]:
            _refresh["running"] = start = True
    if d is not None:
        if start:
            threading.Thread(target=_bg_refresh, name="power-ctl-refresh", daemon=True).start()
        return d
    s = status()
    with _lock:
        _cache["t"] = time.time()
        _cache["data"] = s
    return s


def _confirm_text(dev, s, target=None):
    d = s[dev]
    if dev == "quattro":
        tgt = d["next"] if target is None else target
        t = "Switch the Quattros from %s to %s?" % (d["state"], QMODES.get(tgt))
        if tgt == 1:
            t += "\n\nCharger only: no AC output on battery; AC loads run only on generator or shore power."
        if tgt == 2:
            t += "\n\nInverter only: the Quattros will not charge, even if the generator starts."
        if tgt == 4:
            t += "\n\nSwitching Off cuts the AC outlets unless the generator or shore power is on."
        return t
    return "Turn the %s %s?" % (LABELS[dev], d["next_label"])


def _quattro_explicit(target, body, who, s, d, dry, sleep):
    """Quattro mode chosen from the four-mode list (Dec 16, 2026)."""
    if body.get("preview"):
        why = _q_block(d, target)
        if why:
            _log("%s quattro preview refused request=%s: %s" % (who, QMODES[target], why))
            return 409, {"error": why, "status": s}
        if target == d.get("mode"):
            return 200, {"ok": True, "noop": True, "target": target, "target_label": QMODES[target]}
        return 200, {"ok": True, "confirm": _confirm_text("quattro", s, target), "target": target, "target_label": QMODES[target]}
    if not body.get("confirm"):
        return 400, {"error": "confirm required"}
    why = _q_block(d, target)
    if why:
        _log("%s quattro REFUSED request=%s: %s" % (who, QMODES[target], why))
        return 409, {"error": why, "status": s}
    req = QMODES[target]
    before = d["state"]
    if target == d.get("mode"):
        _log("%s quattro request=%s (from %s) no change, nothing sent" % (who, req, before))
        return 200, {"ok": True, "noop": True, "message": "The Quattro is already %s." % req}
    if dry:
        _log("%s quattro DRY RUN request=%s (from %s) nothing sent" % (who, req, before))
        return 200, {"ok": True, "dry_run": True, "message": "Dry run: would switch the Quattro to %s." % req}
    path = "electrical/chargers/276/modeNumber"
    try:
        code, resp = _sk_put(path, target)
        ok = code is not None and 200 <= code < 300
        sent = "SK PUT %s=%d -> HTTP %s %s" % (path, target, code, resp)
    except Exception as e:
        _log("%s quattro request=%s (from %s) SEND ERROR %s" % (who, req, before, type(e).__name__))
        return 502, {"error": "Not sent: %s" % type(e).__name__}
    if not ok:
        _log("%s quattro request=%s (from %s) FAILED %s" % (who, req, before, sent))
        return 502, {"error": "The Quattro did not accept the command."}
    rb = _readback("quattro", target, sleep=sleep)
    good = rb == target
    _log("%s quattro request=%s (from %s) %s readback=%s %s" % (who, req, before, sent, _state_name("quattro", rb), "OK" if good else "MISMATCH"))
    with _lock:
        _cache["data"] = None
    msg = ("Quattro now reads %s." % _state_name("quattro", rb)) if good else \
          ("Sent, but the Quattro reads %s after 5 s (asked for %s)." % (_state_name("quattro", rb), req))
    return (200 if good else 502), {"ok": good, "message": msg, "readback": rb, "readback_label": _state_name("quattro", rb),
                                    **({} if good else {"error": msg})}


def _readback(dev, target, sleep=time.sleep, deadline_s=READBACK_S):
    t0 = time.time()
    last = None
    while True:
        try:
            if dev == "orion":
                last = _mb_read(ORION_UNIT, ORION_REG)
            else:
                path = {"quattro": "electrical/chargers/276", "phoenix_port": "electrical/chargers/291",
                        "phoenix_stbd": "electrical/chargers/290"}[dev]
                v, age = _leaf(_sk_get(path), "modeNumber")
                last = int(_f(v)) if _f(v) is not None else None
        except Exception:
            pass
        if last == target or time.time() - t0 >= deadline_s:
            return last
        sleep(0.5)


def _state_name(dev, m):
    if m is None:
        return "unknown"
    if dev == "quattro":
        return QMODES.get(m, str(m))
    if dev == "orion":
        return {1: "On", 4: "Off"}.get(m, str(m))
    return {0: "Off", 1: "On"}.get(m, str(m))


def _qtarget(body):
    """Explicit Quattro target from the mode list, or None when not given. Returns (target, error)."""
    if "target" not in body or body.get("target") is None:
        return None, None
    t = body.get("target")
    if isinstance(t, bool):
        return None, "bad target"
    try:
        f = float(t)
        t = int(f)
    except Exception:
        return None, "bad target"
    if f != t or t not in (1, 2, 3, 4):
        return None, "bad target"
    return t, None


def _q_block(d, target):
    """Why this Quattro target cannot be sent now, or None. Inverter only is refused while AC input is present
    or cannot be ruled out (same rule as before)."""
    if d.get("mode") is None:
        return d.get("why") or "Quattro mode not available"
    if target == 2 and d.get("ac_input") is not False:
        return ("Inverter only is blocked while AC input is connected (generator or shore)" if d.get("ac_input")
                else "Inverter only is blocked: AC input can't be ruled out")
    return None


def handle(dev, body, who, sleep=time.sleep):
    if dev not in LABELS:
        return 404, {"error": "not found"}
    dry = bool(body.get("dry_run")) or os.environ.get("BOAT_POWER_DRYRUN") == "1"
    with _lock:
        _cache["data"] = None
    s = status()
    d = s[dev]
    if dev == "quattro":
        qt, qerr = _qtarget(body)
        if qerr:
            _log("%s quattro REFUSED request=%r: bad target" % (who, body.get("target")))
            return 400, {"error": "bad target"}
        if qt is not None:
            return _quattro_explicit(qt, body, who, s, d, dry, sleep)
    if body.get("preview"):
        if not d.get("can"):
            _log("%s %s preview refused: %s" % (who, dev, d.get("why")))
            return 409, {"error": d.get("why") or "not available", "status": s}
        return 200, {"ok": True, "confirm": _confirm_text(dev, s), "target": d["next"], "target_label": d["next_label"]}
    if not body.get("confirm"):
        return 400, {"error": "confirm required"}
    target = body.get("target")
    if not d.get("can"):
        _log("%s %s REFUSED request=%s: %s" % (who, dev, target, d.get("why")))
        return 409, {"error": d.get("why") or "not available", "status": s}
    if target != d["next"]:
        _log("%s %s REFUSED request=%s: state changed (now %s, next %s)" % (who, dev, target, d["state"], d["next_label"]))
        return 409, {"error": "The %s changed to %s; tap again." % (LABELS[dev], d["state"]), "status": s}
    if dev == "quattro" and target not in (1, 2, 3):
        return 400, {"error": "bad target"}
    if dev.startswith("phoenix") and target not in (0, 1):
        return 400, {"error": "bad target"}
    if dev == "orion" and target not in (1, 4):
        return 400, {"error": "bad target"}
    req = _state_name(dev, target)
    before = d["state"]
    if dry:
        _log("%s %s DRY RUN request=%s (from %s) nothing sent" % (who, dev, req, before))
        return 200, {"ok": True, "dry_run": True, "message": "Dry run: would switch the %s to %s." % (LABELS[dev], req)}
    try:
        if dev == "orion":
            cur = _mb_read(ORION_UNIT, ORION_REG)
            if cur not in (1, 4):
                _log("%s %s REFUSED request=%s: register 4807 reads %s" % (who, dev, req, cur))
                return 409, {"error": "Orion mode reads %s, not On or Off; not sent." % cur}
            ok = _mb_write(ORION_UNIT, ORION_REG, target)
            sent = "modbus unit 239 reg 4807=%d echo=%s" % (target, ok)
        else:
            path = {"quattro": "electrical/chargers/276/modeNumber", "phoenix_port": "electrical/chargers/291/modeNumber",
                    "phoenix_stbd": "electrical/chargers/290/modeNumber"}[dev]
            code, resp = _sk_put(path, target)
            ok = code is not None and 200 <= code < 300
            sent = "SK PUT %s=%d -> HTTP %s %s" % (path, target, code, resp)
    except Exception as e:
        _log("%s %s request=%s (from %s) SEND ERROR %s" % (who, dev, req, before, type(e).__name__))
        return 502, {"error": "Not sent: %s" % type(e).__name__}
    if not ok:
        _log("%s %s request=%s (from %s) FAILED %s" % (who, dev, req, before, sent))
        return 502, {"error": "The %s did not accept the command." % LABELS[dev]}
    rb = _readback(dev, target, sleep=sleep)
    good = rb == target
    _log("%s %s request=%s (from %s) %s readback=%s %s" % (who, dev, req, before, sent, _state_name(dev, rb), "OK" if good else "MISMATCH"))
    with _lock:
        _cache["data"] = None
    msg = ("%s now reads %s." % (LABELS[dev], _state_name(dev, rb))) if good else \
          ("Sent, but the %s reads %s after 5 s (asked for %s)." % (LABELS[dev], _state_name(dev, rb), req))
    return (200 if good else 502), {"ok": good, "message": msg, "readback": rb, "readback_label": _state_name(dev, rb),
                                    **({} if good else {"error": msg})}
