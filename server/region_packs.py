"""Deterministic global RegionPack & PBR biome resolver for BeamNG.Earth.

Classifies any (lat, lon) coordinate (with optional ISO-2 country_code and Koppen-Geiger class)
into a lightweight RegionPack governing:
  - Terrain PBR micro-detail biome + slope rock transition angle
  - Regional untagged building facade/roof defaults (without adding per-building materials)
  - Regional road marking & shoulder styling
  - Batched rooftop prop archetype selection (rooftop_props.py)

DACH (DE, AT, CH) keeps the existing Phase 1-4 stack untouched as the gold standard.
"""
from dataclasses import dataclass
from typing import Optional, Tuple

BIOME_ARID_LIMESTONE = "arid_limestone"
BIOME_MEDITERRANEAN_BALKAN = "mediterranean_balkan"
BIOME_TEMPERATE_EU = "temperate_eu"
BIOME_ARID_DESERT = "arid_desert"

BIOME_NAMES = (
    BIOME_ARID_LIMESTONE,
    BIOME_MEDITERRANEAN_BALKAN,
    BIOME_TEMPERATE_EU,
    BIOME_ARID_DESERT,
)

BIOME_ROCK_SLOPE_DEG = {
    BIOME_ARID_LIMESTONE: 22.0,
    BIOME_MEDITERRANEAN_BALKAN: 26.0,
    BIOME_TEMPERATE_EU: 35.0,
    BIOME_ARID_DESERT: 28.0,
}

NA_YELLOW_HEX = "#E5A910"
WHITE_HEX = "#FFFFFF"


@dataclass(frozen=True)
class RegionPack:
    id: str
    biome: str
    rock_slope_deg: float
    # Building style biases (only applied when OSM tags are absent; DACH stays untouched)
    default_roof_shape: Optional[str]
    flat_roof_bias: float
    terracotta_roof_bias: float
    parapet_on_flat: bool
    facade_palette: Tuple[str, ...]
    stone_bias: float
    concrete_panel_bias: float
    # Road marking & shoulder biases
    road_centerline_color: str
    road_centerline_material: str
    road_double_yellow_centerline: bool
    road_edge_line_material: str
    road_shoulder_style: str
    narrow_urban_sidelines: bool
    # Batched rooftop prop profile (None = disabled for this pack)
    rooftop_prop_style: Optional[str]


