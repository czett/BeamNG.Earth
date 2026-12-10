"""Spatial classification and POI-to-building matching for Germany (`DE`).

Reads Overture `places` attributes on demand only when enabled inside Germany,
identifies true street-facing commercial `shopfront` walls, and selects
eligible residential houses for German front-yard hedges and fences.
"""

from dataclasses import dataclass
import hashlib
import math
import numpy as np

import dnp
import germany
import mapgeom

from . import brand_registry


RETAIL_CATEGORIES = frozenset({
    "supermarket",
    "grocery",
    "convenience_store",
    "discount_store",
    "bakery",
    "pastry_shop",
    "pharmacy",
    "chemist",
    "drugstore",
    "bank",
    "financial_service",
    "post_office",
    "hardware_store",
    "home_improvement",
    "cafe",
    "restaurant",
    "fast_food",
    "kebab_shop",
    "burger",
    "biergarten",
    "beer_garden",
    "pub",
    "inn",
    "guest_house",
    "hotel",
    "ice_cream",
    "gas_station",
    "fueling_station",
    "fuel",
    "department_store",
    "retail",
    "shop",
    "commercial",
    "butcher",
    "bookshop",
    "florist",
    "optician",
    "hair_salon",
})

COMMERCIAL_SHOP_ASSIGN_SHARE = 0.78
MAX_POI_MATCH_M = 5.5
MAX_ROAD_FALLBACK_M = 25.0
COURTYARD_RAY_CLEAR_M = 2.6
MIN_SHOP_WALL_M = 2.6
MIN_SHOP_HEIGHT_M = 2.7
MIN_SHOP_BAND_M = 0.28

DE_HOUSE_CLASSES = frozenset({
    "house",
    "detached",
    "semidetached_house",
    "terrace",
    "apartments",
    "residential",
    "bungalow",
    "villa",
    "farm",
    "farmhouse",
    "cabin",
})
DE_UNTYPED_HOUSE = frozenset({"", "building", "yes"})
DE_SKIP_CLASSES = frozenset({
    "church",
    "chapel",
    "cathedral",
    "shed",
    "garage",
    "garages",
    "carport",
    "roof",
    "greenhouse",
    "glasshouse",
    "storage_tank",
    "silo",
    "industrial",
    "warehouse",
    "factory",
    "hangar",
    "bridge_structure",
    "bridge_part",
    "bridge_pier",
    "mast",
    "pyramid",
    "toll_booth",
})

# Weighted front-yard style mix for suburban/residential German properties (~60% hedges, ~40% fences).
DE_YARD_STYLES = (
    ("hedge", 0.60),
    ("iron", 0.16),
    ("slats", 0.13),
    ("wood", 0.11),
)


@dataclass(frozen=True)
class RetailCandidate:
    """Compact per-POI tuple cached per cell for street-level matching."""

    poi_id: str
    lon: float
    lat: float
    brand_key: str
    display_name: str
    category: str
    confidence: float


@dataclass(frozen=True)
class ShopTarget:
    """Resolved commercial fascia placement rectangle on a street-facing wall."""

    building_idx: int
    center_xy: np.ndarray       # tile-local (2,)
    d_along: np.ndarray         # unit vector (2,)
    out_normal: np.ndarray      # outward wall unit vector (2,)
    width_m: float
    height_m: float
    z_bottom: float
    z_top: float
    spec_brand: brand_registry.BrandSpec
    label: str


@dataclass(frozen=True)
class HouseNumberTarget:
    """Resolved German enamel house number plaque placement beside `spec.door`."""

    center_xy: np.ndarray       # tile-local (2,)
    d_along: np.ndarray         # unit vector (2,)
    out_normal: np.ndarray      # outward wall unit vector (2,)
    z_mid: float
    number: str


def min_dist_to_polylines(pt: np.ndarray, lines: list[np.ndarray]) -> float:
    """Minimum Euclidean distance from 2D `pt` to any polyline in `lines`."""
    best = float("inf")
    px, py = float(pt[0]), float(pt[1])
    for ln in lines or ():
        if len(ln) < 2:
            continue
        a = ln[:-1, :2]
        ab = ln[1:, :2] - a
        l2 = np.maximum((ab * ab).sum(1), 1e-12)
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * ab
        d = float(np.min(np.hypot(px - q[:, 0], py - q[:, 1])))
        if d < best:
            best = d
    return best


