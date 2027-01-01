#!/usr/bin/env python3
"""Unit tests for Manual -> Auto refine promotion and the four guardrails."""
import json
import math
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import isolate_state  # noqa: E402
isolate_state.activate()

import anchor_mode  # noqa: E402
isolate_state.activate()


def _pin(lat=13.5, lon=122.0):
    return {"lat": lat, "lon": lon}


def _shift(lat, lon, north_ft, east_ft=0.0):
    return {
        "lat": lat + north_ft / anchor_mode.FT,
        "lon": lon + east_ft / (anchor_mode.FT * math.cos(math.radians(lat))),
    }


def _arc_track(clat, clon, arc_deg, n=40, radius_ft=80.0):
    pts = []
    start = -arc_deg / 2.0
    for i in range(n):
        brg = math.radians(start + arc_deg * i / max(n - 1, 1))
        north = radius_ft * math.cos(brg)
        east = radius_ft * math.sin(brg)
        p = _shift(clat, clon, north, east)
        pts.append((p["lat"], p["lon"], 0, 0.1))
    return pts


def _inputs(**kw):
    manual = kw.pop("manual", _pin())
    refined = kw.pop("refined", None)
    if refined is None:
        refined = dict(manual, pm_ft=12.0, rode_ft=105.0, arc_deg=80.0, updated_iso="2026-12-26T12:00:00-05:00")
    alarm = kw.pop("alarm", {"armed": False, "radius_ft": 120.0, "dist_ft": 70.0,
                             "lat": manual["lat"], "lon": manual["lon"], "source": "moved on map"})
    boat = kw.pop("boat", dict(_shift(manual["lat"], manual["lon"], 70.0), sog_kn=0.1))
    track = kw.pop("track", _arc_track(refined["lat"], refined["lon"], refined.get("arc_deg") or 80.0))
    base = {
        "refined": refined,
        "alarm": alarm,
        "boat": boat,
        "track": track,
        "away_ft": 300.0,
        "now": kw.pop("now", 1_000_000.0),
    }
    base.update(kw)
    return base


def _manual_state(**kw):
    s = anchor_mode.default_state()
    s["manual_pin"] = _pin()
    s["anchorage_pin"] = _pin()
    s.update(kw)
    return s


class PromotionThresholds(unittest.TestCase):
    def test_fresh_drop_stays_manual_when_arc_is_narrow(self):
        refined = dict(_pin(), pm_ft=10.0, rode_ft=105.0, arc_deg=38.0, updated_iso="t1")
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined))
        self.assertEqual(s["mode"], "manual")
        self.assertFalse(s["locked"])
        self.assertEqual(actions, [])
        self.assertIn("38° / 60° arc", s["status_text"])
        self.assertIn("±10 ft", s["status_text"])

    def test_stays_manual_when_uncertainty_is_wide(self):
        refined = dict(_pin(), pm_ft=22.0, rode_ft=105.0, arc_deg=80.0, updated_iso="t1")
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined))
        self.assertEqual(s["mode"], "manual")
        self.assertEqual(actions, [])
        self.assertIn("±22 ft", s["status_text"])

    def test_promotes_when_arc_and_uncertainty_pass(self):
        s, actions = anchor_mode.decide(_manual_state(), _inputs())
        self.assertEqual(s["mode"], "auto")
        self.assertTrue(s["locked"])
        self.assertIn("promote", actions)
        self.assertTrue(s["status_text"].startswith("Auto refine: on"))

    def test_missing_pm_does_not_promote(self):
        refined = dict(_pin(), pm_ft=None, rode_ft=105.0, arc_deg=90.0, updated_iso="t1")
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined))
        self.assertEqual(s["mode"], "manual")
        self.assertEqual(actions, [])


