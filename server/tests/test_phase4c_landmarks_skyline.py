"""Phase 4C tests: Architectural Landmark & Skyline Generators + Double-Mesh Cleanup."""

from __future__ import annotations

import json
import math
import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)
import re
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.abspath(os.path.join(TESTS_DIR, ".."))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import buildings as bld  # noqa: E402
import geodesy  # noqa: E402
import landmark_mesh  # noqa: E402
import mapgeom  # noqa: E402
import shells  # noqa: E402
import worldprops as wp  # noqa: E402
from de_street_enhancer import facade_style  # noqa: E402
from de_street_enhancer import landmarks_de  # noqa: E402
from de_street_enhancer import rail_and_landmarks  # noqa: E402
from de_street_enhancer import town_edge_de  # noqa: E402


def setUpModule():
    borderfixtures.require()


def _rect(x0: float, y0: float, w: float, h: float) -> np.ndarray:
    return np.array([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]], dtype=np.float64)


def _circle(cx: float, cy: float, r: float, n: int = 16) -> np.ndarray:
    a = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    return np.column_stack((cx + r * np.cos(a), cy + r * np.sin(a)))


def _flat_elev(la, lo):
    return np.zeros(np.shape(la), dtype=np.float64)


def _flat_ground(xs, ys):
    return np.zeros(len(np.asarray(xs).reshape(-1)), dtype=np.float64)


def _make_features(frame, layer_name: str, entries: list[tuple]):
    """entries: [(fid, kind_int, cls, xy_array, tags_dict, extra_attrs_dict)]"""
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    ids, kinds, classes, tags_list = [], [], [], []
    extra_keys = sorted({k for *_r, ex in entries for k in ex})
    extras = {k: [] for k in extra_keys}
    for fid, kind_int, cls, xy, tags, ex in entries:
        arr = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
        la, lo, _ = frame.enu_to_geodetic(arr[:, 0], arr[:, 1], np.zeros(len(arr)))
        lonlat_parts.append(np.column_stack((lo, la)))
        coord_off.append(coord_off[-1] + len(arr))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
        ids.append(fid)
        kinds.append(kind_int)
        classes.append(cls)
        tags_list.append(json.dumps(tags) if isinstance(tags, dict) else str(tags))
        for k in extra_keys:
            extras[k].append(ex.get(k))
    attrs = {
        "class": np.array(classes, dtype=object),
        "tags": np.array(tags_list, dtype=object),
    }
    for k, vals in extras.items():
        if any(isinstance(v, str) for v in vals):
            attrs[k] = np.array(["" if v is None else str(v) for v in vals], object)
        else:
            attrs[k] = np.array([np.nan if v is None else float(v) for v in vals], np.float64)
    return mapgeom.Features(
        layer=layer_name,
        ids=np.array(ids, dtype=object),
        kind=np.array(kinds, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts, axis=0) if lonlat_parts else np.zeros((0, 2), dtype=np.float64),
        attrs=attrs,
    )


class _FakeMD:
    def __init__(self, layers_by_name):
        self.layers_by_name = layers_by_name

    def has(self, _key, layer):
        return layer in self.layers_by_name

    def warm(self, *_a, **_kw):
        pass

    def cell(self, _key, layers=(), kind="demand"):
        out = {ln: self.layers_by_name[ln] for ln in layers if ln in self.layers_by_name}
        return SimpleNamespace(layers=out)


class SpecAndConstantsTest(unittest.TestCase):
    def test_spec_slots_shop_classes_roof_aliases_and_interior_subtype(self):
        for slot in ("lm_kind", "lm_meta", "interior_subtype"):
            self.assertIn(slot, bld.Spec.__slots__)
        self.assertNotIn("civic", bld.SHOP_CLASSES)
        self.assertIn("conical", bld.ROOF_ALIASES)
        self.assertIn("sawtooth", bld.ROOF_ALIASES)
        self.assertEqual(bld.ROOF_ALIASES["sawtooth"], "sawtooth")

        sp = bld.Spec(ring=_rect(0, 0, 10, 10), cls="office", interior_subtype=6)
        self.assertEqual(bld._interior_subtype(sp), 6)


