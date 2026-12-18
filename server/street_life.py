"""Batched illuminated billboards, City-Light posters (CLPs), bus stop shelters & sidewalk cafes.

All street-life props in a tile are batched into ONE combined static mesh using
at most 2 pooled materials (zero per-object TSStatic, zero physics overhead):
  - `bne_posters`: pooled 2K BC7 + emissive poster atlas (`bne_posters_b.dds` / `_e.dds`)
  - `bne_bld_panel`: pooled vertex-colored PBR material for steel/glass/wood frames,
    shelters, benches, timetable frames, bistro tables, chairs, and parasols.

Strict road clearance via `furniture.prepare_carriageway_clearance`:
  - Minimum carriageway edge clearance >= 0.55 m everywhere
  - Bus stop shelters & CLPs >= 0.65 m outside paved carriageway (all 4 corners checked)
  - 18/1 roadside billboards >= 0.75 m outside paved carriageway along primary/secondary/trunk
  - Sidewalk cafe seating (wide sidewalks >= 2.8 m) hugs building facade with >= 1.2 m
    pedestrian & carriageway clearance.

Runs in ~2-5 ms on a dense 300-building urban tile (< 20 ms budget).
"""

from __future__ import annotations

import math

import numpy as np

import furniture

POSTER_MATERIAL = "bne_posters"
STRUCT_MATERIAL = "bne_bld_panel"

POSTER_REGIONS: tuple[str, ...] = (
    "de", "at_ch", "bg", "eu_west", "uk_ie",
    "mena", "central_asia", "na", "latam", "east_asia",
)

COUNTRY_TO_POSTER_REGION: dict[str, str] = {
    "DE": "de",
    "AT": "at_ch", "CH": "at_ch", "LI": "at_ch",
    "BG": "bg", "MK": "bg", "RS": "bg",
    "FR": "eu_west", "ES": "eu_west", "IT": "eu_west", "NL": "eu_west",
    "BE": "eu_west", "LU": "eu_west", "PL": "eu_west", "PT": "eu_west",
    "CZ": "eu_west", "SK": "eu_west", "HU": "eu_west", "RO": "eu_west",
    "GR": "eu_west", "SE": "eu_west", "NO": "eu_west", "DK": "eu_west",
    "FI": "eu_west", "HR": "eu_west", "SI": "eu_west", "EE": "eu_west",
    "LV": "eu_west", "LT": "eu_west", "CY": "eu_west", "MT": "eu_west",
    "GB": "uk_ie", "UK": "uk_ie", "IE": "uk_ie",
    "DZ": "mena", "MA": "mena", "TN": "mena", "LY": "mena", "EG": "mena",
    "PS": "mena", "IL": "mena", "JO": "mena", "LB": "mena", "SY": "mena",
    "IQ": "mena", "SA": "mena", "AE": "mena", "QA": "mena", "KW": "mena",
    "OM": "mena", "BH": "mena", "YE": "mena",
    "KZ": "central_asia", "UZ": "central_asia", "KG": "central_asia",
    "TJ": "central_asia", "TM": "central_asia", "RU": "central_asia",
    "UA": "central_asia", "BY": "central_asia", "AM": "central_asia",
    "GE": "central_asia", "AZ": "central_asia",
    "US": "na", "CA": "na",
    "MX": "latam", "BR": "latam", "AR": "latam", "CL": "latam",
    "CO": "latam", "PE": "latam", "EC": "latam", "UY": "latam",
    "PY": "latam", "BO": "latam", "VE": "latam", "CR": "latam", "PA": "latam",
    "JP": "east_asia", "KR": "east_asia", "TW": "east_asia",
    "HK": "east_asia", "CN": "east_asia", "SG": "east_asia",
}

_PACK_TO_POSTER_REGION: dict[str, str] = {
    "dach": "de",
    "balkan_med": "bg",
    "levant_mena": "mena",
    "north_america": "na",
    "east_asia": "east_asia",
    "temperate_eu": "eu_west",
    "global": "eu_west",
    "global_default": "eu_west",
}


def poster_region_for(country_code: str | None = None, region_id: str | None = None) -> str:
    """Resolve the regional poster atlas key (`de`, `at_ch`, `bg`, ...) from ISO country code or region_id."""
    cc = (country_code or "").strip().upper()
    if cc in COUNTRY_TO_POSTER_REGION:
        return COUNTRY_TO_POSTER_REGION[cc]
    rid = (region_id or "global").strip().lower()
    if rid in POSTER_REGIONS:
        return rid
    return _PACK_TO_POSTER_REGION.get(rid, "eu_west")


def poster_material_for(country_code: str | None = None, region_id: str | None = None) -> str:
    """Return the pooled regional poster material name `bne_posters_<region>`."""
    return f"bne_posters_{poster_region_for(country_code=country_code, region_id=region_id)}"

MIN_ROAD_CLEAR_M = 0.55
SHELTER_CLEAR_M = 0.65
BILLBOARD_CLEAR_M = 2.50
BILLBOARD_OBSTACLE_CLEAR_M = 12.0
BILLBOARD_BLD_CLEAR_M = 6.0
BILLBOARD_POSTER_Z0 = 1.93
BILLBOARD_HOUSING_Z0 = 1.85
MAX_ROAD_GROUND_DZ_M = 3.0
MAX_BILLBOARD_LEG_SLOPE_M = 1.5
CAFE_CLEAR_M = 1.20
CAFE_MIN_SIDEWALK_M = 2.80

ARTERIAL_CLASSES = frozenset({
    "primary", "secondary", "trunk",
    "primary_link", "secondary_link", "trunk_link",
})
URBAN_CLP_CLASSES = frozenset({
    "primary", "secondary", "trunk", "pedestrian",
})
BILLBOARD_MIN_SPACING_M = 320.0
BILLBOARD_GRID_M = 320.0
CLP_MIN_SPACING_M = 80.0
POSTER_LANDSCAPE_COLS = 4
POSTER_LANDSCAPE_ROWS = 6
POSTER_LANDSCAPE_COUNT = POSTER_LANDSCAPE_COLS * POSTER_LANDSCAPE_ROWS  # 24 (slots 0..23)
POSTER_PORTRAIT_COLS = 8
POSTER_PORTRAIT_COUNT = POSTER_PORTRAIT_COLS  # 8 (slots 24..31)
POSTER_COUNT = POSTER_LANDSCAPE_COUNT + POSTER_PORTRAIT_COUNT  # 32

