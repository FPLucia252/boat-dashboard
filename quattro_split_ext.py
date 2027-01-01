"""Per-Quattro (Port = L1 / Devices/0, Starboard = L2 / Devices/1) live telemetry for the Power tab
Generator card. Read-only: subscribes to the Cerbo GX local MQTT broker (cerbo.local:1883, N/ topics,
keepalive request only) and never publishes any write/control topic.

"Split the Quattros into port/starboard and add their individual data here".
The VE.Bus service only reports combined DC current, so each unit's DC charge amps are estimated by
splitting the combined current in proportion to each leg's charging power (AC in - AC out).

A lightweight sampler thread records per-unit values every 10 s while the Quattros are charging into
state/quattro_split_log.jsonl, so later generator runs get Port / Starboard run sparklines.
~/power/sk-power-logger.py is not touched.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import json, os, socket, struct, threading, time
from datetime import datetime, timezone

CERBO = _boat_config.get("BOAT_CERBO_HOST")
MQTT_PORT = 1883
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "state", "quattro_split_log.jsonl")
TTL = 6.0
SAMPLE_S = 5.0

_lock = threading.Lock()
_cache = {"t": 0.0, "data": None}
_portal = {"id": None}
_sampler = {"started": False, "last_trim": 0.0}


def _rem(n):
    b = b""
    while True:
        d = n % 128
        n //= 128
        b += bytes([d | (0x80 if n else 0)])
        if not n:
            return b


def _pkt(t, body):
    return bytes([t]) + _rem(len(body)) + body


def _mqtt_read(timeout=2.5, settle=0.7):
    """Return {topic_suffix: value} for N/<portal>/vebus/276/# (read-only)."""
    s = socket.create_connection((CERBO, MQTT_PORT), timeout=timeout)
    try:
        s.settimeout(timeout)
        cid = ("boat-app-q%d" % (os.getpid() % 10000)).encode()
        s.sendall(_pkt(0x10, b"\x00\x04MQTT\x04\x02\x00\x1e" + struct.pack(">H", len(cid)) + cid))
        topic = b"N/#" if not _portal["id"] else ("N/%s/vebus/276/#" % _portal["id"]).encode()
        s.sendall(_pkt(0x82, struct.pack(">H", 1) + struct.pack(">H", len(topic)) + topic + b"\x00"))
        buf = b""
        out = {}
        sent_keep = False
        deadline = time.time() + timeout + 2.0
        quiet_until = None
        while time.time() < deadline:
            if _portal["id"] and not sent_keep:
                kt = ("R/%s/keepalive" % _portal["id"]).encode()
                s.sendall(_pkt(0x30, struct.pack(">H", len(kt)) + kt))
                sent_keep = True
            try:
                chunk = s.recv(262144)
                if not chunk:
                    break
                buf += chunk
            except socket.timeout:
                pass
            while len(buf) >= 2:
                i, mult, n, ok = 1, 1, 0, True
                while True:
                    if i >= len(buf):
                        ok = False
                        break
                    b = buf[i]
                    i += 1
                    n += (b & 127) * mult
                    mult *= 128
                    if not b & 128:
                        break
                if not ok or len(buf) < i + n:
                    break
                typ = buf[0] >> 4
                qos = (buf[0] >> 1) & 3
                body = buf[i:i + n]
                buf = buf[i + n:]
                if typ != 3:
                    continue
                tl = struct.unpack(">H", body[:2])[0]
                tp = body[2:2 + tl].decode(errors="replace")
                pl = body[2 + tl + (2 if qos else 0):]
                parts = tp.split("/", 2)
                if len(parts) < 3:
                    continue
                if parts[2] == "system/0/Serial" and not _portal["id"]:
                    _portal["id"] = parts[1]
                if parts[2].startswith("vebus/276/"):
                    try:
                        out[parts[2][len("vebus/276/"):]] = json.loads(pl.decode()).get("value")
                    except Exception:
                        out[parts[2][len("vebus/276/"):]] = None
                    quiet_until = time.time() + settle
            if quiet_until and time.time() > quiet_until and "Mode" in out:
                break
        return out
    finally:
        try:
            s.close()
        except Exception:
            pass


