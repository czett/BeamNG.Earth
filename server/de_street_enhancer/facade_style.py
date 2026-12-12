"""Authentic German (`DE`) facade palettes, color grading, roof overhangs, and baked vertex-color depth.

Operates strictly inside Germany when `BNE_DE_STREET_IMMERSION` is enabled, keeping:
- Zero extra materials and zero extra draw calls (reuses `buildings.MATERIALS` + vertex colors)
- Zero extra collision triangles (`collision_mesh` stays untouched)
- Determinism keyed on `spec.seed` and geographic coordinates across near/far tiles.
"""

import colorsys
import hashlib
import json
import math
import numpy as np

import dmath
import dnp
import germany


# Regional German mineral plaster palettes (sRGB 0..1):
# Warm mineral whites (Altweiss / Kalkweiss), sandstone, muted ochre, stone-grey/greige, rare heritage accents.
DE_PLASTER_SOUTH = (
    (0.87, 0.85, 0.80),  # Altweiss
    (0.84, 0.81, 0.75),  # Kalkweiss warm
    (0.84, 0.77, 0.65),  # Sandstein hell
    (0.80, 0.72, 0.59),  # Sandstein warm
    (0.81, 0.69, 0.49),  # gedämpftes Ocker (Bavaria/Gruenderzeit)
    (0.77, 0.65, 0.47),  # Ocker warm
    (0.74, 0.72, 0.68),  # Steingrau hell
    (0.69, 0.67, 0.63),  # Greige
    (0.76, 0.61, 0.53),  # gedämpftes Terrakotta (heritage)
    (0.68, 0.71, 0.64),  # gedämpftes Salbei (heritage)
)

DE_PLASTER_EAST = (
    (0.86, 0.84, 0.80),  # Altweiss
    (0.82, 0.78, 0.71),  # Kalkputz warm
    (0.81, 0.74, 0.62),  # Elbsandstein
    (0.79, 0.68, 0.50),  # Gruenderzeit Ocker
    (0.73, 0.72, 0.69),  # Betongrau / Putz
    (0.66, 0.65, 0.62),  # Steingrau
    (0.75, 0.71, 0.65),  # Taupe hell
    (0.69, 0.71, 0.65),  # Salbeigrau
)

DE_PLASTER_NORTH = (
    (0.86, 0.84, 0.80),  # Altweiss
    (0.82, 0.79, 0.73),  # Kalkputz
    (0.78, 0.73, 0.64),  # Sandstein gedämpft
    (0.73, 0.72, 0.70),  # Steingrau
    (0.67, 0.66, 0.64),  # Schiefergrau hell
    (0.63, 0.61, 0.58),  # Taupe / Greige
    (0.76, 0.71, 0.65),  # Warmgrau
)

# Clinker / brick tints applied on `FACADE` BAND_BRICK (whose base texture mean is ~[0.63, 0.52, 0.48]).
DE_BRICK_TINTS = (
    (0.68, 0.46, 0.39),  # klassischer Klinker rotbraun
    (0.56, 0.37, 0.32),  # dunkler Ruhr-Klinker
    (0.75, 0.54, 0.44),  # norddeutscher Rotklinker
    (0.62, 0.42, 0.37),  # gebrannter Backstein
    (0.83, 0.72, 0.59),  # Gelbklinker / Sandklinker
)

# German commercial / retail / modern mineral tones (no pastel slop).
DE_COMMERCIAL_TINTS = (
    (0.84, 0.83, 0.80),  # mineral white
    (0.75, 0.74, 0.71),  # warm concrete grey
    (0.67, 0.67, 0.66),  # neutral stone grey
    (0.80, 0.76, 0.69),  # muted limestone
    (0.58, 0.59, 0.60),  # slate grey
)

DE_INDUSTRIAL_PANEL_TINTS = (
    (0.74, 0.74, 0.73),
    (0.64, 0.65, 0.66),
    (0.79, 0.77, 0.73),
    (0.56, 0.57, 0.58),
    (0.68, 0.65, 0.61),
)

DE_INDUSTRIAL_METAL_TINTS = (
    (0.68, 0.70, 0.72),  # galvanized / silver
    (0.52, 0.54, 0.57),  # anthracite steel
    (0.62, 0.60, 0.57),  # warm grey cladding
    (0.55, 0.60, 0.65),  # muted steel blue
    (0.60, 0.41, 0.38),  # muted oxide red
)

DE_OFFICE_GLASS_TINTS = (
    (0.88, 0.90, 0.92),  # silver neutral
    (0.72, 0.79, 0.86),  # cool steel blue
    (0.62, 0.64, 0.67),  # charcoal smoked glass
    (0.76, 0.83, 0.80),  # muted architectural green-grey
    (0.84, 0.78, 0.70),  # warm bronze glass
)

# Roof tints per material (clay tiles already have terracotta texture mean ~(0.625, 0.465, 0.361)).
DE_ROOF_TILE_TINTS = (
    (0.95, 0.91, 0.88),  # classic red clay Pfanne
    (0.88, 0.78, 0.72),  # warm aged terracotta
    (0.76, 0.67, 0.62),  # weathered brown-red clay
    (0.92, 0.84, 0.78),  # bright Biberschwanz clay
    (0.40, 0.39, 0.40),  # engobe anthracite Pfanne
    (0.30, 0.30, 0.32),  # dark slate-black Pfanne
)

DE_ROOF_SLATE_DARK_TINTS = (
    (0.96, 0.96, 0.98),  # natural dark slate
    (0.82, 0.83, 0.86),  # deep anthracite
    (1.12, 1.10, 1.08),  # weathered slate grey
)

DE_ROOF_FLAT_TINTS = (
    (0.74, 0.74, 0.73),  # gravel flat roof
    (0.56, 0.56, 0.58),  # dark bitumen
    (0.44, 0.44, 0.46),  # weathered tar felt
    (0.66, 0.64, 0.60),  # warm aggregate
)

DE_FARM_PALETTE = (
    (0.86, 0.83, 0.76),  # farmhouse limewash
    (0.82, 0.76, 0.63),  # warm ochre plaster
    (0.79, 0.72, 0.60),  # weathered sandstone
    (0.84, 0.80, 0.73),  # rural cream plaster
)

DE_SCHOOL_PALETTE = (
    (0.84, 0.82, 0.78),  # institutional mineral plaster
    (0.77, 0.76, 0.73),  # warm architectural concrete
    (0.81, 0.75, 0.66),  # muted sandstone
    (0.70, 0.71, 0.70),  # neutral stone grey
)

DE_CORNICE_RGB = (0.81, 0.80, 0.77)

# Eave / gable overhang constants (m)
OVERHANG_STANDARD_M = 0.34
OVERHANG_ALPINE_SOUTH_M = 0.38
OVERHANG_URBAN_M = 0.31
NEIGHBOR_FLUSH_M = 0.45
NEIGHBOR_CLEAR_M = 0.75

# Baked depth constants (Option B: near-only horizontal split + linear-light vertex colors)
SOCKEL_HEIGHT_M = 0.75
EAVE_AO_HEIGHT_M = 0.35

_EXCLUDE_MATS_CACHE: tuple[int, np.ndarray] | None = None
_BALCONY_TOKS_CACHE: tuple[int, tuple, tuple, tuple] | None = None

_ADAPT_SKIP_CLASSES = frozenset({
    "landmark", "ship", "pier", "pyramid", "elevator", "tank", "greenhouse", "mast",
    "bridge_part", "bridge_pier", "toll_booth",
})
_WOOD_FACADES = frozenset({"wood", "timber", "log", "wood_boards", "timber_framing"})
_CONCRETE_FACADES = frozenset({
    "concrete", "cement", "precast", "cement_block", "cinder_block", "concrete_block", "block",
})
_PITCHED_SHAPES = frozenset({
    "gabled", "hipped", "half-hipped", "pyramidal", "skillion", "gambrel", "mansard",
})


def _wall_exclude_mats_arr(bld) -> np.ndarray:
    global _EXCLUDE_MATS_CACHE
    mats = bld.MATERIALS
    if _EXCLUDE_MATS_CACHE is not None and _EXCLUDE_MATS_CACHE[0] == id(mats):
        return _EXCLUDE_MATS_CACHE[1]
    arr = np.array([
        mats.index(m)
        for m in (
            bld.ROOF_FLAT, bld.ROOF_SLATE, bld.ROOF_SHINGLE, bld.ROOF_METAL,
            bld.ROOF_TILES, bld.ROOF_SLATE_ROUND, bld.ROOF_SLATE_DARK, bld.ROOF_WOOD,
            bld.MARBLE, bld.SKY_WALL, bld.SKY_WALL_DAY,
            bld.LANDMARK_IRON, bld.LANDMARK_STONE, bld.LANDMARK_LAMP,
            bld.LANDMARK_FLOODLIT, bld.LANDMARK_DIAL,
        )
    ], dtype=np.int64)
    _EXCLUDE_MATS_CACHE = (id(mats), arr)
    return arr


