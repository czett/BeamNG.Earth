"""Spatial classification, OSM+Overture POI fusion, and multi-shop matching for Germany (`DE`).

Fuses Overture `places` with OSM `osmpois` POIs (18 m spatial + normalized-name/brand
dedup), performs global confidence-ordered POI-to-building matching with POI-guided
edge scoring and `parking_aisle` fallback, partitions multi-shop commercial walls
into 1..6 non-overlapping shopfronts, mutates `spec.shop` / `spec.street` /
`spec.interior_subtype` before `buildings.build()`, and assigns bespoke 3D signage
types (`fascia`, `bracket`, `awning`, `apotheke_cube`, `brass_plaque`, `banner`, `blade`).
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
    "garden_center",
    "cafe",
    "restaurant",
    "fast_food",
    "kebab_shop",
    "burger",
    "biergarten",
    "beer_garden",
    "pub",
    "bar",
    "inn",
    "guest_house",
    "hotel",
    "ice_cream",
    "gas_station",
    "fueling_station",
    "fuel",
    "department_store",
    "department_stores",
    "retail",
    "shop",
    "commercial",
    "variety_store",
    "variety_goods",
    "discount",
    "beverages",
    "cosmetics",
    "cosmetics_store",
    "health_and_beauty",
    "beauty_supply",
    "bakery_and_pastry",
    "grocery_store",
    "butcher",
    "bookshop",
    "florist",
    "optician",
    "hair_salon",
    "electronics",
    "furniture",
    "doctors",
    "dentist",
    "clinic",
    "lawyer",
    "tax_advisor",
    "notary",
    "estate_agent",
    "insurance",
    "office",
    "car_repair",
    "car_wash",
})

COMMERCIAL_SHOP_ASSIGN_SHARE = 0.78
MAX_POI_MATCH_M = 12.0
MAX_POI_INWARD_M = 45.0
TILE_POI_MARGIN_M = 48.0
MAX_ROAD_FALLBACK_M = 85.0
COURTYARD_RAY_CLEAR_M = 1.6
MIN_SHOP_WALL_M = 2.6
MIN_SHOP_HEIGHT_M = 2.7
MIN_SHOP_BAND_M = 0.28
MAX_SHOPS_PER_EDGE = 6
MULTI_SHOP_GAP_M = 0.35
MIN_SHOP_WIDTH_M = 1.8

_OFFICE_SUBTYPE_CATS = frozenset({
    "bank", "financial_service", "atm", "office", "lawyer", "tax_advisor",
    "notary", "estate_agent", "insurance", "doctors", "dentist", "clinic",
    "accountant", "architect", "physician", "therapist", "consulting",
})
_OFFICE_SUBTYPE_KEYS = frozenset({"sparkasse", "volksbank"})
_OFFICE_SUBTYPE_TOKENS = (
    "rechtsanwalt", "notar", "steuerberater", "kanzlei", "arzt", "praxis",
    "zahnarzt", "bank", "sparkasse", "volksbank", "versicherung",
)

_HOSPITALITY_SUBTYPE_CATS = frozenset({
    "hotel", "guest_house", "hostel", "motel", "restaurant", "cafe",
    "fast_food", "kebab_shop", "burger", "pub", "biergarten", "beer_garden",
    "bar", "ice_cream", "inn", "hospital",
})
_HOSPITALITY_SUBTYPE_KEYS = frozenset({
    "gasthof", "dorfkrug", "biergarten", "mcdonalds", "burger_king", "doener",
})

_WIDE_BANNER_CATS = frozenset({
    "hardware_store", "home_improvement", "garden_center", "electronics",
    "furniture", "department_store", "supermarket", "discount_store",
})
_WIDE_BANNER_KEYS = frozenset({
    "obi", "rewe", "edeka", "lidl", "aldi_sued", "aldi_nord", "kaufland", "penny", "netto",
})
_AWNING_CATS = frozenset({"bakery", "pastry_shop", "butcher", "cafe", "ice_cream"})
_AWNING_KEYS = frozenset({"baeckerei", "backwerk", "kamps", "metzgerei"})
_BRACKET_CATS = frozenset({"pub", "inn", "biergarten", "beer_garden"})
_BRACKET_KEYS = frozenset({"gasthof", "dorfkrug", "biergarten"})
_BLADE_KEYS = frozenset({"sparkasse", "volksbank", "post_dhl", "mcdonalds", "burger_king"})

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
    opening_hours: str = ""
    fuel_e10: str = ""
    fuel_e5: str = ""
    fuel_diesel: str = ""
    fuel_lpg: str = ""
    car_wash: bool = False
    has_shop: bool = False
    is_24h: bool = False
    source: str = "overture"


@dataclass(frozen=True)
class ShopTarget:
    """Resolved commercial fascia / 3D sign placement rectangle on a street-facing wall."""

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
    sign_kind: str = "fascia"
    illuminated: bool = True
    sub_idx: int = 0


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
    if not any(k in attrs for k in ("name", "names", "brand_name", "brand", "taxonomy", "basic_category", "categories")):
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
    brand_names = attrs.get("brand_name") if attrs.get("brand_name") is not None else attrs.get("brand")
    names = attrs.get("name") if attrs.get("name") is not None else attrs.get("names")
    basic_cats = attrs.get("basic_category")
    taxonomies = attrs.get("taxonomy") if attrs.get("taxonomy") is not None else attrs.get("categories")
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

        brand_spec, label = brand_registry.match_poi(qid, bname, pname, cat, lat=lat, lon=lon)
        if (brand_spec is None or not label) and hier_tokens:
            for hcat in reversed(hier_tokens):
                if hcat != cat:
                    brand_spec, label = brand_registry.match_poi(qid, bname, pname, hcat, lat=lat, lon=lon)
                    if brand_spec is not None and label:
                        break
        if brand_spec is None or not label:
            continue
        if brand_spec.key == "local_shop" and cat and cat not in RETAIL_CATEGORIES:
            # Skip non-retail POIs like benches/trees/peaks unless clearly shop-like or retail in hierarchy.
            all_cats = [cat] + hier_tokens
            if not any(
                c in RETAIL_CATEGORIES
                or any(tok in c for tok in ("shop", "store", "market", "cafe", "bakery", "bank", "restaurant", "doctor", "lawyer", "office"))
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
    """Fetch, fuse (OSM + Overture), and project DE retail POIs into tile-local ENU metres."""
    if md is None:
        return []
    import mapdata
    import osmpois

    overture_out: list[tuple[RetailCandidate, np.ndarray]] = []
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

    if cands:
        lons = np.ascontiguousarray([c.lon for c in cands], dtype=np.float64)
        lats = np.ascontiguousarray([c.lat for c in cands], dtype=np.float64)
        if lons.size > 0 and lons.shape == lats.shape and np.isfinite(lons).all() and np.isfinite(lats).all():
            in_de = germany.contains(lons, lats)
            if np.any(in_de):
                e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(cands), dtype=np.float64))
                has_box = box is not None and len(box) >= 4
                if has_box:
                    bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
                for i, poi in enumerate(cands):
                    if in_de[i]:
                        wx, wy = float(e[i]), float(n[i])
                        xy = np.array([wx - float(x0), wy - float(y0)], dtype=np.float64)
                        if has_box:
                            if (bx0 - TILE_POI_MARGIN_M) <= wx <= (bx1 + TILE_POI_MARGIN_M) and (by0 - TILE_POI_MARGIN_M) <= wy <= (by1 + TILE_POI_MARGIN_M):
                                overture_out.append((poi, xy))
                        elif -TILE_POI_MARGIN_M <= xy[0] <= (256.0 + TILE_POI_MARGIN_M) and -TILE_POI_MARGIN_M <= xy[1] <= (256.0 + TILE_POI_MARGIN_M):
                            overture_out.append((poi, xy))

    osm_rows = osmpois.load_tile_osm_pois(md, frame, tile_cells, box=box, x0=x0, y0=y0)
    if not osm_rows:
        return overture_out

    fused = osmpois.fuse_pois(osm_rows, overture_out, frame, x0=x0, y0=y0, dedup_m=18.0)
    if box is not None and len(box) >= 4:
        bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
        return [
            (c, xy) for c, xy in fused
            if (bx0 - TILE_POI_MARGIN_M) <= (float(xy[0]) + float(x0)) <= (bx1 + TILE_POI_MARGIN_M)
            and (by0 - TILE_POI_MARGIN_M) <= (float(xy[1]) + float(y0)) <= (by1 + TILE_POI_MARGIN_M)
        ]
    return [
        (c, xy) for c, xy in fused
        if -TILE_POI_MARGIN_M <= float(xy[0]) <= (256.0 + TILE_POI_MARGIN_M)
        and -TILE_POI_MARGIN_M <= float(xy[1]) <= (256.0 + TILE_POI_MARGIN_M)
    ]


def _ring_area2(ring: np.ndarray) -> float:
    x = ring[:, 0]
    y = ring[:, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _split_road_polylines(roads) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Split finite `(N, 2)` polylines into `(main_road_lines, parking_aisle_lines)`."""
    if not roads:
        return [], []
    main_lines: list[np.ndarray] = []
    aisle_lines: list[np.ndarray] = []
    for entry in roads:
        pts = entry
        is_aisle = False
        if isinstance(entry, (tuple, list)) and len(entry) >= 3 and not isinstance(entry[0], (int, float, np.number)):
            sp = entry[1]
            cls = (getattr(sp, "cls", "") or "").lower()
            sub = (getattr(sp, "subclass", None) or getattr(sp, "sub", None) or "").lower()
            if cls in ("footway", "cycleway", "path", "steps", "bridleway"):
                continue
            is_aisle = (sub == "parking_aisle") or (cls == "parking_aisle")
            pts = entry[2]
        elif isinstance(entry, dict):
            cls = str(entry.get("cls") or "").lower()
            sub = str(entry.get("subclass") or entry.get("sub") or "").lower()
            if cls in ("footway", "cycleway", "path", "steps", "bridleway"):
                continue
            is_aisle = (sub == "parking_aisle") or (cls == "parking_aisle")
            pts = entry.get("pts") if entry.get("pts") is not None else entry.get("n")
        arr = np.asarray(pts, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[0] >= 2 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
            line = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
            if is_aisle:
                aisle_lines.append(line)
            else:
                main_lines.append(line)
    return main_lines, aisle_lines


def _normalize_road_polylines(roads) -> list[np.ndarray]:
    """Extract finite `(N, 2)` float64 polylines from raw arrays or `near_roads` tuples."""
    main_lines, aisle_lines = _split_road_polylines(roads)
    return main_lines + aisle_lines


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


def _point_to_segment_dist(pt: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b[:2] - a[:2]
    l2 = float(np.dot(ab, ab))
    if l2 <= 1e-12:
        return float(np.hypot(pt[0] - a[0], pt[1] - a[1]))
    t = float(np.clip(np.dot(pt[:2] - a[:2], ab) / l2, 0.0, 1.0))
    proj = a[:2] + t * ab
    return float(np.hypot(pt[0] - proj[0], pt[1] - proj[1]))


def _pick_street_edge(
    spec,
    ring: np.ndarray,
    other_rings: list[np.ndarray],
    roads=None,
    poi_xy: np.ndarray | None = None,
    aisle_lines: list[np.ndarray] | None = None,
) -> int | None:
    """Select the visible street-facing wall edge index using road, `parking_aisle`, and POI guidance."""
    candidates: list[int] = []
    if getattr(spec, "sign", None) is not None:
        candidates.append(int(spec.sign))
    if getattr(spec, "front", None) is not None and int(spec.front) not in candidates:
        candidates.append(int(spec.front))
    for e in getattr(spec, "street", None) or ():
        if int(e) not in candidates:
            candidates.append(int(e))

    main_lines, split_aisles = _split_road_polylines(roads)
    if aisle_lines:
        split_aisles = list(split_aisles) + list(aisle_lines)

    n = len(ring)
    sign_out = 1.0 if _ring_area2(ring) >= 0.0 else -1.0

    # When no road lines are provided, honor explicit building street/front/sign edges only.
    if not main_lines and not split_aisles:
        best_c = None
        best_c_score = -float("inf")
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
            if poi_xy is None:
                return edge
            dist_poi = _point_to_segment_dist(poi_xy, a, b)
            to_poi = poi_xy - mid
            pl = float(np.hypot(to_poi[0], to_poi[1]))
            dot_poi = float(np.dot(out, to_poi / max(pl, 1e-6))) if pl > 1e-6 else 0.0
            sc = -0.10 * dist_poi + 0.35 * max(0.0, dot_poi)
            if sc > best_c_score:
                best_c_score = sc
                best_c = edge
        return best_c

    # Fast path without POI guidance: preserve explicit street edge preference before road fallback.
    if poi_xy is None:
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

    cand_set = set(candidates)
    inside_poi = poi_xy is not None and _point_in_ring(poi_xy, ring)
    best_edge = None
    best_score = -float("inf")
    fallback_edge = None
    fallback_score = -float("inf")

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

        dist_main, q_main = _closest_point_on_polylines(mid, main_lines) if main_lines else (float("inf"), None)
        dist_aisle, q_aisle = _closest_point_on_polylines(mid, split_aisles) if split_aisles else (float("inf"), None)

        # Pick main road if nearby, or fall back to parking_aisle when main road is far/absent.
        q_r = None
        dist_r = float("inf")
        if q_main is not None and dist_main <= MAX_ROAD_FALLBACK_M:
            q_r = q_main
            dist_r = dist_main
        if q_aisle is not None and dist_aisle <= MAX_ROAD_FALLBACK_M:
            if q_r is None or (dist_main > 18.0 and dist_aisle < dist_main * 0.70):
                q_r = q_aisle
                dist_r = dist_aisle

        if q_r is None or dist_r > MAX_ROAD_FALLBACK_M:
            if edge not in cand_set and not inside_poi:
                continue
            dot_road = 0.5
            dist_r = 15.0
        else:
            to_road = q_r - mid
            rl = float(np.hypot(to_road[0], to_road[1]))
            dot_road = float(np.dot(out, to_road / max(rl, 1e-6))) if rl > 1e-6 else 1.0

        dist_poi = _point_to_segment_dist(poi_xy, a, b) if poi_xy is not None else float("inf")
        dot_poi = 0.0
        if poi_xy is not None:
            to_poi = poi_xy - mid
            pl = float(np.hypot(to_poi[0], to_poi[1]))
            dot_poi = float(np.dot(out, to_poi / max(pl, 1e-6))) if pl > 1e-6 else 0.0

        if inside_poi:
            fb_sc = dot_road - 0.015 * dist_r - 0.06 * dist_poi + (0.20 if edge in cand_set else 0.0)
            if fb_sc > fallback_score:
                fallback_score = fb_sc
                fallback_edge = edge

        if dot_road <= 0.10:
            if inside_poi:
                if not (dist_poi <= MAX_POI_INWARD_M and (dot_road > -0.20 or edge in cand_set)):
                    if edge not in cand_set:
                        continue
            elif not (poi_xy is not None and dist_poi <= MAX_POI_MATCH_M and (dot_road > -0.25 or dot_poi > 0.25)):
                if edge not in cand_set:
                    continue

        score = dot_road - 0.015 * dist_r
        if edge in cand_set:
            score += 0.20
        if poi_xy is not None:
            if inside_poi:
                score += -0.06 * dist_poi
            else:
                score += -0.10 * dist_poi + 0.45 * max(0.0, dot_poi)
        if score > best_score:
            best_score = score
            best_edge = edge

    return best_edge if best_edge is not None else fallback_edge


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
        if (inside and dist_any <= MAX_POI_INWARD_M) or dist_any <= MAX_POI_MATCH_M:
            d_rank = 0.0 if inside else (dist_street if dist_street <= MAX_POI_MATCH_M else dist_any + 0.5)
            score = d_rank - 0.25 * poi.confidence
            if score < best_score:
                best_score = score
                best_poi_idx = p_idx
    return best_poi_idx


def _compute_fascia_z_band(spec, gmin: float, gmax: float, edge_len: float, buildings) -> tuple[float, float] | None:
    z_eave = buildings.base_z(spec, gmin, gmax) + float(spec.min_h or 0.0) + float(spec.height)
    floors = int(getattr(spec, "floors", 1) or 1)
    if getattr(spec, "windows", True) is False:
        z_band_top = min(float(gmax) + buildings.GROUND_FLOOR_SHOP_M + 1.15, z_eave)
    elif floors > 1:
        z_band_top = z_eave - (floors - 1) * float(spec.floor_h or buildings.FLOOR_M)
    else:
        z_band_top = z_eave

    fascia_h = 0.64 if edge_len < 10.0 else 0.78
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
        z_top = min(z_max_top, max(z_band_top + 0.18, float(gmax) + 1.85 + MIN_SHOP_BAND_M)) if floors == 2 else z_max_top
        z_bot = max(float(gmin) + 1.85, float(gmax) + 1.85, z_top - fascia_h)
        if z_top - z_bot < MIN_SHOP_BAND_M and (z_top - (float(gmin) + 1.50)) >= MIN_SHOP_BAND_M:
            z_bot = z_top - MIN_SHOP_BAND_M
    if z_top - z_bot < MIN_SHOP_BAND_M:
        return None
    return z_bot, z_top


def _choose_sign_style(
    spec_brand,
    label: str,
    category: str,
    width_m: float,
    edge_len: float,
    multi_count: int = 1,
) -> tuple[str, bool]:
    """Select authentic German 3D signage geometry (`sign_kind`, `illuminated`) for a shopfront."""
    bkey = getattr(spec_brand, "key", "local_shop")
    cat = (category or "").strip().lower()
    low_lbl = (label or "").strip().lower()
    brand_illum = getattr(spec_brand, "illuminated", None)
    brand_style = getattr(spec_brand, "sign_style", None)

    if bkey == "apotheke" or cat in ("pharmacy",):
        return "apotheke_cube", (True if brand_illum is None else bool(brand_illum))

    if bkey in _BRACKET_KEYS or cat in _BRACKET_CATS or any(tok in low_lbl for tok in ("gasthof", "gasthaus", "wirtshaus", "dorfkrug", "biergarten")):
        return "bracket", (False if brand_illum is None else bool(brand_illum))

    if (
        cat in ("doctors", "dentist", "clinic", "lawyer", "tax_advisor", "notary", "estate_agent", "insurance", "office")
        or any(tok in low_lbl for tok in ("praxis", "dr.", "zahnarzt", "rechtsanwalt", "notar", "steuerberater", "kanzlei"))
    ):
        return "brass_plaque", False

    if (
        bkey in _AWNING_KEYS
        or cat in _AWNING_CATS
        or any(tok in low_lbl for tok in ("bäckerei", "baeckerei", "metzgerei", "eiscafé", "eiscafe", "konditorei"))
    ):
        if width_m >= 2.2:
            return "awning", False
        return "fascia", (False if brand_illum is None else bool(brand_illum))

    if (bkey in _WIDE_BANNER_KEYS or cat in _WIDE_BANNER_CATS) and width_m >= 8.0:
        return "banner", (True if brand_illum is None else bool(brand_illum))

    if brand_style in ("fascia", "bracket", "awning", "apotheke_cube", "brass_plaque", "banner", "blade"):
        illum = (brand_style in ("fascia", "banner", "blade", "apotheke_cube")) if brand_illum is None else bool(brand_illum)
        return brand_style, illum

    if (bkey in _BLADE_KEYS or multi_count >= 2) and (edge_len < 6.0 or width_m < 3.6):
        return "blade", (True if brand_illum is None else bool(brand_illum))

    default_illum = True if bkey != "local_shop" else False
    return "fascia", (default_illum if brand_illum is None else bool(brand_illum))


def _resolve_interior_subtype(spec_brand, category: str, label: str) -> int:
    bkey = getattr(spec_brand, "key", "local_shop")
    explicit = getattr(spec_brand, "interior_subtype", None)
    if explicit is not None and bkey != "local_shop":
        return int(explicit)
    cat = (category or "").strip().lower()
    low_lbl = (label or "").strip().lower()
    if bkey in _OFFICE_SUBTYPE_KEYS or cat in _OFFICE_SUBTYPE_CATS or any(tok in low_lbl for tok in _OFFICE_SUBTYPE_TOKENS):
        return 2
    if bkey in _HOSPITALITY_SUBTYPE_KEYS or cat in _HOSPITALITY_SUBTYPE_CATS or any(tok in low_lbl for tok in ("hotel", "gasthof", "restaurant", "café", "cafe", "biergarten")):
        return 5
    return int(explicit) if explicit is not None else 1


def _mutate_spec_pre_build(spec, edge: int, interior_subtype: int) -> None:
    """Apply pre-`buildings.build()` mutations (`shop`, `street`, `interior_subtype`)."""
    spec.shop = True
    cur_street = getattr(spec, "street", None)
    edge_i = int(edge)
    if cur_street is None:
        spec.street = (edge_i,)
    elif isinstance(cur_street, list):
        if edge_i not in cur_street:
            cur_street.append(edge_i)
    else:
        tup = tuple(int(e) for e in cur_street)
        if edge_i not in tup:
            spec.street = tup + (edge_i,)
    try:
        spec.interior_subtype = int(interior_subtype)
    except AttributeError:
        pass


def _partition_edge_slots(
    s_vals: list[float],
    edge_len: float,
    gap: float = MULTI_SHOP_GAP_M,
    min_w: float = MIN_SHOP_WIDTH_M,
) -> list[tuple[float, float]]:
    """Partition `[0.15, edge_len - 0.15]` into non-overlapping slots ordered by `s_vals`."""
    k = len(s_vals)
    s0 = 0.15
    s1 = edge_len - 0.15
    if k <= 1:
        return [(s0, s1)]
    prev_hi = s0 - gap
    slots: list[tuple[float, float]] = []
    for i in range(k - 1):
        min_m = max(
            s0 + (i + 1) * min_w + (i + 0.5) * gap,
            prev_hi + gap + min_w + 0.5 * gap,
        )
        rem = k - 1 - i
        max_m = s1 - rem * min_w - (rem - 0.5) * gap
        mid_raw = 0.5 * (s_vals[i] + s_vals[i + 1])
        m_i = min(max_m, max(min_m, mid_raw))
        hi_i = m_i - 0.5 * gap
        lo_i = prev_hi + gap
        slots.append((lo_i, hi_i))
        prev_hi = hi_i
    slots.append((prev_hi + gap, s1))
    return slots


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

    main_lines, aisle_lines = _split_road_polylines(roads)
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

    blds: list[dict] = []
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
        pad_c = COURTYARD_RAY_CLEAR_M + 0.5
        others = [
            r for r, (bx0, by0, bx1, by1) in rings
            if bx1 >= rx0 - pad_c and bx0 <= rx1 + pad_c and by1 >= ry0 - pad_c and by0 <= ry1 + pad_c
            and r is not ring and not np.array_equal(r, ring[:, :2])
        ]
        blds.append({
            "idx": idx,
            "spec": spec,
            "gmin": float(gmin),
            "gmax": float(gmax),
            "ring": ring,
            "closed_ring": np.vstack((ring[:, :2], ring[:1, :2])),
            "rx0": rx0,
            "ry0": ry0,
            "rx1": rx1,
            "ry1": ry1,
            "cls": cls,
            "procedural_ok": procedural_ok,
            "others": others,
            "sign_out": 1.0 if _ring_area2(ring) >= 0.0 else -1.0,
        })

    if not blds:
        return [], set()

    # Validate edge ownership, DE containment, and fascia band per (bld_idx, edge) once.
    edge_meta_cache: dict[tuple[int, int], dict | None] = {}

    def _edge_meta(b: dict, edge: int) -> dict | None:
        key = (b["idx"], edge)
        if key in edge_meta_cache:
            return edge_meta_cache[key]
        ring = b["ring"]
        a, b_pt = ring[edge], ring[(edge + 1) % len(ring)]
        L = float(np.hypot(b_pt[0] - a[0], b_pt[1] - a[1]))
        if L < MIN_SHOP_WALL_M or (L - 0.30) < MIN_SHOP_WIDTH_M:
            edge_meta_cache[key] = None
            return None
        d = (b_pt - a) / L
        out = np.array([d[1], -d[0]], dtype=np.float64) * b["sign_out"]
        mid = 0.5 * (a + b_pt)
        if box is not None:
            if not roadsmod.box_owns(box, float(mid[0]) + float(x0), float(mid[1]) + float(y0)):
                edge_meta_cache[key] = None
                return None
        elif not (0.0 <= float(mid[0]) < tile_size and 0.0 <= float(mid[1]) < tile_size):
            edge_meta_cache[key] = None
            return None
        lat_m, lon_m, _ = frame.enu_to_geodetic(float(mid[0]) + x0, float(mid[1]) + y0, 0.0)
        lat_f, lon_f = float(lat_m), float(lon_m)
        if not germany.contains(lon_f, lat_f)[0]:
            edge_meta_cache[key] = None
            return None
        z_band = _compute_fascia_z_band(b["spec"], b["gmin"], b["gmax"], L, buildings)
        if z_band is None:
            edge_meta_cache[key] = None
            return None
        meta = {
            "a": a,
            "b": b_pt,
            "L": L,
            "d": d,
            "out": out,
            "mid": mid,
            "lat_f": lat_f,
            "z_bot": z_band[0],
            "z_top": z_band[1],
        }
        edge_meta_cache[key] = meta
        return meta

    # 1. Global confidence- & proximity-ordered POI assignment (1..6 shops per wall edge).
    cand_matches: list[tuple[float, float, float, int, dict, int, object, np.ndarray]] = []
    for p_idx, (poi, p_xy) in enumerate(tile_pois or ()):
        px_v, py_v = float(p_xy[0]), float(p_xy[1])
        for b in blds:
            if (
                px_v < b["rx0"] - MAX_POI_MATCH_M
                or px_v > b["rx1"] + MAX_POI_MATCH_M
                or py_v < b["ry0"] - MAX_POI_MATCH_M
                or py_v > b["ry1"] + MAX_POI_MATCH_M
            ):
                continue
            inside = _point_in_ring(p_xy, b["ring"])
            dist_any = min_dist_to_polylines(p_xy, [b["closed_ring"]])
            if not ((inside and dist_any <= MAX_POI_INWARD_M) or dist_any <= MAX_POI_MATCH_M):
                continue
            edge = _pick_street_edge(
                b["spec"], b["ring"], b["others"],
                roads=main_lines, poi_xy=p_xy, aisle_lines=aisle_lines,
            )
            if edge is None:
                continue
            meta = _edge_meta(b, edge)
            if meta is None:
                continue
            dist_edge = _point_to_segment_dist(p_xy, meta["a"], meta["b"])
            d_eff = 0.0 if inside else dist_edge
            retail_bonus = 0.35 if (getattr(b["spec"], "shop", False) or b["cls"] in ("retail", "supermarket", "commercial")) else 0.0
            score = (
                d_eff
                - 0.80 * float(poi.confidence)
                - (0.20 if poi.brand_key != "local_shop" else 0.0)
                - retail_bonus
            )
            cand_matches.append((score, -float(poi.confidence), dist_any, p_idx, b, edge, poi, p_xy))

    cand_matches.sort(key=lambda m: (m[0], m[1], m[2], m[3], m[4]["idx"], m[5]))

    assigned_by_edge: dict[tuple[int, int], list[tuple[int, object, np.ndarray, float]]] = {}
    matched_blds: set[int] = set()
    bld_by_idx = {b["idx"]: b for b in blds}

    for score, _neg_c, _d_any, p_idx, b, edge, poi, p_xy in cand_matches:
        if p_idx in used_pois:
            continue
        meta = _edge_meta(b, edge)
        if meta is None:
            continue
        ek = (b["idx"], edge)
        cur = assigned_by_edge.setdefault(ek, [])
        max_fit = min(
            MAX_SHOPS_PER_EDGE,
            max(1, int(((meta["L"] - 0.30) + MULTI_SHOP_GAP_M) // (MIN_SHOP_WIDTH_M + MULTI_SHOP_GAP_M))),
        )
        if len(cur) >= max_fit:
            continue
        used_pois.add(p_idx)
        cur.append((p_idx, poi, p_xy, score))
        matched_blds.add(b["idx"])

    # Emit partitioned ShopTargets for POI-matched edges.
    for (b_idx, edge), entries in assigned_by_edge.items():
        b = bld_by_idx[b_idx]
        spec = b["spec"]
        meta = _edge_meta(b, edge)
        assert meta is not None
        L = meta["L"]
        d = meta["d"]
        out = meta["out"]
        a = meta["a"]
        mid = meta["mid"]
        z_bot, z_top = meta["z_bot"], meta["z_top"]

        if len(entries) == 1:
            _p_idx, poi, _p_xy, _sc = entries[0]
            spec_brand = brand_registry.BY_KEY.get(poi.brand_key, brand_registry.BY_KEY["local_shop"])
            label = poi.display_name
            fascia_w = min(L - 0.30, max(2.0, L * 0.72, min(4.8, L * 0.80)))
            if fascia_w < MIN_SHOP_WIDTH_M:
                continue
            sign_kind, illuminated = _choose_sign_style(
                spec_brand, label, poi.category, fascia_w, L, multi_count=1
            )
            if sign_kind == "banner" and L >= 8.0:
                fascia_w = min(L - 0.40, max(fascia_w, min(14.0, L * 0.84)))
            center = mid + out * 0.15
            targets.append(
                ShopTarget(
                    building_idx=b_idx,
                    center_xy=center,
                    d_along=d,
                    out_normal=out,
                    width_m=fascia_w,
                    height_m=z_top - z_bot,
                    z_bottom=z_bot,
                    z_top=z_top,
                    spec_brand=spec_brand,
                    label=label,
                    sign_kind=sign_kind,
                    illuminated=illuminated,
                    sub_idx=0,
                )
            )
            subtype = _resolve_interior_subtype(spec_brand, poi.category, label)
            _mutate_spec_pre_build(spec, edge, subtype)
            suppress_ids.add(id(spec))
        else:
            ordered = sorted(
                entries,
                key=lambda item: (float(np.clip(np.dot(item[2] - a, d), 0.15, L - 0.15)), item[1].poi_id),
            )
            s_vals = [float(np.clip(np.dot(item[2] - a, d), 0.15, L - 0.15)) for item in ordered]
            slots = _partition_edge_slots(s_vals, L, gap=MULTI_SHOP_GAP_M, min_w=MIN_SHOP_WIDTH_M)
            subtypes: list[int] = []
            for sub_i, ((_p_idx, poi, _p_xy, _sc), (lo_s, hi_s)) in enumerate(zip(ordered, slots)):
                slot_len = hi_s - lo_s
                fascia_w = max(MIN_SHOP_WIDTH_M, min(slot_len, max(MIN_SHOP_WIDTH_M, slot_len * 0.88)))
                c_s = 0.5 * (lo_s + hi_s)
                center = a + d * c_s + out * 0.15
                spec_brand = brand_registry.BY_KEY.get(poi.brand_key, brand_registry.BY_KEY["local_shop"])
                label = poi.display_name
                sign_kind, illuminated = _choose_sign_style(
                    spec_brand, label, poi.category, fascia_w, slot_len, multi_count=len(ordered)
                )
                targets.append(
                    ShopTarget(
                        building_idx=b_idx,
                        center_xy=center,
                        d_along=d,
                        out_normal=out,
                        width_m=fascia_w,
                        height_m=z_top - z_bot,
                        z_bottom=z_bot,
                        z_top=z_top,
                        spec_brand=spec_brand,
                        label=label,
                        sign_kind=sign_kind,
                        illuminated=illuminated,
                        sub_idx=sub_i,
                    )
                )
                subtypes.append(_resolve_interior_subtype(spec_brand, poi.category, label))
            # Prefer retail (1) if mixed ground-floor shops, else the first shop's subtype.
            chosen_sub = 1 if 1 in subtypes else (subtypes[0] if subtypes else 1)
            _mutate_spec_pre_build(spec, edge, chosen_sub)
            suppress_ids.add(id(spec))

    # 2. Procedural commercial shop fallback for buildings with `procedural_ok` and no POI match.
    for b in blds:
        if b["idx"] in matched_blds or not b["procedural_ok"]:
            continue
        spec = b["spec"]
        edge = _pick_street_edge(spec, b["ring"], b["others"], roads=main_lines, poi_xy=None, aisle_lines=aisle_lines)
        if edge is None:
            continue
        meta = _edge_meta(b, edge)
        if meta is None:
            continue
        L = meta["L"]
        d = meta["d"]
        out = meta["out"]
        mid = meta["mid"]
        lat_f = meta["lat_f"]
        z_bot, z_top = meta["z_bot"], meta["z_top"]
        fascia_w = min(L - 0.30, max(2.0, L * 0.72, min(4.8, L * 0.80)))
        if fascia_w < MIN_SHOP_WIDTH_M:
            continue

        bname = getattr(spec, "name", None)
        if bname:
            bmatch, blabel = brand_registry.match_poi(None, bname, bname, b["cls"], lat=lat_f)
            if bmatch is not None and blabel:
                spec_brand, label = bmatch, blabel
            else:
                spec_brand, label = brand_registry.fallback_brand(
                    _hash01(spec.seed, "de_brand"), lat_f, b["cls"],
                    local_seed=_hash01(spec.seed, round(float(mid[0]), 1), round(float(mid[1]), 1), "de_local_shop"),
                )
        else:
            if _hash01(spec.seed, "de_shop_on") >= COMMERCIAL_SHOP_ASSIGN_SHARE:
                continue
            spec_brand, label = brand_registry.fallback_brand(
                _hash01(spec.seed, "de_brand"), lat_f, b["cls"],
                local_seed=_hash01(spec.seed, round(float(mid[0]), 1), round(float(mid[1]), 1), "de_local_shop"),
            )

        sign_kind, illuminated = _choose_sign_style(
            spec_brand, label, b["cls"], fascia_w, L, multi_count=1
        )
        if sign_kind == "banner" and L >= 8.0:
            fascia_w = min(L - 0.40, max(fascia_w, min(14.0, L * 0.84)))

        center = mid + out * 0.15
        targets.append(
            ShopTarget(
                building_idx=b["idx"],
                center_xy=center,
                d_along=d,
                out_normal=out,
                width_m=fascia_w,
                height_m=z_top - z_bot,
                z_bottom=z_bot,
                z_top=z_top,
                spec_brand=spec_brand,
                label=label,
                sign_kind=sign_kind,
                illuminated=illuminated,
                sub_idx=0,
            )
        )
        subtype = _resolve_interior_subtype(spec_brand, b["cls"], label)
        _mutate_spec_pre_build(spec, edge, subtype)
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
