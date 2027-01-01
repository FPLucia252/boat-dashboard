"""AIS navigation.state and anchor-watch status for the Anchor map.

- 8:22 PM: navigation.state per MMSI from Signal K /vessels, cached 30 s (motion trails).
- 8:37 PM (fix 25): anchor-watch status per AIS boat, and last-known positions of targets Signal K or the
  6 h / 0.5 nm anchor-view list no longer carries, kept up to 24 h within 3 nm, read from ~/ais-log
  (the log is the seed; re-read incrementally, cached 60 s).

Adds to each anchor-view AIS boat:
  state        navigation.state (or None)
  watch        "anchored" | "moored" | "likely" | None
  stale        True if last seen more than 10 min ago
  last_seen    epoch seconds of the latest fix
"""
import csv, gzip, json, math, os, threading, time, urllib.request
from datetime import datetime, timezone, timedelta

SK_ALL = "http://localhost:3000/signalk/v1/api/vessels"
SK_SELF = "http://localhost:3000/signalk/v1/api/vessels/self/mmsi"
H = os.path.expanduser("~")
TTL = 30
LOG_TTL = 60
KEEP_S = 24 * 3600
RANGE_FT = 3 * 6076.12
STALE_S = 600
LIKELY_S = 600
LIKELY_SOG = 0.5
_lock = threading.Lock()
_cache = {"t": 0, "data": {}}
_log = {"t": 0, "boats": {}}
_self = {"mmsi": None}


_states_busy = threading.Lock()
_log_busy = threading.Lock()


def states():
    # one Signal K /vessels read at a time; others get the last result (hang fix, Dec 16, 2026)
    if time.time() - _cache["t"] < TTL or not _states_busy.acquire(blocking=False):
        return _cache["data"]
    try:
        return _states_read()
    finally:
        _states_busy.release()


def _states_read():
    now = time.time()
    with _lock:
        if now - _cache["t"] < TTL:
            return _cache["data"]
    out = {}
    try:
        with urllib.request.urlopen(SK_ALL, timeout=5) as r:
            d = json.load(r)
        for k, v in d.items():
            if not isinstance(v, dict):
                continue
            m = v.get("mmsi") or (k.rsplit(":", 1)[-1] if "mmsi:" in k else None)
            st = ((v.get("navigation") or {}).get("state") or {}).get("value")
            if m and st is not None:
                out[str(m)] = st
    except Exception:
        with _lock:
            return _cache["data"]
    with _lock:
        _cache["t"] = now
        _cache["data"] = out
    return out


def _self_mmsi():
    if _self["mmsi"]:
        return _self["mmsi"]
    try:
        with urllib.request.urlopen(SK_SELF, timeout=5) as r:
            v = json.load(r)
        v = v.get("value") if isinstance(v, dict) else v
        _self["mmsi"] = str(v) if v else None
    except Exception:
        pass
    return _self["mmsi"]


def _open(p):
    return gzip.open(p, "rt") if p.endswith(".gz") else open(p)


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _f(x):
    try:
        return float(x)
    except Exception:
        return None


def log_boats(alat, alon):
    # one AIS-log read at a time; others get the last result (hang fix, Dec 16, 2026)
    if time.time() - _log["t"] < LOG_TTL or not _log_busy.acquire(blocking=False):
        return _log["boats"]
    try:
        return _log_boats_read(alat, alon)
    finally:
        _log_busy.release()


