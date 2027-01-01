#!/usr/bin/env python3
"""Boat dashboard Blink login (step 1). Reads the password from stdin only.
On 2FA: saves pending OAuth state (cookies, csrf, PKCE verifier, hardware_id; NO password)
to ~/boat-dashboard-app/state/blink_pending_auth.json (0600).
On direct success: saves credentials to ~/boat-dashboard-app/state/blink_cred.json (0600)."""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import asyncio, json, os, sys, time, logging
import aiohttp
from aiohttp import ClientSession
from blinkpy.blinkpy import Blink
from blinkpy.auth import Auth, BlinkTwoFARequiredError, LoginError
from blinkpy import api

STATE = os.path.expanduser("~/boat-dashboard-app/state")
PENDING = os.path.join(STATE, "blink_pending_auth.json")
CRED = os.path.join(STATE, "blink_cred.json")
USER = _boat_config.get("BOAT_BLINK_EMAIL")

def write_private(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=2)
    os.chmod(path, 0o600)

def dump_cookies(session):
    out = []
    for c in session.cookie_jar:
        out.append({"key": c.key, "value": c.value, "domain": c["domain"], "path": c["path"] or "/",
                    "secure": bool(c["secure"]), "expires": c["expires"]})
    return out

CAPTURE = {}
_orig_signin = api.oauth_signin

async def signin_capture(auth, email, password, csrf_token):
    # Wrap the session.post used by oauth_signin to record status/body (no password logged).
    orig_post = auth.session.post
    def post(url, *a, **kw):
        class Ctx:
            async def __aenter__(self_):
                self_.cm = orig_post(url, *a, **kw)
                resp = await self_.cm.__aenter__()
                try:
                    txt = await resp.text()
                except Exception:
                    txt = ""
                CAPTURE["signin_status"] = resp.status
                CAPTURE["signin_location"] = resp.headers.get("Location", "")[:200]
                try:
                    j = json.loads(txt) if txt else None
                except Exception:
                    j = None
                if isinstance(j, dict):
                    CAPTURE["signin_body_keys"] = sorted(j.keys())
                    CAPTURE["signin_body"] = {k: v for k, v in j.items() if k not in ("password",)}
                else:
                    CAPTURE["signin_body_text"] = txt[:400]
                return resp
            async def __aexit__(self_, *exc):
                return await self_.cm.__aexit__(*exc)
        c = Ctx()
        class Awaitable:
            def __await__(self_):
                return c.__aenter__().__await__()
            async def __aenter__(self_):
                return await c.__aenter__()
            async def __aexit__(self_, *exc):
                return await c.__aexit__(*exc)
        return Awaitable()
    auth.session.post = post
    try:
        return await _orig_signin(auth, email, password, csrf_token)
    finally:
        auth.session.post = orig_post

api.oauth_signin = signin_capture

def scrub(attrs):
    return {k: v for k, v in attrs.items() if k not in ("password", "2fa_code")}

async def main():
    pw = sys.stdin.read().rstrip("\n")
    if not pw:
        print(json.dumps({"result": "error", "detail": "no password on stdin"})); return
    os.makedirs(STATE, exist_ok=True)
    session = ClientSession()
    blink = Blink(session=session)
    blink.auth = Auth({"username": USER, "password": pw}, no_prompt=True, session=session)
    outcome = {}
    try:
        try:
            ok = await blink.start()
            outcome["start_returned"] = ok
            outcome["result"] = "logged_in"
        except BlinkTwoFARequiredError:
            outcome["result"] = "2fa_required"
        except LoginError as e:
            outcome["result"] = "login_error"; outcome["detail"] = str(e)
        except Exception as e:
            outcome["result"] = "exception"; outcome["detail"] = f"{type(e).__name__}: {e}"
        outcome["signin"] = CAPTURE
        if outcome["result"] == "2fa_required":
            pending = {
                "username": USER,
                "hardware_id": blink.auth.hardware_id,
                "oauth_csrf_token": getattr(blink.auth, "_oauth_csrf_token", None),
                "oauth_code_verifier": getattr(blink.auth, "_oauth_code_verifier", None),
                "cookies": dump_cookies(session),
                "created": time.time(),
                "created_local": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
                "signin": CAPTURE,
            }
            write_private(PENDING, pending)
            outcome["pending_saved"] = PENDING
            outcome["pending_has_csrf"] = bool(pending["oauth_csrf_token"])
            outcome["pending_has_verifier"] = bool(pending["oauth_code_verifier"])
            outcome["cookie_count"] = len(pending["cookies"])
            outcome["cookie_names"] = sorted({c["key"] for c in pending["cookies"]})
        elif outcome["result"] == "logged_in":
            write_private(CRED, scrub(blink.auth.login_attributes))
            outcome["cred_saved"] = CRED
            outcome["available"] = blink.available
            outcome["networks"] = {n: list(s.cameras.keys()) for n, s in blink.sync.items()}
            outcome["cameras"] = list(blink.cameras.keys())
    finally:
        blink.auth.data.pop("password", None)
        await session.close()
    print(json.dumps(outcome, indent=2, default=str))

logging.basicConfig(level=logging.WARNING)
asyncio.run(main())