LANDSCAPE_POSTER_SLOTS: tuple[int, ...] = tuple(range(POSTER_LANDSCAPE_COUNT))
PORTRAIT_POSTER_SLOTS: tuple[int, ...] = tuple(range(POSTER_LANDSCAPE_COUNT, POSTER_COUNT))

# Legacy alias retained for compatibility
DACH_ONLY_POSTER_SLOTS: frozenset[int] = frozenset()
REGION_POSTER_SLOTS: dict[str, tuple[int, ...]] = {
    r: tuple(range(POSTER_COUNT)) for r in (
        "dach", "temperate_eu", "balkan_med", "levant_mena", "north_america", "east_asia", "global", *POSTER_REGIONS
    )
}

# Vertex colors (RGBA uint8)
COL_STEEL_DARK = np.array([58, 64, 72, 255], dtype=np.uint8)
COL_STEEL_LIGHT = np.array([154, 162, 170, 255], dtype=np.uint8)
COL_GLASS = np.array([162, 194, 212, 255], dtype=np.uint8)
COL_BENCH_WOOD = np.array([148, 104, 66, 255], dtype=np.uint8)
COL_TIMETABLE = np.array([236, 232, 216, 255], dtype=np.uint8)
COL_TABLE_TOP = np.array([236, 232, 224, 255], dtype=np.uint8)
COL_CHAIR = np.array([76, 56, 44, 255], dtype=np.uint8)
COL_PARASOL_CREAM = np.array([242, 236, 218, 255], dtype=np.uint8)
COL_PARASOL_BURGUNDY = np.array([138, 38, 46, 255], dtype=np.uint8)
COL_PARASOL_NAVY = np.array([36, 62, 98, 255], dtype=np.uint8)
COL_WHITE = np.array([255, 255, 255, 255], dtype=np.uint8)


def poster_uv_rect(slot: int) -> tuple[float, float, float, float]:
    """Return `(u0, v0, u1, v1)` for poster `slot` (0..31) in the 2048x2048 regional atlas.

    - Slots `0..23`: 4 cols x 6 rows of 512x256 landscape 18/1 billboards in top 75% (`v in [0.0, 0.75]`).
    - Slots `24..31`: 8 cols x 1 row of 256x512 portrait City-Light posters in bottom 25% (`v in [0.75, 1.0]`).
    """
    s = int(slot) % POSTER_COUNT
    inset = 4.0 / 2048.0
    if s < POSTER_LANDSCAPE_COUNT:
        col = s % POSTER_LANDSCAPE_COLS
        row = s // POSTER_LANDSCAPE_COLS
        du = 1.0 / POSTER_LANDSCAPE_COLS
        dv = 0.75 / POSTER_LANDSCAPE_ROWS
        u0 = col * du + inset
        v0 = row * dv + inset
        u1 = (col + 1) * du - inset
        v1 = (row + 1) * dv - inset
        return (u0, v0, u1, v1)
    pidx = s - POSTER_LANDSCAPE_COUNT
    du = 1.0 / POSTER_PORTRAIT_COLS
    u0 = pidx * du + inset
    v0 = 0.75 + inset
    u1 = (pidx + 1) * du - inset
    v1 = 1.0 - inset
    return (u0, v0, u1, v1)


def _spatial_hash_u32(gx: int, gy: int, salt: int = 0) -> int:
    """Deterministic avalanche integer hash for well-distributed spatial slot selection."""
    h = ((gx * 374761393) ^ (gy * 668265263) ^ (salt * 2246822519)) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return h


def _world_xy_for_key(x: float, y: float, frame=None) -> tuple[float, float]:
    """Return tile-invariant world-space planar meters `(wx, wy)` for deterministic deduplication & hashing."""
    if frame is not None and hasattr(frame, "enu_to_geodetic"):
        try:
            lat, lon, _ = frame.enu_to_geodetic(float(x), float(y), 0.0)
            # Equirectangular/Mercator meters invariant across tile frames
            wx = float(lon) * 111319.49079327358 * math.cos(math.radians(float(lat)))
            wy = float(lat) * 111319.49079327358
            return wx, wy
        except Exception:
            pass
    return float(x), float(y)


def _pick_poster_slot(
    x: float,
    y: float,
    region_id: str,
    frame=None,
    salt: int = 0,
    used_slots: set[int] | None = None,
    kind: str = "landscape",
) -> int:
    """Pick a spatially well-distributed poster slot that avoids repeating recent/adjacent slots.

    Routes `kind="landscape"` (18/1 billboards) exclusively to slots `0..23` and
    `kind="portrait"` (CLPs & bus shelters) exclusively to slots `24..31`.
    """
    pool = PORTRAIT_POSTER_SLOTS if kind == "portrait" else LANDSCAPE_POSTER_SLOTS
    wx, wy = _world_xy_for_key(x, y, frame=frame)
    gx = int(math.floor(wx / 16.0))
    gy = int(math.floor(wy / 16.0))
    n = len(pool)
    base = _spatial_hash_u32(gx, gy, salt) % n
    if used_slots and len(used_slots) < n:
        # Walk with a coprime stride so adjacent billboards/CLPs never pick the same design
        stride = next((s for s in (7, 5, 3, 2, 1) if math.gcd(s, n) == 1), 1)
        for step in range(n):
            cand = pool[(base + step * stride) % n]
            if cand not in used_slots:
                return cand
    return pool[base]


