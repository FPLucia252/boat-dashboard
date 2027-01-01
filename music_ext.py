"""Music tab for the Boat dashboard app: Fusion MS-RA210 stereo via Signal K (added Dec 19, 2026).

Status (read-only): GET Signal K entertainment.device.fusion1, which Signal K fills from the stereo's
NMEA 2000 PGN 130820 status frames (power, source, track/artist/album, playback, zone volumes, mute, zone names).
Control: POST /api/music/<action> (owner + CSRF, checked in server.py) -> Signal K PUT on the paths handled by the
signalk-fusion-stereo plugin, which sends the Fusion command on NMEA 2000 (PGN 126720).
Uses the same local Signal K token file as the Power tab buttons. Never logs or returns the token.
"""
import json, os, re, threading, time, urllib.request, urllib.error
import cache_util  # shared stale-while-revalidate cache (Dec 22, 2026 second pass)
from datetime import datetime, timezone

H = os.path.expanduser("~")
SK = "http://127.0.0.1:3000/signalk/v1/api/vessels/self/"
TOKEN_PATH = H + "/wm-control/sk-token"
LOG_PATH = H + "/boat-dashboard-app/state/music-commands.log"
DEV = "entertainment/device/fusion1/"
STALE_S = 120
VOL_MAX = 24

_lock = threading.Lock()
_cache = {"t": 0.0, "v": None}


def _get(path):
    try:
        with urllib.request.urlopen(SK + path, timeout=4) as r:
            return json.load(r)
    except Exception:
        return None


def _val(node, key="value"):
    if isinstance(node, dict):
        return node.get(key)
    return None


def _age(node):
    ts = node.get("timestamp") if isinstance(node, dict) else None
    if not ts:
        return None
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return max(0.0, (datetime.now(timezone.utc) - t).total_seconds())
    except Exception:
        return None


def _et(ts):
    if not ts:
        return None
    try:
        from zoneinfo import ZoneInfo
        t = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Nassau"))
        h = t.hour % 12 or 12
        return "%d:%02d %s ET" % (h, t.minute, "AM" if t.hour < 12 else "PM")
    except Exception:
        return None


def _clean(s):
    if s is None:
        return None
    s = str(s).replace("\x00", "").strip()
    return s or None


