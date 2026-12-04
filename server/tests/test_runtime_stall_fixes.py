"""Regression tests for the two live runtime bugs fixed on play/all-features:
1. Imagery + season.grade_params / season._PAL32 + far_tile cache key consistency.
2. SlotPool Tier 1 (_mid) anti-starvation under sustained Tier 0 road backlogs,
   and a simulated multi-tile driving session completing ground, roads, trees,
   and distant land without stalling.
"""
import multiprocessing
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import blockworker
import fast
import geodesy
import imagery
import pools
import season

SPAWN = multiprocessing.get_context("spawn")


def _slow_road_job(delay_s, idx):
    time.sleep(delay_s)
    return ("road", idx)


def _veg_batch_job(batch_id, tile_count):
    time.sleep(0.02)
    return ("trees", batch_id, tile_count)


class SeasonImageryRegressionTest(unittest.TestCase):
    def test_season_grade_params_and_imagery_season_inputs_all_modes(self):
        self.assertTrue(hasattr(season, "grade_params"))
        self.assertTrue(hasattr(season, "_PAL32"))
        self.assertTrue(hasattr(season, "season_key"))
        frame = geodesy.EnuFrame(50.1, 8.6)
        where = imagery.EnuSquare(frame, -128.0, -128.0, 256.0)
        rgb = np.full((64, 64, 3), 120, dtype=np.uint8)
        with tempfile.TemporaryDirectory() as td:
            for mode in ("off", "auto", "spring", "summer", "fall", "winter"):
                im = imagery.Imagery(td, [], season_mode=mode)
                inputs = im._season_inputs(where)
                if mode in ("off", "summer"):
                    self.assertIsNone(inputs, f"mode={mode} should not need grading inputs")
                elif mode in ("spring", "fall", "winter"):
                    self.assertIsNotNone(inputs, f"mode={mode} should produce season grading inputs")
                    east, north, pal, params = inputs
                    self.assertIs(pal, season._PAL32)
                    self.assertIsNotNone(params)
                out = im._seasoned(where, rgb)
                self.assertEqual(out.shape, (64, 64, 3))
                self.assertEqual(out.dtype, np.uint8)

    def test_far_tile_key_uses_season_key_not_raw_mode(self):
        fake_tile = types.SimpleNamespace(
            key="far_0_0", level=2, size=2048.0, bbox=(-1024.0, -1024.0, 1024.0, 1024.0)
        )
        fake_state = types.SimpleNamespace(widths=None, surface=None)
        tex = {
            "px": 256,
            "chain": ["sentinel"],
            "tone": "natural",
            "leaf_on": True,
            "season_mode": "auto",
            "online": False,
        }
        with unittest.mock.patch.object(blockworker, "_s", fake_state), \
             unittest.mock.patch.object(blockworker, "_far_key", return_value=("k",)), \
             unittest.mock.patch.object(blockworker, "_surf_tags", return_value=()), \
             unittest.mock.patch.object(season, "season_key", return_value="winter-n") as sk:
            k1 = blockworker._far_tile_key(50.1, 8.6, fake_tile, 15, 0.25, 14, False, "v1", tex)
            sk.assert_called_once_with("auto", 50.1)
        with unittest.mock.patch.object(blockworker, "_s", fake_state), \
             unittest.mock.patch.object(blockworker, "_far_key", return_value=("k",)), \
             unittest.mock.patch.object(blockworker, "_surf_tags", return_value=()), \
             unittest.mock.patch.object(season, "season_key", return_value="summer-s"):
            k2 = blockworker._far_tile_key(-33.8, 151.2, fake_tile, 15, 0.25, 14, False, "v1", tex)
        self.assertNotEqual(k1, k2, "North vs South hemisphere auto season keys must differ")


