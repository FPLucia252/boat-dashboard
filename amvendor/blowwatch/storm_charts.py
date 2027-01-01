#!/usr/bin/env python3
"""Storm Report chart — style C, icon set 3 (AIS triangles).

One chart per report: main map scaled to boats that sat within 0.5 nm
(plus Boat dashboard, silent boats still believed to be at anchor, and a strip of
Example island B), with an Boat dashboard close-up inset, per-boat heat maps, inferred
anchors whose uncertainty shrinks as data builds, drag flags only on real
triggers, arrival tracks when known, and AIS-off handling.

Read-only toward the boat. Never invents numbers. No demo boats.

Usage:
  python3 storm_charts.py
  python3 storm_charts.py --end 2026-11-17T16:56:50-05:00 --helm w.csv --no-ssh
  python3 storm_charts.py --end 20261117_1656 --hours 8 --helm w.csv --no-ssh
"""
from __future__ import annotations
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.abspath(__file__))))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config


import argparse
import csv
import json
import math
import subprocess
import sys
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle, Ellipse, Rectangle, Wedge
from shapely.geometry import box as ShapelyBox

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles") if os.path.basename(os.path.dirname(os.path.abspath(__file__))) != "styles" else os.path.dirname(os.path.abspath(__file__)))
import make_icon_options as I
import make_style_samples as S

HERE = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'blowwatch'
CACHE = HERE / "cache"
ET = ZoneInfo("America/Nassau")
FT = 3.280839895
R_EARTH = 6371008.8
NM_FT = 6076.12
AM_LAT, AM_LON = float(_boat_config.get("BOAT_DEFAULT_LAT")), float(_boat_config.get("BOAT_DEFAULT_LON"))
AM_R = 160.0
RODE_FT = 125.0
DRAFT_FT = 4.5
SCOPE_ASSUMED_FT = 120.0
BOAT_COLOR = "#00a651"
KNOWN_WITHIN_FT = 10.0  # 95% uncertainty radius; tighter => 'known' marker
REPORT_CYCLE_H = 4.0  # Storm Report interval
ARRIVAL_KEEP_CYCLES = 2  # hide approach track and 'arrived' label after this many cycles
DIMS_PATH = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'ais_dims.json'
BOOT_BLOCK_MIN = 20.0  # minutes; statistical center uncertainty from block bootstrap
BOOT_N = 300
OUR_ROLLER_SYS_95_FT = 2.0  # residual error in the 5 ft starboard / 1 ft forward antenna-to-roller offset
AIS_HEADING_PROXY_SYS_95_FT = 3.0  # when heading is a rode-bearing proxy, not a gyro/AIS heading
AIS_UNKNOWN_ANTENNA_SYS_95_FT = 8.0  # when A/B/C/D are not known (antenna, not bow)
AIS_DIMS_SYS_95_FT = 2.0  # residual A/B/C/D / bow-shift error when heading is broadcast
SIT_SOG = 1.5
RANGE_NM = 0.5
SILENT_MIN = 30.0
SILENT_GRAY = "#555555"
NEAR_BOAT_FT = 0.25 * NM_FT  # dashed range line from Boat dashboard
UPWIND_HALF = 45.0
# Boat dashboard dropped at Example island B south 2:45 PM ET Monday Nov 16
BOAT_ARRIVED = datetime(2026, 11, 16, 14, 45, tzinfo=ET)

SSH_HOST = _boat_config.get("BOAT_SSH_TARGET")

# Inset around Boat dashboard, feet from the Aqua Map pin
IXMIN, IXMAX = -230.0, 190.0
IYMIN, IYMAX = -260.0, 190.0

KNOWN = {
    "000000002": dict(name="NEIGHBOR 1", color="#2a6f97", cmap="neighbor1"),
    "000000015": dict(name="NEIGHBOR 14", color="#0a7a6a", cmap="neighbor14"),
    "000000003": dict(name="NEIGHBOR 2", color="#6b3fa0", cmap="neighbor2"),
    "000000012": dict(name="NEIGHBOR 11", color="#b36b00", cmap="sample-color-a"),
    "000000017": dict(name="NEIGHBOR 16", color="#8a4a12", cmap="ubetcha"),
    "000000016": dict(name="NEIGHBOR 15", color="#4a6b8a", cmap="neighbor15"),
    "000000152": dict(name="NEIGHBOR 146", color="#6a2a4a", cmap="neighbor146"),
    "000000103": dict(name="NEIGHBOR 99", color="#2a6a4a", cmap="neighbor99"),
    "000000341": dict(name="NEIGHBOR 216", color="#5a5a2a", cmap="neighbor216"),
    "000000006": dict(name="NEIGHBOR 5", color="#2a4a6a", cmap="neighbor5"),
    "000000037": dict(name="NEIGHBOR 35", color="#6a3a2a", cmap="sample-color-b"),
}
MORE_COLORS = [
    ("#1b6b4f", "c1"),
    ("#6b3a7a", "c2"),
    ("#7a4a10", "c3"),
    ("#1a4a7a", "c4"),
    ("#7a1a3a", "c5"),
]
CMAPS = dict(I.CMAPS)
CMAPS["ubetcha"] = LinearSegmentedColormap.from_list(
    "ubetcha",
    [(0.0, (1, 1, 1, 0)), (0.10, "#f0dfc8"), (0.4, "#c48a3a"), (0.75, "#8a4a12"), (1.0, "#4a2808")],
)
CMAPS["neighbor15"] = LinearSegmentedColormap.from_list(
    "neighbor15",
    [(0.0, (1, 1, 1, 0)), (0.10, "#d4e2ee"), (0.4, "#7fa0b8"), (0.75, "#4a6b8a"), (1.0, "#243848")],
)
CMAPS["neighbor146"] = LinearSegmentedColormap.from_list(
    "neighbor146",
    [(0.0, (1, 1, 1, 0)), (0.10, "#f0d0dc"), (0.4, "#c07090"), (0.75, "#6a2a4a"), (1.0, "#3a1028")],
)
PAPER = I.PAPER


def halo(c="white", lw=2.6):
    return I.halo(c, lw)


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def parse_when(s, default=None):
    if s is None or s.strip().lower() == "now":
        return default or datetime.now(ET)
    s = s.strip()
    if len(s) == 13 and "_" in s and s[8] == "_":
        return datetime.strptime(s, "%Y%m%d_%H%M").replace(tzinfo=ET)
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=ET)
    return t.astimezone(ET)


def fmt_clock(t):
    return t.strftime("%-I:%M %p")


def fmt_clock_day(t):
    return t.strftime("%-I:%M %p %a")


def stamp_time(t, window_end):
    if t.date() == window_end.date():
        return fmt_clock(t)
    return fmt_clock_day(t)


def compass_label(brg):
    return S.compass_label(brg)


def xy_ft(lat, lon):
    return S.xy_ft(lat, lon)


def dir_label(brg):
    return compass_label(brg)


def ssh_argv(timeout_s=90):
    return [
        "timeout",
        str(max(30, timeout_s)),
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=45",
        "-o",
        "ProxyCommand=sudo tailscale nc %h %p",
        SSH_HOST,
    ]


def read_ais_csv(path: Path) -> pd.DataFrame:
    """Parse AIS CSV. Header may be 24 columns while newer rows add a 25th 'mode'."""
    recs = []
    with path.open(newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            return pd.DataFrame()
        header = [h.strip() for h in header]
        for row in reader:
            if not row:
                continue
            if len(row) == len(header) + 1 and "mode" not in header:
                recs.append(dict(zip(header + ["mode"], row)))
            elif len(row) >= len(header):
                rec = dict(zip(header, row[: len(header)]))
                if len(row) > len(header) and "mode" not in header:
                    rec["mode"] = row[len(header)]
                recs.append(rec)
            else:
                recs.append(dict(zip(header, row + [""] * (len(header) - len(row)))))
    if not recs:
        return pd.DataFrame()
    df = pd.DataFrame(recs)
    df["t"] = pd.to_datetime(df["utc"], utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    df["mmsi"] = df["mmsi"].astype(str)
    for col in (
        "lat", "lon", "sog_kn", "cog_true_deg", "heading_true_deg",
        "range_nm", "bearing_true_deg", "length_ft", "beam_ft",
    ):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["t", "lat", "lon"]).sort_values("t")
    x, y = xy_ft(df.lat.values, df.lon.values)
    df["x"], df["y"] = x, y
    df["pin_nm"] = np.hypot(df.x, df.y) / NM_FT
    if "name" in df.columns:
        df["name"] = df["name"].fillna("").astype(str).str.strip()
    else:
        df["name"] = ""
    return df.reset_index(drop=True)


def load_ais_sources(paths):
    frames = []
    seen = set()
    for p in paths:
        if not p.exists() or p.stat().st_size < 20:
            continue
        key = (p.name, p.stat().st_size)
        if key in seen:
            continue
        seen.add(key)
        df = read_ais_csv(p)
        if not df.empty:
            frames.append(df)
            log(f"  AIS {p.name}: {len(df)} rows")
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out.drop_duplicates(subset=["utc", "mmsi"], keep="last").sort_values("t").reset_index(drop=True)


def read_helm_csv(path: Path) -> pd.DataFrame:
    sample = path.read_text(errors="replace")[:400]
    first = sample.splitlines()[0] if sample else ""
    if "utc" in first and ("awa" in first or "lat" in first):
        df = pd.read_csv(path)
        colmap = {
            "awa_deg": "awa", "aws_kn": "aws", "hdg_true_deg": "hdg",
            "sog_kn": "sog", "depth_bk_ft": "depth",
        }
        df = df.rename(columns={k: v for k, v in colmap.items() if k in df.columns})
    else:
        df = pd.read_csv(
            path, header=None,
            names=["utc", "awa", "aws", "hdg", "sog", "depth", "lat", "lon"],
        )
    need = [c for c in ["utc", "lat", "lon", "hdg"] if c not in df.columns]
    if need:
        raise ValueError(f"{path} missing columns {need}")
    df["t"] = pd.to_datetime(df["utc"], utc=True, format="ISO8601", errors="coerce").dt.tz_convert(ET)
    for c in ["awa", "aws", "hdg", "sog", "depth", "lat", "lon"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        else:
            df[c] = np.nan
    df = df.dropna(subset=["t", "lat", "lon", "hdg"]).sort_values("t")
    xa, ya = xy_ft(df.lat.values, df.lon.values)
    xr, yr = S.roller_xy(xa, ya, df.hdg.values)
    df["x_ant"], df["y_ant"] = xa, ya
    df["x_r"], df["y_r"] = xr, yr
    df["dist"] = np.hypot(xr, yr)
    df["brg"] = (np.degrees(np.arctan2(xr, yr)) + 360) % 360
    df["awd"] = (df.hdg + df.awa) % 360
    return df.reset_index(drop=True)


def load_helm_sources(paths):
    frames = []
    for p in paths:
        if not p.exists() or p.stat().st_size < 20:
            continue
        df = read_helm_csv(p)
        if not df.empty:
            frames.append(df)
            log(f"  helm {p.name}: {len(df)} rows  {df.t.iloc[0].strftime('%-I:%M %p %a')}–{df.t.iloc[-1].strftime('%-I:%M %p %a')}")
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out.drop_duplicates(subset=["t"], keep="last").sort_values("t").reset_index(drop=True)


_used_extra = 0


def meta_for(mmsi, name=""):
    global _used_extra
    if mmsi in KNOWN:
        m = dict(KNOWN[mmsi])
        if name and not m.get("name"):
            m["name"] = name
        return m
    color, cmap = MORE_COLORS[_used_extra % len(MORE_COLORS)]
    _used_extra += 1
    rec = dict(name=name or mmsi, color=color, cmap=cmap)
    KNOWN[mmsi] = rec
    if cmap not in CMAPS:
        CMAPS[cmap] = LinearSegmentedColormap.from_list(
            cmap,
            [(0.0, (1, 1, 1, 0)), (0.15, color + "33"), (0.55, color), (1.0, "#111111")],
        )
    return rec


def wind_from_helm(helm, end):
    sl = helm[helm.t <= end]
    if sl.empty:
        sl = helm
    last10 = sl[sl.t >= sl.t.iloc[-1] - pd.Timedelta(minutes=10)]
    last10 = last10.dropna(subset=["awd", "aws"])
    if last10.empty:
        last10 = sl.dropna(subset=["awd", "aws"]).tail(600)
    ang = np.radians(last10.awd.values)
    mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
    deg = (math.degrees(mean) + 360) % 360
    kn = float(np.median(last10.aws.values))
    gust = float(sl.aws.max()) if sl.aws.notna().any() else kn
    now = {
        "now_from_deg": deg,
        "now_kn": kn,
        "now_gust_kn": gust,
        "now_label": f"{deg:03.0f}° {kn:.0f} kn g{gust:.0f}",
    }
    # Keep the last-10-minute summary for "current" checks, but the chart
    # barb and primary wind fields are the report-window predominant wind.
    win = window_wind_stats(sl, end)
    if win is None:
        out = {
            "from_deg": deg,
            "kn": kn,
            "gust_kn": gust,
            "gust_stamp": None,
            "label": f"Wind {deg:03.0f}° {kn:.0f} kn",
        }
        out.update(now)
        return out
    out = dict(win)
    out.update(now)
    return out


def window_wind_stats(helm, end=None):
    """Predominant true wind and peak gust over the report window.

    Direction is the circular mean of 10-minute average AWD (true, because
    the boat is at anchor). Sustained speed is the mean of those 10-minute
    average AWS values. Peak gust is the maximum AWS in the window, with
    its time. Returns None if there is no usable wind in the window.
    """
    if helm is None or helm.empty:
        return None
    sl = helm.dropna(subset=["awd", "aws", "t"]).copy()
    if end is not None:
        sl = sl[sl.t <= end]
    if sl.empty:
        return None
    sl = sl.sort_values("t")
    bins = sl.t.dt.floor("10min")
    dirs, speeds = [], []
    for _, g in sl.groupby(bins, sort=True):
        if len(g) < 30:
            continue
        ang = np.radians(g.awd.values.astype(float))
        mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
        dirs.append((math.degrees(mean) + 360) % 360)
        speeds.append(float(g.aws.mean()))
    if dirs:
        ang = np.radians(np.array(dirs, dtype=float))
        mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
        from_deg = (math.degrees(mean) + 360) % 360
        sustained = float(np.mean(speeds))
        n_bins = len(dirs)
    else:
        ang = np.radians(sl.awd.values.astype(float))
        mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
        from_deg = (math.degrees(mean) + 360) % 360
        sustained = float(sl.aws.mean())
        n_bins = 0
    gust = float(sl.aws.max())
    gust_t = sl.loc[sl.aws.idxmax(), "t"]
    if hasattr(gust_t, "to_pydatetime"):
        gust_t = gust_t.to_pydatetime()
    gust_stamp = stamp_time(gust_t, end) if end is not None else fmt_clock(gust_t)
    label = f"Wind {from_deg:03.0f}° {sustained:.0f} kn · peak gust {gust:.0f} kn at {gust_stamp}"
    return {
        "from_deg": from_deg,
        "kn": sustained,
        "gust_kn": gust,
        "gust_stamp": gust_stamp,
        "gust_t_iso": pd.Timestamp(gust_t).isoformat(),
        "n_bins": n_bins,
        "label": label,
    }


def _barb_counts(speed_kn):
    """Standard 5-kt rounding for feathers only. The label uses measured values."""
    rounded = int(5 * round(max(float(speed_kn), 0.0) / 5.0))
    flags = rounded // 50
    rem = rounded % 50
    full = rem // 10
    half = 1 if rem % 10 >= 5 else 0
    return rounded, flags, full, half


def draw_wind_barb_symbol(ax, origin, from_deg, speed_kn, staff=1.0, color="#1a1a1a", lw=1.7, z=5):
    """WMO/NWS wind barb. The staff points toward the wind source (from)."""
    ox, oy = origin
    theta = math.radians(from_deg)
    ux, uy = math.sin(theta), math.cos(theta)  # toward the source
    # Left of the staff when looking toward the source (NH convention).
    lx, ly = -uy, ux
    rounded, n_flag, n_full, n_half = _barb_counts(speed_kn)
    if rounded < 3:
        ax.add_patch(Circle((ox, oy), 0.16 * staff, facecolor="none", edgecolor=color, lw=lw, zorder=z))
        return
    tip = staff
    butt = -0.12 * staff
    ax.plot([ox + butt * ux, ox + tip * ux], [oy + butt * uy, oy + tip * uy],
            color=color, lw=lw, solid_capstyle="round", zorder=z)
    ax.add_patch(Circle((ox, oy), 0.055 * staff, facecolor=color, edgecolor=color, lw=0, zorder=z + 0.1))
    # Feathers start at the tip and step back toward the station.
    step = 0.16 * staff
    pos = tip
    barb_len = 0.42 * staff
    # Barbs sit at ~120° from the staff, pointing slightly back toward the station.
    bx, by = (-0.35 * ux + 0.93 * lx) * barb_len, (-0.35 * uy + 0.93 * ly) * barb_len

    def staff_pt(s):
        return ox + s * ux, oy + s * uy

    for _ in range(n_flag):
        p1 = staff_pt(pos)
        p2 = staff_pt(pos - 1.05 * step)
        p3 = (p1[0] + bx, p1[1] + by)
        ax.fill([p1[0], p2[0], p3[0]], [p1[1], p2[1], p3[1]], color=color, zorder=z)
        pos -= 1.15 * step
    if n_flag and (n_full or n_half):
        pos -= 0.20 * step
    for _ in range(n_full):
        p = staff_pt(pos)
        ax.plot([p[0], p[0] + bx], [p[1], p[1] + by], color=color, lw=lw, solid_capstyle="round", zorder=z)
        pos -= step
    if n_half:
        # A lone half-barb is inset from the tip, not hanging off the end.
        if n_flag == 0 and n_full == 0:
            pos = tip - 0.55 * step
        p = staff_pt(pos)
        ax.plot([p[0], p[0] + 0.55 * bx], [p[1], p[1] + 0.55 * by],
                color=color, lw=lw, solid_capstyle="round", zorder=z)


def _inset_data_box(ax, fx, fy, iw, ih):
    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    xspan, yspan = xmax - xmin, ymax - ymin
    return (
        xmin + fx * xspan,
        ymin + fy * yspan,
        xmin + (fx + iw) * xspan,
        ymin + (fy + ih) * yspan,
    )


def arrival_is_recent(arrived_t, map_t):
    """True if the boat arrived fewer than two 4-hour report cycles ago."""
    if arrived_t is None or map_t is None:
        return False
    try:
        age_h = (pd.Timestamp(map_t) - pd.Timestamp(arrived_t)).total_seconds() / 3600.0
    except Exception:
        return False
    return age_h < REPORT_CYCLE_H * ARRIVAL_KEEP_CYCLES


def add_header_plaque(ax, lines):
    """Upper-left status box: clock, max observed distance, tracked boats."""
    heads = [ln for ln in (lines or []) if ln]
    if not heads:
        return None
    n = len(heads)
    iw = 0.465
    line_h = 0.0275
    pad = 0.016
    ih = pad + n * line_h
    fx, fy = 0.012, 1.0 - 0.012 - ih
    ins = ax.inset_axes([fx, fy, iw, ih], zorder=18)
    ins.set_xlim(0, 10)
    ins.set_ylim(0, n + 0.35)
    ins.set_xticks([])
    ins.set_yticks([])
    for sp in ins.spines.values():
        sp.set_color("#3a3224")
        sp.set_linewidth(0.6)
    ins.set_facecolor("#f7f1e4")
    y = n + 0.05
    for ln in heads:
        ins.text(0.22, y - 0.55, ln, fontsize=6.3, color="#2a2418", ha="left", va="center")
        y -= 1.0
    return _inset_data_box(ax, fx, fy, iw, ih)


def _panel_box_clear(b, reserved_boxes=None, land=None, circles=None, icons=None):
    for r in reserved_boxes or []:
        if r is not None and _overlaps(b, r, pad=16):
            return False
    for item in icons or []:
        ox, oy = item[0], item[1]
        pad = item[2] if len(item) > 2 else 28
        cx = min(max(ox, b[0]), b[2])
        cy = min(max(oy, b[1]), b[3])
        if math.hypot(ox - cx, oy - cy) < pad:
            return False
    for cx, cy, rad in circles or []:
        pts = [
            (b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3]),
            ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2),
        ]
        for px, py in pts:
            if math.hypot(px - cx, py - cy) < rad + 16:
                return False
    if land is not None:
        try:
            from shapely.geometry import box as SBox
            g = land["land"] if isinstance(land, dict) else land
            if g is not None and not g.is_empty and SBox(b[0], b[1], b[2], b[3]).intersects(g):
                return False
        except Exception:
            pass
    return True


