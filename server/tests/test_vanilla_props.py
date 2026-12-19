"""Unit tests for server/vanilla_props.py (GPU-instanced BeamNG Forest props)."""
from __future__ import annotations

import pathlib
import sys
import time
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

import vanilla_props as vp  # noqa: E402


def _make_road(x0, y0, x1, y1, width=7.0, cls="residential", z=10.0):
    return {
        "class": cls,
        "width": width,
        "pts": [(x0, y0, z), (x1, y1, z)],
    }


def _make_building(cx, cy, half=6.0):
    return {
        "ring_xy": [
            (cx - half, cy - half),
            (cx + half, cy - half),
            (cx + half, cy + half),
            (cx - half, cy + half),
        ]
    }


def test_verified_paths_exist_in_installed_beamng_zips():
    """Every catalog shapeFile must exist in the installed BeamNG.drive level zip."""
    base = pathlib.Path("/home/colin/.local/share/Steam/steamapps/common/BeamNG.drive/content/levels")
    if not base.exists():
        return  # CI host without BeamNG installed
    zips = {}
    try:
        for pid, shape in vp.PROP_CATALOG.items():
            assert shape.startswith("/levels/"), f"{pid}: bad prefix {shape}"
            rel = shape.lstrip("/")
            level = rel.split("/")[1]
            zp = base / f"{level}.zip"
            assert zp.exists(), f"{pid}: archive missing: {zp}"
            if level not in zips:
                zips[level] = set(zipfile.ZipFile(zp).namelist())
            assert rel in zips[level], f"{pid}: {rel} missing in {zp.name}"
    finally:
        pass


def test_region_specific_prop_selection():
    roads = [
        _make_road(0, 0, 260, 0, width=6.5, cls="residential"),
        _make_road(0, 40, 260, 40, width=6.5, cls="residential"),
    ]
    blds = [_make_building(30, -25), _make_building(90, -25), _make_building(150, -25)]
    bbox = (-50, -100, 300, 100)

    dach = vp.build_tile_vanilla_props(roads, buildings=blds, region_id="dach", tile_bbox=bbox, tile_key="t1")
    balkan = vp.build_tile_vanilla_props(roads, buildings=blds, region_id="balkan_med", tile_bbox=bbox, tile_key="t1")
    na = vp.build_tile_vanilla_props(roads, buildings=blds, region_id="north_america", tile_bbox=bbox, tile_key="t1")
    mena_rural = vp.build_tile_vanilla_props(
        [_make_road(0, 0, 300, 0, width=6.0, cls="secondary")],
        buildings=[],
        region_id="levant_mena",
        biome="arid_limestone",
        tile_bbox=(-50, -100, 350, 100),
        tile_key="t_arid",
    )

    assert len(dach) > 0 and all("/italy/" in r["shape"] or "/east_coast_usa/" in r["shape"] for r in dach)
    assert len(balkan) > 0 and any("/italy/" in r["shape"] for r in balkan)
    assert len(na) > 0 and all("/west_coast_usa/" in r["shape"] or "/east_coast_usa/" in r["shape"] for r in na)
    assert len(mena_rural) > 0 and all(
        ("/johnson_valley/" in r["shape"] or "/Utah/" in r["shape"]) for r in mena_rural
    )


def test_strict_road_and_building_exclusion():
    road = _make_road(0, 0, 260, 0, width=8.0, cls="residential", z=10.0)
    # Place buildings on both sides of the road
    blds = [_make_building(x, y, half=5.0) for x in range(20, 250, 25) for y in (-10.0, 10.0)]
    rows = vp.build_tile_vanilla_props(
        [road],
        buildings=blds,
        ground_fn=lambda x, y: 10.0,
        region_id="dach",
        tile_bbox=(-50, -80, 300, 80),
        tile_key="excl",
    )
    hw = 4.0
    for r in rows:
        # Must be >= 2.5 m outside carriageway edge
        dist_from_edge = abs(r["y"]) - hw
        assert dist_from_edge >= vp.MIN_URBAN_CLEARANCE_M - 1e-3, f"too close to road: {r}"
        # Must not be inside any building ring
        for b in blds:
            ring = b["ring_xy"]
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            inside = min(xs) <= r["x"] <= max(xs) and min(ys) <= r["y"] <= max(ys)
            assert not inside, f"inside building: {r}"


def test_fast_lane_skip_and_perf_budget():
    roads = [_make_road(0, i * 35.0, 250, i * 35.0, width=6.5, cls="residential") for i in range(6)]
    blds = [_make_building(x, y, half=4.5) for x in range(20, 240, 40) for y in (15.0, 50.0, 85.0)]
    bbox = (-20, -40, 280, 220)

    assert vp.build_tile_vanilla_props(roads, buildings=blds, region_id="dach", fast_lane=True, tile_bbox=bbox) == []
    assert vp.build_tile_vanilla_props(roads, buildings=blds, region_id="dach", de_fast=True, tile_bbox=bbox) == []

    t0 = time.perf_counter()
    rows = vp.build_tile_vanilla_props(
        roads,
        buildings=blds,
        ground_fn=lambda x, y: 0.0,
        region_id="dach",
        tile_bbox=bbox,
        tile_key="perf",
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert dt_ms < 10.0, f"vanilla props too slow: {dt_ms:.2f} ms"
    urban_count = sum(1 for r in rows if r["kind"] == "urban")
    rural_count = sum(1 for r in rows if r["kind"] == "rural")
    assert urban_count <= vp.MAX_URBAN_PROPS
    assert rural_count <= vp.MAX_RURAL_PROPS


def test_determinism_and_z_delta_rejection():
    roads = [_make_road(0, 0, 240, 0, width=6.0, cls="residential", z=10.0)]
    blds = [_make_building(30, -30), _make_building(90, -30), _make_building(150, -30)]
    r1 = vp.build_tile_vanilla_props(roads, buildings=blds, ground_fn=lambda x, y: 10.5, region_id="north_america", tile_key="det")
    r2 = vp.build_tile_vanilla_props(roads, buildings=blds, ground_fn=lambda x, y: 10.5, region_id="north_america", tile_key="det")
    assert r1 == r2 and len(r1) > 0

    # Steep slope > 1.2 m delta must reject placement
    steep = vp.build_tile_vanilla_props(roads, buildings=blds, ground_fn=lambda x, y: 15.0, region_id="north_america", tile_key="det")
    assert steep == []


class TestVanillaProps(unittest.TestCase):
    def test_verified_paths_exist_in_installed_beamng_zips(self):
        test_verified_paths_exist_in_installed_beamng_zips()

    def test_region_specific_prop_selection(self):
        test_region_specific_prop_selection()

    def test_strict_road_and_building_exclusion(self):
        test_strict_road_and_building_exclusion()

    def test_fast_lane_skip_and_perf_budget(self):
        test_fast_lane_skip_and_perf_budget()

    def test_determinism_and_z_delta_rejection(self):
        test_determinism_and_z_delta_rejection()


if __name__ == "__main__":
    unittest.main()
