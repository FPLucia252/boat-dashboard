"""Read-only GNSS details for the Home GPS details panel.
Reads Signal K navigation/gnss, preferring the Garmin source N2K-can0.3 per field. Cached 15 s."""
import json, math, threading, time, urllib.request

SK_GNSS = "http://localhost:3000/signalk/v1/api/vessels/self/navigation/gnss"
SRC = "N2K-can0.3"
TTL = 15
_lock = threading.Lock()
_cache = {"t": 0, "data": None}


def _field(d, key):
    o = d.get(key)
    if not isinstance(o, dict):
        return None, None
    vals = o.get("values") or {}
    if SRC in vals and isinstance(vals[SRC], dict):
        return vals[SRC].get("value"), vals[SRC].get("timestamp")
    return o.get("value"), o.get("timestamp")


def _deg(v):
    try:
        return round(math.degrees(float(v)), 1)
    except Exception:
        return None


def _build():
    with urllib.request.urlopen(SK_GNSS, timeout=5) as r:
        d = json.load(r)
    out = {}
    for k in ("horizontalDilution", "positionDilution", "satellites", "methodQuality", "type"):
        v, t = _field(d, k)
        out[k] = v
        out[k + "_ts"] = t
    siv, ts = _field(d, "satellitesInView")
    sats = []
    if isinstance(siv, dict):
        for s in siv.get("satellites") or []:
            sats.append({"prn": s.get("id"), "elev_deg": _deg(s.get("elevation")), "az_deg": _deg(s.get("azimuth")),
                         "snr": None if s.get("SNR") is None else round(float(s.get("SNR")), 1)})
        out["in_view_count"] = siv.get("count", len(sats))
    else:
        out["in_view_count"] = None
    out["in_view"] = sats
    out["in_view_ts"] = ts
    out["source"] = SRC
    return out


def _refresh_gnss():
    try:
        data = _build()
        data["ok"] = True
    except Exception as ex:
        data = {"ok": False, "error": type(ex).__name__}
    now = time.time()
    data["fetched"] = now
    with _lock:
        _cache["t"] = now
        _cache["data"] = data
        _cache["busy"] = False
    return data


def gnss():
    now = time.time()
    with _lock:
        d = _cache["data"]
        if d is not None:
            if now - _cache["t"] >= TTL and not _cache.get("busy"):
                _cache["busy"] = True
                threading.Thread(target=_refresh_gnss, daemon=True, name="gnss-refresh").start()
            return d
    return _refresh_gnss()
