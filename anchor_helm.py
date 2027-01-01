#!/usr/bin/env python3
"""Incremental, downsampled Garmin helm-log reader for anchor mode and the fitter.

Helm logs are ~57 MB/day at 1 Hz. Each file is parsed once; afterwards only newly
appended bytes are read. Stored points are one per STEP_S seconds so a multi-day
anchoring stays bounded in memory. Never reads ~/aquamap-relay/anchor.json.
"""
import csv
import math
import os
import threading
from datetime import datetime, timezone

H = os.path.expanduser("~")
HELM_DIR = os.environ.get("BOAT_HELM_LOG_DIR", H + "/helm-log")
STEP_S = 15
# Inference and "no anchoring yet" lookbacks stay short. A current stay may be
# longer; callers pass anchored_since and only those days are read.
DEFAULT_LOOKBACK_S = 6 * 3600
INFER_LOOKBACK_S = 36 * 3600
MARGIN_S = 3600
READ_CHUNK = 65536
RPM_OFF_MAX = 50.0
RPM_STALE_S = 30.0
RPM_AGE_COLS = {
    "sk_port_rpm": ("sk_port_rpm_age_s", "port_rpm_age_s"),
    "sk_stbd_rpm": ("sk_stbd_rpm_age_s", "stbd_rpm_age_s"),
}

_cache = {"dir": None, "files": {}}
_cache_lock = threading.Lock()
_loader = {"thread": None}


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _clean_bytes(data):
    """Drop NUL bytes left by a power cut so csv parsing can continue."""
    if not data:
        return data
    if b"\x00" in data:
        return data.replace(b"\x00", b"")
    return data


def _age_for(r, ix, rpm_col):
    for name in RPM_AGE_COLS.get(rpm_col, ()):
        if name in ix and len(r) > ix[name]:
            return _f(r[ix[name]])
    return None


def _fresh_rpm(r, ix, rpm_col):
    if rpm_col not in ix or len(r) <= ix[rpm_col]:
        return None
    age = _age_for(r, ix, rpm_col)
    if age is not None and age > RPM_STALE_S:
        # Stale held value: ignore it. Blank after engines drop off the bus is normal.
        return None
    return _f(r[ix[rpm_col]])


def _rpm_pair(r, ix):
    known = "sk_port_rpm" in ix or "sk_stbd_rpm" in ix
    port = _fresh_rpm(r, ix, "sk_port_rpm")
    stbd = _fresh_rpm(r, ix, "sk_stbd_rpm")
    return port, stbd, known


def engines_off(port_rpm, stbd_rpm, rpm_known):
    """True when both helm rpm values are blank or at/near 0. Blank is normal with engines off."""
    if not rpm_known:
        return False
    def idle(v):
        return v is None or v <= RPM_OFF_MAX
    return idle(port_rpm) and idle(stbd_rpm)


def both_engines_running(port_rpm, stbd_rpm, rpm_known):
    """True only when both engines are reporting above idle."""
    if not rpm_known:
        return False
    def running(v):
        return v is not None and v > RPM_OFF_MAX
    return running(port_rpm) and running(stbd_rpm)


def point_engines_on(p):
    """True when a stored helm point shows either engine running."""
    if not p or len(p) < 9 or not p[8]:
        return False
    return not engines_off(p[6], p[7], True)


def _malloc_trim():
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _file_update(p, ent):
    """Append newly written Garmin rows, keeping one sample per STEP_S."""
    try:
        st = os.stat(p)
    except OSError:
        return None
    if ent is None or ent["ino"] != st.st_ino or st.st_size < ent["off"]:
        ent = {"ino": st.st_ino, "off": 0, "tail": b"", "ix": None, "hdr_done": False,
               "rows": [], "last_k": None}
    if st.st_size == ent["off"]:
        return ent
    rows = ent["rows"]
    last_k = ent["last_k"]
    latest = ent.get("latest")
    big = False
    pending = ent["tail"]
    try:
        fh = open(p, "rb")
    except OSError:
        return ent
    with fh:
        fh.seek(ent["off"])
        while True:
            piece = fh.read(READ_CHUNK)
            if not piece:
                break
            big = big or len(piece) >= READ_CHUNK
            ent["off"] += len(piece)
            pending += _clean_bytes(piece)
            cut = pending.rfind(b"\n")
            if cut < 0:
                continue
            lines = pending[:cut].split(b"\n")
            pending = pending[cut + 1:]
            text = [_clean_bytes(ln).rstrip(b"\r").decode("utf-8", "replace") for ln in lines]
            if not ent["hdr_done"]:
                if not text:
                    continue
                hdr = next(csv.reader([text[0]]), None)
                ent["hdr_done"] = True
                if hdr:
                    ix = {c: i for i, c in enumerate(hdr)}
                    if "utc" in ix and "lat" in ix and "lon" in ix:
                        ent["ix"] = ix
                text = text[1:]
            ix = ent["ix"]
            if ix is None:
                ent["tail"] = pending
                return ent
            latest, last_k = _consume_rows(text, ix, rows, last_k, latest)
    ent["tail"] = pending
    ent["last_k"] = last_k
    ent["latest"] = latest
    if big:
        _malloc_trim()
    return ent


