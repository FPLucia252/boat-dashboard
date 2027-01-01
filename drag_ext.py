"""Fix 26: live swing circle + dynamic drag sector for the Anchor map.

Ported from core.py drag_sector(): wind-from = (headingTrue + apparent wind
angle) mod 360, 1-min circular means over the last 2 h, centre = circular mean, span = 5th-95th percentile deviation,
min +/-20 deg. Measured wind only (no forecast on the Pi). Sector is drawn from our anchor toward the wind-from bearings.
Radius = max(2500 ft, farthest in-sector neighbour + 200).

Wind history: ~/helm-log CSVs (utc files, awa_deg, hdg_true_deg, tws_kn) seed the last 2 h on start and fill any gap;
a background thread samples Signal K every 5 s. Read only.
"""
import csv, glob, json, math, os, threading, time, urllib.request
from datetime import datetime, timezone

H = os.path.expanduser("~")
SK = "http://localhost:3000/signalk/v1/api/vessels/self/"
WIN_S = 2 * 3600
SECTOR_MIN_HALF = 20.0
RODE_FT = 105.0
DRAFT_FT, ROLLER_FT = 4.5, 4.0
MIN_RADIUS_FT = 2500.0
MAX_RADIUS_FT = 2500.0   # hard cap about 2,500 ft
STALE_S = 120

_lock = threading.Lock()
_live = []          # [(t, wind_from_deg, tws_kn)]
_log_cache = {"t": 0, "rows": []}
_started = False


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _sk(path):
    try:
        with urllib.request.urlopen(SK + path, timeout=4) as r:
            return json.load(r)
    except Exception:
        return None


def _sample():
    awa = _sk("environment/wind/angleApparent")
    hdg = _sk("navigation/headingTrue")
    if not isinstance(awa, dict) or not isinstance(hdg, dict):
        return
    a, h = _f(awa.get("value")), _f(hdg.get("value"))
    if a is None or h is None:
        return
    ta, th = _ts(awa.get("timestamp") or ""), _ts(hdg.get("timestamp") or "")
    now = time.time()
    if (ta and now - ta > STALE_S) or (th and now - th > STALE_S):
        return
    tws = _sk("environment/wind/speedOverGround")  # Dec 22, 2026: was speedTrue, which Signal K never has (404 every 5 s)
    v = _f(tws.get("value")) if isinstance(tws, dict) else None
    with _lock:
        _live.append((now, math.degrees(h + a) % 360, None if v is None else v * 1.943844))
        cut = now - WIN_S - 600
        while _live and _live[0][0] < cut:
            _live.pop(0)


def _loop():
    while True:
        try:
            _sample()
        except Exception:
            pass
        time.sleep(5)


def start():
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="drag-wind", daemon=True).start()


_lr_state = {}                 # path -> {"ino", "off", "ix", "rows"}
_lr_busy = threading.Lock()


def _lr_ix(hdr_line):
    hdr = next(csv.reader([hdr_line.decode("utf-8", "replace").rstrip("\r\n")]))
    return {c: i for i, c in enumerate(hdr)}


def _lr_seek(fh, lo, size, iu, target):
    """Byte offset of a line start at or before the first row with utc >= target (binary search)."""
    hi = size
    while hi - lo > 65536:
        mid = (lo + hi) // 2
        fh.seek(mid)
        fh.readline()
        ln = fh.readline()
        if not ln:
            hi = mid
            continue
        try:
            t = _ts(next(csv.reader([ln.decode("utf-8", "replace")]))[iu])
        except Exception:
            t = None
        if t is None:
            break
        if t < target:
            lo = mid
        else:
            hi = mid
    fh.seek(lo)
    if lo:
        fh.readline()
    return fh.tell()


