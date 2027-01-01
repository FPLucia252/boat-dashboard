#!/usr/bin/env python3
"""Server-backed Auto refine / Manual position state for Boat dashboard.

A fresh drop starts in Manual position on the manual pin. Once the swing fit is
certain (wide arc and tight 95% uncertainty) and the guardrails pass, the mode
promotes to Auto refine. The user can override back to Manual at any time.

A new anchoring (leave, then settle elsewhere) drops prior lock, pin, certainty
and track. Swing, arc and reach use only the current anchoring.

Never reads or writes ~/aquamap-relay/anchor.json. The fitter writes
refined_anchor.json; this module reads it.
Runtime state lives in state/anchor_mode.json (gitignored).
"""
import fcntl
import json
import math
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import anchor_helm

H = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
FT = 111320.0 * 3.280839895

# Configurable thresholds (sensible defaults from the owner, Dec 26, 2026).
ARC_MIN_DEG = float(os.environ.get("BOAT_ARC_MIN_DEG", "60"))
PM_MAX_FT = float(os.environ.get("BOAT_PM_MAX_FT", "15"))
MANUAL_DIST_MAX_FT = float(os.environ.get("BOAT_MANUAL_DIST_MAX_FT", "55"))
RODE_FT = float(os.environ.get("BOAT_RODE_FT", "105"))  # legacy default; not used as a known rode
RODE_GPS_MARGIN_FT = float(os.environ.get("BOAT_RODE_GPS_MARGIN_FT", "15"))
# Boat carries 150 ft of chain plus 100 ft of rope. Usual sets are about 100-130 ft.
RODE_MAX_FT = float(os.environ.get("BOAT_RODE_MAX_FT", "250"))
RODE_REACH_PCT = float(os.environ.get("BOAT_RODE_REACH_PCT", "0.95"))
RODE_EST_MIN_POINTS = int(os.environ.get("BOAT_RODE_EST_MIN_POINTS", "40"))
RODE_EST_MIN_ARC_DEG = float(os.environ.get("BOAT_RODE_EST_MIN_ARC_DEG", "20"))
RODE_EST_MIN_HOURS = float(os.environ.get("BOAT_RODE_EST_MIN_HOURS", "3"))
BOW_ROLLER_FT = 4.0
ANT_FWD_FT = 1.0
ANT_STBD_FT = 5.0
ALARM_NEAR_FRAC = float(os.environ.get("BOAT_ALARM_NEAR_FRAC", "0.10"))
POST_LOCK_SHIFT_MAX_FT = float(os.environ.get("BOAT_POST_LOCK_SHIFT_MAX_FT", "30"))
ARMED_CREEP_MAX_FT = float(os.environ.get("BOAT_ARMED_CREEP_MAX_FT", "30"))
# Stay swing at Example anchorage peaked near 108 ft. 180 ft is above that and still
# catches a short hop; 300 ft missed nothing on Dec 29 but is tight for shorter moves.
AWAY_MIN_FT = float(os.environ.get("BOAT_AWAY_MIN_FT", "180"))
SETTLE_SOG_KN = float(os.environ.get("BOAT_SETTLE_SOG_KN", "0.5"))
SETTLE_S = float(os.environ.get("BOAT_SETTLE_S", "60"))
SETTLE_LONG_S = float(os.environ.get("BOAT_SETTLE_LONG_S", "300"))
AUTO_PIN_REACH_FT = float(os.environ.get("BOAT_AUTO_PIN_REACH_FT", "250"))
CHAIN_REACH_FT = float(os.environ.get("BOAT_CHAIN_REACH_FT", "111"))
CHAIN_REACH_GPS_SLACK_FT = float(os.environ.get("BOAT_CHAIN_REACH_GPS_SLACK_FT", "5"))
DEPART_SOG_KN = float(os.environ.get("BOAT_DEPART_SOG_KN", "1.0"))
AWAY_HOLD_S = float(os.environ.get("BOAT_AWAY_HOLD_S", "30"))
# Missing engine data: only an unmistakable passage may stand in for both engines.
PASSAGE_SOG_KN = float(os.environ.get("BOAT_PASSAGE_SOG_KN", "2.0"))
PASSAGE_DIST_FT = float(os.environ.get("BOAT_PASSAGE_DIST_FT", "600"))
SETTLE_CIRCLE_FT = float(os.environ.get("BOAT_SETTLE_CIRCLE_FT", "100"))
# A captain correction of an estimated drop can be ~90 ft and still be the same stay.
NUDGE_MAX_FT = float(os.environ.get("BOAT_NUDGE_MAX_FT", "160"))
ARC_NEAR_SKIP_FT = 20.0
STATE_SCHEMA = 2

STATE = os.environ.get("ANCHOR_MODE_STATE", os.path.join(BASE, "state", "anchor_mode.json"))
LOCK = STATE + ".lock"
REFINED = os.environ.get("BOAT_REFINED_ANCHOR", H + "/aquamap-relay/refined_anchor.json")
ALARM_STATE = os.environ.get("ANCHOR_ALARM_STATE", os.path.join(BASE, "anchor-alarm.json"))
HELM_DIR = os.environ.get("BOAT_HELM_LOG_DIR", H + "/helm-log")

_geom_cache = {}
_migrate_done = {"path": None}


def now_iso():
    return datetime.now(timezone.utc).astimezone(ET).isoformat(timespec="seconds")


def _iso_et(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).astimezone(ET).isoformat(timespec="seconds")


