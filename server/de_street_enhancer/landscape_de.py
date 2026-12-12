"""German cultural & village landscape planners (`BNE_DE_STREET_IMMERSION`).

Deterministic, pure tile planners returning 8-element Forest prop rows
`[group, x_world, y_world, z, yaw_deg, 1.0, height_m, 0.0]`:

  - `plan_hop_gardens(md, frame, box, ground)`:
      Bavarian hop gardens (`crop=hop` / `class` in `("hop", "hops")`) ->
      8.0 m timber pole grid (`de_hop_pole`, ~2.1 m along x 8.0 m across)
      plus overhead trellis wire & bine string spans (`de_hop_string`).
  - `plan_stream_banks(md, frame, box, ground)`:
      `waterway=stream` polylines -> bank/edge clusters (`de_stream_bank`)
      every 4.0 m on both banks, plus `bridge=yes` + waterway crossings ->
      railed bridge parapet rows (`de_stream_bridge`).
  - `plan_de_stvo201(md, frame, box, ground)`:
      St. Andrew's crosses (DE:201, `rrcross_eu`) + flashing warning heads
      (`rrflash_eu`) at `railway=level_crossing` approaches in DE when the
      generic crossing kit is absent.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Iterable

import numpy as np

import dmath
import germany
import mapcells
import mapgeom
import polygon
import railxing
import riverlines
import roads as roadsmod

HOP_ALONG_M = 2.1
HOP_ACROSS_M = 8.0
HOP_HEIGHT_M = 8.0
HOP_MIN_AREA_M2 = 100.0
HOP_MAX_STEPS = 400
HOP_POLE_GROUP = "de_hop_pole"
HOP_STRING_GROUP = "de_hop_string"

STREAM_BANK_GROUP = "de_stream_bank"
STREAM_BRIDGE_GROUP = "de_stream_bridge"
STREAM_BANK_SPACING_M = 4.0
STREAM_BANK_OFFSET_M = 2.4
STREAM_BANK_HEIGHT_M = 0.9
STREAM_BRIDGE_STEP_M = 4.0
STREAM_BRIDGE_HEIGHT_M = 1.1

STVO201_CROSS_GROUP = "rrcross_eu"
STVO201_FLASH_GROUP = "rrflash_eu"
STVO201_CROSS_HEIGHT_M = 3.263
STVO201_FLASH_HEIGHT_M = 4.7
STVO201_CROSS_BEFORE_M = float(railxing.BEFORE_M["eu"]["cross"])
STVO201_FLASH_BEFORE_M = float(railxing.BEFORE_M["eu"]["flash"])
STVO201_LATERAL_M = float(railxing.LATERAL_M["eu"])
STVO201_MIN_SIN = float(railxing.MIN_SIN)

_ROAD_HALF_DEFAULT_M = {
    "motorway": 7.0,
    "trunk": 6.0,
    "primary": 5.5,
    "secondary": 5.0,
    "tertiary": 4.5,
    "residential": 4.0,
    "unclassified": 3.5,
    "service": 3.0,
    "living_street": 3.0,
}
_SKIP_ROAD_CLASSES = frozenset(("footway", "cycleway", "path", "pedestrian", "steps", "track", "bridleway", "corridor"))
_MOTOR_ROAD_CLASSES = frozenset((
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "service",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
))
_EXCLUDED_RAIL_VALUES = frozenset((
    "tram", "light_rail", "subway", "disused", "abandoned", "razed", "dismantled",
    "construction", "proposed", "planned", "monorail", "funicular", "miniature", "platform",
))
_ACTIVE_RAIL_CLS = frozenset(("", "rail", "standard_gauge", "narrow_gauge", "preserved"))
_FLASH_ROAD_CLASSES = frozenset(("trunk", "primary", "secondary", "tertiary"))
_EXISTING_XING_PREFIXES = ("rrcross", "rrflash", "rrgate")


def _hash01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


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


def _yaw_deg(dx: float, dy: float) -> float:
    return math.degrees(dmath.atan2(float(dy), float(dx))) % 360.0


def _bbox_cells(frame, box: tuple[float, float, float, float], margin_m: float = 40.0) -> list:
    x0, y0, x1, y1 = box[:4]
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    half = 0.5 * max(x1 - x0, y1 - y0) + float(margin_m)
    try:
        lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
        lat0_f = float(lat0)
        lon0_f = float(lon0)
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


def _sample_ground(ground, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    n = len(xs)
    if n == 0 or ground is None:
        return np.zeros(n, dtype=np.float64)
    xs_a = np.asarray(xs, dtype=np.float64)
    ys_a = np.asarray(ys, dtype=np.float64)
    try:
        zs = np.asarray(ground(xs_a, ys_a), dtype=np.float64).reshape(-1)
    except TypeError:
        zs = np.asarray(ground(np.column_stack([xs_a, ys_a])), dtype=np.float64).reshape(-1)
    if len(zs) != n:
        return np.zeros(n, dtype=np.float64)
    return np.where(np.isfinite(zs), zs, 0.0)


def _de_mask(frame, xs: np.ndarray, ys: np.ndarray, country_at=None) -> np.ndarray:
    n = len(xs)
    if n == 0:
        return np.zeros(0, dtype=bool)
    if country_at is None:
        return np.asarray(germany.de_at(frame, xs, ys), dtype=bool)
    try:
        res = country_at(xs, ys)
        arr = np.asarray(res)
        if arr.dtype == bool and len(arr) == n:
            return arr
        return np.array([str(v).upper() == "DE" for v in arr], dtype=bool)
    except TypeError:
        return np.array([str(country_at(float(x), float(y), 0.0) or "").upper() == "DE" for x, y in zip(xs, ys)], dtype=bool)


def _attr_str(feats, name: str, idx: int) -> str:
    arr = getattr(feats, "attrs", {}).get(name) if hasattr(feats, "attrs") else None
    if arr is None or idx >= len(arr):
        return ""
    val = arr[idx]
    return "" if val is None else str(val).strip().lower()


def _dominant_axis(xy: np.ndarray) -> np.ndarray:
    """Unit direction along the polygon's dominant boundary edge (canonicalized +X / +Y)."""
    pts = np.asarray(xy, dtype=np.float64)
    if len(pts) >= 2 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    if len(pts) < 2:
        return np.array([1.0, 0.0], dtype=np.float64)
    nxt = np.roll(pts, -1, axis=0)
    edges = nxt - pts
    lens = np.hypot(edges[:, 0], edges[:, 1])
    valid = lens > 1e-4
    if not np.any(valid):
        return np.array([1.0, 0.0], dtype=np.float64)
    edges = edges[valid]
    lens = lens[valid]
    angles = np.arctan2(edges[:, 1], edges[:, 0]) % math.pi
    bins = np.zeros(36, dtype=np.float64)
    idx = np.clip((angles / math.pi * 36.0).astype(np.int64), 0, 35)
    np.add.at(bins, idx, lens)
    best = int(np.argmax(bins))
    sel = idx == best
    vecs = edges[sel]
    # Align vectors into same half-plane before summing.
    ref = vecs[0]
    dots = vecs @ ref
    aligned = np.where(dots[:, None] >= 0.0, vecs, -vecs)
    mean_v = aligned.sum(axis=0)
    nrm = float(np.hypot(mean_v[0], mean_v[1]))
    if nrm <= 1e-9:
        return np.array([1.0, 0.0], dtype=np.float64)
    u = mean_v / nrm
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0.0):
        u = -u
    return u


