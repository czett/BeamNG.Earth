"""Architectural landmark & village/city silhouette generators (Phase 4C).

Generates watertight LOD0, lite LOD1, and lightweight skyline (40-84 vert)
meshes for German/European & global architectural landmarks using ONLY
existing `buildings.MATERIALS` tokens (0 extra runtime materials or draw calls):

- Religious: `church` (nave, semi-octagonal apse, lancet/rose windows, buttresses,
  4-face `LANDMARK_DIAL` clock, louvered belfry, Gothic spire vs Bavarian `Zwiebelturm`
  onion dome with gilded cross finial, or Mediterranean campanile)
- Civic & Historic: `townhall` (`Treppengiebel` + `Dachreiter` clock turret),
  `castle` (corner turrets + crenellated battlements), `palace` (central `Risalit`
  + mansard roof + finial), `ruins` (open jagged stone walls),
  `fire_station` (recessed red sectional bays + transom glazing + `Feuerwehr` fascia + `Schlauchturm`),
  `school` / `hospital` (masonry piers, glass/steel canopy, rooftop `H` helipad),
  `train_station` (symmetrical `Empfangsgebäude`, station clock, DB blue fascia, platform awning),
  `tower` (standalone bell/clock/observation/historic tower)
- Sports / Industrial / Rural: `sports_hall` (plinth + clerestory ribbon + barrel/gable roof),
  `stadium` (tiered bowl + 4 corner floodlight pylons),
  `industrial` (north-light sawtooth `Sheddach` + roof vents + tile-local recessed loading docks),
  `hangar` (barrel-vault corrugated metal + sliding hangar doors),
  `farm` (gable + timber `Söller` balcony + `Scheunentor` + hayloft shutter),
  `silo` (12-gon+ ribbed cylinder + 30 deg overhanging conical roof),
  `greenhouse` (multi-bay Venlo pitched glass ridges + steel mullions)
"""

from __future__ import annotations

import json
import math
import numpy as np

import dmath
import dnp


# ---------------------------------------------------------------------------
# Classification & Steeple Priority
# ---------------------------------------------------------------------------

_CATHOLIC_DENOMS = frozenset({"catholic", "roman_catholic", "old_catholic"})
_PROTESTANT_DENOMS = frozenset({"protestant", "lutheran", "evangelical", "reformed", "calvinist"})

_CHURCH_CLASSES = frozenset({"church", "chapel", "cathedral"})
_TOWNHALL_CLASSES = frozenset({"townhall", "town_hall", "rathaus"})
_CASTLE_CLASSES = frozenset({"castle", "fortress"})
_PALACE_CLASSES = frozenset({"palace"})
_RUINS_CLASSES = frozenset({"ruins"})
_FIRE_CLASSES = frozenset({"fire_station"})
_HOSPITAL_CLASSES = frozenset({"hospital"})
_SCHOOL_CLASSES = frozenset({"school", "kindergarten"})
_STATION_CLASSES = frozenset({"train_station"})
_SPORTS_CLASSES = frozenset({"sports_hall"})
_STADIUM_CLASSES = frozenset({"stadium"})
_HANGAR_CLASSES = frozenset({"hangar"})
_INDUSTRIAL_CLASSES = frozenset({"industrial", "warehouse", "manufacture", "factory"})
_FARM_CLASSES = frozenset({"barn", "farm_auxiliary", "stable", "cowshed", "farm"})
_SILO_CLASSES = frozenset({"silo", "grain_silo"})
_GREENHOUSE_CLASSES = frozenset({"greenhouse", "glasshouse"})
_TOWER_CLASSES = frozenset({"tower", "bell_tower", "clock_tower", "watchtower", "observation_tower", "lighthouse"})


def _parse_tags(raw) -> dict:
    if isinstance(raw, dict):
        return {str(k).strip().lower(): v for k, v in raw.items() if v is not None}
    if not raw or (isinstance(raw, float) and not math.isfinite(raw)):
        return {}
    try:
        got = json.loads(str(raw))
        return {str(k).strip().lower(): v for k, v in got.items() if v is not None} if isinstance(got, dict) else {}
    except Exception:
        return {}


def _tag_val(attrs: dict, tags: dict, *keys: str) -> str:
    for k in keys:
        v = attrs.get(k)
        if v is not None and not (isinstance(v, float) and not math.isfinite(v)):
            s = str(v).strip().lower()
            if s and s != "nan" and s != "none":
                return s
    for k in keys:
        v = tags.get(k.lower())
        if v is not None and not (isinstance(v, float) and not math.isfinite(v)):
            s = str(v).strip().lower()
            if s and s != "nan" and s != "none":
                return s
    return ""


def _is_southern_onion_zone(style, lat) -> bool:
    sname = getattr(style, "name", "") if style is not None else ""
    if sname == "alpine":
        return True
    if lat is not None:
        try:
            la = float(lat)
        except (TypeError, ValueError):
            la = None
        if la is not None and math.isfinite(la):
            if sname == "europe_north" and la < 48.2:
                return True
    return False


def resolve_church_steeple(style, lat=None, lon=None, attrs=None) -> str:
    """Resolve bell tower roof form in strict priority:
    1) explicit `roof:shape` (`onion` vs `pyramidal`/`spire`),
    2) `denomination` (`protestant`/`lutheran`/`evangelical` -> `spire`,
       `catholic`/`roman_catholic` in southern/alpine zone -> `onion`),
    3) regional boundary (Bavaria/Alps/Upper Swabia `onion`, north/central `spire`,
       Mediterranean/warm `campanile`).
    """
    import buildings as bld

    attrs = attrs or {}
    tags = _parse_tags(attrs.get("tags"))
    rs = _tag_val(attrs, tags, "roof_shape", "roof:shape")
    if rs == "onion":
        return "onion"
    if rs in ("pyramidal", "spire", "conical"):
        return "spire"

    denom = _tag_val(attrs, tags, "denomination")
    if denom:
        if any(p in denom for p in _PROTESTANT_DENOMS):
            return "spire"
        if any(c in denom for c in _CATHOLIC_DENOMS):
            if _is_southern_onion_zone(style, lat):
                return "onion"
            if lat is not None and lon is not None:
                try:
                    la, lo = float(lat), float(lon)
                    if 47.0 <= la <= 49.0 and 8.0 <= lo <= 14.0:
                        return "onion"
                except (TypeError, ValueError):
                    pass

    if _is_southern_onion_zone(style, lat):
        return "onion"
    sname = getattr(style, "name", "") if style is not None else ""
    return bld.STEEPLE_KIND.get(sname, "spire")