def _num(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return f if f == f else None
    except Exception:
        return None


def _r(v, d=1):
    return None if v is None else round(v, d)


MODES = {1: "charger only", 2: "inverter only", 3: "on", 4: "off"}


def _build(raw):
    g = lambda k: _num(raw.get(k))
    mode = raw.get("Mode")
    port = {
        "label": "Port (L1)", "serial": raw.get("Devices/0/SerialNumber"),
        "ac_in_v": _r(g("Ac/ActiveIn/L1/V")), "ac_in_a": _r(g("Ac/ActiveIn/L1/I")), "ac_in_w": _r(g("Ac/ActiveIn/L1/P"), 0),
        "ac_out_v": _r(g("Ac/Out/L1/V")), "ac_out_a": _r(g("Ac/Out/L1/I")), "ac_out_w": _r(g("Ac/Out/L1/P"), 0),
        "dc_term_v": _r(g("Devices/0/Diagnostics/UBatTerminal"), 2),
        "dc_ripple_v": _r(g("Devices/0/Diagnostics/UBatRipple"), 2),
        "dc_sense_v": _r(g("Devices/0/Diagnostics/UBatVSense"), 2),
    }
    stbd = {
        "label": "Starboard (L2)", "serial": raw.get("Devices/1/SerialNumber"),
        "ac_in_v": _r(g("Ac/ActiveIn/L2/V")), "ac_in_a": _r(g("Ac/ActiveIn/L2/I")), "ac_in_w": _r(g("Ac/ActiveIn/L2/P"), 0),
        "ac_out_v": _r(g("Ac/Out/L2/V")), "ac_out_a": _r(g("Ac/Out/L2/I")), "ac_out_w": _r(g("Ac/Out/L2/P"), 0),
        "dc_term_v": _r(g("Devices/1/Diagnostics/UBatTerminal"), 2),
        "dc_ripple_v": _r(g("Devices/1/Diagnostics/UBatRipple"), 2),
    }
    dc_a, dc_v = g("Dc/0/Current"), g("Dc/0/Voltage")
    for u in (port, stbd):
        u["est_chg_w"], u["est_dc_a"] = None, None
    if port["ac_in_w"] is not None:
        port["est_chg_w"] = round(max(0.0, port["ac_in_w"] - (port["ac_out_w"] or 0.0)))
    if stbd["ac_in_w"] is not None:
        stbd["est_chg_w"] = round(max(0.0, stbd["ac_in_w"] - max(0.0, stbd["ac_out_w"] or 0.0)))
    charging = dc_a is not None and dc_a > 1.0
    if charging and port["est_chg_w"] is not None and stbd["est_chg_w"] is not None:
        tot = port["est_chg_w"] + stbd["est_chg_w"]
        if tot > 50:
            port["est_dc_a"] = round(dc_a * port["est_chg_w"] / tot, 1)
            stbd["est_dc_a"] = round(dc_a * stbd["est_chg_w"] / tot, 1)
    elif dc_a is not None and not charging:
        port["est_dc_a"] = stbd["est_dc_a"] = 0.0 if abs(dc_a) <= 1.0 else None
    live = any(u.get(k) is not None for u in (port, stbd) for k in ("ac_in_v", "ac_out_v", "dc_term_v"))
    return {
        "port": port, "stbd": stbd,
        "combined_dc_a": _r(dc_a), "combined_dc_v": _r(dc_v, 2),
        "charging": charging,
        "mode": MODES.get(mode, mode), "mode_number": mode,
        "live": live,
        "source": "Cerbo GX MQTT vebus/276 (L1/L2 + Devices/0,1 diagnostics)",
        "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _empty(err):
    keys_p = ["ac_in_v", "ac_in_a", "ac_in_w", "ac_out_v", "ac_out_a", "ac_out_w", "dc_term_v", "dc_ripple_v", "dc_sense_v", "est_chg_w", "est_dc_a"]
    port = {"label": "Port (L1)"}
    stbd = {"label": "Starboard (L2)"}
    for k in keys_p:
        port[k] = None
        if k != "dc_sense_v":
            stbd[k] = None
    return {"port": port, "stbd": stbd, "combined_dc_a": None, "combined_dc_v": None, "charging": False,
            "mode": None, "live": False, "source": "unavailable", "error": err,
            "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def _refresh():
    try:
        raw = _mqtt_read()
        data = _build(raw) if raw else _empty("no VE.Bus data from Cerbo")
    except Exception as e:
        data = _empty(type(e).__name__)
    data["_mono"] = time.time()
    with _lock:
        _cache["t"] = time.time()
        _cache["data"] = data
    return data


def _public(d):
    out = {k: v for k, v in d.items() if k != "_mono"}
    out["age_s"] = round(time.time() - d.get("_mono", time.time()), 1)
    return out


def quattros(max_age=TTL):
    """Non-blocking: returns the latest cached reading (the sampler refreshes it every SAMPLE_S)."""
    _start_sampler()
    with _lock:
        d = _cache["data"]
    if d is None:
        # first request right after start: wait briefly for the sampler's first read
        t_end = time.time() + 3.0
        while d is None and time.time() < t_end:
            time.sleep(0.1)
            with _lock:
                d = _cache["data"]
    if d is None:
        return _empty("waiting for first Cerbo read")
    return _public(d)


def _sample_once():
    with _lock:
        q = _cache["data"]
    if not q:
        return
    if not q.get("charging"):
        return
    p, s = q["port"], q["stbd"]
    rec = {"t": int(time.time() * 1000), "dc": q.get("combined_dc_a"),
           "p": p.get("est_dc_a"), "s": s.get("est_dc_a"),
           "piw": p.get("ac_in_w"), "pow": p.get("ac_out_w"), "ptv": p.get("dc_term_v"),
           "siw": s.get("ac_in_w"), "sow": s.get("ac_out_w"), "stv": s.get("dc_term_v")}
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    if time.time() - _sampler["last_trim"] > 86400:
        _sampler["last_trim"] = time.time()
        _trim()


def _trim(keep_days=45):
    try:
        if not os.path.exists(LOG) or os.path.getsize(LOG) < 2_000_000:
            return
        cut = (time.time() - keep_days * 86400) * 1000
        with open(LOG) as fh:
            lines = [ln for ln in fh if _line_t(ln) >= cut]
        tmp = LOG + ".trim"
        with open(tmp, "w") as fh:
            fh.writelines(lines)
        os.replace(tmp, LOG)
    except Exception:
        pass


def _line_t(ln):
    try:
        return json.loads(ln).get("t", 0)
    except Exception:
        return 0


def _sampler_loop():
    while True:
        try:
            _refresh()
            _sample_once()
        except Exception:
            pass
        time.sleep(SAMPLE_S)


def _start_sampler():
    with _lock:
        if _sampler["started"]:
            return
        _sampler["started"] = True
    threading.Thread(target=_sampler_loop, name="quattro-split-sampler", daemon=True).start()


def _down(pts, n=120):
    if len(pts) <= n:
        return pts
    step = len(pts) / float(n)
    out = [pts[int(i * step)] for i in range(n)]
    if out[-1] is not pts[-1]:
        out.append(pts[-1])
    return out


def run_split_series(start_ms, end_ms=None):
    """Port / Starboard estimated DC charge amps between start_ms and end_ms from the app-side log."""
    if not start_ms or not os.path.exists(LOG):
        return None
    end_ms = end_ms or int(time.time() * 1000)
    P, S = [], []
    try:
        size = os.path.getsize(LOG)
        with open(LOG, "rb") as fh:
            if size > 3_000_000:
                fh.seek(size - 3_000_000)
                fh.readline()
            for raw in fh:
                try:
                    r = json.loads(raw)
                except Exception:
                    continue
                t = r.get("t")
                if not isinstance(t, (int, float)) or t < start_ms - 60000 or t > end_ms + 60000:
                    continue
                if r.get("p") is not None:
                    P.append([int(t), round(float(r["p"]), 1)])
                if r.get("s") is not None:
                    S.append([int(t), round(float(r["s"]), 1)])
    except Exception:
        return None
    if len(P) < 2 and len(S) < 2:
        return None
    out = {"series": {}, "stats": {}}
    for key, pts in (("quattro_port", P), ("quattro_stbd", S)):
        if len(pts) < 2:
            continue
        vals = [p[1] for p in pts]
        out["series"][key] = _down(pts)
        out["stats"][key] = {"first": pts[0][1], "first_ms": pts[0][0], "last": pts[-1][1], "last_ms": pts[-1][0],
                             "min": min(vals), "max": max(vals), "n_raw": len(pts)}
    return out if out["series"] else None
