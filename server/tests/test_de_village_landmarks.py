"""Tests for DE village landmarks, regional architecture, property boundaries, and audio assets."""

import json
import os
os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)
import re
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest import mock
import wave

import numpy as np

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.abspath(os.path.join(TESTS_DIR, ".."))
REPO_ROOT = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import borderfixtures  # noqa: E402
import buildings  # noqa: E402
import de_enhancer  # noqa: E402
import fences  # noqa: E402
import geodesy  # noqa: E402
import mapgeom  # noqa: E402
import roads as roadsmod  # noqa: E402
from de_street_enhancer import facade_style  # noqa: E402
from de_street_enhancer import landmarks_de  # noqa: E402
from de_street_enhancer import placement  # noqa: E402


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.zeros(len(np.asarray(x).reshape(-1)), dtype=np.float64)


def _flat_elev(la, lo):
    return np.full(np.shape(la), 500.0, dtype=np.float64)


def _rect(x0, y0, w, h):
    return np.array([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]], dtype=np.float64)


def _trees_lua_groups() -> set[str]:
    lua_path = os.path.join(REPO_ROOT, "mod", "beamng_earth", "lua", "ge", "extensions", "beamngEarth", "trees.lua")
    with open(lua_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    groups = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*=\s*\{", text, flags=re.MULTILINE))
    groups.update(re.findall(r"M\.CATALOG\.([a-zA-Z0-9_]+)\s*=", text))
    return groups


class _FakeMD:
    def __init__(self, layers_by_name):
        self.layers_by_name = layers_by_name

    def cell(self, _key, layers=(), kind="demand"):
        out = {ln: self.layers_by_name[ln] for ln in layers if ln in self.layers_by_name}
        return SimpleNamespace(layers=out)


def _make_features(frame, layer_name, entries):
    """entries: list of (fid, kind_int, cls, xy_array, tags_dict, name)"""
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    ids, kinds, classes, tags_list, names = [], [], [], [], []
    for fid, kind_int, cls, xy, tags, name in entries:
        arr = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
        la, lo, _ = frame.enu_to_geodetic(arr[:, 0], arr[:, 1], np.zeros(len(arr)))
        lonlat_parts.append(np.column_stack((lo, la)))
        coord_off.append(coord_off[-1] + len(arr))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
        ids.append(fid)
        kinds.append(kind_int)
        classes.append(cls)
        tags_list.append(json.dumps(tags))
        names.append(name)
    return mapgeom.Features(
        layer=layer_name,
        ids=np.array(ids, dtype=object),
        kind=np.array(kinds, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts, axis=0),
        attrs={
            "class": np.array(classes, dtype=object),
            "tags": np.array(tags_list, dtype=object),
            "name": np.array(names, dtype=object),
        },
    )


class RegionalArchitectureTest(unittest.TestCase):
    ERFURT = (50.9787, 11.0328)     # central_east
    HAMBURG = (53.5511, 9.9937)     # north_nw
    GARMISCH = (47.4917, 11.0955)   # Bavaria / Alps (< 47.8)
    MUNICH = (48.1372, 11.5755)     # Bavaria (< 48.2)
    HANOVER = (52.3759, 9.7320)     # north (> 48.2)

    def test_fachwerk_deterministic_and_zero_extra_materials(self):
        ring = _rect(10.0, 10.0, 10.0, 8.0)
        self.assertEqual(facade_style.region_zone(*self.ERFURT), "central_east")
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            fw_count = 0
            fw_spec = None
            for k in range(60):
                attrs = {"class": "house", "num_floors": 2, "roof_shape": "gabled"}
                rk = ring + np.array([k * 0.37, k * 0.21])
                s1 = buildings.plan(rk, attrs, 0, *self.ERFURT)
                s2 = buildings.plan(rk, attrs, 0, *self.ERFURT)
                self.assertEqual(bool(s1.de_fachwerk), bool(s2.de_fachwerk))
                self.assertEqual(s1.facade, s2.facade)
                if s1.de_fachwerk:
                    fw_count += 1
                    fw_spec = fw_spec or s1
            self.assertGreaterEqual(fw_count, 3)
            self.assertLessEqual(fw_count, 25)
            self.assertIsNotNone(fw_spec)

            # Build with and without Fachwerk beams, verifying 0 extra materials
            P, _uv, T, M, mats, C = buildings.build([(fw_spec, 0.0, 0.0)], lite=False)
            self.assertEqual(mats, buildings.MATERIALS)
            dark_timber = (C[:, 0] == 58) & (C[:, 1] == 38) & (C[:, 2] == 24)
            self.assertTrue(dark_timber.any(), "expected dark-timber Fachwerk beam prisms")

        # Off-switch clean: de_fachwerk never set when disabled
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "off"}):
            s_off = buildings.plan(ring, {"class": "house", "facade_material": "timber_framing", "num_floors": 2}, 0, *self.ERFURT)
            self.assertFalse(bool(s_off.de_fachwerk))

    def test_alpine_whitewash_and_northern_klinker(self):
        ring = _rect(10.0, 10.0, 10.0, 8.0)
        with mock.patch.dict(os.environ, {"BNE_DE_STREET_IMMERSION": "on"}):
            s_alp = buildings.plan(
                ring,
                {"class": "house", "num_floors": 2, "roof_shape": "gabled", "_de_in": True, "_de_lat": 47.49, "_de_lon": 11.10},
                0,
                *self.GARMISCH,
            )
            self.assertTrue(s_alp.de_alpine)
            mat_a, rgb_a = buildings.LOOKS[s_alp.facade]
            self.assertIn(mat_a, (buildings.FACADE, buildings.SIDING))
            if mat_a == buildings.FACADE:
                self.assertGreater(sum(rgb_a) / 3.0, 0.80, "Alpine whitewash plaster")
            P, _uv, _T, _M, mats, C = buildings.build([(s_alp, 0.0, 0.0)], lite=False)
            self.assertEqual(mats, buildings.MATERIALS)
            alp_timber = (C[:, 0] == 58) & (C[:, 1] == 38) & (C[:, 2] == 24)
            alp_balc = (C[:, 0] == 64) & (C[:, 1] == 42) & (C[:, 2] == 26)
            self.assertTrue((alp_timber | alp_balc).any(), "expected Alpine dark timber gable/balcony")

            # Northern Klinker: higher brick share & forced brick gable ends on building=yes
            brick_hits = 0
            for k in range(60):
                rk = ring + np.array([k * 0.41, k * 0.19])
                s_n = buildings.plan(
                    rk,
                    {"class": "yes", "roof_shape": "gabled", "_de_in": True, "_de_lat": self.HAMBURG[0], "_de_lon": self.HAMBURG[1]},
                    0,
                    *self.HAMBURG,
                )
                self.assertTrue(s_n.de_brick_gables, "north_nw building=yes must get brick gable look")
                self.assertTrue(str(s_n.de_brick_gables).startswith(buildings.BRICK_WALL))
                if s_n.band == buildings.BAND_BRICK:
                    brick_hits += 1
            self.assertGreaterEqual(brick_hits, 24)

            s_yes = buildings.plan(
                ring,
                {"class": "yes", "roof_shape": "gabled", "_de_in": True, "_de_lat": self.HAMBURG[0], "_de_lon": self.HAMBURG[1]},
                0,
                *self.HAMBURG,
            )
            _, _, _, M_n, _, _ = buildings.build([(s_yes, 0.0, 0.0)], lite=False)
            self.assertIn(buildings.MATERIALS.index(buildings.BRICK_WALL), set(M_n.tolist()))

    def test_bavarian_onion_dome_vs_northern_spire_and_fire_station(self):
        church_ring = _rect(0.0, 0.0, 26.0, 12.0)
        c_alp = buildings.plan(church_ring, {"class": "church", "tower:type": "bell_tower"}, 0, 47.60, 11.50)
        self.assertEqual(c_alp.steeple, "onion")
        self.assertTrue(c_alp.de_bell_tower)
        P_o, _uv_o, _T_o, M_o, mats_o, C_o = buildings.build([(c_alp, 0.0, 0.0)], lite=False)
        self.assertEqual(mats_o, buildings.MATERIALS)
        self.assertIn(buildings.MATERIALS.index(buildings.ROOF_METAL), set(M_o.tolist()))
        # Copper-green vertex color present on onion dome
        copper_mask = (C_o[:, 1] > C_o[:, 0]) & (C_o[:, 1] > C_o[:, 2]) & (M_o[0] if False else True)
        self.assertTrue(copper_mask.any(), "expected copper-green verdigris vertex color on Zwiebelturm")
        # Collision mesh builds cleanly without error
        col = buildings.collision_mesh([(c_alp, 0.0, 0.0)])
        self.assertIsNotNone(col)

        c_munich = buildings.plan(church_ring, {"class": "church"}, 0, *self.MUNICH)
        self.assertEqual(c_munich.steeple, "onion")

        c_north = buildings.plan(church_ring, {"class": "church"}, 0, 52.00, 10.00)
        self.assertEqual(c_north.steeple, "spire")

        # Fire station red bay doors + Feuerwehr fascia
        fs_ring = _rect(0.0, 0.0, 18.0, 10.0)
        fs_spec = buildings.plan(fs_ring, {"class": "fire_station", "amenity": "fire_station", "height": 5.5}, 0, *self.MUNICH)
        self.assertTrue(fs_spec.de_fire_station)
        self.assertEqual(fs_spec.de_fascia_label, "Feuerwehr")
        P_f, _uv_f, _T_f, M_f, mats_f, C_f = buildings.build([(fs_spec, 0.0, 0.0)], lite=False)
        self.assertEqual(mats_f, buildings.MATERIALS)
        red_bays = (C_f[:, 0] >= 155) & (C_f[:, 1] <= 45) & (C_f[:, 2] <= 45)
        self.assertTrue(red_bays.any(), "expected red fire-station bay doors")