def add_status_panel(ax, header_lines, rows, reserved_boxes=None, land=None, circles=None, icons=None, footnote_lines=None):
    """One box: status header, neighbor table (near to far), compact symbol key."""
    heads = [ln for ln in (header_lines or []) if ln]
    rows = list(rows or [])
    n_head = max(len(heads), 1)
    n = len(rows)
    iw = 0.515
    # Content height in data units, then ih follows so the inset aspect
    # keeps the row triangles from looking stretched.
    W = 22.0
    row_h, head_h, th_h = 1.20, 1.08, 1.10
    top_pad, mid_gap, bot_pad = 0.38, 0.22, 0.28
    leg_block = 3.15
    H = top_pad + n_head * head_h + mid_gap + th_h + max(n, 1) * row_h + mid_gap + leg_block + bot_pad
    ih = iw * (H / W)
    ih = min(max(ih, 0.18), 0.40)

    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    xspan, yspan = xmax - xmin, ymax - ymin

    # Prefer upper left (now open once stale arrival tracks are gone), then lower right.
    cands = [
        (0.012, 1.0 - 0.012 - ih),
        (1.0 - 0.012 - iw, 0.012),
        (0.012, 0.012),
        (1.0 - 0.012 - iw, 1.0 - 0.012 - ih),
        (0.012, 0.38),
        (0.48, 0.012),
        (0.30, 1.0 - 0.012 - ih),
    ]
    for fy in (1.0 - 0.012 - ih, 0.62, 0.48, 0.30, 0.012):
        for fx in (0.012, 0.18, 0.36, 0.50, 1.0 - 0.012 - iw):
            if 0.008 <= fx and fx + iw <= 0.992 and 0.008 <= fy and fy + ih <= 0.992:
                if (fx, fy) not in cands:
                    cands.append((fx, fy))

    def box(fx, fy):
        return (
            xmin + fx * xspan, ymin + fy * yspan,
            xmin + (fx + iw) * xspan, ymin + (fy + ih) * yspan,
        )

    chosen = None
    for fx, fy in cands:
        if fx < 0.006 or fy < 0.006 or fx + iw > 0.994 or fy + ih > 0.994:
            continue
        if _panel_box_clear(box(fx, fy), reserved_boxes, land, circles, icons):
            chosen = (fx, fy)
            break
    if chosen is None:
        chosen = (0.012, 1.0 - 0.012 - ih)
    fx, fy = chosen

    ins = ax.inset_axes([fx, fy, iw, ih], zorder=18)
    ins.set_xlim(0, W)
    ins.set_ylim(0, H)
    ins.set_xticks([])
    ins.set_yticks([])
    for sp in ins.spines.values():
        sp.set_color("#3a3224")
        sp.set_linewidth(0.6)
    ins.set_facecolor("#f7f1e4")

    y = H - top_pad
    for ln in heads:
        ins.text(0.40, y - 0.50 * head_h, ln, fontsize=6.3, color="#2a2418", ha="left", va="center")
        y -= head_h
    y -= mid_gap

    # Columns: blank triangle, Boat, Range (ft), Bearing (°), Note
    x_tri, x_boat, x_range, x_brg, x_note = 0.85, 1.70, 8.15, 9.05, 13.85
    has_rode = any(r.get("rode_txt") for r in rows)
    if has_rode:
        x_rode, x_note = 12.55, 15.85
    hy = y - 0.45 * th_h
    ins.text(x_boat, hy, "Boat", fontsize=5.8, fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.text(x_range, hy, "Range (ft)", fontsize=5.8, fontweight="bold", color="#3a3224", ha="right", va="center")
    ins.text(x_brg, hy, "Bearing (°)", fontsize=5.8, fontweight="bold", color="#3a3224", ha="left", va="center")
    if has_rode:
        ins.text(x_rode, hy, "Est. rode (ft)", fontsize=5.8, fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.text(x_note, hy, "Note", fontsize=5.8, fontweight="bold", color="#3a3224", ha="left", va="center")
    ins.plot([0.35, W - 0.35], [y - th_h + 0.08, y - th_h + 0.08], color="#3a3224", lw=0.5, solid_capstyle="butt")
    y -= th_h

    if not rows:
        ins.text(x_boat, y - 0.5 * row_h, "No nearby boats", fontsize=6.2, color="#4a4030", ha="left", va="center")
        y -= row_h

    for r in rows:
        cy = y - 0.50 * row_h
        if r.get("silent"):
            draw_triangle(ins, x_tri, cy, 0, 0.72, "none", edge="#555555", lw=1.4, hollow=True, z=3)
        else:
            draw_triangle(ins, x_tri, cy, 0, 0.72, r["color"], heading_line=False, z=3)
        ins.text(x_boat, cy, r["name"], fontsize=6.3, fontweight="bold", color="#2a2418", ha="left", va="center")
        ins.text(x_range, cy, f"{r['range_ft']:.0f}", fontsize=6.3, color="#2a2418", ha="right", va="center")
        ins.text(x_brg, cy, r["bearing_txt"], fontsize=6.3, color="#2a2418", ha="left", va="center")
        if has_rode and r.get("rode_txt"):
            ins.text(x_rode, cy, r["rode_txt"], fontsize=6.3, color="#2a2418", ha="left", va="center")
        if r.get("note"):
            ins.text(x_note, cy, r["note"], fontsize=5.7, color="#2a2418", ha="left", va="center")
        y -= row_h

    y -= mid_gap
    ins.plot([0.35, W - 0.35], [y + 0.12, y + 0.12], color="#c5bba8", lw=0.4, solid_capstyle="butt")
    y -= 0.15
    default_leg = [
        "X with oval = estimated anchor, 95% uncertainty.  Small plain X = known within 10 ft at 95%.",
        "Dashed circle = average swing.  Other anchors: 120 ft assumed scope until the swing is wide enough.",
        "AIS antenna offset unknown.",
    ]
    leg_lines = list(footnote_lines) if footnote_lines else default_leg
    for i, ln in enumerate(leg_lines):
        ins.text(0.40, y - 0.50 - 0.90 * i, ln, fontsize=4.6, color="#4a4030", ha="left", va="center")

    return _inset_data_box(ax, fx, fy, iw, ih), (fx, fy, iw, ih)


def add_wind_barb_badge(ax, wind, reserved_boxes=None, land=None, circles=None, icons=None):
    """Wind barb and gust text, placed in open water clear of tracks and boxes."""
    label = wind.get("label") or ""
    from_deg = wind.get("from_deg")
    kn = wind.get("kn")
    if from_deg is None or kn is None or not label:
        return None
    if " · " in label:
        line1, line2 = label.split(" · ", 1)
    else:
        line1, line2 = label, ""

    iw, ih = 0.250, 0.100
    xmin, xmax = ax.get_xlim()
    ymin, ymax = ax.get_ylim()
    xspan, yspan = xmax - xmin, ymax - ymin

    cands = [
        (0.58, 0.58), (0.55, 0.50), (0.62, 0.44), (0.48, 0.62),
        (0.36, 0.70), (0.50, 0.70), (0.02, 0.52), (0.02, 0.40),
        (0.22, 0.22), (0.46, 0.22), (0.70, 0.38), (0.14, 0.22),
        (0.58, 0.32), (0.40, 0.22),
    ]
    for fy in (0.72, 0.64, 0.56, 0.48, 0.40, 0.32, 0.22, 0.12):
        for fx in (0.02, 0.14, 0.26, 0.38, 0.50, 0.58, 0.66, 0.74):
            if (fx, fy) not in cands:
                cands.append((fx, fy))

    def box(fx, fy):
        return (
            xmin + fx * xspan, ymin + fy * yspan,
            xmin + (fx + iw) * xspan, ymin + (fy + ih) * yspan,
        )

    def ok(fx, fy):
        if fx < 0.008 or fy < 0.008 or fx + iw > 0.992 or fy + ih > 0.992:
            return False
        b = box(fx, fy)
        for r in reserved_boxes or []:
            if r is not None and _overlaps(b, r, pad=16):
                return False
        for item in icons or []:
            ox, oy = item[0], item[1]
            pad = item[2] if len(item) > 2 else 28
            cx = min(max(ox, b[0]), b[2])
            cy = min(max(oy, b[1]), b[3])
            if math.hypot(ox - cx, oy - cy) < pad:
                return False
        for cx, cy, rad in circles or []:
            pts = [
                (b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3]),
                ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2),
            ]
            for px, py in pts:
                if math.hypot(px - cx, py - cy) < rad + 18:
                    return False
        if land is not None:
            try:
                from shapely.geometry import box as SBox
                g = land["land"] if isinstance(land, dict) else land
                if g is not None and not g.is_empty and SBox(b[0], b[1], b[2], b[3]).intersects(g):
                    return False
            except Exception:
                pass
        return True

    chosen = next(((fx, fy) for fx, fy in cands if ok(fx, fy)), (0.58, 0.58))
    fx, fy = chosen
    ins = ax.inset_axes([fx, fy, iw, ih], zorder=18)
    xmax_i = 10.0
    ymax_i = xmax_i * (ih / iw)
    ins.set_xlim(0, xmax_i)
    ins.set_ylim(0, ymax_i)
    ins.set_xticks([])
    ins.set_yticks([])
    for sp in ins.spines.values():
        sp.set_color("#3a3224")
        sp.set_linewidth(0.6)
    ins.set_facecolor("#f7f1e4")
    # Keep the inset's data aspect equal to its display aspect so the barb
    # is undistorted, and draw the symbol on this axes (no nested inset).
    cx, cy = 1.15, ymax_i * 0.50
    draw_wind_barb_symbol(ins, (cx, cy), from_deg, kn, staff=0.78, color="#1a1a1a", lw=1.7, z=3)
    ins.text(2.35, cy + 0.28, line1, fontsize=6.5, fontweight="bold", color="#1a1a1a", ha="left", va="center")
    if line2:
        ins.text(2.35, cy - 0.28, line2, fontsize=6.5, fontweight="bold", color="#1a1a1a", ha="left", va="center")
    return box(fx, fy)



def load_ais_dims(path=None):
    p = Path(path or DIMS_PATH)
    if not p.exists():
        return {"vessels": {}, "not_in_signalk_at_poll": [], "updated_et": None}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {"vessels": {}, "not_in_signalk_at_poll": [], "updated_et": None}


def save_ais_dims(doc, path=None):
    p = Path(path or DIMS_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=2))
    return p


def dims_for_mmsi(cache, mmsi):
    if not cache:
        return None
    return (cache.get("vessels") or {}).get(str(mmsi))


def length_overall_m(length):
    if isinstance(length, dict):
        length = length.get("overall") or length.get("value")
    return length


def offsets_were_broadcast(from_bow_m, from_center_m=None, length_m=None, beam_m=None):
    """True only when AIS static data includes a real antenna reference point.

    fromBow=0 with no length, beam, or fromCenter is the AIS "not available"
    default (A=B=C=D missing or zero), not a bow-mounted antenna. Never guess.
    """
    if from_bow_m is None:
        return False
    try:
        fb = float(from_bow_m)
    except (TypeError, ValueError):
        return False
    length = length_overall_m(length_m)
    if fb == 0.0 and length is None and beam_m is None and from_center_m is None:
        return False
    return True


def dims_are_usable(v):
    if not v or v.get("broadcast") is False:
        return False
    fb = v.get("from_bow_m")
    if fb is None and v.get("from_bow_ft") is not None:
        fb = float(v["from_bow_ft"]) / FT
    if fb is None:
        return False
    fc = v.get("from_center_m")
    if fc is None and v.get("from_center_ft") is not None:
        fc = float(v["from_center_ft"]) / FT
    return offsets_were_broadcast(fb, fc, v.get("length_overall_m"), v.get("beam_m"))


def from_bow_center_ft(v):
    fb = v.get("from_bow_ft")
    fc = v.get("from_center_ft")
    if fb is None and v.get("from_bow_m") is not None:
        fb = float(v["from_bow_m"]) * FT
    if fc is None and v.get("from_center_m") is not None:
        fc = float(v["from_center_m"]) * FT
    return float(fb or 0.0), float(fc or 0.0)


def heading_series(sit, cx, cy):
    """Prefer broadcast heading; at anchor use rode bearing, not raw COG."""
    n = len(sit)
    if "heading_true_deg" in sit.columns:
        hdg = pd.to_numeric(sit["heading_true_deg"], errors="coerce")
    else:
        hdg = pd.Series(np.nan, index=sit.index)
    valid = hdg.notna() & (hdg >= 0) & (hdg < 360)
    source = np.full(n, "none", dtype=object)
    out = hdg.to_numpy(dtype=float, copy=True)
    source[valid.to_numpy()] = "broadcast"
    need = ~valid.to_numpy()
    if need.any() and cx is not None and cy is not None:
        x = sit.x.to_numpy(dtype=float)
        y = sit.y.to_numpy(dtype=float)
        rode = (np.degrees(np.arctan2(cx - x, cy - y)) + 360.0) % 360.0
        out[need] = rode[need]
        source[need] = "rode_bearing"
        need = np.zeros(n, dtype=bool)
    still = source == "none"
    if still.any() and "cog_true_deg" in sit.columns:
        cog = pd.to_numeric(sit["cog_true_deg"], errors="coerce").to_numpy()
        ok = np.isfinite(cog) & (cog >= 0) & (cog < 360) & still
        out[ok] = cog[ok]
        source[ok] = "cog"
    return out, source


def antenna_to_bow_xy(x, y, hdg_deg, from_bow_ft, from_center_ft):
    """Shift AIS antenna xy to the bow. fromCenter is starboard-positive."""
    th = np.radians(np.asarray(hdg_deg, dtype=float))
    s, c = np.sin(th), np.cos(th)
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    bx = x + from_bow_ft * s - from_center_ft * c
    by = y + from_bow_ft * c + from_center_ft * s
    return bx, by


def apply_bow_shift(sit, dims, cx=None, cy=None, n_iter=4):
    """Return a copy of sit with x,y shifted antenna→bow, plus shift metadata."""
    if sit is None or sit.empty or not dims_are_usable(dims):
        return sit, {"applied": False}
    fb, fc = from_bow_center_ft(dims)
    s = sit.copy()
    xa = s.x.to_numpy(dtype=float)
    ya = s.y.to_numpy(dtype=float)
    s["x_ant"] = xa
    s["y_ant"] = ya
    cxk, cyk = cx, cy
    if cxk is None or cyk is None:
        fit = I.kasa_circle(xa, ya) if len(s) >= 8 else None
        if fit:
            cxk, cyk = fit[0], fit[1]
        else:
            cxk, cyk = float(np.median(xa)), float(np.median(ya))
    hdg = src = bx = by = None
    for _ in range(max(1, n_iter)):
        hdg, src = heading_series(s, cxk, cyk)
        ok = np.isfinite(hdg)
        bx, by = xa.copy(), ya.copy()
        if ok.any():
            bx[ok], by[ok] = antenna_to_bow_xy(xa[ok], ya[ok], hdg[ok], fb, fc)
        fit = I.kasa_circle(bx[ok], by[ok]) if ok.sum() >= 8 else None
        if fit:
            cxk, cyk = fit[0], fit[1]
    s["x"] = bx
    s["y"] = by
    s["hdg_used_deg"] = hdg
    s["hdg_source"] = src
    counts = {}
    for v in src:
        counts[str(v)] = counts.get(str(v), 0) + 1
    primary = max(counts, key=counts.get) if counts else "none"
    info = {
        "applied": True,
        "from_bow_ft": round(float(fb), 2),
        "from_center_ft": round(float(fc), 2),
        "heading_sources": counts,
        "heading_source": primary,
        "n_shifted": int(np.isfinite(hdg).sum()) if hdg is not None else 0,
    }
    return s, info


