"""Unit tests for Phase E1: Road Surface Realism, Stop Lines, Turn Arrows & Curb Drains."""
import math
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("BNE_REGIONAL_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"))

import borderfixtures  # noqa: E402
import geodesy  # noqa: E402
import roads  # noqa: E402
from de_street_enhancer import TileDiskCache, placement, sto_signs  # noqa: E402


def setUpModule():
    borderfixtures.require()


# Munich center (DE) so germany.de_at(...) returns True
DE_LAT, DE_LON = 48.137, 11.576


class _FakeLayer:
    def __init__(self, ids=None, cls=None, tags=None, parts=None):
        self.ids = ids or []
        self.attrs = {}
        if cls is not None:
            self.attrs["class"] = cls
        if tags is not None:
            self.attrs["tags"] = tags
        self._parts = parts or []

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        return self._parts[i]


class _FakeMD:
    def __init__(self, layers_by_cell=None, default_layers=None):
        self._layers = layers_by_cell or {}
        self._default = default_layers or {}

    def cell(self, key, layers=(), kind=None):
        return self._layers.get(key, self._default)


class TestSurfaceProfiles(unittest.TestCase):
    def test_rural_gravel_and_dirt_tracks(self):
        for surf, exp_gt in (
            ("gravel", "GRAVEL"),
            ("fine_gravel", "GRAVEL"),
            ("compacted", "GRAVEL"),
            ("dirt", "DIRT"),
            ("earth", "DIRT"),
            ("mud", "MUD"),
            ("sand", "SAND"),
        ):
            kind = roads.surface_kind("track", surf)
            sp = roads.Spec(3.5, kind, False, "track", surf=surf)
            prof = roads.surface_profile(sp)
            self.assertEqual(prof["groundType"], exp_gt, surf)
            self.assertLess(prof["friction"], 0.80, surf)
            self.assertGreater(prof["roughness"], 0.60, surf)

        # unpaved on unclassified -> gravel
        sp_unpaved = roads.Spec(4.5, roads.surface_kind("unclassified", "unpaved"), False, "unclassified", surf="unpaved")
        self.assertEqual(roads.surface_profile(sp_unpaved)["groundType"], "GRAVEL")

    def test_cobblestone_and_paving_stones(self):
        for surf in ("cobblestone", "sett", "unhewn_cobblestone", "paving_stones"):
            kind = roads.surface_kind("residential", surf)
            self.assertEqual(kind, "cobble")
            sp = roads.Spec(6.0, kind, True, "residential", surf=surf)
            prof = roads.surface_profile(sp)
            self.assertEqual(prof["groundType"], "COBBLESTONE")
            self.assertGreater(prof["roughness"], 0.40)

    def test_autobahn_vs_weathered_secondary_asphalt(self):
        sp_auto = roads.Spec(11.0, "paved", False, "motorway", surf="asphalt")
        sp_auto_link = roads.Spec(7.0, "paved", False, "motorway_link", surf="asphalt")
        sp_sec = roads.Spec(6.5, "paved", False, "secondary", surf="asphalt")
        sp_res_bad = roads.Spec(5.5, "paved", True, "residential", surf="asphalt", smoothness="bad")
        sp_sec_good = roads.Spec(6.5, "paved", False, "secondary", surf="asphalt", smoothness="excellent")

        p_auto = roads.surface_profile(sp_auto)
        p_link = roads.surface_profile(sp_auto_link)
        p_sec = roads.surface_profile(sp_sec)
        p_bad = roads.surface_profile(sp_res_bad)
        p_good = roads.surface_profile(sp_sec_good)

        self.assertEqual(p_auto["groundType"], "ASPHALT")
        self.assertEqual(p_link["groundType"], "ASPHALT")
        self.assertEqual(p_good["groundType"], "ASPHALT")
        self.assertEqual(p_sec["groundType"], "ASPHALT_OLD")
        self.assertEqual(p_bad["groundType"], "ASPHALT_OLD")

        self.assertGreater(p_auto["friction"], p_sec["friction"])
        self.assertGreater(p_sec["friction"], p_bad["friction"])
        self.assertLess(p_auto["roughness"], p_sec["roughness"])
        self.assertLess(p_sec["roughness"], p_bad["roughness"])

    def test_build_tile_attaches_surface_metadata(self):
        frame = geodesy.EnuFrame(DE_LAT, DE_LON, 0.0)
        m_lon = 111320.0 * math.cos(math.radians(DE_LAT))
        m_lat = 111320.0
        # Simple two-point road across tile (0, 0)
        pts_lonlat = np.array([
            [DE_LON + 10.0 / m_lon, DE_LAT + 50.0 / m_lat],
            [DE_LON + 150.0 / m_lon, DE_LAT + 50.0 / m_lat],
        ], dtype=np.float64)
        # Create a minimal FeatureSet-like object via roads._road_rules? Instead test look + surface_profile directly
        # and build_tile via test_roads pattern:
        import mapgeom
        feats = mapgeom.Features(
            layer="roads",
            ids=np.array(["r_auto", "r_sec"]),
            kind=np.array([mapgeom.LINE, mapgeom.LINE], np.uint8),
            part_off=np.array([0, 1, 2], np.int64),
            ring_off=np.array([0, 1, 2], np.int64),
            coord_off=np.array([0, 2, 4], np.int64),
            lonlat=np.vstack([pts_lonlat, pts_lonlat + np.array([0.0, 40.0 / m_lat])]).astype(np.float64),
            attrs={
                "class": np.array(["motorway", "secondary"]),
                "subtype": np.array(["road", "road"]),
                "osm_surface": np.array(["asphalt", "asphalt"]),
                "osm_smoothness": np.array(["excellent", "bad"]),
            },
            rules={},
        )
        flat = lambda la, lo: np.zeros_like(np.asarray(la, dtype=np.float64))
        orig = roads.ROADS_IN_GROUND
        try:
            roads.ROADS_IN_GROUND = False
            chunks = roads.build_tile(frame, 0, 0, [feats], flat)
        finally:
            roads.ROADS_IN_GROUND = orig
        asphalt_chunks = [c for c in chunks if c.get("m") == "road_asphalt_2lane" and c.get("gt")]
        gts = {c["gt"] for c in asphalt_chunks}
        self.assertIn("ASPHALT", gts)
        self.assertIn("ASPHALT_OLD", gts)