def _box_mesh(cx: float, cy: float, z0: float, sx: float, sy: float, sz: float, col: np.ndarray):
    """Axis-aligned local box centered at `(cx, cy)` from `z0` to `z0 + sz`."""
    hx, hy = 0.5 * sx, 0.5 * sy
    z1 = z0 + sz
    v = np.array([
        [cx - hx, cy - hy, z0], [cx + hx, cy - hy, z0], [cx + hx, cy + hy, z0], [cx - hx, cy + hy, z0],
        [cx - hx, cy - hy, z1], [cx + hx, cy - hy, z1], [cx + hx, cy + hy, z1], [cx - hx, cy + hy, z1],
    ], dtype=np.float32)
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1], [0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    t = np.array([
        [4, 5, 6], [4, 6, 7],
        [0, 2, 1], [0, 3, 2],
        [0, 1, 5], [0, 5, 4],
        [1, 2, 6], [1, 6, 5],
        [2, 3, 7], [2, 7, 6],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    c = np.repeat(col[None, :], 8, axis=0)
    return v, uv, t, c


def _make_oct_prism(cx: float, cy: float, z0: float, r_bot: float, r_top: float, sz: float, col: np.ndarray, sides: int = 8):
    ang = np.linspace(0.0, 2.0 * math.pi, sides, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)
    bot = np.stack([cx + ca * r_bot, cy + sa * r_bot, np.full(sides, z0)], axis=-1)
    top = np.stack([cx + ca * r_top, cy + sa * r_top, np.full(sides, z0 + sz)], axis=-1)
    hub = np.array([[cx, cy, z0 + sz]], dtype=np.float64)
    v = np.vstack([bot, top, hub]).astype(np.float32)
    uv = np.zeros((len(v), 2), dtype=np.float32)
    tris = []
    ct = 2 * sides
    for i in range(sides):
        j = (i + 1) % sides
        tris.append((i, j, sides + j))
        tris.append((i, sides + j, sides + i))
        tris.append((sides + i, sides + j, ct))
    c = np.repeat(col[None, :], len(v), axis=0)
    return v, uv, np.array(tris, dtype=np.int32), c


def _concat_local(parts):
    vs, uvs, ts, cs = [], [], [], []
    off = 0
    for v, uv, t, c in parts:
        vs.append(v)
        uvs.append(uv)
        ts.append(t + off)
        cs.append(c)
        off += len(v)
    return np.vstack(vs), np.vstack(uvs), np.vstack(ts), np.vstack(cs)


# Pre-built local templates (X = along road tangent, Y = outward normal away from road, Z = up)
# 18/1 billboard: legs extend -0.35 m into sloped verges so they never float, while housing bottom sits at +1.85 m
# (poster bottom at +1.93 m >= 1.8 m above ground) with a slim 0.20 m metallic housing and double-sided poster faces.
_BILLBOARD_STRUCT = _concat_local([
    _box_mesh(-1.25, 0.0, -0.35, 0.14, 0.14, 2.25, COL_STEEL_DARK),    # left leg (-0.35..+1.90)
    _box_mesh(1.25, 0.0, -0.35, 0.14, 0.14, 2.25, COL_STEEL_DARK),     # right leg (-0.35..+1.90)
    _box_mesh(0.0, 0.0, BILLBOARD_HOUSING_Z0, 3.76, 0.22, 2.66, COL_STEEL_DARK),  # 18/1 metallic housing (depth 0.22 m, 1.85..4.51)
    _box_mesh(0.0, 0.0, BILLBOARD_HOUSING_Z0 + 2.66, 3.82, 0.28, 0.08, COL_STEEL_LIGHT),  # top cap (4.51..4.59)
])

_CLP_STRUCT = _concat_local([
    _box_mesh(0.0, 0.0, 0.0, 0.38, 0.20, 0.42, COL_STEEL_DARK),       # pedestal
    _box_mesh(0.0, 0.0, 0.42, 1.34, 0.18, 1.92, COL_STEEL_DARK),      # vitrine frame
])

_SHELTER_STRUCT = _concat_local([
    _box_mesh(-1.52, 0.48, 0.0, 0.09, 0.09, 2.40, COL_STEEL_DARK),    # back-left post
    _box_mesh(1.52, 0.48, 0.0, 0.09, 0.09, 2.40, COL_STEEL_DARK),     # back-right post
    _box_mesh(-1.52, -0.45, 0.0, 0.08, 0.08, 2.40, COL_STEEL_DARK),   # front-left post
    _box_mesh(1.52, -0.45, 0.0, 0.08, 0.08, 2.40, COL_STEEL_DARK),    # front-right post
    _box_mesh(0.0, 0.02, 2.38, 3.30, 1.36, 0.09, COL_STEEL_LIGHT),    # canopy roof
    _box_mesh(0.0, 0.48, 0.35, 2.95, 0.04, 1.92, COL_GLASS),          # rear glass windbreak
    _box_mesh(-0.45, 0.24, 0.45, 1.75, 0.38, 0.06, COL_BENCH_WOOD),   # bench seat
    _box_mesh(-1.15, 0.24, 0.0, 0.07, 0.32, 0.45, COL_STEEL_DARK),    # bench leg L
    _box_mesh(0.25, 0.24, 0.0, 0.07, 0.32, 0.45, COL_STEEL_DARK),     # bench leg R
    _box_mesh(-0.85, 0.42, 1.15, 0.56, 0.05, 0.72, COL_TIMETABLE),    # timetable frame
    _box_mesh(1.55, 0.02, 0.30, 0.16, 1.28, 1.92, COL_STEEL_DARK),    # integrated CLP side vitrine
])


def _make_cafe_template(parasol_col: np.ndarray, open_parasol: bool = True):
    parts = [
        _box_mesh(0.0, 0.0, 0.0, 0.08, 0.08, 0.72, COL_STEEL_DARK),   # table leg
        _make_oct_prism(0.0, 0.0, 0.72, 0.38, 0.38, 0.04, COL_TABLE_TOP, sides=8),  # round bistro top
        # Two flanking bistro chairs
        _box_mesh(-0.56, 0.0, 0.42, 0.38, 0.38, 0.04, COL_CHAIR),
        _box_mesh(-0.73, 0.0, 0.44, 0.04, 0.36, 0.40, COL_CHAIR),
        _box_mesh(-0.56, 0.0, 0.0, 0.06, 0.06, 0.42, COL_STEEL_DARK),
        _box_mesh(0.56, 0.0, 0.42, 0.38, 0.38, 0.04, COL_CHAIR),
        _box_mesh(0.73, 0.0, 0.44, 0.04, 0.36, 0.40, COL_CHAIR),
        _box_mesh(0.56, 0.0, 0.0, 0.06, 0.06, 0.42, COL_STEEL_DARK),
    ]
    if open_parasol:
        parts.append(_box_mesh(0.0, 0.0, 0.76, 0.05, 0.05, 1.56, COL_STEEL_LIGHT))
        parts.append(_make_oct_prism(0.0, 0.0, 2.08, 0.96, 0.08, 0.34, parasol_col, sides=8))
    else:
        parts.append(_box_mesh(0.0, 0.0, 0.76, 0.05, 0.05, 1.45, COL_STEEL_LIGHT))
        parts.append(_make_oct_prism(0.0, 0.0, 1.45, 0.14, 0.06, 0.78, parasol_col, sides=6))
    return _concat_local(parts)


_CAFE_TEMPLATES = (
    _make_cafe_template(COL_PARASOL_CREAM, open_parasol=True),
    _make_cafe_template(COL_PARASOL_BURGUNDY, open_parasol=True),
    _make_cafe_template(COL_PARASOL_NAVY, open_parasol=True),
    _make_cafe_template(COL_PARASOL_CREAM, open_parasol=False),
)


def _check_footprint_clear(cx: float, cy: float, tx: float, ty: float, nx: float, ny: float, hx: float, hy: float, cdata, min_clear: float) -> bool:
    """Verify center + all 4 footprint corners are >= `min_clear` outside every paved carriageway and apron."""
    if cdata is None:
        return True
    aprons = cdata[1]
    for sx, sy in (
        (0.0, 0.0),
        (-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy),
    ):
        px = cx + tx * sx + nx * sy
        py = cy + ty * sx + ny * sy
        ec, _, _, _, _, _, in_apron = furniture._nearest_edge_info(px, py, cdata)
        if in_apron or ec < min_clear - 1e-6 or furniture._inside_apron(px, py, aprons, min_clear):
            return False
    return True


def _point_inside_any_building(px: float, py: float, bld_bboxes: list[tuple[float, float, float, float]], margin: float = 0.4) -> bool:
    for x0, y0, x1, y1 in bld_bboxes:
        if (x0 - margin) <= px <= (x1 + margin) and (y0 - margin) <= py <= (y1 + margin):
            return True
    return False


def _footprint_inside_any_building(
    cx: float, cy: float, tx: float, ty: float, nx: float, ny: float,
    hx: float, hy: float, bld_bboxes: list[tuple[float, float, float, float]], margin: float = 0.4,
) -> bool:
    if not bld_bboxes:
        return False
    for sx, sy in ((0.0, 0.0), (-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)):
        px = cx + tx * sx + nx * sy
        py = cy + ty * sx + ny * sy
        if _point_inside_any_building(px, py, bld_bboxes, margin=margin):
            return True
    return False


class _BatchBuilder:
    __slots__ = ("sv", "suv", "st", "sc", "soff", "pv", "puv", "pt", "pc", "poff", "poster_material")

    def __init__(self, poster_material: str = POSTER_MATERIAL):
        self.sv, self.suv, self.st, self.sc = [], [], [], []
        self.soff = 0
        self.pv, self.puv, self.pt, self.pc = [], [], [], []
        self.poff = 0
        self.poster_material = poster_material

    def add_struct(self, tpl, cx: float, cy: float, cz: float, tx: float, ty: float, nx: float, ny: float):
        v, uv, t, c = tpl
        wx = cx + v[:, 0] * tx + v[:, 1] * nx
        wy = cy + v[:, 0] * ty + v[:, 1] * ny
        wz = cz + v[:, 2]
        self.sv.append(np.stack([wx, wy, wz], axis=-1).astype(np.float32))
        self.suv.append(uv)
        self.st.append(t + self.soff)
        self.sc.append(c)
        self.soff += len(v)

    def add_poster_quad(
        self,
        cx: float, cy: float, cz: float,
        ax: float, ay: float,   # quad width axis hint (re-derived from outward normal for guaranteed CCW + LTR)
        nx: float, ny: float,   # outward face normal (unit)
        width: float, height: float,
        slot: int,
    ):
        nlen = math.hypot(nx, ny)
        if nlen > 1e-6:
            nx, ny = nx / nlen, ny / nlen
            # Right-hand screen axis when looking at the front face (+nx, +ny): Up x N = (-ny, nx, 0).
            # Guarantees e1 x e2 == +(nx, ny, 0) (never back-face culled) and u0->u1 reads left-to-right.
            ax, ay = -ny, nx
        hw = 0.5 * width
        u0, v0, u1, v1 = poster_uv_rect(slot)
        # cdae.py flips V on write (tvert_v = 1.0 - uv_v) for top-down DDS images (row 0 = top).
        # Map bottom vertices to 1 - v1 (-> tvert_v = v1, bottom of slot) and top to 1 - v0 (-> tvert_v = v0, top).
        vb = 1.0 - v1
        vt = 1.0 - v0
        v = np.array([
            [cx - ax * hw, cy - ay * hw, cz],
            [cx + ax * hw, cy + ay * hw, cz],
            [cx + ax * hw, cy + ay * hw, cz + height],
            [cx - ax * hw, cy - ay * hw, cz + height],
        ], dtype=np.float32)
        uv = np.array([[u0, vb], [u1, vb], [u1, vt], [u0, vt]], dtype=np.float32)
        t = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32) + self.poff
        c = np.repeat(COL_WHITE[None, :], 4, axis=0)
        self.pv.append(v)
        self.puv.append(uv)
        self.pt.append(t)
        self.pc.append(c)
        self.poff += 4

    def finalize(self):
        if not self.sv and not self.pv:
            return None
        all_v, all_uv, all_c = [], [], []
        tris_by_mat = {}
        mats = []
        off = 0

        if self.sv:
            sv = np.vstack(self.sv)
            suv = np.vstack(self.suv)
            st = np.vstack(self.st)
            sc = np.vstack(self.sc)
            all_v.append(sv)
            all_uv.append(suv)
            all_c.append(sc)
            tris_by_mat[STRUCT_MATERIAL] = st
            mats.append(STRUCT_MATERIAL)
            off += len(sv)

        if self.pv:
            pv = np.vstack(self.pv)
            puv = np.vstack(self.puv)
            pt = np.vstack(self.pt) + off
            pc = np.vstack(self.pc)
            all_v.append(pv)
            all_uv.append(puv)
            all_c.append(pc)
            tris_by_mat[self.poster_material] = pt
            mats.append(self.poster_material)

        verts = np.ascontiguousarray(np.vstack(all_v), dtype=np.float32)
        uvs = np.ascontiguousarray(np.vstack(all_uv), dtype=np.float32)
        colors = np.ascontiguousarray(np.vstack(all_c), dtype=np.uint8)
        norms = np.zeros_like(verts)
        norms[:, 2] = 1.0
        # Compute flat/smooth normals per material
        for tris in tris_by_mat.values():
            p0 = verts[tris[:, 0]]
            e1 = verts[tris[:, 1]] - p0
            e2 = verts[tris[:, 2]] - p0
            fn = np.cross(e1, e2)
            for k in range(3):
                np.add.at(norms, tris[:, k], fn)
        nlen = np.linalg.norm(norms, axis=1, keepdims=True)
        norms = np.where(nlen > 1e-6, norms / np.maximum(nlen, 1e-6), np.array([0.0, 0.0, 1.0], dtype=np.float32)).astype(np.float32)
        return (verts, norms, uvs, tris_by_mat, mats, colors)


def build_tile_street_life(
    roads: list | None = None,
    bus_stops: list[dict] | None = None,
    cafes: list[dict] | None = None,
    plazas: list[dict] | None = None,
    buildings_list: list[dict] | None = None,
    ground_fn=None,
    region_id: str = "global",
    country_code: str | None = None,
    max_billboards: int = 2,
    max_shelters: int = 12,
    max_clps: int = 4,
    max_cafes: int = 16,
    poles: list[tuple[float, float]] | None = None,
    tile_bbox: tuple[float, float, float, float] | None = None,
    frame=None,
) -> dict | None:
    """Build batched street-life static mesh (billboards, CLPs, bus shelters, sidewalk cafes).

    Returns `None` if nothing could be safely placed, otherwise dict with:
      - `mesh`: `(verts, norms, uvs, tris_by_mat, mats, colors)`
      - `placements`: list of placed item dicts (`kind`, `x`, `y`, `z`, `edge_clear_m`, `poster_slot`)
      - `counts`: `{billboards, clps, shelters, cafes}`
      - `poster_material`: resolved regional poster material name (`bne_posters_<region>`)
    """
    cdata = furniture.prepare_carriageway_clearance(roads) if roads else None
    gfn = ground_fn if callable(ground_fn) else (lambda x, y: 0.0)

    bld_bboxes: list[tuple[float, float, float, float]] = []
    for b in buildings_list or ():
        ring = np.asarray(b.get("ring_xy"), dtype=np.float64)
        if ring.ndim == 2 and len(ring) >= 3:
            bld_bboxes.append((
                float(ring[:, 0].min()), float(ring[:, 1].min()),
                float(ring[:, 0].max()), float(ring[:, 1].max()),
            ))

    poster_mat = poster_material_for(country_code=country_code, region_id=region_id)
    bb = _BatchBuilder(poster_material=poster_mat)
    placements: list[dict] = []
    occupied_xy: list[tuple[float, float, float]] = []  # (x, y, radius)
    used_poster_slots: set[int] = set()
    counts = {"billboards": 0, "clps": 0, "shelters": 0, "cafes": 0}

    def _in_tile_bbox(x: float, y: float) -> bool:
        if tile_bbox is None:
            return True
        tx0, ty0, tx1, ty1 = tile_bbox
        return tx0 <= x < tx1 and ty0 <= y < ty1

    def _too_close(x: float, y: float, min_r: float) -> bool:
        for ox, oy, r in occupied_xy:
            if (x - ox) ** 2 + (y - oy) ** 2 < (min_r + r) ** 2:
                return True
        return False

    # 1. Bus Stop Shelters (`highway=bus_stop`) with integrated City-Light poster vitrine
    has_gfn = callable(ground_fn)
    for idx, bs in enumerate(bus_stops or ()):
        if counts["shelters"] >= max_shelters:
            break
        px, py = float(bs["xy"][0]), float(bs["xy"][1])
        road_qx, road_qy = px, py
        if cdata is not None:
            ec, qx, qy, hw, ux, uy, _ = furniture._nearest_edge_info(px, py, cdata)
            road_qx, road_qy = qx, qy
            # Push cleanly onto sidewalk/verge outside carriageway (>= 0.65 m + half-depth 0.68 m)
            nx, ny = ux, uy
            tx, ty = -ny, nx
            cx = qx + nx * (hw + SHELTER_CLEAR_M + 0.72)
            cy = qy + ny * (hw + SHELTER_CLEAR_M + 0.72)
            if not _check_footprint_clear(cx, cy, tx, ty, nx, ny, 1.65, 0.68, cdata, SHELTER_CLEAR_M):
                continue
        else:
            cx, cy = px, py
            tx, ty, nx, ny = 1.0, 0.0, 0.0, 1.0
        if not _in_tile_bbox(cx, cy):
            continue
        if _footprint_inside_any_building(cx, cy, tx, ty, nx, ny, 1.65, 0.68, bld_bboxes, margin=0.35) or _too_close(cx, cy, 4.0):
            continue

        # Always sample true terrain/road elevation directly at final (cx, cy) and reject steep/floating offsets
        cz = float(gfn(cx, cy)) if has_gfn else float(bs.get("z", 0.0))
        road_z = float(gfn(road_qx, road_qy)) if has_gfn else cz
        if not (math.isfinite(cz) and math.isfinite(road_z)) or abs(cz - road_z) > MAX_ROAD_GROUND_DZ_M:
            continue
        slot = _pick_poster_slot(cx, cy, region_id, frame=frame, salt=1, used_slots=used_poster_slots, kind="portrait")
        used_poster_slots.add(slot)
        back_slot = _pick_poster_slot(cx, cy, region_id, frame=frame, salt=2, used_slots=used_poster_slots, kind="portrait")
        bb.add_struct(_SHELTER_STRUCT, cx, cy, cz, tx, ty, nx, ny)
        # Integrated illuminated CLP on the right end of shelter (both faces)
        clp_x = cx + tx * 1.55 + nx * 0.02
        clp_y = cy + ty * 1.55 + ny * 0.02
        bb.add_poster_quad(clp_x + tx * 0.09, clp_y + ty * 0.09, cz + 0.36, nx, ny, tx, ty, 1.16, 1.76, slot)
        bb.add_poster_quad(clp_x - tx * 0.09, clp_y - ty * 0.09, cz + 0.36, -nx, -ny, -tx, -ty, 1.16, 1.76, back_slot)

        edge_cl = furniture._nearest_edge_info(cx, cy, cdata)[0] if cdata is not None else 99.0
        placements.append({"kind": "bus_shelter", "x": cx, "y": cy, "z": cz, "road_z": round(road_z, 3), "edge_clear_m": round(edge_cl, 3), "poster_slot": slot})
        occupied_xy.append((cx, cy, 3.0))
        counts["shelters"] += 1

        # Optional standalone City-Light vitrine adjacent to busy bus stops
        if counts["clps"] < max_clps:
            vx = cx - tx * 4.8
            vy = cy - ty * 4.8
            if (
                _in_tile_bbox(vx, vy)
                and _check_footprint_clear(vx, vy, tx, ty, nx, ny, 0.68, 0.15, cdata, SHELTER_CLEAR_M)
                and not _footprint_inside_any_building(vx, vy, tx, ty, nx, ny, 0.68, 0.15, bld_bboxes, margin=0.35)
                and not _too_close(vx, vy, 1.5)
            ):
                vz = float(gfn(vx, vy))
                if cdata is not None:
                    ecl, vqx, vqy, _, _, _, _ = furniture._nearest_edge_info(vx, vy, cdata)
                    v_road_z = float(gfn(vqx, vqy)) if has_gfn else vz
                else:
                    ecl, v_road_z = 99.0, vz
                if math.isfinite(vz) and math.isfinite(v_road_z) and abs(vz - v_road_z) <= MAX_ROAD_GROUND_DZ_M:
                    vslot = _pick_poster_slot(vx, vy, region_id, frame=frame, salt=3, used_slots=used_poster_slots, kind="portrait")
                    used_poster_slots.add(vslot)
                    vslot_back = _pick_poster_slot(vx, vy, region_id, frame=frame, salt=4, used_slots=used_poster_slots, kind="portrait")
                    bb.add_struct(_CLP_STRUCT, vx, vy, vz, tx, ty, nx, ny)
                    bb.add_poster_quad(vx - nx * 0.11, vy - ny * 0.11, vz + 0.48, tx, ty, -nx, -ny, 1.20, 1.78, vslot)
                    bb.add_poster_quad(vx + nx * 0.11, vy + ny * 0.11, vz + 0.48, -tx, -ty, nx, ny, 1.20, 1.78, vslot_back)
                    placements.append({"kind": "clp", "x": vx, "y": vy, "z": vz, "road_z": round(v_road_z, 3), "edge_clear_m": round(ecl, 3), "poster_slot": vslot})
                    occupied_xy.append((vx, vy, 1.5))
                    counts["clps"] += 1

    # 2. Standalone City-Light Posters (CLPs) at pedestrian plazas
    for idx, pz in enumerate(plazas or ()):
        if counts["clps"] >= max_clps:
            break
        px, py = float(pz["xy"][0]), float(pz["xy"][1])
        if not _in_tile_bbox(px, py):
            continue
        tx, ty, nx, ny = 1.0, 0.0, 0.0, 1.0
        road_qx, road_qy = px, py
        if cdata is not None:
            ec, qx, qy, hw, ux, uy, _ = furniture._nearest_edge_info(px, py, cdata)
            road_qx, road_qy = qx, qy
            nx, ny = ux, uy
            tx, ty = -ny, nx
            if not _check_footprint_clear(px, py, tx, ty, nx, ny, 0.68, 0.15, cdata, SHELTER_CLEAR_M):
                continue
        if _footprint_inside_any_building(px, py, tx, ty, nx, ny, 0.68, 0.15, bld_bboxes, margin=0.35) or _too_close(px, py, 3.0):
            continue
        vz = float(gfn(px, py)) if has_gfn else float(pz.get("z", 0.0))
        road_z = float(gfn(road_qx, road_qy)) if has_gfn else vz
        if not (math.isfinite(vz) and math.isfinite(road_z)) or abs(vz - road_z) > MAX_ROAD_GROUND_DZ_M:
            continue
        vslot = _pick_poster_slot(px, py, region_id, frame=frame, salt=5, used_slots=used_poster_slots, kind="portrait")
        used_poster_slots.add(vslot)
        vslot_back = _pick_poster_slot(px, py, region_id, frame=frame, salt=6, used_slots=used_poster_slots, kind="portrait")
        bb.add_struct(_CLP_STRUCT, px, py, vz, tx, ty, nx, ny)
        bb.add_poster_quad(px - nx * 0.11, py - ny * 0.11, vz + 0.48, tx, ty, -nx, -ny, 1.20, 1.78, vslot)
        bb.add_poster_quad(px + nx * 0.11, py + ny * 0.11, vz + 0.48, -tx, -ty, nx, ny, 1.20, 1.78, vslot_back)
        ecl = furniture._nearest_edge_info(px, py, cdata)[0] if cdata is not None else 99.0
        placements.append({"kind": "clp", "x": px, "y": py, "z": vz, "road_z": round(road_z, 3), "edge_clear_m": round(ecl, 3), "poster_slot": vslot})
        occupied_xy.append((px, py, 2.0))
        counts["clps"] += 1

    # 2b. Standalone City-Light Posters (CLPs) only at dense commercial plazas/arterials (never ordinary residential streets)
    if len(bld_bboxes) >= 20 and cdata is not None and counts["clps"] < max_clps:
        clp_xy: list[tuple[float, float]] = [(p["x"], p["y"]) for p in placements if p["kind"] in ("clp", "bus_shelter")]
        for r_idx, entry in enumerate(roads or ()):
            if counts["clps"] >= max_clps:
                break
            if len(entry) < 3:
                continue
            _fid, sp, pts = entry[0], entry[1], np.asarray(entry[2], dtype=np.float64)
            cls = str(getattr(sp, "cls", "") or "").lower()
            hw = float(getattr(sp, "width", 0.0) or 0.0) * 0.5
            if cls not in URBAN_CLP_CLASSES or hw <= 0.0 or len(pts) < 2:
                continue
            for k in range(len(pts) - 1):
                if counts["clps"] >= max_clps:
                    break
                a = pts[k, :2]
                b = pts[k + 1, :2]
                dx, dy = float(b[0] - a[0]), float(b[1] - a[1])
                seg_len = math.hypot(dx, dy)
                if seg_len < 12.0:
                    continue
                tx, ty = dx / seg_len, dy / seg_len
                px0 = float(a[0]) + tx * min(8.0, 0.35 * seg_len)
                py0 = float(a[1]) + ty * min(8.0, 0.35 * seg_len)
                for side in (1.0, -1.0):
                    nx, ny = side * ty, -side * tx
                    vx = px0 + nx * (hw + SHELTER_CLEAR_M + 0.32)
                    vy = py0 + ny * (hw + SHELTER_CLEAR_M + 0.32)
                    if not _in_tile_bbox(vx, vy):
                        continue
                    if any((vx - cx0) ** 2 + (vy - cy0) ** 2 < CLP_MIN_SPACING_M ** 2 for cx0, cy0 in clp_xy):
                        continue
                    if not _check_footprint_clear(vx, vy, tx, ty, nx, ny, 0.68, 0.15, cdata, SHELTER_CLEAR_M):
                        continue
                    if _footprint_inside_any_building(vx, vy, tx, ty, nx, ny, 0.68, 0.15, bld_bboxes, margin=0.35) or _too_close(vx, vy, 2.0):
                        continue
                    vz = float(gfn(vx, vy))
                    road_z = float(gfn(px0, py0)) if has_gfn else vz
                    if not (math.isfinite(vz) and math.isfinite(road_z)) or abs(vz - road_z) > MAX_ROAD_GROUND_DZ_M:
                        continue
                    vslot = _pick_poster_slot(vx, vy, region_id, frame=frame, salt=7, used_slots=used_poster_slots, kind="portrait")
                    used_poster_slots.add(vslot)
                    vslot_back = _pick_poster_slot(vx, vy, region_id, frame=frame, salt=8, used_slots=used_poster_slots, kind="portrait")
                    bb.add_struct(_CLP_STRUCT, vx, vy, vz, tx, ty, nx, ny)
                    bb.add_poster_quad(vx - nx * 0.11, vy - ny * 0.11, vz + 0.48, tx, ty, -nx, -ny, 1.20, 1.78, vslot)
                    bb.add_poster_quad(vx + nx * 0.11, vy + ny * 0.11, vz + 0.48, -tx, -ty, nx, ny, 1.20, 1.78, vslot_back)
                    ecl = furniture._nearest_edge_info(vx, vy, cdata)[0]
                    placements.append({"kind": "clp", "x": vx, "y": vy, "z": vz, "road_z": round(road_z, 3), "edge_clear_m": round(ecl, 3), "poster_slot": vslot})
                    occupied_xy.append((vx, vy, 1.8))
                    clp_xy.append((vx, vy))
                    counts["clps"] += 1
                    break

    # 3. 18/1 Roadside Billboards along commercial/arterial corridors (>= 320 m spacing, <= 2 per tile, >= 2.5 m clear)
    # Deduplicated by half-open tile_bbox AND deterministic world-space grid cell so adjacent tiles never overlap.
    bb_obstacles: list[tuple[float, float]] = []
    for bs in bus_stops or ():
        bxy = bs.get("xy")
        if bxy is not None:
            bb_obstacles.append((float(bxy[0]), float(bxy[1])))
    for pl in placements:
        if pl["kind"] in ("bus_shelter", "clp"):
            bb_obstacles.append((float(pl["x"]), float(pl["y"])))
    for pole in poles or ():
        if len(pole) >= 2:
            bb_obstacles.append((float(pole[0]), float(pole[1])))

    def _near_bb_obstacle(x: float, y: float) -> bool:
        r2 = BILLBOARD_OBSTACLE_CLEAR_M * BILLBOARD_OBSTACLE_CLEAR_M
        for ox, oy in bb_obstacles:
            if (x - ox) ** 2 + (y - oy) ** 2 < r2:
                return True
        return False

    billboard_xy: list[tuple[float, float]] = []
    billboard_cells: set[tuple[int, int]] = set()
    for r_idx, entry in enumerate(roads or ()):
        if counts["billboards"] >= max_billboards:
            break
        if len(entry) >= 3:
            _fid, sp, pts = entry[0], entry[1], np.asarray(entry[2], dtype=np.float64)
            cls = str(getattr(sp, "cls", "") or "").lower()
            hw = float(getattr(sp, "width", 0.0) or 0.0) * 0.5
        else:
            continue
        if cls not in ARTERIAL_CLASSES or hw <= 0.0 or len(pts) < 2:
            continue

        acc_dist = 260.0  # allow first candidate on arterial segments >= 60 m; global spacing >= 320 m enforced below
        for k in range(len(pts) - 1):
            if counts["billboards"] >= max_billboards:
                break
            a = pts[k, :2]
            b = pts[k + 1, :2]
            dx, dy = float(b[0] - a[0]), float(b[1] - a[1])
            seg_len = math.hypot(dx, dy)
            if seg_len < 1.0:
                continue
            tx, ty = dx / seg_len, dy / seg_len
            acc_dist += seg_len
            if acc_dist < BILLBOARD_MIN_SPACING_M:
                continue

            mx, my = 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[1]) + float(b[1]))
            if any((mx - ox) ** 2 + (my - oy) ** 2 < BILLBOARD_MIN_SPACING_M ** 2 for ox, oy in billboard_xy):
                continue

            placed_bb = False
            first_side = -1.0 if (r_idx + k) % 2 == 1 else 1.0
            for side in (first_side, -first_side):
                nx, ny = side * ty, -side * tx
                # Angle 30 deg (within 25..45 deg) toward oncoming traffic on this verge side
                ang = math.radians(30.0) * (-side)
                ca, sa = math.cos(ang), math.sin(ang)
                btx, bty = tx * ca - ty * sa, tx * sa + ty * ca
                bnx, bny = -bty, btx
                if bnx * nx + bny * ny < 0.0:
                    bnx, bny = -bnx, -bny

                # Account for rotated 3.76 m board half-projection toward carriageway so all 4 corners clear >= 2.5 m
                rot_proj = abs(1.92 * (btx * nx + bty * ny)) + 0.16
                bx = mx + nx * (hw + BILLBOARD_CLEAR_M + rot_proj + 0.25)
                by = my + ny * (hw + BILLBOARD_CLEAR_M + rot_proj + 0.25)

                if not _in_tile_bbox(bx, by):
                    continue
                wx, wy = _world_xy_for_key(bx, by, frame=frame)
                bb_cell = (int(math.floor(wx / BILLBOARD_GRID_M)), int(math.floor(wy / BILLBOARD_GRID_M)))
                if bb_cell in billboard_cells:
                    continue
                if any((bx - ox) ** 2 + (by - oy) ** 2 < BILLBOARD_MIN_SPACING_M ** 2 for ox, oy in billboard_xy):
                    continue
                if not _check_footprint_clear(bx, by, btx, bty, bnx, bny, 1.92, 0.22, cdata, BILLBOARD_CLEAR_M):
                    continue
                if _footprint_inside_any_building(bx, by, btx, bty, bnx, bny, 1.92, 0.22, bld_bboxes, margin=BILLBOARD_BLD_CLEAR_M):
                    continue
                if _near_bb_obstacle(bx, by) or _too_close(bx, by, BILLBOARD_OBSTACLE_CLEAR_M):
                    continue

                # Ground to highest point across center + both legs so poster bottom is always >= 1.8 m above ground,
                # and reject any billboard on steep embankments or > 3.0 m above/below the adjacent road.
                g_c = float(gfn(bx, by))
                g_l = float(gfn(bx - 1.25 * btx, by - 1.25 * bty))
                g_r = float(gfn(bx + 1.25 * btx, by + 1.25 * bty))
                road_z = float(gfn(mx, my)) if has_gfn else g_c
                if not (math.isfinite(g_c) and math.isfinite(g_l) and math.isfinite(g_r) and math.isfinite(road_z)):
                    continue
                bz = max(g_c, g_l, g_r)
                if abs(bz - road_z) > MAX_ROAD_GROUND_DZ_M or abs(g_c - road_z) > MAX_ROAD_GROUND_DZ_M:
                    continue
                if (bz - min(g_c, g_l, g_r)) > MAX_BILLBOARD_LEG_SLOPE_M:
                    continue
                slot = _pick_poster_slot(bx, by, region_id, frame=frame, salt=11, used_slots=used_poster_slots, kind="landscape")
                used_poster_slots.add(slot)
                back_slot = _pick_poster_slot(bx, by, region_id, frame=frame, salt=13, used_slots=used_poster_slots, kind="landscape")
                bb.add_struct(_BILLBOARD_STRUCT, bx, by, bz, btx, bty, bnx, bny)
                # Double-sided illuminated poster faces (3.60 m x 2.50 m) separated by 0.26 m (>= 0.22 m housing depth)
                poster_z0 = bz + BILLBOARD_POSTER_Z0
                bb.add_poster_quad(bx - bnx * 0.13, by - bny * 0.13, poster_z0, btx, bty, -bnx, -bny, 3.60, 2.50, slot)
                bb.add_poster_quad(bx + bnx * 0.13, by + bny * 0.13, poster_z0, -btx, -bty, bnx, bny, 3.60, 2.50, back_slot)

                ecl = furniture._nearest_edge_info(bx, by, cdata)[0] if cdata is not None else 99.0
                placements.append({
                    "kind": "billboard", "x": bx, "y": by, "z": bz,
                    "road_z": round(road_z, 3),
                    "poster_z0": round(poster_z0, 3),
                    "edge_clear_m": round(ecl, 3), "poster_slot": slot,
                    "world_cell": bb_cell,
                })
                occupied_xy.append((bx, by, 4.5))
                billboard_xy.append((bx, by))
                billboard_cells.add(bb_cell)
                counts["billboards"] += 1
                acc_dist = 0.0
                placed_bb = True
                break
            if placed_bb:
                continue

    # 4. Sidewalk Cafe Seating (`amenity=cafe` / `restaurant`) on wide sidewalks (walk >= 2.8 m)
    for idx, cf in enumerate(cafes or ()):
        if counts["cafes"] >= max_cafes:
            break
        walk_w = float(cf.get("sidewalk_width", 0.0))
        if walk_w < CAFE_MIN_SIDEWALK_M:
            continue
        cx, cy = float(cf["xy"][0]), float(cf["xy"][1])
        tx, ty = float(cf.get("tangent", (1.0, 0.0))[0]), float(cf.get("tangent", (1.0, 0.0))[1])
        nx, ny = float(cf.get("normal", (0.0, 1.0))[0]), float(cf.get("normal", (0.0, 1.0))[1])
        # Hug building facade (~0.95 m out from wall) leaving >= 1.2 m pedestrian + road clearance
        base_x = cx + nx * 0.95
        base_y = cy + ny * 0.95
        cz = float(cf.get("z", gfn(base_x, base_y)))
        n_tables = min(3, max(1, int(cf.get("tables", 2))))
        placed_any = False
        for t_i in range(n_tables):
            off = (t_i - 0.5 * (n_tables - 1)) * 2.15
            tx_pos = base_x + tx * off
            ty_pos = base_y + ty * off
            if not _in_tile_bbox(tx_pos, ty_pos):
                continue
            if not _check_footprint_clear(tx_pos, ty_pos, tx, ty, nx, ny, 0.80, 0.50, cdata, CAFE_CLEAR_M):
                continue
            if _too_close(tx_pos, ty_pos, 1.3):
                continue
            tpl = _CAFE_TEMPLATES[(idx + t_i) % len(_CAFE_TEMPLATES)]
            bb.add_struct(tpl, tx_pos, ty_pos, cz, tx, ty, nx, ny)
            ecl = furniture._nearest_edge_info(tx_pos, ty_pos, cdata)[0] if cdata is not None else 99.0
            placements.append({"kind": "cafe_table", "x": tx_pos, "y": ty_pos, "z": cz, "edge_clear_m": round(ecl, 3), "poster_slot": -1})
            occupied_xy.append((tx_pos, ty_pos, 1.1))
            placed_any = True
        if placed_any:
            counts["cafes"] += 1

    mesh = bb.finalize()
    if mesh is None:
        return None
    return {
        "mesh": mesh,
        "placements": placements,
        "counts": counts,
        "poster_material": poster_mat,
    }
