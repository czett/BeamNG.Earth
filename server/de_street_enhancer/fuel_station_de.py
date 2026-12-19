"""Unified German fuel station fusion, 16+ brand palettes, canopy fascia collars & LED soffits.

Shares a single merged OSM (`osmfuel` / `osmpois` / `infrastructure`) + Overture
fuel station list between `gasstations.py` (pumps/refuel zones, suppressing duplicate
`ITA_SIGN` in DE) and `furniture_de.py` (authentic `Preistafel` pylons + 4-sided
branded canopy fascia collars + recessed under-canopy LED soffit panels).
"""

from __future__ import annotations

from dataclasses import dataclass
import functools
import hashlib
import json
import math
import re

import numpy as np
from PIL import Image, ImageDraw

import dmath
import germany
import mapgeom
import osmpois
import roads as roadsmod

from . import texture_atlas


# 16+ authentic German fuel station brands:
# key -> (header_bg_rgb, header_fg_rgb, accent_rgb, display_label)
FUEL_BRAND_PALETTES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], str]] = {
    "aral": ((0, 72, 154), (255, 255, 255), (255, 255, 255), "ARAL"),
    "shell": ((251, 206, 7), (218, 22, 28), (218, 22, 28), "SHELL"),
    "esso": ((12, 54, 128), (255, 255, 255), (224, 24, 34), "ESSO"),
    "jet": ((252, 208, 10), (16, 48, 124), (16, 48, 124), "JET"),
    "totalenergies": ((228, 30, 36), (255, 255, 255), (0, 114, 188), "TOTAL"),
    "avia": ((212, 22, 32), (255, 255, 255), (255, 255, 255), "AVIA"),
    "bft": ((18, 86, 152), (255, 255, 255), (242, 198, 28), "bft"),
    "star": ((228, 28, 36), (255, 255, 255), (255, 255, 255), "STAR"),
    "orlen": ((214, 20, 30), (255, 255, 255), (240, 240, 240), "ORLEN"),
    "hem": ((20, 98, 52), (255, 255, 255), (246, 202, 22), "HEM"),
    "agip": ((250, 208, 18), (18, 22, 26), (216, 28, 28), "Agip"),
    "oil": ((232, 92, 14), (255, 255, 255), (28, 42, 68), "OIL!"),
    "q1": ((16, 62, 126), (255, 255, 255), (234, 168, 22), "Q1"),
    "omv": ((0, 88, 154), (255, 255, 255), (120, 194, 64), "OMV"),
    "classic": ((168, 24, 32), (255, 255, 255), (234, 196, 48), "CLASSIC"),
    "westfalen": ((18, 68, 134), (255, 255, 255), (228, 44, 38), "Westfalen"),
    "raiffeisen": ((14, 108, 56), (255, 255, 255), (244, 202, 24), "Raiffeisen"),
    "raiffeisen_tank": ((14, 108, 56), (255, 255, 255), (244, 202, 24), "Raiffeisen"),
    "hoyer": ((18, 62, 120), (255, 255, 255), (232, 122, 22), "Hoyer"),
    "fuel_generic": ((24, 62, 118), (255, 255, 255), (236, 240, 244), "TANKSTELLE"),
}

_FUEL_WIKIDATA_MAP = {
    "Q565734": ("aral", "ARAL"),
    "Q110716465": ("shell", "SHELL"),
    "Q154950": ("shell", "SHELL"),
    "Q867662": ("esso", "ESSO"),
    "Q568940": ("jet", "JET"),
    "Q1688547": ("jet", "JET"),
    "Q154037": ("totalenergies", "TOTAL"),
    "Q300147": ("avia", "AVIA"),
    "Q1009104": ("bft", "bft"),
    "Q565594": ("agip", "Agip"),
    "Q377915": ("agip", "Agip"),
    "Q2007561": ("oil", "OIL!"),
    "Q2121146": ("q1", "Q1"),
    "Q168238": ("omv", "OMV"),
    "Q971449": ("orlen", "ORLEN"),
}

