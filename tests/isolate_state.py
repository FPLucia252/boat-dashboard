"""Point every anchor state path at a private temp dir.

Call activate() before importing anchor modules, and again after import so
module globals cannot keep a live path from the caller's environment.
"""
from __future__ import annotations

import os
import tempfile

_STATE = {"dir": None}


def activate():
    if _STATE["dir"] is None:
        _STATE["dir"] = tempfile.mkdtemp(prefix="boat-test-state-")
        os.makedirs(os.path.join(_STATE["dir"], "helm"), exist_ok=True)
        os.makedirs(os.path.join(_STATE["dir"], "state"), exist_ok=True)
    root = _STATE["dir"]
    home = os.path.join(root, "home")
    os.makedirs(home, exist_ok=True)
    mapping = {
        "HOME": home,
        "BOAT_TEST_GUARD": "1",
        "BOAT_REFINED_ANCHOR": os.path.join(root, "refined_anchor.json"),
        "ANCHOR_MODE_STATE": os.path.join(root, "state", "anchor_mode.json"),
        "ANCHOR_ALARM_STATE": os.path.join(root, "anchor-alarm.json"),
        "ANCHOR_ALARM_LOG": os.path.join(root, "anchor-alarm.log"),
        "ANCHOR_FIT_STATE": os.path.join(root, "state", "anchor_fit.json"),
        "BOAT_HELM_LOG_DIR": os.path.join(root, "helm"),
    }
    os.environ.update(mapping)
    _patch_modules(mapping)
    return mapping


def _patch_modules(mapping):
    try:
        import anchor_mode
        anchor_mode.STATE = mapping["ANCHOR_MODE_STATE"]
        anchor_mode.LOCK = mapping["ANCHOR_MODE_STATE"] + ".lock"
        anchor_mode.REFINED = mapping["BOAT_REFINED_ANCHOR"]
        anchor_mode.ALARM_STATE = mapping["ANCHOR_ALARM_STATE"]
        anchor_mode.HELM_DIR = mapping["BOAT_HELM_LOG_DIR"]
    except Exception:
        pass
    try:
        import anchor_helm
        anchor_helm.HELM_DIR = mapping["BOAT_HELM_LOG_DIR"]
    except Exception:
        pass
    try:
        import anchor_alarm
        anchor_alarm.STATE = mapping["ANCHOR_ALARM_STATE"]
        anchor_alarm.LOCK = mapping["ANCHOR_ALARM_STATE"] + ".lock"
        anchor_alarm.LOG = mapping["ANCHOR_ALARM_LOG"]
        anchor_alarm.REFINED = mapping["BOAT_REFINED_ANCHOR"]
    except Exception:
        pass
    try:
        import anchor_fit
        anchor_fit.REFINED = mapping["BOAT_REFINED_ANCHOR"]
        anchor_fit.FIT_STATE = mapping["ANCHOR_FIT_STATE"]
    except Exception:
        pass
