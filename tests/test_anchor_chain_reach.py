#!/usr/bin/env python3
"""Chain-reach gate and one-pin tests. Synthetic tracks only; temp HOME."""
import json
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import isolate_state  # noqa: E402
isolate_state.activate()

import anchor_alarm  # noqa: E402
import anchor_fit  # noqa: E402
import anchor_mode  # noqa: E402
isolate_state.activate()

LAT0, LON0 = 12.015, 120.005250267


def _shift(lat, lon, north_ft, east_ft=0.0):
    return (
        lat + north_ft / anchor_fit.FT,
        lon + east_ft / (anchor_fit.FT * math.cos(math.radians(lat))),
    )


def _swing_pts(clat, clon, n=180, radius_ft=90.0, arc_deg=160.0, aws=14.0, t0=1_700_000_000.0):
    """Antenna fixes on a circle around (clat, clon). Heading points at the center."""
    pts = []
    start = -arc_deg / 2.0
    for i in range(n):
        brg = start + arc_deg * i / max(n - 1, 1)
        north = radius_ft * math.cos(math.radians(brg))
        east = radius_ft * math.sin(math.radians(brg))
        lat, lon = _shift(clat, clon, north, east)
        # Bow points at the anchor: heading is opposite the anchor-to-boat bearing.
        hdg = (brg + 180.0) % 360.0
        pts.append((lat, lon, t0 + 120 * i, 0.1, hdg, aws, 0.0, 0.0, True))
    return pts


