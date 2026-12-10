"""Targeted tests for Phase 1C: Tag Enrichment, Color Fidelity & Static PBR v1.5 Completeness."""
import json
import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
for _p in (SERVER_DIR, TESTS_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import borderfixtures  # noqa: E402
import buildings as bld  # noqa: E402
import fast  # noqa: E402
import francehouses  # noqa: E402
import geodesy  # noqa: E402
import mapdata  # noqa: E402
import mapgeom  # noqa: E402
import osmcolours  # noqa: E402
import overture  # noqa: E402
from de_street_enhancer import classifier, facade_style  # noqa: E402


def _rect(w=10.0, d=8.0):
    return np.array([[0.0, 0.0], [w, 0.0], [w, d], [0.0, d], [0.0, 0.0]], dtype=np.float64)


class _Feats:
    def __init__(self, ids, rings, **attrs):
        self.ids = np.asarray(ids, dtype=object)
        self._rings = [np.asarray(r, dtype=np.float64) for r in rings]
        self.kind = np.full(len(ids), mapgeom.POLYGON, dtype=np.uint8)
        self.attrs = {k: np.asarray(v, dtype=object) for k, v in attrs.items()}

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        return [[self._rings[i]]]


class Phase1CTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        borderfixtures.require()

    def test_overture_tag_enrichment_and_tolerant(self):
        for layer in ("buildings", "building_parts"):
            spec = overture.LAYERS[layer]
            self.assertIn("roof_levels", spec["float"])
            self.assertIn("roof_angle", spec["float"])
            present = {
                c.strip()
                for c in overture._top_items(spec["cols"])
                if c.strip().isidentifier()
            } | {"names", "sources"}
            got = overture.tolerant(spec, present - {"roof_levels", "roof_angle"}, layer)
            items = [c.strip() for c in overture._top_items(got["cols"])]
            self.assertIn("NULL AS roof_levels", items)
            self.assertIn("NULL AS roof_angle", items)
        pspec = overture.LAYERS["places"]
        self.assertIn("taxonomy_hierarchy", pspec["text"])
        self.assertIn("taxonomy.hierarchy", pspec["cols"])

    def test_places_slim_caches_de_retail_pois_without_places_thrashing(self):
        # Empty-rows case in DE (no gas/EV/dev rows, 1 bakery POI) -> slim has len==0 but preserves _de_retail_pois
        lon, lat = 11.5755, 48.1372  # Munich
        f = mapgeom.Features(
            "places",
            np.array(["poi-1"], dtype=object),
            np.array([mapgeom.POINT], dtype=np.uint8),
            np.array([0, 1], dtype=np.int64),
            np.array([0, 1], dtype=np.int64),
            np.array([0, 1], dtype=np.int64),
            np.array([[lon, lat]], dtype=np.float64),
            None,
            None,
            None,
            {
                "name": np.array(["Bäckerei Huber"], dtype=object),
                "brand_name": np.array([""], dtype=object),
                "brand_wikidata": np.array([""], dtype=object),
                "taxonomy": np.array([""], dtype=object),
                "taxonomy_hierarchy": np.array(["eat_and_drink|bakery|artisan_bakery"], dtype=object),
                "basic_category": np.array(["food_and_drink"], dtype=object),
                "operating_status": np.array(["open"], dtype=object),
                "confidence": np.array([0.9], dtype=np.float32),
            },
            {},
        )
        slim = mapdata.slim_places(f)
        self.assertEqual(len(slim), 0)
        self.assertIn("_de_retail_pois", slim.__dict__)
        self.assertEqual(len(slim.__dict__["_de_retail_pois"]), 1)
        self.assertGreater(mapdata._slim_nbytes(slim), 1024)

        frame = geodesy.EnuFrame(lat, lon)
        calls = []

        class _SlimOnlyMD:
            def places_slim(self, key, kind="demand"):
                calls.append(("places_slim", key))
                return slim

            def cell(self, key, layers=(), kind="demand"):
                raise AssertionError(f"must not fetch full cell {layers}")

        got = classifier.load_tile_pois(_SlimOnlyMD(), frame, [(14, 0, 0)], 0.0, 0.0)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0].display_name, "Bäckerei Huber")
        self.assertEqual(len(calls), 1)

        # Outside DE (NYC) -> slim_places skips _de_retail_pois
        f_nyc = mapgeom.Features(
            "places",
            f.ids,
            f.kind,
            f.part_off,
            f.ring_off,
            f.coord_off,
            np.array([[-73.9857, 40.7484]], dtype=np.float64),
            None,
            None,
            None,
            f.attrs,
            {},
        )
        slim_nyc = mapdata.slim_places(f_nyc)
        self.assertNotIn("_de_retail_pois", slim_nyc.__dict__)

    def test_obc2_round_trip_and_backward_compatibility(self):
        import build_osm_building_colours as bc
        fast.require(osmcolours.NATIVE, "obc_decode")
        if not hasattr(fast._ef, "obc_decode_v2"):
            self.skipTest("obc_decode_v2 not built in active earthfast module")

        k1 = np.array([2 * 100, 2 * 200], np.uint64)
        f1 = np.array([0xAABBCC, -1], np.int32)
        r1 = np.array([-1, 0x112233], np.int32)
        obc1 = bc.encode_tile(k1, f1, r1)
        obc2 = osmcolours.encode_obc2_section([
            (2 * 100, {
                "building:material": "brick",
                "roof:material": "roof_tiles",
                "roof:levels": 2.0,
                "roof:angle": 35.0,
                "ridge_az": 0.0,
            }),
            (2 * 300, {
                "denomination": "catholic",
                "historic": "yes",
                "tower:type": "bell_tower",
            }),
        ])
        blob = bc.ots.deflate(obc1 + obc2)

        # Legacy OBC1 decoder parses OBC1 seamlessly and ignores trailing OBC2
        dk, df, dr = fast._ef.obc_decode(blob)
        np.testing.assert_array_equal(dk, k1)
        np.testing.assert_array_equal(df, f1)
        np.testing.assert_array_equal(dr, r1)

        # V2 decoder extracts both OBC1 + OBC2
        dk2, df2, dr2, ext = fast._ef.obc_decode_v2(blob)
        np.testing.assert_array_equal(dk2, k1)
        self.assertIsNotNone(ext)
        extras = {}
        osmcolours._unpack_obc2(ext, extras)
        self.assertEqual(extras[200]["facade_material"], "brick")
        self.assertEqual(extras[200]["roof_material"], "roof_tiles")
        self.assertAlmostEqual(extras[200]["roof_levels"], 2.0)
        self.assertAlmostEqual(extras[200]["roof_angle"], 35.0)
        self.assertAlmostEqual(extras[200]["ridge_az"], 0.0)
        self.assertEqual(extras[600]["denomination"], "catholic")
        self.assertEqual(extras[600]["historic"], "yes")
        self.assertEqual(extras[600]["tower:type"], "bell_tower")

        # Index.fill applies OBC1 & OBC2 only where Overture attributes are missing
        idx = osmcolours.Index((dk2, df2, dr2), extras=extras)
        at = {"facade_color": None, "facade_material": None, "ridge_az": None}
        filled = idx.fill(at, "w100@1")
        self.assertEqual(filled["facade_color"], "#aabbcc")
        self.assertEqual(filled["facade_material"], "brick")
        self.assertAlmostEqual(filled["ridge_az"], 0.0)
        kept = {"facade_color": "#010203", "facade_material": "stone", "ridge_az": 90.0}
        self.assertEqual(idx.fill(kept, "w100@1")["facade_material"], "stone")
        self.assertAlmostEqual(idx.fill(kept, "w100@1")["ridge_az"], 90.0)

    def test_building_parts_preserve_floors_min_floor_and_name(self):
        frame = geodesy.EnuFrame(48.1372, 11.5755)
        e = np.array([10.0, 22.0, 22.0, 10.0, 10.0])
        n = np.array([10.0, 10.0, 20.0, 20.0, 10.0])
        la, lo, _ = frame.enu_to_geodetic(e, n, 0.0)
        ll = np.stack([lo, la], 1)
        b = _Feats(["B1"], [ll], **{"class": ["commercial"], "height": [20.0]})
        parts = _Feats(
            ["P1"],
            [ll],
            **{
                "building_id": ["B1"],
                "height": [20.0],
                "min_height": [8.0],
                "num_floors": [5.0],
                "min_floor": [2.0],
                "name": ["North Wing"],
            },
        )
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "off"}):
            items = bld.tile_buildings(
                frame, 0.0, 0.0, 128.0, 128.0, [b],
                lambda x, y: np.zeros(np.shape(x)), part_layers=[parts],
            )
        self.assertEqual(len(items), 1)
        spec = items[0][0]
        self.assertEqual(spec.floors, 3)

    def test_explicit_color_and_material_preserved_on_garage_industrial_barn_shed(self):
        ring = _rect(14.0, 10.0)
        big_ring = _rect(50.0, 30.0)
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            for cls, r_use in (("garage", ring), ("barn", ring), ("shed", ring), ("industrial", big_ring)):
                s_mat = bld.plan(r_use, {"class": cls, "facade_material": "brick", "roof_shape": "flat"}, 0, 48.1372, 11.5755)
                self.assertEqual(s_mat.band, bld.BAND_BRICK, f"{cls} kept explicit brick")
                s_col = bld.plan(
                    r_use,
                    {"class": cls, "facade_material": "plaster", "facade_color": "#b04030", "roof_shape": "flat"},
                    0, 48.1372, 11.5755,
                )
                mat_name, _ = bld.LOOKS[s_col.facade]
                self.assertNotEqual(mat_name, bld.PANEL, f"{cls} did not overwrite explicit plaster+color")
                self.assertNotEqual(mat_name, bld.METALWALL, f"{cls} did not overwrite explicit plaster+color")

    def test_soft_gamut_clamp_preserves_moderate_cool_hues(self):
        # Moderate slate-blue plaster (s ~ 0.30) retains sat > 0.18 instead of flat 0.18 clamp
        r, g, b = facade_style.grade_wall_rgb((0.49, 0.60, 0.70), is_brick=False)
        import colorsys
        _, s, _ = colorsys.rgb_to_hsv(r, g, b)
        self.assertGreater(s, 0.18)
        self.assertLess(s, 0.28)

    def test_roof_photo_with_roof_material_in_buildings_and_francehouses(self):
        ring = _rect(12.0, 9.0)
        photo_rgb = (0.35, 0.25, 0.20)
        s_tile = bld.plan(
            ring,
            {"class": "house", "roof_shape": "gabled", "roof_material": "tile", "_roof_photo": photo_rgb},
            0, 39.2, -76.6,
        )
        self.assertTrue(str(s_tile.roof_mat).startswith(bld.ROOF_TILES + "|c_"))
        sky = bld._sky_colour(s_tile.roof_mat, 1.0)
        self.assertLess(sky[0], 110, "roof_photo darkened terracotta tile roof even when roof_material set")

        with mock.patch.object(francehouses, "ON", True):
            s_fr = bld.plan(
                ring,
                {
                    "class": "house",
                    "num_floors": 2,
                    "roof_shape": "gabled",
                    "roof_material": "tile",
                    "_roof_photo": photo_rgb,
                    "seed_id": "fr-roof-photo",
                },
                0, 48.77, 7.85,
            )
        self.assertIsNotNone(s_fr.fr_house)
        mat, tint = bld.LOOKS[s_fr.roof_mat]
        self.assertTrue(mat.startswith("bne_fr_house_"))
        self.assertLess(tint[0], 0.55)

    def test_static_pbr_v15_completeness(self):
        root = Path(REPO_ROOT)
        b_mats = json.loads((root / "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/buildings.materials.json").read_text())
        t_mats = json.loads((root / "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/tunnel.materials.json").read_text())
        fr_mats = json.loads((root / "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/fr_houses/main.materials.json").read_text())
        tex_man = json.loads((root / "mod/texture_sources/textures.json").read_text())["textures"]

        for m in ("bne_bld_roof_flat", "bne_bld_panel", "bne_bld_metalwall"):
            st = b_mats[m]["Stages"][0]
            self.assertIn("normalMap", st)
            self.assertIn("roughnessMap", st)
            self.assertIn("ambientOcclusionMap", st)
        self.assertIn("metallicMap", b_mats["bne_bld_metalwall"]["Stages"][0])

        self.assertTrue(t_mats["bne_bridge_concrete"]["Stages"][0].get("vertColor"))
        self.assertTrue(b_mats["bne_bld_concrete"]["Stages"][0].get("vertColor"))

        for m in ("bne_bld_solar", "bne_bld_timber", "bne_bld_brick_neutral"):
            self.assertIn(m, b_mats)
            self.assertEqual(b_mats[m]["version"], 1.5)
            st = b_mats[m]["Stages"][0]
            self.assertTrue(st.get("vertColor"))
            for key in ("baseColorMap", "normalMap", "roughnessMap"):
                self.assertIn(key, st)
                rel = st[key].lstrip("/")
                self.assertIn(rel, tex_man)
                src = root / "mod" / "texture_sources" / tex_man[rel]["source"]
                self.assertTrue(src.is_file(), src)
                with Image.open(src) as im:
                    self.assertEqual(im.size, (512, 512))

        for k, v in fr_mats.items():
            st = v["Stages"][0]
            if "baseColorMap" in st:
                self.assertIn("roughnessMap", st, k)
                self.assertIn(st["roughnessMap"].lstrip("/"), tex_man, k)


if __name__ == "__main__":
    unittest.main()
