"""Neighbor anchors for the Boat dashboard app Anchor page (rebuilt Dec 16, 2026, 7:09 PM ET, the owner: "start over from scratch").

One pipeline, driven by the saved anchormap routine (vendored copy in ~/boat-dashboard-app/amvendor, math unchanged):

1. Discovery (anchormap README rule 4, Nov 22): every boat with a stopped AIS fix (SOG < 0.5 kn, or AIS nav status
   anchored/moored) in the AIS log, within the Anchor map's AIS range (3 nm of our anchor, the map's own scope).
   Never hand-picked. Our own MMSI is excluded.
2. Fit (the owner, Dec 15 9:32 PM: the saved routine's math only): core.boat_fit -> core.refine_neighbor (prior via
   _sc_anchor/_edge_prior, refine_lib.refine_boat, circle = 99th pct of swing bow distances, rode_estimate),
   core.assert_circle_fits. If refine_boat has no feasible region, refine_neighbor's own first stage (the prior) is
   used. No size limit on the circle (the owner, Dec 16 7:08 PM: NEIGHBOR 31 is a huge freighter).
3. Registry: a boat that has been fitted stays a neighbor with her anchor, circle, rode and track on every run
   (no dependence on the live "likely anchored" flag). A refit that fails keeps her last fit. A boat with no new
   fixes (AIS dark) keeps her fit, and is marked dark after 30 min (the owner, Nov 22: "AIS dark since <time>").
4. Removal, only for boats that left:
   - the owner, Dec 16 3:10 PM: 30+ min outside max(2 x swing radius, 300 ft) around her computed anchor.
   - the owner, Dec 16 5:55 PM: a stale (not heard 10 min) boat whose last SOG was over 2 kn drops at once
     (for a registered neighbor: when that last fix is also outside her area).
   Boats that go quiet at anchor are NOT removed (no age limit). Since Dec 16 8:01 PM discovery reads the whole
   stay's AIS log, from PRE_ARRIVAL_DAYS before our drop, so boats dark since before the last 24 h (NEIGHBOR 50) stay.
   A new stay (our anchor moves more than 0.5 nm, anchormap DISC_R_FT) starts a new registry.
Runs as a separate process at nice 19 and idle I/O priority, at most every 60 min (was 10 min; 30 min from Dec 22, 2026 to reduce CPU spikes that caused audio dropouts; 60 min from Dec 26, 2026 because each run took ~4 min of CPU and 1+ GB RAM and the Pi was overheating); writes ~/boat-dashboard-app/data/neighbor_anchors.json.
Read-only toward all boat data.
"""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.abspath(__file__))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import json, math, os, sys, time, glob, threading, subprocess, urllib.request

HERE = os.environ.get("NB_APP_DIR") or os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "amvendor")
LIBS = os.path.join(HERE, "amvendor_libs")
OUT = os.environ.get("NB_OUT") or os.path.join(HERE, "data", "neighbor_anchors.json")
H = os.path.expanduser("~")
EVERY_S = int(os.environ.get("NB_EVERY_S", "3600"))
WINDOW_H = 24                    # fit window for boats heard in the last 24 h (discovery reads the whole stay)
# "add NEIGHBOR 50 back and keep AIS-dark anchored boats past 24 hours". Discovery scans the
# whole stay's AIS log, plus PRE_ARRIVAL_DAYS before our drop so boats already anchored when we arrived (NEIGHBOR 50,
# here since at least Nov 22) are found. Older (finished) log days are prefiltered once and cached in data/nb_cache.
PRE_ARRIVAL_DAYS = 6
CACHE_DIR = os.path.join(HERE, "data", "nb_cache")
BOX_FT = 10 * 6076.12            # rows cached: within 10 nm of our anchor (departure checks need fixes beyond 3 nm)
AIS_COLS = ["utc", "mmsi", "name", "lat", "lon", "sog_kn", "cog_true_deg", "heading_true_deg", "nav_status",
            "range_nm", "bearing_true_deg", "length_ft", "beam_ft", "ship_type"]
MAP_RANGE_FT = 3 * 6076.12       # the Anchor map's AIS range (ais_state_ext.RANGE_FT)
STOP_SOG_KN = 0.5                # anchormap discover(): stopped fix
STALE_S = 600                    # map stale rule: not heard for 10 min
DARK_S = 1800                    # anchormap DARK_MIN: AIS dark after 30 min
DEPART_MIN_R_FT = 300.0          # local area = max(2 x swing radius, 300 ft)
DEPART_MIN_OUT_S = 1800          # 30+ min outside
UNDERWAY_KN = 2.0                # stale underway boats (last SOG over 2 kn) drop quickly
NEW_STAY_FT = 0.5 * 6076.1       # anchormap DISC_R_FT
TRACK_MAX_PTS = 400
STAY = {  # fallback anchorage; set the default location in config.json
    "lat": float(_boat_config.get("BOAT_DEFAULT_LAT")), "lon": float(_boat_config.get("BOAT_DEFAULT_LON")),
    "t_drop": "2026-11-27 10:53:00-05:00", "t_settle": "2026-11-27 11:01:00-05:00",
    "V_ft": 18.7, "water_ft": 14.0, "chain_ft": 105.0, "place": _boat_config.get("BOAT_DEFAULT_PLACE"),
}
FT_PER_DEG = 111320 * 3.280839895
# neighbor colors as the Example anchorage C anchor-watch map (anchormap core.py COL, then _PAL in
# discovery order). Assigned once per boat and carried in the registry, so a boat keeps her color between refreshes.
NB_COL = {"NEIGHBOR 17": "#1f5f8b", "NEIGHBOR 18": "#b36b00", "NEIGHBOR 1": "#00838f", "NEIGHBOR 19": "#6b3fa0", "NEIGHBOR 5": "#c1121f",
          "NEIGHBOR 20": "#e76f51", "NEIGHBOR 21": "#8a5a44", "NEIGHBOR 22": "#4a4e69", "NEIGHBOR 16": "#b36b00",
          "NEIGHBOR 50": "#6b3fa0", "NEIGHBOR 48": "#2f7d32",
          "NEIGHBOR 31": "#1f5f8b"}   # NEIGHBOR 17 on the Example anchorage C map is NEIGHBOR 31