def _log_boats_read(alat, alon):
    """{mmsi: {name, pts:[[t, lat, lon, hdg, sog, nav_status]...]}} for the last 24 h within 3 nm of the anchor."""
    now = time.time()
    with _lock:
        if now - _log["t"] < LOG_TTL:
            return _log["boats"]
    start = now - KEEP_S
    days = sorted({datetime.fromtimestamp(start, timezone.utc).strftime("%Y-%m-%d"),
                   datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")})
    boats = {}
    ft = 111320 * 3.280839895
    for d in days:
        for p in (H + "/ais-log/" + d + ".csv", H + "/ais-log/" + d + ".csv.gz"):
            if not os.path.exists(p):
                continue
            try:
                with _open(p) as fh:
                    for r in csv.DictReader(fh):
                        t = _ts(r.get("utc") or "")
                        if t is None or t < start:
                            continue
                        lat, lon = _f(r.get("lat")), _f(r.get("lon"))
                        m = r.get("mmsi")
                        if lat is None or lon is None or not m:
                            continue
                        n = (lat - alat) * ft
                        e = (lon - alon) * ft * math.cos(math.radians(alat))
                        if math.hypot(n, e) > RANGE_FT:
                            continue
                        b = boats.setdefault(m, {"name": r.get("name") or None, "pts": [], "_k": None})
                        if r.get("name"):
                            b["name"] = r.get("name")
                        hdg = _f(r.get("heading_true_deg"))
                        if hdg is None:
                            hdg = _f(r.get("cog_true_deg"))
                        pt = [int(t), round(n, 1), round(e, 1), None if hdg is None else round(hdg), _f(r.get("sog_kn")),
                              (r.get("nav_status") or "").strip().lower() or None]
                        k = int(t // 60)
                        if k == b["_k"] and b["pts"]:
                            b["pts"][-1] = pt
                        else:
                            b["pts"].append(pt)
                            b["_k"] = k
            except Exception:
                continue
    with _lock:
        _log["t"] = now
        _log["boats"] = boats
    return boats


def _slow_for(pts, last_t):
    """True if SOG stayed under 0.5 kn for at least 10 min ending at last_t. AIS log rows can be several
    minutes apart (Class B), so look back up to 20 min for a fix at least 8 min before last_t."""
    win = [p for p in pts if last_t - 1200 <= p[0] <= last_t]
    if not win or win[0][0] > last_t - LIKELY_S + 120:
        return False
    sogs = [p[4] for p in win if p[4] is not None]
    return bool(sogs) and all(s < LIKELY_SOG for s in sogs)


def _classify(state, pts, last_t):
    s = (state or "").strip().lower()
    if s == "anchored":
        return "anchored"
    if s == "moored":
        return "moored"
    if s in ("", "default", "not defined", "undefined", "none"):
        # log nav_status can also carry anchored/moored
        ns = pts[-1][5] if pts and len(pts[-1]) > 5 else None
        if ns in ("anchored", "moored"):
            return ns
        if _slow_for(pts, last_t):
            return "likely"
    return None


def add_states(av):
    if not isinstance(av, dict) or not isinstance(av.get("ais"), list):
        return av
    st = states()
    out = dict(av)
    anc = av.get("anchor") or {}
    now = time.time()
    lb = {}
    if isinstance(anc.get("lat"), (int, float)) and isinstance(anc.get("lon"), (int, float)):
        try:
            lb = log_boats(anc["lat"], anc["lon"])
        except Exception:
            lb = {}
    me = _self_mmsi()
    boats, seen = [], set()
    for b in av["ais"]:
        if isinstance(b, dict):
            b = dict(b)
            m = str(b.get("mmsi"))
            seen.add(m)
            pts = b.get("pts") or []
            last_t = pts[-1][0] if pts else None
            lp = (lb.get(m) or {}).get("pts") or []
            b["state"] = st.get(m)
            if last_t is not None:
                b["last_seen"] = int(last_t)
                b["stale"] = (now - last_t) > STALE_S
                b["watch"] = _classify(b["state"], lp or [list(p) + [None] for p in pts], last_t)
        boats.append(b)
    # last-known positions of targets not in the anchor-view list (dropped by Signal K, older than 6 h, or 0.5-3 nm out)
    for m, b in lb.items():
        if m in seen or (me and m == me) or not b["pts"]:
            continue
        last_t = b["pts"][-1][0]
        state = st.get(m)
        boats.append({"mmsi": m, "name": b["name"] if b["name"] and b["name"] != m else None, "pts": [p[:5] for p in b["pts"][-60:]], "state": state,
                      "last_seen": int(last_t), "stale": (now - last_t) > STALE_S,
                      "watch": _classify(state, b["pts"], last_t), "extra": True})
    out["ais"] = boats
    return out
