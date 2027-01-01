"""Public read-only (Tailscale Funnel) visitor log + share QR codes for the Owners tab.

Added Dec 22, 2026 (the owner asked to see visitors to the public read-only app, and for an
easy copy link + QR code for the read-only version and a Starlink Wi-Fi QR for guests).

- note(handler): called from Handler.do_GET. Records ONLY requests that carry the
  Tailscale-Funnel-Request header (enroll.is_funnel). Never records owner / LAN / private
  Tailscale visits. Never raises, never blocks the response (disk writes and IP geolocation
  happen on a background thread).
- Sessions/visits: same visitor IP + User-Agent within a 30-minute idle window = one visit.
- Persisted to state/funnel_visitors.json (90 days, max 2,000 visits), geo cache in
  state/visitor_geo_cache.json (30-day TTL).
- owner_payload(): JSON for owner-only GET /api/owner/visitors.
- public_qr_svg(ref): SVG QR for the public read-only URL (optional ?ref= tag).
- wifi_qr_svg(): bytes of state/starlink_wifi_qr.svg (generated off-boat; password never in code).
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import hashlib
import html
import ipaddress
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "state")
STORE = os.path.join(STATE, "funnel_visitors.json")
GEO_STORE = os.path.join(STATE, "visitor_geo_cache.json")
WIFI_QR = os.path.join(STATE, "starlink_wifi_qr.svg")

PUBLIC_URL = _boat_config.get("BOAT_PUBLIC_URL")
TZ = ZoneInfo("America/Nassau")
IDLE_S = 30 * 60
KEEP_S = 90 * 86400
MAX_SESSIONS = 2000
GEO_TTL = 30 * 86400
GEO_NEG_TTL = 3600

_lock = threading.RLock()
_sessions = []          # list of dicts, oldest first
_loaded = False
_dirty = False
_geo = {}               # ip -> {"t": epoch, "loc": str or None}
_geo_loaded = False
_geo_dirty = False
_geo_pending = []       # ips waiting for lookup
_geo_queued = set()
_wake = threading.Event()
_started = False

_ASSET_EXT = (".js", ".css", ".png", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf", ".webp",
              ".jpg", ".jpeg", ".gif", ".map", ".mp3", ".mp4", ".json", ".txt", ".webmanifest")

# Order matters: first match wins.
_TAB_RULES = [
    (r"^/$", "Home"), (r"^/index\.html$", "Home"),
    (r"^/api/data$", "Home"), (r"^/api/env$", "Home"), (r"^/api/tides$", "Home"),
    (r"^/api/wind$", "Home"), (r"^/api/attention-history$", "Home"), (r"^/api/grok-usage$", "Home"),
    (r"^/api/anchor-light$", "Home"),
    (r"^/api/power", "Power"), (r"^/api/gen/history$", "Power"),
    (r"^/api/anchor", "Anchor"), (r"^/api/neighbor-anchors$", "Anchor"), (r"^/api/ais-nfl$", "Anchor"),
    (r"^/api/gnss$", "Anchor"), (r"^/api/drag", "Anchor"),
    (r"^/api/weather", "Weather"),
    (r"^/api/polars", "Polars"),
    (r"^/api/fridge", "Refrigeration"), (r"^/api/freezer", "Refrigeration"), (r"^/api/refrig", "Refrigeration"),
    (r"^/api/wm", "Water"), (r"^/api/water", "Water"),
    (r"^/static/engine-hours\.json$", "Engines"), (r"^/static/engine-oil\.json$", "Engines"),
    (r"^/api/engine", "Engines"),
    (r"^/api/starlink", "Starlink"),
    (r"^/api/music", "Music"), (r"^/api/player", "Music"),
    (r"^/api/reports", "Reports"), (r"^/static/reports/", "Reports"),
]
_TAB_RULES = [(re.compile(p), t) for p, t in _TAB_RULES]

_PREVIEW_RE = re.compile(r"facebookexternalhit|facebot|whatsapp|telegrambot|twitterbot|slackbot|discordbot|"
                         r"linkedinbot|skypeuripreview|embedly|iframely|pinterest|redditbot|vkshare|preview|"
                         r"applebot|imessage|bitlybot|quora link|nuzzel|outbrain|snapchat|viber|line/", re.I)
_BOT_RE = re.compile(r"bot\b|bot/|bot;|crawl|spider|slurp|curl/|wget/|python-requests|python-urllib|python/|go-http-client|"
                     r"scrapy|httpclient|okhttp|java/|libwww|headless|phantom|monitor|uptime|scan|checker/|cms-checker|"
                     r"aiohttp|zgrab|censys|shodan|masscan|nuclei|nikto|sqlmap|httpx|selenium|playwright|puppeteer|"
                     r"feedfetch|apache-http|node-fetch|axios/|got/|winhttp|powershell|nmap|dirbuster|gobuster|"
                     r"expanse|palo alto|internetmeasurement|leakix|netcraft", re.I)

# Single-request HTML-only probes (AT-303, Dec 24, 2026): a visit with one recorded request that only
# fetched the Home page (never ran the app's JS, which always calls /api/* and other tabs) is treated as a
# scanner once it is > 60 s old -- except phones/tablets, where a person can open the link once and leave.
PROBE_AGE_S = 60
_PERSONAL_DEVICES = ("iPhone", "iPad", "Android", "Android tablet")


def is_preview(ua):
    return bool(_PREVIEW_RE.search(ua or ""))


def is_bot_ua(ua):
    """True for automated bots/scanners/crawlers (NOT link-preview fetchers, which are allowed on pages)."""
    ua = (ua or "").strip()
    if not ua:
        return True
    if _PREVIEW_RE.search(ua):
        return False
    if _BOT_RE.search(ua):
        return True
    return not ua.lower().startswith("mozilla/")


def funnel_block_bot(headers, path):
    """Public Funnel only: True if this request should be refused with 403 (bot/scanner UA)."""
    try:
        if not _is_funnel(headers):
            return False
        ua = headers.get("User-Agent") or ""
        if is_preview(ua):
            return (path or "/").startswith("/api/")
        return is_bot_ua(ua)
    except Exception:
        return False


# ------------------------------------------------------------------ helpers
def _now():
    return time.time()


def _iso(ts):
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds")


def _atomic_write(path, obj, mode=0o600):
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w") as f:
            json.dump(obj, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _load():
    global _loaded, _sessions, _geo_loaded, _geo
    with _lock:
        if not _loaded:
            try:
                with open(STORE) as f:
                    d = json.load(f)
                _sessions = [s for s in (d.get("sessions") or []) if isinstance(s, dict)]
            except Exception:
                _sessions = []
            _loaded = True
        if not _geo_loaded:
            try:
                with open(GEO_STORE) as f:
                    g = json.load(f)
                _geo = g if isinstance(g, dict) else {}
            except Exception:
                _geo = {}
            _geo_loaded = True


def sanitize_ref(v):
    """Keep up to 32 safe chars: letters, digits, space, . _ -"""
    if not v:
        return ""
    v = urllib.parse.unquote_plus(str(v))
    v = re.sub(r"[^A-Za-z0-9 ._-]+", "", v).strip()
    v = re.sub(r"\s+", " ", v)
    return v[:32]


def _parse_ip(s):
    s = (s or "").strip()
    if not s:
        return None
    if s.startswith("["):
        s = s[1:].split("]", 1)[0]
    elif s.count(":") == 1 and "." in s:
        s = s.split(":", 1)[0]
    try:
        a = ipaddress.ip_address(s.split("%", 1)[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a
    except Exception:
        return None


def _is_public(a):
    return a is not None and a.is_global


def client_ip(headers, peer):
    xff = ""
    xri = ""
    try:
        xff = headers.get("X-Forwarded-For") or ""
        xri = headers.get("X-Real-IP") or ""
    except Exception:
        pass
    parts = [_parse_ip(p) for p in xff.split(",") if p.strip()]
    for a in parts:  # left-most non-private
        if _is_public(a):
            return str(a)
    a = _parse_ip(xri)
    if a is not None and (_is_public(a) or not parts):
        return str(a)
    for a in parts:
        if a is not None:
            return str(a)
    a = _parse_ip(peer)
    return str(a) if a is not None else (peer or "")


def device_label(ua):
    """Returns (label, is_bot)."""
    ua = ua or ""
    if not ua.strip():
        return "Bot", True
    if _PREVIEW_RE.search(ua):
        return "Link preview", True
    if _BOT_RE.search(ua):
        return "Bot", True
    if "iPad" in ua:
        return "iPad", False
    if "iPhone" in ua or "iPod" in ua:
        return "iPhone", False
    if "Android" in ua:
        return "Android tablet" if ("Tablet" in ua or "Mobile" not in ua) else "Android", False
    if "Windows" in ua:
        return "Windows", False
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "Mac", False
    if "CrOS" in ua:
        return "Chromebook", False
    if "Linux" in ua or "X11" in ua:
        return "Linux", False
    if "Mozilla/" not in ua:
        return "Bot", True
    return "Other", False


def tab_for(path):
    for rx, t in _TAB_RULES:
        if rx.match(path):
            return t
    return None


def _ignored(path):
    low = path.lower()
    if low in ("/static/engine-hours.json", "/static/engine-oil.json"):
        return False
    if low.startswith("/static/reports/") and low.endswith(".html"):
        return False
    if low.startswith(("/css/", "/js/", "/leaflet/", "/fonts/")):
        return True
    if low.endswith(_ASSET_EXT):
        return True
    if low in ("/api/music/art", "/api/player/art", "/api/cameras/thumb", "/healthz", "/manifest.json"):
        return True
    return False


# ------------------------------------------------------------------ recording
def _is_funnel(headers):
    try:
        import enroll
        return bool(enroll.is_funnel(headers))
    except Exception:
        try:
            return headers.get("Tailscale-Funnel-Request") is not None
        except Exception:
            return False


def note(handler):
    """Record a public Funnel request. Safe to call for every GET; returns quickly."""
    global _dirty
    try:
        if not _is_funnel(handler.headers):
            return
        raw = handler.path or "/"
        path, _, query = raw.partition("?")
        path = path or "/"
        if _ignored(path):
            return
        ua = (handler.headers.get("User-Agent") or "")[:400]
        ip = client_ip(handler.headers, handler.client_address[0] if handler.client_address else "")
        ref = ""
        if path in ("/", "/index.html") and query:
            try:
                q = urllib.parse.parse_qs(query, keep_blank_values=False, max_num_fields=20)
            except Exception:
                q = {}
            ref = sanitize_ref((q.get("ref") or q.get("from") or [""])[0])
        tab = tab_for(path)
        if tab is None and path.startswith("/static/reports/"):
            tab = "Reports"
        now = _now()
        _load()
        start_bg()
        with _lock:
            s = None
            for cand in reversed(_sessions):
                if cand.get("ip") == ip and cand.get("ua") == ua:
                    if now - float(cand.get("last_seen", 0)) <= IDLE_S:
                        s = cand
                    break
            if s is None:
                dev, bot = device_label(ua)
                s = {"id": hashlib.sha1(("%s|%s|%f" % (ip, ua, now)).encode()).hexdigest()[:12],
                     "ip": ip, "ua": ua, "device": dev, "is_bot": bot,
                     "first_seen": now, "last_seen": now, "hits": 0, "tabs": [], "ref": ""}
                _sessions.append(s)
            s["last_seen"] = max(float(s.get("last_seen", now)), now)
            s["hits"] = int(s.get("hits", 0)) + 1
            if ref and not s.get("ref"):
                s["ref"] = ref
            if tab and tab not in s["tabs"]:
                s["tabs"].append(tab)
            if path.startswith("/api/"):
                s["api"] = True
            _prune_locked(now)
            _dirty = True
            _queue_geo_locked(ip)
        _wake.set()
    except Exception:
        pass


def note_blocked(handler):
    """Count a bot/scanner request refused on the public Funnel (AT-303). Stored as a bot visit."""
    global _dirty
    try:
        if not _is_funnel(handler.headers):
            return
        ua = (handler.headers.get("User-Agent") or "")[:400]
        ip = client_ip(handler.headers, handler.client_address[0] if handler.client_address else "")
        now = _now()
        _load()
        start_bg()
        with _lock:
            s = None
            for cand in reversed(_sessions):
                if cand.get("ip") == ip and cand.get("ua") == ua:
                    if cand.get("blocked") and now - float(cand.get("last_seen", 0)) <= IDLE_S:
                        s = cand
                    break
            if s is None:
                s = {"id": hashlib.sha1(("blk|%s|%s|%f" % (ip, ua, now)).encode()).hexdigest()[:12],
                     "ip": ip, "ua": ua, "device": "Link preview" if is_preview(ua) else "Bot", "is_bot": True,
                     "blocked": True, "first_seen": now, "last_seen": now, "hits": 0, "tabs": [], "ref": ""}
                _sessions.append(s)
            s["last_seen"] = max(float(s.get("last_seen", now)), now)
            s["hits"] = int(s.get("hits", 0)) + 1
            _prune_locked(now)
            _dirty = True
            _queue_geo_locked(ip)
        _wake.set()
    except Exception:
        pass


def classify(s, now):
    """Returns (device, is_bot, bot_reason) evaluated live, so tightened rules apply to old records."""
    ua = s.get("ua") or ""
    dev, bot = device_label(ua)
    if s.get("blocked"):
        return ("Link preview" if is_preview(ua) else "Bot"), True, "blocked"
    if bot:
        return dev, True, ("preview" if dev == "Link preview" else "ua")
    hits = int(s.get("hits", 0))
    tabs = list(s.get("tabs") or [])
    ran_app = bool(s.get("api")) or hits > 1 or any(t != "Home" for t in tabs)
    if not ran_app and dev not in _PERSONAL_DEVICES \
            and now - float(s.get("last_seen", 0)) > PROBE_AGE_S:
        return "Bot", True, "probe"
    return dev, False, ""


def _prune_locked(now):
    global _sessions
    cutoff = now - KEEP_S
    if _sessions and float(_sessions[0].get("last_seen", 0)) < cutoff:
        _sessions = [s for s in _sessions if float(s.get("last_seen", 0)) >= cutoff]
    if len(_sessions) > MAX_SESSIONS:
        _sessions = sorted(_sessions, key=lambda s: float(s.get("last_seen", 0)))[-MAX_SESSIONS:]


# ------------------------------------------------------------------ geolocation (background only)
def _queue_geo_locked(ip):
    a = _parse_ip(ip)
    if not _is_public(a):
        return
    g = _geo.get(ip)
    if g:
        age = _now() - float(g.get("t", 0))
        if age < (GEO_TTL if g.get("loc") else GEO_NEG_TTL):
            return
    if ip not in _geo_queued and len(_geo_pending) < 500:
        _geo_pending.append(ip)
        _geo_queued.add(ip)


def _fmt_loc(city, region, country):
    parts = []
    for p in (city, region, country):
        p = (p or "").strip()
        if p and p not in parts:
            parts.append(p)
    return ", ".join(parts[:3]) or None


def geo_lookup(ip):
    """Blocking lookup; only called from the background thread (and tests)."""
    ua = {"User-Agent": "boat-dashboard-app-visitor-geo/1.0"}
    try:
        req = urllib.request.Request("https://ipwho.is/" + urllib.parse.quote(ip), headers=ua)
        with urllib.request.urlopen(req, timeout=8) as r:
            j = json.loads(r.read(65536).decode("utf-8", "replace"))
        if j.get("success"):
            return _fmt_loc(j.get("city"), j.get("region"), j.get("country"))
    except Exception:
        pass
    try:
        req = urllib.request.Request("http://ip-api.com/json/" + urllib.parse.quote(ip) +
                                     "?fields=status,country,regionName,city,isp", headers=ua)
        with urllib.request.urlopen(req, timeout=8) as r:
            j = json.loads(r.read(65536).decode("utf-8", "replace"))
        if j.get("status") == "success":
            return _fmt_loc(j.get("city"), j.get("regionName"), j.get("country"))
    except Exception:
        pass
    return None


def _bg_loop():
    global _dirty, _geo_dirty
    last_save = 0
    while True:
        _wake.wait(5)
        _wake.clear()
        try:
            while True:
                with _lock:
                    ip = _geo_pending.pop(0) if _geo_pending else None
                if ip is None:
                    break
                loc = geo_lookup(ip)
                with _lock:
                    _geo[ip] = {"t": _now(), "loc": loc}
                    _geo_queued.discard(ip)
                    _geo_dirty = True
            now = _now()
            with _lock:
                if _dirty and now - last_save >= 2:
                    _prune_locked(now)
                    snap = {"sessions": list(_sessions), "saved": _iso(now)}
                    _dirty = False
                    save_v = True
                else:
                    save_v = False
                if _geo_dirty:
                    gsnap = dict(_geo)
                    _geo_dirty = False
                    save_g = True
                else:
                    save_g = False
            if save_v:
                _atomic_write(STORE, snap)
                last_save = now
            if save_g:
                # drop stale geo entries
                gsnap = {k: v for k, v in gsnap.items() if now - float(v.get("t", 0)) < GEO_TTL * 2}
                _atomic_write(GEO_STORE, gsnap)
            with _lock:
                if _dirty:
                    _wake.set()
        except Exception:
            pass


def start_bg():
    global _started
    with _lock:
        if _started:
            return
        _started = True
    _load()
    # look up any stored public IPs missing from the geo cache
    with _lock:
        for s in _sessions:
            _queue_geo_locked(s.get("ip", ""))
    threading.Thread(target=_bg_loop, name="funnel-visitors", daemon=True).start()


# ------------------------------------------------------------------ owner API
def _day_start(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def owner_payload():
    _load()
    start_bg()
    now = _now()
    today0 = _day_start(datetime.fromtimestamp(now, TZ))
    starts = {"today": today0, "d7": today0 - timedelta(days=6), "d30": today0 - timedelta(days=29)}
    with _lock:
        sess = list(_sessions)
        geo = dict(_geo)
    summ = {}
    for k, st in starts.items():
        t0 = st.timestamp()
        rows = [s for s in sess if not classify(s, now)[1] and float(s.get("last_seen", 0)) >= t0]
        uniq = {(s.get("ip"), s.get("ua")) for s in rows}
        summ[k] = {"unique": len(uniq), "visits": len(rows)}
    bots = sum(1 for s in sess if classify(s, now)[1] and float(s.get("last_seen", 0)) >= starts["d30"].timestamp())
    blocked30 = sum(1 for s in sess if s.get("blocked") and float(s.get("last_seen", 0)) >= starts["d30"].timestamp())
    recent = sorted(sess, key=lambda s: float(s.get("last_seen", 0)), reverse=True)[:200]
    out = []
    for s in recent:
        fs = float(s.get("first_seen", 0))
        ls = float(s.get("last_seen", fs))
        ip = s.get("ip", "")
        a = _parse_ip(ip)
        g = geo.get(ip) or {}
        if not _is_public(a):
            loc = "Local / private network"
        else:
            loc = g.get("loc") or ""
        dev_, bot_, why_ = classify(s, now)
        out.append({
            "bot_reason": why_, "blocked": bool(s.get("blocked")),
            "first_seen": _iso(fs), "last_seen": _iso(ls),
            "duration_s": int(max(0, ls - fs)),
            "device": dev_, "is_bot": bot_,
            "location": loc, "ref": s.get("ref") or "",
            "tabs": list(s.get("tabs") or []), "hits": int(s.get("hits", 0)),
        })
    return {"summary": summ, "bot_visits_30d": bots, "blocked_bot_visits_30d": blocked30, "public_url": PUBLIC_URL,
            "recent": out, "total_stored": len(sess), "generated": _iso(now),
            "wifi_qr": os.path.exists(WIFI_QR),
            "wifi_ssid": wifi_ssid()}


# ------------------------------------------------------------------ QR codes
def _qr_matrix(text):
    from qrcode_vendor import QRCode
    from qrcode_vendor.constants import ERROR_CORRECT_M
    q = QRCode(error_correction=ERROR_CORRECT_M, box_size=1, border=0)
    q.add_data(text)
    q.make(fit=True)
    return q.get_matrix()


def qr_svg(text, border=4):
    m = _qr_matrix(text)
    n = len(m)
    size = n + border * 2
    parts = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                x2 = x
                while x2 < n and row[x2]:
                    x2 += 1
                parts.append("M%d %dh%dv1h-%dz" % (x + border, y + border, x2 - x, x2 - x))
                x = x2
            else:
                x += 1
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" shape-rendering="crispEdges" '
            'role="img"><rect width="100%%" height="100%%" fill="#ffffff"/><path fill="#000000" d="%s"/></svg>'
            % (size, size, "".join(parts))).encode("utf-8")


def public_url(ref=""):
    ref = sanitize_ref(ref)
    return PUBLIC_URL + ("?ref=" + urllib.parse.quote(ref, safe="") if ref else "")


def public_qr_svg(ref=""):
    return qr_svg(public_url(ref))


def wifi_qr_svg():
    try:
        with open(WIFI_QR, "rb") as f:
            return f.read()
    except OSError:
        return None


SSID_STORE = os.path.join(STATE, "starlink_wifi_ssid.txt")


def wifi_ssid():
    """Network name only (never the password), from state/starlink_wifi_ssid.txt."""
    try:
        with open(SSID_STORE) as f:
            return f.read().strip()[:64] or None
    except OSError:
        return None
