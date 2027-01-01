#!/usr/bin/env python3
"""Isolated tests for alert thresholds, falling-barometer logic, and the logbook."""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import isolate_state  # noqa: E402
isolate_state.activate()

import alert_thresholds  # noqa: E402
import baro_alert  # noqa: E402
import logbook_ext  # noqa: E402

ET_UTC = timezone.utc


def _home_tree():
    td = tempfile.mkdtemp(prefix="boat-alb-")
    home = os.path.join(td, "home")
    app = os.path.join(td, "app")
    os.makedirs(os.path.join(home, "wx"), exist_ok=True)
    os.makedirs(os.path.join(home, "helm-log"), exist_ok=True)
    os.makedirs(os.path.join(home, "engine", "raw"), exist_ok=True)
    os.makedirs(os.path.join(home, "power"), exist_ok=True)
    os.makedirs(os.path.join(home, "water"), exist_ok=True)
    os.makedirs(os.path.join(home, "alarms"), exist_ok=True)
    os.makedirs(os.path.join(home, "arrival-watch"), exist_ok=True)
    os.makedirs(os.path.join(app, "state"), exist_ok=True)
    os.makedirs(os.path.join(app, "data"), exist_ok=True)
    return td, home, app


class ThresholdTests(unittest.TestCase):
    def setUp(self):
        self.td, self.home, self.app = _home_tree()

    def test_defaults_when_missing(self):
        v = alert_thresholds.effective(self.app)
        self.assertEqual(v["fridge_hard_f"], 55.0)
        self.assertEqual(v["fridge_margin_f"], 12.0)
        self.assertEqual(v["freezer_hard_f"], 42.0)
        self.assertEqual(v["chest_hard_f"], 25.0)
        self.assertEqual(v["soc_caution"], 20.0)
        self.assertEqual(v["soc_critical"], 15.0)
        self.assertEqual(v["soc_high"], 95.0)
        self.assertEqual(v["water_low_pct"], 30.0)
        self.assertEqual(v["baro_notice_hpa"], 3.6)
        self.assertEqual(v["baro_strong_hpa"], 6.0)
        self.assertTrue(v["baro_enabled"])
        self.assertFalse(v["baro_log_only"])

    def test_save_bounds_and_history(self):
        code, out = alert_thresholds.save({"fridge_hard_f": 52}, "test", app_dir=self.app)
        self.assertEqual(code, 200)
        self.assertEqual(out["values"]["fridge_hard_f"], 52.0)
        path = alert_thresholds.thresholds_path(self.app)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)
        code, bad = alert_thresholds.save({"fridge_hard_f": 40}, "test", app_dir=self.app)
        self.assertEqual(code, 400)
        code, bad = alert_thresholds.save({"soc_caution": 18, "soc_critical": 16}, "test", app_dir=self.app)
        self.assertEqual(code, 400)
        code, bad = alert_thresholds.save({"baro_notice_hpa": 5.0, "baro_strong_hpa": 4.0}, "test", app_dir=self.app)
        self.assertEqual(code, 400)
        hist = alert_thresholds.load(self.app)["history"]
        self.assertTrue(hist)
        code, reset = alert_thresholds.save({}, "test", app_dir=self.app, reset=True)
        self.assertEqual(code, 200)
        self.assertEqual(reset["values"]["fridge_hard_f"], 55.0)

    def test_inhg_roundtrip_no_drift(self):
        shown = alert_thresholds.format_inhg(3.6)
        self.assertEqual(shown, "0.106")
        code, out = alert_thresholds.save({"baro_notice_inhg": shown, "baro_strong_inhg": "0.177"},
                                          "test", app_dir=self.app)
        self.assertEqual(code, 200)
        self.assertEqual(alert_thresholds.format_inhg(out["values"]["baro_notice_hpa"]), "0.106")
        self.assertEqual(alert_thresholds.format_inhg(out["values"]["baro_strong_hpa"]), "0.177")

    def test_malformed_falls_back(self):
        path = alert_thresholds.thresholds_path(self.app)
        with open(path, "w") as fh:
            fh.write("{not json")
        v = alert_thresholds.effective(self.app)
        self.assertEqual(v["fridge_hard_f"], 55.0)


