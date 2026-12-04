"""German supermarket parking lots & driveway aprons (`BNE_DE_STREET_IMMERSION=on`).

Plans:
- Supermarket / retail parking lots (`amenity=parking` within 60 m of a retail building):
  (a) slightly elevated asphalt apron quad,
  (b) white parking-bay stall markings,
  (c) 1-2 galvanized-steel & polycarbonate shopping-cart shelters (`Einkaufswagenunterstand`),
  (d) up to 3 `eu_lamp_steel` light-pole Forest prop rows.
- Driveway aprons (`Abgesenkter Bordstein`):
  where `highway=service` (`service=driveway` / `parking_aisle`) or `drives` meets a main road,
  emits a lowered-kerb ramp quad + paved apron quad.

Geometry is batched into `destreets.cdae` via `parking_de.bake(mb, plan, uv_map=...)`
with zero extra runtime Materials.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import numpy as np

import germany
import mapgeom
import roads as roadsmod

from . import classifier
from . import texture_atlas


PARKING_SWATCH_KEY = "swatch|de_parking"

_PARKING_SWATCH_COORDS = {
    "asphalt": (0.004, 0.06, 0.121, 0.94),
    "white": (0.129, 0.06, 0.246, 0.94),
    "concrete": (0.254, 0.06, 0.371, 0.94),
    "steel": (0.379, 0.06, 0.496, 0.94),
    "glass": (0.504, 0.06, 0.621, 0.94),
}

SUPERMARKET_MAX_DIST_M = 60.0
MIN_LOT_AREA_M2 = 80.0
ROAD_CLEAR_M = 0.65
POLE_ROAD_CLEAR_M = 1.20
POLE_BLD_CLEAR_M = 1.50
SHELTER_BLD_CLEAR_M = 1.20
MAX_LAMPS_PER_LOT = 3
MAX_SHELTERS_PER_LOT = 2

BAY_W_M = 2.50
BAY_LEN_M = 4.80
BAY_LINE_W_M = 0.12
AISLE_W_M = 5.50

UNPAVED_SURFACES = frozenset({"grass", "gravel", "dirt", "ground", "sand", "unpaved", "mud", "woodchips"})
MAIN_ROAD_CLASSES = frozenset({"primary", "secondary", "tertiary", "residential", "unclassified", "living_street"})
RETAIL_BLD_CLASSES = frozenset({"supermarket", "retail", "commercial", "department_store", "kiosk", "mall"})


@dataclass(frozen=True)
class ApronQuad:
    corners: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    kind: str  # "asphalt" | "kerb_ramp" | "concrete"


@dataclass(frozen=True)
class MarkingLine:
    p0: tuple[float, float, float]
    p1: tuple[float, float, float]
    width_m: float = BAY_LINE_W_M


@dataclass(frozen=True)
class CartShelter:
    center_xyz: tuple[float, float, float]
    along: tuple[float, float]
    across: tuple[float, float]


@dataclass(frozen=True)
class ParkingLotPlan:
    fid: str
    aprons: tuple[ApronQuad, ...]
    markings: tuple[MarkingLine, ...]
    shelters: tuple[CartShelter, ...]
    lamp_rows: tuple[tuple, ...]


@dataclass(frozen=True)
class DrivewayApron:
    apron: ApronQuad
    ramp: ApronQuad


@dataclass(frozen=True)
class ParkingPlan:
    lots: tuple[ParkingLotPlan, ...]
    driveways: tuple[DrivewayApron, ...]
    prop_rows: tuple[tuple, ...]

    @property
    def has_any(self) -> bool:
        return bool(self.lots or self.driveways)


def _finite_2d(pts, min_pts: int = 2) -> np.ndarray | None:
    if pts is None:
        return None
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < min_pts or arr.shape[1] < 2:
        return None
    xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
    return xy if (xy.size > 0 and np.isfinite(xy).all()) else None


def _parse_tags(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        got = json.loads(str(raw))
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


def _poly_area(ring: np.ndarray) -> float:
    x = ring[:, 0]
    y = ring[:, 1]
    return 0.5 * abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)))


def _sample_z(ground, xs, ys, fallback: float = 0.0) -> np.ndarray:
    xa = np.ascontiguousarray(np.asarray(xs, dtype=np.float64).reshape(-1), dtype=np.float64)
    ya = np.ascontiguousarray(np.asarray(ys, dtype=np.float64).reshape(-1), dtype=np.float64)
    if xa.size == 0 or xa.shape != ya.shape or not (np.isfinite(xa).all() and np.isfinite(ya).all()):
        return np.full(xa.size, float(fallback), dtype=np.float64)
    if ground is None:
        return np.full(xa.size, float(fallback), dtype=np.float64)
    try:
        zs = np.asarray(ground(xa, ya), dtype=np.float64).reshape(-1)
    except Exception:
        return np.full(xa.size, float(fallback), dtype=np.float64)
    if zs.shape[0] != xa.size:
        return np.full(xa.size, float(fallback), dtype=np.float64)
    return np.where(np.isfinite(zs), zs, float(fallback))


def _road_bands(near_roads: list, classes: frozenset[str] | None = None) -> list[tuple]:
    bands: list[tuple] = []
    for item in near_roads or ():
        sp, pts = item[1], _finite_2d(item[2], min_pts=2)
        if pts is None:
            continue
        cls = (getattr(sp, "cls", "") or "").lower()
        if classes is not None and cls not in classes:
            continue
        hw = float(getattr(sp, "width", 0.0) or 0.0) * 0.5
        a = pts[:-1]
        ab = pts[1:] - a
        l2 = np.maximum((ab * ab).sum(1), 1e-12)
        x0, y0 = float(pts[:, 0].min()) - hw, float(pts[:, 1].min()) - hw
        x1, y1 = float(pts[:, 0].max()) + hw, float(pts[:, 1].max()) + hw
        bands.append((pts, hw, a, ab, l2, x0, y0, x1, y1))
    return bands


def _min_road_edge_dist(pt: np.ndarray, bands: list[tuple]) -> float:
    px, py = float(pt[0]), float(pt[1])
    best = float("inf")
    for _pts, hw, a, ab, l2, x0, y0, x1, y1 in bands:
        if best < float("inf") and (px < x0 - best or px > x1 + best or py < y0 - best or py > y1 + best):
            continue
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * ab
        edge_d = float(np.min(np.hypot(px - q[:, 0], py - q[:, 1]))) - hw
        if edge_d < best:
            best = edge_d
    return best


def _min_ring_dist(pt: np.ndarray, rings: list[np.ndarray]) -> float:
    """Distance from `pt` to building rings (`0.0` if inside any ring)."""
    best = float("inf")
    for r in rings:
        if classifier._point_in_ring(pt, r):
            return 0.0
        closed = np.vstack((r[:, :2], r[:1, :2]))
        d = classifier.min_dist_to_polylines(pt, [closed])
        if d < best:
            best = d
    return best


def _box_clears_all(
    center: np.ndarray,
    ax: np.ndarray,
    ay: np.ndarray,
    hx: float,
    hy: float,
    road_bands: list[tuple],
    bld_rings: list[np.ndarray],
    road_clear_m: float,
    bld_clear_m: float,
    poly_ring: np.ndarray | None = None,
) -> bool:
    pts = [center]
    for sx in (-hx, hx):
        for sy in (-hy, hy):
            pts.append(center + ax * sx + ay * sy)
    for p in pts:
        if not np.isfinite(p).all():
            return False
        if poly_ring is not None and not classifier._point_in_ring(p, poly_ring):
            return False
        if road_bands and _min_road_edge_dist(p, road_bands) < road_clear_m:
            return False
        if bld_rings and _min_ring_dist(p, bld_rings) < bld_clear_m:
            return False
    return True


def _dominant_axis(ring: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return canonical deterministic `(u_long, v_lat)` orthonormal basis aligned with longest edge."""
    best_len = -1.0
    best_u = np.array([1.0, 0.0], dtype=np.float64)
    n = len(ring)
    for i in range(n):
        vec = ring[(i + 1) % n] - ring[i]
        L = float(np.hypot(vec[0], vec[1]))
        if L > best_len:
            best_len = L
            best_u = vec / max(L, 1e-9)
    if best_u[1] < -1e-6 or (abs(best_u[1]) <= 1e-6 and best_u[0] < 0.0):
        best_u = -best_u
    v_lat = np.array([-best_u[1], best_u[0]], dtype=np.float64)
    return best_u, v_lat


