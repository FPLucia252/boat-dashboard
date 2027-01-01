#!/usr/bin/env python3
"""Prove tests cannot rewrite live home-directory state."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import isolate_state  # noqa: E402
isolate_state.activate()


SENTINELS = {
    os.path.join("aquamap-relay", "refined_anchor.json"): "sentinel-refined\n",
    os.path.join("aquamap-relay", "anchor.json"): "sentinel-anchor\n",
    os.path.join("helm-log", "keep.txt"): "sentinel-helm\n",
    os.path.join("boat-dashboard-app", "anchor-alarm.json"): "sentinel-alarm\n",
    os.path.join("boat-dashboard-app", "state", "anchor_mode.json"): "sentinel-mode\n",
    os.path.join("boat-dashboard-app", "state", "anchor_fit.json"): "sentinel-fit\n",
}


class LiveIsolation(unittest.TestCase):
    def test_fake_home_sentinels_survive_anchor_tests(self):
        with tempfile.TemporaryDirectory(prefix="boat-fake-home-") as home:
            before = {}
            for rel, text in SENTINELS.items():
                path = os.path.join(home, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write(text)
                before[path] = text
            env = os.environ.copy()
            env["HOME"] = home
            # Caller environment must not be required for isolation.
            for key in (
                "BOAT_REFINED_ANCHOR", "ANCHOR_MODE_STATE", "ANCHOR_ALARM_STATE",
                "ANCHOR_ALARM_LOG", "ANCHOR_FIT_STATE", "BOAT_HELM_LOG_DIR",
            ):
                env.pop(key, None)
            r = subprocess.run(
                [sys.executable, os.path.join(ROOT, "tests", "test_anchor_mode.py")],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for path, text in before.items():
                with open(path) as f:
                    self.assertEqual(f.read(), text, path)

    def test_guard_refuses_live_refined_write(self):
        import live_paths
        home = os.path.expanduser("~")
        live = os.path.join(home, "aquamap-relay", "refined_anchor.json")
        os.environ["BOAT_TEST_GUARD"] = "1"
        with self.assertRaises(RuntimeError):
            live_paths.refuse_live_write(live)


if __name__ == "__main__":
    unittest.main()
