"""Freezer (Isotherm CR90F) and chest freezer (BougeRV CR28, ECO) duty cycles for the Boat dashboard app
Refrigeration tab. Read-only: reads ~/power/YYYY-MM-DD.csv, writes nothing.

How the two compressors are separated from the house shunt current (house_load_a, 5 s rows):
- The fridge compressor is labelled with the same run detection as fridge_badge.py / fridge_duty.py
  (steps 2.9-7.0 A, on if >= 3.3 A).
- Floor = 10th percentile of the fridge-off current in a centred 40 min window. It follows the
  always-on load, which includes the CR90F while it runs. adj = current - floor.
- Chest freezer (ECO, about 2.7 A): with the fridge off, adj sits near 0.4 A (chest off) or 2.7 A
  (chest on); with the fridge on, near 4.8 A or 7.6 A. Each sample inside those bands is assigned to
  the nearer level (levels fitted on the last 24 h), then taken to 1-minute majority and runs shorter
  than 4 min are merged (other small loads). Duty = chest-on minutes / classified minutes, last 24 h.
  Samples outside the bands (watermaker, cooking, etc.) are left out.
- CR90F freezer (about 4.4 A) (revised Dec 19, 2026): it is part of the floor, so its off-cycles show as a
  drop of about 4.4 A. The old test (1-minute median fridge-off current more than 2.5 A below the centred
  3 h 5th percentile) missed off-cycles while the chest freezer (~2.7 A) was running, could not see them
  while the fridge ran, and broke once the freezer itself cycled (the 5th percentile then sank to the
  off level). It also missed the Dec 18 defrost.
  New test:
  1. Residual = current - fridge draw (median step of the detected fridge runs, 12 h rolling) - chest draw
     (2.7 A while the chest label above is on). The residual sits at the always-on baseline plus the
     CR90F draw while it runs, whichever of the fridge and chest is running.
  2. 30 s median of the residual (short off-cycles of ~30 s survive; single-sample spikes do not).
     Samples with large other loads (watermaker etc., > 4 A above the local 90th percentile) are left out.
  3. The CR90F-on level is the 75th percentile of that median over a centred 2 h window, capped at the
     centred 12 h median + 1.5 A so a long off period (defrost) cannot drag it, and the 12 h window keeps
     the on level even when the freezer cycles at 30-70% duty.
  4. Candidate off = median more than 3.0 A below the on level, runs >= 20 s, gaps < 90 s merged.
  5. A candidate counts as a CR90F off-cycle only if freezer_f rises afterwards: the highest freezer_f from
     1 min before the start to 10 min after the end is >= 0.35 F above the level just before the start,
     and freezer_f is not still falling fast beforehand. Other loads switching off (no freezer warming)
     are rejected; freezer warming without a current drop (door openings) is never counted.
  6. While charging (current < 0) or in a logging gap the current cannot be used. Such a stretch counts as
     off only if it lies inside a freezer_f warming episode (rise >= 0.8 F) that a confirmed off-cycle
     overlaps, e.g. the Dec 18 defrost, which began while charging.
  Duty = 100 - off share of the usable time (current-classified time plus charging/gap time settled by
  rule 6). Usual = the same over the 7 days before the current 24 h.
Runs under ~/frost-venv/bin/python. Prints one JSON object."""
import json, sys, time
from pathlib import Path
import numpy as np
import pandas as pd
import current_duty as cd   # most current duty cycle
import refrig_cond as rc   # condition-based expected duty + multi-day status (the owner approved, Dec 21, 2026 4:21 AM ET)

TZ = "America/Nassau"
DATA = Path(sys.argv[2]) if len(sys.argv) > 2 else Path.home() / "power"
DUTY_EDGE_MIN, DUTY_EDGE_MAX, DUTY_ON_MIN = 2.9, 7.0, 3.3
USUAL_DAYS = 7
MIN_COVER = 0.5


def _load(start_utc, end_utc):
    parts = []
    d = start_utc.normalize()
    while d <= end_utc:
        f = DATA / (d.strftime("%Y-%m-%d") + ".csv")
        if f.exists():
            try:
                parts.append(pd.read_csv(f, usecols=lambda c: c in ("time_utc", "house_load_a", "load_quality", "freezer_f", "chest_f", "inside_f"), low_memory=False))
            except (ValueError, OSError, pd.errors.ParserError):
                pass
        d += pd.Timedelta(days=1)
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    df["t"] = pd.to_datetime(df.time_utc, utc=True, format="ISO8601", errors="coerce")
    df = df.dropna(subset=["t"]).set_index("t").sort_index().drop(columns="time_utc")
    df = df[~df.index.duplicated(keep="last")]
    df["house_load_a"] = pd.to_numeric(df["house_load_a"], errors="coerce")
    for c_ in ("freezer_f", "chest_f", "inside_f"):
        if c_ in df.columns:
            df[c_] = pd.to_numeric(df[c_], errors="coerce")
    return df[(df.index >= start_utc) & (df.index <= end_utc)]