def build():
    ent = _get("entertainment")
    dev = None
    if isinstance(ent, dict):
        dev = (ent.get("device") or {}).get("fusion1")
    out = {"ok": dev is not None, "model": "Fusion MS-RA210", "link": "NMEA 2000", "vol_max": VOL_MAX,
           "available": False, "power": None, "state_age_s": None, "state_et": None,
           "source": None, "sources": [], "track": {}, "playback": None,
           "zones": [], "muted": None, "name": None}
    if dev is None:
        out["reason"] = "Signal K has no Fusion stereo data"
        return out
    st = dev.get("state") or {}
    power = st.get("value")
    age = _age(st)
    out["power"] = power
    out["state_age_s"] = round(age) if age is not None else None
    out["state_et"] = _et(st.get("timestamp"))
    out["available"] = age is not None and age <= STALE_S
    out["name"] = _clean(_val(dev.get("name")))
    if not out["available"]:
        out["reason"] = "No recent status from the stereo on NMEA 2000"
        return out
    if power != "on":
        out["reason"] = "Stereo off"
        return out

    outp = dev.get("output") or {}
    avs = dev.get("avsource") or {}
    zones = []
    for i in range(1, 5):
        z = outp.get("zone%d" % i)
        if not isinstance(z, dict):
            continue
        vol = _val(z.get("volume", {}).get("master") if isinstance(z.get("volume"), dict) else None)
        if vol is None and _val(z.get("name")) is None:
            continue
        zones.append({"id": "zone%d" % i, "n": i, "name": _clean(_val(z.get("name"))) or ("Zone %d" % i),
                      "volume": vol, "muted": _val(z.get("isMuted"))})
    out["zones"] = zones
    out["muted"] = _val((outp.get("zone1") or {}).get("isMuted")) if isinstance(outp.get("zone1"), dict) else None

    src_path = _val((outp.get("zone1") or {}).get("source")) if isinstance(outp.get("zone1"), dict) else None
    cur_id = src_path.rsplit(".", 1)[-1] if isinstance(src_path, str) else None
    sources = []
    for k in sorted(avs.keys(), key=lambda s: int(s[6:]) if s.startswith("source") and s[6:].isdigit() else 999):
        s = avs[k]
        if not isinstance(s, dict):
            continue
        nm = _clean(_val(s.get("name")))
        en = _val(s.get("enabled"))
        if nm is None or en is False:
            continue
        sources.append({"id": k, "name": nm, "current": k == cur_id})
    out["sources"] = sources
    cur = avs.get(cur_id) if cur_id else None
    if isinstance(cur, dict):
        out["source"] = {"id": cur_id, "name": _clean(_val(cur.get("name"))) or cur_id}
        tr = cur.get("track") or {}
        tuner = cur.get("tuner") or {}
        freq = _val(tuner.get("frequency")) if isinstance(tuner, dict) else None
        out["track"] = {
            "title": _clean(_val(tr.get("name"))) if isinstance(tr, dict) else None,
            "artist": _clean(_val(tr.get("artistName"))) if isinstance(tr, dict) else None,
            "album": _clean(_val(tr.get("albumName"))) if isinstance(tr, dict) else None,
            "elapsed_s": _val(tr.get("elapsedTime")) if isinstance(tr, dict) else None,
            "length_s": _val(tr.get("length")) if isinstance(tr, dict) else None,
            "station": _clean(_val(tuner.get("stationName"))) if isinstance(tuner, dict) else None,
            "frequency": freq,
        }
        pb = _val(cur.get("playbackState"))
        if pb is None:
            pb = _val(dev.get("playbackState"))
        out["playback"] = pb
    return out


# ---- stale-while-revalidate status cache (second optimization pass, Dec 22, 2026) ----
# /api/music used to poll Signal K inline whenever its 1.5 s cache had expired, so an occasional slow
# Signal K reply (about 2 s) stalled the Music tab and Home mini player. Now a background thread keeps the
# status warm every REFRESH_S, requests are answered from the last result, and a result older than FRESH_S
# triggers a background refresh. After any stereo command (or a Boat Player command that may switch the
# Fusion to Aux) the cache is invalidated and refreshed right away in the background; the next GET waits
# for that fresh read (or does it) so the UI shows the new state instead of the pre-command value.
FRESH_S = 4.0
REFRESH_S = 2.0
_SWR = cache_util.SwrCache(FRESH_S, build, name="music", refresh_s=REFRESH_S)
_swr_started = False
_dirty = False
_dirty_lock = threading.Lock()
_refresh_thread = None


def start_background():
    """Start the warm-keeping thread once (called from server.py startup)."""
    global _swr_started
    with _lock:
        if _swr_started:
            return
        _swr_started = True
    _SWR.kick()
    # Idle backoff (Dec 22, 2026, the owner OK, Signal K CPU cleanup): same loop as SwrCache.start_background(period=1)
    # (refresh when older than REFRESH_S = 2 s) but only while a browser has used the app in the last 120 s
    # (anchor_ext.client_active()). When idle the 2 s Signal K entertainment GET pauses; the next /api/music request
    # marks the client active and SwrCache.get() refreshes a stale cache in the background (stale-while-revalidate),
    # and this loop resumes within 1 s.
    def loop():
        while True:
            try:
                active = True
                try:
                    import anchor_ext
                    active = anchor_ext.client_active()
                except Exception:
                    active = True
                if active:
                    due = False
                    with _SWR._lock:
                        _SWR._load_snapshot_locked()
                        if (_SWR._data is None or time.time() - _SWR._t >= _SWR.refresh_s) and not _SWR._busy:
                            _SWR._busy = True
                            due = True
                    if due:
                        _SWR._refresh_bg()
            except Exception:
                pass
            time.sleep(1)
    threading.Thread(target=loop, daemon=True, name=_SWR.name + "-warm").start()


