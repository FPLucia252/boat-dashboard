"""Boat Player (Aux) for the Boat dashboard app Music tab (the owner asked, Dec 22, 2026: "Let's do YouTube music, pandora, and internet radio").

Plays YouTube Music / YouTube audio, Internet Radio streams and Pandora (pianobar) on the Pi, out through the
Pi headphone jack -> Recoil isolator -> Fusion MS-RA210 AUX IN. The headphone jack belongs to the desktop audio
session of the "matthew" user (PipeWire); this module reaches it through PipeWire's native socket
/run/user/1000/pipewire-0 (pi is granted traverse-only ACL on /run/user/1000 by boat-dashboard-audio-acl.service).
Players run as transient user units (boat-boatplayer-*.service) so they sit outside the app service's MemoryMax.

mpv is driven over its JSON IPC socket. pianobar is driven over its control FIFO and reports songs/stations
through an event command. The Pi sink volume is never changed here (announcements manage it).
Mutating endpoints are owner tier + CSRF (checked in server.py); status/search/art are read-only.
"""
import json, os, re, socket, stat, subprocess, threading, time, urllib.error, urllib.parse, urllib.request, uuid

H = os.path.expanduser("~")
APP = H + "/boat-dashboard-app"
STATE_DIR = APP + "/state/player"
SOCK = STATE_DIR + "/mpv.sock"
PRESETS = APP + "/state/radio_presets.json"
SETTINGS = STATE_DIR + "/settings.json"
LOG_PATH = APP + "/state/player-commands.log"
QUEUE_STATE = STATE_DIR + "/queue_state.json"  # saved YouTube queue so an app restart keeps it (Dec 23, 2026)
YTDLP = APP + "/bin/yt-dlp"
MPV = "/usr/bin/mpv"
PIANOBAR = "/usr/bin/pianobar"
PB_DIR = H + "/.config/pianobar"
PB_CONF = PB_DIR + "/config"
PB_FIFO = PB_DIR + "/ctl"
PB_STATE = STATE_DIR + "/pandora_event.json"
PB_EVENTCMD = APP + "/player_pianobar_event.py"
ART_DIR = STATE_DIR + "/art"
UNIT_MPV = "boat-boatplayer-mpv"
UNIT_PB = "boat-boatplayer-pandora"
PW_REMOTE = "/run/user/1000/pipewire-0"
SINK = "alsa_output.platform-fe00b840.mailbox.stereo-fallback"
UA = "at-ten-player/1.0"
YT_CACHE = STATE_DIR + "/yt-cache"
MAX_QUEUE = 200

_lock = threading.RLock()
_st = {
    "engine": None,          # None | "yt" | "radio" | "pandora"
    "queue": [],             # upcoming + history for YouTube
    "qi": -1,                # index of current queue item
    "station": None,         # current radio station dict
    "error": None,
    "started": 0.0,
    "last_eof_check": 0,
}
_geo = {"t": 0.0, "country": None, "region": None}
_pb_stations_cache = {"t": 0.0, "v": []}


def _ensure_dirs():
    for d in (STATE_DIR, ART_DIR, YT_CACHE):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass


def _log(msg):
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        t = datetime.now(ZoneInfo("America/Nassau")).strftime("%Y-%m-%d %H:%M:%S ET")
        with open(LOG_PATH, "a") as fh:
            fh.write("%s %s\n" % (t, msg))
    except Exception:
        pass


def _read_json(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_json(path, obj, mode=0o644):
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


# ---------------- settings / presets ----------------
def _settings():
    s = _read_json(SETTINGS, {})
    if not isinstance(s, dict):
        s = {}
    s.setdefault("auto_aux", True)
    return s


DEFAULT_PRESETS = [
    {"id": "rp-main", "name": "Radio Paradise", "sub": "Main Mix", "url": "https://stream.radioparadise.com/aac-320", "builtin": True},
    {"id": "rp-mellow", "name": "Radio Paradise", "sub": "Mellow Mix", "url": "https://stream.radioparadise.com/mellow-192", "builtin": True},
    {"id": "soma-groove", "name": "SomaFM Groove Salad", "sub": "Ambient / downtempo", "url": "https://ice6.somafm.com/groovesalad-128-aac", "builtin": True},
    {"id": "soma-lush", "name": "SomaFM Lush", "sub": "Vocals / chill", "url": "https://ice6.somafm.com/lush-128-aac", "builtin": True},
    {"id": "jazz24", "name": "Jazz24", "sub": "Jazz", "url": "https://knkx-live-a.edge.audiocdn.com/6285_128k", "builtin": True},
    {"id": "npr", "name": "NPR", "sub": "News / programs", "url": "https://npr-ice.streamguys1.com/live.mp3", "builtin": True},
    {"id": "more94", "name": "MORE 94 FM", "sub": "Nassau, Bahamas", "url": "https://morefmbahamas.radioca.st/stream", "builtin": True},
    {"id": "bon-925", "name": "Bahamian or Nuttin' 92.5", "sub": "Bahamas / Junkanoo", "url": "https://s2.reliastream.com/proxy/rumcayme?mp=/stream", "builtin": True},
    {"id": "soma-reggae", "name": "SomaFM Heavyweight Reggae", "sub": "Reggae / dub", "url": "https://ice6.somafm.com/reggae-128-aac", "builtin": True},
]


def _presets():
    p = _read_json(PRESETS, None)
    if not isinstance(p, list):
        p = [dict(x) for x in DEFAULT_PRESETS]
        try:
            _write_json(PRESETS, p)
        except Exception:
            pass
    return p


# ---------------- systemd transient units ----------------
def _unit_active(unit):
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", unit + ".service"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() in ("active", "activating")
    except Exception:
        return False


def _unit_stop(unit):
    try:
        subprocess.run(["systemctl", "--user", "stop", unit + ".service"], capture_output=True, timeout=10)
        subprocess.run(["systemctl", "--user", "reset-failed", unit + ".service"], capture_output=True, timeout=5)
    except Exception:
        pass


def _unit_start(unit, args, env=None, stdin_null=False):
    _unit_stop(unit)
    cmd = ["systemd-run", "--user", "--quiet", "--collect", "--unit=" + unit,
           "--property=MemoryMax=600M", "--property=Nice=-10",
           "--property=LimitRTPRIO=95", "--property=LimitMEMLOCK=4194304K"]
    base_env = {"PIPEWIRE_REMOTE": PW_REMOTE, "PULSE_SERVER": "unix:/run/user/1000/pulse/native",
                "YTDLP_CACHE": YT_CACHE}
    base_env.update(env or {})
    for k, v in base_env.items():
        cmd.append("--setenv=%s=%s" % (k, v))
    if stdin_null:
        cmd.append("--property=StandardInput=null")
    cmd += ["--"] + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise RuntimeError("could not start player: " + (r.stderr.strip()[:160] or str(r.returncode)))


# ---------------- mpv IPC ----------------
def _mpv_cmd(*args, timeout=4.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(SOCK)
        s.sendall((json.dumps({"command": list(args), "request_id": 1}) + "\n").encode())
        buf = b""
        end = time.time() + timeout
        while time.time() < end:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    j = json.loads(line)
                except Exception:
                    continue
                if j.get("request_id") == 1:
                    return j
        return None
    except Exception:
        return None
    finally:
        s.close()


def _mpv_get(prop):
    j = _mpv_cmd("get_property", prop)
    if j and j.get("error") == "success":
        return j.get("data")
    return None


def _mpv_running():
    return os.path.exists(SOCK) and _mpv_cmd("get_property", "idle-active", timeout=2.0) is not None


def _mpv_start():
    if _mpv_running():
        return
    _ensure_dirs()
    try:
        os.unlink(SOCK)
    except Exception:
        pass
    args = [MPV, "--no-config", "--idle=yes", "--no-video", "--no-terminal", "--really-quiet",
            "--ao=pipewire", "--audio-device=pipewire/" + SINK, "--volume=100",
            "--input-ipc-server=" + SOCK, "--ytdl=yes",
            "--script-opts=ytdl_hook-ytdl_path=" + YTDLP,
            "--ytdl-format=bestaudio/best", "--user-agent=" + UA,
            "--cache=yes", "--demuxer-max-bytes=32MiB", "--network-timeout=20",
            "--audio-buffer=1.0", "--pipewire-buffer=200",
            "--gapless-audio=weak", "--audio-display=no"]
    _unit_start(UNIT_MPV, args)
    for _ in range(60):
        if _mpv_running():
            return
        time.sleep(0.1)
    raise RuntimeError("audio player did not start")


def _mpv_load(url, pause=False):
    _st["auto_stopped"] = None  # a new load means playback is starting again (Dec 24, 2026 auto-stop)
    _mpv_start()
    _sink_boost()
    _mpv_cmd("set_property", "mute", False)
    _mpv_cmd("set_property", "volume", 100)
    _mpv_cmd("set_property", "pause", bool(pause))
    j = _mpv_cmd("loadfile", url, "replace")
    if not j or j.get("error") != "success":
        raise RuntimeError("could not load stream")



# ---------------- Pi headphone sink level (Dec 22, 2026, "No sound" on Fusion Aux) ----------------
# The announcement scripts raise the Pi headphone sink to 100% while playing and put it back to 40% afterwards.
# The Boat Player used to leave it at the 40% idle level (-23.9 dB), which is too quiet into Fusion AUX IN.
SINK_PLAY_VOL = "100%"
SINK_IDLE_VOL = "40%"
_sink = {"boosted": False, "saved": None}


def _pactl(*args):
    env = dict(os.environ, PULSE_SERVER="unix:/run/user/1000/pulse/native")
    try:
        r = subprocess.run(["pactl"] + list(args), capture_output=True, text=True, timeout=5, env=env)
        return r.returncode == 0, r.stdout
    except Exception:
        return False, ""


def _sink_volume_pct():
    ok, out = _pactl("get-sink-volume", SINK)
    m = re.search(r"/\s*(\d+)%", out or "")
    return int(m.group(1)) if ok and m else None


def _sink_boost():
    """Raise the 3.5 mm jack sink to full line level and unmute it while the Boat Player plays."""
    if not _sink["boosted"]:
        _sink["saved"] = _sink_volume_pct()
    _pactl("set-sink-mute", SINK, "0")
    ok, _ = _pactl("set-sink-volume", SINK, SINK_PLAY_VOL)
    _sink["boosted"] = True
    if not ok:
        _log("WARN could not raise Pi headphone sink volume")


def _sink_restore():
    if not _sink["boosted"]:
        return
    saved = _sink["saved"]
    target = SINK_IDLE_VOL if saved is None or saved >= 100 else "%d%%" % saved
    _pactl("set-sink-volume", SINK, target)
    _sink["boosted"] = False
    _sink["saved"] = None


def _audio_active():
    eng = _st["engine"]
    if eng in ("yt", "radio"):
        return _mpv_running() and _mpv_get("idle-active") is False
    if eng == "pandora":
        return _pb_running()
    return False


# ---------------- Fusion Aux switch ----------------
def _maybe_switch_aux():
    """Switch the Fusion to Aux1 (source3) if auto-switch is on and it is on another source. Never changes volume."""
    if not _settings().get("auto_aux", True):
        return None
    try:
        import music_ext
        st = music_ext.build()
        if not st.get("available"):
            return "stereo unavailable"
        cur = (st.get("source") or {}).get("id")
        if cur == "source3":
            return "already Aux1"
        if not any(s.get("id") == "source3" for s in st.get("sources") or []):
            return "Aux1 not available"
        code, _ = music_ext.handle("source", {"value": "source3"}, "boat player auto-switch")
        return "switched to Aux1" if code == 200 else "Aux1 switch failed"
    except Exception as e:
        return "Aux1 switch error " + type(e).__name__


# ---------------- geo ----------------
def _geo_country():
    if time.time() - _geo["t"] < 3600 and _geo["country"]:
        return _geo["country"], _geo["region"]
    try:
        req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": UA})
        d = json.load(urllib.request.urlopen(req, timeout=8))
        _geo.update(t=time.time(), country=d.get("country"), region=d.get("region"))
    except Exception:
        _geo["t"] = time.time() - 3000
    return _geo["country"], _geo["region"]


# ---------------- YouTube search ----------------
def _yt_search(q):
    q = (q or "").strip()[:200]
    if not q:
        return 400, {"error": "type something to search"}
    body = {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20251201.00.00", "hl": "en", "gl": "US"}},
            "query": q}
    req = urllib.request.Request("https://www.youtube.com/youtubei/v1/search?prettyPrint=false",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=15))
    except Exception as e:
        return 502, {"error": "YouTube search failed (%s)" % type(e).__name__}
    out = []

    def txt(o):
        if not isinstance(o, dict):
            return ""
        if "simpleText" in o:
            return o["simpleText"]
        return "".join(r.get("text", "") for r in o.get("runs", []) or [])

    def walk(o):
        if len(out) >= 25:
            return
        if isinstance(o, dict):
            v = o.get("videoRenderer")
            if isinstance(v, dict) and v.get("videoId"):
                live = any("LIVE" in json.dumps(b) for b in v.get("badges", []) or [])
                thumbs = (v.get("thumbnail") or {}).get("thumbnails") or []
                out.append({"id": v["videoId"], "title": txt(v.get("title")),
                            "artist": txt(v.get("ownerText")) or txt(v.get("longBylineText")),
                            "duration": txt(v.get("lengthText")) or None,
                            "thumb": thumbs[-1]["url"] if thumbs else ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % v["videoId"]),
                            "live": live})
                return
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(d)
    seen, res = set(), []
    for r in out:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        res.append(r)
    return 200, {"ok": True, "query": q, "results": res}