class TestStopLinesAndTurnArrows(unittest.TestCase):
    def setUp(self):
        self.frame = geodesy.EnuFrame(DE_LAT, DE_LON, 0.0)
        self.box = (-150.0, -150.0, 150.0, 150.0)

    def test_stop_lines_for_traffic_signals_and_de206(self):
        sp = roads.Spec(7.0, "paved", True, "secondary", oneway=False)
        road_pts = np.array([[-100.0, 0.0], [100.0, 0.0]], dtype=np.float64)

        la_sig, lo_sig, _ = self.frame.enu_to_geodetic(20.0, 0.0, 0.0)
        la_stp, lo_stp, _ = self.frame.enu_to_geodetic(-30.0, 0.0, 0.0)
        infra = _FakeLayer(
            ids=["sig1", "stp1"],
            cls=["traffic_signals", "stop"],
            tags=[
                {"highway": "traffic_signals"},
                {"highway": "stop", "traffic_sign": "DE:206"},
            ],
            parts=[
                [[[(float(lo_sig), float(la_sig))]]],
                [[[(float(lo_stp), float(la_stp))]]],
            ],
        )
        md = _FakeMD(default_layers={"infrastructure": infra})
        markings = sto_signs.plan_road_markings(md, self.frame, self.box, [("r1", sp, road_pts)])
        stops = [m for m in markings if m["kind"] == "stop_line"]
        self.assertEqual(len(stops), 2)
        reasons = {s["reason"] for s in stops}
        self.assertEqual(reasons, {"traffic_signals", "stop"})

        sig_stop = next(s for s in stops if s["reason"] == "traffic_signals")
        self.assertEqual(sig_stop["color"], "white")
        self.assertAlmostEqual(sig_stop["w"], 0.50, places=2)
        # Upstream of signal at x=20 -> ~18.5
        self.assertLess(sig_stop["x"], 20.0)
        # Perpendicular to eastbound road (tangent [1, 0]) -> p0 and p1 have same x, different y
        p0, p1 = sig_stop["n"][0], sig_stop["n"][1]
        self.assertAlmostEqual(p0[0], p1[0], places=4)
        self.assertGreater(abs(p1[1] - p0[1]), 1.0)

    def test_turn_arrows_forward_backward_and_merge(self):
        sp_two = roads.Spec(12.0, "paved", True, "secondary", oneway=False)
        road_pts = np.array([[-100.0, 0.0], [100.0, 0.0]], dtype=np.float64)
        r_layer = _FakeLayer(
            ids=["r_bi"],
            tags=[{
                "turn:lanes:forward": "left|through;right",
                "turn:lanes:backward": "merge_to_left|through",
            }],
        )
        md = _FakeMD(default_layers={"roads": r_layer})
        markings = sto_signs.plan_road_markings(md, self.frame, self.box, [("r_bi", sp_two, road_pts)])
        arrows = [m for m in markings if m["kind"] == "turn_arrow"]
        self.assertEqual(len(arrows), 4)
        fwd = [a for a in arrows if a["direction"] == "fwd"]
        rev = [a for a in arrows if a["direction"] == "rev"]
        self.assertEqual([a["turn"] for a in fwd], ["left", "through;right"])
        self.assertEqual([a["turn"] for a in rev], ["merge_to_left", "through"])
        # Forward lanes are on south side (y < 0) in right-hand traffic heading +x; backward lanes on north side (y > 0)
        self.assertTrue(all(a["y"] < 0.0 for a in fwd))
        self.assertTrue(all(a["y"] > 0.0 for a in rev))


