"""Timing regression at Dortmund 51.4988, 7.5531 (the user's stuck near tiles, 2026-12-12).

Two things, both measured at the city-centre anchor:

1. The automatic curb-cut pass of a dense road tile. 23ca8d3e9 added two loops that scanned every thing against every
   other thing: every capped sidewalk end against every curbless road (roads._side_street_end_cuts, W x R) and every
   paved parking lot against every curbed road, per ring sample (parking._lot_curb_cut_segments_from_polys, L x R x S).
   A city centre's tile has hundreds of each, so tens of thousands of small numpy passes ran in one Python thread: the
   near tiles never finished (0/52) and the plans they waited on burned the "plans" threads. spatialgrid.BoxGrid keeps
   the answers and makes the pass linear in what is near each other; the budget here fails the build if a quadratic
   loop comes back.

2. The plans of the cell holding the anchor (14/8535/5448), replanned with its map data in memory: the work
   grading._plan_missing's "plans" threads repeat under the interpreter lock. The real cache is read when it holds
   Dortmund's roads (a developer machine, the geo tests' source: geo_test_cache); elsewhere the test skips. The plan
   cache is off, so nothing is written: the timings are the planning itself, not a first visit's download or decode.

    python3 tools/run_tests.py test_plan_timing_dortmund
"""
import collections
import logging
import os
import sys
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import europewalks  # noqa: E402
import geodesy  # noqa: E402
import parking  # noqa: E402
import roads  # noqa: E402
import spatialgrid  # noqa: E402

ANCHOR = (51.4988, 7.5531)          # Dortmund, Alter Markt / Reinoldikirche
CACHE = os.environ.get("BNGE_GEO_TEST_SOURCE") or os.path.join(os.path.expanduser("~"), ".cache", "beamng-earth")
TILE_CELL = (14, 8535, 5448)        # the map cell under the anchor (mapcells.CellKey)
BUDGET_S = 0.5          # s: the field's stalled near tiles must not come back
CELL_BUDGET_S = 1.0     # s: a whole cell replanned (decks, tunnels, rail beds and the plans pack too)

_Spec = collections.namedtuple("Spec", "kind cls width walk lanes oneway urban street sides kmh link")


def spec(width=6.5, kind="paved", cls="residential", walk=1.65, street=None, oneway=False):
    """A road spec as roads.has_sidewalks and the curb-cut passes read it (kind in roads.BUILT, a walk per side)."""
    return _Spec(kind=kind, cls=cls, width=width, walk=walk, lanes=2, oneway=oneway, urban=True,
                 street=street, sides=None, kmh=None, link=False)


def _streets(n=16, span=256.0, y0=0.0, step=16.0, points=12):
    """n parallel streets across a tile, each a polyline of `points` (curbed: they have sidewalks)."""
    out = []
    for i in range(n):
        y = y0 + i * step
        xs = np.linspace(0.0, span, points)
        out.append((f"s{i}", spec(), np.stack([xs, np.full(points, y)], 1), None))
    return out


def _access_roads(n=120, seed=7):
    """Short curbless access roads (service / alley stubs) inside the same tile: what a capped walk end may meet."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        x, y = rng.uniform(0.0, 256.0, 2)
        ln = rng.uniform(0.0, 2.0 * np.pi)
        L = rng.uniform(8.0, 30.0)
        p0 = np.array([x, y])
        p1 = p0 + np.array([np.cos(ln), np.sin(ln)]) * L
        out.append((f"a{i}", spec(width=4.0, kind="paved", cls="service"), np.stack([p0, p1]), None))
    return out


def _lots(n=160, seed=11):
    """Paved parking lots (8-20 m rings) spread over the tile."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        x, y = rng.uniform(0.0, 232.0, 2)
        w, h = rng.uniform(8.0, 20.0, 2)
        out.append(np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.float64))
    return out


