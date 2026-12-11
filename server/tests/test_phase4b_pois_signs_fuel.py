"""Tests for Phase 4B: OSM+Overture POI fusion, multi-shop partitioning,
bespoke 3D signage geometries, Lua cull distances, and unified DE fuel stations & canopies.
"""

import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

import json
import math
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SERVER_DIR)
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import buildings  # noqa: E402
import cdae  # noqa: E402
import de_enhancer  # noqa: E402
import gasstations  # noqa: E402
import geodesy  # noqa: E402
import mapgeom  # noqa: E402
import osmpois  # noqa: E402
import overture  # noqa: E402
import rangeread  # noqa: E402
import roads as roadsmod  # noqa: E402
from de_street_enhancer import (  # noqa: E402
    brand_registry,
    classifier,
    fuel_station_de,
    furniture_de,
    placement,
    texture_atlas,
)


MUNICH = (48.1351, 11.5820)
SALZBURG = (47.8095, 13.0550)


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.zeros(len(np.asarray(x)), dtype=np.float64)


def _road_spec(cls="residential", width=6.5, subclass=None):
    return types.SimpleNamespace(
        width=width,
        kind="paved",
        urban=True,
        cls=cls,
        oneway=False,
        walk=True,
        subclass=subclass,
        link=False,
        median=False,
    )


def _make_places_layer(frame, poi_rows):
    if not poi_rows:
        return None
    lonlat = np.array(
        [frame.enu_to_geodetic(px, py, 0.0)[1::-1] for _, px, py, *_ in poi_rows],
        dtype=np.float64,
    )
    n = len(poi_rows)
    return mapgeom.Features(
        layer="places",
        ids=np.array([r[0] for r in poi_rows], dtype=object),
        kind=np.array([mapgeom.POINT] * n, dtype=np.int8),
        part_off=np.arange(n + 1, dtype=np.int64),
        ring_off=np.arange(n + 1, dtype=np.int64),
        coord_off=np.arange(n + 1, dtype=np.int64),
        lonlat=lonlat,
        attrs={
            "operating_status": np.array(["open"] * n, dtype=np.object_),
            "brand_wikidata": np.array([r[3] for r in poi_rows], dtype=object),
            "brand_name": np.array([r[4] for r in poi_rows], dtype=object),
            "name": np.array([r[5] for r in poi_rows], dtype=object),
            "basic_category": np.array([r[6] for r in poi_rows], dtype=object),
            "taxonomy": np.array([r[6] for r in poi_rows], dtype=object),
            "confidence": np.array([r[7] if len(r) > 7 else 0.90 for r in poi_rows], dtype=np.float64),
        },
        rules={},
    )


