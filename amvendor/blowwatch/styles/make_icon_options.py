#!/usr/bin/env python3
"""Icon option sheet + drag demo for Storm Report style C (new layout).

Main map: all AIS boats that were inside 0.5 nm, heat maps, inferred anchors.
Inset: zoomed Boat dashboard (alarm, sit-density, distance line). No overview locator.
Compass rose on the main map. Demo drag highlight is a clearly marked fictional boat.
"""
from __future__ import annotations
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.abspath(__file__)))))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config


import json
import math
import pickle
import sys
import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import (
    Circle,
    Ellipse,
    FancyArrowPatch,
    FancyBboxPatch,
    Polygon as MPoly,
    Rectangle,
    Wedge,
)
from matplotlib.path import Path as MPath
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter
from shapely.geometry import box as ShapelyBox
from zoneinfo import ZoneInfo

# Reuse land / helpers from the style-C samples
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles") if os.path.basename(os.path.dirname(os.path.abspath(__file__))) != "styles" else os.path.dirname(os.path.abspath(__file__)))
import make_style_samples as S

HERE = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'blowwatch'
OUT = HERE / "styles"
ET = ZoneInfo("America/Nassau")
FT = 3.280839895
R_EARTH = 6371008.8
NM_FT = 6076.12
AM_LAT, AM_LON = float(_boat_config.get("BOAT_DEFAULT_LAT")), float(_boat_config.get("BOAT_DEFAULT_LON"))
AM_R = 160.0
RODE_FT = 125.0
WIND_FROM = 67.0
WIND_LABEL = "067° 23 kn g37"
DRAFT_FT = 4.5
SCOPE_ASSUMED_FT = 120.0  # near Boat dashboard's observed 119 ft median in the same wind
UPWIND = np.array([np.sin(np.radians(WIND_FROM)), np.cos(np.radians(WIND_FROM))])
DOWNWIND = -UPWIND

# Inset (Boat dashboard close-up), feet from the Aqua Map pin
IXMIN, IXMAX = -230.0, 190.0
IYMIN, IYMAX = -260.0, 190.0

BOAT_META = {
    "000000002": dict(name="NEIGHBOR 1", color="#2a6f97", cmap="neighbor1", still=True),
    "000000015": dict(name="NEIGHBOR 14", color="#0a7a6a", cmap="neighbor14", still=False, left="12:59 PM"),
    "000000003": dict(name="NEIGHBOR 2", color="#6b3fa0", cmap="neighbor2", still=False, left="1:24 PM"),
    "000000012": dict(name="NEIGHBOR 11", color="#b36b00", cmap="sample-color-a", still=False, left="2:01 PM"),
}

CMAPS = {
    "boat": LinearSegmentedColormap.from_list(
        "boat",
        [(0.0, (1, 1, 1, 0)), (0.08, "#fff3b0"), (0.35, "#f4a261"), (0.65, "#e76f51"), (1.0, "#9d0208")],
    ),
    "neighbor1": LinearSegmentedColormap.from_list(
        "neighbor1",
        [(0.0, (1, 1, 1, 0)), (0.10, "#cfe8f7"), (0.4, "#5fa8d3"), (0.75, "#1b6ca8"), (1.0, "#0b3c63")],
    ),
    "neighbor14": LinearSegmentedColormap.from_list(
        "neighbor14",
        [(0.0, (1, 1, 1, 0)), (0.10, "#c8f0e8"), (0.4, "#4fc1a6"), (0.75, "#1a8a74"), (1.0, "#0b4f43")],
    ),
    "neighbor2": LinearSegmentedColormap.from_list(
        "neighbor2",
        [(0.0, (1, 1, 1, 0)), (0.10, "#ead6f7"), (0.4, "#b07cc6"), (0.75, "#7a3ea0"), (1.0, "#4a1f6b")],
    ),
    "sample-color-a": LinearSegmentedColormap.from_list(
        "sample-color-a",
        [(0.0, (1, 1, 1, 0)), (0.10, "#ffe6b0"), (0.4, "#f0b429"), (0.75, "#c47c00"), (1.0, "#7a4a00")],
    ),
    "demo": LinearSegmentedColormap.from_list(
        "demo",
        [(0.0, (1, 1, 1, 0)), (0.10, "#ffd0d0"), (0.4, "#ff6b6b"), (0.75, "#d00000"), (1.0, "#7a0000")],
    ),
}

PAPER = dict(water="#e7f1f5", land="#f6ead0", coast="#3a3224", face="#f3ead8")


def halo(c="white", lw=2.6):
    return [pe.withStroke(linewidth=lw, foreground=c, joinstyle="round")]


def xy_to_ll(x, y):
    lat = AM_LAT + np.degrees(y / FT / R_EARTH)
    lon = AM_LON + np.degrees(x / FT / R_EARTH / np.cos(np.radians(AM_LAT)))
    return float(lat), float(lon)


def body_to_world(x, y, hdg, pts):
    return S.body_to_world(x, y, hdg, pts)


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def load_helm():
    df = S.load_helm()
    return df


def load_ais():
    p = HERE / "ais_tracks_20261117_1656.csv"
    df = pd.read_csv(p)
    df["t"] = pd.to_datetime(df.utc, utc=True, format="ISO8601").dt.tz_convert(ET)
    df["mmsi"] = df.mmsi.astype(str)
    x, y = S.xy_ft(df.lat.values, df.lon.values)
    df["x"], df["y"] = x, y
    return df


def sitting(df):
    return df[(df.range_nm <= 0.5) & (df.sog_kn.fillna(99) <= 1.5)].sort_values("t")


# ---------------------------------------------------------------------------
# Anchor inference
# ---------------------------------------------------------------------------
def kasa_circle(x, y):
    A = np.c_[2 * x, 2 * y, np.ones(len(x))]
    b = x * x + y * y
    try:
        c, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy, k = c
    r2 = k + cx * cx + cy * cy
    if r2 <= 0:
        return None
    return float(cx), float(cy), float(np.sqrt(r2))


