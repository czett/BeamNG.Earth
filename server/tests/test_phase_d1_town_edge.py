"""Unit tests for Phase D1: Town-Edge Landuse (`server/de_street_enhancer/town_edge_de.py`)."""

from __future__ import annotations

import json
import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)
import sys
import unittest
from types import SimpleNamespace

import numpy as np

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import geodesy  # noqa: E402
import mapgeom  # noqa: E402
from de_street_enhancer import furniture_de, town_edge_de  # noqa: E402


# Munich / Bavaria coordinates inside Germany
_DE_LAT = 48.137154
_DE_LON = 11.576124
# Paris coordinates outside Germany
_FR_LAT = 48.8566
_FR_LON = 2.3522


class _FakeFeatures:
    """Minimal `Features`-compatible mock in ENU-projected geodetic coordinates."""

    def __init__(self, frame: geodesy.EnuFrame, records: list[dict]):
        self._frame = frame
        self.crs = "EPSG:4326"
        self.ids = [r.get("id", idx) for idx, r in enumerate(records)]
        self.kind = np.array([r.get("kind", mapgeom.POLYGON) for r in records], dtype=np.int32)
        self.attrs = {
            "class": [r.get("cls", "") for r in records],
            "tags": [json.dumps(r.get("tags", {})) for r in records],
            "name": [r.get("name", "") for r in records],
        }
        self._polys = [np.asarray(r["enu"], dtype=np.float64) for r in records]

    def __len__(self):
        return len(self._polys)

    def parts(self, idx: int):
        enu = self._polys[idx]
        pts = []
        for x, y in enu:
            lat, lon, _ = self._frame.enu_to_geodetic(float(x), float(y), 0.0)
            pts.append([float(lon), float(lat)])
        return [[pts]]


class _FakeMD:
    def __init__(self, layers_by_name: dict[str, _FakeFeatures]):
        self._cell = SimpleNamespace(layers=layers_by_name)

    def cell(self, key, layers=None, kind="demand"):
        return self._cell


class _FakeMB:
    def __init__(self):
        self.boxes = []
        self.quads = []

    def add_box(self, center, axis_x, axis_y, axis_z, hx, hy, hz, front_uv, back_uv, body_mat, face_mat=None, skip_bottom=False):
        self.boxes.append({
            "center": np.asarray(center, dtype=np.float64),
            "hx": float(hx),
            "hy": float(hy),
            "hz": float(hz),
            "front_uv": front_uv,
            "body_mat": body_mat,
            "face_mat": face_mat,
        })

    def add_quad(self, p0, p1, p2, p3, normal, uv_rect, mat_idx):
        self.quads.append({
            "p0": np.asarray(p0, dtype=np.float64),
            "p1": np.asarray(p1, dtype=np.float64),
            "p2": np.asarray(p2, dtype=np.float64),
            "p3": np.asarray(p3, dtype=np.float64),
            "uv_rect": uv_rect,
            "mat_idx": mat_idx,
        })


def _flat_ground(xs, ys):
    return np.zeros(len(xs), dtype=np.float64) + 500.0


def _rect(cx: float, cy: float, hx: float, hy: float) -> np.ndarray:
    return np.array([
        [cx - hx, cy - hy],
        [cx + hx, cy - hy],
        [cx + hx, cy + hy],
        [cx - hx, cy + hy],
        [cx - hx, cy - hy],
    ], dtype=np.float64)