class TestOsmPoisAndFusion(unittest.TestCase):
    def test_osmpois_parquet_extraction_and_offline_fallback(self):
        # 1. Offline / missing md returns [] gracefully
        frame = geodesy.EnuFrame(*MUNICH)
        self.assertEqual(osmpois.load_tile_osm_pois(None, frame, [(0, 0)]), [])
        broken_md = types.SimpleNamespace(
            osm_pois_cached=lambda _k: (_ for _ in ()).throw(RuntimeError("offline")),
            cell=lambda _k, layers=(), kind="demand": (_ for _ in ()).throw(RuntimeError("offline")),
        )
        self.assertEqual(osmpois.load_tile_osm_pois(broken_md, frame, [(0, 0)]), [])

        # 2. Parquet reading via OsmPois without bloom filter reads
        try:
            import duckdb
        except ImportError:
            self.skipTest("duckdb not installed")

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "pois.parquet").replace("\\", "/")
        con = duckdb.connect()
        con.execute(
            f"""COPY (
                SELECT 101::BIGINT AS id, 'Aral' AS brand, 'Q565734' AS "brand:wikidata",
                       'Aral Tankstelle' AS name, 'fuel' AS amenity, '' AS shop, '' AS craft, '' AS office, '' AS tourism,
                       '24/7' AS opening_hours, '1.749' AS "fuel:e10", '1.809' AS "fuel:e5", '1.659' AS "fuel:diesel",
                       'yes' AS car_wash, '' AS building,
                       {{'xmin': 11.580::FLOAT, 'ymin': 48.134::FLOAT, 'xmax': 11.581::FLOAT, 'ymax': 48.135::FLOAT}} AS bbox
                UNION ALL
                SELECT 102::BIGINT, '', '', 'Dr. med. Weber', 'doctors', '', '', '', '',
                       'Mo-Fr 08:00-18:00', '', '', '', '', '',
                       {{'xmin': 11.582::FLOAT, 'ymin': 48.135::FLOAT, 'xmax': 11.5822::FLOAT, 'ymax': 48.1352::FLOAT}}
                UNION ALL
                SELECT 103::BIGINT, '', '', 'Kanzlei Becker', '', '', '', 'lawyer', '',
                       '', '', '', '', '', '',
                       {{'xmin': 11.583::FLOAT, 'ymin': 48.135::FLOAT, 'xmax': 11.5832::FLOAT, 'ymax': 48.1352::FLOAT}}
                UNION ALL
                SELECT 104::BIGINT, '', '', 'Bäckerei Huber', '', 'bakery', 'bakery', '', '',
                       '', '', '', '', '', '',
                       {{'xmin': 11.584::FLOAT, 'ymin': 48.135::FLOAT, 'xmax': 11.5842::FLOAT, 'ymax': 48.1352::FLOAT}}
                UNION ALL
                SELECT 105::BIGINT, '', '', 'Alpenblick', '', '', '', '', 'hotel',
                       '', '', '', '', '', '',
                       {{'xmin': 11.585::FLOAT, 'ymin': 48.135::FLOAT, 'xmax': 11.5852::FLOAT, 'ymax': 48.1352::FLOAT}}
                UNION ALL
                SELECT 106::BIGINT, '', '', 'Bench', 'bench', '', '', '', '',
                       '', '', '', '', '', '',
                       {{'xmin': 11.586::FLOAT, 'ymin': 48.135::FLOAT, 'xmax': 11.5862::FLOAT, 'ymax': 48.1352::FLOAT}}
            ) TO '{p}' (FORMAT parquet)"""
        )
        with open(p, "rb") as f:
            data = f.read()

        op = osmpois.OsmPois(tmp, None)
        op._reader = overture.Reader(tmp, None)
        remote = rangeread.MemoryRange(data)
        remote.cache_dir = tmp
        rows = op._pois(remote, (11.57, 48.13, 11.59, 48.14), "demand")
        names = {r["name"]: r for r in rows}
        self.assertIn("Aral Tankstelle", names)
        self.assertEqual(names["Aral Tankstelle"]["fuel_e10"], "1.749")
        self.assertEqual(names["Aral Tankstelle"]["fuel_diesel"], "1.659")
        self.assertTrue(names["Aral Tankstelle"]["is_24h"])
        self.assertTrue(names["Aral Tankstelle"]["car_wash"])
        self.assertIn("Dr. med. Weber", names)
        self.assertIn("Kanzlei Becker", names)
        self.assertIn("Bäckerei Huber", names)
        self.assertIn("Alpenblick", names)
        self.assertNotIn("Bench", names)

    def test_18m_dedup_preserves_metadata_and_keeps_distinct_neighbors(self):
        frame = geodesy.EnuFrame(*MUNICH)
        # Overture Aral at (50, 50) without fuel prices; OSM Aral 12 m away at (62, 50) WITH prices + 24h + wash + shop
        ov_lat, ov_lon, _ = frame.enu_to_geodetic(50.0, 50.0, 0.0)
        os_lat, os_lon, _ = frame.enu_to_geodetic(62.0, 50.0, 0.0)
        # Distinct neighbor Bäckerei Müller only 10 m from Overture REWE at (100, 50) -> must NOT merge!
        rw_lat, rw_lon, _ = frame.enu_to_geodetic(100.0, 50.0, 0.0)
        bk_lat, bk_lon, _ = frame.enu_to_geodetic(110.0, 50.0, 0.0)

        ov_cands = [
            (
                classifier.RetailCandidate("ov_aral", float(ov_lon), float(ov_lat), "aral", "ARAL", "gas_station", 0.78),
                np.array([50.0, 50.0]),
            ),
            (
                classifier.RetailCandidate("ov_rewe", float(rw_lon), float(rw_lat), "rewe", "REWE", "supermarket", 0.90),
                np.array([100.0, 50.0]),
            ),
        ]
        osm_rows = [
            {
                "id": 9001,
                "lon": float(os_lon),
                "lat": float(os_lat),
                "amenity": "fuel",
                "brand": "Aral",
                "brand:wikidata": "Q565734",
                "name": "Aral Tankstelle",
                "opening_hours": "24/7",
                "fuel:e10": "1.739",
                "fuel:e5": "1.799",
                "fuel:diesel": "1.649",
                "car_wash": "yes",
                "shop": "convenience",
            },
            {
                "id": 9002,
                "lon": float(bk_lon),
                "lat": float(bk_lat),
                "shop": "bakery",
                "name": "Bäckerei Müller",
            },
        ]
        fused = osmpois.fuse_pois(osm_rows, ov_cands, frame, 0.0, 0.0, dedup_m=18.0)
        self.assertEqual(len(fused), 3)
        by_key = {c.brand_key: c for c, _ in fused}
        self.assertIn("aral", by_key)
        self.assertEqual(by_key["aral"].fuel_e10, "1.739")
        self.assertEqual(by_key["aral"].fuel_diesel, "1.649")
        self.assertTrue(by_key["aral"].is_24h)
        self.assertTrue(by_key["aral"].car_wash)
        self.assertTrue(by_key["aral"].has_shop)
        self.assertIn("rewe", by_key)
        self.assertIn("baeckerei", by_key)