def classify_landmark(spec, attrs, lat=None, lon=None) -> tuple[str | None, dict | None]:
    """Classify a planned `buildings.Spec` + OSM/Overture `attrs` into `(lm_kind, lm_meta)`.

    Returns `(None, None)` for regular residential/commercial blocks, building parts,
    mapped domes/onions, canopies, bridges, ships, or toll booths.
    """
    import buildings as bld

    attrs = attrs or {}
    if getattr(spec, "fr_house", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
        return None, None
    if getattr(spec, "portal", False) or (getattr(spec, "min_h", 0.0) or 0.0) > 0.5:
        return None, None
    if attrs.get("building_height") is not None or attrs.get("_parts_drawn"):
        return None, None
    if getattr(spec, "holes", None):
        return None, None

    cls = str(getattr(spec, "cls", None) or "").strip().lower()
    raw_cls = str(attrs.get("class") or "").strip().lower()
    name = str(getattr(spec, "name", None) or attrs.get("name") or "").strip().lower()
    tags = _parse_tags(attrs.get("tags"))

    am = _tag_val(attrs, tags, "amenity")
    bld_t = _tag_val(attrs, tags, "building")
    hist = _tag_val(attrs, tags, "historic")
    mm = _tag_val(attrs, tags, "man_made")
    tt = _tag_val(attrs, tags, "tower:type", "tower_type")
    leis = _tag_val(attrs, tags, "leisure")
    rw = _tag_val(attrs, tags, "railway")
    denom = _tag_val(attrs, tags, "denomination")
    rs_raw = _tag_val(attrs, tags, "roof_shape", "roof:shape")

    ring = np.asarray(spec.ring, np.float64)[:, :2]
    area = abs(bld._area2(ring)) / 2.0 if len(ring) >= 3 else 0.0

    # Mapped domes/onions keep `buildings._dome` unless it's a round silo
    is_silo = (
        raw_cls in _SILO_CLASSES
        or mm == "silo"
        or bld_t == "silo"
        or bool(attrs.get("_point_silo"))
    )
    if is_silo and (cls == "tank" or len(ring) >= 8):
        return "silo", {"point_synth": bool(attrs.get("_point_silo")), "conical": True}

    if spec.roof in bld.DOME_ROOFS:
        return None, None

    if cls in ("mast", "tank", "pyramid", "elevator", "bridge_part", "bridge_pier", "toll_booth", "pier"):
        return None, None

    # 1. Churches / Chapels / Cathedrals
    if (
        cls in _CHURCH_CLASSES
        or bld_t in _CHURCH_CLASSES
        or am == "place_of_worship"
        or any(w in name for w in ("church", "chapel", "cathedral", "kirche", "kapelle"))
    ):
        return "church", {
            "denomination": denom,
            "roof_shape": rs_raw,
            "steeple": getattr(spec, "steeple", None),
            "lat": float(lat) if lat is not None else None,
            "lon": float(lon) if lon is not None else None,
        }

    # 2. Fire station
    if (
        getattr(spec, "de_fire_station", False)
        or cls in _FIRE_CLASSES
        or am == "fire_station"
        or bld_t == "fire_station"
        or "feuerwehr" in name
        or "fire station" in name
    ):
        return "fire_station", {"fascia": getattr(spec, "de_fascia_label", None) or "Feuerwehr"}

    # 3. Townhall (Rathaus)
    if (
        cls in _TOWNHALL_CLASSES
        or am == "townhall"
        or bld_t == "townhall"
        or "rathaus" in name
        or "town hall" in name
    ):
        return "townhall", {"lat": float(lat) if lat is not None else None}

    # 4. Castle / Palace / Ruins
    if cls in _RUINS_CLASSES or bld_t == "ruins" or hist in ("ruins", "castle_ruins"):
        return "ruins", {"historic": hist or "ruins"}
    if cls in _PALACE_CLASSES or bld_t == "palace" or hist in ("palace", "manor", "chateau", "stately") or "schloss" in name or "palace" in name:
        return "palace", {"historic": hist or "palace"}
    if (
        cls in _CASTLE_CLASSES
        or bld_t == "castle"
        or hist in ("castle", "fort", "fortress")
        or name.startswith(("burg ", "festung ", "castle "))
        or " castle" in name
    ):
        return "castle", {"historic": hist or "castle"}

    # 5. Hospital & School
    if cls in _HOSPITAL_CLASSES or am == "hospital" or bld_t == "hospital" or "krankenhaus" in name or "klinikum" in name or "hospital" in name:
        return "hospital", {"helipad": area >= 180.0}
    if (
        cls in _SCHOOL_CLASSES
        or am in ("school", "kindergarten")
        or bld_t in ("school", "kindergarten")
        or (cls in ("", "yes", "public", "civic") and any(w in name for w in ("schule", "gymnasium", "school")))
    ):
        return "school", {}

    # 6. Train station
    if (
        cls in _STATION_CLASSES
        or bld_t == "train_station"
        or rw in ("station", "halt")
        or (cls in ("", "yes", "public", "civic", "transportation") and ("bahnhof" in name or "train station" in name))
    ):
        return "train_station", {"name": str(getattr(spec, "name", None) or "Bahnhof")}

    # 7. Sports hall & Stadium
    if cls in _STADIUM_CLASSES or leis == "stadium" or bld_t == "stadium" or "stadion" in name or "stadium" in name:
        if area >= 250.0:
            return "stadium", {}
    if cls in _SPORTS_CLASSES or leis == "sports_hall" or bld_t == "sports_hall" or "sporthalle" in name or "turnhalle" in name:
        return "sports_hall", {}

    # 8. Hangar & Industrial / Warehouse
    if cls in _HANGAR_CLASSES or bld_t == "hangar" or "hangar" in name:
        return "hangar", {}
    if (
        cls in _INDUSTRIAL_CLASSES
        or bld_t in _INDUSTRIAL_CLASSES
        or rs_raw == "sawtooth"
        or (attrs.get("_land") == "industrial" and area >= 200.0 and cls in ("", "yes", "service", "commercial"))
    ):
        return "industrial", {
            "sawtooth": rs_raw == "sawtooth" or (spec.roof == "flat" and area >= 220.0),
            "roof_shape": rs_raw or spec.roof,
        }

    # 9. Greenhouse
    if cls in _GREENHOUSE_CLASSES or bld_t in _GREENHOUSE_CLASSES:
        return "greenhouse", {"small": area <= bld.GREENHOUSE_SMALL_M2}

    # 10. Farm / Barn
    if cls in _FARM_CLASSES or bld_t in _FARM_CLASSES:
        is_alpine = bool(getattr(spec, "de_alpine", False)) or (lat is not None and float(lat) < 48.2 and lon is not None and 5.5 <= float(lon) <= 17.0)
        return "farm", {"alpine": is_alpine, "is_farm": cls == "farm" or bld_t == "farm"}

    # 11. Standalone architectural tower (bell_tower / clock_tower / watchtower / observation)
    if (
        cls in _TOWER_CLASSES
        or mm == "tower"
        or tt in ("bell_tower", "clock", "observation", "defensive", "watchtower", "minaret", "pagoda")
        or bool(attrs.get("_point_tower"))
    ):
        if tt not in ("communication", "lighting", "cooling", "radar") and cls not in ("communication_tower", "power_tower", "water_tower"):
            return "tower", {"tower_type": tt or cls, "steeple": getattr(spec, "steeple", None) or resolve_church_steeple(None, lat, lon, attrs)}

    return None, None


# ---------------------------------------------------------------------------
# Watertight Geometry Primitives (existing buildings.MATERIALS only)
# ---------------------------------------------------------------------------

_UV_PLAIN = ((0.002, 0.995), (0.012, 0.995), (0.012, 0.999), (0.002, 0.999))


def _mat(mat_idx, key: str):
    return mat_idx[key]


def _custom_mat(mat_idx, mat_name: str, rgb: tuple[float, float, float]):
    import buildings as bld
    return mat_idx[bld.custom_look(mat_name, rgb)]


def _ccw_ring(ring) -> np.ndarray:
    import buildings as bld
    r = np.asarray(ring, np.float64)[:, :2]
    if len(r) > 3 and np.allclose(r[0], r[-1]):
        r = r[:-1]
    if len(r) >= 3 and bld._area2(r) < 0:
        r = r[::-1]
    return r


def _box(m, center, u, hu: float, hv: float, z0: float, z1: float, mat, uv_scale: float = 0.0) -> None:
    """Closed 6-face CCW-outward prism centered at `center` (2D) along unit `u`."""
    if z1 <= z0 + 1e-4 or hu <= 1e-4 or hv <= 1e-4:
        return
    u = np.asarray(u, np.float64)[:2]
    v = np.array([-u[1], u[0]], dtype=np.float64)
    c = np.asarray(center, np.float64)[:2]
    pts = [c - u * hu - v * hv, c + u * hu - v * hv, c + u * hu + v * hv, c - u * hu + v * hv]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        if uv_scale > 0.0:
            w = float(math.hypot(*(b - a))) / uv_scale
            h0, h1 = z0 / uv_scale, z1 / uv_scale
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1),
                   (0.0, h0), (w, h0), (w, h1), (0.0, h1), mat)
        else:
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1),
                   *_UV_PLAIN, mat)
    top = [(float(p[0]), float(p[1]), z1) for p in pts]
    bot = [(float(p[0]), float(p[1]), z0) for p in pts[::-1]]
    if uv_scale > 0.0:
        tuv = [(p[0] / uv_scale, p[1] / uv_scale) for p in pts]
        buv = [(p[0] / uv_scale, p[1] / uv_scale) for p in pts[::-1]]
        m.quad(*top, *tuv, mat)
        m.quad(*bot, *buv, mat)
    else:
        m.quad(*top, *_UV_PLAIN, mat)
        m.quad(*bot, *_UV_PLAIN, mat)


def _prism_ring(m, ring, z0: float, z1: float, mat, uv_scale: float = 4.0, cap_top: bool = True, cap_bot: bool = True) -> None:
    """Closed CCW-outward prism over arbitrary simple polygon `ring`."""
    r = _ccw_ring(ring)
    n = len(r)
    if n < 3 or z1 <= z0 + 1e-4:
        return
    for i in range(n):
        a, b = r[i], r[(i + 1) % n]
        if uv_scale > 0.0:
            w = float(math.hypot(*(b - a))) / uv_scale
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1),
                   (0.0, z0 / uv_scale), (w, z0 / uv_scale), (w, z1 / uv_scale), (0.0, z1 / uv_scale), mat)
        else:
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), *_UV_PLAIN, mat)
    if cap_top:
        uv_t = [(float(p[0]) / max(uv_scale, 1.0), float(p[1]) / max(uv_scale, 1.0)) for p in r] if uv_scale > 0 else [_UV_PLAIN[0]] * n
        m.poly([(float(p[0]), float(p[1]), z1) for p in r], uv_t, mat)
    if cap_bot:
        uv_b = [(float(p[0]) / max(uv_scale, 1.0), float(p[1]) / max(uv_scale, 1.0)) for p in r[::-1]] if uv_scale > 0 else [_UV_PLAIN[0]] * n
        m.poly([(float(p[0]), float(p[1]), z0) for p in r[::-1]], uv_b, mat)


def _ngon_ring(center, radius: float, sides: int = 12, phase: float = 0.0) -> np.ndarray:
    a = np.linspace(0.0, 2.0 * math.pi, sides, endpoint=False) + phase
    c = np.asarray(center, np.float64)[:2]
    return np.column_stack((c[0] + radius * dnp.cos(a), c[1] + radius * dnp.sin(a)))


def _cone(m, center, radius: float, z_eave: float, rise: float, sides: int, mat, cap_bot: bool = True) -> None:
    """Watertight conical/pyramidal cap over an `sides`-gon ring."""
    if radius <= 1e-4 or rise <= 1e-4 or sides < 3:
        return
    r = _ngon_ring(center, radius, sides)
    c = np.asarray(center, np.float64)[:2]
    apex = (float(c[0]), float(c[1]), float(z_eave + rise))
    for i in range(sides):
        a, b = r[i], r[(i + 1) % sides]
        m.tri((float(a[0]), float(a[1]), z_eave), (float(b[0]), float(b[1]), z_eave), apex,
              (0.0, 0.0), (1.0, 0.0), (0.5, 1.0), mat)
    if cap_bot:
        m.poly([(float(p[0]), float(p[1]), z_eave) for p in r[::-1]], [_UV_PLAIN[0]] * sides, mat)


def _gable_roof(m, c, u, v, hl: float, hw: float, z_eave: float, pitch_deg: float, roof_mat, wall_mat, overhang: float = 0.35) -> float:
    """Overhanging gabled roof + closed gable triangles; returns ridge Z."""
    tan_p = dmath.tan(math.radians(float(np.clip(pitch_deg, 8.0, 68.0))))
    hl_o = hl + overhang
    hw_o = hw + overhang
    ze = z_eave - overhang * tan_p
    zr = z_eave + hw * tan_p
    slope = math.hypot(hw_o, zr - ze)

    def at(s, t, z):
        p = c + u * s + v * t
        return (float(p[0]), float(p[1]), float(z))

    # Two roof slopes
    m.quad(at(-hl_o, -hw_o, ze), at(hl_o, -hw_o, ze), at(hl_o, 0.0, zr), at(-hl_o, 0.0, zr),
           (0.0, 0.0), (2 * hl_o / 4.0, 0.0), (2 * hl_o / 4.0, slope / 4.0), (0.0, slope / 4.0), roof_mat)
    m.quad(at(hl_o, hw_o, ze), at(-hl_o, hw_o, ze), at(-hl_o, 0.0, zr), at(hl_o, 0.0, zr),
           (0.0, 0.0), (2 * hl_o / 4.0, 0.0), (2 * hl_o / 4.0, slope / 4.0), (0.0, slope / 4.0), roof_mat)
    # Gable triangles flush with walls
    for sgn in (-1.0, 1.0):
        s = sgn * hl
        m.tri(at(s, -sgn * hw, z_eave), at(s, sgn * hw, z_eave), at(s, 0.0, zr),
              (0.0, 0.0), (1.0, 0.0), (0.5, 0.5), wall_mat)
        # Soffits closing end overhang
        if overhang > 0.02:
            s_out = sgn * hl_o
            m.quad(at(s, -sgn * hw, z_eave), at(s_out, -sgn * hw_o, ze), at(s_out, 0.0, zr), at(s, 0.0, zr), *_UV_PLAIN, roof_mat)
            m.quad(at(s, 0.0, zr), at(s_out, 0.0, zr), at(s_out, sgn * hw_o, ze), at(s, sgn * hw, z_eave), *_UV_PLAIN, roof_mat)
    if overhang > 0.02:
        m.quad(at(-hl_o, -hw, z_eave), at(hl_o, -hw, z_eave), at(hl_o, -hw_o, ze), at(-hl_o, -hw_o, ze), *_UV_PLAIN, wall_mat)
        m.quad(at(hl_o, hw, z_eave), at(-hl_o, hw, z_eave), at(-hl_o, hw_o, ze), at(hl_o, hw_o, ze), *_UV_PLAIN, wall_mat)
    return zr


def _hip_roof(m, c, u, v, hl: float, hw: float, z_eave: float, pitch_deg: float, roof_mat, overhang: float = 0.35) -> float:
    tan_p = dmath.tan(math.radians(float(np.clip(pitch_deg, 8.0, 65.0))))
    hl_o, hw_o = hl + overhang, hw + overhang
    ze = z_eave - overhang * tan_p
    zr = z_eave + hw * tan_p
    r = max(hl_o - hw_o, 0.0)

    def at(s, t, z):
        p = c + u * s + v * t
        return (float(p[0]), float(p[1]), float(z))

    m.quad(at(-hl_o, -hw_o, ze), at(hl_o, -hw_o, ze), at(r, 0.0, zr), at(-r, 0.0, zr),
           (0, 0), (hl_o / 2, 0), (r / 2, hw_o / 2), (-r / 2, hw_o / 2), roof_mat)
    m.quad(at(hl_o, hw_o, ze), at(-hl_o, hw_o, ze), at(-r, 0.0, zr), at(r, 0.0, zr),
           (0, 0), (hl_o / 2, 0), (r / 2, hw_o / 2), (-r / 2, hw_o / 2), roof_mat)
    m.tri(at(hl_o, -hw_o, ze), at(hl_o, hw_o, ze), at(r, 0.0, zr), (0, 0), (1, 0), (0.5, 1), roof_mat)
    m.tri(at(-hl_o, hw_o, ze), at(-hl_o, -hw_o, ze), at(-r, 0.0, zr), (0, 0), (1, 0), (0.5, 1), roof_mat)
    return zr