def _extract_retail_rings(md, frame, box: tuple[float, float, float, float], items: list | None, retail_rings: list[np.ndarray] | None) -> list[np.ndarray]:
    out: list[np.ndarray] = []
    for r in retail_rings or ():
        rr = _finite_2d(r, min_pts=3)
        if rr is not None:
            out.append(rr)
    if not items:
        return out

    x0, y0 = float(box[0]), float(box[1])
    origin = np.array([x0, y0], dtype=np.float64)
    poi_pts: list[np.ndarray] = []
    if md is not None:
        try:
            import mapcells
            cx = 0.5 * (box[0] + box[2])
            cy = 0.5 * (box[1] + box[3])
            half = 0.5 * max(box[2] - box[0], box[3] - box[1]) + 35.0
            lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
            dlat = half / 111320.0
            dlon = half / (111320.0 * max(0.2, math.cos(math.radians(float(lat0)))))
            cells = list(mapcells.cells_for_bbox(float(lat0) - dlat, float(lon0) - dlon, float(lat0) + dlat, float(lon0) + dlon))
            for _cand, xy_local in classifier.load_tile_pois(md, frame, cells, x0, y0, box=box):
                poi_pts.append(xy_local + origin)
        except Exception:
            pass

    for item in items:
        spec = item[0]
        if (getattr(spec, "min_h", 0.0) or 0.0) > 0.5:
            continue
        r_loc = _finite_2d(getattr(spec, "ring", None), min_pts=3)
        if r_loc is None:
            continue
        r_world = r_loc + origin
        cls = (getattr(spec, "cls", None) or "").lower()
        is_ret = bool(getattr(spec, "shop", False)) or cls in RETAIL_BLD_CLASSES or bool(getattr(spec, "name", None))
        if not is_ret and poi_pts:
            closed = np.vstack((r_world, r_world[:1]))
            for p_xy in poi_pts:
                if classifier._point_in_ring(p_xy, r_world) or classifier.min_dist_to_polylines(p_xy, [closed]) <= classifier.MAX_POI_MATCH_M:
                    is_ret = True
                    break
        if is_ret:
            out.append(r_world)
    return out


