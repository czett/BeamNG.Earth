"""Regression tests for the high-speed streaming breakthrough:
1. Per-scope short memoization in tunnellids.Lids._cell and roads._road_specs_kept (Rule K preserved, no id() reuse).
2. Vectorized batched elev() queries in euguardrails.extend and droprails.tile_rows.
3. Split-phase GeoTracker delivery (Tier-0 fast_lane roads -> Tier-2 roads_scenery merge=True), strict
   missing-before-redo ordering, under-car urgent ranking, and consistent scenery_delta backoff.
4. Tier-0 navgraph priority (_nav_submit) and base_refresh stale-key backoff.
"""
import asyncio
import gc
import math
import os
import sys
import tempfile
import time
import types
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import blockworker  # noqa: E402
import droprails  # noqa: E402
import earthd  # noqa: E402
import euguardrails  # noqa: E402
import geodesy  # noqa: E402
import geotiles  # noqa: E402
import mapcells  # noqa: E402
import mapdata  # noqa: E402
import revisit  # noqa: E402
import roads  # noqa: E402
import tunnellids  # noqa: E402


class _FakeConn:
    def __init__(self, road_workers=3):
        self.sent = []
        self.s = types.SimpleNamespace(
            out_dir=None,
            pool_shapes=None,
            road_pool=types.SimpleNamespace(workers=road_workers),
        )

    def send(self, m):
        self.sent.append(m)


class _SyncLoop:
    def __init__(self):
        self.jobs = []
        self.callbacks = []

    def run_in_executor(self, pool, fn, *args):
        fut = Future()
        self.jobs.append((fut, fn, args))
        return fut

    def call_soon_threadsafe(self, cb, *args):
        self.callbacks.append((cb, args))

    def drain_callbacks(self):
        while self.callbacks:
            cb, args = self.callbacks.pop(0)
            cb(*args)


class _DummyFeatures:
    def __init__(self, n=2, cid=(14, 8542, 5446)):
        coords = []
        ring_off = [0]
        part_off = [0]
        for i in range(n):
            x0 = 7.66 + i * 0.002
            coords.append([x0, 51.522])
            coords.append([x0 + 0.001, 51.522])
            ring_off.append(len(coords))
            part_off.append(len(ring_off) - 1)
        self.ids = np.array([f"seg_{i}" for i in range(n)], dtype=object)
        self.lonlat = np.asarray(coords, dtype=np.float64)
        self.ring_off = np.asarray(ring_off, dtype=np.int64)
        self.part_off = np.asarray(part_off, dtype=np.int64)
        self.attrs = {"class": np.array(["motorway"] * n, dtype=object)}
        self.rules = {}
        self._cell = cid

    def __len__(self):
        return len(self.ids)


def _dummy_features(n=2, cid=(14, 8542, 5446)):
    return _DummyFeatures(n=n, cid=cid)


class TunnelLidsScopeMemoTest(unittest.TestCase):
    def test_faulted_cell_built_once_per_scope_replays_faults_and_obeys_rule_k(self):
        key = mapcells.CellKey(14, 8542, 5446)
        lids = tunnellids.Lids(md=None, raw=lambda la, lo: np.zeros_like(la, dtype=np.float64))
        calls = []
        fail_mode = ["fault"]

        def fake_build(k):
            calls.append(k)
            if fail_mode[0] == "fault":
                revisit.fault(here=True)
                revisit.fault(lidar=True)
                revisit.expires(999.0)
            return (51.52, 7.68, [("lid",)])

        lids._build = fake_build

        # Within one outer revisit scope, repeated asks hit the per-scope short memo,
        # never promote into self.cells (Rule K), and replay fault + lidar + expires.
        with revisit.scope() as outer:
            with revisit.scope(local=True) as r1:
                g1 = lids._cell(key)
            with revisit.scope(local=True) as r2:
                g2 = lids._cell(key)
            with revisit.scope(local=True) as r3:
                g3 = lids._cell(key)
            self.assertEqual(g1, g2)
            self.assertEqual(g2, g3)
            self.assertEqual(len(calls), 1)
            self.assertNotIn(key, lids.cells)
            self.assertGreater(r1.n, 0)
            self.assertGreater(r2.n, 0)
            self.assertGreater(r3.n, 0)
            self.assertTrue(r2.lidar)
            self.assertEqual(r2.until, 999.0)
            self.assertGreater(outer.n, 0)

        # A brand-new outer scope rebuilds cleanly and promotes once clean.
        fail_mode[0] = "clean"
        with revisit.scope(local=True) as outer2:
            g4 = lids._cell(key)
            self.assertEqual(g4, (51.52, 7.68, [("lid",)]))
            self.assertEqual(len(calls), 2)
            self.assertIn(key, lids.cells)
            self.assertEqual(outer2.n, 0)


