#!/usr/bin/env python3
"""Regression: every GPS-antenna -> bow-roller conversion must agree with anchor_fit.roller_ne.

The antenna is 1 ft aft and 5 ft to PORT of the bow roller, so the roller is 1 ft forward
and 5 ft to STARBOARD of the antenna. Starboard is 90 deg clockwise from the heading:
north -sin(hdg), east +cos(hdg). Run with a temp HOME.
"""
import csv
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

import anchor_fit  # noqa: E402
import anchor_alarm  # noqa: E402
import anchor_ext  # noqa: E402
import server  # noqa: E402
isolate_state.activate()

LAT0, LON0 = 12.015, 120.005250267
FT = anchor_fit.FT
HEADINGS = [0, 37, 90, 117, 180, 225, 270, 333]


def fit_roller(lat, lon, hdg):
    return anchor_fit.roller_ne(lat, lon, hdg, LAT0, LON0)


def boat_at(hdg, north_ft=40.0, east_ft=-25.0):
    return LAT0 + north_ft / FT, LON0 + east_ft / (FT * math.cos(math.radians(LAT0)))


class OffsetAgreesWithFitter(unittest.TestCase):
    def test_starboard_is_clockwise_of_heading(self):
        # heading north: roller must be 1 ft north and 5 ft east of the antenna
        rn, re = fit_roller(LAT0, LON0, 0.0)
        self.assertAlmostEqual(rn, 1.0, places=6)
        self.assertAlmostEqual(re, 5.0, places=6)
        # heading east: roller must be 5 ft south and 1 ft east
        rn, re = fit_roller(LAT0, LON0, 90.0)
        self.assertAlmostEqual(rn, -5.0, places=6)
        self.assertAlmostEqual(re, 1.0, places=6)

    def test_alarm_roller_and_dist(self):
        for h in HEADINGS:
            lat, lon = boat_at(h)
            r = anchor_alarm.roller_and_dist({"lat": lat, "lon": lon, "hdg": h}, {"lat": LAT0, "lon": LON0})
            fn, fe = fit_roller(lat, lon, h)
            self.assertAlmostEqual(r["n"], fn, places=6, msg="hdg %s" % h)
            self.assertAlmostEqual(r["e"], fe, places=6, msg="hdg %s" % h)

    def test_anchor_ext_roller_and_rne(self):
        for h in HEADINGS:
            lat, lon = boat_at(h)
            n, e = anchor_ext.ne(lat, lon, LAT0, LON0)
            fn, fe = fit_roller(lat, lon, h)
            rn, re = anchor_ext.roller(n, e, h)
            self.assertAlmostEqual(rn, fn, places=6, msg="roller hdg %s" % h)
            self.assertAlmostEqual(re, fe, places=6, msg="roller hdg %s" % h)
            anchor_ext._set_anchor(LAT0, LON0)
            rn, re = anchor_ext._rne(lat, lon, h)
            self.assertAlmostEqual(rn, fn, places=6, msg="_rne hdg %s" % h)
            self.assertAlmostEqual(re, fe, places=6, msg="_rne hdg %s" % h)

    def _alarm_state(self):
        anchor_alarm.write_state(anchor_alarm.default_state())

    def test_alarm_set_here_places_pin_at_fitter_roller(self):
        for h in HEADINGS:
            lat, lon = boat_at(h)
            self._alarm_state()
            anchor_alarm.position = lambda lat=lat, lon=lon, h=h: {"lat": lat, "lon": lon, "hdg": h, "age_s": 1.0, "src": "test"}
            ok, msg = anchor_alarm.command("set-here", {}, "test")
            self.assertTrue(ok, msg)
            a = anchor_alarm.read_state()["anchor"]
            fn, fe = fit_roller(lat, lon, h)
            self.assertAlmostEqual((a["lat"] - lat) * FT, fn - (lat - LAT0) * FT, delta=0.05, msg="hdg %s" % h)
            self.assertAlmostEqual((a["lon"] - lon) * FT * math.cos(math.radians(lat)),
                                   fe - (lon - LON0) * FT * math.cos(math.radians(LAT0)), delta=0.05, msg="hdg %s" % h)

    def test_alarm_set_relative_starts_from_fitter_roller(self):
        dist, brg = 80.0, 300.0
        for h in HEADINGS:
            lat, lon = boat_at(h)
            self._alarm_state()
            anchor_alarm.position = lambda lat=lat, lon=lon, h=h: {"lat": lat, "lon": lon, "hdg": h, "age_s": 1.0, "src": "test"}
            ok, msg = anchor_alarm.command("set-relative", {"dist_ft": dist, "bearing_deg": brg}, "test")
            self.assertTrue(ok, msg)
            a = anchor_alarm.read_state()["anchor"]
            fn, fe = fit_roller(lat, lon, h)
            exp_n = fn + dist * math.cos(math.radians(brg))
            exp_e = fe + dist * math.sin(math.radians(brg))
            got_n = (a["lat"] - LAT0) * FT
            got_e = (a["lon"] - LON0) * FT * math.cos(math.radians(LAT0))
            self.assertAlmostEqual(got_n, exp_n, delta=0.05, msg="hdg %s" % h)
            self.assertAlmostEqual(got_e, exp_e, delta=0.05, msg="hdg %s" % h)