def tram_polylines(md, frame, tx: int | None, ty: int | None, cells=None) -> list[np.ndarray]:
    """Return finite 2D tram track polylines near tile `(tx, ty)`."""
    if tx is None or ty is None:
        return []
    try:
        import rails as railsmod
        import roads as roadsmod

        if cells is None and md is not None:
            keys = roadsmod.cells_of_tile(frame, tx, ty)
            cells = [md.cell(k, layers=("roads",), kind="demand").layers.get("roads") for k in keys]
        if not cells:
            return []
        raw = railsmod.tram_lines(frame, tx, ty, [c for c in cells if c is not None])
        out: list[np.ndarray] = []
        for line, _hw in raw:
            arr = np.asarray(line, dtype=np.float64)
            if arr.ndim == 2 and arr.shape[0] >= 2 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
                out.append(np.ascontiguousarray(arr[:, :2], dtype=np.float64))
        return out
    except Exception:
        return []


def _hash01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def _point_in_ring(pt: np.ndarray, ring: np.ndarray) -> bool:
    """Even-odd ray casting test for a 2D point inside a closed ring."""
    ring_arr = np.asarray(ring, dtype=np.float64)
    if ring_arr.ndim != 2 or ring_arr.shape[0] < 3 or ring_arr.shape[1] < 2:
        return False
    px, py = float(pt[0]), float(pt[1])
    if not (math.isfinite(px) and math.isfinite(py)):
        return False
    x = ring_arr[:, 0]
    y = ring_arr[:, 1]
    if px < float(x.min()) or px > float(x.max()) or py < float(y.min()) or py > float(y.max()):
        return False
    x_next = np.roll(x, -1)
    y_next = np.roll(y, -1)
    cond = (y > py) != (y_next > py)
    with np.errstate(divide="ignore", invalid="ignore"):
        x_int = (x_next - x) * (py - y) / np.where(cond, y_next - y, 1.0) + x
    crossings = cond & (px < x_int)
    return bool(np.count_nonzero(crossings) & 1)


def _ray_hits_building(origin: np.ndarray, direction: np.ndarray, max_dist: float, other_rings: list[np.ndarray]) -> bool:
    """Return True if a short outward ray intersects another building footprint."""
    ox, oy = float(origin[0]), float(origin[1])
    dx, dy = float(direction[0]), float(direction[1])
    for r in other_rings:
        if len(r) < 3:
            continue
        x0, y0 = r[:, 0].min(), r[:, 1].min()
        x1, y1 = r[:, 0].max(), r[:, 1].max()
        ex = ox + dx * max_dist
        ey = oy + dy * max_dist
        if max(ox, ex) < x0 or min(ox, ex) > x1 or max(oy, ey) < y0 or min(oy, ey) > y1:
            continue
        a = r
        b = np.roll(r, -1, axis=0)
        ab = b - a
        denom = dx * ab[:, 1] - dy * ab[:, 0]
        valid = np.abs(denom) > 1e-8
        if not valid.any():
            continue
        ap = np.column_stack((a[:, 0] - ox, a[:, 1] - oy))
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (ap[:, 0] * ab[:, 1] - ap[:, 1] * ab[:, 0]) / np.where(valid, denom, 1.0)
            u = (ap[:, 0] * dy - ap[:, 1] * dx) / np.where(valid, denom, 1.0)
        if (valid & (t >= 0.0) & (t <= max_dist) & (u >= 0.0) & (u <= 1.0)).any():
            return True
    return False


