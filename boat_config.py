"""Local configuration. Environment variables override config.json."""
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "BOAT_NAME": "Boat dashboard",
    "BOAT_LOCAL_URL": "",
    "BOAT_TAILSCALE_URL": "",
    "BOAT_PUBLIC_URL": "",
    "BOAT_SSH_TARGET": "pi@boat-pi",
    "BOAT_CERBO_HOST": "cerbo.local",
    "BOAT_STARLINK_HOST": "starlink.local",
    "BOAT_DEFAULT_LAT": "12.0",
    "BOAT_DEFAULT_LON": "120.0",
    "BOAT_DEFAULT_PLACE": "Example anchorage",
    "BOAT_BLINK_EMAIL": "",
    "BOAT_SSH_PROXY_COMMAND": "",
    "BOAT_NFL_ID": "",
    "BOAT_NFL_PAYLOAD_KEY": "",
}


def _load():
    data = dict(DEFAULTS)
    path = os.environ.get("BOAT_CONFIG_FILE") or os.path.join(BASE, "config.json")
    try:
        with open(path, encoding="utf-8") as fh:
            user = json.load(fh)
    except FileNotFoundError:
        user = {}
    if not isinstance(user, dict):
        raise ValueError("config.json must contain a JSON object")
    for key, value in user.items():
        data[key] = value
    for key, value in os.environ.items():
        if key.startswith("BOAT_") and value != "":
            data[key] = value
    return data


_CONFIG = _load()


def get(key, default=""):
    value = _CONFIG.get(key, default)
    return str(value)


def frontend():
    """Settings safe to send to every viewer. Share links are owner-only data."""
    return {
        "BOAT_NAME": get("BOAT_NAME"),
        "BOAT_DEFAULT_LAT": float(get("BOAT_DEFAULT_LAT")),
        "BOAT_DEFAULT_LON": float(get("BOAT_DEFAULT_LON")),
    }