def _parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def dist_ft(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None
    n = (float(lat1) - float(lat2)) * FT
    e = (float(lon1) - float(lon2)) * FT * math.cos(math.radians(float(lat2)))
    return math.hypot(n, e)


def _fit_within_chain_reach(fit, swing):
    """True when every current-stay bow fix is within chain reach of the fit."""
    if not fit or fit.get("lat") is None:
        return False
    try:
        import anchor_fit
        return anchor_fit.pin_within_chain_reach(
            fit.get("lat"), fit.get("lon"), swing, CHAIN_REACH_FT)
    except Exception:
        xs = track_reaches_ft(fit, swing)
        if not xs:
            return True
        return max(xs) <= CHAIN_REACH_FT + CHAIN_REACH_GPS_SLACK_FT + 1e-6


def roller_reach_ft(lat, lon, clat, clon, hdg=None):
    """Bow-roller distance to the anchor. Same geometry as From anchor."""
    if None in (lat, lon, clat, clon):
        return None
    n, e = ne(float(lat), float(lon), float(clat), float(clon))
    if hdg is None:
        return math.hypot(n, e)
    th = math.radians(float(hdg))
    rn = n + ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
    re = e + ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
    return math.hypot(rn, re)


def _pct(xs, q):
    if not xs:
        return None
    ys = sorted(xs)
    i = min(len(ys) - 1, max(0, int(round(q * (len(ys) - 1)))))
    return ys[i]


def _point_hdg(p):
    if p is None or len(p) < 5:
        return None
    return _f(p[4])


def track_reaches_ft(center, track_pts, boat=None):
    """Bow-roller distances from the active anchor, current anchoring only."""
    if not center or center.get("lat") is None:
        return []
    out = []
    for p in track_pts or []:
        if p is None or len(p) < 2:
            continue
        d = roller_reach_ft(p[0], p[1], center["lat"], center["lon"], _point_hdg(p))
        if d is not None:
            out.append(d)
    if boat and boat.get("lat") is not None:
        d = roller_reach_ft(boat.get("lat"), boat.get("lon"), center["lat"], center["lon"], boat.get("hdg"))
        if d is not None:
            out.append(d)
    return out


def robust_reach_ft(center, track_pts, boat=None, pct=None):
    """High percentile of current-stay distances. One GPS spike cannot set it."""
    xs = track_reaches_ft(center, track_pts, boat)
    if not xs:
        return None, 0
    return _pct(xs, RODE_REACH_PCT if pct is None else pct), len(xs)


def rode_from_reach_ft(reach_ft, water_depth_ft):
    """Total rode from horizontal reach and the vertical drop to the bow roller."""
    reach = _f(reach_ft)
    wd = _f(water_depth_ft)
    if reach is None or reach <= 0:
        return None
    if wd is None:
        rode = reach
    else:
        rode = math.hypot(reach, wd + BOW_ROLLER_FT)
    return min(RODE_MAX_FT, rode)


def swing_hours(track_pts):
    ts = [float(p[2]) for p in (track_pts or []) if p is not None and len(p) >= 3 and _f(p[2]) is not None]
    if len(ts) < 2:
        return 0.0
    return max(0.0, (max(ts) - min(ts)) / 3600.0)


def rode_estimate_ready(n, arc_deg, hours):
    """Enough current-stay swing that the high-percentile reach can stand in for rode."""
    if n is None or n < RODE_EST_MIN_POINTS:
        return False
    if arc_deg is not None and float(arc_deg) >= RODE_EST_MIN_ARC_DEG:
        return True
    return hours is not None and float(hours) >= RODE_EST_MIN_HOURS


def active_anchor_center(state, manual=None, fit=None, refined=None):
    """Same center the Anchor tab uses for From anchor."""
    s = state or {}
    if s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override"):
        pin = s.get("auto_pin") or fit or refined
        if pin and pin.get("lat") is not None:
            return {"lat": pin["lat"], "lon": pin["lon"]}
    man = manual if manual and manual.get("lat") is not None else (s.get("manual_pin") or {})
    if man.get("lat") is not None:
        return {"lat": man["lat"], "lon": man["lon"]}
    pin = fit or refined
    if pin and pin.get("lat") is not None:
        return {"lat": pin["lat"], "lon": pin["lon"]}
    return None


def ne(lat, lon, alat, alon):
    return (lat - alat) * FT, (lon - alon) * FT * math.cos(math.radians(alat))


def arc_width_deg(points, clat, clon):
    """Swing-arc width in degrees of bearings from (clat, clon) to each point."""
    brgs = []
    for p in points or []:
        if p is None or len(p) < 2:
            continue
        a, b = _f(p[0]), _f(p[1])
        if a is None or b is None:
            continue
        if abs(a) <= 90 and abs(b) <= 180 and (abs(a) > 1 or abs(b) > 1):
            n, e = ne(a, b, clat, clon)
        else:
            n, e = a, b
        if math.hypot(n, e) < ARC_NEAR_SKIP_FT:
            continue
        brgs.append((math.degrees(math.atan2(e, n)) + 360.0) % 360.0)
    if len(brgs) < 8:
        return 0.0
    sx = sum(math.sin(math.radians(b)) for b in brgs)
    sy = sum(math.cos(math.radians(b)) for b in brgs)
    mean = (math.degrees(math.atan2(sx, sy)) + 360.0) % 360.0
    deltas = [((b - mean + 180.0) % 360.0) - 180.0 for b in brgs]
    return float(max(deltas) - min(deltas))


def default_state():
    return {
        "schema": STATE_SCHEMA,
        "mode": "manual",
        "locked": False,
        "manual_override": False,
        "manual_pin": None,
        "auto_pin": None,
        "anchorage_pin": None,
        "armed_ref_pin": None,
        "armed_ref_since_et": None,
        "left": False,
        "left_et": None,
        "settle_since": None,
        "away_since": None,
        "saw_depart_sog": False,
        "saw_both_engines": False,
        "settle_pin": None,
        "anchored_since_et": None,
        "anchored_since_epoch": None,
        "status_text": "Auto refine: waiting for swing data",
        "hold_reason": "waiting",
        "certainty": {},
        "pin_source": None,
        "updated_et": now_iso(),
    }


@contextmanager
def locked():
    d = os.path.dirname(STATE)
    if d:
        os.makedirs(d, exist_ok=True)
    import live_paths
    live_paths.refuse_live_write(LOCK)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def read_state():
    try:
        with open(STATE) as f:
            s = json.load(f)
        if not isinstance(s, dict):
            return default_state()
        out = default_state()
        out.update(s)
        if out.get("mode") not in ("auto", "manual"):
            out["mode"] = "manual"
        return out
    except Exception:
        return default_state()


def write_state(s):
    import live_paths
    live_paths.refuse_live_write(STATE)
    d = os.path.dirname(STATE) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".anchor-mode.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(s, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


def read_refined():
    try:
        with open(REFINED) as f:
            j = json.load(f)
        a = j.get("refined_anchor", j)
        lat, lon = float(a["lat"]), float(a["lon"])
        if not (math.isfinite(lat) and math.isfinite(lon)):
            return None
        arc = None
        for k in ("arc_deg", "arc_width_deg", "swing_arc_deg", "arc_from_drop_deg"):
            if _f(a.get(k)) is not None:
                arc = _f(a.get(k))
                break
            if _f(j.get(k)) is not None:
                arc = _f(j.get(k))
                break
        return {
            "lat": lat,
            "lon": lon,
            "pm_ft": _f(a.get("pm_ft") if a.get("pm_ft") is not None else j.get("pm_ft")),
            "rode_ft": _f(a.get("rode_ft") if a.get("rode_ft") is not None else j.get("rode_ft")),
            "arc_deg": arc,
            "updated_iso": a.get("updated_iso") or j.get("updated_iso"),
            "first_fix_et": a.get("first_fix_et") or j.get("first_fix_et"),
            "name": a.get("name") or j.get("name"),
            "seed": bool(a.get("seed") or j.get("seed")),
            "source": a.get("source") or j.get("source"),
            "rode_source": a.get("rode_source") or j.get("rode_source"),
            "rode_known": a.get("rode_known") if a.get("rode_known") is not None else j.get("rode_known"),
            "method": a.get("method") or j.get("method"),
        }
    except Exception:
        return None


def read_alarm():
    try:
        with open(ALARM_STATE) as f:
            s = json.load(f)
        a = s.get("anchor") or {}
        rt = s.get("runtime") or {}
        return {
            "armed": bool(s.get("armed")),
            "radius_ft": _f(s.get("radius_ft")),
            "dist_ft": _f(rt.get("dist_ft")),
            "lat": _f(a.get("lat")),
            "lon": _f(a.get("lon")),
            "source": a.get("source"),
            "since_et": (s.get("alarm") or {}).get("since_et"),
        }
    except Exception:
        return {"armed": False, "radius_ft": None, "dist_ft": None, "lat": None, "lon": None, "source": None, "since_et": None}


def _helm_points(now=None, since=None):
    """Current-anchoring Garmin points. Returns (pts, latest).

    pts are (lat, lon, ts, sog) for the mode logic. Incremental and downsampled.
    """
    pts6, latest = anchor_helm.load_points(now=now, since=since, helm_dir=HELM_DIR)
    if since is not None:
        pts6 = anchor_helm.points_since(pts6, since)
    pts = [(p[0], p[1], p[2], p[3]) for p in pts6]
    return pts, latest


def _track_geom(refined, track_pts):
    key = (refined["lat"], refined["lon"], len(track_pts),
           track_pts[0][2] if track_pts else None, track_pts[-1][2] if track_pts else None,
           id(track_pts))
    hit = _geom_cache.get("v")
    if hit is not None and hit[0] == key and hit[1] is track_pts:
        return hit[2], hit[3]
    arc = arc_width_deg([(p[0], p[1]) for p in track_pts], refined["lat"], refined["lon"])
    mx, n = 0.0, 0
    for p in track_pts:
        d = dist_ft(p[0], p[1], refined["lat"], refined["lon"])
        if d is None:
            continue
        mx = max(mx, d)
        n += 1
    _geom_cache["v"] = (key, track_pts, arc, (mx, n))
    return arc, (mx, n)


def known_rode_ft(refined):
    """Captain-given rode only. A track estimate is not treated as known rode."""
    if not refined:
        return None
    if refined.get("seed"):
        src = str(refined.get("rode_source") or "").strip().lower()
        if src in ("captain", "manual", "given") or refined.get("rode_known") is True:
            return _f(refined.get("rode_ft"))
        return None
    src = str(refined.get("rode_source") or "").strip().lower()
    if src in ("estimate", "estimated", "track", "fit"):
        return None
    if refined.get("rode_known") is False:
        return None
    # Hand-entered or previously recorded rode_ft counts as known. The fitter
    # does not write rode_ft; it writes reach_est_ft instead.
    if src in ("captain", "manual", "given") or refined.get("rode_known") is True:
        return _f(refined.get("rode_ft"))
    if _f(refined.get("rode_ft")) and str(refined.get("source") or "") != "refined":
        return _f(refined.get("rode_ft"))
    if _f(refined.get("rode_ft")) and src == "":
        # Older hand-written fixes stored rode_ft as a known value.
        method = str(refined.get("method") or "")
        if (
            "Heading-ray fit on the Pi" in method
            or "Circle fit on the Pi" in method
            or "circle fits agreed" in method
        ):
            return None
        return _f(refined.get("rode_ft"))
    return None


def implied_reach_ft(refined, track_pts, boat):
    if not refined:
        return None
    if track_pts:
        mx, n = _track_geom(refined, track_pts)[1]
    else:
        mx, n = 0.0, 0
    if boat and boat.get("lat") is not None:
        d = dist_ft(boat["lat"], boat["lon"], refined["lat"], refined["lon"])
        if d is not None:
            mx = max(mx, d)
            n += 1
    return mx if n else None


def alarm_near_or_outside(alarm, boat=None):
    """True when the alarm is armed and the boat is within 10% of the radius, or outside it."""
    if not alarm or not alarm.get("armed"):
        return False
    radius = _f(alarm.get("radius_ft"))
    if not radius or radius <= 0:
        return False
    dist = _f(alarm.get("dist_ft"))
    if dist is None and boat and alarm.get("lat") is not None:
        dist = dist_ft(boat.get("lat"), boat.get("lon"), alarm.get("lat"), alarm.get("lon"))
    if dist is None:
        return False
    return dist >= radius * (1.0 - ALARM_NEAR_FRAC)


def status_text(s, certainty, hold_reason):
    arc = certainty.get("arc_deg")
    pm = certainty.get("pm_ft")
    arc_s = "--" if arc is None else str(int(round(arc)))
    pm_s = "--" if pm is None else str(int(round(pm)))
    if hold_reason == "armed_creep":
        return "Auto refine: held (%d ft armed limit)" % int(round(ARMED_CREEP_MAX_FT))
    if hold_reason == "chain_reach":
        return "Auto refine: held (fit past %d ft chain reach)" % int(round(CHAIN_REACH_FT))
    if s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override"):
        extra = "" if pm is None else " (±%s ft)" % int(round(pm))
        return "Auto refine: on%s" % extra
    if hold_reason == "override":
        return "Auto refine: held (Manual position selected)"
    if hold_reason == "armed_near_ring":
        return "Auto refine: held (alarm armed, boat near ring)"
    if hold_reason == "distance":
        d = certainty.get("dist_from_manual_ft")
        return "Auto refine: held (fit %s ft from manual pin)" % ("--" if d is None else int(round(d)))
    if hold_reason == "rode":
        r = certainty.get("reach_est_ft") or certainty.get("implied_reach_ft")
        if r is None:
            return "Auto refine: waiting for swing data"
        return "Auto refine: held (reach %s ft past the %s ft rode aboard)" % (
            int(round(r)), int(round(RODE_MAX_FT)))
    if hold_reason == "shift":
        return "Auto refine: held (refit jumped too far)"
    if hold_reason == "left":
        return "Auto refine: waiting (left anchorage)"
    if hold_reason == "armed_hold":
        return "Auto refine: held (alarm armed)"
    if pm is None:
        if arc is None or arc < 8:
            return "Auto refine: waiting for swing data"
        return "Auto refine: waiting for swing data (%s° / %s° arc)" % (arc_s, int(round(ARC_MIN_DEG)))
    return "Auto refine: waiting (%s° / %s° arc, ±%s ft)" % (arc_s, int(round(ARC_MIN_DEG)), pm_s)


def _away_threshold(track, pin, fallback):
    """Away distance scales with the current swing. Slow points only, so a
    departure does not inflate the threshold. Long rode can swing past 180 ft."""
    if not pin or pin.get("lat") is None or not track:
        return fallback
    ds = []
    thresh = fallback
    for p in track[-960:]:
        sog = _f(p[3]) if len(p) > 3 else None
        if sog is not None and sog >= DEPART_SOG_KN:
            continue
        d = dist_ft(p[0], p[1], pin["lat"], pin["lon"])
        if d is None:
            continue
        # A settled point already outside the current swing is a departure or a
        # new spot, not part of this anchoring's swing. The first few points may
        # sit past the 180 ft floor while a long-rode swing is being measured.
        if len(ds) >= 8 and d > thresh:
            continue
        if len(ds) < 8 and d > 400:
            continue
        ds.append(d)
        if len(ds) >= 8:
            ordered = sorted(ds)
            p95 = ordered[int(0.95 * (len(ordered) - 1))]
            thresh = max(fallback, 1.75 * p95)
    if len(ds) < 8:
        return fallback
    return thresh


def _fill_sog(boat, latest, track):
    if boat is None:
        return None
    boat = dict(boat)
    if _f(boat.get("sog_kn")) is not None:
        return boat
    if latest and _f(latest.get("sog_kn")) is not None:
        boat["sog_kn"] = latest.get("sog_kn")
        return boat
    if track and len(track) >= 2:
        a, b = track[-2], track[-1]
        dt = float(b[2]) - float(a[2])
        if dt >= 5:
            d = dist_ft(a[0], a[1], b[0], b[1])
            if d is not None:
                boat["sog_kn"] = (d / dt) * 0.592484  # ft/s to knots
    return boat


def _refined_for_anchoring(refined, since):
    if not refined:
        return None
    if since is None:
        return refined
    first = _parse_iso(refined.get("first_fix_et") or refined.get("updated_iso"))
    if first is not None and first + 180 < float(since):
        return None
    return refined


def _rpm_known(boat):
    if not boat:
        return False
    if boat.get("rpm_known") is not None:
        return bool(boat.get("rpm_known"))
    return ("port_rpm" in boat) or ("stbd_rpm" in boat) or boat.get("engines_off") is not None


def _engines_confirmed_off(boat):
    if not boat:
        return False
    if boat.get("engines_off") is True:
        return True
    if boat.get("engines_off") is False:
        return False
    return anchor_helm.engines_off(boat.get("port_rpm"), boat.get("stbd_rpm"), _rpm_known(boat))


def _both_engines_running(boat):
    if not boat:
        return False
    if boat.get("both_engines") is True:
        return True
    if boat.get("engines_off") is True:
        return False
    return anchor_helm.both_engines_running(boat.get("port_rpm"), boat.get("stbd_rpm"), _rpm_known(boat))


def _settle_needed_s(boat):
    # Arrival waits for engines off. The long settle is only the missing-rpm fallback.
    if _engines_confirmed_off(boat):
        return SETTLE_S
    if not _rpm_known(boat):
        return SETTLE_LONG_S
    return None


def _fill_rpm(boat, latest):
    if boat is None:
        return None
    boat = dict(boat)
    if latest:
        if boat.get("port_rpm") is None and latest.get("port_rpm") is not None:
            boat["port_rpm"] = latest.get("port_rpm")
        if boat.get("stbd_rpm") is None and latest.get("stbd_rpm") is not None:
            boat["stbd_rpm"] = latest.get("stbd_rpm")
        if boat.get("rpm_known") is None and latest.get("rpm_known") is not None:
            boat["rpm_known"] = latest.get("rpm_known")
        if boat.get("engines_off") is None and latest.get("rpm_known"):
            boat["engines_off"] = anchor_helm.engines_off(
                latest.get("port_rpm"), latest.get("stbd_rpm"), True)
    return boat


def pin_distance_limit_ft(state, rode_ft=None):
    """55 ft applies to a captain pin. An auto-placed boat pin may sit a swing away.

    A captain rode guess is not a distance cap. Auto-placed pins use the
    plausible rode aboard (chain plus rope).
    """
    if str((state or {}).get("pin_source") or "") == "auto":
        return AUTO_PIN_REACH_FT
    return MANUAL_DIST_MAX_FT


def _reset_anchoring(s, boat, now, pin=None):
    auto_placed = pin is None
    new_pin = pin or {"lat": boat["lat"], "lon": boat["lon"]}
    s.update({
        "mode": "manual",
        "locked": False,
        "manual_override": False,
        "auto_pin": None,
        "armed_ref_pin": None,
        "armed_ref_since_et": None,
        "left": False,
        "left_et": None,
        "settle_since": None,
        "away_since": None,
        "saw_depart_sog": False,
        "saw_both_engines": False,
        "settle_pin": None,
        "anchorage_pin": dict(new_pin),
        "manual_pin": dict(new_pin),
        "anchored_since_epoch": float(s.get("settle_since") or now),
        "certainty": {},
        "schema": STATE_SCHEMA,
        "pin_source": "auto" if auto_placed else "captain",
        "set_by": "auto" if auto_placed else (s.get("set_by") or "captain"),
    })
    s["anchored_since_et"] = _iso_et(s["anchored_since_epoch"])
    return s


def decide(state, inputs):
    """Pure promotion / guardrail step. Returns (new_state, actions)."""
    s = default_state()
    s.update(state or {})
    actions = []
    refined = inputs.get("refined")
    alarm = inputs.get("alarm") or {}
    boat = inputs.get("boat")
    track = inputs.get("track") or []
    away_ft = _f(inputs.get("away_ft")) or AWAY_MIN_FT
    now = _f(inputs.get("now")) or time.time()

    since = _f(s.get("anchored_since_epoch"))
    if since is not None:
        track = [p for p in track if len(p) >= 3 and float(p[2]) >= since]
    refined = _refined_for_anchoring(refined, since)

    manual = s.get("manual_pin") or {}
    if (manual.get("lat") is None) and alarm.get("lat") is not None:
        src = str(alarm.get("source") or "")
        if "refined anchor fix" not in src:
            manual = {"lat": alarm["lat"], "lon": alarm["lon"]}
            s["manual_pin"] = manual
    if s.get("anchorage_pin") is None:
        if manual.get("lat") is not None:
            s["anchorage_pin"] = {"lat": manual["lat"], "lon": manual["lon"]}
        elif refined:
            s["anchorage_pin"] = {"lat": refined["lat"], "lon": refined["lon"]}

    pin = s.get("anchorage_pin") or {}
    away_ft = _away_threshold(track, pin, away_ft)
    d_away = None
    if boat and pin.get("lat") is not None:
        d_away = dist_ft(boat.get("lat"), boat.get("lon"), pin["lat"], pin["lon"])
    sog = _f((boat or {}).get("sog_kn"))
    armed = bool(alarm.get("armed"))

    # --- new anchorage: both engines plus displacement, then engines-off settle ---
    if d_away is not None and d_away > away_ft:
        if s.get("away_since") is None:
            s["away_since"] = now
        if sog is not None and sog >= DEPART_SOG_KN:
            s["saw_depart_sog"] = True
        if _both_engines_running(boat) or inputs.get("both_engines_ran"):
            s["saw_both_engines"] = True
        held = now - float(s["away_since"]) >= AWAY_HOLD_S
        rpm_known = _rpm_known(boat) or bool(inputs.get("rpm_known"))
        # Engines alone never count. Engines-off movement is treated as possible drag.
        departed = False
        if held and s.get("saw_depart_sog") and s.get("saw_both_engines"):
            departed = True
        elif held and not rpm_known and sog is not None and sog >= PASSAGE_SOG_KN and d_away >= PASSAGE_DIST_FT:
            # Conservative fallback only when rpm is missing: sustained speed and a long run.
            departed = True
        if departed and not s.get("left"):
            s["left"] = True
            s["left_et"] = _iso_et(now)
        engines_off = _engines_confirmed_off(boat)
        slow = sog is not None and sog < SETTLE_SOG_KN
        need = _settle_needed_s(boat)
        settled = slow and need is not None and (engines_off or not rpm_known)
        if s.get("left") and settled and not armed:
            pin_now = {"lat": boat["lat"], "lon": boat["lon"]}
            if s.get("settle_since") is None:
                s["settle_since"] = now
                s["settle_pin"] = pin_now
            else:
                sp = s.get("settle_pin") or pin_now
                drift = dist_ft(boat["lat"], boat["lon"], sp.get("lat"), sp.get("lon"))
                if drift is not None and drift > SETTLE_CIRCLE_FT:
                    s["settle_since"] = now
                    s["settle_pin"] = pin_now
                elif now - float(s["settle_since"]) >= need:
                    # Keep a captain pin if it already sits at the new spot.
                    keep = None
                    man = s.get("manual_pin") or {}
                    if man.get("lat") is not None:
                        d_new = dist_ft(boat["lat"], boat["lon"], man["lat"], man["lon"])
                        if d_new is not None and d_new <= away_ft:
                            keep = {"lat": man["lat"], "lon": man["lon"]}
                    already = _f(s.get("anchored_since_epoch"))
                    settle_t = float(s.get("settle_since") or now)
                    # Captain already adopted this settle: do not reset a second time.
                    if keep and already is not None and already + 5 >= settle_t - 600 and already <= now + 5:
                        s["left"] = False
                        s["left_et"] = None
                        s["settle_since"] = None
                        s["settle_pin"] = None
                        s["away_since"] = None
                        s["saw_depart_sog"] = False
                        s["saw_both_engines"] = False
                    else:
                        _reset_anchoring(s, boat, now, pin=keep)
                        actions.append("reset")
        elif not settled:
            s["settle_since"] = None
            s["settle_pin"] = None
    else:
        s["away_since"] = None
        if not s.get("left"):
            s["saw_both_engines"] = False
        if s.get("left") and d_away is not None and d_away <= away_ft:
            # Came back to the same anchorage: keep the prior lock/state.
            s["left"] = False
            s["left_et"] = None
            s["settle_since"] = None
            s["settle_pin"] = None
            s["saw_depart_sog"] = False
            s["saw_both_engines"] = False

    if "reset" in actions:
        manual = s.get("manual_pin") or {}
        since = _f(s.get("anchored_since_epoch"))
        if since is not None:
            track = [p for p in (inputs.get("track") or []) if len(p) >= 3 and float(p[2]) >= since]
        refined = None  # previous stay's fix is gone

    # Hidden creep-guard reference center while armed.
    if not armed:
        s["armed_ref_pin"] = None
        s["armed_ref_since_et"] = None
    else:
        alarm_since = alarm.get("since_et")
        if alarm_since is not None and s.get("armed_ref_since_et") is not None and alarm_since != s.get("armed_ref_since_et"):
            s["armed_ref_pin"] = None
        if alarm_since is not None:
            s["armed_ref_since_et"] = alarm_since
        if s.get("armed_ref_pin") is None and s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override"):
            ref_src = s.get("auto_pin") or {}
            if ref_src.get("lat") is not None and ref_src.get("lon") is not None:
                s["armed_ref_pin"] = {"lat": float(ref_src["lat"]), "lon": float(ref_src["lon"])}
            elif alarm.get("lat") is not None and alarm.get("lon") is not None:
                s["armed_ref_pin"] = {"lat": float(alarm["lat"]), "lon": float(alarm["lon"])}

    # Seeds are not confident fits. Candidate fits stay in app state until publish.
    fit = None if (not refined or refined.get("seed")) else refined
    if fit is None:
        cand = inputs.get("candidate")
        if cand and cand.get("lat") is not None:
            fit = cand

    swing = inputs.get("swing_track")
    if swing is None:
        swing = track
    elif since is not None:
        swing = [p for p in swing if len(p) >= 3 and float(p[2]) >= since]
    arc = None
    if fit and fit.get("arc_deg") is not None:
        arc = float(fit["arc_deg"])
    elif fit and swing:
        arc = _track_geom(fit, swing)[0]
    elif swing and manual.get("lat") is not None:
        arc = arc_width_deg([(p[0], p[1]) for p in swing], manual["lat"], manual["lon"])
    pm = None if not fit else fit.get("pm_ft")
    dist_man = None
    if fit and manual.get("lat") is not None:
        dist_man = dist_ft(fit["lat"], fit["lon"], manual["lat"], manual["lon"])
    reach_ref = fit or ({"lat": manual["lat"], "lon": manual["lon"]} if manual.get("lat") is not None else None)
    reach = implied_reach_ft(reach_ref, swing, boat) if reach_ref else None
    rode = known_rode_ft(fit) or known_rode_ft(refined)
    near_ring = alarm_near_or_outside(alarm, boat)
    hold_center = reach_ref or active_anchor_center(s, manual=manual, fit=fit, refined=refined)
    hold_reach, _hold_n = robust_reach_ft(hold_center, swing, boat) if hold_center else (None, 0)
    certainty = {
        "arc_deg": None if arc is None else round(float(arc), 1),
        "pm_ft": None if pm is None else round(float(pm), 1),
        "dist_from_manual_ft": None if dist_man is None else round(float(dist_man), 1),
        "implied_reach_ft": None if reach is None else round(float(reach), 1),
        "rode_ft": None if rode is None else round(float(rode), 1),
        "captain_rode_ft": None if rode is None else round(float(rode), 1),
        "reach_est_ft": None,
        "rode_est_ready": False,
        "arc_min_deg": ARC_MIN_DEG,
        "pm_max_ft": PM_MAX_FT,
        "rode_max_ft": RODE_MAX_FT,
    }
    s["certainty"] = certainty

    hold = None
    certain = (
        fit is not None
        and arc is not None and arc >= ARC_MIN_DEG
        and pm is not None and pm <= PM_MAX_FT
    )
    if s.get("left"):
        hold = "left"
    elif armed and s.get("left"):
        hold = "armed_hold"
    elif s.get("manual_override") and s.get("mode") == "manual":
        hold = "override"
    elif near_ring:
        hold = "armed_near_ring"
    elif dist_man is not None and dist_man > pin_distance_limit_ft(s, rode):
        hold = "distance"
    elif hold_reach is not None and hold_reach > RODE_MAX_FT + RODE_GPS_MARGIN_FT:
        hold = "rode"
    elif fit and not _fit_within_chain_reach(fit, swing):
        hold = "chain_reach"
    elif not certain:
        hold = "waiting"

    if (
        "reset" not in actions
        and s.get("mode") == "manual"
        and not s.get("manual_override")
        and not s.get("locked")
        and hold is None
        and certain
    ):
        s["mode"] = "auto"
        s["locked"] = True
        s["manual_override"] = False
        if fit:
            s["auto_pin"] = {"lat": fit["lat"], "lon": fit["lon"], "updated_iso": fit.get("updated_iso")}
            if armed:
                s["armed_ref_pin"] = {"lat": float(fit["lat"]), "lon": float(fit["lon"])}
                s["armed_ref_since_et"] = alarm.get("since_et")
        actions.append("promote")
        hold = None

    if s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override") and fit:
        prev = s.get("auto_pin") or {}
        shift = None
        if prev.get("lat") is not None:
            shift = dist_ft(fit["lat"], fit["lon"], prev["lat"], prev["lon"])
        creep = None
        if armed:
            ref = s.get("armed_ref_pin")
            if ref and ref.get("lat") is not None and ref.get("lon") is not None:
                creep = dist_ft(fit["lat"], fit["lon"], ref["lat"], ref["lon"])
        post_hold = None
        if near_ring:
            post_hold = "armed_near_ring"
        elif hold_reach is not None and hold_reach > RODE_MAX_FT + RODE_GPS_MARGIN_FT:
            post_hold = "rode"
        elif not _fit_within_chain_reach(fit, swing):
            post_hold = "chain_reach"
        elif shift is not None and shift > POST_LOCK_SHIFT_MAX_FT:
            post_hold = "shift"
        elif creep is not None and creep > ARMED_CREEP_MAX_FT:
            post_hold = "armed_creep"
        if post_hold:
            hold = post_hold
        else:
            new_iso = fit.get("updated_iso")
            moved = prev.get("lat") is None or shift is None or shift > 0.5
            s["auto_pin"] = {"lat": fit["lat"], "lon": fit["lon"], "updated_iso": new_iso}
            if moved and "promote" not in actions:
                actions.append("refine")
            hold = None

    # Scope rode: high-percentile reach from the same center as From anchor.
    # Captain guess is only a starter until this stay has enough swing.
    center = active_anchor_center(s, manual=manual, fit=fit, refined=refined)
    reach_est, n_est = robust_reach_ft(center, swing, boat) if center else (None, 0)
    hours = swing_hours(swing)
    est_arc = arc
    if center and swing:
        est_arc = arc_width_deg([(p[0], p[1]) for p in swing], center["lat"], center["lon"])
    ready = rode_estimate_ready(n_est, est_arc, hours)
    certainty["reach_est_ft"] = None if reach_est is None else round(float(reach_est), 1)
    certainty["rode_est_ready"] = bool(ready and reach_est is not None)
    certainty["reach_n"] = n_est

    s["hold_reason"] = hold
    s["status_text"] = status_text(s, certainty, hold)
    s["updated_et"] = now_iso()
    s["schema"] = STATE_SCHEMA
    return s, actions


def can_sync_alarm_pin(state=None, alarm=None, boat=None):
    """Alarm pin may follow the refined fix only in locked Auto refine, and never during a drag."""
    s = state if state is not None else read_state()
    if s.get("mode") != "auto" or not s.get("locked") or s.get("manual_override"):
        return False
    if s.get("hold_reason") in ("armed_near_ring", "rode", "shift", "left", "armed_hold", "armed_creep", "chain_reach"):
        return False
    al = alarm if alarm is not None else read_alarm()
    if al.get("armed") and s.get("left"):
        return False
    if alarm_near_or_outside(al, boat):
        return False
    return True


def on_manual_set(lat, lon, who="owner"):
    """Save a manual pin. A small nudge keeps this anchoring's track; a far pin starts fresh."""
    with locked():
        s = read_state()
        pin = {"lat": round(float(lat), 7), "lon": round(float(lon), 7)}
        prev = s.get("anchorage_pin") or s.get("manual_pin") or {}
        shift = None
        if prev.get("lat") is not None:
            shift = dist_ft(pin["lat"], pin["lon"], prev["lat"], prev["lon"])
        boat = None
        try:
            latest = anchor_helm.latest_fix(helm_dir=HELM_DIR)
            if latest:
                boat = latest
        except Exception:
            boat = None
        near_boat = False
        if boat and boat.get("lat") is not None:
            d_boat = dist_ft(pin["lat"], pin["lon"], boat["lat"], boat["lon"])
            near_boat = d_boat is not None and d_boat <= max(NUDGE_MAX_FT, AWAY_MIN_FT)
        # Same stay: a correction within the swing, or a pin set at the boat's current spot.
        same_stay = (shift is not None and shift <= NUDGE_MAX_FT) or (
            near_boat and s.get("anchored_since_epoch") and not s.get("left")
            and shift is not None and shift <= NUDGE_MAX_FT
        )
        if near_boat and s.get("left"):
            # Captain set the pin at the new spot before the automatic reset.
            same_stay = False
            adopt_new = True
        else:
            adopt_new = near_boat and (shift is None or shift > NUDGE_MAX_FT)
        fresh = not same_stay
        s.update({
            "mode": "manual",
            "locked": False,
            "manual_override": False,
            "manual_pin": pin,
            "anchorage_pin": pin,
            "armed_ref_pin": None,
            "armed_ref_since_et": None,
            "left": False,
            "left_et": None,
            "settle_since": None,
            "away_since": None,
            "hold_reason": "waiting",
            "set_by": who,
            "pin_source": "captain",
            "updated_et": now_iso(),
            "schema": STATE_SCHEMA,
        })
        if fresh:
            s["auto_pin"] = None
            s["certainty"] = {}
            s["saw_depart_sog"] = False
            since = None
            if adopt_new or near_boat:
                try:
                    pts, _latest = anchor_helm.load_points(helm_dir=HELM_DIR, lookback_s=anchor_helm.INFER_LOOKBACK_S)
                    since = _infer_settle_epoch(pin, pts)
                except Exception:
                    since = None
            if since is None:
                since = time.time()
            s["anchored_since_epoch"] = float(since)
            s["anchored_since_et"] = _iso_et(s["anchored_since_epoch"])
            try:
                import anchor_fit
                anchor_fit.write_seed(pin["lat"], pin["lon"], first_fix_et=s["anchored_since_et"],
                                      note="Seed pin for a new manual position.")
                anchor_fit.reset_fit_state(s["anchored_since_epoch"])
                anchor_fit.reset_runtime()
            except Exception:
                pass
        else:
            try:
                import anchor_fit
                anchor_fit.sync_seed_to_pin(pin["lat"], pin["lon"], first_fix_et=s.get("anchored_since_et"))
            except Exception:
                pass
        s["status_text"] = status_text(s, s.get("certainty") or {}, "waiting")
        write_state(s)
        return s


def set_mode(mode, who="owner"):
    """Owner tap: Manual always allowed; Auto only after lock-in (clears override)."""
    mode = "manual" if mode == "manual" else "auto"
    with locked():
        s = read_state()
        actions = []
        if mode == "manual":
            if s.get("locked"):
                s["manual_override"] = True
            s["mode"] = "manual"
            actions.append("restore_manual")
        else:
            if s.get("locked") and not alarm_near_or_outside(read_alarm()):
                s["mode"] = "auto"
                s["manual_override"] = False
                actions.append("apply_auto_pin")
            else:
                s["mode"] = "manual"
        s["armed_ref_pin"] = None
        s["armed_ref_since_et"] = None
        if s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override"):
            al = read_alarm()
            if al.get("armed"):
                ap = s.get("auto_pin") or {}
                if ap.get("lat") is not None and ap.get("lon") is not None:
                    s["armed_ref_pin"] = {"lat": float(ap["lat"]), "lon": float(ap["lon"])}
                    s["armed_ref_since_et"] = al.get("since_et")
        hr = "override" if s.get("manual_override") else s.get("hold_reason")
        if hr == "armed_creep":
            hr = None
        s["set_by"] = who
        s["hold_reason"] = hr
        s["status_text"] = status_text(s, s.get("certainty") or {}, hr)
        s["updated_et"] = now_iso()
        write_state(s)
        return s, actions


def reset_armed_ref(armed=False, since_et=None):
    """Reset the hidden armed creep reference on arm, disarm, re-arm, or owner reset."""
    with locked():
        s = read_state()
        ref = None
        if armed and s.get("mode") == "auto" and s.get("locked") and not s.get("manual_override"):
            ap = s.get("auto_pin") or {}
            if ap.get("lat") is not None and ap.get("lon") is not None:
                ref = {"lat": float(ap["lat"]), "lon": float(ap["lon"])}
        s["armed_ref_pin"] = ref
        s["armed_ref_since_et"] = since_et if armed else None
        if s.get("hold_reason") == "armed_creep":
            s["hold_reason"] = None
            s["status_text"] = status_text(s, s.get("certainty") or {}, None)
        s["updated_et"] = now_iso()
        write_state(s)
        return s


def _infer_settle_epoch(pin, pts):
    """Last time the boat settled near pin after being away from it."""
    if not pin or pin.get("lat") is None or not pts:
        return None
    near = []
    for lat, lon, ts, sog, *_rest in pts:
        d = dist_ft(lat, lon, pin["lat"], pin["lon"])
        near.append((ts, d, sog))
    # Find the latest sustained settle near the pin, then walk back to its start.
    # Engines off may settle in 60 s; otherwise require a longer pause.
    if near[-1][1] is None or near[-1][1] > 220:
        return None
    samples = []
    for p in pts:
        lat, lon, ts, sog = p[0], p[1], p[2], p[3]
        d = dist_ft(lat, lon, pin["lat"], pin["lon"])
        rpm_known = bool(p[8]) if len(p) > 8 else False
        port = p[6] if len(p) > 6 else None
        stbd = p[7] if len(p) > 7 else None
        engines_running = rpm_known and not anchor_helm.engines_off(port, stbd, True)
        samples.append((ts, d, sog, rpm_known, engines_running))
    settle_end = None
    run_start = None
    run_known_off = False
    for ts, d, sog, rpm_known, engines_running in samples:
        # Arrival starts only after both engines are off, or after a longer pause if rpm is missing.
        engines_ready = (not engines_running) if rpm_known else True
        slow = sog is not None and sog < SETTLE_SOG_KN and engines_ready
        close = d is not None and d <= 220
        if slow and close:
            if run_start is None:
                run_start = ts
                run_known_off = bool(rpm_known and not engines_running)
            elif rpm_known and not engines_running:
                run_known_off = True
            need = SETTLE_S if run_known_off else SETTLE_LONG_S
            if ts - run_start >= need:
                settle_end = ts
        else:
            run_start = None
            run_known_off = False
    if settle_end is None:
        return None
    start = settle_end
    for ts, d, sog, rpm_known, engines_running in reversed(samples):
        if ts > settle_end:
            continue
        engines_ready = (not engines_running) if rpm_known else True
        settled = sog is not None and sog < SETTLE_SOG_KN and engines_ready
        far = d is not None and d > 220
        if not settled or far:
            break
        start = ts
    return start


def migrate_state(force=False):
    """First start after deploy: keep the captain's pin and adopt the current stay start."""
    s = read_state()
    if not force and s.get("schema") == STATE_SCHEMA and s.get("anchored_since_epoch"):
        return s
    pin = s.get("manual_pin") or s.get("anchorage_pin")
    refined = read_refined()
    if (not pin or pin.get("lat") is None) and refined:
        pin = {"lat": refined["lat"], "lon": refined["lon"]}
        s["manual_pin"] = pin
        s["anchorage_pin"] = pin
    pts, _latest = anchor_helm.load_points(helm_dir=HELM_DIR, lookback_s=anchor_helm.INFER_LOOKBACK_S)
    since = _infer_settle_epoch(pin, pts)
    if since is None and refined and refined.get("first_fix_et"):
        since = _parse_iso(refined.get("first_fix_et"))
    if since is None:
        since = time.time()
    # Drop a lock / auto pin that belongs to a previous spot.
    auto = s.get("auto_pin") or {}
    if pin and auto.get("lat") is not None:
        d = dist_ft(pin["lat"], pin["lon"], auto["lat"], auto["lon"])
        if d is not None and d > NUDGE_MAX_FT:
            s["auto_pin"] = None
            s["locked"] = False
            s["mode"] = "manual"
            s["manual_override"] = False
    if refined and pin and pin.get("lat") is not None:
        d = dist_ft(pin["lat"], pin["lon"], refined["lat"], refined["lon"])
        if d is not None and d > NUDGE_MAX_FT and not refined.get("seed"):
            # Previous stay's refined fix: do not keep using it.
            try:
                import anchor_fit
                anchor_fit.write_seed(pin["lat"], pin["lon"], first_fix_et=_iso_et(since),
                                      note="Seed pin kept from the captain's manual position after deploy.")
            except Exception:
                pass
    s["anchored_since_epoch"] = float(since)
    s["anchored_since_et"] = _iso_et(since)
    s["pin_source"] = s.get("pin_source") or "captain"
    s["left"] = False
    s["left_et"] = None
    s["settle_since"] = None
    s["away_since"] = None
    s["saw_depart_sog"] = False
    s["certainty"] = {}
    s["schema"] = STATE_SCHEMA
    s["status_text"] = "Auto refine: waiting for swing data"
    s["hold_reason"] = "waiting"
    s["updated_et"] = now_iso()
    write_state(s)
    return s


def _garmin_from_sk(p):
    """Return the Garmin entry from a Signal K position response, or None."""
    if not isinstance(p, dict):
        return None
    values = p.get("values")
    entry = None
    if isinstance(values, dict):
        entry = values.get("N2K-can0.3")
        if entry is None:
            for k, v in values.items():
                if str(k).endswith("N2K-can0.3"):
                    entry = v
                    break
    if not isinstance(entry, dict):
        return None
    val = entry.get("value") or {}
    try:
        lat, lon = float(val["latitude"]), float(val["longitude"])
    except Exception:
        return None
    return {"lat": lat, "lon": lon, "sog_kn": None, "src": "N2K-can0.3"}


def _sk_garmin_fix():
    """Live Garmin position from Signal K values['N2K-can0.3'], if present.

    Short timeout: this may run near the alarm loop and must not stall it.
    """
    try:
        import urllib.request
        url = "http://localhost:3000/signalk/v1/api/vessels/self/navigation/position"
        with urllib.request.urlopen(url, timeout=0.4) as r:
            p = json.load(r)
    except Exception:
        return None
    return _garmin_from_sk(p)


def gather_inputs(boat=None, block_helm=True):
    refined = read_refined()
    alarm = read_alarm()
    s = read_state()
    since = _f(s.get("anchored_since_epoch"))
    # Load a little history before settle so leave/settle can see speed.
    if since is None:
        pts6, latest = anchor_helm.load_points(helm_dir=HELM_DIR, block=block_helm,
                                               lookback_s=anchor_helm.DEFAULT_LOOKBACK_S)
    else:
        load_since = max(0, since - anchor_helm.MARGIN_S)
        pts6, latest = anchor_helm.load_points(since=load_since, helm_dir=HELM_DIR, block=block_helm)
    track_all = [(p[0], p[1], p[2], p[3]) for p in pts6]
    track = track_all if since is None else [p for p in track_all if p[2] >= since]
    swing_track = [
        (p[0], p[1], p[2], p[3], p[4] if len(p) > 4 else None) for p in pts6
        if (since is None or p[2] >= since) and not anchor_helm.point_engines_on(p)
    ]
    if boat is None:
        live = _sk_garmin_fix()
        if live:
            boat = live
        elif latest:
            boat = {"lat": latest["lat"], "lon": latest["lon"], "sog_kn": latest.get("sog_kn"), "src": "N2K-can0.3"}
    boat = _fill_sog(boat, latest, track_all)
    boat = _fill_rpm(boat, latest)
    rpm_known = bool(latest and latest.get("rpm_known"))
    both_engines_ran = False
    away_since = _f(s.get("away_since"))
    left_et = _parse_iso(s.get("left_et"))
    engine_from = away_since if away_since is not None else left_et
    for p in pts6:
        if len(p) > 8 and p[8]:
            rpm_known = True
        if engine_from is None or p[2] + 1 < engine_from:
            continue
        if len(p) > 8 and anchor_helm.both_engines_running(p[6], p[7], True):
            both_engines_ran = True
            break
    if alarm.get("dist_ft") is None and boat and alarm.get("lat") is not None:
        alarm = dict(alarm)
        alarm["dist_ft"] = dist_ft(boat["lat"], boat["lon"], alarm["lat"], alarm["lon"])
    refined = _refined_for_anchoring(refined, since)
    candidate = None
    try:
        import anchor_fit
        candidate = anchor_fit.read_candidate(since)
    except Exception:
        candidate = None
    return {
        "refined": refined,
        "candidate": candidate,
        "alarm": alarm,
        "boat": boat,
        "track": track,
        "swing_track": swing_track,
        "away_ft": AWAY_MIN_FT,
        "rpm_known": rpm_known,
        "both_engines_ran": both_engines_ran,
        "now": time.time(),
    }


def tick(boat=None, block_helm=True):
    """Evaluate live inputs and persist mode state. Returns (state, actions)."""
    s0 = read_state()
    if s0.get("schema") != STATE_SCHEMA or not s0.get("anchored_since_epoch"):
        if block_helm or anchor_helm.cache_ready(HELM_DIR):
            try:
                migrate_state()
            except Exception:
                pass
        else:
            anchor_helm.start_loader(HELM_DIR)
    with locked():
        s = read_state()
        ns, actions = decide(s, gather_inputs(boat, block_helm=block_helm))
        if "reset" in actions:
            try:
                import anchor_fit
                pin = ns.get("manual_pin") or {}
                if pin.get("lat") is not None:
                    anchor_fit.write_seed(
                        pin["lat"], pin["lon"],
                        first_fix_et=ns.get("anchored_since_et"),
                        note="Seed pin for the new anchoring. Waiting for swing data.",
                    )
                anchor_fit.reset_runtime()
                anchor_fit.reset_fit_state(ns.get("anchored_since_epoch"))
            except Exception:
                pass
        if actions or {k: v for k, v in ns.items() if k != "updated_et"} != {k: v for k, v in s.items() if k != "updated_et"}:
            write_state(ns)
        else:
            ns["updated_et"] = s.get("updated_et")
        return ns, actions


def public_status(boat=None):
    s, _ = tick(boat)
    rode = (s.get("certainty") or {}).get("rode_ft")
    return {
        "mode": s.get("mode") or "manual",
        "locked": bool(s.get("locked")),
        "manual_override": bool(s.get("manual_override")),
        "status_text": s.get("status_text"),
        "hold_reason": s.get("hold_reason"),
        "certainty": s.get("certainty") or {},
        "manual_pin": s.get("manual_pin"),
        "auto_pin": s.get("auto_pin"),
        "anchored_since_et": s.get("anchored_since_et"),
        "updated_et": s.get("updated_et"),
        "thresholds": {
            "arc_min_deg": ARC_MIN_DEG,
            "pm_max_ft": PM_MAX_FT,
            "manual_dist_max_ft": MANUAL_DIST_MAX_FT,
            "rode_ft": rode,
            "rode_gps_margin_ft": RODE_GPS_MARGIN_FT,
            "rode_max_ft": RODE_MAX_FT,
            "chain_reach_ft": CHAIN_REACH_FT,
        },
    }


def current_anchored_since():
    s = read_state()
    return _f(s.get("anchored_since_epoch")), s.get("anchored_since_et")
