"""Town-Edge Landuse planners & mesh bakers (`BNE_DE_STREET_IMMERSION` Phase D1).

Deterministic tile planners and `.cdae` bakers for German village/town-edge landuse:
  - Sports Pitches (`leisure=pitch` + `sport=soccer`):
      mown pitch markings (touchlines, halfway line, center circle, penalty boxes,
      goal areas, penalty spots), white goal frames, perimeter ball-stop `chainlink`
      fencing, and 4 corner floodlight poles.
  - Allotment Gardens (`landuse=allotments`):
      wooden garden sheds (`Lauben`), `de_hedge` dividers, and `de_fruit_tree`
      orchard rows via instanced Forest placements.
  - Industrial Yards, Glass Banks & Parcel Lockers (`landuse=industrial`,
      `amenity=recycling`, `amenity=parcel_locker`):
      rolling shutter doors & concrete loading bays on industrial buildings,
      `chainlink` perimeter fences with road-access gaps, plus 3-bin glass
      recycling banks (`Weiß/Braun/Grün`) and yellow DHL-style parcel lockers
      near supermarkets and village centers.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import numpy as np

import dmath
import germany
import mapcells
import mapdata
import mapgeom

from . import classifier
from . import furniture_de
from . import landscape_de


PITCH_MIN_AREA_M2 = 600.0
PITCH_MIN_LEN_M = 32.0
PITCH_MIN_WID_M = 20.0
PITCH_LINE_W_M = 0.12
PITCH_LINE_LIFT_M = 0.035
GOAL_WIDTH_M = 7.32
GOAL_HEIGHT_M = 2.44
GOAL_DEPTH_M = 1.60
FLOODLIGHT_HEIGHT_M = 12.0

ALLOTMENT_MIN_AREA_M2 = 400.0
ALLOTMENT_PLOT_U_M = 14.0
ALLOTMENT_PLOT_V_M = 12.0
ALLOTMENT_MAX_PLOTS = 24
ALLOTMENT_HEDGE_STEP_M = 1.15
ALLOTMENT_HEDGE_HEIGHT_M = 1.15
ALLOTMENT_HEDGE_SEAT_M = -0.12
ALLOTMENT_FRUIT_GROUP = "de_fruit_tree"

INDUSTRIAL_MIN_AREA_M2 = 400.0
CHAINLINK_GROUP = "chainlink"
CHAINLINK_STEP_M = 2.04
CHAINLINK_HEIGHT_M = 1.76
CHAINLINK_LIFT_M = 0.16
BALLSTOP_HEIGHT_M = 2.80
INDUSTRIAL_MAX_FENCE_PANELS = 180

INDUSTRIAL_BUILDING_CLASSES = frozenset({
    "industrial",
    "warehouse",
    "factory",
    "manufacture",
    "depot",
    "logistics",
    "hangar",
})


@dataclass(frozen=True)
class SoccerPitchItem:
    center: np.ndarray          # (2,) ENU
    axis_u: np.ndarray          # (2,) unit long axis
    axis_v: np.ndarray          # (2,) unit short axis
    half_len: float
    half_wid: float
    z_center: float
    floodlights: tuple[tuple[np.ndarray, float, np.ndarray], ...]


@dataclass(frozen=True)
class AllotmentLaubeItem:
    center: np.ndarray          # (2,) ENU
    axis_u: np.ndarray          # (2,) unit vector
    axis_v: np.ndarray          # (2,) unit vector
    z: float
    half_len: float = 1.75
    half_wid: float = 1.45
    wall_h: float = 2.20
    roof_h: float = 0.65


@dataclass(frozen=True)
class IndustrialDoorItem:
    center_xy: np.ndarray       # (2,) ENU
    d_along: np.ndarray         # (2,) unit vector along wall
    out_normal: np.ndarray      # (2,) unit outward normal
    z_bottom: float
    width_m: float = 3.60
    height_m: float = 3.80
    has_dock: bool = True


@dataclass(frozen=True)
class TownEdgeBoxItem:
    kind: str                   # "altglas" | "packstation"
    xy: np.ndarray              # (2,) ENU
    z: float
    along: np.ndarray           # (2,) unit vector
    toward_road: np.ndarray     # (2,) unit vector


@dataclass
class TownEdgePlan:
    prop_rows: list[list]
    pitches: tuple[SoccerPitchItem, ...] = ()
    lauben: tuple[AllotmentLaubeItem, ...] = ()
    industrial_doors: tuple[IndustrialDoorItem, ...] = ()
    glass_banks: tuple[TownEdgeBoxItem, ...] = ()
    parcel_lockers: tuple[TownEdgeBoxItem, ...] = ()

    @property
    def has_any(self) -> bool:
        return bool(
            self.prop_rows
            or self.pitches
            or self.lauben
            or self.industrial_doors
            or self.glass_banks
            or self.parcel_lockers
        )


def _h01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def _parse_tags(raw) -> dict[str, str]:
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


def _finite_2d(pts, min_pts: int = 2) -> np.ndarray | None:
    if pts is None:
        return None
    try:
        arr = np.asarray(pts, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if arr.ndim != 2 or arr.shape[0] < min_pts or arr.shape[1] < 2:
        return None
    xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
    if xy.size == 0 or not np.isfinite(xy).all():
        return None
    return xy


def _sample_ground_one(ground, x: float, y: float, fallback: float = 0.0) -> float:
    if ground is None or not (math.isfinite(x) and math.isfinite(y)):
        return float(fallback)
    try:
        zs = np.asarray(
            ground(np.array([x], dtype=np.float64), np.array([y], dtype=np.float64)),
            dtype=np.float64,
        ).reshape(-1)
        if zs.size > 0 and math.isfinite(float(zs[0])):
            return float(zs[0])
    except Exception:
        pass
    return float(fallback)


def _sample_ground_batch(ground, xs: np.ndarray, ys: np.ndarray, fallback: float = 0.0) -> np.ndarray:
    xa = np.ascontiguousarray(np.asarray(xs, dtype=np.float64).reshape(-1), dtype=np.float64)
    ya = np.ascontiguousarray(np.asarray(ys, dtype=np.float64).reshape(-1), dtype=np.float64)
    n = xa.shape[0]
    if n == 0 or ya.shape[0] != n:
        return np.zeros(0, dtype=np.float64)
    if ground is None or not (np.isfinite(xa).all() and np.isfinite(ya).all()):
        return np.full(n, float(fallback), dtype=np.float64)
    try:
        zs = np.asarray(ground(xa, ya), dtype=np.float64).reshape(-1)
        if zs.shape[0] == n:
            return np.where(np.isfinite(zs), zs, float(fallback))
    except Exception:
        pass
    return np.full(n, float(fallback), dtype=np.float64)


def _in_de_point(frame, x: float, y: float) -> bool:
    try:
        return bool(germany.de_at(frame, float(x), float(y)))
    except Exception:
        return False


def _poly_area(ring: np.ndarray) -> float:
    if len(ring) < 3:
        return 0.0
    x = ring[:, 0]
    y = ring[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _point_in_poly(pt_x: float, pt_y: float, ring: np.ndarray) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i, 0]), float(ring[i, 1])
        xj, yj = float(ring[j, 0]), float(ring[j, 1])
        if ((yi > pt_y) != (yj > pt_y)) and (pt_x < (xj - xi) * (pt_y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _yaw_deg(dx: float, dy: float) -> float:
    return math.degrees(dmath.atan2(float(dy), float(dx))) % 360.0


def _road_bands(near_roads: list | None) -> list[tuple[np.ndarray, float]]:
    bands: list[tuple[np.ndarray, float]] = []
    for rd in near_roads or ():
        pts = None
        hw = 3.5
        if isinstance(rd, dict):
            pts = _finite_2d(rd.get("pts"), min_pts=2)
            hw = float(rd.get("half_w", 3.5))
        elif isinstance(rd, (tuple, list)):
            if len(rd) >= 2:
                pts = _finite_2d(rd[0], min_pts=2)
                if pts is not None:
                    try:
                        hw = float(rd[1])
                    except (TypeError, ValueError):
                        hw = 3.5
                elif len(rd) >= 3:
                    pts = _finite_2d(rd[1], min_pts=2)
                    if isinstance(rd[2], (int, float)):
                        hw = float(rd[2])
        else:
            pts = _finite_2d(getattr(rd, "pts", None), min_pts=2)
            hw = float(getattr(rd, "half_w", 3.5))
        if pts is not None:
            bands.append((pts, hw))
    return bands


def _dist_to_polyline(pt: np.ndarray, line: np.ndarray) -> tuple[float, np.ndarray]:
    best_d2 = float("inf")
    best_vec = np.array([1.0, 0.0], dtype=np.float64)
    px, py = float(pt[0]), float(pt[1])
    for i in range(len(line) - 1):
        ax, ay = float(line[i, 0]), float(line[i, 1])
        bx, by = float(line[i + 1, 0]), float(line[i + 1, 1])
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        cx, cy = ax + t * dx, ay + t * dy
        vx, vy = cx - px, cy - py
        d2 = vx * vx + vy * vy
        if d2 < best_d2:
            best_d2 = d2
            nrm = math.hypot(vx, vy)
            if nrm > 1e-9:
                best_vec = np.array([vx / nrm, vy / nrm], dtype=np.float64)
            else:
                ln = math.hypot(dx, dy)
                if ln > 1e-9:
                    best_vec = np.array([-dy / ln, dx / ln], dtype=np.float64)
    return math.sqrt(best_d2), best_vec


def _near_road_band(pt: np.ndarray, road_bands: list[tuple[np.ndarray, float]], extra_m: float = 1.5) -> bool:
    for line, hw in road_bands:
        d, _ = _dist_to_polyline(pt, line)
        if d < hw + extra_m:
            return True
    return False


def _nearest_road_dir(pt: np.ndarray, road_bands: list[tuple[np.ndarray, float]]) -> tuple[np.ndarray, np.ndarray]:
    best_d = float("inf")
    best_toward = np.array([0.0, 1.0], dtype=np.float64)
    for line, _hw in road_bands:
        d, vec = _dist_to_polyline(pt, line)
        if d < best_d:
            best_d = d
            best_toward = vec
    along = np.array([-best_toward[1], best_toward[0]], dtype=np.float64)
    return along, best_toward


def _building_footprint_xy(item) -> np.ndarray | None:
    obj = item[0] if isinstance(item, (tuple, list)) and len(item) >= 1 else item
    for attr in ("ring", "poly", "footprint", "pts"):
        raw = getattr(obj, attr, None)
        if raw is None and isinstance(obj, dict):
            raw = obj.get(attr)
        xy = _finite_2d(raw, min_pts=3)
        if xy is not None:
            return xy
    return None


def _item_tags(item) -> tuple[str, dict[str, str]]:
    obj = item[0] if isinstance(item, (tuple, list)) and len(item) >= 1 else item
    if isinstance(obj, dict):
        cls_v = str(obj.get("cls") or obj.get("class") or obj.get("type") or "").strip().lower()
        tags = _parse_tags(obj.get("tags"))
        return cls_v, tags
    cls_v = str(getattr(obj, "cls", None) or getattr(obj, "kind", None) or getattr(obj, "type", None) or "").strip().lower()
    tags = _parse_tags(getattr(obj, "tags", None))
    return cls_v, tags


def _in_box(x: float, y: float, box: tuple[float, float, float, float], margin: float = 2.0) -> bool:
    x0, y0, x1, y1 = box[:4]
    return (x0 - margin) <= x <= (x1 + margin) and (y0 - margin) <= y <= (y1 + margin)


def _fetch_cells(md, frame, box: tuple[float, float, float, float], margin_m: float = 40.0) -> list:
    if md is None or frame is None:
        return []
    x0, y0, x1, y1 = box[:4]
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    half = 0.5 * max(x1 - x0, y1 - y0) + float(margin_m)
    try:
        lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
        lat0_f, lon0_f = float(lat0), float(lon0)
        if not (math.isfinite(lat0_f) and math.isfinite(lon0_f)):
            return []
        dlat = half / 111320.0
        dlon = half / (111320.0 * max(0.2, math.cos(math.radians(lat0_f))))
        keys = list(mapcells.cells_for_bbox(lat0_f - dlat, lon0_f - dlon, lat0_f + dlat, lon0_f + dlon))
    except Exception:
        return []
    out = []
    req_layers = ("land_use", "infrastructure") if hasattr(md, "places_slim") else ("land_use", "infrastructure", "places")
    for k in keys:
        cd = landscape_de._fetch_cell(md, k, req_layers)
        if cd is not None:
            out.append((k, cd))
    return out


def _plan_soccer_pitch(
    ring: np.ndarray,
    ground,
    road_bands: list[tuple[np.ndarray, float]],
    prop_rows: list[list],
) -> SoccerPitchItem | None:
    if _poly_area(ring) < PITCH_MIN_AREA_M2:
        return None
    u = landscape_de._dominant_axis(ring)
    v = np.array([-u[1], u[0]], dtype=np.float64)
    proj_u = ring @ u
    proj_v = ring @ v
    u_min, u_max = float(proj_u.min()), float(proj_u.max())
    v_min, v_max = float(proj_v.min()), float(proj_v.max())
    span_u = u_max - u_min
    span_v = v_max - v_min
    if span_v > span_u:
        u, v = v, -u
        proj_u, proj_v = proj_v, -proj_u
        u_min, u_max = float(proj_u.min()), float(proj_u.max())
        v_min, v_max = float(proj_v.min()), float(proj_v.max())
        span_u, span_v = span_v, span_u

    if span_u < PITCH_MIN_LEN_M or span_v < PITCH_MIN_WID_M:
        return None

    half_len = min(52.5, max(18.0, 0.44 * span_u))
    half_wid = min(34.0, max(12.0, 0.44 * span_v))
    cu = 0.5 * (u_min + u_max)
    cv = 0.5 * (v_min + v_max)
    center = u * cu + v * cv
    z_center = _sample_ground_one(ground, float(center[0]), float(center[1]))

    lights: list[tuple[np.ndarray, float, np.ndarray]] = []
    for su in (-1.0, 1.0):
        for sv in (-1.0, 1.0):
            lxy = center + u * (su * (half_len + 2.2)) + v * (sv * (half_wid + 2.2))
            lz = _sample_ground_one(ground, float(lxy[0]), float(lxy[1]), z_center)
            aim = center - lxy
            nrm = float(math.hypot(float(aim[0]), float(aim[1])))
            aim_u = aim / nrm if nrm > 1e-6 else -u * su
            lights.append((lxy, lz, aim_u))

    goal_fence_half = min(half_wid, 14.0)
    fence_yaw_v = _yaw_deg(float(v[0]), float(v[1]))
    fence_yaw_u = _yaw_deg(float(u[0]), float(u[1]))

    for su in (-1.0, 1.0):
        base = center + u * (su * (half_len + 3.0))
        n_panels = max(2, int((2.0 * goal_fence_half) // CHAINLINK_STEP_M))
        xs, ys = [], []
        for idx in range(n_panels):
            s = -goal_fence_half + (idx + 0.5) * CHAINLINK_STEP_M
            pt = base + v * s
            if not _near_road_band(pt, road_bands, extra_m=1.2):
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
        if xs:
            zs = _sample_ground_batch(ground, np.array(xs), np.array(ys), z_center)
            for px, py, pz in zip(xs, ys, zs):
                prop_rows.append([CHAINLINK_GROUP, px, py, float(pz) + CHAINLINK_LIFT_M, fence_yaw_v, 1.0, BALLSTOP_HEIGHT_M, 0.0])

    n_side = max(2, int((2.0 * half_len) // CHAINLINK_STEP_M))
    for sv in (-1.0, 1.0):
        base = center + v * (sv * (half_wid + 2.5))
        xs, ys = [], []
        for idx in range(n_side):
            s = -half_len + (idx + 0.5) * CHAINLINK_STEP_M
            if abs(s) < 3.0:
                continue
            pt = base + u * s
            if not _near_road_band(pt, road_bands, extra_m=1.2):
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
        if xs:
            zs = _sample_ground_batch(ground, np.array(xs), np.array(ys), z_center)
            for px, py, pz in zip(xs, ys, zs):
                prop_rows.append([CHAINLINK_GROUP, px, py, float(pz) + CHAINLINK_LIFT_M, fence_yaw_u, 1.0, CHAINLINK_HEIGHT_M, 0.0])

    return SoccerPitchItem(
        center=center,
        axis_u=u,
        axis_v=v,
        half_len=half_len,
        half_wid=half_wid,
        z_center=z_center,
        floodlights=tuple(lights),
    )


def _plan_allotment(
    fid: str,
    ring: np.ndarray,
    ground,
    road_bands: list[tuple[np.ndarray, float]],
    building_rings: list[np.ndarray],
    prop_rows: list[list],
    lauben_out: list[AllotmentLaubeItem],
    level: str | None,
) -> None:
    if _poly_area(ring) < ALLOTMENT_MIN_AREA_M2:
        return
    u = landscape_de._dominant_axis(ring)
    v = np.array([-u[1], u[0]], dtype=np.float64)
    proj_u = ring @ u
    proj_v = ring @ v
    u_min, u_max = float(proj_u.min()), float(proj_u.max())
    v_min, v_max = float(proj_v.min()), float(proj_v.max())

    nu = max(1, int((u_max - u_min) // ALLOTMENT_PLOT_U_M))
    nv = max(1, int((v_max - v_min) // ALLOTMENT_PLOT_V_M))

    plot_count = 0
    laube_centers: list[np.ndarray] = []
    fruit_pts: list[tuple[float, float, float, float]] = []

    for iu in range(nu):
        for iv in range(nv):
            if plot_count >= ALLOTMENT_MAX_PLOTS:
                break
            cu = u_min + (iu + 0.5) * ALLOTMENT_PLOT_U_M
            cv = v_min + (iv + 0.5) * ALLOTMENT_PLOT_V_M
            c_xy = u * cu + v * cv
            if not _point_in_poly(float(c_xy[0]), float(c_xy[1]), ring):
                continue
            if _near_road_band(c_xy, road_bands, extra_m=2.0):
                continue
            if any(_point_in_poly(float(c_xy[0]), float(c_xy[1]), br) for br in building_rings):
                continue
            plot_count += 1

            if _h01(fid, iu, iv, "laube") < 0.80:
                off_u = (-0.25 if (iu % 2 == 0) else 0.25) * ALLOTMENT_PLOT_U_M
                off_v = 0.22 * ALLOTMENT_PLOT_V_M
                l_xy = c_xy + u * off_u + v * off_v
                if _point_in_poly(float(l_xy[0]), float(l_xy[1]), ring) and not _near_road_band(l_xy, road_bands, extra_m=1.5):
                    lz = _sample_ground_one(ground, float(l_xy[0]), float(l_xy[1]))
                    lauben_out.append(AllotmentLaubeItem(center=l_xy, axis_u=u, axis_v=v, z=lz))
                    laube_centers.append(l_xy)

            n_trees = 1 if level == "low" else (2 if _h01(fid, iu, iv, "ft2") < 0.55 else 1)
            for ti in range(n_trees):
                fu = (_h01(fid, iu, iv, "fu", ti) - 0.5) * (ALLOTMENT_PLOT_U_M * 0.65)
                fv = (_h01(fid, iu, iv, "fv", ti) - 0.5) * (ALLOTMENT_PLOT_V_M * 0.65)
                t_xy = c_xy + u * fu + v * fv
                if not _point_in_poly(float(t_xy[0]), float(t_xy[1]), ring):
                    continue
                if _near_road_band(t_xy, road_bands, extra_m=1.5):
                    continue
                if any(math.hypot(float(t_xy[0] - lc[0]), float(t_xy[1] - lc[1])) < 2.8 for lc in laube_centers):
                    continue
                h_tree = 3.6 + 1.2 * _h01(fid, iu, iv, "fh", ti)
                yaw_tree = 360.0 * _h01(fid, iu, iv, "fy", ti)
                fruit_pts.append((float(t_xy[0]), float(t_xy[1]), yaw_tree, h_tree))

    if fruit_pts:
        zs = _sample_ground_batch(
            ground,
            np.array([p[0] for p in fruit_pts]),
            np.array([p[1] for p in fruit_pts]),
        )
        for (px, py, yaw_t, h_t), pz in zip(fruit_pts, zs):
            prop_rows.append([ALLOTMENT_FRUIT_GROUP, px, py, float(pz), yaw_t, 1.0, h_t, 0.0])

    if level != "low":
        hedge_pts: list[tuple[float, float, float]] = []
        hedge_yaw_u = _yaw_deg(float(u[0]), float(u[1]))
        hedge_yaw_v = _yaw_deg(float(v[0]), float(v[1]))
        for iu in range(1, min(nu, 8)):
            cu = u_min + iu * ALLOTMENT_PLOT_U_M
            s = v_min + 1.0
            while s < v_max - 1.0 and len(hedge_pts) < 120:
                pt = u * cu + v * s
                if _point_in_poly(float(pt[0]), float(pt[1]), ring) and not _near_road_band(pt, road_bands, extra_m=1.4):
                    if not any(math.hypot(float(pt[0] - lc[0]), float(pt[1] - lc[1])) < 2.2 for lc in laube_centers):
                        hedge_pts.append((float(pt[0]), float(pt[1]), hedge_yaw_v))
                s += ALLOTMENT_HEDGE_STEP_M
        for iv in range(1, min(nv, 8)):
            cv = v_min + iv * ALLOTMENT_PLOT_V_M
            s = u_min + 1.0
            while s < u_max - 1.0 and len(hedge_pts) < 160:
                pt = u * s + v * cv
                if _point_in_poly(float(pt[0]), float(pt[1]), ring) and not _near_road_band(pt, road_bands, extra_m=1.4):
                    if not any(math.hypot(float(pt[0] - lc[0]), float(pt[1] - lc[1])) < 2.2 for lc in laube_centers):
                        hedge_pts.append((float(pt[0]), float(pt[1]), hedge_yaw_u))
                s += ALLOTMENT_HEDGE_STEP_M

        if hedge_pts:
            zs = _sample_ground_batch(
                ground,
                np.array([p[0] for p in hedge_pts]),
                np.array([p[1] for p in hedge_pts]),
            )
            for (px, py, hyaw), pz in zip(hedge_pts, zs):
                prop_rows.append([
                    "de_hedge",
                    px,
                    py,
                    float(pz) + ALLOTMENT_HEDGE_SEAT_M,
                    hyaw,
                    1.0,
                    ALLOTMENT_HEDGE_HEIGHT_M,
                    0.0,
                ])


def _plan_industrial_fence(
    ring: np.ndarray,
    ground,
    road_bands: list[tuple[np.ndarray, float]],
    prop_rows: list[list],
) -> None:
    if _poly_area(ring) < INDUSTRIAL_MIN_AREA_M2:
        return
    n = len(ring)
    panels: list[tuple[float, float, float]] = []
    for i in range(n):
        if len(panels) >= INDUSTRIAL_MAX_FENCE_PANELS:
            break
        a = ring[i]
        b = ring[(i + 1) % n]
        dx = float(b[0] - a[0])
        dy = float(b[1] - a[1])
        seg_len = math.hypot(dx, dy)
        if seg_len < CHAINLINK_STEP_M:
            continue
        yaw = _yaw_deg(dx, dy)
        n_step = int(seg_len // CHAINLINK_STEP_M)
        for k in range(n_step):
            if len(panels) >= INDUSTRIAL_MAX_FENCE_PANELS:
                break
            t = (k + 0.5) / max(1, n_step)
            pt = np.array([float(a[0]) + t * dx, float(a[1]) + t * dy], dtype=np.float64)
            if _near_road_band(pt, road_bands, extra_m=2.0):
                continue
            panels.append((float(pt[0]), float(pt[1]), yaw))

    if not panels:
        return
    zs = _sample_ground_batch(
        ground,
        np.array([p[0] for p in panels]),
        np.array([p[1] for p in panels]),
    )
    for (px, py, yaw), pz in zip(panels, zs):
        prop_rows.append([CHAINLINK_GROUP, px, py, float(pz) + CHAINLINK_LIFT_M, yaw, 1.0, CHAINLINK_HEIGHT_M, 0.0])


def _plan_industrial_doors(
    items: list | None,
    frame,
    industrial_rings: list[np.ndarray],
    ground,
) -> list[IndustrialDoorItem]:
    doors: list[IndustrialDoorItem] = []
    if not items:
        return doors
    for item in items:
        ring = _building_footprint_xy(item)
        if ring is None or len(ring) < 3:
            continue
        cx = float(ring[:, 0].mean())
        cy = float(ring[:, 1].mean())
        if not _in_de_point(frame, cx, cy):
            continue
        cls_v, tags = _item_tags(item)
        bld_t = tags.get("building", "")
        is_ind_bld = (cls_v in INDUSTRIAL_BUILDING_CLASSES) or (bld_t in INDUSTRIAL_BUILDING_CLASSES)
        in_ind_zone = any(_point_in_poly(cx, cy, ir) for ir in industrial_rings)
        if not (is_ind_bld or in_ind_zone):
            continue

        pts = ring[:-1] if (len(ring) > 3 and np.allclose(ring[0], ring[-1])) else ring
        if len(pts) < 3:
            continue
        x = pts[:, 0]
        y = pts[:, 1]
        signed_area2 = float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
        if signed_area2 < 0:
            pts = pts[::-1]

        best_len = 0.0
        best_a = None
        best_b = None
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            seg_len = float(math.hypot(float(b[0] - a[0]), float(b[1] - a[1])))
            if seg_len > best_len:
                best_len = seg_len
                best_a, best_b = a, b

        if best_a is None or best_len < 7.5:
            continue
        dx = float(best_b[0] - best_a[0])
        dy = float(best_b[1] - best_a[1])
        d_along = np.array([dx / best_len, dy / best_len], dtype=np.float64)
        out_normal = np.array([dy / best_len, -dx / best_len], dtype=np.float64)

        n_doors = min(3, max(1, int((best_len - 2.0) // 6.0)))
        pitch = (best_len - 2.0) / n_doors
        for k in range(n_doors):
            s = 1.0 + (k + 0.5) * pitch
            px = float(best_a[0]) + d_along[0] * s
            py = float(best_a[1]) + d_along[1] * s
            pz = _sample_ground_one(ground, px, py)
            doors.append(
                IndustrialDoorItem(
                    center_xy=np.array([px, py], dtype=np.float64),
                    d_along=d_along,
                    out_normal=out_normal,
                    z_bottom=pz,
                    width_m=3.60,
                    height_m=3.80,
                    has_dock=(best_len >= 12.0),
                )
            )
    return doors


def plan_town_edge(
    md,
    frame,
    box: tuple[float, float, float, float],
    items: list | None = None,
    near_roads: list | None = None,
    ground=None,
    *,
    existing_props: list | None = None,
    furn_plan=None,
    level: str | None = None,
    fast_pass: bool = False,
) -> TownEdgePlan:
    """Plan Phase D1 town-edge landuse features for one tile inside Germany."""
    if fast_pass or frame is None:
        return TownEdgePlan(prop_rows=[])

    prop_rows: list[list] = []
    pitches: list[SoccerPitchItem] = []
    lauben: list[AllotmentLaubeItem] = []
    glass_banks: list[TownEdgeBoxItem] = []
    parcel_lockers: list[TownEdgeBoxItem] = []

    road_bands = _road_bands(near_roads)
    building_rings = [r for r in (_building_footprint_xy(it) for it in (items or ())) if r is not None]

    existing_glass_xy: list[np.ndarray] = []
    existing_locker_xy: list[np.ndarray] = []
    if furn_plan is not None:
        for rc in getattr(furn_plan, "recyclers", ()) or ():
            existing_glass_xy.append(np.asarray(rc.xy, dtype=np.float64))
        for lk in getattr(furn_plan, "lockers", ()) or ():
            existing_locker_xy.append(np.asarray(lk.xy, dtype=np.float64))

    industrial_rings: list[np.ndarray] = []
    supermarket_pts: list[tuple[str, np.ndarray]] = []
    seen_fids: set[str] = set()

    for cell_key, cd in _fetch_cells(md, frame, box):
        layers_dict = getattr(cd, "layers", None) or {}
        for lname in ("land_use", "infrastructure", "places"):
            feats = layers_dict.get(lname)
            if feats is None or len(feats) == 0:
                continue
            cls_arr = feats.attrs.get("class")
            tags_arr = feats.attrs.get("tags")
            ids_arr = getattr(feats, "ids", None)
            for i in range(len(feats)):
                fid = f"{lname}:{ids_arr[i] if ids_arr is not None else f'{cell_key}:{i}'}"
                if fid in seen_fids:
                    continue
                seen_fids.add(fid)

                cls_v = str(cls_arr[i] or "").strip().lower() if cls_arr is not None else ""
                tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)

                is_soccer = (
                    (tags.get("leisure") == "pitch" or cls_v == "pitch")
                    and ("soccer" in tags.get("sport", "").split(";"))
                )
                is_allotment = tags.get("landuse") == "allotments" or cls_v == "allotments"
                is_industrial = tags.get("landuse") == "industrial" or cls_v == "industrial"
                is_recycling = tags.get("amenity") == "recycling" or cls_v == "recycling"
                is_locker = tags.get("amenity") == "parcel_locker" or cls_v == "parcel_locker"
                is_supermarket = (
                    tags.get("shop") == "supermarket"
                    or cls_v == "supermarket"
                    or tags.get("landuse") == "retail"
                    or tags.get("place") in ("village", "town")
                )

                if not (is_soccer or is_allotment or is_industrial or is_recycling or is_locker or is_supermarket):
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

                cx = float(poly_xy[:, 0].mean())
                cy = float(poly_xy[:, 1].mean())
                if not _in_box(cx, cy, box, margin=6.0) or not _in_de_point(frame, cx, cy):
                    continue

                ring = poly_xy[:-1] if (len(poly_xy) > 3 and np.allclose(poly_xy[0], poly_xy[-1])) else poly_xy

                if is_soccer and len(ring) >= 3:
                    pitch = _plan_soccer_pitch(ring, ground, road_bands, prop_rows)
                    if pitch is not None:
                        pitches.append(pitch)
                elif is_allotment and len(ring) >= 3:
                    _plan_allotment(fid, ring, ground, road_bands, building_rings, prop_rows, lauben, level)
                elif is_industrial and len(ring) >= 3:
                    industrial_rings.append(ring)
                    _plan_industrial_fence(ring, ground, road_bands, prop_rows)
                elif is_recycling:
                    pt = np.array([cx, cy], dtype=np.float64)
                    if not any(math.hypot(cx - float(ex[0]), cy - float(ex[1])) < 8.0 for ex in existing_glass_xy):
                        if not _near_road_band(pt, road_bands, extra_m=0.4):
                            along, toward = _nearest_road_dir(pt, road_bands)
                            pz = _sample_ground_one(ground, cx, cy)
                            glass_banks.append(TownEdgeBoxItem("altglas", pt, pz, along, toward))
                            existing_glass_xy.append(pt)
                elif is_locker:
                    pt = np.array([cx, cy], dtype=np.float64)
                    if not any(math.hypot(cx - float(ex[0]), cy - float(ex[1])) < 8.0 for ex in existing_locker_xy):
                        if not _near_road_band(pt, road_bands, extra_m=0.4):
                            along, toward = _nearest_road_dir(pt, road_bands)
                            pz = _sample_ground_one(ground, cx, cy)
                            parcel_lockers.append(TownEdgeBoxItem("packstation", pt, pz, along, toward))
                            existing_locker_xy.append(pt)
                elif is_supermarket:
                    supermarket_pts.append((fid, np.array([cx, cy], dtype=np.float64)))

    if hasattr(md, "places_slim"):
        for cell_key, _cd in _fetch_cells(md, frame, box):
            try:
                pl = mapdata.places_of(md, cell_key, kind="demand")
            except Exception:
                continue
            for cand in classifier._extract_cell_pois(pl):
                cat = (cand.category or "").lower()
                if cat not in ("supermarket", "grocery", "discount_store") and cand.brand_key not in (
                    "aldi", "lidl", "rewe", "edeka", "netto", "penny", "kaufland", "norma",
                ):
                    continue
                fid = f"places_slim:{cand.poi_id}"
                if fid in seen_fids:
                    continue
                seen_fids.add(fid)
                try:
                    pe, pn, _ = frame.geodetic_to_enu(cand.lat, cand.lon, 0.0)
                    px, py = float(pe), float(pn)
                except Exception:
                    continue
                if not (math.isfinite(px) and math.isfinite(py) and _in_box(px, py, box, margin=6.0) and _in_de_point(frame, px, py)):
                    continue
                supermarket_pts.append((fid, np.array([px, py], dtype=np.float64)))

    for _fid, spt in supermarket_pts:
        along, toward = _nearest_road_dir(spt, road_bands)
        if not any(math.hypot(float(spt[0] - ex[0]), float(spt[1] - ex[1])) < 45.0 for ex in existing_glass_xy):
            cand = spt + along * 5.0 + toward * 3.5
            if (
                _in_box(float(cand[0]), float(cand[1]), box, margin=0.0)
                and not _near_road_band(cand, road_bands, extra_m=1.2)
                and not any(_point_in_poly(float(cand[0]), float(cand[1]), br) for br in building_rings)
            ):
                cz = _sample_ground_one(ground, float(cand[0]), float(cand[1]))
                glass_banks.append(TownEdgeBoxItem("altglas", cand, cz, along, toward))
                existing_glass_xy.append(cand)
        if not any(math.hypot(float(spt[0] - ex[0]), float(spt[1] - ex[1])) < 45.0 for ex in existing_locker_xy):
            cand = spt - along * 5.0 + toward * 3.5
            if (
                _in_box(float(cand[0]), float(cand[1]), box, margin=0.0)
                and not _near_road_band(cand, road_bands, extra_m=1.2)
                and not any(_point_in_poly(float(cand[0]), float(cand[1]), br) for br in building_rings)
            ):
                cz = _sample_ground_one(ground, float(cand[0]), float(cand[1]))
                parcel_lockers.append(TownEdgeBoxItem("packstation", cand, cz, along, toward))
                existing_locker_xy.append(cand)

    industrial_doors = _plan_industrial_doors(items, frame, industrial_rings, ground)

    return TownEdgePlan(
        prop_rows=prop_rows,
        pitches=tuple(pitches),
        lauben=tuple(lauben),
        industrial_doors=tuple(industrial_doors),
        glass_banks=tuple(glass_banks),
        parcel_lockers=tuple(parcel_lockers),
    )


def _emit_quad(mb, p0, p1, p2, p3, normal, uv_rect, mat_idx: int) -> None:
    if hasattr(mb, "add_quad"):
        mb.add_quad(p0, p1, p2, p3, normal, uv_rect, mat_idx)
    elif hasattr(mb, "quad"):
        mb.quad(p0, p1, p2, p3, normal, uv_rect, mat_idx)


def _emit_box(mb, center, ax, ay, az, hx, hy, hz, uv_rect, mat_idx: int, skip_bottom: bool = True) -> None:
    if hasattr(mb, "add_box"):
        mb.add_box(center, ax, ay, az, hx, hy, hz, uv_rect, uv_rect, body_mat=mat_idx, face_mat=mat_idx, skip_bottom=skip_bottom)
    elif hasattr(mb, "prism"):
        mb.prism(center, ax, ay, az, hx, hy, hz, mat_idx)


def _emit_line_strip(mb, p_start: np.ndarray, p_end: np.ndarray, width_m: float, ground, fallback_z: float, uv_rect, mat_idx: int) -> None:
    dx = float(p_end[0] - p_start[0])
    dy = float(p_end[1] - p_start[1])
    ln = math.hypot(dx, dy)
    if ln < 0.05:
        return
    nx = -dy / ln * (width_m * 0.5)
    ny = dx / ln * (width_m * 0.5)
    za = _sample_ground_one(ground, float(p_start[0]), float(p_start[1]), fallback_z) + PITCH_LINE_LIFT_M
    zb = _sample_ground_one(ground, float(p_end[0]), float(p_end[1]), fallback_z) + PITCH_LINE_LIFT_M
    p0 = np.array([float(p_start[0]) - nx, float(p_start[1]) - ny, za], dtype=np.float64)
    p1 = np.array([float(p_end[0]) - nx, float(p_end[1]) - ny, zb], dtype=np.float64)
    p2 = np.array([float(p_end[0]) + nx, float(p_end[1]) + ny, zb], dtype=np.float64)
    p3 = np.array([float(p_start[0]) + nx, float(p_start[1]) + ny, za], dtype=np.float64)
    _emit_quad(mb, p0, p1, p2, p3, np.array([0.0, 0.0, 1.0], dtype=np.float64), uv_rect, mat_idx)


def bake(mb, plan: TownEdgePlan, ground, uv_map: dict | None = None, mat_idx: int = 0) -> None:
    """Append Phase D1 town-edge geometry to `_MeshBuilder`-like `mb`."""
    if mb is None or plan is None or not plan.has_any:
        return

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

    white_uv = _uv("altglas_w")
    steel_uv = _uv("steel")
    wood_uv = _uv("wood")
    conc_uv = _uv("concrete")
    glass_uv = _uv("glass")
    red_uv = _uv("packstation")

    for p in plan.pitches:
        u, v = p.axis_u, p.axis_v
        hl, hw = p.half_len, p.half_wid
        c = p.center
        zc = p.z_center

        c_nw = c - u * hl + v * hw
        c_ne = c + u * hl + v * hw
        c_se = c + u * hl - v * hw
        c_sw = c - u * hl - v * hw
        _emit_line_strip(mb, c_nw, c_ne, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
        _emit_line_strip(mb, c_ne, c_se, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
        _emit_line_strip(mb, c_se, c_sw, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
        _emit_line_strip(mb, c_sw, c_nw, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
        _emit_line_strip(mb, c - v * hw, c + v * hw, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)

        r_cc = min(9.15, 0.5 * hw)
        n_seg = 16
        for si in range(n_seg):
            a0 = 2.0 * math.pi * si / n_seg
            a1 = 2.0 * math.pi * (si + 1) / n_seg
            p0 = c + u * (r_cc * math.cos(a0)) + v * (r_cc * math.sin(a0))
            p1 = c + u * (r_cc * math.cos(a1)) + v * (r_cc * math.sin(a1))
            _emit_line_strip(mb, p0, p1, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)

        pen_d = min(16.5, hl * 0.34)
        pen_hw = min(20.16, hw * 0.65)
        goal_hw = min(GOAL_WIDTH_M * 0.5, hw * 0.35)
        ax_u = np.array([float(u[0]), float(u[1]), 0.0], dtype=np.float64)
        ax_v = np.array([float(v[0]), float(v[1]), 0.0], dtype=np.float64)

        for su in (-1.0, 1.0):
            end_c = c + u * (su * hl)
            in_u = -su * u
            pb_l = end_c + v * pen_hw
            pb_r = end_c - v * pen_hw
            pb_fl = pb_l + in_u * pen_d
            pb_fr = pb_r + in_u * pen_d
            _emit_line_strip(mb, pb_l, pb_fl, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
            _emit_line_strip(mb, pb_fl, pb_fr, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)
            _emit_line_strip(mb, pb_fr, pb_r, PITCH_LINE_W_M, ground, zc, white_uv, atlas_mat)

            gz = _sample_ground_one(ground, float(end_c[0]), float(end_c[1]), zc)
            for sv in (-1.0, 1.0):
                post_xy = end_c + v * (sv * goal_hw)
                pz = _sample_ground_one(ground, float(post_xy[0]), float(post_xy[1]), gz)
                _emit_box(
                    mb,
                    np.array([float(post_xy[0]), float(post_xy[1]), pz + GOAL_HEIGHT_M * 0.5]),
                    ax_u, ax_v, axis_z,
                    0.06, 0.06, GOAL_HEIGHT_M * 0.5,
                    white_uv, atlas_mat,
                )
                back_xy = post_xy + u * (su * GOAL_DEPTH_M * 0.5)
                _emit_box(
                    mb,
                    np.array([float(back_xy[0]), float(back_xy[1]), pz + 0.05]),
                    ax_u, ax_v, axis_z,
                    GOAL_DEPTH_M * 0.5, 0.04, 0.04,
                    white_uv, atlas_mat,
                )
            _emit_box(
                mb,
                np.array([float(end_c[0]), float(end_c[1]), gz + GOAL_HEIGHT_M]),
                ax_u, ax_v, axis_z,
                0.06, goal_hw + 0.06, 0.06,
                white_uv, atlas_mat, skip_bottom=False,
            )

        for lxy, lz, aim_u in p.floodlights:
            fl_z = _sample_ground_one(ground, float(lxy[0]), float(lxy[1]), lz)
            ax_aim = np.array([float(aim_u[0]), float(aim_u[1]), 0.0], dtype=np.float64)
            ax_lat = np.array([-float(aim_u[1]), float(aim_u[0]), 0.0], dtype=np.float64)
            _emit_box(
                mb,
                np.array([float(lxy[0]), float(lxy[1]), fl_z + FLOODLIGHT_HEIGHT_M * 0.5]),
                ax_aim, ax_lat, axis_z,
                0.11, 0.11, FLOODLIGHT_HEIGHT_M * 0.5,
                steel_uv, atlas_mat,
            )
            _emit_box(
                mb,
                np.array([float(lxy[0]) + aim_u[0] * 0.25, float(lxy[1]) + aim_u[1] * 0.25, fl_z + FLOODLIGHT_HEIGHT_M]),
                ax_aim, ax_lat, axis_z,
                0.18, 0.85, 0.22,
                white_uv, atlas_mat, skip_bottom=False,
            )

    for lb in plan.lauben:
        ax = np.array([float(lb.axis_u[0]), float(lb.axis_u[1]), 0.0], dtype=np.float64)
        ay = np.array([float(lb.axis_v[0]), float(lb.axis_v[1]), 0.0], dtype=np.float64)
        lx, ly = float(lb.center[0]), float(lb.center[1])
        lz = _sample_ground_one(ground, lx, ly, lb.z)
        _emit_box(
            mb,
            np.array([lx, ly, lz + lb.wall_h * 0.5]),
            ax, ay, axis_z,
            lb.half_len, lb.half_wid, lb.wall_h * 0.5,
            wood_uv, atlas_mat,
        )
        _emit_box(
            mb,
            np.array([lx, ly, lz + lb.wall_h + lb.roof_h * 0.25]),
            ax, ay, axis_z,
            lb.half_len + 0.18, lb.half_wid + 0.18, lb.roof_h * 0.25,
            steel_uv, atlas_mat, skip_bottom=False,
        )
        _emit_box(
            mb,
            np.array([lx - lb.axis_v[0] * (lb.half_wid + 0.02), ly - lb.axis_v[1] * (lb.half_wid + 0.02), lz + 1.25]),
            ax, ay, axis_z,
            0.42, 0.02, 0.36,
            glass_uv, atlas_mat,
        )

    for door in plan.industrial_doors:
        ax = np.array([float(door.d_along[0]), float(door.d_along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(door.out_normal[0]), float(door.out_normal[1]), 0.0], dtype=np.float64)
        dx, dy = float(door.center_xy[0]), float(door.center_xy[1])
        dz = _sample_ground_one(ground, dx, dy, door.z_bottom)
        hw = door.width_m * 0.5
        hh = door.height_m * 0.5
        _emit_box(
            mb,
            np.array([dx + ay[0] * 0.04, dy + ay[1] * 0.04, dz + hh]),
            ax, ay, axis_z,
            hw + 0.12, 0.05, hh + 0.08,
            steel_uv, atlas_mat,
        )
        _emit_box(
            mb,
            np.array([dx + ay[0] * 0.07, dy + ay[1] * 0.07, dz + hh]),
            ax, ay, axis_z,
            hw, 0.03, hh,
            conc_uv, atlas_mat,
        )
        if door.has_dock:
            _emit_box(
                mb,
                np.array([dx + ay[0] * 0.95, dy + ay[1] * 0.95, dz + 0.06]),
                ax, ay, axis_z,
                hw + 0.30, 0.90, 0.08,
                conc_uv, atlas_mat,
            )

    alt_uvs = (_uv("altglas_w"), _uv("altglas_b"), _uv("altglas_g"))
    for gb in plan.glass_banks:
        ax = np.array([float(gb.along[0]), float(gb.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(gb.toward_road[0]), float(gb.toward_road[1]), 0.0], dtype=np.float64)
        rx, ry = float(gb.xy[0]), float(gb.xy[1])
        rz = _sample_ground_one(ground, rx, ry, gb.z)
        for idx_b, b_off in enumerate((-0.92, 0.0, 0.92)):
            _emit_box(
                mb,
                np.array([rx + ax[0] * b_off, ry + ax[1] * b_off, rz + 0.66]),
                ax, ay, axis_z,
                0.40, 0.44, 0.76,
                alt_uvs[idx_b], atlas_mat,
            )

    for lk in plan.parcel_lockers:
        ax = np.array([float(lk.along[0]), float(lk.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(lk.toward_road[0]), float(lk.toward_road[1]), 0.0], dtype=np.float64)
        lx, ly = float(lk.xy[0]), float(lk.xy[1])
        lz = _sample_ground_one(ground, lx, ly, lk.z)
        _emit_box(
            mb,
            np.array([lx, ly, lz + 0.96]),
            ax, ay, axis_z,
            1.20, 0.34, 1.08,
            red_uv, atlas_mat,
        )
        _emit_box(
            mb,
            np.array([lx, ly, lz + 2.06]),
            ax, ay, axis_z,
            1.24, 0.38, 0.04,
            steel_uv, atlas_mat, skip_bottom=False,
        )
