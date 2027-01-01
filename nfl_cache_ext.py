"""NoForeignLand (NFL) info for the Anchor tab AIS list (the owner asked Dec 22, 2026: "populate the ais to show relevant info from NFL").

Read-only. Uses the public NFL JSON endpoints the NFL map itself loads (/api/v1/boats and /api/v1/boat?boatId=...),
which are not behind the Cloudflare challenge that blocks the NFL HTML pages. Never signs in, follows, or messages.

- Persistent cache: ~/boat-dashboard-app/state/nfl_cache.json (hits kept 14 days, misses 24 h, ambiguous 3 days).
- Background worker (rate-limited) refreshes the NFL boats index about every 6 h and looks up AIS boats seen on
  the Anchor map / neighbor registry, so lookups never block an HTTP response.
- /api/ais-nfl returns the cached metadata keyed by MMSI and by normalized boat name. MMSIs are only JSON keys
  (the AIS payloads already carry them); the UI never prints them.
"""
from __future__ import annotations
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config


import binascii
import json
import math
import os
import re
import ssl
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from typing import Any, Optional

H = os.path.expanduser("~")
APP = os.path.join(H, "boat-dashboard-app")
CACHE = os.path.join(APP, "state", "nfl_cache.json")
NB_OUT_CANDIDATES = [
    os.path.join(APP, "data", "neighbor_anchors.json"),
]

API_BASE = "https://www.noforeignland.com/api/v1"
MAP_BOAT = "https://www.noforeignland.com/map/boat/"
_PAYLOAD_KEY = _boat_config.get("BOAT_NFL_PAYLOAD_KEY").encode("utf-8")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
SELF_NFL_ID = int(_boat_config.get("BOAT_NFL_ID") or "0")
SELF_NAMES = {_boat_config.get("BOAT_NAME").lower()}

HIT_TTL = 14 * 86400
MISS_TTL = 24 * 3600
AMBIG_TTL = 3 * 86400
INDEX_TTL = 6 * 3600
NEAR_NM = 3.0          # Example harbor area around Boat dashboard
PROFILE_GAP_S = 1.5    # rate limit between NFL profile requests
LOOP_S = 60
SEEN_KEEP_S = 3 * 86400

_lock = threading.RLock()
_state: dict[str, Any] = {"version": 1, "entries": {}, "seen": {}, "index_fetched": 0}
_index: dict[str, list] = {}      # normalized name -> [[id, name, lat, lon, slug, last_ms], ...]
_index_by_id: dict[int, list] = {}
_index_t = 0.0
_body_cache: dict[str, Any] = {"sig": None, "body": None}
_started = False
_last_error = ""
_anchor_provider = None
_ais_provider = None
_ais_dims: dict[str, dict] = {}   # mmsi -> {len_ft, motor}
_ais_dims_t = 0.0
FAR_NM = 10.0   # unique-name match whose NFL pin is farther than this must agree with AIS length


def _refresh_ais_dims() -> None:
    """AIS static data (length overall, ship type) from local Signal K, for checking far NFL name matches."""
    global _ais_dims, _ais_dims_t
    if time.time() - _ais_dims_t < 600:
        return
    try:
        with urllib.request.urlopen("http://localhost:3000/signalk/v1/api/vessels", timeout=20) as r:
            d = json.load(r)
        out = {}
        for k, v in (d or {}).items():
            if not isinstance(v, dict):
                continue
            mm = str(v.get("mmsi") or k.replace("urn:mrn:imo:mmsi:", "")).strip()
            des = v.get("design") or {}
            L = (des.get("length") or {}).get("value")
            loa = None
            if isinstance(L, dict):
                loa = L.get("overall") or L.get("hull")
            elif isinstance(L, (int, float)):
                loa = L
            st = ((des.get("aisShipType") or {}).get("value") or {})
            sid = st.get("id") if isinstance(st, dict) else None
            out[mm] = {"len_ft": float(loa) / 0.3048 if isinstance(loa, (int, float)) and loa > 0 else None,
                       "motor": (sid is not None and 50 <= int(sid) <= 59) if sid is not None else None,
                       "sail": (sid == 36) if sid is not None else None}
        _ais_dims, _ais_dims_t = out, time.time()
    except Exception:
        _ais_dims_t = time.time()