def fridge_runs(df, end_utc):
    """Same detection and filtering as fridge_badge.py. Returns (runs, 5 s current series)."""
    x = df["house_load_a"].where(df["load_quality"] == "ok").resample("5s").mean().interpolate(limit=3)
    if x.dropna().empty:
        return None, x
    med = x.rolling(25, center=True, min_periods=15).median()
    dd = med.rolling(6).median().shift(-8) - med.rolling(6).median().shift(2)
    vals = dd.abs().values
    sel = np.where((vals >= DUTY_EDGE_MIN) & (vals <= DUTY_EDGE_MAX))[0]
    groups = [g for g in np.split(sel, np.where(np.diff(sel) > 6)[0] + 1) if len(g)]
    ev = [(dd.index[g[np.argmax(vals[g])]], float(dd.values[g[np.argmax(vals[g])]])) for g in groups]
    runs, on = [], None
    for t, dl in ev:
        if on is None:
            if dl >= DUTY_ON_MIN:
                on = t
        elif dl < 0:
            runs.append((on, t)); on = None
    if on is not None and (end_utc - on) <= pd.Timedelta(minutes=45):
        runs.append((on, end_utc))
    iv = pd.DataFrame(runs, columns=["on", "off"])
    if iv.empty:
        return iv, x
    iv["dur"] = (iv.off - iv.on).dt.total_seconds() / 60
    iv = iv.sort_values("on").reset_index(drop=True)
    vi = x.dropna().index
    gaps = [(a, b) for a, b in zip(vi[:-1], vi[1:]) if (b - a) > pd.Timedelta(minutes=2)]
    keep = []
    for i, r in iv.iterrows():
        if any(r.on < gb and r.off > ga for ga, gb in gaps):
            continue
        if r.dur < 3.0:
            prev_off = iv.off[i - 1] if i > 0 else None
            nxt_on = iv.on[i + 1] if i + 1 < len(iv) else None
            iso = ((prev_off is None or (r.on - prev_off) >= pd.Timedelta(minutes=4))
                   and (nxt_on is None or (nxt_on - r.off) >= pd.Timedelta(minutes=4)))
            if not iso:
                continue
        keep.append(i)
    return iv.loc[keep].reset_index(drop=True), x


def kmeans2(s):
    s = np.asarray(s)
    c = np.array([np.percentile(s, 20), np.percentile(s, 70)])
    for _ in range(50):
        lab = np.abs(s[:, None] - c).argmin(1)
        nc = np.array([np.median(s[lab == 0]) if (lab == 0).any() else c[0], np.median(s[lab == 1]) if (lab == 1).any() else c[1]])
        if np.allclose(nc, c):
            break
        c = nc
    return np.sort(c)


def clean(st, min_run=4):
    m = st.resample("1min").mean()
    lab = (m >= 0.5).astype(float).where(m.notna()).ffill(limit=5)
    v = lab.values.copy()
    n = len(v)
    for _ in range(6):
        runs, i = [], 0
        while i < n:
            if np.isnan(v[i]):
                i += 1; continue
            j = i
            while j + 1 < n and v[j + 1] == v[i]:
                j += 1
            runs.append((i, j)); i = j + 1
        any_ = False
        for k, (i, j) in enumerate(runs):
            if j - i + 1 < min_run:
                prev = runs[k - 1] if k > 0 else None
                nxt = runs[k + 1] if k + 1 < len(runs) else None
                if prev and nxt and v[prev[0]] == v[nxt[0]]:
                    v[i:j + 1] = v[prev[0]]; any_ = True
                elif prev and not nxt:
                    v[i:j + 1] = v[prev[0]]; any_ = True
                elif nxt and not prev:
                    v[i:j + 1] = v[nxt[0]]; any_ = True
        if not any_:
            break
    return pd.Series(v, index=lab.index)


def win_duty(lab, a, b):
    s = lab[(lab.index >= a) & (lab.index < b)].dropna()
    mins = max(int((b - a).total_seconds() // 60), 1)
    return (100 * float(s.mean()) if len(s) else None), len(s) / mins


ISO_A = 4.4            # CR90F running draw
CHEST_A = 2.7          # BougeRV chest freezer draw
OFF_DROP_A = 3.0       # residual drop below the on level that marks a candidate off
MIN_OFF_S = 20
MERGE_GAP_S = 90
WARM_RISE_F = 0.35     # freezer_f rise that confirms a candidate
EPISODE_RISE_F = 0.8
DEFROST_RISE_F = 10.0  # freezer_f climb within 20 min that marks a defrost / long switch-off   # freezer_f warming episode used to bridge charging / gaps


def _fridge_amp(x, k):
    amps = []
    for r in k.itertuples():
        b = x[r.on - pd.Timedelta(seconds=75):r.on - pd.Timedelta(seconds=15)].median()
        m = x[r.on + pd.Timedelta(seconds=30):r.off - pd.Timedelta(seconds=15)].median()
        a = x[r.off + pd.Timedelta(seconds=15):r.off + pd.Timedelta(seconds=75)].median()
        amp = m - (b + a) / 2
        if np.isfinite(amp) and 3.0 <= amp <= 7.5:
            amps.append((r.on, amp))
    if not amps:
        return pd.Series(5.0, index=x.index)
    s = pd.Series([a for _, a in amps], index=pd.DatetimeIndex([t for t, _ in amps])).sort_index()
    roll = s.rolling("12h", min_periods=3).median()
    out = roll.reindex(x.index, method="ffill").bfill()
    return out.fillna(float(s.median()))


def _segments(mask):
    """Runs of True in a boolean array -> list of (i0, i1) inclusive."""
    v = np.asarray(mask, dtype=bool)
    if not v.any():
        return []
    d = np.diff(np.concatenate([[0], v.astype(int), [0]]))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0] - 1))




