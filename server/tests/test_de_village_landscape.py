"""Tests for DE cultural landscape, DE:620 rural/federal guide posts, DE lamp mounts,
DE:201 crossings, stream banks/bridges, hop gardens, and generated .dae assets."""

import json
import math
import os
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

os.environ.setdefault(
    "BNE_REGIONAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "regional"),
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import borderfixtures  # noqa: E402
import build_de_village_props as prop_builder  # noqa: E402
import citylamps  # noqa: E402
import delineatorprofiles  # noqa: E402
import delineators  # noqa: E402
import furniture  # noqa: E402
import geodesy  # noqa: E402
import mapgeom  # noqa: E402
import poleprofiles  # noqa: E402
import roads  # noqa: E402
from de_street_enhancer import landscape_de  # noqa: E402

HALLERTAU = borderfixtures.SCHROBENHAUSEN  # (48.561, 11.262) in Bavaria, inside regional fixture
SALZBURG = (47.8095, 13.0550)
PARIS = (48.8566, 2.3522)

COLLADA_NS = {"c": "http://www.collada.org/2005/11/COLLADASchema"}


def setUpModule():
    borderfixtures.require()


def _flat_ground(x, y):
    return np.full(len(x), 420.0, dtype=np.float64)


def _poly_features(frame, layer, polys, *, cls_list=None, sub_list=None, crop_list=None, tags_list=None, ids=None):
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    for ring in polys:
        pts = np.asarray(ring, dtype=np.float64)
        la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(len(pts), dtype=np.float64))
        lonlat_parts.append(np.column_stack([np.asarray(lo, dtype=np.float64), np.asarray(la, dtype=np.float64)]))
        coord_off.append(coord_off[-1] + len(pts))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
    n = len(polys)
    attrs = {}
    if cls_list is not None:
        attrs["class"] = np.array(cls_list, dtype=object)
    if sub_list is not None:
        attrs["subtype"] = np.array(sub_list, dtype=object)
    if crop_list is not None:
        attrs["crop"] = np.array(crop_list, dtype=object)
    if tags_list is not None:
        attrs["tags"] = np.array([json.dumps(t) if isinstance(t, dict) else t for t in tags_list], dtype=object)
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.POLYGON, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts) if lonlat_parts else np.zeros((0, 2), dtype=np.float64),
        attrs=attrs,
        rules={},
    )


def _line_features(frame, layer, lines, *, cls_list=None, sub_list=None, tags_list=None, bridge_list=None, ids=None):
    lonlat_parts = []
    coord_off = [0]
    ring_off = [0]
    part_off = [0]
    for ln in lines:
        pts = np.asarray(ln, dtype=np.float64)
        la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(len(pts), dtype=np.float64))
        lonlat_parts.append(np.column_stack([np.asarray(lo, dtype=np.float64), np.asarray(la, dtype=np.float64)]))
        coord_off.append(coord_off[-1] + len(pts))
        ring_off.append(ring_off[-1] + 1)
        part_off.append(part_off[-1] + 1)
    n = len(lines)
    attrs = {}
    if cls_list is not None:
        attrs["class"] = np.array(cls_list, dtype=object)
    if sub_list is not None:
        attrs["subtype"] = np.array(sub_list, dtype=object)
    if tags_list is not None:
        attrs["tags"] = np.array([json.dumps(t) if isinstance(t, dict) else t for t in tags_list], dtype=object)
    if bridge_list is not None:
        attrs["bridge"] = np.array(bridge_list, dtype=object)
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.LINE, dtype=np.uint8),
        part_off=np.array(part_off, dtype=np.int64),
        ring_off=np.array(ring_off, dtype=np.int64),
        coord_off=np.array(coord_off, dtype=np.int64),
        lonlat=np.concatenate(lonlat_parts) if lonlat_parts else np.zeros((0, 2), dtype=np.float64),
        attrs=attrs,
        rules={},
    )


