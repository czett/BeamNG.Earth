"""OpenStreetMap commercial, retail, service & fuel POIs for Germany (`DE`) street enhancement.

Reads OSM Layercake `pois.parquet` (or per-cell cached JSONs / `infrastructure`+`places`
layer tags fallback) following `osmfuel.py` / `osmtags.py` conventions, and fuses OSM
POIs with Overture `places` candidates via 18 m spatial + normalized-name/brand
deduplication. Gracefully degrades to `[]` when offline or unreachable.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata

import numpy as np

import germany
import osmtags
import rangeread

log = logging.getLogger("earthd.osmpois")

URL = "https://data.openstreetmap.us/layercake/pois.parquet"
HOST = "data.openstreetmap.us"
PATH = "osm/pois.parquet"

RETAIL_AMENITIES = frozenset({
    "restaurant",
    "cafe",
    "fast_food",
    "bakery",
    "bank",
    "pharmacy",
    "pub",
    "biergarten",
    "bar",
    "doctors",
    "dentist",
    "clinic",
    "post_office",
    "fuel",
    "car_repair",
    "car_wash",
    "ice_cream",
    "veterinary",
})

RETAIL_OFFICES = frozenset({
    "lawyer",
    "tax_advisor",
    "notary",
    "estate_agent",
    "insurance",
    "accountant",
    "architect",
    "physician",
    "therapist",
    "consulting",
})

RETAIL_TOURISM = frozenset({
    "hotel",
    "guest_house",
    "hostel",
    "motel",
})

_SKIP_TAG_VALUES = frozenset({"", "no", "none", "vacant", "false", "0"})

_OSM_TO_CATEGORY = {
    "bakery": "bakery",
    "pastry": "pastry_shop",
    "confectionery": "pastry_shop",
    "butcher": "butcher",
    "supermarket": "supermarket",
    "convenience": "convenience_store",
    "chemist": "drugstore",
    "cosmetics": "drugstore",
    "perfumery": "drugstore",
    "variety_goods": "discount_store",
    "discount": "discount_store",
    "general": "supermarket",
    "health_food": "grocery",
    "pharmacy": "pharmacy",
    "books": "bookshop",
    "florist": "florist",
    "optician": "optician",
    "hairdresser": "hair_salon",
    "hardware": "hardware_store",
    "doityourself": "hardware_store",
    "garden_centre": "garden_center",
    "furniture": "furniture",
    "electronics": "electronics",
    "department_store": "department_store",
    "kiosk": "convenience_store",
    "beverages": "grocery",
    "greengrocer": "grocery",
    "fuel": "gas_station",
    "doctors": "doctors",
    "dentist": "dentist",
    "clinic": "clinic",
    "lawyer": "lawyer",
    "tax_advisor": "tax_advisor",
    "notary": "notary",
    "estate_agent": "estate_agent",
    "insurance": "insurance",
    "post_office": "post_office",
    "bank": "bank",
    "restaurant": "restaurant",
    "cafe": "cafe",
    "fast_food": "fast_food",
    "pub": "pub",
    "biergarten": "biergarten",
    "bar": "bar",
    "ice_cream": "ice_cream",
    "car_repair": "car_repair",
    "car_wash": "car_wash",
    "hotel": "hotel",
    "guest_house": "guest_house",
    "hostel": "hotel",
    "motel": "hotel",
}

_CAT_FAMILY = {
    "gas_station": "fuel",
    "fueling_station": "fuel",
    "fuel": "fuel",
    "pharmacy": "pharmacy",
    "chemist": "pharmacy",
    "drugstore": "drugstore",
    "bakery": "bakery",
    "pastry_shop": "bakery",
    "butcher": "butcher",
    "bank": "bank",
    "financial_service": "bank",
    "post_office": "post",
    "supermarket": "grocery",
    "grocery": "grocery",
    "discount_store": "grocery",
    "convenience_store": "grocery",
    "doctors": "medical",
    "dentist": "medical",
    "clinic": "medical",
    "lawyer": "office",
    "tax_advisor": "office",
    "notary": "office",
    "estate_agent": "office",
    "insurance": "office",
    "office": "office",
    "hotel": "lodging",
    "guest_house": "lodging",
    "restaurant": "food",
    "cafe": "food",
    "fast_food": "food",
    "pub": "food",
    "biergarten": "food",
    "bar": "food",
    "ice_cream": "food",
}

_GENERIC_NAME_TOKENS = frozenset({
    "gmbh", "mbh", "ag", "kg", "ohg", "gbr", "ug", "ek", "co", "und", "and",
    "der", "die", "das", "zur", "zum", "am", "im", "in", "an", "bei",
    "filiale", "markt", "laden", "shop", "store", "tankstelle", "station",
    "service", "center", "centre", "city", "dorf",
})


def _clean_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        val = val[0] if val else ""
    s = " ".join(str(val).split()).strip()
    return "" if s.lower() == "none" else s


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


def _is_truthy_tag(val) -> bool:
    s = _clean_str(val).lower()
    return s in ("yes", "true", "1", "self_service", "automatic", "gantry", "convenience", "kiosk", "supermarket")


def _format_fuel_price(val) -> str:
    s = _clean_str(val).replace(",", ".")
    if not s:
        return ""
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", s)
    if not m:
        return ""
    try:
        num = float(m.group(1))
    except ValueError:
        return ""
    if not (0.5 <= num <= 5.0):
        return ""
    raw_num = m.group(1)
    if "." in raw_num:
        frac = raw_num.split(".", 1)[1]
        if len(frac) == 3:
            return f"{num:.3f}"
        if len(frac) == 2:
            return f"{num:.2f}9"
    return f"{num:.3f}"


def _is_24h(opening_hours: str) -> bool:
    oh = _clean_str(opening_hours).lower()
    return "24/7" in oh or "24 h" in oh or "24h" in oh


def _resolve_osm_category(tags: dict) -> str:
    amenity = _clean_str(tags.get("amenity")).lower()
    shop = _clean_str(tags.get("shop")).lower()
    craft = _clean_str(tags.get("craft")).lower()
    office = _clean_str(tags.get("office")).lower()
    tourism = _clean_str(tags.get("tourism")).lower()

    if amenity and amenity not in _SKIP_TAG_VALUES:
        return _OSM_TO_CATEGORY.get(amenity, amenity)
    if shop and shop not in _SKIP_TAG_VALUES:
        return _OSM_TO_CATEGORY.get(shop, "shop" if shop == "yes" else shop)
    if office and office not in _SKIP_TAG_VALUES:
        return _OSM_TO_CATEGORY.get(office, office)
    if craft and craft not in _SKIP_TAG_VALUES:
        return _OSM_TO_CATEGORY.get(craft, craft)
    if tourism and tourism not in _SKIP_TAG_VALUES:
        return _OSM_TO_CATEGORY.get(tourism, tourism)
    return ""


def _is_relevant_osm_tags(tags: dict) -> bool:
    amenity = _clean_str(tags.get("amenity")).lower()
    shop = _clean_str(tags.get("shop")).lower()
    craft = _clean_str(tags.get("craft")).lower()
    office = _clean_str(tags.get("office")).lower()
    tourism = _clean_str(tags.get("tourism")).lower()

    if amenity in RETAIL_AMENITIES:
        return True
    if shop and shop not in _SKIP_TAG_VALUES:
        return True
    if craft and craft not in _SKIP_TAG_VALUES:
        return True
    if office in RETAIL_OFFICES or (office and office not in _SKIP_TAG_VALUES and (_clean_str(tags.get("name")) or _clean_str(tags.get("brand")))):
        return True
    if tourism in RETAIL_TOURISM:
        return True
    return False


def _normalize_osm_row(row: dict, fallback_id: str = "") -> dict | None:
    if not isinstance(row, dict):
        return None
    tags = dict(_parse_tags(row.get("tags")))
    for k in (
        "amenity", "shop", "craft", "office", "tourism",
        "brand", "brand:wikidata", "brand_wikidata", "name",
        "opening_hours", "fuel:e10", "fuel:e5", "fuel:diesel", "fuel:lpg",
        "fuel_e10", "fuel_e5", "fuel_diesel", "fuel_lpg",
        "car_wash", "carwash", "building",
    ):
        v = row.get(k)
        if v not in (None, "") and k not in tags:
            tags[k] = v

    if not _is_relevant_osm_tags(tags) and not _clean_str(row.get("category")):
        return None

    bbox = row.get("bbox")
    lon = row.get("lon")
    lat = row.get("lat")
    if bbox is not None and len(bbox) >= 4:
        bx0, by0, bx1, by1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
        if not (math.isfinite(bx0) and math.isfinite(by0) and math.isfinite(bx1) and math.isfinite(by1)):
            return None
        if lon is None or lat is None:
            lon = 0.5 * (bx0 + bx1)
            lat = 0.5 * (by0 + by1)
        bbox_tup = (bx0, by0, bx1, by1)
    elif lon is not None and lat is not None:
        lon = float(lon)
        lat = float(lat)
        if not (math.isfinite(lon) and math.isfinite(lat)):
            return None
        bbox_tup = (lon, lat, lon, lat)
    else:
        return None

    amenity = _clean_str(tags.get("amenity")).lower()
    shop = _clean_str(tags.get("shop")).lower()
    craft = _clean_str(tags.get("craft")).lower()
    office = _clean_str(tags.get("office")).lower()
    tourism = _clean_str(tags.get("tourism")).lower()
    brand = _clean_str(tags.get("brand"))
    brand_qid = _clean_str(tags.get("brand:wikidata") or tags.get("brand_wikidata")).upper()
    name = _clean_str(tags.get("name"))
    opening_hours = _clean_str(tags.get("opening_hours"))
    category = _clean_str(row.get("category")).lower() or _resolve_osm_category(tags)
    if not category:
        return None

    fuel_e10 = _format_fuel_price(tags.get("fuel:e10") or tags.get("fuel_e10"))
    fuel_e5 = _format_fuel_price(tags.get("fuel:e5") or tags.get("fuel_e5"))
    fuel_diesel = _format_fuel_price(tags.get("fuel:diesel") or tags.get("fuel_diesel"))
    fuel_lpg = _format_fuel_price(tags.get("fuel:lpg") or tags.get("fuel_lpg"))
    car_wash = _is_truthy_tag(tags.get("car_wash") or tags.get("carwash"))
    has_shop = _is_truthy_tag(shop) or (amenity == "fuel" and shop not in ("", "no", "none"))
    raw_id = row.get("id", fallback_id)
    pid = f"osm:{raw_id}" if not str(raw_id).startswith("osm:") else str(raw_id)

    return {
        "id": raw_id,
        "poi_id": pid,
        "lon": float(lon),
        "lat": float(lat),
        "bbox": bbox_tup,
        "amenity": amenity,
        "shop": shop,
        "craft": craft,
        "office": office,
        "tourism": tourism,
        "category": category,
        "brand": brand,
        "brand_wikidata": brand_qid,
        "name": name,
        "opening_hours": opening_hours,
        "is_24h": _is_24h(opening_hours),
        "fuel_e10": fuel_e10,
        "fuel_e5": fuel_e5,
        "fuel_diesel": fuel_diesel,
        "fuel_lpg": fuel_lpg,
        "car_wash": car_wash,
        "has_shop": has_shop,
        "building": _clean_str(tags.get("building")),
    }


class OsmPois(osmtags.OsmTags):
    """Commercial, retail, service & fuel POIs per map cell from Layercake `pois.parquet`."""

    DIR = "osmpois"
    FIND_CANDIDATES = ("bbox", "amenity", "shop", "craft", "office", "tourism")
    DETAIL_CANDIDATES = (
        "id", "amenity", "shop", "craft", "office", "tourism",
        "brand", "brand:wikidata", "brand_wikidata", "name",
        "opening_hours", "fuel:e10", "fuel:e5", "fuel:diesel", "fuel:lpg",
        "car_wash", "building", "tags", "bbox",
    )

    def __init__(self, raw_dir, fetcher, url=URL):
        super().__init__(raw_dir, fetcher, url)

    def cell(self, bounds, kind="demand"):
        """Return normalized OSM retail/service/fuel POI dicts touching `bounds` `(lon0, lat0, lon1, lat1)`."""
        for attempt in (0, 1):
            etag, remote = self.version(kind)
            try:
                return self._pois(remote, bounds, kind)
            except rangeread.Changed:
                if attempt:
                    raise
                log.info("osmpois: %s changed (was %s), taking the new version", self.url, etag)
                self._forget()
        return []

    def warm(self, kind="prefetch"):
        etag, remote = self.version(kind)
        con, proto, _errors = self._reader._connect({PATH: remote}, kind)
        try:
            self._groups(con, f"'{proto}://{PATH}'", remote, kind)
        finally:
            con.close()

    def _pois(self, remote, bounds, kind):
        lon0, lat0, lon1, lat1 = bounds
        rd = self._reader
        files = {PATH: remote}
        con, proto, errors = rd._connect(files, kind)
        try:
            uri = f"'{proto}://{PATH}'"
            groups = self._groups(con, uri, remote, kind)
            cand = self._candidates(groups, bounds)
            if not cand:
                return []

            avail_cols: set[str] = set()
            for rg in cand:
                avail_cols.update(groups[rg].get("cols", {}).keys())

            find_cols = [c for c in self.FIND_CANDIDATES if c in avail_cols or c == "bbox"]
            rd._fetch(files, {PATH: [r for rg in cand for c in find_cols for r in groups[rg]["cols"].get(c, [])]}, kind)
            only = " OR ".join(
                f"file_row_number BETWEEN {groups[rg]['first']} AND {groups[rg]['first'] + groups[rg]['n'] - 1}"
                for rg in cand
            )
            box = (
                f"bbox.xmin <= {lon1!r} AND bbox.xmax >= {lon0!r} "
                f"AND bbox.ymin <= {lat1!r} AND bbox.ymax >= {lat0!r}"
            )
            tag_find = [c for c in ("amenity", "shop", "craft", "office", "tourism") if c in avail_cols]
            if not tag_find:
                return []
            sel_find = ", ".join(f'"{c}"' for c in tag_find)
            raw_hits = con.execute(
                f"SELECT file_row_number, {sel_find} FROM read_parquet({uri}, file_row_number = true) "
                f"WHERE ({only}) AND {box}"
            ).fetchall()

            hits: list[int] = []
            for rec in raw_hits:
                row_num = int(rec[0])
                tag_map = {col: rec[1 + j] for j, col in enumerate(tag_find)}
                if _is_relevant_osm_tags(tag_map):
                    hits.append(row_num)
            if not hits:
                return []

            hit_rgs = sorted({
                rg for r in hits for rg in cand
                if groups[rg]["first"] <= r < groups[rg]["first"] + groups[rg]["n"]
            })
            detail_cols = [c for c in self.DETAIL_CANDIDATES if c in avail_cols]
            if "bbox" not in detail_cols:
                detail_cols.append("bbox")
            rd._fetch(files, {PATH: [r for rg in hit_rgs for c in detail_cols for r in groups[rg]["cols"].get(c, [])]}, kind)
            try:
                con.execute("SET enable_geoparquet_conversion = false")
            except Exception:
                pass

            sel_exprs = []
            out_names = []
            for c in detail_cols:
                if c == "bbox":
                    sel_exprs.extend(["bbox.xmin", "bbox.ymin", "bbox.xmax", "bbox.ymax"])
                    out_names.extend(["_xmin", "_ymin", "_xmax", "_ymax"])
                else:
                    sel_exprs.append(f'"{c}"')
                    out_names.append(c)
            rows = con.execute(
                f"SELECT {', '.join(sel_exprs)} FROM read_parquet({uri}, file_row_number = true) "
                f"WHERE file_row_number IN ({', '.join(map(str, hits))})"
            ).fetchall()
        except Exception:
            for e in errors:
                if isinstance(e, rangeread.Changed):
                    raise e
            raise
        finally:
            con.close()

        out: list[dict] = []
        for idx_r, r in enumerate(rows):
            d = {out_names[k]: r[k] for k in range(len(out_names))}
            xmin = d.pop("_xmin", None)
            ymin = d.pop("_ymin", None)
            xmax = d.pop("_xmax", None)
            ymax = d.pop("_ymax", None)
            if xmin is None:
                continue
            d["bbox"] = (float(xmin), float(ymin), float(xmax), float(ymax))
            norm = _normalize_osm_row(d, fallback_id=f"row_{idx_r}")
            if norm is not None:
                out.append(norm)
        return out


def _extract_layer_osm_pois(feats, cell_key) -> list[dict]:
    """Extract OSM-style tagged POIs from `infrastructure` or `places` Features layers offline."""
    if feats is None or len(feats) == 0:
        return []
    cached = feats.__dict__.get("_de_osm_layer_pois")
    if cached is not None:
        return cached

    attrs = getattr(feats, "attrs", {}) or {}
    tags_arr = attrs.get("tags")
    cls_arr = attrs.get("class")
    name_arr = attrs.get("name")
    brand_arr = attrs.get("brand_name") if attrs.get("brand_name") is not None else attrs.get("brand")
    qid_arr = attrs.get("brand_wikidata")
    tax_arr = attrs.get("taxonomy")
    bcat_arr = attrs.get("basic_category")
    ids_arr = getattr(feats, "ids", None)

    has_tags = tags_arr is not None
    layer_name = getattr(feats, "layer", "")
    if not has_tags and layer_name == "places":
        # Standard Overture places rows are already parsed by classifier._extract_cell_pois.
        feats.__dict__["_de_osm_layer_pois"] = []
        return []

    part_off = np.asarray(feats.part_off, np.int64)
    ring_off = np.asarray(feats.ring_off, np.int64)
    coord_off = np.asarray(feats.coord_off, np.int64)
    lonlat = np.asarray(feats.lonlat, np.float64)

    out: list[dict] = []
    for i in range(len(feats)):
        p0 = int(part_off[i])
        if p0 >= int(part_off[i + 1]):
            continue
        r0 = int(ring_off[p0])
        if r0 >= int(ring_off[p0 + 1]):
            continue
        c0 = int(coord_off[r0])
        c1 = int(coord_off[r0 + 1])
        if c0 >= c1:
            continue
        pts = lonlat[c0:c1]
        if pts.size == 0 or not np.isfinite(pts).all():
            continue
        x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())

        raw_tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)
        if not raw_tags and cls_arr is not None:
            cls_v = _clean_str(cls_arr[i]).lower()
            if cls_v in RETAIL_AMENITIES:
                raw_tags["amenity"] = cls_v
            elif cls_v in RETAIL_TOURISM:
                raw_tags["tourism"] = cls_v
            elif cls_v in RETAIL_OFFICES:
                raw_tags["office"] = cls_v
        if name_arr is not None and name_arr[i] and "name" not in raw_tags:
            raw_tags["name"] = _clean_str(name_arr[i])
        if brand_arr is not None and brand_arr[i] and "brand" not in raw_tags:
            raw_tags["brand"] = _clean_str(brand_arr[i])
        if qid_arr is not None and qid_arr[i] and "brand:wikidata" not in raw_tags:
            raw_tags["brand:wikidata"] = _clean_str(qid_arr[i])
        if not _is_relevant_osm_tags(raw_tags):
            cat_fallback = _clean_str((tax_arr[i] if tax_arr is not None else None) or (bcat_arr[i] if bcat_arr is not None else None))
            if not cat_fallback:
                continue
        fid = str(ids_arr[i]) if ids_arr is not None else f"{cell_key}:{i}"
        norm = _normalize_osm_row({"id": fid, "bbox": (x0, y0, x1, y1), "tags": raw_tags}, fallback_id=fid)
        if norm is not None:
            out.append(norm)

    feats.__dict__["_de_osm_layer_pois"] = out
    return out


def load_tile_osm_pois(md, frame, cells, box=None, x0: float = 0.0, y0: float = 0.0,
                       allow_demand: bool = True) -> list[dict]:
    """Load cached/layer OSM POIs for `cells` cleanly, returning `[]` when offline or unavailable.

    When `allow_demand=False` (used during `gasstations.tile_sites` so fuel layout never blocks on
    remote cell fetches), uncached cells are read strictly from in-memory layers and never fetched.
    """
    if md is None or not cells:
        return []

    seen_ids: set[str] = set()
    rows_out: list[dict] = []

    def _add(norm: dict | None):
        if norm is None:
            return
        key = str(norm.get("poi_id") or norm.get("id") or "")
        if key and key in seen_ids:
            return
        if key:
            seen_ids.add(key)
        rows_out.append(norm)

    osm_pois_cached = getattr(md, "osm_pois_cached", None)
    osm_fuel_cached = getattr(md, "osm_fuel_cached", None)
    cell_fn = getattr(md, "cell", None)

    for cell_key in cells:
        got_cached = False
        if osm_pois_cached is not None:
            try:
                cached = osm_pois_cached(cell_key)
                if cached is not None:
                    got_cached = True
                    for idx_r, r in enumerate(cached):
                        _add(_normalize_osm_row(r, fallback_id=f"{cell_key}:p:{idx_r}"))
            except Exception as exc:
                log.debug("osmpois: osm_pois_cached(%s) failed: %s", cell_key, exc)

        if osm_fuel_cached is not None:
            try:
                f_rows = osm_fuel_cached(cell_key)
                if f_rows:
                    for idx_r, r in enumerate(f_rows):
                        if str(r.get("amenity") or "fuel").lower() == "charging_station":
                            continue
                        row_copy = dict(r)
                        row_copy.setdefault("amenity", "fuel")
                        _add(_normalize_osm_row(row_copy, fallback_id=f"{cell_key}:f:{idx_r}"))
            except Exception as exc:
                log.debug("osmpois: osm_fuel_cached(%s) failed: %s", cell_key, exc)

        if not got_cached and cell_fn is not None:
            try:
                layers = None
                if not allow_demand:
                    mem = getattr(md, "_mem", None)
                    if isinstance(mem, dict):
                        layers = {}
                        for lname in ("infrastructure", "places"):
                            ent = mem.get((str(cell_key), lname))
                            if ent is not None and ent[0] is not None:
                                layers[lname] = ent[0]
                    elif osm_pois_cached is None and osm_fuel_cached is None:
                        cd = cell_fn(cell_key, layers=("places", "infrastructure"), kind="demand")
                        layers = getattr(cd, "layers", {}) or {}
                else:
                    cd = cell_fn(cell_key, layers=("places", "infrastructure"), kind="demand")
                    layers = getattr(cd, "layers", {}) or {}
                if layers:
                    for lname in ("infrastructure", "places"):
                        lyr = layers.get(lname)
                        if lyr is not None:
                            for norm in _extract_layer_osm_pois(lyr, cell_key):
                                _add(norm)
            except Exception as exc:
                log.debug("osmpois: cell(%s) fallback failed: %s", cell_key, exc)

    if not rows_out or frame is None:
        return rows_out

    lons = np.ascontiguousarray([r["lon"] for r in rows_out], dtype=np.float64)
    lats = np.ascontiguousarray([r["lat"] for r in rows_out], dtype=np.float64)
    in_de = germany.contains(lons, lats)
    if not np.any(in_de):
        return []

    if box is not None and len(box) >= 4:
        bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
        e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(rows_out), dtype=np.float64))
        kept: list[dict] = []
        for i, r in enumerate(rows_out):
            if not in_de[i]:
                continue
            wx, wy = float(e[i]), float(n[i])
            if (bx0 - 48.0) <= wx <= (bx1 + 48.0) and (by0 - 48.0) <= wy <= (by1 + 48.0):
                kept.append(r)
        return kept

    return [r for i, r in enumerate(rows_out) if in_de[i]]


def _norm_name(text: str) -> str:
    s = _clean_str(text).lower()
    if not s:
        return ""
    s = (
        s.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    tokens = [t for t in re.findall(r"[a-z0-9]+", s) if t not in _GENERIC_NAME_TOKENS]
    return " ".join(tokens)


def _names_compatible(a_name: str, b_name: str, a_brand: str, b_brand: str, a_cat: str, b_cat: str) -> bool:
    if a_brand != "local_shop" and b_brand != "local_shop":
        return a_brand == b_brand
    na = _norm_name(a_name)
    nb = _norm_name(b_name)
    if na and nb:
        if na == nb or na in nb or nb in na:
            return True
        ta = {t for t in na.split() if len(t) >= 3}
        tb = {t for t in nb.split() if len(t) >= 3}
        if ta and tb:
            return bool(ta & tb)
        return False
    fa = _CAT_FAMILY.get(a_cat, a_cat)
    fb = _CAT_FAMILY.get(b_cat, b_cat)
    return bool(fa and fb and fa == fb)


def _merge_candidate_pair(a, b):
    """Merge two `RetailCandidate` records representing the same POI, preserving richer metadata."""
    from de_street_enhancer import classifier

    # Score richness: explicit metadata (fuel prices, opening_hours, brand != local_shop, confidence).
    def _richness(c) -> tuple:
        has_fuel = bool(getattr(c, "fuel_e10", "") or getattr(c, "fuel_e5", "") or getattr(c, "fuel_diesel", ""))
        has_meta = bool(getattr(c, "opening_hours", "") or getattr(c, "car_wash", False) or getattr(c, "has_shop", False))
        return (
            1 if c.brand_key != "local_shop" else 0,
            1 if has_fuel else 0,
            1 if has_meta else 0,
            float(c.confidence),
            1 if getattr(c, "source", "") == "osm" else 0,
        )

    primary, secondary = (a, b) if _richness(a) >= _richness(b) else (b, a)
    brand_key = primary.brand_key if primary.brand_key != "local_shop" else secondary.brand_key
    display_name = primary.display_name or secondary.display_name
    if primary.brand_key == "local_shop" and secondary.brand_key != "local_shop":
        display_name = secondary.display_name or primary.display_name
    category = primary.category or secondary.category

    return classifier.RetailCandidate(
        poi_id=primary.poi_id,
        lon=primary.lon,
        lat=primary.lat,
        brand_key=brand_key,
        display_name=display_name,
        category=category,
        confidence=max(float(a.confidence), float(b.confidence)),
        opening_hours=getattr(primary, "opening_hours", "") or getattr(secondary, "opening_hours", ""),
        fuel_e10=getattr(primary, "fuel_e10", "") or getattr(secondary, "fuel_e10", ""),
        fuel_e5=getattr(primary, "fuel_e5", "") or getattr(secondary, "fuel_e5", ""),
        fuel_diesel=getattr(primary, "fuel_diesel", "") or getattr(secondary, "fuel_diesel", ""),
        fuel_lpg=getattr(primary, "fuel_lpg", "") or getattr(secondary, "fuel_lpg", ""),
        car_wash=bool(getattr(primary, "car_wash", False) or getattr(secondary, "car_wash", False)),
        has_shop=bool(getattr(primary, "has_shop", False) or getattr(secondary, "has_shop", False)),
        is_24h=bool(getattr(primary, "is_24h", False) or getattr(secondary, "is_24h", False)),
        source="osm+overture" if getattr(a, "source", "") != getattr(b, "source", "") else getattr(primary, "source", "overture"),
    )


def _osm_row_to_candidate(row: dict):
    import global_brands
    from de_street_enhancer import brand_registry, classifier

    norm = _normalize_osm_row(row) if "poi_id" not in row or "category" not in row else row
    if norm is None:
        return None
    cat = norm["category"]
    brand_spec, label = brand_registry.match_poi(
        norm.get("brand_wikidata") or None,
        norm.get("brand") or None,
        norm.get("name") or None,
        cat,
        lat=norm["lat"],
        lon=norm["lon"],
    )
    # Worldwide Tier-1 global/regional chain matching when DACH registry did not match a chain.
    if brand_spec is None or getattr(brand_spec, "is_local", False):
        g_spec, g_label, _g_uv = global_brands.match_global_brand(
            norm.get("brand_wikidata") or None,
            norm.get("brand") or None,
            norm.get("name") or None,
            cat,
            lat=norm["lat"],
            lon=norm["lon"],
        )
        if g_spec is not None:
            brand_spec = g_spec
            label = g_label or g_spec.title

    if brand_spec is None or not label:
        fallback_lbl = norm.get("name") or norm.get("brand") or cat.replace("_", " ").title()
        brand_key = "local_shop"
        label = brand_registry.normalize_label(fallback_lbl)
    else:
        brand_key = brand_spec.key

    # Rich OSM POIs (explicit name + category / opening_hours / fuel tags) get high baseline confidence.
    conf = 0.90 if (norm.get("name") or norm.get("brand")) else 0.80
    if norm.get("opening_hours") or norm.get("fuel_e10") or norm.get("fuel_diesel") or norm.get("brand_wikidata"):
        conf = 0.94

    return classifier.RetailCandidate(
        poi_id=str(norm["poi_id"]),
        lon=float(norm["lon"]),
        lat=float(norm["lat"]),
        brand_key=brand_key,
        display_name=label,
        category=cat,
        confidence=conf,
        opening_hours=norm.get("opening_hours", ""),
        fuel_e10=norm.get("fuel_e10", ""),
        fuel_e5=norm.get("fuel_e5", ""),
        fuel_diesel=norm.get("fuel_diesel", ""),
        fuel_lpg=norm.get("fuel_lpg", ""),
        car_wash=bool(norm.get("car_wash", False)),
        has_shop=bool(norm.get("has_shop", False)),
        is_24h=bool(norm.get("is_24h", False)),
        source="osm",
    )


def fuse_pois(
    osm_rows: list[dict] | None,
    overture_cands: list | None,
    frame,
    x0: float = 0.0,
    y0: float = 0.0,
    dedup_m: float = 18.0,
    worldwide: bool = False,
) -> list[tuple]:
    """Fuse OSM POIs and Overture `RetailCandidate` items with `dedup_m` spatial + name/brand dedup."""
    entries: list[tuple[object, np.ndarray]] = []

    # Normalize Overture candidates (accept both `(RetailCandidate, xy)` and `RetailCandidate`).
    need_proj: list[object] = []
    for item in overture_cands or ():
        if isinstance(item, tuple) and len(item) >= 2:
            cand, xy = item[0], np.asarray(item[1], dtype=np.float64)
            entries.append((cand, xy))
        else:
            need_proj.append(item)

    if need_proj and frame is not None:
        lons = np.ascontiguousarray([c.lon for c in need_proj], dtype=np.float64)
        lats = np.ascontiguousarray([c.lat for c in need_proj], dtype=np.float64)
        e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(need_proj), dtype=np.float64))
        for i, cand in enumerate(need_proj):
            entries.append((cand, np.array([float(e[i]) - float(x0), float(n[i]) - float(y0)], dtype=np.float64)))

    # Project OSM rows to tile-local XY.
    osm_cands = [c for r in (osm_rows or ()) if (c := _osm_row_to_candidate(r)) is not None]
    if osm_cands and frame is not None:
        lons = np.ascontiguousarray([c.lon for c in osm_cands], dtype=np.float64)
        lats = np.ascontiguousarray([c.lat for c in osm_cands], dtype=np.float64)
        in_de = np.ones(len(osm_cands), dtype=bool) if worldwide else germany.contains(lons, lats)
        e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(osm_cands), dtype=np.float64))
        for i, cand in enumerate(osm_cands):
            if in_de[i]:
                entries.append((cand, np.array([float(e[i]) - float(x0), float(n[i]) - float(y0)], dtype=np.float64)))
    elif osm_cands:
        for cand in osm_cands:
            entries.append((cand, np.array([0.0, 0.0], dtype=np.float64)))

    if not entries:
        return []

    dedup2 = float(dedup_m) * float(dedup_m)
    # Deterministic order before greedy spatial+name clustering.
    entries.sort(key=lambda item: (-float(item[0].confidence), str(item[0].poi_id)))

    fused: list[tuple[object, np.ndarray]] = []
    for cand, xy in entries:
        cx, cy = float(xy[0]), float(xy[1])
        merged_idx = None
        best_d2 = dedup2 + 1.0
        for idx, (kept, kxy) in enumerate(fused):
            dx = cx - float(kxy[0])
            dy = cy - float(kxy[1])
            d2 = dx * dx + dy * dy
            if d2 > dedup2:
                continue
            if _names_compatible(
                cand.display_name,
                kept.display_name,
                cand.brand_key,
                kept.brand_key,
                cand.category,
                kept.category,
            ) and d2 < best_d2:
                best_d2 = d2
                merged_idx = idx
        if merged_idx is not None:
            kept, kxy = fused[merged_idx]
            merged = _merge_candidate_pair(kept, cand)
            best_xy = kxy if merged.poi_id == kept.poi_id else xy
            fused[merged_idx] = (merged, best_xy)
        else:
            fused.append((cand, xy))

    fused.sort(key=lambda item: (-float(item[0].confidence), str(item[0].poi_id)))
    return fused