def _legs(fz, th=0.05):
    """Turning points of freezer_f: list of (time, kind, value), kind +1 peak, -1 trough."""
    f = fz.rolling(7, center=True, min_periods=1).median().resample("15s").median()
    v = f.values
    t = f.index
    pts = []
    trend = 0
    ext = None
    for i in range(len(v)):
        if not np.isfinite(v[i]):
            continue
        if ext is None:
            ext = i
            continue
        if trend >= 0:
            if v[i] > v[ext]:
                ext = i
            elif v[ext] - v[i] >= th:
                pts.append((ext, 1)); trend = -1; ext = i
                continue
        if trend <= 0:
            if v[i] < v[ext]:
                ext = i
            elif v[i] - v[ext] >= th:
                pts.append((ext, -1)); trend = 1; ext = i
    return [(t[i], k, v[i]) for i, k in pts]


def _steps(xm):
    """Current steps: median of the next 60 s minus median of the previous 60 s, local extrema >= 0.9 A."""
    before = xm.shift(3).rolling(12, min_periods=6).median()
    after = xm[::-1].shift(3).rolling(12, min_periods=6).median()[::-1]
    step = after - before
    rmax = step.rolling(13, center=True, min_periods=1).max()
    rmin = step.rolling(13, center=True, min_periods=1).min()
    is_ev = ((step <= -0.9) & (step <= rmin)) | ((step >= 0.9) & (step >= rmax))
    ev = []
    for t, v in step[is_ev.fillna(False)].items():
        if ev and (t - ev[-1][0]).total_seconds() < 40:
            if abs(v) > abs(ev[-1][1]):
                ev[-1] = (t, v)
            continue
        ev.append((t, v))
    if not ev:
        return pd.DataFrame({"step": []}, index=pd.DatetimeIndex([], tz=xm.index.tz))
    return pd.DataFrame(ev, columns=["t", "step"]).set_index("t")



def sawtooth_off(x, fz):
    """Rule 8 (Dec 20, 2026): dial-3 style cycling. Each off-cycle makes a small freezer_f sawtooth
    (trough -> peak rise 0.08-3 F within 20 min). For each such warming leg, the off interval is the
    stretch of low raw current around the trough (>= 2.8 A below the level before) from its drop to the
    next rise of >= 2.8 A. Returns list of (start, end)."""
    out = []
    if fz is None or not fz.notna().any():
        return out
    xm = x.rolling(5, center=True, min_periods=2).median()
    E = _steps(xm)
    P = _legs(fz, 0.05)
    fm = fz.rolling(7, center=True, min_periods=1).median()
    for k, (p, q) in enumerate(zip(P, P[1:])):
        if p[1] != -1:
            continue
        rise = q[2] - p[2]
        dur = (q[0] - p[0]).total_seconds() / 60
        if not (0.08 <= rise <= 3.0 and 2 <= dur <= 20):
            continue
        tr, pk = p[0], q[0]
        prevpk = P[k - 1][0] if k >= 1 else tr - pd.Timedelta(minutes=15)
        w0 = max(prevpk, tr - pd.Timedelta(minutes=8))
        mm = xm[tr - pd.Timedelta(minutes=2):pk].dropna()
        if mm.empty:
            continue
        tmin = mm.idxmin()
        vmin = float(mm.min())
        seg = xm[w0:tmin].dropna()
        st = None
        Lb = np.nan
        for t, v in seg[::-1].items():
            if v > vmin + 3.0:
                break
            rb = xm[t - pd.Timedelta(minutes=2):t - pd.Timedelta(seconds=10)].dropna()
            if len(rb) >= 6:
                L = float(rb.median())
                L2s = xm[max(prevpk, t - pd.Timedelta(minutes=8)):t - pd.Timedelta(seconds=10)].dropna()
                if len(L2s):
                    L = max(L, float(L2s.quantile(0.6)))
                if v <= L - 2.8 and v <= vmin + 1.5:
                    st = t
                    Lb = L
        if st is None or not (0 <= Lb <= 40):
            continue
        up = E[(E.index > st + pd.Timedelta(seconds=20)) & (E.index <= pk + pd.Timedelta(minutes=1)) & (E.step >= 2.8)]
        if len(up):
            en = up.index[0]
        else:
            aft = xm[tmin:pk + pd.Timedelta(minutes=2)].dropna()
            c = aft[aft >= vmin + 2.8]
            if c.empty:
                continue
            en = c.index[0]
        if en <= st:
            continue
        if rise >= 0.5:
            prior = E[(E.index >= max(prevpk, st - pd.Timedelta(minutes=4))) & (E.index < st - pd.Timedelta(seconds=10)) & (E.step <= -2.8)]
            for t in prior.index[::-1]:
                L0s = xm[t - pd.Timedelta(minutes=2):t - pd.Timedelta(seconds=10)].dropna()
                if len(L0s) < 6:
                    continue
                L0 = float(L0s.median())
                mid = xm[t + pd.Timedelta(seconds=10):st - pd.Timedelta(seconds=5)].dropna()
                if L0 > 40 or mid.empty:
                    continue
                if float(mid.median()) <= L0 - 3.0 and float(mid.max()) <= L0 - 2.0:
                    st = t
                    break
            b0 = fm[st - pd.Timedelta(minutes=2):st + pd.Timedelta(seconds=30)].dropna()
            w = fm[st:st + pd.Timedelta(minutes=3)].dropna()
            if b0.empty or w.empty or float(w.max()) - float(b0.median()) < 0.05:
                continue
        out.append((st, en))
    return out



