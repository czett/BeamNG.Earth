"""Unit tests for Phase E2: German Bridge Railings/Abutments/Piers & Tunnel Portals/Lighting."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("BNE_REGIONAL_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"))

import numpy as np

import borderfixtures
import deckspans
import roads as roadsmod
from de_street_enhancer import bridges_tunnels_de, hooks, placement, texture_atlas


def setUpModule():
    borderfixtures.require()


class _FakeFrame:
    """Munich-centered ENU frame inside Germany."""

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
    def __init__(self, *, cls="primary", width=7.5, bridge=False, tunnel=False, oneway=False, tags=None, bridge_name=""):
        self.cls = cls
        self.width = width
        self.bridge = bridge
        self.tunnel = tunnel
        self.oneway = oneway
        self.tags = tags or {}
        self.bridge_name = bridge_name


class _FakeMeshBuilder:
    def __init__(self, mats=("mat0", "mat1"), origin=(0.0, 0.0, 0.0)):
        self.mats = list(mats)
        self.ox, self.oy, self.oz = origin
        self.pos = []
        self.norms = []
        self.uvs = []
        self.tris = []
        self.tm = []

    def empty(self):
        return len(self.tris) == 0


class TestPhaseE2BridgesTunnels(unittest.TestCase):
    def setUp(self):
        self.frame = _FakeFrame()
        self.box = (-150.0, -150.0, 150.0, 150.0)

    def test_bridge_railings_abutments_and_piers_planned_and_baked(self):
        pts = np.asarray([[-80.0, 0.0, 8.0], [0.0, 0.0, 10.0], [80.0, 0.0, 8.0]], dtype=np.float64)
        sp = _FakeSpec(cls="secondary", width=8.0, bridge=True, tags={"bridge": "yes"})
        ground = lambda x, y: np.zeros(len(x), dtype=np.float64)

        plan = bridges_tunnels_de.plan_bridges_and_tunnels(
            None, self.frame, self.box, [("br1", sp, pts)], ground=ground
        )
        self.assertTrue(plan.has_any)
        self.assertEqual(len(plan.railings), 2)
        self.assertEqual(plan.railings[0].style, "steel")
        self.assertEqual(len(plan.abutments), 2)
        self.assertGreaterEqual(len(plan.piers), 4)
        for pier in plan.piers:
            self.assertGreater(pier.z_deck - pier.z_ground, 7.0)

        mb = _FakeMeshBuilder()
        bridges_tunnels_de.bake(mb, plan, ground=ground)
        self.assertFalse(mb.empty())
        self.assertGreater(len(mb.tris), 100)

    def test_viaduct_uses_concrete_railings(self):
        pts = np.asarray([[-60.0, 10.0, 12.0], [60.0, 10.0, 12.0]], dtype=np.float64)
        sp = _FakeSpec(cls="motorway", width=11.0, bridge=True, tags={"bridge": "viaduct"})
        plan = bridges_tunnels_de.plan_bridges_and_tunnels(
            None, self.frame, self.box, [("br_viaduct", sp, pts)], ground=lambda x, y: np.zeros(len(x))
        )
        self.assertEqual(len(plan.railings), 2)
        self.assertTrue(all(r.style == "concrete" for r in plan.railings))
        self.assertGreaterEqual(len(plan.piers), 3)
        self.assertTrue(all(p.style == "viaduct" for p in plan.piers))

    def test_tunnel_portals_de327_markers_and_warm_amber_lights(self):
        pts = np.asarray([[-90.0, -20.0, 0.0], [0.0, -20.0, 0.0], [90.0, -20.0, 0.0]], dtype=np.float64)
        sp = _FakeSpec(cls="primary", width=8.0, tunnel=True, tags={"tunnel": "yes", "name": "Engelbergtunnel"})
        plan = bridges_tunnels_de.plan_bridges_and_tunnels(
            None, self.frame, self.box, [("tun1", sp, pts)], ground=lambda x, y: np.zeros(len(x))
        )
        self.assertTrue(plan.has_any)
        self.assertEqual(len(plan.portals), 2)
        self.assertEqual(len(plan.de327_signs), 2)
        self.assertGreaterEqual(len(plan.wall_markers), 10)
        self.assertGreaterEqual(len(plan.tunnel_lights), 8)

        # Warm-amber light descriptors
        descs = bridges_tunnels_de.tunnel_light_descriptors(plan)
        self.assertEqual(len(descs), len(plan.tunnel_lights))
        self.assertEqual(descs[0][6], bridges_tunnels_de.TUNNEL_LIGHT_COLOR)

        # DE:327 sign renders cleanly and atlas entries exist
        entries = bridges_tunnels_de.get_sign_entries(plan)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][0], bridges_tunnels_de.DE327_ATLAS_KEY)
        img = bridges_tunnels_de.render_de327_sign()
        self.assertEqual(img.size, (128, 128))
        # Blue border pixel check
        px = img.getpixel((2, 2))
        self.assertGreater(px[2], px[0] + 50)

    def test_short_underpass_excluded_from_tunnel_portals(self):
        pts = np.asarray([[-8.0, 0.0, 0.0], [8.0, 0.0, 0.0]], dtype=np.float64)
        sp = _FakeSpec(cls="residential", width=6.0, tunnel=True, tags={"tunnel": "yes"})
        plan = bridges_tunnels_de.plan_bridges_and_tunnels(
            None, self.frame, self.box, [("short_up", sp, pts)], ground=lambda x, y: np.zeros(len(x))
        )
        self.assertEqual(len(plan.portals), 0)
        self.assertEqual(len(plan.de327_signs), 0)
        self.assertEqual(len(plan.tunnel_lights), 0)

    def test_deckspans_bridge_metadata_and_roads_write_tile(self):
        xy = np.asarray([[0.0, 0.0], [50.0, 0.0], [100.0, 0.0]], dtype=np.float64)
        meta = deckspans.bridge_metadata(xy, abut_bits=3, bkind=1, joints=[32.0, 64.0])
        self.assertEqual(len(meta["piers"]), 2)
        self.assertEqual(len(meta["abutments"]), 2)
        self.assertEqual(meta["railing_style"], "concrete")

        chunks = [{"m": "x", "w": 8.0, "tl": 1, "p": 1, "tunnel": True, "n": [[0.0, 0.0, 0.0], [80.0, 0.0, 0.0]]}]
        tlights = roadsmod.tunnel_light_descriptors(chunks)
        self.assertGreaterEqual(len(tlights), 3)

        with tempfile.TemporaryDirectory() as tmp:
            vfs_path, _ = roadsmod.write_tile(
                tmp, "/vfs", 1, 0, 0, [],
                de_tunnel_lights=tlights,
                de_bridges=[meta],
            )
            self.assertTrue(vfs_path.endswith("roads_1_0_0.json"))
            with open(os.path.join(tmp, "roads_1_0_0.json"), "r") as fh:
                data = json.load(fh)
            self.assertEqual(len(data["deTunnelLights"]), len(tlights))
            self.assertEqual(len(data["deBridges"]), 1)

    def test_hooks_build_bridges_and_tunnels_and_streets_mesh(self):
        pts_b = np.asarray([[-60.0, 30.0, 6.0], [60.0, 30.0, 6.0]], dtype=np.float64)
        pts_t = np.asarray([[-60.0, -30.0, 0.0], [60.0, -30.0, 0.0]], dtype=np.float64)
        near_roads = [
            ("b1", _FakeSpec(bridge=True, tags={"bridge": "yes"}), pts_b, None),
            ("t1", _FakeSpec(tunnel=True, tags={"tunnel": "yes"}), pts_t, None),
        ]
        res = hooks.build_bridges_and_tunnels(None, self.frame, 0, 0, self.box, near_roads, ground=lambda x, y: np.zeros(len(x)))
        self.assertGreaterEqual(len(res["railings"]), 2)
        self.assertGreaterEqual(len(res["piers"]), 3)
        self.assertEqual(len(res["portals"]), 2)
        self.assertGreaterEqual(len(res["tunnel_lights"]), 5)

        with tempfile.TemporaryDirectory() as tmp:
            face, blob, _yards, _bells = hooks.build_streets_and_yards(
                None, self.frame, 0, 0, self.box, near_roads, {}, [], None, None, None, None, None,
                lambda x, y: np.zeros(len(x)), tmp, "/vfs/de"
            )
            self.assertIsNotNone(face)
            self.assertIsNotNone(blob)
            self.assertGreater(len(blob), 100)


if __name__ == "__main__":
    unittest.main()