def _lr_file(p, start_t):
    """New rows of one helm-log file since the last read (hang fix, Dec 16, 2026: incremental, not a full re-read)."""
    s = os.stat(p)
    st = _lr_state.get(p)
    if st is None or st["ino"] != s.st_ino or s.st_size < st["off"]:
        st = {"ino": s.st_ino, "off": 0, "ix": None, "rows": []}
        _lr_state[p] = st
    with open(p, "rb") as fh:
        if st["ix"] is None:
            hl = fh.readline()
            st["ix"] = _lr_ix(hl)
            iu = st["ix"].get("utc")
            st["off"] = _lr_seek(fh, fh.tell(), s.st_size, iu, start_t) if iu is not None else fh.tell()
        fh.seek(st["off"])
        data = fh.read()
    end = data.rfind(b"\n")
    if end < 0:
        return st
    chunk = data[:end + 1]
    st["off"] += len(chunk)
    ix = st["ix"]

    def g(r, c):
        i = ix.get(c)
        return r[i] if i is not None and i < len(r) else None
    for r in csv.reader(chunk.decode("utf-8", "replace").splitlines()):
        if not r or r[0] == "utc":
            continue
        t = _ts(g(r, "utc") or "")
        if t is None or t < start_t:
            continue
        a, h = _f(g(r, "awa_deg")), _f(g(r, "hdg_true_deg"))
        if a is None or h is None:
            continue
        if (_f(g(r, "awa_deg_age_s")) or 0) > 60 or (_f(g(r, "hdg_true_deg_age_s")) or 0) > 60:
            continue
        st["rows"].append((t, (h + a) % 360, _f(g(r, "tws_kn"))))
    return st


