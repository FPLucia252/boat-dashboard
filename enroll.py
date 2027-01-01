"""Device enrollment and owner sessions for the Boat dashboard app.

Stores only ~/boat-dashboard-app/data/devices.json (token hashes, names, tiers, invites, PIN hash).
Never commands any boat system. Tokens are random; only SHA-256 hashes are stored.
"""
import hashlib, hmac, ipaddress, json, os, secrets, tempfile, threading, time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(BASE, "data", "devices.json")
ET = ZoneInfo("America/Nassau")
INVITE_TTL = 30 * 60
PIN_DAYS = 30
COOKIE = "boat_dev"
_lock = threading.RLock()
TS_NET = ipaddress.ip_network("100.64.0.0/10")


def _now_iso():
    return datetime.now(timezone.utc).astimezone(ET).isoformat(timespec="seconds")


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def load():
    try:
        with open(STORE) as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("devices", [])
    d.setdefault("invites", [])
    d.setdefault("pin", None)
    return d


def save(d):
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(STORE), prefix=".devices.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE)


def is_tailscale(ip):
    try:
        a = ipaddress.ip_address(ip)
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a in TS_NET
    except Exception:
        return False


# --- Tailscale node identity (the owner approved Dec 16, 2026 3:53 PM ET) ---
# Display only: the owner decision for Tailscale clients is unchanged (source IP in 100.64.0.0/10,
# taken from the TCP peer address, never from a header). whois names the Tailscale node.
TS_SEEN = os.path.join(BASE, "data", "tailscale_seen.json")
TS_TTL = 600
TS_NEG_TTL = 60
_ts_cache = {}
_ts_lock = threading.Lock()


def ts_whois(ip):
    """{'id','name','user'} for a Tailscale source IP, or None. Cached."""
    if not is_tailscale(ip):
        return None
    try:
        a = ipaddress.ip_address(ip)
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        key = str(a)
    except Exception:
        return None
    now = time.time()
    with _ts_lock:
        c = _ts_cache.get(key)
        if c and c[0] > now:
            return c[1]
    res = None
    try:
        import subprocess
        out = subprocess.run(["tailscale", "whois", "--json", key], capture_output=True, text=True, timeout=5)
        if out.returncode == 0:
            j = json.loads(out.stdout)
            n = j.get("Node") or {}
            u = j.get("UserProfile") or {}
            name = n.get("ComputedName") or (n.get("Name") or "").split(".")[0]
            if name:
                res = {"id": n.get("StableID") or str(n.get("ID") or name), "name": name,
                       "user": u.get("DisplayName") or u.get("LoginName") or ""}
    except Exception:
        res = None
    with _ts_lock:
        _ts_cache[key] = (now + (TS_TTL if res else TS_NEG_TTL), res)
        if len(_ts_cache) > 200:
            for k in [k for k, v in _ts_cache.items() if v[0] <= now]:
                _ts_cache.pop(k, None)
    if res:
        _ts_record(res, key)
    return res


def _ts_load():
    try:
        with open(TS_SEEN) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _ts_record(node, ip):
    try:
        with _lock:
            d = _ts_load()
            old = d.get(node["id"]) or {}
            if old and time.time() - (old.get("last_seen_epoch") or 0) < 60 and old.get("name") == node["name"]:
                return
            d[node["id"]] = {"id": node["id"], "name": node["name"], "user": node.get("user", ""), "ip": ip,
                             "first_seen_et": old.get("first_seen_et") or _now_iso(),
                             "last_seen_et": _now_iso(), "last_seen_epoch": time.time()}
            items = sorted(d.items(), key=lambda kv: kv[1].get("last_seen_epoch") or 0, reverse=True)[:50]
            d = dict(items)
            os.makedirs(os.path.dirname(TS_SEEN), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(TS_SEEN), prefix=".tsseen.", suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump(d, f, indent=1)
            os.replace(tmp, TS_SEEN)
    except Exception:
        pass


def ts_seen_list():
    with _lock:
        d = _ts_load()
    out = [{k: v.get(k) for k in ("id", "name", "user", "first_seen_et", "last_seen_et", "last_seen_epoch")} for v in d.values()]
    out.sort(key=lambda x: x.get("last_seen_epoch") or 0, reverse=True)
    return out


def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200000).hex()


