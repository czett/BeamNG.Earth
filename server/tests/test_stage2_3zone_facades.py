"""Stage 2 regression tests: 3-zone facade composer, k-NN palette propagation, NRW b3dm color sensor, and Dortmund timing."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.dirname(HERE)
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import buildings  # noqa: E402
import de_enhancer  # noqa: E402
import fast  # noqa: E402
from de_street_enhancer import facade_style, neighborhood_palette, nrw_mesh_color  # noqa: E402


def _make_synthetic_b3dm(rgb_f32=(0.65, 0.25, 0.20)) -> bytes:
    """Build a minimal valid b3dm with a vertical quad (|nz| < 0.35) and COLOR_0."""
    positions = np.array([
        [0.0, 0.0, 0.0],
        [4.0, 0.0, 0.0],
        [4.0, 0.0, 3.0],
        [0.0, 0.0, 3.0],
    ], dtype=np.float32)
    normals = np.array([
        [0.0, -1.0, 0.0],
        [0.0, -1.0, 0.0],
        [0.0, -1.0, 0.0],
        [0.0, -1.0, 0.0],
    ], dtype=np.float32)
    colors = np.tile(np.array([[rgb_f32[0], rgb_f32[1], rgb_f32[2], 1.0]], dtype=np.float32), (4, 1))
    indices = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint16)

    bin_parts = [positions.tobytes(), normals.tobytes(), colors.tobytes(), indices.tobytes()]
    bin_blob = b"".join(bin_parts)
    while len(bin_blob) % 4:
        bin_blob += b"\x00"

    p_len = len(positions.tobytes())
    n_len = len(normals.tobytes())
    c_len = len(colors.tobytes())
    i_len = len(indices.tobytes())

    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": p_len},
            {"buffer": 0, "byteOffset": p_len, "byteLength": n_len},
            {"buffer": 0, "byteOffset": p_len + n_len, "byteLength": c_len},
            {"buffer": 0, "byteOffset": p_len + n_len + c_len, "byteLength": i_len},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3",
             "min": [0.0, 0.0, 0.0], "max": [4.0, 0.0, 3.0]},
            {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": 4, "type": "VEC4"},
            {"bufferView": 3, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
        "meshes": [{
            "primitives": [{
                "attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2},
                "indices": 3,
            }],
        }],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    glb_total = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    glb = (
        struct.pack("<4sII", b"glTF", 2, glb_total)
        + struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
        + struct.pack("<I4s", len(bin_blob), b"BIN\x00") + bin_blob
    )

    b3dm_total = 28 + len(glb)
    b3dm_hdr = struct.pack("<4sIIIIII", b"b3dm", 1, b3dm_total, 0, 0, 0, 0)
    return b3dm_hdr + glb


class TestStage2ThreeZoneFacades(unittest.TestCase):
    def test_archetype_classification_and_3zone_descriptors(self):
        cases = [
            ({"building": "apartments", "building:material": "brick"}, 51.51, 7.46, "ruhr_brick"),
            ({"building": "apartments", "building:architecture": "gruenderzeit"}, 51.51, 7.46, "gruenderzeit"),
            ({"building": "apartments", "start_date": "1956"}, 51.51, 7.46, "postwar_50s"),
            ({"building": "apartments", "facade_material": "concrete", "building:material": "concrete", "building:levels": "8"}, 51.51, 7.46, "panel_70s"),
            ({"building": "retail", "shop": "supermarket", "building:levels": "1"}, 51.51, 7.46, "commercial_hall"),
            ({"building": "house", "building:material": "wood"}, 47.65, 11.75, "bavarian_timber"),
        ]
        for attrs, lat, lon, expected in cases:
            ring = (
                np.array([[0.0, 0.0], [40.0, 0.0], [40.0, 30.0], [0.0, 30.0]], dtype=np.float64)
                if expected == "commercial_hall"
                else np.array([[0.0, 0.0], [14.0, 0.0], [14.0, 10.0], [0.0, 10.0]], dtype=np.float64)
            )
            spec = buildings.Spec(
                ring=ring,
                floors=int(attrs.get("building:levels", "3")),
                floor_h=3.0,
                height=9.0,
                roof="flat" if expected in ("commercial_hall", "panel_70s") else "gabled",
                roof_mat="bne_bld_roof_tiles",
                facade="bne_bld_facade",
                band=(0, 4),
                shop=(expected == "commercial_hall"),
                plain=False,
                min_h=0.0,
                wall=False,
                door=(0, 0.5),
                windows=True,
                front=0,
                cls=attrs.get("building", "house"),
                seed=0.42,
                street=[0],
            )
            facade_style.adapt_building(spec, {**attrs, "_de_in": True}, lat, lon)
            self.assertEqual(spec.facade_archetype, expected, f"Failed for {attrs}")
            self.assertIn(spec.gf_mode, ("shopfront", "raised_residential", "hall"))
            self.assertIsInstance(spec.plinth_h, float)
            self.assertEqual(len(spec.wall_rgb), 3)
            self.assertEqual(len(spec.plinth_rgb), 3)
            self.assertEqual(len(spec.trim_rgb), 3)

        # Landmark override preserved
        lm_spec = buildings.Spec(
            ring=np.array([[0.0, 0.0], [20.0, 0.0], [20.0, 20.0], [0.0, 20.0]], dtype=np.float64),
            floors=4, floor_h=4.0, height=16.0, cls="cathedral", seed=0.1, lm_kind="church",
        )
        facade_style.adapt_building(lm_spec, {"building": "cathedral", "_de_in": True}, 51.51, 7.46)
        self.assertEqual(lm_spec.facade_archetype, "landmark")

    def test_rust_3zone_geometry_and_uv_bounds(self):
        bm = fast._ef.BldMesh()
        ring = np.array([[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]], dtype=np.float64)
        consts_3d = [
            float(buildings.SIDING_UV_M), float(buildings.TILE_PX_M), float(buildings.FOUNDATION_M),
            float(buildings.BANDS), float(buildings.BAND_SHOP[0]), float(buildings.BAND_SHOP[1]),
            float(buildings.DOOR_GAP_M), float(buildings.PLAIN_STRIP), float(buildings.GROUND_FLOOR_SHOP_M),
            float(buildings.WIN_W), float(buildings.WIN_H), float(buildings.WIN_SILL),
        ]
        # Raised residential with plinth, 0.30m door niche + canopy, belt cornice, eave frieze
        fast._ef.emit_building_walls_3d(
            bm, ring, 0.0, 0.0, 0.0, 9.0, 3, 3.0, 0.0,
            False, False, False, 0, 4, [], False,
            [0], [0], 0, 0, 0.5, False, 0.33, False, False, 4,
            consts_3d, [float(v) for v in buildings.WIN_UV],
            (0, [180, 160, 140, 255]), None, (1, [220, 220, 220, 255]), (2, [190, 190, 185, 255]),
            [0, 0, 0, 0], [],
            archetype="ruhr_brick",
            gf_mode="raised_residential",
            plinth_h=0.65,
            cornice_style="belt",
            plinth_rgb=[80, 75, 72],
            trim_rgb=[210, 205, 195],
        )
        P, UV, T, M, C = bm.raw_arrays()
        self.assertGreater(len(P), 24)
        self.assertTrue(np.all(np.isfinite(P)))
        self.assertTrue(np.all(np.isfinite(UV)))
        # Plinth projects +3.5 cm (y = -0.035) and belt cornice projects +4.0 cm (y = -0.040) on edge 0
        self.assertLessEqual(float(P[:, 1].min()), -0.034)
        # Door canopy projects outward on edge 0
        self.assertLessEqual(float(P[:, 1].min()), -0.5)

        # Shopfront mode emits retail vcol alpha subtype (1 << 5 = 32..63)
        bm_shop = fast._ef.BldMesh()
        fast._ef.emit_building_walls_3d(
            bm_shop, ring, 0.0, 0.0, 0.0, 9.5, 3, 3.0, 0.0,
            False, False, False, 0, 4, [], True,
            [0], [0], 0, -1, 0.0, True, 0.77, False, False, 1,
            consts_3d, [float(v) for v in buildings.WIN_UV],
            (0, [200, 195, 185, 255]), (3, [230, 230, 230, 255]),
            (1, [220, 220, 220, 255]), (2, [190, 190, 185, 255]),
            [0, 0, 0, 0], [],
            archetype="gruenderzeit",
            gf_mode="shopfront",
            plinth_h=0.0,
            cornice_style="gruenderzeit",
        )
        P2, UV2, T2, M2, C2 = bm_shop.raw_arrays()
        self.assertGreater(len(P2), 20)
        self.assertTrue(np.all(np.isfinite(UV2)))
        subtypes = C2[:, 3] >> 5
        self.assertTrue(np.any(subtypes == 1), "Shopfront must encode retail interior_subtype=1")

    def test_knn_neighborhood_palette_propagation(self):
        items = []
        # Seeded ruhr_brick building at (10, 10)
        seed_ring = np.array([[5.0, 5.0], [15.0, 5.0], [15.0, 15.0], [5.0, 15.0]], dtype=np.float64)
        seed_spec = buildings.Spec(
            ring=seed_ring, floors=3, floor_h=3.0, cls="apartments", seed=0.11,
            facade_archetype="ruhr_brick", wall_rgb=(156, 68, 52),
        )
        items.append((seed_spec, {"building": "apartments", "building:colour": "#9c4434"}))

        # Untagged neighbor 45m away
        nbr_ring = np.array([[50.0, 5.0], [60.0, 5.0], [60.0, 15.0], [50.0, 15.0]], dtype=np.float64)
        nbr_spec = buildings.Spec(
            ring=nbr_ring, floors=3, floor_h=3.0, cls="apartments", seed=0.42,
            facade_archetype="ruhr_brick", wall_rgb=(220, 220, 220),
        )
        items.append((nbr_spec, {"building": "apartments"}))

        # Far untagged building 300m away (> 120m radius)
        far_ring = np.array([[310.0, 5.0], [320.0, 5.0], [320.0, 15.0], [310.0, 15.0]], dtype=np.float64)
        far_spec = buildings.Spec(
            ring=far_ring, floors=3, floor_h=3.0, cls="apartments", seed=0.73,
            facade_archetype="ruhr_brick", wall_rgb=(220, 220, 220),
        )
        items.append((far_spec, {"building": "apartments"}))

        updated = neighborhood_palette.propagate_tile_palettes(items, radius_m=120.0)
        self.assertGreaterEqual(updated, 1)
        # Neighbor within 120m adopted the warm brick tone (red > blue by > 60)
        self.assertGreater(nbr_spec.wall_rgb[0] - nbr_spec.wall_rgb[2], 60)
        # Far building outside 120m was not pulled toward the seed
        self.assertEqual(far_spec.wall_rgb, (220, 220, 220))

    def test_nrw_b3dm_extractor_and_offline_fallback(self):
        self.assertTrue(nrw_mesh_color.is_in_nrw(51.4988, 7.5531))   # Dortmund
        self.assertFalse(nrw_mesh_color.is_in_nrw(48.1351, 11.5820))  # Munich

        b3dm = _make_synthetic_b3dm((0.65, 0.25, 0.20))
        res = nrw_mesh_color.extract_b3dm_wall_color(b3dm)
        self.assertIsNotNone(res)
        r, g, b = res["wall_rgb"]
        self.assertGreater(r, 140)
        self.assertLess(b, 80)
        self.assertGreaterEqual(res["sample_count"], 1)

        with tempfile.TemporaryDirectory() as tmpdir:
            # Offline fallback must return None immediately without raising
            miss = nrw_mesh_color.sample_wall_color(
                51.4988, 7.5531, cache_dir=tmpdir, allow_network=False, timeout_s=0.1,
            )
            self.assertIsNone(miss)

    def test_dortmund_dense_tile_facade_timing_under_budget(self):
        """400-building dense Dortmund tile (51.4988, 7.5531) 3-zone meshing + k-NN must stay < 0.5 s."""
        rng = np.random.default_rng(2026)
        specs = []
        archetypes = ("ruhr_brick", "gruenderzeit", "postwar_50s", "commercial_hall")
        for i in range(400):
            gx = (i % 20) * 14.0
            gy = (i // 20) * 14.0
            ring = np.array([[gx, gy], [gx + 11.0, gy], [gx + 11.0, gy + 9.0], [gx, gy + 9.0]], dtype=np.float64)
            arch = archetypes[i % len(archetypes)]
            sp = buildings.Spec(
                ring=ring,
                floors=3 if arch != "commercial_hall" else 1,
                floor_h=3.0,
                height=9.0 if arch != "commercial_hall" else 4.5,
                roof="gabled" if arch != "commercial_hall" else "flat",
                facade="bne_bld_facade",
                band=(0, 4),
                shop=(i % 5 == 0),
                plain=False,
                min_h=0.0,
                wall=False,
                door=(0, 0.5),
                windows=True,
                front=0,
                cls="apartments" if arch != "commercial_hall" else "retail",
                seed=float(rng.random()),
                street=[0],
                de_in=True,
                facade_archetype=arch,
                plinth_h=0.65 if arch != "commercial_hall" else 0.0,
                gf_mode="shopfront" if (i % 5 == 0) else ("hall" if arch == "commercial_hall" else "raised_residential"),
                cornice_style="belt",
                wall_rgb=(180, 120, 100) if i % 6 == 0 else (210, 205, 198),
                plinth_rgb=(82, 78, 74),
                trim_rgb=(215, 210, 200),
            )
            specs.append((sp, {"building": sp.cls, **({"building:colour": "#b47864"} if i % 6 == 0 else {})}))

        consts_3d = [
            float(buildings.SIDING_UV_M), float(buildings.TILE_PX_M), float(buildings.FOUNDATION_M),
            float(buildings.BANDS), float(buildings.BAND_SHOP[0]), float(buildings.BAND_SHOP[1]),
            float(buildings.DOOR_GAP_M), float(buildings.PLAIN_STRIP), float(buildings.GROUND_FLOOR_SHOP_M),
            float(buildings.WIN_W), float(buildings.WIN_H), float(buildings.WIN_SILL),
        ]
        win_uv = [float(v) for v in buildings.WIN_UV]
        bm = fast._ef.BldMesh()

        t0 = time.perf_counter()
        neighborhood_palette.propagate_tile_palettes(specs, radius_m=120.0)
        for sp, _ in specs:
            fast._ef.emit_building_walls_3d(
                bm, sp.ring, 0.0, 0.0, 0.0, sp.height, sp.floors, sp.floor_h, 0.0,
                False, False, False, 0, 4, [], sp.shop,
                [0], [0], 0, 0, 0.5, sp.roof == "flat", sp.seed, False, False, 4,
                consts_3d, win_uv,
                (0, [sp.wall_rgb[0], sp.wall_rgb[1], sp.wall_rgb[2], 255]),
                (3, [230, 230, 230, 255]) if sp.shop else None,
                (1, [220, 220, 220, 255]),
                (2, [190, 190, 185, 255]),
                [0, 0, 0, 0], [],
                archetype=sp.facade_archetype,
                gf_mode=sp.gf_mode,
                plinth_h=sp.plinth_h,
                cornice_style=sp.cornice_style,
                plinth_rgb=list(sp.plinth_rgb),
                trim_rgb=list(sp.trim_rgb),
            )
        dt = time.perf_counter() - t0
        self.assertLess(dt, 0.5, f"400-building 3-zone Dortmund facade batch took {dt:.3f}s (>= 0.5s)")


if __name__ == "__main__":
    unittest.main()