def block_bootstrap_center_p95(t, x, y, cx0, cy0, block_min=BOOT_BLOCK_MIN, nboot=BOOT_N, seed=42, resample=None):
    """95th percentile of |Kasa center - (cx0,cy0)| under a block bootstrap.

    Accounts for serial correlation. Prefer 10–30 min blocks (default 20).
    For 1-s helm, pass resample='15s' so each block is not thousands of near-duplicates.
    """
    df = pd.DataFrame({
        "t": pd.to_datetime(list(t)),
        "x": np.asarray(x, dtype=float),
        "y": np.asarray(y, dtype=float),
    }).dropna()
    if resample:
        df = (
            df.sort_values("t")
            .set_index("t")
            .resample(resample)
            .median(numeric_only=True)
            .dropna()
            .reset_index()
        )
    if len(df) < 20:
        return None
    t0 = df.t.min()
    blocks = ((df.t - t0).dt.total_seconds() // (float(block_min) * 60.0)).astype(int).to_numpy()
    uniq = np.unique(blocks)
    idxs = [np.flatnonzero(blocks == b) for b in uniq]
    if len(idxs) < 6:
        return None
    xa, ya = df.x.to_numpy(), df.y.to_numpy()
    rng = np.random.default_rng(seed)
    rads, cxs, cys = [], [], []
    min_n = max(20, int(0.15 * len(df)))
    for _ in range(int(nboot)):
        pick = rng.choice(len(idxs), size=len(idxs), replace=True)
        sel = np.concatenate([idxs[j] for j in pick])
        if len(sel) < min_n:
            continue
        fit = I.kasa_circle(xa[sel], ya[sel])
        if not fit:
            continue
        cx, cy, _r = fit
        rads.append(math.hypot(cx - cx0, cy - cy0))
        cxs.append(cx)
        cys.append(cy)
    if len(rads) < 50:
        return None
    rads = np.asarray(rads)
    return {
        "p50_ft": float(np.percentile(rads, 50)),
        "p95_ft": float(np.percentile(rads, 95)),
        "p99_ft": float(np.percentile(rads, 99)),
        "n_blocks": int(len(uniq)),
        "n_boot": int(len(rads)),
        "block_min": float(block_min),
        "sigma_x_ft": float(np.std(cxs, ddof=1)),
        "sigma_y_ft": float(np.std(cys, ddof=1)),
    }


def combine_95(stat_95, sys_95):
    """Combine independent 95% radii in quadrature."""
    return math.hypot(float(stat_95 or 0.0), float(sys_95 or 0.0))



def _ais_log_col(df, *candidates):
    lower = {str(c).lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None



def ingest_dims_from_static_sidecar(cache, doc, now_et=None, path=None):
    """Merge latest-per-vessel offsets from the Pi ~/ais-log/static_dims.json sidecar.

    Logged usable offsets win over an older cache entry for the same vessel.
    Empty / not-broadcast records are ignored so a good cache is never replaced
    by an absent one. Never prints MMSIs.
    """
    cache = dict(cache or {})
    vessels = dict(cache.get("vessels") or {})
    if not doc or not isinstance(doc, dict):
        return cache
    src = doc.get("vessels") or {}
    if not isinstance(src, dict):
        return cache
    n = 0
    for mmsi, rec in src.items():
        if not isinstance(rec, dict):
            continue
        fb = rec.get("from_bow_m")
        fc = rec.get("from_center_m")
        length = rec.get("length_overall_m")
        beam = rec.get("beam_m")
        if not offsets_were_broadcast(fb, fc, length, beam):
            continue
        fb_f = float(fb)
        fc_f = float(fc or 0.0)
        length_f = None if length is None else float(length)
        beam_f = None if beam is None else float(beam)
        polled = rec.get("updated_utc") or (now_et.isoformat() if hasattr(now_et, "isoformat") else (str(now_et) if now_et else None))
        entry = {
            "name": (rec.get("name") or None),
            "mmsi": str(mmsi),
            "broadcast": True,
            "from_bow_m": fb_f,
            "from_center_m": None if fc is None else float(fc),
            "length_overall_m": length_f,
            "beam_m": beam_f,
            "a_m": rec.get("a_m") if rec.get("a_m") is not None else fb_f,
            "b_m": rec.get("b_m") if rec.get("b_m") is not None else (None if length_f is None else length_f - fb_f),
            "c_m": rec.get("c_m") if rec.get("c_m") is not None else (None if beam_f is None else beam_f / 2.0 + fc_f),
            "d_m": rec.get("d_m") if rec.get("d_m") is not None else (None if beam_f is None else beam_f - (beam_f / 2.0 + fc_f)),
            "from_bow_ft": rec.get("from_bow_ft") if rec.get("from_bow_ft") is not None else round(fb_f * FT, 2),
            "from_center_ft": rec.get("from_center_ft") if rec.get("from_center_ft") is not None else round(fc_f * FT, 2),
            "source": rec.get("source") or "Pi ~/ais-log/static_dims.json",
            "polled_et": polled,
            "logged_utc": rec.get("updated_utc"),
            "units": "meters; fromCenter is starboard-positive",
        }
        prev = vessels.get(str(mmsi))
        if prev and prev.get("broadcast") and prev.get("from_bow_m") == entry["from_bow_m"] and prev.get("from_center_m") == entry["from_center_m"] and prev.get("length_overall_m") == entry["length_overall_m"] and prev.get("beam_m") == entry["beam_m"]:
            # Same numbers: still record that the live log is the source.
            if "static_dims" not in str(prev.get("source") or ""):
                prev = dict(prev)
                prev["source"] = entry["source"]
                prev["logged_utc"] = entry["logged_utc"]
                vessels[str(mmsi)] = prev
                n += 1
            continue
        vessels[str(mmsi)] = entry
        n += 1
    if n:
        cache["vessels"] = vessels
        if now_et is not None and hasattr(now_et, "isoformat"):
            cache["updated_et"] = now_et.isoformat()
        save_ais_dims(cache, path)
        log(f"    cached antenna offsets from AIS static_dims log for {n} vessel(s)")
    return cache


def ingest_dims_from_ais_log(cache, df, now_et=None, path=None):
    """Cache A/B/C/D from AIS log columns when a new vessel appears.

    The Pi sk-ais-logger CSVs currently record length_ft and beam_ft only, not
    sensors.ais.fromBow / fromCenter. This still scans the log so a logger
    upgrade is picked up automatically. Length and beam alone are never treated
    as an antenna position. Never prints MMSIs.
    """
    cache = dict(cache or {})
    vessels = dict(cache.get("vessels") or {})
    if df is None or getattr(df, "empty", True):
        return cache
    if "mmsi" not in getattr(df, "columns", []):
        return cache
    c_fb = _ais_log_col(df, "from_bow_m", "fromBow", "from_bow", "a_m", "ais_from_bow_m")
    c_fb_ft = _ais_log_col(df, "from_bow_ft") if c_fb is None else None
    if c_fb is None and c_fb_ft is None:
        return cache
    c_fc = _ais_log_col(df, "from_center_m", "fromCenter", "from_center", "from_centerline_m")
    c_fc_ft = _ais_log_col(df, "from_center_ft")
    c_len = _ais_log_col(df, "length_overall_m", "length_m", "loa_m")
    c_len_ft = _ais_log_col(df, "length_ft")
    c_beam = _ais_log_col(df, "beam_m")
    c_beam_ft = _ais_log_col(df, "beam_ft")
    c_name = _ais_log_col(df, "name")
    added = 0
    for mmsi, g in df.groupby(df["mmsi"].astype(str)):
        if str(mmsi) in vessels:
            continue
        row = None
        series = g[c_fb] if c_fb is not None else g[c_fb_ft]
        good = series.notna() if hasattr(series, "notna") else None
        if good is None or not good.any():
            continue
        row = g.loc[good].iloc[-1]
        fb = row[c_fb] if c_fb is not None else (float(row[c_fb_ft]) / FT)
        fc = None
        if c_fc is not None and row.get(c_fc) == row.get(c_fc) and row.get(c_fc) is not None:
            fc = row[c_fc]
        elif c_fc_ft is not None and row.get(c_fc_ft) == row.get(c_fc_ft) and row.get(c_fc_ft) is not None:
            fc = float(row[c_fc_ft]) / FT
        length = row[c_len] if c_len is not None else None
        if length is None and c_len_ft is not None and row.get(c_len_ft) == row.get(c_len_ft) and row.get(c_len_ft) is not None:
            length = float(row[c_len_ft]) / FT
        beam = row[c_beam] if c_beam is not None else None
        if beam is None and c_beam_ft is not None and row.get(c_beam_ft) == row.get(c_beam_ft) and row.get(c_beam_ft) is not None:
            beam = float(row[c_beam_ft]) / FT
        name = (row[c_name] if c_name is not None else None) or None
        try:
            fb_f = float(fb)
        except (TypeError, ValueError):
            continue
        broadcast = offsets_were_broadcast(fb_f, fc, length, beam)
        polled = now_et.isoformat() if hasattr(now_et, "isoformat") else (str(now_et) if now_et else None)
        entry = {
            "name": None if name is None else str(name).strip(),
            "mmsi": str(mmsi),
            "broadcast": bool(broadcast),
            "from_bow_m": fb_f,
            "from_center_m": None if fc is None else float(fc),
            "length_overall_m": None if length is None else float(length),
            "beam_m": None if beam is None else float(beam),
            "source": "Pi ~/ais-log static columns (fromBow/fromCenter or A/B/C/D)",
            "polled_et": polled,
            "units": "meters; fromCenter is starboard-positive",
        }
        if broadcast:
            fc_f = float(fc or 0.0)
            length_f = None if length is None else float(length)
            beam_f = None if beam is None else float(beam)
            entry["a_m"] = fb_f
            entry["b_m"] = None if length_f is None else length_f - fb_f
            entry["c_m"] = None if beam_f is None else beam_f / 2.0 + fc_f
            entry["d_m"] = None if beam_f is None else beam_f - (beam_f / 2.0 + fc_f)
            entry["from_bow_ft"] = round(fb_f * FT, 2)
            entry["from_center_ft"] = round(fc_f * FT, 2)
        vessels[str(mmsi)] = entry
        added += 1
    if added:
        cache["vessels"] = vessels
        if now_et is not None and hasattr(now_et, "isoformat"):
            cache["updated_et"] = now_et.isoformat()
        save_ais_dims(cache, path)
        log(f"    cached antenna offsets from AIS log columns for {added} vessel(s)")
    return cache


def poll_missing_ais_dims(cache, mmsis, now_et):
    """Read Signal K once for MMSIs not yet in the permanent cache.

    Absence from the live tree is recorded under not_in_signalk_at_poll only;
    it is not cached as a final 'no dims' result.
    """
    cache = dict(cache or {})
    vessels = dict(cache.get("vessels") or {})
    want = [str(m) for m in mmsis if str(m) not in vessels]
    if not want:
        return cache, []
    sk_py = (
        "import json,urllib.request\n"
        "url='http://localhost:3000/signalk/v1/api/vessels'\n"
        "data=json.load(urllib.request.urlopen(url, timeout=25))\n"
        "out=[]\n"
        "for key,v in (data or {}).items():\n"
        "    ev=(v or {}).get('mmsi') or {}\n"
        "    mmsi=ev.get('value') if isinstance(ev, dict) else ev\n"
        "    if mmsi is None:\n"
        "        mmsi=str(key).split(':')[-1] if 'mmsi' in str(key).lower() or str(key).startswith('urn:mrn:imo:mmsi:') else None\n"
        "    if isinstance(mmsi, dict):\n"
        "        mmsi=mmsi.get('value')\n"
        "    name=None\n"
        "    nm=(v or {}).get('name')\n"
        "    if isinstance(nm, dict):\n"
        "        name=nm.get('value')\n"
        "    else:\n"
        "        name=nm\n"
        "    def val(path):\n"
        "        cur=v\n"
        "        for p in path.split('.'):\n"
        "            if not isinstance(cur, dict): return None\n"
        "            cur=cur.get(p)\n"
        "        if isinstance(cur, dict) and 'value' in cur: return cur.get('value')\n"
        "        return cur\n"
        "    out.append({\n"
        "        'key': key,\n"
        "        'mmsi': None if mmsi is None else str(mmsi),\n"
        "        'name': name,\n"
        "        'from_bow_m': val('sensors.ais.fromBow'),\n"
        "        'from_center_m': val('sensors.ais.fromCenter'),\n"
        "        'length_overall_m': val('design.length.overall') or val('design.length'),\n"
        "        'beam_m': val('design.beam'),\n"
        "    })\n"
        "print(json.dumps(out))\n"
    )
    log(f"  polling Signal K for {len(want)} uncached vessel(s) (ids not printed)")
    code, out, err = _ssh_run(["python3", "-"], timeout_s=75, stdin=sk_py)
    if code != 0 or not out:
        log(f"    Signal K poll failed (rc={code} {(err or b'' if isinstance(err, (bytes, bytearray)) else str(err))[:160]})")
        return cache, []
    raw = out.decode("utf-8", "replace") if isinstance(out, (bytes, bytearray)) else out
    try:
        rows = json.loads(raw)
    except Exception as exc:
        log(f"    Signal K poll parse failed ({exc})")
        return cache, []
    by_mmsi = {}
    for row in rows:
        m = row.get("mmsi")
        if m:
            by_mmsi[str(m)] = row
    added = []
    pending = list(cache.get("not_in_signalk_at_poll") or [])
    pending_set = {str(p.get("mmsi")) for p in pending if p.get("mmsi")}
    for m in want:
        row = by_mmsi.get(m)
        if not row:
            if m not in pending_set:
                pending.append({
                    "mmsi": m,
                    "note": f"Not present in the live Signal K vessels tree at {now_et.isoformat()}. Not cached as a final result.",
                })
                pending_set.add(m)
            continue
        fb = row.get("from_bow_m")
        fc = row.get("from_center_m")
        length = row.get("length_overall_m")
        if isinstance(length, dict):
            length = length.get("overall") or length.get("value")
        beam = row.get("beam_m")
        if isinstance(beam, dict):
            beam = beam.get("value") if "value" in beam else beam
        broadcast = offsets_were_broadcast(fb, fc, length, beam)
        entry = {
            "name": row.get("name"),
            "mmsi": m,
            "broadcast": bool(broadcast),
            "from_bow_m": fb,
            "from_center_m": fc,
            "length_overall_m": length,
            "beam_m": beam,
            "source": "signalk /signalk/v1/api/vessels sensors.ais.fromBow, fromCenter, design.length, design.beam",
            "polled_et": now_et.isoformat(),
            "units": "Signal K values in meters; fromCenter is starboard-positive",
        }
        if not broadcast and fb is not None:
            entry["note"] = (
                "Signal K reported fromBow but no usable antenna reference "
                "(fromBow=0 with no length, beam, or fromCenter is treated as "
                "AIS dimensions not available, not a bow antenna)."
            )
        if broadcast:
            fb_f = float(fb)
            fc_f = float(fc or 0.0)
            length_f = float(length) if length is not None else None
            beam_f = float(beam) if beam is not None else None
            entry["a_m"] = fb_f
            entry["b_m"] = (None if length_f is None else length_f - fb_f)
            entry["c_m"] = (None if beam_f is None else beam_f / 2.0 + fc_f)
            entry["d_m"] = (None if beam_f is None else beam_f - (beam_f / 2.0 + fc_f))
            entry["from_bow_ft"] = round(fb_f * FT, 2)
            entry["from_center_ft"] = round(fc_f * FT, 2)
        vessels[m] = entry
        added.append(m)
        pending = [p for p in pending if str(p.get("mmsi")) != m]
    cache["vessels"] = vessels
    cache["not_in_signalk_at_poll"] = pending
    cache["updated_et"] = now_et.isoformat()
    if "note" not in cache:
        cache["note"] = (
            "Broadcast AIS antenna reference point, cached permanently per MMSI. "
            "storm_charts.py uses this file and only polls Signal K for MMSIs not yet cached."
        )
    save_ais_dims(cache)
    log(f"    cached dims for {len(added)} MMSI(s); still missing {len(pending)}")
    return cache, added


def uncertainty_from_fit(n, arc_deg, std_cross, rms, method):
    """Along-wind, cross-wind uncertainty in feet (approx 95% half-widths).

    For an accepted circle fit, do not use the track's cross-wind standard
    deviation: that is the rode, not the error. Use residual RMS with a
    floor for unmodeled GPS/AIS noise (the AIS report is the antenna, not
    the bow). Fallback (narrow-arc) estimates stay conservative.
    """
    arc_f = min(max(arc_deg, 0.0) / 120.0, 1.0)
    n_f = min(max(n, 1) / 120.0, 1.0)
    if method.startswith("least_squares"):
        sigma = max(8.0, float(rms) if rms is not None else 8.0)  # 1-sigma
        up = cr = 2.0 * sigma  # ~95%
    else:
        up = 28.0 + 62.0 * (1 - 0.62 * arc_f) * (1 - 0.42 * n_f)
        cr = max(14.0, (2.0 * std_cross + 18.0) * (1 - 0.28 * n_f))
    return round(float(up), 1), round(float(cr), 1)


def fit_anchor(sit, name, mmsi, wind_from, now_et, prev, dims=None):
    dims_info = {"applied": False}
    if dims_are_usable(dims):
        sit, dims_info = apply_bow_shift(sit, dims)
    x, y = sit.x.values.astype(float), sit.y.values.astype(float)
    mx, my = float(np.median(x)), float(np.median(y))
    n = len(sit)
    t0, t1 = sit.t.iloc[0], sit.t.iloc[-1]
    up_u = np.array([np.sin(np.radians(wind_from)), np.cos(np.radians(wind_from))])
    cross_u = np.array([-up_u[1], up_u[0]])
    std_cross = I.axis_std(x, y, cross_u)
    fit = I.kasa_circle(x, y) if n >= 8 else None
    method = "fallback_median_upwind_scope"
    notes = ""
    cx = cy = r = rms = None
    if fit:
        cx, cy, r = fit
        up_comp = (cx - mx) * up_u[0] + (cy - my) * up_u[1]
        dist = np.hypot(x - cx, y - cy)
        rms = float(np.sqrt(np.mean((dist - r) ** 2)))
        if up_comp > 20 and 70 <= r <= 250 and rms < 20 and n >= 40:
            method = "least_squares_circle_upwind_constrained"
            notes = "Circle fit accepted (center upwind, rode in a plausible range)."
        else:
            cx = cy = r = None
    if cx is None:
        cx = mx + SCOPE_ASSUMED_FT * up_u[0]
        cy = my + SCOPE_ASSUMED_FT * up_u[1]
        ri = np.hypot(x - cx, y - cy)
        rms = float(np.sqrt(np.mean((ri - SCOPE_ASSUMED_FT) ** 2)))
        notes = (
            f"Swing arc too narrow for a stable circle fit. "
            f"Anchor is the median AIS position shifted {SCOPE_ASSUMED_FT:.0f} ft upwind "
            f"({wind_from:03.0f}°), using {SCOPE_ASSUMED_FT:.0f} ft because that is close to "
            f"Boat dashboard's observed 119 ft median in the same anchorage. Other boats' rode is "
            f"not known, so uncertainty is larger."
        )
    dist_c = np.hypot(x - cx, y - cy)
    radius_mean = float(np.mean(dist_c))
    radius_fit = float(r) if method.startswith("least_squares") and r is not None else None
    arc = I.arc_width_deg(x, y, cx, cy)
    up, cr = uncertainty_from_fit(n, arc, std_cross, rms or 0.0, method)
    unc_components = None
    if method.startswith("least_squares"):
        boot = block_bootstrap_center_p95(sit.t, x, y, cx, cy, block_min=BOOT_BLOCK_MIN)
        if dims_info.get("applied"):
            off_sys = AIS_HEADING_PROXY_SYS_95_FT if dims_info.get("heading_source") != "broadcast" else AIS_DIMS_SYS_95_FT
            off_label = ("bow shift via rode-bearing heading proxy" if dims_info.get("heading_source") != "broadcast"
                         else "broadcast A/B/C/D bow shift")
        else:
            off_sys = AIS_UNKNOWN_ANTENNA_SYS_95_FT
            off_label = "AIS antenna offset unknown (antenna, not bow)"
        if boot:
            stat95 = boot["p95_ft"]
            tot = math.hypot(stat95, off_sys)
            up = cr = round(float(tot), 1)
            unc_components = {
                "statistical_block_bootstrap_95_ft": round(stat95, 2),
                "bootstrap": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in boot.items()},
                "offset_systematic_95_ft": off_sys,
                "offset_systematic_label": off_label,
                "total_95_ft": up,
                "method": "quadrature of block-bootstrap p95 and systematic 95% terms",
            }
    frozen = False
    if prev and prev.get("uncertainty_frozen"):
        prev_u = prev.get("uncertainty_ft") or {}
        if prev_u.get("upwind") and prev_u.get("crosswind"):
            up, cr = float(prev_u["upwind"]), float(prev_u["crosswind"])
            frozen = True
    lat = AM_LAT + np.degrees(cy / FT / R_EARTH)
    lon = AM_LON + np.degrees(cx / FT / R_EARTH / np.cos(np.radians(AM_LAT)))
    hist = list(prev.get("uncertainty_history") or []) if prev else []
    if not frozen:
        hist.append({
            "as_of_et": now_et.isoformat(),
            "n_fixes": int(n),
            "arc_width_deg": round(float(arc), 1),
            "upwind": up,
            "crosswind": cr,
        })
    rec = {
        "name": name,
        "mmsi": mmsi,
        "n_fixes": int(n),
        "time_span_et": {"start": t0.isoformat(), "end": t1.isoformat()},
        "method": method,
        "lat": round(float(lat), 7),
        "lon": round(float(lon), 7),
        "x_ft": round(float(cx), 2),
        "y_ft": round(float(cy), 2),
        "scope_assumed_ft": None if method.startswith("least_squares") else SCOPE_ASSUMED_FT,
        "residual_rms_ft": round(float(rms or 0.0), 2),
        "radius_mean_ft": round(radius_mean, 2),
        "radius_fit_ft": None if radius_fit is None else round(radius_fit, 2),
        "arc_width_deg": round(float(arc), 1),
        "uncertainty_ft": {"upwind": up, "crosswind": cr, "major_axis_deg": round(float(wind_from), 1),
                           "approx_95_ft": max(up, cr)},
        "uncertainty_frozen": frozen,
        "uncertainty_history": hist,
        "antenna_offset": (
            "applied: fromBow={from_bow_ft:.1f} ft, fromCenter={from_center_ft:.1f} ft, heading={heading_source}".format(**dims_info)
            if dims_info.get("applied")
            else "unknown; estimate is to the reported AIS position, not the bow"
        ),
        "position_frame": "bow" if dims_info.get("applied") else "antenna",
        "ais_dims": ({k: dims_info[k] for k in ("from_bow_ft", "from_center_ft", "heading_source", "heading_sources", "n_shifted")}
                     if dims_info.get("applied") else None),
        "uncertainty_components": unc_components,
        "notes": notes,
    }
    if prev:
        rec["previous"] = {
            "x_ft": prev.get("x_ft"),
            "y_ft": prev.get("y_ft"),
            "as_of_et": (prev.get("time_span_et") or {}).get("end") or prev.get("last_seen_et"),
        }
    return rec



def fit_our_swing_anchor(helm_all, end=None):
    """Least-squares circle on Boat dashboard's bow/roller track since the drop.

    Applies the antenna-to-bow offset already present in x_r, y_r.
    Outliers beyond 140 ft from a first-pass center (yaw/GPS spikes) are
    dropped, then the circle is refit. The drawn radius is the mean
    measured inlier distance to that center. Uncertainty is the residual
    RMS, not a bootstrap on N (which would be overconfident).
    """
    sl = helm_all.dropna(subset=["lat", "lon", "hdg"]).copy()
    if end is not None:
        sl = sl[sl.t <= end]
    sl = sl[sl.t >= BOAT_ARRIVED]
    if len(sl) < 80:
        return None
    x, y = sl.x_r.values.astype(float), sl.y_r.values.astype(float)

    def _kasa(xx, yy):
        return I.kasa_circle(xx, yy)

    fit = _kasa(x, y)
    if not fit:
        return None
    cx, cy, r = fit
    for _ in range(8):
        d = np.hypot(x - cx, y - cy)
        rms = float(np.sqrt(np.mean((d - r) ** 2)))
        keep = (np.abs(d - r) <= 3.0 * max(rms, 3.0)) & (d <= 140.0)
        if keep.sum() < 80:
            break
        nxt = _kasa(x[keep], y[keep])
        if not nxt:
            break
        cx, cy, r = nxt
    d = np.hypot(x - cx, y - cy)
    inlier = d <= 140.0
    di = d[inlier]
    rms_all = float(np.sqrt(np.mean((d - r) ** 2)))
    rms_in = float(np.sqrt(np.mean((di - r) ** 2))) if inlier.any() else rms_all
    p95 = float(np.percentile(di, 95)) if inlier.any() else float(np.percentile(d, 95))
    p99 = float(np.percentile(di, 99)) if inlier.any() else float(np.percentile(d, 99))
    mean_d = float(np.mean(di)) if inlier.any() else float(np.mean(d))
    d_all = np.hypot(x - cx, y - cy)
    far = d_all >= 40.0  # ignore near-center (drop) points that wrap the compass
    arc = I.arc_width_deg(x[far], y[far], cx, cy) if far.sum() >= 20 else I.arc_width_deg(x, y, cx, cy)
    # Center uncertainty (not track scatter): block bootstrap of the same
    # constant-radius fit on 15-s medians, 20-min blocks, which keeps the
    # serial correlation and the two-lay (E vs S wind) arc geometry. Combined
    # in quadrature with the antenna-to-roller offset systematic.
    sl_in = sl[inlier]
    sens = {}
    boot_main = None
    for bm in (10.0, 15.0, 20.0, 30.0):
        b = block_bootstrap_center_p95(sl_in.t, x[inlier], y[inlier], cx, cy, block_min=bm, resample="15s")
        if b:
            sens[f"{bm:.0f}min"] = round(b["p95_ft"], 2)
            if bm == BOOT_BLOCK_MIN:
                boot_main = b
    if boot_main:
        stat95 = boot_main["p95_ft"]
        sigma95 = math.hypot(stat95, OUR_ROLLER_SYS_95_FT)
    else:
        stat95 = None
        sigma95 = 2.0 * max(7.5, rms_in)  # old conservative fallback
    sigma = sigma95 / 2.0
    # Wind-dependent radius (diagnostic only; center is not moved for it)
    wind_diag = None
    if "aws" in sl.columns:
        aws = pd.to_numeric(sl["aws"], errors="coerce").to_numpy()[inlier]
        ok = np.isfinite(aws)
        if ok.sum() > 100:
            A = np.c_[np.ones(ok.sum()), aws[ok]]
            coef, *_ = np.linalg.lstsq(A, di[ok], rcond=None)
            pred = A @ coef
            wind_diag = {
                "r0_ft": round(float(coef[0]), 2),
                "k_ft_per_kn": round(float(coef[1]), 3),
                "corr_r_aws": round(float(np.corrcoef(aws[ok], di[ok])[0, 1]), 3),
                "residual_rms_after_wind_ft": round(float(np.sqrt(np.mean((di[ok] - pred) ** 2))), 2),
            }
    lat = AM_LAT + np.degrees(cy / FT / R_EARTH)
    lon = AM_LON + np.degrees(cx / FT / R_EARTH / np.cos(np.radians(AM_LAT)))
    brg = float((math.degrees(math.atan2(cx, cy)) + 360) % 360)
    rec = {
        "name": "Boat dashboard",
        "method": "least_squares_circle_inlier_bow",
        "x_ft": float(cx),
        "y_ft": float(cy),
        "lat": round(float(lat), 7),
        "lon": round(float(lon), 7),
        "offset_from_grid_ft": round(float(math.hypot(cx, cy)), 2),
        "offset_from_grid_brg_deg": round(brg, 1),
        "radius_fit_ft": round(float(r), 2),
        "radius_mean_ft": round(mean_d, 2),
        "radius_envelope_ft": round(p95, 2),
        "radius_p99_ft": round(p99, 2),
        "residual_rms_ft": round(rms_in, 2),
        "residual_rms_all_ft": round(rms_all, 2),
        "n_fixes": int(len(sl)),
        "n_inliers": int(inlier.sum()),
        "arc_width_deg": round(float(arc), 1),
        "median_ft": round(float(np.median(di)), 2) if inlier.any() else None,
        "uncertainty_ft": {
            "upwind": round(sigma95, 1),
            "crosswind": round(sigma95, 1),
            "major_axis_deg": 0.0,
            "one_sigma_ft": round(sigma, 1),
            "approx_95_ft": round(sigma95, 1),
        },
        "uncertainty_components": {
            "statistical_block_bootstrap_95_ft": None if stat95 is None else round(stat95, 2),
            "block_min": BOOT_BLOCK_MIN,
            "bootstrap_sensitivity_95_ft": sens,
            "bootstrap_sigma_x_ft": None if not boot_main else round(boot_main["sigma_x_ft"], 2),
            "bootstrap_sigma_y_ft": None if not boot_main else round(boot_main["sigma_y_ft"], 2),
            "roller_offset_systematic_95_ft": OUR_ROLLER_SYS_95_FT,
            "total_95_ft": round(sigma95, 2),
            "old_method_95_ft": round(2.0 * max(7.5, rms_in), 1),
            "old_method": "2 x max(7.5 ft floor, residual RMS) — treated track scatter as center error",
        },
        "wind_radius_diagnostic": wind_diag,
        "notes": (
            f"Circle fit on bow/roller positions (antenna offset applied) since "
            f"the {BOAT_ARRIVED.strftime('%-I:%M %p %a')} drop. Inliers within 140 ft; "
            f"drawn radius is the mean measured distance ({mean_d:.1f} ft); "
            f"LSQ radius {r:.1f} ft. Residual {rms_in:.1f} ft RMS. "
            f"95% center uncertainty {sigma95:.1f} ft "
            f"(20-min block bootstrap"
            + (f" {stat95:.1f} ft" if stat95 is not None else "")
            + f" plus ±{OUR_ROLLER_SYS_95_FT:.0f} ft roller-offset error)."
        ),
    }
    return rec


def downwind_component(dx, dy, wind_from):
    going = (wind_from + 180) % 360
    u = np.array([np.sin(np.radians(going)), np.cos(np.radians(going))])
    return float(dx * u[0] + dy * u[1])


def median_bins_30(sit):
    if sit.empty:
        return sit
    s = sit.sort_values("t").copy()
    s["bin"] = s.t.dt.floor("30min")
    return s.groupby("bin", as_index=False).agg(t=("t", "median"), x=("x", "median"), y=("y", "median"), n=("x", "size"))


def drag_flag(sit, rec, wind_from):
    """Return a Shifted flag only on a real trigger. No made-up boats."""
    if sit is None or sit.empty or len(sit) < 8 or rec is None:
        return None
    bins = median_bins_30(sit)
    reasons = []
    shift_ft = 0.0
    shift_brg = None
    if len(bins) >= 2:
        dx = float(bins.x.iloc[-1] - bins.x.iloc[0])
        dy = float(bins.y.iloc[-1] - bins.y.iloc[0])
        dw = downwind_component(dx, dy, wind_from)
        dist = math.hypot(dx, dy)
        if dw > 100 and dist > 80:
            shift_ft = dist
            shift_brg = (math.degrees(math.atan2(dx, dy)) + 360) % 360
            reasons.append("30-min median crept downwind")
    cx, cy = rec["x_ft"], rec["y_ft"]
    rad = rec.get("scope_assumed_ft") or rec.get("radius_ft") or SCOPE_ASSUMED_FT
    recent = sit[sit.t >= sit.t.iloc[-1] - pd.Timedelta(minutes=30)]
    if not recent.empty:
        d = np.hypot(recent.x.values - cx, recent.y.values - cy)
        margin = max(40.0, 0.25 * rad)
        mx, my = float(np.median(recent.x)), float(np.median(recent.y))
        extra = float(np.hypot(mx - cx, my - cy) - rad)
        if float(np.median(d)) > rad + margin and float((d > rad + margin).mean()) > 0.6 and extra > 80:
            reasons.append("recent fixes outside swing radius")
            if shift_brg is None:
                shift_ft = extra
                shift_brg = (math.degrees(math.atan2(mx - cx, my - cy)) + 360) % 360
    prev = rec.get("previous") or {}
    if prev.get("x_ft") is not None and prev.get("y_ft") is not None:
        dx = rec["x_ft"] - float(prev["x_ft"])
        dy = rec["y_ft"] - float(prev["y_ft"])
        dw = downwind_component(dx, dy, wind_from)
        if dw > 80:
            reasons.append("inferred anchor slid downwind since last report")
            if shift_brg is None:
                shift_ft = math.hypot(dx, dy)
                shift_brg = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    if not reasons:
        return None
    brg = float(shift_brg if shift_brg is not None else (wind_from + 180) % 360)
    return {"label": f"Shifted {max(shift_ft, 0):.0f} ft {dir_label(brg)}", "ft": round(shift_ft, 1), "bearing_deg": round(brg, 1), "reasons": reasons}



def sit_cluster(sit, max_gap_hours=3.0, core_hours=2.0, max_from_core_ft=250.0):
    """Last coherent hook stay, so a reset or a second sit does not inflate the oval.

    Stays are split on long time gaps. Earlier points of the same stay are kept
    only if they still lie near the last two hours of sitting, which is wide
    enough for a normal swing and tight enough to drop a prior hook.
    """
    if sit is None or sit.empty:
        return sit
    s = sit.sort_values("t")
    start = 0
    for i in range(1, len(s)):
        gap_h = (s.t.iloc[i] - s.t.iloc[i - 1]).total_seconds() / 3600.0
        jump = math.hypot(float(s.x.iloc[i] - s.x.iloc[i - 1]), float(s.y.iloc[i] - s.y.iloc[i - 1]))
        # Class B at hook can sit quiet for many hours; only split if they
        # also reappeared somewhere else, or vanished for more than a day.
        if (gap_h > max_gap_hours and jump > max_from_core_ft) or gap_h > 24:
            start = i
    s = s.iloc[start:]
    if len(s) < 8:
        return s
    t1 = s.t.iloc[-1]
    core = s[s.t >= t1 - pd.Timedelta(hours=core_hours)]
    if len(core) < 6:
        core = s.tail(max(8, min(20, len(s))))
    mx, my = float(core.x.median()), float(core.y.median())
    d = np.hypot(s.x.values.astype(float) - mx, s.y.values.astype(float) - my)
    out = s[d <= max_from_core_ft]
    return out if len(out) >= 4 else s


def last_steady_sit(sit):
    """Last hook position, skipping the weigh-anchor crawl (sog still <= 1.5)."""
    if sit is None or sit.empty:
        return None
    steady = sit[sit.sog_kn.fillna(99) <= 0.6]
    return (steady if not steady.empty else sit).iloc[-1]


def classify_status(g, end):
    """present / left / silent, relative to this anchorage (the Aqua Map pin).

    Leaving: after the last sit within 0.5 nm, a later fix is underway (sog > 1.5)
    or the range to the pin has opened beyond 0.5 nm (including boats that
    re-anchored somewhere else). Silent: last evidence is still sitting within
    0.5 nm of the pin, and that fix is more than 30 min before window end.
    """
    if g is None or g.empty:
        return {"status": "other", "at": end, "last": None, "last_sit": None, "age_min": 0.0}
    g = g.sort_values("t")
    last = g.iloc[-1]
    near = g[g.pin_nm <= RANGE_NM]
    sit = near[near.sog_kn.fillna(99) <= SIT_SOG]
    if sit.empty:
        age_min = (end - last.t).total_seconds() / 60.0
        return {"status": "other", "at": last.t, "last": last, "last_sit": None, "age_min": age_min}
    last_sit = sit.iloc[-1]
    after = g[g.t > last_sit.t]
    for _, r in after.iterrows():
        sog = float(r.sog_kn) if pd.notna(r.sog_kn) else 0.0
        pin = float(r.pin_nm) if pd.notna(r.pin_nm) else 0.0
        if sog > SIT_SOG or pin > RANGE_NM:
            age_min = (end - r.t).total_seconds() / 60.0
            return {"status": "left", "at": r.t, "last": r, "last_sit": last_sit, "age_min": age_min}
    age_min = (end - last_sit.t).total_seconds() / 60.0
    if age_min > SILENT_MIN:
        return {"status": "silent", "at": last_sit.t, "last": last_sit, "last_sit": last_sit, "age_min": age_min}
    return {"status": "present", "at": last_sit.t, "last": last_sit, "last_sit": last_sit, "age_min": age_min}



def smooth_track(x, y, t=None, interval_s=12.0):
    """Resample to ~12 s, rolling median, light average/spline. Keep true endpoints."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 4:
        return x, y
    x0, y0, x1, y1 = float(x[0]), float(y[0]), float(x[-1]), float(y[-1])
    try:
        if t is not None:
            df = pd.DataFrame({"t": pd.to_datetime(t), "x": x, "y": y}).dropna().sort_values("t")
            df = df.drop_duplicates(subset=["t"], keep="last").set_index("t")
            if len(df) >= 4:
                rule = f"{int(round(interval_s))}s"
                rs = df.resample(rule).median().interpolate(method="time", limit=12)
                rs = rs.dropna()
                win = 5 if len(rs) >= 5 else max(3, len(rs))
                if len(rs) >= 3:
                    rs["x"] = rs["x"].rolling(win, center=True, min_periods=1).median()
                    rs["y"] = rs["y"].rolling(win, center=True, min_periods=1).median()
                    rs["x"] = rs["x"].rolling(3, center=True, min_periods=1).mean()
                    rs["y"] = rs["y"].rolling(3, center=True, min_periods=1).mean()
                x, y = rs["x"].values.astype(float), rs["y"].values.astype(float)
    except Exception:
        pass
    if x.size >= 8:
        try:
            from scipy.interpolate import make_interp_spline
            d = np.hypot(np.diff(x, prepend=x[0]), np.diff(y, prepend=y[0]))
            s = np.cumsum(d)
            if s[-1] > 1.0:
                s = s / s[-1]
                _, ui = np.unique(s, return_index=True)
                su, xu, yu = s[ui], x[ui], y[ui]
                if len(su) >= 8:
                    nnew = int(min(500, max(len(su), s[-1] * d.sum() / 10.0 if False else max(80, len(su) * 2))))
                    # ~10 ft spacing based on path length
                    path_len = float(np.sum(np.hypot(np.diff(xu), np.diff(yu))))
                    nnew = int(np.clip(path_len / 10.0, 80, 500))
                    ss = np.linspace(0, 1, nnew)
                    k = 3 if len(su) > 8 else 2
                    x = make_interp_spline(su, xu, k=k)(ss)
                    y = make_interp_spline(su, yu, k=k)(ss)
        except Exception:
            pass
    if x.size:
        x = x.copy()
        y = y.copy()
        x[0], y[0] = x0, y0
        x[-1], y[-1] = x1, y1
    return x, y


def find_arrival(hist, mmsi):
    """Inbound track to this anchorage and first-sit time. None if unknown."""
    g = hist[hist.mmsi == mmsi].sort_values("t")
    if g.empty:
        return None
    sit = g[(g.pin_nm <= RANGE_NM) & (g.sog_kn.fillna(99) <= SIT_SOG)]
    if sit.empty:
        return None
    first_sit = sit.iloc[0]
    pre = g[g.t <= first_sit.t]
    if pre.empty:
        return None
    idx = len(pre) - 1
    a0 = idx
    for i in range(idx, -1, -1):
        if i < idx:
            gap = (pre.t.iloc[i + 1] - pre.t.iloc[i]).total_seconds()
            if gap > 90 * 60:
                break
        a0 = i
        if pre.pin_nm.iloc[i] > 2.5:
            break
    seg = pre.iloc[a0 : idx + 1]
    saw_inbound = bool((seg.sog_kn.fillna(0) > SIT_SOG).any() or (seg.pin_nm.iloc[0] > 0.2 and seg.pin_nm.iloc[-1] < 0.15))
    already_there = float(seg.pin_nm.iloc[0]) <= 0.2 and float(seg.sog_kn.iloc[0] or 0) <= SIT_SOG
    if already_there and not saw_inbound:
        return None
    xs, ys = smooth_track(seg.x.values.astype(float), seg.y.values.astype(float), t=seg.t)
    return {
        "arrived": first_sit.t.to_pydatetime(),
        "x": xs,
        "y": ys,
        "end_x": float(first_sit.x),
        "end_y": float(first_sit.y),
    }


def boat_arrival_track(helm_all):
    if helm_all.empty:
        return None
    sl = helm_all[(helm_all.t >= BOAT_ARRIVED - pd.Timedelta(hours=3)) & (helm_all.t <= BOAT_ARRIVED + pd.Timedelta(minutes=20))]
    if sl.empty:
        return None
    sl = sl.copy()
    sl["pin_nm"] = np.hypot(sl.x_r.values, sl.y_r.values) / NM_FT
    inside = sl[sl.pin_nm <= 3.0]
    if inside.empty:
        return None
    seg = sl[sl.t >= inside.t.iloc[0]]
    after = seg[seg.t >= BOAT_ARRIVED]
    if not after.empty:
        settled = after[after.sog.fillna(0) <= 0.8]
        if not settled.empty:
            t_end = min(settled.t.iloc[0] + pd.Timedelta(minutes=8), seg.t.iloc[-1])
            seg = seg[seg.t <= t_end]
    xs, ys = smooth_track(seg.x_r.values.astype(float), seg.y_r.values.astype(float), t=seg.t)
    return {
        "arrived": BOAT_ARRIVED,
        "x": xs,
        "y": ys,
        "end_x": float(xs[-1]),
        "end_y": float(ys[-1]),
        "own": True,
    }


def draw_triangle(ax, x, y, hdg, size, fill, edge="white", lw=2.0, heading_line=False, z=10, hollow=False):
    if hollow:
        I.icon_triangle(ax, x, y, hdg, size, "none", edge=edge or "#555555", lw=lw + 0.4, heading_line=False, z=z)
        return
    I.icon_triangle(ax, x, y, hdg, size, fill, edge=edge, lw=lw, heading_line=heading_line, z=z)


def uncertainty_95_ft(rec):
    """95% uncertainty radius in feet (semi-major if the oval is elongated)."""
    if not rec:
        return None
    un = rec.get("uncertainty_ft") or {}
    if un.get("approx_95_ft") is not None:
        return float(un["approx_95_ft"])
    vals = [float(v) for v in (un.get("upwind"), un.get("crosswind")) if v is not None]
    return max(vals) if vals else None


def anchor_is_known(rec):
    """True when the 95% uncertainty radius is under 10 ft."""
    u = uncertainty_95_ft(rec)
    return u is not None and u < KNOWN_WITHIN_FT


def swing_radius_ft(rec, require_fit=False):
    """Drawn swing radius: mean measured distance to the fitted center."""
    if not rec:
        return None
    if require_fit and not str(rec.get("method") or "").startswith("least_squares"):
        return None
    for k in ("radius_mean_ft", "radius_fit_ft", "median_ft"):
        if rec.get(k) is not None:
            return float(rec[k])
    return None


def draw_plain_x(ax, x, y, size, color, z=11):
    """Plain X with no surrounding circle. size is half-arm length in feet."""
    s = float(size)
    ax.plot([x - s, x + s], [y - s, y + s], color="white", lw=3.6, zorder=z, solid_capstyle="round")
    ax.plot([x - s, x + s], [y + s, y - s], color="white", lw=3.6, zorder=z, solid_capstyle="round")
    ax.plot([x - s, x + s], [y - s, y + s], color=color, lw=2.15, zorder=z + 0.1, solid_capstyle="round")
    ax.plot([x - s, x + s], [y + s, y - s], color=color, lw=2.15, zorder=z + 0.1, solid_capstyle="round")


def draw_anchor_marker(ax, x, y, color, rec=None, z=11, legend=False, with_oval=None):
    """Plain X. Oval (95% uncertainty) only when the radius is 10 ft or more.

    A known position (95% tighter than 10 ft) is a smaller X with no oval.
    """
    known = rec is not None and anchor_is_known(rec)
    show_oval = (not known) if with_oval is None else bool(with_oval)
    if show_oval and rec is not None and rec.get("uncertainty_ft"):
        I.draw_uncertainty(ax, rec, color)
    if known:
        arm = 0.30 if legend else 7.0
    else:
        arm = 0.42 if legend else 11.0
    draw_plain_x(ax, x, y, arm, color, z=z)


def draw_anchor_x(ax, x, y, size, color, z=11):
    """Deprecated wrapper: plain X, no circle. size is treated as half-arm if small."""
    arm = size if size < 8 else 11.0
    draw_plain_x(ax, x, y, arm, color, z=z)


def wind_axis_deg(helm_win, fallback=None):
    """Window-median true wind (AWD), used to skew the frame upwind."""
    sl = helm_win.dropna(subset=["awd"]) if helm_win is not None and not helm_win.empty else None
    if sl is None or sl.empty:
        return fallback if fallback is not None else 0.0
    ang = np.radians(sl.awd.values.astype(float))
    mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
    return (math.degrees(mean) + 360) % 360


def _field_points(helm_win, boats, last, our_anchor=None):
    """Must-fit points: Boat dashboard's swing, our fitted circle, anchored or silent boats."""
    xs, ys = [float(last.x_r)], [float(last.y_r)]
    if our_anchor:
        ox, oy = float(our_anchor["x_ft"]), float(our_anchor["y_ft"])
        rad = float(swing_radius_ft(our_anchor) or RODE_FT)
        xs.extend([ox, ox - rad, ox + rad, ox, ox])
        ys.extend([oy, oy, oy, oy - rad, oy + rad])
    if helm_win is not None and not helm_win.empty:
        xs.extend(helm_win.x_r.values.astype(float))
        ys.extend(helm_win.y_r.values.astype(float))
    for b in boats:
        if b.get("status") == "left":
            continue
        xs.append(float(b["last_x"]))
        ys.append(float(b["last_y"]))
        rec = b.get("anchor") or {}
        if rec.get("x_ft") is not None:
            xs.append(float(rec["x_ft"]))
            ys.append(float(rec["y_ft"]))
            nrad = swing_radius_ft(rec, require_fit=True)
            if nrad:
                xs.extend([rec["x_ft"] - nrad, rec["x_ft"] + nrad, rec["x_ft"], rec["x_ft"]])
                ys.extend([rec["y_ft"], rec["y_ft"], rec["y_ft"] - nrad, rec["y_ft"] + nrad])
        sit = b.get("sit")
        if sit is not None and not sit.empty:
            xs.extend(sit.x.values.astype(float))
            ys.extend(sit.y.values.astype(float))
    return list(zip(xs, ys))


def field_extent(helm_win, boats, last, wind_from, land=None, our_anchor=None):
    """North-up frame, skewed so ~2/3 of the map is upwind of Boat dashboard.

    Boat dashboard sits about 1/3 of the way in from the downwind edge along the
    wind axis. The box grows if anchored or silent boats would not fit.
    The nearest coastline is included when it is within 750 ft of Boat dashboard,
    with a short inland sliver so some shore is actually visible.
    Target side is 500–700 ft when the field allows it.
    """
    boat = np.array([float(last.x_r), float(last.y_r)], dtype=float)
    pts = _field_points(helm_win, boats, last, our_anchor=our_anchor)
    pad = 50.0
    if land is not None:
        try:
            from shapely.geometry import Point
            from shapely.ops import nearest_points
            g = land["land"] if isinstance(land, dict) else land
            _, q = nearest_points(Point(float(boat[0]), float(boat[1])), g)
            dist = math.hypot(q.x - boat[0], q.y - boat[1])
            if dist <= 750:
                pts.append((float(q.x), float(q.y)))
                # 100 ft inland past the shoreline so a sliver of land is visible
                if dist > 1:
                    ux, uy = (q.x - boat[0]) / dist, (q.y - boat[1]) / dist
                    pts.append((float(q.x + 100 * ux), float(q.y + 100 * uy)))
        except Exception:
            pass

    theta = math.radians(wind_from)
    u = np.array([math.sin(theta), math.cos(theta)])  # toward upwind

    def box_for(side):
        # Projected width of an axis-aligned square onto the wind axis
        W = side * (abs(u[0]) + abs(u[1]))
        # Center is upwind of Boat dashboard by 1/6 of that span, so Boat dashboard is at 1/3
        # from the downwind edge and 2/3 from the upwind edge.
        c = boat + (W / 6.0) * u
        h = side / 2.0
        return c[0] - h, c[0] + h, c[1] - h, c[1] + h

    def fits(side):
        xmin, xmax, ymin, ymax = box_for(side)
        for x, y in pts:
            if x < xmin + pad or x > xmax - pad or y < ymin + pad or y > ymax - pad:
                return False
        return True

    side_min, side_pref, side_cap = 520.0, 620.0, 900.0
    side = side_pref
    if not fits(side):
        lo, hi = side_min, side_pref
        while hi <= side_cap and not fits(hi):
            hi = min(side_cap, hi * 1.15 + 20)
            if hi >= side_cap and not fits(hi):
                # last resort: grow past the cap so boats still fit
                side_cap = hi * 1.2
        lo = side_min
        for _ in range(24):
            mid = 0.5 * (lo + hi)
            if fits(mid):
                hi = mid
            else:
                lo = mid
        side = hi
    else:
        # Prefer the target size; shrink a little only if still at least side_min
        if fits(side_min):
            lo, hi = side_min, side_pref
            for _ in range(16):
                mid = 0.5 * (lo + hi)
                if fits(mid):
                    hi = mid
                else:
                    lo = mid
            side = max(hi, side_min)
        else:
            side = side_pref
    return box_for(side)


def main_extent(helm_win, boats_xy):
    """Back-compat wrapper; field_extent is what the chart uses."""
    xs = list(helm_win.x_r.values) if helm_win is not None and not helm_win.empty else [0.0]
    ys = list(helm_win.y_r.values) if helm_win is not None and not helm_win.empty else [0.0]
    for x, y in boats_xy:
        xs.append(x)
        ys.append(y)
    xmin, xmax = min(xs) - 80, max(xs) + 80
    ymin, ymax = min(ys) - 80, max(ys) + 80
    side = max(xmax - xmin, ymax - ymin, 520)
    cx, cy = 0.5 * (xmin + xmax), 0.5 * (ymin + ymax)
    h = side / 2.0
    return cx - h, cx + h, cy - h, cy + h


def is_upwind(x, y, own_x, own_y, wind_from):
    brg = (math.degrees(math.atan2(x - own_x, y - own_y)) + 360) % 360
    d = (brg - wind_from + 180) % 360 - 180
    return abs(d) <= UPWIND_HALF


def _track_edge_point(x, y, xmin, xmax, ymin, ymax, prefer="end"):
    """Where a track last meets the frame, for an edge label."""
    try:
        from shapely.geometry import LineString, box as SBox, Point
        if len(x) < 2:
            return None, None, None
        line = LineString(np.column_stack([x, y]))
        frame = SBox(xmin, ymin, xmax, ymax)
        inter = line.intersection(frame)
        if inter.is_empty:
            return None, None, None
        target = np.array([x[-1], y[-1]]) if prefer == "end" else np.array([x[0], y[0]])
        best, bd = None, 1e18
        geoms = list(inter.geoms) if inter.geom_type.startswith("Multi") or inter.geom_type == "GeometryCollection" else [inter]
        for g in geoms:
            coords = list(g.coords) if g.geom_type == "LineString" else ([(g.x, g.y)] if g.geom_type == "Point" else [])
            for px, py in coords:
                d = float(np.hypot(px - target[0], py - target[1]))
                if d < bd:
                    bd, best = d, (px, py)
        if best is None:
            return None, None, None
        px, py = best
        # nudge inward
        midx, midy = 0.5 * (xmin + xmax), 0.5 * (ymin + ymax)
        vx, vy = midx - px, midy - py
        n = math.hypot(vx, vy) or 1.0
        inset = 18.0
        return px + inset * vx / n, py + inset * vy / n, "right" if px < midx else "left"
    except Exception:
        return None, None, None


def _draw_legend(ax, style="heat"):
    """Icon legend: green triangle = Boat dashboard, colored triangle = nearby boat."""
    tall = 16.0
    fx, fy, iw, ih = 0.690, 0.010, 0.300, 0.355
    leg = ax.inset_axes([fx, fy, iw, ih])
    leg.set_xlim(0, 10)
    leg.set_ylim(-0.2, tall)
    leg.set_aspect("auto")
    leg.axis("off")
    leg.set_facecolor("#f7f1e4")
    leg.add_patch(Rectangle((0, -0.2), 10, tall + 0.2, facecolor="#f7f1e4", edgecolor="#3a3224", lw=0.6, zorder=0))
    y = 14.75
    draw_triangle(leg, 1.15, y, 0, 0.95, BOAT_COLOR, heading_line=False, z=3)
    leg.text(2.15, y, "Boat dashboard", fontsize=6.0, fontweight="bold", color="#111", va="center")
    y -= 1.60
    draw_triangle(leg, 1.15, y, 0, 0.95, "#2a6f97", z=3)
    leg.text(2.15, y, "Nearby boat", fontsize=6.0, fontweight="bold", color="#2a6f97", va="center")
    y -= 1.60
    draw_triangle(leg, 1.15, y, 0, 0.95, "none", edge="#555555", hollow=True, z=3)
    leg.text(2.15, y, "AIS off", fontsize=6.0, fontweight="bold", color="#555555", va="center")
    y -= 1.60
    if style == "lines":
        leg.plot([0.40, 1.90], [y, y], color="#2a6f97", lw=1.9, solid_capstyle="round", zorder=3)
        leg.text(2.15, y, "Boat's track", fontsize=6.0, fontweight="bold", color="#2a2418", va="center")
    else:
        cmap = CMAPS["boat"]
        for w, h, tv in ((2.2, 1.35, 0.28), (1.5, 0.90, 0.50), (0.85, 0.50, 0.85)):
            leg.add_patch(Ellipse((1.15, y), w, h, facecolor=cmap(tv), edgecolor="none", alpha=0.95, zorder=3))
        leg.text(2.15, y, "Where the boat sat", fontsize=6.0, fontweight="bold", color="#2a2418", va="center")
    y -= 1.80
    I.draw_uncertainty(leg, {"x_ft": 1.15, "y_ft": y, "uncertainty_ft": {"upwind": 0.7, "crosswind": 0.45, "major_axis_deg": 70}}, "#2a6f97")
    draw_plain_x(leg, 1.15, y, 0.42, "#2a6f97", z=4)
    leg.text(2.15, y, "Estimated anchor", fontsize=5.7, fontweight="bold", color="#2a2418", va="center")
    y -= 1.55
    draw_plain_x(leg, 1.15, y, 0.30, "#2a6f97", z=4)
    leg.text(2.15, y, "Known within 10 ft (95%)", fontsize=5.6, fontweight="bold", color="#2a2418", va="center")
    y -= 1.55
    I.draw_uncertainty(leg, {"x_ft": 1.15, "y_ft": y, "uncertainty_ft": {"upwind": 0.55, "crosswind": 0.55, "major_axis_deg": 0}}, BOAT_COLOR)
    draw_plain_x(leg, 1.15, y, 0.42, BOAT_COLOR, z=4)
    leg.text(2.15, y, "Our anchor (same symbols)", fontsize=5.6, fontweight="bold", color=BOAT_COLOR, va="center")
    leg.text(
        5.0, 0.70,
        "X with oval = estimated (oval = 95% uncertainty).\nSmall plain X = known within 10 ft (95%).\nOther anchors: 120 ft assumed scope until the\nswing is wide enough. AIS antenna offset unknown.",
        fontsize=4.3, color="#4a4030", ha="center", va="center", linespacing=1.2, zorder=4,
    )
    return leg, (fx, fy, iw, ih)


def draw_chart(fig, rect, helm_win, last, wind, boats, land, boat_arr=None, style="heat", extent=None, our_anchor=None, helm_sit=None):
    wind_from = wind["from_deg"]
    frame_from = wind.get("frame_from_deg", wind_from)
    if extent is None:
        xmin, xmax, ymin, ymax = field_extent(helm_win, boats, last, frame_from, land=land, our_anchor=our_anchor)
    else:
        xmin, xmax, ymin, ymax = extent
    # Labels are placed later, after the axes exist, next to each icon.

    ax = fig.add_axes(rect)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor(PAPER["water"])
    for sp in ax.spines.values():
        sp.set_color("#3a3224")
        sp.set_linewidth(1.0)
    view = ShapelyBox(xmin, ymin, xmax, ymax)
    land_g = land["land"].intersection(view)
    if not land_g.is_empty:
        try:
            land_g = land_g.buffer(0)
        except Exception:
            pass
    S.add_shapely(ax, land_g, PAPER["land"], PAPER["coast"], lw=1.25, zorder=1)
    if not land_g.is_empty:
        # label the cay on the land if a reasonable point is in view
        ax.text(
            0.84 * xmax + 0.16 * xmin, 0.78 * ymax + 0.22 * ymin,
            "Example island B", fontsize=8.2, color="#3a3224", fontstyle="italic",
            ha="center", zorder=6, path_effects=halo("#f6ead0", 2.6),
        )

    field_boats = [b for b in boats if b.get("status") != "left"]
    leavers = [b for b in boats if b.get("status") == "left"]
    icon_sz = 52

    map_t = last.t
    if boat_arr is not None and arrival_is_recent(boat_arr.get("arrived"), map_t):
        ax.plot(boat_arr["x"], boat_arr["y"], color=BOAT_COLOR, lw=1.6, alpha=0.9, zorder=3.5, solid_capstyle="round")
    for b in boats:
        arr = b.get("arrival")
        if arr is None or not arrival_is_recent(arr.get("arrived"), map_t):
            continue
        ax.plot(arr["x"], arr["y"], color=display_color(b), lw=1.45, alpha=0.85, zorder=3.5, solid_capstyle="round")

    if style == "lines":
        # Aqua Map-style position tracks: one solid color per boat.
        # Boat dashboard: 15-s medians of the 1-s helm log (since the drop) so the line
        # stays readable. Neighbors: every logged AIS fix, no resampling.
        track = helm_sit if helm_sit is not None and not getattr(helm_sit, "empty", True) else helm_win
        if track is not None and not track.empty:
            ts = track[["t", "x_r", "y_r"]].dropna().sort_values("t").drop_duplicates("t").set_index("t")
            if len(ts) >= 4:
                rs = ts.resample("15s").median(numeric_only=True).dropna()
                ax.plot(rs.x_r.values, rs.y_r.values, color="#00a651", lw=1.35, alpha=0.95, zorder=4,
                        solid_capstyle="round", solid_joinstyle="round")
            else:
                ax.plot(track.x_r.values, track.y_r.values, color="#00a651", lw=1.35, alpha=0.95, zorder=4,
                        solid_capstyle="round", solid_joinstyle="round")
        for b in field_boats:
            src = _track_source(b)
            if src is None or getattr(src, "empty", True):
                continue
            src = src.sort_values("t")
            ax.plot(src.x.values, src.y.values, color=display_color(b), lw=1.15, alpha=0.95, zorder=4,
                    solid_capstyle="round", solid_joinstyle="round")
    else:
        I.draw_heat(ax, helm_win.x_r.values, helm_win.y_r.values, CMAPS["boat"], z=4, sigma_ft=20, pad=80)
        for b in field_boats:
            sit = b.get("sit")
            if sit is None or sit.empty:
                continue
            I.draw_heat(ax, sit.x.values, sit.y.values, CMAPS.get(b["cmap"], CMAPS["boat"]), z=4, sigma_ft=22, pad=90)

    # Our fitted swing circle (mean measured distance) and anchor marker.
    # Circle and X are Boat dashboard green. Oval only if 95% uncertainty is 10 ft or more.
    swing_circles = []
    if our_anchor:
        ox, oy = float(our_anchor["x_ft"]), float(our_anchor["y_ft"])
        rad = float(swing_radius_ft(our_anchor) or RODE_FT)
        ax.add_patch(Circle((ox, oy), rad, fill=False, edgecolor=BOAT_COLOR, lw=1.5, ls=(0, (5, 3)), zorder=6))
        ax.text(
            ox + 8, oy - rad - 14, f"{rad:.0f} ft avg swing",
            fontsize=6.4, color=BOAT_COLOR, ha="left", fontweight="bold", zorder=8,
            path_effects=halo("white", 2.2),
        )
        draw_anchor_marker(ax, ox, oy, BOAT_COLOR, rec=our_anchor, z=11)
        swing_circles.append((ox, oy, rad))

    for b in field_boats:
        rec = b.get("anchor")
        if not rec:
            continue
        col = display_color(b)
        nrad = swing_radius_ft(rec, require_fit=True)
        if nrad:
            ax.add_patch(Circle((rec["x_ft"], rec["y_ft"]), nrad, fill=False, edgecolor=col, lw=1.35, ls=(0, (5, 3)), zorder=6))
            ax.text(
                rec["x_ft"] + 8, rec["y_ft"] - nrad - 14, f"{nrad:.0f} ft avg swing",
                fontsize=6.2, color=col, ha="left", fontweight="bold", zorder=8,
                path_effects=halo("white", 2.2),
            )
            swing_circles.append((float(rec["x_ft"]), float(rec["y_ft"]), float(nrad)))
        draw_anchor_marker(ax, rec["x_ft"], rec["y_ft"], col, rec=rec, z=11)

    for b in field_boats:
        x, y = b["last_x"], b["last_y"]
        hdg = b.get("hdg", wind_from)
        if b["status"] == "silent":
            draw_triangle(ax, x, y, hdg, icon_sz, "none", edge="#555555", lw=2.2, hollow=True, z=12)
        else:
            draw_triangle(ax, x, y, hdg, icon_sz, b["color"], heading_line=False, z=12)
        if b.get("drag"):
            ax.add_patch(Circle((x, y), 48, facecolor="#ff2a2a", edgecolor="#c1121f", alpha=0.16, lw=2.0, zorder=8))
            ax.add_patch(Circle((x, y), 48, facecolor="none", edgecolor="#c1121f", lw=2.0, zorder=8.1))
            brg = b["drag"]["bearing_deg"]
            th = np.radians(brg)
            ax.annotate(
                "",
                xy=(x + 90 * np.sin(th), y + 90 * np.cos(th)),
                xytext=(x + 28 * np.sin(th), y + 28 * np.cos(th)),
                arrowprops=dict(arrowstyle="-|>", color="#c1121f", lw=2.2, mutation_scale=12),
                zorder=14,
            )
            ax.text(
                x, y - 62, b["drag"]["label"],
                fontsize=6.8, fontweight="bold", color="#8a0000", ha="center", zorder=15,
                bbox=dict(boxstyle="round,pad=0.22", facecolor="white", edgecolor="#c1121f", lw=1.0),
            )
        # labels are drawn after Boat dashboard's icon, so they can sit beside each triangle

    # Thin line from each neighbor's current position to its inferred anchor.
    for b in field_boats:
        rec = b.get("anchor")
        if not rec or rec.get("x_ft") is None:
            continue
        ax.plot(
            [b["last_x"], rec["x_ft"]], [b["last_y"], rec["y_ft"]],
            color=display_color(b), lw=0.8, ls=(0, (3.2, 2.4)), alpha=0.85, zorder=7,
            solid_capstyle="round",
        )

    # Distance line from our refined anchor to Boat dashboard
    if our_anchor:
        ox, oy = float(our_anchor["x_ft"]), float(our_anchor["y_ft"])
        dx, dy = float(last.x_r) - ox, float(last.y_r) - oy
        now_ft = math.hypot(dx, dy)
        now_brg = (math.degrees(math.atan2(dx, dy)) + 360) % 360
        ax.plot([ox, last.x_r], [oy, last.y_r], color="#2d6a3e", lw=1.5, zorder=7, solid_capstyle="round")
        ax.text(
            ox + 0.52 * dx + 16, oy + 0.52 * dy - 14,
            f"{now_ft:.0f} ft  {now_brg:.0f}° {compass_label(now_brg)}",
            fontsize=6.6, fontweight="bold", color="#1e4d2c", ha="left", va="center",
            zorder=12, path_effects=halo("white", 2.4),
        )
        ax.text(
            ox + 14, oy + 18, "our anchor",
            fontsize=6.4, fontweight="bold", color=BOAT_COLOR, ha="left", va="bottom", zorder=12,
            path_effects=halo("white", 2.4),
        )

    draw_triangle(ax, last.x_r, last.y_r, last.hdg, icon_sz + 4, BOAT_COLOR, heading_line=False, z=13)

    boat_sub = None
    if boat_arr is not None and arrival_is_recent(boat_arr.get("arrived"), last.t):
        boat_sub = f"arrived {stamp_time(boat_arr['arrived'], last.t)}"
    placements = place_field_labels(field_boats, last, (xmin, xmax, ymin, ymax), boat_sub=boat_sub, map_t=last.t)
    for item in placements:
        _draw_adjacent_label(ax, item)

    depth = float(last.depth) + DRAFT_FT if pd.notna(last.depth) else None
    depth_s = f"depth {depth:.1f} ft" if depth is not None else "depth n/a"
    upwind_boats = [b["name"] for b in boats if b.get("upwind")]
    up_line = "No boats upwind" if not upwind_boats else ("Upwind: " + ", ".join(upwind_boats))
    # 2-minute medians so a single GPS/yaw spike is not reported as "furthest".
    if our_anchor and helm_win is not None and not helm_win.empty:
        tmp = helm_win[["t", "x_r", "y_r"]].dropna().sort_values("t").set_index("t")
        rs = tmp.resample("2min").median(numeric_only=True).dropna()
        d_our = np.hypot(rs.x_r - our_anchor["x_ft"], rs.y_r - our_anchor["y_ft"])
        far_ft = float(d_our.max())
        far_t = d_our.idxmax()
    else:
        furthest = helm_win.loc[helm_win.dist.idxmax()]
        far_ft = float(furthest.dist)
        far_t = furthest.t
    header_lines = [
        f"{fmt_clock(last.t)} ET  ·  heading {last.hdg:.0f}°  ·  {depth_s}",
        f"Max observed distance to anchor {far_ft:.0f} ft at {fmt_clock(far_t)}  ·  {up_line}",
    ]
    table_rows = []
    for b in sorted(field_boats, key=lambda b: (b.get("range_ft") is None, b.get("range_ft") or 0)):
        dist = float(b["range_ft"])
        brg = float(b["bearing_deg"])
        notes = []
        if b.get("status") == "silent":
            seen = b.get("silent_stamp") or "AIS off"
            notes.append(f"last seen {seen} (AIS off)")
        if b.get("drag"):
            notes.append("suspected dragging")
        table_rows.append({
            "name": b["name"],
            "color": b["color"],
            "silent": b.get("status") == "silent",
            "range_ft": dist,
            "bearing_deg": brg,
            "bearing_txt": f"{brg:.0f}° {compass_label(brg)}",
            "note": "; ".join(notes),
        })
    icons = [(float(last.x_r), float(last.y_r), 48.0)]
    for b in field_boats:
        icons.append((b["last_x"], b["last_y"], 42.0))
        rec = b.get("anchor") or {}
        if rec.get("x_ft") is not None:
            icons.append((float(rec["x_ft"]), float(rec["y_ft"]), 36.0))
    if our_anchor:
        icons.append((float(our_anchor["x_ft"]), float(our_anchor["y_ft"]), 36.0))
    # Keep the bottom-right and bottom strip free for the compass and scale.
    xspan, yspan = xmax - xmin, ymax - ymin
    pre_reserved = [
        (xmax - 0.34 * xspan, ymin, xmax, ymin + 0.38 * yspan),
        (xmin, ymin, xmax, ymin + 0.14 * yspan),
    ]
    panel_box, _panel_frac = add_status_panel(
        ax, header_lines, table_rows,
        reserved_boxes=pre_reserved,
        land=land, circles=swing_circles, icons=icons,
        footnote_lines=offset_footnote_lines(field_boats, our_anchor),
    )

    # Compass (moves if a boat sits in the lower left), then the scale bar.
    compass_loc, compass_box = pick_compass_loc(
        (xmin, xmax, ymin, ymax), field_boats, last, placements,
        reserved_extra=[panel_box] if panel_box else None,
    )
    I.add_compass_rose(ax, loc=compass_loc, size=0.145)
    sx, sy = _place_scale_bar(
        xmin, xmax, ymin, ymax, field_boats, last,
        reserved_extra=[compass_box, panel_box],
    )
    ax.plot([sx, sx + 100], [sy, sy], color="#111", lw=3.0, solid_capstyle="butt", zorder=16)
    ax.plot([sx, sx], [sy - 8, sy + 8], color="#111", lw=2.2, zorder=16)
    ax.plot([sx + 100, sx + 100], [sy - 8, sy + 8], color="#111", lw=2.2, zorder=16)
    ax.text(sx + 50, sy + 14, "100 ft", ha="center", fontsize=7.0, fontweight="bold",
            color="#111", zorder=16, path_effects=halo("white", 2.4))

    scale_box = (sx - 6, sy - 16, sx + 108, sy + 30)
    add_wind_barb_badge(
        ax, wind,
        reserved_boxes=[panel_box, compass_box, scale_box],
        land=land,
        circles=swing_circles,
        icons=icons,
    )

    if leavers:
        lines = ["Left this window"]
        for b in sorted(leavers, key=lambda b: b.get("left_stamp") or ""):
            lines.append(f"{b['name']}  {b['left_stamp']}")
        ax.text(
            0.98, 0.98, "\n".join(lines),
            transform=ax.transAxes, ha="right", va="top", fontsize=6.2, color="#2a2418",
            zorder=20, linespacing=1.35,
            bbox=dict(boxstyle="round,pad=0.32", facecolor="#f7f1e4", edgecolor="#3a3224", lw=0.5, alpha=0.94),
        )
        # Small edge labels where a leaver's track leaves the frame, if they don't collide
        used_edges = []
        for b in leavers:
            arr = b.get("arrival")
            if arr is None:
                continue
            ex, ey, ha = _track_edge_point(arr["x"], arr["y"], xmin, xmax, ymin, ymax, prefer="end")
            if ex is None:
                continue
            xspan, yspan = xmax - xmin, ymax - ymin
            if ex < xmin + 0.32 * xspan and ey < ymin + 0.28 * yspan:
                continue
            if ex > xmax - 0.36 * xspan and ey < ymin + 0.32 * yspan:
                continue
            if ey > ymax - 0.18 * yspan:
                continue
            if any(math.hypot(ex - ux, ey - uy) < 70 for ux, uy in used_edges):
                continue
            used_edges.append((ex, ey))
            ax.text(
                ex, ey, f"{b['name']}  left {b['left_stamp']}",
                fontsize=5.8, fontweight="bold", color=b["color"], ha=ha, va="center", zorder=14,
                path_effects=halo("white", 2.2),
                bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor="none", alpha=0.85),
            )

    return ax


