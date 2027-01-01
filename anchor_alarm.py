#!/usr/bin/env python3
"""Boat dashboard anchor alarm watch service (boat-dashboard-anchor-alarm.service).

Independent of any phone. Reads the Garmin position from Signal K (GET only) and applies the
bow-roller antenna offset (boat_common.py: antenna 1 ft aft, 5 ft to port of the bow roller).
State lives only in ~/boat-dashboard-app/anchor-alarm.json. Never reads or writes ~/aquamap-relay/anchor.json.
Starts DISARMED. Pushover uses the Pi's existing ~/pushover (PUSHOVER_APP_TOKEN, PUSHOVER_GROUP_KEY).
"""
import fcntl, json, math, os, signal, socket, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import anchor_mode

H = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("ANCHOR_ALARM_STATE", os.path.join(BASE, "anchor-alarm.json"))
LOG = os.environ.get("ANCHOR_ALARM_LOG", os.path.join(BASE, "anchor-alarm.log"))
LOCK = STATE + ".lock"
REFINED = os.environ.get("BOAT_REFINED_ANCHOR", H + "/aquamap-relay/refined_anchor.json")   # read only, initial anchor point
SK_POS = "http://localhost:3000/signalk/v1/api/vessels/self/navigation/position"
SK_HDG = "http://localhost:3000/signalk/v1/api/vessels/self/navigation/headingTrue"
ET = ZoneInfo("America/Nassau")
FT = 111320.0 * 3.280839895
ANT_FWD_FT, ANT_STBD_FT = 1.0, 5.0
TRIP_S = 30          # outside radius continuously
GPS_LOST_S = 120     # fix older than this = GPS lost
REARM_S = 60         # back inside continuously
POLL_S = 5
WATCHDOG_ALERT_COOLDOWN_S = float(os.environ.get("ANCHOR_ALARM_WATCHDOG_COOLDOWN_S", "1800"))
DEFAULT_RADIUS_FT = None   # no radius we picked: unset until the owner enters one in the Arm dialog


def now_iso():
    return datetime.now(timezone.utc).astimezone(ET).isoformat(timespec="seconds")


def log(msg, who="watch"):
    import live_paths
    live_paths.refuse_live_write(LOG)
    with open(LOG, "a") as f:
        f.write("%s [%s] %s\n" % (now_iso(), who, msg))


@contextmanager
def locked():
    import live_paths
    live_paths.refuse_live_write(LOCK)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def default_state():
    lat = lon = None
    try:
        j = json.load(open(REFINED))
        a = j.get("refined_anchor", j)
        lat, lon = float(a["lat"]), float(a["lon"])
    except Exception:
        pass
    return {"anchor": {"lat": lat, "lon": lon, "source": "refined anchor fix", "set_et": now_iso()},
            "radius_ft": DEFAULT_RADIUS_FT, "armed": False, "silenced": False,
            "alarm": {"state": "disarmed", "since_et": now_iso(), "receipt": None},
            "gps": {"lost": False}, "runtime": {}, "history": []}


def read_state():
    try:
        with open(STATE) as f:
            s = json.load(f)
    except Exception:
        s = default_state()
    return s


def write_state(s):
    import live_paths
    live_paths.refuse_live_write(STATE)
    s["history"] = s.get("history", [])[-200:]
    d = os.path.dirname(STATE)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".anchor-alarm.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(s, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


def hist(s, what, who="watch"):
    s.setdefault("history", []).append({"et": now_iso(), "by": who, "event": what})
    log(what, who)


# ---------------------------------------------------------------- refit sync (the owner approved Dec 15, 2026 8:07 PM ET)
def read_refined():
    """Read refined_anchor.json read-only. Returns (updated_iso, lat, lon) or None if missing/partial/invalid."""
    try:
        with open(REFINED) as f:
            j = json.load(f)
        a = j.get("refined_anchor", j)
        iso = a.get("updated_iso") or j.get("updated_iso")
        lat, lon = float(a["lat"]), float(a["lon"])
        if not iso or not (math.isfinite(lat) and math.isfinite(lon)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return str(iso), lat, lon
    except Exception:
        return None


def refit_et(iso):
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET)
        return d.strftime("%-I:%M %p")
    except Exception:
        return iso