def isotherm_off(x, fr, chest, k, fz, raw_x):
    """Return (off, usable) boolean Series on the 5 s grid. off = CR90F off; usable = state known."""
    idx = x.index
    step = pd.Timedelta(seconds=5)
    famp = _fridge_amp(x, k)
    z = x - famp * fr.astype(float) - CHEST_A * chest.reindex(idx).fillna(0.0)
    z = z.where(chest.reindex(idx).notna() & x.notna())
    hi = z.rolling("3h", center=True, min_periods=60).quantile(0.90)
    z = z.where(z < hi + 4.0)
    m = z.rolling(6, center=True, min_periods=3).median()
    on2 = m.rolling("2h", center=True, min_periods=60).quantile(0.75)
    med12 = m.rolling("12h", center=True, min_periods=120).median()
    on = np.minimum(on2, med12 + 1.5)
    on = on.fillna(on2)
    known = m.notna() & on.notna()
    cand = (m < on - OFF_DROP_A) & known

    # charging / logging gaps: state unknown from current
    nodata = raw_x.reindex(idx).isna() | (raw_x.reindex(idx) < 0)
    full = pd.date_range(idx[0], idx[-1], freq="5s")
    present = pd.Series(True, index=idx).reindex(full, fill_value=False)
    gap = ~present

    fzs = fz.reindex(idx).astype(float)
    fzs = fzs.where(fzs > -20)
    fzm = fzs.rolling(5, center=True, min_periods=1).median()

    def f_at(t, a, b, how="median"):
        s = fzm[t + pd.Timedelta(minutes=a):t + pd.Timedelta(minutes=b)].dropna()
        if s.empty:
            return np.nan
        return float(s.max() if how == "max" else s.median())

    segs = _segments(cand.values)
    # merge short gaps
    merged = []
    for i0, i1 in segs:
        if merged and (idx[i0] - idx[merged[-1][1]]) <= pd.Timedelta(seconds=MERGE_GAP_S):
            merged[-1] = (merged[-1][0], i1)
        else:
            merged.append((i0, i1))
    # local "on" level just before each point: 80th pct of the median over [t-25 min, t-3 min]
    ref = m.shift(36).rolling(264, min_periods=60).quantile(0.80)
    frs = fr.reindex(idx).astype(int)
    chs = chest.reindex(idx).fillna(0).astype(int)
    sw = (frs.diff().abs().fillna(0) > 0) | (chs.diff().abs().fillna(0) > 0)
    sw_t = idx[sw.values]
    confirmed = []
    for i0, i1 in merged:
        t0, t1 = idx[i0], idx[i1]
        dur_min = (t1 - t0).total_seconds() / 60 + 1 / 12
        if (t1 - t0) < pd.Timedelta(seconds=MIN_OFF_S - 5):
            continue
        seg = m.iloc[i0:i1 + 1]
        d_glob = float((seg - on.iloc[i0:i1 + 1]).median())
        r0 = ref.iloc[i0]
        d_loc = float(seg.median() - r0) if np.isfinite(r0) else np.nan
        # must be a drop against the long-window on level and against the level just before
        if not (d_glob < -OFF_DROP_A):
            continue
        is_long = dur_min >= 20 and d_glob < -3.3
        if not is_long and not (np.isfinite(d_loc) and d_loc < -2.6):
            continue
        # ends with a step back up (unless it runs to the end of the data)
        back = m.iloc[i1 + 1:i1 + 1 + 36].dropna()
        if len(back) >= 6 and float(back.median() - seg.median()) < 2.4 and t1 < idx[-1] - pd.Timedelta(minutes=3):
            continue
        # short dips that start or end right when the fridge or chest freezer switches are
        # subtraction artefacts (the label leads or lags the current step), not CR90F cycles
        if dur_min < 1.5 and len(sw_t):
            near0 = ((sw_t >= t0 - pd.Timedelta(seconds=30)) & (sw_t <= t0 + pd.Timedelta(seconds=30))).any()
            near1 = ((sw_t >= t1 - pd.Timedelta(seconds=30)) & (sw_t <= t1 + pd.Timedelta(seconds=30))).any()
            if near0 or near1:
                continue
        base = f_at(t0, -4, -0.5)
        if not np.isfinite(base):
            continue
        p2 = fzm[t0 - pd.Timedelta(minutes=1):min(t1 + pd.Timedelta(minutes=10), t0 + pd.Timedelta(minutes=15))].dropna()
        early = fzm[t0 - pd.Timedelta(minutes=1):t0 + pd.Timedelta(minutes=4)].dropna()
        if p2.empty:
            continue
        peak = float(p2.max())
        pre = f_at(t0, -12, -4)
        drift = (base - pre) / 8.0 if np.isfinite(pre) else 0.0   # F per min before
        rise = peak - base
        need = max(WARM_RISE_F, 0.025 * dur_min + 0.2)
        if drift < -0.05:
            need += 0.15   # was cooling: demand a clearer reversal
        early_rise = (float(early.max()) - base) if len(early) else 0.0
        if rise >= need and early_rise >= 0.15 and (rise / max(dur_min, 1.0) >= 0.03 or dur_min <= 12):
            confirmed.append((i0, i1))

    off = pd.Series(False, index=idx)
    for i0, i1 in confirmed:
        off.iloc[i0:i1 + 1] = True
    usable = known.copy()

    # rule 6: bridge charging / gaps inside a warming episode touched by a confirmed off-cycle
    unknown = nodata.reindex(idx).fillna(True)
    if confirmed and fzm.notna().any():
        fm = fzm.resample("1min").mean()
        fut = fm[::-1].rolling(15, min_periods=5).max()[::-1]
        warm = (fut - fm) >= EPISODE_RISE_F
        wi = warm.index[warm.fillna(False)]
        eps = []
        if len(wi):
            for g in np.split(wi, np.where(np.diff(wi.values) > np.timedelta64(20, "m"))[0] + 1):
                if len(g):
                    eps.append((g[0] - pd.Timedelta(minutes=5), g[-1] + pd.Timedelta(minutes=20)))
        for ea, eb in eps:
            inep = (idx >= ea) & (idx <= eb)
            conf_in = off[inep]
            if not conf_in.any():
                continue
            # warming onset: first minute in the episode where freezer_f exceeds its start by 0.3 F
            fw = fm[ea:eb].dropna()
            onset = ea
            if len(fw):
                f0 = float(fw.iloc[:3].median())
                above = fw[fw > f0 + 0.3]
                if len(above):
                    onset = above.index[0] - pd.Timedelta(minutes=2)
            last_conf = conf_in.index[conf_in][-1]
            sel = inep & unknown.values & (idx >= onset) & (idx <= last_conf + pd.Timedelta(minutes=3))
            # only unknown stretches that touch the confirmed part (gap <= 15 min) 
            off[sel] = True
            usable[sel] = True
    # rule 7: defrost / long switch-off. freezer_f climbing >= 10 F within 20 min can only be the
    # CR90F stopped (door openings warm it more slowly). Off from the start of that climb until
    # freezer_f peaks, whatever the current shows (the Dec 18 defrost began while charging and the
    # residual sat only ~1-4 A lower once other loads and fridge/chest labels moved around).
    if fzm.notna().any():
        fm1 = fzm.resample("1min").median()
        r20 = fm1.shift(-20) - fm1
        hot = r20 >= DEFROST_RISE_F
        hi_idx = hot.index[hot.fillna(False)]
        if len(hi_idx):
            for g in np.split(hi_idx, np.where(np.diff(hi_idx.values) > np.timedelta64(30, "m"))[0] + 1):
                if not len(g):
                    continue
                w = fm1[g[0] - pd.Timedelta(minutes=5):g[-1] + pd.Timedelta(minutes=25)].dropna()
                if w.empty:
                    continue
                f0 = float(w.iloc[:5].min())
                started = w[w > f0 + 0.3]
                onset = started.index[0] if len(started) else g[0]
                seg = fm1[onset:onset + pd.Timedelta(minutes=240)].dropna()
                pk = seg.idxmax()
                # peak must be a real turn: require the climb to exceed the threshold overall
                if float(seg.max()) - f0 < DEFROST_RISE_F:
                    continue
                sel = (idx >= onset - pd.Timedelta(minutes=1)) & (idx <= pk)
                off[sel] = True
                usable[sel] = True
    # rule 8: sawtooth cycling (small freezer_f ripples), see sawtooth_off
    for st, en in sawtooth_off(x, fzs):
        sel = (idx >= st) & (idx < en)
        off[sel] = True
        usable[sel] = True
    return off, usable, unknown, confirmed



