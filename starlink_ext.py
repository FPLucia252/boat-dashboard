"""Starlink page data for the Boat dashboard app (live since Dec 16, 2026; the owner approved go-live 4:24 AM ET). Read-only.

Reads the Pi's starlink-logger files (~/starlink-log) and the router client log (~/starlink-clients.jsonl)
and returns JSON for /api/starlink. Never writes a file and never talks to the dish. The paused-device count comes
from a read-only wifi_get_config query to the router (run with ~/starlink-venv python, cached 5 min); only the count is kept.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import csv, glob, gzip, json, os, subprocess, threading, time
from datetime import datetime, timezone, timedelta

ET = timezone(timedelta(hours=-5))
LOG = os.environ.get("STARLINK_LOG_DIR", os.path.expanduser("~/starlink-log"))


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _f(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def _et_label(dt):
    t = dt.astimezone(ET)
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'} ET"


def _days(prefix, end):
    out = []
    for d in sorted({(end - timedelta(days=1)).strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")}):
        p = os.path.join(LOG, f"{prefix}{d}.csv")
        if os.path.exists(p):
            with open(p, newline="") as fh:
                out.extend(csv.DictReader(fh))
    return out


def _hist_files(now):
    out = []
    for d in sorted({(now - timedelta(days=1)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")}):
        p = os.path.join(LOG, f"hist-{d}.csv")
        if os.path.exists(p):
            out.append(p)
    return out


def _hist_stream(now):
    """Yield (utc string, drop, lat, power, down_bps, up_bps) for hist rows with a utc, in file order. Low memory."""
    for p in _hist_files(now):
        with open(p, newline="") as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None)
            if not hdr:
                continue
            ix = {k: hdr.index(k) for k in ("utc", "pop_ping_drop_rate", "pop_ping_latency_ms", "power_w", "downlink_bps", "uplink_bps") if k in hdr}
            if "utc" not in ix:
                continue
            n = len(hdr)
            for row in rd:
                if len(row) < n or not row[ix["utc"]]:
                    continue
                g = lambda k: _f(row[ix[k]]) if k in ix else None
                yield (row[ix["utc"]], g("pop_ping_drop_rate"), g("pop_ping_latency_ms"), g("power_w"), g("downlink_bps"), g("uplink_bps"))


def _downsample(rows, end, hours, bucket_s, cols):
    start = end - timedelta(hours=hours)
    buckets = {}
    for r in rows:
        t = _ts(r["utc"])
        if t < start or t > end:
            continue
        k = int((t - start).total_seconds() // bucket_s)
        buckets.setdefault(k, []).append(r)
    n = int(hours * 3600 // bucket_s)
    series = []
    for k in range(n):
        b = buckets.get(k)
        pt = {"t": (start + timedelta(seconds=k * bucket_s)).timestamp()}
        for name, fn in cols.items():
            vals = [fn(r) for r in b] if b else []
            vals = [v for v in vals if v is not None]
            pt[name] = round(sum(vals) / len(vals), 3) if vals else None
            if name in ("power", "down", "up") and vals:
                pt[name + "_max"] = round(max(vals), 3)
        series.append(pt)
    return series


def build():
    now = datetime.now(timezone.utc)
    status = _days("", now)
    status = [r for r in status if r.get("utc")]
    if not status:
        return {"ok": False, "error": "no status log"}
    last = status[-1]
    st_t = _ts(last["utc"])
    # Stream the 1-second history (two UTC days, ~120k rows) and keep only the last ~26 h as compact tuples,
    # so the app stays well inside its memory limit.
    hist = []
    cut = now - timedelta(hours=27)
    for h in _hist_stream(now):
        if _ts(h[0]) >= cut:
            hist.append(h)
    h_end = _ts(hist[-1][0]) if hist else st_t

    # uptime % over the last 24 h = 1 - mean ping drop rate (1-second history)
    w24 = [h for h in hist if _ts(h[0]) > h_end - timedelta(hours=24)]
    drops = [h[1] for h in w24 if h[1] is not None]
    uptime_pct = round(100 * (1 - sum(drops) / len(drops)), 2) if drops else None
    lat24 = [h[2] for h in w24 if h[2] is not None and h[2] >= 0]
    pw24 = [h[3] for h in w24 if h[3] is not None]

    # events, last row per (reason, start_ns)
    ev = {}
    for r in _days("events-", now):
        if r.get("start_ns"):
            ev[(r["reason"], r["start_ns"])] = r
    evs = []
    for r in ev.values():
        t = _ts(r["start_utc"])
        if t > st_t - timedelta(hours=24):
            evs.append({"start_utc": r["start_utc"], "t": t.timestamp(), "et": _et_label(t),
                        "dur_s": _f(r["dur_s"]), "reason": r["reason"], "severity": r["severity"]})
    evs.sort(key=lambda e: e["t"])

    outages = {}
    for r in _days("outages-", now):
        if r.get("start_gps_ns"):
            outages[r["start_gps_ns"]] = r
    o24 = [r for r in outages.values() if _ts(r["start_utc"]) > st_t - timedelta(hours=24)]

    obs = None
    maps = sorted(glob.glob(os.path.join(LOG, "obsmap", "*.json.gz")))
    if maps:
        with gzip.open(maps[-1], "rt") as fh:
            m = json.load(fh)
        snr = m["snr"]
        obs = {"utc": m["utc"], "et": _et_label(_ts(m["utc"])), "rows": m["rows"], "cols": m["cols"],
               "reference_frame": m.get("reference_frame"),
               "snr": [(-1 if v < 0 else round(v, 2)) for v in snr]}

    up_s = _f(last.get("uptime_s"))
    state = last.get("state") or ""
    latest_pw = None
    if hist:
        for h in reversed(hist[-60:]):
            if h[3] is not None:
                latest_pw = {"w": h[3], "utc": h[0], "et": _et_label(_ts(h[0]))}
                break
    return {
        "ok": True,
        "generated_utc": now.isoformat(),
        "status": {
            "utc": last["utc"], "et": _et_label(st_t), "age_s": round((now - st_t).total_seconds()),
            "state": state, "online": state == "CONNECTED",
            "outage_cause": last.get("outage_cause") or None,
            "latency_ms": _f(last.get("pop_ping_latency_ms")),
            "drop_rate": _f(last.get("pop_ping_drop_rate")),
            "down_bps": _f(last.get("downlink_bps")), "up_bps": _f(last.get("uplink_bps")),
            "fraction_obstructed": _f(last.get("fraction_obstructed")),
            "currently_obstructed": last.get("currently_obstructed") == "1",
            "time_obstructed": _f(last.get("time_obstructed")),
            "signal_quality": _f(last.get("signal_quality")),
            "alerts": [a for a in (last.get("alerts") or "").split(";") if a],
            "boresight_az_deg": _f(last.get("boresight_az_deg")),
            "boresight_el_deg": _f(last.get("boresight_el_deg")),
            "tilt_deg": _f(last.get("tilt_deg")),
            "attitude_uncertainty_deg": _f(last.get("attitude_uncertainty_deg")),
            "uptime_s": up_s,
        },
        "uptime_24h_pct": uptime_pct,
        "latency_24h_avg_ms": round(sum(lat24) / len(lat24), 1) if lat24 else None,
        "power": latest_pw,
        "power_24h": {"avg": round(sum(pw24) / len(pw24), 1), "min": min(pw24), "max": max(pw24)} if pw24 else None,
        "hist_end_utc": hist[-1][0] if hist else None,
        "hist_end_et": _et_label(h_end) if hist else None,
        "events_24h": evs,
        "outages_24h": {"count": len(o24), "dur_s": round(sum(_f(r["dur_s"]) or 0 for r in o24), 1)},
        "series_24h": _downsample([{"utc": h[0], "drop": h[1], "lat": h[2], "power": h[3],
                                   "down": None if h[4] is None else h[4] / 1e6,
                                   "up": None if h[5] is None else h[5] / 1e6} for h in hist], h_end, 24, 300, {
            "lat": lambda r: r["lat"] if (r["lat"] if r["lat"] is not None else -1) >= 0 else None,
            "drop": lambda r: r["drop"],
            "power": lambda r: r["power"],
            "down": lambda r: r["down"],
            "up": lambda r: r["up"],
        }),
        "obsmap": obs,
    }


# ---------------- Devices connected (live) ----------------
CLIENTS = os.environ.get("STARLINK_CLIENTS_LOG", os.path.expanduser("~/starlink-clients.jsonl"))
OUI_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "starlink_oui.json")
VENV_PY = os.path.expanduser("~/starlink-venv/bin/python")
_OUI = None
_PAUSED = {"t": 0.0, "n": None, "utc": None}
_PAUSED_LOCK = threading.Lock()
_BUILD_LOCK = threading.Lock()
_BUILD_CACHE = {"t": 0.0, "body": None}

# Labels as in the Starlink app / the mockup the owner saw.
_MAKER_FIX = {"5CC563": "FN-Link", "D83ADD": "Raspberry Pi", "AC416A": "Amazon"}

_PAUSED_QUERY = r"""
import json, grpc
from yagrc import reflector
with grpc.insecure_channel(_boat_config.get("BOAT_STARLINK_HOST") + ":9000") as ch:
    grpc.channel_ready_future(ch).result(timeout=6)
    rf = reflector.GrpcReflectionClient(); rf.load_protocols(ch, symbols=["SpaceX.API.Device.Device"])
    R = rf.message_class("SpaceX.API.Device.Request")
    stub = rf.service_stub_class("SpaceX.API.Device.Device")(ch)
    cfg = stub.Handle(R(wifi_get_config={}), timeout=8).wifi_get_config.wifi_config
    n = 0
    for cc in cfg.client_configs:
        if any(s.group_id == "_permanent" for s in cc.weekly_block_schedules):
            n += 1
    print(json.dumps({"paused": n}))
