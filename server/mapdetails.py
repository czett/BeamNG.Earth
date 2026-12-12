"""Cache-only, bounded viewport query for vector base geometry, 3D building footprints,
local POIs, speed cameras, and German A/B highway shields for the in-game world map (EarthMap.vue).

Never triggers network downloads: only reads map cells already cached on disk (`md.has(...)`).
"""
import math
import re

import mapcells

BUILDING_MIN_Z = 15.5
VECTOR_MIN_Z = 14.0
POI_MIN_Z = 12.5
CAMERA_MIN_Z = 12.0
SHIELD_MIN_Z = 9.0

MAX_CELLS = 12
MAX_BUILDINGS = 650
MAX_BUILDING_VERTS = 28
MAX_ROADS = 1800
MAX_WATER = 450
MAX_LANDUSE = 550
MAX_POIS = 220
MAX_CAMERAS = 120
MAX_SHIELDS = 90

_DE_SHIELD_RE = re.compile(r"\b([AB])\s*([1-9]\d{0,2})\b")

_SHOP_CATS = {
    "supermarket", "grocery_store", "convenience_store", "bakery", "department_store",
    "shopping_center", "mall", "discount_store", "pharmacy", "hardware_store",
    "drugstore", "butcher", "kiosk",
}
_TRANSIT_CATS = {
    "train_station", "railway_station", "subway_station", "tram_stop",
    "light_rail_station", "public_transportation", "bus_station", "transit_station",
}
_LANDMARK_CATS = {
    "landmark", "monument", "castle", "museum", "cathedral", "church", "tower",
    "stadium", "park", "botanical_garden", "historic_site", "attraction",
    "tourist_attraction", "viewpoint", "bridge", "palace", "city_hall", "townhall",
}
_FUEL_CATS = {"gas_station", "fuel", "petrol_station", "service_station", "ev_charging_station"}

_SUPERMARKET_BRANDS = (
    "rewe", "edeka", "aldi", "lidl", "kaufland", "netto", "penny", "dm", "rossmann",
    "norma", "globus", "real", "hit", "tegut", "famila", "spar", "interspar", "coop",
    "migros", "carrefour", "tesco", "sainsbury", "asda", "walmart", "target", "costco",
)

_ROAD_ORDER = {
    "motorway": 9, "motorway_link": 8,
    "trunk": 8, "trunk_link": 7,
    "primary": 7, "primary_link": 6,
    "secondary": 6, "secondary_link": 5,
    "tertiary": 5, "tertiary_link": 4,
    "unclassified": 3, "residential": 3, "living_street": 2,
    "service": 1, "track": 1, "footway": 0, "cycleway": 0, "path": 0, "pedestrian": 0,
}


def _clamp_box(s, w, n, e):
    s = max(-85.0, min(85.0, float(s)))
    n = max(-85.0, min(85.0, float(n)))
    w = max(-180.0, min(180.0, float(w)))
    e = max(-180.0, min(180.0, float(e)))
    if s > n:
        s, n = n, s
    if w > e:
        w, e = e, w
    return s, w, n, e


def _in_box(lat, lon, s, w, n, e):
    return s <= lat <= n and w <= lon <= e


def _bbox_overlaps(coords, s, w, n, e):
    if coords is None or len(coords) == 0:
        return False
    lo0 = float(coords[:, 0].min())
    lo1 = float(coords[:, 0].max())
    la0 = float(coords[:, 1].min())
    la1 = float(coords[:, 1].max())
    return not (lo1 < w or lo0 > e or la1 < s or la0 > n)


