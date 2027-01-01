"""Album art for the Music tab Now Playing card and Home mini player (the owner asked, Dec 21, 2026).

GET /api/music/art?artist=..&album=..&track=..
Looks up the cover on the free, keyless iTunes Search API, caches the JPEG under
state/album_art_cache/<sha1>.jpg and serves it. Misses are remembered as <sha1>.miss for 6 h.
Network trouble (offline) returns 404 without writing a miss, so art appears once the boat is back online.
Only https://*.mzstatic.com/ image URLs returned by the iTunes API are ever downloaded.
"""
import hashlib, json, os, re, threading, time, unicodedata
import urllib.parse, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE, "state", "album_art_cache")
MISS_TTL_S = 6 * 3600
MAX_BYTES = 512 * 1024
TIMEOUT_S = 4.5
OFFLINE_BACKOFF_S = 60
UA = "BoatBoatApp/1.0 (album art cache)"

_locks_guard = threading.Lock()
_locks = {}
_offline_until = [0.0]
_net_sem = threading.BoundedSemaphore(3)


def _norm(s):
    s = "" if s is None else str(s)
    s = unicodedata.normalize("NFKC", s).replace("\x00", " ").strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s[:200]


def _cmp(s):
    s = _norm(s)
    s = re.sub(r"\((deluxe|explicit|clean|bonus[^)]*|remaster[^)]*|expanded[^)]*)\)|\[(deluxe|explicit|clean)[^\]]*\]", " ", s)
    s = re.sub(r"\s-\s(single|ep)$", "", s)
    s = re.sub(r"[^\w]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def cache_key(artist, album, track):
    a, b, t = _norm(artist), _norm(album), _norm(track)
    if not b and not t:
        return None
    if not a and not b:
        return None
    # Garbage query strings (e.g. undecodable bytes) must not match arbitrary iTunes results.
    if (a and not _cmp(a)) or (b and not _cmp(b)) or (not b and t and not _cmp(t)):
        return None
    raw = "\x1f".join([a, b, t if not b else ""])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _key_lock(k):
    with _locks_guard:
        lk = _locks.get(k)
        if lk is None:
            lk = _locks[k] = threading.Lock()
        return lk


def _fetch(url, limit):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        if getattr(r, "status", 200) != 200:
            raise IOError("http %s" % getattr(r, "status", "?"))
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


def _search(term, entity):
    q = urllib.parse.urlencode({"term": term, "media": "music", "entity": entity, "limit": 3})
    data = _fetch("https://itunes.apple.com/search?" + q, 512 * 1024)
    j = json.loads(data.decode("utf-8", "replace"))
    res = j.get("results") if isinstance(j, dict) else None
    return [x for x in (res or []) if isinstance(x, dict)]


def _score(r, artist, album, track, song):
    ra, rc, rn = _cmp(r.get("artistName")), _cmp(r.get("collectionName")), _cmp(r.get("trackName"))
    a, b, t = _cmp(artist), _cmp(album), _cmp(track)
    s = 0
    if a:
        if ra == a:
            s += 4
        elif ra and (a in ra or ra in a):
            s += 2
        else:
            return -1
    if b:
        if rc == b:
            s += 4
        elif rc and (b in rc or rc in b):
            s += 2
        elif not song:
            return -1
    if song and t:
        if rn == t:
            s += 3
        elif rn and (t in rn or rn in t):
            s += 1
        elif not b:
            return -1
    return s


def _pick(results, artist, album, track, song):
    best, best_s = None, 0
    for r in results:
        sc = _score(r, artist, album, track, song)
        if sc > best_s and _safe_art_url(r.get("artworkUrl100")):
            best, best_s = r, sc
    return best


def _safe_art_url(u):
    if not isinstance(u, str) or len(u) > 1000:
        return False
    try:
        p = urllib.parse.urlsplit(u)
    except Exception:
        return False
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "mzstatic.com" or host.endswith(".mzstatic.com")) and not p.username and not p.password


def _art_300(u):
    return re.sub(r"/\d+x\d+bb(\.[a-z]+)?$", "/600x600bb.jpg", u)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _download(u):
    u = _art_300(u)
    if not _safe_art_url(u):
        return None
    req = urllib.request.Request(u, headers={"User-Agent": UA})
    with _opener.open(req, timeout=TIMEOUT_S) as r:
        if getattr(r, "status", 200) != 200:
            return None
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(b"\xff\xd8\xff"):
        return None
    return data


def _lookup(artist, album, track):
    """Returns JPEG bytes, or None for no match. Raises on network failure."""
    a, b, t = (str(x or "").strip()[:200] for x in (artist, album, track))
    hit = None
    if b:
        hit = _pick(_search(" ".join(x for x in (a, b) if x), "album"), a, b, t, False)
    if hit is None and t:
        hit = _pick(_search(" ".join(x for x in (a, t) if x), "song"), a, b, t, True)
    if hit is None:
        return None
    return _download(hit.get("artworkUrl100"))


def _atomic_write(path, data):
    tmp = path + ".tmp%d" % threading.get_ident()
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def get_art(artist, album, track):
    """Returns (jpeg_bytes or None)."""
    try:
        k = cache_key(artist, album, track)
        if not k:
            return None
        jpg = os.path.join(CACHE_DIR, k + ".jpg")
        miss = os.path.join(CACHE_DIR, k + ".miss")
        if os.path.isfile(jpg):
            with open(jpg, "rb") as f:
                return f.read()
        try:
            if os.path.isfile(miss) and time.time() - os.path.getmtime(miss) < MISS_TTL_S:
                return None
        except OSError:
            pass
        if time.time() < _offline_until[0]:
            return None
        with _key_lock(k):
            if os.path.isfile(jpg):
                with open(jpg, "rb") as f:
                    return f.read()
            if not _net_sem.acquire(timeout=6):
                return None
            try:
                data = _lookup(artist, album, track)
            except Exception:
                _offline_until[0] = time.time() + OFFLINE_BACKOFF_S
                return None
            finally:
                _net_sem.release()
            os.makedirs(CACHE_DIR, exist_ok=True)
            if data:
                _atomic_write(jpg, data)
                try:
                    os.remove(miss)
                except OSError:
                    pass
                return data
            _atomic_write(miss, b"")
            return None
    except Exception:
        return None
