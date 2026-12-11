"""Comprehensive Phase 4A unit tests: 120+ EU brands, vector logos, BC7 DDS, and emissive-mask atlases."""

import json
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

import numpy as np
from PIL import Image

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import bc7  # noqa: E402
import buildings  # noqa: E402
import fast  # noqa: E402
import geodesy  # noqa: E402
import imagery  # noqa: E402
import mapgeom  # noqa: E402
from de_street_enhancer import brand_registry, hooks, texture_atlas  # noqa: E402


class Phase4ABrandRegistryTest(unittest.TestCase):
    def test_120_plus_chains_18_plus_local_diy_post_and_16_fuel_brands(self):
        chains = [b for b in brand_registry.BRANDS if not b.is_local]
        locals_ = [b for b in brand_registry.BRANDS if b.is_local]
        self.assertGreaterEqual(len(chains), 120)
        self.assertGreaterEqual(len(locals_), 18)
        self.assertGreaterEqual(len(brand_registry.LOCAL_ARCHETYPES), 18)

        # All 8 DIY chains separated from OBI
        diy_keys = (
            "obi", "bauhaus", "hornbach", "toom",
            "hagebau", "hellweg", "globus_baumarkt", "baywa_bau",
        )
        for k in diy_keys:
            self.assertIn(k, brand_registry.BY_KEY)
        obi = brand_registry.BY_KEY["obi"]
        for forbidden in ("bauhaus", "toom", "hornbach", "hagebau", "hellweg", "baywa"):
            self.assertNotIn(forbidden, obi.aliases)

        self.assertEqual(brand_registry.match_poi(None, "BAUHAUS", "BAUHAUS Fachcentrum", "hardware_store")[0].key, "bauhaus")
        self.assertEqual(brand_registry.match_poi(None, "HORNBACH", "HORNBACH", "hardware_store")[0].key, "hornbach")
        self.assertEqual(brand_registry.match_poi(None, "toom", "toom Baumarkt", "hardware_store")[0].key, "toom")
        self.assertEqual(brand_registry.match_poi(None, "hagebaumarkt", "hagebaumarkt", "hardware_store")[0].key, "hagebau")
        self.assertEqual(brand_registry.match_poi(None, "HELLWEG", "HELLWEG Baumarkt", "hardware_store")[0].key, "hellweg")
        self.assertEqual(brand_registry.match_poi(None, "GLOBUS Baumarkt", "Globus Baumarkt", "hardware_store")[0].key, "globus_baumarkt")
        self.assertEqual(brand_registry.match_poi(None, "BayWa Bau & Garten", "BayWa Bau & Garten", "hardware_store")[0].key, "baywa_bau")

        # Post / Parcel separated cleanly from banks
        for k in ("deutsche_post", "dhl", "hermes", "dpd", "gls", "ups", "postbank", "sparkasse", "volksbank", "deutsche_bank", "commerzbank"):
            self.assertIn(k, brand_registry.BY_KEY)
        self.assertEqual(brand_registry.match_poi(None, "Deutsche Post", "Deutsche Post Filiale", "post_office")[0].key, "deutsche_post")
        self.assertEqual(brand_registry.match_poi(None, "DHL", "DHL Paketshop", "post_office")[0].key, "dhl")
        self.assertEqual(brand_registry.match_poi(None, "Postbank", "Postbank Finanzcenter", "bank")[0].key, "postbank")

        # All 16 fuel brands present
        fuel_16 = (
            "aral", "shell", "esso", "totalenergies", "jet", "avia", "bft", "star",
            "orlen", "hem", "westfalen", "q1", "classic", "hoyer", "oil", "agip", "raiffeisen_tank",
        )
        for fk in fuel_16:
            self.assertIn(fk, brand_registry.BY_KEY)
            self.assertIn(fk, texture_atlas.FUEL_PYLON_PALETTES)

        # Illuminated vs matte local archetypes
        self.assertTrue(brand_registry.BY_KEY["apotheke"].illuminated)
        self.assertEqual(brand_registry.BY_KEY["apotheke"].sign_style, "apotheke_cube")
        self.assertFalse(brand_registry.BY_KEY["arztpraxis"].illuminated)
        self.assertEqual(brand_registry.BY_KEY["arztpraxis"].sign_style, "brass_plaque")
        self.assertEqual(brand_registry.BY_KEY["arztpraxis"].interior_subtype, 2)
        self.assertEqual(brand_registry.BY_KEY["motel_one"].interior_subtype, 5)

    def test_multi_qid_and_14_point_aldi_equator_never_override_explicit(self):
        # Multi-QID resolution (Shell Q154950 & Q110716465, JET Q1688547 & Q568940)
        self.assertEqual(brand_registry.match_poi("Q154950", None, None, "gas_station")[0].key, "shell")
        self.assertEqual(brand_registry.match_poi("Q110716465", None, None, "gas_station")[0].key, "shell")
        self.assertEqual(brand_registry.match_poi("Q1688547", None, None, "gas_station")[0].key, "jet")
        self.assertEqual(brand_registry.match_poi("Q568940", None, None, "gas_station")[0].key, "jet")

        # 14-point Aldi-Äquator polyline
        self.assertEqual(len(brand_registry.ALDI_EQUATOR_POLYLINE), 14)
        # Düsseldorf (51.23, 6.78) is South -> aldi_sued; Dortmund (51.51, 7.47) is North -> aldi_nord
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=51.23, lon=6.78)[0].key, "aldi_sued")
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=51.51, lon=7.47)[0].key, "aldi_nord")
        # Leipzig (51.34, 12.37) is North -> aldi_nord; Munich (48.14, 11.58) is South -> aldi_sued
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=51.34, lon=12.37)[0].key, "aldi_nord")
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=48.14, lon=11.58)[0].key, "aldi_sued")

        # CRITICAL: Explicit Aldi Nord/Süd QID or explicit name is NEVER overridden by polyline
        self.assertEqual(brand_registry.match_poi("Q41171373", None, None, "supermarket", lat=48.14, lon=11.58)[0].key, "aldi_nord")
        self.assertEqual(brand_registry.match_poi("Q41171672", None, None, "supermarket", lat=53.55, lon=9.99)[0].key, "aldi_sued")
        self.assertEqual(brand_registry.match_poi(None, "ALDI Nord", "ALDI Nord", "supermarket", lat=48.14, lon=11.58)[0].key, "aldi_nord")
        self.assertEqual(brand_registry.match_poi(None, "ALDI Süd", "ALDI Süd", "supermarket", lat=53.55, lon=9.99)[0].key, "aldi_sued")

    def test_exclude_tokens_word_boundaries_fuzzy_and_zero_cat_hijack(self):
        # exclude_tokens prevent false matches ("Bauhaus-Archiv" != bauhaus/obi)
        sp_arch, lbl_arch = brand_registry.match_poi(None, None, "Bauhaus-Archiv", "museum", lat=52.5)
        self.assertNotIn(sp_arch.key, ("bauhaus", "obi"))
        self.assertEqual(lbl_arch, "Bauhaus-Archiv")

        sp_univ, _ = brand_registry.match_poi(None, None, "Bauhaus-Universität Weimar", "school", lat=50.98)
        self.assertNotIn(sp_univ.key, ("bauhaus", "obi"))

        # German fold + Unicode word boundary
        sp_mue, lbl_mue = brand_registry.match_poi(None, None, "Bäckerei Müller", "bakery", lat=48.14)
        self.assertEqual(sp_mue.key, "baeckerei")
        self.assertEqual(lbl_mue, "Bäckerei Müller")
        self.assertEqual(brand_registry.match_poi(None, None, "Projektladen", "shop", lat=48.5)[0].key, "local_shop")
        self.assertEqual(brand_registry.match_poi(None, None, "Landmarkt", "shop", lat=48.5)[0].key, "local_shop")

        # Tier 3 Damerau-Levenshtein >= 0.88 typo matching
        self.assertEqual(brand_registry.match_poi(None, None, "Sparkase", "bank")[0].key, "sparkasse")
        self.assertEqual(brand_registry.match_poi(None, None, "Hornbachs", "hardware_store")[0].key, "hornbach")
        self.assertEqual(brand_registry.match_poi(None, None, "Mediamark", "electronics_store")[0].key, "mediamarkt")
        self.assertEqual(brand_registry.match_poi(None, None, "Volskbank", "bank")[0].key, "volksbank")

        # Tier 4 ZERO category-to-chain hijacking
        for cat in ("supermarket", "hardware_store", "drugstore", "bank", "fast_food", "gas_station", "hotel"):
            sp, lbl = brand_registry.match_poi(None, None, "Dorfladen Schmidt", cat, lat=48.5)
            self.assertTrue(sp.is_local, f"category {cat} hijacked to chain {sp.key}")
            self.assertEqual(lbl, "Dorfladen Schmidt")
            sp_un, lbl_un = brand_registry.match_poi(None, None, None, cat, lat=48.5)
            self.assertTrue(sp_un is None or sp_un.is_local, f"unnamed {cat} hijacked to chain {sp_un}")
            self.assertTrue(bool(lbl_un))