def _extract_cell_pois(f) -> list[RetailCandidate]:
    """Memoize recognized DE retail POIs on a `places` or `places_slim` layer."""
    if f is None:
        return []
    cached = f.__dict__.get("_de_retail_pois")
    if cached is not None:
        return [r if isinstance(r, RetailCandidate) else RetailCandidate(*r) for r in cached]
    if not len(f):
        return []
    attrs = getattr(f, "attrs", {}) or {}
    if "name" not in attrs and "brand_name" not in attrs and "taxonomy" not in attrs:
        f.__dict__["_de_retail_pois"] = []
        return []

    n = len(f.kind)
    part_off = np.asarray(f.part_off, np.int64)
    ring_off = np.asarray(f.ring_off, np.int64)
    coord_off = np.asarray(f.coord_off, np.int64)
    lonlat = np.asarray(f.lonlat, np.float64)
    ids = getattr(f, "ids", None)

    op_status = attrs.get("operating_status")
    brand_qid = attrs.get("brand_wikidata")
    brand_names = attrs.get("brand_name")
    names = attrs.get("name")
    basic_cats = attrs.get("basic_category")
    taxonomies = attrs.get("taxonomy")
    tax_hiers = attrs.get("taxonomy_hierarchy")
    confs = attrs.get("confidence")

    out: list[RetailCandidate] = []
    for i in range(n):
        if op_status is not None and str(op_status[i] or "").strip().lower() in ("closed", "permanently_closed"):
            continue
        p0 = int(part_off[i])
        if p0 >= int(part_off[i + 1]):
            continue
        r0 = int(ring_off[p0])
        if r0 >= int(ring_off[p0 + 1]):
            continue
        c0 = int(coord_off[r0])
        if c0 >= int(coord_off[r0 + 1]):
            continue
        lon, lat = float(lonlat[c0, 0]), float(lonlat[c0, 1])
        hier_raw = str(tax_hiers[i] or "") if tax_hiers is not None else ""
        hier_tokens = [h.strip().lower() for h in hier_raw.split("|") if h.strip()]
        cat = str((taxonomies[i] if taxonomies is not None else None)
                  or (basic_cats[i] if basic_cats is not None else None)
                  or (hier_tokens[-1] if hier_tokens else None) or "").strip().lower()
        qid = brand_qid[i] if brand_qid is not None else None
        bname = brand_names[i] if brand_names is not None else None
        pname = names[i] if names is not None else None

        brand_spec, label = brand_registry.match_poi(qid, bname, pname, cat, lat=lat)
        if (brand_spec is None or not label) and hier_tokens:
            for hcat in reversed(hier_tokens):
                if hcat != cat:
                    brand_spec, label = brand_registry.match_poi(qid, bname, pname, hcat, lat=lat)
                    if brand_spec is not None and label:
                        break
        if brand_spec is None or not label:
            continue
        if brand_spec.key == "local_shop" and cat and cat not in RETAIL_CATEGORIES:
            # Skip non-retail POIs like benches/trees/peaks unless clearly shop-like or retail in hierarchy.
            all_cats = [cat] + hier_tokens
            if not any(
                c in RETAIL_CATEGORIES
                or any(tok in c for tok in ("shop", "store", "market", "cafe", "bakery", "bank", "restaurant"))
                for c in all_cats
            ):
                continue
        conf = float(confs[i]) if (confs is not None and confs[i] is not None and np.isfinite(confs[i])) else 0.7
        pid = str(ids[i]) if ids is not None else f"poi_{i}"
        out.append(RetailCandidate(pid, lon, lat, brand_spec.key, label, cat, conf))

    f.__dict__["_de_retail_pois"] = out
    return out


def load_tile_pois(
    md,
    frame,
    tile_cells,
    x0: float = 0.0,
    y0: float = 0.0,
    box: tuple[float, float, float, float] | None = None,
) -> list[tuple[RetailCandidate, np.ndarray]]:
    """Fetch and project DE retail POIs near the tile into tile-local ENU metres."""
    if md is None:
        return []
    import mapdata

    out: list[tuple[RetailCandidate, np.ndarray]] = []
    seen_ids: set[str] = set()
    cands: list[RetailCandidate] = []
    for key in tile_cells:
        try:
            layer = mapdata.places_of(md, key, kind="demand")
        except Exception:
            continue
        for poi in _extract_cell_pois(layer):
            if poi.poi_id in seen_ids:
                continue
            seen_ids.add(poi.poi_id)
            cands.append(poi)

    if not cands:
        return []

    lons = np.ascontiguousarray([c.lon for c in cands], dtype=np.float64)
    lats = np.ascontiguousarray([c.lat for c in cands], dtype=np.float64)
    if lons.size == 0 or lons.shape != lats.shape or not (np.isfinite(lons).all() and np.isfinite(lats).all()):
        return []
    in_de = germany.contains(lons, lats)
    if not np.any(in_de):
        return []

    e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(cands), dtype=np.float64))
    has_box = box is not None and len(box) >= 4
    if has_box:
        bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    for i, poi in enumerate(cands):
        if in_de[i]:
            wx, wy = float(e[i]), float(n[i])
            xy = np.array([wx - float(x0), wy - float(y0)], dtype=np.float64)
            if has_box:
                if (bx0 - 25.0) <= wx <= (bx1 + 25.0) and (by0 - 25.0) <= wy <= (by1 + 25.0):
                    out.append((poi, xy))
            elif -25.0 <= xy[0] <= 281.0 and -25.0 <= xy[1] <= 281.0:
                out.append((poi, xy))
    return out