def _collect_parking_polys(
    md,
    frame,
    box: tuple[float, float, float, float],
    parking_polys: list[np.ndarray] | None,
) -> list[tuple[str, np.ndarray]]:
    out: list[tuple[str, np.ndarray]] = []
    for idx, poly in enumerate(parking_polys or ()):
        arr = _finite_2d(poly, min_pts=3)
        if arr is not None and _poly_area(arr) >= MIN_LOT_AREA_M2:
            out.append((f"arg_{idx}", arr))

    if md is not None:
        try:
            import mapcells
            cx = 0.5 * (box[0] + box[2])
            cy = 0.5 * (box[1] + box[3])
            half = 0.5 * max(box[2] - box[0], box[3] - box[1]) + 45.0
            lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
            dlat = half / 111320.0
            dlon = half / (111320.0 * max(0.2, math.cos(math.radians(float(lat0)))))
            bx0, by0, bx1, by1 = float(box[0]) - 45.0, float(box[1]) - 45.0, float(box[2]) + 45.0, float(box[3]) + 45.0
            la_min, lo_min = float(lat0) - dlat, float(lon0) - dlon
            la_max, lo_max = float(lat0) + dlat, float(lon0) + dlon
            cells = list(mapcells.cells_for_bbox(la_min, lo_min, la_max, lo_max))
            seen: set[str] = set()
            for cell_key in cells:
                try:
                    cd = md.cell(cell_key, layers=("infrastructure",), kind="demand")
                    feats = cd.layers.get("infrastructure")
                except Exception:
                    continue
                if feats is None or len(feats) == 0:
                    continue
                cls_arr = feats.attrs.get("class")
                tags_arr = feats.attrs.get("tags")
                surf_arr = feats.attrs.get("surface")
                ids_arr = getattr(feats, "ids", None)
                kind_arr = getattr(feats, "kind", None)
                lonlat = getattr(feats, "lonlat", None)
                part_off = getattr(feats, "part_off", None)
                ring_off = getattr(feats, "ring_off", None)
                coord_off = getattr(feats, "coord_off", None)
                for i in range(len(feats)):
                    if kind_arr is not None and int(kind_arr[i]) != mapgeom.POLYGON:
                        continue
                    if lonlat is not None and part_off is not None and ring_off is not None and coord_off is not None:
                        p0, p1 = int(part_off[i]), int(part_off[i + 1])
                        if p1 <= p0:
                            continue
                        r0, r1 = int(ring_off[p0]), int(ring_off[p1])
                        if r1 <= r0:
                            continue
                        c0, c1 = int(coord_off[r0]), int(coord_off[r1])
                        if c1 <= c0:
                            continue
                        pts_ll = lonlat[c0:c1]
                        if (float(pts_ll[:, 0].max()) < lo_min or float(pts_ll[:, 0].min()) > lo_max
                                or float(pts_ll[:, 1].max()) < la_min or float(pts_ll[:, 1].min()) > la_max):
                            continue
                    cls_v = str(cls_arr[i] or "").lower() if cls_arr is not None else ""
                    tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)
                    am = str(tags.get("amenity", "")).lower()
                    if cls_v != "parking" and am != "parking":
                        continue
                    p_type = str(tags.get("parking", "")).lower()
                    if p_type in ("multi-storey", "underground", "rooftop"):
                        continue
                    surf = str((surf_arr[i] if surf_arr is not None else None) or tags.get("surface") or "").lower()
                    if surf in UNPAVED_SURFACES:
                        continue
                    fid = str(ids_arr[i]) if ids_arr is not None else f"{cell_key}:{i}"
                    if fid in seen:
                        continue
                    seen.add(fid)
                    parts = feats.parts(i)
                    if not parts or not parts[0] or len(parts[0][0]) < 3:
                        continue
                    e, n = mapgeom.enu_xy(feats, frame, np.asarray(parts[0][0], np.float64))
                    arr = _finite_2d(np.column_stack((e, n)), min_pts=3)
                    if arr is None:
                        continue
                    if float(arr[:, 0].max()) < bx0 or float(arr[:, 0].min()) > bx1 or float(arr[:, 1].max()) < by0 or float(arr[:, 1].min()) > by1:
                        continue
                    if _poly_area(arr) >= MIN_LOT_AREA_M2:
                        out.append((fid, arr))
        except Exception:
            pass

    out.sort(key=lambda item: (round(float(item[1][:, 0].mean()), 2), round(float(item[1][:, 1].mean()), 2), item[0]))
    return out