class LandmarkGeneratorsTest(unittest.TestCase):
    MUNICH = (48.1372, 11.5755)
    HANOVER = (52.3759, 9.7320)
    ROME = (41.8890, 12.4690)

    def test_church_steeple_priority_and_geometry(self):
        ring = _rect(0.0, 0.0, 28.0, 14.0)
        # 1. Explicit roof:shape overrides denomination and region
        s_north_onion = bld.plan(ring, {"class": "church", "roof_shape": "onion", "denomination": "lutheran"}, 0, *self.HANOVER)
        self.assertEqual(s_north_onion.lm_kind, "church")
        self.assertEqual(s_north_onion.steeple, "onion")

        s_south_spire = bld.plan(ring, {"class": "church", "roof_shape": "pyramidal", "denomination": "catholic"}, 0, *self.MUNICH)
        self.assertEqual(s_south_spire.steeple, "spire")

        # 2. Denomination overrides region when roof:shape absent
        s_munich_luth = bld.plan(ring, {"class": "church", "denomination": "lutheran"}, 0, *self.MUNICH)
        self.assertEqual(s_munich_luth.steeple, "spire")

        # 3. Regional default
        s_munich = bld.plan(ring, {"class": "church"}, 0, *self.MUNICH)
        self.assertEqual(s_munich.steeple, "onion")
        s_hanover = bld.plan(ring, {"class": "church"}, 0, *self.HANOVER)
        self.assertEqual(s_hanover.steeple, "spire")

        # Build LOD0, LOD1, collision, and skyline for onion & spire churches
        for sp in (s_munich, s_hanover):
            P0, _uv0, T0, M0, mats0, C0 = bld.build([(sp, 0.0, 0.0)], lite=False)
            P1, _uv1, T1, M1, mats1, _C1 = bld.build([(sp, 0.0, 0.0)], lite=True)
            self.assertEqual(mats0, bld.MATERIALS)
            self.assertEqual(mats1, bld.MATERIALS)
            self.assertGreater(len(P0), len(P1))
            self.assertIn(bld.MATERIALS.index(bld.LANDMARK_DIAL), set(M0.tolist()), "4-face glowing clock dial")
            self.assertTrue(np.isfinite(P0).all())
            self.assertIsNotNone(bld.collision_mesh([(sp, 0.0, 0.0)]))
            # Skyline
            (Ps, _uvs, Ts, _Ms, _matss, _Cs), = bld._sky_mesh([(sp, 0.0, 0.0)])
            self.assertLess(len(Ps), len(P1))
            self.assertLessEqual(len(Ps), 90)
            self.assertGreater(float(Ps[:, 2].max()), 20.0)

    def test_all_landmark_kinds_lod0_lod1_and_skyline(self):
        cases = [
            ("townhall", _rect(0, 0, 24, 14), {"class": "townhall", "height": 11.0}, self.MUNICH),
            ("castle", _rect(0, 0, 32, 24), {"class": "castle", "historic": "castle", "height": 14.0}, self.HANOVER),
            ("palace", _rect(0, 0, 42, 18), {"class": "palace", "historic": "palace", "height": 14.0}, self.HANOVER),
            ("ruins", _rect(0, 0, 20, 16), {"class": "ruins", "historic": "ruins", "height": 9.0}, self.HANOVER),
            ("fire_station", _rect(0, 0, 22, 12), {"class": "fire_station", "amenity": "fire_station", "height": 6.0}, self.MUNICH),
            ("school", _rect(0, 0, 34, 16), {"class": "school", "amenity": "school", "height": 10.0}, self.HANOVER),
            ("hospital", _rect(0, 0, 40, 22), {"class": "hospital", "amenity": "hospital", "height": 16.0, "roof_shape": "flat"}, self.HANOVER),
            ("train_station", _rect(0, 0, 32, 12), {"class": "train_station", "railway": "station", "height": 9.0}, self.MUNICH),
            ("sports_hall", _rect(0, 0, 36, 22), {"class": "sports_hall", "leisure": "sports_hall", "height": 8.0}, self.HANOVER),
            ("stadium", _circle(0, 0, 38, n=16), {"class": "stadium", "leisure": "stadium", "height": 14.0}, self.HANOVER),
            ("industrial", _rect(0, 0, 40, 20), {"class": "industrial", "height": 8.0, "roof_shape": "sawtooth"}, self.HANOVER),
            ("hangar", _rect(0, 0, 34, 22), {"class": "hangar", "height": 10.0, "roof_shape": "round"}, self.HANOVER),
            ("farm", _rect(0, 0, 22, 12), {"class": "farm", "height": 7.0}, self.MUNICH),
            ("silo", _circle(0, 0, 4.5, n=12), {"class": "silo", "height": 18.0}, self.HANOVER),
            ("greenhouse", _rect(0, 0, 30, 18), {"class": "greenhouse", "height": 6.0}, self.HANOVER),
            ("tower", _circle(0, 0, 3.5, n=12), {"class": "tower", "tower:type": "bell_tower", "height": 22.0}, self.MUNICH),
        ]
        for expected_kind, ring, attrs, (lat, lon) in cases:
            sp = bld.plan(ring, attrs, 0, lat, lon)
            self.assertEqual(sp.lm_kind, expected_kind, f"{attrs} -> {sp.lm_kind}")
            if expected_kind == "silo":
                self.assertEqual(sp.cls, "tank")
            P0, _uv0, T0, M0, mats0, C0 = bld.build([(sp, 0.0, 0.0)], lite=False)
            P1, _uv1, T1, M1, mats1, _C1 = bld.build([(sp, 0.0, 0.0)], lite=True)
            self.assertEqual(mats0, bld.MATERIALS)
            self.assertEqual(mats1, bld.MATERIALS)
            self.assertGreater(len(P0), 10, expected_kind)
            self.assertGreater(len(T0), 4, expected_kind)
            self.assertTrue(np.isfinite(P0).all(), expected_kind)
            self.assertTrue(np.isfinite(P1).all(), expected_kind)
            # Check specific hallmark features
            if expected_kind == "fire_station":
                red_bays = (C0[:, 0] >= 155) & (C0[:, 1] <= 45) & (C0[:, 2] <= 45)
                self.assertTrue(red_bays.any(), "fire_station red bays")
                self.assertIn(bld.MATERIALS.index(bld.GLASSHOUSE), set(M0.tolist()), "fire_station transom glazing")
                self.assertGreater(float(P0[:, 2].max()), 10.0, "Schlauchturm height")
            elif expected_kind == "hospital":
                white_h = (C0[:, 0] >= 220) & (C0[:, 1] >= 220) & (C0[:, 2] >= 220)
                self.assertTrue(white_h.any(), "hospital rooftop H helipad")
                self.assertGreater(float(P0[:, 2].max()), 16.3)
            elif expected_kind in ("townhall", "train_station"):
                self.assertIn(bld.MATERIALS.index(bld.LANDMARK_DIAL), set(M0.tolist()), expected_kind)
            elif expected_kind == "silo":
                # 30 deg overhanging cone: apex over z_eave
                self.assertGreater(float(P0[:, 2].max()), float(sp.height) + 2.0)

            # Skyline mesh lightweight check
            (Ps, _uvs, Ts, _Ms, _matss, _Cs), = bld._sky_mesh([(sp, 0.0, 0.0)])
            self.assertTrue(np.isfinite(Ps).all(), expected_kind)
            self.assertGreaterEqual(len(Ps), 20, expected_kind)
            self.assertLessEqual(len(Ps), 90, f"{expected_kind} skyline verts={len(Ps)}")
            # Watertight closing check
            with mock.patch.object(shells, "ON", True):
                closed = bld.build([(sp, 0.0, 0.0)], lite=False)
                self.assertIsNotNone(closed, expected_kind)

    def test_point_silo_and_tower_rings_12gon_synthesis(self):
        frame = geodesy.EnuFrame(48.1372, 11.5755)
        infra = _make_features(
            frame,
            "infrastructure",
            [
                ("silo_pt", mapgeom.POINT, "silo", [[60.0, 80.0]], {"man_made": "silo", "height": "24"}, {}),
                ("twr_pt", mapgeom.POINT, "tower", [[120.0, 80.0]], {"man_made": "tower", "tower:type": "bell_tower", "height": "28"}, {}),
                ("comm_pt", mapgeom.POINT, "communication_tower", [[160.0, 80.0]], {"tower:type": "communication"}, {}),
            ],
        )
        tanks = bld.tank_rings(frame, [infra], 0.0, 0.0)
        self.assertEqual(len(tanks), 1)
        self.assertEqual(len(tanks[0][0]) - 1, 12, "12-gon point silo synthesis")
        self.assertEqual(tanks[0][1]["class"], "silo")

        towers = bld.tower_rings(frame, [infra], 0.0, 0.0)
        self.assertEqual(len(towers), 1)
        self.assertEqual(len(towers[0][0]) - 1, 12, "12-gon point tower synthesis")
        self.assertEqual(towers[0][1]["tower:type"], "bell_tower")

        items = bld.tile_buildings(frame, 0.0, 0.0, 256.0, 256.0, [], _flat_elev, tanks=tanks, towers=towers)
        kinds = {sp.lm_kind for sp, _, _ in items}
        self.assertIn("silo", kinds)
        self.assertIn("tower", kinds)

        # Also point silo directly inside buildings layer
        blds_pt = _make_features(
            frame,
            "buildings",
            [
                ("b_silo_pt", mapgeom.POINT, "silo", [[80.0, 140.0]], {"man_made": "silo", "height": "20"}, {}),
            ],
        )
        items_b = bld.tile_buildings(frame, 0.0, 0.0, 256.0, 256.0, [blds_pt], _flat_elev)
        self.assertEqual(len(items_b), 1)
        self.assertEqual(items_b[0][0].lm_kind, "silo")
        self.assertEqual(len(items_b[0][0].ring), 12)