def arc_width_deg(x, y, cx, cy):
    brg = (np.degrees(np.arctan2(x - cx, y - cy)) + 360) % 360
    ang = np.radians(brg)
    mean = math.atan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
    d = (brg - (np.degrees(mean) + 360) % 360 + 180) % 360 - 180
    return float(d.max() - d.min()) if len(d) else 0.0


def axis_std(x, y, axis_unit):
    m = np.array([np.median(x), np.median(y)])
    p = np.c_[x - m[0], y - m[1]]
    return float(np.std(p @ axis_unit))


def fit_anchor(sit, name, mmsi):
    """Fit a swing-arc center, or fall back to median + assumed scope upwind."""
    x, y = sit.x.values.astype(float), sit.y.values.astype(float)
    mx, my = float(np.median(x)), float(np.median(y))
    n = len(sit)
    t0, t1 = sit.t.iloc[0], sit.t.iloc[-1]
    std_up = axis_std(x, y, UPWIND)
    std_cross = axis_std(x, y, np.array([-UPWIND[1], UPWIND[0]]))
    fit = kasa_circle(x, y) if n >= 8 else None
    use_fallback = True
    reason = "swing arc too narrow for a stable circle fit"
    if fit:
        cx, cy, r = fit
        up = (cx - mx) * UPWIND[0] + (cy - my) * UPWIND[1]
        dist = np.hypot(x - cx, y - cy)
        rms = float(np.sqrt(np.mean((dist - r) ** 2)))
        # Require: center upwind, plausible rode, and a useful arc
        # (Kåsa often returns a tight circle around a blob, not a rode.)
        arc_about_fit = arc_width_deg(x, y, cx, cy)
        if up > 20 and 70 <= r <= 250 and rms < 20 and n >= 40:
            # none of today's boats pass this — kept for later wider swings
            use_fallback = False
            lat, lon = xy_to_ll(cx, cy)
            return {
                "name": name,
                "mmsi": mmsi,
                "n_fixes": int(n),
                "time_span_et": {"start": t0.isoformat(), "end": t1.isoformat()},
                "method": "least_squares_circle_upwind_constrained",
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "x_ft": round(cx, 2),
                "y_ft": round(cy, 2),
                "radius_ft": round(r, 2),
                "residual_rms_ft": round(rms, 2),
                "arc_width_deg": round(arc_about_fit, 1),
                "uncertainty_ft": {
                    "upwind": round(max(25.0, 3 * rms + 15), 1),
                    "crosswind": round(max(20.0, 2 * std_cross + 15), 1),
                    "major_axis_deg": WIND_FROM,
                },
                "antenna_offset": "unknown; estimate is to the reported AIS position, not the bow",
                "notes": reason if use_fallback else "Circle fit accepted (center upwind, rode in a plausible range).",
            }

    # Fallback: median sitting position, shifted upwind by assumed scope
    cx = mx + SCOPE_ASSUMED_FT * UPWIND[0]
    cy = my + SCOPE_ASSUMED_FT * UPWIND[1]
    lat, lon = xy_to_ll(cx, cy)
    arc = arc_width_deg(x, y, cx, cy)
    ri = np.hypot(x - cx, y - cy)
    rms = float(np.sqrt(np.mean((ri - SCOPE_ASSUMED_FT) ** 2)))
    return {
        "name": name,
        "mmsi": mmsi,
        "n_fixes": int(n),
        "time_span_et": {"start": t0.isoformat(), "end": t1.isoformat()},
        "method": "fallback_median_upwind_scope",
        "lat": round(lat, 7),
        "lon": round(lon, 7),
        "x_ft": round(float(cx), 2),
        "y_ft": round(float(cy), 2),
        "scope_assumed_ft": SCOPE_ASSUMED_FT,
        "residual_rms_ft": round(rms, 2),
        "arc_width_deg": round(arc, 1),
        "uncertainty_ft": {
            "upwind": 80.0,
            "crosswind": round(max(25.0, 2 * std_cross + 15), 1),
            "major_axis_deg": WIND_FROM,
        },
        "antenna_offset": "unknown; estimate is to the reported AIS position, not the bow",
        "notes": (
            f"Swing arc too narrow ({arc:.0f}°) for a stable circle fit. "
            f"Anchor is the median AIS position shifted {SCOPE_ASSUMED_FT:.0f} ft upwind "
            f"(067°), using {SCOPE_ASSUMED_FT:.0f} ft because that is close to Boat dashboard's "
            f"observed 119 ft median distance from the Aqua Map pin in the same anchorage "
            f"and wind. Other boats' rode is not known, so uncertainty is large."
        ),
    }


def build_anchors(ais):
    boats = {}
    for mmsi, meta in BOAT_META.items():
        g = ais[ais.mmsi == mmsi].sort_values("t")
        sit = sitting(g)
        if sit.empty:
            continue
        boats[mmsi] = fit_anchor(sit, meta["name"], mmsi)
    rec = {
        "generated_et": "2026-11-17T16:56:50-05:00",
        "window_et": {
            "start": "2026-11-17T11:53:00-05:00",
            "end": "2026-11-17T16:56:50-05:00",
        },
        "wind_from_deg": WIND_FROM,
        "estimated_scope_ft_fallback": SCOPE_ASSUMED_FT,
        "scope_note": (
            "Fallback scope is 120 ft, near Boat dashboard's observed 119 ft median roller "
            "distance from the Aqua Map pin in the same wind and depth. Other boats' "
            "chain is not known."
        ),
        "antenna_offset_note": (
            "AIS antenna offset is unknown for other boats; estimates refer to the "
            "reported AIS position, not the bow."
        ),
        "boats": boats,
    }
    path = HERE / "other_anchors.json"
    path.write_text(json.dumps(rec, indent=2))
    print("wrote", path)
    return rec


# ---------------------------------------------------------------------------
# Icons — bold vector paths, no faint lines
# ---------------------------------------------------------------------------
def _poly(ax, world, fc, ec, lw, z=10):
    ax.add_patch(
        MPoly(world, closed=True, facecolor=fc, edgecolor=ec, linewidth=lw, zorder=z, joinstyle="round", capstyle="round")
    )


