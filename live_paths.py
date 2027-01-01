"""Live Pi paths and a test-only write guard.

Production writes these paths. Tests set BOAT_TEST_GUARD=1 so a missed
override cannot rewrite the live files.
"""
from __future__ import annotations

import os
import pwd

BASE = os.path.dirname(os.path.abspath(__file__))


def _homes():
    homes = []
    env_home = os.path.expanduser("~")
    if env_home:
        homes.append(os.path.realpath(env_home))
    try:
        pw_home = pwd.getpwuid(os.getuid()).pw_dir
    except Exception:
        pw_home = None
    if pw_home:
        homes.append(os.path.realpath(pw_home))
    out = []
    for h in homes:
        if h not in out:
            out.append(h)
    return out


def live_write_paths():
    """Absolute files and directories that tests must never write."""
    paths = [
        os.path.join(BASE, "anchor-alarm.json"),
        os.path.join(BASE, "anchor-alarm.log"),
        os.path.join(BASE, "state", "anchor_mode.json"),
        os.path.join(BASE, "state", "anchor_fit.json"),
        os.path.join(BASE, "state"),
    ]
    for home in _homes():
        paths.extend([
            os.path.join(home, "aquamap-relay", "refined_anchor.json"),
            os.path.join(home, "aquamap-relay", "anchor.json"),
            os.path.join(home, "aquamap-relay"),
            os.path.join(home, "helm-log"),
            os.path.join(home, "boat-dashboard-app", "anchor-alarm.json"),
            os.path.join(home, "boat-dashboard-app", "anchor-alarm.log"),
            os.path.join(home, "boat-dashboard-app", "state"),
        ])
    return paths


def refuse_live_write(path):
    """Raise if a test tries to write a live path. No-op in production."""
    if os.environ.get("BOAT_TEST_GUARD") != "1":
        return
    target = os.path.realpath(path)
    for live in live_write_paths():
        live_r = os.path.realpath(live)
        if target == live_r or target.startswith(live_r + os.sep):
            raise RuntimeError("refusing to write live path: %s" % path)
