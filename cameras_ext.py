"""Cameras tab backend for the Boat dashboard app: Blink cameras (added Dec 19, 2026).

Owner-only: server.py checks owner role (and refuses Tailscale Funnel visitors) before calling anything here.
blinkpy lives in ~/boat-dashboard-app/blink-venv, while server.py runs on system Python, so every Blink call goes
through blink_helper.py run with the venv's python (JSON request on stdin, JSON reply on stdout).
Media is cached in ~/boat-dashboard-app/state/blink_cache/ and served from there; Blink tokens never reach the browser.
"""
import json, os, re, subprocess, threading, time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

APP = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(APP, "blink-venv", "bin", "python")
HELPER = os.path.join(APP, "blink_helper.py")
CACHE = os.path.join(APP, "state", "blink_cache")
META_TTL = 180          # metadata cache, seconds
CLIP_DAYS = 60
MAX_CLIPS = 40          # clips listed in the tab
KEEP_CLIP_FILES = 30    # mp4 files kept on disk
KEEP_THUMB_FILES = 120
MAX_CACHE_BYTES = 150 * 1024 * 1024
ET = ZoneInfo("America/Nassau")

_lock = threading.Lock()
_meta = {"t": 0.0, "v": None}
_media_locks = {}
_media_locks_guard = threading.Lock()


def _helper(req, timeout=120):
    os.makedirs(CACHE, mode=0o700, exist_ok=True)
    p = subprocess.run([VENV_PY, HELPER], input=json.dumps(req), capture_output=True, text=True,
                       timeout=timeout, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    try:
        return json.loads(p.stdout or "{}")
    except Exception:
        return {"ok": False, "error": "Blink helper failed"}


def _et(iso):
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(ET).isoformat(timespec="seconds")
    except Exception:
        return None


def _et_epoch(ts):
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts), ET).isoformat(timespec="seconds")
    except Exception:
        return None


_SRC = {"pir": "Motion", "snapshot": "Snapshot", "liveview": "Live view"}


def _public(m):
    cams = []
    for c in m.get("cameras", []):
        cams.append({
            "name": c["name"], "camera_id": str(c["camera_id"]), "network": c.get("network"),
            "type": c.get("type"), "battery": c.get("battery"), "battery_voltage": c.get("battery_voltage"),
            "wifi_strength": c.get("wifi_strength"), "temperature_f": c.get("temperature_f"),
            "temperature_c": c.get("temperature_c"), "motion_enabled": c.get("motion_enabled"),
            "armed": c.get("armed"),
            "thumb_updated": _et_epoch(c.get("thumb_ts")), "thumb_ts": c.get("thumb_ts"),
            "thumb_url": "/api/cameras/thumb?camera=%s&v=%s" % (c["camera_id"], c.get("thumb_ts") or 0),
        })
    clips = []
    for v in m.get("clips", [])[:MAX_CLIPS]:
        clips.append({
            "id": v["id"], "camera": v.get("camera"), "time_et": _et(v.get("created_at")),
            "created_at": v.get("created_at"), "source": v.get("source"),
            "kind": _SRC.get(v.get("source"), (v.get("source") or "").title()),
            "length_s": v.get("length_s"),
            "thumb_url": "/api/cameras/thumb?clip=%s" % v["id"],
            "video_url": "/api/cameras/clip?id=%s" % v["id"],
        })
    return {
        "ok": True, "networks": m.get("networks", []), "cameras": cams, "clips": clips,
        "clips_total": len(m.get("clips", [])), "clip_days": m.get("days"),
        "fetched_et": datetime.fromtimestamp(_meta["t"], ET).isoformat(timespec="seconds"),
        "cache_seconds": META_TTL,
    }


def meta(refresh=False):
    with _lock:
        if not refresh and _meta["v"] is not None and time.time() - _meta["t"] < META_TTL:
            return _public(_meta["v"])
        m = _helper({"cmd": "meta", "days": CLIP_DAYS})
        if not m.get("ok"):
            if _meta["v"] is not None:
                out = _public(_meta["v"])
                out["stale"] = True
                out["error"] = m.get("error")
                return out
            return {"ok": False, "error": m.get("error") or "Blink unavailable", "networks": [], "cameras": [], "clips": []}
        _meta["v"] = m
        _meta["t"] = time.time()
        prune()
        return _public(m)


def _raw_meta():
    if _meta["v"] is None or time.time() - _meta["t"] >= META_TTL:
        meta(refresh=False)
    return _meta["v"]


def _mlock(key):
    with _media_locks_guard:
        return _media_locks.setdefault(key, threading.Lock())


def _valid_jpeg(p):
    try:
        with open(p, "rb") as f:
            return f.read(2) == b"\xff\xd8"
    except OSError:
        return False


def camera_thumb(camera_id):
    if not re.fullmatch(r"\d{1,20}", str(camera_id or "")):
        return None
    m = _raw_meta()
    if not m:
        return None
    cam = next((c for c in m.get("cameras", []) if str(c["camera_id"]) == str(camera_id)), None)
    if cam is None:
        return None
    dest = os.path.join(CACHE, "cam_%s_%s.jpg" % (camera_id, cam.get("thumb_ts") or 0))
    with _mlock(dest):
        if not _valid_jpeg(dest):
            r = _helper({"cmd": "thumb", "camera_id": str(camera_id), "dest": dest}, timeout=90)
            if not r.get("ok") or not _valid_jpeg(dest):
                return None
    return dest


