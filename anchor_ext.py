"""Anchor page view data for the Boat dashboard app (read only).

Centre: our refined anchor fix (~/aquamap-relay/refined_anchor.json, read only).
Never reads ~/aquamap-relay/anchor.json. Positions are bow-roller positions in feet
north/east of the anchor, corrected for the antenna offset (boat_common.py: antenna
1 ft aft and 5 ft to port of the bow roller).
"""
import csv, glob, gzip, json, math, os, sys, threading, time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

H = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
FT = 111320.0 * 3.280839895
ANT_FWD_FT, ANT_STBD_FT = 1.0, 5.0
REFINED = H + "/aquamap-relay/refined_anchor.json"
HOURS = 24            # swing rings and swing stats: always the last 24 h
TRACK_HOURS = 72      # track returned to the Anchor view (windows 12, 24, 48, 72 h), the owner Dec 15 12:55 PM
STEP_S = 30
OLD_STEP_S = 120      # points older than 24 h are thinned to one per 2 min
AIS_RANGE_FT = 3038   # 0.5 nm (was 2500 ft), the owner Dec 15 12:55 PM: zoom out far enough to see neighbours

_cache = {"t": 0, "data": None}
_lock = threading.Lock()


def _f(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except Exception:
        return None


def _ts(s):
    try:
        s = str(s).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _chain_reach_ft():
    try:
        import anchor_fit
        return float(anchor_fit.CHAIN_REACH_FT)
    except Exception:
        return 111.0


def anchor_fix():
    j = json.load(open(REFINED))
    a = j.get("refined_anchor", j)
    return float(a["lat"]), float(a["lon"]), a


def ne(lat, lon, alat, alon):
    return (lat - alat) * FT, (lon - alon) * FT * math.cos(math.radians(alat))


def roller(n, e, hdg):
    if hdg is None:
        return n, e
    th = math.radians(hdg)
    return (n + ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th),
            e + ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th))


def _open(p):
    return gzip.open(p, "rt", newline="") if p.endswith(".gz") else open(p, newline="")


def own_track(alat, alon, now, hours=TRACK_HOURS):
    start = now - timedelta(hours=hours)
    cut24 = (now - timedelta(hours=HOURS)).timestamp()
    days = sorted({(start + timedelta(days=k)).strftime("%Y-%m-%d") for k in range(0, 5)} | {now.strftime("%Y-%m-%d")})
    pts, last = [], None
    latest = None
    for d in days:
        p = H + "/helm-log/" + d + ".csv"
        if not os.path.exists(p):
            continue
        try:
            with open(p, newline="") as fh:
                rd = csv.reader(fh)
                hdr = next(rd, None)
                if not hdr:
                    continue
                ix = {c: i for i, c in enumerate(hdr)}
                need = max(ix["utc"], ix["lat"], ix["lon"])
                for r in rd:
                    if len(r) <= need:
                        continue
                    t = _ts(r[ix["utc"]])
                    if t is None or t < start:
                        continue
                    if "pos_src" in ix and r[ix["pos_src"]] and r[ix["pos_src"]] != "N2K-can0.3":
                        continue
                    lat, lon = _f(r[ix["lat"]]), _f(r[ix["lon"]])
                    if lat is None or lon is None:
                        continue
                    hdg = _f(r[ix["hdg_true_deg"]]) if "hdg_true_deg" in ix else None
                    latest = (t, lat, lon, hdg)
                    k = int(t.timestamp() // (STEP_S if t.timestamp() >= cut24 else OLD_STEP_S))
                    if k == last:
                        continue
                    last = k
                    n, e = ne(lat, lon, alat, alon)
                    rn, re_ = roller(n, e, hdg)
                    pts.append([int(t.timestamp()), round(rn), round(re_), None if hdg is None else round(hdg)])
        except Exception:
            continue
    return pts, latest


# ---- anchored-since window: track, heading ticks and swing rings cover the whole
# stay at the current anchorage. Read only: helm-log CSVs and refined_anchor.json.
# Memory trim (Dec 15, 2026): helm-log files are streamed and never kept in memory. Kept between builds:
# the anchored-since state machine, the last-24 h distances (away threshold), a 0.1 ft distance
# histogram since anchored (rings), per-file read offsets, and the points since anchored in a compact
# binary spool on disk (not in RAM) used only to thin the track exactly as downsample() did.
# Rebuilds read only rows added since the previous build.
SINCE_MAX_DAYS = 60
AWAY_MIN_FT = 300.0
MOVE_KN = 2.0
MOVE_S = 300
MAX_TRACK_PTS = 3000
HIST_BIN_FT = 0.1

import array, bisect, gc, struct, tempfile

_YIELD = {"n": 0}


def _yield():
    # let request threads run during long scans (cold-start latency), Dec 15, 2026
    _YIELD["n"] += 1
    if _YIELD["n"] >= 2000:
        _YIELD["n"] = 0
        time.sleep(0.001)

_REC = struct.Struct("<ifff")   # int(t), roller n, roller e, heading (nan = none)
_SPOOL = os.path.join(tempfile.gettempdir(), "boat-dashboard-app-anchor-since-%d.bin" % os.getuid())


def _epoch_utc(u):
    # fast parse of "YYYY-MM-DDTHH:MM:SS[.fff]Z" (helm-log utc column); falls back to _ts
    try:
        if len(u) >= 19 and u[10] == "T" and (u.endswith("Z") or len(u) == 19):
            import calendar
            base = calendar.timegm((int(u[0:4]), int(u[5:7]), int(u[8:10]), int(u[11:13]), int(u[14:16]), int(u[17:19]), 0, 0, 0))
            frac = 0.0
            if len(u) > 20 and u[19] == ".":
                frac = float("0" + u[19:].rstrip("Z"))
            return base + frac
    except Exception:
        pass
    t = _ts(u)
    return None if t is None else t.timestamp()


def _day_files(d):
    """Main daily file plus suffix parts (_b, _c ...), preferring plain csv over .gz."""
    stem = H + "/helm-log/" + d.strftime("%Y-%m-%d")
    out = []
    parts = set()
    for g in glob.glob(stem + "_?*"):
        b = g[:-3] if g.endswith(".gz") else g
        if b.endswith(".csv"):
            parts.add(b[:-4])
    for base in [stem] + sorted(parts):
        if os.path.exists(base + ".csv"):
            out.append(base + ".csv")
        elif os.path.exists(base + ".csv.gz"):
            out.append(base + ".csv.gz")
    return out


def _window_files(start_date, today):
    out = []
    d = start_date
    while d <= today:
        out.extend(_day_files(d))
        d += timedelta(days=1)
    return out


_SK = {}


def _set_anchor(alat, alon):
    _SK["alat"] = alat
    _SK["kx"] = FT * math.cos(math.radians(alat))
    _SK["alon"] = alon


def _rne(lat, lon, hdg):
    n = (lat - _SK["alat"]) * FT
    e = (lon - _SK["alon"]) * _SK["kx"]
    if hdg is None:
        return n, e
    th = math.radians(hdg)
    return (n + ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th),
            e + ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th))