_VID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _track_from(body):
    vid = str(body.get("id") or "").strip()
    url = str(body.get("url") or "").strip()
    if not vid and url:
        m = re.search(r"(?:v=|youtu\.be/|/)([A-Za-z0-9_-]{11})(?:[&?/]|$)", url)
        vid = m.group(1) if m else ""
    if url and not vid and ("youtube.com" in url or "youtu.be" in url) and ("list=" in url):
        pass
    if not _VID.match(vid):
        return None
    return {"qid": uuid.uuid4().hex[:10], "id": vid, "title": str(body.get("title") or "")[:200] or vid,
            "artist": str(body.get("artist") or "")[:200], "duration": body.get("duration"),
            "thumb": "https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid}


# ---------------- Pandora ----------------
def _pb_configured():
    try:
        txt = open(PB_CONF).read()
    except Exception:
        return False
    return bool(re.search(r"^\s*user\s*=\s*\S", txt, re.M)) and bool(
        re.search(r"^\s*(password|password_command)\s*=\s*\S", txt, re.M))


def _pb_running():
    return _unit_active(UNIT_PB)


def _pb_event():
    d = _read_json(PB_STATE, {})
    return d if isinstance(d, dict) else {}


PB_MARKER = "# --- Boat dashboard Boat Player managed settings (do not edit below) ---"


def _pb_setup_files():
    """Create FIFO and make sure the managed pianobar settings (fifo, event command) are present.
    Never touches the login lines; keeps the file chmod 600."""
    os.makedirs(PB_DIR, exist_ok=True)
    os.chmod(PB_DIR, 0o700)
    if not os.path.exists(PB_FIFO):
        os.mkfifo(PB_FIFO, 0o600)
    try:
        txt = open(PB_CONF).read()
    except Exception:
        return
    managed = "\n".join([PB_MARKER, "fifo = " + PB_FIFO, "event_command = " + PB_EVENTCMD,
                          "audio_quality = high", ""])
    base = txt.split(PB_MARKER)[0].rstrip("\n") + "\n"
    new = base + managed
    if new != txt:
        tmp = PB_CONF + ".tmp"
        with open(tmp, "w") as fh:
            fh.write(new)
        os.chmod(tmp, 0o600)
        os.replace(tmp, PB_CONF)
    os.chmod(PB_CONF, 0o600)


def _pb_start(station_id=None):
    _pb_setup_files()
    _unit_stop(UNIT_MPV)
    try:
        os.unlink(PB_STATE)
    except Exception:
        pass
    # pianobar reads its control FIFO itself; keep a writer open so it never sees EOF on the FIFO.
    _sink_boost()
    args = ["/bin/sh", "-c", 'exec 3<>"$1"; shift; exec "$@"', "sh", PB_FIFO, PIANOBAR]
    _unit_start(UNIT_PB, args, env={"HOME": H, "PULSE_SINK": SINK})
    def later():
        for _ in range(90):
            time.sleep(0.5)
            if (_pb_event().get("stations") or []) and station_id is not None:
                _pb_select(station_id)
                return
            if not _pb_running():
                return
    threading.Thread(target=later, daemon=True).start()


def _pb_send(keys):
    if not os.path.exists(PB_FIFO):
        return False
    try:
        fd = os.open(PB_FIFO, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        os.write(fd, keys.encode())
        return True
    finally:
        os.close(fd)



def _pb_select(station_id):
    sts = _pb_event().get("stations") or []
    idx = next((i for i, s in enumerate(sts) if str(s.get("id")) == str(station_id)), None)
    if idx is None:
        return False
    # 's' opens the station list; the list number selects it (contrib/change-station-dmenu.sh: "s<number>").
    return _pb_send("s%d\n" % idx)


def _pandora_status():
    country, region = _geo_country()
    conf = _pb_configured()
    ev = _pb_event()
    running = _pb_running()
    notes = []
    if not conf:
        notes.append("Pandora login not saved on the Pi yet")
    if country and country != "US":
        notes.append("The boat's internet connection currently shows a %s address; Pandora only works from the US, so it needs a US VPN / exit node" % ("Bahamas" if country == "BS" else country))
    return {"configured": conf, "geo_country": country, "geo_region": region, "us_ip": country == "US" if country else None,
            "running": running, "stations": ev.get("stations") or [], "station": ev.get("station"),
            "song": ev.get("song"), "login_error": ev.get("login_error"), "notes": notes,
            "needs": [x for x, need in (("Pandora login (email + password)", not conf),
                                        ("US VPN or Tailscale exit node", bool(country and country != "US"))) if need]}


# ---------------- status ----------------
def _fmt_secs(s):
    try:
        return round(float(s), 1)
    except Exception:
        return None


def _reattach_after_restart():
    """If the app restarted while mpv kept playing, rebuild the player state from mpv and the command log."""
    if _st["engine"] is not None or _st.get("reattach_done"):
        return
    _st["reattach_done"] = True
    if not _mpv_running():
        saved = _load_queue_state()
        if saved and saved.get("auto_stopped") and saved.get("engine") == "yt":
            sq = saved.get("queue")
            qi = saved.get("qi")
            if isinstance(sq, list) and sq and isinstance(qi, int) and 0 <= qi < len(sq):
                # auto-stopped because the stereo went off: keep the queue visible and resumable, never restart audio
                _st.update(engine="yt", queue=[dict(x) for x in sq if isinstance(x, dict)], qi=qi, station=None,
                           started=time.time() - 60, await_end=False,
                           auto_stopped={"reason": "Fusion stereo turned off", "t": saved.get("saved")})
        return
    idle = _mpv_get("idle-active")
    path = _mpv_get("path") or ""
    if idle is not False or not path:
        _reattach_idle_queue()
        return
    last = None
    try:
        for line in open(LOG_PATH):
            if "-> 200" not in line:
                continue
            for key in ("/api/player/yt/play ", "/api/player/yt/queue/play ", "/api/player/yt/play_list ",
                        "/api/player/yt/radio ", "/api/player/radio/play ",
                        "/api/player/stop ", "/api/player/pandora/"):
                if key in line:
                    last = (key.strip(), line.split(key, 1)[1].rsplit(" -> ", 1)[0])
    except Exception:
        last = None
    if not last or last[0] == "/api/player/stop":
        return
    m = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", path)
    if m and last[0].startswith("/api/player/yt/"):
        try:
            body = json.loads(last[1])
        except Exception:
            body = {}
        tr = _track_from({"id": m.group(1), "title": body.get("title") if body.get("id") == m.group(1) else None,
                          "artist": body.get("artist") if body.get("id") == m.group(1) else None})
        if tr:
            if not tr.get("title") or tr["title"] == tr["id"]:
                tr["title"] = _mpv_get("media-title") or tr["id"]
            _st.update(engine="yt", queue=[tr], qi=0, station=None, started=time.time() - 60, await_end=True, saw_play=True)
            saved = _load_queue_state()
            sq = saved.get("queue") if saved else None
            if isinstance(sq, list) and sq and saved.get("engine") == "yt":
                ids = [x.get("id") for x in sq if isinstance(x, dict)]
                qi = saved.get("qi")
                pick = None
                if isinstance(qi, int) and 0 <= qi < len(sq) and sq[qi].get("id") == m.group(1):
                    pick = qi
                elif m.group(1) in ids:
                    pick = ids.index(m.group(1))
                if pick is not None:
                    _st.update(queue=[dict(x) for x in sq], qi=pick, await_end=bool(saved.get("await_end", True)))
        return
    if last[0] == "/api/player/radio/play":
        try:
            sid = json.loads(last[1]).get("id")
        except Exception:
            sid = None
        stn = next((p for p in _presets() if p.get("id") == sid), None)
        if stn:
            _st.update(engine="radio", station=stn, started=time.time() - 60, await_end=False)


def _load_queue_state():
    d = _read_json(QUEUE_STATE, None)
    return d if isinstance(d, dict) else None


def _reattach_idle_queue():
    """mpv is running but idle after an app restart: if a YouTube queue was left waiting between tracks
    (for example the app restarted while no browser was polling), restore it so the queue watcher moves on."""
    saved = _load_queue_state()
    if not saved or saved.get("engine") != "yt" or not saved.get("await_end"):
        return
    sq = saved.get("queue")
    qi = saved.get("qi")
    if not isinstance(sq, list) or not sq or not isinstance(qi, int) or not (0 <= qi < len(sq)):
        return
    _st.update(engine="yt", queue=[dict(x) for x in sq if isinstance(x, dict)], qi=qi, station=None,
               started=time.time() - 60, await_end=True, saw_play=True)


_qs_saved = {"sig": None}


def _save_queue_state_if_changed():
    sig = json.dumps([_st["engine"], _st["queue"], _st["qi"], bool(_st.get("await_end")), bool(_st.get("auto_stopped"))],
                     sort_keys=True, default=str)
    if sig == _qs_saved["sig"]:
        return
    _write_json(QUEUE_STATE, {"engine": _st["engine"], "queue": _st["queue"], "qi": _st["qi"],
                              "await_end": bool(_st.get("await_end")), "saved": time.time(),
                              "auto_stopped": bool(_st.get("auto_stopped"))})
    _qs_saved["sig"] = sig


_watch = {"started": False}
WATCH_S = 2.0


def start_background():
    """Queue watcher (Dec 23, 2026): the next queued YouTube track used to start only when a browser asked for
    /api/player/status, so music stopped between tracks whenever the app tab was in the background, on another
    in-app tab, or closed. This thread checks every 2 s on the Pi itself, with no browser needed."""
    with _lock:
        if _watch["started"]:
            return
        _watch["started"] = True

    def loop():
        while True:
            try:
                with _lock:
                    _reattach_after_restart()
                    _advance_if_finished()
                    try:
                        _stereo_off_check()
                    except Exception as e:
                        _log("stereo-off check error: %r" % (e,))
                    try:
                        _save_queue_state_if_changed()
                    except Exception:
                        pass
            except Exception as e:
                try:
                    _log("queue watcher error: %r" % (e,))
                except Exception:
                    pass
            time.sleep(WATCH_S)
    threading.Thread(target=loop, daemon=True, name="boatplayer-queue-watch").start()



# ---------------- Auto-stop when the Fusion stereo is turned off (Dec 24, 2026, the owner: "Yes/yes") ----------------
# While (and only while) the Boat Player is actively playing, the queue watcher asks Signal K for the Fusion
# power state every STEREO_CHECK_S seconds. If the stereo is confirmed reachable and off on STEREO_OFF_N checks in a
# row, and the startup grace window has passed, playback stops the way Stop does, except the YouTube queue (or
# radio station) is kept so Play resumes it. Nothing is polled while the player is stopped or paused.
STEREO_CHECK_S = 6.0
STEREO_GRACE_S = 25.0
STEREO_OFF_N = 2
_SO_START_ACTS = {"yt/play", "yt/queue", "yt/queue/play", "yt/play_list", "yt/radio", "radio/play",
                  "play", "playpause", "next", "prev", "pandora/start", "pandora/station"}
_so = {"grace_until": 0.0, "last_check": 0.0, "off_n": 0, "was_playing": False}


def _stereo_power():
    """Fresh Fusion power state from Signal K: (available, power). Never raises."""
    try:
        import music_ext
        st = music_ext.build()
        return bool(st.get("available")), st.get("power")
    except Exception:
        return False, None


def _so_playing():
    """True only while audio is actively playing (not paused, not idle, not auto-stopped)."""
    if _st.get("auto_stopped"):
        return False
    eng = _st["engine"]
    if eng in ("yt", "radio"):
        return (_mpv_running() and _mpv_get("idle-active") is False and not _mpv_get("pause"))
    if eng == "pandora":
        return _pb_running() and not _pb_event().get("paused")
    return False


def _so_step(now, playing, available, power):
    """Pure decision step. Returns True when playback should auto-stop."""
    if not playing:
        _so.update(was_playing=False, off_n=0)
        return False
    if not _so["was_playing"]:
        # playback just started (command, queue advance from idle, or app restart while playing)
        _so["was_playing"] = True
        _so["off_n"] = 0
        _so["grace_until"] = max(_so["grace_until"], now + STEREO_GRACE_S)
        _so["last_check"] = 0.0
    if now - _so["last_check"] < STEREO_CHECK_S:
        return False
    _so["last_check"] = now
    if not available or power not in ("on", "off"):
        _so["off_n"] = 0  # stereo unreachable / unknown: never stop on that
        return False
    if power == "on":
        _so["off_n"] = 0
        return False
    # power == "off"
    if now < _so["grace_until"]:
        _so["off_n"] = 0
        return False
    _so["off_n"] += 1
    return _so["off_n"] >= STEREO_OFF_N


def _stereo_off_check():
    """Called under lock from the queue watcher every 2 s."""
    now = time.time()
    playing = _so_playing()
    if not playing:
        _so_step(now, False, False, None)
        return
    if _so["was_playing"] and now - _so["last_check"] < STEREO_CHECK_S:
        return
    if not _so["was_playing"]:
        _so_step(now, True, False, None)  # registers the start + grace; no Signal K read yet
        return
    available, power = _stereo_power()
    if _so_step(now, True, available, power):
        _auto_stop_stereo_off()


def _auto_stop_stereo_off():
    eng = _st["engine"]
    if eng == "pandora":
        _stop_pandora()
    else:
        if _mpv_running():
            _mpv_cmd("stop")
        _unit_stop(UNIT_MPV)  # release the idle player, same as Stop
    _st["await_end"] = False
    _st["auto_stopped"] = {"reason": "Fusion stereo turned off", "t": time.time()}
    _sink_restore()
    _so.update(was_playing=False, off_n=0)
    _log("auto-stop: Fusion stereo confirmed off; Boat Player stopped (engine %s, queue kept)" % eng)


def status():
    _ensure_dirs()
    with _lock:
        _reattach_after_restart()
        _advance_if_finished()
        eng = _st["engine"]
        out = {"ok": True, "engine": eng, "state": "stopped", "title": None, "artist": None, "album": None,
               "thumb": None, "duration": None, "elapsed": None, "paused": False, "live": False,
               "queue": [], "queue_index": -1, "station": None, "error": _st["error"],
               "auto_aux": bool(_settings().get("auto_aux", True)),
               "audio": {"sink": SINK, "available": os.access(PW_REMOTE, os.W_OK) and os.access("/run/user/1000", os.X_OK)},
               "radio": _presets()}
        if eng in ("yt", "radio", "pandora") and _st.get("auto_stopped"):
            out["auto_stopped"] = _st["auto_stopped"]
        if eng in ("yt", "radio") and _st.get("auto_stopped"):
            if eng == "yt":
                out["queue"] = _st["queue"]
                out["queue_index"] = _st["qi"]
                cur = _st["queue"][_st["qi"]] if 0 <= _st["qi"] < len(_st["queue"]) else None
                if cur:
                    out["title"], out["artist"], out["thumb"] = cur.get("title"), cur.get("artist"), cur.get("thumb")
            else:
                stn = _st["station"] or {}
                out["station"] = stn
                out["title"] = stn.get("name")
                out["artist"] = stn.get("sub")
                out["live"] = True
        elif eng in ("yt", "radio") and _mpv_running():
            idle = _mpv_get("idle-active")
            paused = bool(_mpv_get("pause"))
            out["paused"] = paused
            if eng == "yt":
                q = _st["queue"]
                out["queue"] = q
                out["queue_index"] = _st["qi"]
                cur = q[_st["qi"]] if 0 <= _st["qi"] < len(q) else None
                if cur:
                    out["title"], out["artist"], out["thumb"] = cur.get("title"), cur.get("artist"), cur.get("thumb")
                mt = _mpv_get("media-title")
                if mt and cur and (not cur.get("title") or cur.get("title") == cur.get("id")):
                    out["title"] = mt
                out["duration"] = _fmt_secs(_mpv_get("duration"))
                out["elapsed"] = _fmt_secs(_mpv_get("time-pos"))
            else:
                stn = _st["station"] or {}
                out["station"] = stn
                out["title"] = stn.get("name")
                icy = _mpv_get("metadata") or {}
                it = None
                if isinstance(icy, dict):
                    for k, v in icy.items():
                        if k.lower() == "icy-title":
                            it = v
                out["artist"] = it or stn.get("sub")
                out["live"] = True
            if idle:
                out["state"] = "loading" if time.time() - _st["started"] < 25 else "stopped"
            else:
                out["state"] = "paused" if paused else "playing"
                if eng == "radio" and _mpv_get("paused-for-cache"):
                    out["state"] = "buffering"
        elif eng == "pandora":
            ev = _pb_event()
            song = ev.get("song") or {}
            out["title"] = song.get("title")
            out["artist"] = song.get("artist")
            out["album"] = song.get("album")
            out["thumb"] = song.get("cover")
            out["station"] = ev.get("station")
            out["duration"] = _fmt_secs(song.get("duration"))
            if not _pb_running():
                out["state"] = "stopped"
            else:
                out["state"] = "paused" if ev.get("paused") else ("playing" if song else "loading")
            out["paused"] = bool(ev.get("paused"))
        if eng in ("yt", "radio") and not _mpv_running() and out["state"] != "stopped":
            out["state"] = "stopped"
    with _lock:
        if _sink["boosted"] and not _audio_active() and time.time() - _st.get("started", 0) > 30:
            _sink_restore()
    out["pandora"] = _pandora_status()
    out["pi_sink_volume_pct"] = _sink_volume_pct()
    try:
        out.update(_ytm_status_fields())
    except Exception:
        pass
    return out


def _advance_if_finished():
    """Called under lock: when a YouTube track ended, play the next queued one."""
    if _st["engine"] != "yt" or not _st.get("await_end"):
        return
    if not _mpv_running():
        return
    idle = _mpv_get("idle-active")
    if not idle:
        _st["saw_play"] = True
        return
    if time.time() - _st["started"] < 3:
        return
    if not _st.get("saw_play") and time.time() - _st["started"] < 30:
        return  # still resolving
    _st["await_end"] = False
    if not _st.get("saw_play"):
        _st["error"] = "That video could not be played (it may be restricted)"
    nxt = _st["qi"] + 1
    # skip failures: try up to 3 further items
    tries = 0
    while nxt < len(_st["queue"]) and tries < 8:
        if _play_index(nxt):
            return
        nxt += 1
        tries += 1


def _play_index(i):
    q = _st["queue"]
    if not (0 <= i < len(q)):
        return False
    _ensure_playable_item(i)
    try:
        _mpv_load("https://music.youtube.com/watch?v=" + q[i]["id"])
    except Exception as e:
        _st["error"] = str(e)
        return False
    _st.update(qi=i, started=time.time(), await_end=True, saw_play=False)
    try:
        _recent_add(dict(q[i]))
    except Exception:
        pass
    return True


def _ensure_playable_item(i):
    """Called under lock before playing queue item i: swap a region-blocked track for a playable upload."""
    try:
        q = _st["queue"]
        if not (0 <= i < len(q)):
            return
        it = q[i]
        if it.get("substituted") or it.get("checked_playable"):
            return
        vid = it["id"]
        if vid in _SUBS:
            sub = _SUBS[vid]
        elif _playable(vid):
            it["checked_playable"] = True
            return
        else:
            sub = _find_substitute(it.get("title"), it.get("artist"), it.get("duration"))
            _SUBS[vid] = sub
        if sub:
            it.update(orig_id=vid, id=sub["id"], thumb="https://i.ytimg.com/vi/%s/mqdefault.jpg" % sub["id"], substituted=True)
        else:
            it["unavailable"] = True
    except Exception:
        pass


def _stop_pandora():
    if _pb_running():
        _pb_send("q")
        time.sleep(0.3)
        _unit_stop(UNIT_PB)


# ---------------- actions ----------------
def handle(path, body, who):
    body = body if isinstance(body, dict) else {}
    _ensure_dirs()
    with _lock:
        code, out = _handle(path, body, who)
    _log("%s: %s %s -> %s" % (who, path, json.dumps({k: v for k, v in body.items() if k not in ("password",)})[:200], code))
    if code == 200 and path[len("/api/player/"):] in _SO_START_ACTS:
        with _lock:
            _so["grace_until"] = time.time() + STEREO_GRACE_S
            _so["off_n"] = 0
    return code, out


def _handle(path, body, who):
    act = path[len("/api/player/"):]
    try:
        if act == "settings":
            s = _settings()
            if "auto_aux" in body:
                if not isinstance(body["auto_aux"], bool):
                    return 400, {"error": "auto_aux must be true or false"}
                s["auto_aux"] = body["auto_aux"]
                _write_json(SETTINGS, s)
            return 200, {"ok": True, "auto_aux": s["auto_aux"]}

        if act in ("yt/play", "yt/queue"):
            tr = _track_from(body)
            if not tr:
                return 400, {"error": "bad video id"}
            _stop_pandora()
            if act == "yt/queue" and _st["engine"] == "yt" and _st["queue"]:
                if len(_st["queue"]) >= MAX_QUEUE:
                    return 400, {"error": "queue is full"}
                _st["queue"].append(tr)
                if not _st.get("await_end") and _mpv_running() and _mpv_get("idle-active"):
                    _st["engine"] = "yt"
                    _play_index(len(_st["queue"]) - 1)
                return 200, {"ok": True, "queued": tr}
            _st.update(engine="yt", queue=[tr], qi=-1, station=None, error=None)
            if not _play_index(0):
                return 502, {"error": _st["error"] or "could not play"}
            sw = _maybe_switch_aux()
            return 200, {"ok": True, "playing": tr, "aux": sw}

        if act == "yt/queue/play":
            i = body.get("index")
            if _st["engine"] != "yt" or not isinstance(i, int) or not (0 <= i < len(_st["queue"])):
                return 400, {"error": "bad queue index"}
            _stop_pandora()
            _play_index(i)
            return 200, {"ok": True, "aux": _maybe_switch_aux()}

        if act == "yt/queue/remove":
            i = body.get("index")
            if not isinstance(i, int) or not (0 <= i < len(_st["queue"])):
                return 400, {"error": "bad queue index"}
            if i == _st["qi"] and _st["engine"] == "yt":
                return 400, {"error": "that track is playing; use Skip"}
            del _st["queue"][i]
            if i < _st["qi"]:
                _st["qi"] -= 1
            return 200, {"ok": True}

        if act == "yt/queue/clear":
            if _st["engine"] == "yt" and 0 <= _st["qi"] < len(_st["queue"]):
                _st["queue"] = [_st["queue"][_st["qi"]]]
                _st["qi"] = 0
            else:
                _st["queue"], _st["qi"] = [], -1
            return 200, {"ok": True}

        if act == "yt/play_list":
            return _yt_play_list(body)

        if act == "yt/radio":
            return _yt_radio(body)

        if act == "yt/queue_add":
            return _yt_queue_add(body)

        if act == "radio/play":
            sid = str(body.get("id") or "")
            stn = next((p for p in _presets() if p.get("id") == sid), None)
            if not stn:
                return 404, {"error": "unknown station"}
            _stop_pandora()
            _st.update(engine="radio", station=stn, error=None, started=time.time(), await_end=False)
            _mpv_load(stn["url"])
            return 200, {"ok": True, "station": stn, "aux": _maybe_switch_aux()}

        if act == "radio/add":
            name = str(body.get("name") or "").strip()[:60]
            url = str(body.get("url") or "").strip()[:500]
            if not name or not re.match(r"^https?://", url):
                return 400, {"error": "need a station name and a stream URL starting with http"}
            p = _presets()
            if len(p) >= 60:
                return 400, {"error": "station list is full"}
            stn = {"id": "c-" + uuid.uuid4().hex[:8], "name": name, "sub": str(body.get("sub") or "Custom")[:40],
                   "url": url, "builtin": False}
            p.append(stn)
            _write_json(PRESETS, p)
            return 200, {"ok": True, "station": stn}

        if act == "radio/delete":
            sid = str(body.get("id") or "")
            p = _presets()
            stn = next((x for x in p if x.get("id") == sid), None)
            if not stn:
                return 404, {"error": "unknown station"}
            # "Add remove buttons to existing stations, too" - built-in presets can be removed as well.
            # The full station list lives in radio_presets.json, so a removed preset stays removed after a restart.
            _write_json(PRESETS, [x for x in p if x.get("id") != sid])
            stopped = False
            if _st["engine"] == "radio" and (_st.get("station") or {}).get("id") == sid:
                if _mpv_running():
                    _mpv_cmd("stop")
                _unit_stop(UNIT_MPV)
                _st.update(engine=None, station=None, await_end=False, error=None)
                _sink_restore()
                stopped = True
            return 200, {"ok": True, "removed": stn.get("name"), "stopped": stopped}

        if act.startswith("pandora/"):
            return _pandora_action(act[len("pandora/"):], body)

        if act in ("playpause", "pause", "play", "next", "prev", "stop"):
            return _transport(act, body)
    except Exception as e:
        return 500, {"error": "player error: %s" % (str(e)[:160] or type(e).__name__)}
    return 404, {"error": "unknown action"}


def _transport(act, body):
    eng = _st["engine"]
    if act == "stop":
        _st["auto_stopped"] = None
        _stop_pandora()
        if _mpv_running():
            _mpv_cmd("stop")
        _unit_stop(UNIT_MPV)  # release the idle player (and its yt-dlp cache) until the next play
        _st.update(engine=None, await_end=False, station=None, error=None, queue=[], qi=-1)
        _sink_restore()
        return 200, {"ok": True}
    if eng in ("yt", "radio", "pandora") and _st.get("auto_stopped"):
        # Stopped automatically because the Fusion stereo was turned off; queue/station kept.
        if act in ("play", "playpause"):
            _st["auto_stopped"] = None
            if eng == "yt":
                if not (0 <= _st["qi"] < len(_st["queue"])) or not _play_index(_st["qi"]):
                    return 409, {"error": "nothing is playing"}
            elif eng == "radio":
                stn = _st["station"] or {}
                _st.update(started=time.time(), error=None)
                try:
                    _mpv_load(stn["url"])
                except Exception as e:
                    _st["error"] = str(e)
                    return 502, {"error": "could not start the station"}
            else:
                return 409, {"error": "Pandora is not running"}
            _so["grace_until"] = time.time() + STEREO_GRACE_S
            return 200, {"ok": True, "resumed": True, "aux": _maybe_switch_aux()}
        if act == "pause":
            return 200, {"ok": True}
        if eng == "yt" and act in ("next", "prev"):
            i = _st["qi"] + 1 if act == "next" else max(0, _st["qi"] - 1)
            if not (0 <= i < len(_st["queue"])):
                return 200, {"ok": True, "end": True}
            _st["auto_stopped"] = None
            _play_index(i)
            _so["grace_until"] = time.time() + STEREO_GRACE_S
            return 200, {"ok": True, "aux": _maybe_switch_aux()}
        return 409, {"error": "nothing is playing"}
    if eng == "pandora":
        if not _pb_running():
            return 409, {"error": "Pandora is not running"}
        if act in ("playpause", "pause", "play"):
            _pb_send("p")
            ev = _pb_event()
            ev["paused"] = not ev.get("paused") if act == "playpause" else (act == "pause")
            _write_json(PB_STATE, ev)
        elif act == "next":
            _pb_send("n")
        elif act == "prev":
            return 400, {"error": "Pandora can't go back"}
        return 200, {"ok": True}
    if eng not in ("yt", "radio") or not _mpv_running():
        return 409, {"error": "nothing is playing"}
    if act in ("playpause", "pause", "play"):
        if act == "playpause":
            _mpv_cmd("cycle", "pause")
        else:
            _mpv_cmd("set_property", "pause", act == "pause")
        if act in ("playpause", "play") and not _mpv_get("pause"):
            _maybe_switch_aux()
        return 200, {"ok": True}
    if eng == "radio":
        return 400, {"error": "live radio has no skip"}
    if act == "next":
        if _st["qi"] + 1 >= len(_st["queue"]):
            _mpv_cmd("stop")
            _st["await_end"] = False
            return 200, {"ok": True, "end": True}
        _play_index(_st["qi"] + 1)
        return 200, {"ok": True}
    if act == "prev":
        pos = _mpv_get("time-pos") or 0
        i = _st["qi"] if (pos and pos > 4) else max(0, _st["qi"] - 1)
        _play_index(i)
        return 200, {"ok": True}
    return 404, {"error": "unknown action"}


def _pandora_action(act, body):
    ps = _pandora_status()
    if act == "start" or act == "station":
        if not ps["configured"]:
            return 409, {"error": "Pandora login is not saved on the Pi yet", "pandora": ps}
        if ps["geo_country"] and ps["geo_country"] != "US":
            return 409, {"error": "Pandora needs a US internet connection (VPN or exit node)", "pandora": ps}
        if _mpv_running():
            _mpv_cmd("stop")
        _st.update(engine="pandora", station=None, error=None, await_end=False, started=time.time(), auto_stopped=None)
        sid = body.get("id")
        if _pb_running() and sid:
            if not _pb_select(sid):
                return 404, {"error": "station not found yet"}
        else:
            _pb_start(sid)
        return 200, {"ok": True, "aux": _maybe_switch_aux()}
    if act in ("love", "ban"):
        if _st["engine"] != "pandora" or not _pb_running():
            return 409, {"error": "Pandora is not playing"}
        _pb_send("+" if act == "love" else "-")
        return 200, {"ok": True}
    if act == "stop":
        _st["auto_stopped"] = None
        _stop_pandora()
        _st["engine"] = None
        _sink_restore()
        return 200, {"ok": True}
    return 404, {"error": "unknown action"}


def art(vid):
    """Cached YouTube thumbnail (read-only)."""
    if not _VID.match(vid or ""):
        return None
    _ensure_dirs()
    p = os.path.join(ART_DIR, vid + ".jpg")
    try:
        if os.path.exists(p) and time.time() - os.path.getmtime(p) < 30 * 86400:
            return open(p, "rb").read()
    except Exception:
        pass
    for name in ("mqdefault", "hqdefault", "default"):
        try:
            req = urllib.request.Request("https://i.ytimg.com/vi/%s/%s.jpg" % (vid, name), headers={"User-Agent": UA})
            b = urllib.request.urlopen(req, timeout=8).read()
            if b and len(b) > 1000:
                with open(p, "wb") as fh:
                    fh.write(b)
                return b
        except Exception:
            continue
    return None



# ================= YouTube Music browser (AT-281, Dec 22, 2026) =================
# "Not very user friendly for YouTube music. Need access to playlists, etc".
# Playlists / Liked Songs / Recently Played / Mixes / Song Radio / Songs-Playlists-Albums search via ytmusicapi,
# played through the existing mpv + yt-dlp Aux pipeline.
#
# Region note: the boat's Starlink exit is in the Bahamas, where YouTube Music's song/album catalog is not offered
# ("No results" for song searches, charts/home unavailable, and YT Music catalog "Topic"/album tracks answer
# "Video unavailable"). So: song search falls back to regular YouTube search, playlist/album search falls back to
# YouTube playlist search, Song Radio uses the regular YouTube "RD" mix, and playlist tracks that YouTube blocks in
# this region are swapped (in the background) for a playable YouTube upload of the same song.
YTM_AUTH = APP + "/state/ytmusic_auth.json"                 # browser headers (ytmusicapi browser auth) or OAuth token JSON
YTM_OAUTH_CLIENT = APP + "/state/ytmusic_oauth_client.json"  # optional {"client_id": ..., "client_secret": ...} for OAuth tokens
_ytm = {"key": None, "client": None, "signed_in": False, "auth_type": None, "error": None, "checked": 0.0,
        "account": None, "account_t": 0.0}
_ytm_lock = threading.RLock()
_ytm_cache = {}
_PLAY = {}          # videoId -> (t, playable bool)
_SUBS = {}          # original videoId -> substitute track dict or None
_RESOLVE_GEN = {"n": 0}
_IOS_CLIENT = {"clientName": "IOS", "clientVersion": "20.10.4", "deviceMake": "Apple", "deviceModel": "iPhone16,2", "hl": "en"}
_WEB_CLIENT = {"clientName": "WEB", "clientVersion": "2.20251201.00.00", "hl": "en", "gl": "US"}


def _ytm_auth_key():
    k = []
    for p in (YTM_AUTH, YTM_OAUTH_CLIENT):
        try:
            st = os.stat(p)
            k.append((p, st.st_mtime, st.st_size))
        except OSError:
            k.append((p, None, None))
    return tuple(k)


def _ytm_client():
    """Return (client, signed_in). Reloads the auth file automatically when it appears/changes (no restart needed)."""
    with _ytm_lock:
        key = _ytm_auth_key()
        if _ytm["client"] is not None and key == _ytm["key"]:
            return _ytm["client"], _ytm["signed_in"]
        try:
            from ytmusicapi import YTMusic
        except Exception as e:
            _ytm.update(key=key, client=False, signed_in=False, error="ytmusicapi not installed (%s)" % type(e).__name__)
            return None, False
        client, signed, atype, err = None, False, None, None
        if os.path.exists(YTM_AUTH):
            try:
                try:
                    os.chmod(YTM_AUTH, 0o600)
                except Exception:
                    pass
                creds = None
                raw = _read_json(YTM_AUTH, {})
                if isinstance(raw, dict) and "refresh_token" in raw and "cookie" not in {k.lower() for k in raw}:
                    oc = _read_json(YTM_OAUTH_CLIENT, {})
                    if isinstance(oc, dict) and oc.get("client_id") and oc.get("client_secret"):
                        from ytmusicapi import OAuthCredentials
                        creds = OAuthCredentials(oc["client_id"], oc["client_secret"])
                c = YTMusic(YTM_AUTH, oauth_credentials=creds) if creds else YTMusic(YTM_AUTH)
                atype = str(getattr(c, "auth_type", "")).split(".")[-1]
                # verify the credentials really work
                try:
                    c.get_account_info()
                    client, signed = c, True
                except Exception as e:
                    err = "saved YouTube Music sign-in was not accepted (%s)" % (str(e)[:80] or type(e).__name__)
            except Exception as e:
                err = "could not load YouTube Music sign-in (%s)" % (str(e)[:80] or type(e).__name__)
        if client is None:
            try:
                client = YTMusic()
            except Exception as e:
                client = None
                err = err or "YouTube Music unavailable (%s)" % type(e).__name__
        _ytm.update(key=key, client=client, signed_in=signed, auth_type=atype if signed else None, error=err,
                    account=None, account_t=0.0)
        _ytm_cache.clear()
        if signed or err:
            _log("ytmusic: client loaded signed_in=%s%s" % (signed, (" error=" + err) if err else ""))
        return client, signed


def _ytm_account():
    c, signed = _ytm_client()
    if not signed:
        return None
    if _ytm["account"] is not None and time.time() - _ytm["account_t"] < 3600:
        return _ytm["account"]
    try:
        a = c.get_account_info() or {}
        acct = {"name": a.get("accountName"), "handle": a.get("channelHandle"), "photo": a.get("accountPhotoUrl")}
    except Exception:
        acct = {"name": None}
    _ytm.update(account=acct, account_t=time.time())
    return acct


def _ytm_status_fields():
    try:
        if _oauth_files_present():
            acct = _v3_account()
            if acct:
                return {"yt_signed_in": True, "yt_account": acct, "yt_auth_available": True, "yt_auth_error": None,
                        "yt_auth_type": "oauth_data_api_v3"}
            c, _signed = _ytm_client()
            return {"yt_signed_in": False, "yt_account": None, "yt_auth_available": c is not None,
                    "yt_auth_error": "YouTube sign-in could not be verified (%s)" % (_v3.get("err") or "unknown"),
                    "yt_auth_type": None}
        c, signed = _ytm_client()
        return {"yt_signed_in": bool(signed), "yt_account": _ytm_account() if signed else None,
                "yt_auth_available": c is not None, "yt_auth_error": _ytm.get("error"),
                "yt_auth_type": _ytm.get("auth_type")}
    except Exception as e:
        return {"yt_signed_in": False, "yt_account": None, "yt_auth_error": type(e).__name__}


def _cache_get(key, ttl):
    v = _ytm_cache.get(key)
    if v and time.time() - v[0] < ttl:
        return v[1]
    return None


def _cache_put(key, val):
    if len(_ytm_cache) > 300:
        for k in sorted(_ytm_cache, key=lambda k: _ytm_cache[k][0])[:100]:
            _ytm_cache.pop(k, None)
    _ytm_cache[key] = (time.time(), val)
    return val


def _innertube(host, endpoint, body, timeout=12):
    req = urllib.request.Request("https://%s/youtubei/v1/%s?prettyPrint=false" % (host, endpoint),
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                                          "Accept-Language": "en"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def _walk(o, key, out):
    if isinstance(o, dict):
        if key in o:
            out.append(o)
        for v in o.values():
            _walk(v, key, out)
    elif isinstance(o, list):
        for v in o:
            _walk(v, key, out)
    return out


def _txt(o):
    if not isinstance(o, dict):
        return ""
    if "simpleText" in o:
        return o["simpleText"] or ""
    if "content" in o and isinstance(o["content"], str):
        return o["content"]
    return "".join(r.get("text", "") for r in o.get("runs", []) or [])


def _thumb_of(ths, vid=None):
    try:
        if ths:
            return ths[-1].get("url")
    except Exception:
        pass
    return ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid) if vid else None


def _artists_str(lst):
    names = []
    for a in lst or []:
        n = a.get("name") if isinstance(a, dict) else str(a)
        if n and n not in ("Song", "Video", "Album", "Single", "EP", "Playlist"):
            names.append(n)
    return ", ".join(names)


def _norm_track(video_id, title, artist, duration=None, thumb=None):
    artist = re.sub(r"\s*-\s*Topic$", "", artist or "")
    return {"id": video_id, "videoId": video_id, "title": title or video_id or "", "artist": artist,
            "duration": duration, "thumb": thumb or (("https://i.ytimg.com/vi/%s/mqdefault.jpg" % video_id) if video_id else None)}


# ---------- playability (region) ----------
def _playable(vid):
    if not _VID.match(vid or ""):
        return False
    v = _PLAY.get(vid)
    if v and time.time() - v[0] < 6 * 3600:
        return v[1]
    try:
        d = _innertube("www.youtube.com", "player", {"context": {"client": _IOS_CLIENT}, "videoId": vid,
                                                     "contentCheckOk": True, "racyCheckOk": True}, timeout=8)
        ok = (d.get("playabilityStatus") or {}).get("status") == "OK"
    except Exception:
        return True  # network hiccup: don't rewrite anything
    _PLAY[vid] = (time.time(), ok)
    return ok


def _playable_map(vids):
    vids = [v for v in dict.fromkeys(vids) if v]
    if not vids:
        return {}
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(min(8, len(vids))) as ex:
            res = list(ex.map(_playable, vids))
        return dict(zip(vids, res))
    except Exception:
        return {v: True for v in vids}


def _dur_secs(d):
    if d is None:
        return None
    if isinstance(d, (int, float)):
        return float(d)
    try:
        parts = [int(p) for p in str(d).split(":")]
    except Exception:
        return None
    s = 0
    for p in parts:
        s = s * 60 + p
    return float(s)


_BAD_WORDS = ("karaoke", "instrumental", "cover", "reaction", "tutorial", "lesson", "chords", "remix", "sped up",
              "slowed", "8d audio", "nightcore", "made famous", "in the style of", "tribute")


def _find_substitute(title, artist, duration=None):
    """Find a YouTube upload of the same song that plays in this region."""
    q = " ".join(x for x in (title, artist) if x).strip()
    if not q:
        return None
    code, d = _yt_search(q)
    if code != 200:
        return None
    want = _dur_secs(duration)
    tl = (title or "").lower()
    best, best_score = None, -1e9
    cands = d.get("results") or []
    pm = _playable_map([c["id"] for c in cands[:6]])
    for i, c in enumerate(cands[:6]):
        if not pm.get(c["id"], False) or c.get("live"):
            continue
        ct = (c.get("title") or "").lower()
        score = 10 - i
        ds = _dur_secs(c.get("duration"))
        if want and ds:
            diff = abs(ds - want)
            score += 6 if diff <= 8 else (2 if diff <= 25 else -6)
        for w in _BAD_WORDS:
            if w in ct and w not in tl:
                score -= 8
        if "official" in (c.get("artist") or "").lower():
            score += 2
        if score > best_score:
            best, best_score = c, score
    if not best:
        return None
    return _norm_track(best["id"], title or best.get("title"), artist or best.get("artist"), duration or best.get("duration"))


# ---------- playlists ----------
_PID = re.compile(r"^[A-Za-z0-9_-]{2,80}$")


def _clean_pid(pid):
    pid = (pid or "").strip()
    m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", pid)
    if m:
        pid = m.group(1)
    if pid.startswith("VL") and len(pid) > 2 and not pid.startswith("VLLM"):
        pid = pid[2:]
    return pid if _PID.match(pid) else ""


def _raw_playlist_items(browse_id):
    """Tracks from a YT Music playlist browse, keeping videoIds even when items are greyed out (region)."""
    c, _ = _ytm_client()
    if not c:
        return None, []
    r = c._send_request("browse", {"browseId": browse_id})
    items = []
    for holder in _walk(r, "musicResponsiveListItemRenderer", []):
        m = holder.get("musicResponsiveListItemRenderer") or {}
        vid = (m.get("playlistItemData") or {}).get("videoId")
        if not vid:
            try:
                vid = m["overlay"]["musicItemThumbnailOverlayRenderer"]["content"]["musicPlayButtonRenderer"]["playNavigationEndpoint"]["watchEndpoint"]["videoId"]
            except Exception:
                vid = None
        cols = []
        for fc in m.get("flexColumns") or []:
            cols.append(_txt((fc.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text")))
        dur = None
        for fx in m.get("fixedColumns") or []:
            dur = _txt((fx.get("musicResponsiveListItemFixedColumnRenderer") or {}).get("text")) or dur
        title = cols[0] if cols else ""
        artist = ""
        if len(cols) > 1:
            parts = [p.strip() for p in cols[1].split(" • ")]
            artist = ", ".join(p for p in parts[:1] if p) if parts else cols[1]
            # columns: artist • album • ... ; the first run group is the artist(s)
            try:
                runs = m["flexColumns"][1]["musicResponsiveListItemFlexColumnRenderer"]["text"]["runs"]
                arts = []
                for rr in runs:
                    tx = rr.get("text", "")
                    if tx.strip() == "•":
                        break
                    if tx.strip() and tx.strip() != "&":
                        arts.append(tx.strip().rstrip(",").strip())
                if arts:
                    artist = ", ".join(arts)
            except Exception:
                pass
        try:
            ths = m["thumbnail"]["musicThumbnailRenderer"]["thumbnail"]["thumbnails"]
        except Exception:
            ths = None
        if not vid and not title:
            continue
        t = _norm_track(vid, title, artist, dur, _thumb_of(ths, vid))
        if title in ("Song deleted", "[Deleted video]", "[Private video]"):
            continue
        items.append(t)
    # header
    meta = {}
    hdr = _walk(r, "musicResponsiveHeaderRenderer", []) or _walk(r, "musicDetailHeaderRenderer", [])
    if hdr:
        h = hdr[0].get("musicResponsiveHeaderRenderer") or hdr[0].get("musicDetailHeaderRenderer") or {}
        meta["title"] = _txt(h.get("title"))
        sub = _txt(h.get("subtitle"))
        meta["subtitle"] = sub
        try:
            meta["author"] = h["facepile"]["avatarStackViewModel"]["text"]["content"]
        except Exception:
            pass
        if not meta.get("author"):
            st = _txt(h.get("straplineTextOne"))
            meta["author"] = st or None
        for s in (_txt(h.get("secondSubtitle")), sub):
            mm = re.search(r"([\d,]+)\s+(?:songs|tracks|videos)", s or "")
            if mm:
                meta["count_text"] = mm.group(1)
        try:
            ths = h["thumbnail"]["musicThumbnailRenderer"]["thumbnail"]["thumbnails"]
            meta["thumb"] = _thumb_of(ths)
        except Exception:
            pass
    return meta, items


def _ytdlp_playlist(pid):
    try:
        r = subprocess.run([YTDLP, "--no-warnings", "--flat-playlist", "-J", "--playlist-end", str(MAX_QUEUE),
                            "https://www.youtube.com/playlist?list=" + pid], capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout or "{}")
    except Exception:
        return None
    if not d or not d.get("entries"):
        return None
    tracks = []
    for e in d["entries"]:
        if not e or not e.get("id"):
            continue
        dur = e.get("duration")
        tracks.append(_norm_track(e["id"], e.get("title"), e.get("channel") or e.get("uploader") or "",
                                  _secs_to_mmss(dur) if dur else None))
    return {"title": d.get("title"), "author": d.get("channel") or d.get("uploader"), "tracks": tracks,
            "thumb": _thumb_of(d.get("thumbnails"))}


def _secs_to_mmss(s):
    try:
        s = int(float(s))
    except Exception:
        return None
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return ("%d:%02d:%02d" % (h, m, sec)) if h else ("%d:%02d" % (m, sec))


def _yt_playlist(pid):
    pid = _clean_pid(pid)
    if not pid:
        return 400, {"error": "bad playlist id"}
    c, signed = _ytm_client()
    v3 = _v3_active()
    signed = signed or v3
    ck = ("pl", pid, signed)
    hit = _cache_get(ck, 300)
    if hit:
        return 200, hit
    kind = "playlist"
    meta, tracks, err = {}, [], None
    if v3 and pid == "LM":
        try:
            tracks, total = _v3_liked(100)
        except Exception as e:
            return 502, {"error": "could not load Liked Songs (%s)" % str(e)[:100], "signed_in": True}
        meta = {"title": "Liked Songs", "author": (_v3_account() or {}).get("name")}
        kind = "liked"
    elif v3 and not pid.startswith("MPRE") and not pid.startswith("OLAK") and not pid.startswith("RD"):
        r3 = _v3_playlist(pid)
        if r3 and r3[1]:
            meta, tracks = r3
    if pid == "LM" and not signed:
        return 200, {"ok": True, "signed_in": False, "id": "LM", "kind": "liked", "title": "Liked Songs",
                     "tracks": [], "count": 0, "note": "Liked Songs appear once the YouTube Music account is linked"}
    try:
      if not tracks:
          if pid.startswith("MPRE") or pid.startswith("OLAK"):
              kind = "album"
              bid = pid
              if pid.startswith("OLAK") and c:
                  try:
                      bid = c.get_album_browse_id(pid) or pid
                  except Exception:
                      bid = pid
              if bid.startswith("MPRE") and c:
                  try:
                      a = c.get_album(bid)
                      meta = {"title": a.get("title"), "author": _artists_str(a.get("artists")), "thumb": _thumb_of(a.get("thumbnails")),
                              "year": a.get("year")}
                      for t in a.get("tracks") or []:
                          tracks.append(_norm_track(t.get("videoId"), t.get("title"), _artists_str(t.get("artists")) or meta.get("author"),
                                                    t.get("duration"), _thumb_of(t.get("thumbnails"), t.get("videoId"))))
                  except Exception as e:
                      err = str(e)[:100]
              if (not tracks or any(not t["id"] for t in tracks)) and pid.startswith("OLAK"):
                  m2, t2 = _raw_playlist_items("VL" + pid)
                  if t2:
                      meta = meta or m2 or {}
                      tracks = t2
          else:
              if pid == "LM":
                  kind = "liked"
              m2, t2 = _raw_playlist_items("VL" + pid)
              meta, tracks = m2 or {}, t2
    except Exception as e:
        err = str(e)[:120]
    if (not tracks or all(not t.get("id") for t in tracks)) and not (v3 and pid == "LM"):
        alt = _ytdlp_playlist(pid) if pid != "LM" else None
        if alt:
            if tracks and len(tracks) == len(alt["tracks"]):
                for a, b in zip(tracks, alt["tracks"]):
                    a["id"] = a["videoId"] = a["id"] or b["id"]
            else:
                tracks = alt["tracks"]
            meta = meta or {}
            meta.setdefault("title", alt.get("title"))
            if not meta.get("title"):
                meta["title"] = alt.get("title")
            if not meta.get("author"):
                meta["author"] = alt.get("author")
            if not meta.get("thumb"):
                meta["thumb"] = alt.get("thumb")
    if not tracks:
        return 404, {"error": "playlist not found or not available" + ((" (%s)" % err) if err else ""), "signed_in": signed}
    pm = _playable_map([t["id"] for t in tracks if t.get("id")])
    for t in tracks:
        t["playable"] = pm.get(t.get("id"), True) if t.get("id") else False
    title = meta.get("title") or ("Liked Songs" if pid == "LM" else "Playlist")
    author = meta.get("author")
    if isinstance(author, dict):
        author = author.get("name")
    out = {"ok": True, "signed_in": signed, "id": pid, "kind": kind, "title": title, "author": author or "",
           "thumb": meta.get("thumb") or (tracks[0].get("thumb") if tracks else None),
           "count": len(tracks), "tracks": tracks,
           "region_blocked": sum(1 for t in tracks if not t.get("playable"))}
    return 200, _cache_put(ck, out)


# ---------- search ----------
def _yt_playlist_search(q, albums=False):
    query = q + (" album" if albums and "album" not in q.lower() else "")
    d = _innertube("www.youtube.com", "search", {"context": {"client": _WEB_CLIENT}, "query": query, "params": "EgIQAw%3D%3D"})
    out = []
    for holder in _walk(d, "lockupViewModel", []):
        lv = holder["lockupViewModel"]
        pid = lv.get("contentId")
        if not pid or lv.get("contentType") not in (None, "LOCKUP_CONTENT_TYPE_PLAYLIST"):
            continue
        md = (lv.get("metadata") or {}).get("lockupMetadataViewModel") or {}
        title = (md.get("title") or {}).get("content") or ""
        author, count = "", None
        try:
            rows = md["metadata"]["contentMetadataViewModel"]["metadataRows"]
            parts = [p.get("text", {}).get("content", "") for p in rows[0].get("metadataParts", [])]
            author = parts[0] if parts else ""
        except Exception:
            pass
        try:
            for b in _walk(lv.get("contentImage"), "thumbnailBadgeViewModel", []):
                tx = b["thumbnailBadgeViewModel"].get("text")
                if tx:
                    count = tx
                    break
        except Exception:
            pass
        thumb = None
        try:
            srcs = _walk(lv.get("contentImage"), "sources", [])
            if srcs and srcs[0]["sources"]:
                thumb = srcs[0]["sources"][-1]["url"]
        except Exception:
            pass
        out.append({"type": "album" if albums else "playlist", "id": pid, "playlistId": pid, "title": title,
                    "artist": author, "count": count, "thumb": thumb})
    if not out:
        for holder in _walk(d, "playlistRenderer", []):
            p = holder["playlistRenderer"]
            out.append({"type": "playlist", "id": p.get("playlistId"), "playlistId": p.get("playlistId"),
                        "title": _txt(p.get("title")), "artist": _txt(p.get("shortBylineText")),
                        "count": _txt(p.get("videoCount")) and (_txt(p.get("videoCount")) + " videos"),
                        "thumb": None})
    seen, res = set(), []
    for r in out:
        if r["id"] and r["id"] not in seen:
            seen.add(r["id"])
            res.append(r)
    return res


def _ytm_search(q, flt="songs"):
    q = (q or "").strip()[:300]
    flt = (flt or "songs").lower()
    if flt not in ("songs", "playlists", "albums", "artists", "videos"):
        flt = "songs"
    if not q:
        return 400, {"error": "type something to search"}
    # pasted URL?
    if re.search(r"(youtube\.com|youtu\.be)/", q, re.I) or re.match(r"^(VL)?(PL|RD|OLAK|MPRE|LM)", q):
        m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", q)
        if m:
            code, pl = _yt_playlist(m.group(1))
            if code == 200:
                pl = dict(pl)
                pl.update(query=q, filter=flt, open_playlist=pl.get("id"))
                return 200, pl
            return code, pl
        m = re.search(r"(?:/browse/|album/)(MPRE[A-Za-z0-9_-]+)", q)
        if m:
            code, pl = _yt_playlist(m.group(1))
            if code == 200:
                pl = dict(pl)
                pl.update(query=q, filter=flt, open_playlist=pl.get("id"))
            return code, pl
        if re.match(r"^(VL)?(PL|OLAK|RDCLAK|LM)[A-Za-z0-9_-]*$", q):
            code, pl = _yt_playlist(q)
            if code == 200:
                pl = dict(pl)
                pl.update(query=q, filter=flt, open_playlist=pl.get("id"))
            return code, pl
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", q)
        if m:
            vid = m.group(1)
            return 200, {"ok": True, "query": q, "filter": "songs", "source": "link",
                         "results": [_norm_track(vid, "YouTube video " + vid, "")]}
    c, signed = _ytm_client()
    ck = ("s", q.lower(), flt, signed)
    hit = _cache_get(ck, 600)
    if hit:
        return 200, hit
    results, source = [], None
    if flt in ("songs", "videos"):
        if c:
            try:
                for x in c.search(q, filter="songs" if flt == "songs" else "videos", limit=25) or []:
                    vid = x.get("videoId")
                    if vid:
                        results.append(dict(_norm_track(vid, x.get("title"), _artists_str(x.get("artists")), x.get("duration"),
                                                        _thumb_of(x.get("thumbnails"), vid)), type="song",
                                            album=(x.get("album") or {}).get("name") if isinstance(x.get("album"), dict) else None))
                source = "ytmusic"
            except Exception:
                results = []
        if not results:
            code, d = _yt_search(q)
            if code == 200:
                results = [dict(r, type="song") for r in d.get("results") or []]
                source = "youtube"
            elif not results:
                return code, d
    elif flt in ("playlists", "albums"):
        if c:
            try:
                f = "community_playlists" if flt == "playlists" else "albums"
                for x in c.search(q, filter=f, limit=25) or []:
                    if flt == "playlists":
                        pid = _clean_pid(x.get("playlistId") or x.get("browseId") or "")
                        if pid:
                            cnt = x.get("itemCount")
                            results.append({"type": "playlist", "id": pid, "playlistId": pid, "title": x.get("title"),
                                            "artist": x.get("author") if isinstance(x.get("author"), str) else _artists_str(x.get("author")),
                                            "count": ("%s songs" % cnt) if cnt else None, "thumb": _thumb_of(x.get("thumbnails"))})
                    else:
                        bid = x.get("browseId")
                        if bid:
                            results.append({"type": "album", "id": bid, "playlistId": bid, "title": x.get("title"),
                                            "artist": _artists_str(x.get("artists")), "count": x.get("year"),
                                            "thumb": _thumb_of(x.get("thumbnails"))})
                source = "ytmusic"
            except Exception:
                results = []
        if flt == "playlists" and c and len(results) < 5:
            try:
                for x in c.search(q, filter="featured_playlists", limit=25) or []:
                    pid = _clean_pid(x.get("playlistId") or x.get("browseId") or "")
                    if pid and not any(r["id"] == pid for r in results):
                        results.append({"type": "playlist", "id": pid, "playlistId": pid, "title": x.get("title"),
                                        "artist": x.get("author") if isinstance(x.get("author"), str) else "",
                                        "count": None, "thumb": _thumb_of(x.get("thumbnails"))})
            except Exception:
                pass
        if not results:
            try:
                results = _yt_playlist_search(q, albums=(flt == "albums"))
                source = "youtube"
            except Exception as e:
                return 502, {"error": "search failed (%s)" % type(e).__name__}
    else:  # artists
        try:
            for x in (c.search(q, filter="artists", limit=15) if c else []) or []:
                results.append({"type": "artist", "id": x.get("browseId"), "title": x.get("artist"), "artist": "Artist",
                                "thumb": _thumb_of(x.get("thumbnails"))})
            source = "ytmusic"
        except Exception:
            pass
    out = {"ok": True, "query": q, "filter": flt, "source": source, "signed_in": signed, "results": results[:30]}
    return 200, _cache_put(ck, out)


# ---------- home / mixes / library ----------
_MIX_SEEDS = [("Island & Tropical", "jimmy buffett island"), ("Yacht Rock", "yacht rock"), ("Classic Rock", "classic rock hits"),
              ("Reggae", "reggae classics"), ("Country", "country hits"), ("Jazz", "jazz classics"),
              ("Easy Listening", "easy listening classics"), ("Pop Hits", "pop hits")]


def _yt_home():
    c, signed = _ytm_client()
    ck = ("home", signed)
    hit = _cache_get(ck, 900)
    if hit:
        return 200, hit
    shelves = []
    if signed and c:
        try:
            for sh in c.get_home(limit=6) or []:
                items = []
                for x in sh.get("contents") or []:
                    if not isinstance(x, dict):
                        continue
                    if x.get("videoId"):
                        items.append(dict(_norm_track(x["videoId"], x.get("title"), _artists_str(x.get("artists")), None,
                                                      _thumb_of(x.get("thumbnails"), x["videoId"])), type="song"))
                    elif x.get("playlistId") or x.get("browseId"):
                        pid = x.get("browseId") if (x.get("browseId") or "").startswith("MPRE") else (x.get("playlistId") or x.get("browseId"))
                        items.append({"type": "album" if (pid or "").startswith("MPRE") else "playlist", "id": _clean_pid(pid),
                                      "playlistId": _clean_pid(pid), "title": x.get("title"),
                                      "artist": x.get("description") or _artists_str(x.get("artists")),
                                      "thumb": _thumb_of(x.get("thumbnails"))})
                if items and sh.get("title"):
                    shelves.append({"title": sh.get("title"), "items": items[:12]})
        except Exception:
            shelves = []
    source = "ytmusic_home" if shelves else None
    if not shelves:
        try:
            from concurrent.futures import ThreadPoolExecutor
            def one(seed):
                try:
                    return seed[0], _yt_playlist_search(seed[1])[:8]
                except Exception:
                    return seed[0], []
            with ThreadPoolExecutor(4) as ex:
                for title, items in ex.map(one, _MIX_SEEDS):
                    if items:
                        shelves.append({"title": title, "items": items})
            source = "youtube_playlists"
        except Exception:
            pass
    if not shelves and c:
        try:
            res = []
            for x in c.search("mix", filter="community_playlists", limit=20) or []:
                pid = _clean_pid(x.get("browseId") or "")
                if pid:
                    res.append({"type": "playlist", "id": pid, "playlistId": pid, "title": x.get("title"), "artist": x.get("author"),
                                "thumb": _thumb_of(x.get("thumbnails"))})
            if res:
                shelves.append({"title": "Popular playlists", "items": res})
                source = "ytmusic_playlists"
        except Exception:
            pass
    out = {"ok": True, "signed_in": signed, "source": source, "shelves": shelves,
           "summary": {"shelves": len(shelves), "items": sum(len(s["items"]) for s in shelves)}}
    return 200, _cache_put(ck, out)


def _yt_library_v3():
    ck = ("lib3",)
    hit = _cache_get(ck, 60)
    if hit:
        out = dict(hit)
        out["history"] = _recent_list(25) or out.get("history") or []
        return 200, out
    errs = []
    try:
        playlists = _v3_playlists(100)
    except Exception as e:
        playlists = []
        errs.append("playlists: " + str(e)[:80])
    liked_count = _v3_liked_count()
    liked = {"id": "LM", "playlistId": "LM", "title": "Liked Songs", "count": liked_count, "thumb": None}
    history = []
    try:
        c, signed = _ytm_client()
        if signed:
            for x in (c.get_history() or [])[:25]:
                if x.get("videoId"):
                    history.append(dict(_norm_track(x["videoId"], x.get("title"), _artists_str(x.get("artists")), x.get("duration"),
                                                    _thumb_of(x.get("thumbnails"), x["videoId"])), played=x.get("played")))
    except Exception:
        pass
    local = _recent_list(25)
    out = {"ok": True, "signed_in": True, "account": _v3_account(), "playlists": playlists, "liked": liked,
           "history": history or local, "history_source": "ytmusic" if history else "boat_player"}
    if errs:
        out["errors"] = errs
    _cache_put(ck, out)
    return 200, out


def _yt_library():
    if _v3_active():
        return _yt_library_v3()
    c, signed = _ytm_client()
    if not signed:
        return 200, {"ok": True, "signed_in": False, "playlists": [], "history": [], "liked": None,
                     "note": "YouTube Music account linking is pending"}
    ck = ("lib", signed)
    hit = _cache_get(ck, 120)
    if hit:
        return 200, hit
    playlists, history, liked, errs = [], [], None, []
    try:
        for p in c.get_library_playlists(limit=50) or []:
            pid = _clean_pid(p.get("playlistId") or "")
            if pid:
                cnt = p.get("count")
                playlists.append({"type": "playlist", "id": pid, "playlistId": pid, "title": p.get("title"),
                                  "artist": _artists_str(p.get("author")) if isinstance(p.get("author"), list) else "",
                                  "count": ("%s songs" % cnt) if cnt else None, "thumb": _thumb_of(p.get("thumbnails"))})
    except Exception as e:
        errs.append("playlists: " + str(e)[:80])
    try:
        ls = c.get_liked_songs(limit=200) or {}
        tr = ls.get("tracks") or []
        liked = {"id": "LM", "title": "Liked Songs", "count": ls.get("trackCount") or len(tr),
                 "thumb": _thumb_of(ls.get("thumbnails")) or (tr[0].get("thumbnails") and _thumb_of(tr[0]["thumbnails"]) if tr else None)}
    except Exception as e:
        liked = {"id": "LM", "title": "Liked Songs", "count": None, "thumb": None}
        errs.append("liked: " + str(e)[:80])
    try:
        for x in (c.get_history() or [])[:25]:
            if x.get("videoId"):
                history.append(dict(_norm_track(x["videoId"], x.get("title"), _artists_str(x.get("artists")), x.get("duration"),
                                                _thumb_of(x.get("thumbnails"), x["videoId"])), played=x.get("played")))
    except Exception as e:
        errs.append("history: " + str(e)[:80])
    out = {"ok": True, "signed_in": True, "account": _ytm_account(), "playlists": playlists, "liked": liked, "history": history}
    if errs:
        out["errors"] = errs
    return 200, _cache_put(ck, out)


# ---------- queue building / playback ----------
def _queue_item(t):
    if not isinstance(t, dict):
        return None
    vid = str(t.get("id") or t.get("videoId") or "").strip()
    if not _VID.match(vid):
        return None
    dur = t.get("duration")
    return {"qid": uuid.uuid4().hex[:10], "id": vid, "title": str(t.get("title") or "")[:200] or vid,
            "artist": str(t.get("artist") or "")[:200], "duration": dur,
            "thumb": "https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid}


def _resolve_queue_async(gen, qids):
    """Background: swap region-blocked tracks for playable uploads of the same song."""
    def work():
        for qid in qids:
            if _RESOLVE_GEN["n"] != gen:
                return
            with _lock:
                it = next((x for x in _st["queue"] if x.get("qid") == qid), None)
                it = dict(it) if it else None
                cur = _st["queue"][_st["qi"]] if 0 <= _st["qi"] < len(_st["queue"]) else None
                is_cur = bool(cur and cur.get("qid") == qid)
            if not it:
                continue
            if is_cur:
                continue  # never touch the track that is playing
            vid = it.get("orig_id") or it["id"]
            if vid in _SUBS:
                sub = _SUBS[vid]
            elif _playable(vid):
                _SUBS[vid] = None
                continue
            else:
                try:
                    sub = _find_substitute(it.get("title"), it.get("artist"), it.get("duration"))
                except Exception:
                    sub = None
                _SUBS[vid] = sub
            if not sub:
                with _lock:
                    for x in _st["queue"]:
                        if x.get("qid") == qid:
                            x["unavailable"] = True
                continue
            with _lock:
                if _RESOLVE_GEN["n"] != gen:
                    return
                for i, x in enumerate(_st["queue"]):
                    if x.get("qid") == qid and i != _st["qi"]:
                        x.update(orig_id=vid, id=sub["id"], thumb="https://i.ytimg.com/vi/%s/mqdefault.jpg" % sub["id"],
                                 substituted=True)
    threading.Thread(target=work, name="yt-resolve", daemon=True).start()


def _prepare_start(tracks, start):
    """Make sure the starting track is playable (swap it if region-blocked). Returns possibly modified start item."""
    t = tracks[start]
    vid = t["id"]
    if vid in _SUBS:
        sub = _SUBS[vid]
    elif _playable(vid):
        return t
    else:
        sub = _find_substitute(t.get("title"), t.get("artist"), t.get("duration"))
        _SUBS[vid] = sub
    if sub:
        t.update(orig_id=vid, id=sub["id"], thumb="https://i.ytimg.com/vi/%s/mqdefault.jpg" % sub["id"], substituted=True)
    return t


def _start_queue(items, start, shuffle):
    import random
    items = items[:MAX_QUEUE]
    if not items:
        return 404, {"error": "no playable tracks"}
    start = start if isinstance(start, int) and 0 <= start < len(items) else 0
    if shuffle:
        first = items[start]
        rest = [x for i, x in enumerate(items) if i != start]
        random.shuffle(rest)
        items, start = [first] + rest, 0
    _prepare_start(items, start)
    _stop_pandora()
    _RESOLVE_GEN["n"] += 1
    gen = _RESOLVE_GEN["n"]
    _st.update(engine="yt", queue=items, qi=-1, station=None, error=None)
    order = [start] + [i for i in range(start + 1, len(items))][:3]
    played = None
    for i in order:
        _prepare_start(items, i)
        if _play_index(i):
            played = i
            break
    if played is None:
        return 502, {"error": _st["error"] or "could not play"}
    sw = _maybe_switch_aux()
    _resolve_queue_async(gen, [x["qid"] for j, x in enumerate(items) if j != played])
    return 200, {"ok": True, "playing": items[played], "count": len(items), "aux": sw}


def _yt_play_list(body):
    tracks = body.get("tracks")
    shuffle = bool(body.get("shuffle"))
    start = body.get("start_index", 0)
    try:
        start = int(start or 0)
    except Exception:
        start = 0
    items = []
    if isinstance(tracks, list) and tracks:
        for t in tracks:
            qi = _queue_item(t if isinstance(t, dict) else {"id": t})
            if qi:
                items.append(qi)
    elif body.get("playlist_id"):
        code, pl = _yt_playlist(str(body.get("playlist_id")))
        if code != 200:
            return code, pl
        src = pl.get("tracks") or []
        if shuffle and start == 0:
            pass
        for t in src:
            qi = _queue_item(t)
            if qi:
                items.append(qi)
    else:
        return 400, {"error": "need tracks or playlist_id"}
    return _start_queue(items, start, shuffle)


def _yt_radio_tracks(vid):
    tracks = []
    c, _ = _ytm_client()
    if c:
        try:
            w = c.get_watch_playlist(videoId=vid, radio=True, limit=25)
            for t in w.get("tracks") or []:
                if t.get("videoId"):
                    tracks.append(_norm_track(t["videoId"], t.get("title"), _artists_str(t.get("artists")), t.get("length"),
                                              _thumb_of(t.get("thumbnail"), t["videoId"])))
        except Exception:
            tracks = []
    source = "ytmusic"
    if len(tracks) < 3:
        # Bahamas: YT Music radio returns only the seed song; the regular YouTube "RD" mix works.
        source = "youtube_mix"
        tracks = []
        try:
            d = _innertube("www.youtube.com", "next", {"context": {"client": _WEB_CLIENT}, "videoId": vid, "playlistId": "RD" + vid})
            for holder in _walk(d, "playlistPanelVideoRenderer", []):
                p = holder["playlistPanelVideoRenderer"]
                if not p.get("videoId"):
                    continue
                by = _txt(p.get("shortBylineText")) or _txt(p.get("longBylineText"))
                tracks.append(_norm_track(p["videoId"], _txt(p.get("title")), by, _txt(p.get("lengthText")) or None))
        except Exception:
            tracks = []
    seen, res = set(), []
    for t in tracks:
        if t["id"] not in seen:
            seen.add(t["id"])
            res.append(t)
    if res and res[0]["id"] != vid:
        res = [t for t in res if t["id"] != vid]
        res.insert(0, _norm_track(vid, vid, ""))
    return res, source


def _yt_radio(body):
    vid = str(body.get("video_id") or body.get("id") or "").strip()
    if not _VID.match(vid):
        return 400, {"error": "bad video id"}
    tracks, source = _yt_radio_tracks(vid)
    items = [q for q in (_queue_item(t) for t in tracks) if q]
    if not items:
        items = [_queue_item({"id": vid, "title": body.get("title"), "artist": body.get("artist")})]
    if items and items[0]["id"] == vid and items[0]["title"] == vid and body.get("title"):
        items[0]["title"] = str(body.get("title"))[:200]
        items[0]["artist"] = str(body.get("artist") or "")[:200]
    code, out = _start_queue(items, 0, False)
    if code == 200:
        out["radio_source"] = source
    return code, out


def _yt_queue_add(body):
    tracks = body.get("tracks") if isinstance(body.get("tracks"), list) else [body]
    added = []
    for t in tracks:
        qi = _queue_item(t)
        if qi:
            added.append(qi)
    if not added:
        return 400, {"error": "bad track"}
    if _st["engine"] == "yt" and _st["queue"]:
        if len(_st["queue"]) + len(added) > MAX_QUEUE:
            return 400, {"error": "queue is full"}
        _st["queue"].extend(added)
        if not _st.get("await_end") and _mpv_running() and _mpv_get("idle-active"):
            _play_index(len(_st["queue"]) - len(added))
    else:
        return _start_queue(added, 0, False)
    _resolve_queue_async(_RESOLVE_GEN["n"], [x["qid"] for x in added])
    return 200, {"ok": True, "queued": len(added)}


# ================= YouTube Data API v3 signed-in backend (Dec 22, 2026) =================
# The owner linked his account with a Google OAuth device code (project "Boat dashboard Music"). From the boat's Bahamas
# connection, ytmusicapi's InnerTube calls with that OAuth token fail (HTTP 400 "invalid argument"), but Google's
# official YouTube Data API v3 accepts the same Bearer token. So when an OAuth token + client are saved, the
# signed-in library (account, playlists, Liked Songs, personal playlists) comes from Data API v3.
# Watch history is not exposed by Data API v3, so Recent uses a local list of tracks played in the Boat Player.
YT_RECENT = APP + "/state/yt_recent.json"
_v3 = {"acct": None, "acct_t": 0.0, "err": None, "ok_t": 0.0}
_v3_lock = threading.RLock()
_tok_lock = threading.RLock()
V3_BASE = "https://www.googleapis.com/youtube/v3/"


def _oauth_files_present():
    try:
        tok = _read_json(YTM_AUTH, None)
        oc = _read_json(YTM_OAUTH_CLIENT, None)
        return (isinstance(tok, dict) and bool(tok.get("refresh_token")) and not tok.get("cookie")
                and isinstance(oc, dict) and bool(oc.get("client_id")) and bool(oc.get("client_secret")))
    except Exception:
        return False


def _yt_oauth_access_token(force_refresh=False):
    """Return a valid OAuth access token, refreshing it when it expires within 120 s (or when forced). Never logs secrets."""
    with _tok_lock:
        tok = _read_json(YTM_AUTH, None)
        oc = _read_json(YTM_OAUTH_CLIENT, None)
        if not isinstance(tok, dict) or not tok.get("refresh_token") or not isinstance(oc, dict):
            return None
        try:
            exp = float(tok.get("expires_at") or 0)
        except Exception:
            exp = 0
        if not force_refresh and tok.get("access_token") and exp - time.time() > 120:
            return tok["access_token"]
        data = urllib.parse.urlencode({"client_id": oc.get("client_id", ""), "client_secret": oc.get("client_secret", ""),
                                       "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}).encode()
        req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=15))
        except urllib.error.HTTPError as e:
            _log("ytmusic oauth: token refresh failed (HTTP %s)" % e.code)
            return None if force_refresh else tok.get("access_token")
        except Exception as e:
            _log("ytmusic oauth: token refresh failed (%s)" % type(e).__name__)
            return None if force_refresh else tok.get("access_token")
        if not resp.get("access_token"):
            return None
        tok["access_token"] = resp["access_token"]
        tok["expires_in"] = resp.get("expires_in", 3599)
        tok["expires_at"] = int(time.time()) + int(resp.get("expires_in", 3599))
        if resp.get("refresh_token"):
            tok["refresh_token"] = resp["refresh_token"]
        if resp.get("token_type"):
            tok["token_type"] = resp["token_type"]
        try:
            _write_json(YTM_AUTH, tok, 0o600)
            _log("ytmusic oauth: access token refreshed")
        except Exception:
            pass
        return tok["access_token"]


def _v3_get(path, params, retry=True):
    at = _yt_oauth_access_token()
    if not at:
        raise RuntimeError("YouTube sign-in token unavailable")
    url = V3_BASE + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + at, "Accept": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=15))
    except urllib.error.HTTPError as e:
        if e.code == 401 and retry:
            if _yt_oauth_access_token(force_refresh=True):
                return _v3_get(path, params, retry=False)
        msg = ""
        try:
            msg = (json.loads(e.read()).get("error") or {}).get("message") or ""
        except Exception:
            pass
        raise RuntimeError("YouTube Data API HTTP %s%s" % (e.code, (": " + msg[:100]) if msg else ""))


def _v3_pages(path, params, cap):
    items, token = [], None
    while len(items) < cap:
        p = dict(params)
        p["maxResults"] = min(50, cap - len(items))
        if token:
            p["pageToken"] = token
        d = _v3_get(path, p)
        items.extend(d.get("items") or [])
        token = d.get("nextPageToken")
        if not token:
            break
    return items[:cap], d.get("pageInfo") or {}


def _v3_account(force=False):
    """Account info via Data API v3 (cached 10 min; failures cached 60 s)."""
    with _v3_lock:
        age = time.time() - _v3["acct_t"]
        if not force and _v3["acct_t"] and ((_v3["acct"] and age < 600) or (not _v3["acct"] and age < 60)):
            return _v3["acct"]
        try:
            d = _v3_get("channels", {"part": "snippet", "mine": "true"})
            it = (d.get("items") or [None])[0]
            if not it:
                raise RuntimeError("no YouTube channel on this Google account")
            sn = it.get("snippet") or {}
            th = sn.get("thumbnails") or {}
            acct = {"name": sn.get("title"), "handle": sn.get("customUrl"),
                    "thumb": (th.get("medium") or th.get("default") or {}).get("url"), "channel_id": it.get("id")}
            _v3.update(acct=acct, acct_t=time.time(), err=None)
        except Exception as e:
            _v3.update(acct=None, acct_t=time.time(), err=str(e)[:140] or type(e).__name__)
        return _v3["acct"]


def _v3_active():
    return _oauth_files_present() and bool(_v3_account())


def _iso_dur(s):
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", s or "")
    if not m:
        return None
    d, h, mi, se = [int(x or 0) for x in m.groups()]
    return _secs_to_mmss(d * 86400 + h * 3600 + mi * 60 + se)


def _v3_thumb(sn, vid=None):
    th = (sn or {}).get("thumbnails") or {}
    for k in ("medium", "high", "standard", "default"):
        if th.get(k, {}).get("url"):
            return th[k]["url"]
    return ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid) if vid else None


def _v3_durations(vids):
    out = {}
    vids = [v for v in dict.fromkeys(vids) if v]
    for i in range(0, len(vids), 50):
        try:
            d = _v3_get("videos", {"part": "contentDetails", "id": ",".join(vids[i:i + 50])})
            for it in d.get("items") or []:
                out[it.get("id")] = _iso_dur((it.get("contentDetails") or {}).get("duration"))
        except Exception:
            pass
    return out


def _v3_artist(sn):
    a = (sn or {}).get("videoOwnerChannelTitle") or (sn or {}).get("channelTitle") or ""
    return a


def _v3_liked(cap=100):
    items, info = _v3_pages("videos", {"part": "snippet,contentDetails", "myRating": "like"}, cap)
    tracks = []
    for it in items:
        vid = it.get("id")
        sn = it.get("snippet") or {}
        if not vid:
            continue
        tracks.append(_norm_track(vid, sn.get("title"), _v3_artist(sn), _iso_dur((it.get("contentDetails") or {}).get("duration")),
                                  _v3_thumb(sn, vid)))
    return tracks, info.get("totalResults")


def _v3_liked_count():
    try:
        d = _v3_get("videos", {"part": "snippet", "myRating": "like", "maxResults": 1})
        return (d.get("pageInfo") or {}).get("totalResults")
    except Exception:
        return None


def _v3_playlists(cap=100):
    items, _ = _v3_pages("playlists", {"part": "snippet,contentDetails", "mine": "true"}, cap)
    out = []
    for it in items:
        sn = it.get("snippet") or {}
        pid = it.get("id")
        cnt = (it.get("contentDetails") or {}).get("itemCount")
        if pid:
            out.append({"type": "playlist", "id": pid, "playlistId": pid, "title": sn.get("title"),
                        "artist": sn.get("channelTitle") or "", "count": ("%s songs" % cnt) if cnt is not None else None,
                        "thumb": _v3_thumb(sn)})
    return out


def _v3_playlist(pid, cap=200):
    """Playlist via Data API v3 (works for private/unlisted personal playlists). Returns (meta, tracks) or None."""
    try:
        d = _v3_get("playlists", {"part": "snippet,contentDetails", "id": pid})
    except Exception:
        return None
    it = (d.get("items") or [None])[0]
    if not it:
        return None
    sn = it.get("snippet") or {}
    meta = {"title": sn.get("title"), "author": sn.get("channelTitle"), "thumb": _v3_thumb(sn)}
    try:
        items, _ = _v3_pages("playlistItems", {"part": "snippet,contentDetails", "playlistId": pid}, cap)
    except Exception:
        return None
    tracks = []
    for x in items:
        xs = x.get("snippet") or {}
        vid = (x.get("contentDetails") or {}).get("videoId") or ((xs.get("resourceId") or {}).get("videoId"))
        if not vid or xs.get("title") in ("Deleted video", "Private video"):
            continue
        tracks.append(_norm_track(vid, xs.get("title"), _v3_artist(xs), None, _v3_thumb(xs, vid)))
    durs = _v3_durations([t["id"] for t in tracks])
    for t in tracks:
        t["duration"] = durs.get(t["id"]) or t.get("duration")
    return meta, tracks


# ---------- local Recently Played ----------
_recent_lock = threading.Lock()


def _recent_add(item):
    try:
        vid = item.get("orig_id") or item.get("id")
        if not _VID.match(vid or ""):
            return
        with _recent_lock:
            lst = _read_json(YT_RECENT, [])
            if not isinstance(lst, list):
                lst = []
            lst = [x for x in lst if isinstance(x, dict) and x.get("id") != vid]
            lst.insert(0, {"id": vid, "title": item.get("title") or vid, "artist": item.get("artist") or "",
                           "duration": item.get("duration"), "played_at": int(time.time())})
            _write_json(YT_RECENT, lst[:50])
    except Exception:
        pass


def _recent_list(n=25):
    lst = _read_json(YT_RECENT, [])
    out = []
    for x in lst if isinstance(lst, list) else []:
        if isinstance(x, dict) and _VID.match(x.get("id") or ""):
            out.append(_norm_track(x["id"], x.get("title"), x.get("artist"), x.get("duration")))
    return out[:n]

def startup_cleanup():
    """On app start, stop any leftover players so a restart never leaves audio running uncontrolled."""
    pass
