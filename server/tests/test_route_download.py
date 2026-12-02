"""routeahead.py (pure corridor point/key generation) and earthd.Connection.route_download (the fetch loop
and its progress pushes, superseded by a newer route())."""
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import earthd  # noqa: E402
import routeahead  # noqa: E402


class ArcLengthPointsTest(unittest.TestCase):
    def test_spacing_and_order(self):
        # a straight 2 km line north: points every ROUTE_SAMPLE_M, nearest first
        pts = routeahead.arc_length_points([[36.0, -115.0], [36.018, -115.0]], max_m=2000.0, step_m=250.0)
        self.assertEqual(pts[0], (36.0, -115.0))
        lats = [p[0] for p in pts]
        self.assertEqual(lats, sorted(lats))
        self.assertGreater(len(pts), 5)

    def test_capped_at_max_m(self):
        pts = routeahead.arc_length_points([[36.0, -115.0], [36.1, -115.0]], max_m=1000.0, step_m=250.0)
        lat_m = (pts[-1][0] - 36.0) * 111320.0
        self.assertLessEqual(lat_m, 1000.0 + 1.0)

    def test_short_route(self):
        self.assertEqual(routeahead.arc_length_points([[1.0, 2.0]], 5000.0), [(1.0, 2.0)])
        self.assertEqual(routeahead.arc_length_points([], 5000.0), [])


class FakeDem:
    def __init__(self, cached=()):
        self.cached = set(cached)
        self.fetched = []

    def keys_around(self, lat, lon, radius, zoom):
        return [(zoom, round(lat, 3), round(lon, 3))]

    def has(self, *k):
        return k in self.cached

    def prefetch(self, keys):
        got = 0
        for k in keys:
            if k not in self.cached:
                self.cached.add(k)
                self.fetched.append(k)
                got += 1
        return got, False


class FakeMapdata:
    def __init__(self):
        self.cached = set()
        self.fetched = []

    def has(self, key, layer):
        return (key, layer) in self.cached

    def cell(self, key, layers, kind):
        for layer in layers:
            self.cached.add((key, layer))
            self.fetched.append((key, layer))


class NeedAndDoneCountTest(unittest.TestCase):
    def test_need_dedupes_and_done_count_is_cheap(self):
        dem, mapdata = FakeDem(), FakeMapdata()
        pts = [(36.0, -115.0), (36.001, -115.0)]       # close enough to share DEM keys
        dem_keys, cell_layer_pairs = routeahead.need(dem, mapdata, pts, reach_m=300.0, zoom=15, layers=("roads",))
        self.assertTrue(dem_keys)
        self.assertTrue(cell_layer_pairs)
        self.assertEqual(routeahead.done_count(dem, mapdata, dem_keys, cell_layer_pairs), 0)
        dem.cached.add(dem_keys[0])
        self.assertEqual(routeahead.done_count(dem, mapdata, dem_keys, cell_layer_pairs), 1)

    def test_no_layers_means_no_cells(self):
        dem, mapdata = FakeDem(), FakeMapdata()
        _, cell_layer_pairs = routeahead.need(dem, mapdata, [(36.0, -115.0)], 300.0, 15, layers=())
        self.assertEqual(cell_layer_pairs, [])


class FakeImagery:
    """route_keys: one key per ~500 m of route; fetch_key: a deferred answer first for the keys in `defer`."""
    def __init__(self, cached=(), defer=()):
        self.cached, self.defer, self.fetched, self.asked = set(cached), set(defer), [], []

    def route_keys(self, lat, lon, radius, texel_m):
        self.texel = texel_m
        return list(dict.fromkeys(("src", 17, round(float(a) * 200), round(float(o) * 200)) for a, o in zip(lat, lon)))

    def key_done(self, key):
        return key in self.cached

    def fetch_key(self, key):
        self.asked.append(key)
        if key in self.cached:
            return False
        if key in self.defer:
            self.defer.discard(key)
            raise earthd.imagerymod.ImageryError("busy", deferred=True)
        self.cached.add(key)
        self.fetched.append(key)
        return True