class Phase4AVectorLogosAndBC7AtlasTest(unittest.TestCase):
    def test_brand_logos_json_compiled_and_covers_all_brands(self):
        logos_path = os.path.join(SERVER_DIR, "data", "brand_logos.json")
        self.assertTrue(os.path.exists(logos_path))
        with open(logos_path, "r", encoding="utf-8") as fh:
            logos = json.load(fh)
        emblems = logos["emblems"]
        brands_map = logos["brands"]
        self.assertGreaterEqual(len(emblems), 120)
        for b in brand_registry.BRANDS:
            self.assertIn(b.key, brands_map, f"missing brand_logos mapping for {b.key}")
            emb_key = brands_map[b.key]
            self.assertIn(emb_key, emblems)
            self.assertGreater(len(emblems[emb_key]), 0, f"empty vector primitives for {b.key}")

    def test_native_bc7_dds_and_atomic_write(self):
        self.assertTrue(hasattr(fast._ef, "encode_bc7_dds"))
        w, h = 128, 64
        arr = np.zeros((h, w, 4), dtype=np.uint8)
        arr[:, :, 0] = 204
        arr[:, :, 1] = 24
        arr[:, :, 2] = 36
        arr[:, :, 3] = 255
        data = bc7.encode_bc7_dds(arr, srgb=True, fast_mode=True)
        self.assertEqual(data[:4], b"DDS ")
        self.assertEqual(data[84:88], b"DX10")
        hdr_h, hdr_w = struct.unpack("<II", data[12:20])
        mip_cnt = struct.unpack("<I", data[28:32])[0]
        dxgi = struct.unpack("<I", data[128:132])[0]
        self.assertEqual((hdr_w, hdr_h), (w, h))
        self.assertEqual(mip_cnt, 8)  # 128 -> 64 -> 32 -> 16 -> 8 -> 4 -> 2 -> 1
        self.assertEqual(dxgi, bc7.DXGI_BC7_UNORM_SRGB)

        # Linear mode -> DXGI 98
        data_lin = bc7.encode_bc7_dds(arr, srgb=False, fast_mode=False)
        self.assertEqual(struct.unpack("<I", data_lin[128:132])[0], bc7.DXGI_BC7_UNORM)

        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "sub", "test_bc7_b.dds")
            nbytes = bc7.write_dds(out_path, arr, srgb=True, fast_mode=True)
            self.assertEqual(nbytes, len(data))
            self.assertTrue(os.path.exists(out_path))
            with open(out_path, "rb") as fh:
                self.assertEqual(fh.read(), data)

    def test_shop_1024x128_multipage_sharding_and_emissive_mask(self):
        # 1. Single pair check: 1024x128, pure black (0,0,0) frame/borders in emissive mask, lit text/logo inside
        rewe = brand_registry.BY_KEY["rewe"]
        base_img, em_img = texture_atlas.render_shop_fascia_pair(rewe, "REWE")
        self.assertEqual(base_img.size, (1024, 128))
        self.assertIsNotNone(em_img)
        self.assertEqual(em_img.size, (1024, 128))
        em_arr = np.asarray(em_img)
        # Outer 8px padding frame MUST be pure black (0, 0, 0)
        self.assertEqual(int(em_arr[:8, :, :].max()), 0)
        self.assertEqual(int(em_arr[-8:, :, :].max()), 0)
        self.assertEqual(int(em_arr[:, :8, :].max()), 0)
        self.assertEqual(int(em_arr[:, -8:, :].max()), 0)
        # Background corner inside frame (not logo/text) is black; interior has bright lit pixels
        self.assertEqual(em_img.getpixel((12, 12)), (0, 0, 0))
        self.assertGreater(int(em_arr.max()), 180)

        # Non-illuminated local sign has no emissive mask
        baeck = brand_registry.BY_KEY["baeckerei"]
        b_base, b_em = texture_atlas.render_shop_fascia_pair(baeck, "Bäckerei Hof")
        self.assertEqual(b_base.size, (1024, 128))
        self.assertIsNone(b_em)

        # 2. Multi-page sharding (>32 unique shops at 1024x128 produces >1 page, ZERO truncation!)
        entries = [
            (f"shop|rewe|REWE {i:03d}", (rewe, f"REWE {i:03d}"))
            for i in range(40)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            pages = texture_atlas.pack_atlas_pages(
                entries,
                lambda p: texture_atlas.render_shop_fascia_pair(p[0], p[1]),
                tmp,
                "/temp/v",
                prefix="sh",
                slot_w=texture_atlas.SHOP_SLOT_W,
                slot_h=texture_atlas.SHOP_SLOT_H,
                pad_px=texture_atlas.SHOP_INNER_PAD,
                use_bc7=True,
                bc7_fast_mode=True,
                emissive_pair=True,
            )
            self.assertEqual(len(pages), 2)
            all_uvs = {}
            for pg in pages:
                self.assertTrue(pg["dds_path"].endswith("_b.dds"))
                self.assertTrue(pg["emissive_dds_path"].endswith("_e.dds"))
                self.assertTrue(os.path.exists(pg["dds_path"]))
                self.assertTrue(os.path.exists(pg["emissive_dds_path"]))
                with open(pg["dds_path"], "rb") as fh:
                    b_bytes = fh.read()
                self.assertEqual(struct.unpack("<I", b_bytes[128:132])[0], bc7.DXGI_BC7_UNORM_SRGB)
                with open(pg["emissive_dds_path"], "rb") as fh:
                    e_info = imagery.read_dds_info(fh.read())
                self.assertGreater(e_info[2], 1)
                all_uvs.update(pg["uv_map"])
            self.assertEqual(len(all_uvs), 40)

    def test_portrait_256x768_fuel_pylon_and_hooks_emissive_matte(self):
        # Portrait 256x768 fuel pylon with 7-segment LEDs & pure-black emissive mask casing
        b_img, e_img = texture_atlas.render_fuel_pylon_pair("shell", "Shell", "1.759", "1.819", "1.679")
        self.assertEqual(b_img.size, (256, 768))
        self.assertEqual(e_img.size, (256, 768))
        e_arr = np.asarray(e_img)
        self.assertEqual(int(e_arr[:8, :, :].max()), 0)
        self.assertEqual(int(e_arr[-8:, :, :].max()), 0)
        # LED digits region in middle must glow strongly
        self.assertGreater(int(e_arr[240:640, 40:216, :].max()), 180)

        # Canopy fascia helper
        cf_b, cf_e = texture_atlas.render_canopy_fascia_pair(brand_registry.BY_KEY["aral"])
        self.assertEqual(cf_b.size, (1024, 128))
        self.assertIsNotNone(cf_e)

        # hooks.prepare_commercial_fascias emits BC7 _b.dds + _e.dds for lit chains and de_shm_ for matte locals
        frame = geodesy.EnuFrame(48.1351, 11.5820)
        road_poly = np.array([[0.0, 10.0], [200.0, 10.0]], dtype=np.float64)
        ring1 = np.array([[20.0, 18.0], [32.0, 18.0], [32.0, 28.0], [20.0, 28.0]], dtype=np.float64)
        ring2 = np.array([[50.0, 18.0], [62.0, 18.0], [62.0, 28.0], [50.0, 28.0]], dtype=np.float64)
        sp1 = buildings.Spec(ring=ring1, floors=2, floor_h=2.9, height=5.8, roof="gable", shop=False, cls="", seed=0.2, min_h=0.0)
        sp2 = buildings.Spec(ring=ring2, floors=2, floor_h=2.9, height=5.8, roof="gable", shop=False, cls="", seed=0.3, min_h=0.0)

        lon1, lat1 = frame.enu_to_geodetic(26.0, 22.0, 0.0)[1::-1]
        lon2, lat2 = frame.enu_to_geodetic(56.0, 22.0, 0.0)[1::-1]
        places = mapgeom.Features(
            layer="places",
            ids=np.array(["p1", "p2"], dtype=object),
            kind=np.array([mapgeom.POINT, mapgeom.POINT], dtype=np.int8),
            part_off=np.array([0, 1, 2], dtype=np.int64),
            ring_off=np.array([0, 1, 2], dtype=np.int64),
            coord_off=np.array([0, 1, 2], dtype=np.int64),
            lonlat=np.array([[lon1, lat1], [lon2, lat2]], dtype=np.float64),
            attrs={
                "operating_status": np.array(["open", "open"], dtype=object),
                "brand_wikidata": np.array(["Q16968817", None], dtype=object),
                "brand_name": np.array(["REWE", None], dtype=object),
                "name": np.array(["REWE", "Bäckerei Hof"], dtype=object),
                "basic_category": np.array(["supermarket", "bakery"], dtype=object),
                "taxonomy": np.array(["supermarket", "bakery"], dtype=object),
                "confidence": np.array([0.95, 0.95], dtype=np.float64),
            },
            rules={},
        )
        la, lo, _ = frame.enu_to_geodetic(road_poly[:, 0], road_poly[:, 1], 0.0)
        roads_l = mapgeom.Features(
            layer="roads",
            ids=np.array(["r0"], dtype=object),
            kind=np.array([mapgeom.LINE], dtype=np.int8),
            part_off=np.array([0, 1], dtype=np.int64),
            ring_off=np.array([0, 1], dtype=np.int64),
            coord_off=np.array([0, 2], dtype=np.int64),
            lonlat=np.column_stack([lo, la]),
            attrs={"class": np.array(["residential"], dtype=object)},
            rules={},
        )
        def _cell(_key, layers=(), kind="demand"):
            d = {}
            if "places" in layers:
                d["places"] = places
            if "roads" in layers:
                d["roads"] = roads_l
            return types.SimpleNamespace(layers=d)

        md = types.SimpleNamespace(cell=_cell)

        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            face, blob, _sup = hooks.prepare_commercial_fascias(md, frame, 0, 0, [(sp1, 0.0, 0.0), (sp2, 0.0, 0.0)], tmp, "/temp/v")
            self.assertIsNotNone(face)
            self.assertIsNotNone(blob)
            sh_mats = [k for k in face if k.startswith("bne_de_sh_")]
            shm_mats = [k for k in face if k.startswith("bne_de_shm_")]
            self.assertEqual(len(sh_mats), 1)
            self.assertEqual(len(shm_mats), 1)
            self.assertTrue(face[sh_mats[0]]["emissive"])
            self.assertIn("emissiveMap", face[sh_mats[0]])
            self.assertTrue(face[sh_mats[0]]["texture"].endswith("_b.dds"))
            self.assertTrue(face[sh_mats[0]]["emissiveMap"].endswith("_e.dds"))
            self.assertFalse(face[shm_mats[0]]["emissive"])
            self.assertNotIn("emissiveMap", face[shm_mats[0]])
            self.assertTrue(face[shm_mats[0]]["texture"].endswith("_b.dds"))


if __name__ == "__main__":
    unittest.main()