def _release():
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


class _OutOfOrder(Exception):
    pass


class _Reader:
    """Yields new accepted fixes (t, lat, lon, hdg, sog) from the window files, resuming at the byte
    offset consumed last time for plain csv files. Raises _OutOfOrder if time goes backwards."""
    def __init__(self, st):
        self.st = st

    def rows(self, files, tmin):
        st = self.st
        seen = set(files)
        for p in list(st.files):
            if p not in seen:
                # a file left the window, or .gz was replaced by .csv: handled by caller via reset check
                pass
        prev = st.prev_t
        nrows = 0
        for p in files:
            try:
                s = os.stat(p)
            except Exception:
                continue
            gz = p.endswith(".gz")
            rec = st.files.get(p)
            if gz:
                if rec is not None and rec[0] == s.st_ino and rec[2] == s.st_size and rec[3] == s.st_mtime:
                    continue
                off = 0
            else:
                off = rec[1] if rec is not None and rec[0] == s.st_ino and s.st_size >= rec[1] else 0
                if rec is not None and off == 0 and rec[1] > 0:
                    raise _OutOfOrder()   # file rewritten: start over
                if off and s.st_size == off:
                    continue
            try:
                fh = gzip.open(p, "rb") if gz else open(p, "rb")
            except Exception:
                continue
            with fh:
                if off:
                    fh.seek(off)
                    cols = rec[4]
                else:
                    cols = self._cols(fh.readline())
                    off = fh.tell()
                if cols is None:
                    st.files[p] = (s.st_ino, off, s.st_size, s.st_mtime, None)
                    continue
                iu, ila, ilo, ih, iso, ips = cols
                need = max(iu, ila, ilo)
                pos = fh.tell()
                for raw in fh:
                    _yield()
                    if not raw.endswith(b"\n") and not gz:
                        break   # partial line still being written
                    pos += len(raw)
                    r = raw.decode("utf-8", "replace").split(",")
                    if len(r) <= need:
                        continue
                    try:
                        if ips is not None and len(r) > ips and r[ips] and r[ips] != "N2K-can0.3":
                            continue
                        t = _epoch_utc(r[iu])
                        if t is None:
                            continue
                        lat, lon = _f(r[ila]), _f(r[ilo])
                        if lat is None or lon is None:
                            continue
                        hdg = _f(r[ih]) if ih is not None and len(r) > ih else None
                        sog = _f(r[iso]) if iso is not None and len(r) > iso else None
                    except Exception:
                        continue
                    if t < tmin:
                        continue
                    if prev is not None and t < prev:
                        raise _OutOfOrder()
                    prev = t
                    nrows += 1
                    yield t, lat, lon, hdg, sog
                st.files[p] = (s.st_ino, s.st_size if gz else pos, s.st_size, s.st_mtime, cols)
        st.prev_t = prev
        _build_stats["rows_read"] = nrows

    @staticmethod
    def _cols(line):
        hdr = line.rstrip(b"\r\n").decode("utf-8", "replace").split(",")
        ix = {c: i for i, c in enumerate(hdr)}
        if "utc" not in ix or "lat" not in ix or "lon" not in ix:
            return None
        return (ix["utc"], ix["lat"], ix["lon"], ix.get("hdg_true_deg"), ix.get("sog_kn"), ix.get("pos_src"))