# ------------------------------------------------------------------ helpers
def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ").replace("\u2018", "'").replace("\u2019", "'")
    s = re.sub(r"^\s*(s/?v|m/?v|s/?y|m/?y|t/?t)\s+", "", s)
    s = re.sub(r"[^a-z0-9']+", " ", s).replace("'", "").strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\b(ii|2)\b", "2", s)
    s = re.sub(r"\b(iii|3)\b", "3", s)
    s = re.sub(r"\b(iv|4)\b", "4", s)
    return s


def _hav_nm(a: float, b: float, c: float, d: float) -> float:
    r = 3440.065
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _http_get(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.noforeignland.com/map", "Origin": "https://www.noforeignland.com"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
        return resp.read()


def _decode(blob: bytes) -> Any:
    raw = blob.strip()
    if raw[:1] in (b"{", b"["):
        return json.loads(raw)
    proc = subprocess.run(["openssl", "enc", "-aes-128-ecb", "-d", "-K", binascii.hexlify(_PAYLOAD_KEY).decode(), "-a", "-A"],
                          input=raw, capture_output=True, check=False, timeout=60)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("could not decode NFL payload")
    return json.loads(proc.stdout)


def _anchor() -> tuple[Optional[float], Optional[float]]:
    try:
        if _anchor_provider:
            a = _anchor_provider()
            if isinstance(a, dict) and a.get("lat") is not None:
                return float(a["lat"]), float(a["lon"])
            if isinstance(a, (tuple, list)) and len(a) >= 2 and a[0] is not None:
                return float(a[0]), float(a[1])
    except Exception:
        pass
    return float(_boat_config.get("BOAT_DEFAULT_LAT")), float(_boat_config.get("BOAT_DEFAULT_LON"))


def _load() -> None:
    global _state
    try:
        with open(CACHE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("entries"), dict):
            d.setdefault("seen", {})
            _state = d
    except Exception:
        pass


def _save() -> None:
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + ".tmp"
        with _lock:
            data = json.dumps(_state, separators=(",", ":"), ensure_ascii=False)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, CACHE)
    except Exception:
        pass


# ------------------------------------------------------------------ NFL index
def _refresh_index(force: bool = False) -> bool:
    global _index, _index_by_id, _index_t, _last_error
    if not force and _index and time.time() - _index_t < INDEX_TTL:
        return True
    try:
        data = _decode(_http_get(f"{API_BASE}/boats"))
        rows = data.get("boats") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise RuntimeError("NFL /boats had no boats list")
        idx: dict[str, list] = {}
        byid: dict[int, list] = {}
        for r in rows:
            try:
                bid = int(r[0]); lat = float(r[4]); lon = float(r[5])
            except Exception:
                continue
            name = str(r[1] or "").strip()
            if not name or bid == SELF_NFL_ID:
                continue
            slug = str(r[6] or "").strip() if len(r) > 6 else ""
            item = [bid, name, lat, lon, slug, r[3] if len(r) > 3 else None, str(r[2] or "")]
            k = norm(name)
            if not k or k in SELF_NAMES:
                continue
            idx.setdefault(k, []).append(item)
            byid[bid] = item
            # also index "Example Boat / Example" style names by each part
            if "/" in name:
                for part in name.split("/"):
                    pk = norm(part)
                    if pk and pk != k:
                        idx.setdefault(pk, []).append(item)
        del rows, data
        _index, _index_by_id, _index_t = idx, byid, time.time()
        with _lock:
            _state["index_fetched"] = int(_index_t)
            _state["index_count"] = len(byid)
        _last_error = ""
        return True
    except Exception as ex:
        _last_error = "index: %r" % (ex,)
        return False


# ------------------------------------------------------------------ profile formatting
def _clean(s: Any, n: int = 80) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:n].strip()


def _length_ft(p: dict) -> Optional[int]:
    meters = p.get("lengthMeters")
    model = str(p.get("model") or "")
    m = re.search(r"\b(\d{2,3})\b", model)
    if isinstance(meters, (int, float)) and meters > 0:
        ft = meters / 0.3048
        if 15 <= ft <= 120:
            return int(round(ft))
        if 15 <= meters <= 120:   # some profiles enter feet in the meters field
            return int(round(meters))
    if m and 20 <= int(m.group(1)) <= 120:
        return int(m.group(1))
    return None


