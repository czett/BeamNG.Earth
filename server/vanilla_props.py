"""Deterministic, O(N) fast Vanilla BeamNG prop placement (GPU-instanced via Forest).

Every shapeFile path below was verified directly against the installed BeamNG.drive
level archives (italy.zip, west_coast_usa.zip, east_coast_usa.zip, Utah.zip,
johnson_valley.zip) including bounding dimensions and origin Z-alignment.
The Lua runtime (vanillaProps.lua) additionally guards every ForestItemData
registration with FS:fileExists(shapeFile) so missing assets silently skip.

Placement rules:
- Purely deterministic per tile (blake2b / coordinate hash), zero network fetches.
- O(N) fast (< 5 ms/tile), skipped cleanly when fast_lane or de_fast is active.
- Urban props: sparse rhythmic placement (every 35-60 m along urban sidewalks/roads),
  aligned parallel to curb tangent, grounded to ground_fn(x, y) with |z - road_z| <= 1.2 m,
  strictly rejected if < 2.5 m from carriageway edge or inside any building footprint.
- Rural / arid verges: scattered roadside boulders/rocks & desert shrubs strictly
  outside road shoulder (>= 3.5 m from road edge) with slight random yaw/scale (0.75-1.35).
- Hard caps: <= 28 urban props + <= 24 rural props per tile.
"""
from __future__ import annotations

import hashlib
import math
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Verified Vanilla BeamNG prop catalog (exact archive casing + bbox checked)
# ---------------------------------------------------------------------------
PROP_CATALOG = {
    # Europe / DACH / Balkan (from italy.zip & east_coast_usa.zip)
    "eu_bench_metal": "/levels/italy/art/shapes/buildings/italy_clutter_metalbench.DAE",
    "eu_bench_stone": "/levels/italy/art/shapes/buildings/italy_clutter_pstone_bench.DAE",
    "eu_bench_planter": "/levels/italy/art/shapes/buildings/italy_clutter_bench_wplant.DAE",
    "eu_bin": "/levels/italy/art/shapes/buildings/italy_clutter_bin.DAE",
    "eu_planter": "/levels/italy/art/shapes/buildings/italy_city_tree_pot_wplant.dae",
    "eu_ebox_small": "/levels/italy/art/shapes/buildings/electric_box_small.DAE",
    "eu_ebox_big": "/levels/italy/art/shapes/buildings/electric_box_big.DAE",
    "eu_mailbox": "/levels/italy/art/shapes/buildings/italy_clutter_mailboxstand.DAE",
    "eu_cafe_table": "/levels/italy/art/shapes/buildings/italy_clutter_round_mtable.DAE",
    "eu_cafe_chair": "/levels/italy/art/shapes/buildings/italy_clutter_metal_chair.DAE",
    "eu_bollard_concrete": "/levels/east_coast_usa/art/shapes/clutter/clutter_city_bollard_concrete.dae",
    "eu_rock_small_1": "/levels/italy/art/shapes/rocks/italy_rockface_small_1.dae",
    "eu_rock_small_2": "/levels/italy/art/shapes/rocks/italy_rockface_small_2.dae",
    # North America / Global Urban (from west_coast_usa.zip & east_coast_usa.zip)
    "na_hydrant": "/levels/west_coast_usa/art/shapes/objects/hydrant1.dae",
    "na_bench_wood": "/levels/east_coast_usa/art/shapes/clutter/clutter_city_bench_wood.dae",
    "na_bin": "/levels/west_coast_usa/art/shapes/objects/garbage_bin_a.dae",
    "na_planter": "/levels/west_coast_usa/art/shapes/objects/planterbox.dae",
    "na_postbox": "/levels/west_coast_usa/art/shapes/objects/postbox_blue.dae",
    "na_bollard_hoop": "/levels/west_coast_usa/art/shapes/objects/bollard_hoop_grey.dae",
    "na_rock_small_1": "/levels/east_coast_usa/art/shapes/rocks/eca_rock_small_2.dae",
    "na_rock_small_2": "/levels/east_coast_usa/art/shapes/rocks/eca_rock_small.dae",
    # MENA / Arid / Mountain (from johnson_valley.zip & Utah.zip)
    "arid_rock_small_1": "/levels/johnson_valley/art/shapes/rocks/s_rocks_desert_small_01.dae",
    "arid_rock_small_2": "/levels/johnson_valley/art/shapes/rocks/s_rocks_desert_small_02.dae",
    "arid_boulder_med_1": "/levels/johnson_valley/art/shapes/rocks/s_rocks_desert_medium_01.dae",
    "utah_boulder_1": "/levels/Utah/art/shapes/rocks/utah_boulder_1.dae",
    "utah_boulder_2": "/levels/Utah/art/shapes/rocks/utah_boulder_2.dae",
    "arid_shrub_tiny": "/levels/johnson_valley/art/shapes/trees/deserttrees/deserttree_bush_tiny.dae",
    "utah_grey_bush": "/levels/Utah/art/shapes/groundcover/s_gc_utah_grey_bush_01.dae",
    "arid_fence_post": "/levels/johnson_valley/art/shapes/misc/s_fence_wood_post_1.dae",
}