_FUEL_TOKEN_RULES: tuple[tuple[str, str, str], ...] = (
    ("totalenergies", "totalenergies", "TOTAL"),
    ("total energ", "totalenergies", "TOTAL"),
    ("total", "totalenergies", "TOTAL"),
    ("westfalen", "westfalen", "Westfalen"),
    ("raiffeisen", "raiffeisen", "Raiffeisen"),
    ("aral", "aral", "ARAL"),
    ("shell", "shell", "SHELL"),
    ("esso", "esso", "ESSO"),
    ("avia", "avia", "AVIA"),
    ("orlen", "orlen", "ORLEN"),
    ("classic", "classic", "CLASSIC"),
    ("hoyer", "hoyer", "Hoyer"),
    ("agip", "agip", "Agip"),
    ("eni", "agip", "Agip"),
    ("oil!", "oil", "OIL!"),
    ("oil", "oil", "OIL!"),
    ("jet", "jet", "JET"),
    ("bft", "bft", "bft"),
    ("star", "star", "STAR"),
    ("hem", "hem", "HEM"),
    ("omv", "omv", "OMV"),
    ("q1", "q1", "Q1"),
)

_TOKEN_RE_CACHE: dict[str, re.Pattern] = {}
CANOPY_SOFFIT_KEY = "swatch|de_canopy_soffit"


@dataclass(frozen=True)
class FuelStationDE:
    """Unified German fuel station record shared by `gasstations.py` and `furniture_de.py`."""

    station_id: str
    x: float          # frame ENU metres
    y: float          # frame ENU metres
    lon: float
    lat: float
    name: str
    brand: str
    brand_key: str
    brand_label: str
    e10: str
    e5: str
    diesel: str
    is_24h: bool = False
    has_shop: bool = False
    car_wash: bool = False
    confirmed: bool = True
    trusted: bool = True
    osm: bool = False
    pins: tuple = ()


@dataclass(frozen=True)
class CanopyCollarItem:
    """4-sided branded canopy fascia collar + under-canopy LED soffits."""

    center_xy: np.ndarray     # frame ENU (2,)
    z_eave: float
    axis_u: np.ndarray        # unit vector along canopy length (2,)
    hx: float
    hy: float
    collar_h: float
    brand_key: str
    brand_label: str


def _hash01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def match_fuel_brand(name_str: str = "", brand_str: str = "", wikidata: str = "") -> tuple[str, str]:
    """Match a fuel station onto one of the 16+ supported German fuel brands."""
    qid = str(wikidata or "").strip().upper()
    if qid in _FUEL_WIKIDATA_MAP:
        return _FUEL_WIKIDATA_MAP[qid]
    joined = f"{brand_str or ''} {name_str or ''}".strip().lower()
    if not joined:
        return ("fuel_generic", "TANKSTELLE")
    for token, key, label in _FUEL_TOKEN_RULES:
        if len(token) <= 4:
            pat = _TOKEN_RE_CACHE.get(token)
            if pat is None:
                pat = re.compile(rf"(?<!\w){re.escape(token)}(?!\w)", re.UNICODE)
                _TOKEN_RE_CACHE[token] = pat
            if pat.search(joined):
                return (key, label)
        elif token in joined:
            return (key, label)
    return ("fuel_generic", "TANKSTELLE")


def default_fuel_prices(seed_parts: tuple, lat: float = 50.0, lon: float = 10.0) -> tuple[str, str, str]:
    """Deterministic German regional fallback prices (`E10`, `E5`, `Diesel`)."""
    # Subtle north/south regional spread + deterministic per-station variation.
    reg_off = -2 if lat >= 52.0 else (2 if lat <= 48.8 else 0)
    step = int(_hash01(*seed_parts, "fuel_e10") * 12)
    e10_c = 171 + step + reg_off
    e5_c = e10_c + 6
    diesel_c = e10_c - 8
    return f"{e10_c / 100.0:.2f}9", f"{e5_c / 100.0:.2f}9", f"{diesel_c / 100.0:.2f}9"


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