def _ring_area2(ring: np.ndarray) -> float:
    x = ring[:, 0]
    y = ring[:, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _normalize_road_polylines(roads) -> list[np.ndarray]:
    """Extract finite `(N, 2)` float64 polylines from raw arrays or `near_roads` tuples."""
    if not roads:
        return []
    out: list[np.ndarray] = []
    for entry in roads:
        pts = entry
        if isinstance(entry, (tuple, list)) and len(entry) >= 3 and not isinstance(entry[0], (int, float, np.number)):
            sp = entry[1]
            cls = (getattr(sp, "cls", "") or "").lower()
            if cls in ("footway", "cycleway", "path", "steps", "bridleway"):
                continue
            pts = entry[2]
        arr = np.asarray(pts, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[0] >= 2 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
            out.append(np.ascontiguousarray(arr[:, :2], dtype=np.float64))
    return out


def _closest_point_on_polylines(pt: np.ndarray, lines: list[np.ndarray]) -> tuple[float, np.ndarray | None]:
    """Return `(min_dist, closest_xy)` from 2D `pt` to any polyline in `lines`."""
    best_d = float("inf")
    best_q = None
    px, py = float(pt[0]), float(pt[1])
    for ln in lines:
        if len(ln) < 2:
            continue
        a = ln[:-1, :2]
        ab = ln[1:, :2] - a
        l2 = np.maximum((ab * ab).sum(1), 1e-12)
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * ab
        dists = np.hypot(px - q[:, 0], py - q[:, 1])
        k = int(np.argmin(dists))
        d = float(dists[k])
        if d < best_d:
            best_d = d
            best_q = np.array([float(q[k, 0]), float(q[k, 1])], dtype=np.float64)
    return best_d, best_q


def _pick_street_edge(spec, ring: np.ndarray, other_rings: list[np.ndarray], roads=None) -> int | None:
    """Select the visible street-facing wall edge index for shop fascia placement."""
    candidates: list[int] = []
    if getattr(spec, "sign", None) is not None:
        candidates.append(int(spec.sign))
    if getattr(spec, "front", None) is not None and int(spec.front) not in candidates:
        candidates.append(int(spec.front))
    for e in getattr(spec, "street", None) or ():
        if int(e) not in candidates:
            candidates.append(int(e))

    n = len(ring)
    sign_out = 1.0 if _ring_area2(ring) >= 0.0 else -1.0
    for edge in candidates:
        if edge < 0 or edge >= n:
            continue
        a, b = ring[edge], ring[(edge + 1) % n]
        vec = b - a
        L = float(np.hypot(vec[0], vec[1]))
        if L < MIN_SHOP_WALL_M:
            continue
        d = vec / L
        out = np.array([d[1], -d[0]], dtype=np.float64) * sign_out
        mid = 0.5 * (a + b)
        if _ray_hits_building(mid + out * 0.25, out, COURTYARD_RAY_CLEAR_M, other_rings):
            continue
        return edge

    road_lines = _normalize_road_polylines(roads)
    if not road_lines:
        return None

    best_edge = None
    best_score = -float("inf")
    for edge in range(n):
        a, b = ring[edge], ring[(edge + 1) % n]
        vec = b - a
        L = float(np.hypot(vec[0], vec[1]))
        if L < MIN_SHOP_WALL_M:
            continue
        d = vec / L
        out = np.array([d[1], -d[0]], dtype=np.float64) * sign_out
        mid = 0.5 * (a + b)
        if _ray_hits_building(mid + out * 0.25, out, COURTYARD_RAY_CLEAR_M, other_rings):
            continue
        dist_r, q_r = _closest_point_on_polylines(mid, road_lines)
        if q_r is None or dist_r > MAX_ROAD_FALLBACK_M:
            continue
        to_road = q_r - mid
        rl = float(np.hypot(to_road[0], to_road[1]))
        dot = float(np.dot(out, to_road / max(rl, 1e-6))) if rl > 1e-6 else 1.0
        if dot <= 0.10:
            continue
        score = dot - 0.02 * dist_r
        if score > best_score:
            best_score = score
            best_edge = edge
    return best_edge


def _match_poi_for_building(
    ring: np.ndarray,
    rx0: float,
    ry0: float,
    rx1: float,
    ry1: float,
    tile_pois: list[tuple[RetailCandidate, np.ndarray]],
    used_pois: set[int],
    street_a: np.ndarray | None = None,
    street_d: np.ndarray | None = None,
    street_L: float = 0.0,
) -> int | None:
    """Find best unused retail POI inside `ring` or within `MAX_POI_MATCH_M` of its walls."""
    if not tile_pois:
        return None
    closed_ring = np.vstack((ring[:, :2], ring[:1, :2]))
    best_poi_idx = None
    best_score = MAX_POI_MATCH_M + 1.0
    px_lo, px_hi = rx0 - MAX_POI_MATCH_M, rx1 + MAX_POI_MATCH_M
    py_lo, py_hi = ry0 - MAX_POI_MATCH_M, ry1 + MAX_POI_MATCH_M
    for p_idx, (poi, p_xy) in enumerate(tile_pois):
        if p_idx in used_pois:
            continue
        px_v, py_v = float(p_xy[0]), float(p_xy[1])
        if px_v < px_lo or px_v > px_hi or py_v < py_lo or py_v > py_hi:
            continue
        inside = _point_in_ring(p_xy, ring)
        dist_any = min_dist_to_polylines(p_xy, [closed_ring])
        if street_a is not None and street_d is not None and street_L > 1e-6:
            t_seg = float(np.clip(np.dot(p_xy - street_a, street_d) / street_L, 0.0, 1.0))
            dist_street = float(np.hypot(*(p_xy - (street_a + street_d * (t_seg * street_L)))))
        else:
            dist_street = dist_any
        if inside or dist_any <= MAX_POI_MATCH_M:
            d_rank = 0.0 if inside else (dist_street if dist_street <= MAX_POI_MATCH_M else dist_any + 0.5)
            score = d_rank - 0.25 * poi.confidence
            if score < best_score:
                best_score = score
                best_poi_idx = p_idx
    return best_poi_idx


def classify_commercial_buildings(
    items: list,
    tile_pois: list[tuple[RetailCandidate, np.ndarray]],
    frame,
    x0: float,
    y0: float,
    tile_size: float = 256.0,
    box: tuple[float, float, float, float] | None = None,
    roads=None,
) -> tuple[list[ShopTarget], set[int]]:
    """Classify eligible German commercial facades into `ShopTarget` placements.

    Returns `(targets, suppress_sign_spec_ids)` where `suppress_sign_spec_ids` marks
    buildings whose generic flat `buildings._signs()` boxes should be suppressed.
    """
    import buildings
    import roads as roadsmod

    if not items:
        return [], set()

    road_lines = _normalize_road_polylines(roads)
    targets: list[ShopTarget] = []
    suppress_ids: set[int] = set()
    used_pois: set[int] = set()
    rings: list[tuple[np.ndarray, tuple[float, float, float, float]]] = []
    for spec, _, _ in items:
        if (spec.min_h or 0.0) <= 0.5:
            arr = np.asarray(spec.ring, dtype=np.float64)
            if arr.ndim == 2 and arr.shape[0] >= 3 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
                r2 = arr[:, :2]
                rings.append((r2, (float(r2[:, 0].min()), float(r2[:, 1].min()), float(r2[:, 0].max()), float(r2[:, 1].max()))))

    for idx, (spec, gmin, gmax) in enumerate(items):
        if (spec.min_h or 0.0) > 0.5 or getattr(spec, "portal", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
            continue
        if float(getattr(spec, "height", 0.0) or 0.0) < MIN_SHOP_HEIGHT_M:
            continue

        ring = np.asarray(spec.ring, dtype=np.float64)
        if ring.ndim != 2 or ring.shape[0] < 3 or ring.shape[1] < 2 or not np.isfinite(ring[:, :2]).all():
            continue
        rx0, ry0 = float(ring[:, 0].min()), float(ring[:, 1].min())
        rx1, ry1 = float(ring[:, 0].max()), float(ring[:, 1].max())

        cls = (getattr(spec, "cls", None) or "").lower()
        is_shop = bool(getattr(spec, "shop", False)) or cls in buildings.SHOP_CLASSES
        procedural_ok = (
            cls not in DE_SKIP_CLASSES
            and is_shop
            and not (getattr(spec, "roof", "flat") != "flat" and not getattr(spec, "shop", False))
        )

        # Real retail `places` POI is the authority: accept pitched / non-shop / untyped buildings when matched.
        has_poi_cand = _match_poi_for_building(ring, rx0, ry0, rx1, ry1, tile_pois, used_pois) is not None
        if not has_poi_cand and not procedural_ok:
            continue

        pad_c = COURTYARD_RAY_CLEAR_M + 0.5
        others = [
            r for r, (bx0, by0, bx1, by1) in rings
            if bx1 >= rx0 - pad_c and bx0 <= rx1 + pad_c and by1 >= ry0 - pad_c and by0 <= ry1 + pad_c
            and r is not ring and not np.array_equal(r, ring[:, :2])
        ]
        edge = _pick_street_edge(spec, ring, others, roads=road_lines)
        if edge is None:
            continue

        sign_out = 1.0 if _ring_area2(ring) >= 0.0 else -1.0
        a, b = ring[edge], ring[(edge + 1) % len(ring)]
        L = float(np.hypot(b[0] - a[0], b[1] - a[1]))
        d = (b - a) / L
        out = np.array([d[1], -d[0]], dtype=np.float64) * sign_out
        mid = 0.5 * (a + b)

        # Enforce strict tile ownership on fascia midpoint to avoid duplicates across borders.
        if box is not None:
            if not roadsmod.box_owns(box, float(mid[0]) + float(x0), float(mid[1]) + float(y0)):
                continue
        elif not (0.0 <= float(mid[0]) < tile_size and 0.0 <= float(mid[1]) < tile_size):
            continue

        lat_m, lon_m, _ = frame.enu_to_geodetic(float(mid[0]) + x0, float(mid[1]) + y0, 0.0)
        lat_f, lon_f = float(lat_m), float(lon_m)
        if not germany.contains(lon_f, lat_f)[0]:
            continue

        # Vertical placement directly above ground-floor shopfront windows without exceeding parapet/eaves.
        z_eave = buildings.base_z(spec, gmin, gmax) + float(spec.min_h or 0.0) + float(spec.height)
        floors = int(getattr(spec, "floors", 1) or 1)
        if getattr(spec, "windows", True) is False:
            z_band_top = min(float(gmax) + buildings.GROUND_FLOOR_SHOP_M + 1.15, z_eave)
        elif floors > 1:
            z_band_top = z_eave - (floors - 1) * float(spec.floor_h or buildings.FLOOR_M)
        else:
            z_band_top = z_eave

        fascia_h = 0.64 if L < 10.0 else 0.78
        has_cornice = (
            getattr(spec, "roof", "flat") == "flat"
            and not getattr(spec, "plain", False)
            and floors <= 6
        )
        cornice_clear = (buildings.CORNICE_DOWN_M + 0.06) if has_cornice else 0.0
        if getattr(spec, "roof", "flat") != "flat":
            oh_max = max(getattr(spec, "de_eaves", None) or (buildings.EAVE_M,))
            eave_clear = max(0.26, oh_max * math.tan(math.radians(buildings.roof_pitch(spec))) + 0.08)
        else:
            eave_clear = 0.26
        z_max_top = z_eave - max(cornice_clear, eave_clear)
        z_top = min(z_band_top - 0.22, z_max_top)
        z_bot = max(float(gmax) + 2.28, z_top - fascia_h)
        if z_top - z_bot < MIN_SHOP_BAND_M and floors <= 2:
            # Clamp fascia band to the available 1-2 storey wall band instead of dropping pitched village shops.
            z_top = min(z_band_top + 0.18, z_max_top) if floors == 2 else z_max_top
            z_bot = max(float(gmin) + 1.85, float(gmax) + 1.85, z_top - fascia_h)
            if z_top - z_bot < MIN_SHOP_BAND_M and (z_top - (float(gmin) + 1.50)) >= MIN_SHOP_BAND_M:
                z_bot = z_top - MIN_SHOP_BAND_M
        if z_top - z_bot < MIN_SHOP_BAND_M:
            continue

        fascia_w = min(L - 0.30, max(2.0, L * 0.72, min(4.8, L * 0.80)))
        if fascia_w < 1.8:
            continue

        best_poi_idx = _match_poi_for_building(
            ring, rx0, ry0, rx1, ry1, tile_pois, used_pois,
            street_a=a, street_d=d, street_L=L,
        )
        if best_poi_idx is not None:
            used_pois.add(best_poi_idx)
            poi, _ = tile_pois[best_poi_idx]
            spec_brand = brand_registry.BY_KEY[poi.brand_key]
            label = poi.display_name
        else:
            if not procedural_ok:
                continue
            bname = getattr(spec, "name", None)
            if bname:
                bmatch, blabel = brand_registry.match_poi(None, bname, bname, cls, lat=lat_f)
                if bmatch is not None and blabel:
                    spec_brand, label = bmatch, blabel
                else:
                    spec_brand, label = brand_registry.fallback_brand(
                        _hash01(spec.seed, "de_brand"), lat_f, cls,
                        local_seed=_hash01(spec.seed, round(float(mid[0]), 1), round(float(mid[1]), 1), "de_local_shop"),
                    )
            else:
                # Deterministic branded coverage (~78%) so commercial streets keep natural variety.
                if _hash01(spec.seed, "de_shop_on") >= COMMERCIAL_SHOP_ASSIGN_SHARE:
                    continue
                spec_brand, label = brand_registry.fallback_brand(
                    _hash01(spec.seed, "de_brand"), lat_f, cls,
                    local_seed=_hash01(spec.seed, round(float(mid[0]), 1), round(float(mid[1]), 1), "de_local_shop"),
                )

        center = mid + out * 0.15  # Push outward (+0.04 m) past flat cornices/window frames without z-fighting
        targets.append(
            ShopTarget(
                building_idx=idx,
                center_xy=center,
                d_along=d,
                out_normal=out,
                width_m=fascia_w,
                height_m=z_top - z_bot,
                z_bottom=z_bot,
                z_top=z_top,
                spec_brand=spec_brand,
                label=label,
            )
        )
        suppress_ids.add(id(spec))

    return targets, suppress_ids


def _pick_yard_style(seed: float) -> str:
    acc = 0.0
    s = max(0.0, min(0.999999, float(seed)))
    for name, w in DE_YARD_STYLES:
        acc += w
        if s <= acc:
            return name
    return DE_YARD_STYLES[0][0]


def classify_residential_yards(
    items: list,
    frame,
    x0: float,
    y0: float,
    tile_size: float = 256.0,
) -> list[tuple[object, np.ndarray, str]]:
    """Return eligible German residential houses `[(spec, world_ring, style)]`."""
    import buildings

    if not items:
        return []
    origin = np.array([x0, y0], dtype=np.float64)
    cands: list[tuple[object, np.ndarray, str, float, float]] = []

    for spec, _, _ in items:
        if (spec.min_h or 0.0) > 0.5 or getattr(spec, "portal", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
            continue
        if getattr(spec, "shop", False):
            continue
        cls = (getattr(spec, "cls", None) or "").lower()
        if cls in DE_SKIP_CLASSES or (cls not in DE_HOUSE_CLASSES and cls not in DE_UNTYPED_HOUSE):
            continue
        # Guard only against obviously windowless/plain industrial sheds on untyped footprints.
        if cls in DE_UNTYPED_HOUSE and getattr(spec, "roof", "flat") == "flat":
            if getattr(spec, "plain", False) and getattr(spec, "windows", True) is False:
                continue
        if (getattr(spec, "floors", 1) or 1) > 5:
            continue

        ring = np.asarray(spec.ring, dtype=np.float64) + origin
        if ring.ndim != 2 or ring.shape[0] < 3 or ring.shape[1] < 2 or not np.isfinite(ring[:, :2]).all():
            continue
        area = abs(buildings._area2(ring)) / 2.0
        min_area = 34.0 if cls in DE_UNTYPED_HOUSE and (spec.floors or 1) == 1 else 24.0
        if not (min_area <= area <= 1400.0):
            continue
        c = ring.mean(axis=0)
        if not (x0 <= float(c[0]) < x0 + tile_size and y0 <= float(c[1]) < y0 + tile_size):
            continue
        style = _pick_yard_style(_hash01(spec.seed, "de_yard_style"))
        cands.append((spec, ring, style, float(c[0]), float(c[1])))

    if not cands:
        return []

    xs = np.ascontiguousarray([c[3] for c in cands], dtype=np.float64)
    ys = np.ascontiguousarray([c[4] for c in cands], dtype=np.float64)
    if xs.size == 0 or not (np.isfinite(xs).all() and np.isfinite(ys).all()):
        return []
    inside = germany.de_at(frame, xs, ys)
    return [(spec, ring, style) for (spec, ring, style, _, _), ok in zip(cands, inside) if ok]


def collect_housenumbers(items: list, suppress_ids: set[int] | frozenset[int] = frozenset()) -> list[HouseNumberTarget]:
    """Collect 3D German house number plaques beside `spec.door` (explicit `addr:housenumber` or deterministic fallback)."""
    import buildings

    if not items:
        return []
    targets: list[HouseNumberTarget] = []
    for spec, _gmin, gmax in items:
        if id(spec) in suppress_ids or getattr(spec, "shop", False) or getattr(spec, "plain", False):
            continue
        if (getattr(spec, "min_h", 0.0) or 0.0) > 0.5 or getattr(spec, "portal", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
            continue
        cls = (getattr(spec, "cls", None) or "").lower()
        if cls in DE_SKIP_CLASSES:
            continue
        door = getattr(spec, "door", None)
        if door is None:
            continue
        ring = buildings.drawn_ring(spec)
        if ring is None or len(ring) < 3:
            continue
        edge_i, along_d = int(door[0]), float(door[1])
        if not (0 <= edge_i < len(ring)):
            continue
        a, b = ring[edge_i], ring[(edge_i + 1) % len(ring)]
        L = float(math.hypot(*(b - a)))
        if L < 2.2:
            continue
        d_along = (b - a) / L
        sign_out = 1.0 if buildings._area2(ring) > 0 else -1.0
        out_normal = np.array([d_along[1], -d_along[0]], dtype=np.float64) * sign_out

        # Shift horizontally 0.62 m toward wall center so plaque sits cleanly beside the front door.
        shift = 0.62 if along_d <= 0.5 * L else -0.62
        s_pos = float(np.clip(along_d + shift, 0.35, L - 0.35))
        pos_xy = a + d_along * s_pos + out_normal * 0.03
        door_g = buildings.door_ground(spec, edge_i, along_d, gmax)
        z_eave = buildings.base_z(spec, _gmin, gmax) + float(getattr(spec, "min_h", 0.0) or 0.0) + float(getattr(spec, "height", 3.0) or 3.0)
        z_mid = min(float(door_g) + 1.95, float(z_eave) - 0.25)
        if z_mid < float(door_g) + 0.80:
            continue

        explicit = getattr(spec, "de_hn", None)
        if explicit:
            num = str(explicit)
        else:
            # Deterministic German street-sequential parity number with occasional 'a'/'b' suffix on narrow houses.
            c_mid = ring.mean(axis=0)
            base_num = 2 + int(_hash01(spec.seed, "de_hn_num", round(float(c_mid[0]) / 24.0)) * 46) * 2
            if float(out_normal[1]) < 0:
                base_num -= 1
            suffix = ""
            if L < 8.5 and _hash01(spec.seed, "de_hn_suf") < 0.18:
                suffix = "a" if _hash01(spec.seed, "de_hn_ab") < 0.7 else "b"
            num = f"{base_num}{suffix}"

        targets.append(
            HouseNumberTarget(
                center_xy=pos_xy,
                d_along=d_along,
                out_normal=out_normal,
                z_mid=z_mid,
                number=num,
            )
        )
    return targets