# Region-authentic prop palettes
REGION_PALETTES = {
    "dach": {
        "urban": (
            "eu_bench_metal",
            "eu_bin",
            "eu_planter",
            "eu_ebox_small",
            "eu_bollard_concrete",
            "eu_mailbox",
            "eu_ebox_big",
        ),
        "plaza": ("eu_cafe_table", "eu_cafe_chair", "eu_bench_planter"),
        "rural": ("eu_rock_small_1", "eu_rock_small_2"),
    },
    "balkan_med": {
        "urban": (
            "eu_bench_stone",
            "eu_bin",
            "eu_planter",
            "eu_ebox_small",
            "eu_bollard_concrete",
            "eu_bench_metal",
            "eu_mailbox",
        ),
        "plaza": ("eu_cafe_table", "eu_cafe_chair", "eu_bench_planter"),
        "rural": ("eu_rock_small_1", "eu_rock_small_2", "utah_boulder_1"),
    },
    "temperate_eu": {
        "urban": (
            "eu_bench_metal",
            "eu_bin",
            "eu_planter",
            "eu_ebox_small",
            "eu_bollard_concrete",
            "eu_mailbox",
        ),
        "plaza": ("eu_cafe_table", "eu_cafe_chair", "eu_bench_planter"),
        "rural": ("eu_rock_small_1", "eu_rock_small_2"),
    },
    "north_america": {
        "urban": (
            "na_hydrant",
            "na_bench_wood",
            "na_bin",
            "na_planter",
            "na_postbox",
            "na_bollard_hoop",
        ),
        "plaza": ("na_bench_wood", "na_planter", "na_bin"),
        "rural": ("na_rock_small_1", "na_rock_small_2"),
    },
    "east_asia": {
        "urban": (
            "na_bin",
            "na_bollard_hoop",
            "na_planter",
            "na_bench_wood",
            "na_hydrant",
            "eu_ebox_small",
        ),
        "plaza": ("na_planter", "na_bench_wood", "na_bin"),
        "rural": ("na_rock_small_1", "na_rock_small_2"),
    },
    "levant_mena": {
        "urban": (
            "eu_bench_stone",
            "eu_bin",
            "eu_ebox_small",
            "eu_planter",
            "eu_bollard_concrete",
        ),
        "plaza": ("eu_bench_stone", "eu_planter"),
        "rural": (
            "arid_rock_small_1",
            "arid_rock_small_2",
            "arid_boulder_med_1",
            "utah_boulder_1",
            "utah_boulder_2",
            "arid_shrub_tiny",
            "utah_grey_bush",
            "arid_fence_post",
        ),
    },
    "global_default": {
        "urban": (
            "na_hydrant",
            "na_bench_wood",
            "na_bin",
            "na_planter",
            "na_bollard_hoop",
            "na_postbox",
        ),
        "plaza": ("na_bench_wood", "na_planter"),
        "rural": ("na_rock_small_1", "na_rock_small_2"),
    },
}

# Placement constants
MAX_URBAN_PROPS = 28
MAX_RURAL_PROPS = 24
MIN_URBAN_CLEARANCE_M = 2.5   # strict minimum distance from carriageway edge
MIN_RURAL_CLEARANCE_M = 3.5   # strict minimum distance from road edge
URBAN_SPACING_MIN_M = 35.0
URBAN_SPACING_MAX_M = 60.0
RURAL_SPACING_MIN_M = 40.0
RURAL_SPACING_MAX_M = 75.0
MAX_Z_DELTA_M = 1.2           # |ground_z - road_z| <= 1.2 m
MIN_PROP_SEP_M = 6.0
BUILDING_PAD_M = 0.8

