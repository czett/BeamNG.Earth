"""Procedural German village & town landmarks (`BNE_DE_STREET_IMMERSION`).

Pure planning + mesh-baking helpers for:
- Church bell emitters (`building=church/chapel/cathedral`, `tower:type=bell_tower`) -> `.church_bells`
- Fire stations (`amenity=fire_station`) -> red bay-door quads & `Feuerwehr` fascia marking
- Bus stops lacking a shelter (`highway=bus_stop` without `shelter=yes`) -> StVO 224 `H` sign
- Village maypoles (`man_made=maypole`), fountains (`amenity=fountain`), wayside crosses (`historic=wayside_cross`)
- Cemeteries (`landuse=cemetery`, `amenity=grave_yard`) -> stone perimeter wall + headstone rows
- Farm barns & silos (`building=barn`, `man_made=silo`) -> rural bale Forest props (existing `trees.lua` groups only)

Integration hook (outside this file, for the integrator):
In `server/de_street_enhancer/hooks.py` inside `build_streets_and_yards(...)` (~line 188, right after `furn_plan = ...`):
    lm_plan = landmarks_de.plan_landmarks(md, frame, box, items, near_roads, ground, level=level, fast_pass=fast_pass)
    if lm_plan.prop_rows: props.extend(lm_plan.prop_rows)
And when encoding `destreets.cdae` (`placement.py` / `hooks.py` ~line 260) call `landmarks_de.bake(mb, lm_plan, ground)`,
and pass `de_churches=lm_plan.church_bells` in the tile payload (`data.deChurches`).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import numpy as np

import germany
import mapcells
import mapgeom
import roads as roadsmod

from . import classifier
from . import furniture_de


ROAD_CLEAR_M = 1.20
CHURCH_BELL_RADIUS_M = 450.0
MAX_HEADSTONES_PER_CEMETERY = 48


@dataclass(frozen=True)
class MaypoleItem:
    xy: np.ndarray
    z: float


@dataclass(frozen=True)
class FountainItem:
    xy: np.ndarray
    z: float
    radius: float = 1.6


@dataclass(frozen=True)
class WaysideCrossItem:
    xy: np.ndarray
    z: float
    yaw_deg: float


@dataclass(frozen=True)
class CemeteryItem:
    ring: np.ndarray
    wall_segments: tuple[tuple[np.ndarray, np.ndarray, float], ...]
    headstones: tuple[tuple[np.ndarray, float, np.ndarray], ...]


@dataclass(frozen=True)
class FireBayDoorItem:
    center_xy: np.ndarray
    d_along: np.ndarray
    out_normal: np.ndarray
    z_bottom: float
    width_m: float
    height_m: float


@dataclass(frozen=True)
class BusSignItem:
    xy: np.ndarray
    z: float
    along: np.ndarray
    toward_road: np.ndarray
    name: str


@dataclass
class LandmarkPlan:
    prop_rows: list[list]
    church_bells: list[list[float]]
    maypoles: tuple[MaypoleItem, ...] = ()
    fountains: tuple[FountainItem, ...] = ()
    wayside_crosses: tuple[WaysideCrossItem, ...] = ()
    cemeteries: tuple[CemeteryItem, ...] = ()
    fire_doors: tuple[FireBayDoorItem, ...] = ()
    bus_signs: tuple[BusSignItem, ...] = ()
    fire_stations: tuple[int, ...] = ()
    barns: int = 0
    silos: int = 0

    @property
    def has_any(self) -> bool:
        return bool(
            self.prop_rows
            or self.church_bells
            or self.maypoles
            or self.fountains
            or self.wayside_crosses
            or self.cemeteries
            or self.fire_doors
            or self.bus_signs
        )


def _h01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def _finite_2d(pts, min_pts: int = 2) -> np.ndarray | None:
    if pts is None:
        return None
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < min_pts or arr.shape[1] < 2:
        return None
    xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
    if xy.size == 0 or not np.isfinite(xy).all():
        return None
    return xy


def _parse_tags(raw) -> dict:
    if isinstance(raw, dict):
        return {str(k).strip().lower(): str(v).strip().lower() for k, v in raw.items()}
    if not raw:
        return {}
    try:
        got = json.loads(str(raw))
        if isinstance(got, dict):
            return {str(k).strip().lower(): str(v).strip().lower() for k, v in got.items()}
    except Exception:
        pass
    return {}


def _sample_ground_one(ground, x: float, y: float, fallback: float = 0.0) -> float:
    if ground is None or not (math.isfinite(x) and math.isfinite(y)):
        return float(fallback)
    try:
        zs = np.asarray(ground(np.array([x], dtype=np.float64), np.array([y], dtype=np.float64)), dtype=np.float64).reshape(-1)
        if len(zs) and math.isfinite(float(zs[0])):
            return float(zs[0])
    except Exception:
        pass
    return float(fallback)


def _sample_ground_many(ground, xs: np.ndarray, ys: np.ndarray, fallback: float = 0.0) -> np.ndarray:
    n = len(xs)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    if ground is None:
        return np.full(n, float(fallback), dtype=np.float64)
    try:
        zs = np.asarray(ground(np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64)), dtype=np.float64).reshape(-1)
        if len(zs) == n:
            return np.where(np.isfinite(zs), zs, float(fallback))
    except Exception:
        pass
    return np.full(n, float(fallback), dtype=np.float64)


def _in_de_point(frame, x: float, y: float) -> bool:
    if frame is None or not (math.isfinite(x) and math.isfinite(y)):
        return False
    try:
        return bool(germany.de_at(frame, np.array([x], dtype=np.float64), np.array([y], dtype=np.float64))[0])
    except Exception:
        return False


def _box_owns(box: tuple[float, float, float, float], x: float, y: float) -> bool:
    try:
        return bool(roadsmod.box_owns(box, float(x), float(y)))
    except Exception:
        x0, y0, x1, y1 = map(float, box[:4])
        return x0 <= x < x1 and y0 <= y < y1


def _clear_of_roads(pt: np.ndarray, road_bands: list[tuple], min_clear_m: float = ROAD_CLEAR_M) -> bool:
    if not road_bands:
        return True
    return furniture_de._min_road_edge_dist(pt, road_bands) >= min_clear_m


def _inside_any_building(pt: np.ndarray, rings_world: list[np.ndarray]) -> bool:
    for r in rings_world:
        if classifier._point_in_ring(pt, r):
            return True
    return False


def _area2(r: np.ndarray) -> float:
    x, y = r[:, 0], r[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def _plan_fire_doors_for_spec(spec, x0: float, y0: float, gmin: float, gmax: float) -> list[FireBayDoorItem]:
    ring = _finite_2d(getattr(spec, "ring", None), min_pts=3)
    if ring is None:
        return []
    if _area2(ring) < 0:
        ring = ring[::-1]
    n = len(ring)
    cands: list[int] = []
    if getattr(spec, "front", None) is not None and 0 <= int(spec.front) < n:
        cands.append(int(spec.front))
    for e in (getattr(spec, "street", None) or ()):
        ei = int(e)
        if 0 <= ei < n and ei not in cands:
            cands.append(ei)
    best_edge = None
    best_len = 0.0
    for ei in (cands or list(range(n))):
        a, b = ring[ei], ring[(ei + 1) % n]
        L = float(math.hypot(float(b[0] - a[0]), float(b[1] - a[1])))
        if L >= 4.0 and (best_edge is None or L > best_len):
            best_edge, best_len = ei, L
    if best_edge is None:
        return []
    a, b = ring[best_edge], ring[(best_edge + 1) % n]
    d = (b - a) / best_len
    out = np.array([float(d[1]), -float(d[0])], dtype=np.float64)
    z_base = float(gmax) + float(getattr(spec, "min_h", 0.0) or 0.0)
    z_eave = z_base + float(getattr(spec, "height", 4.0) or 4.0)
    wall_h = z_eave - z_base
    if wall_h < 2.1:
        return []
    door_h = min(3.15, wall_h - 0.22)
    n_bays = max(1, min(3, int((best_len - 1.0) // 3.6)))
    bay_w = min(2.85, (best_len - 1.2) / n_bays - 0.55)
    if bay_w < 1.8:
        return []
    pitch = (best_len - 1.0) / n_bays
    doors: list[FireBayDoorItem] = []
    for k in range(n_bays):
        s_mid = 0.5 + (k + 0.5) * pitch
        c_xy = np.array([x0 + float(a[0] + d[0] * s_mid), y0 + float(a[1] + d[1] * s_mid)], dtype=np.float64)
        doors.append(
            FireBayDoorItem(
                center_xy=c_xy,
                d_along=d,
                out_normal=out,
                z_bottom=z_base,
                width_m=float(bay_w),
                height_m=float(door_h),
            )
        )
    return doors


def plan_landmarks(
    md,
    frame,
    box: tuple[float, float, float, float],
    items: list | None,
    near_roads: list | None,
    ground,
    level: str = "medium",
    fast_pass: bool = False,
) -> LandmarkPlan:
    """Plan German village landmarks, church bells, and Forest prop rows inside `box`."""
    empty = LandmarkPlan(prop_rows=[], church_bells=[])
    if frame is None or box is None:
        return empty

    x0, y0, x1, y1 = map(float, box[:4])
    try:
        la, lo, _ = frame.enu_to_geodetic(
            np.array([x0, x1, x0, x1], dtype=np.float64),
            np.array([y0, y0, y1, y1], dtype=np.float64),
            np.zeros(4, dtype=np.float64),
        )
        if not germany.touches(lo, la):
            return empty
    except Exception:
        return empty

    road_bands = furniture_de._all_road_bands(near_roads or [])

    prop_rows: list[list] = []
    church_bells: list[list[float]] = []
    maypoles: list[MaypoleItem] = []
    fountains: list[FountainItem] = []
    wayside_crosses: list[WaysideCrossItem] = []
    cemeteries: list[CemeteryItem] = []
    fire_doors: list[FireBayDoorItem] = []
    bus_signs: list[BusSignItem] = []
    fire_station_ids: list[int] = []
    barns_count = 0
    silos_count = 0

    rings_world: list[np.ndarray] = []
    spec_records: list[tuple[int, object, np.ndarray, float, float]] = []

    for idx, item in enumerate(items or ()):
        spec, gmin, gmax = item[0], float(item[1]), float(item[2])
        ring_l = _finite_2d(getattr(spec, "ring", None), min_pts=3)
        if ring_l is None:
            continue
        ring_w = ring_l + np.array([x0, y0], dtype=np.float64)
        rings_world.append(ring_w)
        spec_records.append((idx, spec, ring_w, gmin, gmax))

    # 1. Inspect tile buildings (`items`)
    fire_matched_idx: set[int] = set()
    for idx, spec, ring_w, gmin, gmax in spec_records:
        cx, cy = float(ring_w[:, 0].mean()), float(ring_w[:, 1].mean())
        if not _in_de_point(frame, cx, cy):
            continue
        cls = str(getattr(spec, "cls", None) or "").strip().lower()
        name = str(getattr(spec, "name", None) or "").strip().lower()

        if cls in ("church", "chapel", "cathedral") and (
            getattr(spec, "de_bell_tower", False) or bool(getattr(spec, "steeple", False))
        ):
            if _box_owns(box, cx, cy):
                z_bell = float(gmax) + float(getattr(spec, "min_h", 0.0) or 0.0) + float(getattr(spec, "height", 12.0) or 12.0)
                church_bells.append([round(cx, 2), round(cy, 2), round(z_bell, 2), CHURCH_BELL_RADIUS_M])

        if (
            cls == "fire_station"
            or getattr(spec, "de_fire_station", False)
            or "feuerwehr" in name
            or "fire station" in name
        ):
            spec.de_fire_station = True
            if not getattr(spec, "de_fascia_label", None):
                spec.de_fascia_label = "Feuerwehr"
            fire_matched_idx.add(idx)
            fire_station_ids.append(idx)
            if _box_owns(box, cx, cy):
                fire_doors.extend(_plan_fire_doors_for_spec(spec, x0, y0, gmin, gmax))

        if cls in ("barn", "farm_auxiliary", "stable", "cowshed"):
            barns_count += 1
            if not fast_pass and level != "low" and _box_owns(box, cx, cy) and len(ring_w) >= 3:
                a, b = ring_w[0], ring_w[1]
                d = b - a
                seg_l = float(math.hypot(float(d[0]), float(d[1])))
                if seg_l >= 4.0:
                    du = d / seg_l
                    out = np.array([float(du[1]), -float(du[0])], dtype=np.float64)
                    if _area2(ring_w) < 0:
                        out = -out
                    bale_pt = 0.5 * (a + b) + out * 2.8
                    bx, by = float(bale_pt[0]), float(bale_pt[1])
                    if (
                        _box_owns(box, bx, by)
                        and _in_de_point(frame, bx, by)
                        and _clear_of_roads(bale_pt, road_bands, ROAD_CLEAR_M)
                        and not _inside_any_building(bale_pt, rings_world)
                    ):
                        bz = _sample_ground_one(ground, bx, by, gmax)
                        yaw = math.degrees(math.atan2(float(du[1]), float(du[0]))) % 360.0
                        prop_rows.append(["straw_n", round(bx, 2), round(by, 2), round(bz, 2), round(yaw, 1), 1.0, 1.22, 0.35])

        if cls in ("silo", "grain_silo"):
            silos_count += 1

    # 2. Scan `md` Overture/OSM layers (`infrastructure`, `land_use`, `buildings`)
    if md is not None:
        half = 0.5 * max(x1 - x0, y1 - y0) + 30.0
        cx_box, cy_box = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        try:
            la0, lo0, _ = frame.enu_to_geodetic(cx_box, cy_box, 0.0)
            dlat = half / 111320.0
            dlon = half / (111320.0 * max(0.2, math.cos(math.radians(float(la0)))))
            cell_keys = mapcells.cells_for_bbox(float(la0) - dlat, float(lo0) - dlon, float(la0) + dlat, float(lo0) + dlon)
        except Exception:
            cell_keys = ()

        seen_fids: set[str] = set()
        for cell_key in cell_keys:
            try:
                cd = md.cell(cell_key, layers=("infrastructure", "land_use", "buildings"), kind="demand")
            except Exception:
                continue
            layers_dict = getattr(cd, "layers", None) or {}
            for lname in ("infrastructure", "land_use", "buildings"):
                feats = layers_dict.get(lname)
                if feats is None or len(feats) == 0:
                    continue
                cls_arr = feats.attrs.get("class")
                tags_arr = feats.attrs.get("tags")
                name_arr = feats.attrs.get("name")
                ids_arr = getattr(feats, "ids", None)
                for i in range(len(feats)):
                    fid = f"{lname}:{ids_arr[i] if ids_arr is not None else f'{cell_key}:{i}'}"
                    if fid in seen_fids:
                        continue
                    seen_fids.add(fid)

                    cls_v = str(cls_arr[i] or "").strip().lower() if cls_arr is not None else ""
                    tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)
                    mm = tags.get("man_made", "")
                    am = tags.get("amenity", "")
                    hist = tags.get("historic", "")
                    lu = tags.get("landuse", "")
                    hwy = tags.get("highway", "")
                    bld_t = tags.get("building", "")
                    ttype = tags.get("tower:type", "")

                    is_bell = ttype == "bell_tower" and (bld_t in ("church", "chapel", "cathedral") or cls_v in ("church", "chapel", "cathedral", "tower") or mm == "tower")
                    is_fire = am == "fire_station" or cls_v == "fire_station"
                    is_bus = hwy == "bus_stop" or cls_v == "bus_stop"
                    is_maypole = mm == "maypole" or cls_v == "maypole"
                    is_fountain = am == "fountain" or cls_v == "fountain"
                    is_cross = hist == "wayside_cross" or cls_v == "wayside_cross"
                    is_cemetery = lu == "cemetery" or am == "grave_yard" or cls_v in ("cemetery", "grave_yard")
                    is_silo = mm == "silo" or cls_v == "silo"
                    is_barn = bld_t == "barn" or cls_v == "barn"

                    if not (is_bell or is_fire or is_bus or is_maypole or is_fountain or is_cross or is_cemetery or is_silo or is_barn):
                        continue

                    try:
                        parts = feats.parts(i)
                    except Exception:
                        continue
                    if not parts or not parts[0]:
                        continue
                    raw_pts = parts[0][0] if isinstance(parts[0], (list, tuple)) else parts[0]
                    try:
                        e_arr, n_arr = mapgeom.enu_xy(feats, frame, np.asarray(raw_pts, dtype=np.float64))
                    except Exception:
                        continue
                    poly_xy = _finite_2d(np.column_stack((e_arr, n_arr)), min_pts=1)
                    if poly_xy is None:
                        continue
                    px = float(poly_xy[:, 0].mean())
                    py = float(poly_xy[:, 1].mean())
                    pt = np.array([px, py], dtype=np.float64)

                    if is_cemetery and len(poly_xy) >= 3:
                        if not _in_de_point(frame, px, py):
                            continue
                        ring_c = poly_xy[:-1] if len(poly_xy) > 3 and np.allclose(poly_xy[0], poly_xy[-1]) else poly_xy
                        if len(ring_c) < 3:
                            continue
                        if _area2(ring_c) < 0:
                            ring_c = ring_c[::-1]
                        # Perimeter stone wall segments (~3.5 m steps)
                        wall_segs: list[tuple[np.ndarray, np.ndarray, float]] = []
                        n_c = len(ring_c)
                        for ei in range(n_c):
                            ea, eb = ring_c[ei], ring_c[(ei + 1) % n_c]
                            seg_l = float(math.hypot(float(eb[0] - ea[0]), float(eb[1] - ea[1])))
                            if seg_l < 0.8:
                                continue
                            steps = max(1, int(round(seg_l / 3.5)))
                            for si in range(steps):
                                sa = ea + (eb - ea) * (si / steps)
                                sb = ea + (eb - ea) * ((si + 1) / steps)
                                sm = 0.5 * (sa + sb)
                                mx, my = float(sm[0]), float(sm[1])
                                if (
                                    _box_owns(box, mx, my)
                                    and _in_de_point(frame, mx, my)
                                    and _clear_of_roads(sm, road_bands, ROAD_CLEAR_M)
                                    and not _inside_any_building(sm, rings_world)
                                ):
                                    mz = _sample_ground_one(ground, mx, my)
                                    wall_segs.append((sa, sb, mz))
                        # Headstone grid rows inside cemetery
                        headstones: list[tuple[np.ndarray, float, np.ndarray]] = []
                        if not fast_pass:
                            min_x, min_y = float(ring_c[:, 0].min()), float(ring_c[:, 1].min())
                            max_x, max_y = float(ring_c[:, 0].max()), float(ring_c[:, 1].max())
                            # Align rows with longest edge
                            best_dir = np.array([1.0, 0.0], dtype=np.float64)
                            best_el = 0.0
                            for ei in range(n_c):
                                d = ring_c[(ei + 1) % n_c] - ring_c[ei]
                                el = float(math.hypot(float(d[0]), float(d[1])))
                                if el > best_el:
                                    best_el = el
                                    best_dir = d / max(el, 1e-6)
                            gx = min_x + 2.2
                            while gx <= max_x - 2.2 and len(headstones) < MAX_HEADSTONES_PER_CEMETERY:
                                gy = min_y + 2.2
                                while gy <= max_y - 2.2 and len(headstones) < MAX_HEADSTONES_PER_CEMETERY:
                                    jx = gx + (_h01(fid, "hsx", round(gx, 1), round(gy, 1)) - 0.5) * 0.35
                                    jy = gy + (_h01(fid, "hsy", round(gx, 1), round(gy, 1)) - 0.5) * 0.35
                                    hp = np.array([jx, jy], dtype=np.float64)
                                    if (
                                        _box_owns(box, jx, jy)
                                        and classifier._point_in_ring(hp, ring_c)
                                        and _in_de_point(frame, jx, jy)
                                        and _clear_of_roads(hp, road_bands, ROAD_CLEAR_M)
                                        and not _inside_any_building(hp, rings_world)
                                    ):
                                        hz = _sample_ground_one(ground, jx, jy)
                                        headstones.append((hp, hz, best_dir))
                                    gy += 2.6
                                gx += 3.6
                        if wall_segs or headstones:
                            cemeteries.append(CemeteryItem(ring=ring_c, wall_segments=tuple(wall_segs), headstones=tuple(headstones)))
                            # Add a subtle cypress/conifer tree in larger cemeteries using existing trees.lua group
                            if level != "low" and len(headstones) >= 6:
                                tp = ring_c.mean(axis=0)
                                tx_p, ty_p = float(tp[0]), float(tp[1])
                                if (
                                    _box_owns(box, tx_p, ty_p)
                                    and _in_de_point(frame, tx_p, ty_p)
                                    and _clear_of_roads(tp, road_bands, ROAD_CLEAR_M + 1.0)
                                    and not _inside_any_building(tp, rings_world)
                                ):
                                    tz = _sample_ground_one(ground, tx_p, ty_p)
                                    prop_rows.append(["conifer", round(tx_p, 2), round(ty_p, 2), round(tz, 2), 0.0, 1.0, 11.2, 0.25])
                        continue

                    if not _box_owns(box, px, py) or not _in_de_point(frame, px, py):
                        continue

                    if is_bell:
                        if not any(math.hypot(b[0] - px, b[1] - py) < 25.0 for b in church_bells):
                            pz = _sample_ground_one(ground, px, py)
                            church_bells.append([round(px, 2), round(py, 2), round(pz + 18.0, 2), CHURCH_BELL_RADIUS_M])

                    if is_fire:
                        # Match nearest building in `items` if not already marked
                        best_match = None
                        best_d = 25.0
                        for idx, spec, ring_w, gmin, gmax in spec_records:
                            if idx in fire_matched_idx:
                                continue
                            c_b = ring_w.mean(axis=0)
                            d_b = float(math.hypot(float(c_b[0]) - px, float(c_b[1]) - py))
                            if d_b < best_d or classifier._point_in_ring(pt, ring_w):
                                best_d = d_b
                                best_match = (idx, spec, gmin, gmax)
                        if best_match is not None:
                            idx, spec, gmin, gmax = best_match
                            spec.de_fire_station = True
                            if not getattr(spec, "de_fascia_label", None):
                                spec.de_fascia_label = "Feuerwehr"
                            fire_matched_idx.add(idx)
                            fire_station_ids.append(idx)
                            fire_doors.extend(_plan_fire_doors_for_spec(spec, x0, y0, gmin, gmax))

                    if is_bus:
                        shelter = tags.get("shelter", "")
                        if shelter not in ("yes", "true", "1"):
                            # Snap off carriageway if closer than ROAD_CLEAR_M
                            hit = furniture_de._closest_road_edge(pt, near_roads or [])
                            pos = pt.copy()
                            along = np.array([1.0, 0.0], dtype=np.float64)
                            toward = np.array([0.0, -1.0], dtype=np.float64)
                            if hit is not None:
                                edge_d, q, tang, tow, hw, away = hit
                                along = tang
                                toward = tow
                                if edge_d < ROAD_CLEAR_M:
                                    pos = q + away * (hw + ROAD_CLEAR_M + 0.15)
                            if (
                                _box_owns(box, float(pos[0]), float(pos[1]))
                                and _in_de_point(frame, float(pos[0]), float(pos[1]))
                                and _clear_of_roads(pos, road_bands, ROAD_CLEAR_M)
                                and not _inside_any_building(pos, rings_world)
                            ):
                                sname = str(name_arr[i]) if (name_arr is not None and name_arr[i]) else str(tags.get("name") or "Haltestelle")
                                bz = _sample_ground_one(ground, float(pos[0]), float(pos[1]))
                                bus_signs.append(BusSignItem(xy=pos, z=bz, along=along, toward_road=toward, name=sname))

                    if is_maypole:
                        if _clear_of_roads(pt, road_bands, ROAD_CLEAR_M) and not _inside_any_building(pt, rings_world):
                            mz = _sample_ground_one(ground, px, py)
                            maypoles.append(MaypoleItem(xy=pt, z=mz))
                            if level != "low" and not fast_pass:
                                bp = np.array([px + 2.2, py], dtype=np.float64)
                                if _box_owns(box, float(bp[0]), float(bp[1])) and _clear_of_roads(bp, road_bands, ROAD_CLEAR_M) and not _inside_any_building(bp, rings_world):
                                    bz = _sample_ground_one(ground, float(bp[0]), float(bp[1]))
                                    prop_rows.append(["bench", round(float(bp[0]), 2), round(float(bp[1]), 2), round(bz, 2), 90.0, 1.0, 0.9, 0.25])

                    if is_fountain:
                        rad = 1.6
                        if _clear_of_roads(pt, road_bands, ROAD_CLEAR_M + rad) and not _inside_any_building(pt, rings_world):
                            fz = _sample_ground_one(ground, px, py)
                            fountains.append(FountainItem(xy=pt, z=fz, radius=rad))

                    if is_cross:
                        if _clear_of_roads(pt, road_bands, ROAD_CLEAR_M) and not _inside_any_building(pt, rings_world):
                            hit = furniture_de._closest_road_edge(pt, near_roads or [])
                            if hit is not None:
                                _, _, _, tow, _, _ = hit
                                yaw = math.degrees(math.atan2(float(tow[1]), float(tow[0]))) % 360.0
                            else:
                                yaw = round(_h01(fid, "cross_yaw") * 360.0, 1)
                            cz = _sample_ground_one(ground, px, py)
                            wayside_crosses.append(WaysideCrossItem(xy=pt, z=cz, yaw_deg=yaw))

                    if is_silo:
                        silos_count += 1
                    if is_barn:
                        barns_count += 1

    return LandmarkPlan(
        prop_rows=prop_rows,
        church_bells=church_bells,
        maypoles=tuple(maypoles),
        fountains=tuple(fountains),
        wayside_crosses=tuple(wayside_crosses),
        cemeteries=tuple(cemeteries),
        fire_doors=tuple(fire_doors),
        bus_signs=tuple(bus_signs),
        fire_stations=tuple(fire_station_ids),
        barns=barns_count,
        silos=silos_count,
    )


def _emit_quad(mb, p0, p1, p2, p3, normal, uv_rect=(0.0, 0.0, 1.0, 1.0), mat_idx: int = 0) -> None:
    if hasattr(mb, "add_quad"):
        mb.add_quad(p0, p1, p2, p3, normal, uv_rect, mat_idx)
    elif hasattr(mb, "quad"):
        mb.quad(p0, p1, p2, p3, normal, uv_rect, mat_idx)


def _emit_prism(
    mb,
    center: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    axis_z: np.ndarray,
    hx: float,
    hy: float,
    hz: float,
    mat_idx: int = 0,
    uv_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    skip_bottom: bool = False,
) -> None:
    if hasattr(mb, "prism"):
        mb.prism(center, axis_x, axis_y, axis_z, hx, hy, hz, mat_idx)
        return
    if hasattr(mb, "add_box"):
        mb.add_box(
            center=center,
            axis_x=axis_x,
            axis_y=axis_y,
            axis_z=axis_z,
            hx=hx,
            hy=hy,
            hz=hz,
            front_uv=uv_rect,
            back_uv=uv_rect,
            body_mat=mat_idx,
            face_mat=mat_idx,
            skip_bottom=skip_bottom,
        )
        return
    # Pure quad fallback if a minimal mock only exposes `.quad(...)`
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    ex = np.asarray(axis_x, dtype=np.float64) * hx
    ey = np.asarray(axis_y, dtype=np.float64) * hy
    ez = np.asarray(axis_z, dtype=np.float64) * hz
    c = np.array([cx, cy, cz], dtype=np.float64)
    _emit_quad(mb, c + ey - ex - ez, c + ey + ex - ez, c + ey + ex + ez, c + ey - ex + ez, axis_y, uv_rect, mat_idx)
    _emit_quad(mb, c - ey + ex - ez, c - ey - ex - ez, c - ey - ex + ez, c - ey + ex + ez, -axis_y, uv_rect, mat_idx)
    _emit_quad(mb, c + ex + ey - ez, c + ex - ey - ez, c + ex - ey + ez, c + ex + ey + ez, axis_x, uv_rect, mat_idx)
    _emit_quad(mb, c - ex - ey - ez, c - ex + ey - ez, c - ex + ey + ez, c - ex - ey + ez, -axis_x, uv_rect, mat_idx)
    _emit_quad(mb, c + ez - ex + ey, c + ez + ex + ey, c + ez + ex - ey, c + ez - ex - ey, axis_z, uv_rect, mat_idx)
    if not skip_bottom:
        _emit_quad(mb, c - ez - ex - ey, c - ez + ex - ey, c - ez + ex + ey, c - ez - ex + ey, -axis_z, uv_rect, mat_idx)


def bake(mb, plan: LandmarkPlan, ground, uv_map: dict | None = None, mat_idx: int = 0) -> None:
    """Append procedural landmark geometry to `_MeshBuilder`-like `mb`. Returns None."""
    if mb is None or plan is None:
        return

    axis_x = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    axis_y = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    swatch = (uv_map or {}).get(furniture_de.FURNITURE_SWATCH_KEY)
    atlas_mat = 1 if swatch is not None else mat_idx

    def _uv(key: str) -> tuple[float, float, float, float]:
        if swatch is None:
            return (0.0, 0.0, 1.0, 1.0)
        sub = furniture_de._SWATCH_COORDS.get(key)
        if sub is None:
            return swatch
        u0, v0, u1, v1 = swatch
        return (
            u0 + sub[0] * (u1 - u0),
            v0 + sub[1] * (v1 - v0),
            u0 + sub[2] * (u1 - u0),
            v0 + sub[3] * (v1 - v0),
        )

    # 1. Maypoles: tall slim pole + cross-bar + octagonal wreath ring
    for mp in plan.maypoles:
        x, y, z = float(mp.xy[0]), float(mp.xy[1]), _sample_ground_one(ground, float(mp.xy[0]), float(mp.xy[1]), mp.z)
        pole_h = 11.5
        _emit_prism(
            mb,
            np.array([x, y, z + pole_h * 0.5], dtype=np.float64),
            axis_x, axis_y, axis_z,
            0.09, 0.09, pole_h * 0.5,
            mat_idx=atlas_mat,
            uv_rect=_uv("wood"),
            skip_bottom=True,
        )
        # Traditional Bavarian horizontal sign/crossbar
        _emit_prism(
            mb,
            np.array([x, y, z + 8.8], dtype=np.float64),
            axis_x, axis_y, axis_z,
            0.85, 0.05, 0.06,
            mat_idx=atlas_mat,
            uv_rect=_uv("wood"),
        )
        # Wreath ring (8-segment octagonal ring around top)
        r_wreath = 0.72
        z_wr = z + 9.55
        for k in range(8):
            a0 = 2.0 * math.pi * k / 8.0
            a1 = 2.0 * math.pi * (k + 1) / 8.0
            am = 0.5 * (a0 + a1)
            seg_len = 2.0 * r_wreath * math.sin(math.pi / 8.0)
            ax_w = np.array([-math.sin(am), math.cos(am), 0.0], dtype=np.float64)
            ay_w = np.array([math.cos(am), math.sin(am), 0.0], dtype=np.float64)
            cx_w = x + r_wreath * math.cos(am)
            cy_w = y + r_wreath * math.sin(am)
            _emit_prism(
                mb,
                np.array([cx_w, cy_w, z_wr], dtype=np.float64),
                ax_w, ay_w, axis_z,
                seg_len * 0.52, 0.08, 0.10,
                mat_idx=atlas_mat,
                uv_rect=_uv("altglas_g"),
            )

    # 2. Fountains: octagonal stone basin + central column + water disc
    for ft in plan.fountains:
        x, y, z = float(ft.xy[0]), float(ft.xy[1]), _sample_ground_one(ground, float(ft.xy[0]), float(ft.xy[1]), ft.z)
        r = float(ft.radius)
        wall_h = 0.56
        for k in range(8):
            a0 = 2.0 * math.pi * k / 8.0
            a1 = 2.0 * math.pi * (k + 1) / 8.0
            am = 0.5 * (a0 + a1)
            seg_len = 2.0 * r * math.sin(math.pi / 8.0)
            ax_f = np.array([-math.sin(am), math.cos(am), 0.0], dtype=np.float64)
            ay_f = np.array([math.cos(am), math.sin(am), 0.0], dtype=np.float64)
            _emit_prism(
                mb,
                np.array([x + r * math.cos(am), y + r * math.sin(am), z + wall_h * 0.5], dtype=np.float64),
                ax_f, ay_f, axis_z,
                seg_len * 0.54, 0.14, wall_h * 0.5,
                mat_idx=atlas_mat,
                uv_rect=_uv("concrete"),
                skip_bottom=True,
            )
        # Central fountain column
        _emit_prism(
            mb,
            np.array([x, y, z + 0.72], dtype=np.float64),
            axis_x, axis_y, axis_z,
            0.22, 0.22, 0.72,
            mat_idx=atlas_mat,
            uv_rect=_uv("concrete"),
            skip_bottom=True,
        )
        # Water disc (8 radial pie quads or octagonal disc at z + 0.44)
        zw = z + 0.44
        rw = r * 0.88
        w_uv = _uv("glass")
        for k in range(8):
            a0 = 2.0 * math.pi * k / 8.0
            a1 = 2.0 * math.pi * (k + 1) / 8.0
            am = 0.5 * (a0 + a1)
            p0 = (x, y, zw)
            p1 = (x + rw * math.cos(a0), y + rw * math.sin(a0), zw)
            p2 = (x + rw * math.cos(am), y + rw * math.sin(am), zw)
            p3 = (x + rw * math.cos(a1), y + rw * math.sin(a1), zw)
            _emit_quad(mb, p0, p1, p2, p3, (0.0, 0.0, 1.0), w_uv, atlas_mat)

    # 3. Wayside crosses: stone plinth + vertical post + cross beam
    for wc in plan.wayside_crosses:
        x, y, z = float(wc.xy[0]), float(wc.xy[1]), _sample_ground_one(ground, float(wc.xy[0]), float(wc.xy[1]), wc.z)
        rad = math.radians(float(wc.yaw_deg))
        ay_c = np.array([math.cos(rad), math.sin(rad), 0.0], dtype=np.float64)
        ax_c = np.array([-ay_c[1], ay_c[0], 0.0], dtype=np.float64)
        _emit_prism(mb, np.array([x, y, z + 0.22], dtype=np.float64), ax_c, ay_c, axis_z, 0.34, 0.34, 0.22,
                    mat_idx=atlas_mat, uv_rect=_uv("concrete"), skip_bottom=True)
        _emit_prism(mb, np.array([x, y, z + 1.35], dtype=np.float64), ax_c, ay_c, axis_z, 0.09, 0.09, 1.15,
                    mat_idx=atlas_mat, uv_rect=_uv("wood"))
        _emit_prism(mb, np.array([x, y, z + 1.95], dtype=np.float64), ax_c, ay_c, axis_z, 0.55, 0.08, 0.09,
                    mat_idx=atlas_mat, uv_rect=_uv("wood"))

    # 4. Cemeteries: perimeter wall segments + headstone rows
    for cem in plan.cemeteries:
        for sa, sb, z_seg in cem.wall_segments:
            d = sb - sa
            seg_l = float(math.hypot(float(d[0]), float(d[1])))
            if seg_l < 0.3:
                continue
            du = d / seg_l
            ax_w = np.array([float(du[0]), float(du[1]), 0.0], dtype=np.float64)
            ay_w = np.array([-float(du[1]), float(du[0]), 0.0], dtype=np.float64)
            mid = 0.5 * (sa + sb)
            zm = _sample_ground_one(ground, float(mid[0]), float(mid[1]), z_seg)
            _emit_prism(
                mb,
                np.array([float(mid[0]), float(mid[1]), zm + 0.52], dtype=np.float64),
                ax_w, ay_w, axis_z,
                seg_l * 0.5, 0.16, 0.52,
                mat_idx=atlas_mat,
                uv_rect=_uv("concrete"),
                skip_bottom=True,
            )
        for hp, hz, hdir in cem.headstones:
            hx_v = np.array([float(hdir[0]), float(hdir[1]), 0.0], dtype=np.float64)
            hy_v = np.array([-float(hdir[1]), float(hdir[0]), 0.0], dtype=np.float64)
            zh = _sample_ground_one(ground, float(hp[0]), float(hp[1]), hz)
            _emit_prism(
                mb,
                np.array([float(hp[0]), float(hp[1]), zh + 0.48], dtype=np.float64),
                hx_v, hy_v, axis_z,
                0.28, 0.08, 0.48,
                mat_idx=atlas_mat,
                uv_rect=_uv("concrete"),
                skip_bottom=True,
            )

    # 5. Fire-station red bay doors (flat quads on wall)
    door_uv = _uv("packstation")
    for fd in plan.fire_doors:
        cx, cy = float(fd.center_xy[0]), float(fd.center_xy[1])
        ax_d = fd.d_along
        out = fd.out_normal
        hw = fd.width_m * 0.5
        z0 = float(fd.z_bottom)
        z1 = z0 + float(fd.height_m)
        px = cx + float(out[0]) * 0.08
        py = cy + float(out[1]) * 0.08
        p0 = (px - float(ax_d[0]) * hw, py - float(ax_d[1]) * hw, z0)
        p1 = (px + float(ax_d[0]) * hw, py + float(ax_d[1]) * hw, z0)
        p2 = (px + float(ax_d[0]) * hw, py + float(ax_d[1]) * hw, z1)
        p3 = (px - float(ax_d[0]) * hw, py - float(ax_d[1]) * hw, z1)
        _emit_quad(mb, p0, p1, p2, p3, (float(out[0]), float(out[1]), 0.0), door_uv, atlas_mat)

    # 6. Bus-stop H signs (stops without shelters)
    for bs in plan.bus_signs:
        x, y, z = float(bs.xy[0]), float(bs.xy[1]), _sample_ground_one(ground, float(bs.xy[0]), float(bs.xy[1]), bs.z)
        ax_b = np.array([float(bs.along[0]), float(bs.along[1]), 0.0], dtype=np.float64)
        ay_b = np.array([float(bs.toward_road[0]), float(bs.toward_road[1]), 0.0], dtype=np.float64)
        _emit_prism(mb, np.array([x, y, z + 1.35], dtype=np.float64), ax_b, ay_b, axis_z, 0.032, 0.032, 1.35,
                    mat_idx=mat_idx, skip_bottom=True)
        _emit_prism(mb, np.array([x, y, z + 2.55], dtype=np.float64), ax_b, ay_b, axis_z, 0.22, 0.02, 0.22,
                    mat_idx=atlas_mat, uv_rect=_uv("packstation"))
    return None