PACKS = {
    "dach": RegionPack(
        id="dach",
        biome=BIOME_TEMPERATE_EU,
        rock_slope_deg=35.0,
        default_roof_shape=None,
        flat_roof_bias=0.05,
        terracotta_roof_bias=0.0,
        parapet_on_flat=False,
        facade_palette=(),
        stone_bias=0.0,
        concrete_panel_bias=0.0,
        road_centerline_color=WHITE_HEX,
        road_centerline_material="line_white",
        road_double_yellow_centerline=False,
        road_edge_line_material="line_white",
        road_shoulder_style="standard",
        narrow_urban_sidelines=False,
        rooftop_prop_style=None,
    ),
    "levant_mena": RegionPack(
        id="levant_mena",
        biome=BIOME_ARID_LIMESTONE,
        rock_slope_deg=22.0,
        default_roof_shape="flat",
        flat_roof_bias=0.92,
        terracotta_roof_bias=0.05,
        parapet_on_flat=True,
        facade_palette=(
            "bne_bld_fac_cream",
            "bne_bld_fac_sand",
            "bne_bld_fac_white",
            "bne_bld_fac_cream",
            "bne_bld_fac_sand",
        ),
        stone_bias=0.55,
        concrete_panel_bias=0.10,
        road_centerline_color=WHITE_HEX,
        road_centerline_material="line_white",
        road_double_yellow_centerline=False,
        road_edge_line_material="line_white",
        road_shoulder_style="limestone_gravel",
        narrow_urban_sidelines=False,
        rooftop_prop_style="levant_mena",
    ),
    "balkan_med": RegionPack(
        id="balkan_med",
        biome=BIOME_MEDITERRANEAN_BALKAN,
        rock_slope_deg=26.0,
        default_roof_shape=None,
        flat_roof_bias=0.35,
        terracotta_roof_bias=0.75,
        parapet_on_flat=False,
        facade_palette=(
            "bne_bld_fac_cream",
            "bne_bld_fac_ochre",
            "bne_bld_fac_sand",
            "bne_bld_fac_terracotta",
            "bne_bld_fac_white",
            "bne_bld_fac_grey",
        ),
        stone_bias=0.30,
        concrete_panel_bias=0.25,
        road_centerline_color=WHITE_HEX,
        road_centerline_material="line_white",
        road_double_yellow_centerline=False,
        road_edge_line_material="line_white",
        road_shoulder_style="standard",
        narrow_urban_sidelines=False,
        rooftop_prop_style="balkan_med",
    ),
    "north_america": RegionPack(
        id="north_america",
        biome=BIOME_TEMPERATE_EU,
        rock_slope_deg=35.0,
        default_roof_shape=None,
        flat_roof_bias=0.08,
        terracotta_roof_bias=0.0,
        parapet_on_flat=False,
        facade_palette=(
            "bne_bld_fac_white",
            "bne_bld_fac_cream",
            "bne_bld_fac_grey",
            "bne_bld_fac_brickwarm",
            "bne_bld_fac_brickdark",
        ),
        stone_bias=0.05,
        concrete_panel_bias=0.15,
        road_centerline_color=NA_YELLOW_HEX,
        road_centerline_material="line_yellow",
        road_double_yellow_centerline=True,
        road_edge_line_material="line_white",
        road_shoulder_style="standard",
        narrow_urban_sidelines=False,
        rooftop_prop_style=None,
    ),
    "east_asia": RegionPack(
        id="east_asia",
        biome=BIOME_TEMPERATE_EU,
        rock_slope_deg=35.0,
        default_roof_shape=None,
        flat_roof_bias=0.45,
        terracotta_roof_bias=0.0,
        parapet_on_flat=True,
        facade_palette=(
            "bne_bld_fac_white",
            "bne_bld_fac_grey",
            "bne_bld_fac_cream",
            "bne_bld_fac_sand",
        ),
        stone_bias=0.05,
        concrete_panel_bias=0.45,
        road_centerline_color=WHITE_HEX,
        road_centerline_material="line_white",
        road_double_yellow_centerline=False,
        road_edge_line_material="line_white",
        road_shoulder_style="standard",
        narrow_urban_sidelines=True,
        rooftop_prop_style="east_asia",
    ),
    "global_default": RegionPack(
        id="global_default",
        biome=BIOME_TEMPERATE_EU,
        rock_slope_deg=35.0,
        default_roof_shape=None,
        flat_roof_bias=0.20,
        terracotta_roof_bias=0.0,
        parapet_on_flat=False,
        facade_palette=(),
        stone_bias=0.0,
        concrete_panel_bias=0.0,
        road_centerline_color=WHITE_HEX,
        road_centerline_material="line_white",
        road_double_yellow_centerline=False,
        road_edge_line_material="line_white",
        road_shoulder_style="standard",
        narrow_urban_sidelines=False,
        rooftop_prop_style=None,
    ),
}

_COUNTRY_TO_PACK = {}
for _cc in ("DE", "AT", "CH", "LI"):
    _COUNTRY_TO_PACK[_cc] = "dach"
for _cc in ("PS", "IL", "JO", "LB", "SY", "EG", "SA", "AE", "QA", "BH", "KW", "OM", "YE", "IQ", "LY", "TN", "DZ", "MA"):
    _COUNTRY_TO_PACK[_cc] = "levant_mena"
for _cc in ("BG", "GR", "IT", "ES", "PT", "HR", "RS", "BA", "ME", "MK", "AL", "RO", "SI", "CY", "MT", "TR"):
    _COUNTRY_TO_PACK[_cc] = "balkan_med"
for _cc in ("US", "CA"):
    _COUNTRY_TO_PACK[_cc] = "north_america"
for _cc in ("JP", "KR", "TW"):
    _COUNTRY_TO_PACK[_cc] = "east_asia"