class RoadSpecsScopeMemoTest(unittest.TestCase):
    def test_lidar_rule_layer_memoizes_once_and_replays_lidar_fault(self):
        feats = _dummy_features(n=2)
        feats.__dict__["_lidar_rule"] = True
        calls = []

        def fake_specs(f, urban_fn, left_hand, towns):
            calls.append(len(f))
            revisit.fault(lidar=True)
            return [None] * len(f)

        with mock.patch.object(roads, "_road_specs", side_effect=fake_specs), \
                mock.patch.object(roads, "_facts_load", return_value=None):
            with revisit.scope(local=True) as r1:
                s1 = roads._road_specs_kept(feats)
            with revisit.scope(local=True) as r2:
                s2 = roads._road_specs_kept(feats)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(s1), 2)
            self.assertEqual(len(s2), 2)
            self.assertTrue(r1.lidar)
            self.assertTrue(r2.lidar)
            self.assertNotIn(roads._street_spec_key(None, None, False), feats.__dict__.get("_road_specs", {}))

    def test_faulted_layer_scope_memo_avoids_id_reuse_and_replays_faults(self):
        calls = []

        def fake_specs(f, urban_fn, left_hand, towns):
            calls.append(len(f))
            revisit.fault(here=True)
            return [None] * len(f)

        with mock.patch.object(roads, "_road_specs", side_effect=fake_specs), \
                mock.patch.object(roads, "_facts_load", return_value=None):
            with revisit.scope(local=True):
                f_short = _dummy_features(n=2)
                with revisit.scope(local=True) as r1:
                    got1 = roads._road_specs_kept(f_short)
                with revisit.scope(local=True) as r2:
                    got2 = roads._road_specs_kept(f_short)
                self.assertEqual(len(calls), 1)
                self.assertEqual(len(got1), 2)
                self.assertEqual(len(got2), 2)
                self.assertGreater(r1.n, 0)
                self.assertGreater(r2.n, 0)

                # Destroy f_short and allocate a differently sized Features in the same outer scope:
                # even if Python reuses the same memory address, it must NEVER return the old length-2 specs.
                del f_short
                gc.collect()
                f_longer = _dummy_features(n=5)
                got3 = roads._road_specs_kept(f_longer)
                self.assertEqual(len(got3), 5)
                self.assertEqual(len(calls), 2)