class LandmarksPlannerAndBakeTest(unittest.TestCase):
    def setUp(self):
        self.munich = geodesy.EnuFrame(48.1372, 11.5755)
        self.paris = geodesy.EnuFrame(48.8566, 2.3522)

    def test_plan_landmarks_detection_clearances_bake_and_border_isolation(self):
        box = (0.0, 0.0, 256.0, 256.0)
        road = ("r1", SimpleNamespace(width=6.0, cls="residential"), np.array([[0.0, 50.0, 0.0], [250.0, 50.0, 0.0]]), None)

        church_spec = buildings.Spec(
            ring=_rect(30.0, 70.0, 24.0, 12.0),
            floors=1, floor_h=8.0, height=10.0, roof="gabled",
            cls="church", steeple="onion", seed=0.2, min_h=0.0, de_bell_tower=True,
        )
        fire_spec = buildings.Spec(
            ring=_rect(80.0, 70.0, 18.0, 10.0),
            floors=1, floor_h=5.0, height=5.0, roof="flat",
            cls="fire_station", seed=0.4, min_h=0.0,
        )
        barn_spec = buildings.Spec(
            ring=_rect(130.0, 70.0, 16.0, 10.0),
            floors=1, floor_h=5.5, height=5.5, roof="gabled",
            cls="barn", seed=0.6, min_h=0.0,
        )
        items = [(church_spec, 0.0, 0.0), (fire_spec, 0.0, 0.0), (barn_spec, 0.0, 0.0)]

        infra = _make_features(
            self.munich,
            "infrastructure",
            [
                ("mp_1", mapgeom.POINT, "maypole", [[45.0, 35.0]], {"man_made": "maypole"}, "Maibaum"),
                ("ft_1", mapgeom.POINT, "fountain", [[75.0, 32.0]], {"amenity": "fountain"}, "Dorfbrunnen"),
                ("wc_1", mapgeom.POINT, "wayside_cross", [[110.0, 38.0]], {"historic": "wayside_cross"}, "Feldkreuz"),
                ("bs_noshelter", mapgeom.POINT, "bus_stop", [[145.0, 46.0]], {"highway": "bus_stop", "shelter": "no"}, "Dorfplatz"),
                ("bs_shelter", mapgeom.POINT, "bus_stop", [[175.0, 46.0]], {"highway": "bus_stop", "shelter": "yes"}, "Kirche"),
                ("silo_1", mapgeom.POINT, "silo", [[195.0, 80.0]], {"man_made": "silo"}, ""),
                # Too close to road (< 1.2 m from road edge at y=53) -> must be skipped
                ("mp_road", mapgeom.POINT, "maypole", [[210.0, 51.0]], {"man_made": "maypole"}, "Bad"),
            ],
        )
        land = _make_features(
            self.munich,
            "land_use",
            [
                ("cem_1", mapgeom.POLYGON, "cemetery", [[20.0, 120.0], [60.0, 120.0], [60.0, 160.0], [20.0, 160.0], [20.0, 120.0]], {"landuse": "cemetery"}, "Friedhof"),
            ],
        )
        md = _FakeMD({"infrastructure": infra, "land_use": land})

        p1 = landmarks_de.plan_landmarks(md, self.munich, box, items, [road], _flat_ground)
        p2 = landmarks_de.plan_landmarks(md, self.munich, box, items, [road], _flat_ground)
        self.assertEqual(p1.church_bells, p2.church_bells)
        self.assertEqual(p1.prop_rows, p2.prop_rows)

        # Church bells
        self.assertEqual(len(p1.church_bells), 1)
        self.assertEqual(len(p1.church_bells[0]), 4)
        self.assertGreater(p1.church_bells[0][3], 100.0)

        # Fire station treated (bay doors now rendered by landmark_mesh.py, not landmarks_de.fire_doors)
        self.assertTrue(fire_spec.de_fire_station)
        self.assertEqual(fire_spec.de_fascia_label, "Feuerwehr")
        self.assertFalse(hasattr(p1, "fire_doors"))
        self.assertGreater(len(p1.fire_stations), 0)

        # Bus stop H sign: only the stop lacking a shelter
        self.assertEqual(len(p1.bus_signs), 1)
        self.assertEqual(p1.bus_signs[0].name, "Dorfplatz")
        self.assertGreaterEqual(abs(float(p1.bus_signs[0].xy[1]) - 50.0), 3.0 + 1.2 - 1e-6)

        # Maypole (bad one on road filtered out), fountain, wayside cross, cemetery, barn, silo
        self.assertEqual(len(p1.maypoles), 1)
        self.assertEqual(len(p1.fountains), 1)
        self.assertEqual(len(p1.wayside_crosses), 1)
        self.assertEqual(len(p1.cemeteries), 1)
        self.assertGreater(len(p1.cemeteries[0].wall_segments), 0)
        self.assertGreater(len(p1.cemeteries[0].headstones), 0)
        self.assertEqual(p1.barns, 1)
        self.assertEqual(p1.silos, 1)

        # Forest prop rows: 8 elements, valid groups already in trees.lua
        valid_groups = _trees_lua_groups()
        self.assertGreater(len(p1.prop_rows), 0)
        for row in p1.prop_rows:
            self.assertEqual(len(row), 8)
            self.assertIn(row[0], valid_groups)

        # Bake into placement._MeshBuilder
        mb = placement._MeshBuilder(["bne_sign_metal"], origin=(0.0, 0.0, 0.0))
        res_bake = landmarks_de.bake(mb, p1, _flat_ground)
        self.assertIsNone(res_bake)
        self.assertFalse(mb.empty())

        # Bake into duck-typed .prism/.quad builder
        calls = {"prism": 0, "quad": 0}
        class _DuckMB:
            def prism(self, *a, **kw): calls["prism"] += 1
            def quad(self, *a, **kw): calls["quad"] += 1
        self.assertIsNone(landmarks_de.bake(_DuckMB(), p1, _flat_ground))
        self.assertGreater(calls["prism"], 10)
        self.assertGreater(calls["quad"], 5)

        # Border isolation: France emits zero landmarks
        p_fr = landmarks_de.plan_landmarks(md, self.paris, box, items, [road], _flat_ground)
        self.assertFalse(p_fr.has_any)
        self.assertEqual(p_fr.prop_rows, [])
        self.assertEqual(p_fr.church_bells, [])