class SkylinePersistenceTest(unittest.TestCase):
    def test_sky_simplify_preserves_steeple_lm_kind_and_roofs(self):
        ch = bld.plan(_rect(0, 0, 26, 12), {"class": "church"}, 0, 48.1372, 11.5755)
        silo = bld.plan(_circle(50, 50, 4.5, n=12), {"class": "silo", "height": 20.0}, 0, 48.1372, 11.5755)
        ind = bld.plan(_rect(100, 0, 30, 18), {"class": "industrial", "roof_shape": "sawtooth", "height": 9.0}, 0, 48.1372, 11.5755)
        out = bld._sky_simplify([(ch, 0.0, 0.0), (silo, 0.0, 0.0), (ind, 0.0, 0.0)], copy=True)
        self.assertEqual(out[0][0].steeple, "onion")
        self.assertEqual(out[0][0].lm_kind, "church")
        self.assertEqual(out[1][0].lm_kind, "silo")
        self.assertEqual(len(out[1][0].ring), 12)
        self.assertEqual(out[2][0].roof, "sawtooth")

    def test_pack_meshes_excludes_lm_kind_from_boxy(self):
        ch = bld.plan(_rect(0, 0, 26, 12), {"class": "church", "height": 14.0}, 0, 48.1372, 11.5755)
        hosp = bld.plan(_rect(40, 0, 30, 18), {"class": "hospital", "roof_shape": "flat", "height": 16.0}, 0, 48.1372, 11.5755)
        lite = bld.pack_meshes([(ch, 0.0, 0.0), (hosp, 0.0, 0.0)], style="lite")
        sky = bld.pack_meshes([(ch, 0.0, 0.0), (hosp, 0.0, 0.0)], style="sky")
        # Neither should be converted to SKY_WALL_DAY because lm_kind is excluded from boxy()
        day_mi = bld.MATERIALS.index(bld.SKY_WALL_DAY)
        self.assertFalse(any((np.asarray(m[3]) == day_mi).any() for m in sky))
        self.assertEqual(sum(len(m[0]) for m in sky), sum(len(m[0]) for m in lite))

    def test_sky_items_landmark_parts_min_top_and_40m_priority(self):
        frame = geodesy.EnuFrame(48.1372, 11.5755)
        # Village church with 14 m nave + 28 m tower part (below 150 m, above 22 m)
        blds = _make_features(
            frame,
            "buildings",
            [
                ("ch_1", mapgeom.POLYGON, "church", [[10, 10], [36, 10], [36, 24], [10, 24], [10, 10]], {}, {"height": 28.0}),
                ("blk_1", mapgeom.POLYGON, "apartments", [[100, 100], [140, 100], [140, 130], [100, 130], [100, 100]], {}, {"height": 50.0}),
            ],
        )
        parts = _make_features(
            frame,
            "building_parts",
            [
                ("p_nave", mapgeom.POLYGON, "", [[10, 10], [30, 10], [30, 24], [10, 24], [10, 10]], {}, {"building_id": "ch_1", "height": 14.0}),
                ("p_twr", mapgeom.POLYGON, "", [[30, 12], [36, 12], [36, 22], [30, 22], [30, 12]], {}, {"building_id": "ch_1", "height": 28.0}),
            ],
        )
        md = _FakeMD({"buildings": blds, "building_parts": parts, "roads": _make_features(frame, "roads", [])})
        picked, _lamps = bld.sky_items(frame, (0.0, 0.0, 256.0, 256.0), ["k0"], md, _flat_elev)
        # Church tower (28 m + 40 m priority = 68 m) sorts ahead of 50 m apartments block!
        self.assertEqual(len(picked), 3)
        self.assertEqual(picked[0][0].cls, "church")
        self.assertAlmostEqual(float(picked[0][0].height), 28.0, delta=0.5)