def _consume_rows(text, ix, rows, last_k, latest):
    try:
        parsed = list(csv.reader(text))
    except csv.Error:
        parsed = []
        for ln in text:
            try:
                row = next(csv.reader([ln]), None)
            except csv.Error:
                continue
            if row:
                parsed.append(row)
    for r in parsed:
        try:
            utc = r[ix["utc"]]
            lat, lon = _f(r[ix["lat"]]), _f(r[ix["lon"]])
        except Exception:
            continue
        if lat is None or lon is None:
            continue
        if "pos_src" in ix and len(r) > ix["pos_src"]:
            src = (r[ix["pos_src"]] or "").strip()
            if src and src != "N2K-can0.3":
                continue
        try:
            ts = datetime.fromisoformat(utc.replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        sog = _f(r[ix["sog_kn"]]) if "sog_kn" in ix and len(r) > ix["sog_kn"] else None
        hdg = _f(r[ix["hdg_true_deg"]]) if "hdg_true_deg" in ix and len(r) > ix["hdg_true_deg"] else None
        aws = _f(r[ix["aws_kn"]]) if "aws_kn" in ix and len(r) > ix["aws_kn"] else None
        port_rpm, stbd_rpm, rpm_known = _rpm_pair(r, ix)
        latest = (lat, lon, ts, sog, hdg, aws, port_rpm, stbd_rpm, rpm_known)
        k = int(ts // STEP_S)
        if k == last_k:
            # Keep the latest raw fix, but do not store every 1 Hz row.
            if rows:
                rows[-1] = latest
            continue
        last_k = k
        rows.append(latest)
    return latest, last_k


def _day_stamps(start_ts, end_ts):
    days = []
    t = datetime.fromtimestamp(start_ts, timezone.utc)
    end = datetime.fromtimestamp(end_ts, timezone.utc)
    while t.date() <= end.date():
        days.append(t.strftime("%Y-%m-%d"))
        t = datetime.fromtimestamp(t.timestamp() + 86400, timezone.utc)
    return days


def _anchoring_since():
    try:
        import anchor_mode
        since, _et = anchor_mode.current_anchored_since()
        return since
    except Exception:
        return None


def start_loader(helm_dir=None, since=None):
    """Warm only the current anchoring, on a daemon thread."""
    t = _loader["thread"]
    if t is not None and t.is_alive():
        return
    if since is None:
        since = _anchoring_since()
    lookback = None if since is not None else DEFAULT_LOOKBACK_S
    th = threading.Thread(
        target=lambda: load_points(helm_dir=helm_dir, since=since, lookback_s=lookback, block=True),
        name="anchor-helm", daemon=True)
    _loader["thread"] = th
    th.start()


def cache_ready(helm_dir=None):
    helm_dir = helm_dir or os.environ.get("BOAT_HELM_LOG_DIR", HELM_DIR)
    return _cache["dir"] == helm_dir and bool(_cache["files"])


def latest_fix(helm_dir=None, now=None):
    """Latest Garmin fix from the tail of today's helm file. Does not scan history."""
    import time
    now = time.time() if now is None else now
    helm_dir = helm_dir or os.environ.get("BOAT_HELM_LOG_DIR", HELM_DIR)
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    path = os.path.join(helm_dir, day + ".csv")
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(max(0, size - READ_CHUNK))
            tail = _clean_bytes(fh.read())
            fh.seek(0)
            header = _clean_bytes(fh.readline()).decode("utf-8", "replace")
    except OSError:
        return None
    hdr = next(csv.reader([header.rstrip("\r\n")]), None)
    if not hdr or "utc" not in hdr or "lat" not in hdr or "lon" not in hdr:
        return None
    ix = {c: i for i, c in enumerate(hdr)}
    lines = tail.split(b"\n")
    if size > READ_CHUNK:
        lines = lines[1:]
    latest = None
    for ln in lines:
        if not ln.strip():
            continue
        r = next(csv.reader([_clean_bytes(ln).rstrip(b"\r").decode("utf-8", "replace")]), None)
        if not r:
            continue
        try:
            lat, lon = _f(r[ix["lat"]]), _f(r[ix["lon"]])
            if lat is None or lon is None:
                continue
            if "pos_src" in ix and len(r) > ix["pos_src"]:
                src = (r[ix["pos_src"]] or "").strip()
                if src and src != "N2K-can0.3":
                    continue
            ts = datetime.fromisoformat(r[ix["utc"]].replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        sog = _f(r[ix["sog_kn"]]) if "sog_kn" in ix and len(r) > ix["sog_kn"] else None
        hdg = _f(r[ix["hdg_true_deg"]]) if "hdg_true_deg" in ix and len(r) > ix["hdg_true_deg"] else None
        aws = _f(r[ix["aws_kn"]]) if "aws_kn" in ix and len(r) > ix["aws_kn"] else None
        port_rpm, stbd_rpm, rpm_known = _rpm_pair(r, ix)
        latest = {"lat": lat, "lon": lon, "t": ts, "sog_kn": sog, "hdg": hdg, "aws_kn": aws,
                  "port_rpm": port_rpm, "stbd_rpm": stbd_rpm, "rpm_known": rpm_known}
    return latest


def load_points(now=None, since=None, helm_dir=None, block=True, lookback_s=None):
    """Return (pts, latest) of downsampled Garmin fixes for a bounded window.

    pts: list of (lat, lon, ts, sog, hdg, aws)
    latest: dict with the newest raw fix, or None
    Without since, only lookback_s (default 6 h) is read. Never a 60-day scan.
    Cached files are kept; a narrower later call does not evict and re-parse.
    """
    import time
    now = time.time() if now is None else now
    helm_dir = helm_dir or os.environ.get("BOAT_HELM_LOG_DIR", HELM_DIR)
    if since is None and lookback_s is None:
        lookback_s = DEFAULT_LOOKBACK_S
    if not block:
        start_loader(helm_dir, since=since)
    if since is not None:
        window_start = float(since) - MARGIN_S
    else:
        window_start = now - float(lookback_s)
    days = _day_stamps(window_start, now)
    with _cache_lock:
        if _cache["dir"] != helm_dir:
            _cache.update({"dir": helm_dir, "files": {}})
        files = _cache["files"]
        paths = [os.path.join(helm_dir, d + ".csv") for d in days]
        pts = []
        for p in paths:
            if not os.path.isfile(p):
                continue
            if not block and p not in files:
                continue
            ent = files.get(p)
            if not block and ent is not None:
                try:
                    if os.path.getsize(p) - ent["off"] > 256_000:
                        continue
                except OSError:
                    continue
            ent = _file_update(p, ent)
            if ent is None:
                continue
            files[p] = ent
            for row in ent["rows"]:
                if row[2] >= window_start:
                    pts.append(row)
        latest_d = latest_fix(helm_dir, now)
        if latest_d is None:
            # Fall back to the newest cached Garmin row if today's tail is empty.
            for p in reversed(paths):
                ent = files.get(p)
                if ent and ent.get("latest"):
                    latest = ent["latest"]
                    latest_d = {"lat": latest[0], "lon": latest[1], "t": latest[2],
                                "sog_kn": latest[3], "hdg": latest[4], "aws_kn": latest[5],
                                "port_rpm": latest[6] if len(latest) > 6 else None,
                                "stbd_rpm": latest[7] if len(latest) > 7 else None,
                                "rpm_known": bool(latest[8]) if len(latest) > 8 else False}
                    break
        return pts, latest_d


def points_since(pts, since):
    if since is None:
        return list(pts)
    s = float(since)
    return [p for p in pts if p[2] >= s]


def reset_cache():
    with _cache_lock:
        _cache.update({"dir": None, "files": {}})