class _SinceState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.anchor = None
        self.files = {}
        self.prev_t = None
        self.first_t = None
        self.n = 0
        self.last_t = None
        self.last_away_t = None
        self.after_away_t = None
        self.run_start_t = None
        self.away_ft = None
        self.d24t = array.array("d")
        self.d24v = array.array("d")
        self.latest = None
        self.track_since = None
        self.hist = {}
        self.hn = 0
        self.maxd = None
        self.spool_n = 0
        self.spool_last_t = None
        self.scan_ok = False        # AT-301: kept .scan spool matches self.anchor
        self.scan_anchor = None

    def step(self, t, dist, sog):
        if self.first_t is None:
            self.first_t = t
        if self.last_away_t is not None and self.after_away_t is None and t > self.last_away_t:
            self.after_away_t = t
        self.n += 1
        self.last_t = t
        left = dist > self.away_ft
        moving = sog is not None and sog >= MOVE_KN
        if moving:
            if self.run_start_t is None:
                self.run_start_t = t
            if t - self.run_start_t >= MOVE_S:
                left = True
        else:
            self.run_start_t = None
        if left:
            self.last_away_t = t
            self.after_away_t = None

    def trim24(self, now_ts):
        i = bisect.bisect_left(self.d24t, now_ts - HOURS * 3600)
        if i:
            del self.d24t[:i]
            del self.d24v[:i]

    def result(self):
        res = {"since": None, "partial": False, "history_start": self.first_t, "away_ft": None}
        if not self.n:
            return res
        res["away_ft"] = round(self.away_ft, 1)
        if self.last_away_t is None:
            res["since"] = self.first_t
            res["partial"] = True
        elif self.after_away_t is not None:
            res["since"] = self.after_away_t
        else:
            res["since"] = self.last_t
        return res


_S = _SinceState()
_build_stats = {"builds": 0, "last_s": None, "full_reads": 0, "rows_read": 0, "last_cpu_s": None}


def _pct_hist(hist, n, q):
    if not n:
        return None
    i = min(n - 1, max(0, int(round(q * (n - 1)))))
    c = 0
    for b in sorted(hist):
        c += hist[b]
        if c > i:
            return (b + 0.5) * HIST_BIN_FT
    return (max(hist) + 0.5) * HIST_BIN_FT


def _spool_reset():
    with open(_SPOOL, "wb"):
        pass
    _S.spool_n = 0
    _S.spool_last_t = None


def _full_scan(alat, alon, now):
    """Read the whole 60-day window once: anchored-since state with provisional distances, then
    decide away_ft from the last 24 h and replay the state machine from the spooled rows."""
    _build_stats["full_reads"] += 1
    _S.reset()
    _S.anchor = (round(alat, 6), round(alon, 6))
    _set_anchor(alat, alon)
    start = now - timedelta(days=SINCE_MAX_DAYS)
    files = _window_files(start.astimezone(timezone.utc).date(), now.date())
    tmp = _SPOOL + ".scan"
    pend = []
    with open(tmp, "wb") as out:
        for t, lat, lon, hdg, sog in _Reader(_S).rows(files, start.timestamp()):
            rn, re_ = _rne(lat, lon, hdg)
            dist = math.hypot(rn, re_)
            _S.d24t.append(t)
            _S.d24v.append(dist)
            if _S.first_t is None:
                _S.first_t = t
            _S.n += 1
            _S.last_t = t
            _S.latest = (t, lat, lon, hdg)
            out.write(struct.pack("<ddd", t, dist, float("nan") if sog is None else sog))
    _S.trim24(now.timestamp())
    p98 = _pct_hist(_hist_of(_S.d24v), len(_S.d24v), OUTER_RING_PCT) if len(_S.d24v) else None
    # exact p98 of last 24 h (small: ~86k values)
    p98 = _pct(list(_S.d24v), OUTER_RING_PCT) if len(_S.d24v) else None
    _S.away_ft = max(AWAY_MIN_FT, 2 * p98) if p98 else AWAY_MIN_FT
    n = _S.n
    first_t, last_t = _S.first_t, _S.last_t
    _S.n = 0
    _S.first_t = None
    with open(tmp, "rb") as fh:
        while True:
            buf = fh.read(24 * 4096)
            if not buf:
                break
            for t, dist, sog in struct.iter_unpack("<ddd", buf):
                _yield()
                _S.step(t, dist, None if math.isnan(sog) else sog)
    # AT-301 (Dec 24, 2026): keep the 60-day distance spool (was deleted here) so a changed away
    # threshold can be replayed from it instead of re-reading every helm-log file (see _replay_away).
    _S.scan_ok = True
    _S.scan_anchor = _S.anchor
    return _S.result()


def _hist_of(vals):
    h = {}
    for v in vals:
        b = int(v / HIST_BIN_FT + 1e-9)
        h[b] = h.get(b, 0) + 1
    return h


def _replay_away(away):
    """AT-301: re-run the anchored-since state machine over the kept distance spool with a new away
    threshold. Keeps file offsets, the last-24 h distances, the latest fix and the track spool."""
    keep = {k: getattr(_S, k) for k in ("files", "prev_t", "d24t", "d24v", "latest", "anchor",
                                        "spool_n", "spool_last_t", "track_since", "hist", "hn", "maxd",
                                        "scan_ok", "scan_anchor")}
    _S.reset()
    for k, v in keep.items():
        setattr(_S, k, v)
    _S.away_ft = away
    with open(_SPOOL + ".scan", "rb") as fh:
        while True:
            buf = fh.read(24 * 4096)
            if not buf:
                break
            for t, dist, sog in struct.iter_unpack("<ddd", buf):
                _yield()
                _S.step(t, dist, None if math.isnan(sog) else sog)
    _build_stats["away_replays"] = _build_stats.get("away_replays", 0) + 1
    return _S.result()


