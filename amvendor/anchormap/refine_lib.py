"""Refined anchor regions for the Example anchorage C watch (Nov 20 2026 review).
Geometric rule: the anchor can't be closer than the shortest plausible rode's horizontal reach
to ANY bow fix, nor farther than the longest plausible reach. Each fix clips the possible-anchor area to an
annulus; the intersection (1st/99th percentile of fixes + GPS slack) is the feasible region. The refined
region = locked 95% oval (afternoon wind lie + unknown scope) clipped to that feasible region.
Min reach = 3:1 rode lying out with no pile-up: rode - vertical = 2*V (V = depth + bow height).
Max reach = 7:1 rode bar-tight: sqrt((7V)^2 - V^2).  Read-only: nothing here touches the Pi."""
import math, numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

DEPTH_FT = 11.5   # Boat dashboard's sounder 11.3-11.6 ft at this spot; neighbours within a few hundred ft on the same sand
BOW_FT = {"NEIGHBOR 17": 6.5, "NEIGHBOR 18": 6.0, "NEIGHBOR 1": 4.0, "NEIGHBOR 19": 4.5, "NEIGHBOR 22": 4.0}   # assumed bow-roller height by AIS length
SLACK_HDG_FT = 15.0   # GPS + broadcast-heading error on a 62 ft antenna lever
SLACK_FT = 10.0       # GPS (AIS class A/B) noise
GRID = 2.0


V_UNC_FT = 3.0   # depth + bow-height uncertainty for neighbours
WIND_MIN_KN = 8.0        # steady breeze threshold matching core.STEADY_WIND_MIN_KN
WIND_MIN_FIXES = 5       # minimum fixes in >= WIND_MIN_KN wind to apply upwind constraint
WIND_MAX_MED_DEG = 45.0  # max median |bearing(boat->anchor) - wind_from| in steady wind


def rode_estimate(reach99, V, reach_range=None, slack=10.0, v_unc=3.0):
    """Estimated rode = sqrt(reach^2 + V^2), reach = 99% bow-to-anchor distance (rode near bar-tight at full swing).
    +/- combines: anchor-region spread (5-95% of the reach the region allows), GPS/heading slack, and V uncertainty.
    It is the shortest rode consistent with the swing: in light air a boat rarely stretches her rode fully, so the true
    rode can be longer (one-sided error not in the +/-)."""
    rode = math.sqrt(reach99 ** 2 + V ** 2)
    half = 0.5 * (reach_range[1] - reach_range[0]) if reach_range is not None else 0.0
    dv = V / rode * v_unc
    pm = math.sqrt(half ** 2 + slack ** 2 + dv ** 2)
    return dict(ft=int(5 * round(rode / 5)), pm_ft=int(max(5, 5 * math.ceil(pm / 5))), reach99_ft=round(reach99), V_ft=round(V, 1),
                region_half_range_ft=round(half), text=f"{5 * round(rode / 5):.0f} ± {max(5, 5 * math.ceil(pm / 5)):.0f}")


def reach_limits(name):
    V = DEPTH_FT + BOW_FT.get(name, 5.0)
    return V, 2 * V, math.sqrt((7 * V) ** 2 - V ** 2)


def _ell_r(up, cr, axis_deg, b):
    t = np.radians(b - axis_deg)
    return 1.0 / np.sqrt((np.cos(t) / up) ** 2 + (np.sin(t) / cr) ** 2)


def _contours(gx, gy, mask):
    fig = plt.figure(); cs = plt.contour(gx, gy, mask.astype(float), levels=[0.5]); plt.close(fig)
    return [p.tolist() for p in cs.allsegs[0] if len(p) > 3]


def ellipse95(Q):
    c = Q.mean(0); C = np.cov(Q.T); w, v = np.linalg.eigh(C)
    k = math.sqrt(5.991)  # 95% of a 2-D normal; for a uniform region ~ its full extent
    a, b = k * math.sqrt(max(w[1], 1e-6)), k * math.sqrt(max(w[0], 1e-6))
    ax = (math.degrees(math.atan2(v[0, 1], v[1, 1])) + 360) % 180
    return dict(cx=float(c[0]), cy=float(c[1]), up=float(a), cr=float(b), axis=float(ax))


def bow_xy(b, fb, fc, anchor=None):
    """Bow positions: broadcast heading if she sends one, else rode bearing toward `anchor` (antenna->anchor)."""
    xa, ya = b.x.values.astype(float), b.y.values.astype(float)
    h = b.heading_true_deg.where((b.heading_true_deg >= 0) & (b.heading_true_deg < 360)).values
    if np.isfinite(h).mean() > 0.5:
        h = pd.Series(h).ffill().bfill().values; th = np.radians(h)
        return xa + fb * np.sin(th) - fc * np.cos(th), ya + fb * np.cos(th) + fc * np.sin(th), True
    if anchor is None: return xa, ya, False
    dx, dy = anchor[0] - xa, anchor[1] - ya; d = np.maximum(np.hypot(dx, dy), 1e-6)
    s = np.minimum(fb, d)
    return xa + s * dx / d, ya + s * dy / d, False


