"""Unit & performance tests for Global Brands Atlas, Multilingual Local Signboards & Street Life."""

import json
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
            _assert_valid_bc7_dds(self, fh.read(), 2048, 2048)
        with open(e_path, "rb") as fh:
            _assert_valid_bc7_dds(self, fh.read(), 2048, 2048)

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

        # Single combined batched mesh with at most 2 pooled materials (struct + posters)
        verts, norms, uvs, tris_by_mat, mats, colors = res["mesh"]
        self.assertLessEqual(len(mats), 2)
        self.assertIn(street_life.POSTER_MATERIAL, mats)
        self.assertIn(street_life.STRUCT_MATERIAL, mats)
        self.assertEqual(len(verts), len(norms))
        self.assertEqual(len(verts), len(uvs))
        self.assertEqual(len(verts), len(colors))

        # Strict performance budget: < 20 ms for dense 300-building urban tile
        self.assertLess(elapsed_ms, 20.0, f"street_life took {elapsed_ms:.2f} ms (budget < 20 ms)")


if __name__ == "__main__":
    unittest.main()
