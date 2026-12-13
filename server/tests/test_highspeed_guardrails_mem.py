"""Tests for proactive /proc/meminfo MemAvailable low-memory throttling, worker pool caps,
high-speed forward-corridor guardrail prioritization, and expanded needs_outer_guardrail coverage."""
import argparse
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import earthd  # noqa: E402
import euguardrails  # noqa: E402
import geodesy  # noqa: E402
import guardrails  # noqa: E402
import roads  # noqa: E402


def _make_spec(cls, oneway=True, walk=0.0, kmh=100, kind="paved", link=None, **extra):
    if link is None:
        link = cls.endswith("_link")
    spec = roads.Spec(
        7.5, kind, False, cls, oneway, walk, 1, kmh, 0.0, 0.0, 2, "asphalt",
        link, "both", False, False, "", False, "default"
    )
    if extra:
        ns = types.SimpleNamespace(**spec._asdict())
        for k, v in extra.items():
            setattr(ns, k, v)
        return ns
    return spec


class LowMemGuardAndWorkerCapTest(unittest.TestCase):
    def test_read_mem_available_gib_parses_proc_meminfo(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("MemTotal:       32888000 kB\n")
            f.write("MemFree:          512000 kB\n")
            f.write("MemAvailable:    3670016 kB\n")  # 3.5 GiB
            path = f.name
        try:
            avail = earthd.read_mem_available_gib(path)
            self.assertIsNotNone(avail)
            self.assertAlmostEqual(avail, 3.5, places=3)
        finally:
            os.unlink(path)

    def test_worker_pool_default_caps(self):
        self.assertLessEqual(earthd.ROAD_PROCESSES_MAX, 3)
        self.assertLessEqual(earthd.WORKER_THREADS_MAX, 2)
        self.assertLessEqual(earthd.FAR_DRIVE, 2)
        self.assertLessEqual(earthd.WORKERS, 2)
        self.assertLessEqual(earthd.HM_BUSY_TILE_WORKERS, 1)

        road_procs, worker_threads, far_drive = earthd.default_worker_caps(cpus=24, gb=32.0)
        self.assertLessEqual(road_procs, 3)
        self.assertLessEqual(worker_threads, 2)
        self.assertLessEqual(far_drive, 2)

        a = argparse.Namespace(road_processes=earthd.ROAD_PROCESSES, workers=earthd.WORKERS,
                               deshadow="full", colormatch="s2")
        import budget
        with mock.patch.object(budget, "road_processes", return_value=6), \
                mock.patch.object(budget, "desktop_sizes", return_value=(0, 0, 0, 0, 12, 12)):
            earthd.machine_profile(a, False)
        self.assertLessEqual(a.road_processes, 3)

    def test_low_mem_available_trims_caches_and_throttles_background_workers(self):
        s = earthd.Server.__new__(earthd.Server)
        s.low_mem_avail_gib = 4.5
        s._low_mem_active = False
        s._low_mem_last_check = 0.0
        s._low_mem_last_trim = 0.0
        s.connections = []
        s.hm_inflight = set()
        s.road_pool = types.SimpleNamespace(inflight=0, workers=3, urgent_pending=0)
        s.late_pool = types.SimpleNamespace(workers=2)
        s.late = types.SimpleNamespace(busy=set())
        s.anchors_preparing = False
        s.far_drive = 2
        s.far_max = 6
        s.boost_on = True
        s.speed = 10.0

        # Populate caches to verify aggressive trim
        s.hm = {(1, i, 0): {"name": f"b{i}"} for i in range(20)}
        s.hm_committed = set()
        s.hm_sent = set()
        s.hm_repainting = set()
        s.anchors = {}
        evicted_hm = []

        def fake_evict_hm(fresh=None, cap=None):
            target = earthd.LOW_MEM_HM_CAP if cap is None else cap
            while len(s.hm) > target:
                k = next(iter(s.hm))
                s.hm.pop(k)
                evicted_hm.append(k)

        s.evict_heightmaps = fake_evict_hm

        s.tile_cache = 20
        s.tiles = {(1, 0, i, 0): object() for i in range(18)}
        s.in_use = lambda: {(1, 0, 0, 0)}
        evicted_tiles = []
        s._evict_tile = lambda ck: (evicted_tiles.append(ck), s.tiles.pop(ck, None))

        cleared = []
        s.imagery = types.SimpleNamespace(clear_memory=lambda: cleared.append("imagery"))
        s.dem = types.SimpleNamespace(clear_memory=lambda: cleared.append("dem"))
        s.mapdata = types.SimpleNamespace(clear_memory=lambda: cleared.append("mapdata"))
        s._fuel_cells = {"a": (1,)}

        # Above 4.5 GiB: normal limits
        self.assertFalse(s.check_mem_available(mem_avail_gib=8.0, now=10.0))
        with mock.patch.object(earthd, "read_mem_available_gib", return_value=8.0):
            self.assertEqual(s.far_limit(), 6)  # boost_on + road_pool idle
            self.assertEqual(s.photo_limit(), earthd.HM_THREADS)
            self.assertEqual(s.late_limit(), 2)
            self.assertTrue(s.late_idle())

        # Below 4.5 GiB: triggers trim and throttles far/photo/late to 1
        self.assertTrue(s.check_mem_available(mem_avail_gib=3.8, now=20.0))
        self.assertLessEqual(len(s.hm), earthd.LOW_MEM_HM_CAP)
        self.assertGreater(len(evicted_hm), 0)
        self.assertLessEqual(len(s.tiles), 10)
        self.assertGreater(len(evicted_tiles), 0)
        self.assertIn("imagery", cleared)
        self.assertIn("dem", cleared)
        self.assertIn("mapdata", cleared)
        self.assertEqual(len(s._fuel_cells), 0)

        with mock.patch.object(earthd, "read_mem_available_gib", return_value=3.8):
            self.assertEqual(s.far_limit(), 1)
            self.assertEqual(s.photo_limit(), 1)
            self.assertEqual(s.late_limit(), 1)
            # Late work allows 1 worker when idle, pauses when 1 already busy or forward corridor active
            self.assertTrue(s.late_idle())
            s.late.busy.add(("g", 1, 2))
            self.assertFalse(s.late_idle())
            s.late.busy.clear()
            s.road_pool.urgent_pending = 1
            self.assertFalse(s.late_idle())

        # Hysteresis: 4.7 GiB stays throttled; 5.1 GiB recovers
        self.assertTrue(s.check_mem_available(mem_avail_gib=4.7, now=30.0))
        self.assertFalse(s.check_mem_available(mem_avail_gib=5.1, now=40.0))


class HighSpeedGuardrailsAndCoverageTest(unittest.TestCase):
    def test_speed_scaled_forward_lookahead_cone(self):
        # clamp(speed_mps * 22.0, 400.0, 1400.0)
        self.assertEqual(roads.forward_corridor_lookahead(0.0), 400.0)
        self.assertEqual(roads.forward_corridor_lookahead(10.0), 400.0)
        self.assertAlmostEqual(roads.forward_corridor_lookahead(50.0), 1100.0)   # 180 km/h
        self.assertAlmostEqual(roads.forward_corridor_lookahead(60.0), 1320.0)   # 216 km/h
        self.assertEqual(roads.forward_corridor_lookahead(120.0), 1400.0)
        self.assertEqual(guardrails.forward_guardrail_lookahead(50.0), 1100.0)
        self.assertEqual(guardrails.forward_guardrail_lookahead(150.0), 1400.0)

    def test_prioritize_forward_guardrail_rows(self):
        # Driving north at 55 m/s (~198 km/h): lookahead = 522.5 m
        behind = [0, 0.0, -150.0, 0.0]
        side = [0, 350.0, 20.0, 0.0]
        fwd_far = [0, 20.0, 480.0, 0.0]
        fwd_near = [0, 10.0, 120.0, 0.0]
        ordered = guardrails.prioritize_forward_rows(
            [behind, side, fwd_far, fwd_near], pos=(0.0, 0.0), vel=(0.0, 55.0)
        )
        self.assertIs(ordered[0], fwd_near)
        self.assertIs(ordered[1], fwd_far)
        self.assertIs(ordered[2], side)
        self.assertIs(ordered[3], behind)

    def test_needs_outer_guardrail_expanded_coverage(self):
        # Highway mainlines & ramps
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("motorway")))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("motorway_link")))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("trunk")))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("trunk_link")))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("motorway", link=True)))

        # Rural/suburban high-speed arterials (both oneway and two-way, maxspeed >= 70 outside dense sidewalks)
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("primary", oneway=False, kmh=70)))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("primary", oneway=False, kmh=100)))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("secondary", oneway=False, kmh=70)))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("secondary", oneway=False, kmh=80)))
        self.assertFalse(euguardrails.needs_outer_guardrail(_make_spec("primary", oneway=False, kmh=50)))
        self.assertFalse(euguardrails.needs_outer_guardrail(_make_spec("secondary", oneway=False, kmh=50)))
        # Dense sidewalk suppresses outer guardrail
        self.assertFalse(euguardrails.needs_outer_guardrail(_make_spec("primary", oneway=False, kmh=80, walk=1.5)))
        self.assertFalse(euguardrails.needs_outer_guardrail(_make_spec("motorway_link", walk=1.2)))
        # Unpaved roads suppressed
        self.assertFalse(euguardrails.needs_outer_guardrail(_make_spec("primary", kind="gravel", kmh=80)))

        # Bridge approaches
        low_speed_rural = _make_spec("tertiary", oneway=False, kmh=50)
        self.assertFalse(euguardrails.needs_outer_guardrail(low_speed_rural))
        self.assertTrue(euguardrails.needs_outer_guardrail(low_speed_rural, bridge_approach=True))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("tertiary", oneway=False, kmh=50, bridge_approach=True)))

        # Embankment edges (drop-off / slope beside carriageway)
        self.assertTrue(euguardrails.needs_outer_guardrail(low_speed_rural, embankment_drop_m=2.2))
        self.assertTrue(euguardrails.needs_outer_guardrail(low_speed_rural, slope=0.40))
        self.assertFalse(euguardrails.needs_outer_guardrail(low_speed_rural, embankment_drop_m=0.5, slope=0.1))
        self.assertTrue(euguardrails.needs_outer_guardrail(_make_spec("tertiary", oneway=False, kmh=50, slope=0.45)))

    def test_extend_emits_merged_span_guardrails_for_arterials_approaches_and_embankments(self):
        frame = geodesy.EnuFrame(51.5104, 7.5221)  # Dortmund, DE (in EU PROFILES)
        box = (-100.0, -100.0, 100.0, 100.0)
        line = np.array([[0.0, -40.0, 0.0], [0.0, 40.0, 0.0]], dtype=float)

        # 1. Two-way rural secondary road at 70 km/h emits outer guardrails on both sides, single group per span
        sec_spec = _make_spec("secondary", oneway=False, kmh=70)
        flat_elev = lambda la, lo: np.zeros_like(np.asarray(la, dtype=float))
        with mock.patch.dict(os.environ, {"BNE_EU_ROAD_DETAILS": "on"}), \
                mock.patch.object(euguardrails, "country_at", return_value="DE"):
            rows = euguardrails.extend(frame, [("span_sec", sec_spec, line)], box, flat_elev, mapped=[], decks=())
        self.assertGreater(len(rows), 10)
        groups = {r[0] for r in rows}
        self.assertEqual(len(groups), 1, "guardrail segments for a road span share one batched Forest group")

        # 2. Low-speed road on an embankment drop-off emits outer guardrails on the drop side
        tert_spec = _make_spec("tertiary", oneway=False, kmh=50)

        def embankment_elev(la, lo):
            x, _y, _z = frame.geodetic_to_enu(np.asarray(la, dtype=float), np.asarray(lo, dtype=float),
                                              np.zeros_like(np.asarray(la, dtype=float)))
            return np.where(x > 6.0, -3.5, 0.0)

        with mock.patch.dict(os.environ, {"BNE_EU_ROAD_DETAILS": "on"}), \
                mock.patch.object(euguardrails, "country_at", return_value="DE"):
            emb_rows = euguardrails.extend(frame, [("span_emb", tert_spec, line)], box, embankment_elev, mapped=[], decks=())
        self.assertGreater(len(emb_rows), 5)
        self.assertTrue(all(r[1] > 0.0 for r in emb_rows), "embankment guardrails placed on the drop-off side")

        # 3. Low-speed road at a bridge approach emits outer guardrails near the deck endpoint
        deck = {"n": np.array([[0.0, 40.0, 0.0], [0.0, 90.0, 0.0]], dtype=float), "w": 7.5}
        with mock.patch.dict(os.environ, {"BNE_EU_ROAD_DETAILS": "on"}), \
                mock.patch.object(euguardrails, "country_at", return_value="DE"):
            app_rows = euguardrails.extend(frame, [("span_app", tert_spec, line)], box, flat_elev, mapped=[], decks=[deck])
        self.assertGreater(len(app_rows), 0)
        self.assertTrue(all(r[2] >= 10.0 for r in app_rows), "bridge approach guardrails emitted near deck endpoint")


if __name__ == "__main__":
    unittest.main()