def _box_lonlat_bounds(frame, box: tuple[float, float, float, float], margin_m: float = 50.0) -> tuple[float, float, float, float] | None:
    """Return `(min_lon, min_lat, max_lon, max_lat)` covering `box` expanded by `margin_m`."""
    try:
        x0, y0, x1, y1 = float(box[0]) - margin_m, float(box[1]) - margin_m, float(box[2]) + margin_m, float(box[3]) + margin_m
        la, lo, _ = frame.enu_to_geodetic(
            np.array([x0, x1, x1, x0], dtype=np.float64),
            np.array([y0, y0, y1, y1], dtype=np.float64),
            np.zeros(4, dtype=np.float64),
        )
        return float(np.min(lo)), float(np.min(la)), float(np.max(lo)), float(np.max(la))
    except Exception:
        return None


def _feat_overlaps_ll(feats, idx: int, ll_box: tuple[float, float, float, float] | None) -> bool:
    """Fast lon/lat AABB reject for feature `idx` before ENU projection or spec/tag work."""
    if ll_box is None:
        return True
    lonlat = getattr(feats, "lonlat", None)
    part_off = getattr(feats, "part_off", None)
    ring_off = getattr(feats, "ring_off", None)
    coord_off = getattr(feats, "coord_off", None)
    if lonlat is None or part_off is None or ring_off is None or coord_off is None:
        return True
    p0 = int(part_off[idx])
    p1 = int(part_off[idx + 1])
    if p1 <= p0:
        return False
    r0 = int(ring_off[p0])
    r1 = int(ring_off[p1])
    if r1 <= r0:
        return False
    c0 = int(coord_off[r0])
    c1 = int(coord_off[r1])
    if c1 <= c0:
        return False
    pts = lonlat[c0:c1]
    min_lo, min_la, max_lo, max_la = ll_box
    if float(pts[:, 0].max()) < min_lo or float(pts[:, 0].min()) > max_lo:
        return False
    if float(pts[:, 1].max()) < min_la or float(pts[:, 1].min()) > max_la:
        return False
    return True


def _xy_overlaps_box(xy: np.ndarray, box: tuple[float, float, float, float] | None, margin_m: float = 0.0) -> bool:
    if box is None:
        return True
    if float(xy[:, 0].max()) < box[0] - margin_m or float(xy[:, 0].min()) > box[2] + margin_m:
        return False
    if float(xy[:, 1].max()) < box[1] - margin_m or float(xy[:, 1].min()) > box[3] + margin_m:
        return False
    return True