def refine_boat(name, b, fb, fc, lock, wind_from=None, wind_kn=None):
    V, rmin, rmax = reach_limits(name)
    xa, ya = b.x.values.astype(float), b.y.values.astype(float)
    bx, by, has_h = bow_xy(b, fb, fc)
    cx0, cy0 = float(np.median(xa)), float(np.median(ya))
    gx, gy = np.meshgrid(np.arange(cx0 - 260, cx0 + 261, GRID), np.arange(cy0 - 260, cy0 + 261, GRID))
    P = np.c_[gx.ravel(), gy.ravel()]
    idx = np.linspace(0, len(xa) - 1, min(len(xa), 1500)).astype(int)
    if has_h:
        D = np.hypot(bx[idx][None, :] - P[:, :1], by[idx][None, :] - P[:, 1:]); slack = SLACK_HDG_FT
    else:   # rode bearing: bow sits fb ft from the antenna on the line to the anchor
        D = np.hypot(xa[idx][None, :] - P[:, :1], ya[idx][None, :] - P[:, 1:]) - fb; slack = SLACK_FT
    lo = np.percentile(D, 1, axis=1); hi = np.percentile(D, 99, axis=1)
    feas = (lo >= rmin - slack) & (hi <= rmax + slack)
    brg = (np.degrees(np.arctan2(P[:, 0] - lock["cx"], P[:, 1] - lock["cy"])) + 360) % 360
    inov = np.hypot(P[:, 0] - lock["cx"], P[:, 1] - lock["cy"]) <= _ell_r(lock["up"], lock["cr"], lock["axis"], brg)
    reg = feas & inov; basis = "swing-fit oval (refit every run) clipped to the min/max-reach rule"
    if reg.sum() < 10:
        # in light air a boat rides back over her own chain (some fixes come closer to the
        # anchor than a laid-out 3:1 rode allows), the same reason Boat dashboard's own fit doesn't apply the min-reach floor.
        # Then keep her swing-fit oval and clip it by the max-reach rule only, instead of dropping the oval and
        # drawing the whole max-reach lens (which runs across her track and reads like a drag direction).
        feas_max = hi <= rmax + slack
        if (feas_max & inov).sum() >= 10:
            reg = feas_max & inov; basis = "swing-fit oval (refit every run) clipped to the max-reach rule (she rode over her chain: min reach not applied)"
    if reg.sum() < 10:
        reg = feas; basis = "feasible region only (swing-fit oval lies wholly inside the minimum reach)"
    if wind_from is not None and wind_kn is not None and reg.sum() >= 10:
        # in steady wind boats lie downwind of their anchors, so drop candidate
        # anchor lobes that put the hook far off-wind (e.g. a mirror lobe on the wrong side of a partial arc).
        wf = np.asarray(wind_from, float)[idx]; wk = np.asarray(wind_kn, float)[idx]
        mw = np.isfinite(wf) & np.isfinite(wk) & (wk >= WIND_MIN_KN)
        if mw.sum() >= WIND_MIN_FIXES:
            wi = np.flatnonzero(mw)
            if len(wi) > 200:
                wi = wi[np.linspace(0, len(wi) - 1, 200).round().astype(int)]
            ux = np.sin(np.radians(wf[wi])); uy = np.cos(np.radians(wf[wi]))
            x_ref = bx[idx][wi] if has_h else xa[idx][wi]
            y_ref = by[idx][wi] if has_h else ya[idx][wi]
            cand = np.flatnonzero(reg)
            vx = P[cand, :1] - x_ref[None, :]; vy = P[cand, 1:] - y_ref[None, :]
            cos_a = (vx * ux[None, :] + vy * uy[None, :]) / np.maximum(np.hypot(vx, vy), 1e-6)
            ok_c = np.median(cos_a, axis=1) >= math.cos(math.radians(WIND_MAX_MED_DEG))
            if ok_c.sum() >= 10:
                reg2 = np.zeros_like(reg)
                reg2[cand[ok_c]] = True
                reg = reg2
                basis = basis + " + upwind in steady breeze"
    Q = P[reg]; e = ellipse95(Q); hiR = hi[reg]
    c = np.array([e["cx"], e["cy"]])
    if not reg[np.argmin(np.hypot(P[:, 0] - c[0], P[:, 1] - c[1]))]:
        c = Q[np.argmin(np.hypot(Q[:, 0] - c[0], Q[:, 1] - c[1]))]   # centroid fell outside (curved region): nearest region point
    bx2, by2, _ = bow_xy(b, fb, fc, anchor=c)
    dB = np.hypot(bx2 - c[0], by2 - c[1])
    r = float(np.ceil(np.percentile(dB, 99) / 5) * 5)
    rode = rode_estimate(float(np.percentile(dB, 99)), V, np.percentile(hiR, [5, 95]) if len(hiR) else None, slack, V_UNC_FT)
    lock_lo = float(np.percentile(np.hypot(*( (bow_xy(b, fb, fc, anchor=(lock["cx"], lock["cy"]))[0] - lock["cx"]),
                                              (bow_xy(b, fb, fc, anchor=(lock["cx"], lock["cy"]))[1] - lock["cy"]) )), 1))
    # how much of the locked oval sat inside min reach of the bow track
    bad = inov & (lo < rmin - slack)
    return dict(name=name, V_ft=round(V, 1), min_reach_ft=round(rmin), max_reach_ft=round(rmax), heading_broadcast=has_h,
                antenna_from_bow_ft=round(fb), n_fixes=int(len(b)), basis=basis, rode=rode,
                cx=float(c[0]), cy=float(c[1]), r=r, bow_dist_pct=dict(zip(["p1", "p50", "p95", "p99", "max"], np.percentile(dB, [1, 50, 95, 99, 100]).round().tolist())),
                region_area_sqft=int(reg.sum() * GRID ** 2), feasible_area_sqft=int(feas.sum() * GRID ** 2),
                ellipse95=e, region_paths=_contours(gx, gy, reg.reshape(gx.shape)),
                locked=dict(cx=lock["cx"], cy=lock["cy"], r=lock["r"], up=lock["up"], cr=lock["cr"], axis=lock["axis"],
                            area_sqft=int(math.pi * lock["up"] * lock["cr"]),
                            share_inside_min_reach=round(float(bad.sum()) / max(int(inov.sum()), 1), 2)),
                anchor_shift_ft=round(math.hypot(c[0] - lock["cx"], c[1] - lock["cy"])),
                bow_xy=(bx2, by2))