class BaroTests(unittest.TestCase):
    def setUp(self):
        self.td, self.home, self.app = _home_tree()
        self.sent = []

    def sender(self, title, text, prio, dry):
        self.sent.append((title, text, prio, dry))
        return True, "fake"

    def _series(self, drops, start=None):
        start = start or datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        rows = []
        p = 1013.0
        rows.append((start - timedelta(hours=3), p, "outside"))
        t = start
        for d in drops:
            rows.append((t, p - d, "outside"))
            t += timedelta(minutes=10)
        return rows

    def test_notice_once_then_rearm(self):
        now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
        series = [
            (now - timedelta(hours=3), 1013.0, "outside"),
            (now, 1013.0 - 3.7, "outside"),
        ]
        r = baro_alert.check(now=now, home=self.home, app_dir=self.app, sender=self.sender,
                             series=series, underway_fn=lambda: False,
                             thresholds=alert_thresholds.defaults())
        self.assertEqual(r["fired"], "notice")
        self.assertEqual(self.sent[0][2], 0)
        r2 = baro_alert.check(now=now + timedelta(minutes=10), home=self.home, app_dir=self.app,
                              sender=self.sender, series=series, underway_fn=lambda: False,
                              thresholds=alert_thresholds.defaults())
        self.assertIsNone(r2["fired"])
        # Recover above re-arm (drop <= 3.1), then fall again.
        series2 = [
            (now + timedelta(hours=1) - timedelta(hours=3), 1013.0, "outside"),
            (now + timedelta(hours=1), 1013.0 - 3.0, "outside"),
        ]
        baro_alert.check(now=now + timedelta(hours=1), home=self.home, app_dir=self.app,
                         sender=self.sender, series=series2, underway_fn=lambda: False,
                         thresholds=alert_thresholds.defaults())
        series3 = [
            (now + timedelta(hours=2) - timedelta(hours=3), 1013.0, "outside"),
            (now + timedelta(hours=2), 1013.0 - 3.7, "outside"),
        ]
        r3 = baro_alert.check(now=now + timedelta(hours=2), home=self.home, app_dir=self.app,
                              sender=self.sender, series=series3, underway_fn=lambda: False,
                              thresholds=alert_thresholds.defaults())
        self.assertEqual(r3["fired"], "notice")

    def test_strong_only_when_both(self):
        now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
        series = [
            (now - timedelta(hours=3), 1013.0, "outside"),
            (now, 1013.0 - 6.2, "outside"),
        ]
        r = baro_alert.check(now=now, home=self.home, app_dir=self.app, sender=self.sender,
                             series=series, underway_fn=lambda: False,
                             thresholds=alert_thresholds.defaults())
        self.assertEqual(r["fired"], "strong")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][2], 1)

    def test_underway_quiet_and_log_only(self):
        now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
        series = [
            (now - timedelta(hours=3), 1013.0, "outside"),
            (now, 1013.0 - 4.0, "outside"),
        ]
        r = baro_alert.check(now=now, home=self.home, app_dir=self.app, sender=self.sender,
                             series=series, underway_fn=lambda: True,
                             thresholds=alert_thresholds.defaults())
        self.assertIsNone(r["fired"])
        self.assertEqual(self.sent, [])
        vals = alert_thresholds.defaults()
        vals["baro_log_only"] = True
        app2 = os.path.join(self.td, "app-logonly")
        os.makedirs(os.path.join(app2, "state"), exist_ok=True)
        r2 = baro_alert.check(now=now + timedelta(hours=4), home=self.home, app_dir=app2,
                              sender=self.sender, series=[
                                  (now + timedelta(hours=1), 1013.0, "outside"),
                                  (now + timedelta(hours=4), 1013.0 - 4.0, "outside"),
                              ], underway_fn=lambda: False, thresholds=vals)
        self.assertEqual(r2["fired"], "notice")
        self.assertEqual(self.sent, [])

    def test_stale_and_mixed_sensor_ignored(self):
        now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
        stale = [
            (now - timedelta(hours=3), 1013.0, "outside"),
            (now - timedelta(minutes=20), 1008.0, "outside"),
        ]
        r = baro_alert.drop_3h(stale, now=now)
        self.assertFalse(r["ok"])
        mixed = [
            (now - timedelta(hours=3), 1013.0, "inside"),
            (now, 1008.0, "outside"),
        ]
        r2 = baro_alert.drop_3h(mixed, now=now)
        self.assertFalse(r2["ok"])

    def test_replay_counts_synthetic(self):
        start = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
        rows = []
        for i in range(40):
            t = start + timedelta(minutes=10 * i)
            # flat, then a 4 hPa fall lasting a few samples
            h = 1012.0 if i < 20 else 1008.0
            rows.append((t, h, "outside"))
        out = baro_alert.replay(rows, notice_hpa=3.6, strong_hpa=6.0)
        self.assertEqual(out["notice_episodes"], 1)
        self.assertEqual(out["strong_episodes"], 0)

    def test_disabled(self):
        now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
        vals = alert_thresholds.defaults()
        vals["baro_enabled"] = False
        r = baro_alert.check(now=now, home=self.home, app_dir=self.app, sender=self.sender,
                             series=[(now, 1000.0, "outside")], underway_fn=lambda: False,
                             thresholds=vals)
        self.assertEqual(r["reason"], "disabled")
        self.assertEqual(self.sent, [])


