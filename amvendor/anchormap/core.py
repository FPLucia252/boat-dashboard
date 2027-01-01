#!/usr/bin/env python3
"""anchormap core: anchor watch / review map for Boat dashboard at ANY anchorage, initialized from scratch.
All per-stay settings (drop pin, times, chain, depth, neighbors, place name, land, chart screenshots) are set by
configure() from anchormap.detect / the CLI; nothing in here is specific to one anchorage.
Read-only toward the Pi: only reads of ~/ais-log and ~/helm-log through ssh (stdout), plus a read-only GET of
Signal K for AIS antenna offsets. Never writes on the Pi; never touches ~/aquamap-relay/anchor.json.
No MMSIs appear in the charts or the JSON verdicts (boat names only)."""
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.abspath(__file__))))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config

import argparse, json, math, shutil, subprocess, sys, time, datetime as dt
import os
from pathlib import Path
import numpy as np, pandas as pd

_V = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(_V, "blowwatch")); sys.path.insert(0, os.path.join(_V, "blowwatch", "styles"))
from anchormap import textfit as TF
from anchormap import refine_lib as RL
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle
from scipy.optimize import least_squares
from shapely.geometry import Polygon, LineString, MultiPolygon, box as SBox, Point
from shapely.ops import linemerge, unary_union
import storm_charts as SC, make_style_samples as S, make_icon_options as I

HERE = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'stays' / '_unset'   # set by configure()
CACHE = HERE / "cache"; OUT = HERE / "out"; STATE = HERE / "watch_state.json"
PLACE = "Anchorage"; SLUG = "anchorage"; T_END = None; PIN_METHOD = ""; CHAIN_SRC = ""; WATER_FT = 11.0
DIMS = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'ais_dims.json'
PI = ["timeout", "170", "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=40", "-o", "ProxyCommand=" + (_boat_config.get("BOAT_SSH_PROXY_COMMAND") or "none"), _boat_config.get("BOAT_SSH_TARGET")]
ET = "America/Nassau"
FT = 3.280839895; R_EARTH = 6371008.8; NM_FT = 6076.12
DROP_LAT, DROP_LON = 0.0, 0.0          # drop pin (origin of the local ft grid); set by configure()
T_DOWN = None    # anchor down; set by configure()
T_SETTLE = None  # engines off; swing data from here
CHAIN_FT = 90.0; ROLLER_TO_SEABED_FT = 15.5   # set by configure()
REACH_FT = math.sqrt(CHAIN_FT ** 2 - ROLLER_TO_SEABED_FT ** 2)  # max horizontal roller-to-anchor (chain bar-tight)
DROP_PIN_95_FT = 15.0     # drop-analysis pin uncertainty (GPS, antenna offset, hook vs roller), report.txt
GPS_SLACK_FT = 5.0        # Garmin 15-s median noise allowance in the reach constraint
OUR_DRAG_MARGIN_FT = 10.0 # distance beyond reach+slack that counts as dragging, if sustained
GARMIN = "N2K-can0.3"
BOATS = {}   # never hand-picked; filled by AIS auto-discovery (merge_discovered)
COL = {"NEIGHBOR 17": "#1f5f8b", "NEIGHBOR 18": "#b36b00", "NEIGHBOR 1": "#2a6f97", "NEIGHBOR 19": "#6b3fa0", "NEIGHBOR 5": "#c1121f",
       "NEIGHBOR 20": "#e76f51", "NEIGHBOR 21": "#8a5a44", "NEIGHBOR 22": "#4a4e69"}
COL["NEIGHBOR 1"] = "#00838f"
COL["NEIGHBOR 16"] = "#b36b00"
COL["NEIGHBOR 50"] = "#6b3fa0"
COL.setdefault("NEIGHBOR 48", "#2f7d32")
NEAR_FT = 1.5 * NM_FT
FRAME_TRACK_FT = 1200.0
DARK_MIN = 30.0   # no AIS for this long = boat is dark; say so on the map and in the table
TRACK_ONLY = {}   # boats whose fit fails (too little settled data): drawn with all fixes + best-guess anchor
# drag heuristics for boats whose anchor can't be fitted (light air, little swing).
# Depth here ~11-13 ft; even 7:1 scope with a 4 ft bow gives ~120 ft reach, so a full wind reversal
# can move a boat up to ~2x reach plus bow-to-antenna. Beyond SWING_MAX_FT it can't be swing.
HOLD_FT = 60.0; SWING_MAX_FT = 260.0
CIRCLE_MARGIN_FT = 25.0   # added to the furthest settled bow distance: AIS/GPS position noise allowance
QUIET = False
ENVELOPE_BOATS = set()   # stay.json swing_from_ais_envelope
CONFIRMED_AT_PLOTTED = {}  # stay.json confirmed_at_plotted: name -> ET when crew confirmed she is at the plotted last-AIS spot
OUTSIDE_FT = 10.0         # a bow this far beyond her circle ...
OUTSIDE_MIN_S = 120       # ... on consecutive fixes spanning 2+ min = 'outside circle'
PAPER = SC.PAPER; GREEN = SC.BOAT_COLOR; halo = SC.halo
# widen the panel's Range/Bearing/Note columns so long names (NEIGHBOR 21) don't collide
import inspect as _insp
_src = _insp.getsource(SC.add_status_panel).replace("x_tri, x_boat, x_range, x_brg, x_note = 0.85, 1.70, 8.15, 9.05, 13.85",
                                                  "x_tri, x_boat, x_range, x_brg, x_note = 0.85, 1.70, 9.1, 9.7, 12.5").replace("r[\"note\"], fontsize=5.7", "r[\"note\"], fontsize=4.85").replace("iw = 0.515", "iw = PANEL_IW").replace(
    "leg_block = 3.15", "leg_block = 3.15 + 0.9 * max(0, len(footnote_lines or []) - 4)").replace(
    "ih = min(max(ih, 0.18), 0.40)", "ih = PANEL_IH if PANEL_IH else min(max(ih, 0.18), 0.40)").replace(
    # tight panel (less line spacing, no gap before Range) so more chart shows
    "row_h, head_h, th_h = 1.20, 1.08, 1.10", "row_h, head_h, th_h = 0.95, 0.72, 0.85").replace(
    "top_pad, mid_gap, bot_pad = 0.38, 0.22, 0.28", "top_pad, mid_gap, bot_pad = 0.22, 0.14, 0.18").replace(
    "leg_block = 3.15 + 0.9 * max(0, len(footnote_lines or []) - 4)", "leg_block = 0.55 + 0.62 * len(footnote_lines or [1, 2, 3])").replace(
    "0.50 - 0.90 * i", "0.36 - 0.62 * i").replace(
    "x_tri, x_boat, x_range, x_brg, x_note = 0.85, 1.70, 9.1, 9.7, 12.5", "x_tri, x_boat, x_range, x_brg, x_note = 0.85, 1.70, 7.4, 7.9, 12.5").replace(
    "x_rode, x_note = 12.55, 15.85", "x_rode, x_note = 10.7, 13.6").replace(
    'draw_triangle(ins, x_tri, cy, 0, 0.72, "none", edge="#555555", lw=1.4, hollow=True, z=3)',
    'ins.plot([x_tri], [cy], marker="o", ms=5.5, mfc="white", mec=r["color"], mew=1.5, zorder=3)')
SC.PANEL_IW = 0.635; SC.PANEL_IH = None
exec(_src, SC.__dict__)


def xy_ft(lat, lon):
    lat = np.asarray(lat, float); lon = np.asarray(lon, float)
    return (np.radians(lon - DROP_LON) * R_EARTH * np.cos(np.radians(DROP_LAT)) * FT,
            np.radians(lat - DROP_LAT) * R_EARTH * FT)


def ll(x, y):
    return (DROP_LAT + np.degrees(y / FT / R_EARTH), DROP_LON + np.degrees(x / FT / R_EARTH / np.cos(np.radians(DROP_LAT))))


def ddm(lat, lon):
    def one(v, p, n, w):
        h = p if v >= 0 else n; v = abs(v); d = int(v); m = (v - d) * 60
        return f"{d:0{w}d}°{m:06.3f}'{h}"
    return f"{one(lat, 'N', 'S', 2)} {one(lon, 'E', 'W', 3)}"


def brg(dx, dy):
    return (math.degrees(math.atan2(dx, dy)) + 360) % 360


def fmt(t):
    if pd.isna(t): return "unknown"
    return pd.Timestamp(t).tz_convert(ET).strftime("%-I:%M %p %a").replace(" Thu", " Thu").strip()


def log(*a):
    print(*a, file=sys.stderr)


