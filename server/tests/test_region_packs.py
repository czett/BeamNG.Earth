"""Unit and timing tests for global PBR micro-detail biomes, RegionPack, and batched rooftop props."""
from pathlib import Path
import struct
import sys
import time
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import buildings  # noqa: E402
import region_packs  # noqa: E402
import roads  # noqa: E402
import rooftop_props  # noqa: E402
import surface  # noqa: E402

BIOME_DIR = ROOT / "mod" / "beamng_earth" / "art" / "beamngEarth" / "biomes"


class RegionPacksTest(unittest.TestCase):
    def test_resolve_region_pack_global_cities(self):
        # Dortmund -> dach
        self.assertEqual(region_packs.resolve_region_pack(51.5136, 7.4653).id, "dach")
        self.assertEqual(region_packs.resolve_region_pack(51.5136, 7.4653, country_code="DE").id, "dach")
        # Ramallah -> levant_mena (with arid_limestone biome and 22 deg rock slope)
        ramallah = region_packs.resolve_region_pack(31.9038, 35.2034)
        self.assertEqual(ramallah.id, "levant_mena")
        self.assertEqual(ramallah.biome, "arid_limestone")
        self.assertEqual(ramallah.rock_slope_deg, 22.0)
        # Sofia -> balkan_med
        sofia = region_packs.resolve_region_pack(42.6977, 23.3219)
        self.assertEqual(sofia.id, "balkan_med")
        self.assertEqual(sofia.biome, "mediterranean_balkan")
        # New York -> north_america
        ny = region_packs.resolve_region_pack(40.7128, -74.0060)
        self.assertEqual(ny.id, "north_america")
        self.assertTrue(ny.road_double_yellow_centerline)
        self.assertEqual(ny.road_centerline_color, "#E5A910")
        # Tokyo -> east_asia
        tokyo = region_packs.resolve_region_pack(35.6762, 139.6503)
        self.assertEqual(tokyo.id, "east_asia")
        self.assertTrue(tokyo.narrow_urban_sidelines)
        # Mid-ocean -> global_default
        self.assertEqual(region_packs.resolve_region_pack(-25.0, -140.0).id, "global_default")

    def test_surface_slope_threshold_per_biome(self):
        self.assertEqual(surface.biome_rock_slope_deg(31.9038, 35.2034), 22.0)
        self.assertEqual(surface.biome_rock_slope_deg(42.6977, 23.3219), 26.0)
        self.assertEqual(surface.biome_rock_slope_deg(51.5136, 7.4653), 35.0)

    def test_levant_limestone_and_flat_roof_defaults(self):
        ring = np.array([[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]], dtype=np.float64)
        spec = buildings.plan(ring, {"class": "residential"}, lat=31.9038, lon=35.2034, town=True)
        self.assertEqual(spec.region_pack, "levant_mena")
        self.assertEqual(spec.roof, "flat")
        self.assertTrue(spec.parapet)
        limestone_ok = (
            spec.facade in ("bne_bld_fac_cream", "bne_bld_fac_sand", "bne_bld_fac_white")
            or str(spec.facade).startswith(f"{buildings.STUCCO}|")
            or str(spec.facade).startswith(f"{buildings.STONE}|")
        )
        self.assertTrue(limestone_ok, f"Expected Jerusalem limestone/warm cream facade, got {spec.facade}")

    def test_north_america_yellow_double_centerline_markings(self):
        style_info = roads.region_road_style(40.7128, -74.0060, country="US")
        self.assertEqual(style_info["pack_id"], "north_america")
        self.assertEqual(style_info["centerline_color"], "#E5A910")
        self.assertEqual(style_info["centerline_material"], "line_yellow")
        self.assertTrue(style_info["double_yellow_centerline"])
        self.assertEqual(style_info["edge_line_material"], "line_white")

        spec = roads.Spec(
            8.4, "paved", False, "secondary", False, 0.0, 0, 60, 0.0, 0.0, 2,
            "asphalt", False, 0, 0.0, False, False, None,
        )
        pts = np.array([[0.0, 0.0, 0.0], [50.0, 0.0, 0.0], [100.0, 0.0, 0.0]], dtype=np.float64)
        items = roads.extras(spec, pts, -74.0060, country="US", lat=40.7128)
        centre_lines = [look for look, _w, _p in items if look.get("kind") == "centre"]
        edge_lines = [look for look, _w, _p in items if look.get("kind") == "edge"]
        self.assertEqual(len(centre_lines), 2, "Expected double yellow centerline (2 lines)")
        self.assertTrue(all(look["m"] == "line_yellow" for look in centre_lines))
        self.assertEqual(len(edge_lines), 2, "Expected 2 white edge lines")
        self.assertTrue(all(look["m"] == "line_white" for look in edge_lines))

    def test_batched_rooftop_props_single_mesh_bounds_and_timing(self):
        # 300 buildings on a 15x20 grid (Ramallah flat roofs)
        specs_and_ground = []
        for idx in range(300):
            gx = (idx % 20) * 18.0
            gy = (idx // 20) * 16.0
            ring = np.array([
                [gx, gy], [gx + 12.0, gy], [gx + 12.0, gy + 10.0], [gx, gy + 10.0],
            ], dtype=np.float64)
            spec = buildings.Spec(
                ring=ring, floors=3, floor_h=3.0, height=9.0, roof="flat",
                roof_mat="bne_bld_roof_flat", facade="bne_bld_fac_cream",
                band=buildings.BAND_SASH, shop=False, plain=False,
                seed=(idx + 1) / 301.0, min_h=0.0, region_pack="levant_mena",
                parapet=True,
            )
            specs_and_ground.append((spec, 0.0, 0.0))

        # Warm up numpy/module state, then time the 300-building tile batch
        mesh_a = rooftop_props.build_tile_rooftop_props(specs_and_ground)
        t0 = time.perf_counter()
        mesh_b = rooftop_props.build_tile_rooftop_props(specs_and_ground)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertIsNotNone(mesh_b)
        P, UV, T, M, mats, C = mesh_b
        # Single combined mesh with 1 pooled material -> 1 draw call per tile
        self.assertEqual(len(mats), 1)
        self.assertEqual(mats[0], rooftop_props.ROOFTOP_PROP_MATERIAL)
        self.assertTrue((M == 0).all())
        self.assertGreater(len(T), 1000)
        # Deterministic across runs
        np.testing.assert_array_equal(P, mesh_a[0])
        np.testing.assert_array_equal(C, mesh_a[5])
        # Strict timing budget: < 15 ms for 300 buildings
        self.assertLess(elapsed_ms, 15.0, f"Batched rooftop props took {elapsed_ms:.2f} ms (limit 15 ms)")

        # Strict roof-bounds clearance check on an L-shaped concave building
        l_ring = np.array([
            [0.0, 0.0], [14.0, 0.0], [14.0, 6.0],
            [6.0, 6.0], [6.0, 14.0], [0.0, 14.0],
        ], dtype=np.float64)
        l_spec = buildings.Spec(
            ring=l_ring, floors=2, floor_h=3.0, height=6.0, roof="flat",
            roof_mat="bne_bld_roof_flat", facade="bne_bld_fac_cream",
            band=buildings.BAND_SASH, shop=False, plain=False,
            seed=0.42, min_h=0.0, region_pack="levant_mena", parapet=True,
        )
        l_mesh = rooftop_props.build_tile_rooftop_props([(l_spec, 0.0, 0.0)])
        self.assertIsNotNone(l_mesh)
        l_P = l_mesh[0]
        for vx, vy, vz in l_P:
            self.assertTrue(
                rooftop_props._point_in_ring(float(vx), float(vy), l_ring),
                f"Prop vertex ({vx:.2f}, {vy:.2f}) fell outside concave L-shaped roof!",
            )
            self.assertGreaterEqual(float(vz), 6.0 - 1e-4)

        # Balkan/Mediterranean & East Asia also produce single-material batched props
        for style in ("balkan_med", "east_asia"):
            s_spec = buildings.Spec(
                ring=np.array([[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]], dtype=np.float64),
                floors=3, floor_h=3.0, height=9.0, roof="flat",
                roof_mat="bne_bld_roof_flat", facade="bne_bld_fac_white",
                band=buildings.BAND_PANEL, shop=False, plain=False,
                seed=0.33, min_h=0.0, region_pack=style, parapet=False,
            )
            s_mesh = rooftop_props.build_tile_rooftop_props([(s_spec, 0.0, 0.0)])
            self.assertIsNotNone(s_mesh)
            self.assertEqual(len(s_mesh[4]), 1)

    def test_biome_pbr_dds_assets_and_bc5_normal_headers(self):
        expected_formats = {
            "_b.dds": 98,  # DXGI_FORMAT_BC7_UNORM
            "_n.dds": 83,  # DXGI_FORMAT_BC5_UNORM (never DXT1)
            "_r.dds": 80,  # DXGI_FORMAT_BC4_UNORM
        }
        for biome in region_packs.BIOME_NAMES:
            for suffix, expected_dxgi in expected_formats.items():
                path = BIOME_DIR / f"{biome}{suffix}"
                self.assertTrue(path.exists(), f"Missing biome PBR DDS: {path}")
                data = path.read_bytes()
                self.assertEqual(data[:4], b"DDS ", f"{path.name}: invalid DDS magic")
                h, w = struct.unpack_from("<II", data, 12)
                mips = struct.unpack_from("<I", data, 28)[0]
                self.assertEqual((w, h), (512, 512), f"{path.name}: expected 512x512")
                self.assertEqual(mips, 10, f"{path.name}: expected full mip chain (10 levels)")
                self.assertEqual(data[84:88], b"DX10", f"{path.name}: expected DX10 extended header")
                dxgi_fmt = struct.unpack_from("<I", data, 128)[0]
                self.assertEqual(dxgi_fmt, expected_dxgi, f"{path.name}: expected DXGI {expected_dxgi}, got {dxgi_fmt}")


if __name__ == "__main__":
    unittest.main()