def _plan_parking_lot(
    fid: str,
    poly: np.ndarray,
    retail_rings: list[np.ndarray],
    all_road_bands: list[tuple],
    bld_rings: list[np.ndarray],
    drive_pts: list[tuple[float, float]],
    frame,
    box: tuple[float, float, float, float],
    ground,
) -> ParkingLotPlan | None:
    c_xy = poly.mean(axis=0)
    u_long, v_lat = _dominant_axis(poly)
    rel = poly - c_xy
    u_proj = rel @ u_long
    v_proj = rel @ v_lat
    u_min, u_max = float(u_proj.min()), float(u_proj.max())
    v_min, v_max = float(v_proj.min()), float(v_proj.max())
    u_span = u_max - u_min
    v_span = v_max - v_min
    if u_span < 5.0 or v_span < 5.0:
        return None

    # (a) Asphalt apron quad: fit safe rectangle inside polygon clearing roads and buildings.
    apron_quad: ApronQuad | None = None
    for shrink in (0.98, 0.90, 0.80, 0.68):
        hu = 0.5 * u_span * shrink
        hv = 0.5 * v_span * shrink
        uc = 0.5 * (u_min + u_max)
        vc = 0.5 * (v_min + v_max)
        ctr = c_xy + u_long * uc + v_lat * vc
        corners_2d = [
            ctr - u_long * hu - v_lat * hv,
            ctr + u_long * hu - v_lat * hv,
            ctr + u_long * hu + v_lat * hv,
            ctr - u_long * hu + v_lat * hv,
        ]
        # Verify corners stay clear of roads & buildings (and sample midpoint/corners on polygon).
        ok_apron = True
        for cp in corners_2d:
            if all_road_bands and _min_road_edge_dist(cp, all_road_bands) < 0.35:
                ok_apron = False
                break
            if bld_rings and _min_ring_dist(cp, bld_rings) < 0.20:
                ok_apron = False
                break
        if ok_apron:
            zs = _sample_z(ground, [p[0] for p in corners_2d], [p[1] for p in corners_2d])
            apron_quad = ApronQuad(
                corners=tuple((float(p[0]), float(p[1]), float(z) + 0.035) for p, z in zip(corners_2d, zs)),
                kind="asphalt",
            )
            break

    # (b) White parking-bay markings along dominant axis.
    markings: list[MarkingLine] = []
    inset_u = 1.0
    inset_v = 0.8
    u0_m, u1_m = u_min + inset_u, u_max - inset_u
    v0_m, v1_m = v_min + inset_v, v_max - inset_v
    if (u1_m - u0_m) >= BAY_W_M * 2.0 and (v1_m - v0_m) >= BAY_LEN_M:
        row_centers_v: list[tuple[float, float]] = []
        avail_v = v1_m - v0_m
        if avail_v >= 2.0 * BAY_LEN_M + AISLE_W_M:
            # Two facing stall rows across central driving aisle
            row_centers_v.append((v0_m, v0_m + BAY_LEN_M))
            row_centers_v.append((v1_m - BAY_LEN_M, v1_m))
        else:
            row_centers_v.append((v0_m, min(v1_m, v0_m + BAY_LEN_M)))

        def _point_safe_marking(pt: np.ndarray) -> bool:
            if not classifier._point_in_ring(pt, poly):
                return False
            if all_road_bands and _min_road_edge_dist(pt, all_road_bands) < 0.45:
                return False
            if bld_rings and _min_ring_dist(pt, bld_rings) < 0.35:
                return False
            return True

        n_bays = int((u1_m - u0_m) // BAY_W_M)
        for rv0, rv1 in row_centers_v:
            # Spine line along stall heads
            sp_a = c_xy + u_long * u0_m + v_lat * rv0
            sp_b = c_xy + u_long * (u0_m + n_bays * BAY_W_M) + v_lat * rv0
            if _point_safe_marking(sp_a) and _point_safe_marking(sp_b):
                zs_sp = _sample_z(ground, [sp_a[0], sp_b[0]], [sp_a[1], sp_b[1]])
                markings.append(MarkingLine(
                    (float(sp_a[0]), float(sp_a[1]), float(zs_sp[0]) + 0.050),
                    (float(sp_b[0]), float(sp_b[1]), float(zs_sp[1]) + 0.050),
                ))
            for k in range(n_bays + 1):
                uk = u0_m + k * BAY_W_M
                p_a = c_xy + u_long * uk + v_lat * rv0
                p_b = c_xy + u_long * uk + v_lat * rv1
                if _point_safe_marking(p_a) and _point_safe_marking(p_b):
                    zs_m = _sample_z(ground, [p_a[0], p_b[0]], [p_a[1], p_b[1]])
                    markings.append(MarkingLine(
                        (float(p_a[0]), float(p_a[1]), float(zs_m[0]) + 0.050),
                        (float(p_b[0]), float(p_b[1]), float(zs_m[1]) + 0.050),
                    ))

    # (c) 1-2 cart shelters placed near the store-facing side of the parking lot.
    shelters: list[CartShelter] = []
    # Find nearest retail building vertex/centroid to bias cart shelter placement toward store entrance.
    store_pt = c_xy
    best_sd = float("inf")
    for rr in retail_rings:
        rc = rr.mean(axis=0)
        d_rc = float(np.hypot(*(rc - c_xy)))
        if d_rc < best_sd:
            best_sd = d_rc
            store_pt = rc
    v_store = float(np.dot(store_pt - c_xy, v_lat))
    target_v = v_max - 1.8 if v_store >= 0.0 else v_min + 1.8
    want_shelters = MAX_SHELTERS_PER_LOT if (_poly_area(poly) >= 1200.0 and u_span >= 28.0) else 1
    u_cands = (-0.24 * u_span, 0.24 * u_span, 0.0) if want_shelters == 2 else (0.0, -0.22 * u_span, 0.22 * u_span)
    uc_mid = 0.5 * (u_min + u_max)
    for u_off in u_cands:
        if len(shelters) >= want_shelters:
            break
        for v_try in (target_v, 0.5 * (v_min + v_max)):
            cand = c_xy + u_long * (uc_mid + u_off) + v_lat * v_try
            if not _box_clears_all(cand, u_long, v_lat, 2.10, 1.10, all_road_bands, bld_rings, ROAD_CLEAR_M, SHELTER_BLD_CLEAR_M, poly_ring=poly):
                continue
            if any(math.hypot(float(cand[0]) - dx, float(cand[1]) - dy) < 1.8 for dx, dy in drive_pts):
                continue
            if any(math.hypot(float(cand[0]) - sh.center_xyz[0], float(cand[1]) - sh.center_xyz[1]) < 6.0 for sh in shelters):
                continue
            zc = float(_sample_z(ground, [cand[0]], [cand[1]])[0])
            shelters.append(CartShelter(
                center_xyz=(float(cand[0]), float(cand[1]), zc),
                along=(float(u_long[0]), float(u_long[1])),
                across=(float(v_lat[0]), float(v_lat[1])),
            ))
            break

    # (d) Up to 3 light poles (`eu_lamp_steel`) along the lot spine/aisle.
    lamp_rows: list[tuple] = []
    vc_mid = 0.5 * (v_min + v_max)
    uc_mid = 0.5 * (u_min + u_max)
    pole_stations = (-0.30 * u_span, 0.0, 0.30 * u_span) if u_span >= 28.0 else (-0.22 * u_span, 0.22 * u_span)
    yaw_deg = round(math.degrees(math.atan2(float(v_lat[1]), float(v_lat[0]))) % 360.0, 1)
    cand_lamps: list[np.ndarray] = []
    for u_off in pole_stations:
        if len(cand_lamps) >= MAX_LAMPS_PER_LOT:
            break
        pt = c_xy + u_long * (uc_mid + u_off) + v_lat * vc_mid
        px, py = float(pt[0]), float(pt[1])
        if not roadsmod.box_owns(box, px, py):
            continue
        if all_road_bands and _min_road_edge_dist(pt, all_road_bands) < POLE_ROAD_CLEAR_M:
            continue
        if bld_rings and _min_ring_dist(pt, bld_rings) < POLE_BLD_CLEAR_M:
            continue
        if any(math.hypot(px - sh.center_xyz[0], py - sh.center_xyz[1]) < 2.6 for sh in shelters):
            continue
        if any(math.hypot(px - dx, py - dy) < 1.5 for dx, dy in drive_pts):
            continue
        if any(math.hypot(px - float(lp[0]), py - float(lp[1])) < 10.0 for lp in cand_lamps):
            continue
        cand_lamps.append(pt)

    if cand_lamps:
        lxs = np.array([float(p[0]) for p in cand_lamps], dtype=np.float64)
        lys = np.array([float(p[1]) for p in cand_lamps], dtype=np.float64)
        in_de = germany.de_at(frame, lxs, lys)
        lzs = _sample_z(ground, lxs, lys)
        for p, ok_de, lz in zip(cand_lamps, in_de, lzs):
            if ok_de and math.isfinite(float(lz)):
                lamp_rows.append(("eu_lamp_steel", float(p[0]), float(p[1]), float(lz), yaw_deg, 1.0, 9.0, 0.0))

    aprons = (apron_quad,) if apron_quad is not None else ()
    if not aprons and not markings and not shelters and not lamp_rows:
        return None
    return ParkingLotPlan(
        fid=fid,
        aprons=aprons,
        markings=tuple(markings),
        shelters=tuple(shelters),
        lamp_rows=tuple(lamp_rows),
    )


def _plan_driveway_aprons(
    near_roads: list,
    drives: list[dict] | None,
    bld_rings: list[np.ndarray],
    frame,
    box: tuple[float, float, float, float],
    ground,
) -> list[DrivewayApron]:
    main_bands = _road_bands(near_roads, classes=MAIN_ROAD_CLASSES)
    if not main_bands:
        return []

    access_segs: list[tuple[np.ndarray, float]] = []
    for item in near_roads or ():
        sp, pts = item[1], _finite_2d(item[2], min_pts=2)
        if pts is None:
            continue
        cls = (getattr(sp, "cls", "") or "").lower()
        sub = (getattr(sp, "subclass", "") or "").lower()
        if cls == "service" or sub in ("driveway", "parking_aisle"):
            access_segs.append((pts, float(getattr(sp, "width", 3.6) or 3.6)))
    for d in drives or ():
        pts = _finite_2d(d.get("n"), min_pts=2)
        if pts is not None:
            access_segs.append((pts, float(d.get("w", 3.2) or 3.2)))

    if not access_segs:
        return []

    cands: list[tuple[np.ndarray, np.ndarray, np.ndarray, float, float]] = []
    for pts, w_drv in access_segs:
        for end_idx, nbr_idx in ((0, 1), (-1, -2)):
            end_pt = pts[end_idx]
            nbr_pt = pts[nbr_idx]
            # Find nearest main road segment to `end_pt`
            best_d = float("inf")
            best_q = None
            best_tang = None
            best_hw = 0.0
            px, py = float(end_pt[0]), float(end_pt[1])
            for _rpts, hw, a, ab, l2, x0, y0, x1, y1 in main_bands:
                if best_d < float("inf") and (px < x0 - best_d or px > x1 + best_d or py < y0 - best_d or py > y1 + best_d):
                    continue
                t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
                q = a + t[:, None] * ab
                dists = np.hypot(px - q[:, 0], py - q[:, 1])
                k = int(np.argmin(dists))
                dc = float(dists[k])
                if dc < best_d:
                    best_d = dc
                    best_q = q[k]
                    seg = ab[k]
                    sl = max(float(np.hypot(seg[0], seg[1])), 1e-9)
                    best_tang = seg / sl
                    best_hw = hw
            if best_q is None or best_d > best_hw + 3.5:
                continue

            # Perpendicular vector from road centerline toward driveway interior
            left = np.array([-best_tang[1], best_tang[0]], dtype=np.float64)
            v_drv = nbr_pt - best_q
            sgn = 1.0 if float(np.dot(v_drv, left)) >= 0.0 else -1.0
            away_perp = left * sgn
            tang = best_tang * sgn  # right-hand: tang x away_perp = +Z
            mouth_xy = best_q + away_perp * best_hw
            mx, my = float(mouth_xy[0]), float(mouth_xy[1])
            if not roadsmod.box_owns(box, mx, my):
                continue
            if any(math.hypot(mx - float(c[0][0]), my - float(c[0][1])) < 3.0 for c in cands):
                continue
            cands.append((mouth_xy, tang, away_perp, min(5.2, max(2.8, w_drv)), best_hw))

    if not cands:
        return []

    cxs = np.array([float(c[0][0]) for c in cands], dtype=np.float64)
    cys = np.array([float(c[0][1]) for c in cands], dtype=np.float64)
    in_de = germany.de_at(frame, cxs, cys)

    out: list[DrivewayApron] = []
    for (mouth_xy, tang, away_perp, w_apron, _hw), ok_de in zip(cands, in_de):
        if not ok_de:
            continue
        hw_a = w_apron * 0.5
        ramp_depth = 0.45
        apron_depth = 2.00
        # Clamp apron depth if a building wall sits close behind the sidewalk
        for test_d in (2.00, 1.30, 0.70):
            p_far = mouth_xy + away_perp * (ramp_depth + test_d)
            if not bld_rings or (_min_ring_dist(p_far - tang * hw_a, bld_rings) >= 0.15 and _min_ring_dist(p_far + tang * hw_a, bld_rings) >= 0.15):
                apron_depth = test_d
                break
        else:
            continue

        r0 = mouth_xy - tang * hw_a
        r1 = mouth_xy + tang * hw_a
        r2 = mouth_xy + tang * hw_a + away_perp * ramp_depth
        r3 = mouth_xy - tang * hw_a + away_perp * ramp_depth
        a2 = mouth_xy + tang * hw_a + away_perp * (ramp_depth + apron_depth)
        a3 = mouth_xy - tang * hw_a + away_perp * (ramp_depth + apron_depth)

        if bld_rings and any(_min_ring_dist(pt, bld_rings) < 0.10 for pt in (r0, r1, r2, r3, a2, a3)):
            continue

        zs = _sample_z(ground, [r0[0], r1[0], r2[0], r3[0], a2[0], a3[0]], [r0[1], r1[1], r2[1], r3[1], a2[1], a3[1]])
        ramp = ApronQuad(
            corners=(
                (float(r0[0]), float(r0[1]), float(zs[0]) + 0.020),
                (float(r1[0]), float(r1[1]), float(zs[1]) + 0.020),
                (float(r2[0]), float(r2[1]), float(zs[2]) + 0.085),
                (float(r3[0]), float(r3[1]), float(zs[3]) + 0.085),
            ),
            kind="kerb_ramp",
        )
        apron = ApronQuad(
            corners=(
                (float(r3[0]), float(r3[1]), float(zs[3]) + 0.085),
                (float(r2[0]), float(r2[1]), float(zs[2]) + 0.085),
                (float(a2[0]), float(a2[1]), float(zs[4]) + 0.035),
                (float(a3[0]), float(a3[1]), float(zs[5]) + 0.035),
            ),
            kind="asphalt",
        )
        out.append(DrivewayApron(apron=apron, ramp=ramp))

    out.sort(key=lambda d: (round(d.ramp.corners[0][0], 2), round(d.ramp.corners[0][1], 2)))
    return out


def plan(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    items: list | None = None,
    drives: list[dict] | None = None,
    rings: list[np.ndarray] | None = None,
    ground=None,
    parking_polys: list[np.ndarray] | None = None,
    retail_rings: list[np.ndarray] | None = None,
    level: str = "medium",
    fast_pass: bool = False,
) -> ParkingPlan:
    """Plan German supermarket parking lots (apron, bay markings, cart shelters, lamps) and driveway aprons."""
    if box is None or frame is None:
        return ParkingPlan((), (), ())

    all_road_bands = _road_bands(near_roads)
    bld_rings: list[np.ndarray] = [rr for r in (rings or ()) if (rr := _finite_2d(r, min_pts=3)) is not None]
    x0, y0 = float(box[0]), float(box[1])
    origin = np.array([x0, y0], dtype=np.float64)
    for item in items or ():
        spec = item[0]
        if (getattr(spec, "min_h", 0.0) or 0.0) > 0.5:
            continue
        r_loc = _finite_2d(getattr(spec, "ring", None), min_pts=3)
        if r_loc is not None:
            bld_rings.append(r_loc + origin)

    drive_pts: list[tuple[float, float]] = []
    for d in drives or ():
        xy = _finite_2d(d.get("n"), min_pts=2)
        if xy is not None:
            drive_pts.append((float(xy[-1, 0]), float(xy[-1, 1])))

    retail_all = _extract_retail_rings(md, frame, box, items, retail_rings)
    lots_raw = _collect_parking_polys(md, frame, box, parking_polys)

    lots: list[ParkingLotPlan] = []
    all_props: list[tuple] = []
    if retail_all and lots_raw:
        # Batch Germany check for candidate parking centroids
        eligible_polys: list[tuple[str, np.ndarray]] = []
        for fid, poly in lots_raw:
            cx, cy = float(poly[:, 0].mean()), float(poly[:, 1].mean())
            if not roadsmod.box_owns(box, cx, cy):
                continue
            c_pt = np.array([cx, cy], dtype=np.float64)
            closed_poly = np.vstack((poly, poly[:1]))
            near_retail = False
            for rr in retail_all:
                rc = rr.mean(axis=0)
                if float(np.hypot(*(rc - c_pt))) <= SUPERMARKET_MAX_DIST_M or classifier.min_dist_to_polylines(rc, [closed_poly]) <= SUPERMARKET_MAX_DIST_M:
                    near_retail = True
                    break
                if any(classifier.min_dist_to_polylines(v, [closed_poly]) <= SUPERMARKET_MAX_DIST_M for v in rr):
                    near_retail = True
                    break
            if near_retail:
                eligible_polys.append((fid, poly))

        if eligible_polys:
            cxs = np.array([float(p[:, 0].mean()) for _, p in eligible_polys], dtype=np.float64)
            cys = np.array([float(p[:, 1].mean()) for _, p in eligible_polys], dtype=np.float64)
            in_de = germany.de_at(frame, cxs, cys)
            for (fid, poly), ok_de in zip(eligible_polys, in_de):
                if not ok_de:
                    continue
                lot_plan = _plan_parking_lot(
                    fid, poly, retail_all, all_road_bands, bld_rings, drive_pts, frame, box, ground,
                )
                if lot_plan is not None:
                    lots.append(lot_plan)
                    all_props.extend(lot_plan.lamp_rows)

    driveway_aprons = [] if (level == "low" or fast_pass) else _plan_driveway_aprons(
        near_roads, drives, bld_rings, frame, box, ground,
    )

    return ParkingPlan(
        lots=tuple(lots),
        driveways=tuple(driveway_aprons),
        prop_rows=tuple(all_props),
    )


def _quad_normal(p0, p1, p2) -> tuple[float, float, float]:
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    nx = ay * bz - az * by
    ny = az * bx - ax * bz
    nz = ax * by - ay * bx
    nl = max(math.sqrt(nx * nx + ny * ny + nz * nz), 1e-9)
    if nz < 0.0:
        nx, ny, nz = -nx, -ny, -nz
    return (nx / nl, ny / nl, nz / nl)


def bake(
    mb,
    parking_plan: ParkingPlan | None,
    uv_map: dict[str, tuple[float, float, float, float]] | None = None,
    mat_idx: int | None = None,
) -> None:
    """Append supermarket parking aprons, markings, cart shelters, and driveway aprons into `_MeshBuilder`."""
    if mb is None or parking_plan is None or not parking_plan.has_any:
        return

    neutral_uv = (0.0, 0.0, 1.0, 1.0)
    pk_uv = uv_map.get(PARKING_SWATCH_KEY) if uv_map else None
    if pk_uv is not None:
        m_idx = 1 if mat_idx is None else int(mat_idx)
        uv_asphalt = texture_atlas.uv_subrect(pk_uv, *_PARKING_SWATCH_COORDS["asphalt"])
        uv_white = texture_atlas.uv_subrect(pk_uv, *_PARKING_SWATCH_COORDS["white"])
        uv_conc = texture_atlas.uv_subrect(pk_uv, *_PARKING_SWATCH_COORDS["concrete"])
        uv_steel = texture_atlas.uv_subrect(pk_uv, *_PARKING_SWATCH_COORDS["steel"])
        uv_glass = texture_atlas.uv_subrect(pk_uv, *_PARKING_SWATCH_COORDS["glass"])
    else:
        m_idx = 0 if mat_idx is None else int(mat_idx)
        uv_asphalt = neutral_uv
        uv_white = neutral_uv
        uv_conc = neutral_uv
        uv_steel = neutral_uv
        uv_glass = neutral_uv

    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    def _emit_quad(q: ApronQuad):
        c0, c1, c2, c3 = q.corners
        uv = uv_conc if q.kind in ("kerb_ramp", "concrete") else uv_asphalt
        nrm = _quad_normal(c0, c1, c2)
        mb.add_quad(c0, c1, c2, c3, nrm, uv, m_idx)

    for lot in parking_plan.lots:
        for aq in lot.aprons:
            _emit_quad(aq)

        for mk in lot.markings:
            dx = mk.p1[0] - mk.p0[0]
            dy = mk.p1[1] - mk.p0[1]
            L = math.hypot(dx, dy)
            if L < 1e-4:
                continue
            hw = mk.width_m * 0.5
            px_n = -dy / L * hw
            py_n = dx / L * hw
            q0 = (mk.p0[0] - px_n, mk.p0[1] - py_n, mk.p0[2])
            q1 = (mk.p1[0] - px_n, mk.p1[1] - py_n, mk.p1[2])
            q2 = (mk.p1[0] + px_n, mk.p1[1] + py_n, mk.p1[2])
            q3 = (mk.p0[0] + px_n, mk.p0[1] + py_n, mk.p0[2])
            mb.add_quad(q0, q1, q2, q3, (0.0, 0.0, 1.0), uv_white, m_idx)

        for sh in lot.shelters:
            ax = np.array([sh.along[0], sh.along[1], 0.0], dtype=np.float64)
            ay = np.array([sh.across[0], sh.across[1], 0.0], dtype=np.float64)
            cx, cy, cz = sh.center_xyz
            # Concrete base slab
            mb.add_box((cx, cy, cz + 0.02), ax, ay, axis_z, 2.10, 1.10, 0.02, uv_conc, uv_conc, body_mat=m_idx, face_mat=m_idx, skip_bottom=True)
            # 4 corner steel posts
            for sx in (-1.98, 1.98):
                for sy in (-0.98, 0.98):
                    mb.add_box(
                        (cx + ax[0] * sx + ay[0] * sy, cy + ax[1] * sx + ay[1] * sy, cz + 1.12),
                        ax, ay, axis_z, 0.04, 0.04, 1.08, uv_steel, uv_steel, body_mat=m_idx, face_mat=m_idx,
                    )
            # Side & rear polycarbonate panels
            for sy in (-0.98, 0.98):
                mb.add_box(
                    (cx + ay[0] * sy, cy + ay[1] * sy, cz + 1.12),
                    ax, ay, axis_z, 1.94, 0.015, 0.92, uv_glass, uv_glass, body_mat=m_idx, face_mat=m_idx,
                )
            mb.add_box(
                (cx - ax[0] * 1.98, cy - ax[1] * 1.98, cz + 1.12),
                ax, ay, axis_z, 0.015, 0.94, 0.92, uv_glass, uv_glass, body_mat=m_idx, face_mat=m_idx,
            )
            # Canopy steel frame & polycarbonate roof
            mb.add_box((cx, cy, cz + 2.22), ax, ay, axis_z, 2.12, 1.12, 0.035, uv_steel, uv_steel, body_mat=m_idx, face_mat=m_idx)
            mb.add_box((cx, cy, cz + 2.26), ax, ay, axis_z, 2.04, 1.04, 0.02, uv_glass, uv_glass, body_mat=m_idx, face_mat=m_idx)

    for dw in parking_plan.driveways:
        _emit_quad(dw.ramp)
        _emit_quad(dw.apron)