class TestClassifierMatchingAndMultiShop(unittest.TestCase):
    def test_12m_poi_85m_road_parking_aisle_poi_guided_and_16m_altstadt_clear(self):
        frame = geodesy.EnuFrame(*MUNICH)
        self.assertEqual(classifier.MAX_POI_MATCH_M, 12.0)
        self.assertEqual(classifier.MAX_ROAD_FALLBACK_M, 85.0)
        self.assertEqual(classifier.COURTYARD_RAY_CLEAR_M, 1.6)

        # 1. Supermarket set back 62 m from main road, with parking_aisle right in front of its east entrance (x=80)
        #    and POI 10 m outside east entrance -> parking_aisle + POI-guided scoring picks east edge (1)!
        sup_ring = np.array([[60.0, 70.0], [80.0, 70.0], [80.0, 90.0], [60.0, 90.0]], dtype=np.float64)
        sup_spec = buildings.Spec(
            ring=sup_ring, floors=1, floor_h=4.2, height=4.2, roof="flat", cls="", shop=False, seed=0.2, min_h=0.0
        )
        main_road = ("r_main", _road_spec("secondary", 7.0), np.array([[0.0, 8.0], [150.0, 8.0]]))
        aisle_road = ("r_aisle", _road_spec("service", 4.5, subclass="parking_aisle"), np.array([[88.0, 40.0], [88.0, 95.0]]))

        la, lo, _ = frame.enu_to_geodetic(90.0, 80.0, 0.0)  # 10 m outside east wall (within 12 m!)
        pois = [(
            classifier.RetailCandidate("p_rewe", float(lo), float(la), "rewe", "REWE", "supermarket", 0.95),
            np.array([90.0, 80.0], dtype=np.float64),
        )]
        targets, _ = classifier.classify_commercial_buildings(
            [(sup_spec, 0.0, 0.0)], pois, frame, 0.0, 0.0, roads=[main_road, aisle_road]
        )
        self.assertEqual(len(targets), 1)
        self.assertGreater(float(targets[0].out_normal[0]), 0.9, "must select east parking_aisle entrance wall")

        # 2. Altstadt narrow 2.0 m alley passes COURTYARD_RAY_CLEAR_M = 1.6 m (ray start +0.25 + 1.6 = 1.85 m < 2.0 m)
        alt_front = np.array([[120.0, 30.0], [132.0, 30.0], [132.0, 38.0], [120.0, 38.0]], dtype=np.float64)
        alt_shop = np.array([[120.0, 40.0], [132.0, 40.0], [132.0, 48.0], [120.0, 48.0]], dtype=np.float64)
        s_front = buildings.Spec(ring=alt_front, floors=2, floor_h=2.8, height=5.6, roof="gable", min_h=0.0)
        s_shop = buildings.Spec(ring=alt_shop, floors=2, floor_h=2.8, height=5.6, roof="gable", shop=True, cls="retail", sign=0, front=0, street=(0,), min_h=0.0)
        a_la, a_lo, _ = frame.enu_to_geodetic(126.0, 43.0, 0.0)
        alt_pois = [(
            classifier.RetailCandidate("p_apo", float(a_lo), float(a_la), "apotheke", "Rats-Apotheke", "pharmacy", 0.95),
            np.array([126.0, 43.0], dtype=np.float64),
        )]
        t_alt, _ = classifier.classify_commercial_buildings(
            [(s_front, 0.0, 0.0), (s_shop, 0.0, 0.0)], alt_pois, frame, 0.0, 0.0,
            roads=[np.array([[100.0, 25.0], [150.0, 25.0]])],
        )
        self.assertEqual(len(t_alt), 1)
        self.assertEqual(t_alt[0].sign_kind, "apotheke_cube")

    def test_global_confidence_ordered_assignment(self):
        frame = geodesy.EnuFrame(*MUNICH)
        # Building 0 is 8 m away; Building 1 encloses POI -> Building 1 must win even though Building 0 is earlier!
        r0 = np.array([[10.0, 20.0], [20.0, 20.0], [20.0, 30.0], [10.0, 30.0]], dtype=np.float64)
        r1 = np.array([[28.0, 20.0], [38.0, 20.0], [38.0, 30.0], [28.0, 30.0]], dtype=np.float64)
        sp0 = buildings.Spec(ring=r0, floors=2, floor_h=3.0, height=6.0, roof="flat", cls="", shop=False, street=(0,), min_h=0.0, seed=0.1)
        sp1 = buildings.Spec(ring=r1, floors=2, floor_h=3.0, height=6.0, roof="flat", cls="", shop=False, street=(0,), min_h=0.0, seed=0.2)
        la, lo, _ = frame.enu_to_geodetic(33.0, 25.0, 0.0)
        pois = [(
            classifier.RetailCandidate("p_edeka", float(lo), float(la), "edeka", "EDEKA", "supermarket", 0.95),
            np.array([33.0, 25.0], dtype=np.float64),
        )]
        targets, _ = classifier.classify_commercial_buildings(
            [(sp0, 0.0, 0.0), (sp1, 0.0, 0.0)], pois, frame, 0.0, 0.0,
            roads=[np.array([[0.0, 12.0], [60.0, 12.0]])],
        )
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].building_idx, 1)

    def test_multishop_partitioning_up_to_6_non_overlapping_and_spec_mutation(self):
        frame = geodesy.EnuFrame(*MUNICH)
        # 28 m wide perimeter block facing south (y=20)
        ring = np.array([[10.0, 20.0], [38.0, 20.0], [38.0, 34.0], [10.0, 34.0]], dtype=np.float64)
        # Use SimpleNamespace to verify `interior_subtype` mutation directly as well as `buildings.Spec`
        spec_ns = types.SimpleNamespace(
            ring=ring, floors=3, floor_h=3.0, height=9.0, roof="flat",
            cls="", shop=False, seed=0.3, sign=None, front=None, street=(),
            min_h=0.0, windows=True, plain=False, portal=False,
        )
        road = np.array([[0.0, 14.0], [50.0, 14.0]], dtype=np.float64)

        shop_defs = [
            ("p1", 12.5, 22.0, "rewe", "REWE", "supermarket"),
            ("p2", 17.0, 22.0, "baeckerei", "Bäckerei Schmidt", "bakery"),
            ("p3", 21.5, 22.0, "apotheke", "Löwen-Apotheke", "pharmacy"),
            ("p4", 26.0, 22.0, "sparkasse", "Sparkasse", "bank"),
            ("p5", 30.5, 22.0, "dm", "dm", "drugstore"),
            ("p6", 35.0, 22.0, "local_shop", "Dr. Becker", "doctors"),
        ]
        pois = []
        for pid, px, py, bkey, lbl, cat in shop_defs:
            la, lo, _ = frame.enu_to_geodetic(px, py, 0.0)
            pois.append((
                classifier.RetailCandidate(pid, float(lo), float(la), bkey, lbl, cat, 0.92),
                np.array([px, py], dtype=np.float64),
            ))

        targets, suppress = classifier.classify_commercial_buildings(
            [(spec_ns, 0.0, 0.0)], pois, frame, 0.0, 0.0, roads=[road]
        )
        self.assertEqual(len(targets), 6)
        self.assertTrue(spec_ns.shop)
        self.assertIn(0, spec_ns.street)
        self.assertIsInstance(spec_ns.street, tuple)
        self.assertEqual(spec_ns.interior_subtype, 1)
        self.assertIn(id(spec_ns), suppress)

        # Verify strict non-overlap with >= 0.35 m gap and >= 1.8 m width
        ordered = sorted(targets, key=lambda t: float(t.center_xy[0]))
        self.assertEqual([t.sub_idx for t in ordered], list(range(6)))
        for t in ordered:
            self.assertGreaterEqual(t.width_m, 1.8)
        for a, b in zip(ordered[:-1], ordered[1:]):
            gap = (float(b.center_xy[0]) - 0.5 * b.width_m) - (float(a.center_xy[0]) + 0.5 * a.width_m)
            self.assertGreaterEqual(gap, 0.35 - 1e-6)

        # Also check interior_subtype 2 (lawyer/bank) and 5 (hotel) on standalone buildings
        for cat, bkey, lbl, exp_sub, exp_kind in (
            ("lawyer", "local_shop", "Rechtsanwalt Klein", 2, "brass_plaque"),
            ("hotel", "gasthof", "Gasthof Krone", 5, "bracket"),
        ):
            r_b = np.array([[50.0, 20.0], [62.0, 20.0], [62.0, 30.0], [50.0, 30.0]], dtype=np.float64)
            sp_ns = types.SimpleNamespace(
                ring=r_b, floors=2, floor_h=3.0, height=6.0, roof="gable",
                cls="", shop=False, seed=0.4, sign=None, front=None, street=None,
                min_h=0.0, windows=True, plain=False, portal=False, pitch=None,
            )
            la, lo, _ = frame.enu_to_geodetic(56.0, 24.0, 0.0)
            t_out, _ = classifier.classify_commercial_buildings(
                [(sp_ns, 0.0, 0.0)],
                [(classifier.RetailCandidate("px", float(lo), float(la), bkey, lbl, cat, 0.95), np.array([56.0, 24.0]))],
                frame, 0.0, 0.0, roads=[np.array([[45.0, 14.0], [70.0, 14.0]])],
            )
            self.assertEqual(len(t_out), 1)
            self.assertEqual(sp_ns.interior_subtype, exp_sub)
            self.assertEqual(t_out[0].sign_kind, exp_kind)