def _move_alarm_pin(s, lat, lon, source, who):
    old = s.get("anchor") or {}
    s["anchor"] = {"lat": lat, "lon": lon, "source": source, "set_et": now_iso(),
                   "refit_iso": (s.get("anchor") or {}).get("refit_iso")}
    if "refit" in source:
        r = read_refined()
        if r:
            s["anchor"]["refit_iso"] = r[0]
            s["refit_sync_iso"] = r[0]
    s["runtime"] = {}
    hist(s, "anchor moved (%s) %.6f, %.6f (was %s, %s)" % (
        source, lat, lon, old.get("lat"), old.get("lon")), who)


def _pin_differs(anchor, lat, lon):
    if not anchor or anchor.get("lat") is None or lat is None:
        return True
    return abs(float(anchor["lat"]) - float(lat)) >= 1e-7 or abs(float(anchor["lon"]) - float(lon)) >= 1e-7


def apply_mode_actions(s, mode_state, actions, boat=None):
    """Keep the alarm pin on the manual pin in Manual, or on the refined fix after Auto lock-in."""
    mode_state = mode_state or {}
    actions = actions or []
    if mode_state.get("mode") != "auto" or mode_state.get("manual_override") or not mode_state.get("locked"):
        pin = mode_state.get("manual_pin") or {}
        if pin.get("lat") is None:
            return False
        if not _pin_differs(s.get("anchor"), pin["lat"], pin["lon"]):
            return False
        # Automatic reset must never move an armed alarm pin.
        if s.get("armed") and "reset" in actions:
            return False
        src = "manual pin (new anchorage)" if "reset" in actions else "manual pin (Manual position)"
        _move_alarm_pin(s, float(pin["lat"]), float(pin["lon"]), src, "anchor mode")
        return True
    if mode_state.get("hold_reason") == "armed_creep":
        if not s.get("creep_held_notified"):
            s["creep_held_notified"] = True
            hist(s, "auto refine held: refit past %d ft armed limit" % int(round(anchor_mode.ARMED_CREEP_MAX_FT)), "anchor mode")
    elif s.get("creep_held_notified"):
        s["creep_held_notified"] = False
    if not anchor_mode.can_sync_alarm_pin(mode_state, alarm={
        "armed": bool(s.get("armed")),
        "radius_ft": s.get("radius_ft"),
        "dist_ft": (s.get("runtime") or {}).get("dist_ft"),
        "lat": (s.get("anchor") or {}).get("lat"),
        "lon": (s.get("anchor") or {}).get("lon"),
    }, boat=boat):
        return False
    auto = (mode_state.get("auto_pin") or {})
    r = read_refined()
    if auto.get("lat") is not None:
        iso = auto.get("updated_iso") or ((r[0] if r else None) or "")
        lat, lon = float(auto["lat"]), float(auto["lon"])
    elif r is None:
        return False
    else:
        iso, lat, lon = r
    # An unchanged position is not a move, even if updated_iso changed.
    if not _pin_differs(s.get("anchor"), lat, lon):
        if s.get("refit_sync_iso") != iso:
            s["refit_sync_iso"] = iso
        return False
    _move_alarm_pin(s, lat, lon, "refined anchor fix (auto, refit %s)" % refit_et(iso), "refit sync")
    return True


def sync_refit(s, boat=None, block_helm=True):
    """Move the alarm anchor to a refined fix only after Auto refine has locked in.

    Never overwrites Manual position, a user override, or an armed alarm near/outside the ring.
    Returns True if the anchor was moved. Anchoring resolves its own Garmin fix;
    the alarm position passed here is not used for drag detection."""
    mode_state, actions = anchor_mode.tick(boat, block_helm=block_helm)
    return apply_mode_actions(s, mode_state, actions, boat)


def sk_get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def position():
    """Bow-roller position and fix age, Garmin via Signal K. Returns None if unavailable."""
    try:
        p = sk_get(SK_POS)
        v = p.get("value") or {}
        lat, lon = float(v["latitude"]), float(v["longitude"])
        t = p.get("timestamp")
        ts = datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() if t else None
        src = p.get("$source")
    except Exception:
        return None
    hdg = None
    try:
        h = sk_get(SK_HDG)
        if h.get("value") is not None:
            hdg = math.degrees(float(h["value"])) % 360
    except Exception:
        pass
    age = None if ts is None else max(0.0, time.time() - ts)
    return {"lat": lat, "lon": lon, "hdg": hdg, "age_s": age, "src": src}