def _find(d, tok):
    if not tok:
        return None
    h = _h(tok)
    for dev in d["devices"]:
        if hmac.compare_digest(dev.get("token_hash", ""), h) and not dev.get("revoked"):
            return dev
    return None


def _pin_recent(dev):
    t = dev.get("pin_ok_epoch")
    return bool(t) and (time.time() - t) < PIN_DAYS * 86400


# --- Tailscale Funnel public read-only view (the owner approved Dec 19, 2026) ---
# Funnel proxies public internet traffic to 127.0.0.1:8088 and marks it with the
# "Tailscale-Funnel-Request" header. Any request carrying that header is always a
# read-only guest, whatever its TCP peer address, cookies or PIN state.
FUNNEL_HEADER = "tailscale-funnel-request"


def is_funnel(headers):
    """True if the request carries Tailscale-Funnel-Request (any letter case)."""
    if headers is None:
        return False
    try:
        for k in headers.keys():
            if str(k).lower() == FUNNEL_HEADER:
                return True
    except Exception:
        pass
    try:
        return headers.get("Tailscale-Funnel-Request") is not None
    except Exception:
        return False


def funnel_session():
    """Session for public Funnel visitors: always read-only guest."""
    try:
        pin_set = bool(load().get("pin"))
    except Exception:
        pin_set = True
    return {"role": "guest", "via": "funnel", "device": None, "enrolled": False,
            "pin_set": pin_set, "tailscale": False, "funnel": True}


def session(ip, cookie_tok, touch=True, funnel=False):
    """Returns dict: role owner|guest, via, device (public), enrolled."""
    if funnel:
        return funnel_session()
    with _lock:
        d = load()
        dev = _find(d, cookie_tok)
        if dev and touch:
            last = dev.get("last_seen_epoch") or 0
            if time.time() - last > 60:
                dev["last_seen_epoch"] = time.time()
                dev["last_seen_et"] = _now_iso()
                save(d)
        if is_tailscale(ip):
            role, via = "owner", "tailscale"
        elif dev and dev.get("tier") == "owner" and _pin_recent(dev):
            role, via = "owner", "owner device with PIN"
        else:
            role, via = "guest", "enrolled " + dev.get("tier", "guest") if dev else "not enrolled"
        pub = None
        if dev:
            pub = {"id": dev["id"], "name": dev["name"], "tier": dev.get("tier", "guest"),
                   "pin_recent": _pin_recent(dev), "welcome_pending": not dev.get("welcome_seen")}
        out = {"role": role, "via": via, "device": pub, "enrolled": bool(dev),
                "pin_set": bool(d.get("pin")), "tailscale": is_tailscale(ip)}
    if out["tailscale"]:
        node = ts_whois(ip)
        if node:
            out["ts_node"] = {"id": node["id"], "name": node["name"], "user": node["user"]}
    return out


def new_invite():
    with _lock:
        d = load()
        tok = secrets.token_urlsafe(18)
        now = time.time()
        d["invites"] = [i for i in d.get("invites", []) if i["expires"] > now and not i.get("used")][-20:]
        d["invites"].append({"hash": _h(tok), "expires": now + INVITE_TTL, "used": False, "created_et": _now_iso()})
        save(d)
        return tok, INVITE_TTL


def invite_valid(tok):
    d = load()
    h = _h(tok or "")
    return any(hmac.compare_digest(i["hash"], h) and not i.get("used") and i["expires"] > time.time() for i in d.get("invites", []))