def _mansard_roof(m, c, u, v, hl: float, hw: float, z_eave: float, roof_mat) -> float:
    inset = min(0.28 * hw, 2.2)
    zb = z_eave + inset * 1.9
    il, iw = max(hl - inset, 0.4), max(hw - inset, 0.4)
    zr = zb + iw * 0.42
    r = max(il - iw, 0.0)

    def at(s, t, z):
        p = c + u * s + v * t
        return (float(p[0]), float(p[1]), float(z))

    for (sa, sv), (sb, sw) in (((-1, -1), (1, -1)), ((1, -1), (1, 1)), ((1, 1), (-1, 1)), ((-1, 1), (-1, -1))):
        m.quad(at(sa * hl, sv * hw, z_eave), at(sb * hl, sw * hw, z_eave),
               at(sb * il, sw * iw, zb), at(sa * il, sv * iw, zb), (0, 0), (2, 0), (2, 1), (0, 1), roof_mat)
    m.quad(at(-il, -iw, zb), at(il, -iw, zb), at(r, 0.0, zr), at(-r, 0.0, zr), (0, 0), (2, 0), (1, 1), (0, 1), roof_mat)
    m.quad(at(il, iw, zb), at(-il, iw, zb), at(-r, 0.0, zr), at(r, 0.0, zr), (0, 0), (2, 0), (1, 1), (0, 1), roof_mat)
    m.tri(at(il, -iw, zb), at(il, iw, zb), at(r, 0.0, zr), (0, 0), (1, 0), (0.5, 1), roof_mat)
    m.tri(at(-il, iw, zb), at(-il, -iw, zb), at(-r, 0.0, zr), (0, 0), (1, 0), (0.5, 1), roof_mat)
    return zr


def _barrel_roof(m, c, u, v, hl: float, hw: float, z_eave: float, rise: float, roof_mat, wall_mat, segs: int = 8) -> float:
    ts = [-hw + 2.0 * hw * k / segs for k in range(segs + 1)]
    zs = [z_eave + rise * math.sqrt(max(0.0, 1.0 - dnp.sq(t / max(hw, 1e-4)))) for t in ts]

    def at(s, t, z):
        p = c + u * s + v * t
        return (float(p[0]), float(p[1]), float(z))

    arc = 0.0
    for k in range(segs):
        t0_, t1_, z0_, z1_ = ts[k], ts[k + 1], zs[k], zs[k + 1]
        seg = math.hypot(t1_ - t0_, z1_ - z0_)
        m.quad(at(hl, t0_, z0_), at(hl, t1_, z1_), at(-hl, t1_, z1_), at(-hl, t0_, z0_),
               (hl / 4.0, arc / 4.0), (hl / 4.0, (arc + seg) / 4.0),
               (-hl / 4.0, (arc + seg) / 4.0), (-hl / 4.0, arc / 4.0), roof_mat)
        arc += seg
    for sgn in (-1.0, 1.0):
        s = sgn * hl
        pts = [at(s, sgn * t, z) for t, z in zip(ts, zs)]
        if sgn < 0:
            pts = [at(s, -t, z) for t, z in zip(ts[::-1], zs[::-1])]
        base_mid = at(s, 0.0, z_eave)
        for p0, p1 in zip(pts[:-1], pts[1:]):
            m.tri(base_mid, p1, p0, *_UV_PLAIN[:3], wall_mat)
    return z_eave + rise


def _onion_dome(m, center, radius: float, z_base: float, rise: float, copper_mat, cross_mat, lite: bool = False) -> None:
    """Watertight Bavarian `Zwiebelhaube` onion dome + gilded cross finial."""
    import buildings as bld
    sides = 8 if lite else 12
    prof = bld.DOME_PROFILE["onion"]
    if lite:
        prof = prof[::2]
    c = np.asarray(center, np.float64)[:2]
    base_ring = _ngon_ring(c, radius, sides)
    m.poly([(float(p[0]), float(p[1]), z_base) for p in base_ring[::-1]], [_UV_PLAIN[0]] * sides, copper_mat)
    for (r0_s, z0_s), (r1_s, z1_s) in zip(prof[:-1], prof[1:]):
        z0 = z_base + z0_s * rise
        z1 = z_base + z1_s * rise
        ring0 = _ngon_ring(c, max(0.02, radius * r0_s), sides)
        if r1_s <= 0.01:
            apex = (float(c[0]), float(c[1]), float(z1))
            for i in range(sides):
                a, b = ring0[i], ring0[(i + 1) % sides]
                m.tri((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0), apex, (0, 0), (1, 0), (0.5, 1), copper_mat)
        else:
            ring1 = _ngon_ring(c, radius * r1_s, sides)
            for i in range(sides):
                a0, b0 = ring0[i], ring0[(i + 1) % sides]
                a1, b1 = ring1[i], ring1[(i + 1) % sides]
                m.quad((float(a0[0]), float(a0[1]), z0), (float(b0[0]), float(b0[1]), z0),
                       (float(b1[0]), float(b1[1]), z1), (float(a1[0]), float(a1[1]), z1),
                       (0, 0), (1, 0), (1, 1), (0, 1), copper_mat)
    _cross_finial(m, c, z_base + rise, max(1.2, radius * 0.65), cross_mat, lite=lite)


def _cross_finial(m, center, z_base: float, height: float, mat, lite: bool = False) -> None:
    if lite:
        return
    u = np.array([1.0, 0.0], dtype=np.float64)
    _box(m, center, u, 0.06, 0.06, z_base - 0.1, z_base + height, mat)
    _box(m, center, u, height * 0.34, 0.05, z_base + height * 0.62, z_base + height * 0.72, mat)


def _clock_dials_4face(m, center, u, half_side: float, z_mid: float, dial_size: float, dial_mat, frame_mat) -> None:
    """4-face glowing `LANDMARK_DIAL` clock stage."""
    v = np.array([-u[1], u[0]], dtype=np.float64)
    c = np.asarray(center, np.float64)[:2]
    hs = max(0.35, min(dial_size * 0.5, half_side * 0.72))
    for out_d, along_d in ((u, v), (-u, -v), (v, -u), (-v, u)):
        fc = c + out_d * (half_side + 0.03)
        _box(m, fc, along_d, hs + 0.06, 0.025, z_mid - hs - 0.06, z_mid + hs + 0.06, frame_mat)
        dc = c + out_d * (half_side + 0.06)
        _box(m, dc, along_d, hs, 0.02, z_mid - hs, z_mid + hs, dial_mat)


# ---------------------------------------------------------------------------
# Landmark Generators (LOD0 & LOD1)
# ---------------------------------------------------------------------------