class SlotPoolAntiStarvationTest(unittest.TestCase):
    def test_multi_worker_slot_pool_runs_trees_alongside_sustained_road_backlog(self):
        """With 2 workers and a heavy Tier 0 road backlog, Tier 1 (trees) must not stall at 0."""
        p = pools.SlotPool(None, "test-road-veg", 2, mp_context=SPAWN)
        try:
            # Warm workers
            self.assertEqual(p.submit(abs, -1).result(timeout=30), 1)
            road_futs = [p.submit(_slow_road_job, 0.12, i) for i in range(10)]
            veg_futs = [
                p.submit_mid_lazy(_veg_batch_job, lambda b=b: ((b, 32), {}))
                for b in range(4)
            ]
            # Trees must finish well before the entire road backlog finishes
            veg_results = [f.result(timeout=15) for f in veg_futs]
            self.assertEqual(sum(r[2] for r in veg_results), 128)
            roads_still_running = sum(1 for f in road_futs if not f.done())
            self.assertGreater(
                roads_still_running, 0,
                "Tier 1 tree batches should complete concurrently while Tier 0 roads are still draining",
            )
            road_results = [f.result(timeout=30) for f in road_futs]
            self.assertEqual(len(road_results), 10)
        finally:
            p.shutdown(wait=True)

    def test_single_worker_slot_pool_promotes_aged_mid_jobs(self):
        """Even with 1 worker and a continuous Tier 0 backlog, MID_AGING_S promotes Tier 1."""
        p = pools.SlotPool(None, "test-road-veg-1w", 1, mp_context=SPAWN)
        try:
            self.assertEqual(p.submit(abs, -1).result(timeout=30), 1)
            with unittest.mock.patch.object(p, "MID_AGING_S", 0.12):
                road_futs = [p.submit(_slow_road_job, 0.08, i) for i in range(10)]
                veg_fut = p.submit_mid(_veg_batch_job, 0, 32)
                self.assertEqual(veg_fut.result(timeout=15), ("trees", 0, 32))
                self.assertGreaterEqual(p.mid_promotions, 1)
                self.assertTrue(any(not f.done() for f in road_futs),
                                "Aged Tier 1 job should be promoted before all Tier 0 jobs finish")
                for f in road_futs:
                    f.result(timeout=30)
        finally:
            p.shutdown(wait=True)

    def test_simulated_multi_tile_driving_session_reaches_100_percent(self):
        """Simulates ground + roads & buildings + trees + distant land streaming concurrently to 100%."""
        road_pool = pools.SlotPool(None, "sim-roads", 2, mp_context=SPAWN)
        try:
            self.assertEqual(road_pool.submit(abs, -1).result(timeout=30), 1)
            total_roads = 12
            total_tree_batches = 4   # 4 * 32 = 128 tree tiles
            total_far = 8

            road_futs = [road_pool.submit(_slow_road_job, 0.03, i) for i in range(total_roads)]
            tree_futs = [
                road_pool.submit_mid_lazy(_veg_batch_job, lambda b=b: ((b, 32), {}))
                for b in range(total_tree_batches)
            ]

            # Distant land imagery grading with season_mode="fall" (exercises season.grade_params + season_img)
            frame = geodesy.EnuFrame(50.1, 8.6)
            where = imagery.EnuSquare(frame, -512.0, -512.0, 1024.0)
            rgb = np.full((64, 64, 3), 110, dtype=np.uint8)
            with tempfile.TemporaryDirectory() as td:
                im = imagery.Imagery(td, [], season_mode="fall")
                far_done = 0
                for _ in range(total_far):
                    out = im._seasoned(where, rgb)
                    self.assertEqual(out.shape, (64, 64, 3))
                    far_done += 1

            roads_done = sum(1 for f in road_futs if f.result(timeout=30)[0] == "road")
            trees_done = sum(f.result(timeout=30)[2] for f in tree_futs)

            self.assertEqual(roads_done, total_roads)
            self.assertEqual(trees_done, total_tree_batches * 32)
            self.assertEqual(far_done, total_far)
        finally:
            road_pool.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
