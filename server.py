#!/usr/bin/env python3
"""Boat dashboard display-only iPhone home-screen web app (read-only).

Serves a one-column status page and /api/data (JSON) on port 8088.
Reads only the Pi's own logger files and the local Signal K REST API
(localhost:3000, GET only). It has no controls, accepts only GET/HEAD,
and never sends a command or writes any file outside its own stdout log.
Standard library only.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import csv, gzip, hmac, io, json, math, os, subprocess, sys, threading, time, urllib.request
from datetime import datetime, timezone, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cache_util
import power_ext
import power_breakdown  # Day/Night consumption breakdown, /api/power/breakdown (on demand, cached)
import enroll
import anchor_ext
import wm_history
import anchor_alarm
import anchor_mode
import wm_controls
import wm_fill
import power_ctl_ext  # Power tab owner buttons (the owner approved live, Dec 15, 2026 7:02 PM ET)
import gnss_ext  # read-only GNSS details, /api/gnss
import ais_state_ext  # AIS navigation.state for Anchor map motion trails
import drag_ext  # Fix 26: live swing circle, dynamic drag sector, wind box
import anchor_light_ext  # Home anchor light status, read-only
import neighbor_anchor_ext  # neighbor estimated anchors (anchormap routine), read-only
import nfl_cache_ext  # NoForeignLand info for the Anchor tab AIS list, read-only, /api/ais-nfl (the owner asked, Dec 22, 2026)
import refrig_rows  # shared parsed power-CSV rows for Refrigeration charts (Dec 19, 2026)
import fridge_span_ext  # Refrigeration chart spans 6h-7d, /api/fridge-span
import fridge_setting_ext  # Refrigeration tab duty-cycle badge + recorded thermostat setting (the owner approved go-live, Dec 16, 2026 4:01 AM ET)
import starlink_ext  # Starlink tab, read-only dish logger + router client log, /api/starlink (the owner approved go-live, Dec 16, 2026 4:24 AM ET)
import freezer_duty_ext  # Freezer + chest freezer duty cycle, read-only, /api/freezer-duty (Dec 16, 2026)
import refrig_trend_ext  # Frost & Efficiency trend + per-setting expected-temperature models, /api/refrig-trend (the owner approved, Dec 21, 2026 4:21 AM ET)
import freezer_setting_ext  # Freezer dial setting 0-7, recorded by hand (the owner asked, Dec 16, 2026 6:05 AM ET)
import music_ext  # Music tab: Fusion MS-RA210 stereo via Signal K entertainment paths (Dec 19, 2026)
import album_art_ext  # Music tab album art, cached iTunes Search covers, /api/music/art (the owner asked, Dec 21, 2026)
import player_ext  # Music tab Boat Player (Aux): YouTube Music, Internet Radio, Pandora on the Pi -> Fusion AUX IN (the owner asked, Dec 22, 2026)
import cameras_ext  # Cameras tab: Blink cameras, owner-only (Dec 19, 2026)
import polars_ext  # Polars tab, read-only baseline + recorded polar, /api/polars (the owner approved, Dec 21, 2026)
import attention_hist_ext  # Past alerts history + Grok usage, read-only (the owner approved, Dec 16, 2026 4:20/4:21 PM ET)
import alert_thresholds  # Owner-adjustable alert limits, state/alert_thresholds.json
import logbook_ext  # Owner logbook with stamped readings
import maintenance_ext  # Owner Maintenance tab: YachtWave replacement, state/maintenance.json
import visitors_ext  # Public Funnel visitor log + share/Wi-Fi QR codes, Owners tab (the owner asked, Dec 22, 2026)
try:
    import generator_ext  # Engines tab Generator card: panel photos + genbatt runtime (read-only)
except Exception:
    generator_ext = None

_PV_CACHE = {"t": 0.0, "v": None}


_SA_CACHE = {"t": 0.0, "v": None}


def _solar_current():
    # Stall fix, Dec 16, 2026: after the first read, serve the cached value and refresh it in the background.
    if _SA_CACHE["t"] and time.time() - _SA_CACHE["t"] >= 15:
        if not _SA_CACHE.get("busy"):
            _SA_CACHE["busy"] = True
            def _r():
                try:
                    _solar_current_fetch()
                finally:
                    _SA_CACHE["busy"] = False
            threading.Thread(target=_r, daemon=True).start()
        return _SA_CACHE["v"]
    return _solar_current_fetch()


def _solar_current_fetch():
    """MPPT battery-side current (electrical.solar.289.current), cached 15 s."""
    now_ = time.time()
    if now_ - _SA_CACHE["t"] < 15:
        return _SA_CACHE["v"]
    v = None
    try:
        j = sk_get("electrical/solar/289/current")
        v = fnum(j.get("value")) if isinstance(j, dict) else None
        if v is not None:
            v = round(v, 1)
    except Exception:
        v = None
    _SA_CACHE["t"] = now_
    _SA_CACHE["v"] = v
    return v


def _panel_voltage():
    # Stall fix, Dec 16, 2026: after the first read, serve the cached value and refresh it in the background.
    if _PV_CACHE["t"] and time.time() - _PV_CACHE["t"] >= 15:
        if not _PV_CACHE.get("busy"):
            _PV_CACHE["busy"] = True
            def _r():
                try:
                    _panel_voltage_fetch()
                finally:
                    _PV_CACHE["busy"] = False
            threading.Thread(target=_r, daemon=True).start()
        return _PV_CACHE["v"]
    return _panel_voltage_fetch()


def _panel_voltage_fetch():
    now_ = time.time()
    if now_ - _PV_CACHE["t"] < 15:
        return _PV_CACHE["v"]
    v = None
    try:
        j = sk_get("electrical/solar/289/panelVoltage")
        v = fnum(j.get("value")) if isinstance(j, dict) else None
        if v is not None:
            v = round(v, 2)
    except Exception:
        v = None
    _PV_CACHE["t"] = now_
    _PV_CACHE["v"] = v
    return v
try:  # Weather tab backend (PassageBot-owned); a broken weather_ext must not stop the server
    import weather_ext
    WEATHER_EXT_ERR = None
except Exception as _wx_ex:
    weather_ext = None
    WEATHER_EXT_ERR = type(_wx_ex).__name__ + ": " + str(_wx_ex)[:200]

H = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
_REPORTS_LOCK = threading.Lock()  # Reports tab link removal (Dec 20, 2026)
_REPORTS_SECTIONS = ("passages", "studies", "live_dashboards")
STATIC = os.path.join(BASE, "static")
PORT = int(os.environ.get("BOAT_APP_PORT") or _boat_config.get("BOAT_APP_PORT") or "8088")
ET = ZoneInfo("America/Nassau")
STALE_S = 600
SK = "http://localhost:3000/signalk/v1/api/vessels/self/"

# Anchor geometry, same as boat_common.py (refit_anchor.py)
FT_PER_DEG_LAT = 111320.0 * 3.280839895
ANT_FWD_FT, ANT_STBD_FT = 1.0, 5.0   # Garmin antenna is 5 ft to port and 1 ft aft of the bow roller
REFINED_ANCHOR = H + "/aquamap-relay/refined_anchor.json"   # read only; anchor.json is never read or touched
COMPASS = "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()


def fnum(x):
    try:
        if x is None or x == "":
            return None
        v = float(x)
        return None if math.isnan(v) else v
    except Exception:
        return None


def parse_ts(s):
    if s is None:
        return None
    s = str(s).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except Exception:
        return None


def iso(d):
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if d else None


def et_str(d):
    if d is None:
        return None
    return d.astimezone(ET).strftime("%-I:%M %p") + " ET"


def compass16(deg):
    if deg is None:
        return None
    return COMPASS[int((deg % 360) / 22.5 + 0.5) % 16]


def k_to_f(k):
    return (k - 273.15) * 9 / 5 + 32


def jload(p):
    with open(p) as f:
        return json.load(f)


def sk_get(path):
    req = urllib.request.Request(SK + path, method="GET")
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.load(r)


def skval(o, *keys):
    """Return (value, timestamp) for a Signal K leaf."""
    for k in keys:
        if not isinstance(o, dict):
            return None, None
        o = o.get(k)
    if isinstance(o, dict):
        return o.get("value"), parse_ts(o.get("timestamp"))
    return None, None


def utc_days(n=2):
    now = datetime.now(timezone.utc)
    return [(now - timedelta(days=k)).strftime("%Y-%m-%d") for k in range(n - 1, -1, -1)]


def tail_bytes(path, n):
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - n))
        data = f.read()
    lines = data.decode("utf-8", "replace").splitlines()
    if size > n and lines:
        lines = lines[1:]
    return lines


def read_header(path):
    with open(path, newline="") as f:
        return next(csv.reader(f), None)


def tail_csv(paths, nbytes):
    """Rows (dicts) from the tail of the given CSV files, oldest first."""
    out = []
    for p in paths:
        if not os.path.exists(p):
            continue
        hdr = read_header(p)
        if not hdr:
            continue
        for line in tail_bytes(p, nbytes):
            try:
                r = next(csv.reader([line]))
            except Exception:
                continue
            if not r or r[0] in ("utc", "time_utc"):
                continue
            out.append(dict(zip(hdr, r)))
    return out


def existing(fmt, n=2):
    return [fmt.format(d=d) for d in utc_days(n) if os.path.exists(fmt.format(d=d))]


def last_with(rows, col, tcol="time_utc"):
    for r in reversed(rows):
        v = fnum(r.get(col))
        if v is not None:
            return v, parse_ts(r.get(tcol) or r.get("utc"))
    return None, None


def circ_mean(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    s = sum(math.sin(math.radians(x)) for x in xs)
    c = sum(math.cos(math.radians(x)) for x in xs)
    return (math.degrees(math.atan2(s, c)) + 360) % 360


def item(value, t, **kw):
    d = {"value": value, "time_utc": iso(t), "as_of_et": et_str(t)}
    d.update(kw)
    return d


def arco_zeus(eng_running=None, eng_rpm=None):
    """Live ARCO Zeus regulator readings for the Power tab. Read-only Signal K GET."""
    now = datetime.now(timezone.utc)
    res = {"available": False, "engines_running": eng_running, "show": False}
    try:
        alt = sk_get("electrical/alternator")
    except Exception:
        alt = None
    if not isinstance(alt, dict):
        return res
    modes = {"bulk": "Bulk", "absorption": "Absorption", "float": "Float", "off": "Off"}
    any_fresh_running = False
    for key, idx in (("port", "0"), ("stbd", "1")):
        a = alt.get(idx)
        if not isinstance(a, dict):
            res[key] = None
            continue
        cur, t_cur = skval(a, "current")
        erpm, t_rpm = skval(a, "engineSpeed")
        fld, _ = skval(a, "fieldDrive")
        tk, _ = skval(a, "temperature")
        mode, _ = skval(a, "chargingMode")
        volts, _ = skval(a, "voltage")
        watts, _ = skval(a, "power")
        ts = [t for t in (t_cur, t_rpm) if t]
        t = max(ts) if ts else None
        age = (now - t).total_seconds() if t else None
        fresh = age is not None and age <= 120
        cur, erpm, fld, tk = fnum(cur), fnum(erpm), fnum(fld), fnum(tk)
        m = str(mode).strip().lower() if isinstance(mode, str) else None
        d = {
            "name": "Port" if key == "port" else "Starboard",
            "amps": None if (cur is None or not fresh) else round(cur, 1),
            "rpm": None if (erpm is None or not fresh) else int(round(erpm)),
            "duty_pct": None if (fld is None or not fresh) else int(round(fld * 100)),
            "temp_f": None if (tk is None or not fresh) else round(k_to_f(tk)),
            "mode": m if fresh else None,
            "mode_label": (modes.get(m, m[:1].upper() + m[1:]) if m else None) if fresh else None,
            "volts": None if (fnum(volts) is None or not fresh) else round(fnum(volts), 2),
            "watts": None if (fnum(watts) is None or not fresh) else round(fnum(watts)),
            "fresh": fresh,
            "age_s": None if age is None else round(age),
            "as_of_et": et_str(t),
        }
        if fresh and ((erpm or 0) > 300 or (m and m != "off")):
            any_fresh_running = True
        res[key] = d
        res["available"] = True
    rpm_running = any((fnum((eng_rpm or {}).get(k)) or 0) > 300 for k in ("port", "stbd"))
    res["show"] = bool(res["available"] and (eng_running is True or rpm_running or any_fresh_running))
    return res


# ---------------------------------------------------------------- collectors
def house_and_power():
    out = {}
    ps = {}
    try:
        ps = (jload(H + "/power/status.json") or {}).get("latest") or {}
    except Exception:
        ps = {}
    t_ps = parse_ts(ps.get("time_utc"))
    soc = fnum(ps.get("soc_pct")); bv = fnum(ps.get("batt_v")); ba = fnum(ps.get("batt_a"))
    solar = fnum(ps.get("solar_panel_w"))
    t_soc = t_v = t_a = t_sol = t_ps
    try:
        e = sk_get("electrical")
        v, t = skval(e, "batteries", "0", "capacity", "stateOfCharge")
        if fnum(v) is not None:
            soc, t_soc = fnum(v) * 100, t
        v, t = skval(e, "batteries", "0", "voltage")
        if fnum(v) is not None:
            bv, t_v = fnum(v), t
        v, t = skval(e, "batteries", "0", "current")
        if fnum(v) is not None:
            ba, t_a = fnum(v), t
        v, t = skval(e, "solar", "289", "panelPower")
        if fnum(v) is not None:
            solar, t_sol = fnum(v), t
        mode, t_m = skval(e, "chargers", "276", "mode")
        mnum, _ = skval(e, "chargers", "276", "modeNumber")
        out["_sk_quattro"] = (mode, fnum(mnum), t_m)
    except Exception as ex:
        out["_sk_err"] = type(ex).__name__
    state = None if ba is None else ("charging" if ba > 0.5 else ("discharging" if ba < -0.5 else "idle"))
    out["soc"] = item(None if soc is None else round(soc, 1), t_soc, unit="%")
    out["voltage"] = item(None if bv is None else round(bv, 2), t_v, unit="V")
    out["current"] = item(None if ba is None else round(ba, 1), t_a, unit="A", state=state)
    out["solar"] = item(None if solar is None else round(solar), t_sol, unit="W")
    # fuel
    fuel = fnum(ps.get("fuel_pct"))
    t_f = t_ps
    if fuel is not None and fnum(ps.get("fuel_age_s")) is not None:
        t_f = t_ps - timedelta(seconds=fnum(ps.get("fuel_age_s")))
    gal = None
    try:
        er = jload(H + "/engine-runs/current.json")
        gal = fnum(er.get("last_fuel_gal"))
    except Exception:
        pass
    out["fuel"] = item(fuel, t_f, unit="%", gallons=gal)
    # fridge temps from power logger (fallback for refrig status)
    out["_power_latest"] = ps
    out["_t_ps"] = t_ps
    return out


def inverter_and_generator(hp):
    out = {}
    label = None; t = None; mode_n = None
    try:
        ic = jload(H + "/inverter-ctl/status.json")
        smp = ic.get("sample") or {}
        mode_n = smp.get("mode")
        t = parse_ts(ic.get("time_et"))
        label = {3: "On", 4: "Off", 1: "Charger only", 2: "Inverter only"}.get(mode_n)
    except Exception:
        pass
    q = hp.get("_sk_quattro")
    if label is None and q:
        mode, mnum, t_m = q
        label = {3: "On", 4: "Off", 1: "Charger only", 2: "Inverter only"}.get(int(mnum) if mnum is not None else None)
        if label is None and isinstance(mode, str):
            label = mode.capitalize()
        t = t_m
    out["inverter"] = item(label, t, unit="")
    # generator: genbatt-health state (from Generator Start Batt voltage)
    g = None; tg = None; gv = None
    try:
        gs = jload(H + "/genbatt-health/state.json")
        st = str(gs.get("state") or "")
        tg = parse_ts(gs.get("reading_time_et")) or parse_ts(gs.get("updated_et"))
        gv = fnum(gs.get("voltage_v"))
        if st:
            # Dec 18, 2026: genbatt-health publishes the running state as "IN CHARGE (generator running)",
            # which does not start with "RUNNING"; accept both.
            su = st.upper()
            g = "Yes" if (su.startswith("RUNNING") or "GENERATOR RUNNING" in su) else "No"
    except Exception:
        pass
    if g is None:
        ps = hp.get("_power_latest") or {}
        gv = fnum(ps.get("generator_start_v"))
        if gv is not None:
            g = "Yes" if gv >= 13.3 else "No"
            tg = hp.get("_t_ps")
    # Dec 18, 2026: Venus AC source "genset" (AC Input 2) means the generator is supplying the boat.
    # Shore power (AC Input 1, "grid") never marks the generator as running.
    try:
        src_name, t_src = skval(sk_get("electrical/venus/acSource"))
        if str(src_name or "").strip().lower() in ("genset", "generator"):
            g = "Yes"
            tg = tg or t_src
    except Exception:
        pass
    out["generator"] = item(g, tg, unit="", start_batt_v=gv,
                            note="from generator start battery voltage and Venus AC source")
    return out


_baro_win_cache = {"t": 0, "data": None}


def baro_window_trends(p_now, t_p):
    """barometer trend over 3, 24 and 48 h (periods from the Aquatech barometer guide),
    computed like the existing 3 h trend: p_now minus the median pressure within 15 min of (t_p - window). Cached 60 s."""
    if p_now is None or t_p is None:
        return {}
    c = _baro_win_cache
    if c["data"] is not None and time.time() - c["t"] < 60 and c.get("tp") == t_p:
        return c["data"]
    rows = []
    try:
        for p in existing(H + "/wx/{d}.csv", 4):
            with open(p, newline="") as fh:
                for r in csv.DictReader(fh):
                    t = parse_ts(r.get("time_utc"))
                    v = fnum(r.get("pressure"))
                    if t and v is not None:
                        rows.append((t, v))
    except Exception:
        pass
    rows.sort(key=lambda x: x[0])
    out = {}
    for h in (3, 24, 48):
        target = t_p - timedelta(hours=h)
        xs = sorted(v for t, v in rows if abs((t - target).total_seconds()) <= 900)
        rec = {"hours": h, "covered": False, "trend": None, "change_inhg": None}
        if xs:
            p_then = xs[len(xs) // 2]
            ch = (p_now - p_then) / 3386.389
            rec.update(covered=True, change_inhg=round(ch, 2),
                       trend="steady" if abs(ch) < 0.03 else ("rising" if ch > 0 else "falling"))
        elif rows:
            rec["history_hours"] = round((t_p - rows[0][0]).total_seconds() / 3600, 1)
        out[str(h)] = rec
    c.update(t=time.time(), data=out, tp=t_p)
    return out


def wind_and_baro():
    out = {}
    # helm log tail (~ last 12 min at ~1 Hz)
    helm = []
    try:
        files = existing(H + "/helm-log/{d}.csv")
        helm = tail_csv(files[-1:], 400000)
        if len(helm) < 300 and len(files) > 1:
            helm = tail_csv(files[:1], 400000) + helm
    except Exception:
        helm = []
    now = datetime.now(timezone.utc)
    recent = []
    for r in helm:
        t = parse_ts(r.get("utc"))
        if t and (now - t).total_seconds() <= 600:
            recent.append((t, r))
    aws = [fnum(r.get("aws_kn")) for _, r in recent]
    aws = [x for x in aws if x is not None]
    tws = [fnum(r.get("tws_kn")) for _, r in recent]
    tws = [x for x in tws if x is not None]
    twd = [fnum(r.get("twd_deg")) for _, r in recent]
    t_w = recent[-1][0] if recent else None
    speed = sum(tws) / len(tws) if tws else None
    gust = None
    direction = circ_mean(twd)
    src = "helm log, 10 min average"
    # reef 1-min true wind (average and peak) as fallback / gust
    reef = []
    try:
        reef = tail_csv([H + "/reef/wind-1min.csv"], 6000)
    except Exception:
        pass
    rrec = []
    for r in reef:
        t = parse_ts(r.get("utc"))
        if t and (now - t).total_seconds() <= 660:
            rrec.append((t, r))
    if speed is None and rrec:
        xs = [fnum(r.get("tws_avg_kn")) for _, r in rrec]
        xs = [x for x in xs if x is not None]
        if xs:
            speed = sum(xs) / len(xs)
            src = "reef wind log, 10 min average"
            t_w = rrec[-1][0]
    if rrec:
        pk = [fnum(r.get("tws_max_kn")) for _, r in rrec]
        pk = [x for x in pk if x is not None]
        if pk:
            gust = max(pk)
    if gust is None and aws:
        gust = max(aws)
    if direction is None:
        try:
            lt = (jload(H + "/wx/status.json") or {}).get("latest") or {}
            if fnum(lt.get("tw_dir")) is not None:
                direction = math.degrees(fnum(lt["tw_dir"])) % 360
        except Exception:
            pass
    out["wind"] = item(None if speed is None else round(speed, 1), t_w, unit="kn",
                       gust_kn=None if gust is None else round(gust, 1),
                       dir_deg=None if direction is None else round(direction),
                       dir_compass=compass16(direction),
                       apparent_kn=None if not aws else round(sum(aws) / len(aws), 1),
                       source=src)
    # barometer: wx log pressure (Pa), 3 h trend
    wx = []
    try:
        wx = tail_csv(existing(H + "/wx/{d}.csv"), 60000)
    except Exception:
        pass
    p_now, t_p = last_with(wx, "pressure")
    trend = None; change = None
    if p_now is not None and t_p is not None:
        target = t_p - timedelta(hours=3)
        xs = []
        for r in wx:
            t = parse_ts(r.get("time_utc"))
            v = fnum(r.get("pressure"))
            if t and v is not None and abs((t - target).total_seconds()) <= 900:
                xs.append(v)
        if xs:
            xs.sort()
            p_then = xs[len(xs) // 2]
            change = (p_now - p_then) / 3386.389
            trend = "steady" if abs(change) < 0.03 else ("rising" if change > 0 else "falling")
    out["baro"] = item(None if p_now is None else round(p_now / 3386.389, 2), t_p, unit="inHg",
                       trend_3h=trend, change_3h_inhg=None if change is None else round(change, 2))
    try:
        out["baro"]["windows"] = baro_window_trends(p_now, t_p)
    except Exception:
        pass
    # depth and anchor from helm (Garmin position, pos_src N2K-can0.3)
    dep, t_d = None, None
    fix = None
    for r in reversed(helm):
        if dep is None and fnum(r.get("depth_bk_ft")) is not None:
            dep, t_d = fnum(r.get("depth_bk_ft")), parse_ts(r.get("utc"))
        if fix is None and fnum(r.get("lat")) is not None and fnum(r.get("lon")) is not None \
                and (not r.get("pos_src") or r.get("pos_src") == "N2K-can0.3"):
            fix = r
        if dep is not None and fix is not None:
            break
    out["depth"] = item(None if dep is None else round(dep, 1), t_d, unit="ft", note="below transducer")
    anc = None
    try:
        j = jload(REFINED_ANCHOR)
        a = j.get("refined_anchor", j)
        anc = dict(lat=float(a["lat"]), lon=float(a["lon"]), ddm=a.get("ddm"), updated=a.get("updated_iso"),
                   pm_ft=a.get("pm_ft"), name=a.get("name"),
                   radius_ft=fnum(a.get("radius_ft")), rode_ft=fnum(a.get("rode_ft")),
                   p99_ft=fnum(a.get("reach_p99_ft")))
    except Exception:
        anc = None
    dist = brg = None; t_fix = None; d_ant = None
    if fix is not None and anc is not None:
        lat, lon = fnum(fix.get("lat")), fnum(fix.get("lon"))
        hdg = fnum(fix.get("hdg_true_deg"))
        t_fix = parse_ts(fix.get("utc"))
        k = FT_PER_DEG_LAT
        n = (lat - anc["lat"]) * k
        e = (lon - anc["lon"]) * k * math.cos(math.radians(anc["lat"]))
        d_ant = math.hypot(n, e)
        if hdg is not None:
            th = math.radians(hdg)
            nr = n + ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
            er = e + ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
            dist = math.hypot(nr, er)
            brg = (math.degrees(math.atan2(er, nr)) + 360) % 360
        else:
            dist = d_ant
    out["anchor"] = item(None if dist is None else round(dist), t_fix, unit="ft",
                         bearing_deg=None if brg is None else round(brg), bearing_compass=compass16(brg),
                         antenna_ft=None if d_ant is None else round(d_ant),
                         anchor_fix=anc.get("ddm") if anc else None,
                         anchor_name=anc.get("name") if anc else None,
                         anchor_refit_et=et_str(parse_ts(anc.get("updated"))) if anc else None,
                         anchor_refit_day=parse_ts(anc.get("updated")).astimezone(ET).strftime("%b %-d") if anc and parse_ts(anc.get("updated")) else None,
                         swing_radius_ft=anc.get("radius_ft") if anc else None,
                         swing_p99_ft=anc.get("p99_ft") if anc else None,
                         point="bow roller" if brg is not None else "antenna")
    return out


def temps(hp):
    out = {}
    ps = hp.get("_power_latest") or {}
    t_ps = hp.get("_t_ps")
    boxes = {}
    t_r = None
    try:
        rs = jload("/var/lib/refrig-alerts/status.json")
        t_r = parse_ts(rs.get("updated_utc"))
        for k in ("fridge", "freezer", "chest"):
            b = (rs.get("boxes") or {}).get(k) or {}
            v = fnum(b.get("value_F"))
            if v is not None:
                age = fnum(b.get("pi_age_s")) or 0
                boxes[k] = (v, t_r - timedelta(seconds=age) if t_r else None)
    except Exception:
        pass
    for k, col, agecol in (("fridge", "fridge_f", "fridge_age_s"), ("freezer", "freezer_f", "freezer_age_s"),
                           ("chest", "chest_f", "chest_age_s")):
        if k not in boxes and fnum(ps.get(col)) is not None:
            age = fnum(ps.get(agecol)) or 0
            boxes[k] = (fnum(ps.get(col)), t_ps - timedelta(seconds=age) if t_ps else None)
    for k, name in (("fridge", "fridge"), ("freezer", "freezer"), ("chest", "chest")):
        v, t = boxes.get(k, (None, None))
        out[name] = item(None if v is None else round(v, 1), t, unit="°F")
    # outside air: outside Ruuvi log
    v, t = None, None
    try:
        rows = tail_csv(existing(H + "/wx/outside-{d}.csv"), 3000)
        kk, t = last_with(rows, "temp_k")
        if kk is not None:
            v = k_to_f(kk)
    except Exception:
        pass
    out["outside"] = item(None if v is None else round(v, 1), t, unit="°F")
    # outside humidity from the outside Ruuvi (environment.outside.humidity, ratio); dew point calculated
    try:
        env = sk_get("environment/outside") or {}
        hv, ht = skval(env, "humidity")
        hv = fnum(hv)
        if hv is not None and 0 < hv <= 1.0 and v is not None:
            tc = (v - 32) * 5 / 9
            g = math.log(hv) + 17.625 * tc / (243.04 + tc)
            dp_f = (243.04 * g / (17.625 - g)) * 9 / 5 + 32
            out["outside_humidity"] = item(round(hv * 100), ht, unit="%", source="environment.outside.humidity (outside Ruuvi)")
            out["dew_point"] = item(round(dp_f, 1), ht, unit="°F", calculated=True)
    except Exception:
        pass
    v, t = None, None
    rows = []
    try:
        rows = tail_csv([H + "/seatemp/seatemp.csv"], 170000)  # AT-304: ~25 h (was 3000 bytes ~ 50 min)
        v, t = last_with(rows, "water_temp_F", "utc")
    except Exception:
        pass
    out["sea"] = item(None if v is None else round(v, 1), t, unit="°F")
    # AT-304 (Dec 24, 2026): Home tab Sea temperature card, last 24 h from the same seatemp log
    # (15 min averages for the sparkline, plus the 24 h low / high and the value 24 h ago for the trend).
    try:
        out["sea"].update(_sea_24h(rows if isinstance(rows, list) else []))
    except Exception:
        pass
    try:
        out.update(_cabin_now())
    except Exception:
        pass
    return out


_SEA24_CACHE = {"t": 0.0, "data": None}


# AT-304 (Dec 24, 2026): cabin (Inside 4-in-1 RuuviTag) temperature and humidity for the Home Sea and cabin card.
_CABIN_CACHE = {"t": 0.0, "data": None}


def _cabin_now():
    if _CABIN_CACHE["data"] is not None and time.time() - _CABIN_CACHE["t"] < 20:
        return _CABIN_CACHE["data"]
    tv, hv, tt, ht = None, None, None, None
    try:
        j = sk_get("environment/ruuvi/inside") or {}
        tv, tt = skval(j, "temperature")
        hv, ht = skval(j, "relativeHumidity")
        tv, hv = fnum(tv), fnum(hv)
    except Exception:
        pass
    temp = item(None if tv is None else round(k_to_f(tv), 1), tt,
                unit="\u00b0F", source="environment.ruuvi.inside.temperature (Inside RuuviTag)")
    hum = item(None if hv is None or not (0 < hv <= 1.0) else round(hv * 100), ht,
               unit="%", source="environment.ruuvi.inside.relativeHumidity (Inside RuuviTag)")
    dew = None
    if tv is not None and hv is not None and 0 < hv <= 1.0:
        tc = tv - 273.15
        g = math.log(hv) + 17.625 * tc / (243.04 + tc)
        dew = round((243.04 * g / (17.625 - g)) * 9 / 5 + 32, 1)
    hum["dew_point_f"] = dew
    res = {"cabin": temp, "cabin_humidity": hum}
    _CABIN_CACHE["t"] = time.time()
    _CABIN_CACHE["data"] = res
    return res


def _sea_24h(rows):
    now_s = time.time()
    if _SEA24_CACHE["data"] is not None and now_s - _SEA24_CACHE["t"] < 120:
        return _SEA24_CACHE["data"]
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=24)
    pts = []
    for r in rows:
        tt = parse_ts(r.get("utc"))
        vv = fnum(r.get("water_temp_F"))
        if tt is None or vv is None or tt < start - timedelta(minutes=15) or not (30 < vv < 110):
            continue
        pts.append((tt, vv))
    pts.sort(key=lambda p: p[0])
    win = [p for p in pts if p[0] >= start]
    res = {"hist_24h": [], "low_24h": None, "high_24h": None, "low_24h_et": None, "high_24h_et": None,
           "ago_24h": None, "change_24h": None, "hist_start_utc": iso(start), "hist_end_utc": iso(end)}
    if win:
        lo = min(win, key=lambda p: p[1]); hi = max(win, key=lambda p: p[1])
        res["low_24h"], res["low_24h_et"] = round(lo[1], 1), et_str(lo[0])
        res["high_24h"], res["high_24h_et"] = round(hi[1], 1), et_str(hi[0])
        res["hist_24h"] = [b[1] for b in _bucket(win, start, end, 15)]
        before = [p for p in pts if p[0] < start]
        ref = before[-1] if before else (win[0] if win[0][0] <= start + timedelta(minutes=30) else None)
        if ref is not None:
            res["ago_24h"] = round(ref[1], 1)
            res["change_24h"] = round(win[-1][1] - ref[1], 1)
    _SEA24_CACHE["t"] = now_s
    _SEA24_CACHE["data"] = res
    return res


def water_days_left(g):
    """Days of fresh water left = current gallons / the fresh water tracker's 7-day average daily use
    (~/water-tracker-pi/water-summary.json, avg_daily_use_7d_away_gal), rounded down to whole days.
    Read-only. Returns None fields when the figure or level is missing."""
    import math
    try:
        t = jload(H + "/water-tracker-pi/water-summary.json")
        use = fnum(t.get("avg_daily_use_7d_away_gal"))
        if g is None or use is None or use <= 0:
            return {"days_left": None, "use_gpd": use, "use_as_of": t.get("updated")}
        return {"days_left": int(math.floor(g / use)), "use_gpd": use, "use_as_of": t.get("updated")}
    except Exception:
        return {"days_left": None, "use_gpd": None, "use_as_of": None}


def water():
    try:
        w = jload(H + "/water/status.json")
        lt = w.get("latest") or {}
        g = fnum(lt.get("gallons")); r = fnum(lt.get("level_ratio"))
        t = parse_ts(lt.get("time_utc"))
        return {"fresh_water": item(None if g is None else round(g, 1), t, unit="gal",
                                    pct=None if r is None else round(r * 100), **water_days_left(g))}
    except Exception:
        return {"fresh_water": item(None, None, unit="gal")}


def watermaker():
    st = None; t = None; prod = None; boost = None
    try:
        w = sk_get("watermaker/spectra")
        st, t = skval(w, "state")
        prod, _ = skval(w, "productWaterFlowrate")
        boost, _ = skval(w, "boostPressure")
    except Exception:
        pass
    plan = {}
    try:
        plan = jload(H + "/wm-control/plan.json")
    except Exception:
        pass
    if st is None:
        st = plan.get("spectra_state")
    prod = fnum(prod); boost = fnum(boost)
    producing = (boost or 0) > 5 and (prod or 0) > 0
    running = producing or (isinstance(st, str) and st.lower() not in ("idle", "off", ""))
    gph = None
    if producing and prod is not None:
        gph = round(prod * 264.172 * 3600, 1)
    label = "Running" if running else ("Idle" if st is not None else None)
    return {"watermaker": item(label, t, unit="", spectra_state=st, producing=producing,
                               gph_approx=gph)}


def start_batteries(hp):
    out = {}
    try:
        sbs = jload(H + "/sbs-reader/latest.json")
        dev = sbs.get("devices") or {}
        for nm, key in (("Port Start Batt", "port"), ("Starboard Start Batt", "stbd"), ("Generator Start Batt", "generator")):
            d = dev.get(nm) or {}
            v = fnum(d.get("voltage_v"))
            t = parse_ts(d.get("timestamp_et"))
            out[key] = item(None if v is None else round(v, 2), t, unit="V")
    except Exception:
        ps = hp.get("_power_latest") or {}
        for col, key in (("port_start_v", "port"), ("stbd_start_v", "stbd"), ("generator_start_v", "generator")):
            v = fnum(ps.get(col))
            out[key] = item(None if v is None else round(v, 2), hp.get("_t_ps"), unit="V")
    return {"start_batteries": out}


# ---------------------------------------------------------------- sparklines (24 h, cached 5 min)
_spark_cache = {"t": 0, "data": None}
_spark_lock = threading.Lock()


def _bucket(points, start, end, minutes=15):
    """Average points into fixed buckets; returns list of [iso, value|None]."""
    step = minutes * 60
    n = int((end - start).total_seconds() // step) + 1
    sums = [0.0] * n; cnt = [0] * n
    for t, v in points:
        i = int((t - start).total_seconds() // step)
        if 0 <= i < n and v is not None:
            sums[i] += v; cnt[i] += 1
    return [[iso(start + timedelta(seconds=i * step)), (round(sums[i] / cnt[i], 2) if cnt[i] else None)] for i in range(n)]


_RM = {"mtime": 0.0, "data": None}


def _refrig_models():
    """state/refrig_model.json (written by refrig_trend.py), parsed once per change. {} when missing."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "refrig_model.json")
    try:
        m = os.stat(p).st_mtime
    except OSError:
        return {}
    if _RM["data"] is None or m != _RM["mtime"]:
        try:
            d = json.load(open(p))
            for k in ("fridge", "freezer", "chest"):
                u = d.get(k)
                if isinstance(u, dict):
                    u["_hist"] = sorted((parse_ts(t), v) for t, v in (u.get("history") or []) if parse_ts(t) is not None)
            _RM["data"] = d
            _RM["mtime"] = m
        except Exception:
            return _RM["data"] or {}
    return _RM["data"]