def roller_and_dist(pos, anchor):
    if not pos or anchor.get("lat") is None:
        return None
    n = (pos["lat"] - anchor["lat"]) * FT
    e = (pos["lon"] - anchor["lon"]) * FT * math.cos(math.radians(anchor["lat"]))
    if pos.get("hdg") is not None:
        th = math.radians(pos["hdg"])
        n += ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
        e += ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
    return {"n": n, "e": e, "dist_ft": math.hypot(n, e),
            "bearing_deg": (math.degrees(math.atan2(e, n)) + 360) % 360}


# ---------------------------------------------------------------- Pushover
DRY = os.environ.get("ANCHOR_ALARM_DRY", "0") == "1"
SENT = []   # simulation record


def _po():
    sys.path.insert(0, H + "/pushover")
    import pushover_send
    return pushover_send


def push(title, message, priority=0, alert_key=None):
    if DRY:
        SENT.append({"title": title, "message": message, "priority": priority, "alert_key": alert_key})
        log("DRY push p%s: %s | %s" % (priority, title, message))
        return True, "dry"
    try:
        ok, why = _po().send(title=title, message=message, priority=priority, alert_key=alert_key, retry=60, expire=3600)
    except TypeError:
        try:
            ok, why = _po().send(title=title, message=message, priority=priority)
        except Exception as e:
            ok, why = False, type(e).__name__
    except Exception as e:
        ok, why = False, type(e).__name__
    log("push p%s %s: %s (%s)" % (priority, title, "ok" if ok else "failed", why))
    receipt = None
    if ok and "receipt=" in str(why):
        receipt = str(why).split("receipt=")[1].split()[0]
    return ok, receipt


def cancel_receipt(receipt):
    if not receipt:
        return False
    if DRY:
        SENT.append({"cancel": receipt})
        return True
    try:
        token, user = _po()._creds()
        url = "https://api.pushover.net/1/receipts/%s/cancel.json" % urllib.parse.quote(receipt)
        data = urllib.parse.urlencode({"token": token}).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15) as r:
            ok = r.status == 200
        log("cancel receipt: %s" % ("ok" if ok else "failed"))
        return ok
    except Exception as e:
        log("cancel receipt failed: %s" % type(e).__name__)
        return False


# ---------------------------------------------------------------- trip logic (pure step, testable)
def step(s, pos, t):
    """Advance alarm state by one sample. Mutates s, returns list of notifications to send."""
    notes = []
    rt = s.setdefault("runtime", {})
    al = s.setdefault("alarm", {"state": "disarmed"})
    gps_ok = pos is not None and pos.get("age_s") is not None and pos["age_s"] <= GPS_LOST_S
    if not s.get("armed"):
        if al.get("state") != "disarmed":
            al["state"] = "disarmed"
            al["since_et"] = now_iso()
        rt.clear()
        s["gps"] = {"lost": not gps_ok}
        return notes
    # GPS lost
    if not gps_ok:
        if not s.get("gps", {}).get("lost"):
            s["gps"] = {"lost": True, "since_et": now_iso()}
            hist(s, "GPS lost (no fresh Garmin fix for over %d s)" % GPS_LOST_S)
            notes.append(("gps_lost", "Boat dashboard anchor alarm: GPS lost",
                          "No fresh Garmin position for over 2 minutes. The anchor alarm cannot check the boat's position."))
        if al.get("state") not in ("alarm", "silenced"):
            al["state"] = "gps_lost"
        rt.pop("outside_since", None)
        return notes
    if s.get("gps", {}).get("lost"):
        s["gps"] = {"lost": False}
        hist(s, "GPS back")
        notes.append(("gps_back", "Boat dashboard anchor alarm: GPS back", "Garmin position is fresh again."))
        if al.get("state") == "gps_lost":
            al["state"] = "armed"
    r = roller_and_dist(pos, s["anchor"])
    if r is None:
        return notes
    rt["dist_ft"] = round(r["dist_ft"], 1)
    rt["bearing_deg"] = round(r["bearing_deg"], 1)
    if not s.get("radius_ft"):
        return notes   # no radius entered: nothing to compare against
    radius = float(s.get("radius_ft"))
    outside = r["dist_ft"] > radius
    st = al.get("state")
    if st in ("alarm", "silenced"):
        if not outside:
            rt.setdefault("inside_since", t)
            if t - rt["inside_since"] >= REARM_S:
                was = st
                al["state"] = "armed"
                al["since_et"] = now_iso()
                s["silenced"] = False
                rt.pop("inside_since", None)
                hist(s, "back inside %d ft for %d s: re-armed (was %s)" % (radius, REARM_S, was))
                if was == "alarm" and al.get("receipt"):
                    notes.append(("cancel", al["receipt"], ""))
                al["receipt"] = None
                notes.append(("clear", "Boat dashboard anchor alarm: all clear",
                              "Back inside %d ft of the anchor for 60 s (now %d ft). Alarm re-armed." % (radius, round(r["dist_ft"]))))
        else:
            rt.pop("inside_since", None)
        return notes
    al["state"] = "armed"
    if outside:
        rt.setdefault("outside_since", t)
        if t - rt["outside_since"] >= TRIP_S:
            al["state"] = "alarm"
            al["since_et"] = now_iso()
            s["silenced"] = False
            hist(s, "ALARM: %d ft from anchor, outside %d ft radius for %d s" % (round(r["dist_ft"]), radius, TRIP_S))
            notes.append(("alarm", "Boat dashboard ANCHOR ALARM",
                          "Boat is %d ft from the anchor, outside the %d ft alarm radius, bearing %d° T." % (
                              round(r["dist_ft"]), radius, round(r["bearing_deg"]))))
    else:
        rt.pop("outside_since", None)
    return notes


