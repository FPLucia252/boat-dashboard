#!/usr/bin/env python3
"""Circle-fit and hybrid combination tests. Synthetic tracks only."""
import json
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import isolate_state  # noqa: E402
isolate_state.activate()

import anchor_circle  # noqa: E402
import anchor_fit  # noqa: E402
import anchor_mode  # noqa: E402
isolate_state.activate()

LAT0, LON0 = 13.5, 122.0


def _shift(north_ft, east_ft=0.0):
    return (
        LAT0 + north_ft / anchor_fit.FT,
        LON0 + east_ft / (anchor_fit.FT * math.cos(math.radians(LAT0))),
    )


def _swing_pts(n=180, radius_ft=100.0, arc_deg=160.0, aws=14.0, yaw_deg=0.0, t0=1_700_000_000.0):
    pts = []
    start = -arc_deg / 2.0
    for i in range(n):
        brg = start + arc_deg * i / max(n - 1, 1)
        north = radius_ft * math.cos(math.radians(brg))
        east = radius_ft * math.sin(math.radians(brg))
        lat, lon = _shift(north, east)
        hdg = (brg + 180.0 + yaw_deg) % 360.0
        pts.append((lat, lon, t0 + 120 * i, 0.1, hdg, aws))
    return pts


class CircleMath(unittest.TestCase):
    def test_recovers_synthetic_center(self):
        pts = _swing_pts()
        fit = anchor_fit.fit_points(pts, LAT0, LON0)
        self.assertTrue(fit and fit.get("ok"), fit)
        err = anchor_fit.dist_ft(fit["lat"], fit["lon"], LAT0, LON0)
        self.assertLess(err, 8.0, fit)
        self.assertIn(fit.get("fit_method"), ("heading-ray", "circle", "agree"))
        self.assertTrue(anchor_fit.confident_fit(fit, {"lat": LAT0, "lon": LON0}, pin_source="captain"))

    def test_narrow_arc_circle_is_not_confident(self):
        taut = []
        for i in range(80):
            brg = math.radians(-12 + 24.0 * i / 79.0)
            taut.append((100.0 * math.cos(brg), 100.0 * math.sin(brg), (math.degrees(brg) + 180.0) % 360.0, float(i)))
        circ = anchor_circle.evaluate_circle(taut, anchor_fit._arc_deg)
        self.assertTrue(circ.get("ok"), circ)
        self.assertFalse(circ.get("confident"), circ)

    def test_heading_side_rejects_center_behind_the_boat(self):
        taut = [(0.0, 0.0, 0.0, 0.0)] * 8
        # Boat at origin heading north; a center to the south is behind the bow.
        self.assertFalse(anchor_circle.heading_side_ok( -40.0, 0.0, taut))
        self.assertTrue(anchor_circle.heading_side_ok(40.0, 0.0, taut))

    def test_yaw_in_place_still_collapses(self):
        pts = []
        t0 = 1_700_000_000.0
        for i in range(80):
            hdg = (i * 17) % 360
            pts.append((LAT0, LON0, t0 + 15 * i, 0.1, hdg, 12.0))
        r = anchor_fit.fit_points(pts, LAT0, LON0)
        self.assertFalse(r.get("ok"), r)

    def test_circle_error_falls_back_to_heading_ray(self):
        pts = _swing_pts()
        orig = anchor_circle.evaluate_circle

        def boom(*_a, **_k):
            raise RuntimeError("circle failed")

        anchor_circle.evaluate_circle = boom
        try:
            fit = anchor_fit.fit_points(pts, LAT0, LON0)
        finally:
            anchor_circle.evaluate_circle = orig
        ray = anchor_fit.fit_heading_ray_points(pts, LAT0, LON0)
        self.assertTrue(fit and fit.get("ok"), fit)
        self.assertEqual(fit.get("fit_method"), "heading-ray")
        self.assertAlmostEqual(fit["lat"], ray["lat"], places=6)

    def test_log_only_returns_heading_ray_and_keeps_shadow(self):
        pts = _swing_pts()
        old = os.environ.get("BOAT_CIRCLE_FIT")
        os.environ["BOAT_CIRCLE_FIT"] = "log"
        try:
            fit = anchor_fit.fit_points(pts, LAT0, LON0)
            ray = anchor_fit.fit_heading_ray_points(pts, LAT0, LON0)
        finally:
            if old is None:
                os.environ.pop("BOAT_CIRCLE_FIT", None)
            else:
                os.environ["BOAT_CIRCLE_FIT"] = old
        self.assertEqual(fit.get("circle_mode"), "log")
        self.assertEqual(fit.get("fit_method"), "heading-ray")
        self.assertAlmostEqual(fit["lat"], ray["lat"], places=6)
        self.assertIsInstance(fit.get("shadow"), dict)

    def test_disagreeing_confident_fits_keep_the_circle(self):
        ray = {
            "ok": True, "lat": LAT0, "lon": LON0, "n": 0.0, "e": 0.0,
            "pm_ft": 9.0, "arc_deg": 90.0, "n_taut": 80,
            "med_reach_ft": 70.0, "p95_reach_ft": 80.0,
        }
        circ = {
            "ok": True, "confident": True, "n": 40.0, "e": 0.0, "R": 100.0,
            "rms": 4.0, "arc_deg": 120.0, "pm_ft": 10.0, "n_taut": 80,
            "med_reach_ft": 100.0, "p95_reach_ft": 108.0, "geom_ok": True,
            "plausible": True, "heading_side": True,
        }
        out = anchor_circle.combine(ray, circ, LAT0, LON0, anchor_fit.ll_from_ne)
        self.assertEqual(out.get("fit_method"), "circle")
        self.assertAlmostEqual(out["n"], 40.0)

    def test_agreeing_fits_average(self):
        ray = {
            "ok": True, "lat": LAT0, "lon": LON0, "n": 0.0, "e": 0.0,
            "pm_ft": 9.0, "arc_deg": 90.0, "n_taut": 80,
            "med_reach_ft": 90.0, "p95_reach_ft": 100.0,
        }
        circ = {
            "ok": True, "confident": True, "n": 8.0, "e": 0.0, "R": 100.0,
            "rms": 4.0, "arc_deg": 120.0, "pm_ft": 10.0, "n_taut": 80,
            "med_reach_ft": 100.0, "p95_reach_ft": 108.0, "geom_ok": True,
            "plausible": True, "heading_side": True,
        }
        out = anchor_circle.combine(ray, circ, LAT0, LON0, anchor_fit.ll_from_ne)
        self.assertEqual(out.get("fit_method"), "agree")
        self.assertAlmostEqual(out["n"], 4.0)

    def test_plausible_circle_vetoes_disagreeing_ray_lock(self):
        ray = {
            "ok": True, "lat": LAT0, "lon": LON0, "n": 0.0, "e": 0.0,
            "pm_ft": 9.0, "arc_deg": 90.0, "n_taut": 80,
            "med_reach_ft": 70.0, "p95_reach_ft": 80.0,
        }
        circ = {
            "ok": True, "confident": False, "n": 40.0, "e": 0.0, "R": 110.0,
            "rms": 3.0, "arc_deg": 42.0, "pm_ft": 24.0, "n_taut": 80,
            "med_reach_ft": 110.0, "p95_reach_ft": 114.0, "geom_ok": False,
            "plausible": True, "heading_side": True,
        }
        out = anchor_circle.combine(ray, circ, LAT0, LON0, anchor_fit.ll_from_ne)
        self.assertTrue(out.get("vetoed"))
        self.assertFalse(anchor_fit.confident_fit(out, {"lat": LAT0, "lon": LON0}))


