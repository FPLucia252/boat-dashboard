"""Anchor light status for the Home anchor section. READ-ONLY.

Reads ~/anchor-light/status.json (desired, reason, updated_et, next_sunset_et, next_sunrise_et) and the last
"SENT ON"/"SENT OFF" line of ~/anchor-light/relay-live.log. Never writes, never touches the relay or Node-RED.
This is the commanded relay state; there is no lamp feedback.
"""
import json, os, re, time
from datetime import datetime
from zoneinfo import ZoneInfo

H = os.path.expanduser("~")
ET = ZoneInfo("America/Nassau")
STATUS = H + "/anchor-light/status.json"
LOG = H + "/anchor-light/relay-live.log"
SENT_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ET \| SENT (ON|OFF)")
STALE_SEND_S = 300


def _et(s):
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
    except Exception:
        return None


def _clock(dt):
    return dt.strftime("%-I:%M %p").replace("AM", "a").replace("PM", "p") if dt else None


def _last_sent():
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 20000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    for ln in reversed(lines):
        m = SENT_RE.match(ln)
        if m:
            return m.group(2), _et(m.group(1))
    return None


def _anchored():
    try:
        import anchor_ext
        d = anchor_ext.anchor_view()
        if d.get("loading"):
            return None
        return bool(d.get("anchored_since")) and d.get("current") is not None
    except Exception:
        return None


def status():
    out = {"available": False}
    try:
        with open(STATUS) as f:
            st = json.load(f)
    except Exception as e:
        out["error"] = type(e).__name__
        return out
    now = datetime.now(ET)
    desired = str(st.get("desired") or "").upper() or None
    reason = st.get("reason") or ""
    out.update(available=True, desired=desired, reason=reason, updated_et=st.get("updated_et"),
               next_sunset_et=st.get("next_sunset_et"), next_sunrise_et=st.get("next_sunrise_et"))
    night = reason.startswith("between sunset")
    last = _last_sent()
    if last:
        state, t = last
        out["sent"] = state
        out["sent_et"] = t.strftime("%Y-%m-%d %H:%M:%S") if t else None
        out["sent_age_s"] = round((now - t).total_seconds()) if t else None
    else:
        state = desired
        out["sent"] = None
    shown = state or desired
    out["state"] = shown
    # next change: ON -> next sunrise, OFF -> next sunset
    nxt = _et(st.get("next_sunrise_et") or "") if shown == "ON" else _et(st.get("next_sunset_et") or "")
    out["next_change_et"] = (st.get("next_sunrise_et") if shown == "ON" else st.get("next_sunset_et"))
    out["next_change_txt"] = _clock(nxt)
    out["next_change_day"] = None if not nxt else ("today" if nxt.date() == now.date() else nxt.strftime("%a"))
    anchored = _anchored()
    out["anchored"] = anchored
    warns = []
    if night and anchored and desired == "OFF":
        warns.append("After sunset and anchored, but the anchor light is commanded OFF")
    if out.get("sent_age_s") is None or out["sent_age_s"] > STALE_SEND_S:
        warns.append("No relay command sent for over 5 min" + ("" if out.get("sent_age_s") is None else " (last " + _clock(last[1]) + ")"))
    if last and desired and last[0] != desired:
        warns.append("Last relay command " + last[0] + " differs from desired " + desired)
    out["warnings"] = warns
    out["night"] = bool(night)
    return out