class TestUrbanCurbDrainsAndManholes(unittest.TestCase):
    def test_plan_curb_drains_and_cache_roundtrip(self):
        sp_res = roads.Spec(6.5, "paved", True, "residential")
        sp_mw = roads.Spec(11.0, "paved", False, "motorway")
        pts = np.array([[0.0, 0.0], [120.0, 0.0]], dtype=np.float64)
        box = (-20.0, -20.0, 140.0, 20.0)

        plan = placement.plan_curb_drains_and_manholes(
            [("r_res", sp_res, pts), ("r_mw", sp_mw, pts)],
            box=box,
            level="medium",
        )
        self.assertGreater(len(plan["gullies"]), 2)
        self.assertGreater(len(plan["manholes"]), 0)
        self.assertTrue(all(g["fid"] == "r_res" for g in plan["gullies"]))
        self.assertEqual({g["side"] for g in plan["gullies"]}, {"left", "right"})

        # Verify TileDiskCache serialization round-trip
        cdae_bytes = placement.encode_curb_drains_mesh(plan, origin=(0.0, 0.0, 0.0))
        self.assertIsNotNone(cdae_bytes)
        self.assertGreater(len(cdae_bytes), 32)

        with tempfile.TemporaryDirectory() as tmp:
            cache = TileDiskCache(tmp, namespace="e1_drains")
            out_dir = os.path.join(tmp, "out")
            cache.put(0, 0, "hash_e1", {"drains": plan}, files={"curb_drains.cdae": cdae_bytes})
            loaded = cache.get(0, 0, "hash_e1", out_dir=out_dir)
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded["drains"]["gullies"]), len(plan["gullies"]))
            self.assertEqual(len(loaded["drains"]["manholes"]), len(plan["manholes"]))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "curb_drains.cdae")))


if __name__ == "__main__":
    unittest.main()