def _expected_notes():
    m = _refrig_models() or {}
    return {k: ((m.get(k) or {}).get("current") or {}).get("note", "") for k in ("fridge", "freezer", "chest")}


def _expected_lines(cab, start, end, minutes=15):
    """Expected fridge/freezer temperature from the approved cabin baseline (refrig-baseline, Nov 22, 2026):
    fridge  = -0.66  + 0.509 * cabin EWMA (tau 8 h)
    freezer = -23.77 + 0.694 * cabin EWMA (tau 3 h)
    Cabin = Inside RuuviTag (inside_f, age <= 15 min). EWMA updated on each sample with its real time step.
    Gap handling matches the conditions card (conditions_card.py ewma_cabin, same as the
    Node-RED engine): the EWMA is carried across cabin gaps of up to 2 h (e.g. the Dec 18 35 min BMS cutoff) and the
    line is held at its last value across the gap; only a gap over 2 h restarts the EWMA, and after a restart the
    line stays blank for one tau. Output on the same grid as the chart buckets.
    Dec 21, 2026 (the owner approved, 4:21 AM ET): setting-aware. When state/refrig_model.json exists (refrig_trend.py), each
    point uses the model fitted on clean hours at the setting in force at that time (fridge step / freezer dial):
    box = a + b * cabin EWMA. A setting without 24 clean hours yet has no model, so no dashed line is drawn there
    (e.g. a new freezer dial reads "expected: learning Dial 2" until it has a day of settled data). Without the model
    file the original fixed baseline above is used."""
    import math
    cab = sorted(cab)
    step = minutes * 60
    n = int((end - start).total_seconds() // step) + 1
    grid = [start + timedelta(seconds=i * step) for i in range(n)]
    GAP = 2 * 3600
    out = {}
    models = _refrig_models()
    for key, a, b, tau_h in (("fridge", -0.66, 0.509, 8.0), ("freezer", -23.77, 0.694, 3.0)):
        mdl = models.get(key) if models else None
        if mdl:
            tau_h = float(mdl.get("tau_h") or tau_h)
            hist = mdl.get("_hist") or []
            bys = mdl.get("by_setting") or {}
        tau = tau_h * 3600
        s_ = None; last_t = None; valid_from = None
        vals = []
        gi = 0

        def coef(g):
            if not mdl:
                return a, b
            v = None
            for ht, hv in hist:
                if ht <= g:
                    v = hv
                else:
                    break
            m = bys.get(str(v)) if v is not None else None
            return (m["a"], m["b"]) if m else (None, None)

        def emit(g):
            ok = (s_ is not None and last_t is not None and (g - last_t).total_seconds() <= GAP
                  and valid_from is not None and g >= valid_from)
            if not ok:
                return [iso(g), None]
            ca, cb = coef(g)
            return [iso(g), round(ca + cb * s_, 2) if ca is not None else None]

        for t, v in cab:
            while gi < n and grid[gi] <= t:
                vals.append(emit(grid[gi]))
                gi += 1
            if s_ is None or last_t is None or (t - last_t).total_seconds() > GAP:
                s_ = v; valid_from = t + timedelta(seconds=tau)
            else:
                dt = (t - last_t).total_seconds()
                s_ += (v - s_) * (1 - math.exp(-dt / tau))
            last_t = t
        while gi < n:
            vals.append(emit(grid[gi]))
            gi += 1
        out[key] = vals
    return out["fridge"], out["freezer"]


_expected_lines.notes = _expected_notes   # fridge_span_ext adds expected_notes ("expected: learning Dial 2") to each span


def sparklines():
    with _spark_lock:
        if _spark_cache["data"] is not None and time.time() - _spark_cache["t"] < 300:
            return _spark_cache["data"]
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=24)
    soc, fridge, freezer, chest, wind = [], [], [], [], []
    cab = []  # Inside RuuviTag cabin temperature, for the expected-temperature lines (read 4 days back to warm up the EWMA)
    cabrh = []  # AT-304 (Dec 24, 2026): Inside RuuviTag humidity, last 24 h, for the Home Sea and cabin Humidity graph
    try:
        for p in existing(H + "/power/{d}.csv", 5):
            hdr, rows, err = refrig_rows.read(p)   # shared parsed-row cache (Dec 19, 2026), same csv.reader rows
            if not hdr:
                if err is not None:
                    raise err
                continue
            ix = {c: hdr.index(c) for c in ("time_utc", "soc_pct", "fridge_f", "freezer_f", "chest_f", "inside_f", "inside_age_s") if c in hdr}
            if True:
                for k, r in enumerate(rows):
                    if k % 6:          # ~30 s sampling is plenty for 15 min buckets
                        continue
                    t = parse_ts(r[ix["time_utc"]]) if len(r) > ix["time_utc"] else None
                    if t is None:
                        continue
                    if "inside_f" in ix and len(r) > ix["inside_f"] and t >= start - timedelta(days=3):
                        cv = fnum(r[ix["inside_f"]])
                        age = fnum(r[ix["inside_age_s"]]) if "inside_age_s" in ix and len(r) > ix["inside_age_s"] else None
                        if cv is not None and (age is None or age <= 900) and 40 < cv < 120:
                            cab.append((t, cv))
                    if t < start:
                        continue
                    if "soc_pct" in ix and len(r) > ix["soc_pct"]:
                        soc.append((t, fnum(r[ix["soc_pct"]])))
                    if "fridge_f" in ix and len(r) > ix["fridge_f"]:
                        fridge.append((t, fnum(r[ix["fridge_f"]])))
                    if "freezer_f" in ix and len(r) > ix["freezer_f"]:
                        freezer.append((t, fnum(r[ix["freezer_f"]])))
                    if "chest_f" in ix and len(r) > ix["chest_f"]:
                        chest.append((t, fnum(r[ix["chest_f"]])))
            if err is not None:
                raise err
    except Exception:
        pass
    # AT-304 (Dec 24, 2026): Inside humidity 24 h for the Home Sea and cabin Humidity graph. Read straight from the
    # power log (refrig_rows keeps only the Refrigeration columns, which do not include inside_rh_pct).
    try:
        for p in existing(H + "/power/{d}.csv", 2):
            with open(p, newline="") as f:
                for k, r in enumerate(csv.DictReader(f)):
                    if k % 6:
                        continue
                    t = parse_ts(r.get("time_utc"))
                    if t is None or t < start:
                        continue
                    rv = fnum(r.get("inside_rh_pct"))
                    rage = fnum(r.get("inside_age_s"))
                    if rv is not None and (rage is None or rage <= 900) and 0 < rv <= 100:
                        cabrh.append((t, rv))
    except Exception:
        pass
    try:
        with open(H + "/reef/wind-1min.csv", newline="") as f:
            for r in csv.DictReader(f):
                t = parse_ts(r.get("utc"))
                if t and t >= start:
                    wind.append((t, fnum(r.get("tws_avg_kn"))))
    except Exception:
        pass
    data = {"start_utc": iso(start), "end_utc": iso(end), "bucket_min": 15,
            "soc_pct": _bucket(soc, start, end),
            "fridge_f": _bucket(fridge, start, end),
            "freezer_f": _bucket(freezer, start, end),
            "chest_f": _bucket(chest, start, end),
            "wind_true_kn": _bucket(wind, start, end)}
    # Dec 21, 2026: shared Outside / Inside ambient strip on the Refrigeration tab (same grid as the unit charts)
    try:
        data["inside_f"] = _bucket([p for p in cab if p[0] >= start], start, end)
        data["inside_rh_pct"] = _bucket(cabrh, start, end)
        data["outside_f"] = _bucket(fridge_span_ext.outside_points(start, end), start, end)
    except Exception:
        data["inside_f"] = []
        data["outside_f"] = []
    try:
        data["expected_notes"] = _expected_notes()
    except Exception:
        pass
    try:
        ef, ez = _expected_lines(cab, start, end)
        data["fridge_expected_f"] = ef
        data["freezer_expected_f"] = ez
    except Exception:
        data["fridge_expected_f"] = []
        data["freezer_expected_f"] = []
    with _spark_lock:
        _spark_cache["t"] = time.time()
        _spark_cache["data"] = data
    return data