class DoubleMeshCleanupTest(unittest.TestCase):
    MUNICH = (48.1372, 11.5755)
    PITTSBURGH = (40.44, -80.00)

    def test_deleted_fire_doors_and_industrial_doors(self):
        self.assertFalse(hasattr(landmarks_de, "FireBayDoorItem"))
        self.assertFalse(hasattr(landmarks_de, "_plan_fire_doors_for_spec"))
        self.assertFalse(hasattr(town_edge_de, "IndustrialDoorItem"))
        self.assertFalse(hasattr(town_edge_de, "_plan_industrial_doors"))

    def test_rail_platforms_and_shelters_deduplicated_and_telecom_promoted(self):
        frame = geodesy.EnuFrame(*self.MUNICH)
        box = (-128.0, -128.0, 128.0, 128.0)
        infra = _make_features(
            frame,
            "infrastructure",
            [
                ("p1", mapgeom.POLYGON, "platform", [[-30, 6], [30, 6], [30, 10], [-30, 10], [-30, 6]], {"railway": "platform", "name": "Halt"}, {}),
                ("p2", mapgeom.LINE, "platform", [[-25, 8], [25, 8]], {"railway": "platform"}, {}),
                ("mast1", mapgeom.POINT, "mast", [[50, -50]], {"man_made": "mast", "tower:type": "communication", "height": "42"}, {}),
            ],
        )
        md = _FakeMD({"infrastructure": infra})
        existing_props = [["busshelter_it", 0.0, 9.0, 0.0, 0.0, 1.0, 3.11, 0.0]]
        plan = rail_and_landmarks.plan_rail_and_landmarks(md, frame, box, [], _flat_ground, existing_props=existing_props)
        self.assertEqual(len(plan.platforms), 1, "overlapping explicit platforms within 12 m merged")
        self.assertEqual(sum(1 for r in plan.prop_rows if r[0] == rail_and_landmarks.SHELTER_GROUP), 0, "busshelter deduplicated within 15 m")
        self.assertEqual(sum(1 for r in plan.prop_rows if r[0] == rail_and_landmarks.TELECOM_MAST_GROUP), 1)
        self.assertEqual(rail_and_landmarks.DE_RAIL_GROUPS[rail_and_landmarks.TELECOM_MAST_GROUP]["group_max_m"], 2000)

        trees_lua_path = os.path.join(REPO_ROOT, "mod", "beamng_earth", "lua", "ge", "extensions", "beamngEarth", "trees.lua")
        with open(trees_lua_path, "r", encoding="utf-8") as fh:
            lua_src = fh.read()
        self.assertIn("M.CATALOG.de_telecom_mast", lua_src)
        self.assertIn("M.GROUP_MAX_M.de_telecom_mast = 2000", lua_src)
        self.assertIn("de_telecom_mast = true", lua_src)

    def test_worldprops_suppresses_barn_and_celltower_in_de_only(self):
        for lat, lon, expect_rows in ((*self.MUNICH, 0), (*self.PITTSBURGH, 2)):
            frame = geodesy.EnuFrame(lat, lon)
            infra = _make_features(
                frame,
                "infrastructure",
                [("c1", mapgeom.POINT, "communication_tower", [[100.0, 100.0]], {}, {})],
            )
            blds = _make_features(
                frame,
                "buildings",
                [("b1", mapgeom.POLYGON, "barn", [[74.82, 36.68], [85.18, 36.68], [85.18, 43.32], [74.82, 43.32], [74.82, 36.68]], {}, {})],
            )
            md = _FakeMD({"infrastructure": infra, "buildings": blds})
            rows, _skip = wp.tile_props(frame, 0, 0, md, _flat_elev)
            got = [r for r in rows if r[0] in ("celltower", "barn")]
            self.assertEqual(len(got), expect_rows, f"lat={lat} lon={lon} -> {got}")

    def test_facade_style_skips_balconies_and_clerestories_for_lm_kind(self):
        sp = bld.plan(_rect(0, 0, 24, 14), {"class": "school", "amenity": "school", "height": 8.0}, 0, *self.MUNICH)
        self.assertEqual(sp.lm_kind, "school")
        sp.door = (0, 12.0)
        m = bld.Mesh()
        mat_idx = bld._Looks(sp.seed)
        facade_style._add_entrance_canopy_and_balconies(m, sp, 0.0, 0.0, 8.0, mat_idx)
        facade_style._add_clerestory_windows(m, sp, 0.0, 0.0, 8.0)
        self.assertEqual(m.n, 0, "facade_style must skip canopy/balcony/clerestory when spec.lm_kind is set")


if __name__ == "__main__":
    unittest.main()
