"""Tests for Mission A (DE town-sign anti-glare & high-res Ortstafeln) and Mission B (StVO atlas & heuristics)."""

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools"))

import build_sign_atlas  # noqa: E402
import designs  # noqa: E402
import fast  # noqa: E402
import geodesy  # noqa: E402
import railtags  # noqa: E402
import roadmesh  # noqa: E402
import roadsigns  # noqa: E402
import roads as roadsmod  # noqa: E402
import signcodes  # noqa: E402
import townentry as te  # noqa: E402
from de_street_enhancer import sto_signs  # noqa: E402


DE_ORIGIN = (49.02, 12.16)  # Barbing / Regensburg, Germany


def _flat(la, lo):
    return np.zeros(np.shape(la), dtype=np.float64)


class _FakeLayer:
    def __init__(self, ids=(), cls=(), tags=(), parts=(), sign_nodes=(), rail_nodes=(), attrs=None):
        self.ids = np.asarray(list(ids), dtype=object)
        self._parts = list(parts)
        self.attrs = dict(attrs or {})
        if cls:
            self.attrs["class"] = np.asarray(list(cls), dtype=object)
        if tags:
            self.attrs["tags"] = np.asarray([json.dumps(t) if isinstance(t, dict) else t for t in tags], dtype=object)
        if sign_nodes:
            self.__dict__["_sign_nodes"] = list(sign_nodes)
        if rail_nodes:
            self.__dict__["_rail_nodes"] = list(rail_nodes)

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        return self._parts[i]


class _FakeMD:
    def __init__(self, layers_by_cell=None, default_layers=None):
        self.layers_by_cell = layers_by_cell or {}
        self.default_layers = default_layers or {}

    def cell(self, key, layers=(), kind="demand"):
        d = self.layers_by_cell.get(key, self.default_layers)
        return SimpleNamespace(layers={k: d[k] for k in layers if k in d})


class MissionATownSignAntiGlareTest(unittest.TestCase):
    def test_de_face_spec_reports_anti_glare_colours_and_pbr_params(self):
        spec = te.de_face_spec()
        for got, want in zip(spec["yellow"], (229, 180, 0)):
            self.assertLessEqual(abs(got - want), 2)
        for got, want in zip(spec["lettering"], (17, 17, 17)):
            self.assertLessEqual(abs(got - want), 2)
        self.assertGreaterEqual(spec["size"][0], 700)
        self.assertGreaterEqual(spec["size"][1], 460)
        mat = spec["material"]
        self.assertEqual(mat["version"], "1.5")
        self.assertLessEqual(mat["metallicFactor"], 0.6)
        self.assertAlmostEqual(mat["roughnessFactor"], 0.48, places=2)
        self.assertEqual(mat["emissiveFactor"], (0.0, 0.0, 0.0))
        self.assertLessEqual(mat["emissiveIntensityNits"], 0.0)
        self.assertTrue(0.15 <= mat["retroreflectivity"] <= 0.25)

    def test_de_rendered_plate_pixels_and_resolution(self):
        for grp in (te.G_ENTRY, te.G_EXIT):
            with self.subTest(group=grp):
                img = te.face_image(
                    "Barbing",
                    grp,
                    country="DE",
                    nxt="Regensburg",
                    km=7,
                    sub="Landkreis Regensburg",
                )
                w, h = img.size
                self.assertGreaterEqual(w, 700)
                self.assertGreaterEqual(h, 460)
                arr = np.asarray(img, dtype=np.int16)

                # Anti-glare: < 2% of pixels may have all channels >= 250.
                blown = np.all(arr >= 250, axis=2)
                self.assertLess(float(blown.mean()), 0.02)

                # Dominant yellow field is (229, 180, 0) +- 2.
                yellow_mask = (arr[:, :, 0] > 180) & (arr[:, :, 1] > 140) & (arr[:, :, 2] < 40)
                self.assertGreater(float(yellow_mask.mean()), 0.40)
                ymed = np.median(arr[yellow_mask], axis=0)
                for got, want in zip(ymed, (229, 180, 0)):
                    self.assertLessEqual(abs(float(got) - want), 2.0)

                # Lettering pixels match (17, 17, 17) +- 2.
                inner = arr[round(0.08 * h) : round(0.92 * h), round(0.08 * w) : round(0.92 * w)]
                ink_mask = np.all(inner <= 35, axis=2)
                self.assertGreater(int(ink_mask.sum()), 100)
                imed = np.median(inner[ink_mask], axis=0)
                for got, want in zip(imed, (17, 17, 17)):
                    self.assertLessEqual(abs(float(got) - want), 2.0)

    def test_materials_json_anti_glare_bounds(self):
        shapes = ROOT / "mod" / "beamng_earth" / "levels" / "beamng_earth" / "art" / "shapes" / "beamngEarth"
        speed_mats = json.loads((shapes / "sign_speed.materials.json").read_text(encoding="utf-8"))
        sm = speed_mats["sign_metal"]["Stages"][0]
        self.assertLessEqual(sm["metallicFactor"], 0.6)
        self.assertTrue(0.45 <= sm["roughnessFactor"] <= 0.55)

        reg_mats = json.loads((shapes / "regional_signs" / "main.materials.json").read_text(encoding="utf-8"))
        bm = reg_mats["bne_sign_metal"]["Stages"][0]
        self.assertLessEqual(bm["metallicFactor"], 0.6)
        self.assertTrue(0.45 <= bm["roughnessFactor"] <= 0.55)

        by = reg_mats["bne_sign_yellow"]["Stages"][0]
        self.assertLessEqual(by["metallicFactor"], 0.6)
        self.assertTrue(0.45 <= by["roughnessFactor"] <= 0.55)
        self.assertLessEqual(by.get("retroreflectivity", 0.0), 0.35)