def enroll(invite_tok, name):
    name = (name or "").strip()[:40]
    if not name:
        raise ValueError("Please give this phone a name.")
    with _lock:
        d = load()
        h = _h(invite_tok or "")
        inv = next((i for i in d.get("invites", []) if hmac.compare_digest(i["hash"], h)), None)
        if not inv or inv.get("used") or inv["expires"] < time.time():
            raise ValueError("This enrollment link has expired or was already used. Ask for a new one.")
        inv["used"] = True
        inv["used_et"] = _now_iso()
        tok = secrets.token_urlsafe(32)
        dev = {"id": secrets.token_hex(4), "name": name, "tier": "guest", "token_hash": _h(tok),
               "enrolled_et": _now_iso(), "last_seen_et": _now_iso(), "last_seen_epoch": time.time(),
               "revoked": False, "welcome_seen": False}
        d["devices"].append(dev)
        save(d)
        return tok, dev


def set_tier(dev_id, tier):
    if tier not in ("guest", "owner"):
        raise ValueError("tier must be guest or owner")
    with _lock:
        d = load()
        for dev in d["devices"]:
            if dev["id"] == dev_id and not dev.get("revoked"):
                dev["tier"] = tier
                if tier == "guest":
                    dev.pop("pin_ok_epoch", None)
                save(d)
                return dev
        raise ValueError("no such phone")


def revoke(dev_id):
    with _lock:
        d = load()
        for dev in d["devices"]:
            if dev["id"] == dev_id and not dev.get("revoked"):
                dev["revoked"] = True
                dev["revoked_et"] = _now_iso()
                save(d)
                return dev
        raise ValueError("no such phone")


def set_pin(pin, current=None, first_ok=False):
    pin = str(pin or "")
    if not (pin.isdigit() and 4 <= len(pin) <= 12):
        raise ValueError("PIN must be 4 to 12 digits.")
    with _lock:
        d = load()
        if d.get("pin"):
            p = d["pin"]
            if not current or not hmac.compare_digest(_pin_hash(str(current), p["salt"]), p["hash"]):
                raise ValueError("Current PIN is wrong.")
        elif not first_ok:
            raise ValueError("Set the first PIN over Tailscale.")
        salt = secrets.token_hex(16)
        d["pin"] = {"salt": salt, "hash": _pin_hash(pin, salt), "set_et": _now_iso()}
        save(d)


def check_pin(cookie_tok, pin):
    with _lock:
        d = load()
        if not d.get("pin"):
            raise ValueError("No PIN has been set yet. An owner sets it over Tailscale.")
        dev = _find(d, cookie_tok)
        if not dev:
            raise ValueError("This phone is not enrolled. Enroll it first with an owner link.")
        if dev.get("tier") != "owner":
            raise ValueError("This phone is not an owner phone.")
        p = d["pin"]
        fails = dev.get("pin_fails", [])
        fails = [t for t in fails if time.time() - t < 900]
        if len(fails) >= 5:
            raise ValueError("Too many wrong PINs. Try again in 15 minutes.")
        if not hmac.compare_digest(_pin_hash(str(pin or ""), p["salt"]), p["hash"]):
            fails.append(time.time())
            dev["pin_fails"] = fails
            save(d)
            raise ValueError("Wrong PIN.")
        dev["pin_fails"] = []
        dev["pin_ok_epoch"] = time.time()
        dev["pin_ok_et"] = _now_iso()
        save(d)
        return dev


def welcome_seen(cookie_tok):
    with _lock:
        d = load()
        dev = _find(d, cookie_tok)
        if dev:
            dev["welcome_seen"] = True
            save(d)


def list_devices():
    d = load()
    out = []
    for dev in d["devices"]:
        out.append({"id": dev["id"], "name": dev["name"], "tier": dev.get("tier", "guest"),
                    "enrolled_et": dev.get("enrolled_et"), "last_seen_et": dev.get("last_seen_et"),
                    "last_seen_epoch": dev.get("last_seen_epoch"),
                    "revoked": bool(dev.get("revoked")), "revoked_et": dev.get("revoked_et"),
                    "pin_ok_et": dev.get("pin_ok_et")})
    return {"devices": out, "pin_set": bool(d.get("pin"))}