class ChainReachGate(unittest.TestCase):
    def setUp(self):
        isolate_state.activate()
        self.td = tempfile.TemporaryDirectory(prefix="boat-chain-")
        self.addCleanup(self.td.cleanup)
        self.home = os.path.join(self.td.name, "home")
        os.makedirs(self.home)
        os.environ["HOME"] = self.home
        self.helm = os.path.join(self.td.name, "helm")
        os.makedirs(self.helm)
        self.refined = os.path.join(self.td.name, "refined_anchor.json")
        self.fit_path = os.path.join(self.td.name, "anchor_fit.json")
        self.mode_path = os.path.join(self.td.name, "anchor_mode.json")
        self.alarm_path = os.path.join(self.td.name, "anchor-alarm.json")
        os.environ["BOAT_HELM_LOG_DIR"] = self.helm
        os.environ["BOAT_REFINED_ANCHOR"] = self.refined
        os.environ["ANCHOR_FIT_STATE"] = self.fit_path
        os.environ["ANCHOR_MODE_STATE"] = self.mode_path
        os.environ["ANCHOR_ALARM_STATE"] = self.alarm_path
        os.environ["ANCHOR_ALARM_LOG"] = os.path.join(self.td.name, "anchor-alarm.log")
        import anchor_helm
        anchor_helm.HELM_DIR = self.helm
        anchor_fit.REFINED = self.refined
        anchor_fit.FIT_STATE = self.fit_path
        anchor_mode.STATE = self.mode_path
        anchor_mode.LOCK = self.mode_path + ".lock"
        anchor_mode.REFINED = self.refined
        anchor_mode.ALARM_STATE = self.alarm_path
        anchor_mode.HELM_DIR = self.helm
        anchor_alarm.STATE = self.alarm_path
        anchor_alarm.LOCK = self.alarm_path + ".lock"
        anchor_alarm.LOG = os.environ["ANCHOR_ALARM_LOG"]
        anchor_alarm.REFINED = self.refined
        anchor_helm.reset_cache()
        anchor_fit.reset_runtime()

    def _write_mode(self, pin):
        s = anchor_mode.default_state()
        s.update({
            "mode": "auto",
            "locked": True,
            "manual_override": False,
            "manual_pin": dict(pin),
            "anchorage_pin": dict(pin),
            "auto_pin": dict(pin, updated_iso="2026-12-31T05:33:00-05:00"),
            "anchored_since_epoch": 1_700_000_000.0,
            "pin_source": "captain",
            "schema": anchor_mode.STATE_SCHEMA,
        })
        with open(self.mode_path, "w") as f:
            json.dump(s, f)

    def _write_refined(self, pin, **extra):
        out = {
            "lat": pin["lat"],
            "lon": pin["lon"],
            "pm_ft": 10,
            "updated_iso": "2026-12-31T10:33:00Z",
            "source": "refined",
            "seed": False,
            "first_fix_et": "2023-11-14T22:13:20+00:00",
            "arc_deg": 160.0,
            "fit_method": "circle",
        }
        out.update(extra)
        with open(self.refined, "w") as f:
            json.dump(out, f)

    def _write_helm(self, pts):
        path = os.path.join(self.helm, "2023-11-14.csv")
        with open(path, "w") as f:
            f.write("utc,lat,lon,pos_src,hdg_true_deg,sog_kn,aws_kn,sk_port_rpm,sk_stbd_rpm\n")
            for p in pts:
                lat, lon, ts, sog, hdg, aws = p[:6]
                utc = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                f.write("%s,%.7f,%.7f,N2K-can0.3,%.2f,%.2f,%.2f,0,0\n" % (utc, lat, lon, hdg, sog, aws))

    def test_fit_beyond_chain_reach_is_rejected_and_old_pin_kept(self):
        pin = {"lat": LAT0, "lon": LON0}
        pts = _swing_pts(LAT0, LON0, radius_ft=90.0)
        self.assertTrue(anchor_fit.pin_within_chain_reach(LAT0, LON0, pts))

        # A candidate 140 ft from the true center sits well past 111 ft from
        # the far side of the swing, matching the live 11:33 AM failure.
        bad_lat, bad_lon = _shift(LAT0, LON0, 140.0)
        self.assertFalse(anchor_fit.pin_within_chain_reach(bad_lat, bad_lon, pts))
        far = anchor_fit.max_bow_reach_ft(bad_lat, bad_lon, pts)
        self.assertGreater(far, anchor_fit.CHAIN_REACH_FT + anchor_fit.CHAIN_REACH_GPS_SLACK_FT)

        prev = {"lat": LAT0, "lon": LON0, "seed": False}
        bad = {
            "ok": True, "lat": bad_lat, "lon": bad_lon,
            "pm_ft": 10.0, "arc_deg": 160.0, "n_taut": 180,
            "fit_method": "circle",
        }
        chosen, reason = anchor_fit.choose_chain_reach_pin(
            bad, pts, LAT0, LON0, prev=prev)
        self.assertIsNotNone(reason)
        self.assertIn("chain_reach", reason)
        self.assertTrue(chosen.get("kept_previous"))
        self.assertFalse(chosen.get("ok"))

        self._write_mode(pin)
        self._write_refined(pin)
        self._write_helm(pts)
        fit_st = {
            "anchored_since_epoch": 1_700_000_000.0,
            "accepted_pin": dict(pin),
            "n_taut": 0,
        }
        with open(self.fit_path, "w") as f:
            json.dump(fit_st, f)

        orig_fit = anchor_fit.fit_points

        def _bad_fit(*_a, **_k):
            return dict(bad, first_t=pts[0][2], last_t=pts[-1][2], hours_used=6.0)

        anchor_fit.fit_points = _bad_fit
        try:
            result = anchor_fit.maybe_run(force=True, now=pts[-1][2] + 60)
        finally:
            anchor_fit.fit_points = orig_fit
        self.assertFalse((result or {}).get("published"))
        self.assertTrue((result or {}).get("kept_previous") or "chain_reach" in str((result or {}).get("reason") or ""))
        with open(self.refined) as f:
            published = json.load(f)
        self.assertAlmostEqual(published["lat"], LAT0, places=6)
        self.assertAlmostEqual(published["lon"], LON0, places=6)
        st = anchor_fit.read_fit_state()
        self.assertIn("chain_reach", str((st.get("chain_reach_reject") or {}).get("reason") or ""))

        # Mode logic must also refuse to move the auto pin onto the bad fit.
        state = anchor_mode.read_state()
        refined = dict(bad, updated_iso="2026-12-31T16:33:00Z", seed=False)
        swing = [(p[0], p[1], p[2], p[3], p[4]) for p in pts]
        alarm = {
            "armed": True, "radius_ft": 150.0, "dist_ft": 90.0,
            "lat": LAT0, "lon": LON0, "source": "refined anchor fix (auto)",
            "since_et": "2026-12-31T09:00:00-05:00",
        }
        boat = {"lat": pts[-1][0], "lon": pts[-1][1], "sog_kn": 0.1, "hdg": pts[-1][4]}
        ns, actions = anchor_mode.decide(state, {
            "refined": refined,
            "alarm": alarm,
            "boat": boat,
            "track": [(p[0], p[1], p[2], p[3]) for p in pts],
            "swing_track": swing,
            "away_ft": anchor_mode.AWAY_MIN_FT,
            "now": pts[-1][2] + 60,
        })
        self.assertEqual(ns.get("hold_reason"), "chain_reach")
        self.assertNotIn("refine", actions)
        self.assertAlmostEqual(ns["auto_pin"]["lat"], LAT0, places=6)
        self.assertAlmostEqual(ns["auto_pin"]["lon"], LON0, places=6)

    def test_map_and_alarm_centers_come_from_the_same_value(self):
        pin = {"lat": LAT0, "lon": LON0}
        pts = _swing_pts(LAT0, LON0, radius_ft=90.0)
        self._write_mode(pin)
        self._write_refined(pin)
        self._write_helm(pts)

        alarm_state = anchor_alarm.default_state()
        alarm_state["armed"] = True
        alarm_state["radius_ft"] = 150
        alarm_state["anchor"] = {
            "lat": LAT0, "lon": LON0,
            "source": "refined anchor fix (auto, refit 5:33 AM)",
            "set_et": "2026-12-31T05:33:00-05:00",
        }
        alarm_state["alarm"] = {"state": "armed", "since_et": "2026-12-31T09:00:00-05:00"}
        anchor_alarm.write_state(alarm_state)

        # A later accepted pin that still sits inside chain reach of every bow fix.
        moved_lat, moved_lon = _shift(LAT0, LON0, 8.0)
        self.assertTrue(anchor_fit.pin_within_chain_reach(moved_lat, moved_lon, pts))
        self._write_refined({"lat": moved_lat, "lon": moved_lon})
        mode = anchor_mode.read_state()
        mode["auto_pin"] = {
            "lat": moved_lat, "lon": moved_lon,
            "updated_iso": "2026-12-31T16:33:00Z",
        }
        mode["hold_reason"] = None
        anchor_mode.write_state(mode)

        s = anchor_alarm.read_state()
        moved = anchor_alarm.apply_mode_actions(s, mode, ["refine"])
        self.assertTrue(moved)
        anchor_alarm.write_state(s)

        with open(self.refined) as f:
            published = json.load(f)
        alarm_pin = anchor_alarm.read_state()["anchor"]
        # Map Auto/Manual center is the alarm pin; that pin is the accepted value.
        self.assertAlmostEqual(alarm_pin["lat"], published["lat"], places=6)
        self.assertAlmostEqual(alarm_pin["lon"], published["lon"], places=6)
        self.assertAlmostEqual(alarm_pin["lat"], moved_lat, places=6)
        self.assertAlmostEqual(alarm_pin["lon"], moved_lon, places=6)

        with open(os.path.join(ROOT, "static", "js", "anchor.js"), encoding="utf-8") as fh:
            js = fh.read()
        self.assertIn("if (hasLL(man)) return man;", js)
        self.assertIn("chainReachFt()", js)
        self.assertIn("Swing circle", js)

    def test_feasible_center_is_inside_chain_reach(self):
        pts = _swing_pts(LAT0, LON0, n=80, radius_ft=80.0, arc_deg=200.0)
        feas = anchor_fit.feasible_center_from_track(pts, LAT0, LON0)
        self.assertIsNotNone(feas)
        self.assertLessEqual(feas["radius_ft"], anchor_fit.CHAIN_REACH_FT)
        self.assertTrue(anchor_fit.pin_within_chain_reach(feas["lat"], feas["lon"], pts))


if __name__ == "__main__":
    unittest.main()