class TestBespoke3DSignageAndLua(unittest.TestCase):
    def test_all_6_bespoke_signage_geometries_and_85m_brass_plaque_lod(self):
        cases = [
            ("bracket", brand_registry.BY_KEY["gasthof"], "Gasthof Krone", 4.5, False),
            ("awning", brand_registry.BY_KEY["baeckerei"], "Bäckerei Müller", 4.2, False),
            ("apotheke_cube", brand_registry.BY_KEY["apotheke"], "Adler-Apotheke", 4.0, True),
            ("brass_plaque", brand_registry.BY_KEY["local_shop"], "Dr. med. Schulz", 4.0, False),
            ("banner", brand_registry.BY_KEY["obi"], "OBI", 10.5, True),
            ("blade", brand_registry.BY_KEY["dm"], "dm", 3.2, True),
        ]
        uv_map = {}
        targets = []
        for idx, (kind, sp_b, lbl, w_m, illum) in enumerate(cases):
            uv_map[f"shop|{sp_b.key}|{lbl}"] = (0.05, 0.05, 0.95, 0.95)
            t = classifier.ShopTarget(
                building_idx=idx,
                center_xy=np.array([20.0 + idx * 18.0, 20.0], dtype=np.float64),
                d_along=np.array([1.0, 0.0], dtype=np.float64),
                out_normal=np.array([0.0, -1.0], dtype=np.float64),
                width_m=w_m,
                height_m=0.68,
                z_bottom=2.5,
                z_top=3.18,
                spec_brand=sp_b,
                label=lbl,
                sign_kind=kind,
                illuminated=illum,
            )
            targets.append(t)

            # Encode each kind individually to verify distinct 3D geometry bounds & multi-material encoding
            blob = placement.encode_shop_and_housenumbers_mesh(
                [t], None, "bne_de_sh_lit", uv_map, matte_mat="bne_de_shm_matte"
            )
            self.assertIsNotNone(blob, f"expected non-empty mesh for {kind}")
            dec = cdae.decode(blob)
            mat_names = [m["name"] for m in dec["materials"]]
            expected_mat = "bne_de_sh_lit" if illum else "bne_de_shm_matte"
            self.assertIn(expected_mat, mat_names)
            verts = cdae.mesh_arrays(dec["meshes"][0])["verts"]
            dy = float(verts[:, 1].max() - verts[:, 1].min())
            dz = float(verts[:, 2].max() - verts[:, 2].min())
            dx = float(verts[:, 0].max() - verts[:, 0].min())

            if kind == "bracket":
                self.assertGreater(dy, 0.95, "bracket must project ~1 m out from wall")
                self.assertGreater(dz, 0.65)
            elif kind == "awning":
                self.assertGreater(dy, 0.85, "awning must project ~0.95 m out from wall")
                self.assertGreater(dz, 0.40, "sloped awning + valance height")
            elif kind == "apotheke_cube":
                self.assertGreater(dy, 0.70, "apotheke cube + bracket projection")
                self.assertAlmostEqual(dz, 0.62, places=2)
            elif kind == "brass_plaque":
                self.assertAlmostEqual(dx, 0.57, places=2)
                self.assertAlmostEqual(dz, 0.40, places=2)
                self.assertLess(float(verts[:, 2].mean()), 2.0, "brass_plaque sits at eye level (~1.78 m)")
                self.assertGreaterEqual(dec["smallestVisibleSize"], 40.0, "fine-only brass_plaque sets min_visible_px")
            elif kind == "banner":
                self.assertGreater(dx, 10.0, "wide industrial dibond banner")
            elif kind == "blade":
                self.assertGreater(dy, 0.75, "blade sign projection")
                self.assertAlmostEqual(dz, 0.65, places=2)

        # Combined mesh with brass_plaque + macro signs generates 2-detail LOD culling brass_plaque > 85 m
        combined = placement.encode_shop_and_housenumbers_mesh(targets, None, "bne_de_sh_lit", uv_map)
        dec_comb = cdae.decode(combined)
        self.assertEqual(dec_comb["details"][0], 2, "combined mesh must emit coarse LOD culling brass_plaque > 85 m")

    def test_lua_deshops_cull_dist_and_canopy_glow(self):
        lua_path = os.path.join(
            REPO_ROOT, "mod", "beamng_earth", "lua", "ge", "extensions", "beamngEarth", "deEnhancer.lua"
        )
        with open(lua_path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("low = { deshops = 140", src)
        self.assertIn("medium = { deshops = 180", src)
        self.assertIn("high = { deshops = 240", src)
        self.assertIn("bne_de_fc_", src)


class TestFuelStationDeAndCanopies(unittest.TestCase):
    def test_16_brands_unified_station_canopy_collars_and_suppress_ita_sign(self):
        # Verify >= 16 German fuel brands supported
        self.assertGreaterEqual(len(fuel_station_de.FUEL_BRAND_PALETTES) - 1, 16)
        for bkey in (
            "aral", "shell", "esso", "jet", "totalenergies", "avia", "bft", "star",
            "orlen", "hem", "agip", "oil", "q1", "omv", "classic", "westfalen",
        ):
            matched, _lbl = fuel_station_de.match_fuel_brand(bkey)
            self.assertEqual(matched, bkey)
            img = fuel_station_de.render_canopy_collar(bkey, bkey.upper())
            self.assertEqual(img.size, (1024, 128))
            em = fuel_station_de.render_canopy_collar_emissive(bkey, bkey.upper())
            self.assertEqual(em.size, (1024, 128))

        frame = geodesy.EnuFrame(*MUNICH)
        box = (0.0, 0.0, 256.0, 256.0)
        # Road along y=20, shop at y=[60..72], canopy roof at y=[34..48]
        road_pts = np.array([[0.0, 20.0, 0.0], [256.0, 20.0, 0.0]], dtype=np.float64)
        near_roads = [("r_sec", _road_spec("secondary", 7.0), road_pts, MUNICH[1])]

        shop_ring = np.array([[70.0, 60.0], [88.0, 60.0], [88.0, 72.0], [70.0, 72.0], [70.0, 60.0]], dtype=np.float64)
        roof_ring = np.array([[68.0, 34.0], [90.0, 34.0], [90.0, 48.0], [68.0, 48.0], [68.0, 34.0]], dtype=np.float64)
        shop_spec = buildings.Spec(ring=shop_ring, floors=1, floor_h=3.5, height=3.5, roof="flat", cls="retail", shop=True, seed=0.2, min_h=0.0)
        roof_spec = buildings.Spec(ring=roof_ring, floors=1, floor_h=4.7, height=4.7, roof="flat", cls="roof", seed=0.3, min_h=0.0)

        # Build MapData stub with Overture places + cached OSM fuel metadata + buildings + roads
        places = _make_places_layer(
            frame,
            [("ov_orlen", 79.0, 41.0, "", "ORLEN", "ORLEN Station", "gas_station")],
        )
        la_s, lo_s, _ = frame.enu_to_geodetic(79.0, 41.0, 0.0)
        osm_rows = [{
            "id": 7711,
            "amenity": "fuel",
            "brand": "ORLEN",
            "name": "ORLEN",
            "opening_hours": "24/7",
            "fuel:e10": "1.719",
            "fuel:e5": "1.779",
            "fuel:diesel": "1.629",
            "car_wash": "yes",
            "shop": "yes",
            "bbox": (float(lo_s) - 1e-4, float(la_s) - 1e-4, float(lo_s) + 1e-4, float(la_s) + 1e-4),
        }]

        # Buildings & roads layers for gasstations.tile_sites
        b_coords = []
        b_coff = [0]
        b_roff = [0]
        b_poff = [0]
        for rg in (shop_ring, roof_ring):
            bla, blo, _ = frame.enu_to_geodetic(rg[:, 0], rg[:, 1], 0.0)
            b_coords.append(np.column_stack([blo, bla]))
            b_coff.append(b_coff[-1] + len(rg))
            b_roff.append(b_roff[-1] + 1)
            b_poff.append(b_poff[-1] + 1)
        b_feats = mapgeom.Features(
            layer="buildings",
            ids=np.array(["b_shop", "b_canopy"], dtype=object),
            kind=np.array([mapgeom.POLYGON, mapgeom.POLYGON], dtype=np.int8),
            part_off=np.array(b_poff, dtype=np.int64),
            ring_off=np.array(b_roff, dtype=np.int64),
            coord_off=np.array(b_coff, dtype=np.int64),
            lonlat=np.concatenate(b_coords),
            attrs={
                "class": np.array(["retail", "roof"], dtype=object),
                "name": np.array(["ORLEN", ""], dtype=object),
                "src_dataset": np.array(["OpenStreetMap", "OpenStreetMap"], dtype=object),
                "height": np.array([3.5, 4.7], dtype=np.float64),
            },
            rules={},
        )
        r_la, r_lo, _ = frame.enu_to_geodetic(road_pts[:, 0], road_pts[:, 1], 0.0)
        r_feats = mapgeom.Features(
            layer="roads",
            ids=np.array(["r_sec"], dtype=object),
            kind=np.array([mapgeom.LINE], dtype=np.int8),
            part_off=np.array([0, 1], dtype=np.int64),
            ring_off=np.array([0, 1], dtype=np.int64),
            coord_off=np.array([0, len(road_pts)], dtype=np.int64),
            lonlat=np.column_stack([r_lo, r_la]),
            attrs={"class": np.array(["secondary"], dtype=object)},
            rules={},
        )
        md = types.SimpleNamespace(
            osm_fuel_cached=lambda _k: osm_rows,
            cell=lambda _k, layers=(), kind="demand": types.SimpleNamespace(
                layers={
                    k: v for k, v in (("places", places), ("buildings", b_feats), ("roads", r_feats))
                    if k in layers
                }
            ),
        )

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            # 1. gasstations.tile_sites inside DE suppresses ITA_SIGN while keeping awnings & pumps
            recs, drop_ids = gasstations.tile_sites(frame, 0, 0, md, lambda la, lo: np.zeros_like(la))
            self.assertEqual(len(recs), 1)
            self.assertIn("b_canopy", drop_ids)
            shapes = [p["shape"] for p in recs[0]["props"]]
            self.assertIn(gasstations.ITA_AWNING, shapes)
            self.assertTrue(any(s in gasstations.ITA_PUMPS for s in shapes))
            self.assertNotIn(gasstations.ITA_SIGN, shapes, "ITA_SIGN must be suppressed inside DE")
            self.assertGreater(len(recs[0]["areas"]), 0)

            # 2. furniture_de produces matching Preistafel with OSM prices + 24h/shop/wash + canopy collars
            furn = furniture_de.plan_de_street_furniture(
                md, frame, box, near_roads, None, [], [], [], [shop_ring, roof_ring], _flat_ground,
                items=[(shop_spec, 0.0, 0.0), (roof_spec, 0.0, 0.0)], tx=0, ty=0,
            )
            self.assertEqual(len(furn.fuel_pylons), 1)
            fp = furn.fuel_pylons[0]
            self.assertEqual(fp.brand_key, "orlen")
            self.assertEqual(fp.e10, "1.719")
            self.assertEqual(fp.e5, "1.779")
            self.assertEqual(fp.diesel, "1.629")
            self.assertTrue(fp.is_24h)
            self.assertTrue(fp.has_shop)
            self.assertTrue(fp.car_wash)

            self.assertEqual(len(furn.canopy_collars), 1)
            col = furn.canopy_collars[0]
            self.assertEqual(col.brand_key, "orlen")
            self.assertAlmostEqual(col.hx, 11.0, places=1)
            self.assertAlmostEqual(col.hy, 7.0, places=1)

            # Encode destreets.cdae with furniture + canopy collars + LED soffits
            uv_map = {
                furniture_de.FURNITURE_SWATCH_KEY: (0.05, 0.05, 0.45, 0.45),
                f"fuel|{fp.brand_key}|{fp.e10}|{fp.e5}|{fp.diesel}": (0.55, 0.05, 0.95, 0.95),
            }
            blob = placement.encode_streets_and_furniture_mesh(
                [], furn, "bne_de_st_test", uv_map, (0.0, 0.0, 0.0), fuel_mat="bne_de_fp_test"
            )
            self.assertIsNotNone(blob)
            dec = cdae.decode(blob)
            self.assertIn("bne_de_fp_test", [m["name"] for m in dec["materials"]])

        # 3. Outside Germany (Salzburg): ITA_SIGN is preserved
        frame_at = geodesy.EnuFrame(*SALZBURG)
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            st_at = gasstations.Station("st_at", 79.0, 41.0, "OMV", "OMV", ("p1",), True, True, True)
            b_shop_at = gasstations.Bld("s1", shop_ring, "retail", "OMV", "OpenStreetMap", 3.5)
            b_roof_at = gasstations.Bld("c1", roof_ring, "roof", "", "OpenStreetMap", 4.7)
            site_at = gasstations.layout(
                st_at, [b_shop_at, b_roof_at], [(road_pts[:, :2], 3.5)], style="europe", suppress_brand_sign=False
            )
            self.assertIsNotNone(site_at)
            self.assertIn(gasstations.ITA_SIGN, [p["shape"] for p in site_at.props])

    def test_end_to_end_hooks_multipage_matte_and_fuel_canopy_dds(self):
        import tempfile
        from de_street_enhancer import hooks

        frame = geodesy.EnuFrame(*MUNICH)
        box = (0.0, 0.0, 256.0, 256.0)
        road_pts = np.array([[0.0, 10.0, 0.0], [250.0, 10.0, 0.0]], dtype=np.float64)
        near_roads = [("r_main", _road_spec("secondary", 7.0), road_pts, MUNICH[1])]

        # 35 unique lit chains (>32 per 2048x2048 page -> 2 sh pages) + 2 matte local signs (shm page)
        poi_rows = []
        items = []
        for k in range(37):
            bx = 6.0 + (k % 18) * 13.0
            by = 20.0 if k < 18 else 40.0
            r = np.array([[bx, by], [bx + 10.0, by], [bx + 10.0, by + 8.0], [bx, by + 8.0]], dtype=np.float64)
            sp = buildings.Spec(ring=r, floors=2, floor_h=3.0, height=6.0, roof="gable", cls="", shop=False, seed=0.1 + 0.01 * k, min_h=0.0, street=(0,))
            items.append((sp, 0.0, 0.0))
            if k < 35:
                poi_rows.append((f"p_lit_{k}", bx + 5.0, by + 2.0, None, None, f"Stadt-Apotheke {k:02d}", "pharmacy"))
            else:
                poi_rows.append((f"p_mat_{k}", bx + 5.0, by + 2.0, None, None, f"Dr. med. Praxis {k}", "doctors"))

        # Add fuel canopy building + fuel station POI
        roof_ring = np.array([[80.0, 110.0], [102.0, 110.0], [102.0, 124.0], [80.0, 124.0]], dtype=np.float64)
        roof_spec = buildings.Spec(ring=roof_ring, floors=1, floor_h=4.7, height=4.7, roof="flat", cls="roof", seed=0.5, min_h=0.0)
        items.append((roof_spec, 0.0, 0.0))
        poi_rows.append(("p_fuel", 91.0, 117.0, "Q565734", "ARAL", "ARAL Station", "gas_station"))

        # Build places + roads + infrastructure Layers
        lonlat = np.array([frame.enu_to_geodetic(px, py, 0.0)[1::-1] for _, px, py, *_ in poi_rows], dtype=np.float64)
        n = len(poi_rows)
        places = mapgeom.Features(
            layer="places",
            ids=np.array([r[0] for r in poi_rows], dtype=object),
            kind=np.array([mapgeom.POINT] * n, dtype=np.int8),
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
        la_r, lo_r, _ = frame.enu_to_geodetic(road_pts[:, 0], road_pts[:, 1], 0.0)
        roads_layer = mapgeom.Features(
            layer="roads",
            ids=np.array(["r_sec"], dtype=object),
            kind=np.array([mapgeom.LINE], dtype=np.int8),
            part_off=np.array([0, 1], dtype=np.int64),
            ring_off=np.array([0, 1], dtype=np.int64),
            coord_off=np.array([0, len(road_pts)], dtype=np.int64),
            lonlat=np.column_stack([lo_r, la_r]),
            attrs={"class": np.array(["secondary"], dtype=object)},
            rules={},
        )
        road_near2 = np.array([[0.0, 35.0, 0.0], [250.0, 35.0, 0.0]], dtype=np.float64)
        road_fuel = np.array([[0.0, 102.0, 0.0], [250.0, 102.0, 0.0]], dtype=np.float64)
        near_roads.append(("r_2", _road_spec("residential", 6.0), road_near2, MUNICH[1]))
        near_roads.append(("r_fuel", _road_spec("secondary", 7.0), road_fuel, MUNICH[1]))
        md = types.SimpleNamespace(
            cell=lambda _k, layers=(), kind="demand": types.SimpleNamespace(
                layers={
                    **({"places": places} if "places" in layers else {}),
                    **({"roads": roads_layer} if "roads" in layers else {}),
                }
            )
        )

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            face_sh, blob_sh, _ = hooks.prepare_commercial_fascias(md, frame, 0, 0, items, tmp, "/temp/v")
            self.assertIsNotNone(face_sh)
            self.assertIsNotNone(blob_sh)
            sh_mats = [k for k in face_sh if k.startswith("bne_de_sh_")]
            shm_mats = [k for k in face_sh if k.startswith("bne_de_shm_")]
            self.assertGreaterEqual(len(sh_mats), 2, "35 lit shops must shard across >=2 sh pages without truncation")
            self.assertEqual(len(shm_mats), 1, "matte local brass_plaque signs route to bne_de_shm_*")
            self.assertIn("emissiveMap", face_sh[sh_mats[0]])
            self.assertFalse(face_sh[shm_mats[0]]["emissive"])
            dec_sh = cdae.decode(blob_sh)
            cdae_mats_sh = {m["name"] for m in dec_sh["materials"]}
            for sm in sh_mats + shm_mats:
                self.assertIn(sm, cdae_mats_sh)

            props = []
            st_face, st_blob, _, _ = hooks.build_streets_and_yards(
                md, frame, 0, 0, box, near_roads, {}, props, None,
                items, [], [], [roof_ring], _flat_ground, tmp, "/temp/v",
            )
            self.assertIsNotNone(st_face)
            self.assertIsNotNone(st_blob)
            fp_mats = [k for k in st_face if k.startswith("bne_de_fp_")]
            fc_mats = [k for k in st_face if k.startswith("bne_de_fc_")]
            self.assertEqual(len(fp_mats), 1)
            self.assertEqual(len(fc_mats), 1)
            self.assertIn("emissiveMap", st_face[fp_mats[0]])
            self.assertIn("emissiveMap", st_face[fc_mats[0]])
            dec_st = cdae.decode(st_blob)
            cdae_mats_st = {m["name"] for m in dec_st["materials"]}
            self.assertIn(fp_mats[0], cdae_mats_st)
            self.assertIn(fc_mats[0], cdae_mats_st)


if __name__ == "__main__":
    unittest.main()
