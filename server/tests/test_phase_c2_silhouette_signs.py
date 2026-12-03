"""Unit tests for Phase C2: roof orientation/angle, building typologies, Autobahn exit signs, bridge nameplates & markings."""

import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "server"))

import buildings as bld  # noqa: E402
import geodesy  # noqa: E402
from de_street_enhancer import facade_style, sto_signs  # noqa: E402


DE_LAT, DE_LON = 49.02, 12.16  # Barbing / Regensburg, Germany


def _rect(x0: float, y0: float, w: float, h: float) -> np.ndarray:
    return np.array([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], dtype=np.float64)


class _FakeLayer:
    def __init__(self, ids=(), cls=(), tags=(), parts=(), sign_nodes=(), rail_nodes=(), attrs=None):
        self.ids = np.asarray(list(ids), dtype=object)
        self._parts = list(parts)
        self.attrs = dict(attrs or {})
        if cls:
            self.attrs["class"] = np.asarray(list(cls), dtype=object)
        if tags:
            self.attrs["tags"] = np.asarray([json.dumps(t) if isinstance(t, dict) else t for t in tags], dtype=object)
        if sign_nodes:
            self.__dict__["_sign_nodes"] = list(sign_nodes)
        if rail_nodes:
            self.__dict__["_rail_nodes"] = list(rail_nodes)

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        return self._parts[i]


class _FakeMD:
    def __init__(self, layers_by_cell=None, default_layers=None):
        self.layers_by_cell = layers_by_cell or {}
        self.default_layers = default_layers or {}

    def cell(self, key, layers=(), kind="demand"):
        d = self.layers_by_cell.get(key, self.default_layers)
        return SimpleNamespace(layers={k: d[k] for k in layers if k in d})


class RoofOrientationAndAngleTest(unittest.TestCase):
    def test_roof_orientation_along_and_across_from_tags_and_attrs(self):
        ring = _rect(0.0, 0.0, 14.0, 8.0)
        s_along = bld.plan(ring, {"class": "house", "roof_shape": "gabled", "tags": json.dumps({"roof:orientation": "along"})}, 0, DE_LAT, DE_LON)
        s_across = bld.plan(ring, {"class": "house", "roof_shape": "gabled", "tags": json.dumps({"roof:orientation": "across"})}, 0, DE_LAT, DE_LON)
        self.assertFalse(s_along.across)
        self.assertTrue(s_across.across)

        def _ridge_span(spec):
            m = bld.Mesh()
            bld._roof(m, spec, np.asarray(spec.ring, np.float64), spec.height, bld._Looks(spec.seed))
            P = np.asarray(m.P).reshape(-1, 3)
            top = P[P[:, 2] > P[:, 2].max() - 1e-6]
            return float(np.ptp(top[:, 0])), float(np.ptp(top[:, 1]))

        dx_a, dy_a = _ridge_span(s_along)
        dx_c, dy_c = _ridge_span(s_across)
        self.assertGreater(dx_a, dy_a)
        self.assertGreater(dy_c, dx_c)

    def test_roof_angle_and_cardinal_direction(self):
        ring = _rect(0.0, 0.0, 12.0, 8.0)
        s_ang = bld.plan(
            ring,
            {"class": "house", "roof_shape": "gabled", "tags": json.dumps({"roof:angle": "42°"})},
            0,
            DE_LAT,
            DE_LON,
        )
        self.assertAlmostEqual(s_ang.pitch, 42.0, places=2)

        s_skill = bld.plan(
            ring,
            {"class": "house", "roof_shape": "skillion", "tags": json.dumps({"roof:direction": "S"})},
            0,
            DE_LAT,
            DE_LON,
        )
        self.assertAlmostEqual(s_skill.slope_dir, 180.0, places=2)