def _pack_id_from_coords(lat: Optional[float], lon: Optional[float]) -> str:
    if lat is None or lon is None:
        return "global_default"
    la = float(lat)
    lo = float(lon)

    # DACH: Germany, Austria, Switzerland (exact priority before Balkan/Med)
    if 45.8 <= la <= 55.1 and 5.8 <= lo <= 17.2:
        return "dach"

    # North America (US, Canada)
    if 24.0 <= la <= 72.0 and -170.0 <= lo <= -52.0:
        return "north_america"

    # East Asia (Japan, South Korea, Taiwan)
    if 21.5 <= la <= 46.0 and 119.5 <= lo <= 146.5:
        return "east_asia"

    # Levant / MENA (Palestine/Israel/Jordan/Lebanon/Egypt/Syria/Gulf + North Africa)
    if (12.0 <= la <= 37.5 and 33.5 <= lo <= 60.0) or (18.0 <= la <= 34.0 and -17.0 <= lo <= 33.5):
        return "levant_mena"

    # Balkan / Mediterranean (Bulgaria, Greece, Balkans, Italy, Spain, Portugal)
    if 34.5 <= la <= 46.2 and -9.8 <= lo <= 31.5:
        return "balkan_med"

    return "global_default"


def resolve_biome(lat: Optional[float], lon: Optional[float],
                  country_code: Optional[str] = None,
                  koppen: Optional[int] = None) -> str:
    """Resolve one of the 4 PBR micro-detail terrain biomes for (lat, lon, country_code, koppen)."""
    pack_id = _COUNTRY_TO_PACK.get(str(country_code or "").strip().upper())
    if pack_id is None:
        pack_id = _pack_id_from_coords(lat, lon)

    k = int(koppen) if koppen is not None else None
    la = float(lat) if lat is not None else None

    if pack_id == "levant_mena":
        if k in (4, 5) and (la is None or la < 30.5):
            return BIOME_ARID_DESERT
        return BIOME_ARID_LIMESTONE
    if pack_id == "balkan_med":
        return BIOME_MEDITERRANEAN_BALKAN
    if pack_id == "dach":
        return BIOME_TEMPERATE_EU

    # Koppen-Geiger override for North America / East Asia / global_default
    if k in (4, 5):
        return BIOME_ARID_DESERT
    if k in (6, 7):
        return BIOME_ARID_LIMESTONE
    if k in (8, 9):
        return BIOME_MEDITERRANEAN_BALKAN
    return BIOME_TEMPERATE_EU


def resolve_region_pack(lat: Optional[float], lon: Optional[float],
                        country_code: Optional[str] = None,
                        koppen: Optional[int] = None) -> RegionPack:
    """Resolve a deterministic RegionPack for any global coordinate."""
    cc = str(country_code or "").strip().upper()
    pack_id = _COUNTRY_TO_PACK.get(cc) if cc else None
    if pack_id is None:
        pack_id = _pack_id_from_coords(lat, lon)
    base = PACKS[pack_id]
    biome = resolve_biome(lat, lon, country_code=cc or None, koppen=koppen)
    if biome == base.biome:
        return base
    return RegionPack(
        id=base.id,
        biome=biome,
        rock_slope_deg=BIOME_ROCK_SLOPE_DEG.get(biome, base.rock_slope_deg),
        default_roof_shape=base.default_roof_shape,
        flat_roof_bias=base.flat_roof_bias,
        terracotta_roof_bias=base.terracotta_roof_bias,
        parapet_on_flat=base.parapet_on_flat,
        facade_palette=base.facade_palette,
        stone_bias=base.stone_bias,
        concrete_panel_bias=base.concrete_panel_bias,
        road_centerline_color=base.road_centerline_color,
        road_centerline_material=base.road_centerline_material,
        road_double_yellow_centerline=base.road_double_yellow_centerline,
        road_edge_line_material=base.road_edge_line_material,
        road_shoulder_style=base.road_shoulder_style,
        narrow_urban_sidelines=base.narrow_urban_sidelines,
        rooftop_prop_style=base.rooftop_prop_style,
    )