def _refresh_now_bg():
    global _refresh_thread
    with _dirty_lock:
        if _refresh_thread is not None and _refresh_thread.is_alive():
            return
        _refresh_thread = threading.Thread(target=_refresh_now, daemon=True, name="music-refresh")
        _refresh_thread.start()


def _refresh_now():
    try:
        _SWR.get(force=True)
    except Exception:
        pass
    finally:
        # the forced refresh stored a post-invalidation read
        global _dirty
        with _dirty_lock:
            _dirty = False


def cached():
    global _dirty
    start_background()
    with _dirty_lock:
        dirty = _dirty
        th = _refresh_thread
    if dirty:
        if th is not None and th.is_alive():
            th.join(timeout=6)
        with _dirty_lock:
            still = _dirty
        if still:
            v = _SWR.get(force=True)
            with _dirty_lock:
                _dirty = False
            return v
    return _SWR.get()


def _invalidate():
    """Called after every stereo command."""
    global _dirty
    _SWR.invalidate()
    with _dirty_lock:
        _dirty = True
    _refresh_now_bg()


invalidate = _invalidate  # for other modules (Boat Player commands may switch the Fusion source to Aux)


def _log(msg):
    try:
        from zoneinfo import ZoneInfo
        t = datetime.now(ZoneInfo("America/Nassau")).strftime("%Y-%m-%d %H:%M:%S ET")
        with open(LOG_PATH, "a") as fh:
            fh.write("%s %s\n" % (t, msg))
    except Exception:
        pass