class DeFencesTest(unittest.TestCase):
    def setUp(self):
        self.munich = geodesy.EnuFrame(48.1372, 11.5755)
        self.baltimore = geodesy.EnuFrame(39.2834, -76.5934)

    def test_de_property_boundaries_and_yard_dedup(self):
        box = (0.0, 0.0, 120.0, 120.0)
        feats = _make_features(
            self.munich,
            "infrastructure",
            [
                ("f_wood", mapgeom.LINE, "fence", [[10.0, 20.0], [30.0, 20.0]], {"barrier": "fence", "fence_type": "wood"}, ""),
                ("f_iron", mapgeom.LINE, "fence", [[10.0, 35.0], [30.0, 35.0]], {"barrier": "fence", "fence_type": "railings"}, ""),
                ("f_slats", mapgeom.LINE, "fence", [[10.0, 50.0], [30.0, 50.0]], {"barrier": "fence", "fence_type": "slats"}, ""),
                ("h_1", mapgeom.LINE, "hedge", [[10.0, 65.0], [30.0, 65.0]], {"barrier": "hedge"}, ""),
                ("w_1", mapgeom.LINE, "wall", [[10.0, 80.0], [30.0, 80.0]], {"barrier": "wall"}, ""),
            ],
        )
        got = fences.rows(self.munich, lambda _k: feats, box, _flat_elev)
        groups = {r[0] for r in got}
        self.assertIn("fr_fence_wood", groups)
        self.assertIn("fr_fence_iron", groups)
        self.assertIn("fr_fence_slats", groups)
        self.assertIn("de_hedge", groups)
        self.assertIn("fr_fence_dark_stone", groups)

        # Avoid doubles within 2 m of de_street_enhancer.placement yard fences
        yard_rows = [["fr_fence_wood", x, 20.0, 500.0, 0.0, 1.0, 1.16, 0.0] for x in np.linspace(10.0, 30.0, 12)]
        got_dedup = fences.rows(self.munich, lambda _k: feats, box, _flat_elev, de_yard_rows=yard_rows)
        self.assertFalse(any(abs(r[2] - 20.0) < 0.5 for r in got_dedup), "yard fence within 2 m must suppress mapped wood fence")
        self.assertTrue(any(r[0] == "de_hedge" for r in got_dedup))

        # Outside DE (Baltimore US): plain fence/hedge/wall do NOT emit DE rows
        us_feats = _make_features(
            self.baltimore,
            "infrastructure",
            [
                ("f_us", mapgeom.LINE, "fence", [[10.0, 20.0], [30.0, 20.0]], {"barrier": "fence", "fence_type": "wood"}, ""),
                ("h_us", mapgeom.LINE, "hedge", [[10.0, 65.0], [30.0, 65.0]], {"barrier": "hedge"}, ""),
            ],
        )
        self.assertEqual(fences.rows(self.baltimore, lambda _k: us_feats, box, _flat_elev), [])