def _merge_station_records(a: dict, b: dict) -> dict:
    """Merge two raw station dicts within dedup distance, preserving richer OSM & brand metadata."""
    a_brand, a_lbl = match_fuel_brand(a.get("name", ""), a.get("brand", ""), a.get("wikidata", ""))
    b_brand, b_lbl = match_fuel_brand(b.get("name", ""), b.get("brand", ""), b.get("wikidata", ""))

    # Prefer non-generic brand, then OSM metadata richness.
    if a_brand != "fuel_generic" and b_brand == "fuel_generic":
        primary, secondary = a, b
    elif b_brand != "fuel_generic" and a_brand == "fuel_generic":
        primary, secondary = b, a
    elif bool(a.get("osm")) and not bool(b.get("osm")):
        primary, secondary = a, b
    else:
        primary, secondary = a, b

    b_key, b_label = match_fuel_brand(
        primary.get("name") or secondary.get("name") or "",
        primary.get("brand") or secondary.get("brand") or "",
        primary.get("wikidata") or secondary.get("wikidata") or "",
    )
    pins = tuple(dict.fromkeys(tuple(primary.get("pins", ())) + tuple(secondary.get("pins", ()))))
    return {
        "id": primary.get("id") or secondary.get("id"),
        "x": float(primary["x"]),
        "y": float(primary["y"]),
        "lon": float(primary["lon"]),
        "lat": float(primary["lat"]),
        "name": primary.get("name") or secondary.get("name") or b_label,
        "brand": primary.get("brand") or secondary.get("brand") or (b_label if b_key != "fuel_generic" else ""),
        "wikidata": primary.get("wikidata") or secondary.get("wikidata") or "",
        "brand_key": b_key,
        "brand_label": b_label,
        "e10": primary.get("e10") or secondary.get("e10") or "",
        "e5": primary.get("e5") or secondary.get("e5") or "",
        "diesel": primary.get("diesel") or secondary.get("diesel") or "",
        "is_24h": bool(primary.get("is_24h") or secondary.get("is_24h")),
        "has_shop": bool(primary.get("has_shop") or secondary.get("has_shop")),
        "car_wash": bool(primary.get("car_wash") or secondary.get("car_wash")),
        "confirmed": bool(primary.get("confirmed", True) or secondary.get("confirmed", True)),
        "trusted": bool(primary.get("trusted", True) or secondary.get("trusted", True)),
        "osm": bool(primary.get("osm") or secondary.get("osm")),
        "pins": pins,
    }