def display_color(b):
    """Icon, track, inferred anchor, and label all share this color."""
    return SILENT_GRAY if b.get("status") == "silent" else b["color"]


def _track_source(b, hours=24.0):
    """Positions to draw as a track line. Silent boats: last sitting before AIS off."""
    if b.get("status") == "silent":
        sit = b.get("sit")
        if sit is None or getattr(sit, "empty", True):
            return None
        t_end = sit.t.max()
        sl = sit[sit.t >= t_end - pd.Timedelta(hours=hours)]
        # Class B often goes quiet overnight; if the last hours are almost
        # empty, show the whole last-hook cluster so the trail is visible.
        if sl is None or len(sl) < 8:
            return sit
        return sl
    # Full sitting history at this anchorage (every logged AIS fix), not just
    # the report window, so the swing in every wind we've seen is on the chart.
    src = b.get("sit")
    if src is None or getattr(src, "empty", True):
        src = b.get("sit_win")
    return src


def _label_spec(b, map_t=None):
    """Compact adjacent label: name, then a smaller second line."""
    name = b["name"]
    if b["status"] == "silent":
        sub = f"last seen {b['silent_stamp']}" if b.get("silent_stamp") else "AIS off"
    elif b.get("arrival_stamp") and arrival_is_recent((b.get("arrival") or {}).get("arrived"), map_t):
        sub = b["arrival_stamp"]
    else:
        sub = None
    extra = b["drag"]["label"] if b.get("drag") else None
    return name, sub, extra