class BuildingTypologyTest(unittest.TestCase):
    def test_school_and_sports_hall_have_hall_proportions_and_clerestory(self):
        hall = bld.plan(
            _rect(0.0, 0.0, 36.0, 22.0),
            {"class": "yes", "tags": json.dumps({"leisure": "sports_hall"}), "seed_id": 11},
            0,
            DE_LAT,
            DE_LON,
        )
        self.assertEqual(hall.cls, "sports_hall")
        self.assertEqual(hall.floors, 1)
        self.assertGreaterEqual(hall.floor_h, 5.5)
        self.assertTrue(hall.de_clerestory)
        self.assertTrue(hall.windows)
        if hall.roof != "flat":
            self.assertLessEqual(hall.pitch, 15.0)

        school = bld.plan(
            _rect(0.0, 0.0, 30.0, 14.0),
            {"class": "yes", "tags": json.dumps({"amenity": "school"}), "seed_id": 12},
            0,
            DE_LAT,
            DE_LON,
        )
        self.assertEqual(school.cls, "school")
        self.assertTrue(school.de_clerestory)
        self.assertTrue(school.windows)

        # Verify clerestory glazing prisms are emitted in full mesh build
        mesh_plain = bld.build([(hall, 0.0, 0.0)], lite=True)
        mesh_de = bld.build([(hall, 0.0, 0.0)], lite=False, de_detail="medium")
        self.assertGreater(len(mesh_de[0]), len(mesh_plain[0]))

    def test_apartments_multi_story_with_balconies(self):
        apts = bld.plan(
            _rect(0.0, 0.0, 24.0, 12.0),
            {"class": "apartments", "num_floors": 6, "seed_id": 21},
            0,
            DE_LAT,
            DE_LON,
        )
        apts.front = 0
        apts.street = (0, 2)
        self.assertEqual(apts.floors, 6)
        mesh_lite = bld.build([(apts, 0.0, 0.0)], lite=True)
        mesh_de = bld.build([(apts, 0.0, 0.0)], lite=False, de_detail="high")
        self.assertGreater(len(mesh_de[0]), len(mesh_lite[0]))

    def test_detached_garage_and_carport_differentiation(self):
        det = bld.plan(_rect(0.0, 0.0, 10.0, 8.0), {"class": "detached", "seed_id": 31}, 0, DE_LAT, DE_LON)
        gar = bld.plan(_rect(0.0, 0.0, 6.0, 3.5), {"class": "garage", "seed_id": 32}, 0, DE_LAT, DE_LON)
        car = bld.plan(_rect(0.0, 0.0, 6.0, 3.5), {"class": "carport", "seed_id": 33}, 0, DE_LAT, DE_LON)

        self.assertGreaterEqual(det.floor_h, 2.85)
        self.assertLessEqual(det.floor_h, 3.10)
        self.assertGreater(det.floor_h, gar.floor_h)
        self.assertTrue(det.windows)
        self.assertLessEqual(gar.floor_h, 2.70)
        self.assertFalse(gar.windows)
        self.assertTrue(gar.plain)
        self.assertLessEqual(car.floor_h, 2.95)
        self.assertEqual(car.roof, "flat")
        self.assertFalse(car.windows)

    def test_farm_courtyard_palette_and_steep_pitch(self):
        farm = bld.plan(_rect(0.0, 0.0, 16.0, 10.0), {"class": "farm", "seed_id": 41}, 0, DE_LAT, DE_LON)
        self.assertEqual(farm.cls, "farm")
        self.assertIn(farm.roof, ("gabled", "half-hipped"))
        self.assertGreaterEqual(farm.pitch, 38.0)
        self.assertTrue(farm.windows)
        mat_name, _rgb = bld.LOOKS.get(farm.facade, ("", (0, 0, 0)))
        self.assertEqual(mat_name, bld.FACADE)
        self.assertTrue(len(facade_style.DE_FARM_PALETTE) >= 3)


class AutobahnBridgeAndMarkingsTest(unittest.TestCase):
    def setUp(self):
        self.frame = geodesy.EnuFrame(DE_LAT, DE_LON)
        self.box = (-1500.0, -500.0, 500.0, 500.0)

    def test_motorway_junction_advance_and_gore_signs(self):
        pts = np.array([[-1300.0, 0.0], [200.0, 0.0]], dtype=np.float64)
        sp = SimpleNamespace(cls="motorway", width=11.0, oneway=True, dir=1, urban=False, bridge=False, tunnel=False)
        junc_xy = (100.0, 0.0)
        signs = sto_signs.plan_autobahn_exit_signs(
            None,
            self.frame,
            self.box,
            [("mw1", sp, pts)],
            junctions=[(junc_xy[0], junc_xy[1], "Regensburg-Ost", "101")],
        )
        kinds = {s["kind"]: s for s in signs}
        self.assertIn("advance_1000", kinds)
        self.assertIn("advance_500", kinds)
        self.assertIn("gore_arrow", kinds)
        for s in signs:
            self.assertEqual(s["color"], "blue")
            self.assertEqual(s["name"], "Regensburg-Ost")
            self.assertEqual(s["ref"], "101")
        self.assertTrue(any("1000 m" in line for line in kinds["advance_1000"]["text_lines"]))
        self.assertTrue(any("500 m" in line for line in kinds["advance_500"]["text_lines"]))
        self.assertEqual(kinds["gore_arrow"]["code"], "DE:333")

    def test_bridge_nameplate_and_zebra_and_turn_lanes(self):
        road_pts = np.array([[-120.0, 0.0], [120.0, 0.0]], dtype=np.float64)
        sp = SimpleNamespace(
            cls="secondary",
            width=7.0,
            oneway=False,
            dir=0,
            urban=True,
            bridge=True,
            tunnel=False,
            turn_lanes="left|through|through;right",
        )
        water_pts = np.array([[0.0, -40.0], [0.0, 40.0]], dtype=np.float64)

        plates = sto_signs.plan_bridge_nameplates(
            None,
            self.frame,
            self.box,
            [("r_bridge", sp, road_pts)],
            waterways=[("Donau", water_pts)],
        )
        self.assertEqual(len(plates), 2)
        for p in plates:
            self.assertEqual(p["kind"], "bridge_nameplate")
            self.assertEqual(p["color"], "white")
            self.assertEqual(p["name"], "Donau")

        # Zebra crossing -> DE:350 synthetic sign node + zebra stripes + turn arrows
        la_z, lo_z, _ = self.frame.enu_to_geodetic(30.0, 0.0, 0.0)
        infra = _FakeLayer(
            ids=["z1"],
            cls=["crossing"],
            tags=[{"highway": "crossing", "crossing": "zebra"}],
            parts=[[[[(float(lo_z), float(la_z))]]]],
        )
        md = _FakeMD(default_layers={"infrastructure": infra})
        syn = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, [("r_bridge", sp, road_pts)])
        self.assertTrue(any(t.get("traffic_sign") == "DE:350" for _lo, _la, t in syn))

        markings = sto_signs.plan_road_markings(
            md,
            self.frame,
            self.box,
            [("r_bridge", sp, road_pts)],
        )
        stripes = [m for m in markings if m["kind"] == "zebra_stripe"]
        arrows = [m for m in markings if m["kind"] == "turn_arrow"]
        self.assertGreaterEqual(len(stripes), 4)
        self.assertEqual([a["turn"] for a in arrows], ["left", "through", "through;right"])


if __name__ == "__main__":
    unittest.main()