# ------------------------------------------------------------------ fetch (read-only)
def ssh(cmd_args, stdin=None, timeout=180):
    r = subprocess.run(PI + cmd_args, input=stdin, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


AIS_PY = r'''
import csv,gzip,glob,os,sys
want=set(sys.argv[1].split(","))
cols=["utc","mmsi","name","ais_class","length_ft","beam_ft","lat","lon","sog_kn","cog_true_deg","heading_true_deg","nav_status","pos_age_s","own_lat","own_lon","range_nm","bearing_true_deg","event","mode"]
w=csv.writer(sys.stdout); w.writerow(cols+["file"])
for p in sorted(glob.glob(os.path.expanduser("~/ais-log/20*.csv*"))):
    op=gzip.open if p.endswith(".gz") else open
    with op(p,"rt",newline="") as f:
        r=csv.reader(f); h=next(r,None)
        if not h: continue
        ix={c:i for i,c in enumerate(h)}
        if "mode" not in ix: ix["mode"]=len(h)
        for row in r:
            if len(row)>1 and row[1] in want:
                w.writerow([row[ix[c]] if c in ix and ix[c]<len(row) else "" for c in cols]+[os.path.basename(p)])
'''

HELM_PY = r'''
import csv,sys,glob,gzip,os
since=sys.argv[1]; days=sys.argv[2].split(","); until=sys.argv[3]
want=["utc","awa_deg","aws_kn","hdg_true_deg","sog_kn","depth_bk_ft","lat","lon","pos_age_s","pos_src"]
w=csv.writer(sys.stdout); w.writerow(want)
for d in days:
    # Dec 7 2026: older helm logs are gzipped on the Pi (read-only gzip.open)
    for p in sorted(glob.glob(os.path.expanduser("~/helm-log/"+d+"*.csv"))+glob.glob(os.path.expanduser("~/helm-log/"+d+"*.csv.gz"))):
        with (gzip.open(p,"rt",newline="") if p.endswith(".gz") else open(p,newline="")) as f:
            for row in csv.DictReader(f):
                if since<=(row.get("utc") or "")<=until:
                    w.writerow([row.get(c) or "" for c in want])
'''


DISC_PY = r"""
import csv,glob,os,sys,math,json
since=sys.argv[1]; lat0=float(sys.argv[2]); lon0=float(sys.argv[3]); R=float(sys.argv[4]); until=sys.argv[5]
import gzip
B={}
for p in sorted(glob.glob(os.path.expanduser("~/ais-log/20*.csv*"))):
    if os.path.basename(p)[:10] < since[:10] or os.path.basename(p)[:10] > until[:10]: continue
    op=gzip.open if p.endswith(".gz") else open
    with op(p,"rt",newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("utc") or "") < since or (row.get("utc") or "") > until: continue
            try: la=float(row["lat"]); lo=float(row["lon"]); s=float(row.get("sog_kn") or 99)
            except Exception: continue
            if s >= 0.5: continue
            if math.hypot((la-lat0)*364567,(lo-lon0)*334400) > R: continue
            b=B.setdefault(row["mmsi"],{"name":"","n":0}); b["n"]+=1
            if row.get("name"): b["name"]=row["name"].strip().upper()
print(json.dumps(B))
"""
DISC_R_FT = 0.5 * 6076.1   # every boat anchored nearby, found from the whole AIS log, never a hand-picked list
_PAL = ["#2f7d32", "#c0392b", "#1f5fa8", "#8e44ad", "#d35400", "#16a085", "#7f8c8d", "#b8860b"]

def discover():
    since = T_DOWN.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S")
    until = (T_END or pd.Timestamp.now(tz=ET)).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S")
    code, out, err = ssh(["python3", "-", since, str(DROP_LAT), str(DROP_LON), str(DISC_R_FT), until], stdin=DISC_PY)
    if code == 0 and out.strip():
        B = json.loads(out)
        dest = CACHE / "discovered.json"
        if dest.exists():
            try:
                old = json.loads(dest.read_text())
                for m, v in old.items():
                    if m not in B:
                        B[m] = v
            except Exception:
                pass
        dest.write_text(json.dumps(B))
    else:
        log(f"AIS discovery failed rc={code} {err[:200]}")

def merge_discovered():
    p = CACHE / "discovered.json"
    if not p.exists(): return
    known = set(BOATS.values()) | set(TRACK_ONLY.values())
    k = 0
    for m, v in json.loads(p.read_text()).items():
        if m in known: continue
        nm = v["name"] or f"UNNAMED {len([1 for b in BOATS if b.startswith('UNNAMED')]) + 1}"
        BOATS[nm] = m
        COL.setdefault(nm, _PAL[k % len(_PAL)]); k += 1
        log(f"discovered {nm} ({v['n']} stopped fixes)")


def fetch_static_dims():
    """Read-only copy of ~/ais-log/static_dims.json into the stay cache."""
    CACHE.mkdir(parents=True, exist_ok=True)
    dest = CACHE / "static_dims.json"
    code, out, err = ssh(["cat", "ais-log/static_dims.json"])
    if code == 0 and out and out.lstrip().startswith("{"):
        dest.write_text(out)
        log("AIS static dims sidecar fetched")
        return dest
    if dest.exists():
        log(f"AIS static dims sidecar not refreshed rc={code}; using cached copy")
        return dest
    log(f"AIS static dims sidecar not fetched rc={code} {(err or '')[:120]}")
    return None


def fetch():
    CACHE.mkdir(parents=True, exist_ok=True)
    if T_END is not None and (CACHE / "ais_8boats_all.csv").exists() and (CACHE / "helm_since_anchor.csv").exists() and (CACHE / "discovered.json").exists():
        log("stay is over and its Pi pulls are cached: no ssh"); merge_discovered(); return
    discover(); merge_discovered()
    code, out, err = ssh(["python3", "-", ",".join(list(BOATS.values()) + list(TRACK_ONLY.values()))], stdin=AIS_PY)
    if code == 0 and out.count("\n") > 5:
        (CACHE / "ais_8boats_all.csv").write_text(out); log(f"AIS rows: {out.count(chr(10)) - 1}")
    else:
        log(f"AIS fetch failed rc={code} {err[:200]}")
    fetch_static_dims()
    since = (T_DOWN - pd.Timedelta("15min")).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S")
    end = (T_END + pd.Timedelta("20min")) if T_END is not None else pd.Timestamp.now(tz=ET)
    d0 = (T_DOWN - pd.Timedelta("15min")).tz_convert("UTC").date(); d1 = end.tz_convert("UTC").date()
    days = [str(d0 + dt.timedelta(days=i)) for i in range((d1 - d0).days + 1)]
    code, out, err = ssh(["python3", "-", since, ",".join(days), end.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%S")], stdin=HELM_PY, timeout=300)
    if code == 0 and out.count("\n") > 5:
        (CACHE / "helm_since_anchor.csv").write_text(out); log(f"helm rows: {out.count(chr(10)) - 1}")
    else:
        log(f"helm fetch failed rc={code} {err[:200]}")


def ensure_dims():
    cache = SC.load_ais_dims(DIMS)
    missing = [m for m in BOATS.values() if m not in (cache.get("vessels") or {})]
    if missing:
        try:
            shutil.copy(DIMS, DIMS.with_suffix(".json.bak_watch"))
            cache2, added = SC.poll_missing_ais_dims(cache, missing, pd.Timestamp.now(tz=ET).to_pydatetime())
            if added:
                SC.save_ais_dims(cache2, DIMS); cache = cache2
                log(f"cached AIS dims for {len(added)} boats")
        except Exception as e:
            log(f"dims poll failed: {e}")
    return cache


# ------------------------------------------------------------------ land
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://lz4.overpass-api.de/api/interpreter"]


def overpass(q, dest):
    """Query Overpass (mirrors in turn); keep the file only if it is valid JSON with elements."""
    for url in OVERPASS:
        for _ in range(2):
            tmp = Path(str(dest) + ".tmp")
            subprocess.run(["curl", "-s", "-m", "90", "-A", "anchorfit/1.0", "--data-urlencode", "data=" + q, url, "-o", str(tmp)], capture_output=True)
            try:
                d = json.loads(tmp.read_text())
                if "elements" in d: tmp.replace(dest); return True
            except Exception:
                time.sleep(5)
    return False


def load_land():
    p = CACHE / "osm_coastline.json"
    try: json.loads(p.read_text())["elements"]
    except Exception:
        q = f'[out:json][timeout:60];way["natural"="coastline"]({DROP_LAT - 0.05:.4f},{DROP_LON - 0.06:.4f},{DROP_LAT + 0.05:.4f},{DROP_LON + 0.06:.4f});out geom;'
        if not overpass(q, p): raise SystemExit("could not fetch OSM coastline (Overpass down?); try again later")
    d = json.loads(p.read_text())
    polys, opens = [], []
    for e in d["elements"]:
        g = e.get("geometry") or []
        if len(g) < 3: continue
        x, y = xy_ft([q["lat"] for q in g], [q["lon"] for q in g])
        if e["nodes"][0] == e["nodes"][-1]:
            pg = Polygon(np.c_[x, y]).buffer(0)
            if not pg.is_empty: polys.append(pg)
        else:
            opens.append(LineString(np.c_[x, y]))
    if opens:
        m = linemerge(opens)
        for ln in (m.geoms if hasattr(m, "geoms") else [m]):
            if ln.is_ring:
                polys.append(Polygon(ln.coords).buffer(0))
    return {"land": unary_union(polys) if polys else Polygon()}


# ------------------------------------------------------------------ chart depth
DEPTH_JSON = HERE / "chartshot" / "depth_chart.json"   # written by anchormap.chartshot; optional
DEPTH_NOTE = ""
NAVY = "#1b2f6b"
def load_depth():
    """4.9 ft (1.5 m) contour + spot soundings traced from the owner's Aqua Map screenshot (chartshot/), in local ft.
    Drawn only; never used for framing."""
    if not DEPTH_JSON.exists(): return None
    d = json.loads(DEPTH_JSON.read_text())
    global DEPTH_NOTE
    DEPTH_NOTE = d.get("note") or "Depth contour traced from an Aqua Map chart screenshot"
    segs = []
    for sg in d["contour_4p9ft"]:
        x, y = xy_ft([q[0] for q in sg], [q[1] for q in sg]); segs.append(np.c_[x, y])
    snd = []
    for lab, (la, lo) in d["soundings_ft"].items():
        x, y = xy_ft(la, lo); snd.append((lab, float(x), float(y)))
    return dict(segs=segs, snd=snd)


# ------------------------------------------------------------------ load
def load_helm():
    H = pd.read_csv(CACHE / "helm_since_anchor.csv", dtype={"pos_src": str})
    H["t"] = pd.to_datetime(H.utc, utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    for c in ["awa_deg", "aws_kn", "hdg_true_deg", "sog_kn", "depth_bk_ft", "lat", "lon", "pos_age_s"]:
        H[c] = pd.to_numeric(H[c], errors="coerce")
    H = H.dropna(subset=["t"]).sort_values("t").drop_duplicates("t")
    return H


def load_ais():
    A = pd.read_csv(CACHE / "ais_8boats_all.csv", dtype={"mmsi": str})
    A["t"] = pd.to_datetime(A.utc, utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    for c in ["lat", "lon", "sog_kn", "cog_true_deg", "heading_true_deg", "range_nm", "bearing_true_deg", "length_ft", "beam_ft", "pos_age_s"]:
        A[c] = pd.to_numeric(A[c], errors="coerce")
    A = A.dropna(subset=["t", "lat", "lon"]).sort_values("t")
    A["x"], A["y"] = xy_ft(A.lat.values, A.lon.values)
    A["name"] = A.mmsi.map({v: k for k, v in {**BOATS, **TRACK_ONLY}.items()})
    return A


REPOS_SHOW_H = 24.0     # a MOVED label older than this is stale; leave it off the map
ARRIVAL_KEEP_H = 24.0   # arrival label/approach track kept for two report cycles (~24 h) after she settled
REPOS_MIN_H = 24.0      # highlight any boat that repositions after 24 h+ at anchor
REPOS_FT = 150.0
REFIT_AFTER_REPOS = True  # the owner, Nov 30 2026 ("your radius isn't landing on her swing"): after a reposition the circle is
                          # fitted only to the fixes since her last reset; the earlier set keeps its own lighter circle + X
def find_repositions(b):
    """Settled stretches from 5-min medians; a move > REPOS_FT after a stretch of REPOS_MIN_H+ is a reposition."""
    m = b.set_index("t")[["x", "y"]].resample("5min").median().dropna()
    if len(m) < 3: return []
    segs = []; cx, cy, t0, tl, n = m.x.iloc[0], m.y.iloc[0], m.index[0], m.index[0], 1
    for t, r in m.iterrows():
        if math.hypot(r.x - cx, r.y - cy) <= REPOS_FT:
            cx, cy, n = (cx * n + r.x) / (n + 1), (cy * n + r.y) / (n + 1), n + 1; tl = t
        else:
            segs.append((t0, tl, cx, cy)); cx, cy, t0, tl, n = r.x, r.y, t, t, 1
    segs.append((t0, tl, cx, cy))
    out = []
    for (a0, a1, ax_, ay_), (b0, b1, bx_, by_) in zip(segs, segs[1:]):
        hrs = (a1 - a0).total_seconds() / 3600
        if hrs >= REPOS_MIN_H and (b1 - b0) >= pd.Timedelta("20min"):
            d = math.hypot(bx_ - ax_, by_ - ay_)
            out.append({"t": a1, "hours": hrs, "ft": d, "brg": brg(bx_ - ax_, by_ - ay_), "x": ax_, "y": ay_, "t_next": b0})
    return out

# ------------------------------------------------------------------ our anchor
def our_track(H):
    g = H[(H.pos_src == GARMIN) & (H.t >= T_SETTLE)].dropna(subset=["lat", "lon", "hdg_true_deg"]).copy()
    xa, ya = xy_ft(g.lat.values, g.lon.values)
    th = np.radians(g.hdg_true_deg.values)
    g["x"] = xa + S.ANT_FWD_FT * np.sin(th) + S.ANT_STBD_FT * np.cos(th)
    g["y"] = ya + S.ANT_FWD_FT * np.cos(th) - S.ANT_STBD_FT * np.sin(th)
    g15 = g.set_index("t")[["x", "y", "hdg_true_deg", "aws_kn"]].resample("15s").median().dropna(subset=["x"])
    return g, g15


def fit_our_anchor(g15, state, reset):
    x, y = g15.x.values, g15.y.values
    dropd = np.hypot(x, y)
    arc = I.arc_width_deg(x[dropd > 20], y[dropd > 20], 0.0, 0.0) if (dropd > 20).sum() > 10 else 0.0
    res = {"n_15s": int(len(g15)), "arc_from_drop_deg": round(arc), "reach_max_ft": round(REACH_FT, 1)}
    # (1) free circle fit when the swing arc is wide enough
    fit = None
    if arc >= 90 and len(g15) > 200:
        f = least_squares(lambda p: np.hypot(x - p[0], y - p[1]) - p[2], [0, 0, 60], loss="soft_l1", f_scale=5,
                          bounds=([-200, -200, 20], [200, 200, REACH_FT + GPS_SLACK_FT + 10]))
        cx, cy, r = f.x
        blk = ((g15.index - g15.index[0]).total_seconds() // 1200).astype(int); ub = np.unique(blk)
        rng = np.random.default_rng(1); cs = []
        for _ in range(200):
            sel = np.concatenate([np.flatnonzero(blk == u) for u in rng.choice(ub, len(ub))])
            ff = least_squares(lambda p: np.hypot(x[sel] - p[0], y[sel] - p[1]) - p[2], f.x, loss="soft_l1", f_scale=5)
            cs.append(ff.x[:2])
        cs = np.array(cs); u95 = float(np.percentile(np.hypot(cs[:, 0] - cx, cs[:, 1] - cy), 95))
        u95 = math.hypot(u95, 2.0)
        fit = dict(method="circle fit to swing", x=float(cx), y=float(cy), r=float(r), u95=u95)
    # (2) reach constraint: the anchor must lie within REACH(+slack) of every 15-s roller position.
    q = np.c_[x, y]
    gx, gy = np.meshgrid(np.arange(-150, 151, 1.0), np.arange(-150, 151, 1.0))
    P = np.c_[gx.ravel(), gy.ravel()]
    # 99.5th pct distance tolerates rare GPS outliers
    far = np.array([np.percentile(np.hypot(q[:, 0] - px, q[:, 1] - py), 99.5) for px, py in P[::1]]) if len(q) < 4000 else None
    if far is None:
        qq = q[np.linspace(0, len(q) - 1, 4000).astype(int)]
        far = np.array([np.percentile(np.hypot(qq[:, 0] - px, qq[:, 1] - py), 99.5) for px, py in P])
    ok = far <= REACH_FT + GPS_SLACK_FT
    if ok.any():
        Pk = P[ok]; i = int(np.argmin(np.hypot(Pk[:, 0], Pk[:, 1])))
        cx2, cy2 = Pk[i]; slide = float(math.hypot(cx2, cy2))
        res["reach_constraint"] = dict(nearest_feasible_x=float(cx2), nearest_feasible_y=float(cy2),
                                        min_slide_from_drop_ft=round(slide, 1), slide_bearing_deg=round(brg(cx2, cy2)) if slide > 0.5 else None,
                                        feasible_area_sqft=int(ok.sum()))
    else:
        res["reach_constraint"] = dict(note="no point is within the chain reach of every position: chain longer than set, or the anchor moved")
        cx2 = cy2 = 0.0; slide = 0.0
    if fit:
        cur = fit
    else:
        # drop spot X, oval covering the drop-pin uncertainty and the minimum slide the reach constraint requires
        b = brg(cx2, cy2) if slide > 0.5 else 0.0
        cur = dict(method="drop spot (swing too narrow to fit)", x=0.0, y=0.0,
                   oval=dict(cx=cx2 / 2, cy=cy2 / 2, along=slide / 2 + DROP_PIN_95_FT, across=DROP_PIN_95_FT, axis=b),
                   u95=slide + DROP_PIN_95_FT)
    res["current"] = cur
    # baseline lock
    base = state.get("our_anchor") if not reset else None
    if base is None:
        base = dict(x=cur["x"], y=cur["y"], method=cur["method"], locked_et=str(pd.Timestamp.now(tz=ET).floor("s")),
                    slide_x=cx2, slide_y=cy2)
        state["our_anchor"] = base
    res["baseline"] = base
    return res


def our_drag(g15, anc, res):
    ax_, ay_ = (res["reach_constraint"].get("nearest_feasible_x", anc["x"]), res["reach_constraint"].get("nearest_feasible_y", anc["y"]))
    base = res["baseline"]; bx_, by_ = base.get("slide_x", base["x"]), base.get("slide_y", base["y"])
    d_base = np.hypot(g15.x - bx_, g15.y - by_)
    lim = REACH_FT + GPS_SLACK_FT + OUR_DRAG_MARGIN_FT
    over = (d_base > lim).astype(int)
    run = over.groupby((over != over.shift()).cumsum()).transform("sum") * over
    sustained = bool((run >= 8).any())  # 2 min of 15-s medians
    shift = float(math.hypot(ax_ - bx_, ay_ - by_))
    d_anchor = np.hypot(g15.x - anc["x"], g15.y - anc["y"])
    d2 = d_anchor.rolling("2min").median()
    last3 = d_anchor[d_anchor.index >= d_anchor.index[-1] - pd.Timedelta("3h")]
    verdict = "DRAGGING?" if (sustained or shift > 25) else "holding"
    return dict(verdict=verdict,
                reason=(f"roller stayed within {lim:.0f} ft of the locked reach point" if verdict == "holding" else
                        f"positions beyond {lim:.0f} ft of the locked reach point for 2+ min, or the reach point moved {shift:.0f} ft"),
                now_ft=round(float(d_anchor.iloc[-1])), now_brg=round(brg(g15.x.iloc[-1] - anc["x"], g15.y.iloc[-1] - anc["y"])),
                median_ft=round(float(d_anchor.median())), max_2min_ft=round(float(d2.max())), max_2min_t=fmt(d2.idxmax()),
                min_2min_ft=round(float(d2.min())), max_last3h_ft=round(float(last3.max())),
                reach_point_shift_since_lock_ft=round(shift, 1))


# ------------------------------------------------------------------ neighbors
WIND10 = None     # 10-min wind-from series (deg), set in main
WIND10_KN = None  # 10-min median wind speed series (kn), set alongside WIND10


def wind_at(times):
    """Wind-from direction at each time (10-min circular mean from Boat dashboard's masthead; before our first
    anchored reading, the first value). Boats with no heading and too little swing are assumed to lie head to wind."""
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True)).tz_convert(ET)
    j = WIND10.index.get_indexer(t, method="nearest")
    return WIND10.values[j]


def wind_at_with_speed(times):
    # Wind-from direction (deg) and 10-min median speed (kn) at each time; NaN when >15 min from a helm reading.
    if WIND10 is None or WIND10_KN is None or len(WIND10) == 0:
        return None, None
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True)).tz_convert(ET)
    j = WIND10.index.get_indexer(t, method="nearest")
    dt = np.abs((t.values - WIND10.index.values[j]).astype("timedelta64[s]").astype(float))
    wf = WIND10.values[j].astype(float)
    wk = WIND10_KN.values[j].astype(float)
    bad = dt > 900.0
    wf[bad] = np.nan; wk[bad] = np.nan
    return wf, wk

def settled_segment(b):
    """Trailing run of fixes that sit within 300 ft of the current stopped cluster with SOG < 1.5 kn.

    Prefer the last 10 min of slow fixes as the cluster centre. A boat that arrived in the last
    30 min (or whose only logged stop is a short AIS-dark snapshot) would otherwise have her
    approach pull the 30-min median away from the hook.
    """
    slow = b[b.sog_kn.fillna(0) < 1.5]
    if slow.empty:
        last = b[b.t >= b.t.iloc[-1] - pd.Timedelta("30min")]
    else:
        recent = slow[slow.t >= slow.t.iloc[-1] - pd.Timedelta("10min")]
        last = recent if len(recent) else slow
    mx, my = last.x.median(), last.y.median()
    near = (np.hypot(b.x - mx, b.y - my) < 300) & (b.sog_kn.fillna(0) < 1.5)
    idx = np.flatnonzero(~near.values)
    start = idx[-1] + 1 if len(idx) else 0
    return b.iloc[start:].copy(), (b.iloc[:start].copy() if start > 0 else b.iloc[:0].copy())


def boat_fit(name, b, dims_cache, wind_from):
    mmsi = BOATS[name]
    sit, before = settled_segment(b)
    D = SC.dims_for_mmsi(dims_cache, mmsi)
    has_dims = SC.dims_are_usable(D)
    hb = sit.heading_true_deg.where((sit.heading_true_deg >= 0) & (sit.heading_true_deg < 360))
    head_ok = bool(hb.notna().mean() > 0.5)
    # 1) is there enough swing to fit an anchor? judged on raw antenna positions (no shift), so the
    #    rode-bearing shift can't manufacture a circle.
    xa, ya = sit.x.values.astype(float), sit.y.values.astype(float)
    fit = None; usable = False
    c = I.kasa_circle(xa, ya) if len(xa) >= 40 else None
    if c:
        arc_a = I.arc_width_deg(xa, ya, c[0], c[1]); usable = arc_a >= 90 and 30 <= c[2] <= 400
    def shift_and_fit(usable):
        fit = None
        # 2) shift antenna -> bow
        if has_dims and usable:
            sb, info = SC.apply_bow_shift(sit[["t", "x", "y", "heading_true_deg", "cog_true_deg", "sog_kn"]].reset_index(drop=True), D)
            hsrc = info["heading_source"].replace("_", " ")
        elif has_dims:
            fb, fc = SC.from_bow_center_ft(D)
            h = hb.values.copy() if head_ok else np.full(len(sit), np.nan)
            need = ~np.isfinite(h)
            # one constant heading (mean wind over her settled period): a pure translation, so the
            # 20-60 ft antenna lever can't turn wind-direction noise into fake motion
            wv = np.radians(wind_at(sit.t.values))
            h[need] = (math.degrees(math.atan2(np.sin(wv).mean(), np.cos(wv).mean())) + 360) % 360
            bx, by = SC.antenna_to_bow_xy(xa, ya, h, fb, fc)
            sb = sit[["t", "heading_true_deg"]].reset_index(drop=True); sb["x"], sb["y"] = bx, by
            info = {"from_bow_ft": fb, "from_center_ft": fc}
            hsrc = "broadcast" if head_ok else "assumed head to the mean wind (no heading broadcast, swing too small for a rode bearing)"
        else:
            sb = sit[["t", "x", "y", "heading_true_deg"]].reset_index(drop=True); info = {}
            hsrc = None
        dims_txt = (f"AIS offsets: antenna {info['from_bow_ft']:.0f} ft aft of bow, {abs(info['from_center_ft']):.0f} ft {'stbd' if info['from_center_ft'] >= 0 else 'port'}; heading {hsrc}"
                    if has_dims else "broadcasts no antenna offsets: antenna positions used")
        x, y = sb.x.values.astype(float), sb.y.values.astype(float)
        mx, my = float(np.median(x)), float(np.median(y))
        spread95 = float(np.percentile(np.hypot(x - mx, y - my), 95)) if len(x) else float("nan")
        if usable:
            c = I.kasa_circle(x, y)
            if c:
                cx, cy, r = c; arc = I.arc_width_deg(x, y, cx, cy)
                d = np.hypot(x - cx, y - cy); rms = float(np.sqrt(np.mean((d - r) ** 2)))
                blk = ((sb.t - sb.t.min()).dt.total_seconds() // 1800).astype(int).values; ub = np.unique(blk)
                cs = []
                if len(ub) >= 6:
                    rng = np.random.default_rng(1)
                    for _ in range(300):
                        sel = np.concatenate([np.flatnonzero(blk == u) for u in rng.choice(ub, len(ub))])
                        cc = I.kasa_circle(x[sel], y[sel])
                        if cc: cs.append(cc[:2])
                u95 = float(np.percentile(np.hypot(np.array(cs)[:, 0] - cx, np.array(cs)[:, 1] - cy), 95)) if len(cs) > 50 else float("nan")
                u95 = math.hypot(u95, 3.0) if np.isfinite(u95) else u95
                fit = dict(x=cx, y=cy, r=r, arc=arc, rms=rms, u95=u95, usable=bool(np.isfinite(u95) and u95 <= 30 and 20 < r < 400))

        return sb, dims_txt, x, y, mx, my, spread95, fit
    sb, dims_txt, x, y, mx, my, spread95, fit = shift_and_fit(usable)
    if usable and not (fit and fit["usable"]) and not head_ok:
        # fit failed after all: fall back to head-to-wind bow shift
        sb, dims_txt, x, y, mx, my, spread95, fit0 = shift_and_fit(False)
        fit = fit0 or fit
    # baseline = first 60 min of the settled segment; recent = last 30 min
    t0 = sb.t.min(); tN = sb.t.max()
    b0 = sb[sb.t <= t0 + pd.Timedelta("60min")]; b1 = sb[sb.t >= tN - pd.Timedelta("30min")]
    B = (float(b0.x.median()), float(b0.y.median())); R = (float(b1.x.median()), float(b1.y.median()))
    disp = math.hypot(R[0] - B[0], R[1] - B[1])
    # half-hour medians: path of the boat over time
    hh = sb.set_index("t")[["x", "y"]].resample("30min").median().dropna()
    steps = np.hypot(np.diff(hh.x.values), np.diff(hh.y.values)) if len(hh) > 1 else np.array([])
    moving_fix = bool((sit.sog_kn.fillna(0) >= 1.5).any())
    if fit and fit["usable"]:
        dd = np.hypot(x - fit["x"], y - fit["y"])
        lim = fit["r"] + max(20.0, 3 * fit["rms"])
        out = pd.Series(dd > lim, index=sb.t)
        tail = out[out.index >= tN - pd.Timedelta("30min")]
        verdict = "DRAGGING?" if tail.mean() > 0.5 else "holding"
        why = f"{'outside' if verdict != 'holding' else 'inside'} her fitted swing circle (r {fit['r']:.0f} ft) over the last 30 min"
    elif disp <= HOLD_FT:
        verdict = "holding"; why = f"bow position moved {disp:.0f} ft since she settled (under {HOLD_FT:.0f} ft)"
    elif disp <= SWING_MAX_FT:
        verdict = "moved, likely swing"; why = f"moved {disp:.0f} ft since settling; within what a wind shift can swing a boat here"
    else:
        verdict = "DRAGGED or re-anchored"; why = f"moved {disp:.0f} ft since settling, more than any swing here"
    # relative motion to us: logged AIS range/bearing (their antenna to our GPS)
    rel = b[b.t >= T_SETTLE]
    rr = rel.range_nm * NM_FT
    first_t = b.t.min()
    pre = first_t < T_DOWN
    arr_t = sit.t.min()
    rec = dict(name=name, data_since=fmt(first_t), n_fixes=int(len(b)), n_settled=int(len(sit)),
               settled_since=fmt(arr_t), here_before_us=(False if pd.isna(arr_t) else bool(arr_t < T_DOWN)),
               length_ft=float(b.length_ft.max()) if b.length_ft.notna().any() else None,
               heading_broadcast=bool(sit.heading_true_deg.notna().mean() > 0.5),
               offsets=dims_txt, offsets_applied=bool(has_dims),
               anchor_fit=("fitted" if fit and fit["usable"] else ("swing fit too uncertain" if fit else "not fittable yet (too little swing)")),
               anchor_xy=(round(fit["x"], 1), round(fit["y"], 1)) if fit and fit["usable"] else None,
               anchor_u95_ft=round(fit["u95"]) if fit and fit["usable"] else None,
               swing_r_ft=round(fit["r"]) if fit and fit["usable"] else None,
               arc_deg=round(fit["arc"]) if fit else None,
               position_spread95_ft=round(spread95), moved_since_settled_ft=round(disp),
               move_brg=round(brg(R[0] - B[0], R[1] - B[1])) if disp > 5 else None,
               largest_30min_step_ft=round(float(steps.max())) if len(steps) else 0,
               sog_over_1_5_while_settled=moving_fix,
               range_now_ft=round(float(rr.iloc[-1])) if len(rr) else None, brg_now=round(float(rel.bearing_true_deg.iloc[-1])) if len(rel) else None,
               range_min_ft=round(float(rr.min())) if len(rr) else None, range_min_t=fmt(rel.t.iloc[int(np.argmin(rr.values))]) if len(rr) else None,
               range_max_ft=round(float(rr.max())) if len(rr) else None,
               last_fix=fmt(b.t.max()), last_t=b.t.max(), verdict=verdict, why=why)
    if fit and fit["usable"]:
        rec["anchor_from_ours"] = None
    return rec, sb, before, fit, (mx, my)


REACH_UNC95_FT = 50.0     # 95% spread of the assumed bow-to-anchor reach: 3:1-7:1 scope on ~15-20 ft
                          # (11-12 ft depth + bow height) spans ~45-135 ft horizontal around the assumed value


def _ellipse_r(up, cr, axis_deg, bearing_deg):
    """Radius of the 95% oval (semi-axes up along axis_deg, cr across) in the direction bearing_deg."""
    t = math.radians(bearing_deg - axis_deg)
    return 1.0 / math.sqrt((math.cos(t) / up) ** 2 + (math.sin(t) / cr) ** 2)


def _sc_anchor(sb, name, wind_from, now_et, assumed_reach):
    """Storm Report anchor estimate (storm_charts.fit_anchor), on bow-shifted fixes, with this
    anchorage's assumed reach. Fallback adds the reach-assumption spread along the wind axis."""
    keep = SC.SCOPE_ASSUMED_FT
    SC.SCOPE_ASSUMED_FT = float(assumed_reach)
    try:
        rec = SC.fit_anchor(sb[["t", "x", "y"]].reset_index(drop=True), name, None, float(wind_from), now_et, None, dims=None)
    finally:
        SC.SCOPE_ASSUMED_FT = keep
    rec.pop("mmsi", None); rec.pop("uncertainty_history", None)
    lat, lon = ll(rec["x_ft"], rec["y_ft"]); rec["lat"], rec["lon"] = round(lat, 7), round(lon, 7)
    u = rec["uncertainty_ft"]
    if not rec["method"].startswith("least_squares"):
        u["gps_fit_upwind"] = u["upwind"]
        u["upwind"] = round(math.hypot(u["upwind"], REACH_UNC95_FT), 1)
        u["approx_95_ft"] = max(u["upwind"], u["crosswind"])
        rec["notes"] = (f"Swing too narrow for a circle fit. Anchor = median bow position shifted {assumed_reach:.0f} ft upwind "
                        f"({wind_from:03.0f}°), {assumed_reach:.0f} ft being Boat dashboard's own median swing here ({CHAIN_FT:.0f} ft chain, ~{WATER_FT:.0f} ft). "
                        f"Along-wind 95% includes ±{REACH_UNC95_FT:.0f} ft for her unknown scope.")
    return rec


def boat_anchor(name, sb, state, reset, now_et, wind_from, assumed_reach):
    """Estimated anchor (X + 95% oval) and swing circle, Storm Report style. Locked in watch_state.json;
    later runs test her bow against the locked circle and the current estimate against the locked oval."""
    anchors = state.setdefault("anchors", {})
    cur = _sc_anchor(sb, name, wind_from, now_et, assumed_reach)
    lock = None if reset else anchors.get(name)
    if lock is None:
        u = cur["uncertainty_ft"]
        fitted = cur["method"].startswith("least_squares")
        lock = dict(cx=cur["x_ft"], cy=cur["y_ft"], up=u["upwind"], cr=u["crosswind"], axis=u["major_axis_deg"], u95=u["approx_95_ft"],
                    r=round(SC.swing_radius_ft(cur)), method=cur["method"], fitted=fitted,
                    assumed_reach_ft=None if fitted else round(assumed_reach), wind_from=round(wind_from),
                    n_fixes=int(len(sb)), built_from=f"{fmt(sb.t.min())} to {fmt(sb.t.max())}", t_end=str(sb.t.max()),
                    locked_et=str(now_et.floor("s")), notes=cur.get("notes", ""))
        lock["short"] = (f"anchor fit ±{lock['u95']:.0f} ft" if fitted else f"anchor ±{lock['u95']:.0f} ft, reach {lock['assumed_reach_ft']} assumed")
        anchors[name] = lock
    # 1) bow outside the locked swing circle by more than the anchor's 95% uncertainty in that direction, 2+ min
    d = np.hypot(sb.x - lock["cx"], sb.y - lock["cy"]).values
    bb = np.array([brg(x - lock["cx"], y - lock["cy"]) for x, y in zip(sb.x, sb.y)])
    marg = np.array([max(OUTSIDE_FT, _ellipse_r(lock["up"], lock["cr"], lock["axis"], b_)) for b_ in bb])
    after = (sb.t > pd.Timestamp(lock["t_end"])).values
    out = (d > lock["r"] + marg) & after
    flag, worst, i = False, 0.0, 0
    while i < len(out):
        if out[i]:
            j = i
            while j + 1 < len(out) and out[j + 1]: j += 1
            if j > i and (sb.t.iloc[j] - sb.t.iloc[i]).total_seconds() >= OUTSIDE_MIN_S: flag = True
            worst = max(worst, float((d[i:j + 1] - lock["r"]).max()))
            i = j + 1
        else:
            i += 1
    # 2) current anchor estimate from her last 30 min (same method) outside the locked oval
    rec30 = sb[sb.t >= sb.t.max() - pd.Timedelta("30min")]
    if lock["fitted"]:
        ax_, ay_ = cur["x_ft"], cur["y_ft"]
    else:
        up_u = (math.sin(math.radians(wind_from)), math.cos(math.radians(wind_from)))
        ax_ = float(rec30.x.median()) + assumed_reach * up_u[0]; ay_ = float(rec30.y.median()) + assumed_reach * up_u[1]
    sh = math.hypot(ax_ - lock["cx"], ay_ - lock["cy"]); shb = brg(ax_ - lock["cx"], ay_ - lock["cy"]) if sh > 0 else 0
    shift_out = sh > _ellipse_r(lock["up"], lock["cr"], lock["axis"], shb)
    res = dict(lock)
    res.update(now_from_anchor_ft=round(float(d[-1])), n_new_fixes=int(after.sum()), anchor_shift_ft=round(sh),
               anchor_shift_outside_oval=bool(shift_out), worst_beyond_swing_ft=round(worst) if worst > 0 else 0,
               status="OUTSIDE CIRCLE" if (flag or shift_out) else ("inside" if d[-1] <= lock["r"] + marg[-1] else "edge"))
    return res


# ------------------------------------------------------------------ shared neighbour refit (map + neighbor_refit.py)
# "Check the radius circle for NEIGHBOR 24, it doesn't match the swing" and "confirm the area
# of uncertainty is dynamically adjusting over time". One function, used by the map AND the boat report, so both print
# the same numbers. Every run refits from ALL swing fixes since she set her anchor (no locked first-window prior).
SET_SKIP_MIN = 20.0   # a neighbour's first 20 min after she stops are her anchor set / back-down, not her swing
SWING_MIN_FIXES = 10


def swing_start(t_series, t_settle=None):
    """Start of a neighbour's swing data: her settled start + SET_SKIP_MIN (never before Boat dashboard's engines-off),
    unless that leaves fewer than SWING_MIN_FIXES fixes.

    Boats already here whose AIS went dark before we arrived have no fixes after T_SETTLE; use her
    own logged swing (set + SET_SKIP_MIN, falling back to t_set if that leaves too few fixes).
    """
    t_settle = T_SETTLE if t_settle is None else t_settle
    t_set = t_series.min()
    if t_set <= T_DOWN + pd.Timedelta("5min"):   # anchored before us
        if int((t_series >= t_settle).sum()) < SWING_MIN_FIXES:
            t0 = t_set + pd.Timedelta(minutes=SET_SKIP_MIN)
            if int((t_series >= t0).sum()) < SWING_MIN_FIXES:
                t0 = t_set
            return t0
        return t_settle
    t0 = max(t_settle, t_set + pd.Timedelta(minutes=SET_SKIP_MIN))
    if int((t_series >= t0).sum()) < SWING_MIN_FIXES: t0 = max(t_settle, t_set)
    return t0


def neighbor_reach_prior(g15):
    """Assumed bow-to-anchor reach for neighbours with no usable swing arc = Boat dashboard's own median roller-to-anchor
    distance from the refined (max-reach) fit, recomputed every run. Same number for the map and the boat report."""
    from anchormap import refine_lib as RL
    ro = RL.refine_ours(g15, CHAIN_FT, ROLLER_TO_SEABED_FT)
    return float(ro["roller_dist_pct"]["p50"]), ro


EDGE_FIT = True          # the owner, Nov 30 2026 (NEIGHBOR 24 / NEIGHBOR 1 circles "don't make sense"): see _edge_circle
EDGE_FIT_MIN_ARC = 90.0  # deg of swing (outer-edge bins) needed before the swing edge, not the wind, places the anchor
EDGE_BOOT_BLOCK = "60min"


def _kasa(x, y):
    A = np.c_[2 * x, 2 * y, np.ones_like(x)]; bb = x * x + y * y
    (cx, cy, c), *_ = np.linalg.lstsq(A, bb, rcond=None); r2 = c + cx * cx + cy * cy
    return (float(cx), float(cy), float(math.sqrt(r2))) if r2 > 0 else None


def _edge_circle(x, y, c0, bin_deg=10, q=95, it=8, min_bins=6):
    """Circle through the outer edge of her swing (rode stretched): per 10-deg bearing bin from the centre, the fix at
    the 95th-pct distance; circle fit to those edge fixes; repeated from the new centre. Returns centre, edge radius
    and the arc (deg) the edge covers, or None."""
    cx, cy = c0; E = None
    for _ in range(it):
        a = (np.degrees(np.arctan2(x - cx, y - cy)) + 360) % 360; d = np.hypot(x - cx, y - cy)
        k = (a // bin_deg).astype(int); ex, ey = [], []
        for b_ in np.unique(k):
            m = k == b_
            if m.sum() < 3: continue
            j = np.flatnonzero(m)[np.argmin(np.abs(d[m] - np.percentile(d[m], q)))]
            ex.append(x[j]); ey.append(y[j])
        if len(ex) < min_bins: return None
        f = _kasa(np.array(ex), np.array(ey))
        if f is None: return None
        moved = math.hypot(f[0] - cx, f[1] - cy); cx, cy = f[0], f[1]; E = (np.array(ex), np.array(ey))
        if moved < 0.5: break
    arc = len(np.unique((np.degrees(np.arctan2(E[0] - cx, E[1] - cy)) + 360) % 360 // bin_deg)) * bin_deg
    return dict(cx=cx, cy=cy, r=float(np.median(np.hypot(E[0] - cx, E[1] - cy))), arc_deg=float(arc))


def _edge_prior(name, sbs, cur):
    """the owner, Nov 30 2026. The Storm Report fit only accepts a circle whose centre lies >20 ft upwind of her median
    position, judged on ONE mean wind over the whole stay. A boat that swung right round (NEIGHBOR 24 356 deg) has her
    median at the middle of her circle, so the circle was rejected and her anchor was put 91 ft 'upwind' of the median
    along the stay-mean wind: X off-centre, oval along that wind, circle far too big. When her swing edge covers
    EDGE_FIT_MIN_ARC+ the anchor is the centre of that edge instead; the oval is the 95% spread of that centre over
    60-min block resamples (+ antenna-offset term). Narrow swings keep the wind-based estimate."""
    if not EDGE_FIT or cur["method"].startswith("least_squares") or len(sbs) < 40: return None
    x, y = sbs.x.values.astype(float), sbs.y.values.astype(float)
    e = _edge_circle(x, y, (cur["x_ft"], cur["y_ft"]))
    V, rmin, rmax = RL.reach_limits(name)
    if not e or e["arc_deg"] < EDGE_FIT_MIN_ARC or not (rmin <= e["r"] <= rmax + RL.SLACK_FT): return None
    blk = sbs.t.dt.floor(EDGE_BOOT_BLOCK).values; ub = np.unique(blk); rng = np.random.default_rng(7); C_ = []
    if len(ub) >= 4:
        for _ in range(80):
            sel = np.concatenate([np.flatnonzero(blk == u) for u in rng.choice(ub, len(ub))])
            f = _edge_circle(x[sel], y[sel], (e["cx"], e["cy"]))
            if f: C_.append((f["cx"], f["cy"]))
    el = RL.ellipse95(np.array(C_)) if len(C_) >= 20 else dict(up=0.0, cr=0.0, axis=0.0)
    off = SC.AIS_UNKNOWN_ANTENNA_SYS_95_FT
    return dict(cx=e["cx"], cy=e["cy"], up=max(math.hypot(el["up"], off), RL.SLACK_FT), cr=max(math.hypot(el["cr"], off), RL.SLACK_FT),
                axis=el["axis"], r=round(e["r"]), method=f"swing-edge circle ({e['arc_deg']:.0f} deg of edge)", edge_arc_deg=e["arc_deg"])


def refine_neighbor(name, b_all, sb, dims_cache, assumed_reach, now):
    """Neighbour anchor + 95% region + swing circle, refit from every swing fix up to `now`.
    b_all: her raw AIS rows (antenna x/y); sb: bow-shifted settled fixes from boat_fit.
    Prior = Storm Report fit on the swing fixes (recomputed, not locked), clipped by refine_lib's min/max-reach rule.
    Circle: centred on the refined anchor, radius = 99th percentile of the swing bow distances (rounded up to 5 ft).
    Returns refine_lib's dict plus t_swing0, prior, n_set_fixes_dropped, circle_check."""
    from anchormap import refine_lib as RL
    t0 = swing_start(sb.t)
    sbs = sb[sb.t >= t0]
    wv = np.radians(wind_at(sbs.t.values))
    wf = (math.degrees(math.atan2(np.sin(wv).mean(), np.cos(wv).mean())) + 360) % 360
    cur = _sc_anchor(sbs, name, wf, now, assumed_reach)
    u = cur["uncertainty_ft"]
    prior = dict(cx=cur["x_ft"], cy=cur["y_ft"], up=u["upwind"], cr=u["crosswind"], axis=u["major_axis_deg"],
                 r=round(SC.swing_radius_ft(cur) or 0), method=cur["method"])
    prior = _edge_prior(name, sbs, cur) or prior
    b = b_all[(b_all.t >= t0) & (b_all.t <= now)].sort_values("t")
    if "x_ant" in b.columns: b = b.assign(x=b["x_ant"], y=b["y_ant"])
    m = BOATS.get(name) or TRACK_ONLY.get(name)
    D = SC.dims_for_mmsi(dims_cache, m) if m else None
    fb, fc = SC.from_bow_center_ft(D) if SC.dims_are_usable(D) else (0.0, 0.0)
    wf_arr, wk_arr = wind_at_with_speed(b.t.values)
    rr = RL.refine_boat(name, b, fb, fc, prior, wind_from=wf_arr, wind_kn=wk_arr)
    bx, by = rr["bow_xy"]; d = np.hypot(bx - rr["cx"], by - rr["cy"])
    rr.update(t_swing0=t0, prior=prior, wind_from=round(wf), assumed_reach_ft=round(assumed_reach), fb=fb, fc=fc,
              n_set_fixes_dropped=int(((b_all.t >= sb.t.min()) & (b_all.t < t0)).sum()),
              circle_check=dict(r=rr["r"], max_ft=round(float(d.max()), 1), p99_ft=round(float(np.percentile(d, 99)), 1),
                                inside_share=round(float((d <= rr["r"] + OUTSIDE_FT).mean()), 3)))
    return rr


def assert_circle_fits(name, rr):
    """each neighbour's circle hugs her swing: 99% of swing fixes inside r + OUTSIDE_FT,
    and the circle no more than 10 ft beyond her furthest swing fix."""
    c = rr["circle_check"]
    if c["inside_share"] < 0.99:
        raise AssertionError(f"{name}: only {c['inside_share']:.0%} of swing fixes inside her {c['r']:.0f} ft circle")
    if c["r"] > c["max_ft"] + 10:
        raise AssertionError(f"{name}: circle {c['r']:.0f} ft is more than 10 ft beyond her furthest swing fix {c['max_ft']:.0f} ft")
    return True


# ------------------------------------------------------------------ orientation + drag sector
from shapely import affinity as _aff
import copy, glob, os
SECTOR_MIN_HALF = 20.0     # deg: sector at least +/-20 deg around the measured wind-from
SECTOR_MIN_R = 2500.0      # ft
FCST_H = 12                # h of forecast folded into the sector, if a fresh file is on the box


def _rot(x, y, r):
    """Rotate world (x east, y north) CCW by r deg, so true bearing r points up."""
    c, s_ = math.cos(math.radians(r)), math.sin(math.radians(r))
    x = np.asarray(x, float); y = np.asarray(y, float)
    return x * c - y * s_, x * s_ + y * c


def _rdf(df, r, hcols=("hdg_true_deg", "heading_true_deg")):
    if df is None or not len(df): return df
    d = df.copy(); d["x"], d["y"] = _rot(d.x.values, d.y.values, r)
    for h in hcols:
        if h in d: d[h] = (d[h] - r) % 360
    return d


def rotate_ctx(ctx, r):
    if not r: return ctx
    c = dict(ctx)
    c["land"] = {"land": _aff.rotate(ctx["land"]["land"], r, origin=(0, 0))}
    c["g15"] = _rdf(ctx["g15"], r)
    a = dict(ctx["anc"]); a["x"], a["y"] = [float(v) for v in _rot(a["x"], a["y"], r)]
    if a.get("oval"):
        o = dict(a["oval"]); o["cx"], o["cy"] = [float(v) for v in _rot(o["cx"], o["cy"], r)]; o["axis"] = (o["axis"] - r) % 360; a["oval"] = o
    if a.get("region_paths"):
        a["region_paths"] = [np.column_stack(_rot(np.asarray(p)[:, 0], np.asarray(p)[:, 1], r)).tolist() for p in a["region_paths"]]
    c["anc"] = a
    NB = []
    for n in ctx["NB"]:
        m = dict(n); m["sb"] = _rdf(n["sb"], r); m["before"] = _rdf(n["before"], r)
        ci = dict(n["circle"]); ci["cx"], ci["cy"] = [float(v) for v in _rot(ci["cx"], ci["cy"], r)]; ci["axis"] = (ci["axis"] - r) % 360
        if ci.get("region_paths"):
            ci["region_paths"] = [np.column_stack(_rot(np.asarray(p)[:, 0], np.asarray(p)[:, 1], r)).tolist() for p in ci["region_paths"]]
        m["circle"] = ci
        if n.get("old_set"):
            os_ = dict(n["old_set"]); os_["sb"] = _rdf(os_["sb"], r); oc = dict(os_["circle"])
            oc["cx"], oc["cy"] = [float(v) for v in _rot(oc["cx"], oc["cy"], r)]; oc["axis"] = (oc["axis"] - r) % 360
            if oc.get("region_paths"):
                oc["region_paths"] = [np.column_stack(_rot(np.asarray(p)[:, 0], np.asarray(p)[:, 1], r)).tolist() for p in oc["region_paths"]]
            os_["circle"] = oc; m["old_set"] = os_
        if n.get("between") is not None: m["between"] = _rdf(n["between"], r)
        m["repos"] = [dict(rp, **dict(zip(("x", "y"), [float(v) for v in _rot(rp["x"], rp["y"], r)]))) for rp in n.get("repos", [])]
        if n.get("fit"):
            f = dict(n["fit"])
            if "x" in f and f["x"] is not None: f["x"], f["y"] = [float(v) for v in _rot(f["x"], f["y"], r)]
            m["fit"] = f
        NB.append(m)
    c["NB"] = NB
    c["xtr"] = [(nm, _rdf(df, r)) for nm, df in ctx.get("xtr", [])]
    w = dict(ctx["wind"]); w["from_deg"] = (w["from_deg"] - r) % 360; c["wind"] = w
    if ctx.get("sector"):
        sct = dict(ctx["sector"]); sct["lo"] = sct["lo"] - r; sct["hi"] = sct["hi"] - r; c["sector"] = sct
    if ctx.get("depth"):
        dd = ctx["depth"]
        c["depth"] = dict(segs=[np.column_stack(_rot(sg[:, 0], sg[:, 1], r)) for sg in dd["segs"]],
                          snd=[(lab, *[float(v) for v in _rot(x, y, r)]) for lab, x, y in dd["snd"]])
    if ctx.get("edge_from"): c["edge_from"] = tuple(float(v) for v in _rot(*ctx["edge_from"], r))
    c["rot"] = r
    return c


def _cdiff(a, b):
    return (a - b + 180) % 360 - 180


def latest_forecast(now):
    """Next-FCST_H-h wind-from directions from the freshest PredictWind/Windy tables on the box (<24 h old).
    Returns per-step median across all models, or None."""
    files = []
    for pat in (str(Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'wx*/pw_majors.csv'), str(Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'wx*/windy_wind.csv')):
        c = sorted(glob.glob(pat), key=os.path.getmtime)
        if c and time.time() - os.path.getmtime(c[-1]) < 86400: files.append(c[-1])
    if not files: return None
    rows = []
    for f in files:
        d = pd.read_csv(f).rename(columns={"wd_deg_true_from": "wd_deg"})
        d["t"] = pd.to_datetime(d.time_local_ET).dt.tz_localize("America/Nassau")
        rows.append(d[["t", "model", "wd_deg"]].assign(src=Path(f).name))
    d = pd.concat(rows).dropna(subset=["wd_deg"])
    d = d[(d.t >= now - pd.Timedelta("90min")) & (d.t <= now + pd.Timedelta(hours=FCST_H))]
    if d.empty: return None
    med = {}
    for t, g in d.groupby("t"):
        rr = np.radians(g.wd_deg.values); mu = math.degrees(math.atan2(np.sin(rr).mean(), np.cos(rr).mean()))
        med[t] = (mu + np.median(_cdiff(g.wd_deg.values, mu))) % 360
    return dict(files=sorted({Path(f).parent.name + "/" + Path(f).name for f in files}),
                models=sorted(d.model.unique().tolist()), steps={t.strftime("%-I %p %a"): round(v) for t, v in sorted(med.items())},
                t0=min(med), t1=max(med))


def drag_sector(H, now):
    w = H[H.t >= now - pd.Timedelta("2h")].dropna(subset=["awa_deg", "hdg_true_deg"]).set_index("t")
    wd = ((w.hdg_true_deg + w.awa_deg) % 360)
    rad = np.radians(wd); sn, cs_ = np.sin(rad).resample("1min").mean(), np.cos(rad).resample("1min").mean()
    m1 = ((np.degrees(np.arctan2(sn, cs_)) + 360) % 360).dropna()
    mu = (math.degrees(math.atan2(np.sin(np.radians(m1)).mean(), np.cos(np.radians(m1)).mean())) + 360) % 360
    dev = _cdiff(m1.values, mu)
    mlo, mhi = float(np.percentile(dev, 5)), float(np.percentile(dev, 95))
    lo, hi = min(mlo, -SECTOR_MIN_HALF), max(mhi, SECTOR_MIN_HALF)
    fc = latest_forecast(now)
    if fc:
        fd = [_cdiff(v, mu) for v in fc["steps"].values()]
        lo, hi = min(lo, min(fd)), max(hi, max(fd))
    return dict(center=round(mu), lo=mu + lo, hi=mu + hi, meas_lo=round((mu + mlo) % 360), meas_hi=round((mu + mhi) % 360),
                n_min=len(m1), t0=m1.index[0], fc=fc)


def in_sector(b, sct):
    return (b - sct["lo"]) % 360 <= (sct["hi"] - sct["lo"])


def draw_rose(ax, loc, size, r):
    """8-point rose whose N arrow points to true north on a map rotated so bearing r is up; letters upright."""
    from matplotlib.patches import Polygon as MPoly
    ins = ax.inset_axes([loc[0], loc[1], size, size]); ins.set_xlim(-1.35, 1.35); ins.set_ylim(-1.35, 1.35)
    ins.set_aspect("equal"); ins.axis("off"); ins.set_facecolor("none")
    ins.add_patch(Circle((0, 0), 1.0, facecolor="white", edgecolor="#222", lw=1.2, zorder=1, alpha=0.94))
    ins.add_patch(Circle((0, 0), 0.62, facecolor="none", edgecolor="#222", lw=0.5, zorder=2))
    for ang in range(0, 360, 45):
        th = np.radians(ang - r); major = ang % 90 == 0; r_out = 1.0 if major else 0.80; w = 0.12 if major else 0.07; perp = th + np.pi / 2
        tip = (r_out * np.sin(th), r_out * np.cos(th)); mid = (0.42 * r_out * np.sin(th), 0.42 * r_out * np.cos(th))
        bl = (0.10 * np.sin(th) - w * np.sin(perp), 0.10 * np.cos(th) - w * np.cos(perp)); br = (0.10 * np.sin(th) + w * np.sin(perp), 0.10 * np.cos(th) + w * np.cos(perp))
        ins.add_patch(MPoly([tip, bl, mid], closed=True, facecolor="#c1121f" if ang == 0 else "#222", edgecolor="#222", lw=0.35, zorder=3))
        ins.add_patch(MPoly([tip, br, mid], closed=True, facecolor="white", edgecolor="#222", lw=0.35, zorder=3))
    ins.add_patch(Circle((0, 0), 0.07, facecolor="#222", edgecolor="#222", lw=0, zorder=4))
    for ang, lab in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
        th = np.radians(ang - r)
        ins.text(1.22 * np.sin(th), 1.22 * np.cos(th), lab, ha="center", va="center", fontsize=7.0, fontweight="bold", color="#c1121f" if lab == "N" else "#222", zorder=5)
    return ins


def frame_for(pts_boats, pts_all):
    """Phone frame (4:5 w:h, taller allowed) holding pts_all. Boats sit in one side column (<= 36% of the width)
    so the status panel (60% wide) fits beside them, over water or land. Returns ext and a clarity score
    (= share of the frame that is boats + nearest land, higher = less wasted space)."""
    bx = np.array(pts_boats); al = np.array(pts_all)
    ax0, ax1, ay0, ay1 = al[:, 0].min(), al[:, 0].max(), al[:, 1].min(), al[:, 1].max()
    b0, b1 = bx[:, 0].min(), bx[:, 0].max()
    Ww = max((ax1 - ax0) * 1.06, (b1 - b0) / 0.36); Hh = max((ay1 - ay0) * 1.08, Ww * 1.25)
    Ww = max(Ww, Hh * 0.8)
    if (b0 - ax0) <= (ax1 - b1): x0 = b0 - 0.03 * Ww          # boats on the left, panel room to the right
    else: x0 = b1 + 0.03 * Ww - Ww                          # boats on the right
    x0 = min(x0, ax0 - 0.02 * Ww); x0 = max(x0, ax1 + 0.02 * Ww - Ww)
    ym = (ay0 + ay1) / 2
    return (x0, x0 + Ww, ym - Hh / 2, ym + Hh / 2), ((ax1 - ax0) * (ay1 - ay0)) / (Ww * Hh)


# ------------------------------------------------------------------ charts
def base_ax(fig, ext, land, rect=(0.03, 0.03, 0.94, 0.94)):
    xmin, xmax, ymin, ymax = ext
    ax = fig.add_axes(list(rect)); ax.set_xlim(xmin, xmax); ax.set_ylim(ymin, ymax); ax.set_aspect("equal")
    ax.set_xticks([]); ax.set_yticks([]); ax.set_facecolor(PAPER["water"])
    for sp in ax.spines.values(): sp.set_color("#3a3224"); sp.set_linewidth(1.0)
    g = land["land"].intersection(SBox(xmin, ymin, xmax, ymax))
    if not g.is_empty: S.add_shapely(ax, g.buffer(0), PAPER["land"], PAPER["coast"], lw=1.25, zorder=1)
    return ax


def scale_bar(ax, ext, L, fx=0.58, fy=0.05):
    xmin, xmax, ymin, ymax = ext; xs, ys = xmax - xmin, ymax - ymin
    sx, sy = xmin + fx * xs, ymin + fy * ys; t = 0.007 * ys
    ax.plot([sx, sx + L], [sy, sy], color="#111", lw=3.0, solid_capstyle="butt", zorder=16)
    for xx in (sx, sx + L): ax.plot([xx, xx], [sy - t, sy + t], color="#111", lw=2.2, zorder=16)
    ax._am_keepout_data = getattr(ax, "_am_keepout_data", []) + [(sx - 0.01 * xs, sy - 0.012 * ys, sx + L + 0.01 * xs, sy + 0.035 * ys)]
    ax.text(sx + L / 2, sy + 2 * t, f"{L:.0f} ft", ha="center", fontsize=7.0, fontweight="bold", color="#111", zorder=16, path_effects=halo("white", 2.4))._am_part = True
    return (sx - 0.02 * xs, sy - 0.03 * ys, sx + L + 0.02 * xs, sy + 0.05 * ys)


def label(ax, x, y, txt, c, dx, dy, ha="left", fs=6.6, prio=5):
    t = ax.text(x + dx, y + dy, txt, fontsize=fs, fontweight="bold", color=c, ha=ha, va="center", zorder=15, path_effects=halo("white", 2.4))
    t._am_anchor = (x, y); t._am_prio = prio   # re-placed by TF.place_labels once everything else is drawn
    return t


X_MIN_FT, X_MAX_FT = 4.0, 15.0   # X half-arm clamp (ft)


def x_arm_ft(area_sqft):
    """X half-arm = half the 95% region's equivalent radius sqrt(area/pi), clamped 4-15 ft:
    the better we know the anchor, the smaller the X."""
    if area_sqft is None or not np.isfinite(area_sqft) or area_sqft <= 0: return X_MAX_FT
    return float(min(X_MAX_FT, max(X_MIN_FT, 0.5 * math.sqrt(area_sqft / math.pi))))


def draw_x(ax, x, y, arm, color, ext, z=11):
    """Thin X; on wide maps never smaller than ~0.35% of the frame width so it stays visible."""
    s = max(arm, 0.0035 * (ext[1] - ext[0]))
    for lw, c, zz in ((1.7, "white", z), (0.9, color, z + 0.1)):
        ax.plot([x - s, x + s], [y - s, y + s], color=c, lw=lw, zorder=zz, solid_capstyle="round")
        ax.plot([x - s, x + s], [y + s, y - s], color=c, lw=lw, zorder=zz, solid_capstyle="round")


def _draw_region(ax, paths, color, z=7):
    from matplotlib.patches import Polygon as _Poly
    for p in paths:
        ax.add_patch(_Poly(np.asarray(p), closed=True, facecolor=color, edgecolor="none", alpha=0.16, zorder=z))
        ax.add_patch(_Poly(np.asarray(p), closed=True, facecolor="none", edgecolor=color, lw=1.3, ls=(0, (3, 2)), alpha=0.85, zorder=z + 0.1))


def _visible_anchor(ext, xs, ys, ref):
    """a boat cut off at the frame edge still gets her name. Returns the in-frame point of her
    icon / circle / track nearest her icon (ref), pulled 4% inside the edge, or None if nothing of her is in the frame."""
    xmin, xmax, ymin, ymax = ext; mx, my = 0.04 * (xmax - xmin), 0.04 * (ymax - ymin)
    xs = np.asarray(xs, float); ys = np.asarray(ys, float); k = np.isfinite(xs) & np.isfinite(ys)
    xs, ys = xs[k], ys[k]
    vis = (xs > xmin) & (xs < xmax) & (ys > ymin) & (ys < ymax)
    if not vis.any(): return None
    xv, yv = np.clip(xs[vis], xmin + mx, xmax - mx), np.clip(ys[vis], ymin + my, ymax - my)
    i = int(np.argmin(np.hypot(xv - ref[0], yv - ref[1])))
    return float(xv[i]), float(yv[i])


def _edge_label(fig, ax, ext, frm, to, nm, txt, c, rot=0.0):
    """the owner, Nov 24 2026 ("NEIGHBOR 5 isn't on the map, why is her label on NEIGHBOR 218's anchor?"): a boat whose icon is
    outside the frame gets no label inside the chart next to other boats. She gets an edge arrow instead: where the
    line from Boat dashboard toward her leaves the chart, an arrow pointing at her, with her name, range and true bearing."""
    xmin, xmax, ymin, ymax = ext; W, H = xmax - xmin, ymax - ymin
    x0, y0 = frm; dx, dy = to[0] - x0, to[1] - y0; dist = math.hypot(dx, dy)
    if dist < 1: return None
    ux, uy = dx / dist, dy / dist
    mx, my = 0.025 * W, 0.025 * H
    ts = []
    if ux > 0: ts.append((xmax - mx - x0) / ux)
    if ux < 0: ts.append((xmin + mx - x0) / ux)
    if uy > 0: ts.append((ymax - my - y0) / uy)
    if uy < 0: ts.append((ymin + my - y0) / uy)
    t = max(0.0, min(ts)) if ts else 0.0
    ex, ey = x0 + t * ux, y0 + t * uy
    L = 0.06 * min(W, H); ix, iy = ex - L * ux, ey - L * uy
    a = ax.annotate("", xy=(ex, ey), xytext=(ix, iy), arrowprops=dict(arrowstyle="-|>", color=c, lw=1.6, mutation_scale=11), zorder=14)
    a._am_part = True
    b_true = (brg(dx, dy) + rot) % 360
    tt = label(ax, ix, iy, f"{nm} off chart\n{dist:,.0f} ft {b_true:03.0f}°T" + (f"\n{txt}" if txt else ""), c, 0, 0, fs=6.4)
    tt._am_boat = nm; tt._am_offchart = (ex, ey); tt._am_maxr = 34
    fig._am_boats = getattr(fig, "_am_boats", set()) | {nm}
    return tt


def _circle_pts(cx, cy, r, n=72):
    a = np.linspace(0, 2 * np.pi, n); return cx + r * np.cos(a), cy + r * np.sin(a)


def wind_badge(fig, ax, wind, reserved_boxes=None, land=None, circles=None, icons=None):
    """Wind box sized tightly to its barb and text (the owner, Nov 22 2026: no empty space); placed like the
    Storm Report badge, in open water clear of boats, circles, labels and the rose / scale bar."""
    lab = wind.get("label") or ""; from_deg = wind.get("from_deg"); kn = wind.get("kn")
    if from_deg is None or kn is None or not lab: return None
    lines = lab.split(" · ", 1) if " · " in lab else [lab]
    fs = 6.5; tw = max(TF.text_w_in(l, fs, "bold") for l in lines)
    pad, barb = 0.06, 0.30
    W_in = pad + barb + 0.05 + tw + pad; H_in = 2 * pad + 0.115 * len(lines) + 0.02 * (len(lines) - 1) + 0.04
    pos = ax.get_position(); fw, fh = fig.get_size_inches(); aw, ah = pos.width * fw, pos.height * fh
    iw, ih = W_in / aw, H_in / ah
    xmin, xmax = ax.get_xlim(); ymin, ymax = ax.get_ylim(); xs_, ys_ = xmax - xmin, ymax - ymin
    box = lambda fx, fy: (xmin + fx * xs_, ymin + fy * ys_, xmin + (fx + iw) * xs_, ymin + (fy + ih) * ys_)
    def ok(fx, fy):
        if fx < 0.008 or fy < 0.008 or fx + iw > 0.992 or fy + ih > 0.992: return False
        b = box(fx, fy)
        for r in reserved_boxes or []:
            if r is not None and SC._overlaps(b, r, pad=12): return False
        for it in icons or []:
            ox, oy = it[0], it[1]; pd_ = it[2] if len(it) > 2 else 28
            if math.hypot(ox - min(max(ox, b[0]), b[2]), oy - min(max(oy, b[1]), b[3])) < pd_: return False
        for cx, cy, rad in circles or []:
            for px, py in ((b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3]), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)):
                if math.hypot(px - cx, py - cy) < rad + 12: return False
        if land is not None:
            g = land["land"] if isinstance(land, dict) else land
            if g is not None and not g.is_empty and SBox(*b).intersects(g): return False
        return True
    cands = [(fx, fy) for fy in (0.86, 0.78, 0.70, 0.62, 0.54, 0.46, 0.38, 0.30, 0.22, 0.14) for fx in (0.70, 0.60, 0.50, 0.40, 0.30, 0.20, 0.10, 0.02, 0.80)]
    cands = [(min(fx, 0.99 - iw), fy) for fx, fy in cands]
    ch = next((c for c in cands if ok(*c)), None)
    if ch is None:   # no room outside the boats' box: drop that big reservation, still clear of every icon, circle and label
        _area = xs_ * ys_
        reserved_boxes = [r for r in (reserved_boxes or []) if r is None or (r[2] - r[0]) * (r[3] - r[1]) < 0.25 * _area]
        ch = next((c for c in cands if ok(*c)), None)
    if ch is None:
        land = None; ch = next((c for c in cands if ok(*c)), (0.6, 0.6))
    fx, fy = ch
    ins = ax.inset_axes([fx, fy, iw, ih], zorder=18)
    ins.set_xlim(0, W_in); ins.set_ylim(0, H_in); ins.set_xticks([]); ins.set_yticks([])
    for sp in ins.spines.values(): sp.set_color("#3a3224"); sp.set_linewidth(0.6)
    ins.set_facecolor("#f7f1e4")
    cy = H_in / 2
    SC.draw_wind_barb_symbol(ins, (pad + barb / 2, cy), from_deg, kn, staff=0.14, color="#1a1a1a", lw=1.5, z=3)
    tx = pad + barb + 0.05; n = len(lines); step = 0.135
    for i, l in enumerate(lines):
        ins.text(tx, cy + (n - 1) * step / 2 - i * step, l, fontsize=fs, fontweight="bold", color="#1a1a1a", ha="left", va="center")
    ins._am_box = True
    return box(fx, fy)


def place_callouts(fig, ax, items):
    """a callout box must never sit on any boat's track, circle, icon or label.
    Try offsets around the point and keep the one whose box (and leader line) touches the fewest drawn things."""
    if not items: return
    from matplotlib.path import Path as MPath
    fig.canvas.draw(); rend = fig.canvas.get_renderer()
    def obstacles():
        pts = []
        for ln in ax.lines:
            xy = ln.get_xydata()
            if xy is None or len(xy) < 1: continue
            d = ln.get_transform().transform(np.asarray(xy, float))
            for a_, b_ in zip(d[:-1], d[1:]):
                if not (np.all(np.isfinite(a_)) and np.all(np.isfinite(b_))): continue
                k = max(2, int(np.hypot(*(b_ - a_)) / 2))
                pts.append(np.linspace(a_, b_, k))
            pts.append(d[np.all(np.isfinite(d), axis=1)])
        for pa in ax.patches:
            try:
                v = pa.get_transform().transform(pa.get_path().interpolated(40).vertices)
                if pa.get_facecolor()[3] > 0.3 or pa.get_fill() is False or True: pts.append(v)
            except Exception: pass
        return np.vstack([q for q in pts if len(q)]) if pts else np.empty((0, 2))
    bb_ax = ax.get_window_extent(rend)
    for it in items:
        P = obstacles(); boxes = [t.get_window_extent(rend) for t in ax.texts] + TF._keepouts(ax, rend)
        best = None
        for r_pt in (60, 90, 120, 160):
            for ang in range(0, 360, 30):
                dx, dy = r_pt * math.cos(math.radians(ang)), r_pt * math.sin(math.radians(ang))
                ha = "left" if dx > 5 else ("right" if dx < -5 else "center")
                an = ax.annotate(it["txt"], it["xy"], xytext=(dx, dy), textcoords="offset points", ha=ha, va="center", fontsize=7, color="#d10000",
                                 fontweight="bold", zorder=12, arrowprops=dict(arrowstyle="-", color="#d10000", lw=1.0),
                                 bbox=dict(boxstyle="round,pad=0.2", fc="#fff4c2", ec="#d10000", lw=0.8))
                e = an.get_window_extent(rend).expanded(1.06, 1.15)
                inside = bb_ax.contains(e.x0, e.y0) and bb_ax.contains(e.x1, e.y1)
                hit = int(np.sum((P[:, 0] >= e.x0) & (P[:, 0] <= e.x1) & (P[:, 1] >= e.y0) & (P[:, 1] <= e.y1))) if len(P) else 0
                hit += 5000 * sum(1 for b in boxes if b.overlaps(e))   # never on other text
                cost = hit + (10 ** 6 if not inside else 0) + r_pt * 0.05
                an.remove()
                if best is None or cost < best[0]: best = (cost, dx, dy, ha)
        _, dx, dy, ha = best
        ax.annotate(it["txt"], it["xy"], xytext=(dx, dy), textcoords="offset points", ha=ha, va="center", fontsize=7, color="#d10000",
                    fontweight="bold", zorder=12, arrowprops=dict(arrowstyle="-", color="#d10000", lw=1.0),
                    bbox=dict(boxstyle="round,pad=0.2", fc="#fff4c2", ec="#d10000", lw=0.8))
        it["placed"] = dict(dx=dx, dy=dy, cost=best[0])


def _depth_labels(fig, ax, ext, dep, circles, icons, ctx):
    """Soundings at their chart spots (small italic); '4.9 ft (chart)' along the contour where it is clearest of
    boats, circles, icons and labels already drawn."""
    xmin, xmax, ymin, ymax = ext; xs, ys = xmax - xmin, ymax - ymin
    for lab, x, y in dep["snd"]:
        if xmin + 0.01 * xs < x < xmax - 0.01 * xs and ymin + 0.01 * ys < y < ymax - 0.01 * ys:
            ax.text(x, y, lab, fontsize=6.0, style="italic", color=NAVY, ha="center", va="center", zorder=3, path_effects=halo("white", 1.8))
            icons.append((x, y, 0.012 * xs))   # keep the status panel / wind badge off the soundings
    fig.canvas.draw(); rend = fig.canvas.get_renderer(); inv = ax.transData.inverted()
    boxes = []
    for t in ax.texts:
        e = t.get_window_extent(rend); (a0, b0), (a1, b1) = inv.transform([(e.x0, e.y0), (e.x1, e.y1)]); boxes.append((a0, b0, a1, b1))
    boxes += ctx.get("label_boxes", [])
    best = None
    for sg in dep["segs"]:
        for i in range(2, len(sg) - 2):
            x, y = sg[i]
            if not (xmin + 0.08 * xs < x < xmax - 0.08 * xs and ymin + 0.08 * ys < y < ymax - 0.08 * ys): continue
            dc = min([abs(math.hypot(x - cx, y - cy) - r) for cx, cy, r in circles] + [math.hypot(x - ix, y - iy) - r for ix, iy, r in icons] + [1e9])
            db = min([max(b0_ - x, x - b1_, b0__ - y, y - b1__, 0) for b0_, b0__, b1_, b1__ in boxes] + [1e9])
            sc_ = min(dc, db)
            if best is None or sc_ > best[0]: best = (sc_, x, y, sg[i + 2] - sg[i - 2])
    if best:
        _, x, y, d = best; ang = math.degrees(math.atan2(d[1], d[0]))
        if ang > 90: ang -= 180
        if ang < -90: ang += 180
        t = ax.text(x, y, "4.9 ft (chart)", fontsize=6.0, style="italic", color=NAVY, ha="center", va="center", rotation=ang,
                    rotation_mode="anchor", zorder=3.2, path_effects=halo("white", 2.2))
        e = t.get_window_extent(rend); (a0, b0), (a1, b1) = inv.transform([(e.x0, e.y0), (e.x1, e.y1)])
        ctx.setdefault("label_boxes", []).append((a0, b0, a1, b1))


def sparse_anchor_guess(df, depth_ft=12.0):
    """Best-guess anchor for a boat with only a few AIS fixes (the owner, Nov 22 2026: always make the attempt).
    A boat drops at the point where her approach stops, then falls back on the rode. Anchor = that stop point;
    rode ~ the fall-back distance. If she never fell back, assume a 120 ft scope upwind of her last fix."""
    d = df.reset_index(drop=True)
    if "sog_kn" not in d or not len(d): return None
    mv = np.flatnonzero(d.sog_kn.values >= 2.0)
    if not len(mv): return None
    after = d.iloc[mv[-1] + 1:]
    st = after[after.sog_kn < 1.0]
    if not len(st): return None
    sx, sy = float(st.x.iloc[0]), float(st.y.iloc[0])
    rest = st.iloc[1:] if len(st) > 1 else st
    mx, my = float(rest.x.median()), float(rest.y.median())
    fb = math.hypot(mx - sx, my - sy)
    if fb >= 20:
        return dict(x=sx, y=sy, settled=(mx, my), fallback_ft=fb, rode_ft=math.hypot(fb, depth_ft), unc_ft=max(40.0, 0.5 * fb),
                    t_stop=st.t.iloc[0], n_fix=len(d), n_stop=len(st), method="stop point + fall-back")
    return dict(x=mx, y=my, settled=(mx, my), fallback_ft=fb, rode_ft=None, unc_ft=120.0, t_stop=st.t.iloc[0], n_fix=len(d), n_stop=len(st),
                method="no fall-back seen; 120 ft scope assumed")


def smallest_enclosing_circle(x, y, tol=0.05):
    """Smallest circle covering all points. Fine for a short AIS cluster (n is small)."""
    pts = list(zip((float(v) for v in x), (float(v) for v in y)))
    n = len(pts)
    if n == 0:
        return 0.0, 0.0, 0.0
    if n == 1:
        return pts[0][0], pts[0][1], 0.0
    def covers(c):
        cx, cy, r = c
        return all(math.hypot(px - cx, py - cy) <= r + tol for px, py in pts)
    def circ3(a, b, c):
        ax, ay = a; bx, by = b; cx, cy = c
        d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        if abs(d) < 1e-9:
            return None
        ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
        uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
        return ux, uy, math.hypot(ax - ux, ay - uy)
    best = None
    for i in range(n):
        for j in range(i + 1, n):
            cx = (pts[i][0] + pts[j][0]) / 2; cy = (pts[i][1] + pts[j][1]) / 2
            r = math.hypot(pts[i][0] - cx, pts[i][1] - cy)
            c = (cx, cy, r)
            if covers(c) and (best is None or r < best[2]):
                best = c
            for k in range(j + 1, n):
                c = circ3(pts[i], pts[j], pts[k])
                if c and covers(c) and (best is None or c[2] < best[2]):
                    best = c
    if best is None:
        cx, cy = float(sum(p[0] for p in pts) / n), float(sum(p[1] for p in pts) / n)
        r = max(math.hypot(p[0] - cx, p[1] - cy) for p in pts)
        best = (cx, cy, r)
    return float(best[0]), float(best[1]), float(best[2])


def observed_swing_envelope(sb, V_ft):
    """Hook + swing from the spread of settled AIS fixes, not an assumed full rode.

    The hook is the centre of the smallest circle that covers those fixes (the observed
    swing envelope). Swing radius is that circle, rounded up to 5 ft. Rode is the shortest
    rode consistent with the observed reach; the +/- covers hook placement from the centre
    of the cluster out to one end (true rode may still be longer: this is only a few minutes
    of AIS, not a full swing). Does not move the boat's last-fix position.
    """
    from anchormap import refine_lib as RL
    x, y = sb.x.values.astype(float), sb.y.values.astype(float)
    cx, cy, r_obs = smallest_enclosing_circle(x, y)
    r = float(max(5.0, 5 * math.ceil(r_obs / 5.0))) if r_obs > 0 else 5.0
    # Diameter of the cluster: reach if the hook sat at one end rather than the centre.
    diam = 0.0
    for i in range(len(x)):
        for j in range(i + 1, len(x)):
            diam = max(diam, math.hypot(x[i] - x[j], y[i] - y[j]))
    reach_lo, reach_hi = r_obs, max(r_obs, diam)
    rode = RL.rode_estimate(r_obs, float(V_ft), (reach_lo, reach_hi), slack=10.0, v_unc=3.0)
    u95 = float(max(40.0, 5 * math.ceil(r_obs / 5.0)))  # hook is not known tighter than the envelope
    lat, lon = ll(cx, cy)
    return dict(
        cx=cx, cy=cy, r=r, r_obs=r_obs, u95=u95, up=u95, cr=u95, axis=0.0,
        lat=float(lat), lon=float(lon),
        rode=rode, V_ft=round(float(V_ft), 1),
        n_fixes=int(len(sb)),
        method="observed swing envelope from last AIS before dark",
        basis="observed swing envelope from last AIS before dark (not a full-swing rode fit)",
    )



# in a steady breeze a boat sits stretched at the DOWNWIND
# edge of her swing, not at the centroid of the AIS cluster. Built into the map and
# neighbor_refit so AIS-dark frozen fits get the same rule.
STEADY_WIND_MIN_KN = 8.0
STEADY_WIND_MAX_STD_DEG = 25.0
SCOPE_LO, SCOPE_MID, SCOPE_HI = 5.0, 6.0, 7.0   # typical scope as a multiple of roller-to-seabed (V)
ANTENNA_UNKNOWN_FT = 20.0

_WIND_HELM = None


def _circ_mean(deg):
    r = np.radians(np.asarray(deg, float))
    if len(r) == 0 or not np.isfinite(r).any():
        return float("nan")
    return (math.degrees(math.atan2(np.nanmean(np.sin(r)), np.nanmean(np.cos(r)))) + 360) % 360


def _circ_std(deg):
    r = np.radians(np.asarray(deg, float))
    r = r[np.isfinite(r)]
    if len(r) == 0:
        return float("nan")
    R = math.hypot(np.mean(np.sin(r)), np.mean(np.cos(r)))
    if R >= 1:
        return 0.0
    if R <= 0:
        return 180.0
    return math.degrees(math.sqrt(max(-2.0 * math.log(R), 0.0)))


def load_historical_wind_helm():
    """Cached helm extracts with wind (any stay or briefing folder). No Pi access."""
    global _WIND_HELM
    if _WIND_HELM is not None:
        return _WIND_HELM
    paths = list((Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'stays').glob("*/cache/helm_since_anchor.csv"))
    paths += list((Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'summaries').glob("*/helm_raw.csv"))
    frames = []
    want = ["utc", "t", "awa_deg", "aws_kn", "hdg_true_deg", "tws_kn", "twd_deg", "twa_deg", "lat", "lon", "pos_src"]
    for p in paths:
        try:
            df = pd.read_csv(p, dtype={"pos_src": str}, low_memory=False)
        except Exception:
            continue
        keep = [c for c in want if c in df.columns]
        if "utc" not in keep and "t" not in keep:
            continue
        if not (("tws_kn" in keep) or ("aws_kn" in keep and "hdg_true_deg" in keep and "awa_deg" in keep)):
            continue
        df = df[keep].copy()
        df["_src_file"] = p.name
        frames.append(df)
    if not frames:
        _WIND_HELM = pd.DataFrame()
        return _WIND_HELM
    H = pd.concat(frames, ignore_index=True, sort=False)
    if "t" not in H.columns or H["t"].isna().all():
        H["t"] = pd.to_datetime(H["utc"], utc=True, format="ISO8601", errors="coerce")
    else:
        H["t"] = pd.to_datetime(H["t"], utc=True, format="ISO8601", errors="coerce")
        if "utc" in H.columns:
            miss = H["t"].isna()
            if miss.any():
                H.loc[miss, "t"] = pd.to_datetime(H.loc[miss, "utc"], utc=True, format="ISO8601", errors="coerce")
    H["t"] = pd.to_datetime(H["t"], utc=True, errors="coerce")
    try:
        H["t"] = H["t"].dt.tz_convert(ET)
    except Exception:
        H["t"] = H["t"].dt.tz_localize("UTC").dt.tz_convert(ET)
    H = H.dropna(subset=["t"]).sort_values("t").drop_duplicates("t")
    _WIND_HELM = H
    return H


def wind_over_interval(t0, t1, H=None, pad="10min"):
    """BOAT DASHBOARD true wind over [t0, t1] (padded). Prefers logged TWS/TWD; else apparent + heading (true at anchor)."""
    H = load_historical_wind_helm() if H is None else H
    if H is None or H.empty or t0 is None or t1 is None:
        return None
    t0 = pd.Timestamp(t0)
    t1 = pd.Timestamp(t1)
    if t0.tzinfo is None:
        t0 = t0.tz_localize(ET)
    if t1.tzinfo is None:
        t1 = t1.tz_localize(ET)
    if t1 < t0:
        t0, t1 = t1, t0
    pad_td = pd.Timedelta(pad)
    if (t1 - t0) < pad_td:
        mid = t0 + (t1 - t0) / 2
        t0, t1 = mid - pad_td / 2, mid + pad_td / 2
    w = H[(H.t >= t0) & (H.t <= t1)].copy()
    if w.empty:
        return None
    used_true = False
    kn = wf = None
    if "tws_kn" in w.columns and "twd_deg" in w.columns and w["tws_kn"].notna().any() and w["twd_deg"].notna().any():
        tw = w.dropna(subset=["tws_kn", "twd_deg"])
        if len(tw) >= 5:
            kn = float(tw.tws_kn.mean())
            wf = _circ_mean(tw.twd_deg)
            used_true = True
            sample = tw
    if kn is None:
        need = [c for c in ("aws_kn", "awa_deg", "hdg_true_deg") if c in w.columns]
        if len(need) < 3:
            return None
        aw = w.dropna(subset=["aws_kn", "awa_deg", "hdg_true_deg"])
        if aw.empty:
            return None
        wf = _circ_mean((aw.hdg_true_deg + aw.awa_deg) % 360)
        kn = float(aw.aws_kn.mean())
        sample = aw
    if "tws_kn" in w.columns and not used_true and w["tws_kn"].notna().any() and kn is not None:
        # TWS present but TWD missing: still prefer TWS for speed
        kn = float(w.tws_kn.mean())
        used_true = True
    std = _circ_std((sample.hdg_true_deg + sample.awa_deg) % 360) if not used_true or "twd_deg" not in sample.columns else _circ_std(sample["twd_deg"].dropna()) if used_true and "twd_deg" in sample.columns else _circ_std((sample.hdg_true_deg + sample.awa_deg) % 360)
    if not used_true and "hdg_true_deg" in sample.columns and "awa_deg" in sample.columns:
        dirs = (sample.hdg_true_deg + sample.awa_deg) % 360
        std = _circ_std(dirs)
    place = ""
    if "lat" in w.columns and "lon" in w.columns and w.lat.notna().any():
        la, lo = float(w.lat.median()), float(w.lon.median())
        place = "while BOAT DASHBOARD was at %.3f%s, %.3f%s" % (abs(la), "N" if la >= 0 else "S", abs(lo), "E" if lo >= 0 else "W")
    t0s = pd.Timestamp(sample.t.min()).tz_convert(ET).strftime("%-I:%M %p")
    t1s = pd.Timestamp(sample.t.max()).tz_convert(ET).strftime("%-I:%M %p ET %a %-d %b")
    chan = ("logged true wind (TWS/TWD)" if used_true
            else "masthead apparent wind plus heading (true wind at anchor; true-wind channel not logged in this interval)")
    source = f"BOAT DASHBOARD {chan}, Pi helm-log cache, {t0s}–{t1s}, {place}".strip().rstrip(",")
    return dict(
        from_deg=round(float(wf), 1),
        kn=round(float(kn), 1),
        std_deg=round(float(std), 1) if np.isfinite(std) else None,
        n=int(len(sample)),
        t0=str(pd.Timestamp(sample.t.min()).tz_convert(ET)),
        t1=str(pd.Timestamp(sample.t.max()).tz_convert(ET)),
        used_true_channel=bool(used_true),
        source=source,
    )


def is_steady_stretch_wind(wind):
    """True when BOAT DASHBOARD's logged wind was a steady breeze strong enough to stretch a boat to the downwind edge."""
    if not wind or wind.get("kn") is None or wind.get("from_deg") is None:
        return False
    if float(wind["kn"]) < STEADY_WIND_MIN_KN:
        return False
    std = wind.get("std_deg")
    if std is not None and float(std) > STEADY_WIND_MAX_STD_DEG:
        return False
    return True


def downwind_edge_fit(sb, wind, V_ft, from_bow_ft=0.0, offsets_known=False, ref="median"):
    """Place the hook upwind of the last-fix cluster by a typical-scope reach.

    Last fixes are treated as the stretched DOWNWIND edge.
    Does not move the boat's last-fix position. Antenna offsets unknown → no bow shift,
    uncertainty added. Heading/COG, when usable, should point at the hook (into the wind);
    a broadcast heading that clearly disagrees with the wind is used for the upwind line.

    ref='median' uses the median of the settled cluster. ref='last' uses the last fix
    (the plotted position), for when the crew has confirmed the boat is at that spot now.
    """
    from anchormap import refine_lib as RL
    use = sb
    if "sog_kn" in sb.columns:
        stopped = sb[sb.sog_kn.fillna(99) < 1.5]
        if len(stopped) >= 3:
            use = stopped
    x, y = use.x.values.astype(float), use.y.values.astype(float)
    if ref == "last":
        refx, refy = float(sb.x.iloc[-1]), float(sb.y.iloc[-1])
    else:
        refx, refy = float(np.median(x)), float(np.median(y))
    V = float(V_ft)
    rode_lo, rode_mid, rode_hi = SCOPE_LO * V, SCOPE_MID * V, SCOPE_HI * V

    def reach(rode):
        return math.sqrt(max(rode * rode - V * V, 0.0))

    r_mid = reach(rode_mid)
    r_place = r_mid + (abs(float(from_bow_ft)) if offsets_known and from_bow_ft else 0.0)
    up_deg = float(wind["from_deg"])
    hdg_check = None
    hdg = None
    heading_src = None
    if "heading_true_deg" in use.columns:
        hb = use.heading_true_deg.where((use.heading_true_deg >= 0) & (use.heading_true_deg < 360))
        if hb.notna().mean() > 0.5 and hb.notna().sum() >= 3:
            hdg = _circ_mean(hb.dropna())
            heading_src = "broadcast heading"
    if hdg is None and "cog_true_deg" in use.columns and "sog_kn" in use.columns:
        cs = use[(use.sog_kn.fillna(0) >= 0.4) & use.cog_true_deg.notna()]
        if len(cs) >= 3:
            hdg = _circ_mean(cs.cog_true_deg)
            heading_src = "COG at SOG ≥ 0.4 kn"
    if hdg is not None:
        d = abs(((hdg - up_deg + 180) % 360) - 180)
        hdg_check = dict(heading_deg=round(hdg), vs_upwind_deg=round(d), source=heading_src, agrees=bool(d <= 40), used_for_placement=False)
        if d > 40 and heading_src == "broadcast heading":
            up_deg = hdg
            hdg_check["used_for_placement"] = True
    wf = math.radians(up_deg)
    cx = refx + r_place * math.sin(wf)
    cy = refy + r_place * math.cos(wf)
    dmax = max(math.hypot(px - cx, py - cy) for px, py in zip(x, y))
    # Crew confirmation at the plotted last fix: size the circle by typical-scope reach
    # so that plotted position sits on the downwind edge. Do not inflate r to cover
    # earlier light-wind / set-and-fall-back fixes from another day.
    if ref == "last":
        r = float(max(5.0, 5 * math.ceil(r_place / 5.0)))
    else:
        r = float(max(5.0, 5 * math.ceil(max(r_place, dmax) / 5.0)))
    rode = RL.rode_estimate(r_mid, V, (reach(rode_lo), reach(rode_hi)), slack=10.0, v_unc=3.0)
    if not offsets_known:
        rode = dict(rode)
        rode["pm_ft"] = int(max(rode["pm_ft"], 5 * math.ceil((rode["pm_ft"] + ANTENNA_UNKNOWN_FT / 2) / 5)))
        rode["text"] = f"{rode['ft']} ± {rode['pm_ft']}"
    half = 0.5 * (reach(rode_hi) - reach(rode_lo))
    wind_lin = r_place * math.radians(max(float(wind.get("std_deg") or 15), 8.0))
    ant_u = 0.0 if offsets_known else ANTENNA_UNKNOWN_FT
    u95 = math.sqrt(half ** 2 + 10.0 ** 2 + ant_u ** 2 + wind_lin ** 2)
    u95 = float(max(25.0, 5 * math.ceil(u95 / 5.0)))
    lat, lon = ll(cx, cy)
    return dict(
        cx=cx, cy=cy, r=r, u95=u95, up=u95, cr=u95, axis=float(up_deg) % 180,
        lat=float(lat), lon=float(lon),
        rode=rode, V_ft=round(V, 1), n_fixes=int(len(use)),
        method="downwind-edge in steady wind (anchor upwind of last fixes by typical-scope reach)",
        basis=("downwind-edge in steady wind: last AIS treated as the stretched downwind edge; "
               f"anchor upwind at {SCOPE_MID:.0f}:1 scope of roller-to-seabed (5:1–7:1 ±)"),
        wind_used=wind, heading_check=hdg_check, stretched=True,
    )


def _historical_ais_constraint(sb, cx, cy, up_deg):
    """Compare last-AIS heading/COG (often from another day, maybe light wind) to the hook bearing.

    This is a check only; it does not move the hook. Light-wind COG is often noisy.
    """
    last = sb.iloc[-1]
    brg_to_hook = (math.degrees(math.atan2(cx - float(last.x), cy - float(last.y))) + 360) % 360
    out = dict(brg_to_hook_deg=round(brg_to_hook), confirmation_upwind_deg=round(float(up_deg)),
               broadcast_heading=None, cog=None, agrees=None, used_for_placement=False,
               note="historical AIS heading/COG checked against the confirmation-wind hook; not used to place it")
    if "heading_true_deg" in sb.columns:
        hb = sb.heading_true_deg.where((sb.heading_true_deg >= 0) & (sb.heading_true_deg < 360))
        if hb.notna().sum():
            out["broadcast_heading"] = round(_circ_mean(hb.dropna()), 1)
    if "cog_true_deg" in sb.columns:
        if "sog_kn" in sb.columns:
            cs = sb[(sb.sog_kn.fillna(0) >= 0.4) & sb.cog_true_deg.notna()]
        else:
            cs = sb[sb.cog_true_deg.notna()]
        if len(cs):
            cog = _circ_mean(cs.cog_true_deg)
            d = abs(((cog - up_deg + 180) % 360) - 180)
            out["cog"] = dict(deg=round(cog, 1), n=int(len(cs)), vs_upwind_deg=round(d),
                              agrees=bool(d <= 40), sog_min=(float(cs.sog_kn.min()) if "sog_kn" in cs.columns else None))
            out["agrees"] = bool(d <= 40)
        elif sb.cog_true_deg.notna().any():
            out["cog"] = dict(note="no COG at SOG ≥ 0.4 kn; low-speed COG not used")
    if out["broadcast_heading"] is None and out["cog"] is None:
        out["note"] = "no broadcast heading and no usable COG on the historical AIS; no extra constraint"
    return out


def cluster_rule_override(name, sb, V_ft, *, from_bow_ft=0.0, offsets_known=False,
                          envelope_requested=False, wide_swing=False, confirmed_at_plotted=None):
    """Apply the owner's Nov 25 wind rule. Returns (fit_or_None, wind_or_None).

    If the crew has confirmed the boat is currently at her plotted last-AIS spot,
    use BOAT DASHBOARD's logged wind at the confirmation time (not the wind at the old AIS)
    and place the hook upwind of that plotted position, with the position on the
    downwind edge. Otherwise: a steady breeze ≥ 8 kn at the AIS time, with a steady
    direction and no wide observed swing, gets a downwind-edge fit. Light or variable
    wind keeps the observed envelope if it was requested; otherwise the existing
    swing/refine fit stays. Last-fix position is never moved.
    """
    if sb is None or not len(sb) or "t" not in sb.columns:
        return None, None
    if confirmed_at_plotted is not None and str(confirmed_at_plotted) not in ("", "None"):
        t_conf = pd.Timestamp(confirmed_at_plotted)
        if t_conf.tzinfo is None:
            t_conf = t_conf.tz_localize(ET)
        else:
            t_conf = t_conf.tz_convert(ET)
        # Wind at confirmation, not at the (possibly days-old) AIS. Use a 30-min
        # window ending at the confirmation time, clipped to whatever helm is cached.
        wind = wind_over_interval(t_conf - pd.Timedelta("30min"), t_conf, pad="0min")
        if is_steady_stretch_wind(wind):
            env = downwind_edge_fit(sb, wind, V_ft, from_bow_ft=from_bow_ft,
                                    offsets_known=offsets_known, ref="last")
            env["method"] = "downwind-edge from crew confirmation at plotted position (wind at confirmation)"
            env["basis"] = (f"crew confirmed she is at her plotted last-AIS position at {t_conf.strftime('%-I:%M %p ET %-d %b')}; "
                            f"hook upwind of that spot in the confirmation-time wind, "
                            f"{SCOPE_MID:.0f}:1 scope of roller-to-seabed (5:1–7:1 ±)")
            env["confirmed_at_plotted_et"] = str(t_conf)
            env["confirmed_at_plotted_wind"] = wind
            env["ais_time_constraint"] = _historical_ais_constraint(sb, env["cx"], env["cy"], wind["from_deg"])
            env["stretched"] = True
            return env, wind
        # Confirmation stands, but the wind at that time was not a stretch breeze:
        # still record the confirmation and fall through to the AIS-time rule.
    wind = wind_over_interval(sb.t.min(), sb.t.max())
    if wide_swing:
        return None, wind
    if is_steady_stretch_wind(wind):
        return downwind_edge_fit(sb, wind, V_ft, from_bow_ft=from_bow_ft, offsets_known=offsets_known), wind
    if envelope_requested:
        env = observed_swing_envelope(sb, V_ft)
        env["method"] = "observed swing envelope (light or variable wind)"
        env["basis"] = "observed swing envelope (light or variable wind; not assumed stretched to the downwind edge)"
        env["wind_used"] = wind
        env["stretched"] = False
        return env, wind
    return None, wind


def zoom_panel(fig, ax, ctx, reserved, land, circles, icons):
    """Status panel as an inset on the zoom map: measured wrap at the inset's real width; placed clear of boats like the Storm Report."""
    iw = 0.635; bb = ax.get_position(); fw, fh = fig.get_size_inches()
    w_in = iw * bb.width * fw; ax_h_in = bb.height * fh
    H, L = TF.layout(ctx["header"], ctx["rows"], ctx["foot"], w_in)
    ih = (H / TF.W * w_in) / ax_h_in
    if ih > 0.9:   # last resort: one font step down
        H, L = TF.layout(ctx["header"], ctx["rows"], ctx["foot"], w_in, fs_scale=0.88); ih = min(0.9, (H / TF.W * w_in) / ax_h_in)
    cands = [(0.012, 1 - 0.012 - ih), (1 - 0.012 - iw, 0.012), (0.012, 0.012), (1 - 0.012 - iw, 1 - 0.012 - ih)]
    for fy in (1 - 0.012 - ih, 0.62, 0.48, 0.30, 0.012):
        for fx in (0.012, 0.18, 0.36, 1 - 0.012 - iw):
            if fy >= 0.008 and fy + ih <= 0.992 and (fx, fy) not in cands: cands.append((fx, fy))
    ch = next(((fx, fy) for fx, fy in cands if fy >= 0.006 and fy + ih <= 0.994 and
               SC._panel_box_clear(SC._inset_data_box(ax, fx, fy, iw, ih), reserved, land, circles, icons)), cands[0])
    ins = ax.inset_axes([ch[0], ch[1], iw, ih], zorder=18)
    TF.draw_panel(ins, H, L, ctx["rows"], SC.draw_triangle)
    return SC._inset_data_box(ax, ch[0], ch[1], iw, ih)


def draw(ext, fname, ctx, zoom=False):
    land, g15, anc, ours, NB, wind = ctx["land"], ctx["g15"], ctx["anc"], ctx["ours"], ctx["NB"], ctx["wind"]
    xmin, xmax, ymin, ymax = ext
    h_in = 8.0 * (ymax - ymin) / (xmax - xmin)
    if True:   # big AND zoom maps put the status panel in its own strip under the chart
        # boats must fill the chart. The status panel goes in its own strip under the chart, never over it.
        chart_w = 8.0 * 0.94; chart_h = chart_w * (ymax - ymin) / (xmax - xmin)
        # no text may run past a box edge -> measured wrap; the strip grows to fit
        _pw_in = 8.0 * 0.94 * 0.86
        _Hp, _PL = TF.layout(ctx["header"], ctx["rows"], ctx["foot"], _pw_in)
        pan_h = (_Hp / TF.W * _pw_in) / 0.98
        m = 0.24
        # the status panel may sit over the top of the chart when that band holds only land or
        # empty water (the chart then gets the room); otherwise it gets its own strip below the chart.
        _band = (pan_h + 0.06) / chart_h * (ymax - ymin); _ytop = ymax - _band
        _items = [(anc["x"], anc["y"], float(REACH_FT) + 30)] + [(n["circle"]["cx"], n["circle"]["cy"], n["circle"]["r"] + 30) for n in NB]
        _items += [(float(df.x.iloc[-1]), float(df.y.iloc[-1]), 60) for _, df in ctx.get("xtr", [])]
        _top_free = not any((x + r > xmin and x - r < xmax) and (y + r > _ytop) for x, y, r in _items)
        if _top_free:
            tot = m + chart_h + m
            fig = plt.figure(figsize=(8.0, tot), dpi=150, facecolor=PAPER["face"])
            ax = base_ax(fig, ext, land, rect=(0.03, m / tot, 0.94, chart_h / tot))
            pax = fig.add_axes([0.03, (m + chart_h - pan_h) / tot, 0.94, pan_h / tot], zorder=20)
            ax._am_keepout_data = getattr(ax, "_am_keepout_data", []) + [(xmin, _ytop, xmax, ymax)]
            ctx.setdefault("label_boxes", []).append((xmin, _ytop, xmax, ymax)); ctx["panel_pos"] = "over the top of the chart (land / open water)"
        else:
            tot = m + chart_h + 0.14 + pan_h + m
            fig = plt.figure(figsize=(8.0, tot), dpi=150, facecolor=PAPER["face"])
            ax = base_ax(fig, ext, land, rect=(0.03, (m + pan_h + 0.14) / tot, 0.94, chart_h / tot))
            pax = fig.add_axes([0.03, m / tot, 0.94, pan_h / tot]); ctx["panel_pos"] = "strip below the chart"
        pax.set_xlim(0, 1); pax.set_ylim(0, 1); pax.axis("off")
    scl = (xmax - xmin) / 2500.0
    circles, icons = [], []
    sct = ctx.get("sector")
    if sct:
        from matplotlib.patches import Wedge
        Rw = sct["r"]
        ax.add_patch(Wedge((anc["x"], anc["y"]), Rw, 90 - sct["hi"], 90 - sct["lo"], facecolor="#d62f8b", alpha=0.10, edgecolor="none", zorder=0.6))
        ax.add_patch(Wedge((anc["x"], anc["y"]), Rw, 90 - sct["hi"], 90 - sct["lo"], facecolor="none", edgecolor="#b0226f", lw=1.0, ls=(0, (4, 3)), alpha=0.8, zorder=0.7))
        mid = math.radians((sct["lo"] + sct["hi"]) / 2)
        rl = min(Rw * 0.55, 0.42 * (ymax - ymin)) if not zoom else 0.36 * (ymax - ymin)
        lx_, ly_ = anc["x"] + rl * math.sin(mid), anc["y"] + rl * math.cos(mid)
        if not zoom:
            # generic placement (anchormap): inside the wedge and the chart, on water, clear of the rose, scale bar,
            # wind box, swing circles and tracks; prefer the spot farthest from everything drawn
            _obs = [(anc["x"], anc["y"], 60.0)] + [(n["circle"]["cx"], n["circle"]["cy"], n["circle"].get("r", 80)) for n in NB]
            _pts = np.vstack([np.c_[n["sb"].x.values[::5], n["sb"].y.values[::5]] for n in NB if len(n["sb"])] + [np.c_[g15.x.values[::20], g15.y.values[::20]]])
            _best = None; W_, H_ = xmax - xmin, ymax - ymin; _lnd = land["land"]
            for _a in np.linspace(sct["lo"] + 4, sct["hi"] - 4, 15):
                for _rr in np.linspace(120, max(Rw, 200), 25):
                    px_, py_ = anc["x"] + _rr * math.sin(math.radians(_a)), anc["y"] + _rr * math.cos(math.radians(_a))
                    fx, fy = (px_ - xmin) / W_, (py_ - ymin) / H_
                    if not (0.08 < fx < 0.92 and 0.04 < fy < 0.96): continue
                    if (fx < 0.2 and fy < 0.25) or (fx > 0.55 and fy < 0.2) or (fx > 0.55 and 0.5 < fy): continue
                    if _lnd.distance(Point(px_, py_)) < 0.03 * W_: continue
                    if any(kx0 - 0.06 * W_ < px_ < kx1 + 0.06 * W_ and ky0 - 0.03 * H_ < py_ < ky1 + 0.03 * H_ for kx0, ky0, kx1, ky1 in getattr(ax, "_am_keepout_data", [])): continue   # Nov 24 2026: keep the label off panels/keepouts
                    d_ = min([math.hypot(px_ - ox, py_ - oy) - orr for ox, oy, orr in _obs] + [float(np.min(np.hypot(_pts[:, 0] - px_, _pts[:, 1] - py_)))])
                    if _best is None or d_ > _best[0]: _best = (d_, px_, py_)
            if _best: lx_, ly_ = _best[1], _best[2]
            else: lx_, ly_ = xmin - 1e9, ymin - 1e9   # Nov 24 2026: no clear spot, leave the label off rather than overlap a panel
        if not zoom and xmin < lx_ < xmax and ymin < ly_ < ymax:
            ax.text(lx_, ly_, "drag sector", fontsize=6.4, fontweight="bold", color="#a01e63", ha="center", va="center", zorder=9, alpha=0.95, path_effects=halo("white", 2.2))
    dep = ctx.get("depth")
    if dep:   # chart 4.9 ft contour: thin dashed navy, under every track
        for sg in dep["segs"]:
            ax.plot(sg[:, 0], sg[:, 1], color=NAVY, lw=0.9, ls=(0, (4, 2.5)), alpha=0.9, zorder=2.5, clip_on=True)
    # our track, circle, anchor
    ax.plot(g15.x.values, g15.y.values, color=GREEN, lw=1.3, zorder=5)
    R = anc.get("r_refined", ours["median_ft"])
    ax.add_patch(Circle((anc["x"], anc["y"]), R, fill=False, edgecolor=GREEN, lw=1.4, ls=(0, (5, 3)), zorder=6))
    circles.append((anc["x"], anc["y"], R))
    if anc.get("region_paths"):
        _draw_region(ax, anc["region_paths"], GREEN)
        draw_x(ax, anc["x"], anc["y"], x_arm_ft(anc.get("area_sqft")), GREEN, ext)
    elif anc.get("oval"):
        o = anc["oval"]
        I.draw_uncertainty(ax, {"x_ft": o["cx"], "y_ft": o["cy"], "uncertainty_ft": {"upwind": o["along"], "crosswind": o["across"], "major_axis_deg": o["axis"]}}, GREEN)
        draw_x(ax, anc["x"], anc["y"], x_arm_ft(math.pi * o["along"] * o["across"]), GREEN, ext)
    else:
        draw_x(ax, anc["x"], anc["y"], x_arm_ft(math.pi * anc.get("u95", 99) ** 2), GREEN, ext)
        if anc.get("u95", 99) >= 10:
            I.draw_uncertainty(ax, {"x_ft": anc["x"], "y_ft": anc["y"], "uncertainty_ft": {"upwind": anc["u95"], "crosswind": anc["u95"], "major_axis_deg": 0}}, GREEN)
    l = g15.iloc[-1]
    ax.plot([anc["x"], l.x], [anc["y"], l.y], color="#111111", lw=1.4, zorder=7, solid_capstyle="round")
    isz = 30 * scl * 2.2 if not zoom else 16
    SC.draw_triangle(ax, l.x, l.y, l.hdg_true_deg, isz, GREEN, heading_line=False, z=13)
    icons += [(l.x, l.y, isz * 1.2), (anc["x"], anc["y"], isz)]
    ax._am_icon_pts = getattr(ax, "_am_icon_pts", []) + [("BOAT DASHBOARD", float(l.x), float(l.y))]
    for nm, df in ctx.get("xtr", []):
        c = COL[nm]
        ax.plot(df.x.values, df.y.values, color=c, lw=1.1, zorder=4, solid_joinstyle="round")
        ax.plot(df.x.values[-1:], df.y.values[-1:], marker="o", ms=6, mfc="white", mec=c, mew=1.6, zorder=12)
        icons.append((df.x.iloc[-1], df.y.iloc[-1], 30))
        g_ = sparse_anchor_guess(df)
        _vx, _vy = list(df.x.values), list(df.y.values)
        if g_:
            _r = max(g_["fallback_ft"], math.hypot(df.x.iloc[-1] - g_["x"], df.y.iloc[-1] - g_["y"]), g_["unc_ft"])
            _cx, _cy = _circle_pts(g_["x"], g_["y"], _r); _vx += list(_cx); _vy += list(_cy)
        _ix, _iy = float(df.x.iloc[-1]), float(df.y.iloc[-1])
        ax._am_icon_pts = getattr(ax, "_am_icon_pts", []) + [(nm, _ix, _iy)]
        _off = f"AIS off {df.t.iloc[-1].strftime('%-I:%M %p %a')}"
        if xmin < _ix < xmax and ymin < _iy < ymax:
            _t = label(ax, _ix, _iy, f"{nm}\n{_off}", c, 0.02 * (xmax - xmin), 0.02 * (ymax - ymin), fs=7)
            _t._am_boat = nm; fig._am_boats = getattr(fig, "_am_boats", set()) | {nm}
        elif _visible_anchor(ext, _vx, _vy, (_ix, _iy)) is not None:   # icon off chart, track/circle crosses it: edge arrow only
            _edge_label(fig, ax, ext, ctx.get("edge_from") or (float(g15.x.iloc[-1]), float(g15.y.iloc[-1])), (_ix, _iy), nm, _off, c, ctx.get("rot", 0))
        if g_:
            ax.add_patch(Circle((g_["x"], g_["y"]), g_["unc_ft"], facecolor=c, alpha=0.13, edgecolor=c, lw=0.9, ls=(0, (2, 2)), zorder=6))
            draw_x(ax, g_["x"], g_["y"], X_MAX_FT, c, ext)
            circles.append((g_["x"], g_["y"], g_["unc_ft"]))
            # dotted estimated swing circle, radius = drop spot to last transmission (at least)
            r_sw = max(g_["fallback_ft"], math.hypot(df.x.iloc[-1] - g_["x"], df.y.iloc[-1] - g_["y"]))
            if r_sw >= 20:
                ax.add_patch(Circle((g_["x"], g_["y"]), r_sw, fill=False, edgecolor=c, lw=1.3, ls=(0, (1.2, 2.2)), zorder=6))
                circles.append((g_["x"], g_["y"], r_sw))
    # neighbors
    for n in NB:
        name = n["rec"]["name"]; c = COL[name]; sb = n["sb"]; bef = n["before"]
        if len(bef):
            bb = pd.concat([bef, sb.iloc[:1]])   # whole saved arrival track inside 1.5 nm (was: last 2 h only)
            gap = bb.t.diff().dt.total_seconds().fillna(0).values > 600   # don't join fixes more than 10 min apart
            xx, yy = bb.x.values.astype(float).copy(), bb.y.values.astype(float).copy()
            xx = np.insert(xx, np.flatnonzero(gap), np.nan); yy = np.insert(yy, np.flatnonzero(gap), np.nan)
            ax.plot(xx, yy, color=c, lw=0.9, alpha=0.8, zorder=4)
        ax.plot(sb.x.values, sb.y.values, color=c, lw=1.2, zorder=4, solid_joinstyle="round")
        if n.get("old_set"):   # Nov 30 2026: her earlier anchor set before a reset; same colour, lighter
            from matplotlib.colors import to_rgb as _trgb
            cl = tuple(0.45 * v + 0.55 for v in _trgb(c)); os_ = n["old_set"]; oc = os_["circle"]
            bt = n.get("between")
            if bt is not None and len(bt):
                ax.plot(np.r_[os_["sb"].x.values[-1:], bt.x.values, sb.x.values[:1]], np.r_[os_["sb"].y.values[-1:], bt.y.values, sb.y.values[:1]], color=c, lw=0.9, alpha=0.8, zorder=4)
            ax.plot(os_["sb"].x.values, os_["sb"].y.values, color=c, lw=1.2, zorder=4, solid_joinstyle="round")
            ax.add_patch(Circle((oc["cx"], oc["cy"]), oc["r"], fill=False, edgecolor=cl, lw=1.3, ls=(0, (5, 3)), zorder=5.9))
            if oc.get("region_paths"): _draw_region(ax, oc["region_paths"], cl, z=6.9)
            draw_x(ax, oc["cx"], oc["cy"], x_arm_ft(oc.get("area_sqft") or math.pi * oc["up"] * oc["cr"]), cl, ext, z=10.8)
            circles.append((oc["cx"], oc["cy"], oc["r"]))
        for rp in n.get("repos", []):
            ax.plot([rp["x"]], [rp["y"]], marker="o", ms=11, mfc="none", mec="#d10000", mew=2.0, zorder=12)
            ctx.setdefault("callouts", []).append(dict(txt=f"{name} MOVED {rp['t'].strftime('%-I:%M %p %a')}\nafter {rp['hours']:.0f} h here", xy=(rp["x"], rp["y"])))
        ci = n["circle"]
        ax.add_patch(Circle((ci["cx"], ci["cy"]), ci["r"], fill=False, edgecolor=c, lw=1.3, ls=(0, (5, 3)), zorder=6))
        known = ci["u95"] < SC.KNOWN_WITHIN_FT
        if ci.get("region_paths"):
            _draw_region(ax, ci["region_paths"], c)
        elif not known:
            I.draw_uncertainty(ax, {"x_ft": ci["cx"], "y_ft": ci["cy"], "uncertainty_ft": {"upwind": ci["up"], "crosswind": ci["cr"], "major_axis_deg": ci["axis"]}}, c)
        draw_x(ax, ci["cx"], ci["cy"], x_arm_ft(ci.get("area_sqft") or math.pi * ci["up"] * ci["cr"]), c, ext)
        circles.append((ci["cx"], ci["cy"], ci["r"]))
        lx, ly = sb.x.iloc[-1], sb.y.iloc[-1]
        h = sb.heading_true_deg.iloc[-1] if "heading_true_deg" in sb and pd.notna(sb.heading_true_deg.iloc[-1]) else wind["from_deg"]
        if n["fit"] and n["fit"]["usable"] and not pd.notna(sb.heading_true_deg.iloc[-1]):
            h = brg(n["fit"]["x"] - lx, n["fit"]["y"] - ly)
        ax._am_icon_pts = getattr(ax, "_am_icon_pts", []) + [(name, float(lx), float(ly))]
        if xmin < lx < xmax and ymin < ly < ymax:
            SC.draw_triangle(ax, lx, ly, h, isz, c, heading_line=False, z=12); icons.append((lx, ly, isz * 1.2))
            dx = 0.018 * (xmax - xmin); ha = "left"
            if lx > xmin + 0.75 * (xmax - xmin): dx, ha = -dx, "right"
            _dk = ctx.get("dark", {}).get(name)
            _t = label(ax, lx, ly, f"{name}, AIS dark since {_dk:%-I:%M %p %a}" if _dk is not None else name, c, dx, 0.022 * (ymax - ymin), ha)
            _t._am_boat = name; fig._am_boats = getattr(fig, "_am_boats", set()) | {name}
            tw = (0.02 + 0.0078 * len(name)) * (xmax - xmin)
            ctx.setdefault("label_boxes", []).append((lx - 0.03 * (xmax - xmin) - (tw if ha == "right" else 0), ly - 0.02 * (ymax - ymin), lx + 0.02 * (xmax - xmin) + (tw if ha == "left" else 0), ly + 0.05 * (ymax - ymin)))
        else:
            # cut off at the edge: label her at the visible part of her circle / track
            _cx, _cy = _circle_pts(ci["cx"], ci["cy"], ci["r"])
            _va = _visible_anchor(ext, list(sb.x.values[::3]) + list(bef.x.values) + list(_cx), list(sb.y.values[::3]) + list(bef.y.values) + list(_cy), (lx, ly))
            if _va is not None:   # Nov 24 2026: icon off chart -> edge arrow toward her, never a free label inside the chart
                _dk = ctx.get("dark", {}).get(name)
                _edge_label(fig, ax, ext, ctx.get("edge_from") or (float(g15.x.iloc[-1]), float(g15.y.iloc[-1])), (float(lx), float(ly)), name,
                            f"AIS dark since {_dk:%-I:%M %p %a}" if _dk is not None else "", c, ctx.get("rot", 0))
    _boat_in = xmin < l.x < xmax and ymin < l.y < ymax
    if _boat_in or ctx.get("edge_from") is None:
        label(ax, l.x, l.y, "BOAT DASHBOARD", GREEN, -0.03 * (xmax - xmin), 0.025 * (ymax - ymin), "right", prio=1)._am_boat = "BOAT DASHBOARD"
    elif _visible_anchor(ext, list(g15.x.values[::3]) + list(_circle_pts(anc["x"], anc["y"], R)[0]), list(g15.y.values[::3]) + list(_circle_pts(anc["x"], anc["y"], R)[1]), (l.x, l.y)) is not None:
        # --center only (Nov 30 2026): Boat dashboard's icon off this frame -> edge arrow, same rule as any off-chart boat
        _edge_label(fig, ax, ext, ctx["edge_from"], (float(l.x), float(l.y)), "BOAT DASHBOARD", "", GREEN, ctx.get("rot", 0))
    if zoom and (_boat_in or ctx.get("edge_from") is None):
        label(ax, anc["x"], anc["y"], "drop spot / our anchor" if anc.get("oval") else "our anchor", GREEN, 4, -10, fs=6.2, prio=2)
        d = math.hypot(l.x - anc["x"], l.y - anc["y"]); b = (brg(l.x - anc["x"], l.y - anc["y"]) + ctx.get("rot", 0)) % 360
        _t = label(ax, (anc["x"] + l.x) / 2, (anc["y"] + l.y) / 2, f"{d:.0f} ft {b:03.0f}° now", "#111", 4, 0, fs=6.2, prio=3)
        label(ax, anc["x"], anc["y"] - R, f"{R:.0f} ft swing (99% of fixes)" if anc.get("r_refined") else f"{R:.0f} ft median swing", GREEN, 6, -8, fs=6.4, prio=6)
    L = 100 if (xmax - xmin) < 1200 else (500 if (xmax - xmin) < 5000 else 1000)
    xs, ys = xmax - xmin, ymax - ymin
    # fixed furniture in fixed corners on every map, placed first; labels move around it.
    # Scale bar bottom-right at the chart's bottom edge, compass rose bottom-left.
    sb_box = scale_bar(ax, ext, L, fx=0.70, fy=0.04)
    ax._am_scalebar = sb_box
    rose = (xmin, ymin, xmin + 0.16 * xs, ymin + 0.16 * ys)
    ctx.setdefault("label_boxes", []).append(rose)
    ctx.setdefault("label_boxes", []).append(sb_box)
    draw_rose(ax, (0.02, 0.03), 0.12, ctx.get("rot", 0)); ax._am_rose = True
    if dep: _depth_labels(fig, ax, ext, dep, circles, icons, ctx)
    place_callouts(fig, ax, ctx.pop("callouts", []))
    _ins = pax.inset_axes([0.012, 0.01, 0.86, 0.98], zorder=18)
    TF.draw_panel(_ins, _Hp, _PL, ctx["rows"], SC.draw_triangle)
    pb = SC._inset_data_box(pax, 0.012, 0.01, 0.86, 0.98)
    if zoom:
        badge = wind_badge(fig, ax, wind, reserved_boxes=[sb_box, rose] + ctx.pop("label_boxes", []), land=land, circles=circles, icons=icons)
    else:
        bx0 = min([p[0] - p[2] for p in circles] + [p[0] for p in icons]) - 40; bx1 = max([p[0] + p[2] for p in circles] + [p[0] for p in icons]) + 40
        by0 = min([p[1] - p[2] for p in circles] + [p[1] for p in icons]) - 40; by1 = max([p[1] + p[2] for p in circles] + [p[1] for p in icons]) + 60
        badge = wind_badge(fig, ax, wind, reserved_boxes=[sb_box, rose, (bx0, by0, bx1, by1)] + ctx.pop("label_boxes", []), land=None, circles=circles, icons=icons)
    ctx.setdefault("boxes", {})[str(fname)] = dict(panel=pb, badge=badge)
    TF.place_labels(fig, ax)   # no label on the rose, scale bar, badge, other text or a track
    fig._am_chart = ax
    TF.assert_fit(fig, Path(fname).name)   # hard rule, checked on every render
    ctx.setdefault("textfit", {})[Path(fname).name] = "all text inside its box"
    fig.savefig(fname, dpi=150, facecolor=PAPER["face"]); plt.close(fig)


# ------------------------------------------------------------------ per-stay settings
def configure(stay_dir, st, chain_ft, chain_src, place):
    """Set every per-anchorage value from the auto-detected stay (anchormap.detect). Nothing else is per-stay."""
    global HERE, CACHE, OUT, STATE, PLACE, SLUG, DROP_LAT, DROP_LON, T_DOWN, T_SETTLE, T_END, CHAIN_FT, CHAIN_SRC
    global ROLLER_TO_SEABED_FT, REACH_FT, WATER_FT, DEPTH_JSON, BOATS, TRACK_ONLY, PIN_METHOD
    HERE = Path(stay_dir); CACHE = HERE / "cache"; OUT = HERE / "out"; STATE = HERE / "watch_state.json"
    DEPTH_JSON = HERE / "chartshot" / "depth_chart.json"
    PLACE = place; SLUG = "".join(ch for ch in place.lower().replace(" ", "_") if ch.isalnum() or ch == "_")[:40] or "anchorage"
    DROP_LAT, DROP_LON = float(st["lat"]), float(st["lon"]); PIN_METHOD = st.get("pin_method", "")
    T_DOWN, T_SETTLE, T_END = st["t_drop"], st["t_settle"], st.get("t_up")
    CHAIN_FT = float(chain_ft); CHAIN_SRC = chain_src
    ROLLER_TO_SEABED_FT = float(st["V_ft"]); WATER_FT = float(st["water_ft"])
    REACH_FT = math.sqrt(CHAIN_FT ** 2 - ROLLER_TO_SEABED_FT ** 2)
    RL.DEPTH_FT = WATER_FT
    BOATS.clear(); TRACK_ONLY.clear()
    CACHE.mkdir(parents=True, exist_ok=True); OUT.mkdir(parents=True, exist_ok=True)
    global ENVELOPE_BOATS, CONFIRMED_AT_PLOTTED
    ENVELOPE_BOATS = set()
    CONFIRMED_AT_PLOTTED = {}
    _sp = HERE / "stay.json"
    if _sp.exists():
        try:
            _raw = json.loads(_sp.read_text())
            ENVELOPE_BOATS = {str(n).upper() for n in (_raw.get("swing_from_ais_envelope") or [])}
            CONFIRMED_AT_PLOTTED = {str(n).upper(): v for n, v in (_raw.get("confirmed_at_plotted") or {}).items()}
        except Exception:
            ENVELOPE_BOATS = set()
            CONFIRMED_AT_PLOTTED = {}


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-fetch", action="store_true", help="use the local cache only (no ssh)")
    ap.add_argument("--reset-baseline", action="store_true", help="re-lock our anchor estimate and boat baselines")
    ap.add_argument("--final", action="store_true", help="final/review run: every saved fix of the whole stay (3:27 PM Thu to anchor-up), "
                    "refined anchors (min/max-reach rule) instead of the 6:45 PM locks; never writes watch_state.json")
    ap.add_argument("--until", default=None, help="final run: cut-off time ET 'YYYY-MM-DD HH:MM' (default: auto-detected anchor-up, else now)")
    ap.add_argument("--tag", default=None, help="final run: output name tag (default final_<stamp>)")
    ap.add_argument("--center", default=None, help="fit the zoom frame around this neighbour (AIS name) instead of Boat dashboard; big frame and everything else unchanged")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    if not a.no_fetch: fetch()
    else: merge_discovered()
    dims_cache = ensure_dims() if not a.no_fetch else SC.load_ais_dims(DIMS)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    land = load_land(); H = load_helm(); A = load_ais()
    g, g15 = our_track(H)
    final_info = None
    from anchormap import refine_lib as RL
    if a.final:
        cut = pd.Timestamp(a.until, tz=ET) if a.until else None
        if cut is None:   # anchor-up = roller > max reach + 30 ft from the refined anchor for 2+ min
            ro = RL.refine_ours(g15[g15.index <= g15.index[0] + pd.Timedelta("10h")], CHAIN_FT, ROLLER_TO_SEABED_FT)
            far = (np.hypot(g15.x - ro["cx"], g15.y - ro["cy"]) > REACH_FT + 30).astype(int)
            run = far.groupby((far != far.shift()).cumsum()).transform("sum") * far
            hit = run[run >= 8]
            cut = (hit.index[0] - pd.Timedelta("30s")) if len(hit) else g15.index[-1]
            # Dec 7 2026: the saved stay.json says the stay is still open (t_up empty). An anchor-up found in the track
            # before the end of the data is not the end of this stay; an ongoing stay runs to the latest saved fix.
            if T_END is None and len(hit) and cut < g15.index[-1] - pd.Timedelta("10min"):
                log(f"final: ignoring anchor-up candidate {cut:%b %d %-I:%M %p} ET; saved stay is still open -> using latest fix {g15.index[-1]:%b %d %-I:%M %p} ET")
                cut = g15.index[-1]
        H = H[H.t <= cut]; A = A[A.t <= cut]
        g, g15 = our_track(H)
        final_info = dict(cutoff_et=str(cut), ais_from=fmt(A.t.min()), ais_to=fmt(A.t.max()), helm_from=fmt(H.t.min()), helm_to=fmt(H.t.max()),
                          ais_fixes=int(len(A)), our_15s=int(len(g15)))
    now = g15.index[-1]
    global WIND10, WIND10_KN
    ww = H[H.t >= T_SETTLE].dropna(subset=["awa_deg", "hdg_true_deg"]).set_index("t")
    rad = np.radians((ww.hdg_true_deg + ww.awa_deg) % 360)
    sn, cs_ = np.sin(rad).resample("10min").mean(), np.cos(rad).resample("10min").mean()
    WIND10 = ((np.degrees(np.arctan2(sn, cs_)) + 360) % 360).dropna()
    WIND10_KN = ww.aws_kn.resample("10min").median().reindex(WIND10.index)
    # wind: last 30 min, apparent = true at anchor
    w = H[(H.t >= now - pd.Timedelta("30min"))].dropna(subset=["aws_kn", "awa_deg", "hdg_true_deg"])
    wd = (w.hdg_true_deg + w.awa_deg) % 360
    wdir = (math.degrees(math.atan2(np.sin(np.radians(wd)).mean(), np.cos(np.radians(wd)).mean())) + 360) % 360
    wkn = float(w.aws_kn.mean()); gust = float(w.aws_kn.max())
    wind = {"from_deg": int(round(wdir)), "kn": wkn, "label": f"Wind last 30 min {wdir:03.0f}° {wkn:.0f} kn · peak {gust:.0f} kn, to {fmt(now)}"}
    fitres = fit_our_anchor(g15, state, a.reset_baseline)
    anc = fitres["current"]
    ours = our_drag(g15, anc, fitres)
    # drop departed boats automatically with the twice-daily neighbor report's rule
    # (neighbor_refit.boat_left): her last AIS fix is more than 0.5 nm from our anchor. No hand edits to discovered.json.
    _ox, _oy = float(anc["x"]), float(anc["y"])
    for name, m in list(BOATS.items()):
        _b = A[(A.mmsi.astype(str) == str(m))].dropna(subset=["x", "y"]).sort_values("t")
        if _b.empty: continue
        _dist = float(np.hypot(float(_b.x.iloc[-1]) - _ox, float(_b.y.iloc[-1]) - _oy))
        if _dist > DISC_R_FT:
            log(f"departed (last AIS fix {_dist / NM_FT:.2f} nm from our anchor, > 0.5 nm): {name or 'UNNAMED'} dropped from the map")
            BOATS.pop(name, None); TRACK_ONLY.pop(name, None)
    # neighbors
    NB = []
    for name, m in BOATS.items():
        b = A[(A.mmsi == m) & (np.hypot(A.x, A.y) < NEAR_FT)].sort_values("t")
        if b.empty:
            NB.append({"rec": {"name": name, "verdict": f"no AIS data near {PLACE}"}, "sb": None}); continue
        try:
            rec, sb, before, fit, med = boat_fit(name, b, dims_cache, wdir)
        except Exception as e_:   # too little settled data to fit: draw its track anyway
            log(f"{name}: no fit ({e_}); track only"); TRACK_ONLY[name] = m; COL.setdefault(name, "#2f7d32"); continue
        if int((sb.t <= now).sum()) == 0:   # Nov 30 2026: her only settled fixes are newer than our last fix (just stopped): nothing to fit yet
            log(f"{name}: only {int((sb.t <= now).sum())} settled fixes; track only"); TRACK_ONLY[name] = m; COL.setdefault(name, "#2f7d32"); continue
        rec["bow_from_our_anchor_ft"] = round(math.hypot(sb.x.iloc[-1] - anc["x"], sb.y.iloc[-1] - anc["y"]))
        rec["bow_brg_from_our_anchor"] = round(brg(sb.x.iloc[-1] - anc["x"], sb.y.iloc[-1] - anc["y"]))
        wv = np.radians(wind_at(sb.t.values))
        wf = (math.degrees(math.atan2(np.sin(wv).mean(), np.cos(wv).mean())) + 360) % 360
        ci = boat_anchor(name, sb, state, a.reset_baseline, now, wf, ours["median_ft"])
        rec["anchor"] = {k: v for k, v in ci.items() if k not in ("t_end", "short")}
        for k in ("anchor_fit", "anchor_xy", "anchor_u95_ft", "swing_r_ft", "anchor_from_ours"): rec.pop(k, None)
        if ci["status"] == "OUTSIDE CIRCLE":
            rec["verdict"] = "outside circle - check"
            rec["why"] = ((f"bow went {ci['worst_beyond_swing_ft']} ft beyond her {ci['r']} ft swing circle (more than the anchor's 95% margin) for 2+ min"
                           if ci["worst_beyond_swing_ft"] else f"anchor estimate moved {ci['anchor_shift_ft']} ft, outside its 95% oval")
                          + "; could be drag, or swing after a wind shift — check her range and bearing to us")
        rep = [r_ for r_ in find_repositions(A[A.mmsi == m].sort_values("t")) if r_["t"] >= T_DOWN and math.hypot(r_["x"], r_["y"]) < NEAR_FT]
        rec["repositions"] = [{"time": fmt(r_["t"]), "after_h": round(r_["hours"], 1), "ft": round(r_["ft"]), "toward": SC.compass_label(r_["brg"])} for r_ in rep]
        _tn = pd.Timestamp.now(tz="UTC")
        rep_show = [r_ for r_ in rep if (_tn - (r_["t"] if r_["t"].tzinfo else r_["t"].tz_localize("UTC"))).total_seconds() / 3600 <= REPOS_SHOW_H]
        NB.append({"rec": rec, "sb": sb, "before": before, "fit": fit, "circle": ci, "repos": rep_show, "repos_all": rep})
    NBv = [n for n in NB if n.get("sb") is not None]
    # after the first (baseline) watch, only NEW neighbours (settled after the baseline)
    # keep an entry track; boats already anchored at baseline show only their at-anchor swing track.
    # The owner, Nov 18 2026 (re-confirmed Dec 7 2026): a boat keeps her arrival label and approach track only if
    # she settled within the last two report cycles (24 h before this run's data time). Older boats show only their
    # at-anchor swing track. Automatic: no saved/manual baseline_et, same in live and --final (review) runs.
    base_t = pd.Timestamp(now) - pd.Timedelta(hours=ARRIVAL_KEEP_H)
    if base_t.tzinfo is None: base_t = base_t.tz_localize(ET)
    for n in NBv:
        settled_t = n["sb"].t.min()
        n["is_new"] = bool(settled_t > base_t)
        n["rec"]["new_since_baseline"] = n["is_new"]
        n["rec"]["arrival_cutoff_et"] = str(base_t)
        if not n["is_new"]:
            n["before"] = n["before"].iloc[:0]
    if True:   # refined anchors every report; the 6:45 PM locks are only the prior
        refined = {}
        ro = RL.refine_ours(g15, CHAIN_FT, ROLLER_TO_SEABED_FT)
        anc = dict(anc); anc.pop("oval", None)
        anc.update(x=ro["cx"], y=ro["cy"], u95=ro["ellipse95"]["up"], r_refined=ro["r"], region_paths=ro["region_paths"], area_sqft=ro["region_area_sqft"], method="refined (max-reach rule + drop pin)")
        refined["BOAT DASHBOARD"] = {k: v for k, v in ro.items() if k != "region_paths"}
        d_a = pd.Series(np.hypot(g15.x - anc["x"], g15.y - anc["y"]), index=g15.index); d2_ = d_a.rolling("2min").median()
        ours = dict(ours); ours.update(now_ft=round(float(d_a.iloc[-1])), now_brg=round(brg(g15.x.iloc[-1] - anc["x"], g15.y.iloc[-1] - anc["y"])),
                                      median_ft=round(float(d_a.median())), max_2min_ft=round(float(d2_.max())), max_2min_t=fmt(d2_.idxmax()),
                                      reason=f"roller stayed within {d_a.max():.0f} ft of the refined anchor ({CHAIN_FT:.0f} ft chain reaches {REACH_FT:.0f} ft + GPS)")
        reach_prior = float(ro["roller_dist_pct"]["p50"])   # = neighbor_reach_prior(g15); same as the boat report
        for n in NBv:
            nm = n["rec"]["name"]
            # refit from every swing fix each run (no locked prior); set/back-down fixes excluded
            _ra = n.get("repos_all") or []
            if REFIT_AFTER_REPOS and _ra and (n["sb"].t >= _ra[-1]["t_next"]).sum() >= SWING_MIN_FIXES and (n["sb"].t <= _ra[-1]["t"]).sum() >= SWING_MIN_FIXES:
                # Nov 30 2026: two anchor sets -> fit each on its own fixes; the current circle uses only fixes since the last reset
                _tr, _tn = _ra[-1]["t"], _ra[-1]["t_next"]
                ro_ = refine_neighbor(nm, A[(A.mmsi == BOATS[nm]) & (A.t <= _tr)], n["sb"][n["sb"].t <= _tr], dims_cache, reach_prior, _tr)
                assert_circle_fits(nm + " (earlier set)", ro_)
                bo_ = A[(A.mmsi == BOATS[nm]) & (A.t >= ro_["t_swing0"]) & (A.t <= _tr)].sort_values("t")
                ox_, oy_ = ro_.pop("bow_xy")
                so_ = pd.DataFrame({"t": pd.to_datetime(bo_.t.values, utc=True), "x": ox_, "y": oy_}); so_["t"] = so_.t.dt.tz_convert(ET)
                e_ = ro_["ellipse95"]
                n["old_set"] = dict(sb=so_, circle=dict(cx=ro_["cx"], cy=ro_["cy"], r=ro_["r"], up=e_["up"], cr=e_["cr"], axis=e_["axis"],
                                                        region_paths=ro_["region_paths"], area_sqft=ro_["region_area_sqft"]),
                                    t_end=_tr, t_reset=_tn)
                n["rec"]["earlier_set"] = {k: v for k, v in ro_.items() if k not in ("region_paths",)}
                n["rec"]["earlier_set"].update(until=fmt(_tr), reset_at=fmt(_tn))
                # reset / re-set fixes between the two sets: drawn with her arrival-track line so the full track stays on the map
                n["between"] = A[(A.mmsi == BOATS[nm]) & (A.t > _tr)].sort_values("t")
                n["sb"] = n["sb"][n["sb"].t >= _tn]
            rr = refine_neighbor(nm, A[A.mmsi == BOATS[nm]], n["sb"], dims_cache, reach_prior, now)
            assert_circle_fits(nm, rr)
            if n.get("between") is not None:
                n["between"] = n["between"][n["between"].t < rr["t_swing0"]]
            b = A[(A.mmsi == BOATS[nm]) & (A.t >= rr["t_swing0"]) & (A.t <= now)].sort_values("t")
            fb, fc = rr["fb"], rr["fc"]
            bx, by = rr.pop("bow_xy")
            sb2 = pd.DataFrame({"t": b.t.values, "x": bx, "y": by, "heading_true_deg": b.heading_true_deg.where(b.heading_true_deg < 360).values})
            sb2["t"] = pd.to_datetime(sb2.t, utc=True).dt.tz_convert(ET)
            # Nov 24 2026: her anchor-set / back-down fixes (first SET_SKIP_MIN after she stopped) are arrival, not swing:
            # drawn with the arrival track (new boats / final only), never in the swing track the circle is checked against
            bp_ = A[(A.mmsi == BOATS[nm]) & (A.t >= n["sb"].t.min()) & (A.t < rr["t_swing0"])].sort_values("t")
            if len(bp_) and n.get("is_new"):
                n["before"] = pd.concat([n["before"], bp_], ignore_index=True) if len(n["before"]) else bp_.reset_index(drop=True)
            n["sb"] = sb2
            e = rr["ellipse95"]
            ci = dict(n["circle"]); ci.update(cx=rr["cx"], cy=rr["cy"], r=rr["r"], up=e["up"], cr=e["cr"], axis=e["axis"], u95=max(e["up"], e["cr"]),
                                              region_paths=rr["region_paths"], area_sqft=rr["region_area_sqft"], short="", rode_txt=rr["rode"]["text"])
            d_ = np.hypot(sb2.x - ci["cx"], sb2.y - ci["cy"])
            ci["status"] = "OUTSIDE CIRCLE" if (d_[sb2.t >= sb2.t.max() - pd.Timedelta("30min")] > ci["r"] + 15).mean() > 0.5 else "inside"
            n["circle"] = ci
            n["rec"]["anchor"] = {k: v for k, v in rr.items() if k != "region_paths"}
            n["rec"]["verdict"] = "outside circle - check" if ci["status"] == "OUTSIDE CIRCLE" else "holding"
            n["rec"]["why"] = f"bow vs refined swing circle r {rr['r']:.0f} ft (99% of her swing fixes since her anchor set)"
            n["rec"]["bow_from_our_anchor_ft"] = round(math.hypot(sb2.x.iloc[-1] - anc["x"], sb2.y.iloc[-1] - anc["y"]))
            n["rec"]["bow_brg_from_our_anchor"] = round(brg(sb2.x.iloc[-1] - anc["x"], sb2.y.iloc[-1] - anc["y"]))
            refined[nm] = n["rec"]["anchor"]
        for k_, v_ in refined.items():   # no area numbers in reports
            for kk in ("region_area_sqft", "feasible_area_sqft"): v_.pop(kk, None)
            if isinstance(v_.get("locked"), dict): v_["locked"].pop("area_sqft", None)
        if final_info is not None: final_info["refined"] = refined
    # in a steady breeze, last AIS is the downwind edge, hook upwind.
    # In light or variable wind, keep the observed envelope (if requested) or the existing fit.
    # Never moves the boat's last-fix position (range/bearing from us).
    for n in NBv:
        nm = n["rec"]["name"]
        if n.get("sb") is None or not len(n["sb"]):
            continue
        V = float((n["rec"].get("anchor") or {}).get("V_ft") or ROLLER_TO_SEABED_FT)
        anc_doc = dict(n["rec"].get("anchor") or {})
        # n["sb"] is already bow-shifted by refine_neighbor; don't add from_bow again
        fb = 0.0
        offsets_known = bool(n["rec"].get("offsets_applied"))
        arc = n["rec"].get("arc_deg")
        nfix = int(n["rec"].get("n_settled") or len(n["sb"]))
        wide = bool(nfix >= 40 and arc is not None and arc >= 90)
        env_req = nm in ENVELOPE_BOATS
        conf_at = CONFIRMED_AT_PLOTTED.get(nm)
        try:
            env, wind_used = cluster_rule_override(
                nm, n["sb"], V, from_bow_ft=fb, offsets_known=offsets_known,
                envelope_requested=env_req, wide_swing=wide,
                confirmed_at_plotted=conf_at)
        except Exception as e_:
            log(f"{nm}: cluster wind rule failed ({e_}); leaving fitted circle")
            n["rec"]["wind_used"] = None
            continue
        n["rec"]["wind_used"] = wind_used
        if env is None:
            continue
        ci = dict(n["circle"])
        ci.update(cx=env["cx"], cy=env["cy"], r=env["r"], up=env["up"], cr=env["cr"], axis=env["axis"],
                  u95=env["u95"], region_paths=None, area_sqft=None, short="", rode_txt=env["rode"]["text"],
                  status="inside")
        n["circle"] = ci
        anc_doc.update({k: env[k] for k in ("cx", "cy", "r", "basis", "rode", "V_ft", "n_fixes") if k in env})
        anc_doc["ellipse95"] = dict(cx=env["cx"], cy=env["cy"], up=env["up"], cr=env["cr"], axis=env["axis"])
        anc_doc["lat"] = env["lat"]; anc_doc["lon"] = env["lon"]
        anc_doc["wind_used"] = env.get("wind_used") or wind_used
        anc_doc["heading_check"] = env.get("heading_check")
        if env.get("confirmed_at_plotted_et"):
            anc_doc["confirmed_at_plotted_et"] = env["confirmed_at_plotted_et"]
            anc_doc["confirmed_at_plotted_wind"] = env.get("confirmed_at_plotted_wind")
            anc_doc["ais_time_constraint"] = env.get("ais_time_constraint")
            n["rec"]["confirmed_at_plotted_et"] = env["confirmed_at_plotted_et"]
            n["rec"]["confirmed_at_plotted_wind"] = env.get("confirmed_at_plotted_wind")
        n["rec"]["anchor"] = anc_doc
        n["rec"]["verdict"] = "holding"
        if env.get("stretched"):
            n["rec"]["why"] = (f"last AIS treated as the downwind edge in steady "
                               f"{(wind_used or {}).get('kn', '?')} kn from {(wind_used or {}).get('from_deg', '?')}°T; "
                               f"hook upwind, swing {env['r']:.0f} ft")
            n["rec"]["envelope_from_ais"] = False
            n["rec"]["downwind_edge"] = True
        else:
            n["rec"]["why"] = ("swing from the spread of her last AIS fixes before she went dark "
                               f"(observed envelope {env['r']:.0f} ft; light or variable wind, not assumed stretched)")
            n["rec"]["envelope_from_ais"] = True
            n["rec"]["downwind_edge"] = False
        refined[nm] = {k: v for k, v in anc_doc.items() if k != "region_paths"}

    # the map draws the neighbor fits of the twice-daily refit (neighbor_refit.py ->
    # per-stay neighbors_state.json), so the map and the boat report print the same anchor, swing circle, rode and
    # "95% within N ft". Read-only: the map never writes neighbors_state.json.
    _ns_path = HERE / "neighbors_state.json"
    if _ns_path.exists():
        try:
            _ns = json.loads(_ns_path.read_text())
        except Exception as _e:
            _ns = None; log(f"neighbors_state.json unreadable ({_e}); map keeps its own fits")
        if _ns:
            _boats = {str(k).upper(): v for k, v in (_ns.get("boats") or {}).items()}
            log(f"neighbor fits from refit state {_ns_path.name} (as of {_ns.get('as_of_et')})")
            for n in NBv:
                nm = n["rec"]["name"]; st_ = _boats.get(str(nm).upper())
                if not st_ or st_.get("lat") is None or st_.get("lon") is None:
                    log(f"{nm}: not in refit state; map keeps its own fit"); continue
                sx, sy = xy_ft(float(st_["lat"]), float(st_["lon"]))
                sx, sy = float(np.asarray(sx).reshape(-1)[0]), float(np.asarray(sy).reshape(-1)[0])
                ci = dict(n["circle"]); ad = dict(n["rec"].get("anchor") or {})
                dx_, dy_ = sx - float(ci["cx"]), sy - float(ci["cy"])
                e_map = ad.get("ellipse95") or {}
                u_state = st_.get("u95_ft")
                if e_map and u_state:
                    up_m, cr_m = float(e_map.get("up") or u_state), float(e_map.get("cr") or u_state)
                    k_ = float(u_state) / max(up_m, cr_m) if max(up_m, cr_m) > 0 else 1.0
                    up_s, cr_s, ax_s = up_m * k_, cr_m * k_, float(e_map.get("axis") or 90.0)
                else:
                    up_s = cr_s = float(u_state or ci.get("u95") or 0); ax_s = float(ci.get("axis") or 90.0)
                r_s = float(st_["swing_radius_ft"]) if st_.get("swing_radius_ft") else float(ci["r"])
                rode_s = dict(ad.get("rode") or {})
                if st_.get("rode_ft") is not None:
                    rode_s.update(ft=st_["rode_ft"], pm_ft=st_.get("rode_pm_ft"), text=st_.get("rode_text") or f"{st_['rode_ft']} ± {st_.get('rode_pm_ft')}")
                moved = math.hypot(dx_, dy_)
                # feasible-region outline belongs to the map's own fit: shift it with the X only if the X barely moved
                rp = ci.get("region_paths")
                if rp and moved <= 3:
                    rp = [(np.asarray(pth, float) + np.array([dx_, dy_])).tolist() for pth in rp]
                else:
                    rp = None
                ci.update(cx=sx, cy=sy, r=r_s, up=up_s, cr=cr_s, axis=ax_s, u95=float(u_state) if u_state else ci.get("u95"),
                          region_paths=rp, rode_txt=rode_s.get("text") or ci.get("rode_txt"))
                n["circle"] = ci
                ad.update(cx=sx, cy=sy, r=r_s, rode=rode_s, lat=float(st_["lat"]), lon=float(st_["lon"]),
                          basis=f"twice-daily refit (neighbors_state.json as of {_ns.get('as_of_et')}): {st_.get('method')}")
                ad["ellipse95"] = dict(cx=sx, cy=sy, up=up_s, cr=cr_s, axis=ax_s)
                ad["refit_state"] = dict(as_of_et=_ns.get("as_of_et"), rode_text=st_.get("rode_text"), u95_ft=u_state,
                                         swing_radius_ft=st_.get("swing_radius_ft"), map_own_fit_shift_ft=round(moved))
                n["rec"]["anchor"] = ad
                refined[nm] = {k: v for k, v in ad.items() if k != "region_paths"}
                log(f"{nm}: refit-state anchor used (map's own fit was {moved:.0f} ft away; rode {rode_s.get('text')}, swing {r_s:.0f} ft, 95% within {u_state} ft)")
    else:
        log("no neighbors_state.json in the stay dir; map keeps its own neighbor fits")

    # Logged AIS range/bearing is vs BOAT DASHBOARD at the time of the fix. For boats dark before we
    # arrived, that is from our old position; use last AIS to our current roller instead.
    gx, gy = float(g15.x.iloc[-1]), float(g15.y.iloc[-1])
    for n in NBv:
        r = n["rec"]
        last_t = r.get("last_t")
        stale = last_t is not None and last_t < T_SETTLE
        if r.get("range_now_ft") is None or r.get("brg_now") is None or stale:
            lx, ly = float(n["sb"].x.iloc[-1]), float(n["sb"].y.iloc[-1])
            r["range_now_ft"] = round(math.hypot(lx - gx, ly - gy))
            r["brg_now"] = round(brg(lx - gx, ly - gy)) % 360
    rows = []; dark = {}
    short = {"outside circle": "OUTSIDE", "holding": "holding", "moved, likely swing": "moved, likely swing", "DRAGGED or re-anchored": "MOVED >260 ft", "DRAGGING?": "DRAG?"}
    for n in sorted(NBv, key=lambda n: n["rec"]["range_now_ft"] or 1e9):
        r = n["rec"]
        ci = n["circle"]
        if r.get("downwind_edge"):
            note = f"swing {ci['r']:.0f} ft, hook upwind of last AIS (steady wind); " + ("OUTSIDE - check" if ci["status"] == "OUTSIDE CIRCLE" else short.get(r["verdict"], r["verdict"]))
        elif r.get("envelope_from_ais"):
            note = f"swing {ci['r']:.0f} ft from last AIS envelope (light or variable wind); " + ("OUTSIDE - check" if ci["status"] == "OUTSIDE CIRCLE" else short.get(r["verdict"], r["verdict"]))
        else:
            note = f"swing {ci['r']:.0f} ft; " + ("OUTSIDE - check" if ci["status"] == "OUTSIDE CIRCLE" else short.get(r["verdict"], r["verdict"]))
        for rp in n.get("repos", []):
            note = f"MOVED {rp['t'].strftime('%-I:%M %p %a')} after {rp['hours']:.0f} h; " + note
        if r.get("last_t") is not None and (now - r["last_t"]).total_seconds() / 60 > DARK_MIN:
            dark[r["name"]] = r["last_t"]
            note = f"AIS dark since {r['last_t'].strftime('%-I:%M %p %a')}; last fix shown; " + note
        rows.append({"name": r["name"], "color": COL[r["name"]], "silent": False, "range_ft": r["range_now_ft"], "bearing_deg": r["brg_now"],
                     "bearing_txt": f"{r['brg_now']}° {SC.compass_label(r['brg_now'])}", "note": note, "rode_txt": ci.get("rode_txt")})
    alat, alon = ll(anc["x"], anc["y"])
    header = [f"{PLACE} anchor watch · {pd.Timestamp(now).tz_convert(ET).strftime('%-m/%-d/%Y %-I:%M %p')} ET · {CHAIN_FT:.0f} ft chain · Boat dashboard {ours['verdict']}",
              f"Our anchor {ddm(alat, alon)} ({'drop spot' if anc.get('oval') else 'fit'}) · now {ours['now_ft']} ft {ours['now_brg']:03d}° · max {ours['max_2min_ft']} ft",
              (f"Boat dashboard est. rode {refined['BOAT DASHBOARD']['rode']['text']} ft (" + (f"method check: actual chain {CHAIN_FT:.0f} ft" if not (CHAIN_SRC.startswith("estimated") or CHAIN_SRC.startswith("5:1")) else f"chain not on file; {CHAIN_FT:.0f} ft assumed, " + ("5:1 scope" if CHAIN_SRC.startswith("5:1") else "from the swing")) + ")" if refined.get("BOAT DASHBOARD", {}).get("rode") else ""),
              "Range/Bearing = latest AIS range from us (their antenna to our GPS)."]
    nodims = [n["rec"]["name"] for n in NBv if not n["rec"]["offsets_applied"]]
    foot = [(f"FINAL: every saved at-anchor fix to {fmt(g15.index[-1])}. " if a.final else "") +
            "Green = Boat dashboard bow roller. Colored = AIS bow tracks; arrival only for boats new since baseline.",
            "X + shaded = est. anchor (oval clipped by min/max reach). Dashed = 99% swing. Est. rode = √(swing² + depth²).",
            f"Bow: broadcast heading, else rode bearing to the X. Boat dashboard: max reach of {CHAIN_FT:.0f} ft chain + drop pin."]
    for n in NBv:   # Nov 30 2026: explain the lighter earlier-set circle (only when a boat reset)
        if n.get("old_set"):
            foot.append(f"{n['rec']['name']}: lighter dashed circle + X = her earlier set; she reset at {fmt(n['old_set']['t_reset'])}, so her circle uses only fixes since then.")
    if nodims:
        foot.append(f"{', '.join(nodims)}: antenna offsets unknown; antenna positions used.")
    # ---- drag sector (true bearings from our anchor)
    sct = drag_sector(H, now)
    width = sct["hi"] - sct["lo"]
    insec = []
    for n in NBv:
        r_ = n["rec"]; b_ = r_["bow_brg_from_our_anchor"]
        n["in_sector"] = in_sector(b_, sct); r_["in_drag_sector"] = n["in_sector"]
        if n["in_sector"]: insec.append((r_["name"], r_["bow_from_our_anchor_ft"]))
    sct["r"] = max(SECTOR_MIN_R, max([d for _, d in insec], default=0) + 200)
    lo_t, hi_t = round(sct["lo"]) % 360, round(sct["hi"]) % 360
    basis = f"measured {sct['meas_lo']:03d}-{sct['meas_hi']:03d}° last 2 h (5-95%), min ±{SECTOR_MIN_HALF:.0f}°"
    if sct["fc"]:
        fv = list(sct["fc"]["steps"].values())
        basis += f"; + forecast {min(fv, key=lambda v: _cdiff(v, sct['center'])):03d}-{max(fv, key=lambda v: _cdiff(v, sct['center'])):03d}° next {FCST_H} h (model median)"
    for row in rows:
        if any(nm == row["name"] for nm, _ in insec): row["note"] += "; IN SECTOR"
    # ---- nearest shoreline: the land point closest to us and to each watched boat, plus a 250 ft bite into the land
    from shapely.geometry import Point
    from shapely.ops import nearest_points
    L_ = land["land"]; shore_pts = []
    probes = [(anc["x"], anc["y"])] + [(n["circle"]["cx"], n["circle"]["cy"]) for n in NBv]
    near_land = None
    if not L_.is_empty:
        for (px, py) in probes:
            q = nearest_points(Point(px, py), L_)[1]; d_ = math.hypot(q.x - px, q.y - py)
            if d_ < 3000:
                ux, uy = (q.x - px) / max(d_, 1), (q.y - py) / max(d_, 1)
                shore_pts += [(q.x, q.y), (q.x + 250 * ux, q.y + 250 * uy)]
        q = nearest_points(Point(anc["x"], anc["y"]), L_)[1]
        near_land = dict(ft=round(math.hypot(q.x - anc["x"], q.y - anc["y"])), brg=round(brg(q.x - anc["x"], q.y - anc["y"])))
    boat_pts = []
    for n in NBv:
        ci = n["circle"]
        boat_pts += [(ci["cx"] + dx * ci["r"], ci["cy"] + dy * ci["r"]) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (.7, .7), (-.7, .7), (.7, -.7), (-.7, -.7))]
        boat_pts.append((n["sb"].x.iloc[-1], n["sb"].y.iloc[-1]))
        if n.get("old_set"):
            oc = n["old_set"]["circle"]
            boat_pts += [(oc["cx"] + dx * oc["r"], oc["cy"] + dy * oc["r"]) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
    boat_pts += [(x_, y_) for x_, y_ in zip(g15.x.values, g15.y.values)] + [(anc["x"] + dx, anc["y"] + dy) for dx, dy in ((-120, 0), (120, 0), (0, -120), (0, 120))]
    # ---- orientation: north up unless upwind-up frames boats + nearest land clearly better (content share of a phone frame >15% higher)
    # every boat's saved arrival track (inside 1.5 nm) must fit in the big map frame
    entry_pts = []
    for n in NBv:
        bef = n.get("before")
        if bef is not None and len(bef): entry_pts += list(zip(bef.x.values.astype(float), bef.y.values.astype(float)))
    for _m in TRACK_ONLY.values():
        _b = A[(A.mmsi == _m) & (np.hypot(A.x, A.y) < NEAR_FT)]
        entry_pts += list(zip(_b.x.values.astype(float), _b.y.values.astype(float)))
    # rotate the view so the neighbor boats fill the chart. North up preferred, heading up
    # often better; any rotation is allowed if it fits clearly better. Arrival tracks and far shore never set the frame.
    hdg_now = float(g15.hdg_true_deg.dropna().iloc[-1]) % 360 if g15.hdg_true_deg.notna().any() else 0.0
    bpa = np.array(boat_pts)
    # --center NAME (Nov 30 2026): the zoom frame is fitted around that neighbour instead of Boat dashboard (big frame unchanged); default unchanged
    _cn = None
    if a.center:
        _cn = next((n for n in NBv if n["rec"]["name"].upper() == a.center.strip().upper()), None)
        if _cn is None:
            raise SystemExit(f"--center {a.center}: no fitted neighbour by that name (have: {', '.join(n['rec']['name'] for n in NBv)})")
    near_shore = [p for p in shore_pts if np.min(np.hypot(bpa[:, 0] - p[0], bpa[:, 1] - p[1])) <= 400]
    def _fit(r):
        bp = np.column_stack(_rot(*bpa.T, r))
        allp = np.vstack([bp] + ([np.column_stack(_rot(*np.array(near_shore).T, r))] if near_shore else []))
        x0, x1, y0, y1 = allp[:, 0].min(), allp[:, 0].max(), allp[:, 1].min(), allp[:, 1].max()
        w, h = (x1 - x0) * 1.10 + 120, (y1 - y0) * 1.10 + 120
        h = max(h, 0.75 * w); w = max(w, h / 1.45)            # chart between 4:3 landscape and ~2:3 portrait
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        bw, bh = np.ptp(bp[:, 0]), np.ptp(bp[:, 1])
        return (cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2), (bw * bh) / (w * h)
    cand = {}
    for name_, r in (("north up", 0.0), ("heading up", hdg_now), ("upwind up", float(sct["center"]))):
        ext, sc_ = _fit(r); cand[name_] = dict(r=r, ext=ext, score=round(sc_, 3))
    bestr = max(range(0, 360, 5), key=lambda r: _fit(r)[1])
    ext, sc_ = _fit(bestr); cand["best fit"] = dict(r=float(bestr), ext=ext, score=round(sc_, 3))
    best = cand["best fit"]["score"]
    pick = next((k for k in ("north up", "heading up", "upwind up") if cand[k]["score"] >= 0.85 * best), "best fit")
    if os.environ.get("WATCH_FORCE_ORIENT") in cand: pick = os.environ["WATCH_FORCE_ORIENT"]   # testing only
    rot = cand[pick]["r"]; ext_big = cand[pick]["ext"]
    orient_txt = {"north up": "North up", "heading up": f"Heading up ({rot:03.0f}°T)", "upwind up": f"Upwind up (wind from {rot:03.0f}°)",
                  "best fit": f"{rot:03.0f}°T up (best fit)"}[pick]
    why = ("boat share of chart: " + ", ".join(f"{k} {v['score']:.2f}" for k, v in cand.items())
           + "; first of north up, heading up, upwind up within 15% of best fit, else best fit")
    header[0] = header[0].replace(f" · {CHAIN_FT:.0f} ft chain", "") + f" · {orient_txt}"
    fb = f"wind {sct['meas_lo']:03d}-{sct['meas_hi']:03d}° last 2 h"
    if sct["fc"]: fb += f" + forecast {min(fv, key=lambda v: _cdiff(v, sct['center'])):03d}-{max(fv, key=lambda v: _cdiff(v, sct['center'])):03d}° next {FCST_H} h"
    foot.append(f"Shaded wedge = drag sector {lo_t:03d}-{hi_t:03d}°T: {fb}; min ±{SECTOR_MIN_HALF:.0f}°.")
    xtr = []
    for _nm, _m in TRACK_ONLY.items():
        _b = A[(A.mmsi == _m) & (np.hypot(A.x, A.y) < NEAR_FT)].sort_values("t")
        if len(_b): xtr.append((_nm, _b[[c_ for c_ in ("t", "x", "y", "sog_kn") if c_ in _b]].reset_index(drop=True)))
    _lx, _ly = float(g15.x.iloc[-1]), float(g15.y.iloc[-1])
    for _nm, _df in xtr:
        g_ = sparse_anchor_guess(_df); lf = _df.iloc[-1]
        rng_ = round(math.hypot(lf.x - _lx, lf.y - _ly)); b_ = round(brg(lf.x - _lx, lf.y - _ly)) % 360
        note_ = f"limited AIS data, broadcast ended {lf.t.strftime('%-I:%M %p %a')}; "
        if g_:
            ga = round(math.hypot(g_["x"] - anc["x"], g_["y"] - anc["y"])); gb = round(brg(g_["x"] - anc["x"], g_["y"] - anc["y"])) % 360
            r_sw = max(g_["fallback_ft"], math.hypot(lf.x - g_["x"], lf.y - g_["y"]))
            note_ += f"anchor best guess; swing ≥{r_sw:.0f} ft"
        else:
            note_ += "no anchor guess possible"
        rows.append({"name": _nm, "color": COL[_nm], "silent": True, "range_ft": rng_, "bearing_deg": b_,
                     "bearing_txt": f"{b_}° {SC.compass_label(b_)}", "note": note_,
                     "rode_txt": (f"~{g_['rode_ft']:.0f} ± {g_['unc_ft']:.0f}" if g_ and g_["rode_ft"] else "?")})
    rows.sort(key=lambda r_: r_["range_ft"] if r_["range_ft"] is not None else 1e9)
    ctx = dict(dark=dark, xtr=xtr, land=land, g15=g15, anc=anc, ours=ours, NB=NBv, wind=wind, header=header, rows=rows, foot=foot,
               sector=dict(lo=sct["lo"], hi=sct["hi"], r=sct["r"]))
    depth = load_depth(); depth_info = None
    if depth:
        ctx["depth"] = depth
        from shapely.ops import nearest_points as _np2
        from shapely.geometry import Point as _P2, MultiLineString as _ML
        q = _np2(_P2(anc["x"], anc["y"]), _ML([sg.tolist() for sg in depth["segs"]]))[1]
        depth_info = dict(nearest_from_our_anchor_ft=round(math.hypot(q.x - anc["x"], q.y - anc["y"])),
                          brg_true=round(brg(q.x - anc["x"], q.y - anc["y"])) % 360, source=DEPTH_NOTE)
    vctx = rotate_ctx(ctx, rot)
    # zoom frame (generic, the owner Nov 22 2026): Boat dashboard's swing circle + every neighbor circle centred within 500 ft of
    # our anchor (else the 2 nearest), padded; panel is in its own strip, so frame tightly; aspect kept 0.75-1.25 (w:h)
    _a = vctx["anc"]; _R = max(float(REACH_FT), 60.0)
    _nb = sorted(((math.hypot(n["circle"]["cx"] - _a["x"], n["circle"]["cy"] - _a["y"]), n["circle"]) for n in vctx["NB"]), key=lambda q: q[0])
    if _cn is not None:   # --center: her circle replaces Boat dashboard's; Boat dashboard becomes one of her neighbours
        _cc = next(n["circle"] for n in vctx["NB"] if n["rec"]["name"] == _cn["rec"]["name"])
        _oth = [dict(cx=_a["x"], cy=_a["y"], r=_R)] + [n["circle"] for n in vctx["NB"] if n["rec"]["name"] != _cn["rec"]["name"]]
        _a = dict(x=_cc["cx"], y=_cc["cy"]); _R = float(_cc["r"])
        _nb = sorted(((math.hypot(c["cx"] - _a["x"], c["cy"] - _a["y"]), c) for c in _oth), key=lambda q: q[0])
    _sel = [ci for d_, ci in _nb if d_ <= 500] or [ci for d_, ci in _nb[:2]]
    _bx = [(_a["x"], _a["y"], _R)] + [(ci["cx"], ci["cy"], ci["r"]) for ci in _sel]
    if _cn is not None:   # Nov 30 2026: her earlier set (if she reset) stays in her zoom frame
        _bx += [(n["old_set"]["circle"]["cx"], n["old_set"]["circle"]["cy"], n["old_set"]["circle"]["r"]) for n in vctx["NB"] if n["rec"]["name"] == _cn["rec"]["name"] and n.get("old_set")]
    zx0 = min(x - r for x, y, r in _bx); zx1 = max(x + r for x, y, r in _bx); zy0 = min(y - r for x, y, r in _bx); zy1 = max(y + r for x, y, r in _bx)
    pw, ph = (zx1 - zx0) * 0.12 + 40, (zy1 - zy0) * 0.12 + 40
    zx0, zx1, zy0, zy1 = zx0 - pw, zx1 + pw, zy0 - ph - 0.12 * (zy1 - zy0), zy1 + ph   # extra at the bottom for the rose / scale bar
    w_, h_ = zx1 - zx0, zy1 - zy0
    if w_ / h_ < 0.75: d_ = (0.75 * h_ - w_) / 2; zx0, zx1 = zx0 - d_, zx1 + d_
    elif w_ / h_ > 1.25: d_ = (w_ / 1.25 - h_) / 2; zy0, zy1 = zy0 - d_, zy1 + d_
    ext_zoom = (zx0, zx1, zy0, zy1)
    stamp = now.strftime("%Y%m%d_%H%M")
    p_big = OUT / f"{SLUG}_watch_big.png"; p_zoom = OUT / f"{SLUG}_watch_zoom.png"
    if a.final:
        tag = a.tag or f"final_{stamp}"
        foot[:] = foot[:3]
        p_big = OUT / f"{SLUG}_watch_big_{tag}.png"; p_zoom = OUT / f"{SLUG}_watch_zoom_{tag}.png"
    if depth: foot.append(DEPTH_NOTE + " (dashed navy = 4.9 ft line; italic = soundings, ft).")
    draw(ext_big, p_big, vctx); draw(ext_zoom, p_zoom, rotate_ctx(ctx if _cn is None else dict(ctx, edge_from=(float(_cn["circle"]["cx"]), float(_cn["circle"]["cy"]))), rot), zoom=True)
    if not a.final:
        shutil.copy(p_big, OUT / f"{SLUG}_watch_big_{stamp}.png"); shutil.copy(p_zoom, OUT / f"{SLUG}_watch_zoom_{stamp}.png")
        STATE.write_text(json.dumps(state, indent=1, default=str))
    any_drag = [n["rec"]["name"] for n in NBv if n["rec"]["verdict"] in ("DRAGGING?", "DRAGGED or re-anchored", "outside circle - check")]
    out = dict(as_of_et=str(now.floor("s")), wind=dict(from_deg=wind["from_deg"], mean_kn=round(wkn, 1), peak_kn=round(gust, 1)),
               verdict=("Boat dashboard holding" if ours["verdict"] == "holding" else "BOAT DASHBOARD MAY BE DRAGGING") + "; " +
                       ("no neighbor drag signs" if not any_drag else "CHECK: " + ", ".join(any_drag)),
               boat=dict(anchor=dict(ddm=ddm(alat, alon), method=anc["method"], u95_ft=round(anc["u95"]),
                                      reach_constraint=fitres["reach_constraint"], arc_from_drop_deg=fitres["arc_from_drop_deg"],
                                      baseline_locked_et=fitres["baseline"]["locked_et"]), **ours),
               neighbors=[n["rec"] for n in sorted(NBv, key=lambda n: n["rec"]["range_now_ft"] or 1e9)],
               orientation=dict(chosen=pick, rotation_deg=rot, why=why),
               drag_sector=dict(from_deg=lo_t, to_deg=hi_t, center_deg=sct["center"], radius_ft=round(sct["r"]), basis=basis,
                                forecast=({k: v for k, v in sct["fc"].items() if k not in ("t0", "t1")} if sct["fc"] else None),
                                boats_in_sector=[nm for nm, _ in insec]),
               nearest_land=near_land, chart_depth=depth_info,
               pngs=[str(p_big), str(p_zoom)])
    for n in NB:
        if n.get("sb") is None: out["neighbors"].append(n["rec"])
    if a.final:
        out["final"] = final_info
        (OUT / f"watch_{tag}.json").write_text(json.dumps(out, indent=1, default=str))
    else:
        (OUT / "watch_latest.json").write_text(json.dumps(out, indent=1, default=str))
        (OUT / f"watch_{stamp}.json").write_text(json.dumps(out, indent=1, default=str))
    if not QUIET: print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