def _road_bands_from_cells(
    cells: Iterable,
    frame,
    box: tuple[float, float, float, float] | None = None,
    margin_m: float = 55.0,
) -> tuple[list[tuple], list[tuple]]:
    """Return `(ground_bands, bridge_roads)` extracted from `roads` layers overlapping `box`."""
    ground_bands: list[tuple] = []
    bridge_roads: list[tuple] = []
    seen_ground: set[str] = set()
    seen_bridge: set[str] = set()
    ll_box = _box_lonlat_bounds(frame, box, margin_m=margin_m) if box is not None else None
    for cd in cells:
        if cd is None:
            continue
        feats = cd.layers.get("roads") if hasattr(cd, "layers") else None
        if feats is None or len(feats) == 0:
            continue
        # Only compute specs if at least one road feature overlaps the tile bbox.
        cand_idx = [
            i for i in range(len(feats))
            if int(feats.kind[i]) == mapgeom.LINE and _feat_overlaps_ll(feats, i, ll_box)
        ]
        if not cand_idx:
            continue
        try:
            specs = roadsmod.road_specs(feats)
        except Exception:
            specs = [None] * len(feats)
        cls_arr = feats.attrs.get("class") if hasattr(feats, "attrs") else None
        tags_arr = feats.attrs.get("tags") if hasattr(feats, "attrs") else None
        bridge_arr = feats.attrs.get("bridge") if hasattr(feats, "attrs") else None
        ids_arr = getattr(feats, "ids", None)
        for i in cand_idx:
            sp = specs[i] if i < len(specs) else None
            cls = str(getattr(sp, "cls", "") or (cls_arr[i] if cls_arr is not None else "") or "").lower()
            if cls in _SKIP_ROAD_CLASSES:
                continue
            tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)
            if not cls:
                cls = str(tags.get("highway", "")).lower()
                if cls in _SKIP_ROAD_CLASSES:
                    continue
            subtype = _attr_str(feats, "subtype", i)
            if subtype == "rail":
                continue
            fid = str(ids_arr[i]) if ids_arr is not None else f"r:{i}"
            hw = float(getattr(sp, "width", 0.0) or 0.0) * 0.5
            if hw <= 0.0:
                hw = _ROAD_HALF_DEFAULT_M.get(cls, 3.5)
            oneway = bool(getattr(sp, "oneway", False)) or str(tags.get("oneway", "")).lower() in ("yes", "true", "1", "-1")
            dir_s = int(getattr(sp, "dir", 0) or (-1 if str(tags.get("oneway", "")) == "-1" else 1))

            # Bridge detection: road_specs/rules OR explicit bridge attribute/tag.
            is_bridge_tag = str(tags.get("bridge", "no")).lower() not in ("", "no", "false", "0")
            if bridge_arr is not None and i < len(bridge_arr) and bridge_arr[i] not in (None, False, 0, "", "no"):
                is_bridge_tag = True
            bridge_rings = []
            try:
                bridge_rings = roadsmod.bridge_parts(feats, i)
            except Exception:
                bridge_rings = []
            if bridge_rings and fid not in seen_bridge:
                seen_bridge.add(fid)
                for ring in bridge_rings:
                    xy = _to_enu_xy(feats, frame, ring)
                    if xy is not None and len(xy) >= 2 and _xy_overlaps_box(xy, box, margin_m):
                        bridge_roads.append((fid, cls, hw, xy))
            elif is_bridge_tag and fid not in seen_bridge:
                seen_bridge.add(fid)
                for part in feats.parts(i):
                    for ring in part:
                        xy = _to_enu_xy(feats, frame, ring)
                        if xy is not None and len(xy) >= 2 and _xy_overlaps_box(xy, box, margin_m):
                            bridge_roads.append((fid, cls, hw, xy))

            if fid not in seen_ground:
                seen_ground.add(fid)
                try:
                    parts = roadsmod.ground_parts(feats, i)
                except Exception:
                    parts = [r for p in feats.parts(i) for r in p]
                if is_bridge_tag and not bridge_rings:
                    parts = []
                for ring in parts:
                    xy = _to_enu_xy(feats, frame, ring)
                    if xy is not None and len(xy) >= 2 and _xy_overlaps_box(xy, box, margin_m):
                        a = xy[:-1]
                        ab = xy[1:] - a
                        l2 = np.maximum((ab * ab).sum(1), 1e-12)
                        ground_bands.append((fid, cls, hw, oneway, dir_s, xy, a, ab, l2))
    return ground_bands, bridge_roads


def _point_clears_roads(pt: np.ndarray, ground_bands: list[tuple], margin_m: float = 0.8) -> bool:
    px, py = float(pt[0]), float(pt[1])
    for _fid, _cls, hw, _ow, _d, _xy, a, ab, l2 in ground_bands:
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * ab
        if float(np.min(np.hypot(px - q[:, 0], py - q[:, 1]))) < hw + margin_m:
            return False
    return True


def _is_hop_feature(feats, idx: int) -> bool:
    if int(feats.kind[idx]) != mapgeom.POLYGON:
        return False
    if _attr_str(feats, "class", idx) in ("hop", "hops"):
        return True
    if _attr_str(feats, "subtype", idx) in ("hop", "hops"):
        return True
    if _attr_str(feats, "crop", idx) in ("hop", "hops"):
        return True
    tags_arr = getattr(feats, "attrs", {}).get("tags") if hasattr(feats, "attrs") else None
    if tags_arr is not None and idx < len(tags_arr):
        tags = _parse_tags(tags_arr[idx])
        for key in ("crop", "landuse", "produce"):
            if str(tags.get(key, "")).strip().lower() in ("hop", "hops"):
                return True
    return False