def collect_de_fuel_stations(
    md,
    frame,
    box: tuple[float, float, float, float] | None = None,
    bbox_cells: list | None = None,
    reach_m: float = 60.0,
) -> list[FuelStationDE]:
    """Collect and unify OSM (`osmfuel` / `osmpois` / `infrastructure`) + Overture fuel stations in Germany."""
    if md is None or frame is None:
        return []

    if bbox_cells is None:
        if box is not None and len(box) >= 4:
            cx = 0.5 * (float(box[0]) + float(box[2]))
            cy = 0.5 * (float(box[1]) + float(box[3]))
            half = 0.5 * max(float(box[2]) - float(box[0]), float(box[3]) - float(box[1])) + reach_m
            lat0, lon0, _ = frame.enu_to_geodetic(cx, cy, 0.0)
            dlat = half / 111320.0
            dlon = half / (111320.0 * max(0.2, math.cos(math.radians(float(lat0)))))
            import mapcells
            bbox_cells = list(mapcells.cells_for_bbox(float(lat0) - dlat, float(lon0) - dlon, float(lat0) + dlat, float(lon0) + dlon))
        else:
            return []

    raw_records: list[dict] = []

    # 1. Cached `osmfuel` / `osmpois` OSM POIs (preserving fuel:e10/e5/diesel, 24/7, car_wash, shop).
    # Never block on uncached remote cell fetches inside gasstations.tile_sites.
    try:
        osm_rows = osmpois.load_tile_osm_pois(md, frame, bbox_cells, box=box, allow_demand=False)
    except Exception:
        osm_rows = []
    if osm_rows:
        fuel_osm = [
            r for r in osm_rows
            if r.get("amenity") == "fuel" or r.get("category") in ("gas_station", "fueling_station", "fuel")
        ]
        if fuel_osm:
            lons = np.ascontiguousarray([r["lon"] for r in fuel_osm], dtype=np.float64)
            lats = np.ascontiguousarray([r["lat"] for r in fuel_osm], dtype=np.float64)
            e, n, _ = frame.geodetic_to_enu(lats, lons, np.zeros(len(fuel_osm), dtype=np.float64))
            for i, r in enumerate(fuel_osm):
                raw_records.append({
                    "id": f"osm{r['id']}" if str(r.get("id", "")).isdigit() else str(r.get("poi_id") or r.get("id")),
                    "x": float(e[i]),
                    "y": float(n[i]),
                    "lon": float(r["lon"]),
                    "lat": float(r["lat"]),
                    "name": r.get("name") or r.get("brand") or "",
                    "brand": r.get("brand") or "",
                    "wikidata": r.get("brand_wikidata") or "",
                    "e10": r.get("fuel_e10") or "",
                    "e5": r.get("fuel_e5") or "",
                    "diesel": r.get("fuel_diesel") or "",
                    "is_24h": bool(r.get("is_24h")),
                    "has_shop": bool(r.get("has_shop")),
                    "car_wash": bool(r.get("car_wash")),
                    "confirmed": True,
                    "trusted": True,
                    "osm": True,
                    "pins": (str(r.get("poi_id") or r.get("id")),),
                })

    # 2. Infrastructure layer `amenity=fuel` / `class=fuel` (works offline on minimal test layers too).
    # When backed by a real MapData (`_mem` dict present), read only already-in-memory layers so fuel
    # layout never stalls the worker pool on synchronous remote fetches.
    md_mem = getattr(md, "_mem", None)
    seen_infra: set[str] = set()
    for cell_key in bbox_cells:
        try:
            if isinstance(md_mem, dict):
                ent = md_mem.get((str(cell_key), "infrastructure"))
                feats = ent[0] if ent is not None else None
            else:
                cd = md.cell(cell_key, layers=("infrastructure",), kind="demand")
                feats = (getattr(cd, "layers", {}) or {}).get("infrastructure")
        except Exception:
            continue
        if feats is None or len(feats) == 0:
            continue
        cls_arr = feats.attrs.get("class")
        name_arr = feats.attrs.get("name")
        tags_arr = feats.attrs.get("tags")
        ids_arr = getattr(feats, "ids", None)
        for i in range(len(feats)):
            cls_v = str(cls_arr[i] or "").lower() if cls_arr is not None else ""
            tags = _parse_tags(tags_arr[i] if tags_arr is not None else None)
            am = str(tags.get("amenity", "")).lower()
            if cls_v != "fuel" and am != "fuel":
                continue
            fid = str(ids_arr[i]) if ids_arr is not None else f"{cell_key}:{i}"
            if fid in seen_infra:
                continue
            seen_infra.add(fid)
            parts = feats.parts(i)
            if not parts or not parts[0] or len(parts[0][0]) < 1:
                continue
            pts = np.asarray(parts[0][0], dtype=np.float64)
            e_arr, n_arr = mapgeom.enu_xy(feats, frame, pts)
            if len(e_arr) == 0:
                continue
            wx, wy = float(np.mean(e_arr)), float(np.mean(n_arr))
            la, lo, _ = frame.enu_to_geodetic(wx, wy, 0.0)
            nm = str(name_arr[i]) if (name_arr is not None and name_arr[i]) else str(tags.get("name") or tags.get("brand") or "")
            br = str(tags.get("brand") or "")
            oh = str(tags.get("opening_hours") or "")
            raw_records.append({
                "id": fid,
                "x": wx,
                "y": wy,
                "lon": float(lo),
                "lat": float(la),
                "name": nm,
                "brand": br,
                "wikidata": str(tags.get("brand:wikidata") or tags.get("brand_wikidata") or "").upper(),
                "e10": osmpois._format_fuel_price(tags.get("fuel:e10")),
                "e5": osmpois._format_fuel_price(tags.get("fuel:e5")),
                "diesel": osmpois._format_fuel_price(tags.get("fuel:diesel")),
                "is_24h": osmpois._is_24h(oh),
                "has_shop": osmpois._is_truthy_tag(tags.get("shop")),
                "car_wash": osmpois._is_truthy_tag(tags.get("car_wash") or tags.get("carwash")),
                "confirmed": True,
                "trusted": True,
                "osm": True,
                "pins": (fid,),
            })

    # 3. Overture `places` fuel stations via `gasstations.pins` + `gasstations.merge`.
    try:
        import gasstations
        import mapdata

        place_layers = []
        for cell_key in bbox_cells:
            try:
                pl = mapdata.places_of(md, cell_key, kind="demand")
                if pl is not None:
                    place_layers.append(pl)
            except Exception:
                continue
        if place_layers:
            ov_stations = gasstations.merge(gasstations.pins(frame, place_layers))
            for st in ov_stations:
                la, lo, _ = frame.enu_to_geodetic(st.x, st.y, 0.0)
                raw_records.append({
                    "id": st.id,
                    "x": float(st.x),
                    "y": float(st.y),
                    "lon": float(lo),
                    "lat": float(la),
                    "name": st.name,
                    "brand": st.brand,
                    "wikidata": "",
                    "e10": "",
                    "e5": "",
                    "diesel": "",
                    "is_24h": False,
                    "has_shop": False,
                    "car_wash": False,
                    "confirmed": bool(st.confirmed),
                    "trusted": bool(st.trusted),
                    "osm": bool(st.osm),
                    "pins": tuple(st.pins),
                })
    except Exception:
        pass

    if not raw_records:
        return []

    # Filter strictly inside Germany and optional box reach.
    lons = np.ascontiguousarray([r["lon"] for r in raw_records], dtype=np.float64)
    lats = np.ascontiguousarray([r["lat"] for r in raw_records], dtype=np.float64)
    in_de = germany.contains(lons, lats)
    de_records = [r for r, ok in zip(raw_records, in_de) if ok]
    if not de_records:
        return []

    if box is not None and len(box) >= 4:
        bx0, by0, bx1, by1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
        de_records = [
            r for r in de_records
            if (bx0 - reach_m) <= r["x"] <= (bx1 + reach_m)
            and (by0 - reach_m) <= r["y"] <= (by1 + reach_m)
        ]

    # Spatial + brand-compatible merge within 60 m (matching gasstations.OSM_CONFIRM_M).
    de_records.sort(key=lambda r: (not bool(r.get("osm")), str(r.get("id") or "")))
    merged: list[dict] = []
    for rec in de_records:
        rk, _ = match_fuel_brand(rec.get("name", ""), rec.get("brand", ""), rec.get("wikidata", ""))
        hit_idx = None
        best_d = 60.1
        for idx, cur in enumerate(merged):
            d = math.hypot(rec["x"] - cur["x"], rec["y"] - cur["y"])
            if d > 60.0:
                continue
            ck, _ = match_fuel_brand(cur.get("name", ""), cur.get("brand", ""), cur.get("wikidata", ""))
            if rk == ck or rk == "fuel_generic" or ck == "fuel_generic":
                if d < best_d:
                    best_d = d
                    hit_idx = idx
        if hit_idx is not None:
            merged[hit_idx] = _merge_station_records(merged[hit_idx], rec)
        else:
            b_key, b_lbl = match_fuel_brand(rec.get("name", ""), rec.get("brand", ""), rec.get("wikidata", ""))
            rec_copy = dict(rec)
            rec_copy["brand_key"] = b_key
            rec_copy["brand_label"] = b_lbl
            merged.append(rec_copy)

    out: list[FuelStationDE] = []
    for r in merged:
        def_e10, def_e5, def_diesel = default_fuel_prices(
            (r["id"], round(r["x"], 1), round(r["y"], 1)),
            lat=r["lat"],
            lon=r["lon"],
        )
        out.append(
            FuelStationDE(
                station_id=str(r["id"]),
                x=float(r["x"]),
                y=float(r["y"]),
                lon=float(r["lon"]),
                lat=float(r["lat"]),
                name=str(r.get("name") or r["brand_label"]),
                brand=str(r.get("brand") or (r["brand_label"] if r["brand_key"] != "fuel_generic" else "")),
                brand_key=str(r["brand_key"]),
                brand_label=str(r["brand_label"]),
                e10=r.get("e10") or def_e10,
                e5=r.get("e5") or def_e5,
                diesel=r.get("diesel") or def_diesel,
                is_24h=bool(r.get("is_24h")),
                has_shop=bool(r.get("has_shop")),
                car_wash=bool(r.get("car_wash")),
                confirmed=bool(r.get("confirmed", True)),
                trusted=bool(r.get("trusted", True)),
                osm=bool(r.get("osm", False)),
                pins=tuple(r.get("pins", ())),
            )
        )
    return out