class VillageWavAssetsTest(unittest.TestCase):
    def test_wav_files_valid_riff_and_expected_duration(self):
        sound_dir = os.path.join(REPO_ROOT, "mod", "beamng_earth", "levels", "beamng_earth", "art", "sound")
        bell_p = os.path.join(sound_dir, "church_bell.wav")
        cobble_p = os.path.join(sound_dir, "cobble_roll_loop.wav")
        self.assertTrue(os.path.exists(bell_p))
        self.assertTrue(os.path.exists(cobble_p))

        with wave.open(bell_p, "rb") as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getsampwidth(), 2)
            self.assertEqual(w.getframerate(), 44100)
            dur = w.getnframes() / float(w.getframerate())
            self.assertGreaterEqual(dur, 2.0)
            self.assertLessEqual(dur, 4.0)
            raw = w.readframes(min(4410, w.getnframes()))
            samples = struct.unpack(f"<{len(raw) // 2}h", raw)
            self.assertGreater(max(abs(s) for s in samples), 1000)

        with wave.open(cobble_p, "rb") as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getsampwidth(), 2)
            self.assertEqual(w.getframerate(), 44100)
            dur = w.getnframes() / float(w.getframerate())
            self.assertGreaterEqual(dur, 1.5)
            self.assertLessEqual(dur, 2.0)
            raw = w.readframes(w.getnframes())
            samples = struct.unpack(f"<{len(raw) // 2}h", raw)
            self.assertGreater(max(abs(s) for s in samples), 1000)
            # Seamless loop boundary check
            self.assertLess(abs(samples[-1] - samples[0]), 600)


if __name__ == "__main__":
    unittest.main()
