"""Phase C: Topography, Railway Infrastructure & Tall Landmarks (`BNE_DE_STREET_IMMERSION`).

Deterministic, pure tile planner + mesh-baking helpers for:
- **Real Railways** (`railway=rail`, `electrified=contact_line`/`yes`, `railway=halt`/`station`, `railway=platform`):
  - Paved village/town railway platforms (`railway=platform` or inferred at `railway=halt`/`station`)
  - Authentic DB-style blue station name signs (`render_station_sign` + `get_sign_entries` + mesh-baked quads)
  - Platform shelters (`busshelter` Forest prop rows)
  - Overhead catenary masts every ~60 m along electrified `railway=rail` lines (`catmast_eu` Forest prop rows)
- **Telecom Masts** (`man_made=mast`, `tower:type=communication`):
  - Red-and-white lattice communication towers on hills/ridges (mesh-baked tapered lattice + `DE_RAIL_GROUPS` spec)
- **Retaining Walls & Low-Clearance Underpasses** (`barrier=retaining_wall`, `embankment=yes`, `maxheight=*`):
  - Concrete/stone retaining walls along hillside cuts and road/rail embankments
  - Authentic German `DE:265` height-limit signs (`3.8 m`, etc.) ahead of low railway underpasses and bridges
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

import dmath
import germany
import mapcells
import mapgeom
import roads as roadsmod

from . import furniture_de
from . import texture_atlas


CATENARY_GROUP = "catmast_eu"
CATENARY_HEIGHT_M = 9.3
CATENARY_SPACING_M = 60.0
CATENARY_OFFSET_M = 3.45
CATENARY_DEDUPE_M = 15.0
CATENARY_ROAD_CLEAR_M = 2.0
CATENARY_TRACK_CLEAR_M = 2.6

SHELTER_GROUP = "busshelter"
SHELTER_HEIGHT_M = 2.90

TELECOM_MAST_GROUP = "de_telecom_mast"
TELECOM_DEFAULT_HEIGHT_M = 42.0

DE_RAIL_GROUPS: dict[str, dict[str, Any]] = {
    CATENARY_GROUP: {
        "height_m": CATENARY_HEIGHT_M,
        "group_max_m": 700,
        "one_spelling": True,
        "existing_in_trees_lua": True,
        "description": "European steel H-beam railway catenary mast (~60 m spacing)",
    },
    "pylon": {
        "height_m": 35.8,
        "group_max_m": 1500,
        "one_spelling": True,
        "existing_in_trees_lua": True,
        "description": "Steel lattice HV transmission pylon (power=tower)",
    },
    SHELTER_GROUP: {
        "height_m": SHELTER_HEIGHT_M,
        "group_max_m": 600,
        "one_spelling": True,
        "existing_in_trees_lua": True,
        "description": "Glass/steel passenger shelter for rural railway halts",
    },
    TELECOM_MAST_GROUP: {
        "height_m": TELECOM_DEFAULT_HEIGHT_M,
        "group_max_m": 2000,
        "one_spelling": True,
        "existing_in_trees_lua": True,
        "description": "Aviation-red lattice communication tower (trees.lua Forest prop)",
    },
}

_PLATFORM_HEIGHT_M = 0.55
_PLATFORM_DEFAULT_WIDTH_M = 3.4
_PLATFORM_TRACK_OFFSET_M = 2.8
_PLATFORM_STATION_LEN_M = 65.0
_PLATFORM_HALT_LEN_M = 45.0

_WALL_MAX_SEG_M = 12.0
_WALL_DEFAULT_HEIGHT_M = 2.4
_WALL_THICK_M = 0.48
_EMBANKMENT_OFFSET_M = 4.2

_DE265_APPROACH_M = 18.0
_DE265_MAX_VALID_M = 4.6

_MAXHEIGHT_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


@dataclass(frozen=True)
class PlatformItem:
    poly_xy: np.ndarray
    center_xy: np.ndarray
    along: np.ndarray
    normal: np.ndarray
    z: float
    length_m: float
    width_m: float
    name: str


@dataclass(frozen=True)
class StationSignItem:
    xy: np.ndarray
    z: float
    along: np.ndarray
    normal: np.ndarray
    name: str
    atlas_key: str


@dataclass(frozen=True)
class TelecomMastItem:
    xy: np.ndarray
    z: float
    height_m: float
    yaw_deg: float
    is_comm: bool = True


@dataclass(frozen=True)
class RetainingWallItem:
    segments: tuple[tuple[np.ndarray, np.ndarray, float], ...]
    height_m: float = _WALL_DEFAULT_HEIGHT_M
    thick_m: float = _WALL_THICK_M
    style: str = "concrete"


@dataclass(frozen=True)
class MaxHeightSignItem:
    xy: np.ndarray
    z: float
    along: np.ndarray
    toward_traffic: np.ndarray
    maxheight_m: float
    label: str
    atlas_key: str


@dataclass
class RailLandmarksPlan:
    prop_rows: list[list]
    platforms: tuple[PlatformItem, ...] = ()
    station_signs: tuple[StationSignItem, ...] = ()
    telecom_masts: tuple[TelecomMastItem, ...] = ()
    retaining_walls: tuple[RetainingWallItem, ...] = ()
    maxheight_signs: tuple[MaxHeightSignItem, ...] = ()
    catenary_masts: int = 0
    shelters: int = 0

    @property
    def has_any(self) -> bool:
        return bool(
            self.prop_rows
            or self.platforms
            or self.station_signs
            or self.telecom_masts
            or self.retaining_walls
            or self.maxheight_signs
        )


def _h01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def _yaw_deg(dx: float, dy: float) -> float:
    return math.degrees(dmath.atan2(float(dy), float(dx))) % 360.0


def _parse_tags(raw) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k).strip().lower(): str(v).strip() for k, v in raw.items() if v is not None}
    if not raw:
        return {}
    try:
        got = json.loads(str(raw))
        if isinstance(got, dict):
            return {str(k).strip().lower(): str(v).strip() for k, v in got.items() if v is not None}
    except Exception:
        pass
    return {}


def _parse_maxheight_m(raw) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s or s in ("none", "default", "unsigned", "below_default", "no"):
        return None
    m = _MAXHEIGHT_RE.search(s)
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(val) or val <= 1.2 or val >= _DE265_MAX_VALID_M:
        return None
    return round(val, 2)


def _format_maxheight_label(val_m: float) -> str:
    txt = f"{val_m:.2f}".rstrip("0").rstrip(".")
    if "." not in txt:
        txt += ".0"
    return f"{txt} m"


def _sample_ground_one(ground, x: float, y: float, fallback: float = 0.0) -> float:
    if ground is None or not (math.isfinite(x) and math.isfinite(y)):
        return float(fallback)
    try:
        zs = np.asarray(
            ground(np.array([x], dtype=np.float64), np.array([y], dtype=np.float64)),
            dtype=np.float64,
        ).reshape(-1)
        if len(zs) and math.isfinite(float(zs[0])):
            return float(zs[0])
    except TypeError:
        try:
            zs = np.asarray(ground(np.array([[x, y]], dtype=np.float64)), dtype=np.float64).reshape(-1)
            if len(zs) and math.isfinite(float(zs[0])):
                return float(zs[0])
        except Exception:
            pass
    except Exception:
        pass
    return float(fallback)


def _sample_ground_many(ground, xs: np.ndarray, ys: np.ndarray, fallback: float = 0.0) -> np.ndarray:
    n = len(xs)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    if ground is None:
        return np.full(n, float(fallback), dtype=np.float64)
    xs_a = np.asarray(xs, dtype=np.float64)
    ys_a = np.asarray(ys, dtype=np.float64)
    try:
        zs = np.asarray(ground(xs_a, ys_a), dtype=np.float64).reshape(-1)
    except TypeError:
        try:
            zs = np.asarray(ground(np.column_stack([xs_a, ys_a])), dtype=np.float64).reshape(-1)
        except Exception:
            return np.full(n, float(fallback), dtype=np.float64)
    except Exception:
        return np.full(n, float(fallback), dtype=np.float64)
    if len(zs) != n:
        return np.full(n, float(fallback), dtype=np.float64)
    return np.where(np.isfinite(zs), zs, float(fallback))


def _in_de_point(frame, x: float, y: float) -> bool:
    if frame is None or not (math.isfinite(x) and math.isfinite(y)):
        return False
    try:
        return bool(germany.de_at(frame, np.array([x], dtype=np.float64), np.array([y], dtype=np.float64))[0])
    except Exception:
        return False


def _bbox_cells(frame, box: tuple[float, float, float, float], margin_m: float = 80.0) -> list:
    x0, y0, x1, y1 = box[:4]
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    half = 0.5 * max(x1 - x0, y1 - y0) + float(margin_m)
    try:
        lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
        lat0_f, lon0_f = float(lat0), float(lon0)
        if not (math.isfinite(lat0_f) and math.isfinite(lon0_f)):
            return []
        dlat = half / 111320.0
        dlon = half / (111320.0 * max(0.2, math.cos(math.radians(lat0_f))))
        return list(mapcells.cells_for_bbox(lat0_f - dlat, lon0_f - dlon, lat0_f + dlat, lon0_f + dlon))
    except Exception:
        return []


def _fetch_cell(md, cell_key, layers: tuple[str, ...]):
    if md is None:
        return None
    try:
        return md.cell(cell_key, layers=layers, kind="demand")
    except TypeError:
        try:
            return md.cell(cell_key, layers=layers)
        except TypeError:
            try:
                return md.cell(cell_key)
            except Exception:
                return None
    except Exception:
        return None


def _to_enu_xy(feats, frame, ring) -> np.ndarray | None:
    arr = np.asarray(ring, dtype=np.float64)
    if arr.ndim != 2 or len(arr) == 0 or arr.shape[1] < 2:
        return None
    try:
        e, n = mapgeom.enu_xy(feats, frame, arr)
    except Exception:
        e, n, _ = frame.geodetic_to_enu(arr[:, 1], arr[:, 0], np.zeros(len(arr), dtype=np.float64))
    xy = np.column_stack([np.asarray(e, dtype=np.float64), np.asarray(n, dtype=np.float64)])
    return xy if np.isfinite(xy).all() else None


def _attr_str(feats, name: str, idx: int) -> str:
    arr = getattr(feats, "attrs", {}).get(name) if hasattr(feats, "attrs") else None
    if arr is None or idx >= len(arr) or arr[idx] is None:
        return ""
    return str(arr[idx]).strip()


def _in_box(x: float, y: float, box: tuple[float, float, float, float], pad: float = 0.0) -> bool:
    return (box[0] - pad) <= x <= (box[2] + pad) and (box[1] - pad) <= y <= (box[3] + pad)


def _box_touches(xy: np.ndarray, box: tuple[float, float, float, float], margin: float = 60.0) -> bool:
    if len(xy) == 0:
        return False
    return not (
        xy[:, 0].max() < box[0] - margin
        or xy[:, 0].min() > box[2] + margin
        or xy[:, 1].max() < box[1] - margin
        or xy[:, 1].min() > box[3] + margin
    )


def _point_to_seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> tuple[float, float, float]:
    dx = bx - ax
    dy = by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - ax, py - ay), ax, ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    qx = ax + t * dx
    qy = ay + t * dy
    return math.hypot(px - qx, py - qy), qx, qy


def _min_dist_to_polylines(x: float, y: float, lines: list[np.ndarray]) -> float:
    best = float("inf")
    for line in lines:
        for i in range(len(line) - 1):
            d, _, _ = _point_to_seg_dist(x, y, float(line[i, 0]), float(line[i, 1]), float(line[i + 1, 0]), float(line[i + 1, 1]))
            if d < best:
                best = d
    return best


def _extract_road_polylines(near_roads: list | None) -> list[tuple[np.ndarray, float]]:
    out: list[tuple[np.ndarray, float]] = []
    for r in near_roads or ():
        if isinstance(r, dict):
            pts = r.get("xy") if "xy" in r else r.get("pts")
            hw = float(r.get("half_width", r.get("hw", 3.5)))
        elif isinstance(r, (tuple, list)) and len(r) >= 3 and not isinstance(r[0], (list, tuple, np.ndarray)):
            sp = r[1]
            pts = r[2]
            if hasattr(sp, "half_w"):
                hw = float(sp.half_w)
            elif hasattr(sp, "width"):
                hw = float(sp.width) * 0.5
            else:
                hw = 3.5
        elif isinstance(r, (tuple, list)) and len(r) >= 2:
            pts = r[0]
            hw = float(r[1]) if isinstance(r[1], (int, float)) else 3.5
        elif hasattr(r, "pts"):
            pts = r.pts
            hw = float(getattr(r, "width", 7.0)) * 0.5
        else:
            pts = r
            hw = 3.5
        try:
            arr = np.asarray(pts, dtype=np.float64)
        except (TypeError, ValueError):
            continue
        if arr.ndim == 2 and len(arr) >= 2 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
            out.append((np.ascontiguousarray(arr[:, :2], dtype=np.float64), hw))
    return out


def _road_clear(x: float, y: float, road_lines: list[tuple[np.ndarray, float]], extra_m: float = 1.5) -> bool:
    for line, hw in road_lines:
        for i in range(len(line) - 1):
            d, _, _ = _point_to_seg_dist(x, y, float(line[i, 0]), float(line[i, 1]), float(line[i + 1, 0]), float(line[i + 1, 1]))
            if d < hw + extra_m:
                return False
    return True


def _sample_polyline_at(xy: np.ndarray, s_target: float) -> tuple[np.ndarray, np.ndarray] | None:
    if len(xy) < 2:
        return None
    acc = 0.0
    for i in range(len(xy) - 1):
        p0 = xy[i]
        p1 = xy[i + 1]
        d = p1 - p0
        seg_l = float(math.hypot(float(d[0]), float(d[1])))
        if seg_l < 1e-6:
            continue
        if acc + seg_l >= s_target:
            u = max(0.0, min(1.0, (s_target - acc) / seg_l))
            pos = p0 + u * d
            tan = d / seg_l
            return pos, tan
        acc += seg_l
    return None


def _polyline_length(xy: np.ndarray) -> float:
    if len(xy) < 2:
        return 0.0
    d = np.diff(xy, axis=0)
    return float(np.hypot(d[:, 0], d[:, 1]).sum())


def _is_inactive(tags: dict[str, str]) -> bool:
    for k in ("proposed", "construction", "abandoned", "disused", "razed"):
        v = tags.get(k, "").lower()
        if v and v not in ("no", "false", "0"):
            return True
    return False


def _subdivide_polyline(xy: np.ndarray, box: tuple[float, float, float, float], max_seg_m: float) -> list[tuple[np.ndarray, np.ndarray]]:
    segs: list[tuple[np.ndarray, np.ndarray]] = []
    for i in range(len(xy) - 1):
        p0 = xy[i]
        p1 = xy[i + 1]
        d = p1 - p0
        seg_l = float(math.hypot(float(d[0]), float(d[1])))
        if seg_l < 0.4:
            continue
        n_sub = max(1, int(math.ceil(seg_l / max_seg_m)))
        for k in range(n_sub):
            a = p0 + (k / n_sub) * d
            b = p0 + ((k + 1) / n_sub) * d
            mid = 0.5 * (a + b)
            if _in_box(float(mid[0]), float(mid[1]), box, pad=12.0):
                segs.append((a, b))
    return segs


def _nearest_track_projection(
    x: float,
    y: float,
    tracks: list[np.ndarray],
) -> tuple[float, np.ndarray, np.ndarray] | None:
    best_d = float("inf")
    best_proj = None
    best_tan = None
    for tr in tracks:
        for i in range(len(tr) - 1):
            ax, ay = float(tr[i, 0]), float(tr[i, 1])
            bx, by = float(tr[i + 1, 0]), float(tr[i + 1, 1])
            d, qx, qy = _point_to_seg_dist(x, y, ax, ay, bx, by)
            if d < best_d:
                seg_l = math.hypot(bx - ax, by - ay)
                if seg_l > 1e-6:
                    best_d = d
                    best_proj = np.array([qx, qy], dtype=np.float64)
                    best_tan = np.array([(bx - ax) / seg_l, (by - ay) / seg_l], dtype=np.float64)
    if best_proj is None or best_tan is None:
        return None
    return best_d, best_proj, best_tan


def _make_rect_poly(center_xy: np.ndarray, along: np.ndarray, normal: np.ndarray, length_m: float, width_m: float) -> np.ndarray:
    hl = 0.5 * length_m
    hw = 0.5 * width_m
    return np.array(
        [
            center_xy - along * hl - normal * hw,
            center_xy + along * hl - normal * hw,
            center_xy + along * hl + normal * hw,
            center_xy - along * hl + normal * hw,
        ],
        dtype=np.float64,
    )


def plan_rail_and_landmarks(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list | None,
    ground,
    level: str = "medium",
    fast_pass: bool = False,
    existing_props: list[list] | None = None,
) -> RailLandmarksPlan:
    """Plan German railway infrastructure, telecom masts, retaining walls, and DE:265 signs for one tile."""
    if fast_pass or frame is None:
        return RailLandmarksPlan(prop_rows=[])

    road_lines = _extract_road_polylines(near_roads)
    cells = _bbox_cells(frame, box, margin_m=80.0) if md is not None else []

    rail_tracks: list[tuple[str, np.ndarray, bool, dict[str, str]]] = []
    explicit_platforms: list[tuple[str, np.ndarray, bool, str]] = []
    station_nodes: list[tuple[str, np.ndarray, str, str]] = []
    telecom_candidates: list[tuple[str, np.ndarray, dict[str, str]]] = []
    wall_lines: list[tuple[str, np.ndarray, str, float]] = []
    underpass_roads: list[tuple[str, np.ndarray, float, float]] = []
    rail_bridges: list[tuple[np.ndarray, float | None]] = []

    seen_rails: set[str] = set()
    seen_plats: set[str] = set()
    seen_stations: set[str] = set()
    seen_masts: set[str] = set()
    seen_walls: set[str] = set()
    seen_roads: set[str] = set()

    for key in cells:
        cell = _fetch_cell(md, key, ("roads", "infrastructure", "buildings"))
        if cell is None:
            continue
        layers = getattr(cell, "layers", {}) or {}

        # 1. Roads layer: railway tracks, embankments, road maxheight underpasses, rail bridges
        rf = layers.get("roads")
        if rf is not None and len(getattr(rf, "kind", ())):
            n_r = len(rf.kind)
            tags_arr = rf.attrs.get("tags") if hasattr(rf, "attrs") else None
            for i in range(n_r):
                if int(rf.kind[i]) != 2:
                    continue
                fid = str(rf.ids[i])
                cls = _attr_str(rf, "class", i).lower()
                sub = _attr_str(rf, "subclass", i).lower()
                osm_rw = _attr_str(rf, "osm_railway", i).lower()
                osm_el = _attr_str(rf, "osm_electrified", i).lower()
                tags = _parse_tags(tags_arr[i] if tags_arr is not None and i < len(tags_arr) else None)
                rw_tag = tags.get("railway", "").lower()

                is_rail = (cls == "rail" or sub == "rail" or osm_rw == "rail" or rw_tag == "rail") and not (
                    cls in ("tram", "light_rail", "subway", "disused", "abandoned", "razed", "construction")
                    or osm_rw in ("tram", "light_rail", "subway", "disused", "abandoned", "razed", "construction", "proposed")
                    or rw_tag in ("tram", "light_rail", "subway", "disused", "abandoned", "razed", "construction", "proposed")
                )
                if is_rail:
                    if fid in seen_rails or _is_inactive(tags):
                        continue
                    seen_rails.add(fid)
                    el_val = osm_el or tags.get("electrified", "").lower()
                    is_electrified = el_val in ("contact_line", "yes")
                    for part in rf.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(rf, frame, ring)
                            if xy is None or len(xy) < 2 or not _box_touches(xy, box, margin=80.0):
                                continue
                            rail_tracks.append((fid, xy, is_electrified, tags))
                            is_bridge = tags.get("bridge", "").lower() in ("yes", "viaduct", "1", "true") or _attr_str(rf, "is_bridge", i).lower() in ("1", "true")
                            if is_bridge:
                                rail_bridges.append((xy, _parse_maxheight_m(tags.get("maxheight"))))
                            if tags.get("embankment", "").lower() in ("yes", "1", "true"):
                                wall_lines.append((f"emb_r_{fid}", xy, "concrete", 2.0))
                    continue

                # Non-rail road features: retaining walls, embankments, maxheight underpasses
                if fid not in seen_roads:
                    seen_roads.add(fid)
                    mh = _parse_maxheight_m(tags.get("maxheight"))
                    if mh is None:
                        mh_attr = rf.attrs.get("max_height_m") if hasattr(rf, "attrs") else None
                        if mh_attr is not None and i < len(mh_attr) and mh_attr[i] is not None:
                            try:
                                mh_f = float(mh_attr[i])
                                if 1.2 < mh_f < _DE265_MAX_VALID_M:
                                    mh = round(mh_f, 2)
                            except (TypeError, ValueError):
                                pass
                    is_tunnel = tags.get("tunnel", "").lower() in ("yes", "1", "true") or tags.get("covered", "").lower() in ("yes", "1", "true")
                    is_emb = tags.get("embankment", "").lower() in ("yes", "1", "true")
                    is_ret = cls == "retaining_wall" or tags.get("barrier", "").lower() == "retaining_wall"
                    if mh is not None or is_emb or is_ret:
                        for part in rf.parts(i):
                            for ring in part:
                                xy = _to_enu_xy(rf, frame, ring)
                                if xy is None or len(xy) < 2 or not _box_touches(xy, box, margin=60.0):
                                    continue
                                if is_ret:
                                    style = "stone" if tags.get("material", "").lower() in ("stone", "masonry", "brick") else "concrete"
                                    wall_lines.append((f"rw_{fid}", xy, style, 2.5))
                                elif is_emb:
                                    wall_lines.append((f"emb_{fid}", xy, "concrete", 2.0))
                                if mh is not None and (is_tunnel or tags.get("bridge", "").lower() in ("yes", "1", "true") or rail_bridges or True):
                                    underpass_roads.append((fid, xy, mh, 3.8))

        # 2. Infrastructure layer: platforms, stations/halts, masts, retaining walls
        inf = layers.get("infrastructure")
        if inf is not None and len(getattr(inf, "kind", ())):
            n_i = len(inf.kind)
            tags_arr = inf.attrs.get("tags") if hasattr(inf, "attrs") else None
            for i in range(n_i):
                fid = str(inf.ids[i])
                k = int(inf.kind[i])
                cls = _attr_str(inf, "class", i).lower()
                tags = _parse_tags(tags_arr[i] if tags_arr is not None and i < len(tags_arr) else None)
                name_raw = _attr_str(inf, "name", i) or tags.get("name", "")
                rw_tag = tags.get("railway", "").lower()

                # Platforms
                if cls in ("platform", "railway_platform") or rw_tag == "platform":
                    if fid in seen_plats or k not in (2, 3):
                        continue
                    seen_plats.add(fid)
                    for part in inf.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(inf, frame, ring)
                            if xy is not None and len(xy) >= 2 and _box_touches(xy, box, margin=60.0):
                                explicit_platforms.append((fid, xy, k == 3, name_raw))
                                break
                    continue

                # Stations / halts
                if cls in ("railway_station", "railway_halt") or rw_tag in ("station", "halt"):
                    if fid in seen_stations:
                        continue
                    seen_stations.add(fid)
                    for part in inf.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(inf, frame, ring)
                            if xy is not None and len(xy) >= 1:
                                c_xy = xy.mean(axis=0)
                                if _in_box(float(c_xy[0]), float(c_xy[1]), box, pad=60.0):
                                    st_kind = "station" if (cls == "railway_station" or rw_tag == "station") else "halt"
                                    station_nodes.append((fid, c_xy, name_raw, st_kind))
                                break
                    continue

                # Telecom / communication masts
                mm = tags.get("man_made", "").lower()
                tt = tags.get("tower:type", "").lower()
                if (cls in ("mast", "communication_tower") or mm == "mast" or tt == "communication") and tags.get("power", "").lower() not in ("pole", "tower"):
                    if fid in seen_masts:
                        continue
                    seen_masts.add(fid)
                    for part in inf.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(inf, frame, ring)
                            if xy is not None and len(xy) >= 1:
                                c_xy = xy.mean(axis=0)
                                if _in_box(float(c_xy[0]), float(c_xy[1]), box, pad=40.0):
                                    telecom_candidates.append((fid, c_xy, tags))
                                break
                    continue

                # Retaining walls
                if cls == "retaining_wall" or tags.get("barrier", "").lower() == "retaining_wall":
                    if fid in seen_walls or k not in (2, 3):
                        continue
                    seen_walls.add(fid)
                    style = "stone" if tags.get("material", "").lower() in ("stone", "masonry", "brick") else "concrete"
                    for part in inf.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(inf, frame, ring)
                            if xy is not None and len(xy) >= 2 and _box_touches(xy, box, margin=40.0):
                                wall_lines.append((f"inf_{fid}", xy, style, 2.6))
                                break

    prop_rows: list[list] = []
    platforms_out: list[PlatformItem] = []
    signs_out: list[StationSignItem] = []
    masts_out: list[TelecomMastItem] = []
    walls_out: list[RetainingWallItem] = []
    mh_signs_out: list[MaxHeightSignItem] = []
    catenary_count = 0
    shelter_count = 0

    # --- 1. Overhead Catenary Masts (~60 m along electrified railway=rail) ---
    existing_cat_xy: list[tuple[float, float]] = []
    existing_shelter_xy: list[tuple[float, float]] = []
    existing_mast_xy: list[tuple[float, float]] = []
    for row in existing_props or ():
        if not row:
            continue
        grp = str(row[0])
        if grp.startswith("catmast"):
            existing_cat_xy.append((float(row[1]), float(row[2])))
        elif grp.startswith("busshelter"):
            existing_shelter_xy.append((float(row[1]), float(row[2])))
        elif grp in (TELECOM_MAST_GROUP, "celltower"):
            existing_mast_xy.append((float(row[1]), float(row[2])))

    track_polylines = [xy for _, xy, _, _ in rail_tracks]
    for fid, xy, is_elec, tags in rail_tracks:
        if not is_elec:
            continue
        if tags.get("tunnel", "").lower() in ("yes", "1", "true"):
            continue
        total_len = _polyline_length(xy)
        if total_len < 10.0:
            continue
        s = 0.5 * CATENARY_SPACING_M if total_len >= CATENARY_SPACING_M else 0.5 * total_len
        idx_mast = 0
        while s < total_len - 5.0:
            got = _sample_polyline_at(xy, s)
            if got is not None:
                pos, tan = got
                # Try right side first, then left side if blocked by another track or road
                for side in (1.0, -1.0):
                    nrm = np.array([tan[1] * side, -tan[0] * side], dtype=np.float64)
                    mx = float(pos[0] + nrm[0] * CATENARY_OFFSET_M)
                    my = float(pos[1] + nrm[1] * CATENARY_OFFSET_M)
                    if not _in_box(mx, my, box, pad=0.0):
                        break
                    if not _in_de_point(frame, mx, my):
                        break
                    if any(math.hypot(mx - ex, my - ey) < CATENARY_DEDUPE_M for ex, ey in existing_cat_xy):
                        break
                    if not _road_clear(mx, my, road_lines, extra_m=CATENARY_ROAD_CLEAR_M):
                        continue
                    other_tracks = [t for t in track_polylines if t is not xy]
                    if other_tracks and _min_dist_to_polylines(mx, my, other_tracks) < CATENARY_TRACK_CLEAR_M:
                        continue
                    mz = _sample_ground_one(ground, mx, my, 0.0)
                    yaw = _yaw_deg(-float(nrm[0]), -float(nrm[1]))
                    prop_rows.append([
                        CATENARY_GROUP,
                        round(mx, 2),
                        round(my, 2),
                        round(mz, 2),
                        round(yaw, 1),
                        1.0,
                        CATENARY_HEIGHT_M,
                        0.0,
                    ])
                    existing_cat_xy.append((mx, my))
                    catenary_count += 1
                    break
            s += CATENARY_SPACING_M
            idx_mast += 1

    # --- 2. Railway Platforms (explicit + inferred at halt/station) ---
    for fid, xy, is_poly, name_raw in explicit_platforms:
        c_xy = xy.mean(axis=0)
        if not _in_box(float(c_xy[0]), float(c_xy[1]), box, pad=30.0) or not _in_de_point(frame, float(c_xy[0]), float(c_xy[1])):
            continue
        if is_poly and len(xy) >= 3:
            # Principal direction from longest edge
            best_l = 0.0
            along = np.array([1.0, 0.0], dtype=np.float64)
            for j in range(len(xy)):
                d = xy[(j + 1) % len(xy)] - xy[j]
                l = float(math.hypot(float(d[0]), float(d[1])))
                if l > best_l:
                    best_l = l
                    along = d / max(l, 1e-6)
            normal = np.array([-along[1], along[0]], dtype=np.float64)
            proj_a = (xy - c_xy) @ along
            proj_n = (xy - c_xy) @ normal
            length_m = max(6.0, float(proj_a.max() - proj_a.min()))
            width_m = max(2.2, float(proj_n.max() - proj_n.min()))
            poly = xy
        else:
            d = xy[-1] - xy[0]
            l = max(float(math.hypot(float(d[0]), float(d[1]))), 1e-6)
            along = d / l
            normal = np.array([-along[1], along[0]], dtype=np.float64)
            length_m = max(12.0, _polyline_length(xy))
            width_m = _PLATFORM_DEFAULT_WIDTH_M
            poly = _make_rect_poly(c_xy, along, normal, length_m, width_m)
        z_deck = _sample_ground_one(ground, float(c_xy[0]), float(c_xy[1]), 0.0) + _PLATFORM_HEIGHT_M
        cand_plat = PlatformItem(
            poly_xy=poly,
            center_xy=c_xy,
            along=along,
            normal=normal,
            z=z_deck,
            length_m=length_m,
            width_m=width_m,
            name=name_raw,
        )
        merged_idx = None
        for idx_ex, ex in enumerate(platforms_out):
            if float(np.hypot(*(ex.center_xy - c_xy))) < 12.0:
                merged_idx = idx_ex
                break
        if merged_idx is not None:
            ex = platforms_out[merged_idx]
            keep = cand_plat if (cand_plat.length_m * cand_plat.width_m > ex.length_m * ex.width_m) else ex
            merged_name = keep.name.strip() or (ex.name.strip() or cand_plat.name.strip())
            if merged_name != keep.name:
                keep = PlatformItem(
                    poly_xy=keep.poly_xy,
                    center_xy=keep.center_xy,
                    along=keep.along,
                    normal=keep.normal,
                    z=keep.z,
                    length_m=keep.length_m,
                    width_m=keep.width_m,
                    name=merged_name,
                )
            platforms_out[merged_idx] = keep
        else:
            platforms_out.append(cand_plat)

    for fid, s_xy, name_raw, st_kind in station_nodes:
        if not _in_de_point(frame, float(s_xy[0]), float(s_xy[1])):
            continue
        # Check if an explicit platform is already nearby
        has_plat = any(float(np.hypot(*(p.center_xy - s_xy))) < 35.0 for p in platforms_out)
        near_tr = _nearest_track_projection(float(s_xy[0]), float(s_xy[1]), track_polylines)
        if not has_plat and near_tr is not None and near_tr[0] < 35.0:
            _, proj_xy, tan = near_tr
            diff = s_xy - proj_xy
            nrm = np.array([-tan[1], tan[0]], dtype=np.float64)
            if float(np.dot(diff, nrm)) < 0.0:
                nrm = -nrm
            plat_center = proj_xy + nrm * (_PLATFORM_TRACK_OFFSET_M + 0.5 * _PLATFORM_DEFAULT_WIDTH_M)
            if _in_box(float(plat_center[0]), float(plat_center[1]), box, pad=20.0) and not any(
                float(np.hypot(*(p.center_xy - plat_center))) < 12.0 for p in platforms_out
            ):
                length_m = _PLATFORM_STATION_LEN_M if st_kind == "station" else _PLATFORM_HALT_LEN_M
                poly = _make_rect_poly(plat_center, tan, nrm, length_m, _PLATFORM_DEFAULT_WIDTH_M)
                z_deck = _sample_ground_one(ground, float(plat_center[0]), float(plat_center[1]), 0.0) + _PLATFORM_HEIGHT_M
                platforms_out.append(PlatformItem(
                    poly_xy=poly,
                    center_xy=plat_center,
                    along=tan,
                    normal=nrm,
                    z=z_deck,
                    length_m=length_m,
                    width_m=_PLATFORM_DEFAULT_WIDTH_M,
                    name=name_raw,
                ))

    # --- 3. DB Station Name Signs & Platform Shelters ---
    for idx_p, plat in enumerate(platforms_out):
        if not _in_box(float(plat.center_xy[0]), float(plat.center_xy[1]), box, pad=5.0):
            continue
        # Match nearest station node name if platform itself is unnamed
        label_name = plat.name.strip()
        if not label_name and station_nodes:
            best_d = 45.0
            for _, s_xy, s_name, _ in station_nodes:
                d = float(math.hypot(float(s_xy[0] - plat.center_xy[0]), float(s_xy[1] - plat.center_xy[1])))
                if d < best_d and s_name.strip():
                    best_d = d
                    label_name = s_name.strip()
        if not label_name:
            label_name = "Bahnhof"

        sign_offsets = (-10.0, 10.0) if plat.length_m >= 36.0 else (0.0,)
        for off_s in sign_offsets:
            s_pos = plat.center_xy + plat.along * off_s
            if not _in_box(float(s_pos[0]), float(s_pos[1]), box, pad=2.0):
                continue
            signs_out.append(StationSignItem(
                xy=s_pos,
                z=plat.z,
                along=plat.along,
                normal=-plat.normal,
                name=label_name,
                atlas_key=f"railstation|{label_name}",
            ))

        if level != "low":
            sh_pos = plat.center_xy + plat.normal * (0.25 * plat.width_m)
            sx_p, sy_p = float(sh_pos[0]), float(sh_pos[1])
            has_shelter = any(
                math.hypot(sx_p - ex, sy_p - ey) < 15.0
                or math.hypot(float(plat.center_xy[0]) - ex, float(plat.center_xy[1]) - ey) < 15.0
                for ex, ey in existing_shelter_xy
            )
            if not has_shelter and _in_box(sx_p, sy_p, box, pad=0.0) and _road_clear(sx_p, sy_p, road_lines, extra_m=1.0):
                sh_yaw = _yaw_deg(-float(plat.normal[0]), -float(plat.normal[1]))
                prop_rows.append([
                    SHELTER_GROUP,
                    round(sx_p, 2),
                    round(sy_p, 2),
                    round(float(plat.z), 2),
                    round(sh_yaw, 1),
                    1.0,
                    SHELTER_HEIGHT_M,
                    0.0,
                ])
                existing_shelter_xy.append((sx_p, sy_p))
                shelter_count += 1

    # --- 4. Telecom / Communication Masts (man_made=mast, tower:type=communication) ---
    for fid, c_xy, tags in telecom_candidates:
        mx, my = float(c_xy[0]), float(c_xy[1])
        if not _in_box(mx, my, box, pad=0.0) or not _in_de_point(frame, mx, my):
            continue
        if not _road_clear(mx, my, road_lines, extra_m=2.0):
            continue
        h_m = TELECOM_DEFAULT_HEIGHT_M
        raw_h = tags.get("height", "")
        if raw_h:
            m_h = _MAXHEIGHT_RE.search(raw_h)
            if m_h:
                try:
                    hv = float(m_h.group(1).replace(",", "."))
                    if 12.0 <= hv <= 120.0:
                        h_m = hv
                except ValueError:
                    pass
        else:
            h_m = round(36.0 + 14.0 * _h01(fid, "telecom_h"), 1)
        if any(math.hypot(mx - ex, my - ey) < 15.0 for ex, ey in existing_mast_xy):
            continue
        mz = _sample_ground_one(ground, mx, my, 0.0)
        yaw_m = round(360.0 * _h01(fid, "telecom_yaw"), 1)
        is_comm = tags.get("tower:type", "").lower() == "communication" or tags.get("man_made", "").lower() == "mast"
        prop_rows.append([
            TELECOM_MAST_GROUP,
            round(mx, 2),
            round(my, 2),
            round(mz, 2),
            yaw_m,
            1.0,
            round(h_m, 2),
            0.0,
        ])
        existing_mast_xy.append((mx, my))
        masts_out.append(TelecomMastItem(
            xy=np.array([mx, my], dtype=np.float64),
            z=mz,
            height_m=h_m,
            yaw_deg=yaw_m,
            is_comm=is_comm,
        ))

    # --- 5. Retaining Walls (barrier=retaining_wall & embankment=yes) ---
    for wid, xy, style, wall_h in wall_lines:
        is_emb = wid.startswith("emb_")
        if is_emb and level == "low":
            continue
        if is_emb:
            # Offset embankment wall to the right side of the way
            segs_raw = _subdivide_polyline(xy, box, _WALL_MAX_SEG_M)
            segs_off: list[tuple[np.ndarray, np.ndarray, float]] = []
            for a, b in segs_raw:
                d = b - a
                l = max(float(math.hypot(float(d[0]), float(d[1]))), 1e-6)
                nrm = np.array([d[1] / l, -d[0] / l], dtype=np.float64)
                off_v = nrm * _EMBANKMENT_OFFSET_M
                a2, b2 = a + off_v, b + off_v
                mid = 0.5 * (a2 + b2)
                if _in_de_point(frame, float(mid[0]), float(mid[1])):
                    zm = _sample_ground_one(ground, float(mid[0]), float(mid[1]), 0.0)
                    segs_off.append((a2, b2, zm))
            if segs_off:
                walls_out.append(RetainingWallItem(segments=tuple(segs_off), height_m=wall_h, thick_m=_WALL_THICK_M, style=style))
        else:
            segs_raw = _subdivide_polyline(xy, box, _WALL_MAX_SEG_M)
            segs_final: list[tuple[np.ndarray, np.ndarray, float]] = []
            for a, b in segs_raw:
                mid = 0.5 * (a + b)
                if _in_de_point(frame, float(mid[0]), float(mid[1])):
                    zm = _sample_ground_one(ground, float(mid[0]), float(mid[1]), 0.0)
                    segs_final.append((a, b, zm))
            if segs_final:
                walls_out.append(RetainingWallItem(segments=tuple(segs_final), height_m=wall_h, thick_m=_WALL_THICK_M, style=style))

    # --- 6. DE:265 Maxheight Signs ahead of Low Underpasses / Bridges ---
    placed_mh_xy: list[tuple[float, float]] = []
    for fid, xy, mh_m, hw in underpass_roads:
        if len(xy) < 2:
            continue
        p_entry = xy[0]
        d = xy[1] - xy[0]
        seg_l = max(float(math.hypot(float(d[0]), float(d[1]))), 1e-6)
        tan = d / seg_l
        # Right-hand kerb side facing approaching traffic (-tan)
        right = np.array([tan[1], -tan[0]], dtype=np.float64)
        sign_xy = p_entry - tan * _DE265_APPROACH_M + right * (hw + 0.85)
        sx, sy = float(sign_xy[0]), float(sign_xy[1])
        if not _in_box(sx, sy, box, pad=10.0) or not _in_de_point(frame, sx, sy):
            continue
        if any(math.hypot(sx - px, sy - py) < 12.0 for px, py in placed_mh_xy):
            continue
        sz = _sample_ground_one(ground, sx, sy, 0.0)
        label = _format_maxheight_label(mh_m)
        mh_signs_out.append(MaxHeightSignItem(
            xy=sign_xy,
            z=sz,
            along=right,
            toward_traffic=-tan,
            maxheight_m=mh_m,
            label=label,
            atlas_key=f"de265|{label}",
        ))
        placed_mh_xy.append((sx, sy))

    return RailLandmarksPlan(
        prop_rows=prop_rows,
        platforms=tuple(platforms_out),
        station_signs=tuple(signs_out),
        telecom_masts=tuple(masts_out),
        retaining_walls=tuple(walls_out),
        maxheight_signs=tuple(mh_signs_out),
        catenary_masts=catenary_count,
        shelters=shelter_count,
    )


def render_station_sign(name: str, w: int = texture_atlas.SLOT_W, h: int = texture_atlas.SLOT_H) -> Image.Image:
    """Render an authentic DB Station&Service blue station name sign (`#00387B` + white border & text)."""
    db_blue = (0, 56, 123)
    white = (245, 247, 250)
    img = Image.new("RGB", (w, h), db_blue)
    draw = ImageDraw.Draw(img)
    pad = texture_atlas.INNER_PAD
    draw.rounded_rectangle([pad, pad, w - 1 - pad, h - 1 - pad], radius=6, fill=db_blue, outline=white, width=3)
    label = " ".join(str(name or "Bahnhof").split()) or "Bahnhof"
    fitted, font, bx = texture_atlas._fit_text(draw, label, max(60, w - 2 * (pad + 14)), max(16, h - 2 * (pad + 10)))
    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    draw.text(((w - tw) / 2.0 - bx[0], (h - th) / 2.0 - bx[1]), fitted, font=font, fill=white)
    return img


def render_maxheight_sign(label: str, w: int = 256, h: int = 256) -> Image.Image:
    """Render German StVO Zeichen 265 (`maxheight` in meters, e.g. `3.8 m`)."""
    white = (248, 248, 246)
    red = (212, 24, 28)
    black = (18, 20, 24)
    img = Image.new("RGB", (w, h), white)
    draw = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2
    rad = min(w, h) // 2 - 8
    ring_w = max(14, rad // 5)
    draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=white, outline=red, width=ring_w)

    # Top and bottom inward-pointing black clearance triangles
    tri_h = max(14, int(rad * 0.22))
    tri_w = max(18, int(rad * 0.26))
    y_top = cy - rad + ring_w + 4
    y_bot = cy + rad - ring_w - 4
    draw.polygon([(cx - tri_w // 2, y_top), (cx + tri_w // 2, y_top), (cx, y_top + tri_h)], fill=black)
    draw.polygon([(cx - tri_w // 2, y_bot), (cx + tri_w // 2, y_bot), (cx, y_bot - tri_h)], fill=black)

    txt = " ".join(str(label or "3.8 m").split()) or "3.8 m"
    fitted, font, bx = texture_atlas._fit_text(draw, txt, max(40, int(rad * 1.28)), max(18, int(rad * 0.55)))
    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    draw.text((cx - tw / 2.0 - bx[0], cy - th / 2.0 - bx[1]), fitted, font=font, fill=black)
    return img


def get_sign_entries(plan: RailLandmarksPlan | None) -> list[tuple[str, object]]:
    """Return deduplicated `(atlas_key, item_payload)` entries for `texture_atlas.pack_atlas`."""
    if plan is None:
        return []
    entries: list[tuple[str, object]] = []
    seen: set[str] = set()
    for ss in plan.station_signs:
        if ss.atlas_key not in seen:
            seen.add(ss.atlas_key)
            entries.append((ss.atlas_key, ("railstation", ss.name)))
    for mh in plan.maxheight_signs:
        if mh.atlas_key not in seen:
            seen.add(mh.atlas_key)
            entries.append((mh.atlas_key, ("de265", mh.label)))
    return entries


def render_sign_slot(item: tuple[str, str]) -> Image.Image:
    """Render callback for `get_sign_entries` slots."""
    kind, val = item
    if kind == "railstation":
        return render_station_sign(val)
    return render_maxheight_sign(val)


def _emit_prism(
    mb,
    center: np.ndarray,
    ax: np.ndarray,
    ay: np.ndarray,
    az: np.ndarray,
    hx: float,
    hy: float,
    hz: float,
    mat_idx: int = 0,
    uv_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    skip_bottom: bool = False,
) -> None:
    if hasattr(mb, "add_box"):
        mb.add_box(center, ax, ay, az, hx, hy, hz, uv_rect, uv_rect, body_mat=mat_idx, face_mat=mat_idx, skip_bottom=skip_bottom)
        return
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    ox = getattr(mb, "ox", 0.0)
    oy = getattr(mb, "oy", 0.0)
    oz = getattr(mb, "oz", 0.0)
    base = len(mb.pos)
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                p = np.array([cx, cy, cz]) + ax * (sx * hx) + ay * (sy * hy) + az * (sz * hz)
                mb.pos.append((float(p[0]) - ox, float(p[1]) - oy, float(p[2]) - oz))
                if hasattr(mb, "norms"):
                    mb.norms.append((0.0, 0.0, 1.0))
                if hasattr(mb, "uvs"):
                    mb.uvs.append((uv_rect[0], uv_rect[1]))
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (1, 5, 7, 3)]
    if not skip_bottom:
        faces.append((0, 2, 6, 4))
    for a, b, c, d in faces:
        mb.tris.append((base + a, base + b, base + c))
        mb.tris.append((base + a, base + c, base + d))
        if hasattr(mb, "tm"):
            mb.tm.extend((mat_idx, mat_idx))


def _emit_quad(mb, p0, p1, p2, p3, normal, uv_rect, mat_idx: int) -> None:
    if hasattr(mb, "add_quad"):
        mb.add_quad(p0, p1, p2, p3, normal, uv_rect, mat_idx)
        return
    ox = getattr(mb, "ox", 0.0)
    oy = getattr(mb, "oy", 0.0)
    oz = getattr(mb, "oz", 0.0)
    base = len(mb.pos)
    u0, v0, u1, v1 = uv_rect
    for p, uv in zip((p0, p1, p2, p3), ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
        mb.pos.append((float(p[0]) - ox, float(p[1]) - oy, float(p[2]) - oz))
        if hasattr(mb, "norms"):
            mb.norms.append((float(normal[0]), float(normal[1]), float(normal[2])))
        if hasattr(mb, "uvs"):
            mb.uvs.append(uv)
    mb.tris.append((base, base + 1, base + 2))
    mb.tris.append((base, base + 2, base + 3))
    if hasattr(mb, "tm"):
        mb.tm.extend((mat_idx, mat_idx))


def bake(mb, plan: RailLandmarksPlan | None, ground, uv_map: dict | None = None, mat_idx: int = 0) -> None:
    """Append mesh-baked platforms, retaining walls, telecom towers, DB station signs, and DE:265 signs."""
    if mb is None or plan is None:
        return

    axis_x = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    axis_y = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    uvm = uv_map or {}
    swatch = uvm.get(furniture_de.FURNITURE_SWATCH_KEY)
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

    conc_uv = _uv("concrete")
    steel_uv = _uv("steel")
    red_uv = _uv("packstation")
    white_uv = _uv("altglas_w")
    blue_uv = _uv("altglas_b")

    # 1. Paved railway platforms
    for plat in plan.platforms:
        zg = _sample_ground_one(ground, float(plat.center_xy[0]), float(plat.center_xy[1]), plat.z - _PLATFORM_HEIGHT_M)
        deck_h = max(0.35, float(plat.z - zg))
        ax = np.array([float(plat.along[0]), float(plat.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(plat.normal[0]), float(plat.normal[1]), 0.0], dtype=np.float64)
        _emit_prism(
            mb,
            np.array([float(plat.center_xy[0]), float(plat.center_xy[1]), zg + 0.5 * deck_h], dtype=np.float64),
            ax, ay, axis_z,
            0.5 * plat.length_m, 0.5 * plat.width_m, 0.5 * deck_h,
            mat_idx=atlas_mat,
            uv_rect=conc_uv,
            skip_bottom=True,
        )

    # 2. DB-style blue station name signs (two posts + blue plate)
    for ss in plan.station_signs:
        x, y = float(ss.xy[0]), float(ss.xy[1])
        z0 = _sample_ground_one(ground, x, y, ss.z)
        z_base = max(z0, float(ss.z))
        ax_s = np.array([float(ss.along[0]), float(ss.along[1]), 0.0], dtype=np.float64)
        ay_s = np.array([float(ss.normal[0]), float(ss.normal[1]), 0.0], dtype=np.float64)
        for px_off in (-0.82, 0.82):
            _emit_prism(
                mb,
                np.array([x + ax_s[0] * px_off, y + ax_s[1] * px_off, z_base + 1.25], dtype=np.float64),
                ax_s, ay_s, axis_z,
                0.035, 0.035, 1.25,
                mat_idx=atlas_mat,
                uv_rect=steel_uv,
                skip_bottom=True,
            )
        plate_uv = uvm.get(ss.atlas_key, blue_uv)
        plate_mat = 1 if (ss.atlas_key in uvm or swatch is not None) else mat_idx
        _emit_prism(
            mb,
            np.array([x, y, z_base + 2.20], dtype=np.float64),
            ax_s, ay_s, axis_z,
            0.96, 0.03, 0.24,
            mat_idx=plate_mat,
            uv_rect=plate_uv,
        )

    # 3. Retaining walls + top coping (telecom masts promoted to trees.lua Forest props)
    for rw in plan.retaining_walls:
        w_uv = _uv("wood") if rw.style == "stone" else conc_uv
        for sa, sb, z_seg in rw.segments:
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
                np.array([float(mid[0]), float(mid[1]), zm + 0.5 * rw.height_m], dtype=np.float64),
                ax_w, ay_w, axis_z,
                0.5 * seg_l, 0.5 * rw.thick_m, 0.5 * rw.height_m,
                mat_idx=atlas_mat,
                uv_rect=w_uv,
                skip_bottom=True,
            )
            _emit_prism(
                mb,
                np.array([float(mid[0]), float(mid[1]), zm + rw.height_m + 0.06], dtype=np.float64),
                ax_w, ay_w, axis_z,
                0.5 * seg_l, 0.5 * (rw.thick_m + 0.12), 0.06,
                mat_idx=atlas_mat,
                uv_rect=conc_uv,
            )

    # 5. DE:265 low-clearance signs
    for mh in plan.maxheight_signs:
        sx, sy = float(mh.xy[0]), float(mh.xy[1])
        sz = _sample_ground_one(ground, sx, sy, mh.z)
        ax_m = np.array([float(mh.along[0]), float(mh.along[1]), 0.0], dtype=np.float64)
        ay_m = np.array([float(mh.toward_traffic[0]), float(mh.toward_traffic[1]), 0.0], dtype=np.float64)
        _emit_prism(
            mb,
            np.array([sx, sy, sz + 1.28], dtype=np.float64),
            ax_m, ay_m, axis_z,
            0.032, 0.032, 1.28,
            mat_idx=atlas_mat,
            uv_rect=steel_uv,
            skip_bottom=True,
        )
        sign_uv = uvm.get(mh.atlas_key, red_uv)
        sign_mat = 1 if (mh.atlas_key in uvm or swatch is not None) else mat_idx
        _emit_prism(
            mb,
            np.array([sx, sy, sz + 2.25], dtype=np.float64),
            ax_m, ay_m, axis_z,
            0.30, 0.02, 0.30,
            mat_idx=sign_mat,
            uv_rect=sign_uv,
        )