def _rebuild_spool(since):
    """Re-read rows since 'since' from the window files and rewrite the spool + histogram."""
    _S.hist, _S.hn, _S.maxd = {}, 0, None
    _spool_reset()
    _S.track_since = since
    now = datetime.now(timezone.utc)
    start = datetime.fromtimestamp(since, timezone.utc)
    files = _window_files(start.astimezone(timezone.utc).date(), now.date())
    dummy = _SinceState()
    buf = bytearray()
    with open(_SPOOL, "ab") as out:
        for t, lat, lon, hdg, sog in _Reader(dummy).rows(files, since):
            _add_track_point(t, lat, lon, hdg, buf)
        if buf:
            out.write(buf)
    _S.track_files_note = True


def _add_track_point(t, lat, lon, hdg, buf):
    rn, re_ = _rne(lat, lon, hdg)
    d = math.hypot(rn, re_)
    b = int(d / HIST_BIN_FT + 1e-9)
    _S.hist[b] = _S.hist.get(b, 0) + 1
    _S.hn += 1
    if _S.maxd is None or d > _S.maxd:
        _S.maxd = d
    buf += _REC.pack(int(t), rn, re_, float("nan") if hdg is None else hdg)
    _S.spool_n += 1
    _S.spool_last_t = int(t)


def _incremental(alat, alon, now):
    """Read only new rows; update state. Returns anchored-since dict, or None if a full rescan is needed."""
    files = _window_files((now - timedelta(days=SINCE_MAX_DAYS)).astimezone(timezone.utc).date(), now.date())
    new = []
    for f in _Reader(_S).rows(files, 0):
        new.append(f)
    # distances for new rows
    nd = []
    for t, lat, lon, hdg, sog in new:
        rn, re_ = _rne(lat, lon, hdg)
        nd.append((math.hypot(rn, re_), rn, re_))
    for (t, lat, lon, hdg, sog), (d, rn, re_) in zip(new, nd):
        _S.d24t.append(t)
        _S.d24v.append(d)
    if new and _S.scan_ok:
        try:
            with open(_SPOOL + ".scan", "ab") as out:
                for (t, lat, lon, hdg, sog), (d, rn, re_) in zip(new, nd):
                    out.write(struct.pack("<ddd", t, d, float("nan") if sog is None else sog))
        except Exception:
            _S.scan_ok = False
    _S.trim24(now.timestamp())
    p98 = _pct(list(_S.d24v), OUTER_RING_PCT) if len(_S.d24v) else None
    away = max(AWAY_MIN_FT, 2 * p98) if p98 else AWAY_MIN_FT
    if _S.away_ft is None or abs(away - _S.away_ft) > 1e-9:
        # AT-301 (Dec 24, 2026): the away threshold (2 x p98 of the last 24 h of distances from the
        # anchor) drifts whenever the last 24 h still includes a previous anchorage or passage, which
        # forced a full 60-day helm-log rescan (minutes on the Pi) on every rebuild. The new rows are
        # already consumed above, so replay the kept distance spool with the new threshold instead,
        # then fall through so _S.latest and the track spool still receive the new rows.
        if (_S.away_ft is not None and _S.scan_ok and _S.scan_anchor == _S.anchor
                and os.path.exists(_SPOOL + ".scan")):
            res = _replay_away(away)
            if new:
                t_l, lat_l, lon_l, hdg_l, _sog_l = new[-1]
                _S.latest = (t_l, lat_l, lon_l, hdg_l)
        else:
            return None
    else:
        for (t, lat, lon, hdg, sog), (d, rn, re_) in zip(new, nd):
            _S.step(t, d, sog)
            _S.latest = (t, lat, lon, hdg)
        res = _S.result()
    res = _clip_to_mode_anchoring(res)
    since = res["since"]
    if since is None:
        return res
    if _S.track_since is None or since != _S.track_since:
        return res   # caller rebuilds the spool
    buf = bytearray()
    with open(_SPOOL, "ab") as out:
        for (t, lat, lon, hdg, sog), (d, rn, re_) in zip(new, nd):
            if t < since:
                continue
            b = int(d / HIST_BIN_FT + 1e-9)
            _S.hist[b] = _S.hist.get(b, 0) + 1
            _S.hn += 1
            if _S.maxd is None or d > _S.maxd:
                _S.maxd = d
            buf += _REC.pack(int(t), rn, re_, float("nan") if hdg is None else hdg)
            _S.spool_n += 1
            _S.spool_last_t = int(t)
        out.write(buf)
    return res