def _point_features(frame, layer, pts_tags, *, cls_name="level_crossing", ids=None):
    n = len(pts_tags)
    pts = np.array([[x, y] for x, y, _ in pts_tags], dtype=np.float64)
    la, lo, _ = frame.enu_to_geodetic(pts[:, 0], pts[:, 1], np.zeros(n, dtype=np.float64))
    lonlat = np.column_stack([np.asarray(lo, dtype=np.float64), np.asarray(la, dtype=np.float64)])
    return mapgeom.Features(
        layer=layer,
        ids=np.array(ids or [f"{layer}_{i}" for i in range(n)], dtype=object),
        kind=np.full(n, mapgeom.POINT, dtype=np.uint8),
        part_off=np.arange(n + 1, dtype=np.int64),
        ring_off=np.arange(n + 1, dtype=np.int64),
        coord_off=np.arange(n + 1, dtype=np.int64),
        lonlat=lonlat,
        attrs={
            "class": np.array([cls_name] * n, dtype=object),
            "tags": np.array([json.dumps(t) for _, _, t in pts_tags], dtype=object),
        },
        rules={},
    )


def _fake_md(layers_by_name):
    def cell(key, layers=(), kind="demand"):
        return types.SimpleNamespace(
            layers={name: layers_by_name.get(name) for name in layers}
        )
    return types.SimpleNamespace(cell=cell)