def refine_ours(g15, chain_ft, v_ft, gps_slack=5.0, prior=(0.0, 0.0), prior_r=20.0):
    """Boat dashboard: known 75 ft chain. Hard rule = max reach (chain bar-tight + GPS slack) from every 15-s roller fix.
    The min-reach rule is tested but NOT applied for us: the roller came within ~14 ft of the drop pin, so the chain
    lay curved on the bottom (it can't be a hard floor when a boat rides back over her chain).
    Prior = drop-analysis pin (95% ~15 ft) widened to 20 ft."""
    rmin, rmax = chain_ft - v_ft, math.sqrt(chain_ft ** 2 - v_ft ** 2)
    x, y = g15.x.values, g15.y.values
    gx, gy = np.meshgrid(np.arange(-160, 161, 1.0), np.arange(-160, 161, 1.0)); P = np.c_[gx.ravel(), gy.ravel()]
    idx = np.linspace(0, len(x) - 1, min(len(x), 1500)).astype(int)
    D = np.hypot(x[idx][None, :] - P[:, :1], y[idx][None, :] - P[:, 1:])
    lo, hi = np.percentile(D, 0.5, axis=1), np.percentile(D, 99.5, axis=1)
    feas = hi <= rmax + gps_slack
    inpr = np.hypot(P[:, 0] - prior[0], P[:, 1] - prior[1]) <= prior_r
    reg = feas & inpr
    if reg.sum() < 5: reg = feas
    Q = P[reg]; e = ellipse95(Q); cen = Q.mean(0)
    dB = np.hypot(x - cen[0], y - cen[1])
    best_min = float(lo[feas].max()) if feas.any() else float("nan")
    rode = rode_estimate(float(np.percentile(dB, 99)), v_ft, np.percentile(hi[reg], [5, 95]) if reg.any() else None, gps_slack, 1.0)
    rode["actual_chain_ft"] = chain_ft
    return dict(min_reach_laid_out_ft=round(rmin, 1), max_reach_ft=round(rmax, 1), feasible_area_sqft=int(feas.sum()),
                region_area_sqft=int(reg.sum()), largest_min_distance_possible_ft=round(best_min), rode=rode,
                cx=float(cen[0]), cy=float(cen[1]), shift_from_drop_ft=round(float(math.hypot(*cen)), 1),
                shift_brg=round((math.degrees(math.atan2(cen[0], cen[1])) + 360) % 360), ellipse95=e,
                r=float(np.ceil(np.percentile(dB, 99) / 5) * 5),
                roller_dist_pct=dict(zip(["p1", "p50", "p95", "p99", "max"], np.percentile(dB, [1, 50, 95, 99, 100]).round().tolist())),
                region_paths=_contours(gx, gy, reg.reshape(gx.shape)))