# ------------------------------------------------------------------ dial-based "usual" (Dec 21, 2026)
# Same pattern as the fridge badge (fridge_badge.py): "Usual" = freezer duty over earlier clean hours at the SAME
# recorded dial (state/freezer_setting.json, recorded by hand): whole UTC hours fully inside one dial value, skipping
# the first FZ_SETTLE_H hours after a dial change and the exclude_et spans, and not overlapping the current 24 h window;
# the most recent FZ_USUAL_MAX_H such hours. Needs at least FZ_USUAL_MIN_H clean hours, otherwise usual is None and the
# card says "not enough days yet at this dial" (never the old 7-day average across other dials).
FZ_SETTING_F = Path(__file__).resolve().parent / "state" / "freezer_setting.json"
FZ_SETTLE_H = 12
FZ_USUAL_MIN_H = 24
FZ_USUAL_MAX_H = 168
FZ_DEFAULT_EXCLUDE = [
    ["2026-12-18 07:30", "2026-12-18 11:30", "Dec 18 low-SOC BMS cutoff (7:43-8:28 AM) and recovery"],
    ["2026-12-18 11:00", "2026-12-19 03:00", "Dec 18 freezer defrost and pull-down"],
]


def freezer_dial_usual(off_m, use_m, end_utc):
    """Returns dict(usual_pct, dial, since_et, hours, from_utc, to_utc, clean_hours_by_dial, note) or None if no dial history."""
    try:
        st = json.load(open(FZ_SETTING_F))
        hist_raw = st.get("history") or []
    except Exception:
        return None
    hist = []
    for h in hist_raw:
        try:
            hist.append({"t": pd.Timestamp(h["from_et"]).tz_localize(TZ).tz_convert("UTC"), "v": int(h["value"]),
                         "by": h.get("by", "")})
        except Exception:
            continue
    if not hist:
        return None
    hist.sort(key=lambda z: z["t"])
    excl_raw = list(st.get("exclude_et") or [])
    for e in FZ_DEFAULT_EXCLUDE:   # always applied, even if the file has no exclude_et
        if not any(x[0] == e[0] and x[1] == e[1] for x in excl_raw):
            excl_raw.append(e)
    excl = [(pd.Timestamp(e[0]).tz_localize(TZ).tz_convert("UTC"), pd.Timestamp(e[1]).tz_localize(TZ).tz_convert("UTC"))
            for e in excl_raw]
    cur = [h for h in hist if h["t"] <= end_utc]
    cur = cur[-1] if cur else hist[0]
    dial = cur["v"]

    def dial_at(t):
        s = None
        for h in hist:
            if h["t"] <= t:
                s = h
        return s

    off_h = off_m.resample("1h")
    use_h = use_m.resample("1h")
    H = pd.DataFrame({"off": off_h.mean(), "n": off_h.count(), "use": use_h.mean(), "un": use_h.count()})
    a = end_utc - pd.Timedelta(days=1)
    use, by_dial = [], {}
    for h, r in H.iterrows():
        e = h + pd.Timedelta(hours=1)
        if e > a or not r["n"] or r["n"] < 30:
            continue
        s0, s1 = dial_at(h), dial_at(e - pd.Timedelta(seconds=1))
        if s0 is None or s0 is not s1:
            continue
        if h < s0["t"] + pd.Timedelta(hours=FZ_SETTLE_H):
            continue
        if any(h < xb and e > xa for xa, xb in excl):
            continue
        by_dial[s0["v"]] = by_dial.get(s0["v"], 0) + 1
        if s0["v"] == dial:
            use.append((h, float(r["off"]) * float(r["n"]), float(r["n"])))
    use = sorted(use, key=lambda z: z[0])[-FZ_USUAL_MAX_H:]
    usual = None
    if len(use) >= FZ_USUAL_MIN_H:
        tot_n = sum(u[2] for u in use)
        usual = 100 - 100 * sum(u[1] for u in use) / tot_n if tot_n > 0 else None
    return {"usual_pct": usual, "dial": dial,
            "since_et": cur["t"].tz_convert(TZ).strftime("%Y-%m-%d %H:%M"), "by": cur["by"],
            "hours": len(use),
            "from_utc": use[0][0].isoformat() if use else None, "to_utc": use[-1][0].isoformat() if use else None,
            "clean_hours_by_dial": {str(k): v for k, v in sorted(by_dial.items())}}