class HopGardenTest(unittest.TestCase):
    def test_crop_hop_polygon_produces_deterministic_pole_grid_and_strings(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = (0.0, 0.0, 256.0, 256.0)
        poly = [(40.0, 40.0), (140.0, 40.0), (140.0, 120.0), (40.0, 120.0), (40.0, 40.0)]
        lu = _poly_features(
            frame,
            "land_use",
            [poly],
            cls_list=["farmland"],
            tags_list=[{"landuse": "farmland", "crop": "hop"}],
            ids=["hop_field_1"],
        )
        md = _fake_md({"land_use": lu})
        rows = landscape_de.plan_hop_gardens(md, frame, box, _flat_ground)
        poles = [r for r in rows if r[0] == "de_hop_pole"]
        strings = [r for r in rows if r[0] == "de_hop_string"]
        self.assertGreater(len(poles), 300)
        self.assertGreater(len(strings), 250)
        for r in rows:
            self.assertEqual(len(r), 8)
            self.assertEqual(r[5], 1.0)
            self.assertEqual(r[6], 8.0)
            self.assertEqual(r[3], 420.0)
            self.assertTrue(40.0 <= r[1] <= 140.0 and 40.0 <= r[2] <= 120.0)

        # Verify ~2.1 m along x 8.0 m across grid spacing.
        xs_by_y = {}
        for r in poles:
            xs_by_y.setdefault(round(r[2], 1), []).append(r[1])
        ys_sorted = sorted(xs_by_y)
        np.testing.assert_allclose(np.diff(ys_sorted), landscape_de.HOP_ACROSS_M, atol=0.05)
        first_row = sorted(xs_by_y[ys_sorted[0]])
        np.testing.assert_allclose(np.diff(first_row), landscape_de.HOP_ALONG_M, atol=0.05)

        # Deterministic across repeated calls and reversed polygon winding.
        self.assertEqual(rows, landscape_de.plan_hop_gardens(md, frame, box, _flat_ground))
        lu_rev = _poly_features(
            frame,
            "land_use",
            [poly[::-1]],
            cls_list=["hops"],
            ids=["hop_field_1"],
        )
        self.assertEqual(rows, landscape_de.plan_hop_gardens(_fake_md({"land_use": lu_rev}), frame, box, _flat_ground))

    def test_hop_garden_tile_split_and_border_isolation(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        poly = [(80.0, 60.0), (170.0, 60.0), (170.0, 140.0), (80.0, 140.0), (80.0, 60.0)]
        lu = _poly_features(frame, "land_use", [poly], cls_list=["hop"], ids=["hop_split"])
        md = _fake_md({"land_use": lu})
        whole = landscape_de.plan_hop_gardens(md, frame, (0.0, 0.0, 256.0, 256.0), _flat_ground)
        left = landscape_de.plan_hop_gardens(md, frame, (0.0, 0.0, 128.0, 256.0), _flat_ground)
        right = landscape_de.plan_hop_gardens(md, frame, (128.0, 0.0, 256.0, 256.0), _flat_ground)
        self.assertEqual(sorted(whole), sorted(left + right))

        for foreign in (SALZBURG, PARIS):
            f_fr = geodesy.EnuFrame(*foreign)
            lu_f = _poly_features(f_fr, "land_use", [poly], cls_list=["hop"], ids=["hop_foreign"])
            self.assertEqual(landscape_de.plan_hop_gardens(_fake_md({"land_use": lu_f}), f_fr, (0.0, 0.0, 256.0, 256.0), _flat_ground), [])


class StreamBankAndBridgeTest(unittest.TestCase):
    def test_stream_polyline_emits_two_banks_at_4m_spacing(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = (0.0, 0.0, 256.0, 256.0)
        stream = _line_features(
            frame,
            "water",
            [[(20.0, 120.0), (180.0, 120.0)]],
            cls_list=["stream"],
            sub_list=["stream"],
            ids=["stream_1"],
        )
        rows = landscape_de.plan_stream_banks(_fake_md({"water": stream}), frame, box, _flat_ground)
        banks = [r for r in rows if r[0] == "de_stream_bank"]
        north = sorted([r for r in banks if r[2] > 120.0], key=lambda r: r[1])
        south = sorted([r for r in banks if r[2] < 120.0], key=lambda r: r[1])
        self.assertEqual(len(north), 40)
        self.assertEqual(len(south), 40)
        np.testing.assert_allclose(np.diff([r[1] for r in north]), 4.0, atol=0.02)
        np.testing.assert_allclose(np.diff([r[1] for r in south]), 4.0, atol=0.02)
        np.testing.assert_allclose([r[2] for r in north], 120.0 + landscape_de.STREAM_BANK_OFFSET_M, atol=0.02)
        np.testing.assert_allclose([r[2] for r in south], 120.0 - landscape_de.STREAM_BANK_OFFSET_M, atol=0.02)

    def test_bridge_over_stream_emits_railed_bridge_props_and_clears_bank(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = (0.0, 0.0, 256.0, 256.0)
        water = _line_features(
            frame,
            "water",
            [[(20.0, 120.0), (220.0, 120.0)]],
            cls_list=["stream"],
            sub_list=["stream"],
            ids=["stream_cross"],
        )
        road = _line_features(
            frame,
            "roads",
            [[(120.0, 104.0), (120.0, 136.0)]],
            cls_list=["secondary"],
            sub_list=["road"],
            tags_list=[{"highway": "secondary", "bridge": "yes"}],
            bridge_list=["yes"],
            ids=["bridge_1"],
        )
        rows = landscape_de.plan_stream_banks(_fake_md({"water": water, "roads": road}), frame, box, _flat_ground)
        bridges = [r for r in rows if r[0] == "de_stream_bridge"]
        banks = [r for r in rows if r[0] == "de_stream_bank"]
        self.assertGreaterEqual(len(bridges), 4)
        self.assertTrue(all(r[6] == landscape_de.STREAM_BRIDGE_HEIGHT_M for r in bridges))
        # Both sides of the bridge road (west < 120, east > 120).
        self.assertTrue(any(r[1] < 120.0 for r in bridges))
        self.assertTrue(any(r[1] > 120.0 for r in bridges))
        # Banks skip directly under the bridge crossing.
        self.assertFalse(any(math.hypot(r[1] - 120.0, r[2] - 120.0) < 4.5 for r in banks))

        # Border isolation.
        f_fr = geodesy.EnuFrame(*PARIS)
        w_fr = _line_features(f_fr, "water", [[(20.0, 120.0), (180.0, 120.0)]], cls_list=["stream"], sub_list=["stream"])
        self.assertEqual(landscape_de.plan_stream_banks(_fake_md({"water": w_fr}), f_fr, box, _flat_ground), [])


class DeStvo201Test(unittest.TestCase):
    def test_level_crossing_in_de_emits_rrcross_eu_and_flash(self):
        frame = geodesy.EnuFrame(*HALLERTAU)
        box = (0.0, 0.0, 256.0, 256.0)
        road = _line_features(
            frame,
            "roads",
            [[(120.0, 20.0), (120.0, 230.0)]],
            cls_list=["secondary"],
            sub_list=["road"],
            tags_list=[{"highway": "secondary"}],
            ids=["r_xing"],
        )
        rail = _line_features(
            frame,
            "railways",
            [[(20.0, 120.0), (220.0, 120.0)]],
            cls_list=["rail"],
            sub_list=["rail"],
            tags_list=[{"railway": "rail"}],
            ids=["t_xing"],
        )
        infra = _point_features(
            frame,
            "infrastructure",
            [(120.0, 120.0, {"railway": "level_crossing", "crossing:light": "yes"})],
            ids=["lc_1"],
        )
        md = _fake_md({"roads": road, "railways": rail, "infrastructure": infra})
        rows = landscape_de.plan_de_stvo201(md, frame, box, _flat_ground)
        crosses = [r for r in rows if r[0] == "rrcross_eu"]
        flashes = [r for r in rows if r[0] == "rrflash_eu"]
        self.assertEqual(len(crosses), 2, "both approaches receive DE:201 St. Andrew's cross")
        self.assertEqual(len(flashes), 2, "lit crossing receives rrflash_eu warning heads")
        ys = sorted(r[2] for r in crosses)
        self.assertLess(ys[0], 120.0 - 4.0)
        self.assertGreater(ys[1], 120.0 + 4.0)

        # Suppressed when generic crossing kit already placed rows there.
        suppressed = landscape_de.plan_de_stvo201(md, frame, box, _flat_ground, existing_props=rows)
        self.assertEqual(suppressed, [])

        # Outside DE: no DE:201 rows.
        f_at = geodesy.EnuFrame(*SALZBURG)
        md_at = _fake_md({
            "roads": _line_features(f_at, "roads", [[(120.0, 20.0), (120.0, 230.0)]], cls_list=["secondary"], sub_list=["road"]),
            "infrastructure": _point_features(f_at, "infrastructure", [(120.0, 120.0, {"railway": "level_crossing"})]),
        })
        self.assertEqual(landscape_de.plan_de_stvo201(md_at, f_at, box, _flat_ground), [])


class De620DelineatorsAndLampsTest(unittest.TestCase):
    def test_de620_allows_rural_trunk_and_links_at_50m_spacing(self):
        box = (-20.0, -200.0, 1020.0, 200.0)
        for cls, link in (("primary", False), ("trunk", False), ("motorway", True), ("trunk", True)):
            spec = roads.Spec(7.0, "paved", False, cls, False, link=link)
            rr = [(f"{cls}_{link}", spec, np.array([[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0]]), 11.2)]
            rows = delineators.place(rr, box, lambda *_: "DE", [(rr[0][0], 3.5, rr[0][2])])
            self.assertEqual(len(rows), 40, f"{cls} link={link}")
            self.assertTrue(all(r[0] == "eu_marker_de" for r in rows))
            for side in (-1, 1):
                xs = sorted(r[1] for r in rows if side * r[2] > 0)
                self.assertEqual(len(xs), 20)
                np.testing.assert_allclose(np.diff(xs), 50.0, atol=0.02)

        # Urban trunk / urban motorway_link stay excluded.
        urban_trunk = ("ut", roads.Spec(7.0, "paved", True, "trunk", False), np.array([[0.0, 0.0, 0.0], [500.0, 0.0, 0.0]]), 11.2)
        self.assertEqual(delineators.place([urban_trunk], box, lambda *_: "DE", []), [])

        # Default --regional-poles="europe" carries delineator profile version.
        self.assertIn(delineatorprofiles.VERSION, poleprofiles.geographic_profile("europe")[2])

    def test_citylamps_localizes_de_lamp_mount_variants(self):
        rows = [
            ["streetlight_straight_mast", 100.0, 120.0, 10.0, 90.0, 1.0, 12.25, 0.0],
            ["streetlight_double_arm", 130.0, 120.0, 10.0, 0.0, 1.0, 13.76, 0.0],
            ["streetlight_high_mast", 160.0, 120.0, 10.0, 0.0, 1.0, 18.03, 0.0],
        ]
        de_rows = citylamps.localize(rows, lambda x, y, z: "DE")
        self.assertEqual(de_rows[0][0], "eu_lamp_steel")
        self.assertEqual(de_rows[0][4], 0.0, "straight_mast -Y arm rotated -90 deg to +X")
        self.assertEqual(de_rows[1][0], "eu_lamp_steel")
        self.assertEqual(de_rows[2][0], "streetlight_high_mast")

        # Straight-mast luminaire lens still projects toward the road (+X at yaw 0).
        lenses = [r for r in furniture.lamp_lenses(de_rows[:1]) if r[0] == "lamplens"]
        self.assertEqual(len(lenses), 1)
        self.assertGreater(lenses[0][1], de_rows[0][1])

        # Non-DE country keeps straight_mast / double_arm intact.
        fr_rows = citylamps.localize(rows, lambda x, y, z: "FR")
        self.assertEqual([r[0] for r in fr_rows], [r[0] for r in rows])


class GeneratedAssetsTest(unittest.TestCase):
    def test_de_village_daes_and_materials_are_valid_and_under_200_tris(self):
        out_dir = ROOT / "mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/de_village"
        mats = json.loads((out_dir / "main.materials.json").read_text(encoding="utf-8"))
        for fname in (
            "bne_de_hop_pole.dae",
            "bne_de_hop_string.dae",
            "bne_de_stream_bank.dae",
            "bne_de_stream_bridge.dae",
        ):
            p = out_dir / fname
            self.assertTrue(p.exists(), fname)
            tree = ET.parse(p)
            up = tree.find(".//c:up_axis", COLLADA_NS)
            self.assertEqual(up.text, "Z_UP")
            for m in tree.findall(".//c:material", COLLADA_NS):
                self.assertIn(m.get("name"), mats)
            for fa in tree.findall(".//c:float_array", COLLADA_NS):
                vals = np.fromstring(fa.text or "", sep=" ")
                self.assertTrue(np.isfinite(vals).all())
                self.assertEqual(len(vals), int(fa.get("count")))
            for geom in tree.findall(".//c:geometry", COLLADA_NS):
                pos_arr = geom.find(".//c:float_array", COLLADA_NS)
                vcount = int(pos_arr.get("count")) // 3
                tris = geom.findall(".//c:triangles", COLLADA_NS)
                tri_total = sum(int(t.get("count")) for t in tris)
                self.assertGreater(tri_total, 0)
                self.assertLess(tri_total, 200, fname)
                for t in tris:
                    ix = np.fromstring(t.find("c:p", COLLADA_NS).text or "", sep=" ", dtype=int)
                    self.assertTrue(np.all((ix >= 0) & (ix < vcount)))

        with tempfile.TemporaryDirectory() as tmp:
            counts = prop_builder.write_assets(tmp)
            self.assertEqual(set(counts), {
                "bne_de_hop_pole.dae",
                "bne_de_hop_string.dae",
                "bne_de_stream_bank.dae",
                "bne_de_stream_bridge.dae",
            })
            self.assertTrue(all(0 < c < 200 for c in counts.values()))


if __name__ == "__main__":
    unittest.main()