def _boat_desc(p: dict) -> str:
    builder = _clean(p.get("builder"), 40)
    model = _clean(p.get("model"), 40)
    typ = _clean(p.get("type"), 30)
    if model and builder and model.lower().replace(" ", "") == builder.lower().replace(" ", ""):
        model = ""
    if model and builder and model.lower().startswith(builder.lower() + " "):
        model = model[len(builder):].strip()
    bits = [b for b in (builder, model) if b]
    desc = " ".join(bits)
    if not desc:
        desc = typ
    elif typ and typ.lower() not in ("sailing yacht",):
        desc += " (" + typ.lower() + ")"
    year = _clean(p.get("yearBuilt"), 6)
    if year and re.fullmatch(r"(18|19|20)\d{2}", year):
        desc = (desc + ", " + year) if desc else year
    return desc


_crew_cache: dict[int, tuple[str, str]] = {}


def _crew(p: dict) -> str:
    c = _clean(p.get("crew"), 90)
    while c.endswith(")") and c.count(")") > c.count("("):
        c = c[:-1].rstrip()
    return c


def _fetch_profile(bid: int) -> dict:
    q = urllib.parse.urlencode({"boatId": str(bid)})
    data = _decode(_http_get(f"{API_BASE}/boat?{q}"))
    b = data.get("boat") if isinstance(data, dict) else None
    return b if isinstance(b, dict) else {}


def _far_mismatch(chosen: list, d: Optional[float], mmsi: str, prof: dict) -> str:
    """A unique NFL name whose last NFL position is far from Boat dashboard may be a different boat with the same name.
    Reject it when AIS static data disagrees on length (over 15% and over 4 ft) or sail vs motor type."""
    if d is None or d <= FAR_NM or not mmsi:
        return ""
    _refresh_ais_dims()
    a = _ais_dims.get(str(mmsi)) or {}
    nfl_len = _length_ft(prof)
    if a.get("len_ft") and nfl_len:
        diff = abs(a["len_ft"] - nfl_len)
        if diff > 4 and diff > 0.15 * a["len_ft"]:
            return "far NFL pin and length differs (AIS %.0f ft vs NFL %.0f ft)" % (a["len_ft"], nfl_len)
    nfl_motor = "motor" in str(prof.get("type") or "").lower() or "nfl_motor" in str(chosen[6] if len(chosen) > 6 else "")
    if a.get("sail") and nfl_motor:
        return "far NFL pin and type differs (AIS sailing, NFL motor)"
    if a.get("motor") and not nfl_motor and "sail" in str(prof.get("type") or "").lower():
        return "far NFL pin and type differs (AIS motor, NFL sailing)"
    return ""


def _profile_mmsi(p: dict) -> str:
    m = re.sub(r"\D", "", str(p.get("mmsi") or ""))
    return m if len(m) == 9 else ""


# ------------------------------------------------------------------ matching
def _entry_fresh(e: dict, now: float) -> bool:
    age = now - float(e.get("t") or 0)
    st = e.get("status")
    return age < (HIT_TTL if st == "found" else AMBIG_TTL if st == "ambiguous" else MISS_TTL)