class TestPhaseD1TownEdge(unittest.TestCase):
    def setUp(self):
        self.frame = geodesy.EnuFrame(_DE_LAT, _DE_LON)
        self.box = (-128.0, -128.0, 128.0, 128.0)

    def test_soccer_pitch_generates_markings_goals_floodlights_and_ballstop_fence(self):
        lu = _FakeFeatures(self.frame, [
            {
                "id": "pitch_1",
                "cls": "pitch",
                "tags": {"leisure": "pitch", "sport": "soccer"},
                "enu": _rect(0.0, 0.0, 48.0, 30.0),
            },
            {
                "id": "tennis_1",
                "cls": "pitch",
                "tags": {"leisure": "pitch", "sport": "tennis"},
                "enu": _rect(80.0, 80.0, 18.0, 10.0),
            },
        ])
        md = _FakeMD({"land_use": lu})
        plan = town_edge_de.plan_town_edge(md, self.frame, self.box, ground=_flat_ground)

        self.assertEqual(len(plan.pitches), 1)
        pitch = plan.pitches[0]
        self.assertEqual(len(pitch.floodlights), 4)
        self.assertGreater(pitch.half_len, 35.0)
        self.assertGreater(pitch.half_wid, 20.0)

        chainlink_rows = [r for r in plan.prop_rows if r[0] == "chainlink"]
        self.assertGreater(len(chainlink_rows), 10)
        self.assertTrue(any(float(r[6]) == town_edge_de.BALLSTOP_HEIGHT_M for r in chainlink_rows))

        mb = _FakeMB()
        uv_map = {furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)}
        town_edge_de.bake(mb, plan, _flat_ground, uv_map=uv_map)
        self.assertGreaterEqual(len(mb.quads), 25)
        self.assertGreaterEqual(len(mb.boxes), 18)

    def test_allotment_gardens_populate_lauben_hedges_and_fruit_trees(self):
        lu = _FakeFeatures(self.frame, [
            {
                "id": "allot_1",
                "cls": "allotments",
                "tags": {"landuse": "allotments"},
                "enu": _rect(0.0, 0.0, 30.0, 24.0),
            },
        ])
        md = _FakeMD({"land_use": lu})
        plan = town_edge_de.plan_town_edge(md, self.frame, self.box, ground=_flat_ground, level="high")

        self.assertGreater(len(plan.lauben), 0)
        fruit_rows = [r for r in plan.prop_rows if r[0] == town_edge_de.ALLOTMENT_FRUIT_GROUP]
        hedge_rows = [r for r in plan.prop_rows if r[0] == "de_hedge"]
        self.assertGreater(len(fruit_rows), 0)
        self.assertGreater(len(hedge_rows), 0)
        for r in fruit_rows:
            self.assertEqual(len(r), 8)
            self.assertGreaterEqual(r[6], 3.5)
            self.assertLessEqual(r[6], 5.0)

        mb = _FakeMB()
        uv_map = {furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)}
        town_edge_de.bake(mb, plan, _flat_ground, uv_map=uv_map)
        self.assertEqual(len(mb.boxes), 3 * len(plan.lauben))

    def test_industrial_yard_fences_and_rolling_shutter_doors(self):
        lu = _FakeFeatures(self.frame, [
            {
                "id": "ind_1",
                "cls": "industrial",
                "tags": {"landuse": "industrial"},
                "enu": _rect(0.0, 0.0, 40.0, 30.0),
            },
        ])
        road_pts = np.array([[0.0, -50.0], [0.0, 50.0]], dtype=np.float64)
        near_roads = [{"pts": road_pts, "half_w": 4.0}]
        items = [
            {
                "cls": "warehouse",
                "tags": {"building": "warehouse"},
                "ring": _rect(-20.0, 5.0, 10.0, 7.0),
            }
        ]
        md = _FakeMD({"land_use": lu})
        plan = town_edge_de.plan_town_edge(md, self.frame, self.box, items=items, near_roads=near_roads, ground=_flat_ground)

        chainlink_rows = [r for r in plan.prop_rows if r[0] == "chainlink"]
        self.assertGreater(len(chainlink_rows), 20)
        for r in chainlink_rows:
            if abs(float(r[2])) >= 29.0:
                self.assertGreaterEqual(abs(float(r[1])), 5.5)

        # Industrial doors moved to tile-local landmark_mesh.py (town_edge_de._plan_industrial_doors deleted)
        self.assertFalse(hasattr(plan, "industrial_doors"))
        self.assertFalse(hasattr(town_edge_de, "_plan_industrial_doors"))

        mb = _FakeMB()
        uv_map = {furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)}
        town_edge_de.bake(mb, plan, _flat_ground, uv_map=uv_map)
        self.assertEqual(len(mb.boxes), 0)

    def test_glass_banks_and_parcel_lockers_with_supermarket_fallback_and_dedup(self):
        infra = _FakeFeatures(self.frame, [
            {
                "id": "rec_centre",
                "kind": mapgeom.POINT,
                "cls": "recycling",
                "tags": {"amenity": "recycling", "recycling_type": "centre"},
                "enu": np.array([[15.0, 15.0]], dtype=np.float64),
            },
            {
                "id": "locker_1",
                "kind": mapgeom.POINT,
                "cls": "parcel_locker",
                "tags": {"amenity": "parcel_locker"},
                "enu": np.array([[-15.0, -15.0]], dtype=np.float64),
            },
        ])
        places = _FakeFeatures(self.frame, [
            {
                "id": "edeka_1",
                "kind": mapgeom.POINT,
                "cls": "supermarket",
                "tags": {"shop": "supermarket", "name": "EDEKA"},
                "enu": np.array([[75.0, 75.0]], dtype=np.float64),
            },
        ])
        md = _FakeMD({"infrastructure": infra, "places": places})

        plan = town_edge_de.plan_town_edge(md, self.frame, self.box, ground=_flat_ground)
        self.assertEqual(len(plan.glass_banks), 2)
        self.assertEqual(len(plan.parcel_lockers), 2)

        furn_stub = SimpleNamespace(
            recyclers=[SimpleNamespace(xy=np.array([15.0, 15.0]))],
            lockers=[SimpleNamespace(xy=np.array([-15.0, -15.0]))],
        )
        plan_dedup = town_edge_de.plan_town_edge(md, self.frame, self.box, furn_plan=furn_stub, ground=_flat_ground)
        self.assertEqual(len(plan_dedup.glass_banks), 1)
        self.assertEqual(len(plan_dedup.parcel_lockers), 1)

        mb = _FakeMB()
        uv_map = {furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)}
        town_edge_de.bake(mb, plan_dedup, _flat_ground, uv_map=uv_map)
        self.assertEqual(len(mb.boxes), 5)

    def test_fast_pass_and_outside_germany_return_empty(self):
        lu = _FakeFeatures(self.frame, [
            {
                "id": "pitch_1",
                "cls": "pitch",
                "tags": {"leisure": "pitch", "sport": "soccer"},
                "enu": _rect(0.0, 0.0, 48.0, 30.0),
            },
        ])
        md = _FakeMD({"land_use": lu})
        self.assertFalse(town_edge_de.plan_town_edge(md, self.frame, self.box, fast_pass=True).has_any)

        fr_frame = geodesy.EnuFrame(_FR_LAT, _FR_LON)
        fr_lu = _FakeFeatures(fr_frame, [
            {
                "id": "pitch_fr",
                "cls": "pitch",
                "tags": {"leisure": "pitch", "sport": "soccer"},
                "enu": _rect(0.0, 0.0, 48.0, 30.0),
            },
        ])
        self.assertFalse(town_edge_de.plan_town_edge(_FakeMD({"land_use": fr_lu}), fr_frame, self.box).has_any)

    def test_trees_lua_registers_de_fruit_tree_as_420m_micro_prop(self):
        trees_lua = os.path.abspath(
            os.path.join(SERVER_DIR, "..", "mod", "beamng_earth", "lua", "ge", "extensions", "beamngEarth", "trees.lua")
        )
        with open(trees_lua, "r", encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("M.CATALOG.de_fruit_tree", src)
        self.assertIn("M.GROUP_MAX_M.de_fruit_tree = 420", src)
        self.assertIn("de_fruit_tree = true", src)


if __name__ == "__main__":
    unittest.main()
