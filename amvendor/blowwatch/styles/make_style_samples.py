#!/usr/bin/env python3
"""Four Storm Report zoom-chart style samples for the owner.

Uses the 4:56 PM ET Nov 17 window in w.csv / hourly_20261117_1656.json.
No satellite imagery. Locator inset on every style.
"""
from __future__ import annotations
import sys as _bc_sys, os as _bc_os
_bc_root = _bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.dirname(_bc_os.path.abspath(__file__)))))
if _bc_root not in _bc_sys.path: _bc_sys.path.insert(0, _bc_root)
import boat_config as _boat_config


import math
import pickle
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
import numpy as np
import pandas as pd
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.lines import Line2D
from matplotlib.patches import (
    Arc,
    Circle,
    FancyArrowPatch,
    FancyBboxPatch,
    PathPatch,
    Polygon as MPoly,
    Rectangle,
    Wedge,
)
from matplotlib.path import Path as MPath
from matplotlib.transforms import Affine2D
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter
from shapely.geometry import Point, box as ShapelyBox
from shapely.ops import unary_union
from zoneinfo import ZoneInfo

import os
HERE = Path(os.path.expanduser(os.environ.get('BOAT_MAP_WORKDIR', '~/boat-dashboard-maps'))) / 'blowwatch'
OUT = HERE / "styles"
ET = ZoneInfo("America/Nassau")
FT = 3.280839895
R_EARTH = 6371008.8
NM_FT = 6076.12
ANT_STBD_FT = 5.0
ANT_FWD_FT = 1.0

AM_LAT = float(_boat_config.get("BOAT_DEFAULT_LAT"))
AM_LON = float(_boat_config.get("BOAT_DEFAULT_LON"))
AM_R = 160.0
RODE_FT = 125.0
WIND_FROM = 67.0
WIND_KN = 23
GUST_KN = 37
WIND_LABEL = "067° 23 kn g37"

# example catamaran as specified for the icon (to scale)
LOA_FT = 40.0
BEAM_FT = 21.0
HULL_W_FT = 3.6

# Main chart extent, feet east/north of the Aqua Map pin.
# Widened east so the Example island B shore (~251–375 ft ENE) is visible.
XMIN, XMAX = -280.0, 420.0
YMIN, YMAX = -300.0, 400.0

NEV_MMSI = "000000002"
NEV_LAT = AM_LAT - 0.00057
NEV_LON = AM_LON + 0.00040
NEV_RANGE_FT = 164.1
NEV_BRG = 186.1
NEV_LOA = 39.4
NEV_BEAM = 19.7

INSET_NM = 10.0  # across


def xy_ft(lat, lon, lat0=AM_LAT, lon0=AM_LON):
    x = np.radians(np.asarray(lon) - lon0) * R_EARTH * np.cos(np.radians(lat0)) * FT
    y = np.radians(np.asarray(lat) - lat0) * R_EARTH * FT
    return x, y


def roller_xy(x_ant, y_ant, hdg_deg):
    th = np.radians(hdg_deg)
    xr = x_ant + ANT_FWD_FT * np.sin(th) + ANT_STBD_FT * np.cos(th)
    yr = y_ant + ANT_FWD_FT * np.cos(th) - ANT_STBD_FT * np.sin(th)
    return xr, yr


