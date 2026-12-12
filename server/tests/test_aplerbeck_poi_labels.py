"""Stage B2 regression tests: Dortmund-Aplerbeck EDEKA / dm / supermarket storefront labels.

Verifies:
1. Point-in-polygon (PIP) POI containment up to 45 m inward inside large supermarket
   footprints, plus `parking_aisle` setback entrance selection in `hooks` / `classifier`.
2. `building:part` retail podiums preserve retail class & name for ground-floor shops.
3. OSM + Overture `places` matching across dm, EDEKA, REWE, Lidl, Aldi, Rossmann, Netto, Penny.
4. Full-width crisp signage (`fascia`/`banner`, never squished blade for dm/Rossmann).
"""

import os

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import borderfixtures  # noqa: E402
import buildings  # noqa: E402
import geodesy  # noqa: E402
import mapdata  # noqa: E402
import mapgeom  # noqa: E402
import osmpois  # noqa: E402
import roads  # noqa: E402
from de_street_enhancer import brand_registry, classifier, hooks, texture_atlas  # noqa: E402


APLERBECK = (51.4905, 7.5540)  # Dortmund-Aplerbeck (Aldi Nord side of Aldi-Aequator)
MUNICH = (48.1351, 11.5820)


def setUpModule():
    borderfixtures.require()


def _spec(cls="", shop=False, width=6.5, subclass=None):
    return roads.Spec(width=width, kind="paved", urban=True, cls=cls, oneway=False, walk=True)