def freezer_unit(duty, usual7, cov, f_off, dial_base):
    """Freezer block: usual at the current recorded dial when the dial history is readable (Dec 21, 2026)."""
    if duty is None or cov < MIN_COVER:
        return {"available": False, "reason": "not enough usable current data"}
    d = {"available": True, "duty_pct": round(duty, 1), "cover_24h": round(cov, 3),
         "off_minutes_24h": round(f_off * 14.4, 1) if f_off is not None else None,
         "line1": "Duty cycle %.0f%%" % duty}
    if dial_base is None:
        # no readable dial history: keep the old 7-day usual
        usual = usual7
        d.update(usual_pct=round(usual, 1) if usual is not None else None,
                 line2=("Usual %.0f%%" % usual) if usual is not None else "", baseline="7-day average (no dial history)")
        return d
    usual = dial_base["usual_pct"]
    d.update(usual_pct=round(usual, 1) if usual is not None else None,
             line2=("Usual %.0f%%" % usual) if usual is not None else "Usual: not enough yet at this dial",
             baseline="dial %d" % dial_base["dial"],
             setting={"value": dial_base["dial"], "label": "Dial %d" % dial_base["dial"],
                      "since_et": dial_base["since_et"], "by": dial_base["by"]},
             usual_hours=dial_base["hours"], usual_from_utc=dial_base["from_utc"], usual_to_utc=dial_base["to_utc"],
             clean_hours_by_dial=dial_base["clean_hours_by_dial"],
             usual_7day_all_dials_pct=round(usual7, 1) if usual7 is not None else None)
    if usual is not None and usual > 0:
        above = duty >= 1.15 * usual
        d.update(status="Above usual" if above else "Normal", level="neutral" if above else "green")
    else:
        d.update(status="", level="green")
    return d