def _log_rows():
    now = time.time()
    if now - _log_cache["t"] < 60:
        return _log_cache["rows"]
    # one reader at a time; others keep using the last rows (hang fix, Dec 16, 2026)
    if not _lr_busy.acquire(blocking=False):
        return _log_cache["rows"]
    try:
        start_t = now - WIN_S - 600
        days = sorted({datetime.fromtimestamp(start_t, timezone.utc).strftime("%Y-%m-%d"),
                       datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")})
        paths = [H + "/helm-log/" + d + ".csv" for d in days]
        for p in list(_lr_state):
            if p not in paths:
                del _lr_state[p]
        rows = []
        for p in paths:
            if not os.path.exists(p):
                continue
            try:
                st = _lr_file(p, start_t)
            except Exception:
                st = _lr_state.get(p)
                if st is None:
                    continue
            st["rows"] = [x for x in st["rows"] if x[0] >= start_t]
            rows.extend(st["rows"])
        _log_cache["t"] = now
        _log_cache["rows"] = rows
        return rows
    finally:
        _lr_busy.release()


def _cdiff(a, b):
    return (a - b + 180) % 360 - 180


def _pct(vals, p):
    v = sorted(vals)
    if not v:
        return 0.0
    k = (len(v) - 1) * p / 100.0
    f = math.floor(k)
    c = min(f + 1, len(v) - 1)
    return v[f] + (v[c] - v[f]) * (k - f)


def _cmean(degs):
    s = sum(math.sin(math.radians(x)) for x in degs)
    c = sum(math.cos(math.radians(x)) for x in degs)
    return math.degrees(math.atan2(s, c)) % 360


def wind_series(now):
    rows = list(_log_rows())
    with _lock:
        live = list(_live)
    last_log = rows[-1][0] if rows else 0
    rows += [x for x in live if x[0] > last_log + 0.5]
    return [x for x in rows if now - WIN_S <= x[0] <= now + 5]


def sector(now=None):
    now = now or time.time()
    rows = wind_series(now)
    bins = {}
    for t, wd, _ in rows:
        bins.setdefault(int(t // 60), []).append(wd)
    m1 = [_cmean(v) for k, v in sorted(bins.items())]
    if len(m1) < 3:
        return None
    mu = _cmean(m1)
    dev = [_cdiff(x, mu) for x in m1]
    mlo, mhi = _pct(dev, 5), _pct(dev, 95)
    lo, hi = min(mlo, -SECTOR_MIN_HALF), max(mhi, SECTOR_MIN_HALF)
    return {"center": round(mu, 1), "lo": round((mu + lo) % 360, 1), "hi": round((mu + hi) % 360, 1),
            "half_lo": round(lo, 1), "half_hi": round(hi, 1), "meas_lo": round((mu + mlo) % 360, 1),
            "meas_hi": round((mu + mhi) % 360, 1), "n_min": len(m1)}


def current_wind():
    awa = _sk("environment/wind/angleApparent")
    hdg = _sk("navigation/headingTrue")
    out = {"from_deg": None, "speed_kn": None, "age_s": None}
    if isinstance(awa, dict) and isinstance(hdg, dict):
        a, h = _f(awa.get("value")), _f(hdg.get("value"))
        ts = [x for x in (_ts(awa.get("timestamp") or ""), _ts(hdg.get("timestamp") or "")) if x]
        age = time.time() - min(ts) if ts else None
        if a is not None and h is not None and (age is None or age <= STALE_S):
            out["from_deg"] = round(math.degrees(h + a) % 360)
            out["age_s"] = None if age is None else round(age)
    for path in ("environment/wind/speedOverGround",):  # Dec 22, 2026: dropped speedTrue (always 404)
        tws = _sk(path)
        if isinstance(tws, dict):
            v = _f(tws.get("value"))
            t = _ts(tws.get("timestamp") or "")
            if v is not None and (t is None or time.time() - t <= STALE_S):
                out["speed_kn"] = round(v * 1.943844, 1)
                break
    if out["speed_kn"] is None:
        rows = [x for x in _log_rows() if x[2] is not None and time.time() - x[0] <= STALE_S]
        if rows:
            out["speed_kn"] = round(rows[-1][2], 1)
    if out["from_deg"] is None:
        out["speed_kn"] = None
    return out


def under_keel():
    d = _sk("environment/depth/belowKeel")
    if isinstance(d, dict):
        v = _f(d.get("value"))
        t = _ts(d.get("timestamp") or "")
        if v is not None and (t is None or time.time() - t <= 300):
            return v * 3.280839895
    d = _sk("environment/depth/belowTransducer")
    if isinstance(d, dict):
        v = _f(d.get("value"))
        if v is not None:
            return v * 3.280839895 - 0.1
    return None


def _known_rode_ft():
    """Rode for this anchoring, or None. Do not treat the old 105 ft default as known."""
    try:
        p = os.environ.get("BOAT_REFINED_ANCHOR", H + "/aquamap-relay/refined_anchor.json")
        j = json.load(open(p))
        a = j.get("refined_anchor", j)
        if a.get("seed"):
            return None
        v = _f(a.get("rode_ft"))
        return v
    except Exception:
        return None


def swing(uk):
    if uk is None:
        return None
    rode = _known_rode_ft()
    if rode is None:
        return {"radius_ft": None, "under_keel_ft": round(uk, 1), "rode_ft": None, "rode_known": False}
    drop = uk + DRAFT_FT + ROLLER_FT
    if drop >= rode:
        return {"radius_ft": 0.0, "under_keel_ft": round(uk, 1), "rode_ft": rode, "rode_known": True}
    return {"radius_ft": round(math.sqrt(rode ** 2 - drop ** 2), 1), "under_keel_ft": round(uk, 1),
            "water_ft": round(uk + DRAFT_FT, 1), "rode_ft": rode, "rode_known": True}


def in_sector(b, s):
    return (b - s["lo"]) % 360 <= (s["hi"] - s["lo"]) % 360


def add_drag(av):
    if not isinstance(av, dict):
        return av
    start()
    out = dict(av)
    try:
        s = sector()
        uk = under_keel()
        out["swing_circle"] = swing(uk)
        out["wind"] = current_wind()
        flagged = []
        if s and isinstance(out.get("ais"), list):
            boats, far, far_name = [], 0.0, None
            for b in out["ais"]:
                if isinstance(b, dict) and b.get("pts"):
                    b = dict(b)
                    n, e = b["pts"][-1][1], b["pts"][-1][2]
                    brg = math.degrees(math.atan2(e, n)) % 360
                    dist = math.hypot(n, e)
                    b["in_sector"] = bool(in_sector(brg, s))
                    if b["in_sector"]:
                        flagged.append(b.get("name") or "Unnamed vessel")
                        # only non-stale boats (map rule: last heard within 10 min) set the length
                        stale = b.get("stale")
                        if stale is None and b.get("last_seen") is not None:
                            stale = (time.time() - float(b["last_seen"])) > 600
                        if not stale and dist > far:
                            far, far_name = dist, (b.get("name") or "Unnamed vessel")
                boats.append(b)
            out["ais"] = boats
            # radius = min(3000, max(2500, farthest active in-sector boat + 200))
            s["radius_uncapped_ft"] = round(max(MIN_RADIUS_FT, far + 200))
            s["radius_ft"] = round(min(MAX_RADIUS_FT, max(MIN_RADIUS_FT, far + 200)))
            s["radius_set_by"] = far_name
            s["farthest_active_ft"] = round(far)
        elif s:
            s["radius_ft"] = MIN_RADIUS_FT
        out["drag_sector"] = s
        out["in_sector_boats"] = flagged
    except Exception as ex:
        out["drag_error"] = str(ex)[:200]
    return out