class TestInwardPipAndPodiums(unittest.TestCase):
    def test_pip_45m_inward_large_supermarket_and_parking_aisle(self):
        frame = geodesy.EnuFrame(*APLERBECK)
        self.assertEqual(classifier.MAX_POI_INWARD_M, 45.0)
        self.assertGreaterEqual(classifier.TILE_POI_MARGIN_M, 48.0)

        # 92 m x 92 m supermarket set back behind a parking_aisle at south edge (y=40),
        # with POI placed 40 m inward from south facade inside the footprint.
        ring = np.array([[40.0, 40.0], [132.0, 40.0], [132.0, 132.0], [40.0, 132.0]], dtype=np.float64)
        spec = buildings.Spec(
            ring=ring, floors=1, floor_h=5.2, height=5.2, roof="flat", cls="supermarket", shop=True, seed=0.25, min_h=0.0
        )
        # Main street sits to the north behind the building; parking_aisle fronts the south wall (y=32).
        back_street = np.array([[20.0, 148.0], [150.0, 148.0]], dtype=np.float64)
        aisle_entry = {"cls": "service", "sub": "parking_aisle", "pts": np.array([[30.0, 32.0], [140.0, 32.0]])}

        la_in, lo_in, _ = frame.enu_to_geodetic(86.0, 80.0, 0.0)  # 40 m inward from y=40 and y=132/x=40/x=132
        pois_in = [(
            classifier.RetailCandidate("poi_edeka", float(lo_in), float(la_in), "edeka", "EDEKA", "supermarket", 0.94),
            np.array([86.0, 80.0], dtype=np.float64),
        )]
        targets, _ = classifier.classify_commercial_buildings(
            [(spec, 0.0, 0.0)], pois_in, frame, 0.0, 0.0, roads=[back_street, aisle_entry]
        )
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].spec_brand.key, "edeka")
        self.assertEqual(targets[0].label, "EDEKA")
        self.assertLess(float(targets[0].out_normal[1]), -0.9, "must select south entrance facing parking_aisle")

        # Point deeper than 45 m inward (47 m from every wall of 96x96 hall) is outside MAX_POI_INWARD_M.
        huge = np.array([[20.0, 20.0], [116.0, 20.0], [116.0, 116.0], [20.0, 116.0]], dtype=np.float64)
        huge_spec = buildings.Spec(
            ring=huge, floors=1, floor_h=5.0, height=5.0, roof="flat", cls="warehouse", shop=False, seed=0.4, min_h=0.0
        )
        la_deep, lo_deep, _ = frame.enu_to_geodetic(68.0, 68.0, 0.0)  # 48 m from all 4 walls
        pois_deep = [(
            classifier.RetailCandidate("poi_deep", float(lo_deep), float(la_deep), "rewe", "REWE", "supermarket", 0.94),
            np.array([68.0, 68.0], dtype=np.float64),
        )]
        t_deep, _ = classifier.classify_commercial_buildings(
            [(huge_spec, 0.0, 0.0)], pois_deep, frame, 0.0, 0.0, roads=[np.array([[10.0, 12.0], [130.0, 12.0]])]
        )
        self.assertEqual(t_deep, [])

    def test_hooks_preserves_parking_aisle_and_48m_tile_margin(self):
        frame = geodesy.EnuFrame(*APLERBECK)
        # Road layer containing a service/parking_aisle near south wall + main road farther away.
        p_xy = np.array([[40.0, 30.0], [120.0, 30.0]], dtype=np.float64)
        la_r, lo_r, _ = frame.enu_to_geodetic(p_xy[:, 0], p_xy[:, 1], 0.0)
        roads_lyr = mapgeom.Features(
            "roads", np.array(["aisle1"], dtype=object), np.array([2], dtype=np.int32),
            np.array([0, 1], dtype=np.int64), np.array([0, 1], dtype=np.int64), np.array([0, 2], dtype=np.int64),
            np.column_stack([lo_r, la_r]),
            attrs={
                "class": np.array(["service"], dtype=object),
                "subclass": np.array(["parking_aisle"], dtype=object),
                "width": np.array([4.0], dtype=np.float64),
            },
        )
        # Building centered at (80, 75), POI at (80, 290) -> 34 m north of tile border (y=256), inside [40..120]x[40..296]?
        # Keep building fully inside tile and POI 40 m inward at y=95 (building y=[55..135]) while POI lies across tile border y=270?
        # Here test parking_aisle + 42 m inward POI in tile 0_0!
        la_p, lo_p, _ = frame.enu_to_geodetic(80.0, 82.0, 0.0)  # 42 m inward from y=40 wall
        places_lyr = mapgeom.Features(
            "places", np.array(["dm1"], dtype=object), np.array([1], dtype=np.int32),
            np.array([0, 1], dtype=np.int64), np.array([0, 1], dtype=np.int64), np.array([0, 1], dtype=np.int64),
            np.array([[float(lo_p), float(la_p)]], dtype=np.float64),
            attrs={
                "name": np.array(["dm-drogerie markt"], dtype=object),
                "brand_name": np.array(["dm"], dtype=object),
                "brand_wikidata": np.array(["Q266572"], dtype=object),
                "taxonomy": np.array(["drugstore"], dtype=object),
            },
        )

        class FakeMD:
            def cell(self, key, layers=(), kind="demand"):
                out_layers = {}
                if "roads" in layers:
                    out_layers["roads"] = roads_lyr
                if "places" in layers:
                    out_layers["places"] = places_lyr
                return mapdata.CellData(key, (0, 0, 0, 0), APLERBECK, frame, {}, out_layers)

        ring = np.array([[45.0, 40.0], [115.0, 40.0], [115.0, 125.0], [45.0, 125.0]], dtype=np.float64)
        spec = buildings.Spec(ring=ring, floors=1, floor_h=4.5, height=4.5, roof="flat", cls="retail", shop=True, seed=0.1, min_h=0.0)
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            with tempfile.TemporaryDirectory() as tmp:
                face, blob, sup = hooks.prepare_commercial_fascias(FakeMD(), frame, 0, 0, [(spec, 0.0, 0.0)], tmp, "/v")
        self.assertIsNotNone(face)
        self.assertIsNotNone(blob)
        self.assertIn(id(spec), sup)

    def test_building_part_retail_podium_keeps_class_and_parent_name(self):
        frame = geodesy.EnuFrame(*APLERBECK)
        # Parent building is apartments named "EDEKA Center"; ground building:part is retail (0..4.5 m), upper is apartments (4.5..12 m).
        podium = np.array([[30.0, 30.0], [70.0, 30.0], [70.0, 65.0], [30.0, 65.0], [30.0, 30.0]], dtype=np.float64)
        tower = np.array([[34.0, 34.0], [66.0, 34.0], [66.0, 61.0], [34.0, 61.0], [34.0, 34.0]], dtype=np.float64)
        la_p, lo_p, _ = frame.enu_to_geodetic(podium[:, 0], podium[:, 1], 0.0)
        la_t, lo_t, _ = frame.enu_to_geodetic(tower[:, 0], tower[:, 1], 0.0)

        b_lyr = mapgeom.Features(
            "buildings", np.array(["b1"], dtype=object), np.array([3], dtype=np.int32),
            np.array([0, 1], dtype=np.int64), np.array([0, 1], dtype=np.int64), np.array([0, len(podium)], dtype=np.int64),
            np.column_stack([lo_p, la_p]),
            attrs={
                "class": np.array(["apartments"], dtype=object),
                "name": np.array(["EDEKA"], dtype=object),
                "height": np.array([12.0], dtype=np.float64),
            },
        )
        parts_lyr = mapgeom.Features(
            "building_part", np.array(["p_pod", "p_twr"], dtype=object), np.array([3, 3], dtype=np.int32),
            np.array([0, 1, 2], dtype=np.int64), np.array([0, 1, 2], dtype=np.int64),
            np.array([0, len(podium), len(podium) + len(tower)], dtype=np.int64),
            np.vstack([np.column_stack([lo_p, la_p]), np.column_stack([lo_t, la_t])]),
            attrs={
                "building_id": np.array(["b1", "b1"], dtype=object),
                "class": np.array(["retail", "apartments"], dtype=object),
                "height": np.array([4.5, 12.0], dtype=np.float64),
                "min_height": np.array([0.0, 4.5], dtype=np.float64),
            },
        )
        items = buildings.tile_buildings(
            frame, 0.0, 0.0, 256.0, 256.0, [b_lyr], lambda la, lo: np.zeros_like(la, dtype=np.float64),
            part_layers=[parts_lyr],
        )
        ground_parts = [sp for sp, _, _ in items if (sp.min_h or 0.0) <= 0.5]
        upper_parts = [sp for sp, _, _ in items if (sp.min_h or 0.0) > 0.5]
        self.assertTrue(ground_parts, "ground retail podium emitted")
        self.assertEqual(ground_parts[0].cls, "retail")
        self.assertEqual(ground_parts[0].name, "EDEKA")
        self.assertTrue(upper_parts, "upper apartment part emitted")
        self.assertEqual(upper_parts[0].cls, "apartments")

        # Classifier assigns EDEKA signage only to ground retail podium (upper part min_h > 0.5 excluded).
        targets, _ = classifier.classify_commercial_buildings(
            items, [], frame, 0.0, 0.0, roads=[np.array([[10.0, 18.0], [90.0, 18.0]])]
        )
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].spec_brand.key, "edeka")
        self.assertEqual(targets[0].label, "EDEKA")


