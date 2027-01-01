#!/usr/bin/env python3
"""Blink helper for the Boat dashboard app Cameras tab (Dec 19, 2026).

Runs under ~/boat-dashboard-app/blink-venv (where blinkpy is installed); server.py runs on system Python and
calls this as a subprocess. One JSON request on stdin, one JSON reply on stdout.
Media (JPEG/MP4) is written to files in ~/boat-dashboard-app/state/blink_cache/. Blink tokens never leave the Pi:
credentials live in ~/boat-dashboard-app/state/blink_cred.json (0600) and refreshed tokens are saved back there.

Requests:
  {"cmd": "meta", "days": 60}                  -> networks, cameras, clips
  {"cmd": "thumb", "camera_id": 123, "dest": p} -> camera thumbnail JPEG -> dest
  {"cmd": "snap", "camera_id": 123, "dest": p}  -> take new snapshot, wait, download -> dest
  {"cmd": "clip_thumb", "path": "/api/...", "dest": p}
  {"cmd": "clip", "path": "/api/...", "dest": p}
"""
import asyncio, json, os, sys, time, fcntl, logging
from datetime import datetime, timedelta, timezone
from aiohttp import ClientSession
from blinkpy.blinkpy import Blink
from blinkpy.auth import Auth
from blinkpy import api

APP = os.path.expanduser("~/boat-dashboard-app")
CRED = APP + "/state/blink_cred.json"
LOCK = APP + "/state/blink_cred.lock"
CACHE = APP + "/state/blink_cache"


def save_cred(blink):
    attrs = {k: v for k, v in blink.auth.login_attributes.items() if k not in ("password", "2fa_code")}
    if not attrs.get("refresh_token"):
        return
    tmp = CRED + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(attrs, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CRED)


def write_bytes(dest, data):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)


def ts_from_thumb(url):
    try:
        q = url.split("?", 1)[1]
        for part in q.split("&"):
            if part.startswith("ts="):
                return int(part[3:])
    except Exception:
        pass
    return None


def find_camera(blink, camera_id):
    for name, c in blink.cameras.items():
        if str(c.camera_id) == str(camera_id):
            return name, c
    return None, None


async def fetch_media(blink, url):
    r = await api.http_get(blink, url=url, stream=True, json=False)
    if r is None:
        return None, None, None
    data = await r.read()
    return r.status, r.headers.get("Content-Type"), data


def base_url(blink):
    return blink.urls.base_url


async def meta(blink, req):
    days = int(req.get("days") or 60)
    nets = []
    for name, s in blink.sync.items():
        nets.append({"name": name, "network_id": s.network_id, "armed": bool(s.arm),
                     "status": s.attributes.get("status")})
    cams = []
    for name, c in blink.cameras.items():
        a = c.attributes
        net = next((n["name"] for n in nets if str(n["network_id"]) == str(c.network_id)), None)
        cams.append({
            "name": name, "camera_id": c.camera_id, "network": net, "network_id": c.network_id,
            "type": c.camera_type or a.get("type"),
            "battery": a.get("battery"), "battery_voltage": a.get("battery_voltage"),
            "wifi_strength": a.get("wifi_strength"),
            "temperature_f": a.get("temperature"), "temperature_c": a.get("temperature_c"),
            "motion_enabled": a.get("motion_enabled"), "motion_detected": a.get("motion_detected"),
            "armed": getattr(c, "arm", None),
            "thumb_ts": ts_from_thumb(c.thumbnail or ""),
        })
    since = (datetime.now() - timedelta(days=days)).strftime("%Y/%m/%d %H:%M:%S")
    vids = await blink.get_videos_metadata(since=since, stop=5)
    clips = []
    for v in vids:
        if v.get("deleted"):
            continue
        clips.append({
            "id": str(v.get("id")), "camera": v.get("device_name"), "created_at": v.get("created_at"),
            "source": v.get("source"), "event_type": v.get("event_type"),
            "length_s": v.get("clip_length"), "watched": v.get("watched"),
            "thumbnail": v.get("thumbnail"), "media": v.get("media"),
        })
    clips.sort(key=lambda x: x["created_at"] or "", reverse=True)
    return {"ok": True, "networks": nets, "cameras": cams, "clips": clips, "days": days}


async def run(req):
    cmd = req.get("cmd")
    if not os.path.exists(CRED):
        return {"ok": False, "error": "Blink is not linked (no credentials)"}
    session = ClientSession()
    blink = Blink(session=session)
    lf = open(LOCK, "a")
    fcntl.flock(lf, fcntl.LOCK_EX)
    try:
        blink.auth = Auth(json.load(open(CRED)), no_prompt=True, session=session)
        try:
            started = await blink.start()
        except Exception as e:
            return {"ok": False, "error": "Blink login failed: %s" % type(e).__name__}
        if not started or not blink.available:
            return {"ok": False, "error": "Blink unavailable"}
        if cmd == "meta":
            return await meta(blink, req)
        if cmd in ("thumb", "snap"):
            name, c = find_camera(blink, req.get("camera_id"))
            if c is None:
                return {"ok": False, "error": "unknown camera"}
            before = ts_from_thumb(c.thumbnail or "")
            if cmd == "snap":
                ret = await api.request_new_image(blink, c.network_id, c.camera_id, camera_type=c.camera_type)
                # wait for the new thumbnail (command id), up to ~40 s
                cid = ret.get("id") if isinstance(ret, dict) else None
                if cid:
                    for _ in range(20):
                        await asyncio.sleep(2)
                        try:
                            st = await api.request_command_status(blink, c.network_id, cid)
                        except Exception:
                            st = None
                        if isinstance(st, dict) and st.get("complete"):
                            break
                for _ in range(8):
                    await blink.refresh(force=True)
                    now = ts_from_thumb(c.thumbnail or "")
                    if now and (before is None or now > before):
                        break
                    await asyncio.sleep(2)
            r = await c.get_thumbnail()
            if r is None or r.status != 200:
                return {"ok": False, "error": "thumbnail unavailable"}
            data = await r.read()
            if not data.startswith(b"\xff\xd8"):
                return {"ok": False, "error": "thumbnail not JPEG"}
            write_bytes(req["dest"], data)
            return {"ok": True, "camera": name, "bytes": len(data), "thumb_ts": ts_from_thumb(c.thumbnail or ""),
                    "before_ts": before}
        if cmd in ("clip", "clip_thumb"):
            path = req.get("path") or ""
            if not path.startswith("/"):
                return {"ok": False, "error": "bad media path"}
            st, ct, data = await fetch_media(blink, base_url(blink) + path)
            if st != 200 or not data:
                return {"ok": False, "error": "media unavailable (HTTP %s)" % st}
            write_bytes(req["dest"], data)
            return {"ok": True, "bytes": len(data), "content_type": ct}
        return {"ok": False, "error": "unknown cmd"}
    finally:
        try:
            save_cred(blink)
        except Exception:
            pass
        fcntl.flock(lf, fcntl.LOCK_UN)
        lf.close()
        await session.close()


def main():
    logging.basicConfig(level=logging.ERROR)
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except Exception:
        req = {}
    os.makedirs(CACHE, mode=0o700, exist_ok=True)
    try:
        out = asyncio.run(run(req))
    except Exception as e:
        out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    sys.stdout.write(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