def _ft_per_px(xspan):
    # figsize 8.0 in, dpi 150, axes width 0.94
    return xspan / (8.0 * 0.94 * 150.0)


def _label_wh(name, sub, extra, ft_per_px):
    chars = max(len(name), len(sub or ""), len(extra or ""))
    w = (0.58 * 7.0) * chars * ft_per_px + 10 * ft_per_px
    lines = 1 + (1 if sub else 0) + (1 if extra else 0)
    h = (13.5 * lines + 4) * ft_per_px
    return w, h


def _box_from_anchor(ax_pt, off, w, h, ha, va):
    x, y = ax_pt[0] + off[0], ax_pt[1] + off[1]
    if ha == "left":
        x0, x1 = x, x + w
    elif ha == "right":
        x0, x1 = x - w, x
    else:
        x0, x1 = x - 0.5 * w, x + 0.5 * w
    if va == "bottom":
        y0, y1 = y, y + h
    elif va == "top":
        y0, y1 = y - h, y
    else:
        y0, y1 = y - 0.5 * h, y + 0.5 * h
    return (x0, y0, x1, y1)


def _ha_va(dx, dy):
    ha = "left" if dx >= 8 else ("right" if dx <= -8 else "center")
    va = "bottom" if dy >= 10 else ("top" if dy <= -10 else "center")
    return ha, va