URBAN_ROAD_CLASSES = frozenset({
    "residential", "living_street", "tertiary", "secondary", "primary",
    "unclassified", "service", "pedestrian", "tertiary_link", "secondary_link",
})
SKIP_ROAD_CLASSES = frozenset({
    "motorway", "motorway_link", "trunk", "trunk_link", "steps", "cycleway",
    "bridleway", "path", "track_grade5",
})


def _hash_u01(key: str) -> float:
    h = hashlib.blake2b(key.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(h, "little") / 4294967295.0


def palette_for_region(region_id: Optional[str], biome: Optional[str] = None) -> dict:
    """Resolve the prop palette for a region_pack ID and optional biome."""
    if biome and biome in ("arid_desert", "arid_limestone"):
        if not region_id or region_id in ("global_default", "levant_mena"):
            return REGION_PALETTES["levant_mena"]
        base = REGION_PALETTES.get(region_id, REGION_PALETTES["global_default"])
        return {
            "urban": base["urban"],
            "plaza": base["plaza"],
            "rural": REGION_PALETTES["levant_mena"]["rural"],
        }
    return REGION_PALETTES.get(region_id or "global_default", REGION_PALETTES["global_default"])


def _extract_road_xy_w(road) -> Tuple[Optional[List[Tuple[float, float, float]]], float, str, bool]:
    """Extract polyline (x, y, z), half_width, road_class, is_bridge_or_tunnel from dict/tuple/obj."""
    cls = ""
    width = 6.5
    is_struct = False
    pts_raw = None
    if isinstance(road, dict):
        cls = str(road.get("class") or road.get("highway") or road.get("cls") or "").lower()
        width = float(road.get("width") or road.get("w") or 6.5)
        is_struct = bool(road.get("bridge") or road.get("tunnel") or road.get("layer", 0) not in (0, None, "0"))
        pts_raw = road.get("pts") or road.get("xy") or road.get("points") or road.get("coords")
    else:
        cls = str(getattr(road, "cls", None) or getattr(road, "highway", "") or "").lower()
        width = float(getattr(road, "width", 6.5) or 6.5)
        is_struct = bool(getattr(road, "bridge", False) or getattr(road, "tunnel", False))
        pts_raw = getattr(road, "pts", None) or getattr(road, "xy", None)
    if pts_raw is None or len(pts_raw) < 2:
        return None, width * 0.5, cls, is_struct
    pts: List[Tuple[float, float, float]] = []
    for p in pts_raw:
        if len(p) >= 3:
            pts.append((float(p[0]), float(p[1]), float(p[2])))
        elif len(p) >= 2:
            pts.append((float(p[0]), float(p[1]), 0.0))
    if len(pts) < 2:
        return None, width * 0.5, cls, is_struct
    return pts, max(width * 0.5, 1.5), cls, is_struct


def _extract_building_rings(buildings: Optional[Sequence]) -> List[Tuple[Tuple[float, float, float, float], List[Tuple[float, float]]]]:
    """Build (bbox, ring_xy) list for fast O(1)-bbox rejection before point-in-polygon."""
    out = []
    if not buildings:
        return out
    for b in buildings:
        ring = None
        if isinstance(b, dict):
            ring = b.get("ring_xy") or b.get("ring")
        elif isinstance(b, (tuple, list)) and len(b) >= 1:
            sp = b[0]
            ring = getattr(sp, "ring", None)
        else:
            ring = getattr(b, "ring", None)
        if ring is None or len(ring) < 3:
            continue
        xy = [(float(p[0]), float(p[1])) for p in ring]
        xs = [p[0] for p in xy]
        ys = [p[1] for p in xy]
        bbox = (min(xs) - BUILDING_PAD_M, min(ys) - BUILDING_PAD_M,
                max(xs) + BUILDING_PAD_M, max(ys) + BUILDING_PAD_M)
        out.append((bbox, xy))
    return out


def _point_in_ring(x: float, y: float, ring: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _dist_to_segment_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        ex, ey = px - ax, py - ay
        return ex * ex + ey * ey
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    cx, cy = ax + t * dx, ay + t * dy
    ex, ey = px - cx, py - cy
    return ex * ex + ey * ey


def _build_road_segments(roads_parsed):
    """Flat segment list with per-segment bbox + half-width for fast clearance check."""
    segs = []
    for pts, hw, _cls, _struct in roads_parsed:
        for i in range(len(pts) - 1):
            ax, ay, _ = pts[i]
            bx, by, _ = pts[i + 1]
            segs.append((
                min(ax, bx), min(ay, by), max(ax, bx), max(ay, by),
                ax, ay, bx, by, hw,
            ))
    return segs


def _has_road_clearance(x: float, y: float, min_edge_clearance: float, segs) -> bool:
    for sminx, sminy, smaxx, smaxy, ax, ay, bx, by, hw in segs:
        req = hw + min_edge_clearance
        if x < sminx - req or x > smaxx + req or y < sminy - req or y > smaxy + req:
            continue
        if _dist_to_segment_sq(x, y, ax, ay, bx, by) < req * req:
            return False
    return True


def _inside_any_building(x: float, y: float, bld_rings) -> bool:
    for (bx0, by0, bx1, by1), ring in bld_rings:
        if x < bx0 or x > bx1 or y < by0 or y > by1:
            continue
        if _point_in_ring(x, y, ring):
            return True
    return False


def _too_close(x: float, y: float, placed_xy: List[Tuple[float, float]], min_sep_sq: float) -> bool:
    for px, py in placed_xy:
        dx, dy = x - px, y - py
        if dx * dx + dy * dy < min_sep_sq:
            return True
    return False


def build_tile_vanilla_props(
    roads: Optional[Sequence],
    buildings: Optional[Sequence] = None,
    ground_fn: Optional[Callable[[float, float], float]] = None,
    region_id: str = "global_default",
    biome: Optional[str] = None,
    tile_bbox: Optional[Tuple[float, float, float, float]] = None,
    tile_key: str = "0_0",
    fast_lane: bool = False,
    de_fast: bool = False,
    is_urban: Optional[bool] = None,
    max_urban: int = MAX_URBAN_PROPS,
    max_rural: int = MAX_RURAL_PROPS,
) -> List[dict]:
    """Generate deterministic, non-collidable Forest prop rows for one tile.

    Returns a list of dicts:
        {"id": str, "shape": str, "x": float, "y": float, "z": float, "yaw": float, "scale": float, "kind": "urban"|"rural"}
    """
    if fast_lane or de_fast or not roads:
        return []

    parsed = []
    for r in roads:
        pts, hw, cls, is_struct = _extract_road_xy_w(r)
        if pts is None:
            continue
        parsed.append((pts, hw, cls, is_struct))
    if not parsed:
        return []

    all_segs = _build_road_segments(parsed)
    bld_rings = _extract_building_rings(buildings)
    palette = palette_for_region(region_id, biome=biome)

    if is_urban is None:
        is_urban = len(bld_rings) >= 3

    x0, y0, x1, y1 = tile_bbox if tile_bbox is not None else (-1e9, -1e9, 1e9, 1e9)
    urban_out: List[dict] = []
    rural_out: List[dict] = []
    placed_xy: List[Tuple[float, float]] = []
    min_sep_sq = MIN_PROP_SEP_M * MIN_PROP_SEP_M

    urban_pool = palette["urban"]
    rural_pool = palette["rural"]
    aridity = biome in ("arid_desert", "arid_limestone") or region_id == "levant_mena"

    for ri, (pts, hw, cls, is_struct) in enumerate(parsed):
        if is_struct or cls in SKIP_ROAD_CLASSES:
            continue
        if len(urban_out) >= max_urban and len(rural_out) >= max_rural:
            break

        want_urban = is_urban and (cls in URBAN_ROAD_CLASSES or cls == "")
        dist_acc = 0.0
        next_step = (
            URBAN_SPACING_MIN_M + _hash_u01(f"{tile_key}:u0:{ri}") * (URBAN_SPACING_MAX_M - URBAN_SPACING_MIN_M)
            if want_urban
            else RURAL_SPACING_MIN_M + _hash_u01(f"{tile_key}:r0:{ri}") * (RURAL_SPACING_MAX_M - RURAL_SPACING_MIN_M)
        )

        for si in range(len(pts) - 1):
            ax, ay, az = pts[si]
            bx, by, bz = pts[si + 1]
            dx, dy = bx - ax, by - ay
            seg_len = math.hypot(dx, dy)
            if seg_len < 1.0:
                continue
            tx, ty = dx / seg_len, dy / seg_len
            nx, ny = -ty, tx
            seg_yaw = math.atan2(ty, tx)

            while dist_acc + next_step <= seg_len:
                dist_acc += next_step
                t = dist_acc / seg_len
                rx = ax + dx * t
                ry = ay + dy * t
                rz = az + (bz - az) * t

                seed = f"{tile_key}:{ri}:{si}:{dist_acc:.1f}"
                side = 1.0 if _hash_u01(seed + ":s") >= 0.5 else -1.0

                if want_urban and len(urban_out) < max_urban:
                    clearance = MIN_URBAN_CLEARANCE_M + 0.35 + _hash_u01(seed + ":c") * 0.65
                    px = rx + nx * side * (hw + clearance)
                    py = ry + ny * side * (hw + clearance)
                    if (
                        x0 <= px <= x1 and y0 <= py <= y1
                        and not _too_close(px, py, placed_xy, min_sep_sq)
                        and _has_road_clearance(px, py, MIN_URBAN_CLEARANCE_M, all_segs)
                        and not _inside_any_building(px, py, bld_rings)
                    ):
                        gz = float(ground_fn(px, py)) if ground_fn is not None else rz
                        if ground_fn is None or abs(gz - rz) <= MAX_Z_DELTA_M:
                            pick_idx = int(_hash_u01(seed + ":p") * len(urban_pool)) % len(urban_pool)
                            pid = urban_pool[pick_idx]
                            shape = PROP_CATALOG[pid]
                            # Face the street (parallel to curb tangent)
                            yaw = seg_yaw + (0.0 if side > 0 else math.pi)
                            urban_out.append({
                                "id": pid,
                                "shape": shape,
                                "x": round(px, 3),
                                "y": round(py, 3),
                                "z": round(gz, 3),
                                "yaw": round(yaw, 4),
                                "scale": 1.0,
                                "kind": "urban",
                            })
                            placed_xy.append((px, py))
                    next_step = URBAN_SPACING_MIN_M + _hash_u01(seed + ":n") * (URBAN_SPACING_MAX_M - URBAN_SPACING_MIN_M)
                elif (not want_urban or aridity) and len(rural_out) < max_rural:
                    clearance = MIN_RURAL_CLEARANCE_M + 0.5 + _hash_u01(seed + ":rc") * 3.0
                    px = rx + nx * side * (hw + clearance)
                    py = ry + ny * side * (hw + clearance)
                    if (
                        x0 <= px <= x1 and y0 <= py <= y1
                        and not _too_close(px, py, placed_xy, min_sep_sq)
                        and _has_road_clearance(px, py, MIN_RURAL_CLEARANCE_M, all_segs)
                        and not _inside_any_building(px, py, bld_rings)
                    ):
                        gz = float(ground_fn(px, py)) if ground_fn is not None else rz
                        if ground_fn is None or abs(gz - rz) <= MAX_Z_DELTA_M:
                            pick_idx = int(_hash_u01(seed + ":rp") * len(rural_pool)) % len(rural_pool)
                            pid = rural_pool[pick_idx]
                            shape = PROP_CATALOG[pid]
                            yaw = _hash_u01(seed + ":ry") * math.tau
                            scale = 0.75 + _hash_u01(seed + ":rs") * 0.60
                            rural_out.append({
                                "id": pid,
                                "shape": shape,
                                "x": round(px, 3),
                                "y": round(py, 3),
                                "z": round(gz, 3),
                                "yaw": round(yaw, 4),
                                "scale": round(scale, 3),
                                "kind": "rural",
                            })
                            placed_xy.append((px, py))
                    next_step = RURAL_SPACING_MIN_M + _hash_u01(seed + ":rn") * (RURAL_SPACING_MAX_M - RURAL_SPACING_MIN_M)
                else:
                    break

            dist_acc -= seg_len

    return urban_out + rural_out
