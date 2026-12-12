"""Tests for Phase 2C roofortho (z19 DOP20 WMS / XYZ fetcher + z17 fallback) and roads roof_atlas_file."""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import geodesy
import genground
import imagery
import imagery_regional
import roads
import roofortho


class TestRoofOrtho(unittest.TestCase):
    def test_regional_dop20_hooks(self):
        self.assertEqual(imagery_regional.roof_max_zoom("de_bayern"), 19)
        self.assertEqual(imagery_regional.roof_export("de_bayern"), 2)
        self.assertEqual(imagery.SOURCES["de_bayern"].roof_max_zoom, 19)
        self.assertEqual(imagery.SOURCES["de_bayern"].roof_export, 2)
        self.assertEqual(roads.roof_atlas_file(1, 3, -4), "de_rf_1_3_-4.dds")

    def test_z19_dop20_warp_and_z17_fallback(self):
        frame = geodesy.EnuFrame(48.137, 11.576)  # Munich (de_bayern)
        buf = io.BytesIO()
        Image.new("RGB", (1024, 1024), (180, 95, 65)).save(buf, format="JPEG")
        jpeg_1024 = buf.getvalue()

        class FakeResp:
            def __init__(self, body):
                self.body = body
                self.elapsed = 0.01

        class FakeFetcher:
            def miss_alive(self, miss, url):
                return False

            def get(self, url, kind="demand"):
                return FakeResp(jpeg_1024)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(genground, "ON", False), \
                    mock.patch.object(roofortho, "_get_fetcher", return_value=FakeFetcher()):
                fut = roofortho.RoofPhotoFuture(frame, 0.0, 0.0, 256.0, 256.0, tmp, online=True)
                res = fut.ortho(timeout=10.0)
            self.assertIsNotNone(res)
            self.assertEqual(res.zoom_used, 19)
            self.assertEqual(res.rgb.shape, (1536, 1536, 3))
            self.assertAlmostEqual(res.size, 280.0, places=3)
            self.assertLess(res.res_m, 0.20)

    def test_z19_failure_falls_back_to_z17(self):
        frame = geodesy.EnuFrame(48.137, 11.576)
        import buildings
        fake_z17 = buildings.RoofPhoto(np.full((512, 512, 3), 128, np.uint8), -12.0, -12.0, 280.0)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(roofortho, "_fetch_z19_source", return_value=None), \
                 mock.patch.object(buildings, "roof_photo_final", return_value=(fake_z17, True, None)):
                res = roofortho.fetch_roof_ortho(frame, 0.0, 0.0, 256.0, 256.0, tmp, online=True)
            self.assertIsNotNone(res)
            self.assertEqual(res.zoom_used, 17)
            self.assertEqual(res.source, "z17_fallback")


if __name__ == "__main__":
    unittest.main()