def _draw_adjacent_label(ax, item):
    """Name on top, smaller detail line underneath, always."""
    x0, y0, x1, y1 = item["box"]
    ha = item["ha"]
    color = item["color"]
    name, sub, extra = item["name"], item.get("sub"), item.get("extra")
    if ha == "left":
        x = x0 + 1
    elif ha == "right":
        x = x1 - 1
    else:
        x = 0.5 * (x0 + x1)
    y = y1 - 1
    ax.text(
        x, y, name,
        fontsize=7.0, fontweight="bold", color=color, ha=ha, va="top", zorder=14,
        path_effects=halo("white", 2.8),
    )
    y -= 13.5
    if sub:
        ax.text(
            x, y, sub,
            fontsize=5.7, color=color, ha=ha, va="top", zorder=14,
            path_effects=halo("white", 2.4),
        )
        y -= 12.0
    if extra:
        ax.text(
            x, y, extra,
            fontsize=5.7, fontweight="bold", color="#8a0000", ha=ha, va="top", zorder=14,
            path_effects=halo("white", 2.4),
        )


def place_field_labels(field_boats, last, extent, boat_sub=None, map_t=None):
    """Put each label next to its own triangle (no long leaders).

    The near edge of the text sits about 20–30 px from the icon, on the
    side pointing away from other boats, missing other labels, icons,
    the alarm circle, the legend, and the wind plaque.
    """
    xmin, xmax, ymin, ymax = extent
    xspan = max(xmax - xmin, 400.0)
    yspan = max(ymax - ymin, 400.0)
    fpp = _ft_per_px(xspan)
    gap = 26.0 * fpp  # ~26 px
    icon_r = 30.0     # feet, just outside the triangle
    ring = icon_r + gap

    reserved = [
        # wind / header plaque
        (xmin, ymax - 0.24 * yspan, xmin + 0.42 * xspan, ymax),
        # legend (taller now)
        (xmax - 0.34 * xspan, ymin, xmax, ymin + 0.34 * yspan),
        # leavers list
        (xmax - 0.34 * xspan, ymax - 0.22 * yspan, xmax, ymax),
        # pin / alarm, lightly, so labels can still sit outside the circle
        (-50, -50, 50, 50),
    ]
    icons = [(float(last.x_r), float(last.y_r))]
    for b in field_boats:
        icons.append((b["last_x"], b["last_y"]))
        rec = b.get("anchor") or {}
        if rec.get("x_ft") is not None:
            icons.append((rec["x_ft"], rec["y_ft"]))

    items = []
    # Boat dashboard first, then boats farthest from others so cramped ones get leftover sides.
    items.append({
        "key": "boat",
        "x": float(last.x_r), "y": float(last.y_r),
        "name": "BOAT DASHBOARD", "sub": boat_sub, "extra": None,
        "color": "#00a651",
    })
    for b in field_boats:
        name, sub, extra = _label_spec(b, map_t=map_t if map_t is not None else last.t)
        items.append({
            "key": b["name"],
            "x": b["last_x"], "y": b["last_y"],
            "name": name, "sub": sub, "extra": extra,
            "color": display_color(b),
        })

    def away_angle(x, y):
        rx, ry = 0.0, 0.0
        for ox, oy in icons:
            dx, dy = x - ox, y - oy
            d = math.hypot(dx, dy)
            if d < 4:
                continue
            w = 1.0 / (d * d)
            rx += dx / d * w
            ry += dy / d * w
        if abs(rx) < 1e-9 and abs(ry) < 1e-9:
            return math.radians(270)  # default: toward the west / downwind-ish
        return math.atan2(rx, ry)

    def ok(box):
        if box[0] < xmin + 6 or box[2] > xmax - 6 or box[1] < ymin + 6 or box[3] > ymax - 6:
            return False
        if any(_overlaps(box, r, pad=8) for r in reserved):
            return False
        if any(_overlaps(box, p, pad=8) for p in placed):
            return False
        # stay off other icons (not our own, checked by ring radius)
        for ox, oy in icons:
            # if this box is for that icon, the ring already clears it
            cx, cy = 0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])
            if math.hypot(cx - ox, cy - oy) < 26:
                # only fail if it's not the label's own icon
                if math.hypot(ox - (box[0] + box[2]) / 2, oy - (box[1] + box[3]) / 2) < 22:
                    pass
            # reject if the box covers an icon center
            if box[0] - 6 <= ox <= box[2] + 6 and box[1] - 6 <= oy <= box[3] + 6:
                # allow if this is very close to our own icon (the label's boat)
                return False
        return True

    placed = []
    # Place most-cramped boats first (closest to a neighbor or the frame edge).
    def cramped(it):
        d_edge = min(it["x"] - xmin, xmax - it["x"], it["y"] - ymin, ymax - it["y"])
        d_nb = min((math.hypot(it["x"] - ox, it["y"] - oy) or 1e9)
                   for ox, oy in icons if math.hypot(it["x"] - ox, it["y"] - oy) > 4)
        return min(d_edge, d_nb)

    ordered = sorted(items, key=cramped)

    for it in ordered:
        x, y = it["x"], it["y"]
        w, h = _label_wh(it["name"], it["sub"], it["extra"], fpp)
        prefer = away_angle(x, y)
        # 16 directions, starting from the "away from others" side.
        angles = [(prefer + math.radians(step * 22.5 * (1 if i % 2 == 0 else -1)))
                  for i, step in enumerate(range(16))]
        # also a plain sweep so we don't miss a clear side
        angles += [math.radians(a) for a in range(0, 360, 20)]
        best = None
        for R in (ring, ring + 10, ring + 18, ring + 28):
            for ang in angles:
                dx, dy = R * math.sin(ang), R * math.cos(ang)
                ha, va = _ha_va(dx, dy)
                box = _box_from_anchor((x, y), (dx, dy), w, h, ha, va)
                # Re-check own-icon overlap more loosely: near edge should stay
                # about `gap` from the icon center+radius, which R already sets.
                # Reject if the box covers another icon or reserved area.
                if box[0] < xmin + 6 or box[2] > xmax - 6 or box[1] < ymin + 6 or box[3] > ymax - 6:
                    continue
                if any(_overlaps(box, r, pad=6) for r in reserved):
                    continue
                if any(_overlaps(box, p, pad=6) for p in placed):
                    continue
                covers_other = False
                for ox, oy in icons:
                    if math.hypot(ox - x, oy - y) < 4:
                        continue
                    if box[0] - 4 <= ox <= box[2] + 4 and box[1] - 4 <= oy <= box[3] + 4:
                        covers_other = True
                        break
                if covers_other:
                    continue
                # score: prefer closer ring and the away-angle
                dang = abs((ang - prefer + math.pi) % (2 * math.pi) - math.pi)
                score = (R - ring) + 8.0 * dang
                if best is None or score < best[0]:
                    best = (score, (dx, dy), ha, va, box)
            if best is not None and best[0] < 12:
                break
        if best is None:
            # last resort: still adjacent, even if a little cramped
            dx, dy = ring * math.sin(prefer), ring * math.cos(prefer)
            ha, va = _ha_va(dx, dy)
            box = _box_from_anchor((x, y), (dx, dy), w, h, ha, va)
            best = (999, (dx, dy), ha, va, box)
        it["off"] = best[1]
        it["ha"], it["va"] = best[2], best[3]
        it["box"] = best[4]
        placed.append(best[4])

    return items