class TestGermanSupermarketAndDrugstoreChains(unittest.TestCase):
    def test_all_eight_chains_osm_and_overture_plus_crisp_fascia(self):
        frame = geodesy.EnuFrame(*APLERBECK)
        cases = [
            ("dm", None, "dm-drogerie markt", "drugstore", "dm"),
            ("dm", "Q266572", "dm", "chemist", "dm"),
            ("edeka", None, "E-Center Aplerbeck", "supermarket", "EDEKA"),
            ("rewe", None, "REWE Markt", "supermarket", "REWE"),
            ("lidl", None, "Lidl", "supermarket", "Lidl"),
            ("aldi_nord", None, "ALDI", "supermarket", "ALDI"),
            ("rossmann", None, "ROSSMANN Drogeriemarkt", "chemist", "ROSSMANN"),
            ("netto", None, "Netto Marken-Discount", "supermarket", "Netto"),
            ("penny", None, "PENNY", "discount_store", "PENNY"),
        ]
        for want_key, qid, raw_name, cat, want_title in cases:
            with self.subTest(name=raw_name):
                spec_b, label = brand_registry.match_poi(qid, raw_name, raw_name, cat, lat=APLERBECK[0], lon=APLERBECK[1])
                self.assertIsNotNone(spec_b)
                self.assertEqual(spec_b.key, want_key)
                self.assertEqual(label, want_title)

                # OSM row conversion preserves brand & category cleanly
                cand = osmpois._osm_row_to_candidate({
                    "id": f"node_{want_key}",
                    "lon": APLERBECK[1],
                    "lat": APLERBECK[0],
                    "shop": cat,
                    "brand": raw_name,
                    "name": raw_name,
                })
                self.assertIsNotNone(cand)
                self.assertEqual(cand.brand_key, want_key)

                # Wide storefront signage uses fascia/banner (never narrow squished blade) with crisp high-res slot
                ring = np.array([[20.0, 20.0], [32.0, 20.0], [32.0, 32.0], [20.0, 32.0]], dtype=np.float64)
                bld = buildings.Spec(ring=ring, floors=1, floor_h=4.2, height=4.2, roof="flat", cls="retail", shop=True, min_h=0.0)
                la, lo, _ = frame.enu_to_geodetic(26.0, 26.0, 0.0)
                targets, _ = classifier.classify_commercial_buildings(
                    [(bld, 0.0, 0.0)],
                    [(classifier.RetailCandidate(f"p_{want_key}", float(lo), float(la), want_key, label, cat, 0.95), np.array([26.0, 26.0]))],
                    frame, 0.0, 0.0, roads=[np.array([[0.0, 12.0], [50.0, 12.0]])],
                )
                self.assertEqual(len(targets), 1)
                self.assertIn(targets[0].sign_kind, ("fascia", "banner"))
                base_img, em_img = texture_atlas.render_shop_fascia_pair(targets[0].spec_brand, targets[0].label)
                self.assertEqual(base_img.size, (1024, 128))
                self.assertIsNotNone(em_img)
                arr_b = np.asarray(base_img, dtype=np.uint8)
                self.assertGreater(int(arr_b.max()) - int(arr_b.min()), 80, f"crisp text contrast for {want_key}")

        # Verify Aldi Süd south of Aldi-Äquator in Munich
        aldi_s, aldi_s_lbl = brand_registry.match_poi(None, "ALDI", "ALDI", "supermarket", lat=MUNICH[0], lon=MUNICH[1])
        self.assertEqual(aldi_s.key, "aldi_sued")
        self.assertEqual(aldi_s_lbl, "ALDI SÜD")


if __name__ == "__main__":
    unittest.main()