def connection(dem=None, mapdata=None, buildings=True, aid=1, dl_version=1, imagery=None):
    sent = []
    s = types.SimpleNamespace(dem=dem, mapdata=mapdata, buildings=buildings, imagery=imagery,
                              layout=types.SimpleNamespace(block=1024),
                              anchors={aid: types.SimpleNamespace(hm_zoom=15)},
                              route_pool=types.SimpleNamespace(submit=lambda fn: fn()))
    c = types.SimpleNamespace(s=s, active=aid, route_dl_version=dl_version,
                              loop=types.SimpleNamespace(call_soon_threadsafe=lambda fn, *a: fn(*a)),
                              send=lambda msg: sent.append(msg))
    return c, sent


ROUTE = [[36.0, -115.0], [36.02, -115.0]]       # ~2.2 km north


class RouteDownloadTest(unittest.TestCase):
    def test_the_ground_photo_along_the_route_too(self):
        """The corridor's high-resolution photo tiles are fetched after the heights and map cells, counted in the bar;
        a deferred one asked again; cached ones skipped (GitHub #755: a pre-cached drive still stopped to download)."""
        img = FakeImagery()
        keys = img.route_keys(*zip(*routeahead.arc_length_points(ROUTE, earthd.ROUTE_AHEAD_MAX_M)), 0, 1)
        img.cached.add(keys[0])
        img.defer.add(keys[1])
        dem, mapdata = FakeDem(), FakeMapdata()
        c, sent = connection(dem, mapdata, imagery=img)
        earthd.Connection.route_download(c, 1, ROUTE)
        self.assertEqual(sorted(img.fetched), sorted(keys[1:]), "every uncached key, the deferred one too")
        self.assertEqual(img.asked.count(keys[1]), 2)
        self.assertNotIn(keys[0], img.fetched)
        self.assertEqual(sent[-1]["done"], sent[-1]["total"])
        c0, sent0 = connection(FakeDem(), FakeMapdata())
        earthd.Connection.route_download(c0, 1, ROUTE)
        self.assertEqual(sent[-1]["total"], sent0[-1]["total"] + len(keys), "the photo tiles in the bar's total")
        self.assertAlmostEqual(img.texel, 1024 * earthd.heightmap.SQUARE / earthd.BASE_RENDER_PX)

    def test_too_short_route_sends_inactive_empty(self):
        c, sent = connection(FakeDem(), FakeMapdata())
        earthd.Connection.route_download(c, 1, [[36.0, -115.0]])
        self.assertEqual(sent, [{"type": "route_download", "total": 0, "done": 0, "active": False}])

    def test_fetches_and_reports_completion(self):
        c, sent = connection(FakeDem(), FakeMapdata())
        earthd.Connection.route_download(c, 1, ROUTE)
        self.assertTrue(sent)
        self.assertFalse(sent[-1]["active"])
        self.assertEqual(sent[-1]["done"], sent[-1]["total"])
        self.assertGreater(sent[-1]["total"], 0)

    def test_already_cached_route_is_instantly_complete(self):
        dem, mapdata = FakeDem(), FakeMapdata()
        # a dry run first, to know every key this route needs, then mark them all cached
        c, _ = connection(dem, mapdata)
        pts = routeahead.arc_length_points(ROUTE, earthd.ROUTE_AHEAD_MAX_M)
        reach = 1024 * 2.0 / 2 + earthd.AHEAD_MARGIN_M
        dem_keys, cell_layer_pairs = routeahead.need(dem, mapdata, pts, reach, 15, earthd.AHEAD_LAYERS)
        dem.cached.update(dem_keys)
        mapdata.cached.update(cell_layer_pairs)
        c, sent = connection(dem, mapdata)
        earthd.Connection.route_download(c, 1, ROUTE)
        self.assertEqual(len(sent), 1)          # one push: already done == total from the start
        self.assertEqual(sent[0]["done"], sent[0]["total"])
        self.assertFalse(sent[0]["active"])
        self.assertEqual(dem.fetched, [])
        self.assertEqual(mapdata.fetched, [])

    def test_modes(self):
        # the GPS setting "Download along route": off sends the empty bar; the whole route reaches past ROUTE_AHEAD_MAX_M
        c, sent = connection(FakeDem(), FakeMapdata())
        earthd.Connection.route_download(c, 1, ROUTE, "off")
        self.assertEqual(sent, [{"type": "route_download", "total": 0, "done": 0, "active": False}])
        long_route = [[36.0, -115.0], [36.3, -115.0]]          # ~33 km north
        totals = {}
        for mode in ("ahead", "route"):
            c, sent = connection(FakeDem(), FakeMapdata())
            earthd.Connection.route_download(c, 1, long_route, mode)
            totals[mode] = sent[-1]["total"]
        self.assertGreater(totals["route"], totals["ahead"])

    def test_superseded_job_stops_early(self):
        conn_box = {}

        class StoppingDem(FakeDem):
            def prefetch(self, keys):
                conn_box["c"].route_dl_version = 2       # a new route() arrives mid-corridor
                return super().prefetch(keys)
        dem, mapdata = StoppingDem(), FakeMapdata()
        c, sent = connection(dem, mapdata, dl_version=1)
        conn_box["c"] = c
        earthd.Connection.route_download(c, 1, ROUTE)
        # the version bump during the first DEM fetch must stop the job before any map cell is fetched
        self.assertLessEqual(len(dem.fetched), 1)
        self.assertEqual(mapdata.fetched, [])
        self.assertTrue(sent)
        self.assertNotEqual(sent[-1].get("done"), sent[-1].get("total"))

    def test_no_buildings_roads_only(self):
        mapdata = FakeMapdata()
        c, sent = connection(FakeDem(), mapdata, buildings=False)
        earthd.Connection.route_download(c, 1, ROUTE)
        self.assertTrue(mapdata.fetched)
        for key, layer in mapdata.fetched:
            self.assertEqual(layer, "roads")


