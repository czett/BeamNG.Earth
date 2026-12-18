"""Unit & performance tests for Global Brands Atlas, Multilingual Local Signboards & Street Life."""

import json
import math
import os
import struct
import sys
import time
import types
import unittest

import numpy as np

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import bc7  # noqa: E402
import buildings  # noqa: E402
import furniture  # noqa: E402
import global_brands  # noqa: E402
import local_signboards  # noqa: E402
import osmpois  # noqa: E402
import street_life  # noqa: E402
from de_street_enhancer import brand_registry  # noqa: E402


SHAPES_DIR = os.path.join(
    REPO_ROOT, "mod", "beamng_earth", "levels", "beamng_earth", "art", "shapes", "beamngEarth"
)


def _assert_valid_bc7_dds(test_case: unittest.TestCase, data: bytes, expected_w: int, expected_h: int):
    test_case.assertGreater(len(data), 148)
    test_case.assertEqual(data[:4], b"DDS ")
    h, w = struct.unpack_from("<2I", data, 12)
    test_case.assertEqual(w, expected_w)
    test_case.assertEqual(h, expected_h)
    fourcc = data[84:88]
    test_case.assertEqual(fourcc, b"DX10")
    dxgi_fmt = struct.unpack_from("<I", data, 128)[0]
    test_case.assertIn(dxgi_fmt, (bc7.DXGI_BC7_UNORM, bc7.DXGI_BC7_UNORM_SRGB))


class GlobalBrandsAtlasTest(unittest.TestCase):
    def test_280_plus_chains_and_dach_preserved(self):
        self.assertGreaterEqual(len(global_brands.GLOBAL_CHAINS), 280)
        # Every existing DACH brand key is preserved at its original slot index
        for idx, eu_b in enumerate(brand_registry.BRANDS):
            self.assertIn(eu_b.key, global_brands.BY_KEY)
            gb = global_brands.BY_KEY[eu_b.key]
            self.assertEqual(gb.atlas_slot, idx)
            u0, v0, u1, v1 = gb.uv_rect
            self.assertTrue(0.0 <= u0 < u1 <= 1.0)
            self.assertTrue(0.0 <= v0 < v1 <= 1.0)

    def test_prebaked_2k_bc7_atlases_exist_and_valid(self):
        b_path = os.path.join(SHAPES_DIR, "global_brands_b.dds")
        e_path = os.path.join(SHAPES_DIR, "global_brands_e.dds")
        self.assertTrue(os.path.exists(b_path), "global_brands_b.dds missing")
        self.assertTrue(os.path.exists(e_path), "global_brands_e.dds missing")
        with open(b_path, "rb") as fh:
            _assert_valid_bc7_dds(self, fh.read(), 2048, 2048)
        with open(e_path, "rb") as fh:
            _assert_valid_bc7_dds(self, fh.read(), 2048, 2048)

        manifest_path = os.path.join(SERVER_DIR, "data", "global_brands_atlas.json")
        self.assertTrue(os.path.exists(manifest_path))
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.loads(fh.read())
        self.assertGreaterEqual(manifest["total_chains"], 280)

    def test_tier1_matching_global_levant_balkan_na_ea_dach(self):
        cases = [
            # Global
            (None, "McDonald's", "McDonald's", "fast_food", "mcdonalds"),
            (None, "Burger King", "Burger King", "fast_food", "burger_king"),
            (None, "Starbucks", "Starbucks Coffee", "cafe", "starbucks"),
            (None, "Shell", "Shell Station", "gas_station", "shell"),
            (None, "BP", "BP Connect", "gas_station", "bp"),
            (None, "Carrefour", "Carrefour Market", "supermarket", "carrefour"),
            (None, "Orange", "Orange", "telecom", "orange"),
            (None, "7-Eleven", "7-Eleven", "convenience_store", "seven_eleven"),
            # Levant / MENA (Latin & Arabic)
            (None, "Jawwal", "Jawwal Ramallah", "telecom", "jawwal"),
            (None, None, "جوال", "telecom", "jawwal"),
            (None, "Ooredoo", "Ooredoo Palestine", "telecom", "ooredoo"),
            (None, "Bank of Palestine", "Bank of Palestine", "bank", "bank_of_palestine"),
            (None, None, "بنك فلسطين", "bank", "bank_of_palestine"),
            (None, "Arab Bank", "Arab Bank Amman", "bank", "arab_bank"),
            (None, "Al-Quds Bank", "Al-Quds Bank", "bank", "al_quds_bank"),
            (None, "Cairo Amman Bank", "Cairo Amman Bank", "bank", "cairo_amman_bank"),
            (None, "Bravo Supermarket", "Bravo", "supermarket", "bravo_supermarket"),
            (None, "Shini Extra", "Shini Extra", "supermarket", "shini_extra"),
            (None, None, "كارفور", "supermarket", "carrefour"),
            # Balkan / Eastern Europe (Latin & Cyrillic)
            (None, "Fantastico", "Fantastico Sofia", "supermarket", "fantastico"),
            (None, None, "Фантастико", "supermarket", "fantastico"),
            (None, "Lukoil", "Lukoil", "gas_station", "lukoil"),
            (None, None, "Лукойл", "gas_station", "lukoil"),
            (None, "Kaufland", "Kaufland Sofia", "supermarket", "kaufland"),
            (None, None, "Кауфланд", "supermarket", "kaufland"),
            (None, "Billa", "Billa", "supermarket", "billa"),
            (None, "T-Market", "T-Market", "supermarket", "t_market"),
            (None, "OMV", "OMV", "gas_station", "omv"),
            (None, "EKO", "EKO", "gas_station", "eko_fuel"),
            (None, "Rompetrol", "Rompetrol", "gas_station", "rompetrol"),
            (None, "Lilly Drogerie", "Lilly Drogerie", "drugstore", "lilly_drogerie"),
            (None, "Vivacom", "Vivacom", "telecom", "vivacom"),
            (None, "Yettel", "Yettel", "telecom", "yettel"),
            (None, "UniCredit", "UniCredit Bulbank", "bank", "unicredit"),
            (None, "DSK Bank", "DSK Bank", "bank", "dsk_bank"),
            # North America & East Asia
            (None, "Walmart", "Walmart Supercenter", "supermarket", "walmart"),
            (None, "Target", "Target", "department_store", "target"),
            (None, "CVS", "CVS Pharmacy", "pharmacy", "cvs"),
            (None, "Walgreens", "Walgreens", "pharmacy", "walgreens"),
            (None, "Costco", "Costco Wholesale", "supermarket", "costco"),
            (None, "FamilyMart", "FamilyMart", "convenience_store", "familymart"),
            (None, "Lawson", "Lawson", "convenience_store", "lawson"),
            (None, "Uniqlo", "UNIQLO", "clothing_store", "uniqlo"),
            # DACH
            (None, "EDEKA", "EDEKA Aktiv Markt", "supermarket", "edeka"),
            (None, "Aral", "Aral Tankstelle", "gas_station", "aral"),
        ]
        for qid, brand, name, cat, expected_key in cases:
            sp, lbl, uv = global_brands.match_global_brand(qid, brand, name, cat)
            self.assertIsNotNone(sp, f"failed to match {brand or name}")
            self.assertEqual(sp.key, expected_key, f"wrong key for {brand or name}: got {sp.key}")
            self.assertTrue(bool(lbl))
            self.assertIsNotNone(uv)

    def test_osmpois_and_buildings_global_wiring(self):
        cand_jawwal = osmpois._osm_row_to_candidate({
            "id": "node/1001", "lon": 35.203, "lat": 31.903,
            "tags": {"shop": "mobile_phone", "name": "Jawwal", "brand": "Jawwal"},
        })
        self.assertIsNotNone(cand_jawwal)
        self.assertEqual(cand_jawwal.brand_key, "jawwal")

        cand_fant = osmpois._osm_row_to_candidate({
            "id": "node/1002", "lon": 23.321, "lat": 42.697,
            "tags": {"shop": "supermarket", "name": "Фантастико"},
        })
        self.assertIsNotNone(cand_fant)
        self.assertEqual(cand_fant.brand_key, "fantastico")

        # Batched building brand fascia helper
        ring = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 8.0], [0.0, 8.0]], dtype=np.float64)
        spec = types.SimpleNamespace(brand="Carrefour", brand_wikidata=None, name="Carrefour", cls="supermarket", ring=ring, height=8.0, lat=31.9, lon=35.2)
        mesh = buildings._build_global_brand_fascias([(spec, 0.0)])
        self.assertIsNotNone(mesh)
        self.assertEqual(mesh[4], [global_brands.GLOBAL_BRAND_MATERIAL])
        self.assertEqual(len(mesh[0]), 4)


