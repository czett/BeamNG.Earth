"""Unit tests for Phase C3: TileDiskCache, blockworker cache wiring & Forest batching."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import blockworker  # noqa: E402
import de_street_enhancer  # noqa: E402
import roads  # noqa: E402


class TestPhaseC3CachingAndBatching(unittest.TestCase):
    def test_existing_package_api_intact(self):
        import de_enhancer
        self.assertIsInstance(de_street_enhancer.PACKAGE_VERSION, int)
        self.assertEqual(de_street_enhancer.PACKAGE_VERSION, 6)
        self.assertEqual(de_enhancer.PACKAGE_VERSION, de_street_enhancer.PACKAGE_VERSION)
        self.assertEqual(de_street_enhancer._DTILE_MAGIC, b"BNGE_DTILE_V2\x00")
        self.assertTrue(callable(de_street_enhancer.enabled))

    def test_tile_disk_cache_v2_zstd_and_v1_rejection(self):
        import struct
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, "cache")
            out_dir = os.path.join(tmp, "out")
            cache = de_street_enhancer.TileDiskCache(cache_dir)
            big_json = json.dumps({"roads": [{"id": i, "name": "Hauptstraße"} for i in range(60)]}).encode("utf-8")
            big_cdae = b"CDAE_REPEATED_BLOCK_" * 200
            dest = cache.put(4, 9, "zstd_test_hash", {"n": 7}, files={"roads_1_4_9.json": big_json, "road_1_4_9.cdae": big_cdae})
            disk_size = os.path.getsize(dest)
            raw_size = len(big_json) + len(big_cdae)
            self.assertLess(disk_size, raw_size * 0.5, f"expected zstd compression ({disk_size} vs {raw_size})")
            with open(dest, "rb") as fh:
                self.assertEqual(fh.read(14), b"BNGE_DTILE_V2\x00")

            hit = cache.get(4, 9, "zstd_test_hash", out_dir=out_dir)
            self.assertEqual(hit, {"n": 7})
            with open(os.path.join(out_dir, "road_1_4_9.cdae"), "rb") as fh:
                self.assertEqual(fh.read(), big_cdae)

            # Older V1 .dtile envelopes must miss cleanly and never raise
            v1_path = cache.path_for(5, 10, "v1_legacy_hash")
            os.makedirs(os.path.dirname(v1_path), exist_ok=True)
            v1_meta = b'{"n":1}'
            with open(v1_path, "wb") as fh:
                fh.write(struct.pack("<14sII", b"BNGE_DTILE_V1\x00", len(v1_meta), 0) + v1_meta)
            self.assertIsNone(cache.get(5, 10, "v1_legacy_hash"))

    def test_tile_disk_cache_hit_speed_and_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, "cache")
            out_dir = os.path.join(tmp, "out")
            h1 = de_street_enhancer.compute_tile_content_hash(
                12, -4, package_version=de_street_enhancer.PACKAGE_VERSION, detail_level="medium", content_parts=("v1",)
            )
            h2 = de_street_enhancer.compute_tile_content_hash(
                12, -4, package_version=de_street_enhancer.PACKAGE_VERSION, detail_level="high", content_parts=("v1",)
            )
            h3 = de_street_enhancer.compute_tile_content_hash(
                12, -4, package_version=de_street_enhancer.PACKAGE_VERSION + 1, detail_level="medium", content_parts=("v1",)
            )
            self.assertNotEqual(h1, h2)
            self.assertNotEqual(h1, h3)

            # Miss before put
            self.assertIsNone(de_street_enhancer.get_cached_tile(cache_dir, 12, -4, h1))

            tile_json = json.dumps({"v": 1, "road": {"shape": "@V@/road_@A@_12_-4.cdae"}}).encode("utf-8")
            cdae_bytes = b"CDAE_STUB_BYTES" * 16
            de_street_enhancer.put_cached_tile(
                cache_dir,
                12,
                -4,
                h1,
                {"n": 42, "pads": []},
                files={"roads_@A@_12_-4.json": tile_json, "road_@A@_12_-4.cdae": cdae_bytes},
            )

            # Warm OS page cache once, then assert < 5 ms hit
            subs = [("@V@/", "/vfs/"), ("_@A@_12_-4", "_7_12_-4")]
            hit = de_street_enhancer.get_cached_tile(cache_dir, 12, -4, h1, out_dir=out_dir, subs=subs)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["n"], 42)

            t0 = time.perf_counter()
            hit2 = de_street_enhancer.get_cached_tile(cache_dir, 12, -4, h1, out_dir=out_dir, subs=subs)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIsNotNone(hit2)
            self.assertLess(elapsed_ms, 5.0, f"TileDiskCache hit took {elapsed_ms:.2f} ms (expected < 5 ms)")

            # Verify materialized files & substitutions
            with open(os.path.join(out_dir, "roads_7_12_-4.json"), "r", encoding="utf-8") as fh:
                restored = json.loads(fh.read())
            self.assertEqual(restored["road"]["shape"], "/vfs/road_7_12_-4.cdae")
            with open(os.path.join(out_dir, "road_7_12_-4.cdae"), "rb") as fh:
                self.assertEqual(fh.read(), cdae_bytes)

            # Content hash change invalidates cache
            self.assertIsNone(de_street_enhancer.get_cached_tile(cache_dir, 12, -4, h2))
            self.assertIsNone(de_street_enhancer.get_cached_tile(cache_dir, 12, -4, h3))

    def test_blockworker_roads_tile_cached_zero_recomputation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = os.path.join(tmp, "cache")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(out_dir, exist_ok=True)
            vfs_dir = "/temp/beamngEarth/s1"

            fake_state = SimpleNamespace(
                cache_dir=cache_dir,
                md=None,
                grading=False,
                widths=None,
                surface=None,
                sea=None,
                airports=None,
                lids=None,
            )
            calls = {"build": 0}

            def fake_roads_tile(aid, lat, lon, zoom, tx, ty, odir, vdir, *args, **kwargs):
                calls["build"] += 1
                path, n = roads.write_tile(
                    odir,
                    vdir,
                    aid,
                    tx,
                    ty,
                    [{"m": "x", "w": 4.0, "tl": 1.0, "p": 1, "n": [[0, 0, 0], [10, 0, 0]]}],
                    props=[["catmast_eu", 1.0, 2.0, 0.0, 0.0, 1.0, 6.0, 0.0]],
                )
                return path, n, []

            with mock.patch.object(blockworker, "_s", fake_state), \
                 mock.patch.object(blockworker, "_roads_tile", side_effect=fake_roads_tile), \
                 mock.patch.object(blockworker, "_radar_key", return_value=()):
                res1 = blockworker._roads_tile_cached(
                    1, 48.137, 11.576, 17, 3, 5, out_dir, vfs_dir,
                    True, 0.0, False, False, False, None, False, 0.0, "eu", country="DE"
                )
                self.assertEqual(calls["build"], 1)
                self.assertEqual(res1[0], f"{vfs_dir}/roads_1_3_5.json")

                # Remove output JSON to prove second call restores from TileDiskCache
                os.remove(os.path.join(out_dir, "roads_1_3_5.json"))

                t0 = time.perf_counter()
                res2 = blockworker._roads_tile_cached(
                    1, 48.137, 11.576, 17, 3, 5, out_dir, vfs_dir,
                    True, 0.0, False, False, False, None, False, 0.0, "eu", country="DE"
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(calls["build"], 1, "Second call must not recompute _roads_tile")
                self.assertEqual(res2[0], f"{vfs_dir}/roads_1_3_5.json")
                self.assertEqual(res2[1], res1[1])
                self.assertLess(elapsed_ms, 5.0, f"Revisit stream took {elapsed_ms:.2f} ms (expected < 5 ms)")
                self.assertTrue(os.path.isfile(os.path.join(out_dir, "roads_1_3_5.json")))

    def test_write_tile_routes_repeating_props_through_forest_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            props = [
                ["catmast_eu", 10.0, 20.0, 0.0, 90.0, 1.0, 6.0, 0.0],
                ["fence", 12.0, 22.0, 0.0, 0.0, 1.0, 1.2, 0.0],
                ["eu_marker_de", 14.0, 24.0, 0.0, 45.0, 1.0, 1.15, 0.0],
            ]
            forest_props = [
                {"group": "crosswalk", "x": 16.0, "y": 26.0, "z": 0.0, "yaw": 0.0, "scale": 1.0, "height": 0.1, "rank": 0.0},
                {"group": "bollard", "x": 18.0, "y": 28.0, "z": 0.0, "yaw": 0.0, "scale": 1.0, "height": 0.9, "rank": 0.0},
            ]
            for g in ("catmast_eu", "fence", "eu_marker_de", "crosswalk", "bollard"):
                self.assertTrue(roads.is_forest_batched_group(g), f"{g} should be Forest-batched")

            roads.write_tile(
                tmp,
                "/vfs",
                1,
                0,
                0,
                [{"m": "x", "w": 4.0, "tl": 1.0, "p": 1, "n": [[0, 0, 0], [10, 0, 0]]}],
                props=props,
                forest_props=forest_props,
            )
            with open(os.path.join(tmp, "roads_1_0_0.json"), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertIn("props", data)
            self.assertEqual(len(data["props"]["items"]), 5)
            self.assertEqual(set(data["props"]["groups"]), {"bollard", "catmast_eu", "crosswalk", "eu_marker_de", "fence"})


if __name__ == "__main__":
    unittest.main()