def _lookup(name: str, mmsi: str, alat: Optional[float], alon: Optional[float]) -> dict:
    """Resolve one AIS boat against the NFL index; returns a cache entry (may fetch profiles)."""
    now = time.time()
    k = norm(name)
    if not k or k in SELF_NAMES or name == "Unnamed vessel":
        return {"status": "skip", "t": now}
    cands = list(_index.get(k) or [])
    if not cands:
        # AIS "NEIGHBOR 217" vs NFL "Queen Bea": allow a trailing numeral difference only if exactly one
        # such NFL boat is within NEAR_NM of Boat dashboard.
        base = re.sub(r" [234]$", "", k)
        loose = []
        for ik, items in _index.items():
            if ik != k and re.sub(r" [234]$", "", ik) == base:
                loose.extend(items)
        loose_near = [c for c in loose if alat is not None and _hav_nm(alat, alon, c[2], c[3]) <= NEAR_NM]
        ids = {c[0] for c in loose_near}
        if len(ids) == 1:
            cands = [loose_near[0]]
    if not cands:
        kk = k.replace(" ", "")
        for ik, items in _index.items():
            if ik.replace(" ", "") == kk:
                cands.extend(items)
    # de-duplicate
    seen_ids = set(); uniq = []
    for c in cands:
        if c[0] not in seen_ids:
            seen_ids.add(c[0]); uniq.append(c)
    cands = uniq

    def dist(c):
        if alat is None:
            return None
        return _hav_nm(alat, alon, c[2], c[3])

    chosen = None
    how = ""
    prof: dict = {}
    if len(cands) == 1:
        chosen, how = cands[0], "name"
    elif len(cands) > 1:
        near = [c for c in cands if dist(c) is not None and dist(c) <= NEAR_NM]
        if len(near) == 1:
            chosen, how = near[0], "name+near"
        elif mmsi:
            hits = []
            for c in (near or cands)[:6]:
                try:
                    p = _fetch_profile(c[0]); time.sleep(PROFILE_GAP_S)
                except Exception:
                    p = {}
                if p and _profile_mmsi(p) == str(mmsi):
                    hits.append((c, p))
            if len(hits) == 1:
                chosen, prof, how = hits[0][0], hits[0][1], "name+mmsi"
        if chosen is None:
            return {"status": "ambiguous", "t": now, "n": len(cands), "name": name}
    if chosen is None:
        return {"status": "miss", "t": now, "name": name}
    if not prof:
        prof = _fetch_profile(chosen[0])
        time.sleep(PROFILE_GAP_S)
    pm = _profile_mmsi(prof)
    if pm and mmsi and pm != str(mmsi) and how == "name":
        # NFL profile lists a different MMSI: same name, different boat
        return {"status": "miss", "t": now, "name": name, "why": "mmsi differs"}
    if how == "name" and not (pm and mmsi and pm == str(mmsi)):
        why = _far_mismatch(chosen, d, mmsi, prof)
        if why:
            return {"status": "miss", "t": now, "name": name, "why": why, "nfl_dist_nm": round(d, 2) if d is not None else None}
    if how == "name":
        _refresh_ais_dims()
        a = _ais_dims.get(str(mmsi)) or {}
        nl = _length_ft(prof)
        if a.get("len_ft") and nl and abs(a["len_ft"] - nl) > 6 and abs(a["len_ft"] - nl) > 0.25 * a["len_ft"] \
                and not (pm and mmsi and pm == str(mmsi)):
            return {"status": "miss", "t": now, "name": name,
                    "why": "length differs (AIS %.0f ft vs NFL %.0f ft)" % (a["len_ft"], nl)}
    slug = chosen[4] or _clean(prof.get("slug"), 60)
    info = {
        "nfl_name": chosen[1],
        "desc": _boat_desc(prof),
        "length_ft": _length_ft(prof),
        "crew": _crew(prof),
        "flag": _clean(prof.get("countryRegistered"), 30),
        "url": MAP_BOAT + urllib.parse.quote(slug or str(chosen[0])),
    }
    d = dist(chosen)
    return {"status": "found", "t": now, "name": name, "how": how, "nfl_id": chosen[0],
            "nfl_dist_nm": round(d, 2) if d is not None else None, "info": info}


# ------------------------------------------------------------------ AIS boats currently around
def _current_boats() -> list[tuple[str, str]]:
    out: dict[str, str] = {}
    try:
        if _ais_provider:
            body = _ais_provider()
            d = json.loads(body) if isinstance(body, (bytes, str)) else body
            for b in (d or {}).get("ais") or []:
                nm = str(b.get("name") or "").strip()
                mm = str(b.get("mmsi") or "").strip()
                if nm and nm != mm:
                    out[mm or ("n:" + nm)] = nm
    except Exception:
        pass
    for p in NB_OUT_CANDIDATES:
        try:
            if os.path.exists(p):
                with open(p) as f:
                    d = json.load(f)
                for mm, n in (d.get("boats") or {}).items():
                    nm = str((n or {}).get("name") or "").strip()
                    if nm and nm != str(mm):
                        out.setdefault(str(mm), nm)
                break
        except Exception:
            pass
    with _lock:
        seen = _state.get("seen") or {}
        now = time.time()
        for key, nm in out.items():
            seen[key] = {"name": nm, "t": int(now)}
        for key in [k for k, v in seen.items() if now - float(v.get("t") or 0) > SEEN_KEEP_S]:
            seen.pop(key, None)
        _state["seen"] = seen
        boats = [(k, v["name"]) for k, v in seen.items()]
    return boats


