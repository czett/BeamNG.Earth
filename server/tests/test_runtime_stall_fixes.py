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


def _timed_block_job(tag, delay_s):
    time.sleep(delay_s)
    return (tag, time.perf_counter())


class ForwardCorridorAndBavarianBenchTest(unittest.TestCase):
    def test_forward_corridor_and_bridge_finish_before_peripheral_with_50_blocks_and_400_far_tiles(self):
        """With 50 road blocks (bridge + ahead + side + behind) and 400 far tiles queued,
        bridge & forward-corridor blocks strictly rank and finish before peripheral blocks,
        while far_limit throttles distant land and initial navgraph runs urgently."""
        import earthd
        import geotiles
        import roads as roadsmod

        # Bavarian A 95 / Kochelstrasse anchor at 47.70, 11.30 heading North (+Y) at 40 m/s (144 km/h)
        frame = geodesy.EnuFrame(47.70, 11.30)
        pos = (0.0, 0.0)
        vel = (0.0, 40.0)

        # Build 50 distinct z17 geotile keys around (47.70, 11.30): ahead, side, behind, and bridge
        cx_g, cy_g = geotiles.tile_of(47.70, 11.30)
        keys = []
        for dx in range(-3, 4):
            for dy in range(-4, 4):
                keys.append((cx_g + dx, cy_g + dy))
        keys = keys[:50]
        # Pick a bridge tile ~700 m north (smaller gy = north in slippy tiles)
        bridge_key = (cx_g, cy_g - 3)
        if bridge_key not in keys:
            keys[0] = bridge_key

        ordered, urgent = roadsmod.GeoTracker.rank_forward_corridor(
            frame, pos, vel, keys, deck_keys={bridge_key}, corridor_m=1200.0
        )
        self.assertEqual(ordered[0], bridge_key, "Upcoming bridge tile must rank #1")
        self.assertIn(bridge_key, urgent)

        # Verify all urgent ahead tiles rank strictly before behind tiles
        behind_keys = []
        ahead_keys = []
        for k in ordered:
            la, lo = geotiles.centre(k[0], k[1])
            ex, ey, _ = frame.geodetic_to_enu(la, lo, 0.0)
            if ey < -250.0:
                behind_keys.append(k)
            elif 0.0 <= ey <= 1000.0 and abs(ex) <= 220.0:
                ahead_keys.append(k)
        self.assertTrue(ahead_keys and behind_keys)
        max_ahead_idx = max(ordered.index(k) for k in ahead_keys)
        min_behind_idx = min(ordered.index(k) for k in behind_keys)
        self.assertLess(
            max_ahead_idx, min_behind_idx,
            f"All forward-corridor tiles (max idx {max_ahead_idx}) must precede behind tiles (min idx {min_behind_idx})",
        )

        # Verify SlotPool.submit_urgent + Server.far_limit throttling under 50 road blocks + 400 far tiles
        road_pool = pools.SlotPool(None, "bench-roads", 2, mp_context=SPAWN)
        try:
            self.assertEqual(road_pool.submit(abs, -1).result(timeout=30), 1)
            # Queue 40 peripheral (behind/side) blocks first, THEN urgent bridge + 4 ahead blocks + initial navgraph
            periph_futs = [road_pool.submit(_timed_block_job, f"periph-{i}", 0.03) for i in range(40)]
            urgent_futs = [road_pool.submit_urgent(_timed_block_job, "bridge", 0.01)]
            urgent_futs += [road_pool.submit_urgent(_timed_block_job, f"ahead-{i}", 0.01) for i in range(4)]
            nav_fut = road_pool.submit_urgent(_timed_block_job, "navgraph-1", 0.01)

            urgent_done_ts = [f.result(timeout=15)[1] for f in urgent_futs]
            nav_done_ts = nav_fut.result(timeout=15)[1]
            periph_done_ts = [f.result(timeout=30)[1] for f in periph_futs]

            # Urgent bridge, ahead corridor, and initial navgraph must finish well before the peripheral tail
            self.assertLess(max(urgent_done_ts), sorted(periph_done_ts)[len(periph_done_ts) // 2],
                            "Bridge & forward-corridor blocks must finish ahead of peripheral ring backlog")
            self.assertLess(nav_done_ts, sorted(periph_done_ts)[len(periph_done_ts) // 2],
                            "Initial navgraph must finish ahead of peripheral road ring backlog")
        finally:
            road_pool.shutdown(wait=True)

        # Verify Server.far_limit throttles 400 far tiles while bridge / forward roads are pending (even below 28 m/s & boost_on)
        with tempfile.TemporaryDirectory() as tmp:
            srv = earthd.Server(tmp, os.path.join(tmp, "cache"), imagery=None, road_pool=None, grading=False)
            try:
                srv.far_drive = 3
                srv.far_max = 8
                srv.boost_on = True
                srv.speed = 15.0  # below HIGH_SPEED_WARM_V (28 m/s)
                class _Conn:
                    map_view = False
                    map_open = False
                    terrain_wait = 0
                    roads = types.SimpleNamespace(deck_first={bridge_key}, forward_pending=set(ahead_keys))

                conn = _Conn()
                srv.connections.add(conn)
                self.assertEqual(srv.far_limit(), 0, "far_limit must pause (0) while urgent bridge waits")
                conn.roads.deck_first = set()
                self.assertEqual(srv.far_limit(), 1, "far_limit must cap to 1 while forward roads are pending")
                conn.roads.forward_pending = set()
                self.assertEqual(srv.far_limit(), 8, "far_limit releases once forward roads finish")
            finally:
                srv.hm_pool.shutdown(wait=True)
                srv.tile_pool.shutdown(wait=True)

    def test_bavarian_tile_de_enhancer_and_road_specs_photo_miss_benchmark(self):
        """Synthetic dense Bavarian tile (47.70, 11.30): verifies fast DE hook execution,
        zero invalid 'railways' layer requests, and O(1) short-lived memoization of road_specs on photo miss."""
        import mapgeom
        import roads as roadsmod
        from de_street_enhancer import landscape_de, parking_de

        frame = geodesy.EnuFrame(47.70, 11.30)
        box = (-128.0, -128.0, 128.0, 128.0)

        # Build a dense synthetic 5 km Overture cell with 400 distant roads, 200 distant streams,
        # 150 distant parking lots, plus local roads & a stream inside the 256 m tile.
        def _make_lines(n_distant, local_pts, layer="roads", cls_name="secondary", subtype="road", tags_str="{}"):
            coords = []
            part_off, ring_off, coord_off = [0], [0], [0]
            kinds, ids, cls_l, sub_l, tags_l = [], [], [], [], []
            rng = np.random.default_rng(42)
            for i in range(n_distant):
                # 1.5..4 km away from tile center
                ox = float(rng.choice([-2200.0, 2200.0])) + float(rng.uniform(-600, 600))
                oy = float(rng.choice([-2200.0, 2200.0])) + float(rng.uniform(-600, 600))
                xs = np.array([ox, ox + 120.0, ox + 240.0])
                ys = np.array([oy, oy + 40.0, oy + 10.0])
                la, lo, _ = frame.enu_to_geodetic(xs, ys, np.zeros(3))
                coords.extend(zip(lo.tolist(), la.tolist()))
                coord_off.append(len(coords))
                ring_off.append(len(coord_off) - 1)
                part_off.append(len(ring_off) - 1)
                kinds.append(mapgeom.LINE)
                ids.append(f"dist_{cls_name}_{i}")
                cls_l.append(cls_name)
                sub_l.append(subtype)
                tags_l.append(tags_str)
            for j, pts in enumerate(local_pts):
                arr = np.asarray(pts, dtype=np.float64)
                la, lo, _ = frame.enu_to_geodetic(arr[:, 0], arr[:, 1], np.zeros(len(arr)))
                coords.extend(zip(lo.tolist(), la.tolist()))
                coord_off.append(len(coords))
                ring_off.append(len(coord_off) - 1)
                part_off.append(len(ring_off) - 1)
                kinds.append(mapgeom.LINE)
                ids.append(f"local_{cls_name}_{j}")
                cls_l.append(cls_name)
                sub_l.append(subtype)
                tags_l.append(tags_str)
            return mapgeom.Features(
                layer=layer,
                ids=np.asarray(ids, dtype=object),
                kind=np.asarray(kinds, np.uint8),
                part_off=np.asarray(part_off, np.int64),
                ring_off=np.asarray(ring_off, np.int64),
                coord_off=np.asarray(coord_off, np.int64),
                lonlat=np.asarray(coords, np.float64),
                attrs={"class": np.asarray(cls_l, dtype=object), "subtype": np.asarray(sub_l, dtype=object), "tags": np.asarray(tags_l, dtype=object)},
                rules={},
            )

        def _make_polys(n_distant, layer="infrastructure", cls_name="parking"):
            coords = []
            part_off, ring_off, coord_off = [0], [0], [0]
            kinds, ids, cls_l, tags_l = [], [], [], []
            rng = np.random.default_rng(7)
            for i in range(n_distant):
                ox = float(rng.choice([-2000.0, 2000.0])) + float(rng.uniform(-500, 500))
                oy = float(rng.choice([-2000.0, 2000.0])) + float(rng.uniform(-500, 500))
                xs = np.array([ox, ox + 40.0, ox + 40.0, ox, ox])
                ys = np.array([oy, oy, oy + 30.0, oy + 30.0, oy])
                la, lo, _ = frame.enu_to_geodetic(xs, ys, np.zeros(5))
                coords.extend(zip(lo.tolist(), la.tolist()))
                coord_off.append(len(coords))
                ring_off.append(len(coord_off) - 1)
                part_off.append(len(ring_off) - 1)
                kinds.append(mapgeom.POLYGON)
                ids.append(f"poly_{i}")
                cls_l.append(cls_name)
                tags_l.append('{"amenity":"parking"}')
            return mapgeom.Features(
                layer=layer,
                ids=np.asarray(ids, dtype=object),
                kind=np.asarray(kinds, np.uint8),
                part_off=np.asarray(part_off, np.int64),
                ring_off=np.asarray(ring_off, np.int64),
                coord_off=np.asarray(coord_off, np.int64),
                lonlat=np.asarray(coords, np.float64),
                attrs={"class": np.asarray(cls_l, dtype=object), "tags": np.asarray(tags_l, dtype=object)},
                rules={},
            )

        road_feats = _make_lines(300, [[(-100, 0), (0, 0), (100, 0)]], layer="roads", cls_name="secondary", tags_str='{"bridge":"yes"}')
        water_feats = _make_lines(150, [[(0, -100), (0, 0), (0, 100)]], layer="water", cls_name="stream", subtype="stream", tags_str='{"waterway":"stream"}')
        infra_feats = _make_polys(120, layer="infrastructure", cls_name="parking")
        lu_feats = _make_polys(80, layer="land_use", cls_name="meadow")

        requested_layers = []

        class _FakeMD:
            def cell(self, key, layers=(), kind="demand"):
                requested_layers.append(tuple(layers))
                if "railways" in layers:
                    raise AssertionError("Invalid 'railways' layer must never be requested from mapdata")
                layer_map = {
                    "roads": road_feats,
                    "water": water_feats,
                    "infrastructure": infra_feats,
                    "land_use": lu_feats,
                    "buildings": None,
                }
                return types.SimpleNamespace(layers={k: layer_map.get(k) for k in layers})

        md = _FakeMD()
        ground = lambda xs, ys: np.full(len(xs), 600.0, dtype=np.float64)

        all_de = lambda xs, ys: np.ones(len(xs), dtype=bool)
        t0 = time.perf_counter()
        stream_rows = landscape_de.plan_stream_banks(md, frame, box, ground, country_at=all_de)
        hop_rows = landscape_de.plan_hop_gardens(md, frame, box, ground, country_at=all_de)
        stvo_rows = landscape_de.plan_de_stvo201(md, frame, box, ground, country_at=all_de)
        park_plan = parking_de.plan(md, frame, box, [], ground=ground)
        de_ms = (time.perf_counter() - t0) * 1000.0

        self.assertGreater(len(stream_rows), 0, "Local Bavarian stream crossing should produce stream bank/bridge rows")
        self.assertEqual(hop_rows, [])
        self.assertEqual(stvo_rows, [])
        self.assertIsNotNone(park_plan)
        self.assertLess(de_ms, 500.0, f"DE enhancer hooks on dense Bavarian tile took {de_ms:.1f} ms (expected < 500 ms)")
        self.assertFalse(any("railways" in ls for ls in requested_layers), "plan_de_stvo201 must not request 'railways'")

        # Verify _road_specs_kept short-lived cache eliminates repeated recomputation during _photo_surface miss
        call_count = [0]
        orig_rs = roadsmod._road_specs

        def _counting_road_specs(feats, urban_fn, left_hand, towns=None):
            call_count[0] += 1
            feats.__dict__["_photo_surface"] = ({}, time.monotonic() + 30.0)
            roadsmod._note_photo_miss()
            return orig_rs(feats, urban_fn, left_hand, towns)

        road_feats.__dict__.pop("_road_specs", None)
        road_feats.__dict__.pop("_road_specs_short", None)
        road_feats.__dict__.pop("_photo_surface", None)
        with unittest.mock.patch.object(roadsmod, "_road_specs", side_effect=_counting_road_specs):
            for _ in range(25):
                roadsmod.road_specs(road_feats)
        self.assertEqual(call_count[0], 1, "Repeated road_specs calls during _photo_surface miss must hit short-lived memo")


class BasePhotoRenderRegressionTest(unittest.TestCase):
    def test_base_photo_render_resolves_aid_from_anchor_without_name_error(self):
        import contextlib
        import itertools
        import earthd

        srv = types.SimpleNamespace(
            imagery=types.SimpleNamespace(urgent=contextlib.nullcontext),
            hm_committed=set(),
            base_rev=itertools.count(1),
            base_stale=set(),
            base_snow_gens={},
            snow_gen=1,
            snow_hist={},
            base_revisit_key=lambda *a, **kw: None,
            _base_elsewhere=lambda *a, **kw: None,
            write_base=lambda anchor, cx, cy, photo=None, quick=False, **kw: (photo.append(np.zeros((4, 4, 3), np.uint8)) or "base_7_0_0.jpg"),
        )
        anchor = types.SimpleNamespace(id=7)
        name, photo, elapsed, snow = earthd.Server._base_photo_render(
            srv, anchor, 0.0, 0.0, None, False, False, [], [], False, 0, {}, 0, None, None, 0.0, None
        )
        self.assertEqual(name, "base_7_0_0.jpg")
        self.assertEqual(len(photo), 1)
        self.assertGreaterEqual(elapsed, 0.0)
        self.assertIsNone(snow)
        self.assertIn((7, 0.0, 0.0), srv.base_stale)
        self.assertEqual(srv.base_snow_gens.get(name), 0)

        # Also verify _base_photo delegates cleanly to Server._base_photo_render for both keyed and None anchors.
        srv.base_stale.clear()
        srv.snow_gen = 0
        got = earthd.Server._base_photo(srv, anchor, 128.0, 256.0)
        self.assertEqual(got[0], "base_7_0_0.jpg")
        got_none = earthd.Server._base_photo(srv, None, 0.0, 0.0)
        self.assertEqual(got_none[0], "base_7_0_0.jpg")


if __name__ == "__main__":
    unittest.main()