def _h01(*parts) -> float:
    h = hashlib.blake2b("|".join(str(p) for p in parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") / float(1 << 64)


def _pick(seq, *seed_parts):
    return seq[int(_h01(*seed_parts) * len(seq)) % len(seq)]


def region_zone(lat: float | None, lon: float | None) -> str:
    """Coarse German architectural region: 'north_nw', 'central_east', or 'south'."""
    if lat is None or lon is None:
        return "central_east"
    la, lo = float(lat), float(lon)
    if (la >= 50.6 and lo <= 10.6) or la >= 52.8:
        return "north_nw"
    if la < 50.0:
        return "south"
    return "central_east"


def _soft_clamp_sat(s: float, max_sat: float, knee_ratio: float = 0.50) -> float:
    """Soft pigment gamut compression above `knee = knee_ratio * max_sat` toward `max_sat`."""
    if s <= 0.0 or max_sat <= 0.0:
        return 0.0
    knee = knee_ratio * max_sat
    if s <= knee:
        return s
    span = max(1e-6, max_sat - knee)
    return min(max_sat, knee + span * math.tanh((s - knee) / span))


def grade_wall_rgb(rgb: tuple[float, float, float], is_brick: bool = False) -> tuple[float, float, float]:
    """Soft-clamp bright/pastel/oversaturated mapped wall colors into an authentic German mineral palette."""
    r, g, b = (max(0.0, min(1.0, float(v))) for v in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    cool = 0.22 <= h <= 0.88
    max_sat = 0.42 if is_brick else (0.26 if cool else 0.36)
    s = _soft_clamp_sat(s, max_sat, knee_ratio=0.50)
    if is_brick:
        v = max(0.32, min(0.76, v))
    else:
        v = max(0.38, min(0.84, v))
    rr, gg, bb = colorsys.hsv_to_rgb(h, s, v)
    # Subtle warm mineral bias on near-neutral whites so pure RGB whites read like lime/mineral plaster.
    if not is_brick and s < 0.06 and v > 0.78:
        bb = max(0.0, bb * 0.965)
        gg = max(0.0, gg * 0.990)
    return (round(rr, 4), round(gg, 4), round(bb, 4))


def grade_roof_rgb(rgb: tuple[float, float, float], base_mat: str) -> tuple[float, float, float]:
    """Soft-clamp oversaturated/neon mapped or aerial-sampled roof colors."""
    import buildings as bld

    r, g, b = (max(0.0, min(1.25, float(v))) for v in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(min(r, 1.0), min(g, 1.0), min(b, 1.0))
    if base_mat == bld.ROOF_TILES:
        # Base texture is already warm terracotta; soft-clamp neon saturation while preserving tile tones.
        max_sat = 0.28
        v = max(0.28, min(0.68, v))
    elif base_mat in (bld.ROOF_SLATE_DARK, bld.ROOF_SLATE_ROUND):
        max_sat = 0.20
        v = max(0.22, min(0.88, v))
    else:
        cool = 0.20 <= h <= 0.88
        max_sat = 0.24 if cool else 0.42
        v = max(0.22, min(0.72, v))
    s = _soft_clamp_sat(s, max_sat, knee_ratio=0.50)
    rr, gg, bb = colorsys.hsv_to_rgb(h, s, v)
    return (round(rr, 4), round(gg, 4), round(bb, 4))


def is_de_spec(spec) -> bool:
    """True when `spec` belongs to an enhanced building inside Germany."""
    return bool(getattr(spec, "de_in", False))


def adapt_building(spec, attrs: dict, lat: float | None, lon: float | None):
    """Apply German architectural material classification and color grading in-place on `spec`."""
    import buildings as bld

    cls = (getattr(spec, "cls", None) or "").lower()
    if (
        cls in _ADAPT_SKIP_CLASSES
        or cls in bld.BRIDGE_CLASSES
        or cls in bld.CANOPY_CLASSES
        or getattr(spec, "fr_house", None)
        or getattr(spec, "deck", False)
    ):
        return spec

    de_in = attrs.get("_de_in")
    if de_in is False:
        return spec
    if de_in is None:
        if lat is None or lon is None or not germany.contains(float(lon), float(lat))[0]:
            return spec
    b_lat = attrs.get("_de_lat", lat)
    b_lon = attrs.get("_de_lon", lon)
    spec.de_in = True

    zone = region_zone(b_lat, b_lon)
    seed = getattr(spec, "seed", 0.5)
    # Extract explicit OSM/Overture house number when present.
    hn_val = attrs.get("addr:housenumber") or attrs.get("housenumber")
    if not hn_val and attrs.get("tags"):
        try:
            t_dict = attrs["tags"] if isinstance(attrs["tags"], dict) else json.loads(str(attrs["tags"]))
            if isinstance(t_dict, dict):
                hn_val = t_dict.get("addr:housenumber") or t_dict.get("housenumber")
        except Exception:
            hn_val = None
    if hn_val:
        s_hn = str(hn_val).strip()
        if s_hn and s_hn.lower() not in ("none", "null", "nan"):
            spec.de_hn = s_hn[:10]

    fm = str(attrs.get("facade_material") or "").strip().lower()
    fc_raw = attrs.get("facade_color")
    rmat = str(attrs.get("roof_material") or "").strip().lower()
    rc_raw = attrs.get("roof_color")
    floors = int(getattr(spec, "floors", 1) or 1)
    area = abs(bld._area2(np.asarray(spec.ring, np.float64)[:, :2])) / 2.0
    alpine = bool(attrs.get("_de_alpine", False))

    # --- 1. Facade material & palette ---
    cur_mat, cur_rgb = bld.LOOKS.get(spec.facade, (bld.FACADE, (0.85, 0.84, 0.80)))
    has_fc = bool(fc_raw and bld.parse_color(fc_raw) is not None)

    if has_fc:
        raw_fc = bld.facade_tone(bld.parse_color(fc_raw))
        graded = grade_wall_rgb(raw_fc, is_brick=(fm == "brick" or spec.band == bld.BAND_BRICK or cur_mat == bld.BRICK_WALL))
        spec.facade = bld.custom_look(cur_mat, bld.tex_tint(cur_mat, graded))
        if spec.wall is not None:
            spec.wall = spec.facade
    elif cls in ("garage", "garages") and not fm and not getattr(spec, "deck", False):
        # Small residential garages: clean precast concrete / rendered plaster (never barn red).
        if _h01(seed, "de_gar_mat") < 0.55:
            rgb = _pick(((0.76, 0.76, 0.75), (0.68, 0.68, 0.67), (0.82, 0.81, 0.78)), seed, "de_gar_c")
            spec.facade = bld.custom_look(bld.CONCRETE, rgb)
        else:
            rgb = _pick(((0.85, 0.84, 0.80), (0.79, 0.77, 0.72)), seed, "de_gar_s")
            spec.facade = bld.custom_look(bld.STUCCO, rgb)
        spec.wall = spec.facade
        spec.plain = True
        spec.windows = False
    elif cls == "carport" and not fm:
        if _h01(seed, "de_cp_mat") < 0.50:
            spec.facade = bld.custom_look(bld.METALWALL, _pick(((0.46, 0.48, 0.51), (0.66, 0.68, 0.70)), seed, "de_cp_m"))
        else:
            spec.facade = bld.custom_look(bld.SIDING, _pick(((0.46, 0.34, 0.25), (0.38, 0.29, 0.22)), seed, "de_cp_w"))
        spec.wall = spec.facade
        spec.plain = True
        spec.windows = False
    elif cls in ("school", "sports_hall") or getattr(spec, "de_clerestory", False):
        spec.de_clerestory = True
        spec.wall = None
        spec.plain = False
        spec.windows = True
        spec.band = bld.BAND_TALL if cls == "school" else bld.BAND_PANEL
        if zone == "north_nw" and _h01(seed, "de_sch_brick") < 0.45:
            spec.band = bld.BAND_BRICK
            spec.facade = bld.custom_look(bld.FACADE, _pick(DE_BRICK_TINTS, seed, "de_sch_b"))
        else:
            spec.facade = bld.custom_look(bld.FACADE, _pick(DE_SCHOOL_PALETTE, seed, "de_sch_p"))
    elif cls == "farm":
        # Farmhouse courtyard compound: warm limewash/ochre plaster or traditional brick.
        spec.wall = None
        spec.plain = False
        spec.windows = True
        if zone == "north_nw" and _h01(seed, "de_farm_brick") < 0.50:
            spec.band = bld.BAND_BRICK
            spec.facade = bld.custom_look(bld.FACADE, _pick(DE_BRICK_TINTS, seed, "de_farm_b"))
        else:
            spec.band = bld.BAND_SASH
            spec.facade = bld.custom_look(bld.FACADE, _pick(DE_FARM_PALETTE, seed, "de_farm_p"))
    elif (cls in bld.BARN_CLASSES or (cls in bld.SHED_CLASSES and area < 150.0)) and not fm:
        # Muted barns & sheds (avoid glaring primary colors)
        if cls in bld.BARN_CLASSES:
            rgb = _pick(((0.48, 0.32, 0.25), (0.44, 0.36, 0.28), (0.58, 0.54, 0.48)), seed, "de_barn")
        else:
            rgb = _pick(((0.66, 0.64, 0.60), (0.54, 0.48, 0.42), (0.74, 0.72, 0.68)), seed, "de_shed")
        spec.facade = bld.custom_look(cur_mat if cur_mat in (bld.SIDING, bld.STONE, bld.METALWALL) else bld.SIDING, rgb)
    elif cur_mat == bld.OFFICE:
        spec.facade = bld.custom_look(bld.OFFICE, _pick(DE_OFFICE_GLASS_TINTS, seed, "de_office"))
    elif cur_mat == bld.PANEL and not fm:
        spec.facade = bld.custom_look(bld.PANEL, _pick(DE_INDUSTRIAL_PANEL_TINTS, seed, "de_panel"))
    elif cur_mat == bld.METALWALL and (not fm or fm in ("metal", "steel", "corrugated_iron", "aluminium")):
        spec.facade = bld.custom_look(bld.METALWALL, _pick(DE_INDUSTRIAL_METAL_TINTS, seed, "de_metal"))
    elif fm in bld.STONE_FACADES or (cur_mat in (bld.STONE, bld.STONE_RUBBLE) and not (b_lat is not None and float(b_lat) < 47.8 and cls in (*bld.HOUSE_CLASSES, "yes", "", "residential"))):
        rgb = _pick(((0.80, 0.75, 0.66), (0.74, 0.71, 0.65), (0.70, 0.69, 0.67)), seed, "de_stone")
        spec.facade = bld.custom_look(cur_mat, rgb)
        if spec.wall is not None:
            spec.wall = spec.facade
    elif fm in _WOOD_FACADES:
        if zone == "central_east" and fm == "timber_framing" and floors <= 3 and area <= 400.0 and not getattr(spec, "shop", False):
            spec.de_fachwerk = True
            spec.wall = None
            spec.plain = False
            spec.windows = True
            spec.band = bld.BAND_SASH
            spec.facade = bld.custom_look(
                bld.FACADE,
                _pick(((0.87, 0.84, 0.78), (0.84, 0.80, 0.72), (0.85, 0.79, 0.68)), seed, "de_fw_plaster"),
            )
        else:
            spec.facade = bld.custom_look(bld.SIDING, _pick(((0.46, 0.34, 0.25), (0.38, 0.29, 0.22), (0.54, 0.49, 0.43)), seed, "de_wood"))
            if spec.wall is not None:
                spec.wall = spec.facade
            if (alpine or (b_lat is not None and float(b_lat) < 47.8)) and floors <= 3:
                spec.de_alpine = True
    elif fm in _CONCRETE_FACADES:
        spec.facade = bld.custom_look(cur_mat, _pick(DE_INDUSTRIAL_PANEL_TINTS, seed, "de_conc"))
        if spec.wall is not None:
            spec.wall = spec.facade
    elif fm == "brick":
        spec.band = bld.BAND_BRICK
        spec.wall = None
        spec.facade = bld.custom_look(bld.FACADE, _pick(DE_BRICK_TINTS, seed, "de_brick"))
    else:
        # Unmapped residential / commercial / urban building:
        # Broaden Alpine/Bavarian path (< 47.8 N) with whitewash plaster + dark timber balcony/gable,
        # Fachwerk in central_east (~18% deterministic share for small/historic buildings),
        # and strengthened Northern Klinker in north_nw (0.62 + brick gable ends for building=yes houses).
        is_alpine_zone = alpine or (b_lat is not None and float(b_lat) < 47.8)
        is_alpine_house = (
            is_alpine_zone
            and (cls in bld.HOUSE_CLASSES or cls in ("yes", "", "residential"))
            and floors <= 3
            and not getattr(spec, "shop", False)
        )
        ep = bld.era(attrs.get("_year"))
        is_fachwerk = (
            zone == "central_east"
            and floors <= 3
            and area <= 400.0
            and ep not in ("postwar", "new")
            and not getattr(spec, "shop", False)
            and cls not in _BALCONY_SKIP_CLS
            and cls not in ("apartments", "office", "commercial", "retail", "supermarket")
            and cur_mat not in (bld.OFFICE, bld.PANEL, bld.METALWALL)
            and _h01(seed, "de_fachwerk") < 0.18
        )
        if is_alpine_house:
            spec.de_alpine = True
            if cur_mat == bld.SIDING and (alpine or (b_lat is not None and float(b_lat) < 47.65)) and _h01(seed, "de_alpine_white") < 0.40:
                spec.facade = bld.custom_look(bld.SIDING, _pick(((0.48, 0.35, 0.26), (0.58, 0.51, 0.43)), seed, "de_chalet"))
                spec.wall = spec.facade
            else:
                spec.wall = None
                spec.plain = False
                spec.windows = True
                spec.band = bld.BAND_SASH
                spec.facade = bld.custom_look(
                    bld.FACADE,
                    _pick(((0.91, 0.90, 0.86), (0.88, 0.87, 0.82), (0.86, 0.84, 0.79)), seed, "de_alpine_plaster"),
                )
        elif is_fachwerk:
            spec.de_fachwerk = True
            spec.wall = None
            spec.plain = False
            spec.windows = True
            spec.band = bld.BAND_SASH
            spec.facade = bld.custom_look(
                bld.FACADE,
                _pick(((0.87, 0.84, 0.78), (0.84, 0.80, 0.72), (0.85, 0.79, 0.68)), seed, "de_fw_plaster"),
            )
        else:
            # Convert non-Alpine siding houses into crisp German plaster/brick FACADE.
            if cur_mat == bld.SIDING and spec.wall is not None:
                spec.wall = None
                spec.plain = False
                spec.windows = True
                spec.band = bld.BAND_SASH if _h01(seed, "de_win") < 0.7 else bld.BAND_TALL
            row_like = cls == "terrace" or int(attrs.get("_de_neighbours") or 0) >= 1
            base_brick = 0.62 if zone == "north_nw" else (0.30 if zone == "central_east" else 0.12)
            if row_like:
                base_brick *= 1.18
            elif cls in bld.HOUSE_CLASSES and not row_like:
                base_brick *= 0.80
            if ep == "old":
                base_brick *= 1.30
            elif ep in ("postwar", "new"):
                base_brick *= 0.65
            if spec.shop and floors <= 2 and cls in ("supermarket", "retail", "commercial"):
                base_brick *= 0.45
            brick_p = min(0.82, base_brick)
            use_brick = _h01(seed, "de_brick_pick") < brick_p and not (ep == "postwar" and floors >= 4)
            if use_brick and spec.band != bld.BAND_OFFICE:
                spec.band = bld.BAND_BRICK
                spec.wall = None
                spec.facade = bld.custom_look(bld.FACADE, _pick(DE_BRICK_TINTS, seed, "de_brick_c"))
            else:
                if spec.band == bld.BAND_BRICK:
                    spec.band = bld.BAND_SASH if floors <= 4 else bld.BAND_TALL
                if getattr(spec, "shop", False) or cls in ("retail", "commercial", "supermarket"):
                    pal = DE_COMMERCIAL_TINTS
                elif zone == "south":
                    pal = DE_PLASTER_SOUTH
                elif zone == "north_nw":
                    pal = DE_PLASTER_NORTH
                else:
                    pal = DE_PLASTER_EAST
                target_mat = bld.STUCCO if spec.wall is not None and cur_mat == bld.STUCCO else bld.FACADE
                spec.facade = bld.custom_look(target_mat, _pick(pal, seed, "de_plaster"))
                if spec.wall is not None:
                    spec.wall = spec.facade

    if (
        zone == "north_nw"
        and cls in ("yes", "", *bld.HOUSE_CLASSES)
        and not getattr(spec, "shop", False)
        and spec.roof in _PITCHED_SHAPES
    ):
        spec.de_brick_gables = bld.custom_look(bld.BRICK_WALL, _pick(DE_BRICK_TINTS, seed, "de_brick_gable"))

    # --- 2. Roof material & color grading ---
    rm_cur, rr_cur = bld.LOOKS.get(spec.roof_mat, (bld.ROOF_FLAT, (0.65, 0.65, 0.65)))
    has_rc = bool(rc_raw and bld.parse_color(rc_raw) is not None)
    if spec.roof == "flat":
        if has_rc:
            graded_r = grade_roof_rgb(bld.parse_color(rc_raw), rm_cur)
            spec.roof_mat = bld.custom_look(rm_cur, bld.tex_tint(rm_cur, graded_r))
        elif attrs.get("_roof_photo") is not None:
            graded_r = grade_roof_rgb(attrs["_roof_photo"], rm_cur)
            tint = bld.photo_tint(rm_cur, graded_r) or bld.tex_tint(rm_cur, graded_r)
            spec.roof_mat = bld.custom_look(rm_cur, tint)
        elif rm_cur == bld.ROOF_FLAT and not rmat:
            spec.roof_mat = bld.custom_look(bld.ROOF_FLAT, _pick(DE_ROOF_FLAT_TINTS, seed, "de_rflat"))
    elif spec.roof not in bld.DOME_ROOFS:
        if has_rc:
            graded_r = grade_roof_rgb(bld.parse_color(rc_raw), rm_cur)
            spec.roof_mat = bld.custom_look(rm_cur, bld.tex_tint(rm_cur, graded_r))
        elif attrs.get("_roof_photo") is not None:
            graded_r = grade_roof_rgb(attrs["_roof_photo"], rm_cur)
            tint = bld.photo_tint(rm_cur, graded_r) or bld.tex_tint(rm_cur, graded_r)
            spec.roof_mat = bld.custom_look(rm_cur, tint)
        elif not rmat and cls not in bld.BARN_CLASSES and cls not in bld.SHED_CLASSES:
            tile_share = 0.78 if zone == "south" else (0.58 if zone == "north_nw" else 0.68)
            if _h01(seed, "de_rtile") < tile_share:
                spec.roof_mat = bld.custom_look(bld.ROOF_TILES, _pick(DE_ROOF_TILE_TINTS, seed, "de_rtile_c"))
            else:
                slate_mat = bld.ROOF_SLATE_DARK if _h01(seed, "de_rslate") < 0.72 else bld.ROOF_SLATE_ROUND
                spec.roof_mat = bld.custom_look(
                    slate_mat,
                    _pick(DE_ROOF_SLATE_DARK_TINTS if slate_mat == bld.ROOF_SLATE_DARK else ((0.86, 0.86, 0.88), (0.70, 0.70, 0.73)),
                          seed, "de_rslate_c"),
                )

    # --- 3. 3-Zone Facade Archetype & Grammar Descriptor ---
    desc = compose_3zone_descriptor(spec, attrs, lat=b_lat, lon=b_lon)
    for k, v in desc.items():
        try:
            setattr(spec, k, v)
        except AttributeError:
            pass

    return spec


# ---------------------------------------------------------------------------
# Stage 2: German Architectural Archetype & 3-Zone Facade Grammar
# ---------------------------------------------------------------------------

ARCHETYPE_NAMES = (
    "ruhr_brick",
    "gruenderzeit",
    "postwar_50s",
    "panel_70s",
    "modern_plaster",
    "bavarian_timber",
    "commercial_hall",
    "landmark",
)

_ARCHETYPE_WALL_DEFAULTS = {
    "ruhr_brick": ((166, 114, 96), (144, 96, 82), (184, 134, 110), (196, 172, 142)),
    "gruenderzeit": ((214, 206, 188), (206, 184, 144), (218, 212, 198), (196, 186, 168)),
    "postwar_50s": ((208, 202, 190), (194, 188, 176), (182, 180, 174), (212, 202, 182)),
    "panel_70s": ((188, 188, 186), (168, 170, 172), (198, 194, 184), (156, 158, 162)),
    "modern_plaster": ((222, 219, 212), (204, 201, 194), (186, 184, 178), (214, 208, 196)),
    "bavarian_timber": ((228, 224, 214), (218, 212, 198), (138, 102, 72)),
    "commercial_hall": ((196, 196, 192), (168, 170, 172), (146, 150, 154)),
    "landmark": ((204, 196, 180), (184, 176, 164)),
}

_ARCHETYPE_PLINTH_RGB = {
    "ruhr_brick": (78, 72, 70),
    "gruenderzeit": (126, 120, 112),
    "postwar_50s": (118, 116, 112),
    "panel_70s": (112, 114, 116),
    "modern_plaster": (116, 116, 114),
    "bavarian_timber": (136, 132, 124),
    "commercial_hall": (96, 98, 102),
    "landmark": (122, 118, 112),
}

_ARCHETYPE_TRIM_RGB = {
    "ruhr_brick": (206, 198, 184),
    "gruenderzeit": (226, 220, 208),
    "postwar_50s": (214, 212, 206),
    "panel_70s": (196, 198, 198),
    "modern_plaster": (218, 216, 210),
    "bavarian_timber": (72, 48, 32),
    "commercial_hall": (76, 80, 86),
    "landmark": (212, 206, 194),
}


def _attr_tag(attrs: dict | None, *keys: str) -> str | None:
    if not attrs:
        return None
    for k in keys:
        val = attrs.get(k)
        if val is not None and str(val).strip():
            return str(val).strip().lower()
    tags = attrs.get("tags")
    if tags:
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except Exception:
                tags = None
        if isinstance(tags, dict):
            for k in keys:
                val = tags.get(k)
                if val is not None and str(val).strip():
                    return str(val).strip().lower()
    return None


def _footprint_depth_and_area(spec) -> tuple[float, float]:
    ring = getattr(spec, "ring", None)
    if ring is None:
        return (10.0, 100.0)
    try:
        arr = np.asarray(ring, dtype=np.float64)[:, :2]
    except Exception:
        return (10.0, 100.0)
    n = len(arr)
    if n < 3 or not np.isfinite(arr).all():
        return (10.0, 100.0)
    area = 0.5 * abs(float(np.sum(arr[:, 0] * np.roll(arr[:, 1], -1) - np.roll(arr[:, 0], -1) * arr[:, 1])))
    edges = np.roll(arr, -1, axis=0) - arr
    lens2 = edges[:, 0] ** 2 + edges[:, 1] ** 2
    idx = int(np.argmax(lens2))
    L = math.sqrt(float(lens2[idx]))
    if L < 1e-4:
        return (10.0, area)
    u = edges[idx] / L
    v = np.array([-u[1], u[0]], dtype=np.float64)
    pu = arr @ u
    pv = arr @ v
    depth = min(float(pu.max() - pu.min()), float(pv.max() - pv.min()))
    return (max(1.0, depth), area)


def _rgb01_to_255(rgb) -> tuple[int, int, int]:
    return (
        int(round(max(0.0, min(1.0, float(rgb[0]))) * 255.0)),
        int(round(max(0.0, min(1.0, float(rgb[1]))) * 255.0)),
        int(round(max(0.0, min(1.0, float(rgb[2]))) * 255.0)),
    )


def classify_archetype(
    spec,
    attrs: dict | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> str:
    """Classify a building into a German architectural archetype."""
    if getattr(spec, "lm_kind", None):
        return "landmark"

    cls = (getattr(spec, "cls", None) or "").strip().lower()
    if cls in ("landmark", "cathedral", "church", "chapel", "castle", "tower", "monument", "palace"):
        return "landmark"

    attrs = attrs or {}
    b_lat = attrs.get("_de_lat", lat)
    b_lon = attrs.get("_de_lon", lon)
    zone = region_zone(b_lat, b_lon)
    in_nrw = (
        b_lat is not None
        and b_lon is not None
        and 50.3 <= float(b_lat) <= 52.6
        and 5.8 <= float(b_lon) <= 9.5
    )

    floors = int(getattr(spec, "floors", 1) or 1)
    roof = (getattr(spec, "roof", None) or "").strip().lower()
    pitch = getattr(spec, "pitch", None)
    depth, area = _footprint_depth_and_area(spec)
    seed = getattr(spec, "seed", 0.5)
    is_shop = bool(getattr(spec, "shop", False))

    fm = _attr_tag(attrs, "facade_material", "building:material") or ""
    arch = _attr_tag(attrs, "building:architecture", "architecture") or ""
    year_raw = attrs.get("_year") or _attr_tag(attrs, "start_date", "building:year")
    year: int | None = None
    if year_raw is not None:
        try:
            year = int(str(year_raw).strip()[:4])
        except Exception:
            year = None

    try:
        import buildings as bld
        ep = bld.era(year_raw)
        cur_mat = bld.LOOKS.get(getattr(spec, "facade", None), (None, None))[0]
        is_brick = (
            fm == "brick"
            or getattr(spec, "band", None) == bld.BAND_BRICK
            or cur_mat == bld.BRICK_WALL
        )
        is_panel_mat = cur_mat in (bld.PANEL, bld.METALWALL)
        is_panel_only = cur_mat == bld.PANEL
    except Exception:
        ep = "old" if (year is not None and year < 1920) else ("postwar" if (year is not None and year < 1980) else ("new" if (year is not None and year >= 1995) else None))
        is_brick = fm == "brick" or getattr(spec, "band", None) == "brick"
        is_panel_mat = fm in _CONCRETE_FACADES or fm in ("metal", "steel")
        is_panel_only = fm in _CONCRETE_FACADES

    if cls in ("supermarket", "warehouse", "industrial", "hangar", "sports_hall", "shed", "garage", "garages", "carport"):
        return "commercial_hall"
    if (cls in ("retail", "commercial") or is_shop) and (
        (floors <= 2 and (roof == "flat" or area >= 250.0 or depth >= 18.0))
        or (is_panel_mat and floors <= 2)
    ):
        return "commercial_hall"
    if is_panel_mat and floors <= 2 and area >= 250.0:
        return "commercial_hall"

    if getattr(spec, "de_alpine", False) or attrs.get("_de_alpine"):
        return "bavarian_timber"
    if (zone == "south" or (b_lat is not None and float(b_lat) < 48.3)) and floors <= 3 and not is_shop:
        if fm in _WOOD_FACADES or (
            b_lat is not None
            and float(b_lat) < 47.9
            and cls in ("house", "detached", "semidetached_house", "residential", "yes", "", "cabin", "farm", "farmhouse")
        ):
            return "bavarian_timber"

    if arch in ("gruenderzeit", "gründerzeit", "wilhelminian", "historicism", "jugendstil", "art_nouveau", "neoclassical", "baroque"):
        return "gruenderzeit"
    if ((year is not None and year < 1920) or ep == "old") and floors >= 3 and not is_brick and cls not in ("industrial", "warehouse", "barn"):
        return "gruenderzeit"
    if floors >= 3 and roof in ("mansard", "gambrel") and not is_brick:
        return "gruenderzeit"
    if (
        floors >= 4
        and not is_brick
        and roof in _PITCHED_SHAPES
        and (pitch is None or float(pitch) >= 34.0)
        and ep not in ("postwar", "new")
        and cls not in ("industrial", "warehouse", "office")
    ):
        return "gruenderzeit"

    if arch in ("plattenbau", "panel", "brutalist"):
        return "panel_70s"
    if (fm in _CONCRETE_FACADES or is_panel_only) and floors >= 3:
        return "panel_70s"
    if (
        floors >= 5
        and roof == "flat"
        and not is_brick
        and ep != "old"
        and (year is None or 1958 <= year <= 1992)
        and cls in ("apartments", "residential", "yes", "", "dormitory", "office")
        and depth >= 10.0
    ):
        return "panel_70s"

    if is_brick:
        return "ruhr_brick"
    if (
        (in_nrw or zone == "north_nw")
        and roof in _PITCHED_SHAPES
        and floors <= 5
        and ep != "new"
        and cls in ("house", "detached", "semidetached_house", "terrace", "apartments", "residential", "yes", "", "farm")
        and _h01(seed, "de_brick_pick") < 0.62
    ):
        return "ruhr_brick"

    if (ep == "postwar" or (year is not None and 1945 <= year <= 1969)) and floors >= 2 and roof in _PITCHED_SHAPES:
        return "postwar_50s"
    row_like = cls == "terrace" or int(attrs.get("_de_neighbours") or 0) >= 1
    if floors in (2, 3, 4) and roof in _PITCHED_SHAPES and (row_like or cls in ("apartments", "terrace")) and ep != "new":
        return "postwar_50s"

    return "modern_plaster"


def compose_3zone_descriptor(
    spec,
    attrs: dict | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> dict:
    """Compute the 3-zone (plinth / ground-floor / upper-floors + cornice) descriptor for `spec`."""
    attrs = attrs or {}
    arch = classify_archetype(spec, attrs, lat=lat, lon=lon)
    floors = max(1, int(getattr(spec, "floors", 1) or 1))
    upper_floors = max(0, floors - 1)
    cls = (getattr(spec, "cls", None) or "").strip().lower()
    roof = (getattr(spec, "roof", None) or "").strip().lower()
    seed = getattr(spec, "seed", 0.5)
    is_shop = bool(getattr(spec, "shop", False)) or cls in ("retail", "supermarket", "commercial")

    if arch == "commercial_hall" or cls in ("warehouse", "industrial", "hangar", "sports_hall", "barn", "shed", "garage", "garages", "carport"):
        gf_mode = "hall"
    elif is_shop:
        gf_mode = "shopfront"
    else:
        gf_mode = "raised_residential"

    if gf_mode in ("hall", "shopfront") or arch == "landmark":
        plinth_h = 0.0
    elif arch == "gruenderzeit":
        plinth_h = round(0.65 + 0.10 * _h01(seed, "z3_plinth"), 3)
    elif arch == "ruhr_brick":
        plinth_h = round(0.55 + 0.10 * _h01(seed, "z3_plinth"), 3)
    else:
        plinth_h = round(0.45 + 0.12 * _h01(seed, "z3_plinth"), 3)

    if arch == "gruenderzeit":
        cornice_style = "gruenderzeit"
    elif arch == "bavarian_timber" or (arch == "postwar_50s" and roof in _PITCHED_SHAPES):
        cornice_style = "eave_frieze"
    elif (arch == "ruhr_brick" and floors >= 2) or (arch == "postwar_50s" and roof not in _PITCHED_SHAPES):
        cornice_style = "belt"
    elif arch in ("panel_70s", "commercial_hall") or (arch == "modern_plaster" and roof == "flat"):
        cornice_style = "box_parapet"
    elif roof in _PITCHED_SHAPES and floors >= 2:
        cornice_style = "eave_frieze"
    else:
        cornice_style = "none"

    wall_rgb = None
    facade_key = getattr(spec, "facade", None)
    if facade_key is not None:
        try:
            import buildings as bld
            look = bld.LOOKS.get(facade_key)
            if look is not None and len(look) >= 2:
                wall_rgb = _rgb01_to_255(look[1])
        except Exception:
            wall_rgb = None
    if wall_rgb is None:
        wall_rgb = _pick(_ARCHETYPE_WALL_DEFAULTS.get(arch, _ARCHETYPE_WALL_DEFAULTS["modern_plaster"]), seed, "z3_wall")

    plinth_rgb = _ARCHETYPE_PLINTH_RGB.get(arch, (116, 114, 110))
    trim_rgb = _ARCHETYPE_TRIM_RGB.get(arch, (214, 212, 206))

    return {
        "facade_archetype": arch,
        "plinth_h": plinth_h,
        "gf_mode": gf_mode,
        "upper_floors": upper_floors,
        "cornice_style": cornice_style,
        "wall_rgb": wall_rgb,
        "plinth_rgb": plinth_rgb,
        "trim_rgb": trim_rgb,
    }


# ---------------------------------------------------------------------------
# Neighbor-safe roof overhangs & polygon offsetting
# ---------------------------------------------------------------------------

def _seg_seg_dist2(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray) -> float:
    """Squared minimum distance between 2D segments AB and CD."""
    u = b - a
    v = d - c
    w = a - c
    a_ = float(np.dot(u, u))
    b_ = float(np.dot(u, v))
    c_ = float(np.dot(v, v))
    d_ = float(np.dot(u, w))
    e_ = float(np.dot(v, w))
    denom = a_ * c_ - b_ * b_
    sN, sD = 0.0, denom
    tN, tD = 0.0, denom
    if denom < 1e-12:
        sN, sD = 0.0, 1.0
        tN, tD = e_, c_
    else:
        sN = b_ * e_ - c_ * d_
        tN = a_ * e_ - b_ * d_
        if sN < 0.0:
            sN = 0.0
            tN = e_
            tD = c_
        elif sN > sD:
            sN = sD
            tN = e_ + b_
            tD = c_
    if tN < 0.0:
        tN = 0.0
        if -d_ < 0.0:
            sN = 0.0
        elif -d_ > a_:
            sN = sD
        else:
            sN = -d_
            sD = a_
    elif tN > tD:
        tN = tD
        if (-d_ + b_) < 0.0:
            sN = 0.0
        elif (-d_ + b_) > a_:
            sN = sD
        else:
            sN = -d_ + b_
            sD = a_
    sc = 0.0 if abs(sN) < 1e-12 else sN / sD
    tc = 0.0 if abs(tN) < 1e-12 else tN / tD
    dp = w + sc * u - tc * v
    return float(np.dot(dp, dp))


def default_overhang_m(spec) -> float:
    cls = (getattr(spec, "cls", None) or "").lower()
    if cls in {"shed", "garage", "garages", "carport"}:
        return 0.22
    if (getattr(spec, "pitch", None) or 32.0) <= 28.0:
        return OVERHANG_ALPINE_SOUTH_M
    return OVERHANG_STANDARD_M


def compute_roof_overhangs(items: list) -> None:
    """Compute safe per-edge roof overhangs (`spec.de_eaves`) checking neighbor building clearance."""
    import buildings as bld

    if not items:
        return

    entries: list[tuple[object, np.ndarray, tuple[float, float, float, float], float, float]] = []
    for spec, gmin, gmax in items:
        ring = np.asarray(bld.drawn_ring(spec), dtype=np.float64)[:, :2]
        if len(ring) < 3 or not np.isfinite(ring).all():
            continue
        if bld._area2(ring) < 0:
            ring = ring[::-1]
        z_bot = bld.base_z(spec, gmin, gmax) + float(spec.min_h or 0.0)
        z_top = z_bot + float(spec.height or 0.0) + 4.0
        bb = (float(ring[:, 0].min()), float(ring[:, 1].min()), float(ring[:, 0].max()), float(ring[:, 1].max()))
        entries.append((spec, ring, bb, z_bot, z_top))

    if not entries:
        return

    # Uniform grid index (16 m cells) for fast neighbor lookup.
    cell_m = 16.0
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, (_sp, _rg, (x0, y0, x1, y1), _zb, _zt) in enumerate(entries):
        gx0, gy0 = int(math.floor((x0 - 1.0) / cell_m)), int(math.floor((y0 - 1.0) / cell_m))
        gx1, gy1 = int(math.floor((x1 + 1.0) / cell_m)), int(math.floor((y1 + 1.0) / cell_m))
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((gx, gy), []).append(idx)

    for idx, (spec, ring, (x0, y0, x1, y1), z_bot, z_top) in enumerate(entries):
        if not is_de_spec(spec) or spec.roof not in _PITCHED_SHAPES:
            continue
        oh_max = default_overhang_m(spec)
        gx0, gy0 = int(math.floor((x0 - 1.0) / cell_m)), int(math.floor((y0 - 1.0) / cell_m))
        gx1, gy1 = int(math.floor((x1 + 1.0) / cell_m)), int(math.floor((y1 + 1.0) / cell_m))
        cand_ids: set[int] = set()
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                for j in grid.get((gx, gy), ()):
                    if j != idx:
                        cand_ids.add(j)

        n = len(ring)
        pad = 1.0
        neighbors = [
            (entries[j][1], entries[j][2])
            for j in cand_ids
            if not (
                entries[j][2][2] < x0 - pad
                or entries[j][2][0] > x1 + pad
                or entries[j][2][3] < y0 - pad
                or entries[j][2][1] > y1 + pad
                or entries[j][4] < z_bot
                or entries[j][3] > z_top
            )
        ]

        if not neighbors:
            spec.de_eaves = tuple([oh_max] * n)
            continue

        ohs: list[float] = []
        for k in range(n):
            a, b = ring[k], ring[(k + 1) % n]
            d = b - a
            L = float(math.hypot(d[0], d[1]))
            if L < 1e-4:
                ohs.append(0.0)
                continue
            d_u = d / L
            out = np.array([d_u[1], -d_u[0]], dtype=np.float64)
            ex0, ey0 = min(a[0], b[0]) - pad, min(a[1], b[1]) - pad
            ex1, ey1 = max(a[0], b[0]) + pad, max(a[1], b[1]) + pad
            blocked_inside = False
            # Probe slightly outside the edge for direct containment inside adjacent footprint
            for t_probe in (0.2, 0.5, 0.8):
                pt = a + d * t_probe + out * 0.22
                px_p, py_p = float(pt[0]), float(pt[1])
                for nb, (nx0, ny0, nx1, ny1) in neighbors:
                    if nx0 <= px_p <= nx1 and ny0 <= py_p <= ny1:
                        if bld._inside(nb, pt):
                            blocked_inside = True
                            break
                if blocked_inside:
                    break
            if blocked_inside:
                ohs.append(0.0)
                continue

            s_lo = min(0.08, 0.1 * L)
            s_hi = L - s_lo
            min_out = 99.0
            for nb, (nx0, ny0, nx1, ny1) in neighbors:
                if nx1 < ex0 or nx0 > ex1 or ny1 < ey0 or ny0 > ey1:
                    continue
                m = len(nb)
                rel = nb - a
                ss = rel @ d_u
                ts = rel @ out
                for p_i in range(m):
                    q_i = (p_i + 1) % m
                    s0_n, t0_n = float(ss[p_i]), float(ts[p_i])
                    s1_n, t1_n = float(ss[q_i]), float(ts[q_i])
                    if max(s0_n, s1_n) < s_lo or min(s0_n, s1_n) > s_hi:
                        continue
                    ds = s1_n - s0_n
                    u0, u1 = 0.0, 1.0
                    if abs(ds) > 1e-9:
                        ua, ub = (s_lo - s0_n) / ds, (s_hi - s0_n) / ds
                        if ua > ub:
                            ua, ub = ub, ua
                        u0, u1 = max(u0, ua), min(u1, ub)
                        if u0 > u1:
                            continue
                    ta = t0_n + u0 * (t1_n - t0_n)
                    tb = t0_n + u1 * (t1_n - t0_n)
                    if max(ta, tb) < -0.05:
                        continue
                    t_min = 0.0 if min(ta, tb) <= 0.0 else min(ta, tb)
                    if t_min < min_out:
                        min_out = t_min
            dist = min_out
            if dist < NEIGHBOR_FLUSH_M:
                ohs.append(0.0)
            elif dist < NEIGHBOR_CLEAR_M:
                frac = (dist - NEIGHBOR_FLUSH_M) / max(NEIGHBOR_CLEAR_M - NEIGHBOR_FLUSH_M, 1e-6)
                ohs.append(round(oh_max * frac * 0.85, 3))
            else:
                ohs.append(oh_max)
        spec.de_eaves = tuple(ohs)


def _segments_cross(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray) -> bool:
    def ccw(p1, p2, p3):
        return (p3[1] - p1[1]) * (p2[0] - p1[0]) > (p2[1] - p1[1]) * (p3[0] - p1[0])
    return (ccw(a, c, d) != ccw(b, c, d)) and (ccw(a, b, c) != ccw(a, b, d))


def offset_ring_safe(ring: np.ndarray, edge_oh: tuple[float, ...] | list[float]) -> np.ndarray | None:
    """Outward-offset counter-clockwise ring per edge; returns None if degenerate/self-intersecting."""
    import buildings as bld

    r = np.asarray(ring, dtype=np.float64)[:, :2]
    n = len(r)
    if n < 3 or len(edge_oh) != n or max(edge_oh) <= 1e-4:
        return None
    if bld._area2(r) < 0:
        r = r[::-1]
        edge_oh = list(edge_oh)[::-1]

    dirs = []
    norms = []
    for i in range(n):
        e = r[(i + 1) % n] - r[i]
        L = float(math.hypot(e[0], e[1]))
        if L < 1e-5:
            return None
        d = e / L
        dirs.append(d)
        norms.append(np.array([d[1], -d[0]], dtype=np.float64))

    pts = []
    for i in range(n):
        ip = (i - 1) % n
        oh_p, oh_c = float(edge_oh[ip]), float(edge_oh[i])
        if oh_p <= 1e-5 and oh_c <= 1e-5:
            pts.append(r[i].copy())
            continue
        dp, dc = dirs[ip], dirs[i]
        np_, nc = norms[ip], norms[i]
        p1 = r[i] + np_ * oh_p
        p2 = r[i] + nc * oh_c
        det = float(dp[0] * dc[1] - dp[1] * dc[0])
        if abs(det) > 0.15:
            diff = p2 - p1
            t = float((diff[0] * dc[1] - diff[1] * dc[0]) / det)
            q = p1 + dp * t
            max_miter = 2.2 * max(oh_p, oh_c)
            delta = q - r[i]
            dlen = float(math.hypot(delta[0], delta[1]))
            if dlen > max_miter and dlen > 1e-6:
                q = r[i] + delta * (max_miter / dlen)
            pts.append(q)
        else:
            pts.append(r[i] + 0.5 * (np_ * oh_p + nc * oh_c))

    out = np.asarray(pts, dtype=np.float64)
    if not np.isfinite(out).all() or bld._area2(out) < bld._area2(r) * 0.99:
        return None
    # Self-intersection check on non-adjacent edges
    for i in range(n):
        a, b = out[i], out[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _segments_cross(a, b, out[j], out[(j + 1) % n]):
                return None
    return out


# ---------------------------------------------------------------------------
# Option B: Near-only horizontal quad split + linear-space vertex depth AO
# ---------------------------------------------------------------------------

class _EdgeGroundSampler:
    """Precomputed footprint edge ground interpolator for a single building."""

    def __init__(self, spec, gmin: float, gmax: float):
        self.gmin = float(gmin)
        self.gmax = float(gmax)
        gr = getattr(spec, "gring", None)
        ring = np.asarray(spec.ring, dtype=np.float64)[:, :2]
        if gr is None or len(gr) != len(ring) or abs(self.gmax - self.gmin) < 0.04 or len(ring) < 3:
            self.valid = False
            return
        self.valid = True
        gr_arr = np.asarray(gr, dtype=np.float64)
        b = np.roll(ring, -1, axis=0)
        d = b - ring
        self.a = ring
        self.d = d
        self.l2 = np.maximum((d * d).sum(axis=1), 1e-9)
        self.gr = gr_arr
        self.dg = np.roll(gr_arr, -1) - gr_arr

    def sample(self, xy: np.ndarray) -> np.ndarray:
        if not self.valid:
            return np.full(len(xy), self.gmax, dtype=np.float64)
        diff = xy[:, None, :] - self.a[None, :, :]
        t = np.clip((diff * self.d[None, :, :]).sum(axis=2) / self.l2[None, :], 0.0, 1.0)
        proj = self.a[None, :, :] + t[:, :, None] * self.d[None, :, :]
        dist2 = ((xy[:, None, :] - proj) ** 2).sum(axis=2)
        ei = np.argmin(dist2, axis=1)
        ti = t[np.arange(len(xy)), ei]
        gz = self.gr[ei] + ti * self.dg[ei]
        return np.clip(gz, self.gmin, self.gmax)


def _ground_at_xy(spec, gmin: float, gmax: float, xy: np.ndarray) -> np.ndarray:
    """Interpolate local ground elevation at `(V, 2)` points from `spec.gring` edges, clamped to [gmin, gmax]."""
    return _EdgeGroundSampler(spec, gmin, gmax).sample(xy)


def bake_building_depth(
    mesh,
    spec,
    gmin: float,
    gmax: float,
    z_eave: float,
    lite: bool,
    mat_idx,
    de_detail=None,
) -> None:
    """Split vertical wall quads (Option B on near tiles) and bake Sockel + under-eave AO in linear light."""
    import buildings as bld
    import de_enhancer

    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    P, UV, T, M, C = mesh.raw_arrays()
    if not len(T):
        return

    ground_sampler = _EdgeGroundSampler(spec, gmin, gmax)

    wall_exclude_arr = _wall_exclude_mats_arr(bld)
    white_facade_mi = mat_idx["bne_bld_fac_white"][0]
    shop_mi = mat_idx[bld.SHOP][0]
    lobby_mi = mat_idx[bld.LOBBY][0]
    min_h = float(getattr(spec, "min_h", 0.0) or 0.0)
    has_ground_sockel = min_h <= 0.5

    # Step 1 (Option B, near-only): horizontally split vertical unshared 4-vertex wall quads
    # crossing `z_sockel = g_local + 0.75` or `z_ao = z_eave - 0.35`.
    # In `Mesh.quads`, every block from `building_walls_np` is pairs of triangles `[0,1,2],[0,2,3]`
    # on 4 consecutive unshared vertices.
    if not lite and len(T) >= 2 and len(P) >= 4:
        # Identify 4-vertex quad pairs: adjacent tris (2k, 2k+1) sharing v0 and v2, sequential v0..v3
        n_tri = len(T)
        # Fast vectorized check for consecutive quad-pairs starting at even indices where T = [v, v+1, v+2], [v, v+2, v+3]
        pair_n = n_tri // 2
        if pair_n > 0:
            t_even = T[0:2 * pair_n:2]
            t_odd = T[1:2 * pair_n:2]
            v0 = t_even[:, 0]
            m_even = M[0:2 * pair_n:2]
            is_wall_mat = ~np.isin(m_even, wall_exclude_arr)
            if spec.wall:
                is_wall_mat &= (m_even != white_facade_mi)
            is_seq_quad = (
                is_wall_mat
                & (v0 >= 0)
                & (v0 + 3 < len(P))
                & (t_even[:, 1] == v0 + 1)
                & (t_even[:, 2] == v0 + 2)
                & (t_odd[:, 0] == v0)
                & (t_odd[:, 1] == v0 + 2)
                & (t_odd[:, 2] == v0 + 3)
                & (m_even == M[1:2 * pair_n:2])
            )
            cand = np.flatnonzero(is_seq_quad)
            q_idx = np.empty(0, dtype=np.int64)
            if len(cand):
                vc = v0[cand]
                z0 = P[vc, 2]
                z1 = P[vc + 1, 2]
                z2 = P[vc + 2, 2]
                z3 = P[vc + 3, 2]
                is_vert = (
                    (np.abs(z0 - z1) < 1e-4)
                    & (np.abs(z2 - z3) < 1e-4)
                    & (z2 - z0 > 0.5)
                    & (np.abs(P[vc, 0] - P[vc + 3, 0]) < 1e-4)
                    & (np.abs(P[vc, 1] - P[vc + 3, 1]) < 1e-4)
                    & (np.abs(P[vc + 1, 0] - P[vc + 2, 0]) < 1e-4)
                    & (np.abs(P[vc + 1, 1] - P[vc + 2, 1]) < 1e-4)
                )
                q_idx = cand[is_vert]
            if len(q_idx):
                p_mid = 0.5 * (P[v0[q_idx], :2] + P[v0[q_idx] + 1, :2])
                g_local = ground_sampler.sample(p_mid)
                z_sockel_cuts = g_local + SOCKEL_HEIGHT_M
                z_eave_cut = float(z_eave) - EAVE_AO_HEIGHT_M

                extra_P, extra_UV, extra_C, extra_T, extra_M = [], [], [], [], []
                drop_pair = np.zeros(pair_n, dtype=bool)
                v_cursor = len(P)

                for j, qi in enumerate(q_idx.tolist()):
                    vb = int(v0[qi])
                    zb, zt = float(P[vb, 2]), float(P[vb + 2, 2])
                    cuts: list[float] = []
                    if has_ground_sockel:
                        zs = float(z_sockel_cuts[j])
                        if zb + 0.08 < zs < zt - 0.08:
                            cuts.append(zs)
                    if zb + 0.08 < z_eave_cut < zt - 0.08:
                        if not cuts or abs(z_eave_cut - cuts[-1]) > 0.08:
                            cuts.append(z_eave_cut)
                    if not cuts:
                        continue
                    cuts.sort()
                    drop_pair[qi] = True
                    z_levels = [zb] + cuts + [zt]
                    p_a, p_b = P[vb, :2], P[vb + 1, :2]
                    uv_a0, uv_b0 = UV[vb], UV[vb + 1]
                    uv_b1, uv_a1 = UV[vb + 2], UV[vb + 3]
                    c_row = C[vb]
                    mat_q = int(M[2 * qi])
                    span_z = zt - zb
                    for za_, zb_ in zip(z_levels[:-1], z_levels[1:]):
                        ta = (za_ - zb) / span_z
                        tb = (zb_ - zb) / span_z
                        extra_P.extend([
                            [p_a[0], p_a[1], za_],
                            [p_b[0], p_b[1], za_],
                            [p_b[0], p_b[1], zb_],
                            [p_a[0], p_a[1], zb_],
                        ])
                        extra_UV.extend([
                            uv_a0 + ta * (uv_a1 - uv_a0),
                            uv_b0 + ta * (uv_b1 - uv_b0),
                            uv_b0 + tb * (uv_b1 - uv_b0),
                            uv_a0 + tb * (uv_a1 - uv_a0),
                        ])
                        extra_C.extend([c_row, c_row, c_row, c_row])
                        extra_T.extend([
                            [v_cursor, v_cursor + 1, v_cursor + 2],
                            [v_cursor, v_cursor + 2, v_cursor + 3],
                        ])
                        extra_M.extend([mat_q, mat_q])
                        v_cursor += 4

                if extra_T:
                    keep_tri = np.ones(n_tri, dtype=bool)
                    dp_idx = np.flatnonzero(drop_pair)
                    keep_tri[2 * dp_idx] = False
                    keep_tri[2 * dp_idx + 1] = False
                    T = np.concatenate([T[keep_tri], np.asarray(extra_T, dtype=np.int64)])
                    M = np.concatenate([M[keep_tri], np.asarray(extra_M, dtype=np.int64)])
                    P = np.concatenate([P, np.asarray(extra_P, dtype=np.float64)])
                    UV = np.concatenate([UV, np.asarray(extra_UV, dtype=np.float64)])
                    C = np.concatenate([C, np.asarray(extra_C, dtype=np.uint8)])

    # Step 2: Identify wall & gable vertices via triangle normals and materials.
    v0 = P[T[:, 0]]
    n_vec = np.cross(P[T[:, 1]] - v0, P[T[:, 2]] - v0)
    n_len = np.linalg.norm(n_vec, axis=1)
    nz = np.abs(n_vec[:, 2]) / np.maximum(n_len, 1e-12)
    is_wall_tri = (nz < 0.35) & (~np.isin(M, wall_exclude_arr))
    if not is_wall_tri.any():
        mesh.set_raw_arrays(P, UV, T, M, C)
        return

    wall_verts = np.unique(T[is_wall_tri].ravel())
    win_mask = np.zeros(len(P), dtype=bool)
    if spec.wall:
        # Never darken laid-over white window frames in Sockel pass
        win_tris = is_wall_tri & (M == white_facade_mi)
        if win_tris.any():
            win_mask[T[win_tris]] = True

    # Check which vertices belong to shopfront/lobby materials (gentler base darkening)
    shop_tris = is_wall_tri & np.isin(M, [shop_mi, lobby_mi])
    shop_verts = np.zeros(len(P), dtype=bool)
    if shop_tris.any():
        shop_verts[np.unique(T[shop_tris].ravel())] = True

    # Identify vertices sitting at the bottom vs top of each wall triangle (so shared cut boundary
    # at z_g + 0.75 m can keep a crisp plinth-top edge on the lower band without darkening the upper band).
    pz = P[:, 2]
    pz_t = pz[T]
    tri_z_min = pz_t.min(axis=1)
    tri_z_max = pz_t.max(axis=1)
    is_sockel_band_tri = np.zeros(len(T), dtype=bool)
    if has_ground_sockel:
        tri_mid_xy = P[T, :2].mean(axis=1)
        tri_g = ground_sampler.sample(tri_mid_xy)
        is_sockel_band_tri = is_wall_tri & (tri_z_max <= tri_g + SOCKEL_HEIGHT_M + 0.08)
    sockel_band_verts = np.zeros(len(P), dtype=bool)
    if is_sockel_band_tri.any():
        sockel_band_verts[np.unique(T[is_sockel_band_tri].ravel())] = True

    # Convert wall vertex colors to linear light
    lin = np.power(C[wall_verts, :3].astype(np.float64) / 255.0, 2.2)
    pts_w = P[wall_verts]
    zw = pts_w[:, 2]
    gz = ground_sampler.sample(pts_w[:, :2])

    scale = np.ones((len(wall_verts), 3), dtype=np.float64)
    stone_blend = np.zeros(len(wall_verts), dtype=np.float64)

    # A) Ground Plinth / Sockel (0.0 m .. 0.75 m)
    if has_ground_sockel:
        h_above = zw - gz
        is_shop_v = shop_verts[wall_verts]
        is_sock_v = sockel_band_verts[wall_verts]

        # Foundation / below-ground skirt + lower Sockel (<= 0.75 m)
        low_mask = (h_above <= SOCKEL_HEIGHT_M + 0.03) & (is_sock_v | (h_above < SOCKEL_HEIGHT_M - 0.05))
        if low_mask.any():
            t = np.clip(h_above[low_mask] / SOCKEL_HEIGHT_M, 0.0, 1.0)
            # Linear-light darkening: 0.54 at 0.0 m -> 0.67 at 0.75 m (gentler on shopfronts)
            k_res = 0.54 + 0.13 * t
            k_shop = 0.80 + 0.14 * t
            k = np.where(is_shop_v[low_mask], k_shop, k_res)
            scale[low_mask] *= k[:, None]
            # Slight mineral grey-stone desaturation on residential/masonry Sockel
            stone_blend[low_mask] = np.where(is_shop_v[low_mask], 0.05, 0.35 * (1.0 - 0.3 * t))

        # Subtle splash/dirt transition right above Sockel cap (0.75 m .. 1.35 m) on upper wall band
        splash_mask = (~low_mask) & (h_above >= SOCKEL_HEIGHT_M - 0.03) & (h_above <= SOCKEL_HEIGHT_M + 0.65)
        if splash_mask.any():
            u = np.clip((h_above[splash_mask] - SOCKEL_HEIGHT_M) / 0.65, 0.0, 1.0)
            k = np.where(is_shop_v[splash_mask], 0.95 + 0.05 * u, 0.90 + 0.10 * u)
            scale[splash_mask] *= k[:, None]

    # Identify wall quads that sit directly underneath a gable triangle above z_eave so we don't
    # paint a dark horizontal eave-AO stripe across the middle of a continuous gable-end masonry wall.
    gable_tris = is_wall_tri & (tri_z_max > float(z_eave) + 0.15)
    gable_xy_segs: list[tuple[np.ndarray, np.ndarray]] = []
    if gable_tris.any():
        for tri in T[gable_tris]:
            pts_t = P[tri]
            base_pts = pts_t[np.abs(pts_t[:, 2] - float(z_eave)) < 0.15]
            if len(base_pts) >= 2:
                gable_xy_segs.append((base_pts[0, :2], base_pts[1, :2]))

    # B) Under-Eave Ambient Occlusion (top 0.35 m below z_eave) & gable rake darkening
    eave_lo = float(z_eave) - EAVE_AO_HEIGHT_M
    ao_min = 0.72 if spec.roof != "flat" else 0.78
    eave_mask = (zw >= eave_lo) & (zw <= float(z_eave) + 0.03)
    if eave_mask.any() and gable_xy_segs:
        eave_idx = np.flatnonzero(eave_mask)
        eave_xy = pts_w[eave_idx, :2]  # (K, 2)
        ga = np.asarray([s[0] for s in gable_xy_segs], dtype=np.float64)  # (S, 2)
        gb = np.asarray([s[1] for s in gable_xy_segs], dtype=np.float64)  # (S, 2)
        ab = gb - ga
        l2 = (ab * ab).sum(axis=1)
        valid_s = l2 >= 1e-4
        if valid_s.any():
            ga_v, ab_v, l2_v = ga[valid_s], ab[valid_s], l2[valid_s]
            diff = eave_xy[:, None, :] - ga_v[None, :, :]
            t_seg = (diff * ab_v[None, :, :]).sum(axis=2) / l2_v[None, :]
            in_span = (t_seg >= -0.05) & (t_seg <= 1.05)
            proj = ga_v[None, :, :] + np.clip(t_seg, 0.0, 1.0)[:, :, None] * ab_v[None, :, :]
            d2 = ((eave_xy[:, None, :] - proj) ** 2).sum(axis=2)
            on_base = (in_span & (d2 < 0.0625)).any(axis=1)  # 0.25^2 = 0.0625
            eave_mask[eave_idx[on_base]] = False
    if eave_mask.any():
        v_t = np.clip((zw[eave_mask] - eave_lo) / EAVE_AO_HEIGHT_M, 0.0, 1.0)
        k_eave = 1.0 - (1.0 - ao_min) * v_t
        scale[eave_mask] *= k_eave[:, None]

    # Gable triangles above z_eave: keep base continuous (~0.98) and shade apex/rake subtly under bargeboard (~0.78)
    gable_mask = zw > float(z_eave) + 0.03
    if gable_mask.any():
        z_max_g = max(float(zw[gable_mask].max()), float(z_eave) + 1.0)
        gt = np.clip((zw[gable_mask] - float(z_eave)) / (z_max_g - float(z_eave)), 0.0, 1.0)
        k_gab = 0.98 - 0.20 * gt
        scale[gable_mask] *= k_gab[:, None]

    skip_mask = win_mask[wall_verts]
    if skip_mask.any():
        scale[skip_mask] = 1.0
        stone_blend[skip_mask] = 0.0

    # Apply mineral stone tint blend + brightness modulation in linear light
    if (stone_blend > 0).any():
        lum = 0.2126 * lin[:, 0] + 0.7152 * lin[:, 1] + 0.0722 * lin[:, 2]
        stone_col = np.column_stack([lum * 0.96, lum * 0.94, lum * 0.90])
        lin = lin * (1.0 - stone_blend[:, None]) + stone_col * stone_blend[:, None]
    lin = np.clip(lin * scale, 0.0, 1.0)

    C = C.copy()
    C[wall_verts, :3] = np.clip(np.round(np.power(lin, 1.0 / 2.2) * 255.0), 0, 255).astype(np.uint8)
    mesh.set_raw_arrays(P, UV, T, M, C)
    if not lite:
        _add_entrance_canopy_and_balconies(mesh, spec, gmin, gmax, z_eave, mat_idx, level=level, fast_pass=fast_pass)
        _add_clerestory_windows(mesh, spec, gmin, gmax, z_eave, level=level, fast_pass=fast_pass)
        _add_fachwerk_and_alpine_timber(mesh, spec, gmin, gmax, z_eave)
        _add_de_roof_details(mesh, spec, z_eave, mat_idx, level=level, fast_pass=fast_pass)


_BALCONY_SKIP_CLS = frozenset({
    "industrial", "warehouse", "garage", "garages", "shed", "barn", "farm_auxiliary",
    "stable", "cowshed", "church", "chapel", "cathedral", "commercial", "retail",
    "supermarket", "kiosk", "greenhouse", "hangar",
})
_PLAIN_UV = ((0.002, 0.995), (0.012, 0.995), (0.012, 0.999), (0.002, 0.999))


def _add_box_prism(mesh, center: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray, axis_z: np.ndarray,
                   hx: float, hy: float, hz: float, mat_token, skip_bottom: bool = False,
                   uv: tuple | None = None) -> None:
    """Append a watertight closed 6-face prism (or 5-face flush prism) to `buildings.Mesh` (`CCW` outward normals)."""
    ex = axis_x * hx
    ey = axis_y * hy
    ez = axis_z * hz
    uv = uv or ((0.05, 0.05), (0.95, 0.05), (0.95, 0.95), (0.05, 0.95))

    # Front (+Y), Back (-Y), Right (+X), Left (-X), Top (+Z), Bottom (-Z)
    fc = center + ey
    mesh.quad(fc - ex - ez, fc + ex - ez, fc + ex + ez, fc - ex + ez, *uv, mat_token)
    bc = center - ey
    mesh.quad(bc + ex - ez, bc - ex - ez, bc - ex + ez, bc + ex + ez, *uv, mat_token)
    rc = center + ex
    mesh.quad(rc + ey - ez, rc - ey - ez, rc - ey + ez, rc + ey + ez, *uv, mat_token)
    lc = center - ex
    mesh.quad(lc - ey - ez, lc + ey - ez, lc + ey + ez, lc - ey + ez, *uv, mat_token)
    tc = center + ez
    mesh.quad(tc - ex + ey, tc + ex + ey, tc + ex - ey, tc - ex - ey, *uv, mat_token)
    if not skip_bottom:
        dc = center - ez
        mesh.quad(dc - ex - ey, dc + ex - ey, dc + ex + ey, dc - ex + ey, *uv, mat_token)


def _add_entrance_canopy_and_balconies(
    mesh,
    spec,
    gmin: float,
    gmax: float,
    z_eave: float,
    mat_idx,
    level: str = "medium",
    fast_pass: bool = False,
) -> None:
    """Append batched 3D glass/metal entrance canopies (`Vordächer`) and residential balconies (`Balkone`)."""
    import buildings as bld

    if getattr(spec, "lm_kind", None):
        return
    if getattr(spec, "portal", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
        return
    if (getattr(spec, "min_h", 0.0) or 0.0) > 0.5:
        return
    if getattr(spec, "shop", False) or getattr(spec, "plain", False):
        return
    cls = (getattr(spec, "cls", None) or "").lower()
    if cls in _BALCONY_SKIP_CLS:
        return

    ring = bld.drawn_ring(spec)
    n_edges = len(ring)
    if n_edges < 3:
        return

    # Vertex budget guard against `buildings.VERTS_MAX` (65535).
    if mesh.n > 44000:
        return

    global _BALCONY_TOKS_CACHE
    mats = bld.MATERIALS
    if _BALCONY_TOKS_CACHE is not None and _BALCONY_TOKS_CACHE[0] == id(mats):
        _, glass_tok, steel_tok, conc_tok = _BALCONY_TOKS_CACHE
    else:
        try:
            glass_tok = (mats.index(bld.GLASSHOUSE), (184, 214, 232, 255))
            steel_tok = (mats.index(bld.METALWALL), (54, 58, 64, 255))
            conc_tok = (mats.index(bld.CONCRETE), (206, 208, 204, 255))
        except ValueError:
            return
        _BALCONY_TOKS_CACHE = (id(mats), glass_tok, steel_tok, conc_tok)

    eaves = getattr(spec, "de_eaves", None)
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    sign_out = 1.0 if bld._area2(ring) > 0 else -1.0

    # 1. Entrance Canopy (`Vordach`) above `spec.door`
    door = getattr(spec, "door", None)
    floors = int(getattr(spec, "floors", 1) or 1)
    if door is not None and not getattr(spec, "porch", False) and floors <= 5:
        edge_i, along_d = int(door[0]), float(door[1])
        if 0 <= edge_i < n_edges and (eaves is None or eaves[edge_i] > 0.15):
            a, b = ring[edge_i], ring[(edge_i + 1) % n_edges]
            L = float(math.hypot(*(b - a)))
            if L >= 3.2:
                d_u = (b - a) / L
                out = np.array([d_u[1], -d_u[0]], dtype=np.float64) * sign_out
                ax = np.array([d_u[0], d_u[1], 0.0], dtype=np.float64)
                ay = np.array([out[0], out[1], 0.0], dtype=np.float64)
                door_g = bld.door_ground(spec, edge_i, along_d, gmax)
                z_can = door_g + 2.46
                if z_can + 0.25 < z_eave:
                    c_xy = a + d_u * float(np.clip(along_d, 1.2, L - 1.2))
                    # Glass canopy pane (1.80 m wide x 0.90 m deep)
                    c_pane = np.array([c_xy[0] + ay[0] * 0.46, c_xy[1] + ay[1] * 0.46, z_can], dtype=np.float64)
                    _add_box_prism(mesh, c_pane, ax, ay, axis_z, 0.90, 0.45, 0.024, glass_tok)
                    # Two cantilevered dark anthracite support arms
                    for sx in (-0.72, 0.72):
                        c_arm = np.array([c_xy[0] + ax[0] * sx + ay[0] * 0.44, c_xy[1] + ax[1] * sx + ay[1] * 0.44, z_can - 0.04], dtype=np.float64)
                        _add_box_prism(mesh, c_arm, ax, ay, axis_z, 0.03, 0.43, 0.025, steel_tok)

    # 2. Residential Balconies (`Balkone`) on upper floors (2 <= floors <= 5, or <= 8 for apartments)
    if level == "low" or fast_pass:
        return
    area = abs(bld._area2(ring)) / 2.0
    max_bal_floors = 8 if cls == "apartments" else 5
    if not (2 <= floors <= max_bal_floors) or area < 55.0 or mesh.n > 38000:
        return

    street_edges = set(int(e) for e in (getattr(spec, "street", None) or ()))
    if getattr(spec, "front", None) is not None:
        street_edges.add(int(spec.front))
    if door is not None:
        street_edges.add(int(door[0]))
    if not street_edges and area < 75.0 and cls != "apartments":
        return

    floor_h = float(getattr(spec, "floor_h", 2.8) or 2.8)
    base_z = bld.base_z(spec, gmin, gmax)
    cand_edges: list[tuple[float, int]] = []
    for ei in range(n_edges):
        if eaves is not None and eaves[ei] < 0.25:
            continue
        if street_edges and ei not in street_edges and cls != "apartments":
            continue
        a, b = ring[ei], ring[(ei + 1) % n_edges]
        L = float(math.hypot(*(b - a)))
        if L >= 5.2:
            # Prefer front door edge or long primary street-facing facades
            score = L + (4.0 if (door is not None and ei == door[0]) else 0.0)
            cand_edges.append((score, ei))
    if not cand_edges:
        return

    cand_edges.sort(reverse=True)
    if cls == "apartments":
        max_stacks = 2 if level == "medium" else 3
    else:
        max_stacks = 1 if level == "medium" else (2 if street_edges else 1)
    chosen = [ei for _sc, ei in cand_edges[:max_stacks]]
    bal_w = 2.8
    bal_d = 1.05

    is_alpine = bool(getattr(spec, "de_alpine", False))
    timber_tok = (mats.index(bld.FACADE), (64, 42, 26, 255))

    for ei in chosen:
        a, b = ring[ei], ring[(ei + 1) % n_edges]
        L = float(math.hypot(*(b - a)))
        d_u = (b - a) / L
        out = np.array([d_u[1], -d_u[0]], dtype=np.float64) * sign_out
        ax = np.array([d_u[0], d_u[1], 0.0], dtype=np.float64)
        ay = np.array([out[0], out[1], 0.0], dtype=np.float64)
        c_mid = (a + b) * 0.5

        for fl in range(1, floors):
            if mesh.n + 240 > 46000:
                return
            slab_z = base_z + fl * floor_h - 0.08
            if slab_z + 1.15 >= z_eave - 0.10:
                continue
            deck_tok = timber_tok if is_alpine else conc_tok
            bal_tok = timber_tok if is_alpine else glass_tok
            rail_tok = timber_tok if is_alpine else steel_tok
            b_uv = _PLAIN_UV if is_alpine else None
            # Concrete (or alpine dark-timber) deck slab
            c_deck = np.array([c_mid[0] + ay[0] * (bal_d * 0.5), c_mid[1] + ay[1] * (bal_d * 0.5), slab_z], dtype=np.float64)
            _add_box_prism(mesh, c_deck, ax, ay, axis_z, bal_w * 0.5, bal_d * 0.5, 0.07, deck_tok, uv=b_uv)

            rail_z = slab_z + 0.55
            top_z = slab_z + 1.04
            # Frosted glass (or carved dark-timber) front balustrade + side rail bars
            c_front_g = np.array([c_mid[0] + ay[0] * (bal_d - 0.04), c_mid[1] + ay[1] * (bal_d - 0.04), rail_z], dtype=np.float64)
            _add_box_prism(mesh, c_front_g, ax, ay, axis_z, bal_w * 0.5 - 0.05, 0.020 if is_alpine else 0.015, 0.42, bal_tok, uv=b_uv)
            # Top handrail (front + 2 sides)
            c_top_f = np.array([c_mid[0] + ay[0] * (bal_d - 0.03), c_mid[1] + ay[1] * (bal_d - 0.03), top_z], dtype=np.float64)
            _add_box_prism(mesh, c_top_f, ax, ay, axis_z, bal_w * 0.5, 0.030 if is_alpine else 0.025, 0.030 if is_alpine else 0.025, rail_tok, uv=b_uv)
            for sx in (-1.0, 1.0):
                c_side_r = np.array([
                    c_mid[0] + ax[0] * (sx * (bal_w * 0.5 - 0.025)) + ay[0] * (bal_d * 0.5),
                    c_mid[1] + ax[1] * (sx * (bal_w * 0.5 - 0.025)) + ay[1] * (bal_d * 0.5),
                    top_z,
                ], dtype=np.float64)
                _add_box_prism(mesh, c_side_r, ax, ay, axis_z, 0.025, bal_d * 0.5, 0.025, rail_tok, uv=b_uv)
                c_post = np.array([
                    c_mid[0] + ax[0] * (sx * (bal_w * 0.5 - 0.03)) + ay[0] * (bal_d - 0.03),
                    c_mid[1] + ax[1] * (sx * (bal_w * 0.5 - 0.03)) + ay[1] * (bal_d - 0.03),
                    rail_z,
                ], dtype=np.float64)
                _add_box_prism(mesh, c_post, ax, ay, axis_z, 0.025, 0.025, 0.50, rail_tok, uv=b_uv)


def _add_clerestory_windows(
    mesh,
    spec,
    gmin: float,
    gmax: float,
    z_eave: float,
    level: str = "medium",
    fast_pass: bool = False,
) -> None:
    """Append high clerestory glazing ribbons on schools and sports halls."""
    import buildings as bld

    if getattr(spec, "lm_kind", None):
        return
    if fast_pass or mesh.n > 46000:
        return
    cls = (getattr(spec, "cls", None) or "").lower()
    if cls not in ("school", "sports_hall") and not getattr(spec, "de_clerestory", False):
        return
    base_z = bld.base_z(spec, gmin, gmax) + float(getattr(spec, "min_h", 0.0) or 0.0)
    if z_eave - base_z < 3.6:
        return
    ring = bld.drawn_ring(spec)
    n_edges = len(ring)
    if n_edges < 3:
        return
    mats = bld.MATERIALS
    try:
        glass_tok = (mats.index(bld.GLASSHOUSE), (168, 202, 224, 255))
        mullion_tok = (mats.index(bld.METALWALL), (52, 56, 62, 255))
    except ValueError:
        return

    sign_out = 1.0 if bld._area2(ring) > 0 else -1.0
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    z_mid = z_eave - 0.72
    half_h = 0.40
    for ei in range(n_edges):
        a, b = ring[ei], ring[(ei + 1) % n_edges]
        L = float(math.hypot(*(b - a)))
        if L < 6.0:
            continue
        d_u = (b - a) / L
        out = np.array([d_u[1], -d_u[0]], dtype=np.float64) * sign_out
        ax = np.array([d_u[0], d_u[1], 0.0], dtype=np.float64)
        ay = np.array([out[0], out[1], 0.0], dtype=np.float64)
        span = min(L - 1.6, max(4.0, L * 0.72))
        c_xy = 0.5 * (a + b)
        c_glass = np.array([c_xy[0] + ay[0] * 0.035, c_xy[1] + ay[1] * 0.035, z_mid], dtype=np.float64)
        _add_box_prism(mesh, c_glass, ax, ay, axis_z, span * 0.5, 0.035, half_h, glass_tok, skip_bottom=True)
        # Top and bottom aluminum mullions
        for sz in (-half_h - 0.025, half_h + 0.025):
            c_m = np.array([c_xy[0] + ay[0] * 0.04, c_xy[1] + ay[1] * 0.04, z_mid + sz], dtype=np.float64)
            _add_box_prism(mesh, c_m, ax, ay, axis_z, span * 0.5 + 0.04, 0.04, 0.03, mullion_tok, skip_bottom=True)


def _add_fachwerk_and_alpine_timber(mesh, spec, gmin: float, gmax: float, z_eave: float) -> None:
    """Emit dark-timber Fachwerk beams (`de_fachwerk`) or Alpine gable timber trim (`de_alpine`) using existing FACADE material (0 extra draw calls)."""
    import buildings as bld

    is_fw = bool(getattr(spec, "de_fachwerk", False))
    is_alp = bool(getattr(spec, "de_alpine", False))
    if not (is_fw or is_alp):
        return
    if getattr(spec, "lm_kind", None):
        return
    if getattr(spec, "portal", False) or getattr(spec, "deck", False) or getattr(spec, "ship", False):
        return
    if mesh.n > 44000:
        return

    ring = bld.drawn_ring(spec)
    n_edges = len(ring)
    if n_edges < 3:
        return

    try:
        fac_mi = bld.MATERIALS.index(bld.FACADE)
    except ValueError:
        return

    timber_tok = (fac_mi, (58, 38, 24, 255))
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    sign_out = 1.0 if bld._area2(ring) > 0 else -1.0
    base_z = bld.base_z(spec, gmin, gmax) + float(getattr(spec, "min_h", 0.0) or 0.0)
    floors = int(getattr(spec, "floors", 1) or 1)
    floor_h = float(getattr(spec, "floor_h", 2.8) or 2.8)

    if is_fw:
        z_sill = base_z + (SOCKEL_HEIGHT_M + 0.06 if (getattr(spec, "min_h", 0.0) or 0.0) <= 0.5 else 0.06)
        z_levels = [z_sill]
        for fl in range(1, floors):
            zf = base_z + fl * floor_h
            if z_sill + 0.35 < zf < z_eave - 0.35:
                z_levels.append(zf)
        z_levels.append(z_eave - 0.09)
        post_z_mid = 0.5 * (z_sill + z_eave)
        post_hz = max(0.2, 0.5 * (z_eave - z_sill))

        for ei in range(n_edges):
            if mesh.n + 240 > 46000:
                return
            a, b = ring[ei], ring[(ei + 1) % n_edges]
            L = float(math.hypot(*(b - a)))
            if L < 2.0:
                continue
            d_u = (b - a) / L
            out = np.array([d_u[1], -d_u[0]], dtype=np.float64) * sign_out
            ax = np.array([d_u[0], d_u[1], 0.0], dtype=np.float64)
            ay = np.array([out[0], out[1], 0.0], dtype=np.float64)
            c_mid = 0.5 * (a + b)

            # Horizontal Fachwerk beams (Schwellbalken, Rähm)
            for zb in z_levels:
                if mesh.n + 24 > 46000:
                    return
                c_beam = np.array([c_mid[0] + ay[0] * 0.025, c_mid[1] + ay[1] * 0.025, zb], dtype=np.float64)
                _add_box_prism(mesh, c_beam, ax, ay, axis_z, L * 0.5, 0.032, 0.075, timber_tok, uv=_PLAIN_UV)

            # Vertical corner & bay posts (Ständer)
            n_bays = max(1, min(5, int(round(L / 2.6))))
            for bi in range(n_bays + 1):
                if mesh.n + 24 > 46000:
                    return
                s_pos = 0.12 if bi == 0 else (L - 0.12 if bi == n_bays else L * (bi / n_bays))
                p_xy = a + d_u * s_pos
                c_post = np.array([p_xy[0] + ay[0] * 0.028, p_xy[1] + ay[1] * 0.028, post_z_mid], dtype=np.float64)
                _add_box_prism(mesh, c_post, ax, ay, axis_z, 0.075, 0.034, post_hz, timber_tok, uv=_PLAIN_UV)

    if is_alp and spec.roof in ("gabled", "half-hipped") and mesh.n + 80 <= 46000:
        c, u, hl, hw = bld.oriented_box(ring)
        if getattr(spec, "across", False):
            u, hl, hw = np.array([-u[1], u[0]], dtype=np.float64), hw, hl
        v = np.array([-u[1], u[0]], dtype=np.float64)
        ax_v = np.array([v[0], v[1], 0.0], dtype=np.float64)
        for sgn in (-1.0, 1.0):
            if mesh.n + 40 > 46000:
                return
            ay_u = np.array([sgn * u[0], sgn * u[1], 0.0], dtype=np.float64)
            g_xy = c + u * (sgn * hl)
            # Dark timber gable eave beam & upper collar timber across the gable end
            c_eave = np.array([g_xy[0] + ay_u[0] * 0.04, g_xy[1] + ay_u[1] * 0.04, z_eave - 0.08], dtype=np.float64)
            _add_box_prism(mesh, c_eave, ax_v, ay_u, axis_z, max(0.5, hw - 0.05), 0.04, 0.10, timber_tok, uv=_PLAIN_UV)
            rise = hw * math.tan(math.radians(float(bld.roof_pitch(spec))))
            if rise > 1.0:
                c_collar = np.array([g_xy[0] + ay_u[0] * 0.04, g_xy[1] + ay_u[1] * 0.04, z_eave + rise * 0.48], dtype=np.float64)
                _add_box_prism(mesh, c_collar, ax_v, ay_u, axis_z, max(0.4, hw * 0.48), 0.035, 0.08, timber_tok, uv=_PLAIN_UV)


_ROOF_DETAIL_SKIP_CLS = frozenset({
    "church", "chapel", "cathedral", "greenhouse", "hangar", "garage", "garages", "shed", "mast", "tank",
})


def _chimney_spot_for(spec, hl: float, hw: float) -> tuple[float, float] | None:
    """Mirror `buildings._chimney` placement so dormers/PV panels stay clear."""
    import buildings as bld

    ridge_half = hl if spec.roof == "gabled" else max(hl - hw, 0.0)
    if (
        spec.cls in bld.SHED_CLASSES
        or spec.cls in bld.BARN_CLASSES
        or (spec.floors or 1) > 3
        or ridge_half < 1.2
        or hw < 2.0
        or 4.0 * (ridge_half + hw) * hw > bld.CHIMNEY_MAX_M2
        or bld._hash01(spec.seed, "chimney") >= bld.CHIMNEY_SHARE
    ):
        return None
    half = bld.CHIMNEY_HALF_M[0] + (bld.CHIMNEY_HALF_M[1] - bld.CHIMNEY_HALF_M[0]) * bld._hash01(spec.seed, "chimney size")
    along = (2.0 * bld._hash01(spec.seed, "chimney at") - 1.0) * 0.7 * (ridge_half - half)
    side = (0.6 if bld._hash01(spec.seed, "chimney side") < 0.5 else -0.6) * min(1.0, 0.25 * hw)
    return float(along), float(side)


def _add_de_roof_details(
    mesh,
    spec,
    z_eave: float,
    mat_idx,
    level: str = "medium",
    fast_pass: bool = False,
) -> None:
    """Add deterministic German dormers (`Dachgauben`) and south-facing PV solar panels (`0` extra draw calls)."""
    import buildings as bld

    if fast_pass:
        return
    if (
        getattr(spec, "plain", False)
        or getattr(spec, "holes", None)
        or getattr(spec, "skel", False)
        or getattr(spec, "hf", False)
        or getattr(spec, "deck", False)
        or getattr(spec, "ship", False)
        or getattr(spec, "steeple", False)
        or mesh.n > 42000
    ):
        return
    if spec.roof not in ("gabled", "half-hipped", "hipped"):
        return
    cls = (getattr(spec, "cls", None) or "").lower()
    if cls in _ROOF_DETAIL_SKIP_CLS:
        return

    ring = bld.drawn_ring(spec)
    if ring is None or len(ring) < 3:
        return

    c, u, hl, hw = bld.oriented_box(ring)
    if getattr(spec, "across", False):
        u, hl, hw = np.array([-u[1], u[0]], dtype=np.float64), hw, hl
    else:
        u = np.asarray(u, dtype=np.float64)
    v = np.array([-u[1], u[0]], dtype=np.float64)

    pitch_deg = float(bld.roof_pitch(spec))
    if pitch_deg < 18.0 or hw < 2.6 or hl < 3.2:
        return
    rad = math.radians(pitch_deg)
    tan_p = math.tan(rad)
    cos_p = math.cos(rad)
    sin_p = math.sin(rad)

    chim_spot = _chimney_spot_for(spec, hl, hw)
    axis_u = np.array([u[0], u[1], 0.0], dtype=np.float64)
    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    placed_dormers: list[tuple[float, float]] = []
    floors = int(getattr(spec, "floors", 1) or 1)

    # 1. Dormers (`Dachgauben`) on pitched residential roofs
    area_roof = abs(bld._area2(ring)) / 2.0
    if (
        level != "low"
        and spec.roof in ("gabled", "half-hipped")
        and cls not in _BALCONY_SKIP_CLS
        and area_roof >= 65.0
        and hw >= 3.6
        and hl >= 3.5
        and 25.0 <= pitch_deg <= 55.0
        and floors <= 4
        and _h01(spec.seed, "de_dormer") < 0.35
    ):
        try:
            fac_tok = mat_idx[spec.facade]
            roof_tok = mat_idx[spec.roof_mat]
            win_tok = mat_idx[bld.OFFICE]
        except KeyError:
            fac_tok = roof_tok = win_tok = None

        if fac_tok is not None and mesh.n + 160 <= 48000:
            # Prefer slope facing spec.door if available, else deterministic side
            sgn = 1.0 if _h01(spec.seed, "de_dormer_side") < 0.5 else -1.0
            door = getattr(spec, "door", None)
            if door is not None and 0 <= int(door[0]) < len(ring):
                da = ring[int(door[0])]
                db = ring[(int(door[0]) + 1) % len(ring)]
                d_mid = 0.5 * (da + db) - c
                proj_v = float(np.dot(d_mid, v))
                if abs(proj_v) > 0.5:
                    sgn = 1.0 if proj_v > 0.0 else -1.0

            n_dorm = 1 if level == "medium" else (2 if (hl >= 6.0 and _h01(spec.seed, "de_dormer_n") < 0.55) else 1)
            s_offsets = (0.0,) if n_dorm == 1 else (-0.42 * hl, 0.42 * hl)
            t_d = sgn * 0.52 * hw
            z_d_base = float(z_eave) + (hw - abs(t_d)) * tan_p - 0.12
            ay_out = np.array([sgn * v[0], sgn * v[1], 0.0], dtype=np.float64)

            for s_d in s_offsets:
                if chim_spot is not None and (chim_spot[1] * sgn > -0.2) and abs(s_d - chim_spot[0]) < 1.35:
                    continue
                if mesh.n + 80 > 48000:
                    break
                c_xy = c + u * s_d + v * t_d
                # Dormer body
                _add_box_prism(mesh, np.array([c_xy[0], c_xy[1], z_d_base + 0.56]), axis_u, ay_out, axis_z, 0.68, 0.72, 0.56, fac_tok)
                # Dormer window face
                _add_box_prism(mesh, np.array([c_xy[0] + ay_out[0] * 0.73, c_xy[1] + ay_out[1] * 0.73, z_d_base + 0.58]), axis_u, ay_out, axis_z, 0.46, 0.03, 0.36, win_tok)
                # Dormer roof cap
                _add_box_prism(mesh, np.array([c_xy[0] + ay_out[0] * 0.05, c_xy[1] + ay_out[1] * 0.05, z_d_base + 1.15]), axis_u, ay_out, axis_z, 0.78, 0.84, 0.06, roof_tok)
                placed_dormers.append((s_d, sgn))

    # 2. South-facing rooftop PV solar panels (`Photovoltaik`)
    if _h01(spec.seed, "de_pv") >= 0.26 or mesh.n + 120 > 48000:
        return
    # ENU +Y is North; outward slope normal Y = (sgn * v[1]) * sin(pitch)
    best_sgn = None
    best_ny = 0.0
    for sgn in (-1.0, 1.0):
        ny = float(sgn * v[1]) * sin_p
        if ny < -0.35 and ny < best_ny:
            best_ny = ny
            best_sgn = sgn
    if best_sgn is None:
        return

    try:
        pv_tok = (bld.MATERIALS.index(bld.METALWALL), (22, 34, 54, 255))
    except ValueError:
        return

    # Orthonormal basis on the chosen slope plane:
    # sx_axis = u (along ridge), sy_axis = up-slope vector, sz_norm = outward 3D slope normal
    out_2d = best_sgn * v
    sx_axis = axis_u
    sy_axis = np.array([-out_2d[0] * cos_p, -out_2d[1] * cos_p, sin_p], dtype=np.float64)
    sz_norm = np.array([out_2d[0] * sin_p, out_2d[1] * sin_p, cos_p], dtype=np.float64)

    usable_s = (hl - 0.70) * 2.0
    slope_len = hw / max(cos_p, 0.3)
    usable_up = slope_len - 1.30
    if spec.roof == "hipped":
        usable_s = max(0.0, usable_s - hw * 1.4)
    if usable_s < 1.8 or usable_up < 1.6:
        return

    mod_w = 1.65
    mod_h = 1.05
    gap = 0.14
    n_cols = min(4, max(1, int((usable_s + gap) // (mod_w + gap))))
    n_rows = min(2, max(1, int((usable_up + gap) // (mod_h + gap))))
    span_s = n_cols * mod_w + (n_cols - 1) * gap
    span_up = n_rows * mod_h + (n_rows - 1) * gap

    for ri in range(n_rows):
        up_d = 0.65 + 0.5 * mod_h + ri * (mod_h + gap) + 0.5 * max(0.0, usable_up - span_up)
        # Convert up-slope distance from eave to (t, z)
        t_p = best_sgn * (hw - up_d * cos_p)
        z_p = float(z_eave) + up_d * sin_p
        for ci in range(n_cols):
            if mesh.n + 24 > 48000:
                return
            s_p = -0.5 * span_s + 0.5 * mod_w + ci * (mod_w + gap)
            if chim_spot is not None and (chim_spot[1] * best_sgn > -0.2) and abs(s_p - chim_spot[0]) < 1.25:
                continue
            if any(d_sgn == best_sgn and abs(s_p - d_s) < 1.35 for d_s, d_sgn in placed_dormers):
                continue
            p_xy = c + u * s_p + v * t_p
            p_c = np.array([p_xy[0], p_xy[1], z_p], dtype=np.float64) + sz_norm * 0.06
            _add_box_prism(mesh, p_c, sx_axis, sy_axis, sz_norm, mod_w * 0.5, mod_h * 0.5, 0.025, pv_tok, skip_bottom=True)


# --- Phase D2: Warm residential window glow & sun-elevation modulation ---------

DE_RESIDENTIAL_CLASSES = frozenset({
    "house", "detached", "semidetached_house", "terrace", "residential",
    "apartments", "bungalow", "cabin", "farm", "farmhouse",
})
DE_RESIDENTIAL_LIT_SHARE = 0.38
DE_RESIDENTIAL_WIN_GLOW_RGB = (1.0, 0.82, 0.56)
DE_RESIDENTIAL_WIN_MAX_NITS = 16.0
DE_DUSK_SUN_ELEV_DEG = 6.0
DE_NIGHT_FULL_ELEV_DEG = -6.0


def is_residential_spec(spec) -> bool:
    """True when `spec` is an enhanced German residential building with windows."""
    if not is_de_spec(spec) or getattr(spec, "windows", True) is False:
        return False
    cls = (getattr(spec, "cls", None) or "").strip().lower()
    return cls in DE_RESIDENTIAL_CLASSES or (cls in ("yes", "") and not getattr(spec, "shop", False))


def residential_window_is_lit(seed, window_index: int = 0, ratio: float = DE_RESIDENTIAL_LIT_SHARE) -> bool:
    """Deterministic per-window night illumination decision keyed on building seed and window index."""
    r = float(ratio)
    if r <= 0.0:
        return False
    if r >= 1.0:
        return True
    return _h01(seed, "de_win_lit", int(window_index)) < r


def residential_window_glow_subset(seed, count: int, ratio: float = DE_RESIDENTIAL_LIT_SHARE) -> tuple[bool, ...]:
    """Return a deterministic boolean mask of length `count` for residential windows lit after dusk."""
    n = max(0, int(count))
    return tuple(residential_window_is_lit(seed, i, ratio) for i in range(n))


def sun_elevation_emissive_scale(
    sun_elev_deg: float,
    dusk_start_deg: float = DE_DUSK_SUN_ELEV_DEG,
    night_full_deg: float = DE_NIGHT_FULL_ELEV_DEG,
) -> float:
    """Smooth emissive intensity scale in [0.0, 1.0] from sun elevation (degrees above horizon)."""
    elev = float(sun_elev_deg)
    if elev >= dusk_start_deg:
        return 0.0
    if elev <= night_full_deg:
        return 1.0
    span = max(1e-6, float(dusk_start_deg) - float(night_full_deg))
    return max(0.0, min(1.0, (float(dusk_start_deg) - elev) / span))


def residential_window_emissive_nits(
    sun_elev_deg: float,
    base_nits: float = DE_RESIDENTIAL_WIN_MAX_NITS,
) -> float:
    """Calibrated warm residential window emissive nits by sun elevation (0.0 by day)."""
    scale = sun_elevation_emissive_scale(sun_elev_deg)
    if scale <= 0.0:
        return 0.0
    return round(float(base_nits) * scale, 3)
