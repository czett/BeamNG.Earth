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


if __name__ == "__main__":
    unittest.main()