class GuardrailsBatchedElevTest(unittest.TestCase):
    def test_euguardrails_extend_batches_elev_calls(self):
        frame = geodesy.EnuFrame(51.523, 7.68)
        elev_calls = []

        def counting_elev(la, lo):
            elev_calls.append(np.asarray(la).size)
            la_a = np.asarray(la, dtype=np.float64)
            # Create a 3.5 m embankment drop off the road center
            return np.where(np.abs(la_a - 51.523) > 0.00008, -3.5, 0.0)

        # 500 m straight rural motorway (would previously trigger ~400+ scalar elev() calls)
        xs = np.linspace(0.0, 500.0, 51)
        xy = np.c_[xs, np.zeros_like(xs), np.zeros_like(xs)]
        spec = roads.Spec(
            11.0, "paved", False, "motorway", True, 0.0, 1, 130, 0.0, 0.0, 2, "asphalt",
            False, "both", False, False, "", False, "default"
        )
        road_list = [("r1", spec, xy, 7.68)]
        with mock.patch.dict(os.environ, {"BNE_EU_ROAD_DETAILS": "on"}), \
                mock.patch.object(euguardrails, "country_at", return_value="DE"):
            rows = euguardrails.extend(
                frame, road_list, (-50.0, -50.0, 550.0, 50.0), counting_elev,
                mapped=[], decks=(),
            )
        self.assertGreater(len(rows), 100)
        # Batched: 1 call for embankment probes + 1 call for final post heights = <= 2 calls total!
        self.assertLessEqual(len(elev_calls), 2, f"expected <= 2 batched elev() calls, got {len(elev_calls)}")

    def test_droprails_tile_rows_batches_elev_calls(self):
        class _LinFrame:
            enu_to_geodetic = staticmethod(lambda x, y, z: (y, x, z))
            geodetic_to_enu = staticmethod(lambda la, lo, h: (lo, la, h))

        elev_calls = []

        def counting_elev(la, lo):
            elev_calls.append(np.asarray(la).size)
            la_a = np.asarray(la, dtype=np.float64)
            return np.where(np.abs(la_a) > 4.5, 90.0, 100.0)

        xs = np.linspace(0.0, 400.0, 41)
        xy = np.c_[xs, np.zeros_like(xs), np.full_like(xs, 100.0)]
        spec = roads.Spec(6.0, "paved", False, "secondary", False)
        with mock.patch.dict(os.environ, {"BNE_DROP_RAILS": "on"}):
            rows = droprails.tile_rows(
                _LinFrame, [("r1", spec, xy, 0.0)], (-50.0, -50.0, 450.0, 50.0), counting_elev,
                mapped=(), decks=(),
            )
        self.assertGreater(len(rows), 20)
        # 2 sides * (1 probe batch + 1 final cover batch) = 4 calls (instead of O(N_stations))
        self.assertLessEqual(len(elev_calls), 6, f"expected <= 6 batched elev() calls, got {len(elev_calls)}")