class LocalSignboardsMultilingualTest(unittest.TestCase):
    def test_latin_arabic_rtl_cyrillic_greek_bc7_atlas_and_1_draw_call(self):
        road = (
            "r1",
            types.SimpleNamespace(cls="residential", kind="paved", width=7.0),
            np.array([[-40.0, 0.0], [80.0, 0.0]], dtype=np.float64),
        )
        # Buildings set back 6 m from road centerline (2.5 m from curb edge)
        blds = []
        for i in range(5):
            x0 = i * 14.0
            ring = np.array([
                [x0, 6.0], [x0 + 10.0, 6.0], [x0 + 10.0, 14.0], [x0, 14.0],
            ], dtype=np.float64)
            blds.append({"ring_xy": ring, "z": 0.0, "height": 9.0})

        pois = [
            {"name": "Boulangerie Moreau", "shop": "bakery", "xy": (5.0, 9.0)},
            {"name": "مخبز القدس", "shop": "bakery", "xy": (19.0, 9.0)},
            {"name": "Пекарна Витоша", "amenity": "cafe", "xy": (33.0, 9.0)},
            {"name": "Φαρμακείο Αθηνών", "amenity": "pharmacy", "xy": (47.0, 9.0)},
            # Tier-1 brand should be skipped by local signboard synthesizer
            {"name": "Carrefour", "brand": "Carrefour", "shop": "supermarket", "xy": (61.0, 9.0)},
        ]

        res = local_signboards.build_tile_local_signboards(pois, blds, [road], tile_key="test_multi")
        self.assertIsNotNone(res)
        self.assertEqual(res["atlas_size"], (512, 512))
        _assert_valid_bc7_dds(self, res["atlas_b_dds"], 512, 512)
        _assert_valid_bc7_dds(self, res["atlas_e_dds"], 512, 512)

        # Exactly 4 local signs (Carrefour skipped), 1 combined mesh / 1 material
        self.assertEqual(len(res["signs"]), 4)
        scripts = {s["name"]: s["script"] for s in res["signs"]}
        self.assertEqual(scripts["Boulangerie Moreau"], "latin")
        self.assertEqual(scripts["مخبز القدس"], "arabic")
        self.assertEqual(scripts["Пекарна Витоша"], "cyrillic")
        self.assertEqual(scripts["Φαρμακείο Αθηνών"], "greek")

        verts, norms, uvs, tris_by_mat, mats, colors = res["mesh"]
        self.assertEqual(len(mats), 1)
        self.assertEqual(len(verts), 4 * 4)
        self.assertEqual(len(tris_by_mat[mats[0]]), 4 * 2)

        # Verify strict >= 0.55 m carriageway clearance on all sign centers
        cdata = furniture.prepare_carriageway_clearance([road])
        for s in res["signs"]:
            cx, cy, _ = s["center"]
            ec, *_ = furniture._nearest_edge_info(cx, cy, cdata)
            self.assertGreaterEqual(ec, 0.55)

    def test_1024x512_atlas_when_over_16_signs(self):
        entries = [(f"Shop {i}", "clothes") for i in range(20)]
        atlas = local_signboards.synthesize_tile_sign_atlas(entries, fast_mode=True)
        self.assertEqual((atlas["width"], atlas["height"]), (1024, 512))
        _assert_valid_bc7_dds(self, atlas["atlas_b_dds"], 1024, 512)


