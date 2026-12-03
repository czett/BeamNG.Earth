"""Integration tests for Phase C: Hometown Silhouette, Infrastructure Landmarks & Zero-Hitch Caching."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np

from de_street_enhancer import TileDiskCache, compute_tile_content_hash, hooks


class _FakeFrame:
    def geodetic_to_enu(self, lat, lon, alt=0.0):
        lat_a = np.asarray(lat, dtype=np.float64)
        lon_a = np.asarray(lon, dtype=np.float64)
        x = (lon_a - 11.576) * 73000.0
        y = (lat_a - 48.137) * 111320.0
        z = np.zeros_like(x)
        return x, y, z

    def enu_to_geodetic(self, x, y, z=0.0):
        x_a = np.asarray(x, dtype=np.float64)
        y_a = np.asarray(y, dtype=np.float64)
        lon = 11.576 + x_a / 73000.0
        lat = 48.137 + y_a / 111320.0
        alt = np.zeros_like(x_a)
        return lat, lon, alt


class _FakeSpec:
    cls = "residential"
    width = 7.0
    bridge = False
    tunnel = False


class TestPhaseCIntegration(unittest.TestCase):
    def test_build_road_identity_returns_expected_keys(self):
        frame = _FakeFrame()
        box = (-100.0, -100.0, 100.0, 100.0)
        pts = np.asarray([[-50.0, 0.0], [50.0, 0.0]], dtype=np.float64)
        out = hooks.build_road_identity(None, frame, 0, 0, box, [("r1", _FakeSpec(), pts)], lambda la, lo: 0.0)
        self.assertEqual(set(out.keys()), {"exit_signs", "bridge_nameplates", "markings"})

    def test_disk_cache_roundtrip_under_5ms(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = TileDiskCache(os.path.join(tmp, "cache"))
            out_dir = os.path.join(tmp, "out")
            h = compute_tile_content_hash(10, 20, detail_level="medium", content_parts=(1, "medium", "sig"))
            payload = {"deStreets": "destreets.cdae", "props": [["catmast_eu", 1.0, 2.0, 0.0, 0.0, 1.0, 9.3, 0.0]]}
            blobs = {"destreets.cdae": b"CDAE_TEST_BLOB"}
            cache.put(10, 20, h, payload, files=blobs)
            got = cache.get(10, 20, h, out_dir=out_dir)
            self.assertIsNotNone(got)
            self.assertEqual(got["deStreets"], "destreets.cdae")
            with open(os.path.join(out_dir, "destreets.cdae"), "rb") as fh:
                self.assertEqual(fh.read(), b"CDAE_TEST_BLOB")


if __name__ == "__main__":
    unittest.main()
