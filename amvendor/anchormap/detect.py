"""Stay detection from the Pi helm log (read-only), place naming and per-stay settings. Nothing here writes to the Pi."""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.abspath(__file__))))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import json, math, subprocess, re, sys, datetime as dt
from pathlib import Path
import numpy as np, pandas as pd

ET = "America/Nassau"
import os
ROOT = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps')))
STAYS = ROOT / "stays"
PI = ["timeout", "170", "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=40", "-o", "ProxyCommand=" + (_boat_config.get("BOAT_SSH_PROXY_COMMAND") or "none"), _boat_config.get("BOAT_SSH_TARGET")]
DRAFT_FT = 4.5        # example catamaran draft (depth_bk_ft is below keel)
ROLLER_HT_FT = 4.7    # bow roller above the water (Example anchorage B: 10.8 ft water + 4.7 = 15.5 ft V)
GARMIN = "N2K-can0.3"

# 30-s medians of the whole helm log for a date range (cheap; for drop / anchor-up detection)
DS_PY = r'''
import csv,glob,gzip,os,sys,statistics as st
d0,d1=sys.argv[1],sys.argv[2]
cols=["lat","lon","sog_kn","sk_port_rpm","sk_stbd_rpm","hdg_true_deg","depth_bk_ft"]
w=csv.writer(sys.stdout); w.writerow(["utc"]+cols)
# Dec 7 2026: the Pi gzips older helm logs (read-only gzip.open; .csv and .csv.gz both read)
for p in sorted(glob.glob(os.path.expanduser("~/helm-log/20*.csv"))+glob.glob(os.path.expanduser("~/helm-log/20*.csv.gz"))):
    b=os.path.basename(p)[:10]
    if b<d0 or b>d1: continue
    with (gzip.open(p,"rt",newline="") if p.endswith(".gz") else open(p,newline="")) as f:
        cur=None; acc={c:[] for c in cols}
        for row in csv.DictReader(f):
            u=row.get("utc") or ""
            if len(u)<19: continue
            k=u[:17]+("00" if u[17:19]<"30" else "30")
            if k!=cur:
                if cur: w.writerow([cur]+[ (st.median(acc[c]) if acc[c] else "") for c in cols])
                cur=k; acc={c:[] for c in cols}
            for c in cols:
                v=row.get(c)
                if v not in (None,""):
                    try: acc[c].append(float(v))
                    except ValueError: pass
        if cur: w.writerow([cur]+[ (st.median(acc[c]) if acc[c] else "") for c in cols])
'''