class PosterAtlasAndStreetLifeTest(unittest.TestCase):
    def test_poster_atlas_2k_bc7_exists_and_valid(self):
        b_path = os.path.join(SHAPES_DIR, "bne_posters_b.dds")
        e_path = os.path.join(SHAPES_DIR, "bne_posters_e.dds")
        self.assertTrue(os.path.exists(b_path))
        self.assertTrue(os.path.exists(e_path))
        with open(b_path, "rb") as fh:
            _assert_valid_bc7_dds(self, fh.read(), 4096, 2048)
        with open(e_path, "rb") as fh:
            _assert_valid_bc7_dds(self, fh.read(), 4096, 2048)

    def test_street_life_clearance_and_300_building_timing(self):
        # Build a dense 300-building urban tile with primary & secondary arterials, bus stops, plazas, cafes
        roads = [
            (
                "art_1",
                types.SimpleNamespace(cls="primary", kind="paved", width=11.0),
                np.array([[0.0, 0.0], [120.0, 0.0], [240.0, 0.0], [360.0, 0.0]], dtype=np.float64),
            ),
            (
                "art_2",
                types.SimpleNamespace(cls="secondary", kind="paved", width=8.5),
                np.array([[0.0, 90.0], [120.0, 90.0], [240.0, 90.0], [360.0, 90.0]], dtype=np.float64),
            ),
            (
                "res_1",
                types.SimpleNamespace(cls="residential", kind="paved", width=6.5),
                np.array([[0.0, 45.0], [360.0, 45.0]], dtype=np.float64),
            ),
        ]

        # 300 buildings arranged in urban blocks
        blds = []
        for row in range(10):
            by = 14.0 + row * 18.0
            if abs(by - 45.0) < 10.0 or abs(by - 90.0) < 11.0:
                by += 14.0
            for col in range(30):
                bx = 6.0 + col * 11.5
                ring = np.array([
                    [bx, by], [bx + 8.5, by], [bx + 8.5, by + 7.5], [bx, by + 7.5],
                ], dtype=np.float64)
                blds.append({"ring_xy": ring, "z": 0.0, "height": 10.0})
        self.assertEqual(len(blds), 300)

        bus_stops = [
            {"xy": (45.0, 6.2)},
            {"xy": (155.0, 6.2)},
            {"xy": (275.0, 95.0)},
        ]
        plazas = [
            {"xy": (90.0, 26.0)},
            {"xy": (210.0, 26.0)},
        ]
        cafes = [
            # Wide sidewalk (>= 2.8 m) -> should place
            {"xy": (30.0, 14.0), "tangent": (1.0, 0.0), "normal": (0.0, -1.0), "sidewalk_width": 3.5, "tables": 2},
            {"xy": (140.0, 14.0), "tangent": (1.0, 0.0), "normal": (0.0, -1.0), "sidewalk_width": 3.2, "tables": 2},
            # Narrow sidewalk (< 2.8 m) -> must NOT place
            {"xy": (200.0, 14.0), "tangent": (1.0, 0.0), "normal": (0.0, -1.0), "sidewalk_width": 1.8, "tables": 2},
        ]

        t0 = time.perf_counter()
        res = street_life.build_tile_street_life(
            roads=roads,
            bus_stops=bus_stops,
            cafes=cafes,
            plazas=plazas,
            buildings_list=blds,
            region_id="levant_mena",
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertIsNotNone(res)
        self.assertGreater(res["counts"]["billboards"], 0)
        self.assertGreater(res["counts"]["shelters"], 0)
        self.assertGreater(res["counts"]["clps"], 0)
        self.assertEqual(res["counts"]["cafes"], 2)  # narrow sidewalk cafe skipped

        # Strict carriageway clearance on every single placed item
        cdata = furniture.prepare_carriageway_clearance(roads)
        for item in res["placements"]:
            ec, *_ = furniture._nearest_edge_info(item["x"], item["y"], cdata)
            self.assertGreaterEqual(ec, 0.55, f"{item['kind']} violated 0.55m clearance: {ec:.3f}m")
            if item["kind"] == "bus_shelter":
                self.assertGreaterEqual(ec, 0.65)
            elif item["kind"] == "cafe_table":
                self.assertGreaterEqual(ec, 1.20)

        # Single combined batched mesh with at most 2 pooled materials (struct + regional posters)
        verts, norms, uvs, tris_by_mat, mats, colors = res["mesh"]
        self.assertLessEqual(len(mats), 2)
        self.assertEqual(res["poster_material"], "bne_posters_mena")
        self.assertIn(res["poster_material"], mats)
        self.assertIn(street_life.STRUCT_MATERIAL, mats)
        self.assertEqual(len(verts), len(norms))
        self.assertEqual(len(verts), len(uvs))
        self.assertEqual(len(verts), len(colors))

        # Strict performance budget: < 20 ms for dense 300-building urban tile
        self.assertLess(elapsed_ms, 20.0, f"street_life took {elapsed_ms:.2f} ms (budget < 20 ms)")

    def test_arterial_billboards_and_no_residential_clp_spam(self):
        """Billboards spawn only on commercial/arterial corridors (not tertiary/residential),
        and CLPs do not spam ordinary residential streets."""
        roads = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=11.0), np.array([[0.0, 0.0], [160.0, 0.0]], dtype=np.float64)),
            (2, types.SimpleNamespace(cls="residential", kind="paved", width=6.0), np.array([[40.0, -50.0], [40.0, 50.0]], dtype=np.float64)),
        ]
        blds = [{"ring_xy": [[10.0, 18.0], [22.0, 18.0], [22.0, 28.0], [10.0, 28.0]], "z": 0.0, "height": 9.0}]
        res = street_life.build_tile_street_life(
            roads=roads,
            bus_stops=[{"xy": (110.0, 8.0)}],
            buildings_list=blds,
            region_id="temperate_eu",
        )
        self.assertIsNotNone(res)
        self.assertGreaterEqual(res["counts"]["billboards"], 1)
        self.assertLessEqual(res["counts"]["billboards"], 2)
        self.assertGreaterEqual(res["counts"]["clps"], 1)
        cdata = furniture.prepare_carriageway_clearance(roads)
        for p in res["placements"]:
            ec, *_ = furniture._nearest_edge_info(p["x"], p["y"], cdata)
            if p["kind"] == "billboard":
                self.assertGreaterEqual(ec, 2.5)
            elif p["kind"] == "clp":
                self.assertGreaterEqual(ec, 0.65)
        # Ordinary residential street with no bus stops or plazas must spawn 0 CLPs and 0 billboards
        res_only = street_life.build_tile_street_life(
            roads=[(1, types.SimpleNamespace(cls="residential", kind="paved", width=6.0), np.array([[0.0, 0.0], [200.0, 0.0]], dtype=np.float64))],
            buildings_list=blds,
            region_id="temperate_eu",
        )
        self.assertIsNone(res_only)

    def test_buildings_global_brands_and_scenery_delta_pipeline(self):
        import json
        import tempfile
        import numpy as np
        import blockworker
        import buildings
        import roads as roadsmod

        ring = np.array([[0.0, 10.0], [16.0, 10.0], [16.0, 22.0], [0.0, 22.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=3, floor_h=3.2, height=9.6, roof="flat",
            roof_mat=buildings.ROOF_FLAT, facade="bne_bld_fac_white",
            cls="commercial", name="Aldi", brand="Aldi", region_pack="temperate_eu",
        )
        parts = buildings.build_parts([(spec, 0.0, 0.0)], lite=False, with_lod=True)
        self.assertTrue(parts)
        self.assertIn(global_brands.GLOBAL_BRAND_MATERIAL, parts[0][4])

        road_list = [(1, types.SimpleNamespace(cls="primary", kind="paved", width=9.0), np.array([[-40.0, 0.0], [120.0, 0.0]], dtype=np.float64))]
        sl_res = street_life.build_tile_street_life(
            roads=road_list,
            bus_stops=[{"xy": (40.0, 6.0)}],
            buildings_list=[{"ring_xy": ring, "z": 0.0, "height": 9.6}],
            region_id="temperate_eu",
        )
        ls_res = local_signboards.build_tile_local_signboards(
            [{"name": "Bäckerei Müller", "shop": "bakery", "xy": (8.0, 15.0)}],
            [{"ring_xy": ring, "z": 0.0, "height": 9.6}],
            road_list,
            tile_key="test_scenery_delta",
            fast_mode=True,
        )
        self.assertIsNotNone(sl_res)
        self.assertIsNotNone(ls_res)

        with tempfile.TemporaryDirectory() as tmp:
            de_faces = {
                ls_res["material"]: {
                    "texture": "levels/beamng_earth/stream/lsign_test_b.dds",
                    "emissive": True,
                    "emissiveMap": "levels/beamng_earth/stream/lsign_test_e.dds",
                    "nits": 35,
                }
            }
            vpath, _ = roadsmod.write_tile(
                tmp, "levels/beamng_earth/stream", 0, 0, 0, [], decals=False,
                bld=(parts[0], [[-1.0, 9.0, 0.0, 17.0, 23.0, 10.0]]),
                de_faces=de_faces,
                streetlife=sl_res["mesh"],
                signboards=ls_res["mesh"],
            )
            with open(os.path.join(tmp, os.path.basename(vpath)), encoding="utf-8") as fh:
                data = json.load(fh)
            sc_data = blockworker.scenery_delta_data(data)
            self.assertIn("streetlife", sc_data)
            self.assertIn("signboards", sc_data)
            self.assertIn("deFaces", sc_data)
            self.assertTrue(os.path.exists(os.path.join(tmp, os.path.basename(sc_data["streetlife"]["shape"]))))
            self.assertTrue(os.path.exists(os.path.join(tmp, os.path.basename(sc_data["signboards"]["shape"]))))
            sc_parts = blockworker.scenery_delta_parts({"streetlife": {}, "signboards": {}, "road": {}})
            self.assertIn("streetlife", sc_parts)
            self.assertIn("signboards", sc_parts)
            self.assertNotIn("road", sc_parts)

    def test_poster_and_sign_uv_orientation_upright_after_cdae_flip(self):
        """After cdae.py's tvert_v = 1 - uv_v flip, top vertices must sample v0 (top of PIL slot) and bottom v1."""
        roads = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=11.0),
             np.array([[0.0, 0.0], [200.0, 0.0]], dtype=np.float64)),
        ]
        res = street_life.build_tile_street_life(roads=roads, region_id="temperate_eu")
        self.assertIsNotNone(res)
        self.assertGreaterEqual(res["counts"]["billboards"], 1)
        verts, norms, uvs, tris_by_mat, _mats, _cols = res["mesh"]
        poster_tris = tris_by_mat[res["poster_material"]]
        # Each billboard has 2 poster faces (double-sided) = 4 tris = 8 verts
        self.assertGreaterEqual(len(poster_tris), 4)
        # Check every poster quad (groups of 2 tris = 4 verts)
        for q_idx in range(0, len(poster_tris), 2):
            v_idx = sorted(set(poster_tris[q_idx].tolist() + poster_tris[q_idx + 1].tolist()))
            self.assertEqual(len(v_idx), 4)
            qv = verts[v_idx]
            quv = uvs[v_idx]
            z_min, z_max = float(qv[:, 2].min()), float(qv[:, 2].max())
            top_v = quv[qv[:, 2] > 0.5 * (z_min + z_max), 1]
            bot_v = quv[qv[:, 2] <= 0.5 * (z_min + z_max), 1]
            # In cdae input UV space, top_v > bot_v so tvert_v = 1 - uv_v has tvert_top < tvert_bot (top-down DDS)
            self.assertTrue(np.all(top_v > bot_v), f"Expected top_v > bot_v for upright DDS, got top={top_v}, bot={bot_v}")
            tvert_top = 1.0 - top_v
            tvert_bot = 1.0 - bot_v
            self.assertTrue(np.all(tvert_top < tvert_bot))
            # Check triangle normal points outward (non-zero horizontal component)
            p0, p1, p2 = verts[poster_tris[q_idx]]
            fn = np.cross(p1 - p0, p2 - p0)
            self.assertGreater(float(np.hypot(fn[0], fn[1])), 1e-3)

        # Verify local_signboards and global_brands also satisfy top_v > bot_v
        ring = np.array([[0.0, 14.0], [16.0, 14.0], [16.0, 26.0], [0.0, 26.0]], dtype=np.float64)
        ls = local_signboards.build_tile_local_signboards(
            [{"name": "Bäckerei Müller", "shop": "bakery", "xy": (8.0, 18.0)}],
            [{"ring_xy": ring, "z": 0.0, "height": 9.0}],
            roads, tile_key="uv_check", fast_mode=True,
        )
        self.assertIsNotNone(ls)
        lv, _ln, luv, _lt, _lm, _lc = ls["mesh"]
        self.assertGreater(float(luv[2, 1]), float(luv[0, 1]), "local_signboards top_v must exceed bot_v")

        gb = global_brands.build_brand_fascia_mesh([{
            "center": (8.0, 14.0, 3.0), "tangent": (1.0, 0.0), "normal": (0.0, -1.0),
            "width": 3.0, "height": 0.8, "uv_rect": (0.1, 0.2, 0.2, 0.3),
        }])
        self.assertIsNotNone(gb)
        gv, _gn, guv, _gt, _gm, _gc = gb
        self.assertGreater(float(guv[2, 1]), float(guv[0, 1]), "global_brands top_v must exceed bot_v")

    def test_billboard_grounding_sloped_and_strict_exclusions(self):
        """18/1 billboards: poster bottom >= 1.8 m above ground on slopes, >= 2.5 m road clearance,
        >= 320 m spacing, <= 2 per tile, excluded from residential streets, bus stops (< 12 m), and poles (< 12 m)."""
        # 1. Sloped arterial terrain: poster_z0 must stay >= 1.8 m above highest ground under legs
        sloped_ground = lambda x, y: 10.0 + 0.04 * x
        arterial = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=11.0),
             np.array([[0.0, 0.0], [120.0, 0.0], [240.0, 0.0], [360.0, 0.0], [480.0, 0.0], [600.0, 0.0]], dtype=np.float64)),
        ]
        res = street_life.build_tile_street_life(roads=arterial, ground_fn=sloped_ground, region_id="temperate_eu")
        self.assertIsNotNone(res)
        bbs = [p for p in res["placements"] if p["kind"] == "billboard"]
        self.assertGreaterEqual(len(bbs), 2)
        self.assertLessEqual(len(bbs), 2)
        cdata = furniture.prepare_carriageway_clearance(arterial)
        for bb in bbs:
            self.assertGreaterEqual(bb["poster_z0"] - bb["z"], 1.8)
            ec, *_ = furniture._nearest_edge_info(bb["x"], bb["y"], cdata)
            self.assertGreaterEqual(ec, 2.5)
        for i in range(len(bbs)):
            for j in range(i + 1, len(bbs)):
                dist = math.hypot(bbs[i]["x"] - bbs[j]["x"], bbs[i]["y"] - bbs[j]["y"])
                self.assertGreaterEqual(dist, 319.9)
        # Adjacent billboards must pick distinct poster slots (no repeating ads down a street)
        self.assertEqual(len({bb["poster_slot"] for bb in bbs}), len(bbs))

        # 2. Residential/narrow village street must NEVER spawn 18/1 billboards
        village = [
            (1, types.SimpleNamespace(cls="residential", kind="paved", width=7.5),
             np.array([[0.0, 0.0], [250.0, 0.0]], dtype=np.float64)),
        ]
        res_v = street_life.build_tile_street_life(roads=village, region_id="temperate_eu")
        self.assertEqual(res_v["counts"]["billboards"] if res_v else 0, 0)

        # 3. Bus stop & streetlight pole within 12 m must block 18/1 billboard placement
        short_art = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=10.0),
             np.array([[0.0, 0.0], [60.0, 0.0]], dtype=np.float64)),
        ]
        res_blocked = street_life.build_tile_street_life(
            roads=short_art,
            bus_stops=[{"xy": (30.0, 8.0)}, {"xy": (30.0, -8.0)}],
            poles=[(30.0, 9.5), (30.0, -9.5)],
            region_id="temperate_eu",
        )
        self.assertEqual(res_blocked["counts"]["billboards"] if res_blocked else 0, 0)

    def test_write_tile_subtracts_tile_origin_and_alleestrasse_grounding(self):
        """Regression test for Alleestraße (51.47316, 7.76901), Im Stift (51.47275, 7.76635), and
        Fröndenberger Straße (51.45889, 7.77573):
        1. roads.write_tile must subtract [x0, y0, 0] from streetlife/signboards vertices so world coords match
           the exact sampled (x, y, z) instead of shifting by (-x0, -y0).
        2. Billboards, CLPs, and bus shelters must sample ground_z at final (x, y) and reject |z - road_z| > 3.0 m.
        """
        import json
        import tempfile
        import unittest.mock
        import geotiles
        import roads as roadsmod

        # Steep hillside like Alleestraße (51.47316, 7.76901): +15 m cliff on +Y verge, gentle +0.5 m on -Y verge
        gx, gy = geotiles.tile_of(51.47316, 7.76901)
        gbox = geotiles.geobox(gx, gy)
        x0, y0, _, _ = gbox.box

        def hillside_ground(x, y):
            if y > 5.0:
                return 145.0  # +15 m cliff above road at z=130 m
            if y < -5.0:
                return 130.6  # +0.6 m gentle verge
            return 130.0

        arterial = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=9.0),
             np.array([[-80.0, 0.0], [0.0, 0.0], [80.0, 0.0]], dtype=np.float64)),
        ]
        # Bus stop on +Y cliff must be rejected; bus stop on -Y gentle verge must be grounded to ~130.6 m
        res = street_life.build_tile_street_life(
            roads=arterial,
            bus_stops=[
                {"xy": (-20.0, 6.0), "z": 130.0},   # pushed onto +15 m cliff -> MUST be rejected
                {"xy": (20.0, -6.0), "z": 999.0},   # stale z=999 ignored; final (x, y) sampled -> ~130.6 m
            ],
            ground_fn=hillside_ground,
            region_id="temperate_eu",
        )
        self.assertIsNotNone(res)
        for pl in res["placements"]:
            self.assertIn("road_z", pl)
            self.assertLessEqual(
                abs(pl["z"] - pl["road_z"]), 3.0 + 1e-6,
                f"floating sky prop detected: {pl}",
            )
            self.assertGreaterEqual(pl["edge_clear_m"], 0.65 - 1e-3)

        # Verify write_tile subtracts [x0, y0, 0] before calling cdae.write
        captured = {}
        orig_write = None
        import cdae
        orig_write = cdae.write

        def spy_write(path, verts, *args, **kwargs):
            captured[os.path.basename(path)] = np.asarray(verts, dtype=np.float64).copy()
            return orig_write(path, verts, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            with unittest.mock.patch.object(cdae, "write", side_effect=spy_write):
                vpath, _ = roadsmod.write_tile(
                    tmp, "/v", 0, gbox, None, [],
                    streetlife=res["mesh"],
                )
            with open(os.path.join(tmp, os.path.basename(vpath)), "r", encoding="utf-8") as fh:
                tdata = json.load(fh)
            sl_entry = tdata["streetlife"]
            self.assertAlmostEqual(sl_entry["pos"][0], x0, places=3)
            self.assertAlmostEqual(sl_entry["pos"][1], y0, places=3)
            sl_name = os.path.basename(sl_entry["shape"])
            local_v = captured[sl_name]
            orig_v = np.asarray(res["mesh"][0], dtype=np.float64)
            # Reconstructed world position pos + local_v MUST equal orig_v (zero (-x0, -y0) shift!)
            world_v = local_v + np.array(sl_entry["pos"], dtype=np.float64)
            np.testing.assert_allclose(world_v, orig_v, atol=1e-4)

    def test_poster_atlas_32_editorial_and_civic_campaigns(self):
        """tools/build_poster_atlas.py must ship 32 distinct retail + civic/cultural campaigns (4096x2048)."""
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "build_poster_atlas",
            str(Path(__file__).resolve().parents[2] / "tools" / "build_poster_atlas.py"),
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(len(mod.POSTERS), 32)
        brands = {p[1] for p in mod.POSTERS}
        self.assertEqual(len(brands), 32, "all 32 poster slots must have distinct brands/campaigns")
        for required in ("REWE", "EDEKA", "LIDL", "ALDI", "TELEKOM", "VODAFONE", "DEUTSCHE BAHN", "IKEA",
                         "STADTTHEATER", "KUNSTMUSEUM", "PHILHARMONIE", "STADTFEST", "STADTWERKE", "ADAC"):
            self.assertIn(required, brands)
        albedo, emissive = mod.render_poster_atlases()
        self.assertEqual(albedo.size, (4096, 2048))
        self.assertEqual(emissive.size, (4096, 2048))

    def test_cross_tile_billboard_deduplication_and_face_separation(self):
        """Adjacent tiles sharing the same overlapping arterial road must never spawn duplicate/overlapping
        billboards (no Z-fighting flicker), and front/back poster faces must be separated by >= 0.22 m."""
        shared_road = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=11.0),
             np.array([[0.0, 128.0], [120.0, 128.0], [250.0, 128.0], [380.0, 128.0], [512.0, 128.0]], dtype=np.float64)),
        ]
        res_a = street_life.build_tile_street_life(
            roads=shared_road, region_id="temperate_eu", tile_bbox=(0.0, 0.0, 256.0, 256.0),
        )
        res_b = street_life.build_tile_street_life(
            roads=shared_road, region_id="temperate_eu", tile_bbox=(256.0, 0.0, 512.0, 256.0),
        )
        bbs_a = [p for p in (res_a["placements"] if res_a else []) if p["kind"] == "billboard"]
        bbs_b = [p for p in (res_b["placements"] if res_b else []) if p["kind"] == "billboard"]
        self.assertGreaterEqual(len(bbs_a) + len(bbs_b), 1)
        for p in bbs_a:
            self.assertTrue(0.0 <= p["x"] < 256.0 and 0.0 <= p["y"] < 256.0)
        for p in bbs_b:
            self.assertTrue(256.0 <= p["x"] < 512.0 and 0.0 <= p["y"] < 256.0)
        for pa in bbs_a:
            for pb in bbs_b:
                self.assertGreater(math.hypot(pa["x"] - pb["x"], pa["y"] - pb["y"]), 5.0,
                                   "adjacent tiles must never spawn overlapping billboards")
        # Verify front/back poster faces of each billboard are separated by >= 0.22 m with opposite normals
        res_check = res_a or res_b
        verts, _norms, _uvs, tris_by_mat, _mats, _cols = res_check["mesh"]
        ptris = tris_by_mat[res_check["poster_material"]]
        self.assertGreaterEqual(len(ptris), 4)
        c0 = verts[sorted(set(ptris[0].tolist() + ptris[1].tolist()))].mean(axis=0)
        c1 = verts[sorted(set(ptris[2].tolist() + ptris[3].tolist()))].mean(axis=0)
        sep = float(np.linalg.norm(c1 - c0))
        self.assertGreaterEqual(sep, 0.22, f"billboard front/back face separation {sep:.3f} m < 0.22 m")
        n0 = np.cross(verts[ptris[0][1]] - verts[ptris[0][0]], verts[ptris[0][2]] - verts[ptris[0][0]])
        n1 = np.cross(verts[ptris[2][1]] - verts[ptris[2][0]], verts[ptris[2][2]] - verts[ptris[2][0]])
        n0 /= np.linalg.norm(n0)
        n1 /= np.linalg.norm(n1)
        self.assertLess(float(np.dot(n0, n1)), -0.99, "front/back billboard faces must have opposite outward normals")

    def test_buildings_build_parts_merges_rooftop_props_for_non_dach_regions(self):
        """Regression test (Sofia 2026-12-18): rooftop_props.build_tile_rooftop_props returns a buildings-format
        6-tuple `(verts, uvs, tris, tri_mats_ndarray, mats, colors)`. buildings.build_parts must merge it without
        raising `AttributeError: 'numpy.ndarray' object has no attribute 'get'` for balkan_med/levant_mena/east_asia."""
        import buildings

        ring = np.array([[0.0, 0.0], [16.0, 0.0], [16.0, 12.0], [0.0, 12.0]], dtype=np.float64)
        coords_by_pack = {
            "balkan_med": (42.66252, 23.31710),   # Sofia
            "levant_mena": (30.0444, 31.2357),    # Cairo
            "east_asia": (35.6812, 139.7671),     # Tokyo
        }
        for pack, (la, lo) in coords_by_pack.items():
            spec = buildings.plan(
                ring,
                {"height": 12.0, "roof_shape": "flat", "brand": "McDonald's", "name": "McDonald's"},
                lat=la,
                lon=lo,
            )
            self.assertEqual(spec.region_pack, pack)
            parts = buildings.build_parts([(spec, 0.0, 0.0)], with_lod=True)
            self.assertTrue(parts, f"build_parts must succeed for region_pack={pack}")
            verts, uvs, tris, tmats, mats, colors = parts[0][:6]
            self.assertGreater(len(verts), 0)
            self.assertGreater(len(tris), 0)
            self.assertEqual(len(tmats), len(tris))
            self.assertEqual(len(colors), len(verts))
            self.assertIn("bne_bld_panel", mats, f"rooftop_props material must be merged for {pack}")

    def test_billboards_exclude_german_only_slots_outside_dach(self):
        """Regression test (Sofia/Algeria 2026-12-18): non-German regions must route to their own regional
        poster material (never bne_posters_de), and 18/1 billboards vs CLPs must map strictly to landscape
        (0..23) vs portrait (24..31) slots."""
        expected_by_country = {
            "DE": "bne_posters_de",
            "AT": "bne_posters_at_ch",
            "CH": "bne_posters_at_ch",
            "BG": "bne_posters_bg",
            "FR": "bne_posters_eu_west",
            "GB": "bne_posters_uk_ie",
            "DZ": "bne_posters_mena",
            "MA": "bne_posters_mena",
            "KZ": "bne_posters_central_asia",
            "US": "bne_posters_na",
            "BR": "bne_posters_latam",
            "JP": "bne_posters_east_asia",
        }
        for cc, expected_mat in expected_by_country.items():
            self.assertEqual(street_life.poster_material_for(country_code=cc), expected_mat)
            if cc != "DE":
                self.assertNotEqual(expected_mat, "bne_posters_de")

        # End-to-end build_tile_street_life in Sofia (BG) and Algiers (DZ)
        arterial = [
            (1, types.SimpleNamespace(cls="primary", kind="paved", width=11.0),
             np.array([[0.0, 0.0], [160.0, 0.0], [320.0, 0.0], [480.0, 0.0], [640.0, 0.0]], dtype=np.float64)),
        ]
        for cc, expected_mat in (("BG", "bne_posters_bg"), ("DZ", "bne_posters_mena")):
            res = street_life.build_tile_street_life(
                roads=arterial,
                bus_stops=[{"xy": (80.0, 9.0), "z": 0.0}],
                country_code=cc,
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["poster_material"], expected_mat)
            self.assertIn(expected_mat, res["mesh"][4])
            for pl in res["placements"]:
                if pl["kind"] == "billboard":
                    self.assertIn(pl["poster_slot"], range(0, 24))
                elif pl["kind"] in ("bus_shelter", "clp"):
                    self.assertIn(pl["poster_slot"], range(24, 32))

    def test_regional_poster_uv_slots_and_10_dds_atlases(self):
        """Verify 2048x2048 24-landscape + 8-portrait UV layout, upright orientation, and all 10 BC1/DXT1 DDS atlases."""
        # 1. UV layout checks: 0..23 in top 75%, 24..31 in bottom 25%
        for slot in range(24):
            u0, v0, u1, v1 = street_life.poster_uv_rect(slot)
            self.assertTrue(0.0 <= u0 < u1 <= 1.0)
            self.assertTrue(0.0 <= v0 < v1 <= 0.75, f"landscape slot {slot} v=[{v0},{v1}] outside [0, 0.75]")
        for slot in range(24, 32):
            u0, v0, u1, v1 = street_life.poster_uv_rect(slot)
            self.assertTrue(0.0 <= u0 < u1 <= 1.0)
            self.assertTrue(0.75 <= v0 < v1 <= 1.0, f"portrait slot {slot} v=[{v0},{v1}] outside [0.75, 1.0]")

        # 2. All 10 regional 2048x2048 DXT1 DDS atlases + shared 1024x1024 emissive mask exist & total < 35 MB
        posters_dir = os.path.join(REPO_ROOT, "mod", "beamng_earth", "art", "earth", "posters")
        total_bytes = 0
        for reg in street_life.POSTER_REGIONS:
            dds_path = os.path.join(posters_dir, f"bne_posters_{reg}_b.dds")
            self.assertTrue(os.path.exists(dds_path), f"Missing regional poster atlas: {dds_path}")
            data = open(dds_path, "rb").read()
            total_bytes += len(data)
            self.assertEqual(data[:4], b"DDS ")
            h, w = struct.unpack_from("<2I", data, 12)
            self.assertEqual((w, h), (2048, 2048), f"{reg} atlas size {(w, h)} != (2048, 2048)")
            fourcc = data[84:88]
            self.assertEqual(fourcc, b"DXT1", f"{reg} atlas fourcc {fourcc!r} != b'DXT1'")
            mip_count = struct.unpack_from("<I", data, 28)[0]
            self.assertGreaterEqual(mip_count, 10, f"{reg} atlas missing mipmaps (mip_count={mip_count})")

        e_path = os.path.join(posters_dir, "bne_posters_e.dds")
        self.assertTrue(os.path.exists(e_path), "Missing shared emissive mask bne_posters_e.dds")
        edata = open(e_path, "rb").read()
        total_bytes += len(edata)
        self.assertEqual(edata[:4], b"DDS ")
        eh, ew = struct.unpack_from("<2I", edata, 12)
        self.assertEqual((ew, eh), (1024, 1024))
        self.assertLess(total_bytes, 35 * 1024 * 1024, f"Total poster DDS size {total_bytes} >= 35 MB")

        # 3. All 10 materials registered in buildings.materials.json
        mat_path = os.path.join(SHAPES_DIR, "buildings.materials.json")
        mats = json.loads(open(mat_path, "r", encoding="utf-8").read())
        for reg in street_life.POSTER_REGIONS:
            mname = f"bne_posters_{reg}"
            self.assertIn(mname, mats, f"{mname} not registered in buildings.materials.json")
            self.assertEqual(mats[mname]["Stages"][0]["baseColorMap"], f"/art/earth/posters/bne_posters_{reg}_b.dds")
            self.assertEqual(mats[mname]["Stages"][0]["emissiveMap"], "/art/earth/posters/bne_posters_e.dds")


if __name__ == "__main__":
    unittest.main()
