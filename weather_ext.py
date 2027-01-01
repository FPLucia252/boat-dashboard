
"""Weather tab backend (PassageBot-owned), Boat dashboard app.

Added Dec 15, 2026 when the Weather tab was split into its own files. server.py imports this
module inside try/except, so an error here cannot stop the server; /api/weather then answers
with ok=false and the Weather tab can show an error.

Read only. Serves GET /api/weather (through server.py): the PassageBot forecast feed,
passagebot_weather.json, plus, since the v4 Weather tab build (Dec 15, 2026):
  inside      cabin RuuviTag temperature from local Signal K (environment.ruuvi.inside)
  models      Open-Meteo UKMO + ICON temperature and cloud (point) and the wind grid for the map
  radar       RainViewer frame list (the browser loads the tiles itself)
  sunmoon     sun and moon for the boat position, computed here in pure Python
  map_pair    current PredictWind map pair, if a map_pair file is present; otherwise UKMO + ICON
Feed locations, first one found wins:
  1. $BOAT_WEATHER_FEED, if set
  2. <app dir>/weather-in/passagebot_weather.json
  3. <app dir>/data/passagebot_weather.json
On the Pi the app dir is ~/boat-dashboard-app. If no feed file exists, "available" is false; not a failure.
Network fetches run in a background thread and are cached (memory, plus files in
~/.cache/boat-dashboard-weather), so a request never waits on the internet. Anything unavailable is
returned as null and the tab shows "--".
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import json
import math
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = [os.environ.get("BOAT_WEATHER_FEED") or "",
              os.path.join(BASE, "weather-in", "passagebot_weather.json"),
              os.path.join(BASE, "data", "passagebot_weather.json")]
PAIR_CANDIDATES = [os.path.join(BASE, "weather-in", "map_pair.json"),
                   os.path.join(BASE, "data", "map_pair.json")]
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "boat-dashboard-weather")
ET = ZoneInfo("America/Nassau")
LAT, LON = float(_boat_config.get("BOAT_DEFAULT_LAT")), float(_boat_config.get("BOAT_DEFAULT_LON"))
UA = "BoatWeatherTab/1.0 (Boat dashboard display)"

OM_POINT = (("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s" % (LAT, LON)) + (
            "&hourly=temperature_2m,cloud_cover,dewpoint_2m,apparent_temperature&daily=temperature_2m_max,temperature_2m_min"
            "&models=ukmo_seamless,icon_seamless&temperature_unit=fahrenheit"
            "&timezone=America%2FNassau&forecast_days=8"))
GRID_LATS = [LAT - 1.25 + 0.25 * i for i in range(11)]
GRID_LONS = [LON - 1.25 + 0.25 * i for i in range(11)]
OM_GRID = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join("%.2f" % la for la in GRID_LATS for lo in GRID_LONS)
           + "&longitude=" + ",".join("%.2f" % lo for la in GRID_LATS for lo in GRID_LONS)
           + "&hourly=wind_speed_10m,wind_direction_10m&models=ukmo_seamless,icon_seamless"
           "&wind_speed_unit=kn&timezone=America%2FNassau&forecast_days=3")
RV_INDEX = "https://api.rainviewer.com/public/weather-maps.json"
SK_INSIDE = "http://127.0.0.1:3000/signalk/v1/api/vessels/self/environment/ruuvi/inside/temperature"
SK_POSITION = "http://127.0.0.1:3000/signalk/v1/api/vessels/self/navigation/position"
POS_MAX_AGE_S = 15 * 60
SK_OUTSIDE = "http://127.0.0.1:3000/signalk/v1/api/vessels/self/environment/outside"

TTL = {"om_point": 3 * 3600, "om_grid": 3 * 3600, "radar": 300}


def feed_path():
    for p in CANDIDATES:
        if p and os.path.isfile(p):
            return p
    return None


def _get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Cache:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}
        self.fetched = {}
        self.errors = {}
        self.running = False
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
        except Exception:
            pass
        for k in TTL:
            p = os.path.join(CACHE_DIR, k + ".json")
            try:
                if os.path.isfile(p):
                    with open(p, encoding="utf-8") as f:
                        self.data[k] = json.load(f)
                    self.fetched[k] = os.path.getmtime(p)
            except Exception:
                pass

    def get(self, k):
        with self.lock:
            return self.data.get(k), self.fetched.get(k)

    def put(self, k, v):
        with self.lock:
            self.data[k] = v
            self.fetched[k] = time.time()
        try:
            tmp = os.path.join(CACHE_DIR, k + ".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(v, f)
            os.replace(tmp, os.path.join(CACHE_DIR, k + ".json"))
        except Exception:
            pass

    def refresh_due(self):
        now = time.time()
        jobs = []
        for k, ttl in TTL.items():
            if now - self.fetched.get(k, 0) > ttl:
                jobs.append(k)
        # a cache saved before dew point / feels like were added is refreshed straight away
        if "om_point" not in jobs:
            pt = self.data.get("om_point")
            hh = pt.get("hourly", {}) if isinstance(pt, dict) else {}
            if pt and "dewpoint_2m_ukmo_seamless" not in hh:
                jobs.append("om_point")
        if not jobs:
            return
        with self.lock:
            if self.running:
                return
            self.running = True
        threading.Thread(target=self._run, args=(jobs,), daemon=True).start()

    def _run(self, jobs):
        try:
            for k in jobs:
                try:
                    if k == "om_point":
                        self.put(k, _get_json(OM_POINT))
                    elif k == "om_grid":
                        g = _get_json(OM_GRID, timeout=40)
                        self.put(k, g if isinstance(g, list) else [g])
                    elif k == "radar":
                        self.put(k, _get_json(RV_INDEX))
                    self.errors.pop(k, None)
                except Exception as e:
                    self.errors[k] = type(e).__name__
                    # retry in 5 minutes instead of waiting the full TTL
                    self.fetched[k] = time.time() - TTL[k] + 300
        finally:
            self.running = False


CACHE = Cache()


def _iso(t):
    return t.isoformat(timespec="minutes") if t else None


def inside_temp():
    try:
        d = _get_json(SK_INSIDE, timeout=4)
        v = d.get("value")
        if v is None:
            return None
        ts = d.get("timestamp")
        age = None
        if ts:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds()
            except Exception:
                age = None
        return {"value_f": round((float(v) - 273.15) * 9 / 5 + 32, 1), "time_utc": ts,
                "age_s": round(age) if age is not None else None,
                "stale": bool(age is not None and age > 1800), "source": "Signal K environment.ruuvi.inside.temperature"}
    except Exception:
        return None


def models_block():
    pt, t_pt = CACHE.get("om_point")
    gr, t_gr = CACHE.get("om_grid")
    out = {"source": "Open-Meteo, models ukmo_seamless and icon_seamless", "point": None, "grid": None}
    if pt:
        h = pt.get("hourly", {})
        dd = pt.get("daily", {})
        out["point"] = {"fetched_et": _iso(datetime.fromtimestamp(t_pt, ET)) if t_pt else None,
                        "time": h.get("time"),
                        "temp_ukmo": h.get("temperature_2m_ukmo_seamless"),
                        "temp_icon": h.get("temperature_2m_icon_seamless"),
                        "cloud_ukmo": h.get("cloud_cover_ukmo_seamless"),
                        "cloud_icon": h.get("cloud_cover_icon_seamless"),
                        "dew_ukmo": h.get("dewpoint_2m_ukmo_seamless"),
                        "dew_icon": h.get("dewpoint_2m_icon_seamless"),
                        "feels_ukmo": h.get("apparent_temperature_ukmo_seamless"),
                        "feels_icon": h.get("apparent_temperature_icon_seamless"),
                        "daily": {"time": dd.get("time"),
                                  "max_ukmo": dd.get("temperature_2m_max_ukmo_seamless"),
                                  "max_icon": dd.get("temperature_2m_max_icon_seamless"),
                                  "min_ukmo": dd.get("temperature_2m_min_ukmo_seamless"),
                                  "min_icon": dd.get("temperature_2m_min_icon_seamless")}}
    if gr:
        pts = []
        for p in gr:
            h = p.get("hourly", {})
            pts.append({"lat": p.get("latitude"), "lon": p.get("longitude"),
                        "s_ukmo": h.get("wind_speed_10m_ukmo_seamless"), "d_ukmo": h.get("wind_direction_10m_ukmo_seamless"),
                        "s_icon": h.get("wind_speed_10m_icon_seamless"), "d_icon": h.get("wind_direction_10m_icon_seamless")})
        out["grid"] = {"fetched_et": _iso(datetime.fromtimestamp(t_gr, ET)) if t_gr else None,
                       "time": gr[0].get("hourly", {}).get("time"), "points": pts}
    if CACHE.errors:
        out["errors"] = dict(CACHE.errors)
    return out


def radar_block():
    rv, t = CACHE.get("radar")
    if not rv:
        return None
    past = (rv.get("radar") or {}).get("past") or []
    return {"source": "RainViewer", "host": rv.get("host"),
            "frames": [{"time": f.get("time"), "path": f.get("path")} for f in past][-13:],
            "fetched_et": _iso(datetime.fromtimestamp(t, ET)) if t else None}


def map_pair():
    # Prefer the map pair carried in the PassageBot feed (added Dec 15, 2026).
    try:
        fp = feed_path()
        if fp:
            with open(fp, encoding="utf-8") as f:
                fd = json.load(f)
            mp = fd.get("map_pair") if isinstance(fd, dict) else None
            pair = mp.get("pair") if isinstance(mp, dict) else mp
            if pair:
                return {"pair": pair, "source": "PassageBot feed", "as_of": mp.get("as_of") if isinstance(mp, dict) else None}
    except Exception:
        pass
    for p in PAIR_CANDIDATES:
        try:
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                pair = d.get("pair") if isinstance(d, dict) else d
                if pair:
                    return {"pair": pair, "source": os.path.basename(p)}
        except Exception:
            pass
    return {"pair": ["UKMO", "ICON"], "source": "default (PredictWind map pair UKMO and ICON, Dec 15, 2026)"}


def sunmoon_block(now=None):
    now = now or datetime.now(ET)
    today = now.date()
    tom = today + timedelta(days=1)
    yes = today - timedelta(days=1)
    s0 = sun_day(today, LAT, LON, ET)
    s1 = sun_day(tom, LAT, LON, ET)
    sy = sun_day(yes, LAT, LON, ET)
    out = {"date": today.isoformat(), "lat": LAT, "lon": LON}
    for k in ("sunrise", "sunset", "dawn", "dusk"):
        out[k] = _iso(s0.get(k))
        out[k + "_tomorrow"] = _iso(s1.get(k))
    if s0.get("sunrise") and s0.get("sunset"):
        dl = (s0["sunset"] - s0["sunrise"]).total_seconds()
        out["day_length_s"] = round(dl)
        if sy.get("sunrise") and sy.get("sunset"):
            out["day_delta_s"] = round(dl - (sy["sunset"] - sy["sunrise"]).total_seconds())
    start = datetime(today.year, today.month, today.day, tzinfo=ET)
    ev = moon_events(start, start + timedelta(days=2), LAT, LON, ET)
    out["moonrise"] = [_iso(t) for t, k in ev if k == "rise"][:2]
    out["moonset"] = [_iso(t) for t, k in ev if k == "set"][:2]
    elong, frac = moon_phase(_jd(now))
    out["moon_elong_deg"] = round(elong, 1)
    out["moon_lit_pct"] = round(frac * 100)
    out["moon_phase_name"] = phase_name(elong)
    out["moon_waxing"] = elong < 180
    jd = _jd(now)
    fm = next_syzygy(jd, 180)
    nm = next_syzygy(jd, 0)
    out["next_full_moon"] = _iso(_from_jd(fm, ET)) if fm else None
    out["next_new_moon"] = _iso(_from_jd(nm, ET)) if nm else None
    # Weather tab cleanup (Dec 16, 2026, the owner 4:18 PM ET): sun and moon for each day from today
    # through 4 days ahead, so the Hours tab can show sunrise, sunset, moonrise and moonset on every
    # forecast day (72 h reaches the third day). Same astronomy and position as the fields above.
    try:
        out["days"] = sunmoon_days(today, 5)
    except Exception as e:
        out["days"] = None
        out["days_error"] = type(e).__name__
    return out


def sunmoon_days(first_day, n):
    days = []
    start = datetime(first_day.year, first_day.month, first_day.day, tzinfo=ET)
    ev = moon_events(start - timedelta(hours=1), start + timedelta(days=n, hours=1), LAT, LON, ET)
    for i in range(n):
        d = first_day + timedelta(days=i)
        sd = sun_day(d, LAT, LON, ET)
        row = {"date": d.isoformat()}
        for k in ("sunrise", "sunset", "dawn", "dusk"):
            row[k] = _iso(sd.get(k))
        row["moonrise"] = [_iso(t) for t, k in ev if k == "rise" and t.date() == d]
        row["moonset"] = [_iso(t) for t, k in ev if k == "set" and t.date() == d]
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=ET)
        elong, frac = moon_phase(_jd(noon))
        row["moon_lit_pct"] = round(frac * 100)
        row["moon_phase_name"] = phase_name(elong)
        days.append(row)
    return days


_SM_CACHE = {"key": None, "val": None}


def sunmoon_cached():
    key = datetime.now(ET).strftime("%Y-%m-%d %H")
    if _SM_CACHE["key"] != key:
        try:
            _SM_CACHE["val"] = sunmoon_block()
            _SM_CACHE["key"] = key
        except Exception as e:
            return {"error": type(e).__name__}
    return _SM_CACHE["val"]


_POS_CACHE = {"t": 0.0, "v": None}


def boat_position():
    """Live GPS position from the local Signal K server; the fixed anchorage if there is no fix
    newer than POS_MAX_AGE_S. Cached 30 s. Adds boat_pos to /api/weather."""
    now = time.time()
    if _POS_CACHE["v"] is not None and now - _POS_CACHE["t"] < 30:
        return _POS_CACHE["v"]
    out = {"lat": LAT, "lon": LON, "as_of": None, "source": "fixed anchorage", "live": False, "fallback": True}
    try:
        d = _get_json(SK_POSITION, timeout=4)
        v = d.get("value") or {}
        lat, lon = v.get("latitude"), v.get("longitude")
        ts = d.get("timestamp")
        age = None
        if ts:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds()
            except Exception:
                age = None
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and age is not None and -60 <= age <= POS_MAX_AGE_S:
            out = {"lat": round(lat, 6), "lon": round(lon, 6),
                   "as_of": datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ET).isoformat(timespec="seconds"),
                   "age_s": int(age), "source": "Signal K GPS", "live": True, "fallback": False}
        elif age is not None:
            out["reason"] = "Signal K fix is %d s old" % int(age)
        else:
            out["reason"] = "no Signal K fix"
    except Exception as e:
        out["reason"] = "Signal K unavailable: " + type(e).__name__
    _POS_CACHE["t"] = now
    _POS_CACHE["v"] = out
    return out


def outside_humidity():
    """Outside RuuviTag relative humidity (%) from the local Signal K server, for the Now header."""
    try:
        d = _get_json(SK_OUTSIDE, timeout=4)
        h = d.get("humidity") or {}
        v = h.get("value")
        if v is None:
            return None
        ts = h.get("timestamp")
        stale = False
        if ts:
            try:
                stale = (datetime.now(timezone.utc) - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() > 1800
            except Exception:
                stale = False
        pct = float(v) * 100 if float(v) <= 1.5 else float(v)
        return {"value_pct": int(round(pct)), "time_utc": ts, "stale": stale}
    except Exception:
        return None


def weather_payload():
    try:
        CACHE.refresh_due()
    except Exception:
        pass
    p = feed_path()
    if not p:
        out = {"ok": True, "available": False, "error": "PassageBot weather feed not found on the boat computer",
               "looked_in": [os.path.basename(os.path.dirname(c)) + "/" + os.path.basename(c) for c in CANDIDATES if c]}
    else:
        try:
            with open(p, encoding="utf-8") as f:
                feed = json.load(f)
            if not isinstance(feed, dict):
                raise ValueError("not an object")
            st = os.stat(p)
            out = {"ok": True, "available": True,
                   "feed_file": os.path.basename(p),
                   "feed_mtime_et": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")}
            out.update(feed)
        except Exception as e:
            out = {"ok": False, "available": False, "error": "PassageBot weather feed unreadable: " + type(e).__name__}
    for key, fn in (("boat_pos", boat_position), ("outside_humidity", outside_humidity), ("inside", inside_temp), ("models", models_block), ("radar", radar_block),
                    ("sunmoon", sunmoon_cached), ("map_pair", map_pair)):
        try:
            out[key] = fn()
        except Exception as e:
            out[key] = None
            out[key + "_error"] = type(e).__name__
    out["server_time_et"] = datetime.now(ET).isoformat(timespec="seconds")
    return out


# ---------------- astronomy (pure Python) ----------------
RAD = math.pi / 180

def _jd(t):  # t: aware datetime
    return t.timestamp() / 86400.0 + 2440587.5

def _from_jd(jd, tz):
    return datetime.fromtimestamp((jd - 2440587.5) * 86400.0, tz)

def sun_pos(jd):
    """Apparent solar RA (deg), declination (deg), ecliptic longitude (deg)."""
    T = (jd - 2451545.0) / 36525.0
    L0 = (280.46646 + T * (36000.76983 + T * 0.0003032)) % 360
    M = 357.52911 + T * (35999.05029 - 0.0001537 * T)
    e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
    C = (math.sin(M * RAD) * (1.914602 - T * (0.004817 + 0.000014 * T))
         + math.sin(2 * M * RAD) * (0.019993 - 0.000101 * T) + math.sin(3 * M * RAD) * 0.000289)
    true_lon = L0 + C
    omega = 125.04 - 1934.136 * T
    lam = true_lon - 0.00569 - 0.00478 * math.sin(omega * RAD)
    eps0 = 23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(omega * RAD)
    ra = math.degrees(math.atan2(math.cos(eps * RAD) * math.sin(lam * RAD), math.cos(lam * RAD))) % 360
    dec = math.degrees(math.asin(math.sin(eps * RAD) * math.sin(lam * RAD)))
    return ra, dec, lam

def _gmst(jd):
    T = (jd - 2451545.0) / 36525.0
    return (280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * T * T - T * T * T / 38710000.0) % 360

def sun_alt(jd, lat, lon):
    ra, dec, _ = sun_pos(jd)
    H = (_gmst(jd) + lon - ra) * RAD
    s = math.sin(lat * RAD) * math.sin(dec * RAD) + math.cos(lat * RAD) * math.cos(dec * RAD) * math.cos(H)
    alt = math.degrees(math.asin(max(-1, min(1, s))))
    # refraction
    if alt > -1:
        alt += (1.02 / math.tan((alt + 10.3 / (alt + 5.11)) * RAD)) / 60
    return alt

def _crossings(day_start_utc, lat, lon, alt0, body_alt):
    """Times (UTC datetimes) where altitude crosses alt0 during the 24 h from day_start_utc."""
    out = []
    step = 300  # s
    t0 = day_start_utc
    prev_t = t0
    prev = body_alt(_jd(prev_t), lat, lon) - alt0
    for k in range(1, int(86400 / step) + 2):
        t = t0 + timedelta(seconds=k * step)
        cur = body_alt(_jd(t), lat, lon) - alt0
        if (prev < 0) != (cur < 0):
            a, b = prev_t, t
            for _ in range(30):
                m = a + (b - a) / 2
                fm = body_alt(_jd(m), lat, lon) - alt0
                if (fm < 0) == ((body_alt(_jd(a), lat, lon) - alt0) < 0):
                    a = m
                else:
                    b = m
            tm = a + (b - a) / 2
            out.append((tm, "rise" if cur > 0 else "set"))
        prev, prev_t = cur, t
    return out

def sun_day(date_local, lat, lon, tz):
    start = datetime(date_local.year, date_local.month, date_local.day, tzinfo=tz).astimezone(timezone.utc)
    res = {}
    for alt0, up, dn in ((-0.833, "sunrise", "sunset"), (-6.0, "dawn", "dusk")):
        for tm, kind in _crossings(start, lat, lon, alt0, sun_alt):
            tl = tm.astimezone(tz)
            if tl.date() == date_local:
                res[up if kind == "rise" else dn] = tl
    return res

# ---------------- moon (Meeus ch. 47, truncated)
def moon_pos(jd):
    T = (jd - 2451545.0) / 36525.0
    Lp = 218.3164477 + 481267.88123421 * T - 0.0015786 * T * T
    D = 297.8501921 + 445267.1114034 * T - 0.0018819 * T * T
    M = 357.5291092 + 35999.0502909 * T - 0.0001536 * T * T
    Mp = 134.9633964 + 477198.8675055 * T + 0.0087414 * T * T
    F = 93.2720950 + 483202.0175233 * T - 0.0036539 * T * T
    terms_l = [(0,0,1,0,6288774),(2,0,-1,0,1274027),(2,0,0,0,658314),(0,0,2,0,213618),
               (0,1,0,0,-185116),(0,0,0,2,-114332),(2,0,-2,0,58793),(2,-1,-1,0,57066),
               (2,0,1,0,53322),(2,-1,0,0,45758),(0,1,-1,0,-40923),(1,0,0,0,-34720),
               (0,1,1,0,-30383),(2,0,0,-2,15327),(0,0,1,2,-12528),(0,0,1,-2,10980),
               (4,0,-1,0,10675),(0,0,3,0,10034),(4,0,-2,0,8548),(2,1,-1,0,-7888),
               (2,1,0,0,-6766),(1,0,-1,0,-5163),(1,1,0,0,4987),(2,-1,1,0,4036)]
    terms_b = [(0,0,0,1,5128122),(0,0,1,1,280602),(0,0,1,-1,277693),(2,0,0,-1,173237),
               (2,0,-1,1,55413),(2,0,-1,-1,46271),(2,0,0,1,32573),(0,0,2,1,17198),
               (2,0,1,-1,9266),(0,0,2,-1,8822),(2,-1,0,-1,8216),(2,0,-2,-1,4324),
               (2,0,1,1,4200)]
    terms_r = [(0,0,1,0,-20905355),(2,0,-1,0,-3699111),(2,0,0,0,-2955968),(0,0,2,0,-569925),
               (0,1,0,0,48888),(0,0,0,2,-3149),(2,0,-2,0,246158),(2,-1,-1,0,-152138)]
    E = 1 - 0.002516 * T - 0.0000074 * T * T
    sl = sb = sr = 0.0
    for d, m, mp, f, c in terms_l:
        sl += c * (E ** abs(m)) * math.sin((d * D + m * M + mp * Mp + f * F) * RAD)
    for d, m, mp, f, c in terms_b:
        sb += c * (E ** abs(m)) * math.sin((d * D + m * M + mp * Mp + f * F) * RAD)
    for d, m, mp, f, c in terms_r:
        sr += c * (E ** abs(m)) * math.cos((d * D + m * M + mp * Mp + f * F) * RAD)
    lam = (Lp + sl / 1e6) % 360
    beta = sb / 1e6
    dist = 385000.56 + sr / 1000.0
    eps = 23.4392911
    l, b, e = lam * RAD, beta * RAD, eps * RAD
    ra = math.degrees(math.atan2(math.sin(l) * math.cos(e) - math.tan(b) * math.sin(e), math.cos(l))) % 360
    dec = math.degrees(math.asin(math.sin(b) * math.cos(e) + math.cos(b) * math.sin(e) * math.sin(l)))
    return ra, dec, dist, lam

def moon_alt(jd, lat, lon):
    ra, dec, dist, _ = moon_pos(jd)
    H = (_gmst(jd) + lon - ra) * RAD
    s = math.sin(lat * RAD) * math.sin(dec * RAD) + math.cos(lat * RAD) * math.cos(dec * RAD) * math.cos(H)
    alt = math.degrees(math.asin(max(-1, min(1, s))))
    hp = math.degrees(math.asin(6378.14 / dist))
    return alt + hp - 0.5833  # topocentric approx: parallax lowers, standard altitude 0.125 deg + semidiameter

def moon_events(start_local, end_local, lat, lon, tz):
    t0 = start_local.astimezone(timezone.utc)
    hours = (end_local - start_local).total_seconds() / 3600
    out = []
    step = 600
    prev_t = t0
    prev = moon_alt(_jd(prev_t), lat, lon)
    k = 1
    while (k - 1) * step <= hours * 3600:
        t = t0 + timedelta(seconds=k * step)
        cur = moon_alt(_jd(t), lat, lon)
        if (prev < 0) != (cur < 0):
            a, b = prev_t, t
            fa = prev
            for _ in range(30):
                m = a + (b - a) / 2
                fm = moon_alt(_jd(m), lat, lon)
                if (fm < 0) == (fa < 0):
                    a, fa = m, fm
                else:
                    b = m
            out.append(((a + (b - a) / 2).astimezone(tz), "rise" if cur > 0 else "set"))
        prev, prev_t = cur, t
        k += 1
    return out

def moon_phase(jd):
    """Returns phase angle 0..360 (0 new, 180 full), illuminated fraction, phase age in days."""
    _, sdec, slam = sun_pos(jd)
    mra, mdec, dist, mlam = moon_pos(jd)
    sra, _, _ = sun_pos(jd)
    # elongation
    cospsi = (math.sin(sdec * RAD) * math.sin(mdec * RAD)
              + math.cos(sdec * RAD) * math.cos(mdec * RAD) * math.cos((sra - mra) * RAD))
    psi = math.acos(max(-1, min(1, cospsi)))
    R = 149598000.0
    i = math.atan2(R * math.sin(psi), dist - R * math.cos(psi))
    frac = (1 + math.cos(i)) / 2
    elong = (mlam - slam) % 360  # 0 new, 180 full
    return elong, frac

def phase_name(elong):
    names = [(11.25, "New moon"), (78.75, "Waxing crescent"), (101.25, "First quarter"), (168.75, "Waxing gibbous"),
             (191.25, "Full moon"), (258.75, "Waning gibbous"), (281.25, "Last quarter"), (348.75, "Waning crescent"), (360.1, "New moon")]
    for lim, n in names:
        if elong < lim:
            return n
    return "New moon"

def next_syzygy(jd_start, target):
    """Next time the moon-sun ecliptic elongation equals target (0 new, 180 full)."""
    def f(jd):
        _, _, slam = sun_pos(jd)
        _, _, _, mlam = moon_pos(jd)
        return ((mlam - slam - target + 180) % 360) - 180
    jd = jd_start
    prev = f(jd)
    step = 0.25
    while jd < jd_start + 40:
        nxt = f(jd + step)
        if prev < 0 <= nxt and abs(nxt - prev) < 90:
            a, b = jd, jd + step
            for _ in range(40):
                m = (a + b) / 2
                if f(m) < 0: a = m
                else: b = m
            return (a + b) / 2
        jd += step
        prev = nxt
    return None


# ---------------- Latest briefing page ----------------
# "On your weather page on the app, make a clickable link to the most recent weather forecast"
# "Make sure it's reachable to guests via https://boat.example.com/"
# Read-only GET pages, open to every visitor (boat Wi-Fi, Tailscale and public Funnel guests alike):
#   /weather/forecast                 the latest PassageBot briefing as a clean mobile page
#   /weather/forecast-vs-boat.png     its Forecast vs Boat graph
#   /api/weather/forecast             small JSON: which briefing is published (used by the Weather tab link)
# Files, pushed by push-weather-feed.sh on the box after each 7 AM / 5 PM briefing:
#   <app dir>/data/passagebot_briefing.txt, passagebot_forecast_vs_boat.png, passagebot_briefing.json
# server.py routes only its own fixed paths (and PassageBot may not edit it), so these routes are added by
# wrapping the app's Handler.do_GET / do_HEAD when the HTTP server object is created at startup. Every other
# path goes to the original handler unchanged. Any error here leaves the original handler in place.

BRIEF_TXT = [os.path.join(BASE, "data", "passagebot_briefing.txt"), os.path.join(BASE, "weather-in", "passagebot_briefing.txt")]
BRIEF_PNG = [os.path.join(BASE, "data", "passagebot_forecast_vs_boat.png"), os.path.join(BASE, "weather-in", "passagebot_forecast_vs_boat.png")]
BRIEF_META = [os.path.join(BASE, "data", "passagebot_briefing.json"), os.path.join(BASE, "weather-in", "passagebot_briefing.json")]
FORECAST_PATHS = ("/weather/forecast", "/weather/forecast/", "/weather/forecast-vs-boat.png", "/api/weather/forecast")


def _first_file(cands):
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


def briefing_info():
    """Which briefing is published: run id, label like 'Sun 20, 7:00 AM ET', graph present."""
    import html as _html  # noqa: F401  (kept local; html used in renderer)
    p = _first_file(BRIEF_TXT)
    meta = {}
    m = _first_file(BRIEF_META)
    if m:
        try:
            with open(m, encoding="utf-8") as f:
                meta = json.load(f) or {}
        except Exception:
            meta = {}
    run = str(meta.get("run") or "")
    out = {"available": bool(p), "run": run or None, "label": None, "graph": bool(_first_file(BRIEF_PNG)),
           "url": "/weather/forecast"}
    if p:
        st = os.stat(p)
        out["updated_et"] = datetime.fromtimestamp(st.st_mtime, ET).isoformat(timespec="seconds")
    mm = None
    if run:
        import re
        mm = re.match(r"(\d{4})-(\d\d)-(\d\d)-(\d\d)(\d\d)", run)
    if mm:
        dt = datetime(int(mm[1]), int(mm[2]), int(mm[3]), int(mm[4]), int(mm[5]), tzinfo=ET)
        h = dt.hour % 12 or 12
        out["label"] = "%s %d, %d:%02d %s ET" % (dt.strftime("%a"), dt.day, h, dt.minute, "AM" if dt.hour < 12 else "PM")
        out["issued_et"] = dt.isoformat(timespec="minutes")
    return out


_DAY_RE = None


_HEAD_PREFIXES = ("WARNINGS", "7-DAY OUTLOOK", "SUN AND MOON", "THUNDERSTORM RISK", "OBSERVATIONS",
                  "WHAT CHANGED", "FORECAST VS BOAT", "OCEAN SWELL", "PREDICTWIND MAP PAIR", "PROTECT FROM")
_SUBHEADS = ("Wind direction", "Wind speed", "Gusts", "Rain and storms", "Lightning", "Timing")


def _briefing_sections(txt):
    """Split briefing.txt into (title, [(heading or None, [lines])])."""
    import re
    global _re
    _re = re
    lines = txt.replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    title = lines.pop(0).strip() if lines else "PassageBot weather briefing"
    secs, cur = [], [None, []]
    for ln in lines:
        s = ln.rstrip()
        st = s.strip()
        core = _re.sub(r"\([^)]*\)", "", st).strip()
        is_head = (st and not st.startswith("-") and ":" not in st and not s.startswith(" ") and len(st) < 90
                   and any(c.isalpha() for c in core)
                   and (core == core.upper() or st.upper().startswith(_HEAD_PREFIXES)))
        if is_head:
            if cur[0] is not None or cur[1]:
                secs.append(cur)
            cur = [st, []]
        else:
            cur[1].append(s)
    if cur[0] is not None or cur[1]:
        secs.append(cur)
    return title, secs


def _render_lines(lines):
    import html as _html
    import re
    global _DAY_RE
    if _DAY_RE is None:
        _DAY_RE = re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{1,2}\b")
    out, in_list = [], False
    for s in lines:
        st = s.strip()
        if not st:
            if in_list:
                out.append("</ul>"); in_list = False
            continue
        if st.startswith("- "):
            if not in_list:
                out.append("<ul>"); in_list = True
            item = st[2:]
            if ":" in item:
                k, v = item.split(":", 1)
                if 0 < len(k) <= 48 and not k.startswith("http"):
                    item = '<span class="k">' + _html.escape(k) + ':</span>' + _html.escape(v)
                else:
                    item = _html.escape(item)
            else:
                item = _html.escape(item)
            out.append("<li>" + item + "</li>")
            continue
        if in_list:
            out.append("</ul>"); in_list = False
        cls = (' class="day"' if _DAY_RE.match(st) else ' class="sub2"' if st in _SUBHEADS
               else ' class="src"' if st.lower().startswith("predictwind map pair") else "")
        out.append("<p" + cls + ">" + _html.escape(st) + "</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


_PAGE_CSS = """
@font-face { font-family: Lato; src: url('/fonts/Lato-Regular.ttf') format('truetype'); font-weight: 400; font-display: swap; }
@font-face { font-family: Lato; src: url('/fonts/Lato-Bold.ttf') format('truetype'); font-weight: 600 800; font-display: swap; }
:root { --bg:#fbfaf7; --card:#ffffff; --ink:#2c3338; --muted:#4a545c; --faint:#7a756c; --grid:#e4dfd6; --teal:#2a7a8a; --navy:#1b4a62; --track:#f1ede5; --shadow:0 1px 2px rgba(44,51,56,.05); }
@media (prefers-color-scheme: dark) { :root { --bg:#0c1822; --card:#122433; --ink:#e3e8ea; --muted:#a3b1ba; --faint:#7d8d98; --grid:#23384a; --teal:#4fb3c2; --navy:#8fb8d6; --track:#182c3c; --shadow:none; } }
:root.night { --bg:#0d0504; --card:rgba(34,13,10,.85); --ink:#e9a08c; --muted:#a86a5a; --faint:#7d4c40; --grid:#3a1a14; --teal:#d9705a; --navy:#e9a08c; --track:rgba(233,160,140,.12); --shadow:0 8px 24px rgba(0,0,0,.5); }
* { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
html, body { margin:0; padding:0; }
body { background:var(--bg); color:var(--ink); font-family:Lato, -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif; -webkit-font-smoothing:antialiased; -webkit-text-size-adjust:100%; }
main { max-width:720px; margin:0 auto; padding:calc(env(safe-area-inset-top) + 12px) 14px calc(env(safe-area-inset-bottom) + 28px); }
.back { display:inline-flex; align-items:center; gap:6px; font-size:15px; font-weight:700; color:var(--teal); text-decoration:none; padding:8px 12px 8px 8px; border-radius:10px; margin:0 0 8px -6px; }
.back:active { background:var(--track); }
.ptitle { font-size:24px; font-weight:750; margin:2px 2px 4px; letter-spacing:-.2px; }
.sub { font-size:13.5px; color:var(--muted); margin:0 2px 14px; line-height:1.4; }
.card { background:var(--card); border:1px solid var(--grid); border-radius:14px; box-shadow:var(--shadow); padding:14px 16px 12px; margin:0 0 12px; }
.card h2 { margin:0 0 8px; font-size:11.5px; font-weight:700; text-transform:uppercase; letter-spacing:1.2px; color:var(--muted); }
.card p { margin:0 0 6px; font-size:15.5px; line-height:1.45; }
.card p.day { font-weight:700; color:var(--navy); margin:12px 0 4px; font-size:16px; }
.card p.day:first-of-type { margin-top:2px; }
.card p.sub2 { font-weight:700; margin:10px 0 3px; }
.card p.src { font-weight:700; color:var(--navy); }
ul { list-style:none; margin:0 0 6px; padding:0; }
li { position:relative; padding:3px 0 3px 14px; font-size:15.5px; line-height:1.45; }
li:before { content:""; position:absolute; left:2px; top:12px; width:5px; height:5px; border-radius:50%; background:var(--teal); opacity:.75; }
li .k { font-weight:700; margin-right:4px; }
.graph { display:block; width:100%; height:auto; border-radius:10px; border:1px solid var(--grid); background:#fff; }
.gnote { font-size:12.5px; color:var(--muted); margin:8px 0 0; }
.foot { text-align:center; margin:18px 0 0; }
.missing { font-size:15.5px; line-height:1.45; }
"""

_PAGE_JS = """
(function () {
  // Same automatic red night palette as the Boat dashboard app: evening to morning civil twilight (sun 6 deg below the
  // horizon) at Example harbor, the app's manual Night/Day choice in localStorage, and ?night=1 / ?night=0.
  function etParts(ts) {
    var o = {};
    new Intl.DateTimeFormat('en-US', { timeZone: 'America/Nassau', hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit' })
      .formatToParts(new Date(ts * 1000)).forEach(function (p) { o[p.type] = p.value; });
    return { y: +o.year, m: +o.month, d: +o.day, h: (+o.hour) % 24 };
  }
  function twilight(nowS, morning) {
    var p = etParts(nowS), rad = Math.PI / 180;
    var n = Math.round((Date.UTC(p.y, p.m - 1, p.d) - Date.UTC(p.y, 0, 1)) / 86400000) + 1;
    var g = 2 * Math.PI / 365 * (n - 1);
    var eq = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.040849 * Math.cos(2 * g) - 0.014615 * Math.sin(2 * g));
    var decl = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
    var lat = __BOAT_DEFAULT_LAT__ * rad, lon = __BOAT_DEFAULT_LON__;
    var c = Math.cos(96 * rad) / (Math.cos(lat) * Math.cos(decl)) - Math.tan(lat) * Math.tan(decl);
    if (c < -1 || c > 1) return null;
    var ha = Math.acos(c) / rad;
    var minutes = 720 - 4 * (lon + (morning ? ha : -ha)) - eq;
    return Math.round(Date.UTC(p.y, p.m - 1, p.d) / 1000 + minutes * 60);
  }
  function apply() {
    var nowS = Date.now() / 1000, dawn = twilight(nowS, true), dusk = twilight(nowS, false), night;
    if (dawn === null || dusk === null) { var h = etParts(nowS).h; night = h >= 20 || h < 6; } else { night = nowS < dawn || nowS >= dusk; }
    var auto = night;
    try {
      var v = JSON.parse(localStorage.getItem('boat-night-manual') || 'null');
      if (v) { if (v.auto !== auto) localStorage.removeItem('boat-night-manual'); else night = !!v.choice; }
    } catch (e) {}
    var q = new URLSearchParams(location.search).get('night');
    if (q === '1') night = true; if (q === '0') night = false;
    document.documentElement.classList.toggle('night', night);
  }
  apply(); setInterval(apply, 60000);
})();
"""


def forecast_page():
    import html as _html
    info = briefing_info()
    p = _first_file(BRIEF_TXT)
    body = []
    title = "Latest weather forecast"
    if p:
        try:
            with open(p, encoding="utf-8") as f:
                txt = f.read()
            t, secs = _briefing_sections(txt)
            sub = _html.escape(t)
            for head, lines in secs:
                inner = _render_lines(lines)
                if head is None and not inner.strip():
                    continue
                card = '<section class="card">' + (('<h2>' + _html.escape(head) + '</h2>') if head else '') + inner
                if head and head.upper().startswith("FORECAST VS BOAT") and info["graph"]:
                    png = _first_file(BRIEF_PNG)
                    v = str(int(os.stat(png).st_mtime)) if png else "0"
                    card += ('<a href="/weather/forecast-vs-boat.png?v=' + v + '" target="_blank" rel="noopener">'
                             '<img class="graph" src="/weather/forecast-vs-boat.png?v=' + v + '" alt="Forecast vs boat graph" loading="lazy"></a>'
                             '<p class="gnote">Tap the graph to open it full size.</p>')
                body.append(card + "</section>")
        except Exception:
            sub = ""
            body.append('<section class="card"><p class="missing">The latest briefing could not be read right now.</p></section>')
    else:
        sub = ""
        body.append('<section class="card"><p class="missing">No PassageBot briefing has been published to the boat yet.</p></section>')
    label = info.get("label")
    meta_line = ("PassageBot briefing, " + _html.escape(label)) if label else "PassageBot briefing"
    page = ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">"
            "<meta name=\"color-scheme\" content=\"light dark\">"
            "<meta name=\"theme-color\" content=\"#fbfaf7\">"
            "<title>Latest weather forecast \u00b7 Boat dashboard</title>"
            "<script>" + _PAGE_JS.replace("__BOAT_DEFAULT_LAT__", repr(float(LAT))).replace("__BOAT_DEFAULT_LON__", repr(float(LON))) + "</" + "script>"
            "<style>" + _PAGE_CSS + "</style></head><body><main>"
            "<a class=\"back\" href=\"/#/weather\">\u2039 Back to Weather</a>"
            "<div class=\"ptitle\">" + _html.escape(title) + "</div>"
            "<div class=\"sub\">" + meta_line + ("<br>" + sub if sub else "") + "</div>"
            + "\n".join(body) +
            "<div class=\"foot\"><a class=\"back\" href=\"/#/weather\">\u2039 Back to Weather</a></div>"
            "</main></body></html>\n")
    return page.encode("utf-8")


def _serve_forecast(h, path):
    if path in ("/weather/forecast", "/weather/forecast/"):
        return h._send(200, forecast_page(), "text/html; charset=utf-8", "no-cache")
    if path == "/api/weather/forecast":
        return h._send(200, json.dumps(briefing_info(), separators=(",", ":")).encode(), "application/json", "no-cache")
    if path == "/weather/forecast-vs-boat.png":
        png = _first_file(BRIEF_PNG)
        if not png:
            return h._send(404, b"not found\n", "text/plain")
        with open(png, "rb") as f:
            return h._send(200, f.read(), "image/png", "no-cache")
    return None


def _install_forecast_routes():
    try:
        import sys
        import http.server
        main_mod = sys.modules.get("__main__")
        if getattr(main_mod, "__file__", "") and os.path.basename(main_mod.__file__) != "server.py":
            return  # imported by a tool, not the running app
        orig_init = http.server.ThreadingHTTPServer.__init__
        if getattr(orig_init, "_boat_forecast_hook", False):
            return

        def _init(self, server_address, RequestHandlerClass, *a, **k):
            try:
                _wrap_handler(RequestHandlerClass)
            except Exception:
                pass
            return orig_init(self, server_address, RequestHandlerClass, *a, **k)
        _init._boat_forecast_hook = True
        http.server.ThreadingHTTPServer.__init__ = _init
    except Exception:
        pass


def _wrap_handler(cls):
    for name in ("do_GET", "do_HEAD"):
        orig = getattr(cls, name, None)
        if orig is None or getattr(orig, "_boat_forecast", False):
            continue

        def make(orig):
            def wrapped(self):
                try:
                    path = self.path.split("?", 1)[0]
                    if path in FORECAST_PATHS:
                        gate = getattr(self, "_funnel_gate", None)
                        if gate is None or not gate():
                            try:
                                _serve_forecast(self, path)
                            except Exception as e:
                                self._send(500, ("error: " + type(e).__name__ + "\n").encode(), "text/plain")
                        return
                except Exception:
                    pass
                return orig(self)
            wrapped._boat_forecast = True
            return wrapped
        setattr(cls, name, make(orig))


_install_forecast_routes()