NB_PAL = ["#2f7d32", "#c0392b", "#1f5fa8", "#8e44ad", "#d35400", "#16a085", "#7f8c8d", "#b8860b"]


def local_radius(r_ft):
    return max(2.0 * float(r_ft or 0), DEPART_MIN_R_FT)


def compute():
    sys.path.insert(0, LIBS)
    sys.path.insert(0, VENDOR)
    sys.path.insert(0, HERE)
    import warnings
    warnings.filterwarnings("ignore")
    import numpy as np, pandas as pd
    import anchormap.core as AM
    from anchormap import refine_lib as RL
    import storm_charts as SC
    from pathlib import Path
    import anchor_ext, drag_ext, ais_state_ext

    ET = "America/Nassau"
    t_start = time.time()
    try:
        ra = json.load(open(H + "/aquamap-relay/refined_anchor.json"))
    except Exception:
        ra = {}
    anc = {}
    if ra.get("lat") is None:
        try:
            alat_, alon_, _ = anchor_ext.anchor_fix()
            anc = {"lat": alat_, "lon": alon_}
        except Exception:
            anc = {}
    ALAT = float(ra.get("lat") or anc.get("lat"))
    ALON = float(ra.get("lon") or anc.get("lon"))
    assumed = float(ra.get("reach_p50_ft") or 65.0)   # = neighbor_reach_prior: Boat dashboard's refined median reach
    me = None
    try:
        me = ais_state_ext._self_mmsi()
    except Exception:
        me = None

    st = {"lat": STAY["lat"], "lon": STAY["lon"], "t_drop": pd.Timestamp(STAY["t_drop"]),
          "t_settle": pd.Timestamp(STAY["t_settle"]), "t_up": None, "V_ft": STAY["V_ft"],
          "water_ft": STAY["water_ft"], "pin_method": ""}
    AM.configure("/tmp/amvendor_stay", st, STAY["chain_ft"], "", STAY["place"])
    AM.QUIET = True
    AM.DROP_LAT, AM.DROP_LON = ALAT, ALON   # frame origin = our anchor

    now = pd.Timestamp.now(tz=ET)
    now_s = time.time()
    now_utc = pd.Timestamp.now(tz="UTC")
    start = (pd.Timestamp(STAY["t_drop"]) - pd.Timedelta(days=PRE_ARRIVAL_DAYS)).tz_convert("UTC")
    days = [d.strftime("%Y-%m-%d") for d in pd.date_range(start.normalize(), now_utc.normalize(), freq="D")]
    wdays = [d.strftime("%Y-%m-%d") for d in pd.date_range(pd.Timestamp(STAY["t_settle"]).tz_convert("UTC").normalize(), now_utc.normalize(), freq="D")]
    os.makedirs(CACHE_DIR, exist_ok=True)
    recent = {now_utc.strftime("%Y-%m-%d"), (now_utc - pd.Timedelta(days=1)).strftime("%Y-%m-%d")}
    dlat_box = BOX_FT / FT_PER_DEG
    dlon_box = BOX_FT / (FT_PER_DEG * math.cos(math.radians(ALAT)))

    def cached(kind, p, d, build):
        st_ = os.stat(p)
        cp = os.path.join(CACHE_DIR, f"{kind}-{d}-{int(st_.st_mtime)}-{st_.st_size}-{round(ALAT, 3)}_{round(ALON, 3)}.pkl")
        if d not in recent and os.path.exists(cp):
            try:
                return pd.read_pickle(cp)
            except Exception:
                pass
        df = build(p)
        if d not in recent:
            for old in glob.glob(os.path.join(CACHE_DIR, f"{kind}-{d}-*.pkl")):
                try:
                    os.remove(old)
                except Exception:
                    pass
            try:
                df.to_pickle(cp)
            except Exception:
                pass
        return df

    def ais_build(p):
        df = pd.read_csv(p, dtype={"mmsi": str}, low_memory=False, usecols=lambda c: c in AIS_COLS)
        la = pd.to_numeric(df["lat"], errors="coerce"); lo = pd.to_numeric(df["lon"], errors="coerce")
        return df[((la - ALAT).abs() <= dlat_box) & ((lo - ALON).abs() <= dlon_box)].reset_index(drop=True)

    # ---- AIS: log (whole stay + PRE_ARRIVAL_DAYS) + live Signal K latest fix per boat
    rows = []
    for d in days:
        for p in (f"{H}/ais-log/{d}.csv", f"{H}/ais-log/{d}.csv.gz"):
            if os.path.exists(p):
                try:
                    rows.append(cached("ais", p, d, ais_build))
                except Exception as ex:
                    sys.stderr.write(f"ais log {p}: {ex}\n")
    A = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["utc", "mmsi", "lat", "lon"])
    live = []
    try:
        vs = json.load(urllib.request.urlopen("http://localhost:3000/signalk/v1/api/vessels", timeout=8))
        for k, v in vs.items():
            if not isinstance(v, dict) or k == "self":
                continue
            m = str(v.get("mmsi") or k.replace("urn:mrn:imo:mmsi:", "").replace("urn:mrn:signalk:uuid:", ""))
            nav = v.get("navigation") or {}
            pos = nav.get("position") or {}
            pv = pos.get("value") or {}
            if pv.get("latitude") is None:
                continue
            sog = (nav.get("speedOverGround") or {}).get("value")
            hdg = (nav.get("headingTrue") or {}).get("value")
            ns = (nav.get("state") or {}).get("value")
            live.append({"utc": pos.get("timestamp"), "mmsi": m, "name": v.get("name"), "lat": pv["latitude"],
                         "lon": pv["longitude"], "sog_kn": None if sog is None else float(sog) * 1.943844,
                         "heading_true_deg": None if hdg is None else math.degrees(float(hdg)),
                         "nav_status": ns})
    except Exception:
        pass
    if live:
        A = pd.concat([A, pd.DataFrame(live)], ignore_index=True)
    A["mmsi"] = A["mmsi"].astype(str)
    A["t"] = pd.to_datetime(A.utc, utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    for c in ["lat", "lon", "sog_kn", "cog_true_deg", "heading_true_deg", "range_nm", "bearing_true_deg", "length_ft", "beam_ft"]:
        if c not in A.columns:
            A[c] = np.nan
        A[c] = pd.to_numeric(A[c], errors="coerce")
    if "nav_status" not in A.columns:
        A["nav_status"] = None
    A = A.dropna(subset=["t", "lat", "lon"]).sort_values("t").drop_duplicates(["mmsi", "t"])
    A = A[A.t >= start.tz_convert(ET)]
    if me:
        A = A[A.mmsi != str(me)]
    A["x"], A["y"] = AM.xy_ft(A.lat.values, A.lon.values)
    # live rows carry no logged range/bearing; boat_fit rounds the last range (NaN crashed it). Fill from x/y.
    _miss = A.range_nm.isna()
    if _miss.any():
        A.loc[_miss, "range_nm"] = np.hypot(A.loc[_miss, "x"], A.loc[_miss, "y"]) / 6076.12
    _mb = A.bearing_true_deg.isna()
    if _mb.any():
        A.loc[_mb, "bearing_true_deg"] = (np.degrees(np.arctan2(A.loc[_mb, "x"], A.loc[_mb, "y"])) + 360) % 360
    A["stopped"] = (A.sog_kn < STOP_SOG_KN) | A.nav_status.astype(str).str.strip().str.lower().isin(["anchored", "moored"])

    # ---- wind (10-min circular means of measured wind, helm log), as anchormap main()
    cols = ("utc", "awa_deg", "aws_kn", "hdg_true_deg")
    hs = []
    t_set_utc = pd.Timestamp(STAY["t_settle"]).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S")

    def helm_build(p):
        df = pd.read_csv(p, low_memory=False, usecols=lambda c: c in cols)
        df = df[df.utc.astype(str) >= t_set_utc]
        return df.reset_index(drop=True)
    for d in wdays:
        for p in sorted(glob.glob(f"{H}/helm-log/{d}*.csv") + glob.glob(f"{H}/helm-log/{d}*.csv.gz")):
            try:
                hs.append(cached("helm", p, d, helm_build))
            except Exception:
                pass
    Hh = pd.concat(hs, ignore_index=True)
    Hh["t"] = pd.to_datetime(Hh.utc, utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    for c in ["awa_deg", "aws_kn", "hdg_true_deg"]:
        Hh[c] = pd.to_numeric(Hh[c], errors="coerce")
    Hh = Hh.dropna(subset=["t"]).sort_values("t").drop_duplicates("t")
    ww = Hh[Hh.t >= AM.T_SETTLE].dropna(subset=["awa_deg", "hdg_true_deg"]).set_index("t")
    rad = np.radians((ww.hdg_true_deg + ww.awa_deg) % 360)
    sn, cs_ = np.sin(rad).resample("10min").mean(), np.cos(rad).resample("10min").mean()
    AM.WIND10 = ((np.degrees(np.arctan2(sn, cs_)) + 360) % 360).dropna()
    AM.WIND10_KN = ww.aws_kn.resample("10min").median().reindex(AM.WIND10.index)
    AM._WIND_HELM = Hh   # wind_over_interval (cluster_rule_override) reads Boat dashboard's helm wind from here

    dims = {}
    try:
        dp = os.path.join(VENDOR, "ais_dims.json")
        dims = SC.load_ais_dims(Path(dp)) if os.path.exists(dp) else {}
    except Exception:
        dims = {}
    try:
        doc = json.load(open(H + "/ais-log/static_dims.json"))
        dims = SC.ingest_dims_from_static_sidecar(dims, doc, now.to_pydatetime(), path=Path("/tmp/amvendor_dims.json"))
    except Exception:
        pass
    uk = None
    try:
        uk = drag_ext.under_keel()
    except Exception:
        uk = None

    # ---- carried state: registry of neighbors, removed boats
    try:
        prev = json.load(open(OUT))
    except Exception:
        prev = {}
    if prev.get("version") != 2:
        prev = {}   # first run of the rebuilt pipeline: start a clean registry from the AIS log
    pa = prev.get("anchor") or {}
    if pa.get("lat") is not None and math.hypot((float(pa["lat"]) - ALAT) * FT_PER_DEG,
                                                (float(pa["lon"]) - ALON) * FT_PER_DEG * math.cos(math.radians(ALAT))) > NEW_STAY_FT:
        prev = {}   # new stay
    reg = dict(prev.get("boats") or {})
    removed = dict(prev.get("removed") or {})
    skipped = {}

    def ep(t):
        return float(pd.Timestamp(t).timestamp())

    def ll_of(x, y):
        la, lo = AM.ll(x, y)
        return round(float(la), 7), round(float(lo), 7)

    def track_ll(bb):
        tr = bb[["lat", "lon"]].values
        if len(tr) > TRACK_MAX_PTS:
            tr = tr[np.linspace(0, len(tr) - 1, TRACK_MAX_PTS).round().astype(int)]
        return [[round(float(a), 6), round(float(o), 6)] for a, o in tr]

    def track_times(bb):
        # Dec 20, 2026 (the owner: track toggle should also change all other boats): epoch seconds of the same
        # fixes track_ll() keeps, same order and downsampling, so track_t[i] is the time of track[i].
        idx = np.linspace(0, len(bb) - 1, TRACK_MAX_PTS).round().astype(int) if len(bb) > TRACK_MAX_PTS else np.arange(len(bb))
        return [int(ep(t)) for t in bb["t"].values[idx]]

    def prior_fit(nm, near, t_now):
        """refine_neighbor's own first stage (Storm Report prior via _sc_anchor / _edge_prior) when refine_lib.refine_boat
        finds no feasible region. Same circle rule: 99th pct of swing bow distances, up to 5 ft. No size limit."""
        rec, sb, before, fit, med = AM.boat_fit(nm, near, dims, None)
        if len(sb) < AM.SWING_MIN_FIXES:
            raise RuntimeError(f"too few settled fixes ({len(sb)})")
        t0 = AM.swing_start(sb.t)
        sbs = sb[sb.t >= t0]
        wv = np.radians(AM.wind_at(sbs.t.values))
        wf = (math.degrees(math.atan2(np.sin(wv).mean(), np.cos(wv).mean())) + 360) % 360
        cur = AM._sc_anchor(sbs, nm, wf, t_now, assumed)
        u = cur["uncertainty_ft"]
        prior = dict(cx=cur["x_ft"], cy=cur["y_ft"], method=cur["method"])
        prior = AM._edge_prior(nm, sbs, cur) or prior
        b = near[(near.t >= t0) & (near.t <= t_now)].sort_values("t")
        D = SC.dims_for_mmsi(dims, AM.BOATS.get(nm)) if AM.BOATS.get(nm) else None
        fb_, fc_ = SC.from_bow_center_ft(D) if SC.dims_are_usable(D) else (0.0, 0.0)
        c = np.array([prior["cx"], prior["cy"]])
        bx, by, _ = RL.bow_xy(b, fb_, fc_, anchor=c)
        dd = np.hypot(bx - c[0], by - c[1])
        r = float(max(5.0, np.ceil(np.percentile(dd, 99) / 5) * 5))
        try:
            rode = RL.rode_estimate(float(np.percentile(dd, 99)), RL.reach_limits(nm)[0])
        except Exception:
            rode = {}
        # uncertainty of the prior anchor (Storm Report fit), as main() draws it when there is no refine_lib region
        unc = dict(up=float(u["upwind"]), cr=float(u["crosswind"]), axis=float(u["major_axis_deg"]))
        return dict(cx=float(prior["cx"]), cy=float(prior["cy"]), r=r, rode=rode or {}, n_fixes=int(len(b)), unc=unc,
                    t_swing0=t0, prior={"method": "prior only (refine_boat found no feasible region): " + str(prior.get("method"))},
                    circle_check=None), sb

    def fit_one(nm, near, t_now):
        rec, sb, before, fit, med = AM.boat_fit(nm, near, dims, None)
        if len(sb) < AM.SWING_MIN_FIXES:
            raise RuntimeError(f"too few settled fixes ({len(sb)})")
        try:
            rr = AM.refine_neighbor(nm, near, sb, dims, assumed, t_now)
        except ValueError:
            return prior_fit(nm, near, t_now) + (None, None)
        if int(rr.get("n_fixes") or 0) < AM.SWING_MIN_FIXES:
            raise RuntimeError(f"too few swing fixes ({rr.get('n_fixes')})")
        note = None
        try:
            AM.assert_circle_fits(nm, rr)
        except AssertionError as ex:
            note = str(ex)
        return rr, sb, note, rec

    def depart_check(m, e, bb):
        """every fix since her last fix inside max(2 x r, 300 ft) of her anchor is outside,
        and the first of those is 30+ min old."""
        try:
            t0 = pd.Timestamp(e.get("t_swing0"))
            if t0.tzinfo is None:
                t0 = t0.tz_localize(ET)
            bb = bb[bb.t >= t0]
        except Exception:
            pass
        if bb.empty:
            return None
        ax, ay = AM.xy_ft(np.array([float(e["lat"])]), np.array([float(e["lon"])]))
        d = np.hypot(bb.x.values - float(ax[0]), bb.y.values - float(ay[0]))
        R = local_radius(e.get("r_ft"))
        ins = np.flatnonzero(d <= R)
        out = bb.iloc[ins[-1] + 1:] if len(ins) else bb
        if out.empty:
            return None
        left = out.t.iloc[0]
        if now - left < pd.Timedelta(seconds=DEPART_MIN_OUT_S):
            return None
        return {"rule": "the owner Dec 16 3:10 PM: 30+ min outside max(2 x swing radius, 300 ft) of her anchor",
                "left_at": str(left), "radius_ft": round(R), "last_dist_ft": round(float(d[-1]))}

    groups = {m: g for m, g in A.groupby("mmsi")}
    # tenders (name starting "T/T ", "TT " or "TENDER ", or AIS ship type tender) are never
    # discovered or fitted as anchored neighbors; one already in the registry is dropped.
    tender_ids = set()
    for m, bb in groups.items():
        nn_ = bb["name"].dropna() if "name" in bb.columns else []
        nm_ = str(nn_.iloc[-1]).strip().upper() if len(nn_) else ""
        st_ = ""
        if "ship_type" in bb.columns:
            ss_ = bb["ship_type"].dropna()
            st_ = str(ss_.iloc[-1]).strip().lower() if len(ss_) else ""
        if nm_.startswith(("T/T ", "TT ", "TENDER ")) or "tender" in st_:
            tender_ids.add(m)
    for m in tender_ids:
        if m in reg:
            reg.pop(m, None)
        skipped[m] = {"name": None, "reason": "tender: never treated as anchored"}
    for m, bb in groups.items():
        if m in tender_ids:
            continue
        bb = bb.sort_values("t")
        name = None
        nn = bb["name"].dropna() if "name" in bb.columns else []
        if len(nn):
            name = str(nn.iloc[-1]).strip() or None
        lastrow = bb.iloc[-1]
        last = {"t": int(ep(lastrow.t)), "lat": round(float(lastrow.lat), 7), "lon": round(float(lastrow.lon), 7),
                "hdg": None if pd.isna(lastrow.heading_true_deg) or lastrow.heading_true_deg >= 360 else round(float(lastrow.heading_true_deg)),
                "sog": None if pd.isna(lastrow.sog_kn) else round(float(lastrow.sog_kn), 2)}
        if lastrow.get("heading_true_deg") is None or last["hdg"] is None:
            cg = lastrow.get("cog_true_deg")
            if cg is not None and not pd.isna(cg):
                last["hdg"] = round(float(cg))
        near = bb[np.hypot(bb.x, bb.y) <= MAP_RANGE_FT]
        # A boat heard in the last 24 h is fitted on her last 24 h of fixes, as before (Pi CPU). Only a boat that has been
        # AIS dark longer than that is fitted on her whole logged stay (the owner, Dec 16 8:01 PM: NEIGHBOR 50).
        if len(bb) and bb.t.max() >= now - pd.Timedelta(hours=WINDOW_H):
            near = near[near.t >= now - pd.Timedelta(hours=WINDOW_H)]
        rm = removed.get(m)
        if rm and rm.get("left_at"):
            near = near[near.t > pd.Timestamp(rm["left_at"])]   # only fixes after she left can make a new anchor
        e = reg.get(m)
        if e is not None:
            e["last"] = last
            e["name"] = name or e.get("name")
        stops = near[near.stopped]
        if not len(stops):
            continue
        t_end = stops.t.max()
        hist = near[near.t <= t_end]
        if e is not None and int(e.get("fit_upto") or 0) >= int(ep(t_end)) and not rm and "unc" in e:
            continue   # no new fixes since her last fit (AIS dark or unchanged): keep it
        nm = ((name or m) + "#" + m).upper()
        AM.BOATS[nm] = m
        if os.environ.get("NB_DEBUG"):
            sys.stderr.write(f"fit {nm} hist={len(hist)} stops={len(stops)} t+{time.time() - t_start:.0f}s\n"); sys.stderr.flush()
        try:
            if len(hist) < AM.SWING_MIN_FIXES:
                raise RuntimeError(f"too few fixes ({len(hist)})")
            rr, sb, note, rec = fit_one(nm, hist, t_end)
        except Exception as ex:
            reason = f"{type(ex).__name__}: {ex}"[:160]
            if e is not None:
                e["held_reason"] = reason   # keep her last fit
                continue
            # Not fittable at her last stop (a short stop, then dark): if she sat at an earlier spot in the window, fit
            # that stay with the same routine, so the departure rule can see that she left it (as the 3:10 PM helper did).
            rr = None
            try:
                lp = hist.iloc[-1]
                far = stops[np.hypot(stops.x - float(lp.x), stops.y - float(lp.y)) > DEPART_MIN_R_FT]
                if len(far) >= AM.SWING_MIN_FIXES:
                    t_end = far.t.max()
                    hist = near[near.t <= t_end]
                    rr, sb, note, rec = fit_one(nm, hist, t_end)
            except Exception:
                rr = None
            if rr is None:
                if len(stops) >= AM.SWING_MIN_FIXES:
                    skipped[m] = {"name": name, "reason": reason}
                continue
        if note and e is not None and not e.get("check_note"):
            e["held_reason"] = note   # keep her last fit that passed the routine's circle check
            continue
        # anchormap main(), the owner Nov 25: in a steady breeze (8+ kn, steady direction) and without a wide swing,
        # her AIS fixes are the stretched downwind edge and the hook sits upwind (cluster_rule_override). Same call.
        dwe = False
        if rec is not None and rr.get("bow_xy") is not None:
            try:
                bx_, by_ = rr["bow_xy"]
                b_ = hist[(hist.t >= rr["t_swing0"]) & (hist.t <= t_end)].sort_values("t")
                if len(b_) == len(bx_):
                    sb2 = pd.DataFrame({"t": b_.t.values, "x": np.asarray(bx_, float), "y": np.asarray(by_, float),
                                        "heading_true_deg": b_.heading_true_deg.where(b_.heading_true_deg < 360).values})
                    sb2["t"] = pd.to_datetime(sb2.t, utc=True).dt.tz_convert(ET)
                    arc = rec.get("arc_deg")
                    nfix = int(rec.get("n_settled") or len(sb2))
                    wide = bool(nfix >= 40 and arc is not None and arc >= 90)
                    V = float(rr.get("V_ft") or AM.ROLLER_TO_SEABED_FT)
                    env, wind_used = AM.cluster_rule_override(nm, sb2, V, from_bow_ft=0.0,
                                                              offsets_known=bool(rec.get("offsets_applied")),
                                                              envelope_requested=False, wide_swing=wide)
                    if env is not None and env.get("stretched"):
                        rr = dict(rr, cx=float(env["cx"]), cy=float(env["cy"]), r=float(env["r"]), rode=env.get("rode") or rr.get("rode"),
                                  unc=dict(up=float(env["up"]), cr=float(env["cr"]), axis=float(env["axis"])), region_paths=None,
                                  region_area_sqft=None, ellipse95=None,
                                  prior={"method": env.get("method") or "downwind edge (steady wind)"})
                        dwe = True
            except Exception as ex:
                sys.stderr.write(f"{nm}: cluster wind rule failed ({ex}); fitted circle kept\n")
        lat, lon = ll_of(rr["cx"], rr["cy"])
        rode = rr.get("rode") or {}
        # The owner, Dec 16 8:09 PM (rule of Nov 19/20): 95% uncertainty area around her X, exactly as anchormap draws it
        # (core.py: _draw_region on refine_lib region_paths, else draw_uncertainty oval from up/cr/axis unless known;
        # X half-arm = x_arm_ft(area or pi*up*cr)).
        unc_out = None
        try:
            e95 = rr.get("ellipse95")
            uu = dict(up=float(e95["up"]), cr=float(e95["cr"]), axis=float(e95["axis"])) if e95 else rr.get("unc")
            area = rr.get("region_area_sqft")
            reg_ll = None
            if rr.get("region_paths"):
                reg_ll = []
                for pth in rr["region_paths"]:
                    P_ = np.asarray(pth, float)
                    if len(P_) > 160:
                        P_ = P_[np.linspace(0, len(P_) - 1, 160).round().astype(int)]
                    reg_ll.append([list(ll_of(float(a_), float(b_))) for a_, b_ in P_])
            if uu:
                u95 = max(uu["up"], uu["cr"])
                unc_out = {"up_ft": round(uu["up"], 1), "cr_ft": round(uu["cr"], 1), "axis_deg": round(uu["axis"], 1),
                           "u95_ft": round(u95, 1), "known": bool(u95 < SC.KNOWN_WITHIN_FT),
                           "area_sqft": None if area is None else int(area), "region": reg_ll,
                           "x_arm_ft": round(float(AM.x_arm_ft(area or math.pi * uu["up"] * uu["cr"])), 1),
                           "draw": "region" if reg_ll else ("none (known within %d ft)" % SC.KNOWN_WITHIN_FT if u95 < SC.KNOWN_WITHIN_FT else "oval")}
        except Exception as ex:
            sys.stderr.write(f"{nm}: uncertainty geometry failed ({ex})\n")
        trk = near[(near.t >= rr["t_swing0"]) & (near.t <= now)]
        reg[m] = {"ok": True, "name": name, "lat": lat, "lon": lon, "color": (e or {}).get("color"),
                  "n_ft": round(float(rr["cy"]), 1), "e_ft": round(float(rr["cx"]), 1),
                  "r_ft": float(rr["r"]), "rode_ft": rode.get("ft"), "rode_pm_ft": rode.get("pm_ft"),
                  "rode_text": rode.get("text"), "n_fixes": int(rr["n_fixes"]), "n_settled": int(len(sb)),
                  "t_swing0": str(rr["t_swing0"]), "method": (rr.get("prior") or {}).get("method"),
                  "circle_check": rr.get("circle_check"), "check_note": note,
                  "local_radius_ft": round(local_radius(rr["r"])),
                  "track": track_ll(trk), "track_n": int(len(trk)), "track_t": track_times(trk),
                  "fit_at": int(now_s), "fit_upto": int(ep(t_end)), "last": last, "downwind_edge": dwe, "unc": unc_out}
        if rm:
            removed.pop(m, None)   # re-anchored after leaving
    def bow_track(m, e):
        """Dec 20, 2026: the drawn neighbor track must be the same bow track the anchor fit and swing circle use.
        The saved anchormap routine draws each neighbor's bow positions (refine_neighbor bow_xy: broadcast heading if
        she sends one, else the rode bearing from her antenna toward her anchor), while this registry stored raw AIS
        antenna fixes, so a boat whose antenna sits well aft of her bow had her track drawn that far outside her circle
        (NEIGHBOR 143, VITAMIN SEA, NEIGHBOR 24). Shift each stored antenna fix to the bow the same way. Anchors, circles,
        ovals and rode estimates are untouched. Idempotent: a track already marked bow is left alone."""
        if not e.get("ok") or e.get("track_ref") == "bow" or not e.get("track"):
            return
        try:
            D_ = SC.dims_for_mmsi(dims, m)
            fb_, fc_ = SC.from_bow_center_ft(D_) if SC.dims_are_usable(D_) else (0.0, 0.0)
            ax_, ay_ = AM.xy_ft(np.array([float(e["lat"])]), np.array([float(e["lon"])]))
            out_ = []
            for p_ in e["track"]:
                x_, y_ = AM.xy_ft(np.array([float(p_[0])]), np.array([float(p_[1])]))
                dx_, dy_ = float(ax_[0]) - float(x_[0]), float(ay_[0]) - float(y_[0])
                dd_ = math.hypot(dx_, dy_)
                if dd_ > 1e-6 and fb_:
                    s_ = min(float(fb_), dd_)
                    x_ = float(x_[0]) + s_ * dx_ / dd_
                    y_ = float(y_[0]) + s_ * dy_ / dd_
                else:
                    x_, y_ = float(x_[0]), float(y_[0])
                out_.append(list(ll_of(x_, y_)))
            e["track"] = out_
            e["track_ref"] = "bow"
            e["antenna_from_bow_ft"] = round(float(fb_), 1)
        except Exception as ex:
            sys.stderr.write(f"{m}: bow track shift failed ({ex}); antenna track kept\n")

    def track_t_fill(m, e):
        """Dec 20, 2026 (the owner: the Anchor map 6 h / 24 h / All track toggle should also change all other boats).
        Gives each stored neighbor track a parallel track_t list (epoch seconds per drawn point) so the app can
        show only the last 6 h / 24 h of her track. track itself is never changed. A track written by this run
        already has exact times from track_times(). A track kept from an earlier fit (AIS-dark or held fit, written
        before track_t existed) gets its times by matching each drawn point, in order, to her logged AIS fixes since
        her swing start, shifted to the bow exactly as bow_track() does; a trailing point that is the live Signal K
        fix (not in the log) takes her last fix time. If matching fails, track_t is left out and the app draws her
        full track.
        """
        tr = e.get("track") or []
        if not e.get("ok") or not tr:
            return
        tt = e.get("track_t")
        if isinstance(tt, list) and len(tt) == len(tr):
            return
        e.pop("track_t", None)
        bb = groups.get(m)
        if bb is None or not len(bb):
            return
        bb = bb.sort_values("t")
        near = bb[np.hypot(bb.x, bb.y) <= MAP_RANGE_FT]
        t0 = pd.Timestamp(e.get("t_swing0"))
        if t0.tzinfo is None:
            t0 = t0.tz_localize(ET)
        base = near[near.t >= t0]
        pts = [[round(float(a), 6), round(float(o), 6)] for a, o in base[["lat", "lon"]].values]
        if e.get("track_ref") == "bow" and pts:
            D_ = SC.dims_for_mmsi(dims, m)
            fb_ = SC.from_bow_center_ft(D_)[0] if SC.dims_are_usable(D_) else 0.0
            ax_, ay_ = AM.xy_ft(np.array([float(e["lat"])]), np.array([float(e["lon"])]))
            shifted = []
            for p_ in pts:
                x_, y_ = AM.xy_ft(np.array([float(p_[0])]), np.array([float(p_[1])]))
                dx_, dy_ = float(ax_[0]) - float(x_[0]), float(ay_[0]) - float(y_[0])
                dd_ = math.hypot(dx_, dy_)
                if dd_ > 1e-6 and fb_:
                    s_ = min(float(fb_), dd_)
                    x_ = float(x_[0]) + s_ * dx_ / dd_
                    y_ = float(y_[0]) + s_ * dy_ / dd_
                else:
                    x_, y_ = float(x_[0]), float(y_[0])
                shifted.append(list(ll_of(x_, y_)))
            pts = shifted
        ct = [int(ep(t)) for t in base["t"].values]
        out, j, miss = [], 0, []
        for i, q in enumerate(tr):
            k = j
            while k < len(pts) and not (abs(pts[k][0] - float(q[0])) <= 3e-7 and abs(pts[k][1] - float(q[1])) <= 3e-7):
                k += 1
            if k < len(pts):
                out.append(ct[k]); j = k + 1
            else:
                out.append(None); miss.append(i)
        last_t = (e.get("last") or {}).get("t")
        if miss and miss == list(range(miss[0], len(tr))) and last_t:
            for i in miss:
                out[i] = int(last_t)   # trailing live Signal K fix(es), not in the AIS log
            miss = []
        if miss:
            if len(miss) > max(3, 0.05 * len(tr)):
                return   # cannot time this track reliably: app draws her full track
            known = [i for i, t in enumerate(out) if t is not None]
            if not known:
                return
            for i in miss:
                prev = [k for k in known if k < i]; nxt = [k for k in known if k > i]
                out[i] = out[prev[-1]] if prev else out[nxt[0]]
        e["track_t"] = [int(t) for t in out]

    # ---- departures and drawing fields
    out_boats = {}
    pal_next = int(prev.get("pal_next") or 0)
    for m, e in list(reg.items()):
        bb = groups.get(m)
        dep = depart_check(m, e, bb.sort_values("t")) if bb is not None else None
        last = e.get("last") or {}
        stale = (now_s - float(last.get("t") or 0)) > STALE_S
        if dep is None and stale and last.get("sog") is not None and float(last["sog"]) > UNDERWAY_KN:
            dn = (float(last["lat"]) - float(e["lat"])) * FT_PER_DEG
            de = (float(last["lon"]) - float(e["lon"])) * FT_PER_DEG * math.cos(math.radians(float(e["lat"])))
            if math.hypot(dn, de) > local_radius(e.get("r_ft")):
                dep = {"rule": "the owner Dec 16 5:55 PM: stale, last SOG %.1f kn, outside her anchor area" % float(last["sog"]),
                       "left_at": None}
        if dep:
            dep.update(name=e.get("name"), last_seen=last.get("t"), anchor_lat=e.get("lat"), anchor_lon=e.get("lon"),
                       detected=int(now_s))
            if not dep.get("left_at"):
                dep["left_at"] = str(pd.Timestamp(float(last.get("t") or now_s), unit="s", tz="UTC").tz_convert(ET))
            removed[m] = dep
            reg.pop(m, None)
            continue
        if last.get("lat") is not None:
            dn = (float(last["lat"]) - float(e["lat"])) * FT_PER_DEG
            de = (float(last["lon"]) - float(e["lon"])) * FT_PER_DEG * math.cos(math.radians(float(e["lat"])))
            e["from_boat_ft"] = round(math.hypot(dn, de))
        # holding / outside circle (anchormap main(): her bow beyond r + 15 ft for most of her last 30 min of fixes)
        if bb is not None and len(bb):
            try:
                b2 = bb.sort_values("t")
                b2 = b2[b2.t >= b2.t.max() - pd.Timedelta("30min")]
                ax, ay = AM.xy_ft(np.array([float(e["lat"])]), np.array([float(e["lon"])]))
                c_ = np.array([float(ax[0]), float(ay[0])])
                D_ = SC.dims_for_mmsi(dims, m)
                fb_, fc_ = SC.from_bow_center_ft(D_) if SC.dims_are_usable(D_) else (0.0, 0.0)
                bx_, by_, _ = RL.bow_xy(b2, fb_, fc_, anchor=c_)
                dd_ = np.hypot(np.asarray(bx_) - c_[0], np.asarray(by_) - c_[1])
                e["verdict"] = "holding" if e.get("downwind_edge") else (
                    "outside circle - check" if (dd_ > float(e["r_ft"]) + 15).mean() > 0.5 else "holding")   # main() sets holding for downwind-edge fits
            except Exception as ex:
                e["verdict_err"] = str(ex)[:120]
        e["stale"] = stale
        e["dark_since"] = int(last["t"]) if last.get("t") and (now_s - float(last["t"])) > DARK_S else None
        out_boats[m] = e
    # colors (Example anchorage C palette): named COL first, else the next _PAL color in discovery order (her settle time), skipping
    # a color already used by a neighbor anchored within 1,000 ft when another is free. Assigned once, then kept.
    for e in out_boats.values():   # a named Example anchorage C color always wins
        nmu = str(e.get("name") or "").strip().upper()
        if nmu in NB_COL:
            e["color"] = NB_COL[nmu]

    def _xy(e):
        return ((float(e["lon"]) - ALON) * FT_PER_DEG * math.cos(math.radians(ALAT)), (float(e["lat"]) - ALAT) * FT_PER_DEG)
    for m, e in sorted([(m, e) for m, e in out_boats.items() if not e.get("color")], key=lambda kv: (str(kv[1].get("t_swing0")), kv[0])):
        nmu = str(e.get("name") or "").strip().upper()
        if nmu in NB_COL:
            e["color"] = NB_COL[nmu]
            continue
        x0, y0 = _xy(e)
        near_cols = {o["color"] for k, o in out_boats.items() if k != m and o.get("color")
                     and math.hypot(_xy(o)[0] - x0, _xy(o)[1] - y0) <= 1000}
        pick = None
        for k in range(len(NB_PAL)):
            c_ = NB_PAL[(pal_next + k) % len(NB_PAL)]
            if c_ not in near_cols:
                pick = (pal_next + k) % len(NB_PAL); break
        if pick is None:
            pick = pal_next % len(NB_PAL)
        e["color"] = NB_PAL[pick]
        pal_next = pick + 1
    for m_, e_ in out_boats.items():
        bow_track(m_, e_)
        try:
            track_t_fill(m_, e_)
        except Exception as ex:
            sys.stderr.write(f"{m_}: track times failed ({ex})\n")
    # removed records are kept for the whole stay (discovery scans the whole stay, the owner Dec 16 8:01 PM), so a boat
    # that left is never brought back from her old fixes; dropped only once her last fix is before the scan start
    for k in [k for k, v in removed.items() if float(v.get("last_seen") or v.get("detected") or 0) < ep(start)]:
        removed.pop(k, None)
    return {"version": 2, "generated": int(time.time()), "pal_next": pal_next, "boats": out_boats, "removed": removed, "skipped": skipped,
            "rules": {"discovery": "stopped AIS fix (SOG < 0.5 kn or nav status anchored/moored) within 3 nm, whole stay (from %s); kept until she leaves" % str(start.tz_convert(ET))[:16],
                      "departed": "30+ min outside max(2 x swing radius, 300 ft) of her anchor",
                      "underway": "stale (10 min) and last SOG over 2 kn",
                      "dark": "no AIS for 30 min: stays, labelled AIS dark since"},
            "assumed_reach_ft": round(assumed, 1), "under_keel_ft": uk, "anchor": {"lat": ALAT, "lon": ALON},
            "secs": round(time.time() - t_start, 1), "source": "anchormap refine_neighbor (vendored, unchanged math)"}


def _run_worker():
    try:
        os.nice(19)
    except Exception:
        pass
    try:
        os.setpriority(os.PRIO_PROCESS, 0, 19)
    except Exception:
        pass
    try:
        if os.path.exists("/usr/bin/ionice"):
            subprocess.run(["/usr/bin/ionice", "-c", "3", "-p", str(os.getpid())],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except Exception:
        pass
    try:
        res = compute()
    except Exception as ex:
        import traceback
        res = None
        sys.stderr.write(f"neighbor compute failed: {type(ex).__name__}: {ex}\n")
        traceback.print_exc()
    if res is not None:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        tmp = OUT + ".tmp"
        with open(tmp, "w") as f:
            json.dump(res, f, separators=(",", ":"), default=str)
        os.replace(tmp, OUT)


_started = False


def start():
    """Background scheduler inside the app: spawns the worker (nice 19, idle I/O) at most every 60 min."""
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            try:
                age = time.time() - os.path.getmtime(OUT) if os.path.exists(OUT) else 1e9
                if age >= EVERY_S:
                    cmd = [sys.executable, os.path.abspath(__file__), "--worker"]
                    if os.path.exists("/usr/bin/ionice"):
                        cmd = ["/usr/bin/ionice", "-c", "3"] + cmd
                    subprocess.run(["nice", "-n", "19"] + cmd,
                                   timeout=900, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
            time.sleep(60)
    threading.Thread(target=loop, name="neighbor-anchors", daemon=True).start()


_STATUS_LOCK = threading.Lock()
_STATUS_CACHE = {"sig": None, "bucket": -1, "body": None, "data": None}


def status():
    start()
    try:
        st = os.stat(OUT)
        sig = (st.st_mtime_ns, st.st_size)
        with _STATUS_LOCK:
            if _STATUS_CACHE["sig"] == sig and _STATUS_CACHE["data"] is not None:
                d = dict(_STATUS_CACHE["data"])
                d["age_s"] = int(time.time() - d.get("generated", 0))
                return d
        with open(OUT) as f:
            d = json.load(f)
        with _STATUS_LOCK:
            _STATUS_CACHE["sig"] = sig
            _STATUS_CACHE["data"] = d
            _STATUS_CACHE["bucket"] = -1
        out = dict(d)
        out["age_s"] = int(time.time() - out.get("generated", 0))
        return out
    except Exception:
        return {"generated": None, "boats": {}, "removed": {}, "skipped": {}}


def status_bytes():
    """Return pre-serialized JSON bytes for /api/neighbor-anchors (cached by file mtime+size and 10 s age bucket)."""
    start()
    try:
        st = os.stat(OUT)
        sig = (st.st_mtime_ns, st.st_size)
        bucket = int(time.time()) // 10
        with _STATUS_LOCK:
            if _STATUS_CACHE["sig"] == sig and _STATUS_CACHE["bucket"] == bucket and _STATUS_CACHE["body"] is not None:
                return _STATUS_CACHE["body"]
        d = status()
        body = json.dumps(d, separators=(",", ":"), default=str).encode()
        with _STATUS_LOCK:
            _STATUS_CACHE["sig"] = sig
            _STATUS_CACHE["bucket"] = bucket
            _STATUS_CACHE["body"] = body
        return body
    except Exception:
        return b'{"generated":null,"boats":{},"removed":{},"skipped":{}}'


if __name__ == "__main__":
    if "--worker" in sys.argv:
        _run_worker()
    else:
        print(json.dumps(compute(), indent=1, default=str))
