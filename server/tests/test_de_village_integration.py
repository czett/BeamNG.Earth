"""End-to-end integration tests for German (DE) village & street-level immersion."""

import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.abspath(os.path.join(TESTS_DIR, ".."))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import buildings  # noqa: E402
import cdae  # noqa: E402
import de_enhancer  # noqa: E402
import fast  # noqa: E402
import fences  # noqa: E402
import geodesy  # noqa: E402
import mapgeom  # noqa: E402
import regionalmarkers  # noqa: E402
import roadsigns  # noqa: E402
import roads as roadsmod  # noqa: E402
import townentry  # noqa: E402
from de_street_enhancer import classifier, sto_signs  # noqa: E402

MUNICH = (48.1351, 11.5820)
HALLERTAU = borderfixtures.SCHROBENHAUSEN
BARBING = (49.02, 12.16)


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.full(len(np.asarray(x).reshape(-1)), 500.0, dtype=np.float64)


def _flat_elev(la, lo):
    return np.full(np.shape(la), 500.0, dtype=np.float64)


def _poly_features(frame, layer, polys, *, cls_list=None, tags_list=None, ids=None):
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    for ring in polys:
        pts = np.asarray(ring, dtype=np.float64)
        la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(len(pts)))
        lonlat_parts.append(np.column_stack([lo, la]))
        coord_off.append(coord_off[-1] + len(pts))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
    n = len(polys)
    attrs = {}
    if cls_list is not None:
        attrs["class"] = np.array(cls_list, dtype=object)
    if tags_list is not None:
        attrs["tags"] = np.array([json.dumps(t) if isinstance(t, dict) else t for t in tags_list], dtype=object)
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.POLYGON, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts) if lonlat_parts else np.zeros((0, 2), dtype=np.float64),
        attrs=attrs,
        rules={},
    )


def _line_features(frame, layer, lines, *, cls_list=None, sub_list=None, tags_list=None, ids=None):
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    for ln in lines:
        pts = np.asarray(ln, dtype=np.float64)
        la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(len(pts)))
        lonlat_parts.append(np.column_stack([lo, la]))
        coord_off.append(coord_off[-1] + len(pts))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
    n = len(lines)
    attrs = {}
    if cls_list is not None:
        attrs["class"] = np.array(cls_list, dtype=object)
    if sub_list is not None:
        attrs["subtype"] = np.array(sub_list, dtype=object)
    if tags_list is not None:
        attrs["tags"] = np.array([json.dumps(t) if isinstance(t, dict) else t for t in tags_list], dtype=object)
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.LINE, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts) if lonlat_parts else np.zeros((0, 2), dtype=np.float64),
        attrs=attrs,
        rules={},
    )


def _point_features(frame, layer, pts_tags, *, cls_list=None, names=None, ids=None):
    n = len(pts_tags)
    pts = np.array([[x, y] for x, y, _ in pts_tags], dtype=np.float64)
    la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(n))
    attrs = {
        "class": np.array(cls_list or ["poi"] * n, dtype=object),
        "tags": np.array([json.dumps(t) for _, _, t in pts_tags], dtype=object),
    }
    if names is not None:
        attrs["name"] = np.array(names, dtype=object)
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.POINT, dtype=np.uint8),
        part_off=np.arange(n + 1, dtype=np.int64),
        ring_off=np.arange(n + 1, dtype=np.int64),
        coord_off=np.arange(n + 1, dtype=np.int64),
        lonlat=np.column_stack([lo, la]),
        attrs=attrs,
        rules={},
    )


def _places_features(frame, poi_rows):
    n = len(poi_rows)
    lonlat = np.array(
        [frame.enu_to_geodetic(px, py, 0.0)[1::-1] for _, px, py, *_ in poi_rows],
        dtype=np.float64,
    )
    return mapgeom.Features(
        layer="places",
        ids=np.array([r[0] for r in poi_rows], dtype=object),
        kind=np.full(n, mapgeom.POINT, dtype=np.int8),
        part_off=np.arange(n + 1, dtype=np.int64),
        ring_off=np.arange(n + 1, dtype=np.int64),
        coord_off=np.arange(n + 1, dtype=np.int64),
        lonlat=lonlat,
        attrs={
            "operating_status": np.array(["open"] * n, dtype=object),
            "brand_wikidata": np.array([r[3] for r in poi_rows], dtype=object),
            "brand_name": np.array([r[4] for r in poi_rows], dtype=object),
            "name": np.array([r[5] for r in poi_rows], dtype=object),
            "basic_category": np.array([r[6] for r in poi_rows], dtype=object),
            "taxonomy": np.array([r[6] for r in poi_rows], dtype=object),
            "confidence": np.array([0.95] * n, dtype=np.float64),
        },
        rules={},
    )