def sd_notify(msg):
    """Send a systemd sd_notify datagram via NOTIFY_SOCKET (no external dependency)."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    sock = None
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.settimeout(2.0)
        sock.sendto(msg.encode("utf-8"), addr)
        return True
    except Exception:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _systemd_failure_reason():
    try:
        out = subprocess.check_output(
            ["systemctl", "--user", "show", "boat-dashboard-anchor-alarm.service", "-p", "Result", "-p", "NRestarts", "--value"],
            timeout=3, stderr=subprocess.DEVNULL, text=True,
        ).strip().splitlines()
        res = out[0].strip() if len(out) >= 1 and out[0].strip() else "failure"
        n = out[1].strip() if len(out) >= 2 and out[1].strip() else None
        if res == "watchdog":
            return "watchdog timeout (no progress for 120 s)" + ((" (restart #%s)" % n) if n and n != "0" else "")
        return "service %s" % res + ((" (restart #%s)" % n) if n and n != "0" else "")
    except Exception:
        return "watchdog timeout or service failure"


def notify_failure(now=None, reason=None):
    """Send one rate-limited Pushover alert if the alarm service failed while armed."""
    t = time.time() if now is None else float(now)
    why = reason if reason is not None else _systemd_failure_reason()
    with locked():
        s = read_state()
        if not s.get("armed"):
            log("watchdog failure notify skipped (disarmed): %s" % why, "watchdog")
            return False, "disarmed"
        wd = s.setdefault("watchdog", {})
        last = wd.get("last_alert_epoch")
        if last is not None and (t - float(last)) < WATCHDOG_ALERT_COOLDOWN_S:
            log("watchdog failure notify rate-limited (%s)" % why, "watchdog")
            return False, "rate_limited"
        wd["last_alert_epoch"] = t
        wd["last_alert_et"] = now_iso()
        wd["last_reason"] = why
        hist(s, "anchor alarm watchdog alert (%s)" % why, "watchdog")
        s["updated_et"] = now_iso()
        write_state(s)
    title = "Boat dashboard anchor alarm restarting"
    msg = (
        "The anchor alarm stopped or froze while armed (%s) and is being restarted. "
        "Your saved anchor position and radius reload automatically; check the Anchor tab."
    ) % why
    ok, _receipt = push(title, msg, priority=1, alert_key="anchor_alarm:watchdog")
    return ok, "sent"


def deliver(notes):
    receipt = None
    got = False
    for kind, a, b in notes:
        if kind == "cancel":
            cancel_receipt(a)
        elif kind == "alarm":
            ok, receipt = push(a, b, priority=2)
            got = True
        elif kind in ("gps_lost", "gps_back", "clear"):
            push(a, b, priority=0)
        sd_notify("WATCHDOG=1")
    return got, receipt


def status_label(s):
    st = (s.get("alarm") or {}).get("state")
    if not s.get("armed"):
        return "Disarmed"
    if st == "alarm":
        return "ALARM"
    if st == "silenced":
        return "Silenced"
    if s.get("gps", {}).get("lost") or st == "gps_lost":
        return "GPS lost"
    return "Armed"


def follow_mode(boat=None):
    """Apply Auto refine / Manual pin moves under the alarm lock. Safe to call from the web app."""
    with locked():
        s = read_state()
        before = json.dumps(s, sort_keys=True)
        sync_refit(s, boat)
        if json.dumps(s, sort_keys=True) != before:
            s["updated_et"] = now_iso()
            write_state(s)
        return s


def public_status():
    pos = position()
    try:
        follow_mode()
    except Exception:
        pass
    with locked():
        s = read_state()
    r = roller_and_dist(pos, s.get("anchor") or {})
    a = s.get("anchor") or {}
    return {"label": status_label(s), "armed": bool(s.get("armed")), "silenced": bool(s.get("silenced")),
            "radius_ft": s.get("radius_ft"), "anchor": {"lat": a.get("lat"), "lon": a.get("lon"), "source": a.get("source"), "set_et": a.get("set_et")},
            "alarm": s.get("alarm"), "gps_lost": bool(s.get("gps", {}).get("lost")),
            "dist_ft": None if r is None else round(r["dist_ft"], 1),
            "bearing_deg": None if r is None else round(r["bearing_deg"]),
            "boat": None if r is None else {"lat": pos["lat"], "lon": pos["lon"], "hdg": pos.get("hdg"), "age_s": pos.get("age_s"),
                                            "n": round(r["n"], 1), "e": round(r["e"], 1)},
            "history": s.get("history", [])[-15:], "updated_et": s.get("updated_et"),
            "anchor_mode": anchor_mode.public_status()}


def command(cmd, body, who):
    """Owner command. Returns (ok, message)."""
    with locked():
        s = read_state()
        al = s.setdefault("alarm", {})
        receipt_to_cancel = None
        if cmd == "arm":
            if s["anchor"].get("lat") is None:
                return False, "No anchor position set."
            if body.get("radius_ft") not in (None, ""):
                try:
                    v = float(body.get("radius_ft"))
                except Exception:
                    return False, "Radius must be a number of feet."
                if not (20 <= v <= 2000):
                    return False, "Radius must be between 20 and 2000 ft."
                if round(v) != s.get("radius_ft"):
                    s["radius_ft"] = round(v)
                    hist(s, "radius set to %d ft" % round(v), who)
            if not s.get("radius_ft"):
                return False, "Enter the alarm radius before arming."
            s["armed"] = True
            s["silenced"] = False
            s["creep_held_notified"] = False
            al["state"] = "armed"
            al["since_et"] = now_iso()
            s["runtime"] = {}
            hist(s, "armed, radius %s ft" % s.get("radius_ft"), who)
            anchor_mode.reset_armed_ref(armed=True, since_et=al["since_et"])
        elif cmd == "disarm":
            if al.get("state") == "alarm" and al.get("receipt"):
                receipt_to_cancel = al["receipt"]
            s["armed"] = False
            s["silenced"] = False
            s["creep_held_notified"] = False
            al["state"] = "disarmed"
            al["receipt"] = None
            al["since_et"] = now_iso()
            hist(s, "disarmed", who)
            anchor_mode.reset_armed_ref(armed=False, since_et=None)
        elif cmd == "silence":
            if al.get("receipt"):
                receipt_to_cancel = al["receipt"]
                al["receipt"] = None
            if al.get("state") == "alarm":
                al["state"] = "silenced"
                al["since_et"] = now_iso()
            s["silenced"] = True
            hist(s, "silenced", who)
        elif cmd == "radius":
            try:
                v = float(body.get("radius_ft"))
            except Exception:
                return False, "Radius must be a number of feet."
            if not (20 <= v <= 2000):
                return False, "Radius must be between 20 and 2000 ft."
            s["radius_ft"] = round(v)
            s["runtime"] = {}
            hist(s, "radius set to %d ft" % round(v), who)
        elif cmd == "set-relative":
            pos = position()
            if not pos or pos.get("age_s") is None or pos["age_s"] > GPS_LOST_S:
                return False, "No fresh GPS position."
            try:
                dist = float(body.get("dist_ft"))
                brg = float(body.get("bearing_deg")) % 360
            except Exception:
                return False, "Enter a distance and a bearing."
            if not (0 < dist <= 2000):
                return False, "Distance must be between 1 and 2000 ft."
            n = e = 0.0
            if pos.get("hdg") is not None:
                th = math.radians(pos["hdg"])
                n = ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
                e = ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
            tb = math.radians(brg)
            n += dist * math.cos(tb)
            e += dist * math.sin(tb)
            lat = pos["lat"] + n / FT
            lon = pos["lon"] + e / (FT * math.cos(math.radians(pos["lat"])))
            src = "set anchor: %d ft at %d° T from bow roller" % (round(dist), round(brg))
            s["anchor"] = {"lat": round(lat, 7), "lon": round(lon, 7), "source": src, "set_et": now_iso()}
            s["runtime"] = {}
            s["creep_held_notified"] = False
            hist(s, "anchor set (%s)" % src, who)
            anchor_mode.on_manual_set(lat, lon, who)
        elif cmd in ("set-here", "move"):
            if cmd == "set-here":
                pos = position()
                if not pos or pos.get("age_s") is None or pos["age_s"] > GPS_LOST_S:
                    return False, "No fresh GPS position."
                r = roller_and_dist(pos, {"lat": pos["lat"], "lon": pos["lon"]})
                # anchor at the bow roller: apply offset
                n = e = 0.0
                if pos.get("hdg") is not None:
                    th = math.radians(pos["hdg"])
                    n = ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
                    e = ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
                lat = pos["lat"] + n / FT
                lon = pos["lon"] + e / (FT * math.cos(math.radians(pos["lat"])))
                src = "bow roller now"
            else:
                try:
                    lat, lon = float(body["lat"]), float(body["lon"])
                except Exception:
                    return False, "Bad position."
                src = "moved on map"
            s["anchor"] = {"lat": round(lat, 7), "lon": round(lon, 7), "source": src, "set_et": now_iso()}
            s["runtime"] = {}
            s["creep_held_notified"] = False
            hist(s, "anchor set (%s) %.6f, %.6f" % (src, lat, lon), who)
            anchor_mode.on_manual_set(lat, lon, who)
        elif cmd == "reset-refined":
            d = default_state()
            s["anchor"] = d["anchor"]
            s["runtime"] = {}
            s["creep_held_notified"] = False
            hist(s, "anchor reset to refined anchor fix", who)
            anchor_mode.reset_armed_ref(armed=bool(s.get("armed")), since_et=al.get("since_et"))
        else:
            return False, "unknown command"
        s["updated_et"] = now_iso()
        write_state(s)
    if receipt_to_cancel:
        cancel_receipt(receipt_to_cancel)
    return True, "ok"


def main():
    if "--notify-failure" in sys.argv[1:]:
        notify_failure()
        return
    stop = {"flag": False}

    def _on_stop(_signum, _frame):
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _on_stop)
    signal.signal(signal.SIGINT, _on_stop)

    with locked():
        if not os.path.exists(STATE):
            s = default_state()
            s["armed"] = False
            hist(s, "created, disarmed, anchor from refined anchor fix")
            write_state(s)
    log("anchor alarm watch started (poll %d s)" % POLL_S)
    try:
        import anchor_helm
        anchor_helm.start_loader(since=anchor_mode.current_anchored_since()[0])
    except Exception:
        pass
    sd_notify("READY=1")
    while not stop["flag"]:
        try:
            pos = position()
            with locked():
                s = read_state()
                before = json.dumps(s, sort_keys=True)
                # Drag detection and GPS-loss use position() unchanged. Anchoring
                # resolves a Garmin fix separately and must not stall this loop.
                sync_refit(s, None, block_helm=False)
                try:
                    import anchor_fit
                    anchor_fit.maybe_run_async()
                except Exception as e:
                    log("fitter error: %s" % type(e).__name__)
                notes = step(s, pos, time.time())
                changed = json.dumps(s, sort_keys=True) != before
                if changed:
                    s["updated_et"] = now_iso()
                    write_state(s)
            sd_notify("WATCHDOG=1")
            if notes:
                got, receipt = deliver(notes)
                if got and receipt:
                    with locked():
                        s = read_state()
                        s.setdefault("alarm", {})["receipt"] = receipt
                        write_state(s)
                sd_notify("WATCHDOG=1")
        except Exception as e:
            log("loop error: %s" % type(e).__name__)
        for _ in range(POLL_S):
            if stop["flag"]:
                break
            time.sleep(1)
    sd_notify("STOPPING=1")


if __name__ == "__main__":
    main()