class Guardrails(unittest.TestCase):
    def test_distance_from_manual_cap(self):
        far = _shift(13.5, 122.0, 72.0)
        refined = dict(far, pm_ft=10.0, rode_ft=105.0, arc_deg=90.0, updated_iso="t1")
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined))
        self.assertEqual(s["mode"], "manual")
        self.assertEqual(s["hold_reason"], "distance")
        self.assertEqual(actions, [])
        self.assertIn("from manual pin", s["status_text"])

    def test_captain_rode_does_not_block_a_good_fit(self):
        refined = dict(_pin(), pm_ft=10.0, rode_ft=100.0, rode_source="captain",
                       rode_known=True, arc_deg=90.0, updated_iso="t1")
        boat = dict(_shift(13.5, 122.0, 111.0), sog_kn=0.1)
        track = _arc_track(13.5, 122.0, 90.0, radius_ft=111.0)
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined, boat=boat, track=track))
        self.assertEqual(s["mode"], "auto")
        self.assertIn("promote", actions)
        self.assertNotEqual(s["hold_reason"], "rode")

    def test_reach_past_rode_aboard_still_holds(self):
        refined = dict(_pin(), pm_ft=10.0, rode_ft=100.0, rode_source="captain",
                       rode_known=True, arc_deg=90.0, updated_iso="t1")
        boat = dict(_shift(13.5, 122.0, 280.0), sog_kn=0.1)
        track = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=280.0)
        s, actions = anchor_mode.decide(_manual_state(), _inputs(refined=refined, boat=boat, track=track))
        self.assertEqual(s["mode"], "manual")
        self.assertEqual(s["hold_reason"], "rode")
        self.assertEqual(actions, [])
        self.assertIn("reach", s["status_text"])

    def test_armed_near_ring_freeze(self):
        alarm = {"armed": True, "radius_ft": 100.0, "dist_ft": 92.0,
                 "lat": 13.5, "lon": 122.0, "source": "moved on map"}
        s, actions = anchor_mode.decide(_manual_state(), _inputs(alarm=alarm))
        self.assertEqual(s["mode"], "manual")
        self.assertEqual(s["hold_reason"], "armed_near_ring")
        self.assertEqual(actions, [])
        self.assertFalse(anchor_mode.can_sync_alarm_pin(s, alarm))

    def test_armed_outside_ring_freeze(self):
        alarm = {"armed": True, "radius_ft": 100.0, "dist_ft": 110.0,
                 "lat": 13.5, "lon": 122.0, "source": "moved on map"}
        s, _ = anchor_mode.decide(_manual_state(), _inputs(alarm=alarm))
        self.assertEqual(s["hold_reason"], "armed_near_ring")
        self.assertEqual(s["mode"], "manual")

    def test_armed_well_inside_ring_may_promote(self):
        alarm = {"armed": True, "radius_ft": 120.0, "dist_ft": 70.0,
                 "lat": 13.5, "lon": 122.0, "source": "moved on map"}
        s, actions = anchor_mode.decide(_manual_state(), _inputs(alarm=alarm))
        self.assertEqual(s["mode"], "auto")
        self.assertIn("promote", actions)

    def test_manual_override_is_respected(self):
        locked = _manual_state(mode="manual", locked=True, manual_override=True,
                               auto_pin=dict(_pin(), updated_iso="t0"))
        s, actions = anchor_mode.decide(locked, _inputs())
        self.assertEqual(s["mode"], "manual")
        self.assertTrue(s["manual_override"])
        self.assertNotIn("promote", actions)
        self.assertEqual(s["hold_reason"], "override")
        self.assertFalse(anchor_mode.can_sync_alarm_pin(s))

    def test_new_anchorage_reset(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        moving = dict(_shift(13.5, 122.0, 450.0), sog_kn=1.6, engines_off=False, both_engines=True,
                      rpm_known=True, port_rpm=900, stbd_rpm=900)
        s0, _ = anchor_mode.decide(locked, _inputs(boat=moving, now=1000.0))
        s1, a1 = anchor_mode.decide(s0, _inputs(boat=moving, now=1000.0 + anchor_mode.AWAY_HOLD_S + 1))
        self.assertTrue(s1["left"])
        self.assertEqual(s1["mode"], "auto")
        settled = dict(_shift(13.5, 122.0, 450.0), sog_kn=0.1, engines_off=True, rpm_known=True,
                       port_rpm=0, stbd_rpm=0)
        s2, _ = anchor_mode.decide(s1, _inputs(boat=settled, now=1100.0))
        s3, a3 = anchor_mode.decide(s2, _inputs(boat=settled, now=1100.0 + anchor_mode.SETTLE_S + 1))
        self.assertIn("reset", a3)
        self.assertEqual(s3["mode"], "manual")
        self.assertFalse(s3["locked"])
        self.assertFalse(s3["manual_override"])
        self.assertIsNone(s3.get("auto_pin"))
        self.assertEqual(s3.get("pin_source"), "auto")

    def test_slow_motoring_pause_does_not_reset_early(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        moving = dict(_shift(13.5, 122.0, 450.0), sog_kn=1.6, engines_off=False, rpm_known=True,
                      port_rpm=900, stbd_rpm=900)
        s0, _ = anchor_mode.decide(locked, _inputs(boat=moving, now=1000.0))
        s1, _ = anchor_mode.decide(s0, _inputs(boat=moving, now=1000.0 + anchor_mode.AWAY_HOLD_S + 1))
        paused = dict(_shift(13.5, 122.0, 450.0), sog_kn=0.1, engines_off=False, rpm_known=True,
                      port_rpm=800, stbd_rpm=800)
        s2, _ = anchor_mode.decide(s1, _inputs(boat=paused, now=1100.0))
        s3, a3 = anchor_mode.decide(s2, _inputs(boat=paused, now=1100.0 + anchor_mode.SETTLE_S + 1))
        self.assertNotIn("reset", a3)
        self.assertTrue(s3.get("left"))
        s4, a4 = anchor_mode.decide(s3, _inputs(boat=paused, now=1100.0 + anchor_mode.SETTLE_LONG_S + 1))
        self.assertNotIn("reset", a4)
        self.assertTrue(s4.get("left"))
        off = dict(paused, engines_off=True, both_engines=False, port_rpm=0, stbd_rpm=0)
        s5, _ = anchor_mode.decide(s4, _inputs(boat=off, now=1500.0))
        s6, a6 = anchor_mode.decide(s5, _inputs(boat=off, now=1500.0 + anchor_mode.SETTLE_S + 1))
        self.assertIn("reset", a6)
        self.assertAlmostEqual(s6["anchored_since_epoch"], 1500.0)

    def test_auto_placed_pin_can_promote_beyond_55_ft(self):
        boat_pin = _shift(13.5, 122.0, 105.0)
        state = _manual_state(manual_pin=boat_pin, anchorage_pin=boat_pin, pin_source="auto")
        refined = dict(_pin(), pm_ft=10.0, rode_ft=105.0, arc_deg=90.0, updated_iso="t1")
        s, actions = anchor_mode.decide(state, _inputs(manual=boat_pin, refined=refined,
                                                       boat=dict(boat_pin, sog_kn=0.1)))
        self.assertEqual(s["mode"], "auto")
        self.assertIn("promote", actions)

    def test_captain_pin_still_holds_beyond_55_ft(self):
        far = _shift(13.5, 122.0, 72.0)
        refined = dict(far, pm_ft=10.0, rode_ft=105.0, arc_deg=90.0, updated_iso="t1")
        s, actions = anchor_mode.decide(_manual_state(pin_source="captain"), _inputs(refined=refined))
        self.assertEqual(s["hold_reason"], "distance")
        self.assertEqual(actions, [])

    def test_post_lock_in_refinement_follows_small_shift(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        moved = _shift(13.5, 122.0, 8.0)
        refined = dict(moved, pm_ft=9.0, rode_ft=105.0, arc_deg=110.0, updated_iso="t2")
        s, actions = anchor_mode.decide(locked, _inputs(refined=refined))
        self.assertEqual(s["mode"], "auto")
        self.assertTrue(s["locked"])
        self.assertIn("refine", actions)
        self.assertAlmostEqual(s["auto_pin"]["lat"], moved["lat"], places=6)

    def test_post_lock_in_holds_large_jump(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        moved = _shift(13.5, 122.0, 48.0)
        refined = dict(moved, pm_ft=9.0, rode_ft=105.0, arc_deg=110.0, updated_iso="t2")
        s, actions = anchor_mode.decide(locked, _inputs(refined=refined))
        self.assertEqual(s["mode"], "auto")
        self.assertEqual(s["hold_reason"], "shift")
        self.assertNotIn("refine", actions)
        self.assertFalse(anchor_mode.can_sync_alarm_pin(s))

    def test_post_lock_in_freezes_when_armed_near_ring(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        alarm = {"armed": True, "radius_ft": 100.0, "dist_ft": 95.0,
                 "lat": 13.5, "lon": 122.0, "source": "refined anchor fix"}
        moved = _shift(13.5, 122.0, 6.0)
        refined = dict(moved, pm_ft=9.0, rode_ft=105.0, arc_deg=110.0, updated_iso="t2")
        s, actions = anchor_mode.decide(locked, _inputs(refined=refined, alarm=alarm))
        self.assertEqual(s["mode"], "auto")
        self.assertEqual(s["hold_reason"], "armed_near_ring")
        self.assertNotIn("refine", actions)
        self.assertFalse(anchor_mode.can_sync_alarm_pin(s, alarm))

    def test_both_engines_idling_at_anchor_is_not_departure(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        idle = dict(_shift(13.5, 122.0, 40.0), sog_kn=0.56, engines_off=False, both_engines=True,
                    rpm_known=True, port_rpm=900, stbd_rpm=880)
        s0, _ = anchor_mode.decide(locked, _inputs(boat=idle, now=1000.0))
        s1, actions = anchor_mode.decide(s0, _inputs(boat=idle, now=1000.0 + 3600))
        self.assertFalse(s1.get("left"))
        self.assertNotIn("reset", actions)
        self.assertTrue(s1.get("locked"))

    def test_drag_with_engines_off_does_not_reset(self):
        locked = _manual_state(mode="auto", locked=True, auto_pin=dict(_pin(), updated_iso="t0"))
        drag = dict(_shift(13.5, 122.0, 450.0), sog_kn=1.4, engines_off=True, both_engines=False,
                    rpm_known=True, port_rpm=0, stbd_rpm=0)
        s0, _ = anchor_mode.decide(locked, _inputs(boat=drag, now=1000.0))
        s1, _ = anchor_mode.decide(s0, _inputs(boat=drag, now=1000.0 + anchor_mode.AWAY_HOLD_S + 1))
        settled = dict(drag, sog_kn=0.1)
        s2, _ = anchor_mode.decide(s1, _inputs(boat=settled, now=1100.0))
        s3, actions = anchor_mode.decide(s2, _inputs(boat=settled, now=1100.0 + anchor_mode.SETTLE_S + 1))
        self.assertFalse(s1.get("left"))
        self.assertNotIn("reset", actions)
        self.assertTrue(s3.get("locked"))
        self.assertEqual(s3.get("mode"), "auto")


class StateFileAndAlarmSync(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="boat-mode-")
        self.addCleanup(self.td.cleanup)
        self.mode_path = os.path.join(self.td.name, "anchor_mode.json")
        self.alarm_path = os.path.join(self.td.name, "anchor-alarm.json")
        self.refined_path = os.path.join(self.td.name, "refined_anchor.json")
        self._old = {
            "STATE": anchor_mode.STATE,
            "LOCK": anchor_mode.LOCK,
            "REFINED": anchor_mode.REFINED,
            "ALARM_STATE": anchor_mode.ALARM_STATE,
            "HELM_DIR": anchor_mode.HELM_DIR,
        }
        anchor_mode.STATE = self.mode_path
        anchor_mode.LOCK = self.mode_path + ".lock"
        anchor_mode.REFINED = self.refined_path
        anchor_mode.ALARM_STATE = self.alarm_path
        anchor_mode.HELM_DIR = os.path.join(self.td.name, "helm")
        os.makedirs(anchor_mode.HELM_DIR, exist_ok=True)
        os.environ["BOAT_TEST_GUARD"] = "1"
        os.environ["BOAT_REFINED_ANCHOR"] = self.refined_path
        os.environ["ANCHOR_MODE_STATE"] = self.mode_path
        os.environ["ANCHOR_ALARM_STATE"] = self.alarm_path
        os.environ["ANCHOR_ALARM_LOG"] = os.path.join(self.td.name, "anchor-alarm.log")
        os.environ["ANCHOR_FIT_STATE"] = os.path.join(self.td.name, "anchor_fit.json")
        os.environ["BOAT_HELM_LOG_DIR"] = anchor_mode.HELM_DIR
        import anchor_helm
        import anchor_fit
        anchor_helm.HELM_DIR = anchor_mode.HELM_DIR
        anchor_fit.REFINED = self.refined_path
        anchor_fit.FIT_STATE = os.environ["ANCHOR_FIT_STATE"]
        import anchor_alarm
        self.alarm = anchor_alarm
        self._alarm_old = {
            "STATE": anchor_alarm.STATE,
            "LOCK": anchor_alarm.LOCK,
            "LOG": anchor_alarm.LOG,
            "REFINED": anchor_alarm.REFINED,
        }
        anchor_alarm.STATE = self.alarm_path
        anchor_alarm.LOCK = self.alarm_path + ".lock"
        anchor_alarm.LOG = os.path.join(self.td.name, "anchor-alarm.log")
        anchor_alarm.REFINED = self.refined_path

    def tearDown(self):
        for k, v in self._old.items():
            setattr(anchor_mode, k, v)
        for k, v in self._alarm_old.items():
            setattr(self.alarm, k, v)
        isolate_state.activate()

    def _write_refined(self, lat, lon, pm=10.0, arc=90.0, iso="2026-12-26T15:00:00-05:00"):
        with open(self.refined_path, "w") as f:
            json.dump({"lat": lat, "lon": lon, "pm_ft": pm, "rode_ft": 105.0,
                       "arc_width_deg": arc, "updated_iso": iso}, f)

    def _write_alarm(self, lat, lon, armed=False, radius=120.0, dist=70.0, source="moved on map"):
        with open(self.alarm_path, "w") as f:
            json.dump({
                "anchor": {"lat": lat, "lon": lon, "source": source, "set_et": "now"},
                "radius_ft": radius, "armed": armed, "silenced": False,
                "alarm": {"state": "armed" if armed else "disarmed"},
                "gps": {"lost": False}, "runtime": {"dist_ft": dist}, "history": [],
            }, f)

    def test_manual_set_starts_manual_and_clears_lock(self):
        self._write_refined(13.5, 122.0)
        self._write_alarm(13.5, 122.0)
        s = anchor_mode.on_manual_set(13.501, 121.998135879, "test")
        self.assertEqual(s["mode"], "manual")
        self.assertFalse(s["locked"])
        self.assertAlmostEqual(s["manual_pin"]["lat"], 13.501)

    def test_sync_does_not_move_pin_while_manual(self):
        self._write_refined(13.5002, 121.999906794, iso="iso-new")
        self._write_alarm(13.5, 122.0, source="moved on map")
        anchor_mode.on_manual_set(13.5, 122.0, "test")
        s = self.alarm.read_state()
        moved = self.alarm.sync_refit(s)
        self.assertFalse(moved)
        self.assertEqual(s["anchor"]["source"], "moved on map")
        self.assertAlmostEqual(s["anchor"]["lat"], 13.5)

    def test_sync_moves_pin_after_promotion(self):
        # Fit is already certain and close to the manual pin.
        self._write_alarm(13.5, 122.0, source="moved on map")
        anchor_mode.on_manual_set(13.5, 122.0, "test")
        # Write the confident fix after the manual set, which stores a seed.
        self._write_refined(13.50005, 121.999981359, pm=10.0, arc=88.0, iso="iso-lock")
        s = self.alarm.read_state()
        boat = dict(_shift(13.5, 122.0, 70.0), sog_kn=0.1)
        moved = self.alarm.sync_refit(s, boat=boat)
        mode = anchor_mode.read_state()
        self.assertTrue(mode["locked"])
        self.assertEqual(mode["mode"], "auto")
        self.assertTrue(moved)
        self.assertIn("refined anchor fix", s["anchor"]["source"])

    def test_sync_respects_manual_override(self):
        self._write_alarm(13.5, 122.0, source="moved on map")
        anchor_mode.on_manual_set(13.5, 122.0, "test")
        self._write_refined(13.50005, 121.999981359, pm=10.0, arc=88.0, iso="iso-lock")
        s = self.alarm.read_state()
        boat = dict(_shift(13.5, 122.0, 70.0), sog_kn=0.1)
        self.alarm.sync_refit(s, boat=boat)
        anchor_mode.set_mode("manual", "test")
        self._write_refined(13.50008, 121.999972038, pm=8.0, arc=120.0, iso="iso-later")
        s = self.alarm.read_state()
        before = dict(s["anchor"])
        moved = self.alarm.sync_refit(s, boat=boat)
        self.assertFalse(moved)
        self.assertEqual(anchor_mode.read_state()["mode"], "manual")
        self.assertTrue(anchor_mode.read_state()["manual_override"])
        # Pin stays on the restored manual pin, not the later refined fix.
        self.assertAlmostEqual(s["anchor"]["lat"], 13.5, places=5)
        self.assertNotEqual(s["anchor"].get("refit_iso"), "iso-later")
        self.assertEqual(before["lat"], s["anchor"]["lat"])


class RodeEstimate(unittest.TestCase):
    def test_high_percentile_ignores_one_gps_spike(self):
        track = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=111.0)
        spike = _shift(13.5, 122.0, 358.0)
        track.append((spike["lat"], spike["lon"], 1, 0.1))
        reach, n = anchor_mode.robust_reach_ft(_pin(), track)
        self.assertGreaterEqual(n, 40)
        self.assertLess(reach, 130.0)
        self.assertGreater(reach, 100.0)

    def test_previous_stay_is_not_used_when_since_filters_track(self):
        old = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=358.0)
        old = [(p[0], p[1], 100.0 + i, p[3]) for i, p in enumerate(old)]
        now_track = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=111.0)
        now_track = [(p[0], p[1], 1000.0 + i, p[3]) for i, p in enumerate(now_track)]
        mixed = old + now_track
        current = [p for p in mixed if p[2] >= 1000.0]
        reach, _n = anchor_mode.robust_reach_ft(_pin(), current)
        self.assertLess(reach, 130.0)

    def test_vertical_component_and_cap(self):
        rode = anchor_mode.rode_from_reach_ft(111.0, 16.4)
        self.assertAlmostEqual(rode, math.hypot(111.0, 20.4), places=5)
        self.assertEqual(anchor_mode.rode_from_reach_ft(400.0, 16.4), 250.0)

    def test_captain_guess_until_enough_swing_then_estimate(self):
        refined = dict(_pin(), pm_ft=10.0, rode_ft=100.0, rode_source="captain",
                       rode_known=True, arc_deg=12.0, updated_iso="t1")
        short = _arc_track(13.5, 122.0, 12.0, n=12, radius_ft=111.0)
        s, _ = anchor_mode.decide(
            _manual_state(),
            _inputs(refined=refined, track=short, boat=dict(_shift(13.5, 122.0, 111.0), sog_kn=0.1)),
        )
        self.assertFalse(s["certainty"]["rode_est_ready"])
        self.assertEqual(s["certainty"]["rode_ft"], 100.0)
        long_track = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=111.0)
        long_track = [(p[0], p[1], float(i) * 300.0, p[3]) for i, p in enumerate(long_track)]
        refined2 = dict(refined, arc_deg=90.0)
        s2, _ = anchor_mode.decide(
            _manual_state(),
            _inputs(refined=refined2, track=long_track, boat=dict(_shift(13.5, 122.0, 111.0), sog_kn=0.1)),
        )
        self.assertTrue(s2["certainty"]["rode_est_ready"])
        self.assertAlmostEqual(s2["certainty"]["reach_est_ft"], 111.0, delta=2.0)
        self.assertEqual(s2["certainty"]["captain_rode_ft"], 100.0)

    def test_estimate_works_without_captain_rode(self):
        refined = dict(_pin(), pm_ft=60.0, arc_deg=90.0, updated_iso="t1", seed=True)
        track = _arc_track(13.5, 122.0, 90.0, n=40, radius_ft=111.0)
        s, _ = anchor_mode.decide(
            _manual_state(),
            _inputs(refined=refined, track=track, boat=dict(_shift(13.5, 122.0, 111.0), sog_kn=0.1)),
        )
        self.assertIsNone(s["certainty"]["rode_ft"])
        self.assertTrue(s["certainty"]["rode_est_ready"])
        self.assertAlmostEqual(s["certainty"]["reach_est_ft"], 111.0, delta=2.0)


class FitRodeLimits(unittest.TestCase):
    def test_short_captain_guess_does_not_reject_fit(self):
        import anchor_fit
        isolate_state.activate()
        pts = []
        t0 = 1_700_000_000.0
        for i in range(180):
            brg = math.radians(i * 2.0)
            north = 111.0 * math.cos(brg)
            east = 111.0 * math.sin(brg)
            lat = 13.5 + north / anchor_mode.FT
            lon = 122.0 + east / (anchor_mode.FT * math.cos(math.radians(13.5)))
            hdg = (math.degrees(brg) + 180.0) % 360.0
            pts.append((lat, lon, t0 + 120 * i, 0.1, hdg, 14.0))
        fit = anchor_fit.fit_points(pts, 13.5, 122.0, rode_ft=80.0)
        self.assertTrue(fit.get("ok"), fit)
        self.assertGreater(fit.get("p95_reach_ft") or 0, 95.0)
        self.assertNotEqual(fit.get("reason"), "reach")
        # Pin is the true anchor, so a good fit must not fail the old rode+15 check.
        self.assertTrue(anchor_fit.confident_fit(
            fit, {"lat": 13.5, "lon": 122.0}, pin_source="captain", rode_ft=80.0
        ), fit)


class ArcWidth(unittest.TestCase):
    def test_arc_width_matches_span(self):
        pts = _arc_track(13.5, 122.0, 60.0, n=31)
        arc = anchor_mode.arc_width_deg([(p[0], p[1]) for p in pts], 13.5, 122.0)
        self.assertGreaterEqual(arc, 58.0)
        self.assertLessEqual(arc, 62.0)


if __name__ == "__main__":
    unittest.main()