class SplitPhaseGeoTrackerTest(unittest.TestCase):
    def test_fast_lane_express_then_tier2_scenery_merge_and_under_car_urgent(self):
        frame = geodesy.EnuFrame(51.5222, 7.6588)
        tr = roads.GeoTracker()
        conn = _FakeConn(road_workers=3)
        loop = _SyncLoop()
        calls = []

        def build(aid, gx, gy, content=True, skin=True, exact=None, urgent=False,
                  fast_lane=False, scenery_delta=False, tier=None):
            calls.append((gx, gy, content, skin, fast_lane, scenery_delta, tier))
            gkey = geotiles.key(gx, gy)
            if scenery_delta:
                return {
                    "content": (f"/v/rg_{gkey}.json", 2, {"h": "full_h", "parts": {"bld": {}}, "complete": True}, []),
                    "scenery": (f"/v/rg_{gkey}_sc.json", {"bld"}),
                    "exact": {},
                }
            return {
                "content": (f"/v/rg_{gkey}.json", 1,
                            {"h": "fl_h", "parts": {}, "complete": False, "fast_lane": bool(fast_lane)}, []),
                "skin": (f"/v/rs_{gkey}.json", {"h": "s1"}),
                "exact": {},
            }

        build._supports_urgent = True
        build._supports_fast_lane = True

        # Driving east at 55 m/s (~198 km/h)
        tr.on_pose(conn, 1, 0.0, 0.0, loop, build, vel=(55.0, 0.0), ground_busy=False, frame=frame)
        self.assertGreater(len(loop.jobs), 0)

        # Verify the tile directly beneath/straddling the car is marked urgent
        car_k = geotiles.tile_of(51.5222, 7.6588)
        self.assertIn(car_k, tr._urgent_keys)

        # Complete all initially queued jobs (fast_lane road tiles)
        while loop.jobs:
            fut, fn, args = loop.jobs.pop(0)
            fut.set_result(fn(*args))
            loop.drain_callbacks()

        # Fast-lane tiles must be sent, added to scenery_due, and NOT put into redo
        self.assertGreater(len(tr.sent), 0)
        self.assertTrue(tr.scenery_due.issubset(tr.sent))
        self.assertGreater(len(tr.scenery_due), 0)
        self.assertEqual(len(tr.redo), 0)
        self.assertTrue(any(c[4] for c in calls), "expected fast_lane=True express builds at 55 m/s")

        # Once forward corridor is satisfied, next pose dispatches Tier-2 scenery_delta upgrades
        conn.sent.clear()
        calls.clear()
        tr.on_pose(conn, 1, 0.0, 0.0, loop, build, vel=(55.0, 0.0), ground_busy=False, frame=frame)
        sc_futs = []
        while loop.jobs:
            fut, fn, args = loop.jobs.pop(0)
            res = fn(*args)
            fut.set_result(res)
            sc_futs.append(res)
            loop.drain_callbacks()

        self.assertTrue(any(c[5] and c[6] == 2 for c in calls), "expected Tier-2 scenery_delta=True upgrades")
        sc_msgs = [m for m in conn.sent if m.get("type") == "roads_scenery"]
        self.assertGreater(len(sc_msgs), 0)
        self.assertTrue(all(m.get("merge") is True for m in sc_msgs))
        tr.close()

    def test_scenery_delta_short_backoff_matches_short_due(self):
        frame = geodesy.EnuFrame(51.5222, 7.6588)
        tr = roads.GeoTracker()
        conn = _FakeConn(road_workers=3)
        loop = _SyncLoop()
        k = geotiles.tile_of(51.5222, 7.6588)
        tr.aid = 1
        tr.frame = frame
        tr.sent.add(k)
        tr.skins.add(k)
        tr.scenery_due.add(k)
        tr._last_speed = 55.0

        t_now = 1000.0
        fut = Future()
        fut.set_result({
            "content": ("/v/rg.json", 1, {"h": "short_sc", "parts": {}, "complete": False}, []),
            "scenery": ("/v/rg_sc.json", set()),
            "exact": {},
        })
        with mock.patch.object(roads.time, "monotonic", return_value=t_now):
            tr._built(conn, 1, k, fut, True, False, "auto", loop=loop, fast_lane=False, scenery_delta=True)

        self.assertIn(k, tr.scenery_due)
        self.assertEqual(tr.retry[k], t_now + roads.HIGH_SPEED_REDO_MIN_S)
        self.assertEqual(tr.short_due[k], tr.retry[k])
        tr.close()

    def test_70kmh_inner_city_keeps_fast_lane_and_never_starves_on_scenery(self):
        """At 70 km/h (~19.4 m/s) in town, missing forward road tiles must ALWAYS dispatch on Tier 0/1
        with fast_lane=True ahead of heavy roads_scenery upgrades, and roads_scenery must stay strictly
        at Tier 2 (never promoted to Tier 1 where it would starve workers and stall loading at ~70%)."""
        frame = geodesy.EnuFrame(51.47280, 7.76588)
        tr = roads.GeoTracker()
        conn = _FakeConn(road_workers=3)
        car_k = geotiles.tile_of(51.47280, 7.76588)
        # Mark car tile as already delivered via fast_lane and awaiting roads_scenery
        tr.aid = 1
        tr.frame = frame
        tr.sent.add(car_k)
        tr.skins.add(car_k)
        tr.scenery_due.add(car_k)
        loop = _SyncLoop()
        calls = []

        def build(aid, gx, gy, content=True, skin=True, exact=None, urgent=False,
                  fast_lane=False, scenery_delta=False, tier=None):
            calls.append((gx, gy, fast_lane, scenery_delta, tier))
            gkey = geotiles.key(gx, gy)
            if scenery_delta:
                return {
                    "content": (f"/v/rg_{gkey}.json", 2, {"h": "full_h", "parts": {"bld": {}}, "complete": True}, []),
                    "scenery": (f"/v/rg_{gkey}_sc.json", {"bld"}),
                    "exact": {},
                }
            return {
                "content": (f"/v/rg_{gkey}.json", 1, {"h": "fl_h", "parts": {}, "complete": False, "fast_lane": True}, []),
                "skin": (f"/v/rs_{gkey}.json", {"h": "s1"}),
                "exact": {},
            }

        build._supports_urgent = True
        build._supports_fast_lane = True

        # Driving east at 19.4 m/s (~70 km/h in town)
        tr.on_pose(conn, 1, 0.0, 0.0, loop, build, vel=(19.4, 0.0), ground_busy=False, frame=frame)
        while loop.jobs:
            fut, fn, args = loop.jobs.pop(0)
            fut.set_result(fn(*args))
            loop.drain_callbacks()

        # Every missing road tile dispatched while moving at 70 km/h uses fast_lane=True on Tier 0/1
        missing_calls = [c for c in calls if not c[3]]
        self.assertGreaterEqual(len(missing_calls), 1)
        for c in missing_calls:
            self.assertTrue(c[2], f"missing forward road tile at 70 km/h must use fast_lane=True: {c}")
            self.assertIn(c[4], (0, 1))

        # Any roads_scenery call must be strictly Tier 2, never Tier 1
        sc_calls = [c for c in calls if c[3]]
        for c in sc_calls:
            self.assertEqual(c[4], 2, f"roads_scenery must stay strictly Tier 2, never starve Tier 1: {c}")
        tr.close()

    def test_scenery_dispatches_strictly_tier2_after_urgent_roads_clear(self):
        """Once urgent forward road tiles are clear, roads_scenery upgrades dispatch cleanly at Tier 2
        (submit_low) and are tracked in building_low."""
        frame = geodesy.EnuFrame(51.47280, 7.76588)
        tr = roads.GeoTracker()
        conn = _FakeConn(road_workers=2)
        loop = _SyncLoop()
        car_k = geotiles.tile_of(51.47280, 7.76588)
        tr.aid = 1
        tr.frame = frame
        # Pre-populate wanted tiles around car as already sent via fast_lane so urgent_keys is empty
        for dx in range(-4, 5):
            for dy in range(-4, 5):
                tk = (car_k[0] + dx, car_k[1] + dy)
                tr.sent.add(tk)
                tr.skins.add(tk)
        tr.scenery_due.add(car_k)

        dispatch_order = []

        def build(aid, gx, gy, content=True, skin=True, exact=None, urgent=False,
                  fast_lane=False, scenery_delta=False, tier=None):
            dispatch_order.append(((gx, gy), fast_lane, scenery_delta, tier))
            gkey = geotiles.key(gx, gy)
            return {
                "content": (f"/v/rg_{gkey}.json", 2, {"h": "full_h", "parts": {"bld": {}}, "complete": True}, []),
                "scenery": (f"/v/rg_{gkey}_sc.json", {"bld"}),
                "exact": {},
            }

        build._supports_urgent = True
        build._supports_fast_lane = True

        tr.on_pose(conn, 1, 0.0, 0.0, loop, build, vel=(18.0, 0.0), ground_busy=False, frame=frame)
        while loop.jobs:
            fut, fn, args = loop.jobs.pop(0)
            fut.set_result(fn(*args))
            loop.drain_callbacks()

        sc_calls = [e for e in dispatch_order if e[0] == car_k and e[2]]
        self.assertGreaterEqual(len(sc_calls), 1, "roads_scenery must dispatch once urgent roads are clear")
        self.assertEqual(sc_calls[0][3], 2, "roads_scenery must always dispatch on Tier 2")
        tr.close()