def icon_teardrop(ax, x, y, hdg, length, fill, edge="white", lw=2.2, z=10):
    """Navionics/Aqua Map-style pointed teardrop; tip at the position, along heading."""
    L, W = length, length * 0.48
    # tip at (0,0), stern a rounded lobe at y=-L
    pts = [(0.0, 0.0)]
    for a in np.linspace(-18, 180 + 18, 22):
        rad = np.radians(a)
        # map 0..180 along a rear circle centered at (0, -0.68 L)
        if a <= 0 or a >= 180:
            # taper toward the tip
            t = (a + 18) / 36 if a <= 0 else 1 - (a - 180) / 36
            pts.append((0.22 * W * np.sign(a if a != 0 else -1) * max(t, 0.15), -0.22 * L * (1 - t * 0.3)))
        else:
            pts.append((0.50 * W * np.sin(rad), -0.68 * L - 0.32 * L * np.cos(rad)))
    # rebuild more cleanly
    pts = [(0.0, 0.15 * L)]  # slight tip ahead of the position
    for a in np.linspace(-28, 208, 28):
        rad = np.radians(a)
        # width envelope: slim at tip, full at 60% aft, round stern
        if a < 0:
            s = (a + 28) / 28
            pts.append((0.18 * W * s, 0.15 * L - 0.35 * L * s))
        elif a > 180:
            s = (208 - a) / 28
            pts.append((-0.18 * W * s, 0.15 * L - 0.35 * L * s))
        else:
            # semicircle stern + sides
            side = np.sin(rad)
            aft = (1 - np.cos(rad)) / 2  # 0 at 0°, 1 at 180°
            yy = 0.15 * L - 0.35 * L - aft * 0.80 * L
            xx = 0.50 * W * side
            pts.append((xx, yy))
    _poly(ax, body_to_world(x, y, hdg, pts), fill, edge, lw, z)
    # thin dark hairline on top of the white outline for punch
    _poly(ax, body_to_world(x, y, hdg, pts), "none", "#111111", max(0.6, lw * 0.28), z + 0.1)


def icon_cat(ax, x, y, hdg, loa, beam, fill="#0b3a5c", edge="white", lw=2.0, z=10):
    """Smooth top-down catamaran, solid fill, white outline, bow marker."""
    hw = max(5.0, 0.22 * beam)  # chunky hulls so the cat reads at small sizes
    xs = beam / 2.0 - hw

    def hull(xc):
        pts = []
        # pointed bow through mid to rounded stern
        for t in np.linspace(0, 1, 16):
            # right side bow→stern
            yy = -t * loa
            # half-width grows quickly then holds, tucks at the stern
            if t < 0.08:
                w = hw * (0.15 + 0.85 * t / 0.08)
            elif t > 0.92:
                w = hw * (1.0 - 0.45 * (t - 0.92) / 0.08)
            else:
                w = hw
            pts.append((xc + w, yy))
        for t in np.linspace(1, 0, 16):
            yy = -t * loa
            if t < 0.08:
                w = hw * (0.15 + 0.85 * t / 0.08)
            elif t > 0.92:
                w = hw * (1.0 - 0.45 * (t - 0.92) / 0.08)
            else:
                w = hw
            pts.append((xc - w, yy))
        return pts

    tramp = [
        (-xs + hw * 0.2, -0.08 * loa),
        (xs - hw * 0.2, -0.08 * loa),
        (xs - hw * 0.2, -0.30 * loa),
        (-xs + hw * 0.2, -0.30 * loa),
    ]
    cabin = [
        (-beam * 0.22, -0.28 * loa),
        (beam * 0.22, -0.28 * loa),
        (beam * 0.24, -0.72 * loa),
        (-beam * 0.24, -0.72 * loa),
    ]
    _poly(ax, body_to_world(x, y, hdg, tramp), fill, edge, lw * 0.7, z)
    _poly(ax, body_to_world(x, y, hdg, hull(-xs)), fill, edge, lw, z)
    _poly(ax, body_to_world(x, y, hdg, hull(xs)), fill, edge, lw, z)
    _poly(ax, body_to_world(x, y, hdg, cabin), _shade(fill, 1.25), edge, lw * 0.8, z + 0.1)
    # bow marker — small gold/white triangle on the centerline
    mark = [(0, 2.0), (2.4, -5.0), (-2.4, -5.0)]
    _poly(ax, body_to_world(x, y, hdg, mark), "#ffe566", edge, 1.2, z + 0.3)


def _shade(hex_color, factor):
    h = hex_color.lstrip("#")
    r, g, b = [max(0, min(255, int(int(h[i : i + 2], 16) * factor))) for i in (0, 2, 4)]
    return f"#{r:02x}{g:02x}{b:02x}"


def icon_triangle(ax, x, y, hdg, size, fill, edge="white", lw=2.0, heading_line=True, z=10):
    """AIS/plotter triangle, center at the position, tip along heading."""
    L, B = size, size * 0.72
    body = [(0, 0.55 * L), (B / 2, -0.45 * L), (-B / 2, -0.45 * L)]
    _poly(ax, body_to_world(x, y, hdg, body), fill, edge, lw, z)
    if heading_line:
        tip = body_to_world(x, y, hdg, [(0, 0.55 * L), (0, 0.55 * L + 0.85 * L)])
        ax.plot(tip[:, 0], tip[:, 1], color=fill, lw=2.4, zorder=z, solid_capstyle="round")
        ax.plot(tip[:, 0], tip[:, 1], color=edge, lw=1.0, zorder=z + 0.1, solid_capstyle="round")


def icon_dot(ax, x, y, hdg, radius, fill, edge="white", lw=2.2, tick=36, z=10):
    ax.add_patch(Circle((x, y), radius, facecolor=fill, edgecolor=edge, lw=lw, zorder=z))
    th = np.radians(hdg)
    ax.plot(
        [x, x + tick * np.sin(th)],
        [y, y + tick * np.cos(th)],
        color=edge, lw=lw + 1.6, zorder=z, solid_capstyle="round",
    )
    ax.plot(
        [x, x + tick * np.sin(th)],
        [y, y + tick * np.cos(th)],
        color=fill, lw=lw, zorder=z + 0.1, solid_capstyle="round",
    )