def ssh(args, stdin=None, timeout=200):
    r = subprocess.run(PI + args, input=stdin, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def ll_ft(lat, lon, lat0, lon0):
    return (np.radians(np.asarray(lon) - lon0) * 6371008.8 * math.cos(math.radians(lat0)) * 3.280839895,
            np.radians(np.asarray(lat) - lat0) * 6371008.8 * 3.280839895)


def helm_30s(d0, d1, cache):
    """30-s helm medians for dates d0..d1 (YYYY-MM-DD), cached per day range; today's file is always re-pulled."""
    cache.mkdir(parents=True, exist_ok=True)
    p = cache / f"helm30_{d0}_{d1}.csv"
    today = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    if not p.exists() or d1 >= today:
        code, out, err = ssh(["python3", "-", d0, d1], stdin=DS_PY, timeout=300)
        if code != 0 or out.count("\n") < 10:
            if p.exists(): return _load30(p)
            raise RuntimeError(f"helm downsample failed rc={code} {err[:200]}")
        p.write_text(out)
    return _load30(p)


def _load30(p):
    D = pd.read_csv(p)
    D["t"] = pd.to_datetime(D.utc, utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    return D.dropna(subset=["t"]).sort_values("t").reset_index(drop=True)


ANT_FWD_FT, ANT_STBD_FT = 1.0, 5.0   # same GPS-to-roller shift as make_style_samples / the Storm Report


def roller_xy(D, lat0, lon0):
    x, y = ll_ft(D.lat.values, D.lon.values, lat0, lon0)
    th = np.radians(D.hdg_true_deg.fillna(0).values)
    return x + ANT_FWD_FT * np.sin(th) + ANT_STBD_FT * np.cos(th), y + ANT_FWD_FT * np.cos(th) - ANT_STBD_FT * np.sin(th)


def find_stays(D):
    """Anchor stays from 30-s helm medians: the boat comes off passage speed (< 2 kn) and, from 10 to 70 min later,
    sits within 400 ft (95%) at < 1 kn (80%). Per stay: arrival time, engines-off (both rpm < 50 for 5 min),
    the set pull (highest combined rpm while stopped, before engines off) and anchor-up (>= 2 kn sustained, > 600 ft)."""
    D = D.dropna(subset=["lat", "lon"]).reset_index(drop=True)
    sog = D.sog_kn.fillna(0).values; t = D.t.reset_index(drop=True)
    lat0, lon0 = float(D.lat.median()), float(D.lon.median())
    x, y = roller_xy(D, lat0, lon0)
    pr = D.sk_port_rpm.fillna(0).values; sr = D.sk_stbd_rpm.fillna(0).values
    tv = t.values
    stays = []; i = 1; n = len(D)
    while i < n:
        if sog[i - 1] >= 2.0 and sog[i] < 2.0:
            k = np.flatnonzero((tv >= (t[i] + pd.Timedelta("10min")).to_datetime64()) & (tv <= (t[i] + pd.Timedelta("70min")).to_datetime64()))
            if len(k) >= 90:
                mx, my = np.median(x[k]), np.median(y[k])
                if np.percentile(np.hypot(x[k] - mx, y[k] - my), 95) < 400 and np.mean(sog[k] < 1.0) > 0.8:
                    t_set = None
                    for q in range(i, min(n - 10, i + 120)):
                        if np.all(pr[q:q + 10] < 50) and np.all(sr[q:q + 10] < 50):
                            t_set = t[q]; q_set = q; break
                    if t_set is None: q_set = min(n - 1, i + 30); t_set = t[q_set]
                    w = np.arange(i, q_set + 1); w = w[sog[w] < 1.2]
                    pull = None
                    if len(w):
                        tot = pr[w] + sr[w]; jm = int(np.argmax(tot))
                        if tot[jm] > 2400:
                            je = jm
                            while je + 1 < len(w) and w[je + 1] == w[je] + 1 and tot[je + 1] > 0.6 * tot[jm]: je += 1
                            q = w[je]; pull = dict(t=t[q], lat=float(D.lat[q]), lon=float(D.lon[q]), hdg=float(D.hdg_true_deg[q]), rpm=float(tot[jm]))
                    st0 = next((q for q in range(i, q_set + 1) if sog[q] < 0.6), i)
                    stop = dict(t=t[st0], lat=float(D.lat[st0]), lon=float(D.lon[st0]), hdg=float(D.hdg_true_deg[st0]))
                    m = i + 1; t_up = None
                    while m < n - 4:
                        if sog[m] >= 2.0 and np.all(sog[m:m + 4] >= 1.5) and math.hypot(x[m] - mx, y[m] - my) > 600:
                            t_up = t[m]; break
                        m += 1
                    stays.append(dict(t_arrive=t[i], t_settle=t_set, t_up=t_up, pull=pull, stop=stop))
                    if t_up is None: break
                    i = m + 1; continue
        i += 1
    return stays


def _saved_open_stay(root):
    """Dec 7 2026: the saved stay.json of the open stay (t_up empty), like neighbor_refit.load_current_stay."""
    root = Path(root)
    if not root.exists(): return None
    for d in sorted(root.iterdir()):
        p = d / "stay.json"
        if not d.is_dir() or not p.exists() or d.name.startswith("_"): continue
        try: raw = json.loads(p.read_text())
        except Exception: continue
        if raw.get("t_up") in (None, "None", ""):
            st = {}
            for k in ("t_arrive", "t_settle", "t_drop"):
                st[k] = pd.Timestamp(raw[k]) if raw.get(k) not in (None, "None", "") else pd.NaT
            st["t_up"] = None
            for k in ("lat", "lon", "depth_bk_ft", "water_ft", "V_ft"):
                st[k] = float(raw[k]) if raw.get(k) not in (None, "", "None") else float("nan")
            for k in ("pull", "stop"):
                v = raw.get(k)
                if isinstance(v, dict):
                    v = dict(v)
                    if v.get("t") not in (None, "None", ""): v["t"] = pd.Timestamp(v["t"])
                    for kk in ("lat", "lon", "hdg", "rpm"):
                        if v.get(kk) not in (None, "None", ""): v[kk] = float(v[kk])
                st[k] = v
            st["pin_method"] = raw.get("pin_method", "")
            st["_saved_dir"] = d; st["_saved_raw"] = raw
            return st
    return None


def pick_stay(drop_arg, cache, root=STAYS):
    """drop_arg: 'auto' = latest stay (searches the last 6 days); or a time (ET 'YYYY-MM-DD HH:MM', or ISO UTC
    with Z) = the stay whose drop is nearest that time."""
    now = pd.Timestamp.now(tz=ET)
    if drop_arg == "auto":
        tgt = None; d0 = (now - pd.Timedelta(days=6)).strftime("%Y-%m-%d"); d1 = now.tz_convert("UTC").strftime("%Y-%m-%d")
    else:
        tgt = pd.Timestamp(drop_arg)
        tgt = tgt.tz_localize(ET) if tgt.tzinfo is None else tgt.tz_convert(ET)
        d0 = (tgt - pd.Timedelta(days=1)).tz_convert("UTC").strftime("%Y-%m-%d"); d1 = (tgt + pd.Timedelta(days=4)).tz_convert("UTC").strftime("%Y-%m-%d")
        d1 = min(d1, now.tz_convert("UTC").strftime("%Y-%m-%d"))
    D = helm_30s(d0, d1, cache)
    S = find_stays(D)
    saved = _saved_open_stay(root) if drop_arg == "auto" else None
    if not S and saved is not None:
        # Dec 7 2026: a stay older than the 6-day auto window (Boat dashboard anchored since Nov 27) is still the current
        # stay. Use its saved stay.json (same drop pin, chain and times the report uses) instead of failing.
        sys.stderr.write(f"stay detection: no drop in the last 6 days; using saved open stay {saved['_saved_dir'].name}\n")
        st = dict(saved)
        st["D_stay"] = D[D.t >= st["t_settle"]].dropna(subset=["lat", "lon"]).reset_index(drop=True) if len(D) else D
        return st, D
    if not S: raise SystemExit("no anchor stay found in the helm log for that window")
    st = S[-1] if tgt is None else min(S, key=lambda s: abs((s["t_arrive"] - tgt).total_seconds()))
    # water depth: median depth_bk over the first settled hour + draft
    w = D[(D.t >= st["t_settle"]) & (D.t <= st["t_settle"] + pd.Timedelta("60min"))]
    dbk = float(w.depth_bk_ft.median()) if w.depth_bk_ft.notna().any() else 8.0
    st["depth_bk_ft"] = round(dbk, 1); st["water_ft"] = round(dbk + DRAFT_FT, 1); st["V_ft"] = round(dbk + DRAFT_FT + ROLLER_HT_FT, 1)
    st["t_drop"] = (st["pull"]["t"] - pd.Timedelta("3min")) if st.get("pull") else st["stop"]["t"]
    st["lat"], st["lon"] = st["stop"]["lat"], st["stop"]["lon"]   # provisional origin; set_pin() refines it
    end = st["t_up"] if st["t_up"] is not None else D.t.iloc[-1]
    st["D_stay"] = D[(D.t >= st["t_settle"]) & (D.t <= end)].dropna(subset=["lat", "lon"]).reset_index(drop=True)
    return st, D


def swing_chain_estimate(st):
    """Fallback when the owner's chain length isn't on file: the smallest circle holding every roller fix of the stay
    has radius ~ the chain's horizontal reach; rode = sqrt(R^2 + V^2), rounded up to 5 ft."""
    from shapely.geometry import MultiPoint
    from shapely import minimum_bounding_radius
    S = st["D_stay"]
    if st.get("t_up") is not None: S = S[S.t <= st["t_up"] - pd.Timedelta("15min")]   # not the chain-up / departure
    if "sog_kn" in S: S = S[S.sog_kn.fillna(0) < 1.0]
    x, y = roller_xy(S, st["lat"], st["lon"])
    r = np.hypot(x - np.median(x), y - np.median(y)); k = r <= np.percentile(r, 99); x, y = x[k], y[k]   # drop GPS spikes
    R = float(minimum_bounding_radius(MultiPoint(np.c_[x, y]))) - 5.0   # less GPS noise
    # the swing radius is only a LOWER bound on the reach (in light air the chain lies on the bottom), so the
    # assumed chain is the larger of the swing estimate and a 5:1 scope of roller-to-seabed
    sw = float(5 * math.ceil(math.hypot(max(R, 20.0), st["V_ft"]) / 5)); sc = float(5 * math.ceil(5 * st["V_ft"] / 5))
    if sc >= sw:
        return sc, round(R), f"5:1 scope of {st['V_ft']:.0f} ft roller-to-seabed (swing only shows >= {sw:.0f} ft)"
    return sw, round(R), f"estimated from the swing (reach {round(R)} ft)"


def set_pin(st, chain_ft):
    """Drop pin = end-of-set-pull roller + the chain's horizontal reach along the heading (the bow points at the hook
    while backing down on it); without a set pull, the roller where the forward way came off."""
    reach = math.sqrt(max(chain_ft ** 2 - st["V_ft"] ** 2, 1.0))
    p = st.get("pull")
    if p:
        lat0, lon0 = p["lat"], p["lon"]
        rx, ry = roller_xy(pd.DataFrame({"lat": [p["lat"]], "lon": [p["lon"]], "hdg_true_deg": [p["hdg"]]}), lat0, lon0)
        hx, hy = rx[0] + reach * math.sin(math.radians(p["hdg"])), ry[0] + reach * math.cos(math.radians(p["hdg"]))
        method = f"end of set pull {p['t'].strftime('%-I:%M %p')} + {reach:.0f} ft reach along {p['hdg']:.0f}°T"
    else:
        s_ = st["stop"]; lat0, lon0 = s_["lat"], s_["lon"]
        rx, ry = roller_xy(pd.DataFrame({"lat": [lat0], "lon": [lon0], "hdg_true_deg": [s_["hdg"]]}), lat0, lon0)
        hx, hy = rx[0], ry[0]; method = f"roller where the way came off, {s_['t'].strftime('%-I:%M %p')}"
    st["lat"] = lat0 + math.degrees(hy / 3.280839895 / 6371008.8)
    st["lon"] = lon0 + math.degrees(hx / 3.280839895 / 6371008.8 / math.cos(math.radians(lat0)))
    st["pin_method"] = method
    return st


def chain_from_notes(st):
    """the owner's chain length if an anchorages/*.json note lies within 0.3 nm of the drop on the drop's date."""
    for p in sorted((ROOT / "anchorages").glob("*.json")):
        try: J = json.loads(p.read_text())
        except Exception: continue
        if not str(J.get("date", "")) == st["t_drop"].strftime("%Y-%m-%d"): continue
        h = J.get("hook") or J.get("refined_anchor") or {}
        if "lat" in h and math.hypot((h["lat"] - st["lat"]) * 364567, (h["lon"] - st["lon"]) * 334400) < 0.3 * 6076:
            if J.get("rode_ft"): return float(J["rode_ft"]), f"the owner's note {p.name}"
    return None, None


def place_name(lat, lon, cache):
    """Nearest named place/beach/bay/cay from OSM (Overpass), cached; falls back to coordinates."""
    cache.mkdir(parents=True, exist_ok=True)
    p = cache / f"place_{lat:.3f}_{lon:.3f}.json"
    if not p.exists():
        q = (f'[out:json][timeout:40];(node["place"]["name"](around:4000,{lat},{lon});node["natural"~"beach|bay|cape"]["name"](around:4000,{lat},{lon});'
             f'way["natural"~"beach|bay"]["name"](around:4000,{lat},{lon});way["place"~"island|islet"]["name"](around:6000,{lat},{lon}););out center tags;')
        from anchormap.core import overpass
        overpass(q, p)
    try:
        E = json.loads(p.read_text())["elements"]
    except Exception:
        return f"{abs(lat):.3f}{'N' if lat >= 0 else 'S'} {abs(lon):.3f}{'W' if lon < 0 else 'E'}"
    best = None
    for e in E:
        la = e.get("lat") or (e.get("center") or {}).get("lat"); lo = e.get("lon") or (e.get("center") or {}).get("lon")
        if la is None: continue
        d = math.hypot((la - lat) * 364567, (lo - lon) * 334400)
        tg = e.get("tags", {})
        w = 1.0 if tg.get("natural") in ("beach", "bay") else (1.3 if tg.get("place") in ("island", "islet") else 1.6)
        if best is None or d * w < best[0]: best = (d * w, tg.get("name"))
    return best[1] if best else f"{lat:.3f} {lon:.3f}"


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "", s.title())[:40] or "Anchorage"
