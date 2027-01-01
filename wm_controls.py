"""Owner watermaker controls for the Boat dashboard app (the owner approved live buttons, Dec 15, 2026 4:57 PM ET).

Fill Tank sizing: Auto Run hours = gallons to full / rate + 60 min, rounded up to whole hours
(Dec 20, 2026, the owner: the full + 30 min app-side stop and margin sizing are removed; Boat dashboard's main
watermaker controller stops every run at tank full + 60 min, so the Auto Run hours must cover full + 60).
Buttons: Fill Tank, Stop (Flush button removed entirely, the owner, Dec 15, 2026 5:07 PM ET; there is no flush route).
signalk-spectra-plugin has no flush PUT
(its PUT paths are control.start, control.stop, control.toggleSpeed, control.lookupStats).

Commands (same path and format as ~/bin/sk-wm-control.py):
  Fill Tank: PUT watermaker.spectra.control.start {"mode": "autofill", "hours": H}
  Stop:      PUT watermaker.spectra.control.stop
The Signal K token is read from ~/wm-control/sk-token and never logged or returned.
Every request is logged to ~/boat-dashboard-app/wm-commands.log. dry_run computes and logs but sends nothing.
"""
import json, math, os, threading, time, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

H = os.path.expanduser("~")
SK = "http://127.0.0.1:3000"
TOKEN_PATH = H + "/wm-control/sk-token"
LOG_PATH = H + "/boat-dashboard-app/wm-commands.log"
CFG_PATH = H + "/wm-control/config.json"
STATE_PATH = H + "/wm-control/state.json"
WATER_STATUS = H + "/water/status.json"
_lock = threading.Lock()
ET = timezone(timedelta(hours=-5))


def _log(line):
    try:
        with open(LOG_PATH, "a") as fh:
            fh.write(datetime.now(ET).isoformat(timespec="seconds") + " " + line + "\n")
    except Exception:
        pass


def _jload(p):
    with open(p) as fh:
        return json.load(fh)


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _sk(path):
    with urllib.request.urlopen(SK + "/signalk/v1/api/vessels/self/" + path, timeout=8) as r:
        return json.loads(r.read().decode())


def _skval(d, k):
    v = d.get(k) if isinstance(d, dict) else None
    if isinstance(v, dict):
        return v.get("value"), v.get("timestamp")
    return v, None


def _age_s(ts):
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - t).total_seconds()
    except Exception:
        return None


def snapshot():
    cfg = {}
    try:
        cfg = _jload(CFG_PATH)
    except Exception:
        pass
    cap = _f(cfg.get("tank_capacity_gal")) or 140.0
    full_pct = _f(cfg.get("tank_full_pct")) or 99.5
    s = {"cap": cap, "full_pct": full_pct, "full_gal": cap * full_pct / 100.0}
    # Spectra
    try:
        sk = _sk("watermaker/spectra")
    except Exception:
        sk = {}
    st, _ = _skval(sk, "state")
    flow, fts = _skval(sk, "productWaterFlowrate")
    s["spectra_state"] = st
    s["spectra_age_s"] = _age_s(fts) if fts else None
    gph = _f(flow)
    s["spectra_gph"] = None if gph is None else gph / 3.785411784
    # tank
    try:
        lt = (_jload(WATER_STATUS) or {}).get("latest") or {}
        r = _f(lt.get("level_ratio"))
        g = _f(lt.get("gallons"))
        t = lt.get("time_utc")
        age = _age_s(t) if t else None
        if g is None and r is not None:
            g = r * cap
        s["tank_gal"] = g
        s["tank_pct"] = None if r is None else r * 100
        s["tank_age_s"] = age
    except Exception:
        s["tank_gal"] = None; s["tank_pct"] = None; s["tank_age_s"] = None
    return s


def _idle_rate():
    """Rate to use while idle: the last completed run's Spectra reported average (state.json last_run),
    else the scheduler's expected_gph from config.json."""
    try:
        lr = (_jload(STATE_PATH) or {}).get("last_run") or {}
        v = _f((lr.get("summary") or {}).get("avg_gph_spectra"))
        if v and v > 0.5:
            return v, "last run Spectra average"
    except Exception:
        pass
    try:
        v = _f((_jload(CFG_PATH) or {}).get("expected_gph"))
        if v and v > 0.5:
            return v, "scheduler expected_gph"
    except Exception:
        pass
    return None, None


FULL_EXTRA_MIN = 60.0  # fallback if full_extra_min is missing from ~/wm-control/config.json


def _full_extra_min():
    try:
        v = _f((_jload(CFG_PATH) or {}).get("full_extra_min"))
        if v is not None and v >= 0:
            return float(v)
    except Exception:
        pass
    return FULL_EXTRA_MIN


