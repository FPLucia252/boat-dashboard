"""Owner-adjustable alert thresholds for Boat dashboard.

Stored in state/alert_thresholds.json (gitignored). Written atomically, mode 0644
so the Node-RED user can read the same file. Missing, malformed, or out-of-range
values fall back to the live defaults, so a deploy with no file changes no alert
behavior.

Does not change charging plans, the 25% planning floor, the anchor alarm, or any
control setpoint.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/Nassau")
HPA_PER_INHG = 33.86389  # 1 inHg = 3386.389 Pa
HISTORY_KEEP = 30
_LOCK = threading.RLock()

# Defaults match the live off-repo alerts, except the falling-barometer notice,
# which is 3.6 hPa (Met Office "falling quickly") rather than the 3.0 hPa
# underway reef-watch trigger.
SPECS = {
    "fridge_hard_f": {
        "label": "Fridge warm limit", "unit": "°F", "default": 55.0,
        "min": 45.0, "max": 58.0, "step": 0.5, "group": "refrigeration",
    },
    "fridge_margin_f": {
        "label": "Fridge warm margin above expected", "unit": "°F", "default": 12.0,
        "min": 6.0, "max": 15.0, "step": 0.5, "group": "refrigeration",
    },
    "freezer_hard_f": {
        "label": "Main freezer warm limit", "unit": "°F", "default": 42.0,
        "min": 20.0, "max": 45.0, "step": 0.5, "group": "refrigeration",
    },
    "chest_hard_f": {
        "label": "Chest freezer warm limit", "unit": "°F", "default": 25.0,
        "min": 5.0, "max": 32.0, "step": 0.5, "group": "refrigeration",
    },
    "soc_caution": {
        "label": "Low SOC caution", "unit": "%", "default": 20.0,
        "min": 16.0, "max": 40.0, "step": 1.0, "group": "power",
    },
    "soc_critical": {
        "label": "Low SOC critical", "unit": "%", "default": 15.0,
        "min": 12.0, "max": 25.0, "step": 1.0, "group": "power",
    },
    "soc_high": {
        "label": "High SOC charging reminder", "unit": "%", "default": 95.0,
        "min": 80.0, "max": 99.0, "step": 0.5, "group": "power",
    },
    "water_low_pct": {
        "label": "Low fresh water", "unit": "%", "default": 30.0,
        "min": 15.0, "max": 60.0, "step": 1.0, "group": "water",
    },
    "baro_notice_hpa": {
        "label": "Falling barometer notice, 3 h", "unit": "hPa", "default": 3.6,
        "min": 2.5, "max": 6.0, "step": 0.1, "group": "baro",
    },
    "baro_strong_hpa": {
        "label": "Falling barometer stronger level, 3 h", "unit": "hPa", "default": 6.0,
        "min": 2.6, "max": 10.0, "step": 0.1, "group": "baro",
    },
}

BOOL_SPECS = {
    "baro_enabled": {"label": "Falling barometer alert", "default": True},
    "baro_log_only": {"label": "Falling barometer log only", "default": False},
}

VALUE_KEYS = tuple(SPECS)
BOOL_KEYS = tuple(BOOL_SPECS)


def state_dir(app_dir=None):
    return os.path.join(app_dir or BASE, "state")


def thresholds_path(app_dir=None):
    return os.path.join(state_dir(app_dir), "alert_thresholds.json")


def defaults():
    out = {k: spec["default"] for k, spec in SPECS.items()}
    out.update({k: spec["default"] for k, spec in BOOL_SPECS.items()})
    return out


def hpa_to_inhg(hpa):
    if hpa is None:
        return None
    return float(hpa) / HPA_PER_INHG


def inhg_to_hpa(inhg):
    if inhg is None:
        return None
    return float(inhg) * HPA_PER_INHG


def format_inhg(hpa, digits=3):
    v = hpa_to_inhg(hpa)
    if v is None:
        return None
    return ("%." + str(digits) + "f") % v


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x:
        return None
    return x


def _as_bool(v, default):
    if isinstance(v, bool):
        return v
    if v in (1, "1", "true", "True", "on", "yes"):
        return True
    if v in (0, "0", "false", "False", "off", "no"):
        return False
    return default


def _in_range(key, value):
    spec = SPECS[key]
    return spec["min"] - 1e-9 <= value <= spec["max"] + 1e-9


def validate(values, partial=False):
    """Return (cleaned dict, error string or None)."""
    base = defaults()
    incoming = dict(values or {})
    # Accept inHg edits without rounding the stored hPa back through 3 decimals.
    if "baro_notice_inhg" in incoming and "baro_notice_hpa" not in incoming:
        h = inhg_to_hpa(_num(incoming.get("baro_notice_inhg")))
        if h is None:
            return None, "Falling barometer notice must be a number in inHg."
        incoming["baro_notice_hpa"] = h
    if "baro_strong_inhg" in incoming and "baro_strong_hpa" not in incoming:
        h = inhg_to_hpa(_num(incoming.get("baro_strong_inhg")))
        if h is None:
            return None, "Stronger barometer level must be a number in inHg."
        incoming["baro_strong_hpa"] = h

    cleaned = dict(base)
    if partial:
        cleaned.update({k: base[k] for k in VALUE_KEYS})
    for key in VALUE_KEYS:
        if key in incoming:
            n = _num(incoming[key])
            if n is None:
                return None, "%s must be a number." % SPECS[key]["label"]
            if not _in_range(key, n):
                spec = SPECS[key]
                return None, "%s must be between %s and %s %s." % (
                    spec["label"], spec["min"], spec["max"], spec["unit"])
            cleaned[key] = n
        elif not partial:
            cleaned[key] = base[key]
    for key in BOOL_KEYS:
        if key in incoming:
            cleaned[key] = _as_bool(incoming[key], BOOL_SPECS[key]["default"])
        elif not partial:
            cleaned[key] = BOOL_SPECS[key]["default"]

    if cleaned["soc_critical"] > cleaned["soc_caution"] - 3.0 + 1e-9:
        return None, "Low SOC critical must be at least 3 points below caution."
    if cleaned["baro_strong_hpa"] <= cleaned["baro_notice_hpa"] + 1e-9:
        return None, "The stronger barometer level must be above the notice level."
    return cleaned, None


def _read_raw(path):
    try:
        with open(path) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _effective_from_raw(raw):
    base = defaults()
    if not isinstance(raw, dict):
        return base, "missing"
    src = raw.get("values") if isinstance(raw.get("values"), dict) else raw
    cleaned, err = validate(src, partial=True)
    if err or cleaned is None:
        # Revalidate field by field so one bad key does not wipe the rest.
        cleaned = dict(base)
        for key in VALUE_KEYS:
            n = _num(src.get(key)) if isinstance(src, dict) else None
            if n is not None and _in_range(key, n):
                cleaned[key] = n
        for key in BOOL_KEYS:
            if isinstance(src, dict) and key in src:
                cleaned[key] = _as_bool(src[key], BOOL_SPECS[key]["default"])
        if cleaned["soc_critical"] > cleaned["soc_caution"] - 3.0 + 1e-9:
            cleaned["soc_caution"] = base["soc_caution"]
            cleaned["soc_critical"] = base["soc_critical"]
        if cleaned["baro_strong_hpa"] <= cleaned["baro_notice_hpa"] + 1e-9:
            cleaned["baro_notice_hpa"] = base["baro_notice_hpa"]
            cleaned["baro_strong_hpa"] = base["baro_strong_hpa"]
        return cleaned, "repaired"
    return cleaned, "ok"


def load(app_dir=None):
    path = thresholds_path(app_dir)
    raw = _read_raw(path)
    values, status = _effective_from_raw(raw)
    history = []
    if isinstance(raw, dict) and isinstance(raw.get("history"), list):
        history = [h for h in raw["history"] if isinstance(h, dict)][-HISTORY_KEEP:]
    return {
        "values": values,
        "defaults": defaults(),
        "history": history,
        "status": status if raw is not None else "defaults",
        "path": path,
        "specs": public_specs(),
    }


def effective(app_dir=None):
    return load(app_dir)["values"]


def display_limits(app_dir=None):
    v = effective(app_dir)
    return {
        "fridge_f": v["fridge_hard_f"],
        "freezer_f": v["freezer_hard_f"],
        "chest_f": v["chest_hard_f"],
        "fridge_margin_f": v["fridge_margin_f"],
        "soc_caution": v["soc_caution"],
        "soc_critical": v["soc_critical"],
        "soc_high": v["soc_high"],
        "water_low_pct": v["water_low_pct"],
        "baro_notice_hpa": v["baro_notice_hpa"],
        "baro_strong_hpa": v["baro_strong_hpa"],
        "baro_notice_inhg": format_inhg(v["baro_notice_hpa"]),
        "baro_strong_inhg": format_inhg(v["baro_strong_hpa"]),
    }


def public_specs():
    out = {}
    for key, spec in SPECS.items():
        item = dict(spec)
        if key.endswith("_hpa"):
            item["display_unit"] = "inHg"
            item["default_inhg"] = format_inhg(spec["default"])
            item["min_inhg"] = format_inhg(spec["min"])
            item["max_inhg"] = format_inhg(spec["max"])
        out[key] = item
    for key, spec in BOOL_SPECS.items():
        out[key] = dict(spec)
    return out


def public_payload(app_dir=None):
    data = load(app_dir)
    values = dict(data["values"])
    values["baro_notice_inhg"] = format_inhg(values["baro_notice_hpa"])
    values["baro_strong_inhg"] = format_inhg(values["baro_strong_hpa"])
    defaults_out = dict(data["defaults"])
    defaults_out["baro_notice_inhg"] = format_inhg(defaults_out["baro_notice_hpa"])
    defaults_out["baro_strong_inhg"] = format_inhg(defaults_out["baro_strong_hpa"])
    return {
        "ok": True,
        "values": values,
        "defaults": defaults_out,
        "history": data["history"],
        "status": data["status"],
        "specs": data["specs"],
        "display": display_limits(app_dir),
    }


def atomic_write(path, obj, mode=0o644):
    try:
        import live_paths
        live_paths.refuse_live_write(path)
    except ImportError:
        pass
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".alert-th-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(obj, fh, indent=1)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        os.chmod(path, mode)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now_et():
    return datetime.now(ET).isoformat(timespec="seconds")


def save(values, who="owner", app_dir=None, reset=False):
    with _LOCK:
        current = load(app_dir)
        if reset:
            cleaned = defaults()
        else:
            merged = dict(current["values"])
            merged.update(values or {})
            cleaned, err = validate(merged, partial=False)
            if err:
                return 400, {"ok": False, "error": err}
        changed = {}
        for key in list(VALUE_KEYS) + list(BOOL_KEYS):
            if current["values"].get(key) != cleaned.get(key):
                changed[key] = {"from": current["values"].get(key), "to": cleaned.get(key)}
        history = list(current["history"])
        if changed or reset:
            history.append({
                "time_et": _now_et(),
                "who": who,
                "reset": bool(reset),
                "changed": changed,
            })
            history = history[-HISTORY_KEEP:]
        payload = {
            "updated_et": _now_et(),
            "values": cleaned,
            "history": history,
        }
        atomic_write(thresholds_path(app_dir), payload, 0o644)
        return 200, public_payload(app_dir)