def _thin_spool():
    """Same selection as downsample() on every spooled point."""
    n = _S.spool_n
    if n == 0:
        return []
    cap = MAX_TRACK_PTS
    recs = []
    with open(_SPOOL, "rb") as fh:
        data = fh.read()
    if n <= cap:
        out = []
        for tt, rn, re_, hdg in _REC.iter_unpack(data[:n * _REC.size]):
            _yield()
            out.append([tt, round(rn), round(re_), None if math.isnan(hdg) else round(hdg)])
        return out
    t_end = _S.spool_last_t
    cut = t_end - 24 * 3600
    # count older / recent
    n_old = 0
    for tt, rn, re_, hdg in _REC.iter_unpack(data[:n * _REC.size]):
        _yield()
        if tt < cut:
            n_old += 1
        else:
            break
    n_rec = n - n_old
    if n_rec > cap * 2 // 3:
        step_r = math.ceil(n_rec / (cap * 2 // 3))
        keep_r = set(range(0, n_rec, step_r))
        keep_r.add(n_rec - 1)
    else:
        keep_r = None
    kept_recent = n_rec if keep_r is None else len(keep_r)
    room = max(1, cap - kept_recent)
    step_o = math.ceil(n_old / room) if n_old > room else 1
    out = []
    io = ir = 0
    for tt, rn, re_, hdg in _REC.iter_unpack(data[:n * _REC.size]):
        _yield()
        if tt < cut:
            if io % step_o == 0:
                out.append([tt, round(rn), round(re_), None if math.isnan(hdg) else round(hdg)])
            io += 1
        else:
            if keep_r is None or ir in keep_r:
                out.append([tt, round(rn), round(re_), None if math.isnan(hdg) else round(hdg)])
            ir += 1
    del data
    return out


def _compute(alat, alon, now):
    key = (round(alat, 6), round(alon, 6))
    res = None
    if _S.anchor == key and _S.away_ft is not None:
        try:
            res = _incremental(alat, alon, now)
        except _OutOfOrder:
            res = None
        except Exception:
            res = None
    if res is None:
        try:
            res = _full_scan(alat, alon, now)
        except _OutOfOrder:
            res = _full_scan(alat, alon, now)
        res = _clip_to_mode_anchoring(res)
        if res["since"] is not None:
            _rebuild_spool(res["since"])
    else:
        res = _clip_to_mode_anchoring(res)
        if res["since"] is not None and res["since"] != _S.track_since:
            _rebuild_spool(res["since"])
    return res


def _clip_to_mode_anchoring(anc):
    """Own-ship track and swing stats use only the current anchoring from anchor_mode."""
    anc = dict(anc or {})
    try:
        import anchor_mode
        since, _et = anchor_mode.current_anchored_since()
    except Exception:
        since = None
    if since is None:
        return anc
    old = anc.get("since")
    if old is None or float(since) > float(old):
        anc["since"] = float(since)
        anc["partial"] = False
    return anc


def anchored_since(alat, alon):
    return dict(_last_res) if _last_res else {"since": None, "partial": False, "history_start": None, "away_ft": None}


_last_res = None



def downsample(pts, cap=MAX_TRACK_PTS):
    """Keep <= cap points; recent points stay dense (last 24 h kept fully first)."""
    if len(pts) <= cap:
        return [[p[0], round(p[1]), round(p[2]), None if p[3] is None else round(p[3])] for p in pts]
    t_end = pts[-1][0]
    recent = [p for p in pts if p[0] >= t_end - 24 * 3600]
    older = [p for p in pts if p[0] < t_end - 24 * 3600]
    if len(recent) > cap * 2 // 3:
        step = math.ceil(len(recent) / (cap * 2 // 3))
        recent = recent[::step] + ([recent[-1]] if recent[::step][-1] is not recent[-1] else [])
    room = max(1, cap - len(recent))
    if len(older) > room:
        step = math.ceil(len(older) / room)
        older = older[::step]
    out = older + recent
    return [[p[0], round(p[1]), round(p[2]), None if p[3] is None else round(p[3])] for p in out]


_gnss_cache = {"t": 0.0, "data": None}
_gnss_lock = threading.Lock()


def _gnss_read():
    # Hang fix (Dec 16, 2026): read only the header and the tail of today's GNSS log for its last row,
    # instead of parsing the whole file (about 6 MB) on every Anchor map / anchor light request.
    p = H + "/gnss/" + datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".csv"
    with open(p, "rb") as fh:
        hdr_line = fh.readline()
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(len(hdr_line), size - 65536))
        tail = fh.read()
    hdr = next(csv.reader([hdr_line.decode("utf-8", "replace").rstrip("\r\n")]))
    lines = tail.split(b"\n")
    if not tail.endswith(b"\n"):
        lines = lines[:-1]   # last line still being written
    last = None
    for ln in reversed(lines[1:] if size - 65536 > len(hdr_line) else lines):
        if ln.strip():
            last = ln
            break
    if last is None:
        raise IndexError("no rows")
    vals = next(csv.reader([last.decode("utf-8", "replace").rstrip("\r")]))
    r = dict(zip(hdr, vals))
    t = _ts(r.get("time_utc"))
    return {"hdop": _f(r.get("hdop")), "sats": _f(r.get("sats")), "method": r.get("method"),
            "fix": r.get("actual_mode"), "t": int(t.timestamp()) if t else None}


def gnss():
    if time.time() - _gnss_cache["t"] < 5:
        return _gnss_cache["data"]
    if not _gnss_lock.acquire(blocking=False):
        return _gnss_cache["data"]
    try:
        try:
            d = _gnss_read()
        except Exception:
            d = None
        _gnss_cache["t"] = time.time()
        _gnss_cache["data"] = d
        return d
    finally:
        _gnss_lock.release()


def ais_tracks(alat, alon, now, hours=6, rng_ft=AIS_RANGE_FT):
    start = now - timedelta(hours=hours)
    days = sorted({start.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")})
    boats = {}
    for d in days:
        for p in (H + "/ais-log/" + d + ".csv", H + "/ais-log/" + d + ".csv.gz"):
            if not os.path.exists(p):
                continue
            try:
                with _open(p) as fh:
                    for r in csv.DictReader(fh):
                        t = _ts(r.get("utc"))
                        if t is None or t < start:
                            continue
                        lat, lon = _f(r.get("lat")), _f(r.get("lon"))
                        if lat is None or lon is None:
                            continue
                        n, e = ne(lat, lon, alat, alon)
                        if math.hypot(n, e) > rng_ft:
                            continue
                        m = r.get("mmsi")
                        b = boats.setdefault(m, {"name": r.get("name") or m, "pts": [], "_k": None})
                        if r.get("name"):
                            b["name"] = r.get("name")
                        k = int(t.timestamp() // 120)
                        hdg = _f(r.get("heading_true_deg"))
                        if hdg is None:
                            hdg = _f(r.get("cog_true_deg"))
                        pt = [int(t.timestamp()), round(n, 1), round(e, 1), None if hdg is None else round(hdg),
                              _f(r.get("sog_kn"))]
                        if k == b["_k"] and b["pts"]:
                            b["pts"][-1] = pt
                        else:
                            b["pts"].append(pt)
                            b["_k"] = k
            except Exception:
                continue
    out = []
    for m, b in boats.items():
        if len(b["pts"]) < 1:
            continue
        out.append({"mmsi": m, "name": b["name"], "pts": b["pts"][-200:]})
    return out


def _load_static(alat, alon):
    def c(lat, lon):
        n, e = ne(lat, lon, alat, alon)
        return [round(n), round(e)]
    out = {}
    try:
        j = json.load(open(os.path.join(BASE, "data", "coast.json")))
        out["coast"] = [[c(p[0], p[1]) for p in w] for w in j["ways"]]
    except Exception:
        out["coast"] = None
    try:
        j = json.load(open(os.path.join(BASE, "data", "depth.json")))
        out["depth"] = {"contour_ft": j["contour_ft"], "contours": [[c(p[0], p[1]) for p in w] for w in j["contours"]],
                        "soundings": [c(p[0], p[1]) + [p[2]] for p in j["soundings"]], "note": j.get("note")}
    except Exception:
        out["depth"] = None
    return out


# swing ring percentiles (the owner, Dec 15 12:04 PM: inner ring 95% by default)
INNER_RING_PCT = 0.95
OUTER_RING_PCT = 0.98


def _pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[i]


def anchor_view():
    return _av_get()


def _build_anchor_view():
    with _lock:
        if _cache["data"] is not None and time.time() - _cache["t"] < 60 and not _anchor_changed():
            return _cache["data"]
        t0, c0 = time.time(), time.process_time()
        now = datetime.now(timezone.utc)
        alat, alon, a = anchor_fix()
        anc = _compute(alat, alon, now)
        anc = _clip_to_mode_anchoring(anc)
        try:
            alat2, alon2, a2 = anchor_fix()
        except Exception:
            alat2, alon2, a2 = alat, alon, a
        if (round(alat2, 6), round(alon2, 6)) != (round(alat, 6), round(alon, 6)) or a2.get("updated_iso") != a.get("updated_iso"):
            # AT-301: refined_anchor.json changed while this (slow) build ran: do not publish a view
            # centred on the old anchor; rebuild from the current fix.
            _build_stats["stale_anchor_drops"] = _build_stats.get("stale_anchor_drops", 0) + 1
            alat, alon, a = alat2, alon2, a2
            anc = _compute(alat, alon, now)
            anc = _clip_to_mode_anchoring(anc)
        full_n = 0
        latest = None
        if anc["since"] is not None and _S.spool_n:
            pts = _thin_spool()
            full_n = _S.hn
            if _S.latest and _S.latest[0] >= anc["since"]:
                lt, lat, lon, hdg = _S.latest
                latest = (datetime.fromtimestamp(lt, timezone.utc), lat, lon, hdg)
        else:
            full, latest = own_track(alat, alon, now)
            pts = downsample(full)
            full_n = len(full)
            full = None
        swing_src = "hist"
        cur = None
        if latest:
            t, lat, lon, hdg = latest
            n, e = ne(lat, lon, alat, alon)
            rn, re_ = roller(n, e, hdg)
            cur = {"t": int(t.timestamp()), "age_s": max(0, round((now - t).total_seconds())),
                   "lat": lat, "lon": lon, "hdg": None if hdg is None else round(hdg, 1),
                   "ant_n": round(n, 1), "ant_e": round(e, 1), "n": round(rn, 1), "e": round(re_, 1),
                   "dist_ft": round(math.hypot(rn, re_), 1),
                   "bearing_deg": round((math.degrees(math.atan2(re_, rn)) + 360) % 360, 1)}
        # one swing definition for the whole app: bow-roller distance from the refined anchor
        # (antenna offset corrected), last 24 h of our own Garmin track, one point per 30 s
        # swing rings: all fixes since anchored (before downsampling), the owner Dec 15, 2026
        if swing_src == "hist" and anc["since"] is not None and _S.spool_n:
            hn, hh = _S.hn, _S.hist
            swing = {"window_h": None, "basis": "since anchored", "n": hn,
                     "median_ft": None if not hn else round(_pct_hist(hh, hn, 0.5), 1),
                     "inner_ft": None if not hn else round(_pct_hist(hh, hn, INNER_RING_PCT), 1),
                     "inner_pct": int(round(INNER_RING_PCT * 100)),
                     "outer_pct": int(round(OUTER_RING_PCT * 100)),
                     "p98_ft": None if not hn else round(_pct_hist(hh, hn, OUTER_RING_PCT), 1),
                     "max_ft": None if not hn else round(_S.maxd, 1)}
        else:
          dd = []
          swing = {"window_h": None, "basis": "since anchored", "n": len(dd),
                 "median_ft": None if not dd else round(_pct(dd, 0.5), 1),
                 "inner_ft": None if not dd else round(_pct(dd, INNER_RING_PCT), 1),
                 "inner_pct": int(round(INNER_RING_PCT * 100)),
                 "outer_pct": int(round(OUTER_RING_PCT * 100)),
                 "p98_ft": None if not dd else round(_pct(dd, OUTER_RING_PCT), 1),
                 "max_ft": None if not dd else round(max(dd), 1)}
        data = {
            "swing": swing,
            "generated": int(now.timestamp()),
            "anchor": {"lat": alat, "lon": alon, "updated": a.get("updated_iso"), "name": a.get("name")},
            "chain_reach_ft": _chain_reach_ft(),
            "track": pts, "step_s": STEP_S, "hours": None, "swing_hours": None, "ais_range_ft": AIS_RANGE_FT,
            "track_points_full": full_n,
            "anchored_since": None if anc["since"] is None else datetime.fromtimestamp(anc["since"], timezone.utc).astimezone(ET).isoformat(timespec="seconds"),
            "anchored_since_epoch": None if anc["since"] is None else int(anc["since"]),
            "anchored_since_partial": bool(anc["partial"]),
            "anchored_since_away_ft": anc["away_ft"],
            "current": cur, "gnss": gnss(),
            "ais": ais_tracks(alat, alon, now),
            "static": _load_static(alat, alon),
        }
        _cache["t"] = time.time()
        _cache["data"] = data
        _cache["akey"] = _akey(alat, alon, a)
        _build_stats["builds"] += 1
        _build_stats["last_s"] = round(time.time() - t0, 2)
        _build_stats["last_cpu_s"] = round(time.process_time() - c0, 2)
        _release()
        return data


# Non-blocking serving (Dec 15, 2026): the since-anchored scan is heavy on a cold start, so it runs in a
# background thread. Requests return the last built data at once; before the first build finishes they get
# a light placeholder (no track) instead of waiting.
_av_build_lock = threading.Lock()
_av_started = {"bg": False}


# Idle backoff (Dec 22, 2026, the owner approved): while a browser has used the app in the last
# AV_ACTIVE_S seconds the rebuild keeps its usual pace (checked every 5 s, rebuilt once >= 30 s old, and
# _build_anchor_view itself rebuilds at most once a minute). When no browser has hit the app for longer,
# the view is rebuilt only every AV_IDLE_REFRESH_S (10 min), which is enough for the background
# NoForeignLand AIS-list lookups. Any client request calls note_client(), which wakes this loop (and the
# server's compose loop) through Events, so a stale view is rebuilt within seconds of someone opening
# the app; requests keep serving the last built data meanwhile (stale-while-revalidate).
AV_ACTIVE_S = 120.0
AV_IDLE_REFRESH_S = 600.0
_client_seen = {"t": 0.0}
_av_wake = threading.Event()
_compose_wake = threading.Event()


def note_client():
    _client_seen["t"] = time.time()
    _av_wake.set()
    _compose_wake.set()


def client_active():
    return time.time() - _client_seen["t"] < AV_ACTIVE_S


def av_builds():
    return _build_stats["builds"]


def av_data_time():
    return _cache["t"]


def _anchor_changed():
    try:
        k = anchor_key_now()
        return _cache["data"] is not None and k is not None and _cache.get("akey") not in (None, k)
    except Exception:
        return False


def _av_refresh_loop():
    # Hang fix (Dec 16, 2026): no os.nice(19) on this thread. A niced thread that holds the Python GIL gets
    # preempted by the kernel and every request thread then waits for it (priority inversion); it also made the
    # cold-start scan crawl for over an hour while request threads were busy.
    time.sleep(8)   # let the server answer its first requests before the cold scan starts
    while True:
        _av_wake.clear()
        try:
            limit = 30 if client_active() else AV_IDLE_REFRESH_S
            if _cache["data"] is None or time.time() - _cache["t"] >= limit or _anchor_changed():
                with _av_build_lock:
                    limit = 30 if client_active() else AV_IDLE_REFRESH_S
                    if _cache["data"] is None or time.time() - _cache["t"] >= limit or _anchor_changed():
                        before = _build_stats["builds"]
                        _build_anchor_view()
                        if _build_stats["builds"] != before:
                            _compose_wake.set()   # new anchor data: recompose the served body
        except Exception:
            pass
        _av_wake.wait(5 if client_active() else 15)


def _av_start_bg():
    # Hang fix (Dec 16, 2026): only the app server runs the rebuild. The neighbor-anchors worker process imports
    # this module too; its own rebuild truncated the shared .scan spool file every 10 min.
    if os.path.basename(sys.argv[0] if sys.argv else "") != "server.py":
        return
    if not _av_started["bg"]:
        _av_started["bg"] = True
        threading.Thread(target=_av_refresh_loop, name="anchor-view-refresh", daemon=True).start()


# AT-301 (Dec 24, 2026): the served Anchor view is the last completed background build. A build can take
# minutes (full rescan), so after refined_anchor.json changed (e.g. the 7:25 AM ET Example anchorage B
# overwrite and the 7:34 AM ET restore of the Example anchorage pin) the map kept drawing the previous
# anchor. Now, when the file no longer matches the built anchor, the cached view is recentred on the
# current fix at request time (pure coordinate shift, a few ms) until the background rebuild lands.
def _akey(lat, lon, a):
    return (round(float(lat), 7), round(float(lon), 7), a.get("updated_iso"), a.get("name"))


_re_cache = {"src": None, "akey": None, "data": None}


def anchor_key_now():
    try:
        lat, lon, a = anchor_fix()
        return _akey(lat, lon, a)
    except Exception:
        return None


def _shift_view(d, alat, alon, a):
    old = d.get("anchor") or {}
    olat, olon = float(old["lat"]), float(old["lon"])
    dn, _ = ne(olat, olon, alat, alon)
    _, de = ne(olat, olon, alat, alon)
    r1 = lambda v: None if v is None else round(v + dn, 1)
    r0 = lambda v: None if v is None else round(v + dn)
    e1 = lambda v: None if v is None else round(v + de, 1)
    e0 = lambda v: None if v is None else round(v + de)
    out = dict(d)
    out["anchor"] = {"lat": alat, "lon": alon, "updated": a.get("updated_iso"), "name": a.get("name")}
    out["track"] = [[p[0], r0(p[1]), e0(p[2])] + list(p[3:]) for p in (d.get("track") or [])]
    cur = d.get("current")
    if cur and cur.get("lat") is not None:
        c = dict(cur)
        for k, f in (("ant_n", r1), ("n", r1), ("ant_e", e1), ("e", e1)):
            if c.get(k) is not None:
                c[k] = f(c[k])
        n, e = ne(c["lat"], c["lon"], alat, alon)
        rn, re_ = roller(n, e, c.get("hdg"))
        c.update({"ant_n": round(n, 1), "ant_e": round(e, 1), "n": round(rn, 1), "e": round(re_, 1),
                  "dist_ft": round(math.hypot(rn, re_), 1),
                  "bearing_deg": round((math.degrees(math.atan2(re_, rn)) + 360) % 360, 1)})
        out["current"] = c
    ais = []
    for b in d.get("ais") or []:
        if isinstance(b, dict):
            b = dict(b)
            b["pts"] = [[p[0], r1(p[1]), e1(p[2])] + list(p[3:]) for p in (b.get("pts") or [])]
        ais.append(b)
    out["ais"] = ais
    st = d.get("static") or {}
    ns = dict(st)
    if st.get("coast"):
        ns["coast"] = [[[r0(p[0]), e0(p[1])] for p in w] for w in st["coast"]]
    dep = st.get("depth")
    if isinstance(dep, dict):
        nd = dict(dep)
        if dep.get("contours"):
            nd["contours"] = [[[r0(p[0]), e0(p[1])] for p in w] for w in dep["contours"]]
        if dep.get("soundings"):
            nd["soundings"] = [[r0(p[0]), e0(p[1])] + list(p[2:]) for p in dep["soundings"]]
        ns["depth"] = nd
    out["static"] = ns
    # swing rings: exact distances of every track point since anchored, from the kept track spool when it
    # belongs to the cached build; otherwise from the (thinned) returned track.
    dd = []
    try:
        if not _lock.locked() and _S.anchor == (round(olat, 6), round(olon, 6)) and _S.spool_n:
            with open(_SPOOL, "rb") as fh:
                raw = fh.read(_S.spool_n * _REC.size)
            for tt, rn, re_, hdg in _REC.iter_unpack(raw[:len(raw) // _REC.size * _REC.size]):
                dd.append(math.hypot(rn + dn, re_ + de))
    except Exception:
        dd = []
    if not dd:
        dd = [math.hypot(p[1], p[2]) for p in out["track"] if p[1] is not None and p[2] is not None]
    sw = dict(d.get("swing") or {})
    if dd and sw:
        sw.update({"n": len(dd), "median_ft": round(_pct(dd, 0.5), 1),
                   "inner_ft": round(_pct(dd, INNER_RING_PCT), 1),
                   "p98_ft": round(_pct(dd, OUTER_RING_PCT), 1), "max_ft": round(max(dd), 1)})
        out["swing"] = sw
    out["recentered_from"] = {"lat": olat, "lon": olon, "name": old.get("name")}
    return out


def _av_get():
    _av_start_bg()
    d = _cache["data"]
    if d is not None:
        try:
            alat, alon, a = anchor_fix()
            key = _akey(alat, alon, a)
            old = d.get("anchor") or {}
            if old.get("lat") is not None and key != _akey(old["lat"], old["lon"],
                                                            {"updated_iso": old.get("updated"), "name": old.get("name")}):
                if _re_cache["src"] is d and _re_cache["akey"] == key:
                    return _re_cache["data"]
                nd = _shift_view(d, alat, alon, a)
                _re_cache.update({"src": d, "akey": key, "data": nd})
                _av_wake.set()
                return nd
        except Exception:
            pass
        return d
    try:
        alat, alon, a = anchor_fix()
    except Exception:
        alat = alon = None
        a = {}
    return {"swing": None, "generated": int(time.time()),
            "anchor": {"lat": alat, "lon": alon, "updated": a.get("updated_iso"), "name": a.get("name")},
            "chain_reach_ft": _chain_reach_ft(),
            "track": [], "step_s": STEP_S, "hours": None, "swing_hours": None, "ais_range_ft": AIS_RANGE_FT,
            "anchored_since": None, "anchored_since_partial": False, "loading": True,
            "current": None, "gnss": gnss(), "ais": [], "static": {"coast": None, "depth": None}}


_av_start_bg()
