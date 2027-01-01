#!/usr/bin/env python3
"""Tests for armed creep guard and systemd watchdog liveness notification.

Runs with isolated temp state paths and ANCHOR_ALARM_DRY=1 (no Pushover sends).
"""
import configparser
import json
import math
import os
import socket
import sys
import tempfile
import unittest

os.environ["ANCHOR_ALARM_DRY"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tests.isolate_state as _iso  # noqa: E402,F401
import anchor_alarm  # noqa: E402
import anchor_mode  # noqa: E402


def _shift(lat, lon, north_ft, east_ft=0.0):
    return {
        "lat": lat + north_ft / anchor_mode.FT,
        "lon": lon + east_ft / (anchor_mode.FT * math.cos(math.radians(lat))),
    }


def _arc_track(clat, clon, arc_deg, n=25, radius_ft=70.0, start=10.0):
    pts = []
    for i in range(n):
        brg = math.radians(start + arc_deg * i / max(n - 1, 1))
        p = _shift(clat, clon, radius_ft * math.cos(brg), radius_ft * math.sin(brg))
        pts.append((p["lat"], p["lon"], 1000.0 + i * 60.0, 0.1))
    return pts


def _inputs(pin, refined, alarm, boat=None):
    boat = boat or dict(_shift(pin["lat"], pin["lon"], 60.0), sog_kn=0.1)
    track = _arc_track(refined["lat"], refined["lon"], refined.get("arc_deg") or 80.0, radius_ft=60.0)
    return {
        "refined": refined,
        "alarm": alarm,
        "boat": boat,
        "track": track,
        "away_ft": anchor_mode.AWAY_MIN_FT,
        "now": 10000.0,
    }


class CreepGuardTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.orig_mode = {k: getattr(anchor_mode, k) for k in ("STATE", "LOCK", "REFINED", "ALARM_STATE", "HELM_DIR")}
        self.orig_alarm = {k: getattr(anchor_alarm, k) for k in ("STATE", "LOCK", "LOG", "REFINED")}
        anchor_mode.STATE = os.path.join(self.td.name, "anchor_mode.json")
        anchor_mode.LOCK = anchor_mode.STATE + ".lock"
        anchor_mode.REFINED = os.path.join(self.td.name, "refined_anchor.json")
        anchor_mode.ALARM_STATE = os.path.join(self.td.name, "anchor-alarm.json")
        anchor_mode.HELM_DIR = os.path.join(self.td.name, "helm")
        os.makedirs(anchor_mode.HELM_DIR, exist_ok=True)
        anchor_alarm.STATE = anchor_mode.ALARM_STATE
        anchor_alarm.LOCK = anchor_alarm.STATE + ".lock"
        anchor_alarm.LOG = os.path.join(self.td.name, "anchor-alarm.log")
        anchor_alarm.REFINED = anchor_mode.REFINED
        anchor_alarm.DRY = True
        anchor_alarm.SENT.clear()

    def tearDown(self):
        for k, v in self.orig_mode.items():
            setattr(anchor_mode, k, v)
        for k, v in self.orig_alarm.items():
            setattr(anchor_alarm, k, v)
        self.td.cleanup()

    def _base_auto_state(self, pin):
        s = anchor_mode.default_state()
        s.update({
            "mode": "auto",
            "locked": True,
            "manual_override": False,
            "manual_pin": dict(pin),
            "anchorage_pin": dict(pin),
            "auto_pin": dict(pin, updated_iso="2026-12-30T08:00:00-05:00"),
            "anchored_since_epoch": 500.0,
            "pin_source": "captain",
        })
        return s

    def test_cumulative_creep_held_while_armed(self):
        pin = {"lat": 12.015, "lon": 120.005250267}
        s = self._base_auto_state(pin)
        alarm = {"armed": True, "radius_ft": 120.0, "dist_ft": 60.0,
                 "lat": pin["lat"], "lon": pin["lon"], "source": "auto",
                 "since_et": "2026-12-30T09:00:00-05:00"}

        # Step 1: +15 ft (within 30 ft of armed ref) -> allowed
        p1 = _shift(pin["lat"], pin["lon"], 15.0)
        f1 = dict(p1, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:10:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f1, alarm))
        self.assertIn("refine", acts)
        self.assertIsNone(s["hold_reason"])
        self.assertAlmostEqual(s["armed_ref_pin"]["lat"], pin["lat"], places=6)
        self.assertAlmostEqual(s["auto_pin"]["lat"], p1["lat"], places=6)

        # Step 2: +28 ft total (+13 ft step) -> still within 30 ft -> allowed
        p2 = _shift(pin["lat"], pin["lon"], 28.0)
        f2 = dict(p2, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:20:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f2, alarm))
        self.assertIn("refine", acts)
        self.assertIsNone(s["hold_reason"])
        self.assertAlmostEqual(s["auto_pin"]["lat"], p2["lat"], places=6)

        # Step 3: +35 ft total (only +7 ft step, so single-step shift <= 30, but creep > 30) -> HELD
        p3 = _shift(pin["lat"], pin["lon"], 35.0)
        f3 = dict(p3, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:30:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f3, alarm))
        self.assertEqual(acts, [])
        self.assertEqual(s["hold_reason"], "armed_creep")
        self.assertIn("held", s["status_text"].lower())
        self.assertIn("30 ft", s["status_text"])
        # Shared center did NOT move
        self.assertAlmostEqual(s["auto_pin"]["lat"], p2["lat"], places=6)
        self.assertFalse(anchor_mode.can_sync_alarm_pin(s, alarm=alarm))

        # Quiet held notice logged once in alarm history, not repeated
        al_state = anchor_alarm.default_state()
        al_state["armed"] = True
        al_state["radius_ft"] = 120
        al_state["anchor"] = {"lat": p2["lat"], "lon": p2["lon"], "source": "auto", "set_et": "t0"}
        moved1 = anchor_alarm.apply_mode_actions(al_state, s, [])
        moved2 = anchor_alarm.apply_mode_actions(al_state, s, [])
        self.assertFalse(moved1)
        self.assertFalse(moved2)
        creep_events = [h for h in al_state["history"] if "armed limit" in h["event"]]
        self.assertEqual(len(creep_events), 1)
        # Alarm center still equals map center (p2)
        self.assertAlmostEqual(al_state["anchor"]["lat"], p2["lat"], places=6)

    def test_armed_in_manual_allows_first_promote_then_locks_ref(self):
        pin = {"lat": 12.015, "lon": 120.005250267}
        s = anchor_mode.default_state()
        s.update({
            "mode": "manual",
            "locked": False,
            "manual_pin": dict(pin),
            "anchorage_pin": dict(pin),
            "anchored_since_epoch": 500.0,
            "pin_source": "captain",
        })
        alarm = {"armed": True, "radius_ft": 150.0, "dist_ft": 60.0,
                 "lat": pin["lat"], "lon": pin["lon"], "source": "moved on map",
                 "since_et": "2026-12-30T09:00:00-05:00"}

        # First switch to Auto refine at +40 ft from manual pin (within 55 ft manual cap) -> ALLOWED
        p_lock = _shift(pin["lat"], pin["lon"], 40.0)
        f_lock = dict(p_lock, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:10:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f_lock, alarm))
        self.assertEqual(s["mode"], "auto")
        self.assertTrue(s["locked"])
        self.assertIn("promote", acts)
        self.assertIsNone(s["hold_reason"])
        # Reference is now set at the promoted center (p_lock)
        self.assertAlmostEqual(s["armed_ref_pin"]["lat"], p_lock["lat"], places=6)

        # Move +20 ft from p_lock -> allowed
        p_ok = _shift(p_lock["lat"], p_lock["lon"], 20.0)
        f_ok = dict(p_ok, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:20:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f_ok, alarm))
        self.assertIn("refine", acts)
        self.assertIsNone(s["hold_reason"])

        # Move +35 ft from p_lock (+15 ft step) -> HELD
        p_far = _shift(p_lock["lat"], p_lock["lon"], 35.0)
        f_far = dict(p_far, pm_ft=10.0, arc_deg=80.0, updated_iso="2026-12-30T09:30:00-05:00")
        s, acts = anchor_mode.decide(s, _inputs(pin, f_far, alarm))
        self.assertEqual(s["hold_reason"], "armed_creep")
        self.assertAlmostEqual(s["auto_pin"]["lat"], p_ok["lat"], places=6)

    def test_persistence_and_hidden_from_public_status(self):
        pin = {"lat": 12.015, "lon": 120.005250267}
        s = self._base_auto_state(pin)
        s["armed_ref_pin"] = dict(pin)
        s["armed_ref_since_et"] = "2026-12-30T09:00:00-05:00"
        anchor_mode.write_state(s)
        reloaded = anchor_mode.read_state()
        self.assertEqual(reloaded["armed_ref_pin"], pin)
        self.assertEqual(reloaded["armed_ref_since_et"], "2026-12-30T09:00:00-05:00")
        # Check public_status hides armed_ref_pin
        pub = anchor_mode.public_status(boat=dict(_shift(pin["lat"], pin["lon"], 50.0), sog_kn=0.1))
        self.assertNotIn("armed_ref_pin", pub)
        self.assertNotIn("armed_ref_since_et", pub)

    def test_resets_on_rearm_owner_move_and_new_anchoring(self):
        pin = {"lat": 12.015, "lon": 120.005250267}
        s = self._base_auto_state(pin)
        alarm1 = {"armed": True, "radius_ft": 120.0, "dist_ft": 60.0,
                  "lat": pin["lat"], "lon": pin["lon"], "source": "auto",
                  "since_et": "2026-12-30T09:00:00-05:00"}
        p1 = _shift(pin["lat"], pin["lon"], 13.5)
        s, _ = anchor_mode.decide(s, _inputs(pin, dict(p1, pm_ft=10.0, arc_deg=80.0, updated_iso="t1"), alarm1))
        self.assertAlmostEqual(s["armed_ref_pin"]["lat"], pin["lat"], places=6)

        # Re-arming (new since_et) resets reference to current center (p1), allowing +20 ft more (+45 ft from orig)
        alarm2 = dict(alarm1, since_et="2026-12-30T10:00:00-05:00")
        p2 = _shift(p1["lat"], p1["lon"], 20.0)
        s, acts = anchor_mode.decide(s, _inputs(pin, dict(p2, pm_ft=10.0, arc_deg=80.0, updated_iso="t2"), alarm2))
        self.assertIn("refine", acts)
        self.assertIsNone(s["hold_reason"])
        self.assertAlmostEqual(s["armed_ref_pin"]["lat"], p1["lat"], places=6)

        # Explicit owner move resets armed_ref_pin
        anchor_mode.write_state(s)
        moved = anchor_mode.on_manual_set(pin["lat"], pin["lon"], "owner")
        self.assertIsNone(moved["armed_ref_pin"])
        self.assertIsNone(moved["armed_ref_since_et"])

        # New anchoring (_reset_anchoring) resets armed_ref_pin
        s2 = self._base_auto_state(pin)
        s2["armed_ref_pin"] = dict(pin)
        s2["armed_ref_since_et"] = "t1"
        anchor_mode._reset_anchoring(s2, dict(pin, sog_kn=0.1), 20000.0)
        self.assertIsNone(s2["armed_ref_pin"])
        self.assertIsNone(s2["armed_ref_since_et"])

    def test_command_arm_disarm_resets_armed_ref(self):
        pin = {"lat": 12.015, "lon": 120.005250267}
        s = self._base_auto_state(pin)
        anchor_mode.write_state(s)
        al = anchor_alarm.default_state()
        al["anchor"] = {"lat": pin["lat"], "lon": pin["lon"], "source": "auto", "set_et": "t0"}
        al["radius_ft"] = 120
        anchor_alarm.write_state(al)

        ok, _ = anchor_alarm.command("arm", {"radius_ft": 120}, "owner")
        self.assertTrue(ok)
        ms = anchor_mode.read_state()
        self.assertIsNotNone(ms["armed_ref_pin"])
        self.assertAlmostEqual(ms["armed_ref_pin"]["lat"], pin["lat"], places=6)

        ok, _ = anchor_alarm.command("disarm", {}, "owner")
        self.assertTrue(ok)
        ms = anchor_mode.read_state()
        self.assertIsNone(ms["armed_ref_pin"])
        self.assertIsNone(ms["armed_ref_since_et"])


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.orig_alarm = {k: getattr(anchor_alarm, k) for k in ("STATE", "LOCK", "LOG", "REFINED", "WATCHDOG_ALERT_COOLDOWN_S")}
        anchor_alarm.STATE = os.path.join(self.td.name, "anchor-alarm.json")
        anchor_alarm.LOCK = anchor_alarm.STATE + ".lock"
        anchor_alarm.LOG = os.path.join(self.td.name, "anchor-alarm.log")
        anchor_alarm.REFINED = os.path.join(self.td.name, "refined_anchor.json")
        anchor_alarm.WATCHDOG_ALERT_COOLDOWN_S = 1800.0
        anchor_alarm.DRY = True
        anchor_alarm.SENT.clear()

    def tearDown(self):
        for k, v in self.orig_alarm.items():
            setattr(anchor_alarm, k, v)
        os.environ.pop("NOTIFY_SOCKET", None)
        self.td.cleanup()

    def test_sd_notify_unix_dgram_and_noop(self):
        os.environ.pop("NOTIFY_SOCKET", None)
        self.assertFalse(anchor_alarm.sd_notify("WATCHDOG=1"))

        sock_path = os.path.join(self.td.name, "notify.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            srv.bind(sock_path)
            srv.settimeout(2.0)
            os.environ["NOTIFY_SOCKET"] = sock_path
            self.assertTrue(anchor_alarm.sd_notify("READY=1"))
            self.assertEqual(srv.recv(64), b"READY=1")
            self.assertTrue(anchor_alarm.sd_notify("WATCHDOG=1"))
            self.assertEqual(srv.recv(64), b"WATCHDOG=1")
        finally:
            srv.close()

    def test_notify_failure_disarmed_sends_nothing(self):
        al = anchor_alarm.default_state()
        al["armed"] = False
        anchor_alarm.write_state(al)
        ok, status = anchor_alarm.notify_failure(now=1000.0, reason="watchdog timeout")
        self.assertFalse(ok)
        self.assertEqual(status, "disarmed")
        self.assertEqual(anchor_alarm.SENT, [])

    def test_notify_failure_armed_sends_once_and_rate_limits(self):
        al = anchor_alarm.default_state()
        al["armed"] = True
        al["radius_ft"] = 120
        anchor_alarm.write_state(al)

        ok1, st1 = anchor_alarm.notify_failure(now=1000.0, reason="watchdog timeout")
        self.assertTrue(ok1)
        self.assertEqual(st1, "sent")
        self.assertEqual(len(anchor_alarm.SENT), 1)
        self.assertEqual(anchor_alarm.SENT[0]["priority"], 1)
        self.assertEqual(anchor_alarm.SENT[0]["alert_key"], "anchor_alarm:watchdog")
        self.assertEqual(anchor_alarm.SENT[0]["title"], "Boat dashboard anchor alarm restarting")
        message = anchor_alarm.SENT[0]["message"]
        self.assertIn("stopped or froze while armed (watchdog timeout) and is being restarted", message)
        self.assertIn("check the Anchor tab", message)
        self.assertNotIn("Systemd restarted", message)

        # Within 1800s cooldown -> rate limited
        ok2, st2 = anchor_alarm.notify_failure(now=1500.0, reason="watchdog timeout")
        self.assertFalse(ok2)
        self.assertEqual(st2, "rate_limited")
        self.assertEqual(len(anchor_alarm.SENT), 1)

        # After cooldown -> allowed again
        ok3, st3 = anchor_alarm.notify_failure(now=3000.0, reason="watchdog timeout")
        self.assertTrue(ok3)
        self.assertEqual(st3, "sent")
        self.assertEqual(len(anchor_alarm.SENT), 2)

    def test_service_retries_indefinitely_with_watchdog(self):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.optionxform = str
        cfg.read(os.path.join(ROOT, "boat-dashboard-anchor-alarm.service"))
        self.assertEqual(cfg["Unit"]["StartLimitIntervalSec"], "0")
        self.assertNotIn("StartLimitBurst", cfg["Unit"])
        self.assertNotIn("StartLimitIntervalSec", cfg["Service"])
        self.assertEqual(cfg["Service"]["Restart"], "on-failure")
        self.assertEqual(cfg["Service"]["RestartSec"], "10")
        self.assertEqual(cfg["Service"]["WatchdogSec"], "120")
        self.assertEqual(cfg["Unit"]["OnFailure"], "boat-dashboard-anchor-alarm-notify.service")

    def test_gps_loss_step_does_not_raise(self):
        al = anchor_alarm.default_state()
        al["armed"] = True
        al["radius_ft"] = 120
        al["anchor"] = {"lat": 12.015, "lon": 120.005250267, "source": "auto", "set_et": "t0"}
        notes = anchor_alarm.step(al, None, 1000.0)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][0], "gps_lost")


if __name__ == "__main__":
    unittest.main()