class EarthdStreamingFixesTest(unittest.TestCase):
    def test_nav_submit_always_tier0_and_build_roads_geo_supports_fast_lane(self):
        self.assertTrue(getattr(earthd.Server.build_roads_geo, "_supports_fast_lane", False))
        s = types.SimpleNamespace(
            road_pool=types.SimpleNamespace(
                submit=object(),
                submit_urgent=object(),
                submit_mid=object(),
                submit_low=object(),
            )
        )
        for serial in (1, 2, 10):
            for busy in (False, True):
                self.assertIs(earthd.Server._nav_submit(s, serial, busy), s.road_pool.submit_urgent)

    def test_base_refresh_sets_retry_backoff_when_still_stale(self):
        key = (1, 0, 0)
        info = {"base": "old.dds"}
        anchor = types.SimpleNamespace(id=1, lat=51.52, lon=7.68)
        s = types.SimpleNamespace(
            base_stale={key},
            base_skipped=set(),
            imagery=object(),
            near_visual="detail",
            anchors={1: anchor},
            layout=types.SimpleNamespace(block=1024),
            hm={key: info},
            hm_sent=set(),
            hm_committed=set(),
            hm_pool=None,
            photo_pool=None,
            block_pools=[],
            base_rev=iter(range(1, 10)),
            snow_gen=0,
            _base_from_revisit=lambda *a, **kw: ("new_r1.dds", None),
            base_revisit_key=lambda *a, **kw: None,
            base_name=lambda k: "base.dds",
            _base_keep=lambda *a, **kw: None,
        )

        async def run_test():
            loop = asyncio.get_running_loop()
            tasks = []
            conn = types.SimpleNamespace(
                s=s,
                base_busy=False,
                vel=(0.0, 0.0),
                loop=loop,
                sent=[],
                send=lambda m: None,
                spawn=lambda coro: tasks.append(asyncio.create_task(coro)),
            )
            with mock.patch.object(earthd.fast._ef, "photo_refresh_key", return_value=key), \
                    mock.patch.object(earthd.Server, "base_snow", return_value=None):
                earthd.Connection.base_refresh(conn, 1)
                if tasks:
                    await asyncio.gather(*tasks)
            self.assertFalse(conn.base_busy)
            self.assertIn("baseRetryAt", info)
            self.assertGreater(info["baseRetryAt"], time.monotonic())

        asyncio.run(run_test())

    def test_blockworker_scenery_keys_include_fuel_and_de_items(self):
        for k in ("fuel", "talus", "roofFaces", "deRailCrossings", "deMaxHeightUnderpasses"):
            self.assertIn(k, blockworker.SCENERY_JSON_KEYS)

    def test_navgraph_lead_stays_strictly_inside_window_for_ai_traffic(self):
        """Player must remain strictly inside navgraph.WINDOW_M even at highway/GPS speeds so AI traffic never stalls."""
        import navgraph as navgraphmod
        self.assertLess(earthd.NAV_LEAD_MAX_M, navgraphmod.WINDOW_M - 300.0)
        self.assertLess(earthd.NAV_ROUTE_LEAD_MAX_M, navgraphmod.WINDOW_M - 250.0)
        # Fast straight driving without GPS route
        cx, cy = earthd.navgraph_center(0.0, 0.0, 100.0, 0.0, route_xy=None)
        self.assertLessEqual(abs(cx), earthd.NAV_LEAD_MAX_M + 1e-6)
        self.assertLess(abs(cx), navgraphmod.WINDOW_M)

    def test_fast_lane_message_sets_fastLane_flag(self):
        """GeoTracker must emit fastLane=True on fast_lane roads_tile messages so Lua keeps bldfar visible."""
        frame = geodesy.EnuFrame(48.203, 11.587)
        tr = roads.GeoTracker()
        conn = _FakeConn(road_workers=2)
        loop = _SyncLoop()
        k = geotiles.tile_of(48.203, 11.587)
        gkey = geotiles.key(*k)
        tr.aid = 1
        tr.frame = frame
        fut = Future()
        fut.set_result({
            "content": (f"/v/rg_{gkey}.json", 1, {"h": "fl1", "parts": {}, "complete": False, "fast_lane": True}, []),
            "skin": (f"/v/rs_{gkey}.json", {"h": "s1"}),
            "exact": {},
        })
        tr._built(conn, 1, k, fut, True, True, "auto", loop=loop, fast_lane=True, scenery_delta=False)
        rt_msgs = [m for m in conn.sent if m.get("type") == "roads_tile"]
        self.assertEqual(len(rt_msgs), 1)
        self.assertTrue(rt_msgs[0].get("fastLane") is True)
        tr.close()

    def test_build_roads_geo_uses_connection_speed_for_de_fast(self):
        """build_roads_geo must read connection.vel (not nonexistent Server.speed) so Tier-0/1 DE builds stay fast."""
        captured = []

        class _FakePool:
            def _cap(self, fn, *args, **kwargs):
                captured.append(args)
                f = Future()
                f.set_result({"content": None, "skin": None, "exact": {}, "stages": {}, "time": {}})
                return f
            submit = _cap
            submit_urgent = _cap
            submit_mid = _cap
            submit_low = _cap

        anchor = types.SimpleNamespace(id=1, lat=48.203, lon=11.587, zooms=[14], short_geo=None)
        conn = types.SimpleNamespace(vel=(20.0, 0.0), roads=types.SimpleNamespace(deck_first=None))
        s = types.SimpleNamespace(
            anchors={1: anchor}, mapdata=object(), road_pool=_FakePool(), late_pool=None,
            connections=[conn], out_dir=None, vfs_dir="/v", sidewalks=True, near_visual="detail",
            buildings=True, gas_stations=True, dej_on=False,
            geo_rules=lambda gx, gy: (False, False, 0.0, None, "DE", 14),
            anchor_q=lambda a: 0.03125,
        )
        with mock.patch.object(earthd.Server, "is_abandoned", return_value=False), \
                mock.patch.object(earthd.Server, "stale_of", return_value=None), \
                mock.patch.object(earthd.Server, "de_detail_arg", return_value={"level": "medium", "fast": False}), \
                mock.patch.object(earthd.Server, "pole_profile", return_value=None), \
                mock.patch.object(earthd.Server, "towns_enabled", return_value=False), \
                mock.patch.object(earthd.Server, "wear_arg", return_value=None):
            # Tier-1 missing tile while moving at 20 m/s (72 km/h) -> de_arg.fast must be True
            earthd.Server.build_roads_geo(s, 1, 69754, 45452, content=True, skin=True, tier=1)
            # Tier-2 scenery_delta upgrade -> de_arg.fast must remain False
            earthd.Server.build_roads_geo(s, 1, 69754, 45452, content=True, skin=False, scenery_delta=True, tier=2)
        self.assertEqual(len(captured), 2)
        de_t1 = captured[0][26]
        de_t2 = captured[1][26]
        self.assertTrue(de_t1.get("fast") is True, f"expected fast=True on Tier-1 moving DE tile, got {de_t1}")
        self.assertFalse(de_t2.get("fast"), f"expected fast=False on Tier-2 scenery_delta, got {de_t2}")

    def test_local_signboards_atlas_lru_cache_and_osmpois_no_blocking_demand(self):
        import local_signboards
        import osmpois
        local_signboards._ATLAS_CACHE.clear()
        entries = [("Bäckerei Müller", "bakery"), ("Apotheke Mitte", "pharmacy")]
        a1 = local_signboards.synthesize_tile_sign_atlas(entries, fast_mode=True)
        a2 = local_signboards.synthesize_tile_sign_atlas(entries, fast_mode=True)
        self.assertIs(a1, a2, "identical signboard entries must hit the in-memory atlas LRU cache")

        demand_calls = []

        class _MockMd:
            _mem = {}
            def osm_pois_cached(self, k): return None
            def osm_fuel_cached(self, k): return None
            def cell(self, k, layers=(), kind="demand"):
                demand_calls.append((k, layers, kind))
                raise AssertionError("allow_demand=False must never trigger blocking md.cell fetch")

        got = osmpois.load_tile_osm_pois(_MockMd(), geodesy.EnuFrame(48.203, 11.587), ["14/8722/5676"], allow_demand=False)
        self.assertEqual(got, [])
        self.assertEqual(demand_calls, [])


if __name__ == "__main__":
    unittest.main()