def _pass() -> None:
    boats = _current_boats()
    if not boats:
        return
    now = time.time()
    todo = []
    recheck = []
    with _lock:
        ents = _state["entries"]
        for key, e in ents.items():
            if e.get("status") == "found" and e.get("how") == "name" and (e.get("nfl_dist_nm") or 0) > FAR_NM \
                    and not key.startswith("n:") and e.get("checked_v") != 2:
                recheck.append(key)
        for key, nm in boats:
            e = ents.get(key)
            if e and e.get("name") == nm and _entry_fresh(e, now):
                continue
            todo.append((key, nm))
    if recheck:
        _refresh_ais_dims()
        alat0, alon0 = _anchor()
        for key in recheck:
            with _lock:
                e = ents.get(key) or {}
            it = _index_by_id.get(e.get("nfl_id")) if _index_by_id else None
            if not _index_by_id:
                if not _refresh_index():
                    break
                it = _index_by_id.get(e.get("nfl_id"))
            try:
                prof = _fetch_profile(e["nfl_id"]); time.sleep(PROFILE_GAP_S)
            except Exception:
                continue
            d = _hav_nm(alat0, alon0, it[2], it[3]) if it else e.get("nfl_dist_nm")
            pm = _profile_mmsi(prof)
            why = "" if (pm and pm == key) else _far_mismatch(it or [0, "", 0, 0, "", None, ""], d, key, prof)
            with _lock:
                if why:
                    ents[key] = {"status": "miss", "t": now, "name": e.get("name"), "why": why, "nfl_dist_nm": d}
                else:
                    e["checked_v"] = 2
                _state["updated"] = int(time.time())
        _save()
    if not todo:
        return
    if not _refresh_index():
        return
    alat, alon = _anchor()
    changed = False
    for key, nm in todo:
        try:
            e = _lookup(nm, "" if key.startswith("n:") else key, alat, alon)
        except Exception as ex:
            global _last_error
            _last_error = "lookup %s: %r" % (nm, ex)
            time.sleep(5)
            continue
        if e.get("status") == "skip":
            continue
        with _lock:
            _state["entries"][key] = e
        changed = True
    # prune entries older than 60 days
    with _lock:
        ents = _state["entries"]
        for k in [k for k, v in ents.items() if now - float(v.get("t") or 0) > 60 * 86400]:
            ents.pop(k, None)
        _state["updated"] = int(time.time())
    if changed:
        _save()


def _loop() -> None:
    time.sleep(8)
    while True:
        try:
            _pass()
        except Exception as ex:
            global _last_error
            _last_error = "pass: %r" % (ex,)
        time.sleep(LOOP_S)


def start(anchor_provider=None, ais_provider=None) -> None:
    global _started, _anchor_provider, _ais_provider
    if anchor_provider:
        _anchor_provider = anchor_provider
    if ais_provider:
        _ais_provider = ais_provider
    if _started:
        return
    _started = True
    _load()
    threading.Thread(target=_loop, name="nfl-cache", daemon=True).start()


# ------------------------------------------------------------------ HTTP
def _public(e: dict) -> Optional[dict]:
    if e.get("status") != "found":
        return None
    i = e.get("info") or {}
    return {k: i.get(k) for k in ("nfl_name", "desc", "length_ft", "crew", "flag", "url") if i.get(k) not in (None, "")}


def response_bytes() -> bytes:
    start()
    with _lock:
        ents = _state.get("entries") or {}
        sig = (_state.get("updated"), len(ents))
        if _body_cache["sig"] == sig and _body_cache["body"] is not None:
            return _body_cache["body"]
        by_mmsi, by_name = {}, {}
        name_count: dict[str, int] = {}
        for key, e in ents.items():
            pub = _public(e)
            if not pub:
                continue
            if not key.startswith("n:"):
                by_mmsi[key] = pub
            nk = norm(e.get("name") or "")
            if nk:
                name_count[nk] = name_count.get(nk, 0) + 1
                by_name[nk] = pub
        for nk, c in name_count.items():
            if c > 1:
                by_name.pop(nk, None)   # two AIS boats share this name: only MMSI keying is safe
        counts = {"found": 0, "miss": 0, "ambiguous": 0}
        for e in ents.values():
            if e.get("status") in counts:
                counts[e["status"]] += 1
        body = json.dumps({"by_mmsi": by_mmsi, "by_name": by_name, "counts": counts,
                           "updated": _state.get("updated"), "index_fetched": _state.get("index_fetched")},
                          separators=(",", ":"), ensure_ascii=False).encode()
        _body_cache["sig"], _body_cache["body"] = sig, body
        return body