def pick_compass_loc(extent, field_boats, last, placements, size=0.145, reserved_extra=None):
    """Pick a corner or open pocket that does not sit on a boat or label."""
    xmin, xmax, ymin, ymax = extent
    xspan, yspan = xmax - xmin, ymax - ymin
    cands = [
        (0.50, 0.015),  # bottom, left of the legend
        (0.38, 0.015),
        (0.015, 0.34),  # mid-left, above a lower-left boat
        (0.72, 0.36),   # open water east of the alarm
        (0.62, 0.015),
        (0.015, 0.015),  # original lower left, only if clear
        (0.55, 0.30),
    ]
    boxes = [it["box"] for it in placements if it.get("box")]
    icons = [(float(last.x_r), float(last.y_r))]
    for b in field_boats:
        icons.append((b["last_x"], b["last_y"]))
        rec = b.get("anchor") or {}
        if rec.get("x_ft") is not None:
            icons.append((rec["x_ft"], rec["y_ft"]))
    # wind plaque
    reserved = [
        (xmin, ymax - 0.36 * yspan, xmin + 0.50 * xspan, ymax),
        (xmax - 0.34 * xspan, ymin, xmax, ymin + 0.38 * yspan),
        (xmax - 0.34 * xspan, ymax - 0.22 * yspan, xmax, ymax),
    ]
    if reserved_extra:
        reserved.extend([r for r in reserved_extra if r is not None])

    def loc_box(fx, fy):
        x0 = xmin + fx * xspan
        y0 = ymin + fy * yspan
        x1 = xmin + (fx + size) * xspan
        y1 = ymin + (fy + size) * yspan
        return (x0, y0, x1, y1)

    for fx, fy in cands:
        box = loc_box(fx, fy)
        if any(_overlaps(box, r, pad=10) for r in reserved):
            continue
        if any(_overlaps(box, p, pad=10) for p in boxes):
            continue
        hit = False
        for ox, oy in icons:
            if box[0] - 16 <= ox <= box[2] + 16 and box[1] - 16 <= oy <= box[3] + 16:
                hit = True
                break
        if hit:
            continue
        return (fx, fy), box
    fx, fy = cands[0]
    return (fx, fy), loc_box(fx, fy)


def _overlaps(a, b, pad=18):
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def _overlap_amount(a, b, pad=12):
    dx = min(a[2], b[2]) - max(a[0], b[0]) + pad
    dy = min(a[3], b[3]) - max(a[1], b[1]) + pad
    if dx <= 0 or dy <= 0:
        return 0.0
    return dx * dy


def _place_scale_bar(xmin, xmax, ymin, ymax, field_boats, last, reserved_extra=None):
    """Find a 100 ft bar pocket that misses the compass, legend, and boats."""
    xspan, yspan = xmax - xmin, ymax - ymin
    obstacles = [(float(last.x_r), float(last.y_r), 45.0)]
    for b in field_boats:
        obstacles.append((b["last_x"], b["last_y"], 42.0))
        rec = b.get("anchor") or {}
        if rec.get("x_ft") is not None:
            unc = rec.get("uncertainty_ft") or {}
            r = max(float(unc.get("upwind", 40)), float(unc.get("crosswind", 30)), 36.0)
            obstacles.append((rec["x_ft"], rec["y_ft"], r + 12))
    reserved = [
        (xmax - 0.34 * xspan, ymin, xmax, ymin + 0.34 * yspan),
    ]
    if reserved_extra:
        reserved.extend(reserved_extra)

    def clear(sx, sy):
        box = (sx - 6, sy - 16, sx + 108, sy + 30)
        if box[0] < xmin + 6 or box[2] > xmax - 6 or box[1] < ymin + 6 or box[3] > ymax - 6:
            return False
        if any(_overlaps(box, r, pad=8) for r in reserved):
            return False
        for ox, oy, r in obstacles:
            if ox < sx:
                d = math.hypot(sx - ox, sy - oy)
            elif ox > sx + 100:
                d = math.hypot(sx + 100 - ox, sy - oy)
            else:
                d = abs(sy - oy)
            if d < r + 16:
                return False
        return True

    cands = [
        (xmin + 0.38 * xspan, ymin + 0.040 * yspan),
        (xmin + 0.28 * xspan, ymin + 0.040 * yspan),
        (xmin + 0.48 * xspan, ymin + 0.040 * yspan),
        (xmin + 0.20 * xspan, ymin + 0.040 * yspan),
        (xmin + 0.58 * xspan, ymin + 0.040 * yspan),
        (xmin + 0.22 * xspan, ymin + 0.195 * yspan),
        (xmin + 0.42 * xspan, ymin + 0.070 * yspan),
        (xmin + 0.33 * xspan, ymin + 0.040 * yspan),
    ]
    for sx, sy in cands:
        if clear(sx, sy):
            return sx, sy
    return cands[0]


def pick_offsets(boats, last, extent=None):
    """Back-compat wrapper; labels are now placed in draw_chart."""
    if extent is None:
        extent = (-350, 350, -350, 350)
    field = [b for b in boats if b.get("status") != "left"]
    place_field_labels(field, last, extent)


def write_ais_report(path_json, path_txt, payload):
    path_json.write_text(json.dumps(payload, indent=2))
    lines = []
    w = payload["window_et"]
    lines.append(f"Storm chart AIS  ·  {payload['end_stamp']} ET  ·  window {w['start_stamp']}–{w['end_stamp']}")
    lines.append(f"Wind {payload['wind']['label']}  ·  {payload['own']['depth_line']}  ·  {payload['upwind_line']}")
    for b in payload["boats"]:
        bits = [b["name"]]
        if b.get("shifted"):
            bits.append(b["shifted"])
        if b.get("ais_off"):
            bits.append(b["ais_off_flag"])
        elif b.get("left"):
            bits.append(f"left {b['left']}")
        else:
            bits.append(f"{b['range_ft']:.0f} ft {b['bearing_deg']:.0f}°")
        if b.get("position_change"):
            bits.append(b["position_change"])
        if b.get("upwind"):
            bits.append("UPWIND")
        if b.get("arrived"):
            bits.append(f"arrived {b['arrived']}")
        lines.append("  " + "  ·  ".join(bits))
    path_txt.write_text("\n".join(lines) + "\n")
    log(f"wrote {path_txt}")
    log(f"wrote {path_json}")




def _ssh_run(argv_extra, timeout_s=90, stdin=None):
    """Read-only SSH to the Pi. argv_extra is the remote command as a list or one string."""
    argv = ssh_argv(timeout_s)
    if isinstance(argv_extra, str):
        argv = argv + [argv_extra]
    else:
        argv = argv + list(argv_extra)
    try:
        r = subprocess.run(
            argv,
            input=None if stdin is None else (stdin.encode() if isinstance(stdin, str) else stdin),
            capture_output=True,
            timeout=timeout_s + 20,
        )
    except subprocess.TimeoutExpired:
        return 124, b"", "ssh timed out"
    err = r.stderr.decode("utf-8", "replace")
    return r.returncode, r.stdout, err


def pi_log_dates(start, end):
    """UTC dates of helm/AIS files that can overlap [start, end], plus 2 days before start.

    Helm and AIS logs are named by UTC date and roll at 7 PM ET. start/end are
    converted to ET before fetch, so using end.date() alone misses the next
    UTC-dated file after 7 PM ET.
    """
    start_utc = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    d = (start_utc - timedelta(days=2)).date()
    last = end_utc.date()
    days = []
    while d <= last:
        days.append(d)
        d = d + timedelta(days=1)
    return days


def fetch_from_pi(start, end):
    """Refresh local cache from the Pi (read-only: cat / Python stdout only)."""
    (CACHE / "ais").mkdir(parents=True, exist_ok=True)
    (CACHE / "helm").mkdir(parents=True, exist_ok=True)
    days = pi_log_dates(start, end)

    for day in days:
        name = day.isoformat()
        dest = CACHE / "ais" / f"{name}.csv"
        log(f"  ssh AIS {name}")
        code, out, err = _ssh_run(f"test -f ~/ais-log/{name}.csv && cat ~/ais-log/{name}.csv", timeout_s=120)
        if code == 0 and len(out) > 80:
            dest.write_bytes(out)
            log(f"    wrote {dest} ({len(out)} bytes)")
        else:
            log(f"    skip AIS {name} (rc={code} {(err or '').strip()[:140]})")

    helm_py = (
        "import csv,sys\n"
        "from pathlib import Path\n"
        "day=sys.argv[1]\n"
        "want=['utc','awa_deg','aws_kn','hdg_true_deg','sog_kn','depth_bk_ft','lat','lon']\n"
        "header=False\n"
        "for p in sorted(Path.home().glob('helm-log/'+day+'*.csv')):\n"
        "    with p.open(newline='') as f:\n"
        "        r=csv.DictReader(f)\n"
        "        if not r.fieldnames: continue\n"
        "        if not header:\n"
        "            print(','.join(want)); header=True\n"
        "        for row in r:\n"
        "            print(','.join(str(row.get(c) or '') for c in want))\n"
    )
    # days is already UTC-dated and padded; fetch every helm file in that set
    helm_days = days
    for day in helm_days:
        name = day.isoformat()
        dest = CACHE / "helm" / f"{name}.csv"
        log(f"  ssh helm {name}")
        # stdin to `python3 -` so newlines in the script are not eaten by a remote shell
        code, out, err = _ssh_run(["python3", "-", name], timeout_s=150, stdin=helm_py.encode("utf-8") if False else helm_py)
        if code == 0 and len(out) > 80:
            dest.write_bytes(out)
            log(f"    wrote {dest} ({len(out)} bytes)")
        else:
            log(f"    skip helm {name} (rc={code} {(err or '').strip()[:200]})")


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Storm Report chart (style C, AIS-triangle icons).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 storm_charts.py\n"
            "  python3 storm_charts.py "
            "--end 2026-11-17T16:56:50-05:00 --helm w.csv --no-ssh\n"
            "  python3 storm_charts.py --end 20261117_1656 --hours 8 --helm w.csv --no-ssh\n"
        ),
    )
    p.add_argument("--end", default="now", help="Window end: 'now', ISO-8601, or YYYYMMDD_HHMM (ET). Default now.")
    p.add_argument("--start", help="Window start (ISO or YYYYMMDD_HHMM). Overrides --hours.")
    p.add_argument("--hours", type=float, default=8.0, help="Hours before --end when --start is omitted. Default 8.")
    p.add_argument("--helm", action="append", default=[], help="Local helm CSV (repeatable). Slim or full Pi format, or w.csv.")
    p.add_argument("--ais", action="append", default=[], help="Local AIS CSV (repeatable). Also reads --ais-dir.")
    p.add_argument("--ais-dir", default=str(CACHE / "ais"), help="Directory of daily AIS CSVs for history / arrivals.")
    p.add_argument("--no-ssh", action="store_true", help="Do not contact the Pi; use local files and the cache only.")
    p.add_argument("--out-dir", default=str(HERE), help="Directory for storm_chart_*.png and storm_ais_*.json/txt.")
    p.add_argument(
        "--style",
        choices=["lines", "heat", "both"],
        default="lines",
        help="Position display: Aqua Map-style track lines (default), sitting heat maps, or both (side-by-side compare).",
    )
    return p.parse_args(argv)


def discover_ais_paths(args):
    paths = []
    for a in args.ais:
        p = Path(a)
        if not p.is_absolute():
            p = HERE / p
        paths.append(p)
    d = Path(args.ais_dir)
    if d.is_dir():
        paths.extend(sorted(d.glob("*.csv")))
    for p in sorted(HERE.glob("ais_tracks_*.csv")):
        paths.append(p)
    out, seen = [], set()
    for p in paths:
        if p.exists() and p.resolve() not in seen:
            seen.add(p.resolve())
            out.append(p)
    return out


def discover_helm_paths(args):
    paths = []
    for a in args.helm:
        p = Path(a)
        if not p.is_absolute():
            p = HERE / p
        paths.append(p)
    c = CACHE / "helm"
    if c.is_dir():
        paths.extend(sorted(c.glob("*.csv")))
    if not args.helm and (HERE / "w.csv").exists():
        paths.append(HERE / "w.csv")
    out, seen = [], set()
    for p in paths:
        if p.exists() and p.resolve() not in seen:
            seen.add(p.resolve())
            out.append(p)
    return out