def to_gasstations(de_stations: list[FuelStationDE]) -> list:
    """Convert `FuelStationDE` records into `gasstations.Station` instances."""
    import gasstations

    return [
        gasstations.Station(
            id=st.station_id,
            x=st.x,
            y=st.y,
            name=st.name,
            brand=st.brand,
            pins=st.pins or (st.station_id,),
            confirmed=st.confirmed,
            trusted=st.trusted,
            osm=st.osm,
        )
        for st in de_stations
    ]


def _oriented_box_2d(ring: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Compute minimum-area oriented rectangle `(center, axis_u, half_len, half_width)`."""
    pts = np.asarray(ring[:, :2], dtype=np.float64)
    if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    best = None
    n = len(pts)
    for i in range(n):
        e = pts[(i + 1) % n] - pts[i]
        el = float(math.hypot(e[0], e[1]))
        if el < 1e-6:
            continue
        u = e / el
        v = np.array([-u[1], u[0]], dtype=np.float64)
        pu = pts @ u
        pv = pts @ v
        hl = 0.5 * float(pu.max() - pu.min())
        hw = 0.5 * float(pv.max() - pv.min())
        area = hl * hw
        if best is None or area < best[0]:
            su = 0.5 * float(pu.max() + pu.min())
            sv = 0.5 * float(pv.max() + pv.min())
            c = u * su + v * sv
            if hw > hl:
                u, hl, hw = v, hw, hl
            best = (area, c, u, hl, hw)
    if best is None:
        c = pts.mean(axis=0)
        return c, np.array([1.0, 0.0], dtype=np.float64), 6.0, 4.5
    return best[1], best[2], max(2.5, best[3]), max(2.0, best[4])


def plan_canopy_collars(
    stations: list[FuelStationDE],
    items_or_blds: list | None,
    frame,
    ground,
    box: tuple[float, float, float, float] | None = None,
    near_roads: list | None = None,
) -> list[CanopyCollarItem]:
    """Plan 4-sided branded canopy fascia collars & LED soffits for German fuel stations."""
    if not stations:
        return []

    ox, oy = (float(box[0]), float(box[1])) if (box is not None and len(box) >= 2) else (0.0, 0.0)
    canopy_cands: list[tuple[np.ndarray, np.ndarray, float, float, float]] = []

    for entry in items_or_blds or ():
        if isinstance(entry, (tuple, list)):
            spec = entry[0]
            ring_raw = getattr(spec, "ring", None)
            cls = str(getattr(spec, "cls", "") or "").lower()
            h_val = getattr(spec, "height", None)
            world_shift = np.array([ox, oy], dtype=np.float64)
        else:
            ring_raw = getattr(entry, "ring", None)
            cls = str(getattr(entry, "cls", "") or "").lower()
            h_val = getattr(entry, "height", None)
            world_shift = np.zeros(2, dtype=np.float64)
        if cls != "roof" or ring_raw is None:
            continue
        r_arr = np.asarray(ring_raw, dtype=np.float64)
        if r_arr.ndim != 2 or len(r_arr) < 3:
            continue
        r2 = r_arr[:, :2] + world_shift
        c, u, hl, hw = _oriented_box_2d(r2)
        area = 4.0 * hl * hw
        if 80.0 <= area <= 1200.0:
            canopy_h = float(h_val) if (h_val is not None and 3.4 <= float(h_val) <= 7.0) else 4.7
            canopy_cands.append((c, u, hl, hw, canopy_h))

    road_segs: list[tuple[np.ndarray, np.ndarray]] = []
    for item in near_roads or ():
        pts = np.asarray(item[2], dtype=np.float64)
        if pts.ndim == 2 and len(pts) >= 2 and np.isfinite(pts[:, :2]).all():
            road_segs.append((pts[:-1, :2], pts[1:, :2]))

    collars: list[CanopyCollarItem] = []
    seen_xy: list[tuple[float, float]] = []

    for st in stations:
        if not st.confirmed:
            continue
        if box is not None and not roadsmod.box_owns(box, st.x, st.y):
            continue
        if any(math.hypot(st.x - sx, st.y - sy) < 30.0 for sx, sy in seen_xy):
            continue

        # Match nearest mapped canopy roof within 55 m, else synthesize forecourt canopy aligned to nearest road.
        best_can = None
        best_d = 55.0
        for c, u, hl, hw, ch in canopy_cands:
            d = math.hypot(float(c[0]) - st.x, float(c[1]) - st.y)
            if d < best_d:
                best_d = d
                best_can = (c, u, hl, hw, ch)

        if best_can is not None:
            c_xy, axis_u, hx, hy, canopy_h = best_can
        else:
            axis_u = np.array([1.0, 0.0], dtype=np.float64)
            best_rd = float("inf")
            for a, b in road_segs:
                ab = b - a
                l2 = np.maximum((ab * ab).sum(1), 1e-12)
                t = np.clip(((st.x - a[:, 0]) * ab[:, 0] + (st.y - a[:, 1]) * ab[:, 1]) / l2, 0.0, 1.0)
                q = a + t[:, None] * ab
                dists = np.hypot(st.x - q[:, 0], st.y - q[:, 1])
                k = int(np.argmin(dists))
                if float(dists[k]) < best_rd:
                    best_rd = float(dists[k])
                    seg = ab[k]
                    sl = max(float(math.hypot(seg[0], seg[1])), 1e-6)
                    axis_u = np.array([float(seg[0] / sl), float(seg[1] / sl)], dtype=np.float64)
            c_xy = np.array([st.x, st.y], dtype=np.float64)
            hx, hy, canopy_h = 6.0, 4.5, 4.7

        zg = 0.0
        if ground is not None:
            try:
                zs = np.asarray(ground(np.array([c_xy[0]], dtype=np.float64), np.array([c_xy[1]], dtype=np.float64)), dtype=np.float64).reshape(-1)
                if zs.size and np.isfinite(zs[0]):
                    zg = float(zs[0])
            except Exception:
                zg = 0.0

        collars.append(
            CanopyCollarItem(
                center_xy=c_xy,
                z_eave=zg + canopy_h,
                axis_u=axis_u,
                hx=hx,
                hy=hy,
                collar_h=0.68,
                brand_key=st.brand_key,
                brand_label=st.brand_label,
            )
        )
        seen_xy.append((float(c_xy[0]), float(c_xy[1])))

    return collars


@functools.lru_cache(maxsize=64)
def render_canopy_collar(brand_key: str, brand_label: str = "", w: int = 1024, h: int = 128) -> Image.Image:
    """Render branded 4-sided fuel canopy fascia collar strip (`de_fc_<hash>`)."""
    bg, fg, accent, def_lbl = FUEL_BRAND_PALETTES.get(brand_key, FUEL_BRAND_PALETTES["fuel_generic"])
    img = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(img)

    # Top and bottom accent stripe bands for authentic German station canopy look.
    stripe_h = max(8, h // 9)
    draw.rectangle([0, 0, w - 1, stripe_h], fill=accent)
    draw.rectangle([0, h - 1 - stripe_h, w - 1, h - 1], fill=accent)

    lbl = " ".join(str(brand_label or def_lbl).split()) or def_lbl
    fitted, font, bx = texture_atlas._fit_text(draw, lbl, w // 2, h - 2 * stripe_h - 14, sizes=(64, 54, 44, 36, 28, 22))
    tw = bx[2] - bx[0]
    th = bx[3] - bx[1]
    tx = (w - tw) / 2.0 - bx[0]
    ty = (h - th) / 2.0 - bx[1]
    draw.text((tx, ty), fitted, font=font, fill=fg)
    return img


@functools.lru_cache(maxsize=64)
def render_canopy_collar_emissive(brand_key: str, brand_label: str = "", w: int = 1024, h: int = 128) -> Image.Image:
    """Render masked emissive texture for branded canopy fascia collar (0 outside text/stripe)."""
    bg, fg, _accent, def_lbl = FUEL_BRAND_PALETTES.get(brand_key, FUEL_BRAND_PALETTES["fuel_generic"])
    img = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    stripe_h = max(8, h // 9)
    # Thin glowing accent line along top/bottom rim + glowing brand lettering.
    glow_line = (min(255, fg[0]), min(255, fg[1]), min(255, fg[2]))
    draw.rectangle([0, h - stripe_h + 2, w - 1, h - 2], fill=(220, 225, 235))

    lbl = " ".join(str(brand_label or def_lbl).split()) or def_lbl
    fitted, font, bx = texture_atlas._fit_text(draw, lbl, w // 2, h - 2 * stripe_h - 14, sizes=(64, 54, 44, 36, 28, 22))
    tw = bx[2] - bx[0]
    th = bx[3] - bx[1]
    tx = (w - tw) / 2.0 - bx[0]
    ty = (h - th) / 2.0 - bx[1]
    # Bright emissive lettering even for dark-ink yellow brands (Shell/JET/Agip)
    lum = 0.2126 * fg[0] + 0.7152 * fg[1] + 0.0722 * fg[2]
    text_glow = glow_line if lum >= 100.0 else bg
    draw.text((tx, ty), fitted, font=font, fill=text_glow)
    return img


@functools.lru_cache(maxsize=4)
def render_canopy_soffit(w: int = 512, h: int = 64) -> Image.Image:
    """Render under-canopy recessed LED soffit luminaire texture."""
    img = Image.new("RGB", (w, h), (38, 42, 48))
    draw = ImageDraw.Draw(img)
    pad = 4
    draw.rectangle([pad, pad, w - 1 - pad, h - 1 - pad], fill=(244, 248, 255), outline=(92, 98, 108), width=2)
    return img


@functools.lru_cache(maxsize=4)
def render_canopy_soffit_emissive(w: int = 512, h: int = 64) -> Image.Image:
    """Render masked emissive texture for under-canopy LED soffit panels."""
    img = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = 6
    draw.rectangle([pad, pad, w - 1 - pad, h - 1 - pad], fill=(255, 252, 240))
    return img


def append_canopy_geometry(
    mb,
    collars: list[CanopyCollarItem],
    uv_map: dict[str, tuple[float, float, float, float]],
    collar_mat_idx: int | None = None,
    soffit_mat_idx: int | None = None,
    fallback_mat_idx: int = 1,
) -> int:
    """Emit 4-sided branded canopy fascia collars + under-canopy LED soffit panels into `_MeshBuilder`."""
    if not collars:
        return 0
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    emitted = 0

    for col in collars:
        ax = np.array([float(col.axis_u[0]), float(col.axis_u[1]), 0.0], dtype=np.float64)
        ay = np.array([-ax[1], ax[0], 0.0], dtype=np.float64)
        cx, cy = float(col.center_xy[0]), float(col.center_xy[1])
        cz = float(col.z_eave)

        # Resolve UV & material for canopy collar: dedicated canopy key -> fuel pylon brand header bar -> steel swatch.
        col_uv = uv_map.get(f"canopy|{col.brand_key}|{col.brand_label}") or uv_map.get(f"canopy|{col.brand_key}")
        use_collar_mat = collar_mat_idx if collar_mat_idx is not None else fallback_mat_idx
        if col_uv is None:
            for k, uv_val in uv_map.items():
                if k.startswith(f"fuel|{col.brand_key}|"):
                    col_uv = texture_atlas.uv_subrect(uv_val, 0.02, 0.03, 0.98, 0.29)
                    break
        if col_uv is None:
            sw_uv = uv_map.get("swatch|de_furniture")
            if sw_uv is not None:
                col_uv = texture_atlas.uv_subrect(sw_uv, 0.629, 0.06, 0.746, 0.94)
                use_collar_mat = 1
            else:
                continue

        # 4-sided branded canopy fascia collar around canopy eaves
        wall_t = 0.045
        hz = float(col.collar_h) * 0.5
        # +Y and -Y sides (span along ax, width 2*hx)
        for sgn in (1.0, -1.0):
            side_y = ay * sgn
            side_x = ax * sgn
            c_side = np.array([cx + side_y[0] * (col.hy + wall_t), cy + side_y[1] * (col.hy + wall_t), cz])
            mb.add_box(c_side, side_x, side_y, axis_z, col.hx + wall_t * 2.0, wall_t, hz, col_uv, col_uv, body_mat=0, face_mat=use_collar_mat)
        # +X and -X ends (span along ay, width 2*hy)
        for sgn in (1.0, -1.0):
            end_y = ax * sgn
            end_x = -ay * sgn
            c_end = np.array([cx + end_y[0] * (col.hx + wall_t), cy + end_y[1] * (col.hx + wall_t), cz])
            mb.add_box(c_end, end_x, end_y, axis_z, col.hy + wall_t * 2.0, wall_t, hz, col_uv, col_uv, body_mat=0, face_mat=use_collar_mat)

        # Under-canopy recessed LED soffit panels facing downward (-Z)
        sof_uv = uv_map.get(CANOPY_SOFFIT_KEY) or col_uv
        use_sof_mat = soffit_mat_idx if soffit_mat_idx is not None else use_collar_mat
        if sof_uv is None:
            sof_uv = col_uv
        z_sof = cz - hz - 0.04
        n_strips = 2 if col.hy < 4.0 else 3
        strip_hx = max(1.6, col.hx * 0.68)
        for s_idx in range(n_strips):
            frac = 0.0 if n_strips == 1 else (s_idx / (n_strips - 1) - 0.5)
            lat_off = frac * (col.hy * 1.15)
            c_sof = np.array([cx + ay[0] * lat_off, cy + ay[1] * lat_off, z_sof])
            # Orient box with axis_y = -axis_z so front_uv faces downward toward forecourt pumps!
            mb.add_box(
                c_sof, ax, -axis_z, ay,
                hx=strip_hx, hy=0.025, hz=0.22,
                front_uv=sof_uv, back_uv=None, body_mat=0, face_mat=use_sof_mat,
            )
        emitted += 1

    return emitted


def encode_canopy_collars_mesh(
    collars: list[CanopyCollarItem],
    atlas_mat: str,
    uv_map: dict[str, tuple[float, float, float, float]],
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    soffit_mat: str | None = None,
) -> bytes | None:
    """Encode standalone CDAE bytes for canopy fascia collars + LED soffits (used in tests/atlases)."""
    from . import placement

    if not collars or not atlas_mat or not uv_map:
        return None
    mats = [placement.METAL_MATERIAL, atlas_mat]
    sof_idx = 1
    if soffit_mat and soffit_mat != atlas_mat:
        mats.append(soffit_mat)
        sof_idx = 2
    mb = placement._MeshBuilder(mats, origin=origin)
    if append_canopy_geometry(mb, collars, uv_map, collar_mat_idx=1, soffit_mat_idx=sof_idx) == 0 or mb.empty():
        return None
    return mb.encode()