def compass_label(brg):
    names = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    return names[int((brg + 11.25) // 22.5) % 16]


def halo(color="white", lw=2.6):
    return [pe.withStroke(linewidth=lw, foreground=color, joinstyle="round")]


def body_to_world(x, y, hdg_deg, pts):
    """pts are (x_starboard, y_forward) relative to origin at (x, y)."""
    th = np.radians(hdg_deg)
    c, s = np.cos(th), np.sin(th)
    p = np.asarray(pts, dtype=float)
    wx = x + p[:, 0] * c + p[:, 1] * s
    wy = y - p[:, 0] * s + p[:, 1] * c
    return np.c_[wx, wy]


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def load_helm():
    df = pd.read_csv(
        HERE / "w.csv",
        header=None,
        names=["utc", "awa", "aws", "hdg", "sog", "depth", "lat", "lon"],
    )
    df["t"] = pd.to_datetime(df.utc, utc=True, format="ISO8601").dt.tz_convert(ET)
    df = df.dropna(subset=["lat", "lon", "hdg", "aws"]).sort_values("t").reset_index(drop=True)
    xa, ya = xy_ft(df.lat.values, df.lon.values)
    xr, yr = roller_xy(xa, ya, df.hdg.values)
    df["x_ant"], df["y_ant"] = xa, ya
    df["x_r"], df["y_r"] = xr, yr
    df["dist"] = np.hypot(xr, yr)
    df["brg"] = (np.degrees(np.arctan2(xr, yr)) + 360) % 360
    return df


def load_land():
    return pickle.loads((OUT / "land_ft.pkl").read_bytes())


def load_neighbor1_xy():
    x, y = xy_ft(NEV_LAT, NEV_LON)
    return float(x), float(y)


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def add_shapely(ax, geom, facecolor, edgecolor, lw=0.8, zorder=1, alpha=1.0, joinstyle="round"):
    if geom is None or geom.is_empty:
        return
    geoms = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    for g in geoms:
        if g.is_empty or g.geom_type not in ("Polygon",):
            if g.geom_type == "MultiPolygon":
                add_shapely(ax, g, facecolor, edgecolor, lw, zorder, alpha, joinstyle)
            continue
        verts = []
        codes = []

        def ring(coords):
            coords = list(coords)
            if len(coords) < 3:
                return
            verts.extend(coords)
            codes.append(MPath.MOVETO)
            codes.extend([MPath.LINETO] * (len(coords) - 2))
            codes.append(MPath.CLOSEPOLY)

        ring(g.exterior.coords)
        for inter in g.interiors:
            ring(inter.coords)
        if not verts:
            continue
        path = MPath(np.asarray(verts), codes)
        ax.add_patch(
            PathPatch(
                path,
                facecolor=facecolor,
                edgecolor=edgecolor,
                linewidth=lw,
                zorder=zorder,
                alpha=alpha,
                joinstyle=joinstyle,
            )
        )


def setup_square_ax(fig, face):
    ax = fig.add_axes([0.015, 0.015, 0.97, 0.93])
    ax.set_xlim(XMIN, XMAX)
    ax.set_ylim(YMIN, YMAX)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor(face)
    for s in ax.spines.values():
        s.set_visible(False)
    return ax


def save_fig(fig, path):
    fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    # guarantee 1200x1200
    im = Image.open(path).convert("RGB")
    if im.size != (1200, 1200):
        im = im.resize((1200, 1200), Image.Resampling.LANCZOS)
        im.save(path, optimize=True)
    print("wrote", path, im.size, Path(path).stat().st_size)


# ---------------------------------------------------------------------------
# Icons (matplotlib Paths, not emoji)
# ---------------------------------------------------------------------------
def hull_outline(xc, loa, hw):
    """One cat hull, bow at y=0, x = centerline of that hull."""
    return [
        (xc, 0.0),
        (xc + hw * 0.35, -1.2),
        (xc + hw * 0.55, -3.2),
        (xc + hw * 0.50, -6.0),
        (xc + hw * 0.50, -loa + 5.5),
        (xc + hw * 0.38, -loa + 1.6),
        (xc, -loa),
        (xc - hw * 0.38, -loa + 1.6),
        (xc - hw * 0.50, -loa + 5.5),
        (xc - hw * 0.50, -6.0),
        (xc - hw * 0.55, -3.2),
        (xc - hw * 0.35, -1.2),
    ]


def draw_catamaran(
    ax, x, y, hdg, loa=LOA_FT, beam=BEAM_FT, hull_w=HULL_W_FT,
    hull="#f4f7fb", edge="#1a1a1a", cabin="#d9dee6", lw=0.9, z=8, alpha=1.0,
    accent=None,
):
    """Top-down example catamaran-style cat, origin at the bow roller, heading up-body."""
    hw = hull_w / 2.0
    xs = beam / 2.0 - hw
    left = hull_outline(-xs, loa, hw)
    right = hull_outline(xs, loa, hw)
    tramp = [
        (-xs + hw * 0.15, -3.0),
        (xs - hw * 0.15, -3.0),
        (xs - hw * 0.15, -11.5),
        (-xs + hw * 0.15, -11.5),
    ]
    fwd_beam = [
        (-xs + hw * 0.05, -4.2),
        (xs - hw * 0.05, -4.2),
        (xs - hw * 0.05, -6.4),
        (-xs + hw * 0.05, -6.4),
    ]
    aft_beam = [
        (-xs + hw * 0.05, -loa + 8.6),
        (xs - hw * 0.05, -loa + 8.6),
        (xs - hw * 0.05, -loa + 6.0),
        (-xs + hw * 0.05, -loa + 6.0),
    ]
    cab = [
        (-beam * 0.20, -12.5),
        (beam * 0.20, -12.5),
        (beam * 0.23, -loa + 13.5),
        (-beam * 0.23, -loa + 13.5),
    ]
    cabin_top = [
        (-beam * 0.13, -16.0),
        (beam * 0.13, -16.0),
        (beam * 0.14, -loa + 18.0),
        (-beam * 0.14, -loa + 18.0),
    ]
    parts = [
        (tramp, accent or "#c5ccd4", edge, lw * 0.7),
        (fwd_beam, edge, edge, lw * 0.4),
        (aft_beam, edge, edge, lw * 0.4),
        (left, hull, edge, lw),
        (right, hull, edge, lw),
        (cab, cabin, edge, lw * 0.85),
        (cabin_top, _shade(cabin, 0.88), edge, lw * 0.5),
    ]
    for pts, fc, ec, w in parts:
        ax.add_patch(
            MPoly(
                body_to_world(x, y, hdg, pts),
                closed=True,
                facecolor=fc,
                edgecolor=ec,
                linewidth=w,
                zorder=z,
                alpha=alpha,
                joinstyle="round",
            )
        )


def _shade(hex_color, factor):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    r, g, b = [max(0, min(255, int(c * factor))) for c in (r, g, b)]
    return f"#{r:02x}{g:02x}{b:02x}"


def draw_chevron(ax, x, y, hdg, length=36.0, color="#ffe566", edge="#081018", lw=1.0, z=8):
    """Modern plotter chevron; tip at the roller, pointing along heading."""
    L, B = length, length * 0.62
    body = [
        (0, 0.0),
        (B / 2, -0.72 * L),
        (0, -0.46 * L),
        (-B / 2, -0.72 * L),
    ]
    ax.add_patch(
        MPoly(
            body_to_world(x, y, hdg, body),
            closed=True,
            facecolor=color,
            edgecolor=edge,
            linewidth=lw,
            zorder=z,
            joinstyle="round",
        )
    )
    # thin heading tick ahead of the tip
    tip = body_to_world(x, y, hdg, [(0, 0.0), (0, 8.0)])
    ax.plot(tip[:, 0], tip[:, 1], color=color, lw=1.2, zorder=z, solid_capstyle="round")


def draw_anchor_glyph(ax, x, y, size=18, fill="#1a1a1a", ring="#1a1a1a", z=9, disc=None, disc_edge=None):
    """Filled admiralty anchor, size in feet (about the overall height)."""
    s = size
    if disc:
        ax.add_patch(
            Circle((x, y), 0.78 * s, facecolor=disc, edgecolor=disc_edge or fill, lw=0.8, zorder=z - 1, alpha=0.95)
        )
    # ring (open)
    ax.add_patch(Circle((x, y + 0.78 * s), 0.16 * s, fill=False, edgecolor=fill, lw=1.35, zorder=z))
    # shank
    ax.add_patch(MPoly(
        [(x - 0.055 * s, y + 0.64 * s), (x + 0.055 * s, y + 0.64 * s),
         (x + 0.055 * s, y - 0.18 * s), (x - 0.055 * s, y - 0.18 * s)],
        closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round",
    ))
    # stock
    ax.add_patch(MPoly(
        [(x - 0.40 * s, y + 0.50 * s), (x + 0.40 * s, y + 0.50 * s),
         (x + 0.40 * s, y + 0.40 * s), (x - 0.40 * s, y + 0.40 * s)],
        closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round",
    ))
    # arms + flukes
    left = [
        (x, y - 0.08 * s),
        (x - 0.36 * s, y - 0.28 * s),
        (x - 0.52 * s, y - 0.62 * s),
        (x - 0.28 * s, y - 0.46 * s),
        (x - 0.18 * s, y - 0.28 * s),
        (x, y - 0.16 * s),
    ]
    right = [
        (x, y - 0.08 * s),
        (x + 0.36 * s, y - 0.28 * s),
        (x + 0.52 * s, y - 0.62 * s),
        (x + 0.28 * s, y - 0.46 * s),
        (x + 0.18 * s, y - 0.28 * s),
        (x, y - 0.16 * s),
    ]
    for pts in (left, right):
        ax.add_patch(MPoly(pts, closed=True, facecolor=fill, edgecolor=fill, lw=0.2, zorder=z, joinstyle="round"))


def draw_scale_bar(ax, x, y, length_ft=100, color="#111", tick="white", fontsize=8, label_color=None):
    label_color = label_color or color
    h = 6.0
    ax.plot([x, x + length_ft], [y, y], color=tick, lw=5.0, solid_capstyle="butt", zorder=20)
    ax.plot([x, x + length_ft], [y, y], color=color, lw=2.4, solid_capstyle="butt", zorder=21)
    for xx in (x, x + length_ft / 2, x + length_ft):
        ax.plot([xx, xx], [y - h * 0.45, y + h * 0.45], color=color, lw=2.0, zorder=21, solid_capstyle="butt")
    ax.text(
        x + length_ft / 2,
        y + 11,
        f"{int(length_ft)} ft",
        ha="center",
        va="bottom",
        fontsize=fontsize,
        color=label_color,
        fontweight="bold",
        zorder=22,
        path_effects=halo("white" if label_color not in ("#d8eef6", "#fff", "white") else "#07121d", 2.8),
    )


def draw_north_arrow(ax, x, y, length=36, color="#111", accent="#c1121f", fontsize=9, halo_color="white"):
    # two-tone north pointer
    tip = (x, y + length)
    left = (x - 0.28 * length, y)
    right = (x + 0.28 * length, y)
    mid = (x, y + 0.18 * length)
    ax.add_patch(MPoly([tip, left, mid], closed=True, facecolor=accent, edgecolor=color, lw=0.6, zorder=22))
    ax.add_patch(MPoly([tip, right, mid], closed=True, facecolor=color, edgecolor=color, lw=0.6, zorder=22))
    ax.text(
        x,
        y + length + 6,
        "N",
        ha="center",
        va="bottom",
        fontsize=fontsize,
        fontweight="bold",
        color=color,
        zorder=23,
        path_effects=halo(halo_color, 3.0),
    )


def draw_wind_arrow(ax, x, y, length=70, color="#0a6aa0", label_color=None, fontsize=8, lw=2.0, z=18):
    """Arrow pointing downwind (toward from+180), labeled with the from-direction."""
    label_color = label_color or color
    going = (WIND_FROM + 180.0) % 360.0
    th = np.radians(going)
    # tail is upwind of (x,y), tip is downwind
    x0 = x - 0.5 * length * np.sin(th)
    y0 = y - 0.5 * length * np.cos(th)
    x1 = x + 0.5 * length * np.sin(th)
    y1 = y + 0.5 * length * np.cos(th)
    ax.annotate(
        "",
        xy=(x1, y1),
        xytext=(x0, y0),
        arrowprops=dict(
            arrowstyle="-|>",
            color=color,
            lw=lw,
            mutation_scale=16,
            shrinkA=0,
            shrinkB=0,
        ),
        zorder=z,
    )
    # fletching at the tail (upwind)
    back = np.radians(going + 180.0)
    for side in (-28, 28):
        a = back + np.radians(side)
        ax.plot(
            [x0, x0 + 12 * np.sin(a)],
            [y0, y0 + 12 * np.cos(a)],
            color=color,
            lw=lw * 0.85,
            zorder=z,
            solid_capstyle="round",
        )
    # label just upwind of the tail, offset to the left of the shaft
    perp = going + 90.0
    lx = x0 - 14 * np.sin(np.radians(back)) - 8 * np.sin(np.radians(perp))
    ly = y0 - 14 * np.cos(np.radians(back)) - 8 * np.cos(np.radians(perp))
    ax.text(
        lx,
        ly,
        WIND_LABEL,
        ha="center",
        va="center",
        fontsize=fontsize,
        fontweight="bold",
        color="#0a3050",
        zorder=z + 1,
        path_effects=None,
        bbox=dict(boxstyle="round,pad=0.22", facecolor="white", edgecolor="#0a3050", linewidth=0.4, alpha=0.94),
    )


def draw_compass_rose(ax, x, y, radius=70, color="#222", light="#fff", z=12):
    """Classic 8-point rose; N is red-tipped."""
    # outer ring
    ax.add_patch(Circle((x, y), radius, facecolor="none", edgecolor=color, lw=1.1, zorder=z))
    ax.add_patch(Circle((x, y), radius * 0.62, facecolor="none", edgecolor=color, lw=0.5, zorder=z, alpha=0.8))
    ax.add_patch(Circle((x, y), 3.0, facecolor=color, edgecolor=color, lw=0, zorder=z + 2))
    for i, ang in enumerate(range(0, 360, 45)):
        th = np.radians(ang)
        major = ang % 90 == 0
        r_in = 0.12 * radius
        r_out = radius * (1.0 if major else 0.82)
        # diamond point
        perp = th + np.pi / 2
        w = radius * (0.11 if major else 0.07)
        tip = (x + r_out * np.sin(th), y + r_out * np.cos(th))
        base_l = (x + r_in * np.sin(th) - w * np.sin(perp), y + r_in * np.cos(th) - w * np.cos(perp))
        base_r = (x + r_in * np.sin(th) + w * np.sin(perp), y + r_in * np.cos(th) + w * np.cos(perp))
        mid = (x + 0.45 * r_out * np.sin(th), y + 0.45 * r_out * np.cos(th))
        fill_a = "#c1121f" if ang == 0 else color
        fill_b = light
        ax.add_patch(MPoly([tip, base_l, mid], closed=True, facecolor=fill_a, edgecolor=color, lw=0.4, zorder=z + 1))
        ax.add_patch(MPoly([tip, base_r, mid], closed=True, facecolor=fill_b, edgecolor=color, lw=0.4, zorder=z + 1))
    for ang, lab in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
        th = np.radians(ang)
        ax.text(
            x + (radius + 11) * np.sin(th),
            y + (radius + 11) * np.cos(th),
            lab,
            ha="center",
            va="center",
            fontsize=8,
            fontweight="bold",
            color="#c1121f" if lab == "N" else color,
            zorder=z + 3,
        )


def draw_alarm_circle(ax, color="#d00000", lw=1.8, label=True, label_color=None, z=4):
    ax.add_patch(Circle((0, 0), AM_R, fill=False, edgecolor=color, lw=lw, zorder=z))
    if label:
        # south-east of the pin, on the arc, clear of land (land starts y>~43, x>~251)
        ang = np.radians(130)  # a bit south of east? 130 from north is SE
        # use ~125° so it's SSE-SE, below the land
        ang = np.radians(152)
        lx, ly = (AM_R + 12) * np.sin(ang), (AM_R + 12) * np.cos(ang)
        ax.text(
            lx,
            ly,
            "160 ft alarm",
            ha="center",
            va="center",
            fontsize=7.5,
            fontweight="bold",
            color="#8a0000",
            zorder=z + 2,
            bbox=dict(boxstyle="round,pad=0.20", facecolor="white", edgecolor=color, linewidth=0.5, alpha=0.94),
        )


def draw_locator_inset(ax, last_x, last_y, land, labels, pal, loc="upper left"):
    """10 nm overview of the example islands cays, boat at Boat dashboard, box = main chart extent."""
    if loc == "upper left":
        ins = ax.inset_axes([0.03, 0.68, 0.30, 0.30])
    elif loc == "lower right":
        ins = ax.inset_axes([0.67, 0.03, 0.30, 0.30])
    else:
        ins = ax.inset_axes(loc)
    half = INSET_NM * NM_FT / 2.0
    ins.set_xlim(-half, half)
    ins.set_ylim(-half, half)
    ins.set_aspect("equal")
    ins.set_xticks([])
    ins.set_yticks([])
    ins.set_facecolor(pal["inset_water"])
    for s in ins.spines.values():
        s.set_color(pal["inset_frame"])
        s.set_linewidth(1.6)
    # clip land to inset
    view = ShapelyBox(-half, -half, half, half)
    add_shapely(
        ins,
        land.intersection(view),
        facecolor=pal["inset_land"],
        edgecolor=pal["inset_coast"],
        lw=0.45,
        zorder=1,
    )
    # labels that fall inside
    for name, lx, ly, _kind in labels:
        if abs(lx) < half * 0.92 and abs(ly) < half * 0.92:
            # nudge Example island B label so it isn't under the boat
            tx, ty = lx, ly
            if name == "Example island B":
                tx, ty = lx + 1800, ly + 2200
            ins.text(
                tx,
                ty,
                name,
                fontsize=5.4,
                color=pal["inset_text"],
                ha="center",
                va="center",
                zorder=5,
                path_effects=halo(pal["inset_halo"], 2.0),
            )
    # Visible "you are here" ring (true 700 ft box is only a few pixels at 10 nm)
    here_r = 2800  # ~0.46 nm, large enough to read on the inset
    ins.add_patch(Circle((last_x, last_y), here_r, fill=False, edgecolor="white", lw=3.0, zorder=6))
    ins.add_patch(Circle((last_x, last_y), here_r, fill=False, edgecolor=pal["inset_box"], lw=1.5, zorder=6.1))
    # true coverage box (accurate, drawn on top of the ring)
    w, h = XMAX - XMIN, YMAX - YMIN
    ins.add_patch(Rectangle((XMIN, YMIN), w, h, fill=False, edgecolor="white", lw=2.2, zorder=6.2))
    ins.add_patch(Rectangle((XMIN, YMIN), w, h, fill=False, edgecolor=pal["inset_box"], lw=1.1, zorder=6.3))
    # Boat dashboard position (symbol, not to scale) — small chevron
    boat = [
        (0, 900),
        (550, -700),
        (0, -350),
        (-550, -700),
    ]
    ins.add_patch(
        MPoly(
            np.c_[last_x + np.array([p[0] for p in boat]), last_y + np.array([p[1] for p in boat])],
            closed=True,
            facecolor=pal["inset_boat"],
            edgecolor=pal["inset_frame"],
            lw=0.6,
            zorder=7,
        )
    )
    # compact north tick inside the inset, top-right, clear of labels
    ins.annotate(
        "",
        xy=(half * 0.82, half * 0.72),
        xytext=(half * 0.82, half * 0.52),
        arrowprops=dict(arrowstyle="-|>", color=pal["inset_text"], lw=1.0, mutation_scale=7),
        zorder=8,
    )
    ins.text(
        half * 0.82,
        half * 0.78,
        "N",
        ha="center",
        va="bottom",
        fontsize=5.4,
        fontweight="bold",
        color=pal["inset_text"],
        zorder=8,
        path_effects=halo(pal["inset_halo"], 1.6),
    )
    # tiny scale: 2 nm
    sx, sy = -half + 0.10 * half, -half + 0.10 * half
    sl = 2 * NM_FT
    ins.plot([sx, sx + sl], [sy, sy], color=pal["inset_text"], lw=1.5, zorder=8, solid_capstyle="butt")
    ins.plot([sx, sx], [sy - 400, sy + 400], color=pal["inset_text"], lw=1.3, zorder=8)
    ins.plot([sx + sl, sx + sl], [sy - 400, sy + 400], color=pal["inset_text"], lw=1.3, zorder=8)
    ins.text(
        sx + sl / 2,
        sy + 700,
        "2 nm",
        ha="center",
        va="bottom",
        fontsize=5.2,
        color=pal["inset_text"],
        zorder=8,
        path_effects=halo(pal["inset_halo"], 1.8),
    )
    ins.text(
        0.04,
        0.96,
        "10 nm",
        transform=ins.transAxes,
        ha="left",
        va="top",
        fontsize=5.4,
        color=pal["inset_text"],
        zorder=8,
        path_effects=halo(pal["inset_halo"], 1.8),
    )
    return ins


def draw_title(fig, text, color="#111"):
    fig.text(0.015, 0.975, text, ha="left", va="top", fontsize=10.5, fontweight="bold", color=color)


def draw_icon_note(ax, color, halo_color="white"):
    ax.text(
        0.98,
        0.012,
        "Boat dashboard icon to scale (40 × 21 ft)  ·  © OpenStreetMap",
        transform=ax.transAxes,
        ha="right",
        va="bottom",
        fontsize=5.3,
        color=color,
        zorder=30,
        path_effects=halo(halo_color, 2.0),
    )


def draw_neighbor1(ax, nx, ny, pal, style="cat"):
    # Heading was not reported (AIS Class B). Icon is pointed into the wind.
    hdg = WIND_FROM
    if style == "chevron":
        draw_chevron(ax, nx, ny, hdg, length=28, color=pal["nev"], edge=pal["nev_edge"], lw=0.8, z=8)
    else:
        draw_catamaran(
            ax,
            nx,
            ny,
            hdg,
            loa=NEV_LOA,
            beam=NEV_BEAM,
            hull_w=3.2,
            hull=pal["nev"],
            edge=pal["nev_edge"],
            cabin=pal.get("nev_cabin", pal["nev_edge"]),
            lw=0.7,
            z=8,
        )
    ax.text(
        nx + 18,
        ny - 28,
        "NEIGHBOR 1\n164 ft  186°",
        ha="left",
        va="top",
        fontsize=7.0,
        fontweight="bold",
        color=pal["nev_text"],
        zorder=12,
        path_effects=halo(pal.get("text_halo", "white"), 2.8),
    )


def draw_rode_line(ax, last, color, text_color, halo_color="white"):
    ax.plot([0, last.x_r], [0, last.y_r], color=color, lw=1.15, zorder=7, solid_capstyle="round")
    mx, my = last.x_r * 0.38, last.y_r * 0.38
    ax.text(
        mx,
        my - 11,
        f"{last.dist:.0f} ft  {last.brg:.0f}° {compass_label(last.brg)}",
        ha="center",
        va="bottom",
        fontsize=7.4,
        fontweight="bold",
        color=text_color,
        zorder=12,
        path_effects=halo(halo_color, 3.0),
    )


def info_line(ax, last, color, halo_color="white", loc=(0.03, 0.64)):
    t = last.t
    text = (
        f"{t.strftime('%-I:%M %p')} ET  ·  heading {last.hdg:.0f}°  ·  depth {last.depth:.1f} ft\n"
        f"Furthest 174 ft at 11:59 AM"
    )
    ax.text(
        loc[0],
        loc[1],
        text,
        transform=ax.transAxes,
        ha="left",
        va="top",
        fontsize=6.8,
        color=color,
        zorder=25,
        path_effects=halo(halo_color, 2.6),
        linespacing=1.35,
    )


# ---------------------------------------------------------------------------
# Tracks / heatmap
# ---------------------------------------------------------------------------
def draw_fading_track(ax, df, cmap, norm, lw=1.6, step=4, z=5):
    x = df.x_r.values[::step]
    y = df.y_r.values[::step]
    t0 = df.t.iloc[0]
    tsec = (df.t.iloc[::step] - t0).dt.total_seconds().values
    pts = np.c_[x, y].reshape(-1, 1, 2)
    segs = np.concatenate([pts[:-1], pts[1:]], axis=1)
    c = 0.5 * (tsec[:-1] + tsec[1:])
    # also fade width / alpha via color only
    lc = LineCollection(segs, cmap=cmap, norm=norm, linewidths=lw, zorder=z, capstyle="round", joinstyle="round")
    lc.set_array(c)
    ax.add_collection(lc)
    return lc


def draw_heatmap(ax, df, cmap, z=5):
    x = df.x_r.values
    y = df.y_r.values
    pad = 50
    hxmin, hxmax = float(x.min() - pad), float(x.max() + pad)
    hymin, hymax = float(y.min() - pad), float(y.max() + pad)
    bins = 55
    H, xe, ye = np.histogram2d(x, y, bins=bins, range=[[hxmin, hxmax], [hymin, hymax]])
    H = gaussian_filter(H, sigma=2.8)
    cutoff = np.percentile(H[H > 0], 15) if np.any(H > 0) else 0
    Hm = np.ma.masked_where(H < cutoff, H)
    vmax = np.percentile(H, 98)
    extent = [xe[0], xe[-1], ye[0], ye[-1]]
    im = ax.imshow(
        Hm.T,
        origin="lower",
        extent=extent,
        cmap=cmap,
        interpolation="bilinear",
        alpha=0.92,
        zorder=z,
        aspect="equal",
        vmin=0,
        vmax=max(vmax, 1e-6),
    )
    # a couple of density contours so the sit area reads even under the boat
    xs = 0.5 * (xe[:-1] + xe[1:])
    ys = 0.5 * (ye[:-1] + ye[1:])
    levels = [np.percentile(H, q) for q in (60, 85) if np.percentile(H, q) > cutoff]
    if levels:
        ax.contour(
            xs, ys, H.T, levels=levels, colors="#7a1a00", linewidths=(0.7, 1.1), zorder=z + 0.5, alpha=0.75,
        )
    return im


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------
def style_A(df, land_data, last, nx, ny):
    """ENC-style nautical chart, catamaran + classic anchor."""
    pal = dict(
        water="#c5d9e6",
        land="#f0e2bc",
        coast="#2b261c",
        inset_water="#c5d9e6",
        inset_land="#f0e2bc",
        inset_coast="#2b261c",
        inset_frame="#1a1a1a",
        inset_text="#1a1a1a",
        inset_halo="#f3efe4",
        inset_box="#c1121f",
        inset_boat="#1a1a1a",
        nev="#efe6c8",
        nev_edge="#3a3020",
        nev_cabin="#d9cda8",
        nev_text="#1a1a1a",
        text_halo="white",
    )
    fig = plt.figure(figsize=(8, 8), dpi=150, facecolor="#f4f1ea")
    ax = setup_square_ax(fig, pal["water"])
    draw_title(fig, "A  ·  Nautical chart  ·  Example island B  ·  11:53 AM–4:56 PM ET Nov 17")

    view = ShapelyBox(XMIN, YMIN, XMAX, YMAX)
    add_shapely(ax, land_data["land"].intersection(view), pal["land"], pal["coast"], lw=1.15, zorder=1)
    # shore label
    ax.text(
        355,
        250,
        "Example island B",
        fontsize=8,
        color=pal["coast"],
        fontstyle="italic",
        ha="center",
        zorder=6,
        path_effects=halo("#f0e2bc", 2.5),
    )

    # light 50 ft rings, very faint
    for r in (50, 100, 150, 200):
        ax.add_patch(Circle((0, 0), r, fill=False, edgecolor="#6d7c88", lw=0.4, ls=(0, (2, 3)), zorder=2, alpha=0.45))
    ax.add_patch(Circle((0, 0), RODE_FT, fill=False, edgecolor="#3d5a6c", lw=0.9, ls=(0, (4, 3)), zorder=3, alpha=0.8))
    ax.text(-RODE_FT - 6, 8, "125 ft chain", fontsize=6, color="#3d5a6c", ha="right", va="bottom", zorder=6,
            path_effects=halo(pal["water"], 2.2))
    draw_alarm_circle(ax, color="#c1121f", lw=1.7, label_color="#8a0000")

    t0 = df.t.iloc[0]
    tsec = (df.t - t0).dt.total_seconds().values
    cmap = LinearSegmentedColormap.from_list("trk", ["#5c4a7a", "#d35400", "#f0c419"])
    norm = Normalize(tsec.min(), tsec.max())
    # pale envelope of the sitting area, then a thinned time-colored track
    from shapely.geometry import MultiPoint
    hull = MultiPoint(np.c_[df.x_r.values, df.y_r.values]).convex_hull.buffer(3)
    add_shapely(ax, hull, "#f3d9a0", "#b07a2a", lw=0.5, zorder=4, alpha=0.45)
    draw_fading_track(ax, df, cmap, norm, lw=0.85, step=8, z=5)

    draw_anchor_glyph(ax, 0, 0, size=17, fill="#1a1a1a", disc="#f4e27a", disc_edge="#1a1a1a", z=9)
    draw_rode_line(ax, last, color="#1f6b3a", text_color="#145c2b", halo_color="white")
    draw_catamaran(ax, last.x_r, last.y_r, last.hdg, hull="#f7fbff", edge="#1a1a1a", cabin="#cfd6df", lw=0.9, z=10)
    ax.text(
        last.x_r - 8,
        last.y_r + 18,
        "BOAT DASHBOARD",
        fontsize=7.2,
        fontweight="bold",
        color="#111",
        ha="right",
        va="bottom",
        zorder=12,
        path_effects=halo("white", 2.8),
    )
    draw_neighbor1(ax, nx, ny, pal, style="cat")

    # wind just outside the alarm, upwind (067°)
    wr = AM_R + 28
    wx, wy = wr * np.sin(np.radians(WIND_FROM)), wr * np.cos(np.radians(WIND_FROM))
    draw_wind_arrow(ax, wx, wy, length=64, color="#0a5f8f", fontsize=7.6, lw=1.8)

    draw_north_arrow(ax, 40, 330, length=36, color="#111", accent="#c1121f")
    draw_scale_bar(ax, -265, -275, color="#111", tick="white", fontsize=8)
    draw_locator_inset(ax, last.x_r, last.y_r, land_data["land"], land_data["labels"], pal)
    info_line(ax, last, "#111", "white", loc=(0.03, 0.655))
    # compact legend
    legend_items(ax, [
        ("Boat dashboard", "#f7fbff", "#1a1a1a"),
        ("NEIGHBOR 1", pal["nev"], pal["nev_edge"]),
        ("160 ft alarm", None, "#c1121f"),
        ("Track (time)", "#d35400", "#d35400"),
    ], facecolor="#f4f1ea", edge="#333", text="#111", loc=(0.97, 0.28))
    draw_icon_note(ax, "#333", "white")
    save_fig(fig, OUT / "style_A.png")


def legend_items(ax, items, facecolor, edge, text, loc=(0.97, 0.30)):
    """Tiny lower-right legend. items: (label, face, edge); face=None => line swatch."""
    x0, y0 = loc
    n = len(items)
    row_h = 0.028
    box_h = 0.016 + n * row_h
    box_w = 0.235
    ax.add_patch(
        FancyBboxPatch(
            (x0 - box_w, y0 - box_h),
            box_w,
            box_h,
            boxstyle="round,pad=0.006,rounding_size=0.01",
            facecolor=facecolor,
            edgecolor=edge,
            linewidth=0.6,
            transform=ax.transAxes,
            zorder=25,
            alpha=0.94,
        )
    )
    for i, (label, face, ed) in enumerate(items):
        y = y0 - 0.016 - i * row_h
        sx = x0 - box_w + 0.018
        if face is None:
            ax.plot(
                [sx - 0.010, sx + 0.010],
                [y, y],
                transform=ax.transAxes,
                color=ed,
                lw=1.8,
                zorder=26,
                solid_capstyle="round",
                clip_on=False,
            )
        else:
            ax.add_patch(
                Rectangle(
                    (sx - 0.012, y - 0.007),
                    0.024,
                    0.014,
                    transform=ax.transAxes,
                    facecolor=face,
                    edgecolor=ed,
                    lw=0.6,
                    zorder=26,
                    clip_on=False,
                )
            )
        ax.text(
            sx + 0.020,
            y,
            label,
            transform=ax.transAxes,
            ha="left",
            va="center",
            fontsize=6.3,
            color=text,
            zorder=26,
        )


def style_B(df, land_data, last, nx, ny):
    """Dark plotter night mode, fading track, chevron, 50 ft rings."""
    pal = dict(
        water="#07121d",
        land="#12283a",
        coast="#4e7c94",
        inset_water="#07121d",
        inset_land="#1a3a50",
        inset_coast="#7eb0c8",
        inset_frame="#d0e8f4",
        inset_text="#d8eef6",
        inset_halo="#07121d",
        inset_box="#ffe566",
        inset_boat="#ffe566",
        nev="#7ec8e8",
        nev_edge="#031018",
        nev_cabin="#0b2a3c",
        nev_text="#d8eef6",
        text_halo="#07121d",
    )
    fig = plt.figure(figsize=(8, 8), dpi=150, facecolor="#050b12")
    ax = setup_square_ax(fig, pal["water"])
    draw_title(fig, "B  ·  Plotter night mode  ·  Example island B  ·  11:53 AM–4:56 PM ET Nov 17", color="#d8eef6")
    # faint depth tint around the sitting area (we only know 7.1 ft at the boat; no field)
    ax.add_patch(Circle((last.x_r, last.y_r), 90, facecolor="#0b1c2c", edgecolor="none", alpha=0.9, zorder=0.5))

    view = ShapelyBox(XMIN, YMIN, XMAX, YMAX)
    add_shapely(ax, land_data["land"].intersection(view), pal["land"], pal["coast"], lw=0.9, zorder=1)
    ax.text(355, 250, "Example island B", fontsize=8, color="#8eb8cc", fontstyle="italic", ha="center", zorder=6,
            path_effects=halo("#07121d", 2.4))

    for r in range(50, 401, 50):
        ax.add_patch(Circle((0, 0), r, fill=False, edgecolor="#1a3a50", lw=0.7 if r % 100 else 1.05, zorder=2, alpha=0.95))
        if r in (50, 100, 150, 200, 250):
            ax.text(
                6,
                r + 2,
                f"{r}",
                fontsize=5.6,
                color="#4e7c94",
                ha="left",
                va="bottom",
                zorder=3,
            )
    draw_alarm_circle(ax, color="#ff4d6a", lw=1.8, label_color="#ffd0d6")

    t0 = df.t.iloc[0]
    tsec = (df.t - t0).dt.total_seconds().values
    cmap = LinearSegmentedColormap.from_list("night", ["#123044", "#1f7a8c", "#7ff3ff", "#fff4a3"])
    norm = Normalize(tsec.min(), tsec.max())
    draw_fading_track(ax, df, cmap, norm, lw=2.05, step=2, z=5)

    draw_anchor_glyph(ax, 0, 0, size=16, fill="#ffe566", ring="#ffe566", disc="#0b1c2c", disc_edge="#ffe566", z=9)
    draw_rode_line(ax, last, color="#b8ff9a", text_color="#d4ffc4", halo_color="#07121d")
    draw_chevron(ax, last.x_r, last.y_r, last.hdg, length=38, color="#ffe566", edge="#081018", lw=1.0, z=10)
    ax.text(last.x_r - 8, last.y_r + 16, "BOAT DASHBOARD", fontsize=7.2, fontweight="bold", color="#ffe566",
            ha="right", va="bottom", zorder=12, path_effects=halo("#07121d", 2.8))
    draw_neighbor1(ax, nx, ny, pal, style="chevron")

    wr = AM_R + 28
    wx, wy = wr * np.sin(np.radians(WIND_FROM)), wr * np.cos(np.radians(WIND_FROM))
    draw_wind_arrow(ax, wx, wy, length=64, color="#7ff3ff", label_color="#d8f8ff", fontsize=7.6, lw=1.8)

    draw_north_arrow(ax, 40, 330, length=36, color="#d8eef6", accent="#ff4d6a", halo_color="#07121d")
    draw_scale_bar(ax, -265, -275, color="#d8eef6", tick="#07121d", fontsize=8, label_color="#d8eef6")
    draw_locator_inset(ax, last.x_r, last.y_r, land_data["land"], land_data["labels"], pal)
    info_line(ax, last, "#d8eef6", "#07121d", loc=(0.03, 0.655))
    legend_items(ax, [
        ("Boat dashboard", "#ffe566", "#081018"),
        ("NEIGHBOR 1", pal["nev"], pal["nev_edge"]),
        ("160 ft alarm", None, "#ff4d6a"),
        ("Track, older→newer", "#7ff3ff", "#7ff3ff"),
        ("Rings every 50 ft", None, "#1a3a50"),
    ], facecolor="#0b1824", edge="#4e7c94", text="#d8eef6", loc=(0.97, 0.30))
    ax.text(
        0.98, 0.012,
        "Boat dashboard chevron slightly enlarged from 40 ft  ·  land © OpenStreetMap",
        transform=ax.transAxes, ha="right", va="bottom", fontsize=5.3, color="#8eb8cc", zorder=30,
        path_effects=halo("#07121d", 2.0),
    )
    save_fig(fig, OUT / "style_B.png")


def style_C(df, land_data, last, nx, ny):
    """Light paper-chart, density heatmap of where the boat sat, catamaran."""
    pal = dict(
        water="#e7f1f5",
        land="#f6ead0",
        coast="#3a3224",
        inset_water="#e7f1f5",
        inset_land="#f0dfb8",
        inset_coast="#3a3224",
        inset_frame="#2a2418",
        inset_text="#2a2418",
        inset_halo="#f7f1e4",
        inset_box="#b00020",
        inset_boat="#2a2418",
        nev="#fff6d8",
        nev_edge="#4a3c24",
        nev_cabin="#e8d9a8",
        nev_text="#2a2418",
        text_halo="#f7f1e4",
    )
    fig = plt.figure(figsize=(8, 8), dpi=150, facecolor="#f3ead8")
    ax = setup_square_ax(fig, pal["water"])
    # subtle paper tint already in facecolor; a faint neatline
    ax.set_facecolor(pal["water"])
    draw_title(fig, "C  ·  Paper chart + sitting density  ·  Example island B  ·  11:53 AM–4:56 PM ET Nov 17")

    view = ShapelyBox(XMIN, YMIN, XMAX, YMAX)
    add_shapely(ax, land_data["land"].intersection(view), pal["land"], pal["coast"], lw=1.2, zorder=1)
    ax.text(355, 250, "Example island B", fontsize=8, color="#3a3224", fontstyle="italic", ha="center", zorder=6,
            path_effects=halo("#f6ead0", 2.5))

    ax.add_patch(Circle((0, 0), RODE_FT, fill=False, edgecolor="#7a6a4a", lw=0.8, ls=(0, (4, 3)), zorder=3, alpha=0.75))
    draw_alarm_circle(ax, color="#b00020", lw=1.7, label_color="#7a0014")

    cmap = LinearSegmentedColormap.from_list(
        "sit",
        [(0.0, (1, 1, 1, 0)), (0.08, "#fff3b0"), (0.35, "#f4a261"), (0.65, "#e76f51"), (1.0, "#9d0208")],
    )
    draw_heatmap(ax, df, cmap, z=5)

    draw_anchor_glyph(ax, 0, 0, size=17, fill="#2a2418", disc="#f4e27a", disc_edge="#2a2418", z=9)
    draw_rode_line(ax, last, color="#3d6b2a", text_color="#2d551e", halo_color="#f7f1e4")
    draw_catamaran(ax, last.x_r, last.y_r, last.hdg, hull="#fffdf7", edge="#1a1a1a", cabin="#d5c9b0", lw=0.95, z=10)
    ax.text(last.x_r - 8, last.y_r + 18, "BOAT DASHBOARD", fontsize=7.2, fontweight="bold", color="#111",
            ha="right", va="bottom", zorder=12, path_effects=halo("white", 2.8))
    draw_neighbor1(ax, nx, ny, pal, style="cat")

    wr = AM_R + 28
    wx, wy = wr * np.sin(np.radians(WIND_FROM)), wr * np.cos(np.radians(WIND_FROM))
    draw_wind_arrow(ax, wx, wy, length=64, color="#0a5f8f", fontsize=7.6, lw=1.8)

    draw_north_arrow(ax, 40, 330, length=36, color="#2a2418", accent="#b00020", halo_color="#e7f1f5")
    draw_scale_bar(ax, -265, -275, color="#2a2418", tick="white", fontsize=8)
    draw_locator_inset(ax, last.x_r, last.y_r, land_data["land"], land_data["labels"], pal)
    info_line(ax, last, "#2a2418", "#e7f1f5", loc=(0.03, 0.655))
    legend_items(ax, [
        ("Boat dashboard", "#fffdf7", "#1a1a1a"),
        ("NEIGHBOR 1", pal["nev"], pal["nev_edge"]),
        ("160 ft alarm", None, "#b00020"),
        ("Where we sat (dense→hot)", "#e76f51", "#9d0208"),
    ], facecolor="#f7f1e4", edge="#3a3224", text="#2a2418", loc=(0.97, 0.28))
    draw_icon_note(ax, "#3a3224", "#f7f1e4")
    save_fig(fig, OUT / "style_C.png")


def style_D(df, land_data, last, nx, ny):
    """Minimal light infographic: no map tiles, rose, swing-arc band, large wind."""
    pal = dict(
        water="#f6f4ef",
        land="#e8e0cc",
        coast="#3a3224",
        inset_water="#e8eef2",
        inset_land="#e8dcb8",
        inset_coast="#3a3224",
        inset_frame="#222",
        inset_text="#222",
        inset_halo="#f6f4ef",
        inset_box="#c1121f",
        inset_boat="#111",
        nev="#ece6d4",
        nev_edge="#333",
        nev_cabin="#cfc8b4",
        nev_text="#111",
        text_halo="white",
    )
    fig = plt.figure(figsize=(8, 8), dpi=150, facecolor="#f6f4ef")
    ax = setup_square_ax(fig, pal["water"])
    draw_title(fig, "D  ·  Swing diagram  ·  Example island B  ·  11:53 AM–4:56 PM ET Nov 17")

    # swing-arc band from real bearings 238.7–271.2°, typical 118.55, furthest 173.71, min 111.27
    brg0, brg1 = 238.73, 271.18
    typ, far, near = 118.55, 173.71, 111.27
    # matplotlib Wedge: theta is from +x (east), CCW. Our bearing is from north, CW? No:
    # nav bearing 0=north, clockwise? Standard nav is clockwise from north.
    # matplotlib theta: 0=east, CCW.
    # A nav bearing b corresponds to matplotlib theta = 90 - b.
    def nav_to_mpl(b):
        return 90.0 - b

    # Wedge needs theta1 < theta2 going CCW. Bearings 239 to 271 clockwise from north
    # is a 32° sector on the WSW side. In mpl: 90-271 = -181, 90-239 = -149.
    # Going from bearing 239 to 271 clockwise (the occupied sector) is the short arc.
    # The wedge should span that short arc. In mpl CCW from theta(271) to theta(239):
    t1, t2 = nav_to_mpl(brg1), nav_to_mpl(brg0)  # -181 to -149
    # normalize
    # filled band: near→typical (where we usually sat)
    ax.add_patch(
        Wedge((0, 0), typ, t1, t2, width=typ - near, facecolor="#f4d58a", edgecolor="none", alpha=0.85, zorder=3)
    )
    # faint extension typical→furthest
    ax.add_patch(
        Wedge((0, 0), far, t1, t2, width=far - typ, facecolor="#f4d58a", edgecolor="none", alpha=0.28, zorder=3)
    )
    # outline arcs
    ax.add_patch(Arc((0, 0), 2 * typ, 2 * typ, theta1=t1, theta2=t2, color="#b8860b", lw=1.6, zorder=4))
    ax.add_patch(Arc((0, 0), 2 * far, 2 * far, theta1=t1, theta2=t2, color="#8a5a00", lw=1.3, ls=(0, (4, 3)), zorder=4))
    ax.add_patch(Arc((0, 0), 2 * near, 2 * near, theta1=t1, theta2=t2, color="#b8860b", lw=0.7, zorder=4))
    # radial edges of the sector
    for b in (brg0, brg1):
        ax.plot(
            [near * np.sin(np.radians(b)), far * np.sin(np.radians(b))],
            [near * np.cos(np.radians(b)), far * np.cos(np.radians(b))],
            color="#8a5a00",
            lw=0.7,
            zorder=4,
            alpha=0.8,
        )
    # labels on the arcs, mid-bearing
    # labels on the free edges of the sector, clear of the boat (~246°)
    ax.text(
        -(typ + 10),
        18,
        "typical 119 ft",
        fontsize=7.0,
        color="#6a4a00",
        fontweight="bold",
        ha="right",
        va="bottom",
        zorder=6,
        path_effects=halo("#f6f4ef", 2.6),
    )
    ax.text(
        (far + 12) * np.sin(np.radians(brg0 + 2)),
        (far + 12) * np.cos(np.radians(brg0 + 2)),
        "furthest 174 ft",
        fontsize=7.0,
        color="#6a4a00",
        fontweight="bold",
        ha="center",
        va="top",
        zorder=6,
        path_effects=halo("#f6f4ef", 2.6),
    )

    draw_alarm_circle(ax, color="#c1121f", lw=1.8, label_color="#8a0000")
    draw_anchor_glyph(ax, 0, 0, size=16, fill="#111", disc="#f4e27a", disc_edge="#111", z=9)
    draw_rode_line(ax, last, color="#2d6a3e", text_color="#1e4d2c", halo_color="#f6f4ef")
    draw_catamaran(ax, last.x_r, last.y_r, last.hdg, hull="#fbfbfd", edge="#111", cabin="#c8cdd6", lw=0.95, z=10)
    ax.text(last.x_r - 8, last.y_r + 18, "BOAT DASHBOARD", fontsize=7.2, fontweight="bold", color="#111",
            ha="right", va="bottom", zorder=12, path_effects=halo("white", 2.8))
    draw_neighbor1(ax, nx, ny, pal, style="cat")

    # large wind arrow, upwind of the pin, bigger than other styles
    wr = AM_R + 55
    wx, wy = wr * np.sin(np.radians(WIND_FROM)), wr * np.cos(np.radians(WIND_FROM))
    draw_wind_arrow(ax, wx, wy, length=110, color="#0a5f8f", fontsize=9.0, lw=2.6)

    draw_compass_rose(ax, 318, -205, radius=64, color="#222", light="#f6f4ef", z=8)
    # north is in the rose; still a small N is enough. No separate north pointer.

    draw_scale_bar(ax, -265, -275, color="#111", tick="white", fontsize=8)
    draw_locator_inset(ax, last.x_r, last.y_r, land_data["land"], land_data["labels"], pal)
    info_line(ax, last, "#111", "white", loc=(0.03, 0.655))
    legend_items(ax, [
        ("Boat dashboard", "#fbfbfd", "#111"),
        ("NEIGHBOR 1", pal["nev"], pal["nev_edge"]),
        ("160 ft alarm", None, "#c1121f"),
        ("Typical sit (119 ft)", "#f4d58a", "#b8860b"),
        ("Furthest reach (174 ft)", None, "#8a5a00"),
    ], facecolor="#f6f4ef", edge="#333", text="#111", loc=(0.97, 0.52))
    ax.text(
        0.98, 0.012,
        "Boat dashboard icon to scale (40 × 21 ft)  ·  inset land © OpenStreetMap",
        transform=ax.transAxes, ha="right", va="bottom", fontsize=5.3, color="#333", zorder=30,
        path_effects=halo("white", 2.0),
    )
    save_fig(fig, OUT / "style_D.png")


def contact_sheet():
    caps = [
        ("A", "Nautical chart — catamaran & classic anchor"),
        ("B", "Plotter night mode — fading track & 50 ft rings"),
        ("C", "Paper chart — heat map of where we sat"),
        ("D", "Swing diagram — typical/furthest arc & wind"),
    ]
    files = [OUT / f"style_{k}.png" for k, _ in caps]
    tile = 860
    pad = 24
    label_h = 52
    title_h = 70
    cols, rows = 2, 2
    W = cols * tile + (cols + 1) * pad
    H = title_h + rows * (tile + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (W, H), (250, 248, 244))
    dr = ImageDraw.Draw(sheet)
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
        font_cap = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
        font_letter = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
    except Exception:
        font_title = font_cap = font_letter = ImageFont.load_default()
    dr.text((pad, 20), "Storm Report chart styles  —  Example island B, 4:56 PM ET Nov 17", fill=(20, 20, 20), font=font_title)
    for i, ((letter, cap), path) in enumerate(zip(caps, files)):
        r, c = divmod(i, 2)
        x = pad + c * (tile + pad)
        y = title_h + pad + r * (tile + label_h + pad)
        im = Image.open(path).convert("RGB").resize((tile, tile), Image.Resampling.LANCZOS)
        # thin frame
        sheet.paste(im, (x, y))
        dr.rectangle([x - 1, y - 1, x + tile, y + tile], outline=(30, 30, 30), width=2)
        dr.text((x, y + tile + 8), f"{letter}   {cap}", fill=(20, 20, 20), font=font_cap)
    dest = OUT / "contact_sheet.png"
    sheet.save(dest, optimize=True)
    print("wrote", dest, sheet.size, dest.stat().st_size)


def main():
    df = load_helm()
    last = df.iloc[-1]
    land_data = load_land()
    nx, ny = load_neighbor1_xy()
    print(
        "last", last.t, "hdg", float(last.hdg), "depth", float(last.depth),
        "dist", float(last.dist), "brg", float(last.brg),
        "neighbor1", nx, ny,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    style_A(df, land_data, last, nx, ny)
    style_B(df, land_data, last, nx, ny)
    style_C(df, land_data, last, nx, ny)
    style_D(df, land_data, last, nx, ny)
    contact_sheet()
    print("done")


if __name__ == "__main__":
    main()