def _draw_church(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_TILES)
    slate_mat = _mat(mat_idx, f"{bld.ROOF_SLATE}|3")
    tile_mat = _mat(mat_idx, f"{bld.ROOF_TILES}|0")
    lancet_mat = _custom_mat(mat_idx, bld.ROOF_SLATE_DARK, (0.16, 0.20, 0.28))
    copper_mat = _custom_mat(mat_idx, bld.ROOF_METAL, bld.ZWIEBEL_RGB)
    gold_mat = _custom_mat(mat_idx, bld.ROOF_METAL, (0.86, 0.72, 0.24))
    dial_mat = _custom_mat(mat_idx, bld.LANDMARK_DIAL, (0.98, 0.94, 0.78))
    trim_mat = _custom_mat(mat_idx, bld.STONE, (0.72, 0.70, 0.66))

    meta = getattr(spec, "lm_meta", None) or {}
    steeple = getattr(spec, "steeple", None) or meta.get("steeple")
    # Flip nave orientation deterministically so apse is on +u, tower on -u
    if bld._hash01(spec.seed, "church_dir") < 0.5:
        u = -u
        v = -v

    apse_r = min(hw * 0.78, hl * 0.28) if hl >= 8.0 else 0.0
    hl_nave = max(2.5, hl - 0.5 * apse_r)
    c_nave = c - u * (0.5 * apse_r)

    # 1. Nave prism + steep pitched roof
    _box(m, c_nave, u, hl_nave, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    pitch = float(spec.pitch or 48.0)
    zr = _gable_roof(m, c_nave, u, v, hl_nave, hw, z_eave, pitch, roof_mat, fac_mat, overhang=0.35 if not lite else 0.1)

    # 2. Semi-octagonal apse at +u end
    if apse_r >= 1.6:
        apse_base = c_nave + u * hl_nave
        apse_z = z_eave - max(0.4, (z_eave - z0) * 0.10)
        angles = np.linspace(-math.pi / 2.0, math.pi / 2.0, 5)
        ap_pts = [apse_base + u * (apse_r * dmath.cos(a)) + v * (apse_r * dmath.sin(a)) for a in angles]
        for p0, p1 in zip(ap_pts[:-1], ap_pts[1:]):
            m.quad((float(p0[0]), float(p0[1]), z0), (float(p1[0]), float(p1[1]), z0),
                   (float(p1[0]), float(p1[1]), apse_z), (float(p0[0]), float(p0[1]), apse_z),
                   (0.0, 0.0), (1.0, 0.0), (1.0, (apse_z - z0) / 4.0), (0.0, (apse_z - z0) / 4.0), fac_mat)
        # Watertight back closure on apse against nave
        m.quad((float(ap_pts[-1][0]), float(ap_pts[-1][1]), z0), (float(ap_pts[0][0]), float(ap_pts[0][1]), z0),
               (float(ap_pts[0][0]), float(ap_pts[0][1]), apse_z), (float(ap_pts[-1][0]), float(ap_pts[-1][1]), apse_z),
               *_UV_PLAIN, fac_mat)
        m.poly([(float(p[0]), float(p[1]), z0) for p in ap_pts[::-1]], [_UV_PLAIN[0]] * len(ap_pts), fac_mat)
        ap_apex = (float(apse_base[0]), float(apse_base[1]), float(apse_z + apse_r * 0.72))
        for p0, p1 in zip(ap_pts[:-1], ap_pts[1:]):
            m.tri((float(p0[0]), float(p0[1]), apse_z), (float(p1[0]), float(p1[1]), apse_z), ap_apex,
                  (0, 0), (1, 0), (0.5, 1), roof_mat)
        m.tri((float(ap_pts[-1][0]), float(ap_pts[-1][1]), apse_z), (float(ap_pts[0][0]), float(ap_pts[0][1]), apse_z),
              ap_apex, *_UV_PLAIN[:3], roof_mat)

    # 3. LOD0 Nave Details: side buttresses, lancet windows, west rose window + portal
    wall_h = z_eave - z0
    gmax = float(z_eave - float(spec.height or 8.0))
    if not lite and wall_h >= 4.0:
        n_bays = max(2, min(6, int(round((2.0 * hl_nave) / 4.2))))
        bay_step = (2.0 * hl_nave) / n_bays
        win_z0 = gmax + max(1.6, (z_eave - gmax) * 0.24)
        win_z1 = z_eave - 0.85
        for bi in range(n_bays):
            s_win = -hl_nave + (bi + 0.5) * bay_step
            if win_z1 > win_z0 + 1.0:
                for sv in (-1.0, 1.0):
                    wc = c_nave + u * s_win + v * (sv * (hw + 0.03))
                    _box(m, wc, u, min(0.55, bay_step * 0.22), 0.04, win_z0, win_z1, lancet_mat)
                    # Pointed lancet cap
                    _box(m, wc, u, min(0.35, bay_step * 0.14), 0.04, win_z1, win_z1 + 0.45, lancet_mat)
        # Buttresses between bays
        for bi in range(n_bays + 1):
            s_but = -hl_nave + bi * bay_step
            for sv in (-1.0, 1.0):
                bc = c_nave + u * s_but + v * (sv * (hw + 0.22))
                _box(m, bc, u, 0.26, 0.26, z0, z_eave - 0.45, trim_mat)

        # West entrance & rose window on -u end (or front gable)
        west_c = c_nave - u * (hl_nave + 0.05)
        _box(m, west_c, v, min(1.3, hw * 0.35), 0.12, gmax, min(z_eave - 0.6, gmax + 3.6), trim_mat)
        _box(m, west_c - u * 0.05, v, min(0.95, hw * 0.25), 0.05, gmax, min(z_eave - 0.8, gmax + 3.1), lancet_mat)
        rose_z = max(gmax + 4.4, 0.5 * (z_eave + zr))
        if rose_z + 1.2 < zr + 1.0:
            rose_r = min(1.35, hw * 0.32)
            _box(m, west_c - u * 0.04, v, rose_r, 0.05, rose_z - rose_r * 0.7, rose_z + rose_r * 0.7, trim_mat)
            _box(m, west_c - u * 0.07, v, rose_r * 0.78, 0.03, rose_z - rose_r * 0.55, rose_z + rose_r * 0.55, lancet_mat)

    # 4. Integrated Multi-Tier Bell Tower
    if steeple:
        t_side = float(np.clip(min(hw, hl_nave) * 0.92, 1.8, 3.2))
        t_pos = c_nave - u * max(0.0, hl_nave - t_side * 1.05)
        z_shaft_top = zr + (max(8.0, 1.45 * float(spec.height or 8.0)) if steeple == "campanile" else 7.2)
        _box(m, t_pos, u, t_side, t_side, z0, z_shaft_top, fac_mat, uv_scale=4.0)

        if not lite and steeple != "campanile":
            # Clock dial stage (LANDMARK_DIAL)
            dial_z = max(zr + 1.4, z_shaft_top - 3.6)
            _clock_dials_4face(m, t_pos, u, t_side, dial_z, t_side * 0.9, dial_mat, trim_mat)
            # Louvered belfry openings above clock
            bel_z0 = z_shaft_top - 2.3
            bel_z1 = z_shaft_top - 0.55
            if bel_z1 > bel_z0 + 0.5:
                for out_d, along_d in ((u, v), (-u, -v), (v, -u), (-v, u)):
                    for off_s in (-t_side * 0.28, t_side * 0.28):
                        bc = t_pos + out_d * (t_side + 0.03) + along_d * off_s
                        _box(m, bc, along_d, t_side * 0.16, 0.04, bel_z0, bel_z1, lancet_mat)

        if steeple == "onion":
            # Octagonal lantern drum + copper-green onion dome + gilded cross
            r_drum = t_side * 0.90
            drum_top = z_shaft_top + 1.4
            _prism_ring(m, _ngon_ring(t_pos, r_drum, 8), z_shaft_top - 0.2, drum_top, fac_mat, uv_scale=4.0)
            _onion_dome(m, t_pos, r_drum * 1.05, drum_top, r_drum * 2.25, copper_mat, gold_mat, lite=lite)
        elif steeple == "campanile":
            over = 0.25
            o = t_side + over
            rise_c = o * dmath.tan(math.radians(25.0))
            pts_c = [t_pos + u * sx * o + v * sy * o for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            apex_c = (float(t_pos[0]), float(t_pos[1]), float(z_shaft_top + rise_c))
            for i in range(4):
                a, b = pts_c[i], pts_c[(i + 1) % 4]
                m.tri((float(a[0]), float(a[1]), z_shaft_top), (float(b[0]), float(b[1]), z_shaft_top), apex_c,
                      (0, 0), (1, 0), (0.5, 1), tile_mat)
            m.poly([(float(p[0]), float(p[1]), z_shaft_top) for p in pts_c[::-1]], [_UV_PLAIN[0]] * 4, tile_mat)
        else:
            # Gothic spire (ROOF_SLATE) + gilded cross finial
            rise_s = max(7.5, t_side * 4.8)
            pts_s = [t_pos + u * sx * t_side + v * sy * t_side for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            apex_s = (float(t_pos[0]), float(t_pos[1]), float(z_shaft_top + rise_s))
            for i in range(4):
                a, b = pts_s[i], pts_s[(i + 1) % 4]
                m.tri((float(a[0]), float(a[1]), z_shaft_top), (float(b[0]), float(b[1]), z_shaft_top), apex_s,
                      (0, 0), (1, 0), (0.5, 2.0), slate_mat)
            m.poly([(float(p[0]), float(p[1]), z_shaft_top) for p in pts_s[::-1]], [_UV_PLAIN[0]] * 4, slate_mat)
            _cross_finial(m, t_pos, z_shaft_top + rise_s, 1.8, gold_mat, lite=lite)


def _draw_townhall(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_TILES)
    trim_mat = _custom_mat(mat_idx, bld.BRICK_WALL, (0.72, 0.34, 0.26))
    dial_mat = _custom_mat(mat_idx, bld.LANDMARK_DIAL, (0.98, 0.94, 0.78))
    slate_mat = _mat(mat_idx, f"{bld.ROOF_SLATE}|3")
    door_mat = _custom_mat(mat_idx, bld.ROOF_WOOD, (0.28, 0.20, 0.14))

    _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    zr = _gable_roof(m, c, u, v, hl, hw, z_eave, float(spec.pitch or 44.0), roof_mat, fac_mat, overhang=0.2)

    # Treppengiebel (stepped gables) at both +-u ends
    n_steps = 3 if lite else 5
    gable_h = max(1.5, zr - z_eave)
    for sgn in (-1.0, 1.0):
        gc = c + u * (sgn * (hl - 0.12))
        for si in range(n_steps):
            frac0 = si / n_steps
            frac1 = (si + 1) / n_steps
            w_step = max(0.55, hw * (1.0 - frac0 * 0.85))
            zs0 = z_eave + frac0 * gable_h
            zs1 = z_eave + frac1 * gable_h + 0.35
            _box(m, gc, u, 0.22, w_step, zs0, zs1, trim_mat)

    # Dachreiter (ridge clock turret with glowing LANDMARK_DIAL)
    tur_s = float(np.clip(min(hl, hw) * 0.22, 0.85, 1.65))
    tur_z0 = zr - 0.8
    tur_z1 = zr + 3.2
    _box(m, c, u, tur_s, tur_s, tur_z0, tur_z1, fac_mat)
    if not lite:
        _clock_dials_4face(m, c, u, tur_s, tur_z0 + 1.8, tur_s * 1.1, dial_mat, trim_mat)
    _cone(m, c, tur_s * 1.38, tur_z1, tur_s * 2.4, 4, slate_mat)

    # Arched / framed portal on front long wall
    if not lite:
        gmax = z_eave - float(spec.height or 7.0)
        pc = c + v * (hw + 0.06)
        _box(m, pc, u, min(1.6, hl * 0.25), 0.14, gmax, min(z_eave - 0.5, gmax + 3.4), trim_mat)
        _box(m, pc + v * 0.09, u, min(1.1, hl * 0.18), 0.04, gmax, min(z_eave - 0.7, gmax + 2.9), door_mat)


def _draw_castle_palace_ruins(m, kind: str, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    stone_mat = _custom_mat(mat_idx, bld.STONE, (0.74, 0.72, 0.67))
    rubble_mat = _custom_mat(mat_idx, bld.STONE_RUBBLE, (0.66, 0.63, 0.58))
    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_SLATE)
    slate_mat = _mat(mat_idx, f"{bld.ROOF_SLATE}|3")
    gold_mat = _custom_mat(mat_idx, bld.ROOF_METAL, (0.86, 0.72, 0.24))

    if kind == "ruins":
        # Open jagged stone walls without a full roof
        r = _ccw_ring(ring)
        n = len(r)
        gmax = z_eave - float(spec.height or 6.0)
        floor_z = gmax + 0.25
        _prism_ring(m, r, z0, floor_z, rubble_mat, uv_scale=3.0)
        wall_t = 0.45
        for i in range(n):
            a, b = r[i], r[(i + 1) % n]
            L = float(math.hypot(*(b - a)))
            if L < 1.2:
                continue
            du = (b - a) / L
            in_n = np.array([-du[1], du[0]], dtype=np.float64)
            segs = 2 if lite else max(2, min(6, int(L // 3.5)))
            seg_l = L / segs
            for si in range(segs):
                h_var = 0.45 + 0.55 * bld._hash01(spec.seed, "ruin", i, si)
                top_z = max(floor_z + 1.2, floor_z + (z_eave - floor_z) * h_var)
                mid = a + du * ((si + 0.5) * seg_l) + in_n * wall_t
                _box(m, mid, du, seg_l * 0.5, wall_t, floor_z - 0.1, top_z, rubble_mat, uv_scale=2.5)
        return

    if kind == "palace":
        _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
        zr = _mansard_roof(m, c, u, v, hl, hw, z_eave, roof_mat)
        # Central projecting Risalit + triangular pediment
        ris_hl = min(hl * 0.30, 5.5)
        ris_hw = min(hw + 0.9, hw * 1.15)
        _box(m, c, u, ris_hl, ris_hw, z0, z_eave + 0.6, fac_mat, uv_scale=4.0)
        if not lite:
            _gable_roof(m, c, u, v, ris_hl, ris_hw, z_eave + 0.6, 26.0, roof_mat, fac_mat, overhang=0.2)
        # Rooftop cupola finial
        cup_r = float(np.clip(min(hl, hw) * 0.18, 0.9, 2.0))
        _prism_ring(m, _ngon_ring(c, cup_r, 8), zr - 0.3, zr + 1.8, fac_mat)
        _cone(m, c, cup_r * 1.15, zr + 1.8, cup_r * 2.0, 8, slate_mat)
        _cross_finial(m, c, zr + 1.8 + cup_r * 2.0, 1.2, gold_mat, lite=lite)
        return

    # Castle (*Burg*): stone keep/curtain + corner turrets + battlements
    _box(m, c, u, hl, hw, z0, z_eave, stone_mat, uv_scale=3.0)
    if not lite:
        # Crenellated battlements (Zinnen)
        merlon_h = 0.85
        for side_u, side_v, length, span in ((u, v, hl, hw), (v, u, hw, hl)):
            n_m = max(3, min(10, int(length // 1.4)))
            step = (2.0 * length) / n_m
            for sgn in (-1.0, 1.0):
                for mi in range(n_m):
                    if mi % 2 == 0:
                        mc = c + side_v * (sgn * (span - 0.25)) + side_u * (-length + (mi + 0.5) * step)
                        _box(m, mc, side_u, step * 0.42, 0.25, z_eave - 0.05, z_eave + merlon_h, stone_mat)
    # 4 corner round/octagonal turrets
    tur_r = float(np.clip(min(hl, hw) * 0.26, 1.4, 3.0))
    tur_z1 = z_eave + (3.8 if not lite else 2.6)
    sides = 6 if lite else 8
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            tc = c + u * (sx * max(0.5, hl - tur_r * 0.35)) + v * (sy * max(0.5, hw - tur_r * 0.35))
            _prism_ring(m, _ngon_ring(tc, tur_r, sides), z0, tur_z1, rubble_mat, uv_scale=3.0)
            _cone(m, tc, tur_r * 1.18, tur_z1, tur_r * 1.8, sides, roof_mat)


def _draw_fire_station(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_FLAT)
    red_mat = _custom_mat(mat_idx, bld.METALWALL, bld.FIRE_BAY_RGB)
    white_mat = _custom_mat(mat_idx, bld.FACADE, bld.FIRE_FASCIA_RGB)
    glass_mat = _custom_mat(mat_idx, bld.GLASSHOUSE, (0.62, 0.76, 0.86))
    frame_mat = _custom_mat(mat_idx, bld.METALWALL, (0.28, 0.30, 0.34))

    _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    if spec.roof in ("gabled", "half-hipped", "hipped"):
        _gable_roof(m, c, u, v, hl, hw, z_eave, float(spec.pitch or 22.0), roof_mat, fac_mat, overhang=0.2)
    else:
        _box(m, c, u, hl + 0.08, hw + 0.08, z_eave - 0.1, z_eave + 0.25, roof_mat)

    # Apparatus bay doors on street/long wall (+v or spec.front)
    gmax = z_eave - float(spec.height or 5.5)
    wall_h = z_eave - gmax
    bay_edge_v = v
    bay_along = u
    bay_L = 2.0 * hl
    bay_depth = hw
    # Pick edge aligned with spec.front if valid
    r = _ccw_ring(ring)
    if getattr(spec, "front", None) is not None and 0 <= int(spec.front) < len(r):
        ei = int(spec.front)
        ea, eb = r[ei], r[(ei + 1) % len(r)]
        L_e = float(math.hypot(*(eb - ea)))
        if L_e >= 4.0:
            du = (eb - ea) / L_e
            out_e = np.array([du[1], -du[0]], dtype=np.float64)
            if abs(float(dnp.matmul(out_e, u))) > abs(float(dnp.matmul(out_e, v))):
                bay_along = v
                bay_edge_v = out_e
                bay_L = 2.0 * hw
                bay_depth = hl
            else:
                bay_edge_v = out_e

    if wall_h >= 2.2 and bay_L >= 4.0:
        n_bays = max(1, min(4, int((bay_L - 1.0) // 3.6)))
        bay_w = min(2.85, (bay_L - 1.2) / n_bays - 0.55)
        if bay_w >= 1.6:
            door_h = min(3.15, wall_h - 0.30)
            transom_h = 0.55 if wall_h - door_h >= 1.05 else 0.0
            pitch_b = (bay_L - 1.0) / n_bays
            for k in range(n_bays):
                s_mid = -bay_L * 0.5 + 0.5 + (k + 0.5) * pitch_b
                bc = c + bay_along * s_mid + bay_edge_v * (bay_depth + 0.04)
                # Recessed frame jambs + red sectional door
                _box(m, bc, bay_along, bay_w * 0.52, 0.05, gmax, gmax + door_h + transom_h + 0.08, frame_mat)
                _box(m, bc + bay_edge_v * 0.03, bay_along, bay_w * 0.47, 0.03, gmax, gmax + door_h, red_mat)
                if not lite and transom_h > 0.1:
                    _box(m, bc + bay_edge_v * 0.03, bay_along, bay_w * 0.46, 0.03,
                         gmax + door_h + 0.06, gmax + door_h + transom_h, glass_mat)
            # White/red Feuerwehr lintel band above bays
            band_z0 = gmax + door_h + transom_h + 0.14
            if band_z0 + 0.42 < z_eave + 0.25:
                band_w = min(bay_L - 0.6, max(3.6, n_bays * pitch_b * 0.85))
                cb = c + bay_edge_v * (bay_depth + 0.06)
                _box(m, cb, bay_along, band_w * 0.5, 0.06, band_z0, band_z0 + 0.40, white_mat)
                _box(m, cb + bay_edge_v * 0.02, bay_along, band_w * 0.46, 0.02, band_z0 + 0.04, band_z0 + 0.11, red_mat)

    # Integrated Schlauchturm (hose-drying tower)
    ht_half = float(np.clip(min(hl, hw) * 0.28, 1.15, 1.75))
    ht_c = c + u * max(0.0, hl - ht_half - 0.3) - bay_edge_v * max(0.0, bay_depth - ht_half - 0.3)
    ht_top = z_eave + (6.8 if not lite else 5.5)
    _box(m, ht_c, u, ht_half, ht_half, z0, ht_top, fac_mat, uv_scale=4.0)
    _box(m, ht_c, u, ht_half + 0.12, ht_half + 0.12, ht_top, ht_top + 0.32, roof_mat)


def _draw_school_hospital(m, kind: str, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_FLAT)
    pier_mat = _custom_mat(mat_idx, bld.CONCRETE, (0.78, 0.77, 0.74))
    glass_mat = _custom_mat(mat_idx, bld.GLASSHOUSE, (0.60, 0.75, 0.86))
    steel_mat = _custom_mat(mat_idx, bld.METALWALL, (0.28, 0.31, 0.35))
    pad_mat = _custom_mat(mat_idx, bld.ROOF_FLAT, (0.24, 0.25, 0.27))
    white_mat = _custom_mat(mat_idx, bld.PANEL, (0.95, 0.95, 0.94))

    _prism_ring(m, ring, z0, z_eave, fac_mat, uv_scale=4.0)
    if spec.roof in ("hipped", "gabled"):
        _hip_roof(m, c, u, v, hl, hw, z_eave, float(spec.pitch or 16.0), roof_mat, overhang=0.25)
    else:
        _box(m, c, u, hl + 0.1, hw + 0.1, z_eave - 0.08, z_eave + 0.28, roof_mat)

    gmax = z_eave - float(spec.height or 7.0)
    if not lite:
        # Rhythmic masonry/concrete piers along long faces
        n_piers = max(3, min(10, int((2.0 * hl) // 4.5)))
        step = (2.0 * hl) / n_piers
        for sv in (-1.0, 1.0):
            for pi in range(n_piers + 1):
                pc = c + u * (-hl + pi * step) + v * (sv * (hw + 0.10))
                _box(m, pc, u, 0.22, 0.12, z0, z_eave, pier_mat)
        # Projecting glass/steel entrance canopy on front (+v)
        can_z = min(z_eave - 0.6, gmax + 3.2)
        if can_z > gmax + 1.8:
            ec = c + v * (hw + 1.1)
            _box(m, ec, u, min(3.2, hl * 0.4), 1.1, can_z, can_z + 0.16, glass_mat)
            _box(m, c + v * (hw + 2.15), u, min(3.25, hl * 0.4), 0.08, can_z - 0.04, can_z + 0.20, steel_mat)

    # Rooftop H helipad for hospitals
    if kind == "hospital" and spec.roof == "flat" and min(hl, hw) >= 4.0:
        r_pad = min(4.2, min(hl, hw) * 0.65)
        pad_z0 = z_eave + 0.25
        pad_z1 = z_eave + 0.42
        _prism_ring(m, _ngon_ring(c, r_pad, 12), pad_z0, pad_z1, pad_mat, uv_scale=2.0)
        if not lite:
            arm = r_pad * 0.52
            bar_w = r_pad * 0.12
            for sx in (-1.0, 1.0):
                _box(m, c + u * (sx * arm * 0.55), u, bar_w, arm, pad_z1 - 0.02, pad_z1 + 0.06, white_mat)
            _box(m, c, u, arm * 0.55, bar_w, pad_z1 - 0.02, pad_z1 + 0.06, white_mat)


def _draw_train_station(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_TILES)
    db_blue = _custom_mat(mat_idx, bld.PANEL, (0.04, 0.22, 0.48))
    dial_mat = _custom_mat(mat_idx, bld.LANDMARK_DIAL, (0.98, 0.94, 0.78))
    steel_mat = _custom_mat(mat_idx, bld.METALWALL, (0.34, 0.37, 0.40))
    glass_mat = _custom_mat(mat_idx, bld.GLASSHOUSE, (0.64, 0.78, 0.88))

    _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    zr = _hip_roof(m, c, u, v, hl, hw, z_eave, float(spec.pitch or 32.0), roof_mat, overhang=0.3)

    # Central projecting Risalit / gable + glowing station clock
    ris_hl = min(hl * 0.28, 4.2)
    ris_hw = hw + 0.55
    _box(m, c, u, ris_hl, ris_hw, z0, z_eave + 0.5, fac_mat, uv_scale=4.0)
    rz = _gable_roof(m, c, u, v, ris_hl, ris_hw, z_eave + 0.5, 34.0, roof_mat, fac_mat, overhang=0.2)
    if not lite:
        for sv in (-1.0, 1.0):
            dc = c + v * (sv * (ris_hw + 0.04))
            _box(m, dc, u, 0.55, 0.03, z_eave + 0.8, z_eave + 1.9, dial_mat)

    # DB blue fascia bar + platform awning canopy along both/front long side
    gmax = z_eave - float(spec.height or 7.0)
    fasc_z = min(z_eave - 0.5, gmax + 3.4)
    if fasc_z > gmax + 1.5:
        _box(m, c + v * (ris_hw + 0.06), u, min(hl * 0.75, 10.0), 0.06, fasc_z, fasc_z + 0.52, db_blue)
        if not lite:
            _box(m, c - v * (hw + 1.4), u, hl * 0.85, 1.4, fasc_z - 0.1, fasc_z + 0.08, glass_mat)
            _box(m, c - v * (hw + 2.75), u, hl * 0.85, 0.06, fasc_z - 0.14, fasc_z + 0.12, steel_mat)


def _draw_sports_hall(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    plinth_mat = _custom_mat(mat_idx, bld.CONCRETE, (0.76, 0.75, 0.72))
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_METAL)
    glass_mat = _custom_mat(mat_idx, bld.GLASSHOUSE, (0.62, 0.78, 0.88))
    mull_mat = _custom_mat(mat_idx, bld.METALWALL, (0.28, 0.30, 0.34))

    gmax = z_eave - float(spec.height or 6.5)
    h_tot = max(3.5, z_eave - gmax)
    z_plinth = gmax + h_tot * 0.60
    z_ribbon = gmax + h_tot * 0.88

    # Lower solid masonry/precast plinth
    _box(m, c, u, hl, hw, z0, z_plinth, plinth_mat, uv_scale=4.0)
    # Clerestory ribbon glazing band
    _box(m, c, u, hl - 0.08, hw - 0.08, z_plinth, z_ribbon, glass_mat)
    if not lite:
        n_m = max(3, min(12, int((2.0 * hl) // 4.0)))
        step = (2.0 * hl) / n_m
        for sv in (-1.0, 1.0):
            for mi in range(n_m + 1):
                mc = c + u * (-hl + mi * step) + v * (sv * (hw - 0.02))
                _box(m, mc, u, 0.12, 0.08, z_plinth, z_ribbon, mull_mat)
    # Upper fascia band
    _box(m, c, u, hl, hw, z_ribbon, z_eave, plinth_mat)
    # Barrel (round) or low-gable roof
    if spec.roof in ("gabled", "skillion"):
        _gable_roof(m, c, u, v, hl, hw, z_eave, 12.0, roof_mat, plinth_mat, overhang=0.25)
    else:
        _barrel_roof(m, c, u, v, hl, hw, z_eave, max(1.2, hw * 0.22), roof_mat, plinth_mat, segs=5 if lite else 8)


def _draw_stadium(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    conc_mat = _custom_mat(mat_idx, bld.CONCRETE, (0.78, 0.77, 0.74))
    tier_mat = _custom_mat(mat_idx, bld.PANEL, (0.58, 0.60, 0.64))
    fascia_mat = _custom_mat(mat_idx, bld.METALWALL, (0.36, 0.42, 0.48))
    steel_mat = _custom_mat(mat_idx, bld.METALWALL, (0.65, 0.68, 0.72))
    lamp_mat = _custom_mat(mat_idx, bld.LANDMARK_DIAL, (0.98, 0.96, 0.88))

    gmax = z_eave - float(spec.height or 12.0)
    sides = 10 if lite else 16
    angles = np.linspace(0.0, 2.0 * math.pi, sides, endpoint=False)
    outer = np.array([c + u * (hl * dmath.cos(a)) + v * (hw * dmath.sin(a)) for a in angles])

    # Outer bowl & tiered stepped rings
    _prism_ring(m, outer, z0, gmax + (z_eave - gmax) * 0.45, conc_mat, uv_scale=4.0)
    mid_ring = np.array([c + u * (hl * 0.86 * dmath.cos(a)) + v * (hw * 0.86 * dmath.sin(a)) for a in angles])
    _prism_ring(m, mid_ring, gmax + (z_eave - gmax) * 0.40, gmax + (z_eave - gmax) * 0.78, tier_mat, uv_scale=4.0)
    rim_ring = np.array([c + u * (hl * 0.74 * dmath.cos(a)) + v * (hw * 0.74 * dmath.sin(a)) for a in angles])
    _prism_ring(m, rim_ring, gmax + (z_eave - gmax) * 0.74, z_eave, fascia_mat, uv_scale=4.0)

    # 4 corner floodlight pylons
    py_top = z_eave + 14.0
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            pc = c + u * (sx * hl * 0.78) + v * (sy * hw * 0.78)
            aim = -(u * sx + v * sy)
            aim = aim / max(float(math.hypot(*aim)), 1e-6)
            _box(m, pc, aim, 0.35, 0.35, z_eave - 0.5, py_top, steel_mat)
            _box(m, pc + aim * 0.6, aim, 0.25, 1.4, py_top - 0.4, py_top + 0.8, lamp_mat)


def _draw_industrial_hangar(m, kind: str, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_METAL)
    glass_mat = _custom_mat(mat_idx, bld.GLASSHOUSE, (0.64, 0.78, 0.88))
    frame_mat = _custom_mat(mat_idx, bld.METALWALL, (0.28, 0.30, 0.34))
    door_mat = _custom_mat(mat_idx, bld.METALWALL, (0.48, 0.50, 0.54))
    conc_mat = _custom_mat(mat_idx, bld.CONCRETE, (0.74, 0.73, 0.70))

    _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    gmax = z_eave - float(spec.height or 7.0)

    if kind == "hangar":
        _barrel_roof(m, c, u, v, hl, hw, z_eave, max(1.6, hw * 0.26), roof_mat, fac_mat, segs=5 if lite else 8)
        # Large sliding hangar door bays on front (+v) or end (+u)
        if not lite and z_eave - gmax >= 3.5:
            dc = c + u * (hl + 0.05)
            door_h = min(6.2, z_eave - gmax - 0.5)
            door_hw = min(hw * 0.72, 12.0)
            _box(m, dc, v, door_hw, 0.08, gmax, gmax + door_h, door_mat)
            _box(m, dc + u * 0.05, v, door_hw + 0.2, 0.05, gmax + door_h - 0.1, gmax + door_h + 0.25, frame_mat)
        return

    meta = getattr(spec, "lm_meta", None) or {}
    use_saw = bool(meta.get("sawtooth", True)) and spec.roof in ("flat", "sawtooth") and hl >= 6.0 and hw >= 4.0
    if use_saw:
        # Sawtooth north-light roofs (Sheddach) along long axis u
        n_bays = max(2, min(4 if lite else 6, int((2.0 * hl) // 6.5)))
        bay_l = (2.0 * hl) / n_bays
        saw_h = float(np.clip(bay_l * 0.38, 1.4, 3.2))

        def at(s, t, z):
            p = c + u * s + v * t
            return (float(p[0]), float(p[1]), float(z))

        for bi in range(n_bays):
            s0 = -hl + bi * bay_l
            s1 = s0 + bay_l
            # Opaque south-sloped roof from (s0, z_eave) up to (s1, z_eave + saw_h)
            m.quad(at(s0, -hw, z_eave), at(s1, -hw, z_eave + saw_h), at(s1, hw, z_eave + saw_h), at(s0, hw, z_eave),
                   (0, 0), (bay_l / 4, 0), (bay_l / 4, hw / 2), (0, hw / 2), roof_mat)
            # Glazed vertical north face at s1
            m.quad(at(s1, -hw, z_eave), at(s1, hw, z_eave), at(s1, hw, z_eave + saw_h), at(s1, -hw, z_eave + saw_h),
                   (0, 0), (hw / 2, 0), (hw / 2, 1), (0, 1), glass_mat)
            # Closed side gable triangles
            m.tri(at(s0, -hw, z_eave), at(s1, -hw, z_eave), at(s1, -hw, z_eave + saw_h), *_UV_PLAIN[:3], fac_mat)
            m.tri(at(s1, hw, z_eave), at(s0, hw, z_eave), at(s1, hw, z_eave + saw_h), *_UV_PLAIN[:3], fac_mat)
    else:
        _box(m, c, u, hl + 0.08, hw + 0.08, z_eave - 0.1, z_eave + 0.22, roof_mat)

    if not lite:
        # Roof exhaust vents
        for vi in range(2):
            vc = c + u * ((vi - 0.5) * hl * 0.65) + v * (hw * 0.45)
            _box(m, vc, u, 0.55, 0.55, z_eave, z_eave + 0.95, frame_mat)

        # Tile-local recessed loading docks along long side (+v)
        wall_h = z_eave - gmax
        if 2.0 * hl >= 10.0 and wall_h >= 3.2:
            n_docks = max(1, min(4, int((2.0 * hl - 3.0) // 6.5)))
            pitch_d = (2.0 * hl - 3.0) / n_docks
            dock_h = min(3.8, wall_h - 0.5)
            for k in range(n_docks):
                s_mid = -hl + 1.5 + (k + 0.5) * pitch_d
                dc = c + u * s_mid + v * (hw + 0.04)
                # Steel frame + recessed shutter + concrete apron bumper
                _box(m, dc, u, 1.95, 0.06, gmax, gmax + dock_h + 0.14, frame_mat)
                _box(m, dc + v * 0.04, u, 1.78, 0.02, gmax, gmax + dock_h, door_mat)
                _box(m, dc + v * 0.90, u, 2.15, 0.85, z0, gmax + 0.14, conc_mat)


def _draw_farm_barn(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_METAL)
    timber_mat = _custom_mat(mat_idx, bld.ROOF_WOOD, (0.38, 0.25, 0.16))
    dark_timber = _custom_mat(mat_idx, bld.FACADE, (0.24, 0.16, 0.11))

    _box(m, c, u, hl, hw, z0, z_eave, fac_mat, uv_scale=4.0)
    zr = _gable_roof(m, c, u, v, hl, hw, z_eave, float(spec.pitch or 36.0), roof_mat, fac_mat, overhang=0.45 if not lite else 0.15)
    gmax = z_eave - float(spec.height or 5.5)
    wall_h = z_eave - gmax

    if not lite:
        # Wide sliding Scheunentor barn doors on front long wall (+v)
        if wall_h >= 2.6 and hl >= 3.5:
            door_h = min(3.8, wall_h - 0.35)
            door_hw = min(2.1, hl * 0.26)
            dc = c + v * (hw + 0.05)
            _box(m, dc, u, door_hw, 0.05, gmax, gmax + door_h, timber_mat)
            _box(m, dc + v * 0.04, u, door_hw + 0.35, 0.05, gmax + door_h, gmax + door_h + 0.16, dark_timber)
            _box(m, dc + v * 0.05, u, 0.06, 0.02, gmax, gmax + door_h, dark_timber)
        # Upper hayloft shutter in gable end (+u)
        if zr - z_eave >= 1.4:
            hc = c + u * (hl + 0.05)
            hz0 = z_eave + 0.25
            hz1 = min(zr - 0.35, z_eave + 1.65)
            if hz1 > hz0 + 0.4:
                _box(m, hc, v, min(0.85, hw * 0.22), 0.05, hz0, hz1, timber_mat)
        # Overhanging timber balcony (Söller) on alpine/south farms
        meta = getattr(spec, "lm_meta", None) or {}
        if meta.get("alpine") and wall_h >= 3.5:
            bz = gmax + wall_h * 0.56
            for sgn in (-1.0, 1.0):
                bc = c + u * (sgn * (hl + 0.65))
                _box(m, bc, v, hw * 0.72, 0.65, bz - 0.12, bz, timber_mat)
                _box(m, c + u * (sgn * (hl + 1.24)), v, hw * 0.72, 0.05, bz, bz + 0.92, dark_timber)


def _draw_silo(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    r = _ccw_ring(ring)
    area = abs(bld._area2(r)) / 2.0
    rad = math.sqrt(max(area / math.pi, 1.0))
    sides = max(12, min(20, len(r)))
    wall_mat = _mat(mat_idx, spec.facade or f"{bld.PANEL}|0")
    rib_mat = _custom_mat(mat_idx, bld.METALWALL, (0.58, 0.61, 0.64))
    roof_mat = _custom_mat(mat_idx, bld.ROOF_METAL, (0.72, 0.74, 0.76))

    silo_ring = _ngon_ring(c, rad, sides)
    _prism_ring(m, silo_ring, z0, z_eave, wall_mat, uv_scale=3.5)

    # Vertical structural ribs on cylinder at LOD0
    if not lite:
        for i in range(0, sides, 2):
            ang = 2.0 * math.pi * i / sides
            dir_r = np.array([dmath.cos(ang), dmath.sin(ang)], dtype=np.float64)
            _box(m, c + dir_r * (rad + 0.03), dir_r, 0.04, 0.06, z0, z_eave, rib_mat)

    # Overhanging 30 deg conical roof
    over_r = rad + 0.35
    cone_rise = over_r * dmath.tan(math.radians(30.0))
    _cone(m, c, over_r, z_eave, cone_rise, sides, roof_mat)


def _draw_greenhouse(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    glass_mat = _mat(mat_idx, spec.facade)
    mull_mat = _custom_mat(mat_idx, bld.METALWALL, (0.45, 0.48, 0.52))
    plinth_mat = _custom_mat(mat_idx, bld.CONCRETE, (0.72, 0.72, 0.70))

    gmax = z_eave - float(spec.height or 6.0)
    plinth_top = min(z_eave - 0.6, gmax + 0.65)
    _box(m, c, u, hl, hw, z0, plinth_top, plinth_mat)
    _box(m, c, u, hl, hw, plinth_top, z_eave, glass_mat, uv_scale=3.0)

    # Multi-bay Venlo pitched glass ridges along u
    n_bays = 1 if (hl * hw * 4.0 <= bld.GREENHOUSE_SMALL_M2) else max(2, min(4 if lite else 8, int(round((2.0 * hw) / 4.5))))
    bay_hw = hw / n_bays
    pitch = bld.GREENHOUSE_PITCH
    for bi in range(n_bays):
        tc = c + v * (-hw + (bi + 0.5) * (2.0 * bay_hw))
        zr = _gable_roof(m, tc, u, v, hl, bay_hw, z_eave, pitch, glass_mat, glass_mat, overhang=0.05)
        if not lite:
            _box(m, tc, u, hl, 0.04, zr - 0.05, zr + 0.06, mull_mat)
            if bi > 0:
                gc = c + v * (-hw + bi * (2.0 * bay_hw))
                _box(m, gc, u, hl, 0.05, z_eave - 0.06, z_eave + 0.05, mull_mat)


def _draw_tower(m, spec, ring, c, u, v, hl: float, hw: float, z0: float, z_eave: float, mat_idx, lite: bool) -> None:
    import buildings as bld

    fac_mat = _mat(mat_idx, spec.facade)
    roof_mat = _mat(mat_idx, spec.roof_mat or bld.ROOF_SLATE)
    copper_mat = _custom_mat(mat_idx, bld.ROOF_METAL, bld.ZWIEBEL_RGB)
    gold_mat = _custom_mat(mat_idx, bld.ROOF_METAL, (0.86, 0.72, 0.24))
    dial_mat = _custom_mat(mat_idx, bld.LANDMARK_DIAL, (0.98, 0.94, 0.78))
    trim_mat = _custom_mat(mat_idx, bld.STONE, (0.72, 0.70, 0.66))

    meta = getattr(spec, "lm_meta", None) or {}
    tt = meta.get("tower_type", "")
    steeple = meta.get("steeple") or "spire"
    r = _ccw_ring(ring)
    rad = math.sqrt(max(abs(bld._area2(r)) / 2.0 / math.pi, 1.0))
    _prism_ring(m, r, z0, z_eave, fac_mat, uv_scale=4.0)

    if not lite and tt in ("bell_tower", "clock"):
        _clock_dials_4face(m, c, u, min(hl, hw), z_eave - 2.2, min(hl, hw) * 0.7, dial_mat, trim_mat)

    if steeple == "onion":
        _onion_dome(m, c, rad * 1.04, z_eave, rad * 2.0, copper_mat, gold_mat, lite=lite)
    else:
        _cone(m, c, rad * 1.15, z_eave, max(2.5, rad * 2.2), max(4, min(12, len(r))), roof_mat)


def draw(m, spec, gmin: float, gmax: float, mat_idx, lite: bool = False) -> None:
    """Append watertight LOD0 (`lite=False`) or LOD1 (`lite=True`) landmark geometry to `m`."""
    import buildings as bld

    ring = _ccw_ring(spec.ring)
    if len(ring) < 3:
        return
    mh = float(getattr(spec, "min_h", 0.0) or 0.0)
    z0 = gmin - (bld.SKIRT_LITE_M if lite else bld.SKIRT_M) if mh <= 0.5 else bld.base_z(spec, gmin, gmax) + mh
    z_eave = bld.base_z(spec, gmin, gmax) + mh + float(spec.height or 6.0)
    if z_eave <= z0 + 0.5:
        return

    c, u, hl, hw = bld.oriented_box(ring)
    if getattr(spec, "across", False):
        u, hl, hw = np.array([-u[1], u[0]], dtype=np.float64), hw, hl
    v = np.array([-u[1], u[0]], dtype=np.float64)

    kind = getattr(spec, "lm_kind", None)
    if kind == "church":
        _draw_church(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "townhall":
        _draw_townhall(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind in ("castle", "palace", "ruins"):
        _draw_castle_palace_ruins(m, kind, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "fire_station":
        _draw_fire_station(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind in ("school", "hospital"):
        _draw_school_hospital(m, kind, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "train_station":
        _draw_train_station(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "sports_hall":
        _draw_sports_hall(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "stadium":
        _draw_stadium(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind in ("industrial", "hangar"):
        _draw_industrial_hangar(m, kind, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "farm":
        _draw_farm_barn(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "silo":
        _draw_silo(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "greenhouse":
        _draw_greenhouse(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)
    elif kind == "tower":
        _draw_tower(m, spec, ring, c, u, v, hl, hw, z0, z_eave, mat_idx, lite)


# ---------------------------------------------------------------------------
# Lightweight Skyline Silhouettes (40-84 verts per landmark)
# ---------------------------------------------------------------------------

def _sky_box_walls(m, c, u, v, hl: float, hw: float, z0: float, z1: float, mat, top_mat=None) -> None:
    pts = [c - u * hl - v * hw, c + u * hl - v * hw, c + u * hl + v * hw, c - u * hl + v * hw]
    uv = (0.5, 0.5)
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
               (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), uv, uv, uv, uv, mat)
    if top_mat is not None:
        m.quad((float(pts[0][0]), float(pts[0][1]), z1), (float(pts[1][0]), float(pts[1][1]), z1),
               (float(pts[2][0]), float(pts[2][1]), z1), (float(pts[3][0]), float(pts[3][1]), z1), uv, uv, uv, uv, top_mat)


def draw_skyline(m, spec, gmin: float, gmax: float, mat_idx, day: bool = False) -> None:
    """Append ultra-lightweight (~40-84 vertex) architectural silhouette to skyline mesh `m`."""
    import buildings as bld

    ring = _ccw_ring(spec.ring)
    if len(ring) < 3:
        return
    mh = float(getattr(spec, "min_h", 0.0) or 0.0)
    z0 = gmin - bld.SKIRT_LITE_M
    z1 = bld.base_z(spec, gmin, gmax) + mh + float(spec.height or 6.0)
    if z1 <= z0 + 0.5:
        return

    c, u, hl, hw = bld.oriented_box(ring)
    if getattr(spec, "across", False):
        u, hl, hw = np.array([-u[1], u[0]], dtype=np.float64), hw, hl
    v = np.array([-u[1], u[0]], dtype=np.float64)

    f = 1.0 + bld.JITTER * (2.0 * bld._hash01(spec.seed, "jit") - 1.0)
    mi = bld.MATERIALS.index(bld.MARBLE)
    ms = bld.MATERIALS.index(bld.SKY_WALL_DAY if day else bld.SKY_WALL)
    windows = spec.windows is not False
    wall = (ms if windows else mi, bld._sky_colour(spec.facade, f * bld.SKY_DAY_GAIN if day and windows else f))
    plain_wall = (mi, bld._sky_colour(spec.facade, f))
    roof = (mi, bld._sky_colour(spec.roof_mat or bld.ROOF_FLAT, f))
    uv = bld.SKY_UV

    kind = getattr(spec, "lm_kind", None)
    meta = getattr(spec, "lm_meta", None) or {}

    if kind == "silo":
        # 12-gon cylinder (48 verts) + 12-tri cone (36 verts) = 84 verts
        area = abs(bld._area2(ring)) / 2.0
        rad = math.sqrt(max(area / math.pi, 1.0))
        sr = _ngon_ring(c, rad, 12)
        for i in range(12):
            a, b = sr[i], sr[(i + 1) % 12]
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), uv, uv, uv, uv, plain_wall)
        cone_top = (float(c[0]), float(c[1]), z1 + (rad + 0.35) * dmath.tan(math.radians(30.0)))
        for i in range(12):
            a, b = sr[i], sr[(i + 1) % 12]
            m.tri((float(a[0]), float(a[1]), z1), (float(b[0]), float(b[1]), z1), cone_top, uv, uv, uv, roof)
        return

    if kind == "church":
        # 5-corner nave + apse (20 verts) + pitched roof (17 verts) + tower shaft (16 verts) + spire/onion (12-24 verts)
        if bld._hash01(spec.seed, "church_dir") < 0.5:
            u, v = -u, -v
        apse_r = min(hw * 0.78, hl * 0.28) if hl >= 8.0 else 0.0
        hl_n = max(2.5, hl - 0.5 * apse_r)
        cn = c - u * (0.5 * apse_r)
        # 5-vertex nave+apse footprint
        p5 = [
            cn - u * hl_n - v * hw,
            cn + u * hl_n - v * hw,
            cn + u * (hl_n + apse_r),
            cn + u * hl_n + v * hw,
            cn - u * hl_n + v * hw,
        ]
        for i in range(5):
            a, b = p5[i], p5[(i + 1) % 5]
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), uv, uv, uv, uv, plain_wall)
        zr = z1 + hw * dmath.tan(math.radians(float(spec.pitch or 48.0)))
        r_pt = cn + u * hl_n
        l_pt = cn - u * hl_n
        m.quad((float(p5[0][0]), float(p5[0][1]), z1), (float(p5[1][0]), float(p5[1][1]), z1),
               (float(r_pt[0]), float(r_pt[1]), zr), (float(l_pt[0]), float(l_pt[1]), zr), uv, uv, uv, uv, roof)
        m.quad((float(p5[3][0]), float(p5[3][1]), z1), (float(p5[4][0]), float(p5[4][1]), z1),
               (float(l_pt[0]), float(l_pt[1]), zr), (float(r_pt[0]), float(r_pt[1]), zr), uv, uv, uv, uv, roof)
        m.tri((float(p5[4][0]), float(p5[4][1]), z1), (float(p5[0][0]), float(p5[0][1]), z1),
              (float(l_pt[0]), float(l_pt[1]), zr), uv, uv, uv, plain_wall)
        m.tri((float(p5[1][0]), float(p5[1][1]), z1), (float(p5[2][0]), float(p5[2][1]), z1),
              (float(r_pt[0]), float(r_pt[1]), zr), uv, uv, uv, roof)
        m.tri((float(p5[2][0]), float(p5[2][1]), z1), (float(p5[3][0]), float(p5[3][1]), z1),
              (float(r_pt[0]), float(r_pt[1]), zr), uv, uv, uv, roof)
        steeple = getattr(spec, "steeple", None) or meta.get("steeple")
        if steeple:
            t_side = float(np.clip(min(hw, hl_n) * 0.92, 1.8, 3.2))
            t_pos = cn - u * max(0.0, hl_n - t_side * 1.05)
            z_top = zr + (max(8.0, 1.45 * float(spec.height or 8.0)) if steeple == "campanile" else 7.2)
            _sky_box_walls(m, t_pos, u, v, t_side, t_side, z1 - 0.5, z_top, plain_wall)
            if steeple == "onion":
                copper = (mi, tuple(int(round(255 * c_ * f)) for c_ in bld.ZWIEBEL_RGB) + (255,))
                r_o = t_side * 1.05
                oct_r = _ngon_ring(t_pos, r_o, 8)
                apex = (float(t_pos[0]), float(t_pos[1]), z_top + r_o * 2.2)
                for i in range(8):
                    a, b = oct_r[i], oct_r[(i + 1) % 8]
                    m.tri((float(a[0]), float(a[1]), z_top), (float(b[0]), float(b[1]), z_top), apex, uv, uv, uv, copper)
            else:
                rise_s = t_side * 0.6 if steeple == "campanile" else max(7.5, t_side * 4.8)
                slate_c = (mi, bld._sky_colour(f"{bld.ROOF_SLATE}|3", f)) if steeple != "campanile" else roof
                pts_t = [t_pos + u * sx * t_side + v * sy * t_side for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                apex = (float(t_pos[0]), float(t_pos[1]), z_top + rise_s)
                for i in range(4):
                    a, b = pts_t[i], pts_t[(i + 1) % 4]
                    m.tri((float(a[0]), float(a[1]), z_top), (float(b[0]), float(b[1]), z_top), apex, uv, uv, uv, slate_c)
        return

    if kind == "townhall":
        # Block (16) + roof (8) + 2 stepped gable silhouettes (8) + Dachreiter shaft (16) + 4-tri spire (12) = 60 verts
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall)
        zr = z1 + hw * dmath.tan(math.radians(float(spec.pitch or 44.0)))
        m.quad(tuple((c - u * hl - v * hw).tolist()) + (z1,), tuple((c + u * hl - v * hw).tolist()) + (z1,),
               tuple((c + u * hl).tolist()) + (zr,), tuple((c - u * hl).tolist()) + (zr,), uv, uv, uv, uv, roof)
        m.quad(tuple((c + u * hl + v * hw).tolist()) + (z1,), tuple((c - u * hl + v * hw).tolist()) + (z1,),
               tuple((c - u * hl).tolist()) + (zr,), tuple((c + u * hl).tolist()) + (zr,), uv, uv, uv, uv, roof)
        for sgn in (-1.0, 1.0):
            gc = c + u * (sgn * hl)
            pa, pb = gc - v * hw * 0.65, gc + v * hw * 0.65
            m.quad((float(pa[0]), float(pa[1]), z1), (float(pb[0]), float(pb[1]), z1),
                   (float(pb[0]), float(pb[1]), zr), (float(pa[0]), float(pa[1]), zr), uv, uv, uv, uv, plain_wall)
        ts = float(np.clip(min(hl, hw) * 0.22, 0.85, 1.65))
        _sky_box_walls(m, c, u, v, ts, ts, zr - 0.5, zr + 3.0, plain_wall)
        _cone(m, c, ts * 1.35, zr + 3.0, ts * 2.4, 4, roof, cap_bot=False)
        return

    if kind == "castle":
        # Main block (20) + 2 front/diagonal corner turret silhouettes (32 + 24? Use 2 3-sided turrets = 42 -> 62 verts)
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, plain_wall, top_mat=roof)
        tur_r = float(np.clip(min(hl, hw) * 0.26, 1.4, 3.0))
        tz = z1 + 3.4
        for sx, sy in ((-1.0, -1.0), (1.0, 1.0)):
            tc = c + u * (sx * max(0.5, hl - tur_r * 0.35)) + v * (sy * max(0.5, hw - tur_r * 0.35))
            tr = _ngon_ring(tc, tur_r, 3)
            for i in range(3):
                a, b = tr[i], tr[(i + 1) % 3]
                m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                       (float(b[0]), float(b[1]), tz), (float(a[0]), float(a[1]), tz), uv, uv, uv, uv, plain_wall)
            apex = (float(tc[0]), float(tc[1]), tz + tur_r * 1.8)
            for i in range(3):
                a, b = tr[i], tr[(i + 1) % 3]
                m.tri((float(a[0]), float(a[1]), tz), (float(b[0]), float(b[1]), tz), apex, uv, uv, uv, roof)
        return

    if kind == "hangar" or kind == "sports_hall":
        # Box walls (16) + 3-segment barrel roof (12 + 12 = 24) = 40 verts
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall)
        rise = max(1.2, hw * 0.24)
        ts = [-hw, -hw * 0.4, hw * 0.4, hw]
        zs = [z1 + rise * math.sqrt(max(0.0, 1.0 - dnp.sq(t / max(hw, 1e-4)))) for t in ts]
        for k in range(3):
            a0 = c + u * hl + v * ts[k]
            a1 = c + u * hl + v * ts[k + 1]
            b1 = c - u * hl + v * ts[k + 1]
            b0 = c - u * hl + v * ts[k]
            m.quad((float(a0[0]), float(a0[1]), zs[k]), (float(a1[0]), float(a1[1]), zs[k + 1]),
                   (float(b1[0]), float(b1[1]), zs[k + 1]), (float(b0[0]), float(b0[1]), zs[k]), uv, uv, uv, uv, roof)
        for sgn in (-1.0, 1.0):
            s = sgn * hl
            mid = c + u * s
            pts = [c + u * s + v * (sgn * t) for t in ts]
            for (p0, z_a), (p1, z_b) in zip(zip(pts[:-1], zs[:-1]), zip(pts[1:], zs[1:])):
                m.tri((float(mid[0]), float(mid[1]), z1), (float(p1[0]), float(p1[1]), z_b),
                      (float(p0[0]), float(p0[1]), z_a), uv, uv, uv, plain_wall)
        return

    if kind == "fire_station":
        # Block (20) + Schlauchturm (20) = 40 verts
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall, top_mat=roof)
        ht = float(np.clip(min(hl, hw) * 0.28, 1.15, 1.75))
        hc = c + u * max(0.0, hl - ht - 0.3) - v * max(0.0, hw - ht - 0.3)
        _sky_box_walls(m, hc, u, v, ht, ht, z1 - 0.3, z1 + 6.0, plain_wall, top_mat=roof)
        return

    if kind in ("industrial", "greenhouse") and (kind == "greenhouse" or meta.get("sawtooth", True)):
        # Block (16) + 2 sawtooth/Venlo bays (28) = 44 verts
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall)
        bay_l = hl
        saw_h = 2.0
        for bi in range(2):
            s0, s1 = -hl + bi * bay_l, -hl + (bi + 1) * bay_l
            a0, a1 = c + u * s0 - v * hw, c + u * s1 - v * hw
            b1, b0 = c + u * s1 + v * hw, c + u * s0 + v * hw
            m.quad((float(a0[0]), float(a0[1]), z1), (float(a1[0]), float(a1[1]), z1 + saw_h),
                   (float(b1[0]), float(b1[1]), z1 + saw_h), (float(b0[0]), float(b0[1]), z1), uv, uv, uv, uv, roof)
            m.quad((float(a1[0]), float(a1[1]), z1), (float(b1[0]), float(b1[1]), z1),
                   (float(b1[0]), float(b1[1]), z1 + saw_h), (float(a1[0]), float(a1[1]), z1 + saw_h), uv, uv, uv, uv, roof)
            m.tri((float(a0[0]), float(a0[1]), z1), (float(a1[0]), float(a1[1]), z1),
                  (float(a1[0]), float(a1[1]), z1 + saw_h), uv, uv, uv, plain_wall)
            m.tri((float(b1[0]), float(b1[1]), z1), (float(b0[0]), float(b0[1]), z1),
                  (float(b1[0]), float(b1[1]), z1 + saw_h), uv, uv, uv, plain_wall)
        return

    if kind == "tower":
        # 8-gon shaft (32) + 8-tri cone (24) = 56 verts
        rad = math.sqrt(max(abs(bld._area2(ring)) / 2.0 / math.pi, 1.0))
        sr = _ngon_ring(c, rad, 8)
        for i in range(8):
            a, b = sr[i], sr[(i + 1) % 8]
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), uv, uv, uv, uv, plain_wall)
        _cone(m, c, rad * 1.15, z1, max(2.5, rad * 2.2), 8, roof, cap_bot=False)
        return

    if kind == "stadium":
        # 8-sided bowl (32) + 2 floodlight towers (24) = 56 verts
        sr = np.array([c + u * (hl * dmath.cos(a)) + v * (hw * dmath.sin(a)) for a in np.linspace(0, 2 * math.pi, 8, endpoint=False)])
        for i in range(8):
            a, b = sr[i], sr[(i + 1) % 8]
            m.quad((float(a[0]), float(a[1]), z0), (float(b[0]), float(b[1]), z0),
                   (float(b[0]), float(b[1]), z1), (float(a[0]), float(a[1]), z1), uv, uv, uv, uv, plain_wall)
        m.poly([(float(p[0]), float(p[1]), z1) for p in sr], [uv] * 8, roof)
        for sx, sy in ((-1.0, -1.0), (1.0, 1.0)):
            tc = c + u * (sx * hl * 0.78) + v * (sy * hw * 0.78)
            tr = _ngon_ring(tc, 0.5, 3)
            for i in range(3):
                a, b = tr[i], tr[(i + 1) % 3]
                m.quad((float(a[0]), float(a[1]), z1), (float(b[0]), float(b[1]), z1),
                       (float(b[0]), float(b[1]), z1 + 14.0), (float(a[0]), float(a[1]), z1 + 14.0), uv, uv, uv, uv, roof)
        return

    if kind in ("palace", "train_station", "farm"):
        # Block (16) + pitched/mansard roof (14) + central cupola/risalit (16) = 46 verts
        _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall)
        zr = z1 + hw * dmath.tan(math.radians(float(spec.pitch or 34.0)))
        m.quad(tuple((c - u * hl - v * hw).tolist()) + (z1,), tuple((c + u * hl - v * hw).tolist()) + (z1,),
               tuple((c + u * hl).tolist()) + (zr,), tuple((c - u * hl).tolist()) + (zr,), uv, uv, uv, uv, roof)
        m.quad(tuple((c + u * hl + v * hw).tolist()) + (z1,), tuple((c - u * hl + v * hw).tolist()) + (z1,),
               tuple((c - u * hl).tolist()) + (zr,), tuple((c + u * hl).tolist()) + (zr,), uv, uv, uv, uv, roof)
        m.tri(tuple((c - u * hl + v * hw).tolist()) + (z1,), tuple((c - u * hl - v * hw).tolist()) + (z1,),
              tuple((c - u * hl).tolist()) + (zr,), uv, uv, uv, plain_wall)
        m.tri(tuple((c + u * hl - v * hw).tolist()) + (z1,), tuple((c + u * hl + v * hw).tolist()) + (z1,),
              tuple((c + u * hl).tolist()) + (zr,), uv, uv, uv, plain_wall)
        if kind == "palace":
            _cone(m, c, min(hl, hw) * 0.25, zr, 2.5, 4, roof, cap_bot=False)
        return

    # Fallback (ruins, school, hospital, generic industrial): block (20) + roof feature (20) = 40 verts
    _sky_box_walls(m, c, u, v, hl, hw, z0, z1, wall, top_mat=roof)
    if kind == "hospital":
        _sky_box_walls(m, c, u, v, min(3.5, hl * 0.5), min(3.5, hw * 0.5), z1, z1 + 0.4, plain_wall, top_mat=roof)
    elif kind == "ruins":
        _sky_box_walls(m, c - u * (hl * 0.35), u, v, hl * 0.3, hw * 0.9, z1, z1 + 2.2, plain_wall, top_mat=roof)
    else:
        _sky_box_walls(m, c, u, v, hl * 0.45, hw * 0.45, z1, z1 + 1.2, plain_wall, top_mat=roof)