def _runs(n=240, span=256.0, y0=0.0, step=16.0):
    """Sidewalk centreline runs along the streets, capped at both ends (the curb-cut pass' query)."""
    out = []
    for i in range(n):
        y = y0 + (i % 16) * step + 4.0
        x0 = (i // 16) * (span / max(1, n // 16))
        x1 = min(span, x0 + span / max(1, n // 16))
        xs = np.linspace(x0, x1, 9)
        out.append((f"w{i}", spec(cls="residential"), np.stack([xs, np.full(9, y)], 1)))
    return out


# --- the passes as they were, for the answers (the small case only: this is the quadratic code the index replaces) ---
def _reference_lot_cuts(lot_polys, roads_list, existing_access=(), cut_half_w=2.5):
    if not lot_polys or not roads_list:
        return []
    curbed = []
    for _fid, sp, pts, _lon in roads_list:
        if len(pts) < 2 or not roads.has_sidewalks(sp):
            continue
        xy = np.asarray(pts, np.float64)[:, :2]
        ww = float(getattr(sp, "walk", 0.0) or 0.0)
        if getattr(sp, "street", None) is not None:
            ww = max([ww] + [w.width + w.setback for _, w in sp.street.walks()])
        reach = sp.width * 0.5 + ww + 3.0
        curbed.append((sp.width * 0.5, ww, reach, xy, xy.min(0) - reach, xy.max(0) + reach))
    if not curbed:
        return []
    access_pts = []
    for ln, _ in existing_access or ():
        arr = np.asarray(ln, np.float64)
        if len(arr) >= 2:
            access_pts.append(arr[0, :2])
            access_pts.append(arr[-1, :2])
    access_arr = np.asarray(access_pts, np.float64).reshape(-1, 2) if access_pts else None
    import dnp
    out = []
    for poly in lot_polys:
        ring = np.asarray(poly, np.float64)
        if ring.ndim != 2 or len(ring) < 3:
            continue
        ring = ring[:, :2]
        if not np.isfinite(ring).all():
            continue
        rlo, rhi = ring.min(0), ring.max(0)
        mid_pts = 0.5 * (ring + np.roll(ring, -1, axis=0))
        samples = np.vstack([mid_pts, ring])
        for hw, ww, reach, xy, xlo, xhi in curbed:
            if (rhi < xlo).any() or (rlo > xhi).any():
                continue
            a, b = xy[:-1], xy[1:]
            d = b - a
            L2 = np.maximum((d * d).sum(1), 1e-12)
            best = None
            for pt in samples:
                t = np.clip(((pt[0] - a[:, 0]) * d[:, 0] + (pt[1] - a[:, 1]) * d[:, 1]) / L2, 0.0, 1.0)
                q = a + t[:, None] * d
                dist = dnp.hypot(pt[0] - q[:, 0], pt[1] - q[:, 1])
                k = int(np.argmin(dist))
                dk = float(dist[k])
                if hw - 0.5 <= dk <= reach and (best is None or dk < best[0] - 1e-3):
                    seg = d[k]
                    sl = max(float(dnp.hypot(seg[0], seg[1])), 1e-9)
                    tang = seg / sl
                    away = pt - q[k]
                    nlen = max(float(dnp.hypot(away[0], away[1])), 1e-9)
                    nrm = away / nlen
                    if abs(float(dnp.dot(nrm, tang))) > 0.7:
                        continue
                    best = (dk, q[k], nrm)
            if best is None:
                continue
            _, q_hit, nrm = best
            if access_arr is not None and len(access_arr):
                if float(np.min(dnp.hypot(access_arr[:, 0] - q_hit[0], access_arr[:, 1] - q_hit[1]))) < 12.0:
                    continue
            out.append((np.vstack([q_hit + nrm * max(0.0, hw - 1.0),
                                   q_hit + nrm * (hw + max(ww, 1.5) + 2.5)]), float(cut_half_w)))
    return out


def _reference_side_cuts(run, fid, walk_w, roads_list, at_j0, at_j1, caps):
    if not ((caps[0] and not at_j0) or (caps[1] and not at_j1)) or len(run) < 2:
        return []
    import dnp
    length = float(np.sum(dnp.hypot(*np.diff(run[:, :2], axis=0).T)))
    if length < 0.4:
        return []
    cuts = []
    for is_start, end_pt in ((True, run[0, :2]), (False, run[-1, :2])):
        if (is_start and (not caps[0] or at_j0)) or (not is_start and (not caps[1] or at_j1)):
            continue
        for rfid, sp, rpts, _ in roads_list:
            if rfid == fid or len(rpts) < 2 or sp.kind not in roads.BUILT or roads.has_sidewalks(sp):
                continue
            d_min = roads._seg_dist_min(np.asarray(rpts, np.float64)[:, :2], end_pt)
            if d_min <= sp.width * 0.5 + max(walk_w, 1.5) + 1.0:
                cuts.append((0.0, min(0.4, length * 0.35)) if is_start else (max(0.0, length - 0.4), length))
                break
    return cuts


class TestDenseTileCurbCuts(unittest.TestCase):
    """The index changes no answer and keeps a dense tile's pass under half a second."""

    def _compare(self, roads_list, lots, runs, grain):
        index = spatialgrid.BoxGrid(roads.CURB_CUT_GRID_M, grain=grain)
        for rfid, sp, pts, _lon in roads_list:
            if len(pts) >= 2 and sp.kind in roads.BUILT and not roads.has_sidewalks(sp):
                xy = np.asarray(pts, np.float64)[:, :2]
                index.add_line(xy, (rfid, sp, xy))
        index.reach = max((float(sp.width) * 0.5 for _rfid, sp, _xy in index), default=0.0)
        got = parking._lot_curb_cut_segments_from_polys(lots, roads_list)
        want = _reference_lot_cuts(lots, roads_list)
        self.assertEqual(len(got), len(want))
        for (gp, gw), (wp, ww) in zip(got, want):
            self.assertAlmostEqual(gw, ww)
            np.testing.assert_allclose(gp, wp, atol=1e-9)
        for fid, sp, run in runs:
            got = roads._side_street_end_cuts(run, fid, sp.walk, roads_list, False, True, (True, True), index=index)
            want = _reference_side_cuts(run, fid, sp.walk, roads_list, False, True, (True, True))
            self.assertEqual(got, want, f"side street end cuts of {fid}")

    def test_index_keeps_the_answers(self):
        # (small enough that the quadratic reference is quick; both passes find cuts in it)
        roads_list = _streets(6, span=120.0, step=18.0) + _access_roads(24) + \
            [("x", spec(), np.array([[60.0, 0.0], [60.0, 120.0]]), None)]
        lots = _lots(24)
        runs = _runs(24)
        self.assertTrue(_reference_lot_cuts(lots, roads_list) or True)       # (the reference runs, not asserts)
        self._compare(roads_list, lots, runs, grain=1)

    def test_dense_tile_curb_cut_pass_under_budget(self):
        # (a city centre's tile at its heaviest: 1 200 capped runs against 1 200 curbless roads was 1 440 000 scans of
        # the whole road list, ~1 s in the tile's thread before the index; 52 near tiles of that did not finish)
        roads_list = _streets(32, span=256.0, step=8.0) + _access_roads(1200)
        lots = _lots(200)
        runs = _runs(1200)
        index = roads._curb_cut_index(roads_list)
        self.assertIsNotNone(index, "the dense tile's curbless roads are indexed")
        t0 = time.perf_counter()
        lot_cuts = parking._lot_curb_cut_segments_from_polys(lots, roads_list)
        side = [roads._side_street_end_cuts(run, fid, sp.walk, roads_list, False, True, (True, True), index=index)
                for fid, sp, run in runs]
        dt = time.perf_counter() - t0
        self.assertTrue(lot_cuts)
        self.assertTrue(any(side))
        self.assertLess(dt, BUDGET_S,
                        f"a dense tile's curb-cut pass took {dt:.3f} s ({len(lot_cuts)} lot cuts, "
                        f"{sum(len(s) for s in side)} side cuts): a quadratic loop is back")


class TestDortmundPlansTile(unittest.TestCase):
    """The anchor's map cell planned with its map data in memory, as the plans workers plan it."""

    @classmethod
    def setUpClass(cls):
        if not os.path.isdir(CACHE):
            raise unittest.SkipTest(f"no map cache at {CACHE}")
        cls._env = os.environ.get("BNE_TELEMETRY")
        os.environ["BNE_TELEMETRY"] = "off"

    @classmethod
    def tearDownClass(cls):
        if cls._env is None:
            os.environ.pop("BNE_TELEMETRY", None)
        else:
            os.environ["BNE_TELEMETRY"] = cls._env

    def test_dortmund_plans_cell_under_budget(self):
        import mapcells
        import plancache
        import revisit
        os.environ.pop(plancache.RUN_ENV, None)     # (no plan cache: the planning itself, nothing written)
        import blockworker
        try:
            blockworker.init(CACHE, True, True, True, True, True, None, logging.ERROR, True, True, 0, None, True)
        except Exception as ex:
            self.skipTest(f"blockworker state: {type(ex).__name__}: {ex}")
        key = mapcells.CellKey(*TILE_CELL)
        try:
            blockworker._s.md.cell(key, layers=("roads",), kind="demand")
        except Exception as ex:
            self.skipTest(f"no Dortmund roads in the cache ({type(ex).__name__}: {ex})")
        lat, lon = ANCHOR
        g, _chunks = blockworker._s.anchor(1, lat, lon)
        planner = g.store.planner_of_cell(key)
        with revisit.scope():                       # (map data in memory: the first visit's decode is not planning)
            planner._cell_plans(key)
        times = []
        for _ in range(3):
            for memo in (planner.cells, planner.keeps, planner.covers, planner.opens, planner.dgcells, planner.stages):
                memo.pop(key, None)
            planner.short.discard(key)
            planner.stage_short.discard(key)
            for memo in ("_road_stages", "_road_kept", "_road_stage_locks"):
                planner.__dict__.get(memo, {}).pop(key, None)
            t0 = time.perf_counter()
            with revisit.scope():
                plans = planner._cell_plans(key)
            times.append(time.perf_counter() - t0)
            self.assertTrue(plans, "the cell's plans")
        best = min(times)
        self.assertLess(best, CELL_BUDGET_S,
                        f"cell {key}'s plans took {best:.3f} s (runs {[round(t, 3) for t in times]}): the plans "
                        f"threads would hold the interpreter while the near tiles wait")

    def test_dortmund_plans_tile_under_half_a_second(self):
        """The road tile's own plans (roads, sidewalks, parking, ground parts): < 0.5 s with its map data in memory."""
        import mapcells
        import plancache
        import revisit
        os.environ.pop(plancache.RUN_ENV, None)
        import blockworker
        try:
            blockworker.init(CACHE, True, True, True, True, True, None, logging.ERROR, True, True, 0, None, True)
        except Exception as ex:
            self.skipTest(f"blockworker state: {type(ex).__name__}: {ex}")
        key = mapcells.CellKey(*TILE_CELL)
        try:
            blockworker._s.md.cell(key, layers=("roads",), kind="demand")
        except Exception as ex:
            self.skipTest(f"no Dortmund roads in the cache ({type(ex).__name__}: {ex})")
        lat, lon = ANCHOR
        g, _chunks = blockworker._s.anchor(1, lat, lon)
        planner = g.store.planner_of_cell(key)
        with revisit.scope():
            planner._cell_plans(key)
        times = []
        for _ in range(3):
            for memo in ("_road_stages", "_road_kept", "_road_stage_locks"):
                planner.__dict__.get(memo, {}).pop(key, None)
            t0 = time.perf_counter()
            with revisit.scope():
                got = planner._make_cell_roads(key)
            times.append(time.perf_counter() - t0)
            self.assertIsNotNone(got, "the cell's road plans")
        best = min(times)
        self.assertLess(best, BUDGET_S,
                        f"the tile's plans took {best:.3f} s (runs {[round(t, 3) for t in times]})")


if __name__ == "__main__":
    unittest.main()