def anchor_on_disc(ax, x, y, size, fill, disc="white", z=11):
    ax.add_patch(Circle((x, y), 0.85 * size, facecolor=disc, edgecolor=fill, lw=1.8, zorder=z - 0.2))
    _anchor_glyph(ax, x, y, size * 0.78, fill, z=z)


def anchor_plain(ax, x, y, size, fill, z=11):
    _anchor_glyph(ax, x, y, size, fill, z=z, glow=False)


def anchor_haloed(ax, x, y, size, fill="#111", z=11):
    ax.add_patch(Circle((x, y), 0.95 * size, facecolor="#fff8c8", edgecolor="none", alpha=0.7, zorder=z - 0.3))
    ax.add_patch(Circle((x, y), 0.70 * size, facecolor="#ffe566", edgecolor="none", alpha=0.45, zorder=z - 0.2))
    _anchor_glyph(ax, x, y, size, fill, z=z)


def anchor_drop_x(ax, x, y, size, color="#c1121f", z=11):
    ax.add_patch(Circle((x, y), size, facecolor="white", edgecolor=color, lw=2.2, zorder=z))
    s = size * 0.48
    ax.plot([x - s, x + s], [y - s, y + s], color=color, lw=2.2, zorder=z + 0.1, solid_capstyle="round")
    ax.plot([x - s, x + s], [y + s, y - s], color=color, lw=2.2, zorder=z + 0.1, solid_capstyle="round")