def clip_thumb(clip_id):
    if not re.fullmatch(r"\d{1,25}", str(clip_id or "")):
        return None
    m = _raw_meta()
    v = next((x for x in (m or {}).get("clips", []) if x["id"] == str(clip_id)), None)
    if v is None or not v.get("thumbnail"):
        return None
    dest = os.path.join(CACHE, "clip_%s.jpg" % clip_id)
    with _mlock(dest):
        if not _valid_jpeg(dest):
            r = _helper({"cmd": "clip_thumb", "path": v["thumbnail"], "dest": dest}, timeout=90)
            if not r.get("ok") or not _valid_jpeg(dest):
                return None
    return dest


def clip_video(clip_id):
    if not re.fullmatch(r"\d{1,25}", str(clip_id or "")):
        return None
    dest = os.path.join(CACHE, "clip_%s.mp4" % clip_id)
    with _mlock(dest):
        if not (os.path.exists(dest) and os.path.getsize(dest) > 0):
            m = _raw_meta()
            v = next((x for x in (m or {}).get("clips", []) if x["id"] == str(clip_id)), None)
            if v is None or not v.get("media"):
                return None
            r = _helper({"cmd": "clip", "path": v["media"], "dest": dest}, timeout=180)
            if not r.get("ok") or not os.path.exists(dest):
                return None
        try:
            os.utime(dest, None)
        except OSError:
            pass
    prune()
    return dest


def snap(camera_id=None, name=None):
    m = _raw_meta()
    cams = (m or {}).get("cameras", [])
    cam = None
    if camera_id is not None:
        cam = next((c for c in cams if str(c["camera_id"]) == str(camera_id)), None)
    if cam is None and name:
        cam = next((c for c in cams if c["name"].lower() == str(name).lower()), None)
    if cam is None:
        return 400, {"ok": False, "error": "unknown camera"}
    cid = str(cam["camera_id"])
    tmp = os.path.join(CACHE, "snap_%s.jpg" % cid)
    with _mlock("snap_" + cid):
        r = _helper({"cmd": "snap", "camera_id": cid, "dest": tmp}, timeout=150)
    if not r.get("ok"):
        return 502, {"ok": False, "error": r.get("error") or "snapshot failed"}
    new_ts = r.get("thumb_ts") or int(time.time())
    final = os.path.join(CACHE, "cam_%s_%s.jpg" % (cid, new_ts))
    try:
        os.replace(tmp, final)
    except OSError:
        pass
    with _lock:
        if _meta["v"] is not None:
            for c in _meta["v"].get("cameras", []):
                if str(c["camera_id"]) == cid:
                    c["thumb_ts"] = new_ts
    prune()
    return 200, {"ok": True, "camera": cam["name"], "camera_id": cid,
                 "updated": bool(r.get("thumb_ts") and r.get("before_ts") and r["thumb_ts"] > r["before_ts"]),
                 "thumb_updated": _et_epoch(new_ts),
                 "thumb_url": "/api/cameras/thumb?camera=%s&v=%s" % (cid, new_ts)}


def prune():
    try:
        files = []
        for fn in os.listdir(CACHE):
            p = os.path.join(CACHE, fn)
            if os.path.isfile(p):
                st = os.stat(p)
                files.append((p, fn, st.st_mtime, st.st_size))
    except OSError:
        return
    # stale partial downloads
    for p, fn, mt, sz in files:
        if (fn.endswith(".part") and time.time() - mt > 600) or fn.startswith("snap_"):
            try: os.remove(p)
            except OSError: pass
    # old camera thumbnails: keep only the newest per camera
    cams = {}
    for p, fn, mt, sz in files:
        mm = re.fullmatch(r"cam_(\d+)_(\d+)\.jpg", fn)
        if mm:
            cams.setdefault(mm.group(1), []).append((mt, p))
    for cid, lst in cams.items():
        for mt, p in sorted(lst)[:-1]:
            try: os.remove(p)
            except OSError: pass
    def trim(pattern, keep):
        lst = sorted([(mt, p) for p, fn, mt, sz in files if re.fullmatch(pattern, fn) and os.path.exists(p)])
        for mt, p in lst[:-keep] if len(lst) > keep else []:
            try: os.remove(p)
            except OSError: pass
    trim(r"clip_\d+\.mp4", KEEP_CLIP_FILES)
    trim(r"clip_\d+\.jpg", KEEP_THUMB_FILES)
    # total size cap: drop oldest mp4s first
    try:
        cur = [(os.stat(os.path.join(CACHE, fn)).st_mtime, os.path.join(CACHE, fn), os.stat(os.path.join(CACHE, fn)).st_size)
               for fn in os.listdir(CACHE) if os.path.isfile(os.path.join(CACHE, fn))]
    except OSError:
        return
    total = sum(x[2] for x in cur)
    for mt, p, sz in sorted(x for x in cur if x[1].endswith(".mp4")):
        if total <= MAX_CACHE_BYTES:
            break
        try:
            os.remove(p); total -= sz
        except OSError:
            pass