class MissionBAtlasAndMappingsTest(unittest.TestCase):
    def test_new_codes_and_atlas_cells_appended(self):
        for code, want_role in (
            ("DE:301", "prio.priority_next"),
            ("DE:260", "reg.no_motor_vehicles"),
            ("DE:625-10", "warn.chevron_right"),
            ("DE:625-20", "warn.chevron_left"),
            ("DE:156", "warn.level_gate"),
            ("DE:206", "prio.stop"),
            ("DE:205", "prio.give_way"),
            ("DE:142", "warn.animals"),
            ("DE:103-20", "warn.curve_left"),
            ("DE:325.1", "info.living_street"),
            ("DE:357", "info.dead_end"),
        ):
            self.assertEqual(signcodes.roles(code, "DE"), [want_role], code)

        roles_tbl, _, by_id = roadsigns.tables()
        self.assertEqual(by_id["prio.priority_next"][0], 68)
        self.assertEqual(by_id["reg.no_motor_vehicles"][0], 69)
        yellow = roles_tbl["variant_cells"]["yellow"]
        self.assertTrue(all(c >= len(roles_tbl["roles"]) for c in yellow.values()))

        sheet = build_sign_atlas.sheet(build_sign_atlas.roles())
        px, cols = roles_tbl["cell_px"], roles_tbl["cols"]
        for role_id in ("prio.priority_next", "reg.no_motor_vehicles"):
            idx = by_id[role_id][0]
            x0, y0 = (idx % cols) * px, (idx // cols) * px
            cell = np.asarray(sheet.crop((x0, y0, x0 + px, y0 + px)))
            self.assertGreater(int(cell.std()), 10, role_id)


class MissionBHeuristicsTest(unittest.TestCase):
    def setUp(self):
        self.frame = geodesy.EnuFrame(*DE_ORIGIN)
        self.box = (-400.0, -400.0, 400.0, 400.0)

    def _spec(self, cls="tertiary", urban=False, width=6.0, kmh=100.0, oneway=False, rw_dir=0):
        return SimpleNamespace(
            cls=cls,
            urban=urban,
            width=width,
            kmh=kmh,
            oneway=oneway,
            dir=rw_dir,
            bridge=False,
            tunnel=False,
            link=False,
        )

    def test_plan_de_stvo_signs_uses_only_existing_forest_groups(self):
        sp = self._spec()
        pts = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0]], dtype=np.float64)
        rows = sto_signs.plan_de_stvo_signs(None, self.frame, self.box, [("r1", sp, pts)], [], _flat)
        self.assertIsInstance(rows, list)
        for row in rows:
            self.assertEqual(len(row), 8)
            self.assertIn(row[0], sto_signs.ALLOWED_FOREST_GROUPS)

    def test_chevron_boards_on_sharp_rural_curve_and_both_sides_over_90_deg(self):
        # 120-degree turn with radius 45 m (< 90 m) on rural secondary road
        ang = np.linspace(0.0, math.radians(120.0), 25)
        pts = np.column_stack([45.0 * np.cos(ang), 45.0 * np.sin(ang)])
        sp = self._spec(cls="secondary", urban=False)
        nodes = sto_signs.synthetic_sign_nodes(None, self.frame, self.box, [("curve1", sp, pts)])
        chevrons = [n for n in nodes if n[2]["traffic_sign"] in ("DE:625-10", "DE:625-20")]
        self.assertEqual(len(chevrons), 2, "curve > 90 deg emits both sides")
        self.assertEqual({n[2]["traffic_sign"] for n in chevrons}, {"DE:625-10", "DE:625-20"})

        # Urban curve -> no rural chevron
        urban_nodes = sto_signs.synthetic_sign_nodes(
            None, self.frame, self.box, [("curve2", self._spec(cls="secondary", urban=True), pts)]
        )
        self.assertEqual([n for n in urban_nodes if "625" in n[2]["traffic_sign"]], [])

    def test_dead_end_and_living_street_and_level_crossing_beacons(self):
        # 1. Dead-end street (noexit=yes)
        pts_dead = np.array([[-120.0, 0.0], [-40.0, 0.0]], dtype=np.float64)
        sp_dead = self._spec(cls="residential", urban=True, width=5.0, kmh=30.0)

        # 2. Living street (highway=living_street)
        pts_liv = np.array([[20.0, 0.0], [90.0, 0.0]], dtype=np.float64)
        sp_liv = self._spec(cls="living_street", urban=True, width=4.5, kmh=10.0)

        # 3. Rural road with railway=level_crossing at x = 200, approach from x = 0..200 (200 m long)
        pts_rail = np.array([[0.0, -150.0], [220.0, -150.0]], dtype=np.float64)
        sp_rail = self._spec(cls="tertiary", urban=False, width=6.0, kmh=80.0)

        la_x, lo_x, _ = self.frame.enu_to_geodetic(200.0, -150.0, 0.0)
        la_nx, lo_nx, _ = self.frame.enu_to_geodetic(-40.0, 0.0, 0.0)
        r_layer = _FakeLayer(
            ids=["w_dead"],
            attrs={"noexit": np.array(["yes"], dtype=object)},
            rail_nodes=[(float(lo_x), float(la_x), {"railway": "level_crossing"})],
        )
        i_layer = _FakeLayer(
            ids=["nx1"],
            cls=["noexit"],
            tags=[{"noexit": "yes"}],
            parts=[[[np.array([[float(lo_nx), float(la_nx)]], dtype=np.float64)]]],
        )
        md = _FakeMD(default_layers={"roads": r_layer, "infrastructure": i_layer})

        nodes = sto_signs.synthetic_sign_nodes(
            md,
            self.frame,
            self.box,
            [("w_dead", sp_dead, pts_dead), ("w_liv", sp_liv, pts_liv), ("w_rail", sp_rail, pts_rail)],
        )
        # Deterministic check
        self.assertEqual(
            nodes,
            sto_signs.synthetic_sign_nodes(
                md,
                self.frame,
                self.box,
                [("w_dead", sp_dead, pts_dead), ("w_liv", sp_liv, pts_liv), ("w_rail", sp_rail, pts_rail)],
            ),
        )

        dead = [n for n in nodes if n[2]["traffic_sign"] == "DE:357"]
        living = [n for n in nodes if n[2]["traffic_sign"] == "DE:325.1"]
        beacons = [n for n in nodes if n[2]["traffic_sign"] == "DE:156"]
        self.assertEqual(len(dead), 1)
        self.assertEqual(len(living), 2, "living_street at both ends")
        self.assertEqual({b[2]["stripes"] for b in beacons}, {"3", "2", "1"})
        self.assertEqual({b[2]["distance"] for b in beacons}, {"150 m", "100 m", "50 m"})

        # Posted speed < 50 km/h -> no 150/100/50 m countdown beacons
        slow_rail = self._spec(cls="tertiary", urban=False, width=6.0, kmh=30.0)
        slow_nodes = sto_signs.synthetic_sign_nodes(md, self.frame, self.box, [("w_rail", slow_rail, pts_rail)])
        self.assertEqual([n for n in slow_nodes if n[2]["traffic_sign"] == "DE:156"], [])

    def test_explicit_osm_traffic_signs_produce_rsigns_and_prop_rows(self):
        """Tile with traffic_sign=DE:206,DE:205,DE:301,DE:142,DE:103-20,DE:325.1,DE:357 produces sign output."""
        if not hasattr(fast._ef, "road_sign_mesh"):
            self.skipTest("kernel without road_sign_mesh")

        codes = ["DE:206", "DE:205", "DE:301", "DE:142", "DE:103-20", "DE:325.1", "DE:357"]
        sign_nodes = []
        for idx, code in enumerate(codes):
            la, lo, _ = self.frame.enu_to_geodetic(10.0 + idx * 25.0, 5.0, 0.0)
            sign_nodes.append((float(lo), float(la), {"traffic_sign": code, "direction": "90"}))

        feats = _FakeLayer(ids=["r0"], sign_nodes=sign_nodes)
        got_nodes = railtags.sign_nodes(feats)
        self.assertEqual(len(got_nodes), len(codes))

        # 1. Verify designs.mapped_rows consumes DE:205 and DE:206 from railtags.sign_nodes -> prop rows.
        mapped = designs.mapped_rows(self.frame, None, got_nodes)
        self.assertEqual(len(mapped), 2)
        self.assertEqual(set(mapped[:, 2].tolist()), {0.0, 1.0})

        # 2. Verify batched rsigns mesh bytes (.cdae) are produced for ALL 7 explicit OSM codes.
        sys_row = roadsigns.system("DE")
        mesh_rows = sto_signs.synthetic_nodes_to_mesh_rows(got_nodes, self.frame, _flat, sys_row, country="DE")
        self.assertEqual(len(mesh_rows), len(codes))
        roles = roadsigns.tables()[0]
        p, t, uv, mi = fast._ef.road_sign_mesh(mesh_rows, roles["cols"], roles["rows"], [0.0, 0.0, 0.0])
        self.assertGreater(len(p), 0)
        self.assertGreater(len(t), 0)
        with tempfile.TemporaryDirectory() as td:
            cdae_path = os.path.join(td, "rsigns.cdae")
            roadmesh.write(cdae_path, (p, t, uv, ["bne_signs_" + sys_row["atlas"], roadsigns.METAL], mi))
            blob = Path(cdae_path).read_bytes()
        self.assertGreater(len(blob), 100)


if __name__ == "__main__":
    unittest.main()