class SlidingWindowAndRouteInjectionTest(unittest.TestCase):
    def test_window_slices_500m_nearest_first_and_from_routeS(self):
        long_route = [[36.0, -115.0], [36.09, -115.0]]  # ~10 km north
        slices0 = routeahead.window_slices(long_route, start_s=0.0, window_m=4000.0, slice_m=500.0)
        self.assertEqual(len(slices0), 8)  # 4000 / 500 = 8 slices
        self.assertAlmostEqual(slices0[0][0], 0.0)
        self.assertAlmostEqual(slices0[-1][1], 4000.0)
        lats0 = [p[0] for _s0, _s1, pts in slices0 for p in pts]
        self.assertEqual(lats0, sorted(lats0))

        slices_mid = routeahead.window_slices(long_route, start_s=2000.0, window_m=4000.0, slice_m=500.0)
        self.assertEqual(len(slices_mid), 8)
        self.assertAlmostEqual(slices_mid[0][0], 2000.0)
        self.assertGreater(slices_mid[0][2][0][0], slices0[0][2][0][0])

        slices_end = routeahead.window_slices(long_route, start_s=50000.0, window_m=4000.0, slice_m=500.0)
        self.assertEqual(slices_end, [])

    def test_slice_interleaved_runs_plan_and_geo_before_later_imagery(self):
        events = []

        class SpyDem(FakeDem):
            def prefetch(self, keys):
                events.append(("dem", keys[0]))
                return super().prefetch(keys)

        class SpyMapdata(FakeMapdata):
            def cell(self, key, layers, kind):
                events.append(("cell", key))
                return super().cell(key, layers, kind)

        class SpyImagery(FakeImagery):
            def fetch_key(self, key):
                events.append(("img", key))
                return super().fetch_key(key)

        dem, mapdata, img = SpyDem(), SpyMapdata(), SpyImagery()
        c, sent = connection(dem, mapdata, imagery=img)
        c.s.grading = True
        c.s.geo_tiles = True
        c.s.road_pool = object()
        c.s.plan_prebuilt = lambda z, x, y: False
        c.s.prebuild_plan = lambda z, x, y, tier=None: (events.append(("plan", (z, x, y), tier)), True)[1]
        c.s.geo_prebuilt = lambda gx, gy, fast_lane=False: None
        c.s.prebuild_geo = lambda gx, gy, fast_lane=False, tier=None: (events.append(("geo", (gx, gy), fast_lane, tier)), "k")[1]

        two_slice_route = [[36.0, -115.0], [36.008, -115.0]]  # ~890 m -> 2 x 500 m slices
        with unittest.mock.patch.object(routeahead, "bridge_highway_geotiles", side_effect=[[(100, 200)], [(100, 201)]]):
            earthd.Connection.route_download(c, 1, two_slice_route)

        kinds = [e[0] for e in events]
        # Slice 0's plan and geo must finish BEFORE slice 1's imagery (or even slice 0's imagery!)
        first_plan = kinds.index("plan")
        first_geo = kinds.index("geo")
        first_img = kinds.index("img")
        last_img = len(kinds) - 1 - kinds[::-1].index("img")
        self.assertLess(first_plan, first_img)
        self.assertLess(first_geo, first_img)
        self.assertLess(first_plan, last_img)
        plan_events = [e for e in events if e[0] == "plan"]
        geo_events = [e for e in events if e[0] == "geo"]
        self.assertEqual(earthd.ROUTE_PREBUILD_TIER, 2, "route prebuilds stay below the live geotiles' tier")
        self.assertTrue(all(e[2] == earthd.ROUTE_PREBUILD_TIER for e in plan_events))
        self.assertTrue(all(e[2] is True and e[3] == earthd.ROUTE_PREBUILD_TIER for e in geo_events))
        self.assertEqual(sent[-1]["done"], sent[-1]["total"])
        self.assertFalse(sent[-1]["active"])

    def test_route_sync_and_pose_routeS_advance_sliding_window(self):
        c, sent = connection(FakeDem(), FakeMapdata())
        c.route_points = []
        c.route_dest = None
        c.route_s = 0.0
        c.route_mode = "ahead"
        c.route_dl_s = None
        c._route_dl_busy = False
        c._route_xy = None
        c.route_download = lambda *a, **kw: earthd.Connection.route_download(c, *a, **kw)
        long_route = [[36.0, -115.0], [36.09, -115.0]]  # ~10 km north
        earthd.Connection.route_sync(c, {"type": "route_sync", "points": long_route, "routeS": 1000.0})
        self.assertEqual(c.route_s, 1000.0)
        self.assertEqual(c.route_dl_s, 1000.0)
        self.assertEqual(len(c.route_points), 2)
        self.assertTrue(sent)

        # Advancing pose.routeS via Connection.on_pose by >= 500 m advances the sliding window
        dl_calls = []
        c.route_download = lambda ver, pts, mode="ahead", start_s=None: dl_calls.append((ver, mode, start_s))
        c.slots_gone = lambda *a: None
        c.held = set()
        c.s.claim_sessions = lambda *a: None
        c.weather = types.SimpleNamespace(on_pose=lambda *a: None)
        c.s.surface = None
        c.active = 1
        c.s.anchors = {1: types.SimpleNamespace(id=1, frame=types.SimpleNamespace(enu_to_geodetic=lambda *a: (36.0, -115.0, 0.0)))}
        c.intent_aid = 1
        c.intent = types.SimpleNamespace(feed=lambda *a: None, value=lambda: (0.0, 0.0))
        c.s.boost_on = False
        c.hold_boost = lambda *a: None
        c.catch_up = lambda *a: None
        c.s.horizon = False
        c.gravity = types.SimpleNamespace(on_pose=lambda *a: None)
        c.ground_ahead = lambda *a: None
        c.deck_spans = lambda *a: None
        c.s.sea = None
        c.reach_tree = lambda *a: None
        c.pending_block = None
        c.block = None
        c.teleport_pending = False
        c.maybe_prefetch = lambda: None
        c.send_ready_set = lambda: None
        c.route_xy = lambda *a: None
        c.s.warm_roads = lambda *a, **kw: None
        c.s.warm_imagery = lambda *a, **kw: None
        c.s.download_ahead = lambda *a, **kw: None
        c.s.bake_sync = lambda *a, **kw: None
        c.base_refresh = lambda *a: None
        c.pads_refresh = lambda *a: None
        c.roads_refresh = lambda *a: None
        c.prov_refresh = lambda *a: None
        c.s.mapdata = None
        c.s.road_pool = None
        c.terrain_wait = 0
        c.s.veg = None
        c.turbine_geo = False
        c.s.buildings = False
        c.s.traffic = False
        c.traffic_on = False
        c.send_progress = lambda *a: None
        c.refresh_status = lambda: None
        c.credits = types.SimpleNamespace(poke=lambda *a: None)
        c.camera_away = lambda *a: None
        c.update_far = lambda **kw: None
        c.pvs_tick = lambda: None
        c.far_lazy_tick = lambda: None
        c.eye = 0.0

        earthd.Connection.on_pose(c, {"anchorId": 1, "x": 0.0, "y": 0.0, "z": 0.0, "vx": 0.0, "vy": 0.0,
                                      "routeS": 1200.0})
        self.assertEqual(dl_calls, [])  # < 500 m delta: no re-trigger
        earthd.Connection.on_pose(c, {"anchorId": 1, "x": 0.0, "y": 0.0, "z": 0.0, "vx": 0.0, "vy": 0.0,
                                      "routeS": 1600.0})
        self.assertEqual(len(dl_calls), 1)
        self.assertEqual(dl_calls[0][2], 1600.0)

    def test_bridge_highway_geotiles_detects_bridges_and_highways(self):
        import numpy as np
        import geotiles
        import mapcells

        pts = [(36.0, -115.0), (36.002, -115.0)]
        cell_key = mapcells.CellKey(14, 0, 0)
        arrays = {
            "ids": np.array(["hw1", "br1", "res1"], dtype=object),
            "attr.class": np.array(["motorway", "residential", "residential"], dtype=object),
            "attr.subtype": np.array(["road", "road", "road"], dtype=object),
            "rule.flags.feature": np.array([1], dtype=np.int64),
            "rule.flags.value": np.array(["is_bridge"], dtype=object),
            "part_off": np.array([0, 1, 2, 3], dtype=np.int64),
            "ring_off": np.array([0, 1, 2, 3], dtype=np.int64),
            "coord_off": np.array([0, 2, 4, 6], dtype=np.int64),
            "lonlat": np.array([
                [-115.0, 36.0], [-115.0, 36.001],
                [-115.001, 36.002], [-115.001, 36.0025],
                [-115.0, 36.0], [-115.0, 36.001],
            ], dtype=np.float64),
        }

        class _ArrMd:
            def has(self, k, layer):
                return layer == "roads"

            def layer_arrays(self, k, layer, kind="prefetch"):
                return arrays, True

        got = routeahead.bridge_highway_geotiles(_ArrMd(), pts, [cell_key])
        self.assertIn(geotiles.tile_of(36.0, -115.0), got)
        self.assertIn(geotiles.tile_of(36.002, -115.001), got)

    def test_route_xy_injection_across_corridor_subsystems(self):
        import numpy as np
        import deckspans
        import geodesy
        import geotiles
        import reach
        import roads

        frame = geodesy.EnuFrame(47.855, 11.405)
        # 90-degree curve: north 400 m, then east 2500 m (car heading north (0, 55))
        curve = np.array([[0.0, 0.0], [0.0, 400.0], [2500.0, 400.0]], dtype=np.float64)

        # 1. roads.geo_wanted follows curve east instead of north tangent
        gw_curve = roads.geo_wanted(frame, 0.0, 0.0, 0.0, 55.0, tree=None, route_xy=curve)
        east_tile = geotiles.tile_of(*frame.enu_to_geodetic(1800.0, 400.0, 0.0)[:2])
        north_tangent_tile = geotiles.tile_of(*frame.enu_to_geodetic(0.0, 1800.0, 0.0)[:2])
        self.assertIn(east_tile, gw_curve)
        self.assertNotIn(north_tangent_tile, gw_curve)

        # 2. navgraph_center follows curve up to min(1200 m, v*15s)
        cx, cy = earthd.navgraph_center(0.0, 0.0, 0.0, 60.0, route_xy=curve)
        # v=60 -> min(1200, 900)=900 m along curve = (500, 400)
        self.assertAlmostEqual(cx, 500.0, delta=5.0)
        self.assertAlmostEqual(cy, 400.0, delta=5.0)
        cx_cap, cy_cap = earthd.navgraph_center(0.0, 0.0, 0.0, 100.0, route_xy=curve)
        # v=100 -> min(1200, 1500)=1200 m along curve = (800, 400)
        self.assertAlmostEqual(cx_cap, 800.0, delta=5.0)
        self.assertAlmostEqual(cy_cap, 400.0, delta=5.0)

        # 3. deckspans.Spans.keys_near prioritizes curved route cells
        sp = deckspans.Spans(None)
        r_keys = sp.keys_near(frame, 0.0, 0.0, 2000.0, route_xy=curve)
        self.assertGreater(len(r_keys), 0)

        # 4. reach.Reach.cells_wanted prioritizes curved route cells when fast
        r_inst = reach.Reach.__new__(reach.Reach)
        r_inst.frame = frame
        c_keys, _ = r_inst.cells_wanted(0.0, 0.0, 0.0, 55.0, route_xy=curve)
        self.assertGreater(len(c_keys), 0)


if __name__ == "__main__":
    unittest.main()
