"""Unit tests for server/mapdetails.py (3D building footprints, local POIs, speed cameras, DE A/B shields)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import mapdetails


class _FakeTable:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _FakeCell:
    def __init__(self, layers):
        self.layers = layers


class _FakeMD:
    def __init__(self, layers, osm_rows=None):
        self._layers = layers
        self._osm_rows = osm_rows or []

    def has(self, key, layer):
        return layer in self._layers

    def cell(self, key, layers=(), kind="demand"):
        return _FakeCell({l: self._layers[l] for l in layers if l in self._layers})

    def osm_fuel_cached(self, key):
        return self._osm_rows


class TestMapDetails(unittest.TestCase):
    def _sample_md(self):
        buildings = _FakeTable(
            xs=[7.460, 7.461, 7.461, 7.460],
            ys=[51.510, 51.510, 51.511, 51.511],
            offsets=[0, 4],
            height=[24.0],
            cls=["commercial"],
        )
        places = _FakeTable(
            xs=[7.4605, 7.4615],
            ys=[51.5105, 51.5115],
            offsets=[0, 1, 2],
            name=["REWE Markt", "Dortmund Hauptbahnhof"],
            brand=["REWE", "DB"],
            category=["supermarket", "train_station"],
        )
        roads = _FakeTable(
            xs=[7.460, 7.465, 7.462, 7.468],
            ys=[51.510, 51.512, 51.511, 51.513],
            offsets=[0, 2, 4],
            ref=["A 40", "B 1"],
        )
        osm_rows = [
            {"lat": 51.5108, "lon": 7.4608, "tags": {"highway": "speed_camera", "maxspeed": "50", "name": "Blitzer B1"}},
        ]
        return _FakeMD({"buildings": buildings, "places": places, "roads": roads}, osm_rows)

    def test_buildings_only_above_min_zoom(self):
        md = self._sample_md()
        low = mapdetails.query(md, {"s": 51.50, "w": 7.45, "n": 51.52, "e": 7.48, "z": 14.0})
        self.assertEqual(low["buildings"], [])
        self.assertGreaterEqual(len(low["pois"]), 2)
        self.assertEqual(len(low["cameras"]), 1)
        self.assertGreaterEqual(len(low["shields"]), 2)

        high = mapdetails.query(md, {"s": 51.50, "w": 7.45, "n": 51.52, "e": 7.48, "z": 16.0})
        self.assertEqual(len(high["buildings"]), 1)
        self.assertEqual(high["buildings"][0]["h"], 24.0)
        self.assertEqual(high["buildings"][0]["kind"], "commercial")

    def test_layer_toggles_respected(self):
        md = self._sample_md()
        res = mapdetails.query(md, {
            "s": 51.50, "w": 7.45, "n": 51.52, "e": 7.48, "z": 16.5,
            "buildings": False, "pois": False, "cameras": False, "shields": False,
        })
        self.assertEqual(res, {"buildings": [], "pois": [], "cameras": [], "shields": []})

    def test_de_shields_labels(self):
        md = self._sample_md()
        res = mapdetails.query(md, {"s": 51.50, "w": 7.45, "n": 51.52, "e": 7.48, "z": 12.0})
        labels = {s["label"] for s in res["shields"]}
        self.assertIn("A40", labels)
        self.assertIn("B1", labels)

    def test_vector_mode_features_and_footprints_at_z14(self):
        import numpy as np

        class _RealLikeFeatures:
            def __init__(self, kind, coords_list, attrs):
                self.kind = np.array(kind, dtype=np.uint8)
                self._coords = [np.asarray(c, dtype=np.float64) for c in coords_list]
                self.lonlat = np.vstack(self._coords)
                self.attrs = attrs

            def __len__(self):
                return len(self._coords)

            def parts(self, i):
                return [[self._coords[i]]]

        blds = _RealLikeFeatures(
            [3],
            [[[7.460, 51.510], [7.461, 51.510], [7.461, 51.511], [7.460, 51.511]]],
            {"height": [15.0], "class": ["residential"]},
        )
        rds = _RealLikeFeatures(
            [2],
            [[[7.459, 51.509], [7.462, 51.512]]],
            {"subtype": ["road"], "class": ["primary"], "road_name": ["B1"], "ref": ["B 1"]},
        )
        water = _RealLikeFeatures(
            [3],
            [[[7.458, 51.508], [7.460, 51.508], [7.460, 51.509], [7.458, 51.509]]],
            {"class": ["lake"]},
        )
        lu = _RealLikeFeatures(
            [3],
            [[[7.461, 51.510], [7.463, 51.510], [7.463, 51.512], [7.461, 51.512]]],
            {"class": ["park"]},
        )
        md = _FakeMD({"buildings": blds, "roads": rds, "water": water, "land_use": lu})
        res = mapdetails.query(md, {"s": 51.50, "w": 7.45, "n": 51.52, "e": 7.48, "z": 14.5, "vector": True})
        self.assertEqual(len(res["buildings"]), 1)
        self.assertEqual(len(res["roads"]), 1)
        self.assertEqual(res["roads"][0]["name"], "B1")
        self.assertEqual(len(res["water"]), 1)
        self.assertEqual(len(res["landuse"]), 1)
        self.assertEqual(res["shields"][0]["label"], "B1")


if __name__ == "__main__":
    unittest.main()
