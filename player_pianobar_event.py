#!/usr/bin/env python3
"""pianobar event command for the Boat dashboard Boat Player. Saves song/station info (never credentials) to state."""
import json, os, sys, time

STATE = os.path.expanduser("~/boat-dashboard-app/state/player/pandora_event.json")


def main():
    ev = sys.argv[1] if len(sys.argv) > 1 else ""
    fields, stations = {}, {}
    for line in sys.stdin.read().splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.startswith("station") and k[7:].isdigit():
            stations[int(k[7:])] = v
            continue
        fields[k] = v
    try:
        cur = json.load(open(STATE))
    except Exception:
        cur = {}
    if not isinstance(cur, dict):
        cur = {}
    cur["last_event"] = ev
    cur["t"] = time.time()
    if stations:
        cur["stations"] = [{"name": stations[i], "id": str(i)} for i in sorted(stations)]
    if ev in ("songstart", "songlove", "songban", "songfinish"):
        if fields.get("title"):
            try:
                dur = float(fields.get("songDuration") or 0) or None
            except Exception:
                dur = None
            cur["song"] = {"title": fields.get("title"), "artist": fields.get("artist"), "album": fields.get("album"),
                           "cover": fields.get("coverArt"), "rating": fields.get("rating"), "duration": dur}
        if fields.get("stationName"):
            cur["station"] = {"name": fields.get("songStationName") or fields.get("stationName")}
        if ev == "songlove":
            cur.setdefault("song", {})["rating"] = "1"
        if ev == "songstart":
            cur["paused"] = False
    if ev == "userlogin":
        ok = fields.get("pRet") in ("1", None) and fields.get("wRet") in ("1", None)
        cur["login_error"] = None if ok else (fields.get("pRetStr") or fields.get("wRetStr") or "login failed")
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(cur, fh)
    os.replace(tmp, STATE)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