class LogbookTests(unittest.TestCase):
    def setUp(self):
        self.td, self.home, self.app = _home_tree()
        day = "2026-06-01"
        with open(os.path.join(self.home, "wx", day + ".csv"), "w") as fh:
            fh.write("time_utc,tw_speed,tw_dir,tw_source,aw_speed,aw_angle,heading_true,sog,cog_true,pressure,lat,lon\n")
            fh.write("2026-06-01T14:00:00Z,5.0,1.2,instrument,5,0,1,0.1,1,101325,12.0,120.046877387\n")
        with open(os.path.join(self.home, "helm-log", day + ".csv"), "w") as fh:
            fh.write("utc,depth_bk_ft,lat,lon,pos_src\n")
            fh.write("2026-06-01T14:00:00Z,8.4,12.0,120.046877387,N2K-can0.3\n")
        with open(os.path.join(self.home, "engine", "raw", day + "-engine-temps.csv"), "w") as fh:
            fh.write("# physical hours\n")
            fh.write("time_utc,port_hours,stbd_hours\n")
            fh.write("2026-06-01T13:50:00Z,100.1,90.2\n")
        with open(os.path.join(self.home, "power", day + ".csv"), "w") as fh:
            fh.write("time_utc,soc_pct,fuel_pct\n")
            fh.write("2026-06-01T14:00:00Z,44.0,80.0\n")
        with open(os.path.join(self.home, "water", day + ".csv"), "w") as fh:
            fh.write("time_utc,level_ratio,gallons,instance,lat,lon,sog_kn\n")
            fh.write("2026-06-01T14:00:00Z,0.50,70.0,129,12.0,120.046877387,0\n")

    def test_add_missing_does_not_block(self):
        code, out = logbook_ext.add_entry("Added 10 gal water from jerry cans",
                                          when="2026-06-01T14:00:00Z",
                                          home=self.home, app_dir=self.app)
        self.assertEqual(code, 200)
        st = out["entry"]["stamp"]
        self.assertEqual(st["depth"]["value"], 8.4)
        self.assertEqual(st["depth"]["note"], "below keel")
        self.assertEqual(st["port_engine_hours"]["label"], "Port engine")
        self.assertEqual(st["starboard_engine_hours"]["label"], "Starboard engine")
        self.assertAlmostEqual(st["wind"]["value"], 9.7, places=1)
        self.assertIsNotNone(st["barometer"])
        # generator missing stays missing
        self.assertIsNone(st["generator_hours"])

    def test_edit_delete(self):
        code, out = logbook_ext.add_entry("first", when="2026-06-01T14:00:00Z",
                                          home=self.home, app_dir=self.app)
        eid = out["entry"]["id"]
        code, out = logbook_ext.edit_entry(eid, note="second", app_dir=self.app, home=self.home)
        self.assertEqual(out["entry"]["note"], "second")
        code, out = logbook_ext.delete_entry(eid, app_dir=self.app)
        self.assertEqual(code, 200)
        self.assertEqual(logbook_ext.list_entries(self.app), [])

    def test_empty_note_rejected(self):
        code, out = logbook_ext.add_entry("  ", home=self.home, app_dir=self.app)
        self.assertEqual(code, 400)

    def test_passage_checks_filter_preheat(self):
        events = os.path.join(self.home, "arrival-watch", "events.jsonl")
        with open(events, "w") as fh:
            fh.write(json.dumps({"payload": {"event": "arrived", "event_id": "arrived-1",
                                             "time_utc": "2026-06-01T16:00:00Z",
                                             "leg": {"start_utc": "2026-06-01T14:00:00Z"}}}) + "\n")
            fh.write(json.dumps({"payload": {"event": "arrived", "event_id": "arrived-1",
                                             "time_utc": "2026-06-01T16:00:00Z",
                                             "leg": {"start_utc": "2026-06-01T14:00:00Z"}}}) + "\n")
        with open(os.path.join(self.home, "alarms", "events-2026-06-01.csv"), "w") as fh:
            fh.write("time_utc,path,physical,state,message,source\n")
            fh.write("2026-06-01T14:05:00Z,notifications.propulsion.port.preheatIndicator,stbd,alarm,Port Preheat Indicator,x\n")
            fh.write("2026-06-01T14:05:02Z,notifications.propulsion.port.preheatIndicator,stbd,normal,Port Preheat Indicator is Normal,x\n")
            fh.write("2026-06-01T15:00:00Z,notifications.propulsion.starboard.overTemperature,port,alarm,Starboard Over Temperature,x\n")
            fh.write("2026-06-01T15:00:04Z,notifications.propulsion.starboard.overTemperature,port,normal,cleared,x\n")
        checks = logbook_ext.suggested_checks(home=self.home, app_dir=self.app)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["engine"], "Port engine")
        self.assertIn("Over Temperature", checks[0]["message"])
        code, kept = logbook_ext.keep_check(checks[0]["id"], home=self.home, app_dir=self.app)
        self.assertEqual(code, 200)
        self.assertEqual(logbook_ext.suggested_checks(home=self.home, app_dir=self.app), [])
        self.assertTrue(logbook_ext.list_entries(self.app))


class HttpAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import subprocess
        cls.home = tempfile.mkdtemp(prefix="boat-http-home-")
        env = os.environ.copy()
        env["HOME"] = cls.home
        env["BOAT_APP_PORT"] = "18088"
        env["BOAT_TEST_GUARD"] = "1"
        cls.proc = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "server.py")],
            cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 12
        while time.time() < deadline:
            try:
                urllib.request.urlopen("http://127.0.0.1:18088/healthz", timeout=1).read()
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("test server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except Exception:
            cls.proc.kill()

    def _get(self, path, headers=None):
        req = urllib.request.Request("http://127.0.0.1:18088" + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_guest_and_funnel_forbidden(self):
        code, _ = self._get("/api/alert-thresholds")
        self.assertEqual(code, 403)
        code, _ = self._get("/api/logbook")
        self.assertEqual(code, 403)
        code, _ = self._get("/api/alert-thresholds", {"Tailscale-Funnel-Request": "1"})
        self.assertEqual(code, 403)
        code, _ = self._get("/api/logbook", {"Tailscale-Funnel-Request": "1"})
        self.assertEqual(code, 403)


if __name__ == "__main__":
    unittest.main()