def _anchor_glyph(ax, x, y, s, fill, z=11, glow=False):
    """Bold admiralty pictogram, size ≈ overall height in feet."""
    # ring
    ax.add_patch(Circle((x, y + 0.78 * s), 0.16 * s, fill=False, edgecolor=fill, lw=2.0, zorder=z))
    # shank
    ax.add_patch(MPoly(
        [(x - 0.08 * s, y + 0.64 * s), (x + 0.08 * s, y + 0.64 * s),
         (x + 0.08 * s, y - 0.12 * s), (x - 0.08 * s, y - 0.12 * s)],
        closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round",
    ))
    # stock
    ax.add_patch(MPoly(
        [(x - 0.42 * s, y + 0.50 * s), (x + 0.42 * s, y + 0.50 * s),
         (x + 0.42 * s, y + 0.36 * s), (x - 0.42 * s, y + 0.36 * s)],
        closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round",
    ))
    left = [(x, y - 0.05 * s), (x - 0.40 * s, y - 0.28 * s), (x - 0.55 * s, y - 0.66 * s),
            (x - 0.28 * s, y - 0.44 * s), (x, y - 0.16 * s)]
    right = [(x, y - 0.05 * s), (x + 0.40 * s, y - 0.28 * s), (x + 0.55 * s, y - 0.66 * s),
             (x + 0.28 * s, y - 0.44 * s), (x, y - 0.16 * s)]
    for pts in (left, right):
        ax.add_patch(MPoly(pts, closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round"))


def draw_boat_and_anchor(ax, kind, which, x, y, hdg, color, scale="main"):
    """which: 'own' | 'other' | 'pin' (known Boat dashboard pin) | 'est' (inferred)."""
    # sizes in feet (main map is ~3500 ft across; inset ~450 ft)
    if scale == "main":
        tear_L, cat_L, cat_B, tri, dot_r, tick, anc = 100, 110, 58, 90, 28, 62, 40
    else:
        tear_L, cat_L, cat_B, tri, dot_r, tick, anc = 48, 80, 42, 44, 12, 36, 18
        # set 2 is 2× a 40×21 cat in the inset
        if kind == 2:
            cat_L, cat_B = 80, 42

    if which in ("own", "other"):
        fill = "#e0006a" if (kind == 1 and which == "own") else color
        if kind == 1 and which == "own":
            fill = "#e0006a"
        elif kind == 2 and which == "own":
            fill = "#0b3a5c"
        elif kind == 3 and which == "own":
            fill = "#00a651"
        elif kind == 4 and which == "own":
            fill = "#0b3d5c"
        if kind == 1:
            icon_teardrop(ax, x, y, hdg, tear_L, fill)
        elif kind == 2:
            icon_cat(ax, x, y, hdg, cat_L, cat_B, fill=fill)
        elif kind == 3:
            icon_triangle(ax, x, y, hdg, tri, fill, heading_line=(which == "own"))
        else:
            icon_dot(ax, x, y, hdg, dot_r, fill, tick=tick)
    else:
        # anchor marker
        if kind == 1:
            anchor_on_disc(ax, x, y, anc, fill=color if which == "est" else "#1a1a1a", disc="white")
        elif kind == 2:
            anchor_plain(ax, x, y, anc, fill=color if which == "est" else "#1a1a1a")
        elif kind == 3:
            anchor_drop_x(ax, x, y, anc * 0.85, color=color if which == "est" else "#c1121f")
        else:
            anchor_haloed(ax, x, y, anc, fill=color if which == "est" else "#111")


# ---------------------------------------------------------------------------
# Heat map
# ---------------------------------------------------------------------------
def draw_heat(ax, xs, ys, cmap, z=5, sigma_ft=45, pad=160):
    """Sitting-density blob. sigma_ft is the Gaussian kernel in feet."""
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    if len(xs) < 3:
        return
    hxmin, hxmax = float(xs.min()) - pad, float(xs.max()) + pad
    hymin, hymax = float(ys.min()) - pad, float(ys.max()) + pad
    minspan = max(6 * sigma_ft, 90)
    if hxmax - hxmin < minspan:
        mid = 0.5 * (hxmin + hxmax)
        hxmin, hxmax = mid - minspan / 2, mid + minspan / 2
    if hymax - hymin < minspan:
        mid = 0.5 * (hymin + hymax)
        hymin, hymax = mid - minspan / 2, mid + minspan / 2
    ft_per_bin = 8.0
    nx = max(24, int(round((hxmax - hxmin) / ft_per_bin)))
    ny = max(24, int(round((hymax - hymin) / ft_per_bin)))
    H, xe, ye = np.histogram2d(xs, ys, bins=[nx, ny], range=[[hxmin, hxmax], [hymin, hymax]])
    H = gaussian_filter(H, sigma=sigma_ft / ft_per_bin)
    if not np.any(H > 0):
        return
    cutoff = np.percentile(H[H > 0], 8)
    Hm = np.ma.masked_where(H < cutoff, H)
    vmax = np.percentile(H, 97)
    ax.imshow(
        Hm.T, origin="lower", extent=[xe[0], xe[-1], ye[0], ye[-1]],
        cmap=cmap, interpolation="bilinear", alpha=0.90, zorder=z,
        aspect="equal", vmin=0, vmax=max(vmax, 1e-6),
    )


def add_compass_rose(ax, loc=(0.06, 0.06), size=0.16):
    """Small 8-point rose in a corner of the axes, for situational awareness."""
    ins = ax.inset_axes([loc[0], loc[1], size, size])
    ins.set_xlim(-1.35, 1.35)
    ins.set_ylim(-1.35, 1.35)
    ins.set_aspect("equal")
    ins.axis("off")
    ins.set_facecolor("none")
    ins.add_patch(Circle((0, 0), 1.0, facecolor="white", edgecolor="#222", lw=1.2, zorder=1, alpha=0.94))
    ins.add_patch(Circle((0, 0), 0.62, facecolor="none", edgecolor="#222", lw=0.5, zorder=2))
    for i, ang in enumerate(range(0, 360, 45)):
        th = np.radians(ang)
        major = ang % 90 == 0
        r_out = 1.0 if major else 0.80
        w = 0.12 if major else 0.07
        perp = th + np.pi / 2
        tip = (r_out * np.sin(th), r_out * np.cos(th))
        mid = (0.42 * r_out * np.sin(th), 0.42 * r_out * np.cos(th))
        bl = (0.10 * np.sin(th) - w * np.sin(perp), 0.10 * np.cos(th) - w * np.cos(perp))
        br = (0.10 * np.sin(th) + w * np.sin(perp), 0.10 * np.cos(th) + w * np.cos(perp))
        fa = "#c1121f" if ang == 0 else "#222"
        ins.add_patch(MPoly([tip, bl, mid], closed=True, facecolor=fa, edgecolor="#222", lw=0.35, zorder=3))
        ins.add_patch(MPoly([tip, br, mid], closed=True, facecolor="white", edgecolor="#222", lw=0.35, zorder=3))
    ins.add_patch(Circle((0, 0), 0.07, facecolor="#222", edgecolor="#222", lw=0, zorder=4))
    for ang, lab in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
        th = np.radians(ang)
        ins.text(
            1.22 * np.sin(th), 1.22 * np.cos(th), lab,
            ha="center", va="center", fontsize=7.0, fontweight="bold",
            color="#c1121f" if lab == "N" else "#222", zorder=5,
        )
    return ins


# ---------------------------------------------------------------------------
# Chart
# ---------------------------------------------------------------------------
def main_extent(ais, helm):
    """Fit sitting boats (inside 0.5 nm, sog <= 1.5 kn) plus a strip of Example island B.

    Departure tracks out to the 0.5 nm ring are not used for the frame.
    """
    sit = sitting(ais)
    xs = list(helm.x_r.values) + list(sit.x.values)
    ys = list(helm.y_r.values) + list(sit.y.values)
    xmin, xmax = min(xs) - 400, max(xs) + 400
    ymin, ymax = min(ys) - 400, max(ys) + 400
    xmax = max(xmax, 700)  # strip of Example island B to the east
    # modest extra water on the short side so the frame is only slightly tall
    w, h = xmax - xmin, ymax - ymin
    if h / w > 1.18:
        extra = h / 1.18 - w
        xmin -= extra * 0.7  # more open water to the west
        xmax += extra * 0.3
    return xmin, xmax, ymin, ymax


def draw_uncertainty(ax, rec, color, z=7):
    un = rec["uncertainty_ft"]
    ax.add_patch(
        Ellipse(
            (rec["x_ft"], rec["y_ft"]),
            width=2 * un["upwind"],
            height=2 * un["crosswind"],
            angle=90 - un["major_axis_deg"],  # matplotlib: 0 = +x, CCW; our major is along 067°
            # Ellipse angle is the rotation of the width axis. width is along 'angle'.
            # We want the long axis (upwind, 2*upwind) along bearing 067°.
            # Matplotlib: angle is for the WIDTH axis, from +x CCW.
            # Bearing 067° from north = 90-067=23° from +x CCW? 
            # +x is east = 90° bearing. Bearing b is theta_from_east_ccw = 90-b.
            # So width (upwind axis) should be at angle 90-067 = 23°.
            facecolor=color, edgecolor=color, alpha=0.16, lw=1.4, zorder=z,
        )
    )
    ax.add_patch(
        Ellipse(
            (rec["x_ft"], rec["y_ft"]),
            width=2 * un["upwind"],
            height=2 * un["crosswind"],
            angle=90 - un["major_axis_deg"],
            facecolor="none", edgecolor=color, lw=1.3, ls=(0, (3, 2)), zorder=z + 0.1, alpha=0.85,
        )
    )


def setup_paper_ax(fig, rect, xmin, xmax, ymin, ymax, land):
    ax = fig.add_axes(rect)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor(PAPER["water"])
    for s in ax.spines.values():
        s.set_color("#3a3224")
        s.set_linewidth(1.0)
    view = ShapelyBox(xmin, ymin, xmax, ymax)
    S.add_shapely(ax, land["land"].intersection(view), PAPER["land"], PAPER["coast"], lw=1.0, zorder=1)
    return ax


def draw_chart(fig, rect, kind, helm, ais, anchors, land, last, demo=None, title=""):
    xmin, xmax, ymin, ymax = main_extent(ais, helm)
    ax = setup_paper_ax(fig, rect, xmin, xmax, ymin, ymax, land)

    cx, cy = float(last.x_r), float(last.y_r)
    R = 0.5 * NM_FT

    def brg_to_theta(b):
        return 90.0 - b

    # Upwind wedge (clipped to the frame). Radius only needs to reach the edge.
    wedge_r = max(abs(xmax - cx), abs(ymax - cy), abs(xmin - cx), abs(ymin - cy))
    ax.add_patch(
        Wedge(
            (cx, cy), min(R, wedge_r),
            brg_to_theta(WIND_FROM + 45), brg_to_theta(WIND_FROM - 45),
            facecolor="#f4a261", edgecolor="#c47c00", alpha=0.22, lw=1.1, zorder=2,
        )
    )
    ax.add_patch(Circle((cx, cy), R, fill=False, edgecolor="#5a6a74", lw=1.0, ls=(0, (5, 3)), zorder=3))
    # On the visible cay just below the Boat dashboard inset (east of Boat dashboard, still in the 067±45° sector)
    ax.text(
        520, -75, "Upwind  067° ±45°",
        fontsize=6.6, fontweight="bold", color="#7a4a00",
        ha="center", va="center", zorder=6, path_effects=halo("#f6ead0", 2.8),
    )

    # heat maps — Boat dashboard first, then others
    draw_heat(ax, helm.x_r.values, helm.y_r.values, CMAPS["boat"], z=4, sigma_ft=40, pad=140)
    for mmsi, meta in BOAT_META.items():
        g = sitting(ais[ais.mmsi == mmsi])
        if g.empty:
            continue
        draw_heat(ax, g.x.values, g.y.values, CMAPS[meta["cmap"]], z=4, sigma_ft=48, pad=160)

    # Boat dashboard known pin + alarm (small at this scale)
    ax.add_patch(Circle((0, 0), AM_R, fill=False, edgecolor="#c1121f", lw=1.2, zorder=6))
    draw_boat_and_anchor(ax, kind, "pin", 0, 0, 0, "#1a1a1a", scale="main")

    # inferred anchors
    for mmsi, rec in anchors["boats"].items():
        col = BOAT_META[mmsi]["color"]
        draw_uncertainty(ax, rec, col)
        draw_boat_and_anchor(ax, kind, "est", rec["x_ft"], rec["y_ft"], 0, col, scale="main")

    # other boats at last sitting fix
    label_off = {
        "000000002": (-30, -230),   # NEIGHBOR 1, just south of the inset box
        "000000015": (-220, 80),    # NEIGHBOR 14, west, clear of the cay inset
        "000000003": (170, -160),   # NEIGHBOR 2
        "000000012": (210, 40),     # NEIGHBOR 11
    }
    for mmsi, meta in BOAT_META.items():
        g = sitting(ais[ais.mmsi == mmsi])
        if g.empty:
            continue
        r = g.iloc[-1]
        hdg = WIND_FROM  # heading not reported; icon faces the wind
        draw_boat_and_anchor(ax, kind, "other", float(r.x), float(r.y), hdg, meta["color"], scale="main")
        if meta.get("still"):
            rng = float(r.range_nm) * NM_FT
            lab = f"{meta['name']}\n{rng:.0f} ft  {float(r.bearing_true_deg):.0f}°"
        else:
            lab = f"{meta['name']}\nleft {meta['left']}"
        off = label_off[mmsi]
        ax.text(
            float(r.x) + off[0], float(r.y) + off[1], lab,
            fontsize=6.8, fontweight="bold", color=meta["color"],
            ha="left" if off[0] >= 0 else "right", va="center", zorder=12,
            path_effects=halo("white", 2.8),
        )

    # Boat dashboard own-ship
    draw_boat_and_anchor(ax, kind, "own", last.x_r, last.y_r, last.hdg, "#e0006a", scale="main")
    ax.text(
        last.x_r - 90, last.y_r + 100, "BOAT DASHBOARD",
        fontsize=7.2, fontweight="bold", color="#111", ha="right", va="bottom",
        zorder=13, path_effects=halo("white", 2.8),
    )

    # demo dragger (fictional)
    if demo:
        dx, dy, dhdg = demo["x"], demo["y"], demo["hdg"]
        rng = np.random.default_rng(17)
        # a short trail of older positions upwind of the current (shifted) spot
        hx = dx - 0.55 * 140 * DOWNWIND[0] + rng.normal(0, 16, 50)
        hy = dy - 0.55 * 140 * DOWNWIND[1] + rng.normal(0, 12, 50)
        draw_heat(ax, hx, hy, CMAPS["demo"], z=4, sigma_ft=36, pad=120)
        ax.add_patch(Circle((dx, dy), 150, facecolor="#ff2a2a", edgecolor="#c1121f", alpha=0.18, lw=2.4, zorder=8))
        ax.add_patch(Circle((dx, dy), 150, facecolor="none", edgecolor="#c1121f", lw=2.6, zorder=8.1))
        draw_boat_and_anchor(ax, kind, "other", dx, dy, dhdg, "#c1121f", scale="main")
        sw = np.radians(225)
        ax.annotate(
            "",
            xy=(dx + 320 * np.sin(sw), dy + 320 * np.cos(sw)),
            xytext=(dx + 80 * np.sin(sw), dy + 80 * np.cos(sw)),
            arrowprops=dict(arrowstyle="-|>", color="#c1121f", lw=2.8, mutation_scale=16),
            zorder=14,
        )
        ax.text(
            dx + 40, dy - 220, "Shifted 140 ft SW",
            fontsize=7.6, fontweight="bold", color="#8a0000", ha="center",
            zorder=15, bbox=dict(boxstyle="round,pad=0.28", facecolor="white", edgecolor="#c1121f", lw=1.15),
        )
        ax.text(
            dx, dy + 190, "EXAMPLE\n(demo only)",
            fontsize=6.6, fontweight="bold", color="#8a0000", ha="center", va="bottom",
            zorder=15, path_effects=halo("white", 2.6),
        )

    # box of the Boat dashboard inset area on the main map
    ax.add_patch(
        Rectangle((IXMIN, IYMIN), IXMAX - IXMIN, IYMAX - IYMIN,
                  fill=False, edgecolor="#c1121f", lw=1.6, zorder=8)
    )
    ax.add_patch(
        Rectangle((IXMIN, IYMIN), IXMAX - IXMIN, IYMAX - IYMIN,
                  fill=False, edgecolor="white", lw=0.7, zorder=8.1)
    )
    ax.text(
        IXMIN + 8, IYMAX - 8, "Boat dashboard",
        fontsize=6.0, fontweight="bold", color="#8a0000", ha="left", va="top",
        zorder=9, path_effects=halo("white", 2.0),
    )

    # Example island B label, only if it falls outside the Boat dashboard inset graphic
    # On the visible shore hook just below the Boat dashboard inset
    ax.text(
        560, -185, "Example island B",
        fontsize=8.0, color="#3a3224", fontstyle="italic", ha="center", zorder=6,
        path_effects=halo("#f6ead0", 2.6),
    )

    # scale 500 ft — to the right of the compass rose
    sx, sy = xmin + 0.24 * (xmax - xmin), ymin + 0.07 * (ymax - ymin)
    ax.plot([sx, sx + 500], [sy, sy], color="#111", lw=3.4, solid_capstyle="butt", zorder=16)
    ax.plot([sx, sx], [sy - 30, sy + 30], color="#111", lw=2.4, zorder=16)
    ax.plot([sx + 500, sx + 500], [sy - 30, sy + 30], color="#111", lw=2.4, zorder=16)
    ax.text(sx + 250, sy + 48, "500 ft", ha="center", fontsize=7.2, fontweight="bold",
            color="#111", zorder=16, path_effects=halo("white", 2.6))

    # info + wind (no long wind arrow — it collided with the inset)
    depth = float(last.depth) + DRAFT_FT
    ax.text(
        0.02, 0.98,
        f"{last.t.strftime('%-I:%M %p')} ET  ·  {WIND_LABEL}  ·  heading {last.hdg:.0f}°  ·  depth {depth:.1f} ft\n"
        f"No boats upwind  ·  Furthest 174 ft at 11:59 AM",
        transform=ax.transAxes, ha="left", va="top", fontsize=6.5, color="#2a2418",
        zorder=20, path_effects=halo("#e7f1f5", 2.6), linespacing=1.35,
    )

    add_compass_rose(ax, loc=(0.015, 0.015), size=0.155)

    # ----- Boat dashboard zoom as a separate opaque figure axes (upper right, over the cay) -----
    ins = fig.add_axes([0.748, 0.645, 0.242, 0.295])
    ins.set_zorder(30)
    ins.patch.set_facecolor(PAPER["water"])
    ins.patch.set_alpha(1.0)
    ins.patch.set_edgecolor("#c1121f")
    ins.patch.set_linewidth(2.0)
    ins.set_xlim(IXMIN, IXMAX)
    ins.set_ylim(IYMIN, IYMAX)
    ins.set_aspect("equal")
    ins.set_xticks([])
    ins.set_yticks([])
    ins.set_facecolor(PAPER["water"])
    for s in ins.spines.values():
        s.set_color("#c1121f")
        s.set_linewidth(2.0)
    view = ShapelyBox(IXMIN, IYMIN, IXMAX, IYMAX)
    # solid water backdrop so nothing from the main map can show through
    ins.add_patch(Rectangle((IXMIN, IYMIN), IXMAX - IXMIN, IYMAX - IYMIN,
                            facecolor=PAPER["water"], edgecolor="none", zorder=0))
    S.add_shapely(ins, land["land"].intersection(view), PAPER["land"], PAPER["coast"], lw=0.8, zorder=1)
    ins.add_patch(Circle((0, 0), RODE_FT, fill=False, edgecolor="#7a6a4a", lw=1.0, ls=(0, (4, 3)), zorder=3))
    ins.add_patch(Circle((0, 0), AM_R, fill=False, edgecolor="#c1121f", lw=1.8, zorder=4))
    ins.text(18, -AM_R - 16, "160 ft alarm", fontsize=6.0, color="#8a0000", ha="left",
             fontweight="bold", zorder=8, path_effects=halo("white", 2.2))
    draw_heat(ins, helm.x_r.values, helm.y_r.values, CMAPS["boat"], z=5, sigma_ft=18, pad=70)
    nev = sitting(ais[ais.mmsi == "000000002"])
    if not nev.empty:
        draw_heat(ins, nev.x.values, nev.y.values, CMAPS["neighbor1"], z=5, sigma_ft=20, pad=80)
    # NEIGHBOR 1 inferred anchor if it falls in the inset
    nev_rec = anchors["boats"].get("000000002")
    if nev_rec and IXMIN <= nev_rec["x_ft"] <= IXMAX and IYMIN <= nev_rec["y_ft"] <= IYMAX:
        draw_uncertainty(ins, nev_rec, BOAT_META["000000002"]["color"])
        draw_boat_and_anchor(ins, kind, "est", nev_rec["x_ft"], nev_rec["y_ft"], 0,
                             BOAT_META["000000002"]["color"], scale="inset")
    draw_boat_and_anchor(ins, kind, "pin", 0, 0, 0, "#1a1a1a", scale="inset")
    # distance line: pin to roller
    ins.plot([0, last.x_r], [0, last.y_r], color="#2d6a3e", lw=1.5, zorder=7, solid_capstyle="round")
    # label placed on the SE side of the rode so it clears the boat
    mx, my = last.x_r * 0.50 + 28, last.y_r * 0.50 - 22
    ins.text(
        mx, my,
        f"{last.dist:.0f} ft  {last.brg:.0f}° {S.compass_label(last.brg)}",
        fontsize=6.2, fontweight="bold", color="#1e4d2c", ha="left", va="center",
        zorder=12, path_effects=halo("white", 2.2),
    )
    draw_boat_and_anchor(ins, kind, "own", last.x_r, last.y_r, last.hdg, "#e0006a", scale="inset")
    ins.text(last.x_r - 10, last.y_r + 18, "BOAT DASHBOARD", fontsize=6.4, fontweight="bold",
             color="#111", ha="right", zorder=13, path_effects=halo("white", 2.2))
    if not nev.empty:
        r = nev.iloc[-1]
        if IXMIN <= r.x <= IXMAX and IYMIN <= r.y <= IYMAX:
            draw_boat_and_anchor(ins, kind, "other", float(r.x), float(r.y), WIND_FROM,
                                 BOAT_META["000000002"]["color"], scale="inset")
            ins.text(float(r.x) + 14, float(r.y) - 14, "NEIGHBOR 1", fontsize=5.8, fontweight="bold",
                     color=BOAT_META["000000002"]["color"], ha="left", va="top",
                     zorder=13, path_effects=halo("white", 2.0))
    # 100 ft scale, lower right — keeps clear of NEIGHBOR 1 in the SW corner
    ins.plot([70, 170], [-245, -245], color="#111", lw=2.2, solid_capstyle="butt", zorder=16)
    ins.text(120, -234, "100 ft", ha="center", fontsize=5.6, fontweight="bold", color="#111",
             zorder=16, path_effects=halo("white", 1.8))
    ins.text(
        0.04, 0.97, "Boat dashboard", transform=ins.transAxes, ha="left", va="top",
        fontsize=6.4, fontweight="bold", color="#8a0000", zorder=16,
        path_effects=halo("white", 1.8),
    )
    if kind == 2:
        ins.text(
            0.97, 0.03, "cat 2× (40×21 ft)", transform=ins.transAxes,
            ha="right", va="bottom", fontsize=5.0, color="#333", zorder=16,
            path_effects=halo("white", 1.6),
        )

    # compact legend, lower right (open water south of the cay)
    ax.text(
        0.98, 0.28,
        "Boat dashboard  ·  nearby boats\nInferred anchor + uncertainty\nNo boats upwind this window",
        transform=ax.transAxes, ha="right", va="top", fontsize=5.8, color="#2a2418",
        zorder=20, linespacing=1.4,
        bbox=dict(boxstyle="round,pad=0.32", facecolor="#f7f1e4", edgecolor="#3a3224", lw=0.5, alpha=0.94),
    )
    ax.text(
        0.98, 0.012,
        "Other anchors: 120 ft assumed scope; AIS antenna offset unknown",
        transform=ax.transAxes, ha="right", va="bottom", fontsize=5.0, color="#333", zorder=20,
        path_effects=halo("#e7f1f5", 1.8),
    )
    return ax


def render_panel(path, kind, helm, ais, anchors, land, last, demo=None, banner=None):
    fig = plt.figure(figsize=(8.0, 8.4), dpi=140, facecolor=PAPER["face"])
    if banner:
        fig.text(0.02, 0.975, banner, ha="left", va="top", fontsize=10, fontweight="bold", color="#111")
    draw_chart(fig, [0.03, 0.03, 0.94, 0.92], kind, helm, ais, anchors, land, last, demo=demo)
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)
    im = Image.open(path).convert("RGB")
    print("wrote", path, im.size, Path(path).stat().st_size)
    return im


def contact_sheet(panels, dest, captions):
    tile_w, tile_h = 900, 945
    pad, label_h, title_h = 22, 48, 64
    cols, rows = 2, 2
    W = cols * tile_w + (cols + 1) * pad
    H = title_h + rows * (tile_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (W, H), (243, 234, 216))
    dr = ImageDraw.Draw(sheet)
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
        font_cap = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
    except Exception:
        font_title = font_cap = ImageFont.load_default()
    dr.text((pad, 18), "Storm Report icon options  —  style C, 4:56 PM ET Nov 17", fill=(20, 20, 20), font=font_title)
    for i, (im, cap) in enumerate(zip(panels, captions)):
        r, c = divmod(i, 2)
        x = pad + c * (tile_w + pad)
        y = title_h + pad + r * (tile_h + label_h + pad)
        tile = im.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        sheet.paste(tile, (x, y))
        dr.rectangle([x - 1, y - 1, x + tile_w, y + tile_h], outline=(30, 30, 30), width=2)
        dr.text((x, y + tile_h + 8), cap, fill=(20, 20, 20), font=font_cap)
    sheet.save(dest, optimize=True)
    print("wrote", dest, sheet.size, dest.stat().st_size)


def main():
    helm = load_helm()
    last = helm.iloc[-1]
    ais = load_ais()
    land = S.load_land()
    anchors = build_anchors(ais)
    print("last", last.t, "hdg", float(last.hdg), "keel", float(last.depth), "actual", float(last.depth) + DRAFT_FT)
    for m, rec in anchors["boats"].items():
        print(f"  {rec['name']}: {rec['method']}  xy=({rec['x_ft']},{rec['y_ft']})  arc={rec['arc_width_deg']}°")

    captions = [
        "1   Plotter teardrop  +  anchor on a disc",
        "2   Catamaran 2× (inset)  +  modern anchor, no disc",
        "3   AIS triangles  +  red drop-point marker",
        "4   Dot and heading tick  +  haloed anchor",
    ]
    panels = []
    for k in (1, 2, 3, 4):
        p = OUT / f"icon_panel_{k}.png"
        im = render_panel(p, k, helm, ais, anchors, land, last, banner=f"{k}")
        panels.append(im)
    contact_sheet(panels, OUT / "icon_options.png", captions)

    # Drag demo — clearly fictional, not used in reports
    demo = dict(x=-1050.0, y=-800.0, hdg=WIND_FROM)
    render_panel(
        OUT / "drag_demo.png",
        1,
        helm,
        ais,
        anchors,
        land,
        last,
        demo=demo,
        banner="DEMO — fictional boat only, not in the real anchorage    ·    label:  Shifted 140 ft SW",
    )
    print("done")


if __name__ == "__main__":
    main()
