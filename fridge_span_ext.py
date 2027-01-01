"""Refrigeration chart spans for the Boat dashboard app.

/api/fridge-span?hours=6|12|24|48|168 returns fridge, freezer and chest freezer temperatures plus the
expected fridge/freezer lines (same cabin-baseline model as the 24 h sparklines) over that window,
downsampled server-side to about 300 points. Cached 5 min per span. Read only.
"""
import csv, os, threading, time
import refrig_rows  # per-file parsed-row cache (Dec 19, 2026)
from datetime import datetime, timezone, timedelta

H = os.path.expanduser("~")
ALLOWED = (6, 12, 24, 48, 168)
MAXPTS = 300
TTL = 300
_lock = threading.Lock()
_cache = {}
_refreshing = set()
_background = False   # set by start_background(); without it (offline scripts) build() stays synchronous


def _files(days):
    out = []
    today = datetime.now(timezone.utc).date()
    for i in range(days, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        for p in (H + "/power/" + d + ".csv", H + "/power/" + d + ".csv.gz"):
            if os.path.exists(p):
                out.append(p)
                break
    return out


def _open(p):
    if p.endswith(".gz"):
        import gzip
        return gzip.open(p, "rt", newline="")
    return open(p, newline="")


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def _f(x):
    try:
        v = float(x)
        return v
    except Exception:
        return None


def _bucket(points, start, end, step):
    n = int((end - start).total_seconds() // step) + 1
    sums = [0.0] * n
    cnt = [0] * n
    for t, v in points:
        i = int((t - start).total_seconds() // step)
        if 0 <= i < n and v is not None:
            sums[i] += v
            cnt[i] += 1
    iso = lambda d: d.isoformat().replace("+00:00", "Z")
    return [[iso(start + timedelta(seconds=i * step)), (round(sums[i] / cnt[i], 2) if cnt[i] else None)] for i in range(n)]


def outside_points(start, end):
    """Outside air (outside RuuviTag, ~/wx/outside-YYYY-MM-DD.csv, 1 min rows, temp_k) as [(t, F)] in [start, end].
    Dec 21, 2026: for the shared Outside / Inside ambient strip on the Refrigeration tab."""
    pts = []
    d = start.date()
    while d <= end.date():
        p = H + "/wx/outside-" + d.isoformat() + ".csv"
        if os.path.exists(p):
            try:
                with open(p, newline="") as fh:
                    rd = csv.reader(fh)
                    hdr = next(rd, None) or []
                    it, ik = hdr.index("time_utc"), hdr.index("temp_k")
                    for r in rd:
                        if len(r) <= max(it, ik):
                            continue
                        t = _ts(r[it])
                        k = _f(r[ik])
                        if t is None or k is None or t < start or t > end:
                            continue
                        f = (k - 273.15) * 9 / 5 + 32
                        if 30 < f < 120:
                            pts.append((t, f))
            except Exception:
                pass
        d += timedelta(days=1)
    return pts


def build(hours, expected_fn, force=False):
    hours = int(hours)
    if hours not in ALLOWED:
        hours = 24
    now = time.time()
    with _lock:
        c = _cache.get(hours)
        if c and now - c[0] < TTL and not force:
            return c[1]
        if c and not force and _background:
            # stale-while-refresh (Dec 19, 2026): serve the last result and refresh it in the background,
            # so a request never waits for the CSV scan once a span has been built.
            if hours not in _refreshing:
                _refreshing.add(hours)
                threading.Thread(target=_refresh, args=(hours, expected_fn), daemon=True,
                                 name="fridge-span-refresh").start()
            return c[1]
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    step = max(60, int(hours * 3600 / MAXPTS))
    stride = max(1, step // 30)
    fridge, freezer, chest, cab = [], [], [], []
    days = hours // 24 + 4  # extra days so the cabin EWMA is warmed up before the window
    for p in _files(days):
        try:
            hdr, rows, err = refrig_rows.read(p)
            if not hdr:
                if err is not None:
                    raise err
                continue
            ix = {k: hdr.index(k) for k in ("time_utc", "fridge_f", "freezer_f", "chest_f", "inside_f", "inside_age_s") if k in hdr}
            try:
                for k, r in enumerate(rows):
                    if k % stride:
                        continue
                    if len(r) <= ix.get("time_utc", 0):
                        continue
                    t = _ts(r[ix["time_utc"]])
                    if t is None or t < start - timedelta(days=3):
                        continue
                    if "inside_f" in ix and len(r) > ix["inside_f"]:
                        cv = _f(r[ix["inside_f"]])
                        age = _f(r[ix["inside_age_s"]]) if "inside_age_s" in ix and len(r) > ix["inside_age_s"] else None
                        if cv is not None and (age is None or age <= 900) and 40 < cv < 120:
                            cab.append((t, cv))
                    if t < start:
                        continue
                    for key, lst in (("fridge_f", fridge), ("freezer_f", freezer), ("chest_f", chest)):
                        if key in ix and len(r) > ix[key]:
                            lst.append((t, _f(r[ix[key]])))
            finally:
                if err is not None:
                    raise err
        except Exception:
            continue
    iso = lambda d: d.isoformat().replace("+00:00", "Z")
    data = {"hours": hours, "start_utc": iso(start), "end_utc": iso(end), "bucket_min": round(step / 60, 2),
            "fridge_f": _bucket(fridge, start, end, step),
            "freezer_f": _bucket(freezer, start, end, step),
            "chest_f": _bucket(chest, start, end, step)}
    try:
        data["inside_f"] = _bucket([p for p in cab if p[0] >= start], start, end, step)
        data["outside_f"] = _bucket(outside_points(start, end), start, end, step)
    except Exception:
        data["inside_f"] = []
        data["outside_f"] = []
    try:
        notes = getattr(expected_fn, "notes", None)
        if notes:
            data["expected_notes"] = notes()
    except Exception:
        pass
    try:
        ef, ez = expected_fn(cab, start, end, step / 60.0)
        data["fridge_expected_f"] = ef
        data["freezer_expected_f"] = ez
    except Exception:
        data["fridge_expected_f"] = []
        data["freezer_expected_f"] = []
    with _lock:
        _cache[hours] = (now, data)
    return data


def _refresh(hours, expected_fn):
    try:
        build(hours, expected_fn, force=True)
    except Exception:
        pass
    finally:
        with _lock:
            _refreshing.discard(hours)


def start_background(expected_fn, period=60):
    """Keep every span (and the parsed-row cache) warm: build at startup, then refresh any span older
    than TTL - period, so requests are always served from cache."""
    global _background
    _background = True

    def loop():
        while True:
            for h in ALLOWED:
                try:
                    with _lock:
                        c = _cache.get(h)
                        busy = h in _refreshing
                        if not busy:
                            _refreshing.add(h)
                    if not busy:
                        try:
                            if c is None or time.time() - c[0] >= TTL - period:
                                build(h, expected_fn, force=True)
                        finally:
                            with _lock:
                                _refreshing.discard(h)
                except Exception:
                    pass
            time.sleep(period)
    threading.Thread(target=loop, name="fridge-span-warm", daemon=True).start()
