#!/usr/bin/env python3
"""Boat dashboard Blink login (step 2): finish 2FA in a separate process.
Reads the 6-digit code from stdin. Restores the pending OAuth state saved by blink_login.py
(cookies + csrf + PKCE verifier + hardware_id), submits the code, and on success saves
credentials (no password) to ~/boat-dashboard-app/state/blink_cred.json (0600) and removes the pending file."""
import asyncio, json, os, sys, time, logging
from http.cookies import SimpleCookie
from aiohttp import ClientSession
from yarl import URL
from blinkpy.blinkpy import Blink
from blinkpy.auth import Auth

STATE = os.path.expanduser("~/boat-dashboard-app/state")
PENDING = os.path.join(STATE, "blink_pending_auth.json")
CRED = os.path.join(STATE, "blink_cred.json")

def write_private(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=2)
    os.chmod(path, 0o600)

async def main():
    code = "".join(ch for ch in sys.stdin.read() if ch.isdigit())
    out = {}
    if len(code) < 4:
        print(json.dumps({"result": "error", "detail": "no code on stdin"})); return
    if not os.path.exists(PENDING):
        print(json.dumps({"result": "error", "detail": "no pending auth"})); return
    p = json.load(open(PENDING))
    session = ClientSession()
    for c in p.get("cookies", []):
        sc = SimpleCookie()
        sc[c["key"]] = c["value"]
        m = sc[c["key"]]
        m["domain"] = c.get("domain") or "api.oauth.blink.com"
        m["path"] = c.get("path") or "/"
        if c.get("secure"):
            m["secure"] = True
        session.cookie_jar.update_cookies(sc, URL("https://" + (c.get("domain") or "api.oauth.blink.com").lstrip(".") + "/"))
    blink = Blink(session=session)
    blink.auth = Auth({"username": p["username"], "hardware_id": p["hardware_id"]}, no_prompt=True, session=session)
    blink.auth._oauth_csrf_token = p["oauth_csrf_token"]
    blink.auth._oauth_code_verifier = p["oauth_code_verifier"]
    try:
        ok = await blink.send_2fa_code(code)
        out["send_2fa_returned"] = ok
        if ok and blink.auth.refresh_token:
            attrs = {k: v for k, v in blink.auth.login_attributes.items() if k not in ("password", "2fa_code")}
            write_private(CRED, attrs)
            os.remove(PENDING)
            out["result"] = "logged_in"
            out["cred_saved"] = CRED
            out["available"] = blink.available
            out["networks"] = {n: list(s.cameras.keys()) for n, s in blink.sync.items()}
            out["cameras"] = {n: {"type": getattr(c, "camera_type", None), "network": getattr(c, "network_id", None)} for n, c in blink.cameras.items()}
        else:
            out["result"] = "2fa_failed"
    except Exception as e:
        out["result"] = "exception"; out["detail"] = f"{type(e).__name__}: {e}"
    finally:
        await session.close()
    print(json.dumps(out, indent=2, default=str))

logging.basicConfig(level=logging.WARNING)
asyncio.run(main())