class ServerConversions(unittest.TestCase):
    """server.wind_and_baro (Home anchor distance) and server.anchor_track, fed a temp helm log."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="boat-offset-")
        self.home = self.td.name
        os.makedirs(os.path.join(self.home, "helm-log"))
        os.makedirs(os.path.join(self.home, "aquamap-relay"))
        with open(os.path.join(self.home, "aquamap-relay", "refined_anchor.json"), "w") as f:
            json.dump({"lat": LAT0, "lon": LON0, "updated_iso": datetime.now(timezone.utc).isoformat()}, f)
        self.saved = (server.H, server.REFINED_ANCHOR, dict(server._track_cache))
        server.H = self.home
        server.REFINED_ANCHOR = os.path.join(self.home, "aquamap-relay", "refined_anchor.json")

    def tearDown(self):
        server.H, server.REFINED_ANCHOR, cache = self.saved
        server._track_cache.clear()
        server._track_cache.update(cache)
        self.td.cleanup()

    def _write_helm(self, rows):
        now = datetime.now(timezone.utc)
        path = os.path.join(self.home, "helm-log", now.strftime("%Y-%m-%d") + ".csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["utc", "lat", "lon", "hdg_true_deg", "pos_src", "depth_bk_ft"])
            k = 0
            for i, (lat, lon, h) in enumerate(rows):
                for _ in range(10):   # anchor_track keeps every 10th row
                    t = datetime.fromtimestamp(now.timestamp() - 3000 + i * 60 + k * 0.5, timezone.utc)
                    w.writerow([t.strftime("%Y-%m-%dT%H:%M:%SZ"), "%.8f" % lat, "%.8f" % lon, h, "N2K-can0.3", "10.0"])
                    k += 1
        return now

    def test_home_anchor_distance_uses_fitter_roller(self):
        for h in HEADINGS:
            lat, lon = boat_at(h)
            self._write_helm([(lat, lon, h)])
            out = server.wind_and_baro()
            a = out["anchor"]
            fn, fe = fit_roller(lat, lon, h)
            self.assertEqual(a["point"], "bow roller")
            self.assertAlmostEqual(a["value"], round(math.hypot(fn, fe)), delta=0.51, msg="hdg %s" % h)
            self.assertAlmostEqual(a["bearing_deg"], round((math.degrees(math.atan2(fe, fn)) + 360) % 360), delta=1.01, msg="hdg %s" % h)

    def test_anchor_track_uses_fitter_roller(self):
        rows = [boat_at(h) + (h,) for h in HEADINGS]
        self._write_helm(rows)
        server._track_cache["data"] = None
        server._track_cache["t"] = 0
        pts = server.anchor_track()["points"]
        self.assertEqual(len(pts), len(rows))
        for (lat, lon, h), p in zip(rows, pts):
            fn, fe = fit_roller(lat, lon, h)
            self.assertAlmostEqual(p[0], fn, delta=0.051, msg="hdg %s" % h)
            self.assertAlmostEqual(p[1], fe, delta=0.051, msg="hdg %s" % h)


if __name__ == "__main__":
    unittest.main()