def _sk_put(path, value):
    try:
        with open(TOKEN_PATH) as fh:
            tok = fh.read().strip()
    except Exception:
        return None, "Signal K token unavailable"
    req = urllib.request.Request(SK + path, data=json.dumps({"value": value}).encode(), method="PUT",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            body = r.read().decode(errors="replace")
            code = r.status
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        code = e.code
    except Exception as e:
        return None, type(e).__name__
    msg = ""
    try:
        j = json.loads(body)
        msg = j.get("message") or ""
        if j.get("state") == "FAILED":
            code = j.get("statusCode") or 500
    except Exception:
        pass
    return code, msg[:160]


def _global_targets(z1, z2, v):
    zones = {k: x for k, x in (("zone1", z1), ("zone2", z2)) if isinstance(x, (int, float))}
    if v == 0:
        return {k: 0 for k in zones}
    top = max(zones.values())
    if top <= 0:
        return {k: v for k in zones}
    delta = v - top
    out = {}
    for k, x in zones.items():
        nv = int(round(x + delta))
        if x > 0 and nv < 1:
            nv = 1  # keep a quiet zone audible rather than silencing it
        out[k] = max(0, min(VOL_MAX, nv))
    return out


# ---- Fusion NMEA 2000 address recovery, only when a stereo control is used (Dec 29, 2026, the owner) ----
# signalk-fusion-stereo 2.0.2 looks up the stereo's NMEA 2000 address once, when the plugin starts. After the
# Dec 28 power cut the MS-RA210 moved from address 23 to 24 hours after Signal K started, so every command went
# to the Garmin GMI20 that took 23, Signal K still answered 200, and the volume slider sprang back.
# No background checks (the owner dislikes them). Instead, just before each owner stereo command, compare:
#   * the address the plugin discovered, which Signal K shows in the plugin's schema description
#     ("Found a ... with src N"), with
#   * the stereo's current address in Signal K /sources (Fusion Electronics, model version FUSION-LINK).
# If they differ, restart ONLY the Fusion plugin by re-saving its unchanged configuration, wait for it to
# rediscover (about 5-10 s), then send the command once. Nothing is pinned. Signal K itself is never restarted.
# Guards: at most one plugin restart per 2 minutes and 3 per hour; if a restart does not fix the mismatch,
# that same mismatch is not retried for 10 minutes. Any error here is logged and the command goes out as before.
# A global volume change checks once for both zones. Results are reused for 3 s during a burst of commands.
SK_ROOT = "http://127.0.0.1:3000"
RECOVER_STATE = H + "/boat-dashboard-app/state/fusion-address-recover.json"
RECOVER_MIN_GAP_S = 120
RECOVER_MAX_PER_HOUR = 3
RECOVER_FAILED_HOLD_S = 600
RECOVER_WAIT_S = 12
RECOVER_TOTAL_S = 18
CHECK_TIMEOUT_S = 0.75
CHECK_BUDGET_S = 1.5
CHECK_REUSE_S = 3.0
_fusion_cond = threading.Condition()
_fusion_job = None
_fusion_reuse_until = None


def _token():
    try:
        with open(TOKEN_PATH) as fh:
            return fh.read().strip()
    except Exception:
        return None


def _sk_json(url, token, data=None, method="GET", timeout=CHECK_TIMEOUT_S):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode(errors="replace")
        return r.status, (json.loads(body) if body.strip() else None)


def _plugin_target(timeout=CHECK_TIMEOUT_S):
    tok = _token()
    if not tok:
        return None
    try:
        _, plugins = _sk_json(SK_ROOT + "/skServer/plugins", tok, timeout=timeout)
    except Exception:
        return None
    for p in plugins or []:
        if isinstance(p, dict) and p.get("id") == "fusionstereo":
            props = ((p.get("schema") or {}).get("properties") or {})
            for key in ("autoDiscover", "deviceid"):
                desc = str((props.get(key) or {}).get("description") or "")
                m = re.search(r"with src (\d+)", desc)
                if m:
                    return int(m.group(1))
    return None


def _live_fusion():
    src = _get_root("/signalk/v1/api/sources")
    found = set()
    if not isinstance(src, dict):
        return None
    for bus, devs in src.items():
        if not isinstance(devs, dict):
            continue
        for key, dev in devs.items():
            n2k = dev.get("n2k") if isinstance(dev, dict) else None
            if not isinstance(n2k, dict) or n2k.get("manufacturerCode") != "Fusion Electronics":
                continue
            if not str(n2k.get("modelVersion", "")).startswith("FUSION-LINK"):
                continue
            # Signal K can retain an old address after the stereo moves.
            pgns = n2k.get("pgns") or {}
            ages = [_age({"timestamp": pgns.get(p)}) for p in ("130820", "126993", "60928")]
            ages = [a for a in ages if a is not None]
            if ages and min(ages) > 300:
                continue
            try:
                found.add(int(n2k.get("src", key)))
            except Exception:
                pass
    return found.pop() if len(found) == 1 else None


def _get_root(path):
    try:
        with urllib.request.urlopen(SK_ROOT + path, timeout=CHECK_TIMEOUT_S) as r:
            return json.load(r)
    except Exception:
        return None


def _recover_state():
    try:
        with open(RECOVER_STATE) as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_recover_state(st):
    try:
        tmp = RECOVER_STATE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(st, fh)
        os.replace(tmp, RECOVER_STATE)
    except Exception:
        pass


def _restart_fusion_plugin(job=None):
    tok = _token()
    if not tok:
        return None
    _, cfg = _sk_json(SK_ROOT + "/plugins/fusionstereo/config", tok, timeout=2)
    if not isinstance(cfg, dict) or not cfg.get("enabled"):
        return None
    if job is not None:
        with _fusion_cond:
            if job["abandoned"]:
                return None
    body = json.dumps({"configuration": cfg.get("configuration", {}), "enabled": cfg["enabled"]}).encode()
    code, _ = _sk_json(SK_ROOT + "/plugins/fusionstereo/config", tok, data=body, method="POST", timeout=4)
    return code


def _check_fusion_address(who, job):
    target = _plugin_target()
    if target is None:
        return
    live = _live_fusion()
    if live is None or target == live:
        return
    pair = "%d->%d" % (target, live)
    now = time.time()
    st = _recover_state()
    hist = [t for t in st.get("restarts", []) if now - t < 3600]
    if st.get("failed_pair") == pair and now - st.get("failed_t", 0) < RECOVER_FAILED_HOLD_S:
        _log("%s: Fusion plugin targets address %d but the stereo is at %d; not restarting again yet (earlier restart did not fix it)" % (who, target, live))
        return
    if hist and now - max(hist) < RECOVER_MIN_GAP_S:
        _log("%s: Fusion plugin targets address %d but the stereo is at %d; not restarting (last restart %d s ago)" % (who, target, live, now - max(hist)))
        return
    if len(hist) >= RECOVER_MAX_PER_HOUR:
        _log("%s: Fusion plugin targets address %d but the stereo is at %d; not restarting (%d restarts in the last hour)" % (who, target, live, len(hist)))
        return
    with _fusion_cond:
        if job["abandoned"] or time.monotonic() - job["started"] >= CHECK_BUDGET_S:
            job["abandoned"] = True
            _fusion_cond.notify_all()
            return
        job["recovering"] = True
        _fusion_cond.notify_all()
    _log("%s: Fusion plugin targets address %d but the stereo is at %d; restarting the Fusion plugin only" % (who, target, live))
    hist.append(now)
    st["restarts"] = hist
    _save_recover_state(st)
    try:
        code = _restart_fusion_plugin(job)
    except Exception as e:
        code = type(e).__name__
    new_target = None
    limit = job["started"] + RECOVER_TOTAL_S
    deadline = min(time.monotonic() + RECOVER_WAIT_S, limit)
    # An unknown POST outcome may still have restarted the plugin; an explicit rejection did not.
    rejected = code is None or (isinstance(code, int) and not 200 <= code < 300)
    while not rejected and not job["abandoned"] and time.monotonic() < deadline:
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        if job["abandoned"] or time.monotonic() >= deadline:
            break
        new_target = _plugin_target()
        if new_target == live:
            break
    if new_target == live:
        _log("%s: Fusion plugin restarted (%s) and now targets address %d" % (who, code, live))
        st.pop("failed_pair", None)
    else:
        _log("%s: Fusion plugin restart result %s; targets %s, stereo at %d" % (who, code, new_target, live))
        st["failed_pair"] = pair
        st["failed_t"] = time.time()
    _save_recover_state(st)


def _fusion_worker(who, job):
    global _fusion_job, _fusion_reuse_until
    try:
        _check_fusion_address(who, job)
    except Exception as e:
        _log("%s: Fusion address check error %s" % (who, type(e).__name__))
    finally:
        with _fusion_cond:
            _fusion_reuse_until = time.monotonic() + CHECK_REUSE_S
            job["done"] = True
            _fusion_job = None
            _fusion_cond.notify_all()


def _ensure_fusion_address(who):
    """Called before each stereo command. Restarts only the Fusion plugin if it targets an old address."""
    global _fusion_job
    try:
        began = time.monotonic()
        with _fusion_cond:
            job = _fusion_job
            if job is not None and job["abandoned"]:
                return
            if job is None:
                if _fusion_reuse_until is not None and began < _fusion_reuse_until:
                    return
                job = {"started": began, "done": False, "recovering": False, "abandoned": False}
                _fusion_job = job
                try:
                    # Exists only for this command; never runs periodically.
                    threading.Thread(target=_fusion_worker, args=(who, job), daemon=True,
                                     name="fusion-address-check").start()
                except Exception:
                    _fusion_job = None
                    raise
            while not job["done"] and not job["abandoned"]:
                end = (job["started"] + RECOVER_TOTAL_S if job["recovering"]
                       else job["started"] + CHECK_BUDGET_S)
                remaining = end - time.monotonic()
                if remaining <= 0:
                    job["abandoned"] = True
                    _fusion_cond.notify_all()
                    recovering = job["recovering"]
                    break
                _fusion_cond.wait(remaining)
            else:
                return
        _log("%s: Fusion %s timed out; sending the stereo command without waiting" %
             (who, "address recovery" if recovering else "address check"))
    except Exception as e:
        _log("%s: Fusion address check error %s" % (who, type(e).__name__))


def handle(action, body, who):
    """Owner stereo command. action in power|play|pause|prev|next|mute|volume|global_volume|source."""
    body = body if isinstance(body, dict) else {}
    if action in ("power", "play", "pause", "prev", "next", "mute", "volume", "global_volume", "source"):
        _ensure_fusion_address(who)
    st = build()
    if not st.get("available"):
        return 409, {"error": st.get("reason") or "Stereo unavailable"}
    path = value = None
    if action == "power":
        v = body.get("value")
        if v not in ("on", "off"):
            return 400, {"error": "value must be on or off"}
        path, value = DEV + "state", v
    elif st.get("power") != "on":
        return 409, {"error": "Stereo is off"}
    elif action in ("play", "pause", "prev", "next"):
        path, value = DEV + action, True
    elif action == "mute":
        v = body.get("value")
        if not isinstance(v, bool):
            return 400, {"error": "value must be true or false"}
        path, value = DEV + "output/zone1/isMuted", v
    elif action == "volume":
        z = body.get("zone")
        v = body.get("value")
        if z not in ("zone1", "zone2", "zone3", "zone4"):
            return 400, {"error": "bad zone"}
        try:
            v = int(round(float(v)))
        except Exception:
            return 400, {"error": "bad volume"}
        if not 0 <= v <= VOL_MAX:
            return 400, {"error": "volume must be 0-%d" % VOL_MAX}
        path, value = DEV + "output/%s/volume/master" % z, v
    elif action == "global_volume":
        # Global volume: move Saloon (zone 1) and STERN (zone 2) together,
        # keeping their offset. The level is the louder of the two zones.
        v = body.get("value")
        try:
            v = int(round(float(v)))
        except Exception:
            return 400, {"error": "bad volume"}
        if not 0 <= v <= VOL_MAX:
            return 400, {"error": "volume must be 0-%d" % VOL_MAX}
        zs = {z["id"]: z.get("volume") for z in st.get("zones") or []}
        z1, z2 = zs.get("zone1"), zs.get("zone2")
        if z1 is None and z2 is None:
            return 409, {"error": "Zone volumes not reported yet"}
        targets = _global_targets(z1, z2, v)
        results = []
        for zid, tv in targets.items():
            if zs.get(zid) == tv:
                continue
            code, msg = _sk_put(DEV + "output/%s/volume/master" % zid, tv)
            ok = code is not None and 200 <= int(code) < 300
            results.append((zid, tv, code, ok, msg))
            _log("%s: global_volume %d -> %s=%s -> %s %s" % (who, v, zid, tv, code, "" if ok else msg))
        _invalidate()
        if all(r[3] for r in results):
            return 200, {"ok": True, "action": action, "targets": targets}
        return 502, {"error": "Stereo volume command failed"}
    elif action == "source":
        v = body.get("value")
        ids = [s["id"] for s in st.get("sources") or []]
        if not isinstance(v, str) or (ids and v not in ids) or not (v.startswith("source") and v[6:].isdigit()):
            return 400, {"error": "unknown source"}
        path, value = DEV + "output/zone1/source", v
    else:
        return 404, {"error": "unknown action"}
    code, msg = _sk_put(path, value)
    _invalidate()
    ok = code is not None and 200 <= int(code) < 300
    _log("%s: %s %s=%s -> %s %s" % (who, action, path, json.dumps(value), code, msg if not ok else ""))
    if ok:
        return 200, {"ok": True, "action": action}
    return 502, {"error": "Stereo command failed" + (": " + msg if msg else "")}