# ---------------------------------------------------------------- wind history (24 h of 5-min buckets, cached 60 s)
_wind_cache = {"t": 0, "data": None}
_wind_lock = threading.Lock()
WIND_STEP = 300
WIND_N = 24 * 12


def wind_history():
    """Last 24 h in 5-minute buckets, aligned to the clock.
    Speed and gust from ~/reef/wind-1min.csv (tws_avg_kn, tws_max_kn);
    direction from ~/wx/YYYY-MM-DD.csv tw_dir (radians, true)."""
    with _wind_lock:
        if _wind_cache["data"] is not None and time.time() - _wind_cache["t"] < 60:
            return _wind_cache["data"]
    now = datetime.now(timezone.utc)
    end = datetime.fromtimestamp((int(now.timestamp()) // WIND_STEP + 1) * WIND_STEP, timezone.utc)
    start = end - timedelta(seconds=WIND_STEP * WIND_N)
    ssum = [0.0] * WIND_N; scnt = [0] * WIND_N
    gust = [None] * WIND_N
    ds = [0.0] * WIND_N; dc = [0.0] * WIND_N; dcnt = [0] * WIND_N

    def idx(t):
        if t is None:
            return None
        i = int((t - start).total_seconds() // WIND_STEP)
        return i if 0 <= i < WIND_N else None

    try:
        with open(H + "/reef/wind-1min.csv", newline="") as fh:
            for r in csv.DictReader(fh):
                i = idx(parse_ts(r.get("utc")))
                if i is None:
                    continue
                v = fnum(r.get("tws_avg_kn"))
                if v is not None:
                    ssum[i] += v; scnt[i] += 1
                g = fnum(r.get("tws_max_kn"))
                if g is not None and (gust[i] is None or g > gust[i]):
                    gust[i] = g
    except Exception:
        pass
    try:
        for p in existing(H + "/wx/{d}.csv", 3):
            with open(p, newline="") as fh:
                for r in csv.DictReader(fh):
                    i = idx(parse_ts(r.get("time_utc")))
                    if i is None:
                        continue
                    a = fnum(r.get("tw_dir"))
                    if a is None:
                        continue
                    ds[i] += math.sin(a); dc[i] += math.cos(a); dcnt[i] += 1
    except Exception:
        pass
    # 1-minute true wind speed trace over the same window (full resolution)
    m_n = WIND_N * 5
    minute = [None] * m_n
    try:
        with open(H + "/reef/wind-1min.csv", newline="") as fh:
            for r in csv.DictReader(fh):
                t = parse_ts(r.get("utc"))
                if t is None:
                    continue
                j = int((t - start).total_seconds() // 60)
                if 0 <= j < m_n:
                    v = fnum(r.get("tws_avg_kn"))
                    if v is not None:
                        minute[j] = round(v, 1)
    except Exception:
        pass
    avg, gst, dirs = [], [], []
    for i in range(WIND_N):
        avg.append(round(ssum[i] / scnt[i], 1) if scnt[i] else None)
        gst.append(round(gust[i], 1) if gust[i] is not None else None)
        if dcnt[i]:
            dirs.append(round((math.degrees(math.atan2(ds[i], dc[i])) + 360) % 360))
        else:
            dirs.append(None)
    dmin = [None] * m_n
    try:
        for p in existing(H + "/wx/{d}.csv", 3):
            with open(p, newline="") as fh:
                for r in csv.DictReader(fh):
                    t = parse_ts(r.get("time_utc"))
                    if t is None:
                        continue
                    j = int((t - start).total_seconds() // 60)
                    a = fnum(r.get("tw_dir"))
                    if 0 <= j < m_n and a is not None:
                        dmin[j] = round(math.degrees(a) % 360)
    except Exception:
        pass
    data = {"generated_utc": iso(now), "start_utc": iso(start), "end_utc": iso(end),
            "step_min": 5, "n": WIND_N,
            "t0": int(start.timestamp()),
            "avg_kn": avg, "gust_kn": gst, "dir_deg": dirs,
            "m1_kn": minute, "d1_deg": dmin,
            "speed_source": "reef wind log, 1 min true wind",
            "dir_source": "weather log, 1 min true wind direction"}
    with _wind_lock:
        _wind_cache["t"] = time.time()
        _wind_cache["data"] = data
    return data


# ---------------------------------------------------------------- anchor track (24 h, cached 5 min)
_track_cache = {"t": 0, "data": None}


def anchor_track():
    """Bow-roller positions (north ft, east ft from the refined anchor) over the last 24 h,
    Garmin fixes only (pos_src N2K-can0.3), about one per minute. Read only."""
    if _track_cache["data"] is not None and time.time() - _track_cache["t"] < 300:
        return _track_cache["data"]
    try:
        j = jload(REFINED_ANCHOR)
        a = j.get("refined_anchor", j)
        alat, alon = float(a["lat"]), float(a["lon"])
    except Exception:
        return None
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=24)
    k = FT_PER_DEG_LAT
    pts = []
    last_min = None
    for p in existing(H + "/helm-log/{d}.csv", 2):
        try:
            hdr = read_header(p)
            ix = {c: hdr.index(c) for c in ("utc", "lat", "lon", "hdg_true_deg", "pos_src") if c in hdr}
            with open(p, newline="") as f:
                rd = csv.reader(f)
                next(rd, None)
                for n, r in enumerate(rd):
                    if n % 10 or len(r) <= max(ix.values()):
                        continue
                    t = parse_ts(r[ix["utc"]])
                    if t is None or t < start:
                        continue
                    if "pos_src" in ix and r[ix["pos_src"]] and r[ix["pos_src"]] != "N2K-can0.3":
                        continue
                    lat, lon = fnum(r[ix["lat"]]), fnum(r[ix["lon"]])
                    if lat is None or lon is None:
                        continue
                    minute = int(t.timestamp() // 60)
                    if minute == last_min:
                        continue
                    last_min = minute
                    nn = (lat - alat) * k
                    ee = (lon - alon) * k * math.cos(math.radians(alat))
                    hdg = fnum(r[ix["hdg_true_deg"]]) if "hdg_true_deg" in ix else None
                    if hdg is not None:
                        th = math.radians(hdg)
                        nn += ANT_FWD_FT * math.cos(th) - ANT_STBD_FT * math.sin(th)
                        ee += ANT_FWD_FT * math.sin(th) + ANT_STBD_FT * math.cos(th)
                    pts.append([round(nn, 1), round(ee, 1)])
        except Exception:
            continue
    data = {"hours": 24, "points": pts[-1500:]}
    _track_cache["t"] = time.time()
    _track_cache["data"] = data
    return data


# ---------------------------------------------------------------- navigation, mode, shore power, AIS
DRAFT_FT = 4.5   # depth_bk_ft is depth below the keel; water depth = depth_bk_ft + 4.5 ft (report convention)


def _helm_tail():
    helm = []
    try:
        files = existing(H + "/helm-log/{d}.csv")
        helm = tail_csv(files[-1:], 600000)
        if len(helm) < 600 and len(files) > 1:
            helm = tail_csv(files[:1], 600000) + helm
    except Exception:
        helm = []
    return helm


def navigation_and_mode(d):
    out = {}
    helm = _helm_tail()
    now = datetime.now(timezone.utc)

    def last(col):
        for r in reversed(helm):
            v = fnum(r.get(col))
            if v is not None:
                return v, parse_ts(r.get("utc"))
        return None, None

    sog, t_sog = last("sog_kn")
    cog, t_cog = last("cog_true_deg")
    hdg, t_hdg = last("hdg_true_deg")
    # SOG sustained: median over the last 5 minutes
    sogs = []
    for r in helm:
        t = parse_ts(r.get("utc"))
        v = fnum(r.get("sog_kn"))
        if t and v is not None and (now - t).total_seconds() <= 300:
            sogs.append(v)
    sogs.sort()
    sog_med5 = sogs[len(sogs) // 2] if sogs else None
    out["nav"] = {"sog_kn": None if sog is None else round(sog, 1),
                  "sog_median_5min_kn": None if sog_med5 is None else round(sog_med5, 2),
                  "cog_deg": None if cog is None else round(cog),
                  "cog_compass": compass16(cog),
                  "heading_deg": None if hdg is None else round(hdg),
                  "heading_compass": compass16(hdg),
                  "time_utc": iso(t_sog or t_hdg), "as_of_et": et_str(t_sog or t_hdg)}
    t_n = t_sog or t_hdg
    out["nav"]["stale"] = t_n is None or (now - t_n).total_seconds() > STALE_S

    # depth below keel and water depth
    dbk, t_dbk = last("depth_bk_ft")
    dx, t_dx = last("depth_xdcr_ft")
    out["depth_under_keel"] = item(None if dbk is None else round(dbk, 1), t_dbk, unit="ft")
    water = None
    if dbk is not None:
        water = dbk + DRAFT_FT
    out["depth_water"] = item(None if water is None else round(water, 1), t_dbk, unit="ft",
                              note="depth under the keel + 4.5 ft draft")

    # apparent wind (10 min average speed, latest angle)
    aws, awa = [], None
    t_aw = None
    for r in helm:
        t = parse_ts(r.get("utc"))
        if t and (now - t).total_seconds() <= 600:
            v = fnum(r.get("aws_kn"))
            if v is not None:
                aws.append(v)
            a = fnum(r.get("awa_deg"))
            if a is not None:
                awa = a
                t_aw = t
    aw_speed = sum(aws) / len(aws) if aws else None
    side = None
    if awa is not None:
        side = "starboard" if awa > 0 else ("port" if awa < 0 else "")
    out["apparent_wind"] = item(None if aw_speed is None else round(aw_speed, 1), t_aw, unit="kn",
                                angle_deg=None if awa is None else round(abs(awa)), side=side)

    # engines and alternators
    eng_running = None; t_eng = None; rpm = {}
    try:
        es = jload(H + "/engine/status.json")
        eng_running = es.get("running")
        t_eng = parse_ts(es.get("updated"))
        for k in ("port", "stbd"):
            rpm[k] = fnum((es.get(k) or {}).get("rpm"))
    except Exception:
        pass
    ps = {}
    try:
        ps = (jload(H + "/power/status.json") or {}).get("latest") or {}
    except Exception:
        pass
    t_ps = parse_ts(ps.get("time_utc"))
    ap, as_ = fnum(ps.get("alt_port_a")), fnum(ps.get("alt_stbd_a"))
    out["engines"] = item(None if eng_running is None else ("Running" if eng_running else "Off"), t_eng, unit="",
                          port_rpm=rpm.get("port"), stbd_rpm=rpm.get("stbd"))
    out["alternators"] = item(None if (ap is None and as_ is None) else round((ap or 0) + (as_ or 0), 1), t_ps, unit="A",
                              port_a=ap, stbd_a=as_)

    # ARCO Zeus alternator regulators (the owner, Dec 19, 2026 3:12 PM ET: Amps, RPM, Duty, Alternator temp per alternator
    # on the Power tab while the engines run). Live from Signal K electrical/alternator (Venus VE.Can):
    # 0 = physical Port Alternator, 1 = physical STBD Alternator. current = that alternator's own output amps.
    out["arco_zeus"] = arco_zeus(eng_running, rpm)

    # shore power / AC input (Quattro)
    ac = {"present": None}
    try:
        inv = sk_get("electrical/inverters/276")
        v, t_ac = skval(inv, "acin", "voltage")
        c, _ = skval(inv, "acin", "current")
        f, _ = skval(inv, "acin", "frequency")
        lim, _ = skval(inv, "acin", "currentLimit")
        av, _ = skval(inv, "acState", "acIn1Available")
        v2, _ = skval(inv, "acin2", "voltage")
        present = (fnum(v) or 0) > 50 or (fnum(av) or 0) > 0 or (fnum(v2) or 0) > 50
        if not present and (fnum(ps.get("ac0_a_v")) or 0) > 50:
            present = True
        # AC source: Venus reports which Quattro input is active (electrical/venus/acSource:
        # "genset" = AC Input 2 generator, "grid"/"shore" = AC Input 1 shore power; acSourceNumber 2/1).
        # Dec 18, 2026: replaces the generator-start-battery check, which missed "IN CHARGE (generator running)".
        src_name = None; src_num = None
        try:
            src_name, _ = skval(sk_get("electrical/venus/acSource"))
            src_num, _ = skval(sk_get("electrical/venus/acSourceNumber"))
        except Exception:
            pass
        sn = str(src_name or "").strip().lower()
        n = fnum(src_num)
        if sn in ("genset", "generator") or (not sn and n == 2):
            source = "generator"
        elif sn in ("grid", "shore", "shore power", "shorepower") or (not sn and n == 1):
            source = "shore"
        elif present and (fnum(av) or 0) <= 0 and (fnum(v2) or 0) > 50 and (fnum(lim) or 0) == 36:
            source = "generator"  # fallback: AC In 1 not available, AC In 2 live, 36 A generator limit
        elif present:
            source = "shore"
        else:
            source = None
        ac = {"present": bool(present),
              "voltage_v": None if fnum(v) is None else round(fnum(v)),
              "current_a": None if fnum(c) is None else round(fnum(c), 1),
              "frequency_hz": None if fnum(f) is None else round(fnum(f), 1),
              "current_limit_a": fnum(lim),
              "ac_source": src_name, "ac_source_number": n, "source": source,
              "shore": bool(present) and source == "shore",
              "from_generator": bool(present) and source == "generator",
              "time_utc": iso(t_ac), "as_of_et": et_str(t_ac)}
        ac["stale"] = t_ac is None or (now - t_ac).total_seconds() > STALE_S
    except Exception:
        pass
    try:
        ch = sk_get("electrical/chargers/276")
        cm, _ = skval(ch, "chargingMode")
        ac["quattro_charge_state"] = cm
    except Exception:
        ac["quattro_charge_state"] = ps.get("quattro_charge_state")
    ph = []
    for key, nm in (("phoenix_port_a", "port"), ("phoenix_stbd_a", "starboard")):
        x = fnum(ps.get(key))
        if x is not None:
            ph.append(nm + " " + str(round(x, 1)) + " A")
    ac["phoenix"] = ", ".join(ph) if ph else None
    for key in ("phoenix_port_a", "phoenix_stbd_a", "quattro_dc_a"):
        x = fnum(ps.get(key))
        ac[key] = None if x is None else round(x, 1)
    out["ac_input"] = ac

    # mode detection
    anchor = d.get("anchor") or {}
    anchor_active = anchor.get("anchor_fix") is not None
    reasons = []
    mode = None
    if (sog_med5 is not None and sog_med5 > 1.5) or eng_running is True:
        mode = "underway"
        if sog_med5 is not None and sog_med5 > 1.5:
            reasons.append("SOG above 1.5 kn over the last 5 min")
        if eng_running is True:
            reasons.append("an engine is running")
    elif ac.get("shore"):
        mode = "dock"
        reasons.append("AC input present and generator not running")
    elif anchor_active:
        mode = "anchor"
        reasons.append("stationary with a refined anchor fix")
    else:
        mode = "dock"
        reasons.append("stationary with no active anchor fix")
    out["mode"] = {"detected": mode, "reasons": reasons, "sog_median_5min_kn": out["nav"]["sog_median_5min_kn"],
                   "engines_running": eng_running, "shore_power": ac.get("shore"), "anchor_fix_active": anchor_active}
    return out


def nearest_ais():
    """Nearest AIS target from the Pi AIS log (latest row per MMSI in the last 10 min)."""
    now = datetime.now(timezone.utc)
    latest = {}
    for p in existing(H + "/ais-log/{d}.csv", 2)[-1:]:
        for line in tail_bytes(p, 400000):
            pass
        hdr = read_header(p)
        if not hdr:
            continue
        for line in tail_bytes(p, 600000):
            try:
                r = next(csv.reader([line]))
            except Exception:
                continue
            if not r or r[0] == "utc":
                continue
            row = dict(zip(hdr, r))
            t = parse_ts(row.get("utc"))
            if t is None or (now - t).total_seconds() > 600:
                continue
            m = row.get("mmsi")
            if m:
                latest[m] = row
    best = None
    for m, row in latest.items():
        rng = fnum(row.get("range_nm"))
        if rng is None:
            continue
        if best is None or rng < best[0]:
            best = (rng, row)
    if not best:
        return {"value": None}
    rng, row = best
    t = parse_ts(row.get("utc"))
    brg = fnum(row.get("bearing_true_deg"))
    return item((row.get("name") or "").strip() or ("MMSI " + row.get("mmsi", "")), t, unit="",
                range_nm=round(rng, 2), bearing_deg=None if brg is None else round(brg),
                bearing_compass=compass16(brg),
                cpa_nm=None if fnum(row.get("cpa_nm")) is None else round(fnum(row.get("cpa_nm")), 2),
                tcpa_min=None if fnum(row.get("tcpa_min")) is None else round(fnum(row.get("tcpa_min"))),
                target_sog_kn=fnum(row.get("sog_kn")))


def build():
    now = datetime.now(timezone.utc)
    d = {}
    errors = {}

    def run(name, fn, *a):
        try:
            return fn(*a)
        except Exception as e:
            errors[name] = type(e).__name__ + ": " + str(e)[:120]
            return {}

    hp = run("power", house_and_power)
    d.update({k: v for k, v in hp.items() if not k.startswith("_")})
    d.update(run("inv", inverter_and_generator, hp))
    d.update(run("wind", wind_and_baro))
    d.update(run("temps", temps, hp))
    d.update(run("water", water))
    d.update(run("wm", watermaker))
    d.update(run("starts", start_batteries, hp))
    if generator_ext is not None:
        d.update(run("gencard", generator_ext.api_item, now))
    sparks = run("sparks", sparklines)
    track = run("track", anchor_track)
    nav = run("nav", navigation_and_mode, d)
    d.update({k: v for k, v in nav.items() if isinstance(v, dict)})
    d["ais_nearest"] = run("ais", nearest_ais)
    try:
        d["alert_limits"] = alert_thresholds.display_limits()
    except Exception:
        d["alert_limits"] = {"fridge_f": 55.0, "freezer_f": 42.0, "chest_f": 25.0}
    # stale flags
    def mark(o):
        if not isinstance(o, dict) or "time_utc" not in o:
            return
        t = parse_ts(o.get("time_utc"))
        o["age_s"] = None if t is None else int((now - t).total_seconds())
        o["stale"] = (o["value"] is None) or t is None or o["age_s"] > STALE_S
    for k, v in d.items():
        if k in ("mode", "ac_input", "nav"):
            continue
        if k == "start_batteries":
            for vv in v.values():
                mark(vv)
        else:
            mark(v)
    return {"app": "Boat dashboard", "generated_utc": iso(now),
            "generated_et": now.astimezone(ET).strftime("%a %b %-d, %-I:%M:%S %p") + " ET",
            "stale_after_s": STALE_S, "data": d, "sparklines": sparks, "anchor_track": track, "errors": errors}


_cache = {"t": 0, "body": None}
_cache_lock = threading.Lock()


def api_body():
    # serve the last body while the warm thread (or another request) is rebuilding it (hang fix, Dec 16, 2026)
    if _cache["body"] is not None and (time.time() - _cache["t"] <= 10 or _cache_lock.locked()):
        return _cache["body"]
    with _cache_lock:
        if _cache["body"] is None or time.time() - _cache["t"] > 10:
            _cache["body"] = json.dumps(build(), separators=(",", ":")).encode()
            _cache["t"] = time.time()
        return _cache["body"]


# ---------------------------------------------------------------- 24 h barometer and outside air (10-min buckets, cached 5 min)
_env_cache = {"t": 0, "data": None}
_env_lock = threading.Lock()


def env_history():
    with _env_lock:
        if _env_cache["data"] is not None and time.time() - _env_cache["t"] < 300:
            return _env_cache["data"]
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=48)   # AT-219: 48 h so the Home barometer pill can show 3 / 24 / 48 h (Outside air still draws the last 24 h)
    baro, air, dew = [], [], []
    baro_t = []
    try:
        for p in existing(H + "/wx/{d}.csv", 3):
            with open(p, newline="") as fh:
                for r in csv.DictReader(fh):
                    t = parse_ts(r.get("time_utc"))
                    v = fnum(r.get("pressure"))
                    if t and t >= start and v is not None:
                        baro.append((t, v / 3386.389))
                        baro_t.append(t)
    except Exception:
        pass
    try:
        for p in existing(H + "/wx/outside-{d}.csv", 3):
            with open(p, newline="") as fh:
                for r in csv.DictReader(fh):
                    t = parse_ts(r.get("time_utc"))
                    v = fnum(r.get("temp_k"))
                    if t and t >= start and v is not None:
                        air.append((t, k_to_f(v)))
                        rh = fnum(r.get("rh_ratio"))
                        if rh is not None and 0 < rh <= 1.0:
                            tc = v - 273.15
                            g = math.log(rh) + 17.625 * tc / (243.04 + tc)
                            dew.append((t, (243.04 * g / (17.625 - g)) * 9 / 5 + 32))
    except Exception:
        pass
    def series(pts, digits):
        # _bucket rounds to 2 decimals, which made the baro trace step; bucket here at full precision
        step = 600
        n = int((end - start).total_seconds() // step) + 1
        sums = [0.0] * n; cnt = [0] * n
        for t, v in pts:
            i = int((t - start).total_seconds() // step)
            if 0 <= i < n and v is not None:
                sums[i] += v; cnt[i] += 1
        return [None if not cnt[i] else round(sums[i] / cnt[i], digits) for i in range(n)]
    # smooth the baro trace only: centered 10 min moving average of the raw samples
    baro.sort(key=lambda x: x[0])
    sm, j0, j1 = [], 0, 0
    for i, (t, v) in enumerate(baro):
        while baro[j0][0] < t - timedelta(minutes=5):
            j0 += 1
        j1 = max(j1, i)
        while j1 + 1 < len(baro) and baro[j1 + 1][0] <= t + timedelta(minutes=5):
            j1 += 1
        win = [x[1] for x in baro[j0:j1 + 1]]
        sm.append((t, sum(win) / len(win)))
    baro = sm
    data = {"start_utc": iso(start), "t0": int(start.timestamp()), "step_min": 10,
            "baro_inhg": series(baro, 4), "air_f": series(air, 1), "dew_f": series(dew, 1), "baro_smoothing": "centered 10 min moving average"}
    with _env_lock:
        _env_cache["t"] = time.time()
        _env_cache["data"] = data
    return data


# ---------------------------------------------------------------- tides (precomputed on the box, copied to data/tides.json)
def tides():
    try:
        d = jload(os.path.join(BASE, "data", "tides.json"))
    except Exception:
        d = None
    if not d:
        return {"available": False, "reason": "No tide predictions file on the boat computer."}
    d["available"] = True
    return d


# ---------------------------------------------------------------- watermaker detail (read only: plan.json, state.json, Signal K GET)
def _et_short(dt_):
    return dt_.astimezone(ET).strftime("%-I:%M %p") + " ET" if dt_ else None


def watermaker_detail():
    now = datetime.now(timezone.utc)
    plan = jload(H + "/wm-control/plan.json") or {}
    st = jload(H + "/wm-control/state.json") or {}
    cfg = jload(H + "/wm-control/config.json") or {}
    mode = st.get("mode") or plan.get("mode")
    run = st.get("run") or {}
    active = mode in ("starting", "running", "crew_run") and bool(run)
    out = {"active": active, "mode": mode, "status": plan.get("status"), "reason": plan.get("reason")}
    # flush countdown
    ft = plan.get("flush_time_iso")
    out["flush_time_iso"] = ft
    out["flush_time_et"] = plan.get("flush_time_et")
    out["flush_uncertain"] = bool(plan.get("flush_time_uncertain"))
    lr = st.get("last_run") or plan.get("last_run") or {}
    if lr:
        summ = lr.get("summary") or {}
        mins = fnum(lr.get("minutes"))
        out["last_run"] = {
            "start_et": lr.get("start_et"), "end_et": lr.get("end_et"),
            "minutes": mins,
            "made_gal": fnum(lr.get("made_gal")),
            "avg_gph": fnum(summ.get("avg_gph_tank")),
            "avg_gph_spectra": fnum(summ.get("avg_gph_spectra")),
            "ppm_end": fnum(lr.get("ppm_end")),
            "stop_reason": lr.get("stop_reason"),
            "started_by": lr.get("started_by"),
            "tank_start_gal": fnum(lr.get("tank_start_gal")), "tank_end_gal": fnum(lr.get("tank_end_gal")),
        }
        # Last run shows Average PPM, same per-run average (and single-value fallback) as the history table.
        try:
            for hr in (wm_history.history().get("runs") or []):
                if hr.get("end_et") == lr.get("end_et") or hr.get("start_et") == lr.get("start_et"):
                    out["last_run"]["ppm_avg"] = fnum(hr.get("ppm_avg"))
                    out["last_run"]["ppm_avg_src"] = hr.get("ppm_avg_src")
                    out["last_run"]["ppm_avg_n"] = hr.get("ppm_avg_n")
                    # Dec 20, 2026: Last run gallons/average = Spectra reported production, same figures as the Watermaker runs table.
                    out["last_run"]["spectra_gal"] = fnum(hr.get("spectra_gal"))
                    out["last_run"]["spectra_gph"] = fnum(hr.get("spectra_gph"))
                    break
        except Exception:
            pass
    if not active:
        return out
    mon = run.get("mon") or {}
    cap = fnum(cfg.get("tank_capacity_gal")) or 140.0
    full_pct = fnum(cfg.get("tank_full_pct")) or 99.5
    extra_min = fnum(cfg.get("full_extra_min"))
    if extra_min is None:
        extra_min = 60
    sk = {}
    try:
        sk = sk_get("watermaker/spectra") or {}
    except Exception:
        sk = {}
    def sv(k):
        v, t = skval(sk, k)
        return fnum(v), t
    prod, t_sk = sv("productWaterFlowrate")
    boost, _ = sv("boostPressure")
    feed, _ = sv("feedWaterPressure")
    ppm, _ = sv("productWaterSalinity")
    tempk, _ = sv("feedWaterTemperature")
    volts, _ = sv("batteryVoltage")
    state, _ = skval(sk, "state")
    gph = round(prod / 3.785411784, 2) if prod is not None else None   # plugin reports L/h; same as the controller
    # tank
    tank_pct = tank_gal = None; t_tank = None
    try:
        lt = (jload(H + "/water/status.json") or {}).get("latest") or {}
        r = fnum(lt.get("level_ratio"))
        tank_pct = None if r is None else r * 100
        tank_gal = fnum(lt.get("gallons"))
        t_tank = parse_ts(lt.get("time_utc"))
    except Exception:
        pass
    if tank_gal is None and tank_pct is not None:
        tank_gal = tank_pct * cap / 100
    start = parse_ts(run.get("start") or run.get("put_time"))
    elapsed_min = (now - start).total_seconds() / 60 if start else None
    ts_pct = fnum(run.get("tank_start_pct"))
    made = None
    if tank_pct is not None and ts_pct is not None:
        made = (tank_pct - ts_pct) / 100 * cap
    # rate: tank-based average since start when meaningful, else Spectra gph (same idea as the 5-min check)
    # current rate: Spectra reported gph (live); tank average since start only if Spectra gph is missing
    rate = None; rate_src = None
    if gph and gph > 0.5:
        rate = gph; rate_src = "Spectra gph"
    elif made is not None and elapsed_min and elapsed_min > 15 and made > 0:
        rate = made / (elapsed_min / 60); rate_src = "tank average since start"
    full_est = None
    if run.get("full_at"):
        full_est = parse_ts(run.get("full_at"))
    elif tank_pct is not None and rate and rate > 0.5:
        full_est = now + timedelta(hours=max(0.0, (full_pct - tank_pct) / 100 * cap / rate))
    cands = []
    if full_est:
        cands.append((full_est + timedelta(minutes=extra_min), "tank full + %d min" % extra_min))
    # caps: hard stop and max hours (today's run override if it is for today)
    today = now.astimezone(ET).date()
    ovr = cfg.get("run_override") or {}
    use_ovr = str(ovr.get("date")) == today.isoformat()
    hs = ovr.get("hard_stop") if use_ovr and ovr.get("hard_stop") else cfg.get("hard_stop")
    mh = ovr.get("max_hours") if use_ovr and ovr.get("max_hours") else cfg.get("max_hours")
    if hs and run.get("started_by") != "crew":
        try:
            hh, mm = [int(x) for x in str(hs).split(":")]
            hst = datetime.combine(today, datetime.min.time(), ET).replace(hour=hh, minute=mm)
            cands.append((hst, "hard stop"))
        except Exception:
            pass
    if mh and start:
        cands.append((start + timedelta(hours=float(mh)), "max hours"))
    end_est = why = None
    if cands:
        end_est, why = min(cands, key=lambda x: x[0])
    # Spectra amp draw estimate: DC load now minus median DC load before the start (controller method)
    draw = None; dc_now = None
    try:
        dcp, _ = skval(sk_get("electrical/venus/dcPower") or {})
        bank_v, _ = skval(sk_get("electrical/batteries/0") or {}, "voltage")
        dcp = fnum(dcp); bank_v = fnum(bank_v)
        if dcp is not None and bank_v:
            dc_now = dcp / bank_v
    except Exception:
        pass
    pre = fnum(mon.get("pre_load_a"))
    if dc_now is not None and pre is not None:
        draw = dc_now - pre
    started_by = run.get("started_by")
    out["run"] = {
        "started_by": started_by,
        "mode_label": "crew-started" if started_by == "crew" else ("scheduled" if started_by == "controller" else (started_by or "unknown")),
        "start_et": _et_short(start),
        "elapsed_min": None if elapsed_min is None else round(elapsed_min),
        "gph": None if gph is None else round(gph, 1),
        "boost_psi": None if boost is None else round(boost / 6894.757),
        "feed_psi": None if feed is None else round(feed / 6894.757),
        "ppm": None if ppm is None else round(ppm),
        "water_f": None if tempk is None else round(tempk * 9 / 5 - 459.67, 1),
        "spectra_v": volts,
        "state": state,
        "state_detail": mon.get("state_last"),
        # False-stall fix (Dec 20, 2026): live Spectra state, and whether Boat dashboard already sent the stop,
        # so the app does not call the normal post-stop shutdown / freshwater flush a stall.
        "spectra_state": state,
        "stop_sent": bool(run.get("stop_puts")),
        "nonprod_since": run.get("nonprod_since"),
        "tank_pct": None if tank_pct is None else round(tank_pct, 1),
        "tank_gal": None if tank_gal is None else round(tank_gal, 1),
        "made_gal": None if made is None else round(made, 1),
        "spectra_gal": None if fnum(mon.get("spectra_gal")) is None else round(fnum(mon.get("spectra_gal")), 1),
        "rate_gph": None if rate is None else round(rate, 1),
        "rate_source": rate_src,
        "full_est_et": _et_short(full_est),
        "end_est_et": _et_short(end_est),
        "end_est_iso": end_est.isoformat() if end_est else None,
        "end_est_why": why,
        "draw_a": None if draw is None else round(draw, 1),
        "as_of_et": _et_short(t_sk) if t_sk else None,
    }
    return out


TYPES = {".html": "text/html; charset=utf-8", ".json": "application/manifest+json", ".png": "image/png",
         ".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
ROUTES = {"/": "index.html", "/index.html": "index.html", "/manifest.json": "manifest.json",
          "/apple-touch-icon.png": "apple-touch-icon.png", "/icon-180.png": "apple-touch-icon.png",
          "/icon-512.png": "icon-512.png", "/icon-192.png": "icon-192.png", "/favicon.ico": "apple-touch-icon.png",
          "/logo.png": "logo.png", "/static/logo.png": "logo.png",
          "/qr.js": "qr.js", "/static/qr.js": "qr.js",
          "/static/engine-hours.json": "engine-hours.json", "/static/engine-oil.json": "engine-oil.json"}



# ---------------------------------------------------------------- enrollment / owner access
def _enroll_page(tok):
    ok = enroll.invite_valid(tok)
    msg = "" if ok else "<p class='err'>This enrollment link has expired or was already used. Ask an owner for a new one.</p>"
    form = "" if not ok else """
<form id="ef"><label>Name this phone<input id="nm" maxlength="40" placeholder="e.g. the owner iPhone" autocomplete="off"></label>
<button type="submit">Enroll this phone</button><p id="em" class="err"></p></form>
<script>
document.getElementById('ef').onsubmit = function (e) {
  e.preventDefault();
  var t = new URLSearchParams(location.search).get('t') || '';
  fetch('/api/enroll', {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({t: t, name: document.getElementById('nm').value})}).then(function (r) { return r.json().then(function (j) { return [r.ok, j]; }); })
    .then(function (x) { if (x[0]) location.href = '/?welcome=1'; else document.getElementById('em').textContent = x[1].error || 'Could not enroll'; })
    .catch(function () { document.getElementById('em').textContent = 'Could not reach the boat computer'; });
};
</script>"""
    html = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Enroll · Boat dashboard</title><style>
body{margin:0;background:#fbfaf7;color:#2c3338;font-family:Lato,-apple-system,Helvetica,Arial,sans-serif;padding:28px 18px}
.card{max-width:420px;margin:0 auto;background:#fff;border:1px solid #e4dfd6;border-radius:14px;padding:20px}
h1{font-size:20px;color:#1b4a62;margin:0 0 8px}label{display:block;font-size:13px;color:#4a545c}
input{display:block;width:100%;box-sizing:border-box;font-size:18px;padding:10px;margin-top:6px;border:1px solid #c5c0b8;border-radius:8px}
button{margin-top:14px;width:100%;font-size:17px;padding:11px;border:0;border-radius:10px;background:#1b4a62;color:#fff;font-weight:700}
.err{color:#b5532f}</style></head><body><div class="card"><h1>Boat dashboard · Enroll this phone</h1>
<p>Give this phone a name so the owner can recognise it. It starts as a guest (read-only).</p>""" + msg + form + "</div></body></html>"
    import html as _esc_html
    return html.replace("Boat dashboard", _esc_html.escape(_boat_config.get("BOAT_NAME"))).encode()



# ---- fridge compressor duty badge (E2, same computation as the conditions card), SWR + disk snapshot ----
_DUTY_PY = os.path.expanduser("~/frost-venv/bin/python")
_DUTY_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fridge_duty.py")


def _compute_fridge_duty():
    try:
        out = subprocess.run([_DUTY_PY, _DUTY_SCRIPT], capture_output=True, timeout=90)
        d = json.loads(out.stdout.decode() or "{}")
        if not isinstance(d, dict) or "line1" not in d:
            raise ValueError("bad duty output")
        return d
    except Exception:
        return {"available": False, "line1": "Compressor runs: unavailable"}


_DUTY_CACHE = cache_util.SwrCache(
    ttl_s=600,
    refresh_s=480,
    compute_fn=_compute_fridge_duty,
    name="fridge_duty",
    snapshot_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "fridge_duty_cache.json"),
    valid_fn=lambda d: isinstance(d, dict) and bool(d.get("available")),
    serialize=True,
)


def fridge_duty_cached():
    return _DUTY_CACHE.get()


# ---- SWR caches for wind, env, weather, anchor-alarm, player-status, and static files ----
_STATIC_CACHE = cache_util.StaticFileCache()
_WIND_SWR = cache_util.SwrCache(60, lambda: wind_history(), name="wind", serialize=True)
_ENV_SWR = cache_util.SwrCache(300, lambda: env_history(), name="env", serialize=True)
_ALARM_SWR = cache_util.SwrCache(3, lambda: anchor_alarm.public_status(), name="anchor_alarm", serialize=True)
_PLAYER_SWR = cache_util.SwrCache(2, lambda: player_ext.status(), name="player_status", serialize=True)


def _weather_compute():
    if weather_ext is None:
        return {"ok": False, "available": False, "error": "Weather backend failed to load: " + str(WEATHER_EXT_ERR)}
    try:
        return weather_ext.weather_payload()
    except Exception as ex:
        return {"ok": False, "available": False, "error": "Weather backend error: " + type(ex).__name__}


_WEATHER_SWR = cache_util.SwrCache(15, _weather_compute, name="weather", serialize=True)

class _EnrollMixin:
    def _cookie(self, name):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def _json(self, code, obj, cookies=None):
        body = json.dumps(obj, separators=(",", ":"), default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        gz = code == 200 and _gz_wanted(self, body, "application/json")
        if gz:
            body = gzip.compress(body, 6)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _session(self):
        return enroll.session(self.client_address[0], self._cookie(enroll.COOKIE),
                              funnel=enroll.is_funnel(self.headers))

    def end_headers(self):
        # Public Funnel pages: ask search engines not to index/follow/archive (AT-303, Dec 24, 2026).
        try:
            if not getattr(self, "_boat_robots_hdr", False) and enroll.is_funnel(self.headers):
                self._boat_robots_hdr = True
                self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
        except Exception:
            pass
        super().end_headers()

    def _funnel_bot_block(self):
        # Public Tailscale Funnel only (never LAN / localhost / private tailnet): refuse automated
        # bots/scanners by User-Agent with a short plain 403 before serving anything (AT-303, Dec 24, 2026).
        # Link-preview fetchers (iMessage, WhatsApp, Slack, ...) may still fetch pages, but not /api/*.
        # /robots.txt is always served so well-behaved crawlers can read "Disallow: /".
        try:
            if not enroll.is_funnel(self.headers):
                return False
            path = self.path.split("?", 1)[0]
            if path == "/robots.txt":
                return False
            if not visitors_ext.funnel_block_bot(self.headers, path):
                return False
        except Exception:
            return False
        try:
            visitors_ext.note_blocked(self)
        except Exception:
            pass
        body = b"Forbidden\n"
        self.send_response(403)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        return True

    def _funnel_gate(self):
        # Public Tailscale Funnel visitors: read-only. Block every non-GET/HEAD request and the
        # enrollment / owner-device pages and APIs. Returns True if the request was answered.
        if not enroll.is_funnel(self.headers):
            return False
        path = self.path.split("?", 1)[0].rstrip("/").lower() or "/"
        if self.command not in ("GET", "HEAD"):
            self._json(403, {"error": "read-only public view"})
            return True
        # Cameras tab (Blink) is owner-only: refuse public Funnel visitors even on GET (Dec 19, 2026).
        if path == "/api/cameras" or path.startswith("/api/cameras/"):
            self._json(403, {"error": "owners only"})
            return True
        if path == "/api/alert-thresholds" or path.startswith("/api/alert-thresholds/") \
                or path == "/api/logbook" or path.startswith("/api/logbook/") \
                or path == "/api/maintenance" or path.startswith("/api/maintenance/"):
            self._json(403, {"error": "owners only"})
            return True
        if path == "/enroll" or path.startswith("/enroll/") or path.startswith("/api/enroll") \
                or path == "/api/owner" or path.startswith("/api/owner/") or path.startswith("/api/pin"):
            self._json(403, {"error": "read-only public view"})
            return True
        return False

    def _csrf_ok(self):
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if origin:
            from urllib.parse import urlparse
            if (urlparse(origin).netloc or "").lower() != host:
                return False
        else:
            ref = self.headers.get("Referer")
            if not ref:
                return False
            from urllib.parse import urlparse
            if (urlparse(ref).netloc or "").lower() != host:
                return False
        c = self._cookie("boat_csrf")
        h = self.headers.get("X-Boat-CSRF")
        return bool(c and h and hmac.compare_digest(c, h))

    def do_POST(self):
        _note_client_request(self.path)
        if self._funnel_bot_block():
            return
        if self._funnel_gate():
            try:  # drain a small body so the client can read the 403
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= 10000:
                    self.rfile.read(n)
            except Exception:
                pass
            return
        path = self.path.split("?", 1)[0]
        try:
            n = int(self.headers.get("Content-Length") or 0)
            max_body = 1600000 if path.startswith("/api/maintenance") else 10000
            if n > max_body:
                return self._json(413, {"error": "too large"})
            raw = self.rfile.read(n) if n else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except Exception:
                body = {}
            if path == "/api/enroll":
                # the one-time invite token is the authorization; still require same origin
                host = (self.headers.get("Host") or "").lower()
                origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
                from urllib.parse import urlparse
                if (urlparse(origin).netloc or "").lower() != host:
                    return self._json(403, {"error": "bad origin"})
                try:
                    tok, dev = enroll.enroll(body.get("t"), body.get("name"))
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                ck = "%s=%s; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax" % (enroll.COOKIE, tok)
                return self._json(200, {"ok": True, "name": dev["name"]}, [ck])
            if path.startswith("/api/owner/"):
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s = self._session()
                if s["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                try:
                    if path == "/api/owner/invite":
                        tok, ttl = enroll.new_invite()
                        host = self.headers.get("Host") or "boat-pi.local:8088"
                        return self._json(200, {"url": "http://%s/enroll?t=%s" % (host, tok), "expires_s": ttl})
                    if path == "/api/owner/tier":
                        enroll.set_tier(body.get("id"), body.get("tier"))
                        return self._json(200, enroll.list_devices())
                    if path == "/api/owner/revoke":
                        enroll.revoke(body.get("id"))
                        return self._json(200, enroll.list_devices())
                    if path == "/api/owner/pin":
                        enroll.set_pin(body.get("pin"), body.get("current"), first_ok=s["tailscale"])
                        return self._json(200, {"ok": True})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                return self._json(404, {"error": "not found"})
            if path.startswith("/api/wm-control/") and path.rsplit("/", 1)[1] not in ("fill", "stop", "auto_fill"):
                # Flush is gone for everyone (Dec 15, 2026): any other action is not found.
                return self._json(404, {"error": "not found"})
            if path == "/api/wm-control/auto_fill":
                # Auto Fill toggle (the owner approved, Dec 15, 2026 5:13 PM ET). Owner tier + CSRF.
                if not self._csrf_ok():
                    wm_controls._log("rejected %s: request check failed (%s)" % (path, self.client_address[0]))
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    wm_controls._log("rejected %s from guest (%s)" % (path, s_["via"]))
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = wm_fill.handle_auto_fill(body if isinstance(body, dict) else {}, who_)
                return self._json(code_, out_)
            if path.startswith("/api/wm-control/"):
                # Owner watermaker controls (the owner approved live, Dec 15, 2026 4:57 PM ET). Owner tier + CSRF.
                if not self._csrf_ok():
                    wm_controls._log("rejected %s: request check failed (%s)" % (path, self.client_address[0]))
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    wm_controls._log("rejected %s from guest (%s)" % (path, s_["via"]))
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = wm_controls.handle(path.rsplit("/", 1)[1], body if isinstance(body, dict) else {}, who_)
                return self._json(code_, out_)
            if path.startswith("/api/power-ctl/"):
                # Owner power buttons (the owner approved live, Dec 15, 2026 7:02 PM ET). Owner tier + CSRF, logged.
                if not self._csrf_ok():
                    power_ctl_ext._log("rejected %s: request check failed (%s)" % (path, self.client_address[0]))
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    power_ctl_ext._log("rejected %s from guest (%s)" % (path, s_["via"]))
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = power_ctl_ext.handle(path.rsplit("/", 1)[1], body if isinstance(body, dict) else {}, who_)
                return self._json(code_, out_)
            if path == "/api/cameras" or path.startswith("/api/cameras/"):
                # Cameras tab (Blink). Owner only; Funnel already refused by _funnel_gate.
                if not self._cameras_is_owner():
                    return self._json(403, {"error": "owners only"})
                if path != "/api/cameras/snap":
                    return self._json(405, {"error": "method not allowed"})
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                b_ = body if isinstance(body, dict) else {}
                code_, out_ = cameras_ext.snap(b_.get("camera_id"), b_.get("camera"))
                return self._json(code_, out_)
            if path.startswith("/api/player/"):
                _PLAYER_SWR.invalidate()
                try:
                    music_ext.invalidate()  # Boat Player may switch the Fusion to Aux1; refresh /api/music right away
                except Exception:
                    pass
                # Music tab Boat Player controls (Dec 22, 2026). Owner tier + CSRF, same as /api/music/*; logged to state/player-commands.log.
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = player_ext.handle(path, body if isinstance(body, dict) else {}, who_)
                return self._json(code_, out_)
            if path.startswith("/api/music/"):
                # Music tab stereo controls (Fusion via Signal K, Dec 19, 2026). Owner tier + CSRF, logged to state/music-commands.log.
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = music_ext.handle(path.rsplit("/", 1)[1], body if isinstance(body, dict) else {}, who_)
                return self._json(code_, out_)
            if path == "/api/fridge-setting":
                # Records the fridge thermostat step the owner reads off the panel. Owner tier + CSRF. Writes a state file only; no equipment.
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = fridge_setting_ext.set_step(body if isinstance(body, dict) else {}, who_)
                if code_ == 200:
                    _spark_cache["t"] = 0
                    refrig_trend_ext.trigger_refresh()
                return self._json(code_, out_)
            if path == "/api/alert-thresholds" or path == "/api/alert-thresholds/reset":
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                reset_ = path.endswith("/reset")
                code_, out_ = alert_thresholds.save(body if isinstance(body, dict) else {}, who_, reset=reset_)
                if code_ == 200:
                    _cache["t"] = 0
                return self._json(code_, out_)
            if path.startswith("/api/logbook"):
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = logbook_ext.handle(path, body if isinstance(body, dict) else {}, who=who_)
                return self._json(code_, out_)
            if path.startswith("/api/maintenance"):
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = maintenance_ext.handle(path, body if isinstance(body, dict) else {}, who=who_)
                return self._json(code_, out_)
            if path == "/api/freezer-setting":
                # Records the freezer dial setting (0-7) the owner reads off the freezer. Owner tier + CSRF. Writes a state file only; no equipment.
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                who_ = "owner via " + s_["via"] + ((", " + s_["device"]["name"]) if s_.get("device") else "")
                code_, out_ = freezer_setting_ext.set_value(body if isinstance(body, dict) else {}, who_)
                if code_ == 200:
                    _spark_cache["t"] = 0
                    refrig_trend_ext.trigger_refresh()
                return self._json(code_, out_)
            if path.startswith("/api/anchor-alarm/"):
                _ALARM_SWR.invalidate()
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s = self._session()
                if s["role"] != "owner":
                    anchor_alarm.log("rejected %s from guest (%s)" % (path, s["via"]), "app")
                    return self._json(403, {"error": "owners only"})
                who = "owner via " + s["via"] + ((", " + s["device"]["name"]) if s.get("device") else "")
                ok, msg = anchor_alarm.command(path.rsplit("/", 1)[1], body, who)
                out = anchor_alarm.public_status()
                out["ok"] = ok
                if not ok:
                    out["error"] = msg
                return self._json(200 if ok else 400, out)
            if path == "/api/anchor-mode":
                # Owner sets Auto refine / Manual position. Guests cannot change the shared mode.
                _ALARM_SWR.invalidate()
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s = self._session()
                if s["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                who = "owner via " + s["via"] + ((", " + s["device"]["name"]) if s.get("device") else "")
                mode = (body or {}).get("mode") if isinstance(body, dict) else None
                if mode not in ("auto", "manual"):
                    return self._json(400, {"error": "mode must be auto or manual"})
                st, actions = anchor_mode.set_mode(mode, who)
                try:
                    anchor_alarm.follow_mode()
                except Exception:
                    pass
                out = anchor_mode.public_status()
                out["ok"] = True
                out["actions"] = actions
                return self._json(200, out)
            if path == "/api/reports/delete":
                # Reports tab: owner removes a LINK from state/reports_links.json (Dec 20, 2026). Owner tier + CSRF.
                # Only the link entry is removed; no Google Drive file or Grok Bot Page is touched.
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel"):
                    return self._json(403, {"error": "owners only"})
                b_ = body if isinstance(body, dict) else {}
                sec_ = b_.get("section")
                url_ = b_.get("url")
                grp_ = b_.get("group")
                if sec_ not in _REPORTS_SECTIONS or not isinstance(url_, str) or not url_:
                    return self._json(400, {"error": "section and url required"})
                if grp_ is not None and not isinstance(grp_, str):
                    return self._json(400, {"error": "group must be text"})
                rp_path = os.path.join(BASE, "state", "reports_links.json")
                with _REPORTS_LOCK:
                    try:
                        with open(rp_path, "r", encoding="utf-8") as rf:
                            rp_ = json.load(rf)
                    except FileNotFoundError:
                        return self._json(404, {"error": "reports_links.json not found"})
                    except Exception as e:
                        return self._json(500, {"error": "reports_links.json unreadable: " + type(e).__name__})
                    items_ = rp_.get(sec_) if isinstance(rp_, dict) else None
                    if not isinstance(items_, list):
                        return self._json(404, {"error": "link not found"})
                    hit_ = None
                    for i_, it_ in enumerate(items_):
                        if not isinstance(it_, dict) or it_.get("url") != url_:
                            continue
                        if sec_ == "studies" and grp_ not in (None, "") and (it_.get("group") or "Studies") != grp_:
                            continue
                        hit_ = i_
                        break
                    if hit_ is None:
                        return self._json(404, {"error": "link not found"})
                    removed_ = items_.pop(hit_)
                    # studies are a flat list tagged by "group"; dropping the last item of a group drops the group.
                    tmp_ = rp_path + ".tmp-%d" % os.getpid()
                    try:
                        with open(tmp_, "w", encoding="utf-8") as wf:
                            json.dump(rp_, wf, indent=2, ensure_ascii=True)
                            wf.write("\n")
                            wf.flush()
                            os.fsync(wf.fileno())
                        try:
                            os.chmod(tmp_, os.stat(rp_path).st_mode & 0o777)
                        except Exception:
                            pass
                        os.replace(tmp_, rp_path)
                    except Exception as e:
                        try:
                            os.remove(tmp_)
                        except Exception:
                            pass
                        return self._json(500, {"error": "could not save reports_links.json: " + type(e).__name__})
                return self._json(200, {"ok": True, "removed": removed_.get("title") or "", "data": rp_})
            if path == "/api/pin":
                if not self._csrf_ok():
                    return self._json(403, {"error": "request check failed"})
                try:
                    enroll.check_pin(self._cookie(enroll.COOKIE), body.get("pin"))
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                return self._json(200, self._session())
            if path == "/api/welcome-seen":
                enroll.welcome_seen(self._cookie(enroll.COOKIE))
                return self._json(200, {"ok": True})
            return self._send(405, b"display only\n", "text/plain")
        except Exception as e:
            return self._json(500, {"error": type(e).__name__})


# ---------------------------------------------------------------- gzip + weather ETag (AT-218, Dec 16, 2026)
# Text responses are gzip-compressed when the client accepts gzip. Responses under 512 bytes, already
# compressed bodies, and non-text types are sent as they are.
_GZ_MIN = 512
_GZ_TYPES = ("application/json", "application/javascript", "application/manifest+json", "image/svg+xml",
             "application/xml", "text/javascript")


def _gz_wanted(handler, body, ctype):
    if not body or len(body) < _GZ_MIN:
        return False
    ct = (ctype or "").split(";")[0].strip().lower()
    if not (ct.startswith("text/") or ct in _GZ_TYPES or ct.endswith("+json")):
        return False
    if body[:2] == b"\x1f\x8b":
        return False
    ae = (handler.headers.get("Accept-Encoding") or "").lower()
    for part in ae.split(","):
        bits = [b.strip() for b in part.split(";")]
        if bits[0] in ("gzip", "*"):
            q = [b[2:] for b in bits[1:] if b.startswith("q=")]
            try:
                return not q or float(q[0]) > 0
            except ValueError:
                return True
    return False


def _etag_match(header, etag):
    if not header:
        return False
    want = etag[2:] if etag.startswith("W/") else etag
    for t in header.split(","):
        t = t.strip()
        if t == "*":
            return True
        if t.startswith("W/"):
            t = t[2:]
        if t == want:
            return True
    return False


def _boat_render_static(filepath, raw, funnel=False):
    import html as _html
    name = _boat_config.get('BOAT_NAME')
    ext = os.path.splitext(filepath)[1].lower()
    if os.path.basename(filepath) == 'manifest.json':
        m = json.loads(raw.decode('utf-8'))
        m['name'] = name
        m['short_name'] = name
        return json.dumps(m, ensure_ascii=False, indent=2).encode('utf-8')
    if ext == '.html':
        text = raw.decode('utf-8')
        public = dict(_boat_config.frontend())
        for key in ('BOAT_LOCAL_URL', 'BOAT_TAILSCALE_URL', 'BOAT_PUBLIC_URL'):
            public[key] = '' if funnel and key != 'BOAT_PUBLIC_URL' else _boat_config.get(key)
        safe = json.dumps(public).replace('<', chr(92) + 'u003c')
        if name != 'Boat dashboard':
            text = text.replace('BOAT DASHBOARD', _html.escape(name.upper()))
            text = text.replace('Boat dashboard', _html.escape(name))
        script = '<script>window.BOAT_CONFIG=' + safe + ';</' + 'script>'
        text = text.replace('</head>', script + chr(10) + '</head>', 1)
        return text.encode('utf-8')
    return raw

class Handler(_EnrollMixin, BaseHTTPRequestHandler):
    server_version = "BoatApp/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass  # keep the journal quiet

    def _send(self, code, body, ctype, cache="no-store", etag=None):
        gz = code == 200 and _gz_wanted(self, body, ctype)
        if gz:
            body = gzip.compress(body, 6)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if gz:
            self.send_header("Content-Encoding", "gzip")
        if etag or gz:
            self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_revalidate(self, body, ctype):
        # PassageBot request, Dec 16, 2026: weather.js / weather.css with no-cache + ETag, 304 when unchanged.
        # Weak ETag from the content md5, so it is valid for both gzip and plain responses, and any new deploy
        # (new content) gets a new ETag and is served right away.
        import hashlib
        etag = 'W/"%s"' % hashlib.md5(body).hexdigest()
        if _etag_match(self.headers.get("If-None-Match"), etag):
            self.send_response(304)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("ETag", etag)
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        return self._send(200, body, ctype, "no-cache", etag)

    def _send_static(self, filepath, ctype, cache="no-store", revalidate=False):
        if os.path.splitext(filepath)[1].lower() == ".html" or os.path.basename(filepath) == "manifest.json":
            try:
                with open(filepath, "rb") as fh:
                    rendered = _boat_render_static(filepath, fh.read(), funnel=enroll.is_funnel(self.headers))
            except OSError:
                return self._send(404, b"not found" + bytes([10]), "text/plain")
            return self._send(200, rendered, ctype, cache)
        compressible = ctype.startswith(("text/", "application/javascript", "application/json", "image/svg+xml"))
        try:
            item = _STATIC_CACHE.get(filepath, compressible=compressible)
        except OSError:
            return self._send(404, b"not found\n", "text/plain")
        etag = item["etag"] if revalidate else None
        if revalidate and _etag_match(self.headers.get("If-None-Match"), item["etag"]):
            self.send_response(304)
            self.send_header("Cache-Control", cache)
            self.send_header("ETag", item["etag"])
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        ae = self.headers.get("Accept-Encoding") or ""
        use_gz = item["gz"] is not None and "gzip" in ae.lower()
        body = item["gz"] if use_gz else item["raw"]
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        if etag or use_gz:
            self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # ---- Cameras tab (Blink), owner-only (Dec 19, 2026) ----
    def _cameras_is_owner(self):
        if enroll.is_funnel(self.headers):
            return False
        s = self._session()
        return s.get("role") == "owner" and not s.get("funnel")

    def _cameras_deny(self):
        body = b'{"error":"owners only"}'
        self.send_response(403)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _maintenance_get(self, path):
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(self.path).query)
        if path == "/api/maintenance/history.pdf":
            body = maintenance_ext.history_pdf()
            return self._send(200, body, "application/pdf", "no-store")
        if path == "/api/maintenance/haul-out.pdf":
            body = maintenance_ext.haul_out_pdf()
            return self._send(200, body, "application/pdf", "no-store")
        if path == "/api/maintenance/haul-out.txt":
            body = maintenance_ext.haul_out_text().encode("utf-8")
            return self._send(200, body, "text/plain; charset=utf-8", "no-store")
        if path.startswith("/api/maintenance/file/"):
            fid = path.rsplit("/", 1)[-1]
            fpath, rec = maintenance_ext.file_path(fid)
            if not fpath:
                return self._json(404, {"error": "not found"})
            with open(fpath, "rb") as fh:
                blob = fh.read()
            return self._send(200, blob, (rec or {}).get("content_type") or "application/octet-stream", "no-store")
        code, out = maintenance_ext.handle(path, {}, query=q)
        return self._json(code, out)

    def _cameras_file(self, fpath, ctype):
        try:
            size = os.path.getsize(fpath)
            f = open(fpath, "rb")
        except OSError:
            return self._json(404, {"error": "not found"})
        with f:
            start, end, status = 0, size - 1, 200
            rng = self.headers.get("Range")
            if rng and rng.strip().startswith("bytes=") and size > 0:
                spec = rng.strip()[6:].split(",")[0].strip()
                a, _, b = spec.partition("-")
                try:
                    if a == "" and b:
                        n = int(b)
                        start, end = max(0, size - n), size - 1
                    else:
                        start = int(a)
                        end = int(b) if b else size - 1
                    end = min(end, size - 1)
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", "bytes */%d" % size)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
                except ValueError:
                    start, end, status = 0, size - 1, 200
            length = max(0, end - start + 1)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                left -= len(chunk)

    def _cameras_get(self, path):
        if not self._cameras_is_owner():
            return self._cameras_deny()
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        try:
            if path == "/api/cameras":
                refresh = (q.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                return self._json(200, cameras_ext.meta(refresh=refresh))
            if path == "/api/cameras/thumb":
                if q.get("clip"):
                    fp = cameras_ext.clip_thumb(q["clip"][0])
                else:
                    fp = cameras_ext.camera_thumb((q.get("camera") or [""])[0])
                if not fp:
                    return self._json(404, {"error": "thumbnail not available"})
                return self._cameras_file(fp, "image/jpeg")
            if path == "/api/cameras/clip":
                fp = cameras_ext.clip_video((q.get("id") or [""])[0])
                if not fp:
                    return self._json(404, {"error": "clip not available"})
                return self._cameras_file(fp, "video/mp4")
            return self._json(404, {"error": "not found"})
        except Exception as e:
            return self._json(500, {"error": type(e).__name__})

    def do_GET(self):
        _note_client_request(self.path)
        if self._funnel_bot_block():
            return
        if self._funnel_gate():
            return
        try:
            visitors_ext.note(self)  # public Funnel visitor log (only Funnel requests are recorded; Dec 22, 2026)
        except Exception:
            pass
        path = self.path.split("?", 1)[0]
        try:
            if path == "/robots.txt":  # AT-303, Dec 24, 2026
                return self._send(200, b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8")
            if path == "/api/data":
                return self._send(200, api_body(), "application/json")
            if path == "/api/wind":
                return self._send(200, _WIND_SWR.get(), "application/json")
            if path == "/api/env":
                return self._send(200, _ENV_SWR.get(), "application/json")
            if path == "/api/tides":
                return self._send(200, json.dumps(tides(), separators=(",", ":")).encode(), "application/json")
            if path == "/api/wm":
                wd_ = watermaker_detail()
                try:
                    if isinstance(wd_, dict):
                        wd_["fill"] = wm_fill.status()
                except Exception:
                    pass
                return self._send(200, json.dumps(wd_, separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/cameras" or path.startswith("/api/cameras/"):
                return self._cameras_get(path)
            if path == "/api/reports":  # Reports tab: links to the latest boat report, passages and studies (public, read-only; Dec 20, 2026)
                try:
                    with open(os.path.join(BASE, "state", "reports_links.json"), "rb") as rf:
                        rb = rf.read()
                    json.loads(rb)
                    return self._send(200, rb, "application/json")
                except FileNotFoundError:
                    return self._json(404, {"error": "reports_links.json not found"})
                except Exception as e:
                    return self._json(500, {"error": "reports_links.json unreadable: " + type(e).__name__})
            if path == "/api/polars":  # Polars tab: baseline + recorded BOAT DASHBOARD polar + live sailing context (read-only, cached; Dec 21, 2026)
                return self._send(200, polars_ext.polars_body(lambda: json.loads(api_body())), "application/json")
            if path == "/api/music/art":  # Album art for Now Playing / Home mini player (cached, read-only; Dec 21, 2026)
                from urllib.parse import parse_qs, urlparse
                try:
                    q_ = parse_qs(urlparse(self.path).query, keep_blank_values=True, max_num_fields=20)
                except Exception:
                    q_ = {}
                def _qa(k):
                    try:
                        return (q_.get(k) or [""])[0][:300]
                    except Exception:
                        return ""
                art_ = album_art_ext.get_art(_qa("artist"), _qa("album"), _qa("track"))
                if not art_:
                    return self._send(404, b"", "image/jpeg", cache="no-store")
                return self._send(200, art_, "image/jpeg", cache="public, max-age=86400")
            if path == "/api/player/status":  # Boat Player status (read-only; Dec 22, 2026)
                return self._send(200, _PLAYER_SWR.get(), "application/json")
            if path == "/api/player/yt/search":  # Boat Player YouTube search (read-only; Dec 22, 2026; AT-281 filter=songs|playlists|albums|artists)
                from urllib.parse import parse_qs, urlparse
                qs_ = parse_qs(urlparse(self.path).query)
                q_ = (qs_.get("q") or [""])[0]
                f_ = (qs_.get("filter") or [""])[0]
                if f_:
                    code_, out_ = player_ext._ytm_search(q_, f_)
                else:
                    # legacy callers (no filter) keep the original YouTube search
                    code_, out_ = player_ext._yt_search(q_)
                return self._json(code_, out_)
            if path in ("/api/player/yt/home", "/api/player/yt/library", "/api/player/yt/playlist"):  # YouTube Music browser (read-only; AT-281, Dec 22, 2026)
                from urllib.parse import parse_qs, urlparse
                try:
                    if path.endswith("/home"):
                        code_, out_ = player_ext._yt_home()
                    elif path.endswith("/library"):
                        code_, out_ = player_ext._yt_library()
                    else:
                        id_ = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                        code_, out_ = player_ext._yt_playlist(id_)
                except Exception as e_:
                    code_, out_ = 502, {"error": "YouTube Music request failed (%s)" % type(e_).__name__}
                return self._json(code_, out_)
            if path == "/api/player/art":  # Boat Player cached YouTube thumbnail (read-only; Dec 22, 2026)
                from urllib.parse import parse_qs, urlparse
                v_ = (parse_qs(urlparse(self.path).query).get("v") or [""])[0]
                art_ = player_ext.art(v_)
                if not art_:
                    return self._send(404, b"", "image/jpeg", cache="no-store")
                return self._send(200, art_, "image/jpeg", cache="public, max-age=86400")
            if path == "/api/music":  # Music tab: Fusion stereo status from Signal K (read-only; stale-while-revalidate cache, Dec 22, 2026)
                return self._send(200, json.dumps(music_ext.cached(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/starlink":  # read-only Starlink dish logger + router client log (cached 10 s)
                return self._send(200, starlink_ext.build_cached(), "application/json")
            if path == "/api/freezer-setting":
                return self._send(200, json.dumps(freezer_setting_ext.status(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/freezer-duty":
                return self._send(200, json.dumps(freezer_duty_ext.cached(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/fridge-badge":
                return self._send(200, json.dumps(fridge_setting_ext.badge_cached(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/fridge-duty":
                return self._send(200, _DUTY_CACHE.get(), "application/json")
            if path == "/api/weather":
                return self._send(200, _WEATHER_SWR.get(), "application/json")
            if path == "/api/refrig-trend":  # Frost & Efficiency trend (Dec 21, 2026), served from the last background result
                return self._send(200, refrig_trend_ext.cached_body(), "application/json")
            if path == "/api/fridge-span":  # ?hours=6|12|24|48|168
                from urllib.parse import parse_qs, urlparse
                try:
                    hrs = int((parse_qs(urlparse(self.path).query).get("hours") or ["24"])[0])
                except Exception:
                    hrs = 24
                return self._send(200, json.dumps(fridge_span_ext.build(hrs, _expected_lines), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/neighbor-anchors":  # cached neighbor anchor/swing/rode estimates
                return self._send(200, neighbor_anchor_ext.status_bytes(), "application/json")
            if path == "/api/ais-nfl":  # cached NoForeignLand info for AIS list boats (background lookups only)
                try:
                    nfl_body = nfl_cache_ext.response_bytes()
                except Exception:
                    nfl_body = b'{"by_mmsi":{},"by_name":{}}'
                return self._send(200, nfl_body, "application/json")
            if path == "/api/anchor-light":  # read-only anchor light commanded state
                try:
                    body = json.dumps(anchor_light_ext.status(), separators=(",", ":"), default=str).encode()
                except Exception:
                    body = b'{"available":false}'
                return self._send(200, body, "application/json")
            if path == "/api/gnss":  # read-only GNSS details (cached 15 s)
                return self._send(200, json.dumps(gnss_ext.gnss(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/power-ctl":  # read-only live state for the Power tab buttons and charger cards
                return self._send(200, json.dumps(power_ctl_ext.cached_status(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/power/breakdown":  # Day/Night per-load breakdown, computed on demand and cached
                try:
                    body = json.dumps(power_breakdown.response(), separators=(",", ":"), default=str).encode()
                except Exception as e:
                    body = json.dumps({"ok": False, "error": type(e).__name__}).encode()
                return self._send(200, body, "application/json")
            if path == "/api/power/soc30":  # Power tab battery chart "Last 30 Days" (read-only, lazy background build, cached 5 min; Dec 29, 2026)
                try:
                    body = json.dumps(power_ext.soc_history_30d(), separators=(",", ":")).encode()
                except Exception as e:
                    body = json.dumps({"loading": False, "error": type(e).__name__}).encode()
                return self._send(200, body, "application/json")
            if path == "/api/power":
                pp = dict(power_ext.power_page())  # copy: the cached page is shared between requests
                try:  # solar panel voltage readout (electrical.solar.289.panelVoltage), cached 15 s
                    pp["panel_voltage"] = _panel_voltage()
                except Exception:
                    pp["panel_voltage"] = None
                try:
                    pp["solar_current"] = _solar_current()
                except Exception:
                    pp["solar_current"] = None
                try:  # Generator card per-charger sparklines for the current run (read only, cached 20 s)
                    pp["run_sparklines"] = power_ext.run_sparklines()
                except Exception:
                    pp["run_sparklines"] = None
                try:  # per-Quattro Port (L1) / Starboard (L2) live data + run sparklines (read only, Cerbo MQTT)
                    import quattro_split_ext
                    pp["quattros"] = quattro_split_ext.quattros()
                    rs = pp.get("run_sparklines")
                    if isinstance(rs, dict) and rs.get("running"):
                        sp = quattro_split_ext.run_split_series(rs.get("start_ms"), rs.get("end_ms"))
                        if sp:
                            rs = dict(rs)
                            rs["series"] = dict(rs.get("series") or {}, **sp["series"])
                            rs["stats"] = dict(rs.get("stats") or {}, **sp["stats"])
                            pp["run_sparklines"] = rs
                except Exception:
                    pp["quattros"] = None
                return self._send(200, json.dumps(pp, separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/session":
                s = self._session()
                cookies = []
                if not self._cookie("boat_csrf"):
                    import secrets as _s
                    c = _s.token_urlsafe(18)
                    cookies.append("boat_csrf=%s; Path=/; Max-Age=31536000; SameSite=Strict" % c)
                    s["csrf"] = c
                else:
                    s["csrf"] = self._cookie("boat_csrf")
                return self._json(200, s, cookies)
            if path == "/api/owner/visitors":  # Public Visitors card (owner-only; Funnel already refused by _funnel_gate)
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                return self._send(200, json.dumps(visitors_ext.owner_payload(), separators=(",", ":")).encode(), "application/json")
            if path in ("/api/owner/public-qr.svg", "/api/owner/wifi-qr.svg"):  # share QR codes (owner-only)
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                if path == "/api/owner/wifi-qr.svg":
                    body_ = visitors_ext.wifi_qr_svg()
                else:
                    from urllib.parse import parse_qs, urlparse
                    ref_ = (parse_qs(urlparse(self.path).query).get("ref") or [""])[0]
                    body_ = visitors_ext.public_qr_svg(ref_)
                if not body_:
                    return self._send(404, b"not found\n", "text/plain")
                return self._send(200, body_, "image/svg+xml", "no-store")
            if path == "/api/owner/devices":
                if self._session()["role"] != "owner":
                    return self._json(403, {"error": "owners only"})
                out = enroll.list_devices()
                s_ = self._session()
                out["via"] = s_["via"]
                try:
                    out["ts_devices"] = enroll.ts_seen_list()
                    if s_.get("ts_node"):
                        out["ts_me"] = s_["ts_node"]["id"]
                except Exception:
                    pass
                return self._json(200, out)
            if path == "/enroll":
                from urllib.parse import urlparse, parse_qs
                tok = (parse_qs(urlparse(self.path).query).get("t") or [""])[0]
                return self._send(200, _enroll_page(tok), "text/html; charset=utf-8")
            if path == "/api/gen/history":  # read-only generator charge runs (from the charge-run report's stored runs)
                try:
                    with open(os.path.join(BASE, "gen_history.json"), "rb") as fh:
                        body = fh.read()
                except Exception:
                    body = b'{"runs":[],"available":false}'
                return self._send(200, body, "application/json")
            if path == "/api/wm/history":  # read-only completed watermaker runs
                try:
                    body = json.dumps(wm_history.history(), separators=(",", ":")).encode()
                except Exception:
                    body = b'{"runs":[],"available":false}'
                return self._send(200, body, "application/json")
            if path == "/api/anchor-view":  # served from the background-composed body (hang fix, Dec 16, 2026)
                return self._send(200, _anchor_view_body(), "application/json")
            if path == "/api/anchor-alarm":
                return self._send(200, _ALARM_SWR.get(), "application/json")
            if path == "/api/anchor-mode":
                try:
                    anchor_alarm.follow_mode()
                except Exception:
                    pass
                return self._json(200, anchor_mode.public_status())
            if path in ("/weather.js", "/weather.css"):  # Weather tab files (PassageBot-owned)
                fn = path[1:]
                return self._send_static(os.path.join(STATIC, fn), TYPES[".js"] if fn.endswith(".js") else TYPES[".css"], "no-cache", revalidate=True)
            if path in ("/leaflet/leaflet.js", "/leaflet/leaflet.css",
                    "/fonts/Lato-Regular.ttf", "/fonts/Lato-Bold.ttf", "/fonts/Lato-Black.ttf"):
                fn = path.rsplit("/", 1)[1]
                sub = "fonts" if fn.endswith(".ttf") else "leaflet"
                ct = "font/ttf" if fn.endswith(".ttf") else ("application/javascript" if fn.endswith(".js") else "text/css")
                return self._send_static(os.path.join(STATIC, sub, fn), ct, "max-age=86400")
            if path == "/api/alert-thresholds":
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                return self._json(200, alert_thresholds.public_payload())
            if path == "/api/logbook":
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                try:
                    return self._json(200, logbook_ext.page_payload())
                except Exception as e:
                    return self._json(500, {"ok": False, "error": type(e).__name__})
            if path == "/api/maintenance" or path.startswith("/api/maintenance"):
                s_ = self._session()
                if s_["role"] != "owner" or s_.get("funnel") or enroll.is_funnel(self.headers):
                    return self._json(403, {"error": "owners only"})
                try:
                    return self._maintenance_get(path)
                except Exception as e:
                    return self._json(500, {"ok": False, "error": type(e).__name__})
            if path == "/api/attention-history":  # read-only past alerts for the Home attention chip
                return self._send(200, json.dumps(attention_hist_ext.history(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/api/grok-usage":  # read-only, re-read from data/grok_usage.json on every request
                return self._send(200, json.dumps(attention_hist_ext.grok_usage(), separators=(",", ":"), default=str).encode(), "application/json")
            if path == "/healthz":
                return self._send(200, b"ok\n", "text/plain")
            if path.startswith("/static/reports/"):  # Public copies of Reports tab Pages/studies (guest-readable static HTML; Dec 21, 2026)
                import re as _re
                fn = path[len("/static/reports/"):]
                types_ = {".html": "text/html; charset=utf-8", ".pdf": "application/pdf", ".png": "image/png",
                          ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".css": "text/css", ".json": "application/json"}
                ext = os.path.splitext(fn)[1].lower()
                if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", fn) or ".." in fn or ext not in types_:
                    return self._send(404, b"not found\n", "text/plain")
                try:
                    with open(os.path.join(STATIC, "reports", fn), "rb") as f:
                        body = f.read()
                except OSError:
                    return self._send(404, b"not found\n", "text/plain")
                return self._send(200, body, types_[ext], "no-cache")
            if path.startswith("/css/") or path.startswith("/js/"):  # Modular CSS/JS split from index.html (second optimization pass, Dec 22, 2026)
                import re as _re2
                sub_, _, fn_ = path[1:].partition("/")
                ext_ = os.path.splitext(fn_)[1].lower()
                types2_ = {".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                           ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json", ".webp": "image/webp"}
                if (not _re2.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", fn_) or ".." in fn_ or ext_ not in types2_):
                    return self._send(404, b"not found\n", "text/plain")
                fp_ = os.path.join(STATIC, sub_, fn_)
                root_ = os.path.realpath(os.path.join(STATIC, sub_))
                if not os.path.realpath(fp_).startswith(root_ + os.sep):
                    return self._send(404, b"not found\n", "text/plain")
                # no-cache + ETag: revalidated on every load (304 when unchanged); ?v=<hash> in index.html busts caches too
                return self._send_static(fp_, types2_[ext_], "no-cache", revalidate=True)
            if path in ROUTES:
                fn = ROUTES[path]
                ext = os.path.splitext(fn)[1]
                return self._send_static(os.path.join(STATIC, fn), TYPES.get(ext, "application/octet-stream"),
                                         "no-store" if ext in (".html", ".json") else "max-age=86400")
            return self._send(404, b"not found\n", "text/plain")
        except Exception as e:
            return self._send(500, ("error: " + type(e).__name__ + "\n").encode(), "text/plain")

    do_HEAD = do_GET

    def _ro(self):
        if self._funnel_bot_block():
            return
        if self._funnel_gate():
            return
        self._send(405, b"display only\n", "text/plain")

    do_OPTIONS = _ro

    do_PUT = do_DELETE = do_PATCH = _ro


# ---------------------------------------------------------------- /api/anchor-view body, composed in the background
# Hang fix (Dec 16, 2026): requests used to run the AIS-state and drag-sector steps themselves (AIS and helm log
# reads); they piled up and starved the app. One thread now composes the same body every 5 s and requests send it.
_av_body = {"t": 0.0, "body": None, "src_t": None}


def _note_client_request(path):
    # Idle backoff (Dec 22, 2026): remember when a browser last hit the app, and wake the background loops.
    # /healthz is a machine health check, not a browser, so it does not count.
    try:
        if path.split("?", 1)[0] == "/healthz":
            return
        anchor_ext.note_client()
        _data_wake.set()
    except Exception:
        pass


def _compose_anchor_view():
    return json.dumps(drag_ext.add_drag(ais_state_ext.add_states(anchor_ext.anchor_view())),
                      separators=(",", ":"), default=str).encode()


def _anchor_view_body():
    b = _av_body["body"]
    if b is not None:
        return b
    return json.dumps(anchor_ext.anchor_view(), separators=(",", ":"), default=str).encode()


def _anchor_view_loop():
    # Idle backoff (Dec 22, 2026): while a browser is active, compose every 5 s as before. When idle, compose
    # only when anchor_ext produced a new build (about every 10 min) or the body is older than
    # AV_IDLE_REFRESH_S. A client request sets _compose_wake, so the body is recomposed right away.
    wake = anchor_ext._compose_wake
    while True:
        wake.clear()
        try:
            active = anchor_ext.client_active()
            src_t = anchor_ext.av_data_time()
            age = time.time() - _av_body["t"]
            akey = anchor_ext.anchor_key_now()   # AT-301: recompose when refined_anchor.json changed
            if (_av_body["body"] is None or active or src_t != _av_body["src_t"]
                    or age >= anchor_ext.AV_IDLE_REFRESH_S or akey != _av_body.get("akey", akey)):
                _av_body["akey"] = akey
                body = _compose_anchor_view()
                _av_body["body"] = body
                _av_body["t"] = time.time()
                _av_body["src_t"] = src_t
        except Exception:
            pass
        wake.wait(5 if anchor_ext.client_active() else 15)


_data_wake = threading.Event()


def main():
    try:
        wm_fill.start_watcher()   # Fill Tank margin Stop / learning + Auto Fill (background thread, no new service)
    except Exception as ex:
        print("fill watcher failed to start: %r" % ex, flush=True)
    # /api/data background warm (memory/cold-start fix, Dec 15, 2026): keep the 10 s cache built ahead of
    # requests, so the first request after a start and later cache refreshes are served from cache.
    def _warm_api_data():
        # Idle backoff (Dec 22, 2026): while a browser is active, keep the cache built ahead as before.
        # When idle, do not rebuild here: attention_hist_ext calls api_body() about once a minute, which
        # rebuilds the payload when it is older than 10 s, so past alerts history stays accurate with no
        # double work. A client request sets _data_wake; api_body() rebuilds on that request if stale.
        while True:
            _data_wake.clear()
            try:
                if anchor_ext.client_active() or _cache["body"] is None:
                    with _cache_lock:
                        if _cache["body"] is None or time.time() - _cache["t"] > 8:
                            _cache["body"] = json.dumps(build(), separators=(",", ":")).encode()
                            _cache["t"] = time.time()
            except Exception:
                pass
            _data_wake.wait(2 if anchor_ext.client_active() else 15)
    threading.Thread(target=_warm_api_data, name="api-data-warm", daemon=True).start()
    # Refrigeration page speed fix (Dec 19, 2026): keep duty badges and chart spans warm in the background,
    # so opening the Refrigeration tab never waits on the duty subprocesses (3-14 s) or CSV scans (2-8 s).
    def _refrig_warm_start():
        time.sleep(3)   # warm fast right after startup so Refrigeration and other tabs never cold-stall
        for _start in (fridge_setting_ext.start_background, freezer_duty_ext.start_background, refrig_trend_ext.start_background,
                       _DUTY_CACHE.start_background,
                       lambda: fridge_span_ext.start_background(_expected_lines)):
            try:
                _start()
            except Exception as ex:
                print("refrigeration warm start failed: %r" % ex, flush=True)
        try:
            music_ext.start_background()  # /api/music stale-while-revalidate warm thread (Dec 22, 2026)
        except Exception:
            pass
        try:
            player_ext.start_background()  # Boat Player queue watcher: advance tracks with no browser polling (Dec 23, 2026)
        except Exception as ex:
            print("boat player queue watcher failed to start: %r" % ex, flush=True)
        for _w in (_WIND_SWR.kick, _ENV_SWR.kick, _WEATHER_SWR.kick, _ALARM_SWR.kick, _PLAYER_SWR.kick,
                   starlink_ext.build_cached, power_ext.run_sparklines, gnss_ext.gnss, neighbor_anchor_ext.status_bytes):
            try:
                _w()
            except Exception:
                pass
    threading.Thread(target=_refrig_warm_start, name="refrig-warm-start", daemon=True).start()
    threading.Thread(target=_anchor_view_loop, name="anchor-view-compose", daemon=True).start()
    try:
        nfl_cache_ext.start(anchor_ext.anchor_fix, _anchor_view_body)  # NFL info for the AIS list, background worker
    except Exception as ex:
        print("nfl cache start failed: %r" % ex, flush=True)
    try:
        visitors_ext.start_bg()  # public Funnel visitor log writer + IP geolocation (Dec 22, 2026)
    except Exception as ex:
        print("visitor log start failed: %r" % ex, flush=True)
    try:
        attention_hist_ext.start(api_body)  # past alerts history, about once a minute
    except Exception as ex:
        print("attention history failed to start: %r" % ex, flush=True)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print(f"Boat dashboard app listening on 0.0.0.0:{PORT} (display only)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
