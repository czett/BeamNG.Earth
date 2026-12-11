"""Unit tests for Phase C: Railway Infrastructure, Telecom Masts, Retaining Walls & DE:265 Signs."""

import json
import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)
import re
import sys
import unittest
from types import SimpleNamespace

import numpy as np

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.abspath(os.path.join(TESTS_DIR, ".."))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import geodesy  # noqa: E402
import mapgeom  # noqa: E402
import powerlines  # noqa: E402
from de_street_enhancer import furniture_de  # noqa: E402
from de_street_enhancer import placement  # noqa: E402
from de_street_enhancer import rail_and_landmarks  # noqa: E402


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.zeros(len(np.asarray(x).reshape(-1)), dtype=np.float64)


def _flat_elev(la, lo):
    return np.full(np.shape(la), 500.0, dtype=np.float64)


def _trees_lua_groups() -> set[str]:
    lua_path = os.path.join(REPO_ROOT, "mod", "beamng_earth", "lua", "ge", "extensions", "beamngEarth", "trees.lua")
    with open(lua_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    groups = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*=\s*\{", text, flags=re.MULTILINE))
    groups.update(re.findall(r"M\.CATALOG\.([a-zA-Z0-9_]+)\s*=", text))
    return groups


class _FakeMD:
    def __init__(self, layers_by_name):
        self.layers_by_name = layers_by_name

    def cell(self, _key, layers=(), kind="demand"):
        out = {ln: self.layers_by_name[ln] for ln in layers if ln in self.layers_by_name}
        return SimpleNamespace(layers=out)


def _make_features(frame, layer_name, entries):
    """entries: list of (fid, kind_int, cls, xy_array, tags_dict, name)"""
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    ids, kinds, classes, tags_list, names = [], [], [], [], []
    for fid, kind_int, cls, xy, tags, name in entries:
        arr = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
        la, lo, _ = frame.enu_to_geodetic(arr[:, 0], arr[:, 1], np.zeros(len(arr)))
        lonlat_parts.append(np.column_stack((lo, la)))
        coord_off.append(coord_off[-1] + len(arr))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
        ids.append(fid)
        kinds.append(kind_int)
        classes.append(cls)
        tags_list.append(json.dumps(tags))
        names.append(name)
    return mapgeom.Features(
        layer=layer_name,
        ids=np.array(ids, dtype=object),
        kind=np.array(kinds, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts, axis=0),
        attrs={
            "class": np.array(classes, dtype=object),
            "tags": np.array(tags_list, dtype=object),
            "name": np.array(names, dtype=object),
        },
    )


class RailAndLandmarksTest(unittest.TestCase):
    MUNICH = (48.1372, 11.5755)
    BOX = (-128.0, -128.0, 128.0, 128.0)

    def test_railway_platforms_signs_and_catenary_masts(self):
        frame = geodesy.EnuFrame(*self.MUNICH, 0.0)
        roads_f = _make_features(
            frame,
            "roads",
            [
                ("rail_1", 2, "rail", [[-120.0, 0.0], [120.0, 0.0]], {"railway": "rail", "electrified": "contact_line"}, ""),
            ],
        )
        infra_f = _make_features(
            frame,
            "infrastructure",
            [
                ("st_1", 1, "railway_halt", [[0.0, 8.0]], {"railway": "halt", "name": "Murnau Ort"}, "Murnau Ort"),
            ],
        )
        md = _FakeMD({"roads": roads_f, "infrastructure": infra_f})

        plan = rail_and_landmarks.plan_rail_and_landmarks(md, frame, self.BOX, [], _flat_ground, level="medium")
        self.assertTrue(plan.has_any)

        # Catenary masts every ~60 m along 240 m track -> 4 masts
        cat_rows = [r for r in plan.prop_rows if r[0] == rail_and_landmarks.CATENARY_GROUP]
        self.assertGreaterEqual(len(cat_rows), 3)
        self.assertLessEqual(len(cat_rows), 5)
        xs = sorted(r[1] for r in cat_rows)
        for a, b in zip(xs[:-1], xs[1:]):
            self.assertAlmostEqual(b - a, 60.0, delta=2.0)

        # Inferred platform + DB station sign + shelter
        self.assertEqual(len(plan.platforms), 1)
        self.assertGreaterEqual(len(plan.station_signs), 1)
        self.assertEqual(plan.station_signs[0].name, "Murnau Ort")
        shelters = [r for r in plan.prop_rows if r[0] == rail_and_landmarks.SHELTER_GROUP]
        self.assertEqual(len(shelters), 1)

        # All emitted prop_rows must use existing trees.lua groups and 8-element schema
        valid_groups = _trees_lua_groups()
        for row in plan.prop_rows:
            self.assertEqual(len(row), 8)
            self.assertIn(row[0], valid_groups)

        # Sign atlas entries & PIL rendering
        entries = rail_and_landmarks.get_sign_entries(plan)
        self.assertTrue(any(k == "railstation|Murnau Ort" for k, _ in entries))
        img = rail_and_landmarks.render_station_sign("Murnau Ort")
        self.assertEqual(img.mode, "RGB")
        px = np.asarray(img)
        # DB blue background dominant in corner
        self.assertGreater(int(px[2, 2, 2]), int(px[2, 2, 0]) + 40)

        # Mesh bake check
        mb = placement._MeshBuilder(["m0", "m1"], origin=(0.0, 0.0, 0.0))
        rail_and_landmarks.bake(mb, plan, _flat_ground, uv_map={furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)})
        self.assertGreater(len(mb.pos), 0)
        self.assertGreater(len(mb.tris), 0)

    def test_telecom_masts_and_standalone_power_tower(self):
        frame = geodesy.EnuFrame(*self.MUNICH, 0.0)
        infra_f = _make_features(
            frame,
            "infrastructure",
            [
                ("mast_1", 1, "mast", [[35.0, -40.0]], {"man_made": "mast", "tower:type": "communication", "height": "45"}, "Sender"),
                ("pyl_1", 1, "power_tower", [[40.0, 45.0]], {"power": "tower"}, ""),
            ],
        )
        md = _FakeMD({"infrastructure": infra_f})

        # Telecom mast promoted to trees.lua Forest prop row (not heavy mesh-baked in destreets.cdae)
        plan = rail_and_landmarks.plan_rail_and_landmarks(md, frame, self.BOX, [], _flat_ground, level="medium")
        self.assertEqual(len(plan.telecom_masts), 1)
        self.assertAlmostEqual(plan.telecom_masts[0].height_m, 45.0)
        mast_rows = [r for r in plan.prop_rows if r[0] == rail_and_landmarks.TELECOM_MAST_GROUP]
        self.assertEqual(len(mast_rows), 1)
        self.assertAlmostEqual(mast_rows[0][6], 45.0)
        self.assertIn(rail_and_landmarks.TELECOM_MAST_GROUP, _trees_lua_groups())
        mb = placement._MeshBuilder(["m0", "m1"], origin=(0.0, 0.0, 0.0))
        rail_and_landmarks.bake(mb, plan, _flat_ground, uv_map={furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)})
        self.assertEqual(len(mb.tris), 0)

        # Standalone power=tower node in powerlines.tile_lines places a `pylon` prop row
        props, wires = [], []
        powerlines.tile_lines(frame, 0, 0, md, _flat_elev, props, wires)
        pylons = [r for r in props if r[0] == "pylon"]
        self.assertEqual(len(pylons), 1)
        self.assertAlmostEqual(pylons[0][1], 40.0, delta=0.5)
        self.assertAlmostEqual(pylons[0][2], 45.0, delta=0.5)

    def test_retaining_walls_and_de265_maxheight_signs(self):
        frame = geodesy.EnuFrame(*self.MUNICH, 0.0)
        roads_f = _make_features(
            frame,
            "roads",
            [
                ("rd_under", 2, "secondary", [[-30.0, 0.0], [30.0, 0.0]], {"highway": "secondary", "tunnel": "yes", "maxheight": "3.8 m"}, ""),
                ("rd_emb", 2, "tertiary", [[-40.0, 50.0], [20.0, 50.0]], {"highway": "tertiary", "embankment": "yes"}, ""),
            ],
        )
        infra_f = _make_features(
            frame,
            "infrastructure",
            [
                ("wall_1", 2, "retaining_wall", [[-25.0, -30.0], [15.0, -30.0]], {"barrier": "retaining_wall", "material": "stone"}, ""),
            ],
        )
        md = _FakeMD({"roads": roads_f, "infrastructure": infra_f})

        plan = rail_and_landmarks.plan_rail_and_landmarks(md, frame, self.BOX, [], _flat_ground, level="medium")
        self.assertEqual(len(plan.retaining_walls), 2)
        self.assertEqual(len(plan.maxheight_signs), 1)
        self.assertAlmostEqual(plan.maxheight_signs[0].maxheight_m, 3.8)
        self.assertEqual(plan.maxheight_signs[0].label, "3.8 m")

        # DE:265 sign rendering
        sign_img = rail_and_landmarks.render_maxheight_sign("3.8 m")
        self.assertEqual(sign_img.size, (256, 256))
        px = np.asarray(sign_img)
        # Red border ring present near top edge
        self.assertGreater(int(px[14, 128, 0]), int(px[14, 128, 1]) + 80)

        # Mesh bake emits wall prisms & DE:265 sign
        mb = placement._MeshBuilder(["m0", "m1"], origin=(0.0, 0.0, 0.0))
        rail_and_landmarks.bake(mb, plan, _flat_ground, uv_map={furniture_de.FURNITURE_SWATCH_KEY: (0.0, 0.0, 1.0, 1.0)})
        self.assertGreater(len(mb.tris), 40)

    def test_fast_pass_and_de_rail_groups(self):
        frame = geodesy.EnuFrame(*self.MUNICH, 0.0)
        md = _FakeMD({})
        plan = rail_and_landmarks.plan_rail_and_landmarks(md, frame, self.BOX, [], _flat_ground, fast_pass=True)
        self.assertFalse(plan.has_any)
        self.assertIn("catmast_eu", rail_and_landmarks.DE_RAIL_GROUPS)
        self.assertIn("pylon", rail_and_landmarks.DE_RAIL_GROUPS)
        self.assertIn("de_telecom_mast", rail_and_landmarks.DE_RAIL_GROUPS)


if __name__ == "__main__":
    unittest.main()