def build_boats(ais_hist, end, start, wind_from, own, prev_json, now_et, dims_cache=None):
    prev_boats = (prev_json or {}).get("boats") or {}
    mmsis = set(ais_hist.mmsi.unique()) if not ais_hist.empty else set()
    for m, rec in prev_boats.items():
        if rec.get("ais_silent") and not rec.get("left_et"):
            mmsis.add(str(m))
    boats = []
    departed = []
    for mmsi in mmsis:
        g = ais_hist[ais_hist.mmsi == mmsi].sort_values("t") if not ais_hist.empty else pd.DataFrame()
        sit_all = g[(g.pin_nm <= RANGE_NM) & (g.sog_kn.fillna(99) <= SIT_SOG)] if not g.empty else pd.DataFrame()
        sit_win = sit_all[(sit_all.t >= start) & (sit_all.t <= end)] if not sit_all.empty else sit_all
        prev = prev_boats.get(mmsi) or prev_boats.get(str(mmsi))
        g_upto = g[g.t <= end] if not g.empty else g
        if g_upto.empty and prev and prev.get("ais_silent"):
            status = {
                "status": "silent",
                "at": datetime.fromisoformat(prev["ais_off_since_et"]) if prev.get("ais_off_since_et") else end,
                "last": None, "last_sit": None, "age_min": 1e9,
            }
            name = prev.get("name") or mmsi
        elif g_upto.empty:
            continue
        else:
            status = classify_status(g_upto, end)
            names = [n for n in g_upto.name.tolist() if n] if "name" in g_upto.columns else []
            name = names[-1] if names else ""
            name = name or (prev or {}).get("name") or KNOWN.get(mmsi, {}).get("name") or mmsi

        in_window = not sit_win.empty
        left_during = status["status"] == "left" and status["at"] is not None and start <= status["at"] <= end
        silent = status["status"] == "silent" or (
            prev and prev.get("ais_silent") and status["status"] != "left" and not left_during
        )
        if status["status"] == "left" and not left_during and not in_window:
            departed.append({
                "mmsi": mmsi,
                "name": name,
                "left_et": status["at"].isoformat() if status.get("at") is not None else None,
            })
            continue
        if not (in_window or left_during or silent):
            continue

        meta = meta_for(mmsi, name)
        if status.get("last_sit") is not None:
            last_sit = status["last_sit"]
        elif not sit_all.empty:
            upto = sit_all[sit_all.t <= end]
            last_sit = upto.iloc[-1] if not upto.empty else sit_all.iloc[-1]
        elif prev and prev.get("last_x_ft") is not None:
            last_sit = None
        else:
            continue

        if last_sit is not None:
            show = last_steady_sit(sit_all[sit_all.t <= end]) if not sit_all.empty else last_sit
            if show is None:
                show = last_sit
            lx, ly = float(show.x), float(show.y)
            last_t = show.t
            rng = float(np.hypot(lx - own.x_r, ly - own.y_r))
            brg = float((np.degrees(np.arctan2(lx - own.x_r, ly - own.y_r)) + 360) % 360)
        else:
            lx, ly = float(prev["last_x_ft"]), float(prev["last_y_ft"])
            last_t = datetime.fromisoformat(prev["last_seen_et"]) if prev.get("last_seen_et") else end
            rng = float(prev.get("last_range_ft") or np.hypot(lx - own.x_r, ly - own.y_r))
            brg = float(prev.get("last_bearing_deg") or ((np.degrees(np.arctan2(lx - own.x_r, ly - own.y_r)) + 360) % 360))

        hdg = wind_from
        sit_for_fit = sit_cluster(sit_all[sit_all.t <= end]) if not sit_all.empty else sit_all
        rec = None
        use_freeze = silent or (prev and prev.get("uncertainty_frozen") and status["status"] != "left")
        if use_freeze:
            if not sit_for_fit.empty:
                rec = fit_anchor(sit_for_fit, meta["name"], mmsi, wind_from, now_et, prev,
                                 dims=dims_for_mmsi(dims_cache, mmsi))
            elif prev:
                rec = dict(prev)
            if rec:
                rec["uncertainty_frozen"] = True
        elif not sit_for_fit.empty:
            rec = fit_anchor(sit_for_fit, meta["name"], mmsi, wind_from, now_et, prev,
                             dims=dims_for_mmsi(dims_cache, mmsi))

        if rec and rec.get("position_frame") == "bow" and not sit_for_fit.empty:
            d = rec.get("ais_dims") or dims_for_mmsi(dims_cache, mmsi) or {}
            # Reconstruct a dims dict apply_bow_shift understands.
            dims = {
                "broadcast": True,
                "from_bow_ft": d.get("from_bow_ft"),
                "from_center_ft": d.get("from_center_ft"),
            }
            if dims_are_usable(dims):
                sit_for_fit, _sh = apply_bow_shift(sit_for_fit, dims, cx=rec.get("x_ft"), cy=rec.get("y_ft"), n_iter=2)
                last_bow = sit_for_fit.iloc[-1]
                if last_sit is not None and hasattr(last_t, "timestamp"):
                    dt = abs((last_bow.t - last_t).total_seconds())
                else:
                    dt = 0
                if dt <= 600:
                    lx, ly = float(last_bow.x), float(last_bow.y)
                    rng = float(np.hypot(lx - own.x_r, ly - own.y_r))
                    brg = float((np.degrees(np.arctan2(lx - own.x_r, ly - own.y_r)) + 360) % 360)
                    if "hdg_used_deg" in sit_for_fit.columns and pd.notna(last_bow.hdg_used_deg):
                        hdg = float(last_bow.hdg_used_deg)

        drag = None
        if rec and status["status"] == "present" and not silent:
            drag = drag_flag(sit_win if not sit_win.empty else sit_for_fit, rec, wind_from)

        arrival = find_arrival(ais_hist, mmsi) if not ais_hist.empty else None
        change = None
        if not sit_win.empty:
            bins = median_bins_30(sit_win)
            if len(bins) >= 2:
                dx, dy = float(bins.x.iloc[-1] - bins.x.iloc[0]), float(bins.y.iloc[-1] - bins.y.iloc[0])
                dist = math.hypot(dx, dy)
                brg_c = (math.degrees(math.atan2(dx, dy)) + 360) % 360
                dw = downwind_component(dx, dy, wind_from)
                change = f"moved {dist:.0f} ft {dir_label(brg_c)} (downwind {dw:+.0f} ft)"

        upw = is_upwind(lx, ly, own.x_r, own.y_r, wind_from)
        st = status["status"]
        if silent and st != "left":
            st = "silent"
        elif left_during:
            st = "left"
        elif in_window and st not in ("present", "left", "silent"):
            st = "present"
        if st not in ("present", "left", "silent"):
            continue

        boats.append({
            "mmsi": mmsi, "name": meta["name"], "color": meta["color"], "cmap": meta["cmap"],
            "status": st, "last_x": lx, "last_y": ly, "last_t": last_t, "hdg": hdg,
            "range_ft": rng, "bearing_deg": brg, "upwind": upw,
            "sit": sit_for_fit, "sit_win": sit_win, "anchor": rec, "drag": drag,
            "arrival": arrival,
            "arrival_stamp": (f"arrived {stamp_time(arrival['arrived'], end)}" if arrival else None),
            "left_stamp": (stamp_time(status["at"], end) if st == "left" and status.get("at") is not None else None),
            "left_at": (status["at"] if st == "left" and status.get("at") is not None else None),
            "silent_stamp": (stamp_time(status["at"], end) if st == "silent" and status.get("at") is not None else None),
            "change": change, "prev": prev,
        })
    return boats, departed



def offset_footnote_lines(boats, our_anchor=None):
    """Three compact status-box footnote lines."""
    applied, missing = [], []
    for b in boats or []:
        rec = b.get("anchor") or {}
        name = b.get("name") or rec.get("name") or "?"
        if rec.get("position_frame") == "bow":
            src = (rec.get("ais_dims") or {}).get("heading_source")
            if src == "rode_bearing":
                applied.append(f"{name} offsets applied (rode bearing; no heading)")
            elif src == "broadcast":
                applied.append(f"{name} offsets applied (broadcast heading)")
            else:
                applied.append(f"{name} offsets applied")
        else:
            missing.append(f"{name} offsets unavailable")
    u = None
    if our_anchor:
        u = (our_anchor.get("uncertainty_ft") or {}).get("approx_95_ft")
    if u is not None:
        mid = f"Dashed circle = average swing.  Boat dashboard 95% is {u:.0f} ft (20-min block bootstrap + ±2 ft roller-offset error)."
    else:
        mid = "Dashed circle = average swing.  Boat dashboard 95% from 20-min block bootstrap + ±2 ft roller-offset error."
    third = ""
    if applied and missing:
        third = "; ".join(applied) + ".  " + "; ".join(missing) + "."
    elif applied:
        third = "; ".join(applied) + "."
    elif missing:
        third = "; ".join(missing) + "."
    else:
        third = "AIS antenna offsets used when a boat broadcasts them."
    return [
        "X with oval = estimated anchor, 95% uncertainty.  Small plain X = known within 10 ft at 95%.",
        mid,
        third,
    ]


def _offset_footnote_text(boats, our_anchor=None):
    return " ".join(offset_footnote_lines(boats, our_anchor)[1:])


def persist_anchors(boats, departed, path, wind, window, now_et):
    prev = {}
    if path.exists():
        try:
            prev = json.loads(path.read_text())
        except Exception:
            prev = {}
    out_boats = dict(prev.get("boats") or {})
    for d in departed or []:
        if d["mmsi"] not in out_boats:
            continue
        rec = dict(out_boats[d["mmsi"]])
        rec["ais_silent"] = False
        rec["uncertainty_frozen"] = False
        rec["ais_off_since_et"] = None
        rec["left_et"] = d.get("left_et")
        out_boats[d["mmsi"]] = rec
    for b in boats:
        rec = dict(b.get("anchor") or {})
        rec["name"] = b["name"]
        rec["mmsi"] = b["mmsi"]
        rec["last_seen_et"] = b["last_t"].isoformat() if hasattr(b["last_t"], "isoformat") else str(b["last_t"])
        rec["last_x_ft"] = round(b["last_x"], 2)
        rec["last_y_ft"] = round(b["last_y"], 2)
        rec["last_range_ft"] = round(b["range_ft"], 1)
        rec["last_bearing_deg"] = round(b["bearing_deg"], 1)
        rec["ais_silent"] = b["status"] == "silent"
        rec["uncertainty_frozen"] = bool(b["status"] == "silent" or rec.get("uncertainty_frozen"))
        rec["ais_off_since_et"] = rec["last_seen_et"] if b["status"] == "silent" else None
        rec["left_et"] = None
        if b["status"] == "left":
            rec["left_et"] = b["left_at"].isoformat() if b.get("left_at") is not None else rec["last_seen_et"]
            rec["ais_silent"] = False
            rec["uncertainty_frozen"] = False
            rec["ais_off_since_et"] = None
        if b.get("arrival"):
            rec["arrived_et"] = b["arrival"]["arrived"].isoformat()
        out_boats[b["mmsi"]] = rec
    doc = {
        "updated_et": now_et.isoformat(),
        "window_et": {"start": window[0].isoformat(), "end": window[1].isoformat()},
        "wind_from_deg": round(wind["from_deg"], 1),
        "estimated_scope_ft_fallback": SCOPE_ASSUMED_FT,
        "scope_note": (
            "Fallback scope is 120 ft, near Boat dashboard's observed 119 ft median roller "
            "distance from the Aqua Map pin in the same wind and depth. Other boats' chain is not known."
        ),
        "antenna_offset_note": _offset_footnote_text(boats),
        "boats": out_boats,
    }
    path.write_text(json.dumps(doc, indent=2))
    log(f"wrote {path}")
    return doc


def main(argv=None):
    args = parse_args(argv)
    end = parse_when(args.end)
    start = parse_when(args.start, default=None) if args.start else end - timedelta(hours=args.hours)
    if start.tzinfo is None:
        start = start.replace(tzinfo=ET)
    start, end = start.astimezone(ET), end.astimezone(ET)
    now_et = datetime.now(ET)
    log(f"window {fmt_clock_day(start)} – {fmt_clock_day(end)} ET")
    if not args.no_ssh:
        log("fetching latest AIS and helm from the Pi (read-only)")
        try:
            fetch_from_pi(start, end)
        except Exception as exc:
            log(f"  ssh fetch failed ({exc}); using local cache")

    helm_paths = discover_helm_paths(args)
    ais_paths = discover_ais_paths(args)
    if not helm_paths:
        raise SystemExit("No helm data. Pass --helm FILE or allow SSH to the Pi.")
    helm_all = load_helm_sources(helm_paths)
    if helm_all.empty:
        raise SystemExit("Helm files were empty or unreadable.")
    helm_win = helm_all[(helm_all.t >= start) & (helm_all.t <= end)]
    if helm_win.empty:
        helm_win = helm_all[(helm_all.t >= start) & (helm_all.t <= helm_all.t.iloc[-1])]
        if helm_win.empty:
            raise SystemExit(f"No helm rows in {start} – {end}")
        log(f"  note: no helm at exact end; using last helm {fmt_clock(helm_win.t.iloc[-1])}")
    last = helm_win.iloc[-1]
    wind = wind_from_helm(helm_win, end)
    depth_now = float(last.depth) + DRAFT_FT if pd.notna(last.depth) else float("nan")
    log(f"  last helm {fmt_clock(last.t)}  heading {last.hdg:.0f}°  now {wind.get('now_label', wind['label'])}  depth {depth_now:.1f} ft actual")
    log(
        f"  window wind: {wind['label']}"
        + (f"  ({wind['n_bins']} 10-min avgs)" if wind.get("n_bins") else "")
    )

    ais_hist = load_ais_sources(ais_paths)
    if ais_hist.empty:
        log("  warning: no AIS rows loaded")

    dims_cache = load_ais_dims()
    if not args.no_ssh:
        try:
            mmsis = []
            if not ais_hist.empty:
                mmsis = [str(m) for m in ais_hist.mmsi.unique()]
            dims_cache, added = poll_missing_ais_dims(dims_cache, mmsis, now_et)
            if added:
                log(f"  AIS dims newly cached: {', '.join(added)}")
        except Exception as exc:
            log(f"  AIS dims poll failed ({exc}); using {DIMS_PATH} as-is")
    else:
        log(f"  AIS dims from cache ({len((dims_cache.get('vessels') or {}))} vessels)")

    prev_path = HERE / "other_anchors.json"
    if prev_path.exists():
        bak = HERE / f"other_anchors.json.bak{now_et.strftime('%H%M')}"
        if not bak.exists():
            bak.write_text(prev_path.read_text())
    prev_json = json.loads(prev_path.read_text()) if prev_path.exists() else {}

    our_anchor = fit_our_swing_anchor(helm_all, end)
    if our_anchor:
        log(
            f"  our anchor {our_anchor['lat']:.7f},{our_anchor['lon']:.7f}  "
            f"fit {our_anchor['radius_fit_ft']:.1f} ft, mean {our_anchor.get('radius_mean_ft', our_anchor['radius_fit_ft']):.1f} ft, "
            f"p95 {our_anchor['radius_envelope_ft']:.0f} ft, rms {our_anchor['residual_rms_ft']:.1f} ft, "
            f"arc {our_anchor['arc_width_deg']:.0f}°, 95% unc {uncertainty_95_ft(our_anchor):.0f} ft"
        )
        (HERE / "our_anchor.json").write_text(json.dumps(our_anchor, indent=2))
        log(f"  wrote {HERE / 'our_anchor.json'}")
    else:
        log("  our anchor: circle fit not available")

    helm_sit = helm_all[(helm_all.t >= BOAT_ARRIVED) & (helm_all.t <= end)].dropna(subset=["lat", "lon", "hdg"])

    boats, departed = build_boats(ais_hist, end, start, wind["from_deg"], last, prev_json, now_et, dims_cache=dims_cache)
    wind["frame_from_deg"] = wind_axis_deg(helm_win, fallback=wind["from_deg"])
    log(f"  boats on chart: {len(boats)}")
    for b in boats:
        rec = b.get("anchor") or {}
        extra = ""
        if rec:
            u95 = uncertainty_95_ft(rec)
            frame = rec.get("position_frame") or "antenna"
            rmean = rec.get("radius_mean_ft")
            extra = f"  {frame}  mean r {rmean} ft  95% {u95} ft" if rmean is not None else f"  {frame}  95% {u95} ft"
            if rec.get("method"):
                extra += f"  {rec['method']}"
        log(
            f"    {b['name']:14s}  {b['status']:7s}  {b['range_ft']:.0f} ft {b['bearing_deg']:.0f}°"
            + extra
            + (f"  {b['drag']['label']}" if b.get("drag") else "")
            + (f"  {b['arrival_stamp']}" if b.get("arrival_stamp") else "  (arrival unknown)")
            + ("  UPWIND" if b.get("upwind") else "")
        )

    boat_arr = boat_arrival_track(helm_all)
    if boat_arr:
        log(f"  Boat dashboard arrival track: arrived {stamp_time(boat_arr['arrived'], end)}, {len(boat_arr['x'])} pts")
    else:
        log("  Boat dashboard arrival track: not in the loaded helm (no track)")

    persist_anchors(boats, departed, prev_path, wind, (start, end), now_et)

    land = S.load_land()
    out_dir = Path(args.out_dir)
    tag = end.strftime("%Y%m%d_%H%M")
    extent = field_extent(helm_sit if len(helm_sit) else helm_win, boats, last, wind["frame_from_deg"], land=land, our_anchor=our_anchor)
    log(f"  frame {extent[1]-extent[0]:.0f} x {extent[3]-extent[2]:.0f} ft  upwind axis {wind['frame_from_deg']:03.0f}°")

    def render_one(style, path):
        fig = plt.figure(figsize=(8.0, 8.4), dpi=150, facecolor=PAPER["face"])
        draw_chart(
            fig, [0.03, 0.03, 0.94, 0.94], helm_win, last, wind, boats, land,
            boat_arr=boat_arr, style=style, extent=extent,
            our_anchor=our_anchor, helm_sit=helm_sit,
        )
        fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)
        log(f"wrote {path}  {path.stat().st_size} bytes")
        return path

    styles = ["lines", "heat"] if args.style == "both" else [args.style]
    written = {s: render_one(s, out_dir / f"storm_chart_{tag}_{s}.png") for s in styles}
    png = written.get("lines") or written.get("heat")
    if "lines" in written and "heat" in written:
        cmp_path = out_dir / f"compare_{tag}.png"
        img_l = plt.imread(written["lines"])
        img_h = plt.imread(written["heat"])
        fig, axes = plt.subplots(1, 2, figsize=(15.2, 7.8), dpi=140, facecolor="white")
        for ax, img, title in (
            (axes[0], img_l, "Track lines"),
            (axes[1], img_h, "Heat map"),
        ):
            ax.imshow(img)
            ax.set_title(title, fontsize=13, fontweight="bold", pad=8, color="#2a2418")
            ax.axis("off")
        fig.suptitle(
            f"Storm Report  ·  {fmt_clock_day(end)} ET  ·  same window and framing",
            fontsize=11, color="#2a2418", y=0.98,
        )
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        fig.savefig(cmp_path, dpi=140, facecolor="white")
        plt.close(fig)
        log(f"wrote {cmp_path}  {cmp_path.stat().st_size} bytes")

    def sort_key(b):
        flag = 0 if (b.get("upwind") and (b.get("drag") or b["status"] == "silent")) else 1
        return (flag, 0 if b.get("drag") else 1, 0 if b["status"] == "silent" else 1, b["name"])

    payload_boats = []
    for b in sorted(boats, key=sort_key):
        payload_boats.append({
            "name": b["name"], "mmsi": b["mmsi"], "status": b["status"],
            "range_ft": round(b["range_ft"], 1), "bearing_deg": round(b["bearing_deg"], 1),
            "position_change": b.get("change"),
            "shifted": (b["drag"]["label"] if b.get("drag") else None),
            "upwind": bool(b.get("upwind")),
            "left": b.get("left_stamp"),
            "ais_off": b["status"] == "silent",
            "ais_off_flag": (
                f"{b['name']} AIS off since {b['silent_stamp']}, last seen {b['range_ft']:.0f} ft {b['bearing_deg']:.0f}°"
                + (" (upwind)" if b.get("upwind") else "")
                if b["status"] == "silent" else None
            ),
            "arrived": (stamp_time(b["arrival"]["arrived"], end) if b.get("arrival") else None),
            "anchor": (
                {
                    "x_ft": b["anchor"]["x_ft"], "y_ft": b["anchor"]["y_ft"],
                    "method": b["anchor"]["method"],
                    "uncertainty_ft": b["anchor"]["uncertainty_ft"],
                    "frozen": b["anchor"].get("uncertainty_frozen", False),
                    "n_fixes": b["anchor"].get("n_fixes"),
                    "arc_width_deg": b["anchor"].get("arc_width_deg"),
                } if b.get("anchor") else None
            ),
        })
    depth = float(last.depth) + DRAFT_FT if pd.notna(last.depth) else None
    upwind_boats = [b["name"] for b in boats if b.get("upwind")]
    payload = {
        "end_stamp": fmt_clock_day(end),
        "generated_et": now_et.isoformat(),
        "window_et": {
            "start": start.isoformat(), "end": end.isoformat(),
            "start_stamp": fmt_clock_day(start), "end_stamp": fmt_clock_day(end),
        },
        "wind": wind,
        "own": {
            "time_et": last.t.isoformat(),
            "heading_deg": round(float(last.hdg), 1),
            "depth_actual_ft": None if depth is None else round(depth, 2),
            "depth_line": f"depth {depth:.1f} ft" if depth is not None else "depth n/a",
            "range_ft": (
                round(math.hypot(float(last.x_r) - our_anchor["x_ft"], float(last.y_r) - our_anchor["y_ft"]), 1)
                if our_anchor else round(float(last.dist), 1)
            ),
            "bearing_deg": (
                round((math.degrees(math.atan2(float(last.x_r) - our_anchor["x_ft"], float(last.y_r) - our_anchor["y_ft"])) + 360) % 360, 1)
                if our_anchor else round(float(last.brg), 1)
            ),
            "anchor": our_anchor,
        },
        "upwind_line": "No boats upwind" if not upwind_boats else "Upwind: " + ", ".join(upwind_boats),
        "boats": payload_boats,
        "chart": str(png),
    }
    write_ais_report(out_dir / f"storm_ais_{tag}.json", out_dir / f"storm_ais_{tag}.txt", payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