def _fake_md(layers_by_name):
    return types.SimpleNamespace(
        cell=lambda _k, layers=(), kind="demand": types.SimpleNamespace(
            layers={name: layers_by_name.get(name) for name in layers if layers_by_name.get(name) is not None}
        )
    )


class DeVillageIntegrationTest(unittest.TestCase):
    def test_a_edeka_poi_on_pitched_building_spawns_deshops_and_defaces_material(self):
        frame = geodesy.EnuFrame(*MUNICH)
        box = roadsmod.tile_bbox(0, 0)
        ring = np.array([[40.0, 50.0], [60.0, 50.0], [60.0, 64.0], [40.0, 64.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=2, floor_h=2.8, height=5.6,
            roof="gable", cls="", shop=False, seed=0.25,
            sign=None, front=None, street=(0,), min_h=0.0,
        )
        road_line = np.array([[10.0, 44.0], [90.0, 44.0]], dtype=np.float64)
        md = _fake_md({
            "places": _places_features(frame, [("poi_edeka", 50.0, 56.0, "Q701755", "EDEKA", "EDEKA Dorfmarkt", "supermarket")]),
            "roads": _line_features(frame, "roads", [road_line], cls_list=["residential"]),
        })
        items = [(spec, 500.0, 500.0)]

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            pois = classifier.load_tile_pois(md, frame, [(0, 0)], box[0], box[1], box=box)
            targets, _ = classifier.classify_commercial_buildings(
                items, pois, frame, box[0], box[1], box=box, roads=[road_line]
            )
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0].spec_brand.key, "edeka")

            de_faces, deshops_blob, sup = de_enhancer.prepare_shops(
                md, frame, 0, 0, items, tmp, "/temp/beamngEarth/s1"
            )
            self.assertIsNotNone(de_faces)
            self.assertIsNotNone(deshops_blob)
            self.assertGreater(len(deshops_blob), 0)
            self.assertIn(id(spec), sup)

            roadsmod.write_tile(
                tmp, "/temp/beamngEarth/s1", 1, 0, 0, [],
                de_shops=deshops_blob, de_faces=de_faces,
            )
            data = json.loads(Path(tmp, "roads_1_0_0.json").read_text(encoding="utf-8"))
            self.assertIn("deshops", data)
            self.assertIn("deFaces", data)
            sh_mats = [k for k in data["deFaces"] if k.startswith("bne_de_sh_")]
            self.assertEqual(len(sh_mats), 1)
            sh_mat = sh_mats[0]
            self.assertTrue(data["deFaces"][sh_mat]["emissive"])
            self.assertEqual(data["deFaces"][sh_mat]["nits"], 35)

            cdae_name = Path(data["deshops"]["shape"]).name
            decoded = cdae.decode(Path(tmp, cdae_name).read_bytes())
            self.assertIn(sh_mat, [m["name"] for m in decoded["materials"]])

    def test_b_write_tile_de_churches_round_trips_and_coexists_with_destreets_deshops_defaces(self):
        frame = geodesy.EnuFrame(*MUNICH)
        box = roadsmod.tile_bbox(0, 0)
        shop_ring = np.array([[40.0, 50.0], [60.0, 50.0], [60.0, 64.0], [40.0, 64.0]], dtype=np.float64)
        shop_spec = buildings.Spec(
            ring=shop_ring, floors=2, floor_h=2.8, height=5.6,
            roof="gable", cls="", shop=False, seed=0.25,
            sign=None, front=None, street=(0,), min_h=0.0,
        )
        church_ring = np.array([[130.0, 120.0], [150.0, 120.0], [150.0, 136.0], [130.0, 136.0]], dtype=np.float64)
        church_spec = buildings.Spec(
            ring=church_ring, floors=3, floor_h=4.0, height=18.0,
            roof="gable", cls="church", shop=False, seed=0.11,
            sign=None, front=None, street=(), min_h=0.0, steeple=True,
        )
        road_line = np.array([[10.0, 44.0], [200.0, 44.0]], dtype=np.float64)
        road_pts = np.array([[10.0, 44.0, 500.0], [200.0, 44.0, 500.0]], dtype=np.float64)
        road_spec = roadsmod.Spec(width=6.5, kind="paved", urban=True, cls="residential", oneway=False, walk=True)
        near_roads = [("r_main", road_spec, road_pts, MUNICH[1])]

        md = _fake_md({
            "places": _places_features(frame, [("poi_edeka", 50.0, 56.0, "Q701755", "EDEKA", "EDEKA", "supermarket")]),
            "roads": _line_features(frame, "roads", [road_line], cls_list=["residential"]),
            "infrastructure": _point_features(
                frame, "infrastructure", [(100.0, 90.0, {"man_made": "maypole"})], cls_list=["maypole"]
            ),
        })
        items = [(shop_spec, 500.0, 500.0), (church_spec, 500.0, 500.0)]
        props = []
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            vfs = "/temp/beamngEarth/s1"
            de_faces, deshops_blob, _ = de_enhancer.prepare_shops(md, frame, 0, 0, items, tmp, vfs)
            st_face, destreets_blob, yard_rows, church_bells = de_enhancer.finish_streets_and_yards(
                md, frame, 0, 0, box, near_roads, {"r_main": "Dorfstraße"}, props,
                None, items, [], [], [shop_ring, church_ring], _flat_ground, tmp, vfs,
            )
            self.assertGreater(len(church_bells), 0)
            self.assertIsNotNone(destreets_blob)
            self.assertIsNotNone(deshops_blob)
            all_faces = dict(de_faces or {})
            if st_face:
                all_faces.update(st_face)

            roadsmod.write_tile(
                tmp, vfs, 1, 0, 0, [],
                props=props + yard_rows,
                de_streets=destreets_blob,
                de_shops=deshops_blob,
                de_faces=all_faces,
                de_churches=church_bells,
            )
            data = json.loads(Path(tmp, "roads_1_0_0.json").read_text(encoding="utf-8"))
            self.assertEqual(data["deChurches"], church_bells)
            self.assertIn("destreets", data)
            self.assertIn("deshops", data)
            self.assertIn("deFaces", data)
            self.assertTrue(any(k.startswith("bne_de_sh_") for k in data["deFaces"]))
            self.assertTrue(any(k.startswith("bne_de_st_") for k in data["deFaces"]))
            self.assertGreater(len(cdae.decode(Path(tmp, Path(data["destreets"]["shape"]).name).read_bytes())["meshes"]), 0)
            self.assertGreater(len(cdae.decode(Path(tmp, Path(data["deshops"]["shape"]).name).read_bytes())["meshes"]), 0)

    def test_c_town_sign_material_params_and_no_sign_emissive_nits(self):
        spec = townentry.de_face_spec()
        self.assertEqual(spec["yellow"], (229, 180, 0))
        self.assertAlmostEqual(spec["material"]["roughnessFactor"], 0.48, places=2)
        self.assertEqual(spec["material"]["emissiveFactor"], (0.0, 0.0, 0.0))
        self.assertLessEqual(spec["material"]["emissiveIntensityNits"], 0.0)

        lua_path = Path(REPO_ROOT, "mod/beamng_earth/lua/ge/extensions/beamngEarth/townsigns.lua")
        lua_text = lua_path.read_text(encoding="utf-8")
        self.assertRegex(lua_text, r"\{\s*'roughnessFactor'\s*,\s*'0\.48'\s*\}")
        self.assertRegex(lua_text, r"\{\s*'emissiveFactor'\s*,\s*'0 0 0'\s*\}")

        mat_files = [
            Path(REPO_ROOT, "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/regional_signs/main.materials.json"),
            Path(REPO_ROOT, "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/sign_speed.materials.json"),
        ]
        for mf in mat_files:
            raw = json.loads(mf.read_text(encoding="utf-8"))
            for mat_name, mat_def in raw.items():
                if not isinstance(mat_def, dict):
                    continue
                self.assertLessEqual(float(mat_def.get("emissiveIntensityNits", 0.0)), 0.0, f"{mf}:{mat_name}")
                for st in mat_def.get("Stages", ()):
                    if isinstance(st, dict):
                        self.assertLessEqual(float(st.get("emissiveIntensityNits", 0.0)), 0.0, f"{mf}:{mat_name}")

    def test_d_landscape_props_and_sto_signs_and_fences_hedge_dedup(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = roadsmod.tile_bbox(0, 0)

        hop_poly = [(10.0, 10.0), (70.0, 10.0), (70.0, 60.0), (10.0, 60.0), (10.0, 10.0)]
        stream_line = [(10.0, 90.0), (160.0, 90.0)]

        # Road with level_crossing, road with noexit=yes, living_street, and sharp rural curve (all inside 256x256 tile)
        xing_road = [(210.0, 20.0), (210.0, 230.0)]
        rail_line = [(170.0, 130.0), (250.0, 130.0)]
        dead_road = [(20.0, 135.0), (100.0, 135.0)]
        liv_road = [(20.0, 170.0), (100.0, 170.0)]
        ang = np.linspace(0.0, math.radians(120.0), 25)
        curve_pts = np.column_stack([150.0 + 35.0 * np.cos(ang), 195.0 + 35.0 * np.sin(ang)])

        # Also a house + front-yard hedge + overlapping mapped OSM barrier=hedge for dedup test
        house_ring = np.array([[20.0, 222.0], [32.0, 222.0], [32.0, 232.0], [20.0, 232.0]], dtype=np.float64)
        house_road = np.array([[10.0, 212.0], [50.0, 212.0]], dtype=np.float64)
        mapped_hedge = np.array([[20.0, 217.5], [32.0, 217.5]], dtype=np.float64)

        r_layer = _line_features(
            frame, "roads", [xing_road, dead_road],
            cls_list=["secondary", "residential"],
            sub_list=["road", "road"],
            tags_list=[{"highway": "secondary"}, {"highway": "residential", "noexit": "yes"}],
            ids=["r_xing", "r_dead"],
        )

        i_layer = _point_features(
            frame, "infrastructure",
            [(210.0, 130.0, {"railway": "level_crossing", "crossing:light": "yes"}),
             (100.0, 135.0, {"noexit": "yes"})],
            cls_list=["level_crossing", "noexit"],
            ids=["lc_1", "nx_1"],
        )
        # Separate line infrastructure features for fences.rows / _infra_barriers
        i_lines = _line_features(
            frame, "infrastructure", [mapped_hedge],
            cls_list=["hedge"], sub_list=["barrier"],
            tags_list=[{"barrier": "hedge"}], ids=["h_mapped"],
        )

        # Combine point + line infra via custom md cell lookup
        md = _fake_md({
            "land_use": _poly_features(frame, "land_use", [hop_poly], cls_list=["farmland"], tags_list=[{"crop": "hop"}]),
            "water": _line_features(frame, "water", [stream_line], cls_list=["stream"], sub_list=["stream"]),
            "roads": r_layer,
            "railways": _line_features(frame, "railways", [rail_line], cls_list=["rail"], sub_list=["rail"], tags_list=[{"railway": "rail"}]),
            "infrastructure": i_layer,
        })

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            l_rows = de_enhancer.build_landscape(md, frame, 0, 0, box, _flat_ground, existing_props=[])
            l_groups = {r[0] for r in l_rows}
            self.assertIn("de_hop_pole", l_groups)
            self.assertIn("de_hop_string", l_groups)
            self.assertIn("de_stream_bank", l_groups)
            self.assertIn("rrcross_eu", l_groups)

            sp_dead = roadsmod.Spec(width=5.0, kind="paved", urban=True, cls="residential", oneway=False, kmh=30.0)
            sp_liv = roadsmod.Spec(width=4.5, kind="paved", urban=True, cls="living_street", oneway=False, kmh=10.0)
            sp_curve = roadsmod.Spec(width=6.5, kind="paved", urban=False, cls="secondary", oneway=False, kmh=80.0)
            near_roads = [
                ("r_dead", sp_dead, np.column_stack([dead_road, np.full(2, 500.0)]), HALLERTAU[1]),
                ("r_liv", sp_liv, np.column_stack([liv_road, np.full(2, 500.0)]), HALLERTAU[1]),
                ("r_curve", sp_curve, np.column_stack([curve_pts, np.full(len(curve_pts), 500.0)]), HALLERTAU[1]),
            ]
            syn_nodes = sto_signs.synthetic_sign_nodes(md, frame, box, near_roads)
            codes = {n[2]["traffic_sign"] for n in syn_nodes}
            self.assertIn("DE:325.1", codes)
            self.assertIn("DE:357", codes)
            self.assertTrue(any(c.startswith("DE:625") for c in codes))

            if hasattr(fast._ef, "road_sign_mesh"):
                with mock.patch.object(roadsigns, "place", return_value=np.zeros((0, 11))):
                    built = roadsigns.build_tile(
                        md, frame, 0, 0, _flat_elev, None, country="DE", near_roads=near_roads
                    )
                self.assertIsNotNone(built)
                p, t, uv, mats, mi = built
                self.assertGreater(len(t), 0)
                self.assertIn("bne_signs_" + roadsigns.system("DE")["atlas"], mats)

                # Also exercise roadsigns.build_tile deriving near_roads from `context` (real signstream path)
                import signroads
                ctx_feats = _line_features(
                    frame, "roads", [curve_pts, liv_road],
                    cls_list=["secondary", "living_street"],
                    sub_list=["road", "road"],
                    ids=["ctx_curve", "ctx_liv"],
                )
                ctx = signroads.Context(lambda _k: ctx_feats)
                with mock.patch.object(roadsigns, "place", return_value=np.zeros((0, 11))):
                    built_ctx = roadsigns.build_tile(
                        md, frame, 0, 0, _flat_elev, ctx, country="DE"
                    )
                self.assertIsNotNone(built_ctx)
                self.assertGreater(len(built_ctx[1]), 0)

            # Regional markers: DE rural trunk & trunk_link reach delineators.place
            trunk_spec = roadsmod.Spec(width=7.0, kind="paved", urban=False, cls="trunk", oneway=False, link=False)
            link_spec = roadsmod.Spec(width=7.0, kind="paved", urban=False, cls="trunk", oneway=True, link=True)
            rr_de = [
                ("t1", trunk_spec, np.array([[0.0, 0.0, 0.0], [300.0, 0.0, 0.0]]), HALLERTAU[1]),
                ("tl1", link_spec, np.array([[0.0, 40.0, 0.0], [300.0, 40.0, 0.0]]), HALLERTAU[1]),
            ]
            m_de = regionalmarkers.place(rr_de, (-20.0, -50.0, 320.0, 100.0), lambda *_: "DE")
            self.assertTrue(any(r[0] == "eu_marker_de" for r in m_de))
            self.assertEqual(regionalmarkers.place(rr_de, (-20.0, -50.0, 320.0, 100.0), lambda *_: "AT"), [])

            # Fence vs DE yard hedge dedup via _infra_barriers on same tile
            md_hedge = _fake_md({"infrastructure": i_lines})
            house_spec = buildings.Spec(
                ring=house_ring, floors=2, floor_h=2.7, height=5.4,
                roof="gable", cls="detached", shop=False, seed=0.33,
                sign=None, front=0, street=(0,), min_h=0.0,
            )
            sp_hroad = roadsmod.Spec(width=6.0, kind="paved", urban=True, cls="residential", oneway=False, walk=True)
            hr = [("r_house", sp_hroad, np.column_stack([house_road, np.full(2, 500.0)]), HALLERTAU[1])]
            fence_rows = fences.rows(frame, lambda _k: i_lines, box, _flat_elev, roads=hr)
            mapped_hedges = [r for r in fence_rows if r[0] == "de_hedge"]
            self.assertGreater(len(mapped_hedges), 0)
            with tempfile.TemporaryDirectory() as tmp:
                _, _, yard_rows, _ = de_enhancer.finish_streets_and_yards(
                    md_hedge, frame, 0, 0, box, hr, {}, [], None,
                    [(house_spec, 500.0, 500.0)], [], [], [house_ring], _flat_ground, tmp, "/temp/v",
                )
            yard_hedges = [r for r in yard_rows if r[0] == "de_hedge"]
            for yh in yard_hedges:
                for mh in mapped_hedges:
                    self.assertGreaterEqual(math.hypot(yh[1] - mh[1], yh[2] - mh[2]), 2.0)

    def test_e_immersion_off_emits_zero_and_leaves_payloads_unchanged(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = roadsmod.tile_bbox(0, 0)
        ring = np.array([[40.0, 50.0], [60.0, 50.0], [60.0, 64.0], [40.0, 64.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=2, floor_h=2.8, height=5.6,
            roof="gable", cls="church", shop=False, seed=0.25,
            sign=None, front=None, street=(0,), min_h=0.0, steeple=True,
        )
        ang = np.linspace(0.0, math.radians(120.0), 25)
        curve_pts = np.column_stack([120.0 + 45.0 * np.cos(ang), 120.0 + 45.0 * np.sin(ang), np.full(len(ang), 500.0)])
        sp_curve = roadsmod.Spec(width=6.5, kind="paved", urban=False, cls="secondary", oneway=False, kmh=80.0)
        near_roads = [("r_curve", sp_curve, curve_pts, HALLERTAU[1])]
        md = _fake_md({
            "places": _places_features(frame, [("poi_edeka", 50.0, 56.0, "Q701755", "EDEKA", "EDEKA", "supermarket")]),
            "land_use": _poly_features(
                frame, "land_use",
                [[(20.0, 20.0), (90.0, 20.0), (90.0, 80.0), (20.0, 80.0), (20.0, 20.0)]],
                cls_list=["farmland"], tags_list=[{"crop": "hop"}],
            ),
            "water": _line_features(frame, "water", [[(10.0, 150.0), (200.0, 150.0)]], cls_list=["stream"], sub_list=["stream"]),
        })
        items = [(spec, 500.0, 500.0)]

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "off"}), tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(de_enhancer.enabled())
            sf, sb, sup = de_enhancer.prepare_shops(md, frame, 0, 0, items, tmp, "/temp/v")
            self.assertEqual((sf, sb, sup), (None, None, set()))
            st_f, st_b, y_rows, bells = de_enhancer.finish_streets_and_yards(
                md, frame, 0, 0, box, near_roads, {"r_curve": "Hauptstraße"}, [], None,
                items, [], [], [ring], _flat_ground, tmp, "/temp/v",
            )
            self.assertEqual((st_f, st_b, y_rows, bells), (None, None, [], []))
            self.assertEqual(de_enhancer.build_speed_cameras(md, frame, 0, 0, box, near_roads, [], _flat_ground), ([], []))
            self.assertEqual(de_enhancer.build_roadworks(md, frame, 0, 0, box, near_roads, [], _flat_ground), ([], []))
            self.assertEqual(de_enhancer.build_rest_areas(md, frame, 0, 0, box, near_roads, [], _flat_ground), [])
            self.assertEqual(de_enhancer.build_landscape(md, frame, 0, 0, box, _flat_ground), [])

            with mock.patch.object(roadsigns, "place", return_value=np.zeros((0, 11))):
                built = roadsigns.build_tile(
                    md, frame, 0, 0, _flat_elev, None, country="DE", near_roads=near_roads
                )
            self.assertIsNone(built)

            roadsmod.write_tile(
                tmp, "/temp/v", 1, 0, 0, [],
                de_streets=st_b, de_shops=sb, de_faces=sf, de_churches=bells,
            )
            data = json.loads(Path(tmp, "roads_1_0_0.json").read_text(encoding="utf-8"))
            for k in ("destreets", "deshops", "deFaces", "deSpeedCameras", "deRoadworks", "deChurches"):
                self.assertNotIn(k, data)


if __name__ == "__main__":
    unittest.main()