def plan_hop_gardens(md, frame, box: tuple[float, float, float, float], ground, *, country_at=None) -> list[list]:
    """Plan Bavarian hop garden pole grids (`de_hop_pole`) and trellis string rows (`de_hop_string`)."""
    if md is None:
        return []
    cell_keys = _bbox_cells(frame, box, margin_m=30.0)
    lu_cells = [_fetch_cell(md, k, ("land_use",)) for k in cell_keys]
    lu_cells = [c for c in lu_cells if c is not None]
    if not lu_cells:
        return []

    ll_box = _box_lonlat_bounds(frame, box, margin_m=30.0)
    hop_polys: list[tuple[str, np.ndarray, list[np.ndarray]]] = []
    seen_hop: set[str] = set()
    for cd in lu_cells:
        lu = cd.layers.get("land_use") if hasattr(cd, "layers") else None
        if lu is not None and len(lu):
            lids = getattr(lu, "ids", None)
            for i in range(len(lu)):
                if not _is_hop_feature(lu, i):
                    continue
                if not _feat_overlaps_ll(lu, i, ll_box):
                    continue
                fid = str(lids[i]) if lids is not None else f"hop:{i}"
                if fid in seen_hop:
                    continue
                seen_hop.add(fid)
                parts = lu.parts(i)
                if not parts or not parts[0] or len(parts[0][0]) < 3:
                    continue
                xy = _to_enu_xy(lu, frame, parts[0][0])
                if xy is None or len(xy) < 3 or not _xy_overlaps_box(xy, box, margin_m=30.0):
                    continue
                if len(xy) >= 2 and np.allclose(xy[0], xy[-1]):
                    xy = xy[:-1]
                if len(xy) < 3:
                    continue
                area = abs(float(np.dot(xy[:, 0], np.roll(xy[:, 1], -1)) - np.dot(xy[:, 1], np.roll(xy[:, 0], -1)))) * 0.5
                if area < HOP_MIN_AREA_M2:
                    continue
                holes = []
                for h_ring in parts[0][1:]:
                    h_xy = _to_enu_xy(lu, frame, h_ring)
                    if h_xy is not None and len(h_xy) >= 3:
                        holes.append(h_xy)
                hop_polys.append((fid, xy, holes))

    if not hop_polys:
        return []

    cells = [_fetch_cell(md, k, ("roads", "buildings")) for k in cell_keys]
    cells = [c for c in cells if c is not None]
    ground_bands, _ = _road_bands_from_cells(cells, frame, box=box, margin_m=35.0)
    bld_paths: list[polygon.Path] = []
    seen_bld: set[str] = set()
    for cd in cells:
        blds = cd.layers.get("buildings") if hasattr(cd, "layers") else None
        if blds is not None and len(blds):
            bids = getattr(blds, "ids", None)
            for i in range(len(blds)):
                if int(blds.kind[i]) != mapgeom.POLYGON:
                    continue
                if not _feat_overlaps_ll(blds, i, ll_box):
                    continue
                bid = str(bids[i]) if bids is not None else f"b:{i}"
                if bid in seen_bld:
                    continue
                seen_bld.add(bid)
                parts = blds.parts(i)
                if parts and parts[0] and len(parts[0][0]) >= 3:
                    xy = _to_enu_xy(blds, frame, parts[0][0])
                    if xy is not None and len(xy) >= 3 and _xy_overlaps_box(xy, box, margin_m=30.0):
                        bld_paths.append(polygon.Path(xy))

    hop_polys.sort(key=lambda item: item[0])
    x0, y0, x1, y1 = box[:4]
    box_corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)
    pending: list[tuple[str, float, float, float, float]] = []

    for fid, xy, holes in hop_polys:
        origin = xy.mean(axis=0)
        u = _dominant_axis(xy)
        v = np.array([-u[1], u[0]], dtype=np.float64)
        yaw_u = _yaw_deg(float(u[0]), float(u[1]))

        rel = xy - origin
        a_poly = rel @ u
        b_poly = rel @ v
        along, across = HOP_ALONG_M, HOP_ACROSS_M
        span_a = float(a_poly.max() - a_poly.min())
        span_b = float(b_poly.max() - b_poly.min())
        factor = 1
        while factor < 8 and (span_a / along > HOP_MAX_STEPS or span_b / across > HOP_MAX_STEPS):
            factor += 1
            along = HOP_ALONG_M * factor
            across = HOP_ACROSS_M * factor

        phase_a = _hash01("hop_a", fid) * along
        phase_b = _hash01("hop_b", fid) * across

        # Intersect field lattice range with tile box (+1 step padding so edge strings have both endpoints).
        box_rel = box_corners - origin
        a_box = box_rel @ u
        b_box = box_rel @ v
        a_lo = max(float(a_poly.min()), float(a_box.min()) - along * 1.5)
        a_hi = min(float(a_poly.max()), float(a_box.max()) + along * 1.5)
        b_lo = max(float(b_poly.min()), float(b_box.min()) - across * 1.5)
        b_hi = min(float(b_poly.max()), float(b_box.max()) + across * 1.5)
        if a_lo > a_hi or b_lo > b_hi:
            continue

        i0 = math.floor((a_lo - phase_a) / along)
        i1 = math.ceil((a_hi - phase_a) / along)
        j0 = math.floor((b_lo - phase_b) / across)
        j1 = math.ceil((b_hi - phase_b) / across)
        if i1 < i0 or j1 < j0:
            continue

        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        ii_f, jj_f = ii.ravel(), jj.ravel()
        pts = origin + (ii_f * along + phase_a)[:, None] * u + (jj_f * across + phase_b)[:, None] * v

        inside = np.asarray(polygon.Path(xy).contains_points(pts), dtype=bool)
        for h_xy in holes:
            inside &= ~np.asarray(polygon.Path(h_xy).contains_points(pts), dtype=bool)
        if not np.any(inside):
            continue

        inside_map: dict[tuple[int, int], np.ndarray] = {}
        for idx_p in np.flatnonzero(inside):
            key_ij = (int(ii_f[idx_p]), int(jj_f[idx_p]))
            pt = pts[idx_p]
            if bld_paths and any(bool(bp.contains_points(pt[None, :])[0]) for bp in bld_paths):
                continue
            if ground_bands and not _point_clears_roads(pt, ground_bands, margin_m=0.8):
                continue
            inside_map[key_ij] = pt

        if not inside_map:
            continue

        for (i_idx, j_idx), pt in sorted(inside_map.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            px, py = float(pt[0]), float(pt[1])
            if roadsmod.box_owns(box, px, py):
                pending.append((HOP_POLE_GROUP, px, py, yaw_u, HOP_HEIGHT_M))
            nxt = inside_map.get((i_idx + 1, j_idx))
            if nxt is not None:
                mx = 0.5 * (px + float(nxt[0]))
                my = 0.5 * (py + float(nxt[1]))
                if roadsmod.box_owns(box, mx, my):
                    pending.append((HOP_STRING_GROUP, mx, my, yaw_u, HOP_HEIGHT_M))

    if not pending:
        return []
    xs = np.array([p[1] for p in pending], dtype=np.float64)
    ys = np.array([p[2] for p in pending], dtype=np.float64)
    in_de = _de_mask(frame, xs, ys, country_at)
    if not np.any(in_de):
        return []
    zs = _sample_ground(ground, xs, ys)
    rows: list[list] = []
    for idx, (grp, px, py, yaw, h_m) in enumerate(pending):
        if not in_de[idx]:
            continue
        rows.append([grp, round(px, 2), round(py, 2), round(float(zs[idx]), 2), round(yaw, 1), 1.0, h_m, 0.0])
    return rows


def _seg_intersect(a0: np.ndarray, a1: np.ndarray, b0: np.ndarray, b1: np.ndarray) -> np.ndarray | None:
    da = a1 - a0
    db = b1 - b0
    denom = float(da[0] * db[1] - da[1] * db[0])
    if abs(denom) < 1e-9:
        return None
    diff = b0 - a0
    t = float(diff[0] * db[1] - diff[1] * db[0]) / denom
    u = float(diff[0] * da[1] - diff[1] * da[0]) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return a0 + t * da
    return None


def _polyline_metrics(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    seg = np.diff(pts, axis=0)
    seg_l = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate(([0.0], np.cumsum(seg_l)))
    return seg, seg_l, cum, float(cum[-1])


def _sample_polyline(pts: np.ndarray, seg: np.ndarray, seg_l: np.ndarray, cum: np.ndarray, s: float) -> tuple[np.ndarray, np.ndarray]:
    total = float(cum[-1])
    sc = max(0.0, min(total, float(s)))
    idx = max(0, min(len(seg_l) - 1, int(np.searchsorted(cum, sc, side="right") - 1)))
    sl = max(float(seg_l[idx]), 1e-9)
    t = (sc - float(cum[idx])) / sl
    return pts[idx] + t * seg[idx], seg[idx] / sl


def _is_waterway_line(feats, idx: int) -> tuple[bool, bool]:
    """Return `(is_waterway, is_stream)` for line feature `idx`."""
    if int(feats.kind[idx]) != mapgeom.LINE:
        return False, False
    if riverlines.underground(feats, idx):
        return False, False
    interm = getattr(feats, "attrs", {}).get("is_intermittent") if hasattr(feats, "attrs") else None
    if interm is not None and idx < len(interm) and bool(interm[idx]):
        return False, False
    sub = _attr_str(feats, "subtype", idx)
    cls = _attr_str(feats, "class", idx)
    tags_arr = getattr(feats, "attrs", {}).get("tags") if hasattr(feats, "attrs") else None
    tags = _parse_tags(tags_arr[idx] if tags_arr is not None and idx < len(tags_arr) else None)
    ww = str(tags.get("waterway", "")).strip().lower()
    if ww == "stream" or sub == "stream" or cls == "stream":
        return True, True
    if riverlines._kind(sub, cls) is not None or ww in ("river", "canal"):
        return True, False
    return False, False


def plan_stream_banks(md, frame, box: tuple[float, float, float, float], ground, *, country_at=None) -> list[list]:
    """Plan German stream bank props (`de_stream_bank`) and railed stream-bridge rows (`de_stream_bridge`)."""
    if md is None:
        return []
    cells = [_fetch_cell(md, k, ("water", "roads")) for k in _bbox_cells(frame, box, margin_m=40.0)]
    cells = [c for c in cells if c is not None]
    if not cells:
        return []

    ll_box = _box_lonlat_bounds(frame, box, margin_m=45.0)
    waterways: list[tuple[str, bool, np.ndarray, tuple[float, float, float, float]]] = []
    seen_w: set[str] = set()
    for cd in cells:
        wf = cd.layers.get("water") if hasattr(cd, "layers") else None
        if wf is None or len(wf) == 0:
            continue
        wids = getattr(wf, "ids", None)
        for i in range(len(wf)):
            if not _feat_overlaps_ll(wf, i, ll_box):
                continue
            is_ww, is_stream = _is_waterway_line(wf, i)
            if not is_ww:
                continue
            fid = str(wids[i]) if wids is not None else f"w:{i}"
            if fid in seen_w:
                continue
            seen_w.add(fid)
            for part in wf.parts(i):
                for ring in part:
                    xy = _to_enu_xy(wf, frame, ring)
                    if xy is not None and len(xy) >= 2 and _xy_overlaps_box(xy, box, margin_m=45.0):
                        wbb = (float(xy[:, 0].min()), float(xy[:, 1].min()),
                               float(xy[:, 0].max()), float(xy[:, 1].max()))
                        waterways.append((fid, is_stream, xy, wbb))

    if not waterways:
        return []

    ground_bands, bridge_roads = _road_bands_from_cells(cells, frame, box=box, margin_m=45.0)
    waterways.sort(key=lambda item: item[0])
    pending: list[tuple[str, float, float, float, float]] = []
    bridge_cross_pts: list[np.ndarray] = []

    # 1. Railed bridge parapets where `bridge=yes` roads cross waterways.
    for b_fid, _b_cls, b_hw, b_xy in sorted(bridge_roads, key=lambda item: item[0]):
        b_seg, b_segl, b_cum, b_total = _polyline_metrics(b_xy)
        if b_total < 1.0:
            continue
        bx0, by0 = float(b_xy[:, 0].min()), float(b_xy[:, 1].min())
        bx1, by1 = float(b_xy[:, 0].max()), float(b_xy[:, 1].max())
        hits: list[tuple[float, np.ndarray]] = []
        for _w_fid, _is_s, w_xy, (wx0, wy0, wx1, wy1) in waterways:
            if bx1 < wx0 or bx0 > wx1 or by1 < wy0 or by0 > wy1:
                continue
            for bi in range(len(b_xy) - 1):
                ba, bb = b_xy[bi], b_xy[bi + 1]
                s_bx0, s_bx1 = (ba[0], bb[0]) if ba[0] <= bb[0] else (bb[0], ba[0])
                s_by0, s_by1 = (ba[1], bb[1]) if ba[1] <= bb[1] else (bb[1], ba[1])
                if s_bx1 < wx0 or s_bx0 > wx1 or s_by1 < wy0 or s_by0 > wy1:
                    continue
                for wi in range(len(w_xy) - 1):
                    wa, wb = w_xy[wi], w_xy[wi + 1]
                    if (wa[0] < s_bx0 and wb[0] < s_bx0) or (wa[0] > s_bx1 and wb[0] > s_bx1):
                        continue
                    if (wa[1] < s_by0 and wb[1] < s_by0) or (wa[1] > s_by1 and wb[1] > s_by1):
                        continue
                    hit = _seg_intersect(ba, bb, wa, wb)
                    if hit is not None:
                        s_hit = float(b_cum[bi] + np.hypot(*(hit - ba)))
                        hits.append((s_hit, hit))
        if not hits:
            continue
        hits.sort(key=lambda h: h[0])
        clustered: list[tuple[float, np.ndarray]] = []
        for s_hit, hit in hits:
            if not clustered or s_hit - clustered[-1][0] > 12.0:
                clustered.append((s_hit, hit))

        for s_hit, hit in clustered:
            bridge_cross_pts.append(hit)
            if b_total <= 28.0:
                s0, s1 = 0.0, b_total
            else:
                s0 = max(0.0, s_hit - 10.0)
                s1 = min(b_total, s_hit + 10.0)
            span = max(s1 - s0, 4.0)
            n_panels = max(2, int(round(span / STREAM_BRIDGE_STEP_M)))
            for k in range(n_panels):
                sk = s0 + (k + 0.5) * (span / n_panels)
                pos, tang = _sample_polyline(b_xy, b_seg, b_segl, b_cum, sk)
                nrm = np.array([-tang[1], tang[0]], dtype=np.float64)
                yaw = _yaw_deg(float(tang[0]), float(tang[1]))
                for side in (-1.0, 1.0):
                    q = pos + side * nrm * (b_hw + 0.25)
                    qx, qy = float(q[0]), float(q[1])
                    if roadsmod.box_owns(box, qx, qy):
                        pending.append((STREAM_BRIDGE_GROUP, qx, qy, yaw, STREAM_BRIDGE_HEIGHT_M))

    # 2. Stream bank/edge clusters at 4 m spacing on both banks.
    for fid, is_stream, raw_xy, _wbb in waterways:
        if not is_stream:
            continue
        xy = raw_xy[::-1] if tuple(raw_xy[-1]) < tuple(raw_xy[0]) else raw_xy
        seg, segl, cum, total = _polyline_metrics(xy)
        if total < 1.0:
            continue
        phase = _hash01("de_stream_bank", fid) * STREAM_BANK_SPACING_M
        stations = np.arange(phase, total, STREAM_BANK_SPACING_M)
        for k, st in enumerate(stations):
            pos, tang = _sample_polyline(xy, seg, segl, cum, float(st))
            nrm = np.array([-tang[1], tang[0]], dtype=np.float64)
            yaw = _yaw_deg(float(tang[0]), float(tang[1]))
            for side in (-1.0, 1.0):
                q = pos + side * nrm * STREAM_BANK_OFFSET_M
                qx, qy = float(q[0]), float(q[1])
                if not roadsmod.box_owns(box, qx, qy):
                    continue
                if ground_bands and not _point_clears_roads(q, ground_bands, margin_m=0.8):
                    continue
                if bridge_cross_pts and any(math.hypot(qx - float(cp[0]), qy - float(cp[1])) < 4.5 for cp in bridge_cross_pts):
                    continue
                h_m = round(0.75 + 0.30 * _hash01("de_stream_h", fid, k, int(side)), 2)
                pending.append((STREAM_BANK_GROUP, qx, qy, yaw, h_m))

    if not pending:
        return []
    xs = np.array([p[1] for p in pending], dtype=np.float64)
    ys = np.array([p[2] for p in pending], dtype=np.float64)
    in_de = _de_mask(frame, xs, ys, country_at)
    if not np.any(in_de):
        return []
    zs = _sample_ground(ground, xs, ys)
    rows: list[list] = []
    for idx, (grp, px, py, yaw, h_m) in enumerate(pending):
        if not in_de[idx]:
            continue
        rows.append([grp, round(px, 2), round(py, 2), round(float(zs[idx]), 2), round(yaw, 1), 1.0, h_m, 0.0])
    return rows


def plan_de_stvo201(
    md,
    frame,
    box: tuple[float, float, float, float],
    ground,
    *,
    existing_props: list[list] | None = None,
    country_at=None,
) -> list[list]:
    """Plan DE:201 (`rrcross_eu`) + flashing warning heads (`rrflash_eu`) at `railway=level_crossing` in DE
    when the generic crossing kit is missing."""
    if md is None:
        return []
    # Note: Overture rail features live in the "roads" layer (subtype="rail"), never a separate
    # "railways" layer (requesting an unknown layer name in mapdata falls through to canopy GeoTIFF).
    cells = [_fetch_cell(md, k, ("infrastructure", "roads")) for k in _bbox_cells(frame, box, margin_m=45.0)]
    cells = [c for c in cells if c is not None]
    if not cells:
        return []

    ground_bands, _ = _road_bands_from_cells(cells, frame, box=box, margin_m=50.0)
    if not ground_bands:
        return []

    existing_xy = [
        (float(r[1]), float(r[2]))
        for r in (existing_props or ())
        if len(r) >= 3 and any(str(r[0]).startswith(p) for p in _EXISTING_XING_PREFIXES)
    ]

    rail_lines: list[tuple[str, np.ndarray]] = []
    excluded_rail_lines: list[np.ndarray] = []
    seen_rail: set[str] = set()
    node_crossings: list[tuple[np.ndarray, dict]] = []

    for cd in cells:
        infra = cd.layers.get("infrastructure") if hasattr(cd, "layers") else None
        if infra is not None and len(infra):
            for i in range(len(infra)):
                if int(infra.kind[i]) != mapgeom.POINT:
                    continue
                cls = _attr_str(infra, "class", i)
                tags_arr = infra.attrs.get("tags") if hasattr(infra, "attrs") else None
                tags = _parse_tags(tags_arr[i] if tags_arr is not None and i < len(tags_arr) else None)
                if cls == "level_crossing" or str(tags.get("railway", "")).strip().lower() == "level_crossing":
                    parts = infra.parts(i)
                    if parts and parts[0] and len(parts[0][0]) >= 1:
                        xy = _to_enu_xy(infra, frame, parts[0][0])
                        if xy is not None and len(xy):
                            node_crossings.append((xy.mean(axis=0), tags))

        for layer_name in ("roads", "railways"):
            feats = cd.layers.get(layer_name) if hasattr(cd, "layers") else None
            if feats is None or not hasattr(feats, "kind") or len(feats) == 0:
                continue
            for _lon, _lat, rtags in feats.__dict__.get("_rail_nodes", ()):
                r_rw = str(rtags.get("railway", "")).strip().lower()
                if r_rw == "level_crossing" and str(rtags.get("tram", "")).lower() not in ("yes", "only") \
                        and str(rtags.get("light_rail", "")).lower() not in ("yes", "only"):
                    e, n, _ = frame.geodetic_to_enu(float(_lat), float(_lon), 0.0)
                    node_crossings.append((np.array([float(e), float(n)], dtype=np.float64), dict(rtags)))
            rids = getattr(feats, "ids", None)
            osm_rw_col = feats.attrs.get("osm_railway") if hasattr(feats, "attrs") else None
            flags_tbl = getattr(feats, "rules", {}).get("flags") if hasattr(feats, "rules") else None
            inactive_flag_fids = set()
            if flags_tbl is not None and getattr(flags_tbl, "feature", None) is not None:
                for fi, fv in zip(flags_tbl.feature, flags_tbl.value):
                    fvs = str(fv or "")
                    if "is_disused" in fvs or "is_abandoned" in fvs or "is_under_construction" in fvs:
                        inactive_flag_fids.add(int(fi))
            for i in range(len(feats)):
                if int(feats.kind[i]) != mapgeom.LINE or i in inactive_flag_fids:
                    continue
                sub = _attr_str(feats, "subtype", i)
                cls = _attr_str(feats, "class", i)
                osm_rw = str(osm_rw_col[i] or "").strip().lower() if osm_rw_col is not None and i < len(osm_rw_col) else ""
                tags_arr = feats.attrs.get("tags") if hasattr(feats, "attrs") else None
                tags = _parse_tags(tags_arr[i] if tags_arr is not None and i < len(tags_arr) else None)
                rw_tag = str(tags.get("railway", "")).strip().lower()
                if cls in _EXCLUDED_RAIL_VALUES or osm_rw in _EXCLUDED_RAIL_VALUES or rw_tag in _EXCLUDED_RAIL_VALUES \
                        or any(str(tags.get(k, "")).strip().lower() in ("yes", "true", "1")
                               for k in ("disused", "abandoned", "razed", "construction")):
                    for part in feats.parts(i):
                        for ring in part:
                            xy = _to_enu_xy(feats, frame, ring)
                            if xy is not None and len(xy) >= 2:
                                excluded_rail_lines.append(xy)
                    continue
                is_rail = (sub == "rail" and cls in _ACTIVE_RAIL_CLS) or rw_tag in ("rail", "narrow_gauge", "preserved") or osm_rw in ("rail", "narrow_gauge", "preserved")
                if not is_rail:
                    continue
                if str(tags.get("bridge", "no")).lower() not in ("", "no", "false", "0"):
                    continue
                if str(tags.get("tunnel", "no")).lower() not in ("", "no", "false", "0"):
                    continue
                fid = str(rids[i]) if rids is not None else f"rail:{layer_name}:{i}"
                if fid in seen_rail:
                    continue
                seen_rail.add(fid)
                for part in feats.parts(i):
                    for ring in part:
                        xy = _to_enu_xy(feats, frame, ring)
                        if xy is not None and len(xy) >= 2:
                            rail_lines.append((fid, xy))

    # Only motor-vehicle roads may host level-crossing signals; and node crossings must not sit on excluded tram/disused tracks.
    motor_bands = [b for b in ground_bands if str(b[1]).lower() in _MOTOR_ROAD_CLASSES]
    if not motor_bands:
        return []

    def _near_lines(pt: np.ndarray, line_list: list[np.ndarray], max_m: float = 15.0) -> bool:
        if not line_list:
            return False
        px, py = float(pt[0]), float(pt[1])
        for rln in line_list:
            a, b = rln[:-1], rln[1:]
            ab = b - a
            l2 = np.maximum((ab * ab).sum(1), 1e-12)
            t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * ab
            if float(np.min(np.hypot(px - q[:, 0], py - q[:, 1]))) <= max_m:
                return True
        return False

    active_r_list = [rln for _fid, rln in rail_lines]

    # Deduplicate explicit level_crossing nodes within 15 m, then supplement with geometric rail-road intersections.
    crossings: list[tuple[np.ndarray, dict, np.ndarray | None]] = []
    for pt, tags in node_crossings:
        if str(tags.get("tram", "")).lower() in ("yes", "only") or str(tags.get("light_rail", "")).lower() in ("yes", "only"):
            continue
        if _near_lines(pt, excluded_rail_lines, 18.0) and not _near_lines(pt, active_r_list, 18.0):
            continue
        if active_r_list and not _near_lines(pt, active_r_list, 18.0):
            continue
        if any(math.hypot(float(pt[0] - cp[0][0]), float(pt[1] - cp[0][1])) < 15.0 for cp in crossings):
            continue
        crossings.append((pt, tags, None))

    for _fid, _r_cls, _hw, _ow, _ds, r_xy, _a, _ab, _l2 in motor_bands:
        for _rfid, rail_xy in rail_lines:
            for ri in range(len(r_xy) - 1):
                for ti in range(len(rail_xy) - 1):
                    hit = _seg_intersect(r_xy[ri], r_xy[ri + 1], rail_xy[ti], rail_xy[ti + 1])
                    if hit is None:
                        continue
                    if any(math.hypot(float(hit[0] - cp[0][0]), float(hit[1] - cp[0][1])) < 15.0 for cp in crossings):
                        continue
                    crossings.append((hit, {}, rail_xy))

    if not crossings:
        return []

    pending: list[tuple[str, float, float, float, float]] = []
    for pt, tags, rail_xy in crossings:
        px, py = float(pt[0]), float(pt[1])
        if existing_xy and any(math.hypot(px - ex, py - ey) < 25.0 for ex, ey in existing_xy):
            continue

        # Nearest drivable motor road to the crossing point.
        best_road = None
        for _fid, cls, hw, oneway, dir_s, r_xy, a, ab, l2 in motor_bands:
            t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * ab
            dist = np.hypot(px - q[:, 0], py - q[:, 1])
            k = int(np.argmin(dist))
            d_min = float(dist[k])
            if d_min <= 25.0 and (best_road is None or d_min < best_road[0]):
                best_road = (d_min, cls, hw, oneway, dir_s, r_xy)
        if best_road is None:
            continue
        _d, road_cls, hw, oneway, dir_s, r_xy = best_road
        r_tan = railxing._unit_at(r_xy, pt)

        if rail_xy is None and rail_lines:
            best_rail = None
            for _rfid, rln in rail_lines:
                d_r = float(np.min(np.hypot(px - rln[:, 0], py - rln[:, 1])))
                if d_r <= 25.0 and (best_rail is None or d_r < best_rail[0]):
                    best_rail = (d_r, rln)
            if best_rail is not None:
                rail_xy = best_rail[1]

        if rail_xy is not None:
            t_tan = railxing._unit_at(rail_xy, pt)
            sin_a = max(abs(float(r_tan[0] * t_tan[1] - r_tan[1] * t_tan[0])), STVO201_MIN_SIN)
        else:
            sin_a = 1.0

        light_tag = str(tags.get("crossing:light", "")).strip().lower()
        barrier_tag = str(tags.get("crossing:barrier", "")).strip().lower()
        has_flash = (light_tag not in ("no", "none", "false", "0")) and (
            light_tag in ("yes", "true", "1", "flashing")
            or barrier_tag not in ("", "no", "none", "false", "0")
            or road_cls in _FLASH_ROAD_CLASSES
        )

        signs = (-float(dir_s or 1),) if oneway else (-1.0, 1.0)
        for sgn in signs:
            a_dir = -r_tan * sgn
            side = np.array([a_dir[1], -a_dir[0]], dtype=np.float64)
            yaw = _yaw_deg(float(side[0]), float(side[1]))
            yc, ys = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

            def _add_pole(grp: str, xq: float, yq: float, h_m: float):
                if not roadsmod.box_owns(box, xq, yq):
                    return
                for p_grp, px0, py0, pyaw0, _ in pending:
                    if p_grp == grp and math.hypot(xq - px0, yq - py0) < 15.0:
                        if yc * math.cos(math.radians(pyaw0)) + ys * math.sin(math.radians(pyaw0)) > 0.25:
                            return
                pending.append((grp, xq, yq, yaw, h_m))

            q_cross = pt - a_dir * (STVO201_CROSS_BEFORE_M / sin_a) + side * (hw + STVO201_LATERAL_M)
            _add_pole(STVO201_CROSS_GROUP, float(q_cross[0]), float(q_cross[1]), STVO201_CROSS_HEIGHT_M)
            if has_flash:
                q_flash = pt - a_dir * (STVO201_FLASH_BEFORE_M / sin_a) + side * (hw + STVO201_LATERAL_M)
                _add_pole(STVO201_FLASH_GROUP, float(q_flash[0]), float(q_flash[1]), STVO201_FLASH_HEIGHT_M)

    if not pending:
        return []
    import furniture as furnituremod
    cdata = furnituremod.prepare_carriageway_clearance([(b[2], b[5]) for b in ground_bands])
    if cdata is not None:
        cleared = []
        for grp, px, py, yaw, h_m in pending:
            adj = furnituremod.shift_or_drop_sign_xy(
                px, py, cdata,
                min_edge_clear_m=furnituremod.CARRIAGEWAY_SIGN_CLEAR_M,
                target_clear_m=0.8,
            )
            if adj is not None:
                cleared.append((grp, adj[0], adj[1], yaw, h_m))
        pending = cleared
        if not pending:
            return []
    xs = np.array([p[1] for p in pending], dtype=np.float64)
    ys = np.array([p[2] for p in pending], dtype=np.float64)
    in_de = _de_mask(frame, xs, ys, country_at)
    if not np.any(in_de):
        return []
    zs = _sample_ground(ground, xs, ys)
    rows: list[list] = []
    for idx, (grp, px, py, yaw, h_m) in enumerate(pending):
        if not in_de[idx]:
            continue
        rows.append([grp, round(px, 2), round(py, 2), round(float(zs[idx]), 2), round(yaw, 1), 1.0, h_m, 0.0])
    return rows
