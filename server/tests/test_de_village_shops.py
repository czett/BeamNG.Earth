"""Tests for German village shop fascias, brand logos, fuel totems, parking & driveway aprons."""

import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import buildings  # noqa: E402
import cdae  # noqa: E402
import de_enhancer  # noqa: E402
import geodesy  # noqa: E402
import geotiles  # noqa: E402
import mapgeom  # noqa: E402
import roads as roadsmod  # noqa: E402
from de_street_enhancer import (  # noqa: E402
    brand_registry,
    classifier,
    furniture_de,
    hooks,
    parking_de,
    placement,
    texture_atlas,
)


MUNICH = (48.1351, 11.5820)
DORTMUND = (51.5136, 7.4653)
HAMBURG = (53.5511, 9.9937)


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.zeros(len(x), dtype=np.float64)


def _road_spec(cls="residential", width=6.5, subclass=None):
    if subclass is not None:
        return types.SimpleNamespace(width=width, kind="paved", urban=True, cls=cls, oneway=False, walk=True, subclass=subclass)
    return roadsmod.Spec(width=width, kind="paved", urban=True, cls=cls, oneway=False, walk=True)


def _make_places_md(frame, poi_rows, road_lines_world=None):
    """Build a minimal in-memory MapData stub with `places` and optional `roads` layers."""
    if poi_rows:
        lonlat = np.array(
            [frame.enu_to_geodetic(px, py, 0.0)[1::-1] for _, px, py, *_ in poi_rows],
            dtype=np.float64,
        )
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
    else:
        places = None

    roads_layer = None
    if road_lines_world:
        coords = []
        coord_off = [0]
        ring_off = [0]
        part_off = [0]
        cls_list = []
        ids = []
        for idx, (cls_name, pts) in enumerate(road_lines_world):
            la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], 0.0)
            coords.append(np.column_stack([lo, la]))
            coord_off.append(coord_off[-1] + len(pts))
            ring_off.append(ring_off[-1] + 1)
            part_off.append(part_off[-1] + 1)
            cls_list.append(cls_name)
            ids.append(f"r_{idx}")
        roads_layer = mapgeom.Features(
            layer="roads",
            ids=np.array(ids, dtype=object),
            kind=np.array([mapgeom.LINE] * len(road_lines_world), dtype=np.int8),
            part_off=np.array(part_off, dtype=np.int64),
            ring_off=np.array(ring_off, dtype=np.int64),
            coord_off=np.array(coord_off, dtype=np.int64),
            lonlat=np.concatenate(coords),
            attrs={"class": np.array(cls_list, dtype=object)},
            rules={},
        )

    def _cell(_key, layers=(), kind="demand"):
        d = {}
        if "places" in layers and places is not None:
            d["places"] = places
        if "roads" in layers and roads_layer is not None:
            d["roads"] = roads_layer
        return types.SimpleNamespace(layers=d)

    return types.SimpleNamespace(cell=_cell)


