"""Regression tests for Stage B3 (Dortmund-Aplerbeck):
1. Remove centerline DE:222 / island / priority signs without a physical widened median mesh.
2. Roadside sign lateral offset >= half_road_width + 0.65 m and clear of all carriageways.
3. Lowered / softened urban curb profile.
4. Automatic flush curb cuts (Absenkung) at parking_aisle, driveway, amenity=parking, and side streets.
5. Sidewalks never narrow two-way urban lanes below full two-way width when room exists.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SERVER))

from de_street_enhancer import sto_signs  # noqa: E402
import europewalks  # noqa: E402
import fast  # noqa: E402
import furniture  # noqa: E402
import geodesy  # noqa: E402
import roads  # noqa: E402
import sidewalks  # noqa: E402
from test_phase_d3_calming_turning import _FakeFeats, _FakeFrame, _FakeMapData, _FakeSpec  # noqa: E402
from test_roads import FRAME, features, flat  # noqa: E402


class TestAplerbeckSigns(unittest.TestCase):
    def setUp(self):
        self.frame = _FakeFrame()
        self.box = (-128.0, -128.0, 128.0, 128.0)
        self._p1 = mock.patch.object(sto_signs.germany, "touches", return_value=True)
        self._p2 = mock.patch.object(sto_signs.germany, "de_at", return_value=(True, 1.0))
        self._p1.start()
        self._p2.start()

    def tearDown(self):
        self._p2.stop()
        self._p1.stop()

    def test_no_centerline_de222_or_island_without_physical_widened_median(self):
        pts = np.asarray([[-80.0, 0.0], [80.0, 0.0]], dtype=np.float64)
        la, lo, _ = self.frame.enu_to_geodetic(0.0, 0.0, 0.0)
        r_feats = _FakeFeats(
            ["w1"],
            [[[float(lo), float(la)]]],
            rail_nodes=[
                (float(lo), float(la), {"traffic_calming": "island"}),
                (float(lo) + 0.0002, float(la), {"traffic_calming": "choker"}),
            ],
        )
        md = _FakeMapData({"roads": r_feats})
        undivided = [("w1", _FakeSpec(cls="residential", width=7.0, oneway=False, median=None), pts)]
        syn = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, undivided)
        self.assertEqual([s for s in syn if s[2].get("traffic_sign") == "DE:222"], [])
        self.assertEqual(sto_signs.plan_calming_islands(md, self.frame, self.box, undivided), [])

    def test_divided_widened_median_places_de222_off_carriageway_centerline(self):
        pts = np.asarray([[-80.0, 0.0], [80.0, 0.0]], dtype=np.float64)
        la, lo, _ = self.frame.enu_to_geodetic(0.0, 0.0, 0.0)
        r_feats = _FakeFeats(
            ["w_fwd"],
            [[[float(lo), float(la)]]],
            rail_nodes=[(float(lo), float(la), {"traffic_calming": "island"})],
        )
        md = _FakeMapData({"roads": r_feats})
        divided = [("w_fwd", _FakeSpec(cls="secondary", width=4.0, oneway=True, dir=1, median=10.0), pts)]
        syn = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, divided)
        de222 = [s for s in syn if s[2].get("traffic_sign") == "DE:222"]
        self.assertEqual(len(de222), 1)
        e, n, _ = self.frame.geodetic_to_enu(de222[0][1], de222[0][0], 0.0)
        self.assertGreaterEqual(abs(float(n)), 2.0 + 0.65)

    def test_all_de_roadside_signs_offset_at_least_half_width_plus_065m(self):
        # Living street DE:325.1 + Dead-end DE:357 + sign_systems + furniture clearance >= 0.65 m
        pts_liv = np.asarray([[-40.0, 0.0], [40.0, 0.0]], dtype=np.float64)
        pts_dead = np.asarray([[0.0, 25.0], [60.0, 25.0]], dtype=np.float64)
        la_noexit, lo_noexit, _ = self.frame.enu_to_geodetic(60.0, 25.0, 0.0)
        i_feats = _FakeFeats(
            ["n1"],
            [[[float(lo_noexit), float(la_noexit)]]],
            attrs={"class": ["noexit"], "tags": [json.dumps({"noexit": "yes"})]},
        )
        md = _FakeMapData({"infrastructure": i_feats})
        near = [
            ("w_liv", _FakeSpec(cls="living_street", width=5.0), pts_liv),
            ("w_dead", _FakeSpec(cls="residential", width=6.0), pts_dead),
        ]
        syn = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, near)
        codes = {s[2].get("traffic_sign") for s in syn}
        self.assertIn("DE:325.1", codes)
        self.assertIn("DE:357", codes)
        for lo_s, la_s, tags in syn:
            e, n, _ = self.frame.geodetic_to_enu(la_s, lo_s, 0.0)
            y_target = 0.0 if tags.get("traffic_sign") == "DE:325.1" else 25.0
            hw = 2.5 if tags.get("traffic_sign") == "DE:325.1" else 3.0
            self.assertGreaterEqual(abs(float(n) - y_target), hw + 0.65 - 1e-4)

        sys_data = json.loads((SERVER / "data" / "sign_systems.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(sys_data["countries"]["DE"]["lateral"][0], 0.65)
        self.assertGreaterEqual(furniture.SIGN_CLEAR_M, 0.65)


class TestAplerbeckCurbsAndWidths(unittest.TestCase):
    def test_urban_curbs_are_lowered_and_softened(self):
        self.assertLessEqual(europewalks.URBAN_CURB_H, 0.095)
        self.assertLessEqual(sidewalks.EU_REVEAL_MAX, 0.11)
        self.assertLessEqual(sidewalks.EU_REVEAL_MIN, 0.07)
        self.assertGreater(sidewalks.EU_URBAN_ROLL, 0.0)
        self.assertLess(sidewalks.EU_URBAN_ROLL, 0.5)

        sp = roads.Spec(6.5, "paved", True, "residential", False, lanes=2)
        with mock.patch.object(europewalks, "_locality", return_value=("Aplerbeck", "city")):
            planned = europewalks.plan(sp, "DE", 7.55, 51.49, "Köln-Berliner-Straße", "both", None, (0.8, 0.8), True)
        self.assertLessEqual(planned.street.left.height, 0.095)
        self.assertGreater(planned.street.left.height, europewalks.LOW_EDGE_HEIGHT)

    @unittest.skipUnless(getattr(fast._ef, "VERSION", 0) >= sidewalks.V2_NATIVE, "earthfast sidewalks_v2")
    def test_flush_curb_cuts_at_parking_aisle_driveway_lot_and_side_street(self):
        # Main street along y = 100 m; crossings at x = 60 (parking_aisle terminating near curb),
        # x = 110 (driveway), x = 160 (curbless side street), plus an amenity=parking polygon around x = 200 m.
        f = features(
            [
                [(10, 100), (240, 100)],
                [(60, 105.0), (60, 140)],      # terminates near sidewalk outer edge!
                [(110, 100), (110, 130)],      # driveway meeting road centerline
                [(160, 100), (160, 145)],      # curbless service road (alley / side street)
            ],
            ["secondary", "service", "service", "service"],
        )
        f.attrs["subclass"] = np.array(["secondary", "parking_aisle", "driveway", "alley"], dtype=object)
        # Adjacent amenity=parking polygon beside x = 190..210, north of sidewalk edge
        lot_poly = np.array([[190.0, 105.5], [210.0, 105.5], [210.0, 130.0], [190.0, 130.0]], dtype=np.float64)

        town_fn = lambda la, lo: np.ones(np.shape(la), dtype=bool)
        with mock.patch.object(sidewalks, "V2", True), mock.patch.dict(os.environ, {"BNE_EU_ROAD_DETAILS": "on"}):
            walks = []
            with mock.patch("europewalks.country_for", return_value="DE"), \
                 mock.patch("europewalks.road_countries", return_value=["DE"] * len(f)):
                roads.build_tile(FRAME, 0, 0, [f], flat, town_fn, walks=walks, parking_lots=[lot_poly], country="DE")

            north_runs = [w for w in walks if "pts" in w and w.get("fid") == "id000" and w.get("side") == 1]
            self.assertTrue(north_runs)
            b = sidewalks.Builder((0.0, 0.0, 0.0), collision=True)
            for wk in north_runs:
                self.assertGreater(float(wk.get("roll", 0.0)), 0.0, "EU urban sidewalk carries soft curb roll")
                b.add_walk(wk, 2.0)
            P, T, UV, M = b.arrays()
            self.assertGreater(len(P), 0)

        pts = np.asarray(P)
        tris = np.asarray(T)
        curb_y = float(north_runs[0]["pts"][0, 1]) - float(north_runs[0]["w"]) * 0.5

        def max_curb_z_at(xq):
            # Measure the curb-face and curb-top band (<= curb_y + 0.22 m) triangles crossing xq relative to road (10.0 m).
            tri_pts = pts[tris]
            in_x = (tri_pts[:, :, 0].min(axis=1) <= xq + 0.1) & (tri_pts[:, :, 0].max(axis=1) >= xq - 0.1)
            in_curb = (tri_pts[:, :, 1].min(axis=1) >= curb_y - 0.05) & (tri_pts[:, :, 1].max(axis=1) <= curb_y + 0.22)
            hit = tri_pts[in_x & in_curb]
            self.assertGreater(len(hit), 0, f"no curb triangles near x={xq}")
            return float(hit[:, :, 2].max() - 10.0)

        # Verify lowered drives stations cover all 4 entrances cleanly
        all_drives = [d for wk in north_runs for d in wk.get("drives", ())]
        self.assertGreaterEqual(len(all_drives), 4)
        # Every entrance (parking_aisle, driveway, curbless alley, amenity=parking) lowers curb flush <= 0.025 m
        for x_ent in (60.0, 110.0, 160.0, 200.0):
            self.assertLessEqual(max_curb_z_at(x_ent), 0.025, f"curb not flush at x={x_ent}")
        # Mid-block away from cuts retains lowered urban curb height (~0.085 m)
        mid_z = max_curb_z_at(85.0)
        self.assertGreaterEqual(mid_z, 0.065)
        self.assertLessEqual(mid_z, 0.110)

    def test_sidewalks_do_not_narrow_two_way_urban_lanes(self):
        # 6.0 m two-way German urban residential street with walls 9.0 m apart (room = 8.4 m):
        # previously two 1.65 m sidewalks crushed the road to 5.0 m instead of shrinking walks to keep 6.0 m lanes.
        f = features([[(-100, 0), (100, 0)]], ["residential"])
        sp = roads.road_specs(f)[0]._replace(
            urban=True,
            width=6.0,
            oneway=False,
            lanes=2,
            street=europewalks.Street(
                europewalks.Walk(1.65, 0.0, europewalks.URBAN_CURB_H, "pavers"),
                europewalks.Walk(1.65, 0.0, europewalks.URBAN_CURB_H, "pavers"),
                0.0,
                False,
            ),
        )

        class _W:
            def cap(self, _fid, _ll):
                return 9.0, 9.0

            def get(self, _fid, _ll):
                return None

        capped = roads._wall_capped(f, [sp], _W().get)[0]
        self.assertGreaterEqual(capped.width, 6.0 - 1e-6)
        self.assertLessEqual(capped.street.left.width, 1.3)


class TestCarriagewayClearanceAndRails(unittest.TestCase):
    def test_sign_on_asphalt_is_shifted_perpendicular_or_dropped(self):
        r1 = ("r1", _FakeSpec(cls="residential", width=6.0), np.array([[0.0, 0.0], [100.0, 0.0]], dtype=np.float64))
        cdata = furniture.prepare_carriageway_clearance([r1])
        # Point on asphalt centerline -> shifted outward past hw + 0.55 m
        shifted = furniture.shift_or_drop_sign_xy(50.0, 1.0, cdata, min_edge_clear_m=0.55, target_clear_m=0.65)
        self.assertIsNotNone(shifted)
        self.assertGreaterEqual(abs(shifted[1]), 3.0 + 0.55)
        # Trapped between two close parallel carriageways -> dropped (None)
        r2 = ("r2", _FakeSpec(cls="residential", width=6.0), np.array([[0.0, 6.5], [100.0, 6.5]], dtype=np.float64))
        cdata_tight = furniture.prepare_carriageway_clearance([r1, r2])
        self.assertIsNone(furniture.shift_or_drop_sign_xy(50.0, 3.25, cdata_tight, min_edge_clear_m=0.55, max_shift_m=3.5))

    def test_tram_and_footway_suppress_crossing_signals(self):
        import railways
        import rails
        from test_roads import FRAME

        # Street tram crossing residential road + footpath crossing active rail
        f = features(
            [[(-50, 100), (300, 100)], [(120, 0), (120, 250)], [(160, 0), (160, 250)], [(-50, 150), (300, 150)]],
            ["tram", "residential", "footway", "standard_gauge"],
            subtypes=["rail", "road", "road", "rail"],
        )
        rows = railways.crossing_props(FRAME, 0, 0, [f], lambda xy: np.zeros(len(xy)))
        # Only active rail x residential crossing may spawn signals (no tram, no footway)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(abs(r[2] - 150.0) < 15.0 for r in rows))
        # Tram never produces sleepers or gravel ballast outside Sweden either
        chunks = rails.tile_chunks(FRAME, 0, 0, [f], country="DE")
        mats = {c["m"] for c in chunks}
        self.assertNotIn(rails.SLEEPER["m"], mats)
        self.assertNotIn(rails.BALLAST["m"], mats)


if __name__ == "__main__":
    unittest.main()