def plan_fill(snap=None):
    s = snap if snap is not None else snapshot()
    out = {"action": "fill", "ok": False}
    st = s.get("spectra_state")
    if s.get("spectra_age_s") is None or s["spectra_age_s"] > 120:
        out["error"] = "Spectra data is stale or missing. Nothing sent."; return out
    if st != "idle":
        out["error"] = "The Spectra is not idle (state: %s). Nothing sent." % (st or "unknown"); return out
    if s.get("tank_gal") is None or s.get("tank_age_s") is None or s["tank_age_s"] > 1800:
        out["error"] = "No current tank reading. Nothing sent."; return out
    if s["tank_pct"] is not None and s["tank_pct"] >= s["full_pct"]:
        out["error"] = "The tank is already full (%d%%). Nothing sent." % round(s["tank_pct"]); return out
    rate, src = None, None
    if s.get("spectra_gph") and s["spectra_gph"] > 0.5:
        rate, src = s["spectra_gph"], "Spectra gph"
    else:
        rate, src = _idle_rate()
    if not rate:
        out["error"] = "No production rate available. Nothing sent."; return out
    need = max(0.0, s["full_gal"] - s["tank_gal"])
    extra_min = _full_extra_min()
    hours_raw = need / rate + extra_min / 60.0   # fill to full, plus the controller's full_extra_min overrun
    hours = max(1, int(math.ceil(hours_raw - 1e-9)))  # whole hours, rounded up: the upper bound; Boat dashboard's controller stops it at full + extra_min
    out.update(ok=True, margin_min=extra_min, hours=hours, hours_raw=round(hours_raw, 2), rate_gph=round(rate, 2), rate_source=src,
               tank_gal=round(s["tank_gal"], 1), full_gal=round(s["full_gal"], 1), need_gal=round(need, 1),
               path="watermaker.spectra.control.start", value={"mode": "autofill", "hours": hours},
               confirm="Fill tank: about %d h. Send?" % hours)
    return out


def plan_stop():
    s = snapshot()
    out = {"action": "stop", "ok": False}
    st = s.get("spectra_state")
    if s.get("spectra_age_s") is None or s["spectra_age_s"] > 120:
        out["error"] = "Spectra data is stale or missing. Nothing sent."; return out
    if st != "running":
        out["error"] = "The Spectra is not running (state: %s). Nothing sent." % (st or "unknown"); return out
    out.update(ok=True, path="watermaker.spectra.control.stop", value=None, confirm="Stop the watermaker. Send?")
    return out


def _put(path, value):
    with open(TOKEN_PATH) as fh:
        tok = fh.read().strip()
    body = json.dumps({} if value is None else {"value": value}).encode()
    req = urllib.request.Request(SK + "/signalk/v1/api/vessels/self/" + path.replace(".", "/"), data=body, method="PUT",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode(errors="replace")[:300]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]
    except Exception as e:
        return None, type(e).__name__


def handle(action, body, who):
    """Returns (http_status, dict). body: {preview: true} to get the confirm text; {confirm: true} to send;
    {dry_run: true} computes everything but never sends."""
    dry = bool(body.get("dry_run"))
    planner = {"fill": plan_fill, "stop": plan_stop}.get(action)
    if not planner:
        return 404, {"error": "unknown action"}
    with _lock:
        p = planner()
        if body.get("preview") or not p.get("ok"):
            _log("%s %s preview ok=%s %s%s" % (who, action, p.get("ok"), p.get("error") or "", " (dry_run)" if dry else ""))
            return (200 if p.get("ok") else 409), p
        if not body.get("confirm"):
            return 400, {"error": "confirm required", "confirm": p.get("confirm")}
        cmd = "PUT %s %s" % (p["path"], json.dumps(p["value"]) if p.get("value") is not None else "(no value)")
        if dry:
            _log("%s %s DRY RUN would send %s" % (who, action, cmd))
            p.update(sent=False, dry_run=True, message="Dry run: would send " + cmd)
            return 200, p
        code, resp = _put(p["path"], p.get("value"))
        ok = code == 200 and '"statusCode":400' not in resp.replace(" ", "")
        _log("%s %s SENT %s -> HTTP %s %s" % (who, action, cmd, code, resp.replace("\n", " ")))
        p.update(sent=ok, http=code)
        p["message"] = ("Sent." if ok else "The Spectra plugin did not accept the command (HTTP %s)." % code)
        if ok:
            try:
                import wm_fill
                if action == "fill":
                    wm_fill.on_fill_sent(p, who)
                elif action == "stop":
                    wm_fill.on_stop_sent(who)
            except Exception as e:
                _log("fill_run record error: %s" % type(e).__name__)
        return (200 if ok else 502), p