class DeVillageShopsTest(unittest.TestCase):
    def test_1_pitched_untyped_building_with_edeka_poi_produces_deshops_and_defaces(self):
        frame = geodesy.EnuFrame(*MUNICH)
        ring = np.array([[40.0, 50.0], [60.0, 50.0], [60.0, 64.0], [40.0, 64.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=2, floor_h=2.8, height=5.6,
            roof="gable", cls="", shop=False, seed=0.25,
            sign=None, front=None, street=(0,), min_h=0.0,
        )
        road_poly = np.array([[10.0, 44.0], [90.0, 44.0]], dtype=np.float64)
        md = _make_places_md(
            frame,
            [("poi_edeka", 50.0, 56.0, "Q701755", "EDEKA", "EDEKA Dorfmarkt", "supermarket")],
            road_lines_world=[("residential", road_poly)],
        )
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            targets, suppress = classifier.classify_commercial_buildings(
                [(spec, 0.0, 0.0)],
                classifier.load_tile_pois(md, frame, [(0, 0)], 0.0, 0.0, box=(0.0, 0.0, 256.0, 256.0)),
                frame, 0.0, 0.0,
            )
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0].spec_brand.key, "edeka")
            self.assertIn(id(spec), suppress)

            with tempfile.TemporaryDirectory() as tmp:
                face, blob, sup = de_enhancer.prepare_shops(
                    md, frame, 0, 0, [(spec, 0.0, 0.0)], tmp, "/temp/beamngEarth/s1"
                )
                self.assertIsNotNone(face)
                self.assertIsNotNone(blob)
                self.assertIn(id(spec), sup)
                sh_keys = [k for k in face if k.startswith("bne_de_sh_")]
                self.assertEqual(len(sh_keys), 1)
                sh_mat = sh_keys[0]
                self.assertTrue(face[sh_mat]["emissive"])
                self.assertLessEqual(face[sh_mat]["nits"], 48)

                decoded = cdae.decode(blob)
                mat_names = [m["name"] for m in decoded["materials"]]
                self.assertIn(sh_mat, mat_names)
                self.assertGreater(len(decoded["meshes"]), 0)

                # Verify uv key 'shop|edeka|...' is generated by atlas packing
                _, _, _, uv_map, _ = texture_atlas.pack_atlas(
                    [(f"shop|{t.spec_brand.key}|{t.label}", (t.spec_brand, t.label)) for t in targets],
                    lambda p: texture_atlas.render_shop_fascia(p[0], p[1]),
                    None, None, "sh",
                )
                self.assertTrue(any(k.startswith("shop|edeka|") for k in uv_map))

    def test_2_edge_fallback_when_sign_front_street_all_none(self):
        frame = geodesy.EnuFrame(*MUNICH)
        ring = np.array([[80.0, 80.0], [92.0, 80.0], [92.0, 90.0], [80.0, 90.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=1, floor_h=3.0, height=3.0,
            roof="gable", cls="", shop=False, seed=0.41,
            sign=None, front=None, street=None, min_h=0.0,
        )
        road_poly = np.array([[60.0, 72.0], [110.0, 72.0]], dtype=np.float64)
        poi_lat, poi_lon, _ = frame.enu_to_geodetic(86.0, 85.0, 0.0)
        pois = [(
            classifier.RetailCandidate("p_edeka", float(poi_lon), float(poi_lat), "edeka", "EDEKA", "supermarket", 0.95),
            np.array([86.0, 85.0], dtype=np.float64),
        )]

        # Without road polyline -> skipped cleanly
        t_no_road, _ = classifier.classify_commercial_buildings([(spec, 0.0, 0.0)], pois, frame, 0.0, 0.0)
        self.assertEqual(t_no_road, [])

        # With road polyline south of building -> selects edge 0 facing -Y
        t_with_road, _ = classifier.classify_commercial_buildings(
            [(spec, 0.0, 0.0)], pois, frame, 0.0, 0.0, roads=[road_poly]
        )
        self.assertEqual(len(t_with_road), 1)
        self.assertLess(float(t_with_road[0].out_normal[1]), -0.9)
        self.assertGreaterEqual(t_with_road[0].height_m, 0.28)

        # Also verify narrow 2.6 m wall & 1-2 storey band clamping work cleanly
        narrow_ring = np.array([[20.0, 20.0], [22.6, 20.0], [22.6, 26.0], [20.0, 26.0]], dtype=np.float64)
        narrow_spec = buildings.Spec(
            ring=narrow_ring, floors=2, floor_h=2.7, height=5.4,
            roof="gable", cls="", shop=False, seed=0.12,
            sign=None, front=None, street=None, min_h=0.0,
        )
        n_lat, n_lon, _ = frame.enu_to_geodetic(21.3, 23.0, 0.0)
        narrow_pois = [(
            classifier.RetailCandidate("p_rewe", float(n_lon), float(n_lat), "rewe", "REWE", "supermarket", 0.9),
            np.array([21.3, 23.0], dtype=np.float64),
        )]
        t_narrow, _ = classifier.classify_commercial_buildings(
            [(narrow_spec, 0.0, 0.2)], narrow_pois, frame, 0.0, 0.0,
            roads=[np.array([[10.0, 15.0], [40.0, 15.0]], dtype=np.float64)],
        )
        self.assertEqual(len(t_narrow), 1)
        self.assertGreaterEqual(t_narrow[0].height_m, 0.28)

    def test_3_no_64_entry_starvation_and_separate_housenumber_atlas(self):
        # REWE + Lidl + dm + 72 more unique targets = 75 total; all must appear in uv_map
        entries = [
            ("shop|rewe|REWE", (brand_registry.BY_KEY["rewe"], "REWE")),
            ("shop|lidl|Lidl", (brand_registry.BY_KEY["lidl"], "Lidl")),
            ("shop|dm|dm", (brand_registry.BY_KEY["dm"], "dm")),
        ]
        for i in range(72):
            entries.append((f"shop|local_shop|Laden {i:03d}", (brand_registry.BY_KEY["local_shop"], f"Laden {i:03d}")))

        with tempfile.TemporaryDirectory() as tmp:
            mat, disk, _vfs, uv_map, _img = texture_atlas.pack_atlas(
                entries, lambda p: texture_atlas.render_shop_fascia(p[0], p[1]), tmp, "/temp/v", "sh"
            )
            self.assertIsNotNone(mat)
            self.assertTrue(os.path.exists(disk))
            self.assertEqual(len(uv_map), 75)
            for key, _ in entries:
                self.assertIn(key, uv_map)

        # Also verify hooks.prepare_commercial_fascias keeps REWE+Lidl+dm unstarved alongside 80 house numbers
        frame = geodesy.EnuFrame(*MUNICH)
        road_poly = np.array([[0.0, 10.0], [250.0, 10.0]], dtype=np.float64)
        poi_rows = [
            ("p_rewe", 25.0, 22.0, "Q16968817", "REWE", "REWE", "supermarket"),
            ("p_lidl", 55.0, 22.0, "Q151954", "Lidl", "Lidl", "supermarket"),
            ("p_dm", 85.0, 22.0, "Q266572", "dm", "dm", "drugstore"),
        ]
        items = []
        for x_off in (20.0, 50.0, 80.0):
            r = np.array([[x_off, 18.0], [x_off + 12.0, 18.0], [x_off + 12.0, 28.0], [x_off, 28.0]], dtype=np.float64)
            items.append((buildings.Spec(ring=r, floors=2, floor_h=2.9, height=5.8, roof="gable", shop=False, cls="", seed=0.2, min_h=0.0), 0.0, 0.0))
        # Add 80 residential houses with unique house numbers (20+ hngrid slots)
        for k in range(80):
            hx = 10.0 + (k % 20) * 11.0
            hy = 60.0 + (k // 20) * 20.0
            hr = np.array([[hx, hy], [hx + 7.0, hy], [hx + 7.0, hy + 8.0], [hx, hy + 8.0]], dtype=np.float64)
            items.append((buildings.Spec(ring=hr, floors=2, floor_h=2.8, height=5.6, roof="gabled", shop=False, cls="house", seed=0.3, door=(0, 3.5), min_h=0.0, de_hn=str(100 + k)), 0.0, 0.0))

        md = _make_places_md(frame, poi_rows, road_lines_world=[("residential", road_poly)])
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            face, blob, _sup = hooks.prepare_commercial_fascias(md, frame, 0, 0, items, tmp, "/temp/v")
            self.assertIsNotNone(face)
            self.assertIsNotNone(blob)
            sh_keys = [k for k in face if k.startswith("bne_de_sh_")]
            hn_keys = [k for k in face if k.startswith("bne_de_hn_")]
            self.assertEqual(len(sh_keys), 1)
            self.assertEqual(len(hn_keys), 1)
            self.assertTrue(face[sh_keys[0]]["emissive"])
            self.assertLessEqual(face[sh_keys[0]]["nits"], 48)
            self.assertFalse(face[hn_keys[0]]["emissive"])

    def test_4_defaces_emissive_nits_and_missing_uv_skip(self):
        # deFaces shop material is emissive with nits <= 48, and missing UV skips cleanly with warning
        t1 = classifier.ShopTarget(
            building_idx=0,
            center_xy=np.array([20.0, 20.0]),
            d_along=np.array([1.0, 0.0]),
            out_normal=np.array([0.0, -1.0]),
            width_m=4.0, height_m=0.7, z_bottom=3.0, z_top=3.7,
            spec_brand=brand_registry.BY_KEY["rewe"],
            label="REWE",
        )
        t_missing = classifier.ShopTarget(
            building_idx=1,
            center_xy=np.array([40.0, 20.0]),
            d_along=np.array([1.0, 0.0]),
            out_normal=np.array([0.0, -1.0]),
            width_m=4.0, height_m=0.7, z_bottom=3.0, z_top=3.7,
            spec_brand=brand_registry.BY_KEY["lidl"],
            label="Lidl",
        )
        with self.assertLogs("earthd.de_enhancer", level="WARNING") as cm:
            blob = placement.encode_shop_and_housenumbers_mesh(
                [t1, t_missing], [], "bne_de_sh_test", {"shop|rewe|REWE": (0.1, 0.1, 0.9, 0.9)}
            )
        self.assertIsNotNone(blob)
        self.assertTrue(any("missing atlas UVs" in msg for msg in cm.output))

    def test_5_parking_de_plan_deterministic_and_clears_roads_buildings(self):
        frame = geodesy.EnuFrame(*MUNICH)
        box = (0.0, 0.0, 256.0, 256.0)
        # Main road along y=40 (width=7 -> edges y=36.5..43.5), service aisle running north from y=40 to y=75
        road_main = ("r_main", _road_spec("secondary", 7.0), np.array([[10.0, 40.0, 0.0], [240.0, 40.0, 0.0]]), MUNICH[1])
        road_aisle = ("r_aisle", _road_spec("service", 4.5, subclass="parking_aisle"), np.array([[60.0, 40.0, 0.0], [60.0, 75.0, 0.0]]), MUNICH[1])
        near_roads = [road_main, road_aisle]
        drives = [{"w": 3.5, "n": np.array([[150.0, 58.0, 0.0], [150.0, 42.0, 0.0]], dtype=np.float64)}]

        # Supermarket building at y=[88..108], parking lot at y=[50..82] (12m..44m from store, < 60m)
        store_ring = np.array([[75.0, 88.0], [115.0, 88.0], [115.0, 108.0], [75.0, 108.0]], dtype=np.float64)
        store_spec = buildings.Spec(ring=store_ring, floors=1, floor_h=4.5, height=4.5, roof="flat", shop=True, cls="supermarket", seed=0.3)
        park_poly = np.array([[70.0, 50.0], [120.0, 50.0], [120.0, 82.0], [70.0, 82.0]], dtype=np.float64)

        p1 = parking_de.plan(
            None, frame, box, near_roads,
            items=[(store_spec, 0.0, 0.0)], drives=drives, rings=[store_ring],
            ground=_flat_ground, parking_polys=[park_poly],
        )
        p2 = parking_de.plan(
            None, frame, box, near_roads,
            items=[(store_spec, 0.0, 0.0)], drives=drives, rings=[store_ring],
            ground=_flat_ground, parking_polys=[park_poly],
        )
        self.assertEqual(p1, p2, "parking_de.plan must be strictly deterministic")
        self.assertTrue(p1.has_any)
        self.assertEqual(len(p1.lots), 1)
        lot = p1.lots[0]
        self.assertEqual(len(lot.aprons), 1)
        self.assertGreater(len(lot.markings), 5)
        self.assertTrue(1 <= len(lot.shelters) <= 2)
        self.assertTrue(1 <= len(lot.lamp_rows) <= 3)
        self.assertGreaterEqual(len(p1.driveways), 1)

        # Verify prop row 8-element contract & clearances from roads and buildings
        road_bands = parking_de._road_bands(near_roads)
        for row in p1.prop_rows:
            self.assertEqual(len(row), 8)
            self.assertEqual(row[0], "eu_lamp_steel")
            self.assertEqual(row[6], 9.0)
            pt = np.array([row[1], row[2]], dtype=np.float64)
            self.assertGreaterEqual(parking_de._min_road_edge_dist(pt, road_bands), parking_de.POLE_ROAD_CLEAR_M - 1e-6)
            self.assertGreaterEqual(parking_de._min_ring_dist(pt, [store_ring]), parking_de.POLE_BLD_CLEAR_M - 1e-6)

        for sh in lot.shelters:
            pt = np.array(sh.center_xyz[:2], dtype=np.float64)
            self.assertGreaterEqual(parking_de._min_road_edge_dist(pt, road_bands), parking_de.ROAD_CLEAR_M - 1e-6)
            self.assertGreaterEqual(parking_de._min_ring_dist(pt, [store_ring]), parking_de.SHELTER_BLD_CLEAR_M - 1e-6)

        for dw in p1.driveways:
            for c in dw.ramp.corners + dw.apron.corners:
                self.assertGreater(parking_de._min_ring_dist(np.array(c[:2]), [store_ring]), 0.0)

        # Verify bake into _MeshBuilder & CDAE encoding
        mb = placement._MeshBuilder([placement.METAL_MATERIAL, "bne_de_st_test"], origin=(0.0, 0.0, 0.0))
        _, _, _, uv_pk, _ = texture_atlas.pack_atlas(
            [(parking_de.PARKING_SWATCH_KEY, None)], lambda _: texture_atlas.render_parking_swatch(), None, None, "st"
        )
        parking_de.bake(mb, p1, uv_map=uv_pk)
        self.assertFalse(mb.empty())
        blob = mb.encode()
        self.assertGreater(len(cdae.decode(blob)["meshes"]), 0)

    def test_6_build_streets_and_yards_emits_destreets_and_lamps_for_supermarket_parking(self):
        frame = geodesy.EnuFrame(*MUNICH)
        box = (0.0, 0.0, 256.0, 256.0)
        road_main = ("r_main", _road_spec("secondary", 7.0), np.array([[10.0, 40.0, 0.0], [240.0, 40.0, 0.0]]), MUNICH[1])
        near_roads = [road_main]

        store_ring = np.array([[75.0, 88.0], [115.0, 88.0], [115.0, 108.0], [75.0, 108.0]], dtype=np.float64)
        store_spec = buildings.Spec(ring=store_ring, floors=1, floor_h=4.5, height=4.5, roof="flat", shop=True, cls="supermarket", seed=0.3)

        park_poly = np.array([[70.0, 50.0], [120.0, 50.0], [120.0, 82.0], [70.0, 82.0]], dtype=np.float64)
        la, lo, _ = frame.enu_to_geodetic(park_poly[:, 0], park_poly[:, 1], 0.0)
        infra_feats = mapgeom.Features(
            layer="infrastructure",
            ids=np.array(["park_1"], dtype=object),
            kind=np.array([mapgeom.POLYGON], dtype=np.int8),
            part_off=np.array([0, 1], dtype=np.int64),
            ring_off=np.array([0, 1], dtype=np.int64),
            coord_off=np.array([0, len(park_poly)], dtype=np.int64),
            lonlat=np.column_stack([lo, la]),
            attrs={
                "class": np.array(["parking"], dtype=object),
                "tags": np.array(['{"amenity":"parking","surface":"asphalt"}'], dtype=object),
                "surface": np.array(["asphalt"], dtype=object),
            },
            rules={},
        )
        fake_md = types.SimpleNamespace(
            cell=lambda _k, layers=(), kind="demand": types.SimpleNamespace(
                layers={"infrastructure": infra_feats} if "infrastructure" in layers else {}
            )
        )
        props = []
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            # No street names and no street furniture: parking alone must still emit non-empty destreets.cdae + lamp props.
            st_face, st_blob, _yards, _bells = hooks.build_streets_and_yards(
                fake_md, frame, 0, 0, box, near_roads, {}, props, None,
                [(store_spec, 0.0, 0.0)], [], [], [store_ring], _flat_ground, tmp, "/temp/v",
            )
        self.assertIsNotNone(st_face)
        self.assertIsNotNone(st_blob)
        self.assertGreater(len(cdae.decode(st_blob)["meshes"]), 0)
        lamp_props = [r for r in props if r[0] == "eu_lamp_steel"]
        self.assertGreaterEqual(len(lamp_props), 1)
        self.assertEqual(len(lamp_props[0]), 8)

    def test_brands_emblems_traditional_signs_and_geo_fuel_origin(self):
        # 1. All required brands + ALDI split + non-chain hanging signs
        required_keys = (
            "edeka", "rewe", "aldi_sued", "aldi_nord", "lidl", "netto", "penny",
            "kaufland", "dm", "rossmann", "sparkasse", "volksbank", "apotheke",
            "aral", "shell", "esso", "totalenergies", "jet", "mcdonalds", "burger_king",
            "gasthof", "baeckerei", "metzgerei", "dorfkrug", "biergarten",
        )
        for k in required_keys:
            self.assertIn(k, brand_registry.BY_KEY, f"missing brand {k}")
            img = texture_atlas.render_shop_fascia(brand_registry.BY_KEY[k], brand_registry.BY_KEY[k].title)
            self.assertEqual(img.size, (texture_atlas.SLOT_W, texture_atlas.SLOT_H))
            r, g, b = img.getpixel((img.width - 10, 10))
            self.assertLessEqual(0.2126 * r + 0.7152 * g + 0.0722 * b, 222.5)

        # ALDI split at 51.55
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=48.5)[0].key, "aldi_sued")
        self.assertEqual(brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=53.5)[0].key, "aldi_nord")

        # Word boundary prevents false matches on short aliases ("Projekt" != Jet, "Landmarkt" != dm)
        self.assertEqual(brand_registry.match_poi(None, None, "Projektladen", "shop", lat=48.5)[0].key, "local_shop")
        self.assertEqual(brand_registry.match_poi(None, None, "Landmarkt", "shop", lat=48.5)[0].key, "local_shop")

        # Non-chain hanging signs preserve name=*
        for name, exp_key in (
            ("Gasthof Alpenblick", "gasthof"),
            ("Bäckerei Müller", "baeckerei"),
            ("Metzgerei Weber", "metzgerei"),
            ("Dorfkrug Zur Linde", "dorfkrug"),
            ("Biergarten Am See", "biergarten"),
        ):
            sp, lbl = brand_registry.match_poi(None, None, name, "restaurant", lat=48.5)
            self.assertEqual(sp.key, exp_key)
            self.assertEqual(lbl, name)

        # 2. Geo/non-zero origin box test for both shops and fuel totems
        frame = geodesy.EnuFrame(*DORTMUND)
        gx, gy = geotiles.tile_of(DORTMUND[0], DORTMUND[1])
        gb = geotiles.geobox(gx, gy)
        box = gb.box  # OwnedBox around [-100, +100]
        x0, y0, _, _ = box
        # Place building & fuel station inside geo box near (0, 0) world ENU
        r_loc = np.array([[-10.0 - x0, 12.0 - y0], [8.0 - x0, 12.0 - y0], [8.0 - x0, 24.0 - y0], [-10.0 - x0, 24.0 - y0]], dtype=np.float64)
        sp_geo = buildings.Spec(ring=r_loc, floors=1, floor_h=3.5, height=3.5, roof="gable", cls="", shop=False, seed=0.2, min_h=0.0)
        road_w = np.array([[-50.0, 0.0, 0.0], [50.0, 0.0, 0.0]], dtype=np.float64)
        md = _make_places_md(
            frame,
            [
                ("p_rewe_geo", -1.0, 18.0, "Q16968817", "REWE", "REWE", "supermarket"),
                ("p_aral_geo", 30.0, 12.0, "Q565734", "Aral", "Aral Tankstelle", "gas_station"),
            ],
            road_lines_world=[("secondary", road_w)],
        )
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}), tempfile.TemporaryDirectory() as tmp:
            face_sh, blob_sh, _ = hooks.prepare_commercial_fascias(md, frame, gb, None, [(sp_geo, 0.0, 0.0)], tmp, "/temp/v")
            self.assertIsNotNone(face_sh)
            self.assertIsNotNone(blob_sh)

            near_roads = [("r_sec", _road_spec("secondary", 7.0), road_w, DORTMUND[1])]
            furn = furniture_de.plan_de_street_furniture(
                md, frame, box, near_roads, None, [], [], [], [], _flat_ground, tx=gb, ty=None
            )
            self.assertEqual(len(furn.fuel_pylons), 1)
            self.assertEqual(furn.fuel_pylons[0].brand_key, "aral")


if __name__ == "__main__":
    unittest.main()