def main(end_utc):
    a24 = end_utc - pd.Timedelta(hours=24)
    u0 = a24 - pd.Timedelta(days=USUAL_DAYS)
    df = _load(min(u0 - pd.Timedelta(hours=4), end_utc - pd.Timedelta(days=16)), end_utc)   # Dec 21: longer span for the dial baseline
    if df is None or df.empty:
        return {"available": False, "reason": "no power log data"}
    k, x = fridge_runs(df, end_utc)
    if k is None:
        return {"available": False, "reason": "no house-load data"}
    x = x.where(x >= 0)  # charging periods (generator/shore) are not usable
    fr = pd.Series(False, index=x.index)
    for r in k.itertuples():
        fr[(x.index >= r.on) & (x.index < r.off)] = True
    xoff = x.where(~fr)
    floor = xoff.rolling("40min", center=True, min_periods=20).quantile(0.10)
    floor = floor.interpolate(limit=60).ffill(limit=60).bfill(limit=60)
    adj = x - floor

    # chest freezer
    st = pd.Series(np.nan, index=x.index)
    modes = {}
    ref = (x.index >= a24)
    for is_on, (lo, hi) in [(False, (-2.0, 3.9)), (True, (3.0, 8.9))]:
        s = adj[ref & (fr == is_on)].dropna(); s = s[(s > lo) & (s < hi)]
        if len(s) < 50:
            continue
        c = kmeans2(s.values); mid = float((c[0] + c[1]) / 2)
        modes["fridge_on" if is_on else "fridge_off"] = [round(float(c[0]), 2), round(float(c[1]), 2)]
        w = adj[fr == is_on]
        ok = w[(w > lo) & (w < hi)]
        st[ok.index] = (ok > mid).astype(float)
    chest = clean(st, 4)
    chest_lbl = chest
    c_duty, c_cov = win_duty(chest, a24, end_utc)
    c_usual, c_ucov = win_duty(chest, u0, a24)

    # CR90F freezer
    raw_x = df["house_load_a"].where(df["load_quality"] == "ok").resample("5s").mean().interpolate(limit=3)
    if "freezer_f" in df.columns:
        fz = df["freezer_f"].resample("5s").mean()
    else:
        fz = pd.Series(np.nan, index=x.index)
    chest5 = chest_lbl.reindex(x.index.floor("1min")); chest5.index = x.index
    off5, usable5, unknown5, confirmed = isotherm_off(x, fr, chest5, k, fz, raw_x)
    fz_off_m = off5.astype(float).where(usable5).resample("1min").mean()
    use_m = usable5.astype(float).resample("1min").mean()
    f_off, f_cov = win_duty(fz_off_m, a24, end_utc)
    f_uoff, f_ucov = win_duty(fz_off_m, u0, a24)
    try:
        dial_base = freezer_dial_usual(fz_off_m, use_m, end_utc)
    except Exception as e:
        sys.stderr.write("freezer_duty: dial baseline failed: %s: %s\n" % (type(e).__name__, e))
        dial_base = None
    # coverage over the minutes that exist in the log (as before: classified share of the window)
    _, f_cov = win_duty(use_m.where(use_m > 0), a24, end_utc)

    # ---- Dec 21, 2026: hourly cache + completed on-cycles for the condition-based expected duty and the frost trend
    try:
        w0 = (df.index[0] + pd.Timedelta(hours=6)).ceil("h")
        h1 = end_utc.floor("h")
        fo = fz_off_m[(fz_off_m.index >= w0) & (fz_off_m.index < h1)]
        ch = chest_lbl[(chest_lbl.index >= w0) & (chest_lbl.index < h1)]
        fo_m, fo_n = fo.resample("1h").mean(), fo.resample("1h").count()
        ch_m, ch_n = ch.resample("1h").mean(), ch.resample("1h").count()
        rows = {}
        for t in sorted(set(fo_m.index) | set(ch_m.index)):
            a_ = fo_m.get(t); n_ = int(fo_n.get(t, 0) or 0); c_ = ch_m.get(t); cn_ = int(ch_n.get(t, 0) or 0)
            rows[rc.hkey(t)] = [None if a_ is None or not np.isfinite(a_) or n_ == 0 else round(1 - float(a_), 4), n_,
                                None if c_ is None or not np.isfinite(c_) or cn_ == 0 else round(float(c_), 4), cn_]
        rc.store_hours_freezer(rows)
        fz1 = fz.resample("1min").median() if fz is not None else None
        st_fz = (1 - fo.round()).where(fo.notna())
        rc.store_cycles("freezer", rc.on_runs_from_state(st_fz, fz1))
        ch1 = df["chest_f"].resample("1min").median() if "chest_f" in df.columns else None
        rc.store_cycles("chest", rc.on_runs_from_state(ch, ch1, min_len=4))
    except Exception as e:
        sys.stderr.write("freezer_duty: hourly cache not stored: %s: %s\n" % (type(e).__name__, e))
    cab24 = None
    if "inside_f" in df.columns:
        c24 = df["inside_f"][(df.index >= a24) & (df.index < end_utc)]
        c24 = c24[(c24 > 40) & (c24 < 120)].dropna()
        cab24 = float(c24.mean()) if len(c24) else None

    def cond(d, unit_name):
        """Replace the flat usual with the setting + cabin expected duty and the multi-day status."""
        if not d.get("available"):
            return d
        try:
            an = rc.analyze(unit_name, end_utc, cabin24=cab24)
            b = an["blocks"]
            warm = [x["temp_drift_f"] for x in b[:2] if x["temp_drift_f"] is not None]
            evid = len(warm) == 2 and min(warm) >= rc.WARM_F
            status, level, why = rc.trend_status(an, frost_evidence=evid)
            d.update(expected_pct=an["expected_pct"], cabin_24h_f=an["cabin_24h_f"], building=an["building"],
                     expected=rc.public(an), status_why=why, line2=rc.card_line2(an), status=status, level=level)
        except Exception as e:
            sys.stderr.write("freezer_duty: condition model failed (%s): %s: %s\n" % (unit_name, type(e).__name__, e))
        return d

    def unit(duty, usual, cov, extra):
        if duty is None or cov < MIN_COVER:
            return {"available": False, "reason": "not enough usable current data"}
        d = {"available": True, "duty_pct": round(duty, 1), "usual_pct": round(usual, 1) if usual is not None else None,
             "line1": "Duty cycle %.0f%%" % duty,
             "line2": ("Usual %.0f%%" % usual) if usual is not None else "", "cover_24h": round(cov, 3)}
        d.update(extra)
        return d

    res = {
        "available": True,
        "freezer": cond(freezer_unit(None if f_off is None else 100 - f_off, None if f_uoff is None else 100 - f_uoff, f_cov,
                                     f_off, dial_base), "freezer"),
        "chest": cond(unit(c_duty, c_usual, c_cov, {"levels_a": modes, "usual_days": USUAL_DAYS}), "chest"),
    }
    # Dec 25, 2026: most current duty cycle beside the 24 h duty_pct (kept for Expected / trend).
    try:
        fc = cd.freezer_current(fz_off_m, use_m, end_utc)
        if fc and isinstance(res.get("freezer"), dict) and res["freezer"].get("available"):
            res["freezer"].update(fc)
            res["freezer"]["duty_24h_pct"] = res["freezer"].get("duty_pct")
    except Exception as e:
        sys.stderr.write("freezer_duty: current freezer duty failed: %s: %s\n" % (type(e).__name__, e))
    try:
        cc = cd.chest_current(df["chest_f"] if "chest_f" in df.columns else None, end_utc)
        if cc and isinstance(res.get("chest"), dict) and res["chest"].get("available"):
            res["chest"].update(cc)
            res["chest"]["duty_24h_pct"] = res["chest"].get("duty_pct")
    except Exception as e:
        sys.stderr.write("freezer_duty: current chest duty failed: %s: %s\n" % (type(e).__name__, e))
    return res


if __name__ == "__main__":
    t0 = time.time()
    if len(sys.argv) > 1 and sys.argv[1]:
        end = pd.Timestamp(sys.argv[1]).tz_localize(TZ).tz_convert("UTC")
    else:
        end = pd.Timestamp.now(tz="UTC").floor("min")
    try:
        out = main(end)
    except Exception as e:
        sys.stderr.write("freezer_duty: %s: %s\n" % (type(e).__name__, e))
        out = {"available": False, "reason": "error"}
    out["as_of_et"] = end.tz_convert(TZ).strftime("%Y-%m-%d %H:%M")
    out["runtime_s"] = round(time.time() - t0, 1)
    print(json.dumps(out))
