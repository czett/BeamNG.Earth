"""Unit tests for Phase D3: Town-Entry Traffic Islands, Turning Circles & DE:222 Signs."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np

import signcodes
from de_street_enhancer import TileDiskCache, compute_tile_content_hash, hooks, sto_signs


class _FakeFrame:
    """Munich ENU frame."""

    def geodetic_to_enu(self, lat, lon, alt=0.0):
        lat_a = np.asarray(lat, dtype=np.float64)
        lon_a = np.asarray(lon, dtype=np.float64)
        alt_a = np.asarray(alt, dtype=np.float64)
        x = (lon_a - 11.576) * 73000.0
        y = (lat_a - 48.137) * 111320.0
        return x, y, alt_a

    def enu_to_geodetic(self, x, y, z=0.0):
        x_a = np.asarray(x, dtype=np.float64)
        y_a = np.asarray(y, dtype=np.float64)
        z_a = np.asarray(z, dtype=np.float64)
        lon = 11.576 + x_a / 73000.0
        lat = 48.137 + y_a / 111320.0
        return lat, lon, z_a


class _FakeSpec:
    def __init__(self, cls="residential", width=6.5, oneway=False, kind="paved", median=None, dir=1):
        self.cls = cls
        self.width = width
        self.oneway = oneway
        self.kind = kind
        self.median = median
        self.dir = dir
        self.bridge = False
        self.tunnel = False


class _FakeFeats:
    def __init__(self, ids, coords_lonlat, attrs=None, rail_nodes=None, sign_nodes=None):
        self.ids = list(ids)
        self._coords = list(coords_lonlat)
        self.attrs = attrs or {}
        if rail_nodes is not None:
            self._rail_nodes = list(rail_nodes)
        if sign_nodes is not None:
            self._sign_nodes = list(sign_nodes)

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        return [[np.asarray(self._coords[i], dtype=np.float64)]]


class _FakeCellData:
    def __init__(self, layers):
        self.layers = layers


class _FakeMapData:
    def __init__(self, layers_by_cell=None):
        self._layers = layers_by_cell or {}

    def cell(self, key, layers=(), kind="demand"):
        return _FakeCellData(self._layers)


class TestPhaseD3CalmingTurning(unittest.TestCase):
    def setUp(self):
        self.frame = _FakeFrame()
        self.box = (-128.0, -128.0, 128.0, 128.0)
        self._p_touches = mock.patch.object(sto_signs.germany, "touches", return_value=True)
        self._p_de_at = mock.patch.object(sto_signs.germany, "de_at", return_value=(True, 1.0))
        self._p_touches.start()
        self._p_de_at.start()

    def tearDown(self):
        self._p_de_at.stop()
        self._p_touches.stop()

    def test_de222_signcode_parses_to_keep_right(self):
        parsed = signcodes.parse("DE:222", "DE")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["role"], "mand.keep_right")
        parsed_sub = signcodes.parse("DE:222-20", "DE")
        self.assertEqual(parsed_sub[0]["role"], "mand.keep_right")

    def test_traffic_calming_island_and_choker_emit_de222_and_island_geometry(self):
        # Undivided 7 m residential street without a physical widened median must NOT get centerline DE:222 or a mid-road obstacle.
        pts = np.asarray([[-80.0, 0.0], [80.0, 0.0]], dtype=np.float64)
        la_isl, lo_isl, _ = self.frame.enu_to_geodetic(-20.0, 0.0, 0.0)
        la_chk, lo_chk, _ = self.frame.enu_to_geodetic(35.0, 0.0, 0.0)
        r_feats = _FakeFeats(
            ["w1"],
            [[[float(lo_isl), float(la_isl)], [float(lo_chk), float(la_chk)]]],
            rail_nodes=[
                (float(lo_isl), float(la_isl), {"traffic_calming": "island"}),
                (float(lo_chk), float(la_chk), {"traffic_calming": "choker"}),
            ],
        )
        md = _FakeMapData({"roads": r_feats})
        near_undivided = [("w1", _FakeSpec(cls="residential", width=7.0, oneway=False), pts)]
        syn_u = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, near_undivided)
        self.assertEqual([s for s in syn_u if s[2].get("traffic_sign") == "DE:222"], [])
        self.assertEqual(
            sto_signs.plan_calming_islands(
                md, self.frame, self.box, near_undivided, ground=lambda x, y: np.zeros_like(np.asarray(x, dtype=np.float64))
            ),
            [],
        )

        # Divided carriageway with a physical widened median places DE:222 and splitter on the median side (never on the lane centerline).
        near_divided = [("w1", _FakeSpec(cls="residential", width=4.0, oneway=True, median=10.0), pts)]
        syn_d = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, near_divided)
        de222 = [s for s in syn_d if s[2].get("traffic_sign") == "DE:222"]
        self.assertEqual(len(de222), 1)
        self.assertEqual(de222[0][2].get("bne:calming"), "island")
        ex, ny, _ = self.frame.geodetic_to_enu(de222[0][1], de222[0][0], 0.0)
        self.assertGreaterEqual(abs(float(ny)), 2.0 + 0.65)

        islands = sto_signs.plan_calming_islands(
            md, self.frame, self.box, near_divided, ground=lambda x, y: np.zeros_like(np.asarray(x, dtype=np.float64))
        )
        self.assertEqual(len(islands), 1)
        isl = islands[0]
        self.assertEqual(isl["kind"], "island")
        self.assertGreaterEqual(len(isl["outline"]), 6)
        self.assertEqual(len(isl["sign_xy"]), 3)
        self.assertGreater(isl["half_width_m"], 0.3)

    def test_traffic_calming_dedup_respects_existing_osm_de222(self):
        pts = np.asarray([[-80.0, 0.0], [80.0, 0.0]], dtype=np.float64)
        la_isl, lo_isl, _ = self.frame.enu_to_geodetic(0.0, 0.0, 0.0)
        r_feats = _FakeFeats(
            ["w1"],
            [[[float(lo_isl), float(la_isl)]]],
            rail_nodes=[(float(lo_isl), float(la_isl), {"traffic_calming": "island"})],
            sign_nodes=[(float(lo_isl), float(la_isl), {"traffic_sign": "DE:222"})],
        )
        md = _FakeMapData({"roads": r_feats})
        near_roads = [("w1", _FakeSpec(cls="residential", width=4.0, oneway=True, median=10.0), pts)]
        syn = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, near_roads)
        de222 = [s for s in syn if s[2].get("traffic_sign") == "DE:222"]
        self.assertEqual(len(de222), 0)

    def test_turning_circle_generates_paved_cul_de_sac(self):
        pts = np.asarray([[-60.0, 10.0], [25.0, 10.0]], dtype=np.float64)
        la_tc, lo_tc, _ = self.frame.enu_to_geodetic(25.0, 10.0, 0.0)
        i_feats = _FakeFeats(
            ["tc1"],
            [[[float(lo_tc), float(la_tc)]]],
            attrs={
                "class": ["turning_circle"],
                "tags": [json.dumps({"highway": "turning_circle"})],
            },
        )
        md = _FakeMapData({"infrastructure": i_feats})
        near_roads = [("w_dead", _FakeSpec(cls="residential", width=5.5), pts)]

        circles = sto_signs.plan_turning_circles(
            md, self.frame, self.box, near_roads, ground=lambda x, y: np.full_like(np.asarray(x, dtype=np.float64), 1.5)
        )
        self.assertEqual(len(circles), 1)
        tc = circles[0]
        self.assertEqual(tc["kind"], "turning_circle")
        self.assertAlmostEqual(tc["x"], 25.0, places=2)
        self.assertAlmostEqual(tc["y"], 10.0, places=2)
        self.assertAlmostEqual(tc["z"], 1.5, places=2)
        self.assertGreaterEqual(tc["radius"], 6.5)
        self.assertEqual(len(tc["poly"]), 18)

    def test_hooks_build_calming_and_turning_and_disk_cache(self):
        pts = np.asarray([[-50.0, 0.0], [50.0, 0.0]], dtype=np.float64)
        la_isl, lo_isl, _ = self.frame.enu_to_geodetic(-10.0, 0.0, 0.0)
        la_tc, lo_tc, _ = self.frame.enu_to_geodetic(50.0, 0.0, 0.0)
        r_feats = _FakeFeats(
            ["w1"],
            [[[float(lo_isl), float(la_isl)], [float(lo_tc), float(la_tc)]]],
            rail_nodes=[
                (float(lo_isl), float(la_isl), {"traffic_calming": "island"}),
                (float(lo_tc), float(la_tc), {"highway": "turning_circle"}),
            ],
        )
        md = _FakeMapData({"roads": r_feats})
        near_roads = [("w1", _FakeSpec(cls="residential", width=4.0, oneway=True, median=10.0), pts)]

        res = hooks.build_calming_and_turning(md, self.frame, 0, 0, self.box, near_roads)
        self.assertEqual(len(res["calming_islands"]), 1)
        self.assertEqual(len(res["turning_circles"]), 1)

        fast_res = hooks.build_calming_and_turning(
            md, self.frame, 0, 0, self.box, near_roads, de_detail={"level": "medium", "fast": True}
        )
        self.assertEqual(fast_res, {"calming_islands": [], "turning_circles": []})

        with tempfile.TemporaryDirectory() as tmp:
            cache = TileDiskCache(os.path.join(tmp, "cache"))
            h = compute_tile_content_hash(0, 0, detail_level="medium", content_parts=("d3",))
            cache.put(0, 0, h, {"calming": len(res["calming_islands"]), "turning": len(res["turning_circles"])})
            got = cache.get(0, 0, h)
            self.assertEqual(got, {"calming": 1, "turning": 1})


if __name__ == "__main__":
    unittest.main()