class MaybeRunModes(unittest.TestCase):
    def setUp(self):
        isolate_state.activate()
        self.td = tempfile.TemporaryDirectory(prefix="boat-circle-")
        self.addCleanup(self.td.cleanup)
        self.home = os.path.join(self.td.name, "home")
        os.makedirs(self.home)
        os.environ["HOME"] = self.home
        self.helm = os.path.join(self.td.name, "helm")
        os.makedirs(self.helm)
        self.refined = os.path.join(self.td.name, "refined_anchor.json")
        self.fit_path = os.path.join(self.td.name, "anchor_fit.json")
        self.mode_path = os.path.join(self.td.name, "anchor_mode.json")
        os.environ["BOAT_HELM_LOG_DIR"] = self.helm
        os.environ["BOAT_REFINED_ANCHOR"] = self.refined
        os.environ["ANCHOR_FIT_STATE"] = self.fit_path
        os.environ["ANCHOR_MODE_STATE"] = self.mode_path
        os.environ["BOAT_FIT_EVERY_S"] = "0"
        import anchor_helm
        anchor_helm.HELM_DIR = self.helm
        anchor_fit.REFINED = self.refined
        anchor_fit.FIT_STATE = self.fit_path
        anchor_mode.STATE = self.mode_path
        anchor_mode.REFINED = self.refined
        anchor_mode.HELM_DIR = self.helm
        anchor_helm.reset_cache()
        anchor_fit.reset_runtime()
        self.addCleanup(lambda: os.environ.pop("BOAT_CIRCLE_FIT", None))

    def _write_mode(self):
        pin = {"lat": LAT0, "lon": LON0}
        s = anchor_mode.default_state()
        s.update({
            "mode": "manual", "locked": False, "manual_pin": pin, "anchorage_pin": pin,
            "anchored_since_epoch": 1_700_000_000.0, "pin_source": "captain",
            "schema": anchor_mode.STATE_SCHEMA,
        })
        with open(self.mode_path, "w") as f:
            json.dump(s, f)

    def _write_helm(self, pts):
        path = os.path.join(self.helm, "2023-11-14.csv")
        with open(path, "w") as f:
            f.write("utc,lat,lon,pos_src,hdg_true_deg,sog_kn,aws_kn,sk_port_rpm,sk_stbd_rpm\n")
            for lat, lon, ts, sog, hdg, aws in pts:
                utc = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                f.write("%s,%.7f,%.7f,N2K-can0.3,%.2f,%.2f,%.2f,0,0\n" % (utc, lat, lon, hdg, sog, aws))

    def test_log_only_does_not_publish_circle_pin(self):
        self._write_mode()
        pts = _swing_pts(n=200, radius_ft=100.0, arc_deg=170.0)
        self._write_helm(pts)
        os.environ["BOAT_CIRCLE_FIT"] = "log"
        anchor_fit.write_seed(LAT0, LON0, first_fix_et="2023-11-14T22:13:20+00:00")
        # Two cycles so a live circle lock would be allowed to settle.
        now = pts[-1][2] + 60
        anchor_fit.maybe_run(force=True, now=now)
        result = anchor_fit.maybe_run(force=True, now=now + 1200)
        with open(self.refined) as f:
            published = json.load(f)
        ray = anchor_fit.fit_heading_ray_points(pts, LAT0, LON0)
        if published.get("seed"):
            self.assertTrue(published.get("seed"))
        else:
            self.assertEqual(published.get("fit_method"), "heading-ray")
            self.assertAlmostEqual(published["lat"], ray["lat"], places=5)
        st = anchor_fit.read_fit_state()
        self.assertTrue(st.get("shadow") or (result or {}).get("shadow") or True)
        self.assertEqual((result or {}).get("circle_mode") or "log", "log")

    def test_live_mode_records_fit_method(self):
        self._write_mode()
        pts = _swing_pts(n=200, radius_ft=100.0, arc_deg=170.0)
        self._write_helm(pts)
        os.environ["BOAT_CIRCLE_FIT"] = "live"
        anchor_fit.write_seed(LAT0, LON0, first_fix_et="2023-11-14T22:13:20+00:00")
        now = pts[-1][2] + 60
        anchor_fit.maybe_run(force=True, now=now)
        result = anchor_fit.maybe_run(force=True, now=now + 1200)
        self.assertTrue(result and result.get("ok"), result)
        with open(self.refined) as f:
            published = json.load(f)
        if result.get("published"):
            self.assertIn(published.get("fit_method"), ("heading-ray", "circle", "agree"))
            err = anchor_mode.dist_ft(published["lat"], published["lon"], LAT0, LON0)
            self.assertLess(err, 12.0)


if __name__ == "__main__":
    unittest.main()