"""


def _paused_count():
    """Read-only router settings query (wifi_get_config), cached 5 min. Returns (count or None, utc iso or None)."""
    with _PAUSED_LOCK:
        if time.time() - _PAUSED["t"] < 300 and _PAUSED["n"] is not None:
            return _PAUSED["n"], _PAUSED["utc"]
        n = None
        try:
            if os.path.exists(VENV_PY):
                r = subprocess.run([VENV_PY, "-c", _PAUSED_QUERY], capture_output=True, timeout=20)
                if r.returncode == 0:
                    n = int(json.loads(r.stdout.decode().strip().splitlines()[-1])["paused"])
        except Exception:
            n = None
        if n is not None:
            _PAUSED.update(t=time.time(), n=n, utc=datetime.now(timezone.utc).isoformat())
            return n, _PAUSED["utc"]
        if _PAUSED["n"] is not None and time.time() - _PAUSED["t"] < 1800:
            return _PAUSED["n"], _PAUSED["utc"]
        _PAUSED["t"] = time.time() - 240  # retry in about a minute
        return None, None


def _tail_lines(path, nbytes=262144):
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - nbytes))
        data = fh.read()
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]
    return [l for l in lines if l.strip()]


def _oui():
    global _OUI
    if _OUI is None:
        try:
            with open(OUI_FILE, encoding="utf-8") as fh:
                _OUI = json.load(fh)
        except Exception:
            _OUI = {}
    return _OUI


def _is_apple_name(name):
    n = (name or "").lower()
    return any(k in n for k in ("iphone", "ipad", "macbook", "apple watch"))


def _maker(mac, name):
    m = (mac or "").upper().replace(":", "")
    if len(m) < 6:
        return ""
    try:
        local = bool(int(m[0:2], 16) & 0x02)
    except ValueError:
        local = False
    if local:
        # Private (locally administered) address: no vendor. Apple devices, as shown in the Starlink app.
        return "Apple" if _is_apple_name(name) else "Private address"
    if m[:6] in _MAKER_FIX:
        return _MAKER_FIX[m[:6]]
    return _oui().get(m[:6], "")


def _conn(c):
    ifn = (c.get("iface_name") or "").lower()
    if ifn.startswith("rax") or ifn.startswith("rai"):
        return "5 GHz", "wifi"
    if ifn.startswith("ra"):
        return "2.4 GHz", "wifi"
    if not ifn:
        return "Wired", "wired"
    if ifn.startswith("eth"):
        return "Wired", "wired"
    return ifn, "wifi"


def devices():
    now = datetime.now(timezone.utc)
    try:
        lines = _tail_lines(CLIENTS)
    except Exception:
        return {"ok": False, "error": "client log unavailable"}
    rec = None
    for l in reversed(lines):
        try:
            j = json.loads(l)
        except Exception:
            continue
        if "clients" in j and not j.get("error"):
            rec = j
            break
    if rec is None:
        return {"ok": False, "error": "no client reading"}
    t = _ts(rec["ts"])
    devs = []
    for c in rec.get("clients") or []:
        nm = (c.get("given_name") or "").strip() or (c.get("name") or "").strip() or "Unnamed device"
        conn, icon = _conn(c)
        devs.append({"name": nm, "maker": _maker(c.get("mac"), nm + " " + (c.get("name") or "")), "conn": conn, "icon": icon})
    paused, p_utc = _paused_count()
    return {"ok": True, "utc": rec["ts"], "et": _et_label(t), "age_s": round((now - t).total_seconds()),
            "router": "Main Router", "devices": devs, "count": len(devs),
            "paused": paused, "paused_utc": p_utc,
            "paused_et": _et_label(_ts(p_utc)) if p_utc else None}


def _build_body():
    try:
        out = build()
    except Exception as e:
        out = {"ok": False, "error": type(e).__name__}
    try:
        out["devices_connected"] = devices()
    except Exception as e:
        out["devices_connected"] = {"ok": False, "error": type(e).__name__}
    return json.dumps(out, separators=(",", ":")).encode()


_BUILD_BUSY = False


def _refresh_bg():
    global _BUILD_BUSY
    try:
        with _BUILD_LOCK:
            body = _build_body()
            _BUILD_CACHE.update(t=time.time(), body=body)
    finally:
        _BUILD_BUSY = False


def build_cached():
    # Stale-while-revalidate: once warmed, never block a request on gzip CSVs or subprocesses.
    global _BUILD_BUSY
    body = _BUILD_CACHE["body"]
    if body is not None:
        if time.time() - _BUILD_CACHE["t"] >= 10 and not _BUILD_BUSY:
            _BUILD_BUSY = True
            threading.Thread(target=_refresh_bg, daemon=True, name="starlink-refresh").start()
        return body
    with _BUILD_LOCK:
        if _BUILD_CACHE["body"] is not None:
            return _BUILD_CACHE["body"]
        body = _build_body()
        _BUILD_CACHE.update(t=time.time(), body=body)
        return body