def _downsample_ring(coords, max_pts):
    k = len(coords)
    if k <= max_pts:
        return [[round(float(coords[j, 1]), 6), round(float(coords[j, 0]), 6)] for j in range(k)]
    step = max(1, k // max_pts)
    pts = [[round(float(coords[j, 1]), 6), round(float(coords[j, 0]), 6)] for j in range(0, k, step)]
    return pts[:max_pts]


def _attr(layer, key, idx, default=None):
    attrs = getattr(layer, "attrs", None)
    if not isinstance(attrs, dict):
        return default
    col = attrs.get(key)
    if col is None or idx >= len(col):
        return default
    return col[idx]


def _building_kind(props):
    if not isinstance(props, dict):
        return ""
    cls = str(props.get("class") or props.get("subtype") or props.get("building") or "").lower()
    if cls in ("cathedral", "church", "castle", "monument", "stadium", "civic", "public", "museum", "train_station"):
        return "landmark"
    if cls in ("commercial", "retail", "office", "industrial", "warehouse", "supermarket", "hotel"):
        return "commercial"
    if cls in ("residential", "apartments", "house", "detached", "terrace"):
        return "residential"
    return ""


def _building_height(props):
    if not isinstance(props, dict):
        return 9.0
    h = props.get("height")
    if h is not None:
        try:
            hv = float(h)
            if math.isfinite(hv) and hv > 1.0:
                return min(350.0, hv)
        except (TypeError, ValueError):
            pass
    floors = props.get("num_floors") or props.get("levels") or props.get("building:levels")
    if floors is not None:
        try:
            fv = float(floors)
            if math.isfinite(fv) and fv >= 1.0:
                return min(350.0, fv * 3.4)
        except (TypeError, ValueError):
            pass
    return 9.0


def _ring_points(geom):
    """Extract exterior ring [[lat, lon], ...] from a Polygon/MultiPolygon or coordinate array."""
    if geom is None:
        return None
    if hasattr(geom, "geom_type"):
        gt = geom.geom_type
        if gt == "Polygon":
            coords = list(geom.exterior.coords)
        elif gt == "MultiPolygon" and len(geom.geoms):
            coords = list(geom.geoms[0].exterior.coords)
        else:
            return None
        return [[round(float(y), 6), round(float(x), 6)] for x, y in coords[:MAX_BUILDING_VERTS]]
    if isinstance(geom, (list, tuple)) and len(geom) >= 3:
        first = geom[0]
        if isinstance(first, (list, tuple)) and len(first) >= 2 and isinstance(first[0], (int, float)):
            return [[round(float(p[1]), 6), round(float(p[0]), 6)] for p in geom[:MAX_BUILDING_VERTS]]
    return None


def _extract_buildings(layer, s, w, n, e, out, seen):
    if layer is None or len(out) >= MAX_BUILDINGS:
        return

    # Real mapgeom.Features
    if hasattr(layer, "parts") and hasattr(layer, "lonlat"):
        n_feat = len(layer)
        ms, mw, mn, me = s - 0.002, w - 0.003, n + 0.002, e + 0.003
        for i in range(n_feat):
            if len(out) >= MAX_BUILDINGS:
                break
            parts = layer.parts(i)
            if not parts or not parts[0]:
                continue
            ring = parts[0][0]
            if len(ring) < 3 or not _bbox_overlaps(ring, ms, mw, mn, me):
                continue
            lat0, lon0 = float(ring[0, 1]), float(ring[0, 0])
            dk = (round(lat0, 5), round(lon0, 5), len(ring))
            if dk in seen:
                continue
            seen.add(dk)
            pts = _downsample_ring(ring, MAX_BUILDING_VERTS)
            if len(pts) < 3:
                continue
            h = _building_height({
                "height": _attr(layer, "height", i),
                "num_floors": _attr(layer, "num_floors", i) or _attr(layer, "levels", i),
            })
            kind = _building_kind({
                "class": _attr(layer, "class", i),
                "subtype": _attr(layer, "subtype", i),
            })
            out.append({"pts": pts, "h": round(h, 1), "kind": kind})
        return

    # Synthetic table fixture style (.xs / .ys / .offsets)
    if hasattr(layer, "xs") and hasattr(layer, "ys") and hasattr(layer, "offsets"):
        xs, ys, offs = layer.xs, layer.ys, layer.offsets
        heights = getattr(layer, "height", None) or getattr(layer, "heights", None)
        floors = getattr(layer, "num_floors", None)
        classes = getattr(layer, "cls", None) or getattr(layer, "subtype", None)
        count = max(0, len(offs) - 1)
        for i in range(count):
            if len(out) >= MAX_BUILDINGS:
                break
            a, b = int(offs[i]), int(offs[i + 1])
            if b - a < 3:
                continue
            lon0, lat0 = float(xs[a]), float(ys[a])
            if not _in_box(lat0, lon0, s - 0.002, w - 0.003, n + 0.002, e + 0.003):
                continue
            dk = (round(lat0, 5), round(lon0, 5), b - a)
            if dk in seen:
                continue
            seen.add(dk)
            step = max(1, (b - a) // MAX_BUILDING_VERTS)
            pts = []
            for j in range(a, b, step):
                pts.append([round(float(ys[j]), 6), round(float(xs[j]), 6)])
                if len(pts) >= MAX_BUILDING_VERTS:
                    break
            if len(pts) < 3:
                continue
            h = 9.0
            if heights is not None and i < len(heights):
                try:
                    hv = float(heights[i])
                    if math.isfinite(hv) and hv > 1.0:
                        h = min(350.0, hv)
                except (TypeError, ValueError):
                    pass
            elif floors is not None and i < len(floors):
                try:
                    fv = float(floors[i])
                    if math.isfinite(fv) and fv >= 1.0:
                        h = min(350.0, fv * 3.4)
                except (TypeError, ValueError):
                    pass
            kind = ""
            if classes is not None and i < len(classes):
                kind = _building_kind({"class": classes[i]})
            out.append({"pts": pts, "h": round(h, 1), "kind": kind})
        return

    try:
        it = iter(layer)
    except TypeError:
        return
    for feat in it:
        if len(out) >= MAX_BUILDINGS:
            break
        if isinstance(feat, dict):
            props = feat.get("properties") or feat
            pts = feat.get("pts") or _ring_points(feat.get("geometry"))
            if not pts or len(pts) < 3:
                continue
            lat0, lon0 = pts[0][0], pts[0][1]
            if not _in_box(lat0, lon0, s - 0.002, w - 0.003, n + 0.002, e + 0.003):
                continue
            out.append({
                "pts": pts[:MAX_BUILDING_VERTS],
                "h": round(_building_height(props), 1),
                "kind": _building_kind(props),
            })


def _classify_poi(cat, name, brand):
    c = str(cat or "").lower().replace("-", "_").replace(" ", "_")
    nm = str(name or "").lower()
    br = str(brand or "").lower()
    if c in _FUEL_CATS:
        return "ev" if "ev" in c or "charg" in c else "fuel"
    if c in _TRANSIT_CATS or "bahnhof" in nm or "station" in nm and ("train" in c or "rail" in c or "s-bahn" in nm or "u-bahn" in nm):
        return "transit"
    if c in _SHOP_CATS or any(b in br or b in nm for b in _SUPERMARKET_BRANDS):
        return "shop"
    if c in _LANDMARK_CATS:
        return "landmark"
    return ""


def _extract_pois_from_places(places, s, w, n, e, out, seen):
    if places is None or len(out) >= MAX_POIS:
        return

    # Real mapgeom.Features
    if hasattr(places, "parts") and hasattr(places, "lonlat"):
        for i in range(len(places)):
            if len(out) >= MAX_POIS:
                break
            parts = places.parts(i)
            if not parts or not parts[0] or len(parts[0][0]) == 0:
                continue
            pt = parts[0][0][0]
            lon, lat = float(pt[0]), float(pt[1])
            if not _in_box(lat, lon, s, w, n, e):
                continue
            name = str(_attr(places, "name", i) or _attr(places, "names", i) or "")
            brand = str(_attr(places, "brand", i) or _attr(places, "brands", i) or "")
            cat = str(_attr(places, "category", i) or _attr(places, "categories", i) or _attr(places, "class", i) or "")
            kind = _classify_poi(cat, name, brand)
            if not kind or (not name and not brand):
                continue
            dk = (kind, round(lat, 4), round(lon, 4))
            if dk in seen:
                continue
            seen.add(dk)
            out.append({
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "name": name or brand,
                "brand": brand,
                "kind": kind,
                "category": cat,
            })
        return

    if hasattr(places, "xs") and hasattr(places, "ys"):
        xs, ys = places.xs, places.ys
        offs = getattr(places, "offsets", None)
        names = getattr(places, "name", None) or getattr(places, "names", None)
        brands = getattr(places, "brand", None) or getattr(places, "brands", None)
        cats = getattr(places, "category", None) or getattr(places, "categories", None) or getattr(places, "cls", None)
        count = (len(offs) - 1) if offs is not None else len(xs)
        for i in range(count):
            if len(out) >= MAX_POIS:
                break
            idx = int(offs[i]) if offs is not None else i
            if idx >= len(xs):
                continue
            lon, lat = float(xs[idx]), float(ys[idx])
            if not _in_box(lat, lon, s, w, n, e):
                continue
            name = str(names[i]) if names is not None and i < len(names) and names[i] else ""
            brand = str(brands[i]) if brands is not None and i < len(brands) and brands[i] else ""
            cat = str(cats[i]) if cats is not None and i < len(cats) and cats[i] else ""
            kind = _classify_poi(cat, name, brand)
            if not kind or (not name and not brand):
                continue
            dk = (kind, round(lat, 4), round(lon, 4))
            if dk in seen:
                continue
            seen.add(dk)
            out.append({
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "name": name or brand,
                "brand": brand,
                "kind": kind,
                "category": cat,
            })
        return
    try:
        it = iter(places)
    except TypeError:
        return
    for row in it:
        if len(out) >= MAX_POIS:
            break
        if not isinstance(row, dict):
            continue
        lat, lon = row.get("lat"), row.get("lon")
        if lat is None or lon is None:
            continue
        lat, lon = float(lat), float(lon)
        if not _in_box(lat, lon, s, w, n, e):
            continue
        name = str(row.get("name") or "")
        brand = str(row.get("brand") or "")
        cat = str(row.get("category") or row.get("kind") or "")
        kind = _classify_poi(cat, name, brand)
        if not kind:
            continue
        dk = (kind, round(lat, 4), round(lon, 4))
        if dk in seen:
            continue
        seen.add(dk)
        out.append({
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "name": name or brand,
            "brand": brand,
            "kind": kind,
            "category": cat,
        })


def _extract_de_shields(roads, s, w, n, e, out, seen):
    if roads is None or len(out) >= MAX_SHIELDS:
        return

    # Real mapgeom.Features
    if hasattr(roads, "parts") and hasattr(roads, "lonlat"):
        for i in range(len(roads)):
            if len(out) >= MAX_SHIELDS:
                break
            raw = _attr(roads, "ref", i) or _attr(roads, "osm_ref", i) or _attr(roads, "road_ref", i)
            if not raw:
                continue
            m = _DE_SHIELD_RE.search(str(raw))
            if not m:
                continue
            parts = roads.parts(i)
            if not parts or not parts[0] or len(parts[0][0]) == 0:
                continue
            ring = parts[0][0]
            mid = len(ring) // 2
            lon, lat = float(ring[mid, 0]), float(ring[mid, 1])
            if not _in_box(lat, lon, s, w, n, e):
                continue
            kind, num = m.group(1), m.group(2)
            dk = (kind, num, round(lat, 2), round(lon, 2))
            if dk in seen:
                continue
            seen.add(dk)
            out.append({"kind": kind, "num": num, "label": f"{kind}{num}", "lat": round(lat, 5), "lon": round(lon, 5)})
        return

    if not (hasattr(roads, "xs") and hasattr(roads, "ys") and hasattr(roads, "offsets")):
        return
    xs, ys, offs = roads.xs, roads.ys, roads.offsets
    refs = getattr(roads, "ref", None) or getattr(roads, "refs", None) or getattr(roads, "road_ref", None)
    if refs is None:
        return
    count = min(len(refs), max(0, len(offs) - 1))
    for i in range(count):
        if len(out) >= MAX_SHIELDS:
            break
        raw = refs[i]
        if not raw:
            continue
        m = _DE_SHIELD_RE.search(str(raw))
        if not m:
            continue
        kind, num = m.group(1), m.group(2)
        a, b = int(offs[i]), int(offs[i + 1])
        if b <= a:
            continue
        mid = (a + b) // 2
        lon, lat = float(xs[mid]), float(ys[mid])
        if not _in_box(lat, lon, s, w, n, e):
            continue
        dk = (kind, num, round(lat, 2), round(lon, 2))
        if dk in seen:
            continue
        seen.add(dk)
        out.append({"kind": kind, "num": num, "label": f"{kind}{num}", "lat": round(lat, 5), "lon": round(lon, 5)})


def _extract_vector_roads(layer, s, w, n, e, out, seen):
    if layer is None or len(out) >= MAX_ROADS:
        return
    if not (hasattr(layer, "parts") and hasattr(layer, "lonlat")):
        return
    ms, mw, mn, me = s - 0.004, w - 0.006, n + 0.004, e + 0.006
    for i in range(len(layer)):
        if len(out) >= MAX_ROADS:
            break
        sub = str(_attr(layer, "subtype", i) or "").lower()
        if sub not in ("road", "rail", ""):
            continue
        cls = str(_attr(layer, "class", i) or "").lower()
        if sub == "rail" and cls in ("proposed", "construction", "razed", "dismantled", "abandoned", "disused"):
            continue
        parts = layer.parts(i)
        if not parts:
            continue
        name = str(_attr(layer, "road_name", i) or _attr(layer, "name", i) or "")
        for part in parts:
            for ring in part:
                if len(ring) < 2 or not _bbox_overlaps(ring, ms, mw, mn, me):
                    continue
                dk = (sub or "road", cls, round(float(ring[0, 1]), 5), round(float(ring[0, 0]), 5), len(ring))
                if dk in seen:
                    continue
                seen.add(dk)
                pts = _downsample_ring(ring, 48)
                if len(pts) < 2:
                    continue
                out.append({
                    "pts": pts,
                    "sub": sub or "road",
                    "cls": cls or "unclassified",
                    "name": name[:48] if name else "",
                    "rank": _ROAD_ORDER.get(cls, 1),
                })
                if len(out) >= MAX_ROADS:
                    break


def _extract_vector_polys(layer, s, w, n, e, out, seen, limit, max_verts=36):
    if layer is None or len(out) >= limit:
        return
    if not (hasattr(layer, "parts") and hasattr(layer, "lonlat")):
        return
    ms, mw, mn, me = s - 0.006, w - 0.008, n + 0.006, e + 0.008
    for i in range(len(layer)):
        if len(out) >= limit:
            break
        parts = layer.parts(i)
        if not parts or not parts[0]:
            continue
        ring = parts[0][0]
        kind = int(layer.kind[i]) if hasattr(layer, "kind") and i < len(layer.kind) else 3
        if (kind == 3 and len(ring) < 3) or (kind == 2 and len(ring) < 2):
            continue
        if not _bbox_overlaps(ring, ms, mw, mn, me):
            continue
        cls = str(_attr(layer, "class", i) or _attr(layer, "subtype", i) or "").lower()
        dk = (kind, cls, round(float(ring[0, 1]), 5), round(float(ring[0, 0]), 5), len(ring))
        if dk in seen:
            continue
        seen.add(dk)
        pts = _downsample_ring(ring, max_verts)
        if len(pts) < (3 if kind == 3 else 2):
            continue
        out.append({"pts": pts, "cls": cls, "line": kind == 2})


def query(md, msg):
    """Query cached map cells for vector layers, 3D building footprints, local POIs, cameras, and DE A/B shields."""
    vector_mode = bool(msg.get("vector", False))
    empty = {"buildings": [], "pois": [], "cameras": [], "shields": []}
    if vector_mode:
        empty.update({"roads": [], "water": [], "landuse": []})
    if md is None:
        return empty
    s, w, n, e = _clamp_box(msg.get("s", 0), msg.get("w", 0), msg.get("n", 0), msg.get("e", 0))
    z = float(msg.get("z") or 0)
    bld_min_z = VECTOR_MIN_Z if vector_mode else BUILDING_MIN_Z
    want_buildings = bool(msg.get("buildings", True)) and z >= bld_min_z
    want_vector = vector_mode and z >= VECTOR_MIN_Z
    want_pois = bool(msg.get("pois", True)) and z >= POI_MIN_Z
    want_cameras = bool(msg.get("cameras", True)) and z >= CAMERA_MIN_Z
    want_shields = bool(msg.get("shields", True)) and z >= SHIELD_MIN_Z

    buildings, pois, cameras, shields = [], [], [], []
    roads_out, water_out, landuse_out = [], [], []
    if not (want_buildings or want_vector or want_pois or want_cameras or want_shields):
        return empty

    keys = mapcells.cells_for_bbox(s, w, n, e)
    clat, clon = (s + n) * 0.5, (w + e) * 0.5
    keys = sorted(keys, key=lambda k: (
        ((k.bounds()[1] + k.bounds()[3]) * 0.5 - clat) ** 2 +
        ((k.bounds()[0] + k.bounds()[2]) * 0.5 - clon) ** 2
    ))[:MAX_CELLS]

    bld_seen = set()
    poi_seen = set()
    cam_seen = set()
    shield_seen = set()
    road_seen = set()
    water_seen = set()
    land_seen = set()

    for key in keys:
        if want_buildings and len(buildings) < MAX_BUILDINGS and hasattr(md, "has") and md.has(key, "buildings"):
            try:
                cell = md.cell(key, layers=("buildings",), kind="demand")
                _extract_buildings(cell.layers.get("buildings"), s, w, n, e, buildings, bld_seen)
            except Exception:
                pass
        if (want_shields or want_vector) and hasattr(md, "has") and md.has(key, "roads"):
            try:
                cell = md.cell(key, layers=("roads",), kind="demand")
                rlayer = cell.layers.get("roads")
                if want_shields and len(shields) < MAX_SHIELDS:
                    _extract_de_shields(rlayer, s, w, n, e, shields, shield_seen)
                if want_vector and len(roads_out) < MAX_ROADS:
                    _extract_vector_roads(rlayer, s, w, n, e, roads_out, road_seen)
            except Exception:
                pass
        if want_vector and len(water_out) < MAX_WATER and hasattr(md, "has") and md.has(key, "water"):
            try:
                cell = md.cell(key, layers=("water",), kind="demand")
                _extract_vector_polys(cell.layers.get("water"), s, w, n, e, water_out, water_seen, MAX_WATER)
            except Exception:
                pass
        if want_vector and len(landuse_out) < MAX_LANDUSE and hasattr(md, "has") and md.has(key, "land_use"):
            try:
                cell = md.cell(key, layers=("land_use",), kind="demand")
                _extract_vector_polys(cell.layers.get("land_use"), s, w, n, e, landuse_out, land_seen, MAX_LANDUSE)
            except Exception:
                pass
        if want_pois and len(pois) < MAX_POIS and hasattr(md, "has") and md.has(key, "places"):
            try:
                cell = md.cell(key, layers=("places",), kind="demand")
                _extract_pois_from_places(cell.layers.get("places"), s, w, n, e, pois, poi_seen)
            except Exception:
                pass
        if want_cameras and len(cameras) < MAX_CAMERAS and hasattr(md, "osm_fuel_cached"):
            try:
                rows = md.osm_fuel_cached(key) or []
                for row in rows:
                    if len(cameras) >= MAX_CAMERAS:
                        break
                    if not isinstance(row, dict):
                        continue
                    tags = row.get("tags") or row
                    hw = str(tags.get("highway") or "").lower()
                    enf = str(tags.get("enforcement") or "").lower()
                    if hw != "speed_camera" and enf != "maxspeed":
                        continue
                    lat, lon = row.get("lat"), row.get("lon")
                    if lat is None or lon is None:
                        continue
                    lat, lon = float(lat), float(lon)
                    if not _in_box(lat, lon, s, w, n, e):
                        continue
                    dk = (round(lat, 4), round(lon, 4))
                    if dk in cam_seen:
                        continue
                    cam_seen.add(dk)
                    cameras.append({
                        "lat": round(lat, 6),
                        "lon": round(lon, 6),
                        "name": str(tags.get("name") or "Speed Camera"),
                        "maxspeed": str(tags.get("maxspeed") or ""),
                        "kind": "camera",
                    })
            except Exception:
                pass

    res = {"buildings": buildings, "pois": pois, "cameras": cameras, "shields": shields}
    if vector_mode:
        roads_out.sort(key=lambda r: r.get("rank", 1))
        res.update({"roads": roads_out, "water": water_out, "landuse": landuse_out})
    return res
