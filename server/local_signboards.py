"""Runtime multilingual local signboard synthesizer + per-tile BC7 DDS atlas & 1-draw-call batcher.

For any OSM `shop=*` or commercial `amenity` (`restaurant`, `cafe`, `bakery`,
`pharmacy`, `bank`, `fast_food`, `supermarket`, `electronics`, `clothes`,
`hairdresser`, etc.) with a `name=*` tag that does NOT match a pre-baked Tier-1
brand logo:
  1. Synthesizes a backlit shopfront fascia sign on-the-fly in Pillow with
     category-matched palette, crisp vector category icon badge, and multilingual
     typography supporting Latin, Arabic (RTL + HarfBuzz/FriBidi shaping via
     libraqm), Cyrillic, and Greek scripts.
  2. Packs all synthesized signs for a near tile into ONE compact per-tile BC7
     DDS atlas (`512x512` for <=16 signs, `1024x512` for 17..32 signs) + emissive
     night glow mask.
  3. Batches all shopfront sign quads in that tile into ONE combined static mesh
     mounted cleanly on each building's street-facing facade (strictly >= 0.55 m
     clear of paved carriageways, never overlapping upper-floor windows).
"""

from __future__ import annotations

from collections import OrderedDict
import functools
import hashlib
import math
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, features as pil_features

import bc7
import furniture
import global_brands

_SERVER_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SERVER_DIR.parent

LOCAL_SIGN_AMENITIES = frozenset({
    "restaurant",
    "cafe",
    "bakery",
    "pharmacy",
    "bank",
    "fast_food",
    "supermarket",
    "electronics",
    "clothes",
    "hairdresser",
    "bar",
    "pub",
    "ice_cream",
    "dentist",
    "doctors",
    "clinic",
    "post_office",
})

# Category-matched palettes: (bg_rgb, fg_rgb, accent_rgb, icon_kind)
CATEGORY_PALETTES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], str]] = {
    "restaurant":   ((92, 24, 30),   (255, 248, 236), (232, 186, 86),  "fork_knife"),
    "cafe":         ((56, 38, 28),   (252, 244, 228), (226, 174, 96),  "coffee"),
    "bakery":       ((126, 72, 34),  (255, 248, 232), (246, 204, 112), "wheat"),
    "pharmacy":     ((14, 116, 62),  (255, 255, 255), (120, 238, 152), "cross"),
    "bank":         ((18, 46, 92),   (255, 255, 255), (228, 188, 72),  "pillars"),
    "fast_food":    ((196, 36, 28),  (255, 255, 255), (255, 212, 42),  "burger"),
    "supermarket":  ((24, 108, 52),  (255, 255, 255), (246, 198, 42),  "cart"),
    "grocery":      ((32, 118, 54),  (255, 255, 255), (244, 188, 46),  "cart"),
    "electronics":  ((22, 54, 104),  (244, 250, 255), (66, 196, 244),  "bolt"),
    "clothes":      ((32, 34, 42),   (248, 246, 242), (214, 186, 138), "hanger"),
    "hairdresser":  ((84, 34, 72),   (255, 248, 252), (236, 178, 206), "scissors"),
    "hair_salon":   ((84, 34, 72),   (255, 248, 252), (236, 178, 206), "scissors"),
    "butcher":      ((142, 24, 30),  (255, 248, 242), (244, 214, 178), "diamond"),
    "florist":      ((38, 102, 56),  (255, 252, 244), (244, 154, 178), "leaf"),
    "books":        ((36, 58, 92),   (252, 246, 232), (228, 188, 92),  "square"),
    "optician":     ((20, 82, 118),  (255, 255, 255), (124, 214, 242), "circle"),
    "default":      ((34, 52, 76),   (248, 250, 252), (224, 176, 72),  "store"),
}

SLOT_W = 256
SLOT_H = 64
SLOT_INSET_PX = 4
MIN_CARRIAGEWAY_CLEAR_M = 0.55

_RAQM_AVAILABLE = bool(pil_features.check("raqm"))

_ARABIC_FONTS = (
    "/usr/share/fonts/google-noto-vf/NotoSansArabic[wght].ttf",
    "/usr/share/fonts/google-droid-sans-fonts/DroidKufi-Bold.ttf",
    "/usr/share/fonts/google-noto-vf/NotoNaskhArabic[wght].ttf",
    "/usr/share/fonts/vazirmatn-vf-fonts/Vazirmatn[wght].ttf",
    "/usr/share/fonts/google-droid-sans-fonts/DroidKufi-Regular.ttf",
)

_LATIN_CYR_GREEK_FONTS = (
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    "/usr/share/fonts/open-sans/OpenSans-Bold.ttf",
    str(_REPO_ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
    "/usr/share/fonts/google-noto-vf/NotoSans[wght].ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
)


def detect_script(text: str) -> str:
    """Detect dominant script of `text`: 'arabic', 'cyrillic', 'greek', or 'latin'."""
    for ch in text or "":
        cp = ord(ch)
        if (0x0600 <= cp <= 0x06FF) or (0x0750 <= cp <= 0x077F) or (0x08A0 <= cp <= 0x08FF) or (0xFB50 <= cp <= 0xFDFF) or (0xFE70 <= cp <= 0xFEFF):
            return "arabic"
        if 0x0400 <= cp <= 0x04FF:
            return "cyrillic"
        if 0x0370 <= cp <= 0x03FF:
            return "greek"
    return "latin"


@functools.lru_cache(maxsize=64)
def _load_font(script: str, size: int) -> ImageFont.FreeTypeFont:
    candidates = _ARABIC_FONTS if script == "arabic" else _LATIN_CYR_GREEK_FONTS
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    for path in _LATIN_CYR_GREEK_FONTS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


_OVERTURE_CAT_MAP: dict[str, str] = {
    "restaurant": "restaurant",
    "casual_eatery": "restaurant",
    "cafe": "cafe",
    "coffee_shop": "cafe",
    "bakery": "bakery",
    "pharmacy": "pharmacy",
    "bank": "bank",
    "bank_or_credit_union": "bank",
    "fast_food": "fast_food",
    "fast_food_restaurant": "fast_food",
    "supermarket": "supermarket",
    "grocery": "grocery",
    "grocery_store": "grocery",
    "convenience_store": "grocery",
    "electronics": "electronics",
    "electronics_store": "electronics",
    "clothes": "clothes",
    "clothing_store": "clothes",
    "fashion_and_apparel_store": "clothes",
    "hairdresser": "hairdresser",
    "hair_salon": "hair_salon",
    "butcher": "butcher",
    "florist": "florist",
    "books": "books",
    "bookstore": "books",
    "optician": "optician",
    "bar": "bar",
    "pub": "pub",
    "ice_cream": "ice_cream",
    "ice_cream_shop": "ice_cream",
    "dentist": "dentist",
    "doctor": "doctors",
    "doctors": "doctors",
    "clinic": "clinic",
    "post_office": "post_office",
    "shopping": "default",
    "retail": "default",
}


def is_eligible_local_poi(tags: dict) -> tuple[bool, str, str]:
    """Return `(eligible, category, name)` for an OSM or Overture POI dict.

    Eligible when it has a non-empty `name`, represents a `shop=*`, supported
    `amenity=*`, or mapped Overture retail/food/service category, and does NOT
    match a pre-baked Tier-1 global brand.
    """
    if not isinstance(tags, dict):
        return False, "", ""
    name = " ".join(str(tags.get("name") or "").split()).strip()
    if not name:
        return False, "", ""
    shop = str(tags.get("shop") or "").strip().lower()
    amenity = str(tags.get("amenity") or "").strip().lower()
    raw_cat = str(tags.get("category") or tags.get("taxonomy") or tags.get("basic_category") or "").strip().lower()
    cat = ""
    if shop and shop not in ("no", "none", "vacant", "false", "0"):
        cat = "default" if shop == "yes" else shop
    elif amenity in LOCAL_SIGN_AMENITIES:
        cat = amenity
    elif raw_cat in _OVERTURE_CAT_MAP:
        cat = _OVERTURE_CAT_MAP[raw_cat]
    elif raw_cat in LOCAL_SIGN_AMENITIES:
        cat = raw_cat
    else:
        return False, "", ""

    # Skip if matched by Tier-1 global brand
    sp, _, _ = global_brands.match_global_brand(
        tags.get("brand:wikidata") or tags.get("brand_wikidata"),
        tags.get("brand"),
        name,
        cat,
        lat=tags.get("lat"),
        lon=tags.get("lon"),
    )
    if sp is not None:
        return False, "", ""
    return True, cat, name


def _draw_category_icon(draw: ImageDraw.ImageDraw, icon: str, cx: float, cy: float, r: float, color: tuple[int, int, int], bg: tuple[int, int, int]):
    if icon == "cross":
        t = max(2.5, r * 0.34)
        draw.rectangle([cx - t, cy - r, cx + t, cy + r], fill=color)
        draw.rectangle([cx - r, cy - t, cx + r, cy + t], fill=color)
    elif icon == "coffee":
        draw.rounded_rectangle([cx - r * 0.65, cy - r * 0.35, cx + r * 0.45, cy + r * 0.72], radius=3, fill=color)
        draw.arc([cx + r * 0.22, cy - r * 0.18, cx + r * 0.85, cy + r * 0.46], start=270, end=90, fill=color, width=2)
    elif icon == "fork_knife":
        draw.rectangle([cx - r * 0.55, cy - r * 0.75, cx - r * 0.32, cy + r * 0.82], fill=color)
        draw.rectangle([cx + r * 0.25, cy - r * 0.75, cx + r * 0.55, cy + r * 0.82], fill=color)
        draw.rectangle([cx - r * 0.72, cy - r * 0.75, cx - r * 0.18, cy - r * 0.15], fill=color)
    elif icon == "wheat":
        draw.line([(cx, cy + r * 0.85), (cx, cy - r * 0.75)], fill=color, width=2)
        for dy in (-0.45, -0.05, 0.35):
            draw.ellipse([cx - r * 0.65, cy + dy * r - 3, cx - 2, cy + dy * r + 3], fill=color)
            draw.ellipse([cx + 2, cy + dy * r - 3, cx + r * 0.65, cy + dy * r + 3], fill=color)
    elif icon == "pillars":
        draw.polygon([(cx, cy - r * 0.9), (cx + r * 0.85, cy - r * 0.3), (cx - r * 0.85, cy - r * 0.3)], fill=color)
        draw.rectangle([cx - r * 0.85, cy + r * 0.58, cx + r * 0.85, cy + r * 0.85], fill=color)
        for dx in (-0.52, 0.0, 0.52):
            draw.rectangle([cx + dx * r - 2, cy - r * 0.2, cx + dx * r + 2, cy + r * 0.52], fill=color)
    elif icon == "cart":
        draw.polygon([(cx - r * 0.8, cy - r * 0.45), (cx + r * 0.85, cy - r * 0.45), (cx + r * 0.55, cy + r * 0.32), (cx - r * 0.52, cy + r * 0.32)], fill=color)
        draw.ellipse([cx - r * 0.48, cy + r * 0.44, cx - r * 0.12, cy + r * 0.80], fill=color)
        draw.ellipse([cx + r * 0.22, cy + r * 0.44, cx + r * 0.58, cy + r * 0.80], fill=color)
    elif icon == "bolt":
        draw.polygon([(cx + r * 0.15, cy - r * 0.9), (cx - r * 0.55, cy + r * 0.08), (cx, cy + r * 0.08), (cx - r * 0.15, cy + r * 0.9), (cx + r * 0.55, cy - r * 0.08), (cx, cy - r * 0.08)], fill=color)
    elif icon == "scissors":
        draw.line([(cx - r * 0.6, cy - r * 0.65), (cx + r * 0.65, cy + r * 0.55)], fill=color, width=2)
        draw.line([(cx + r * 0.6, cy - r * 0.65), (cx - r * 0.65, cy + r * 0.55)], fill=color, width=2)
        draw.ellipse([cx - r * 0.72, cy + r * 0.28, cx - r * 0.24, cy + r * 0.76], outline=color, width=2)
        draw.ellipse([cx + r * 0.24, cy + r * 0.28, cx + r * 0.72, cy + r * 0.76], outline=color, width=2)
    elif icon == "hanger":
        draw.polygon([(cx, cy - r * 0.35), (cx + r * 0.85, cy + r * 0.45), (cx - r * 0.85, cy + r * 0.45)], outline=color, width=2)
        draw.arc([cx - r * 0.22, cy - r * 0.85, cx + r * 0.22, cy - r * 0.35], start=180, end=30, fill=color, width=2)
    elif icon == "burger":
        draw.pieslice([cx - r * 0.75, cy - r * 0.75, cx + r * 0.75, cy + r * 0.15], start=180, end=360, fill=color)
        draw.rectangle([cx - r * 0.78, cy - r * 0.08, cx + r * 0.78, cy + r * 0.18], fill=bg)
        draw.rectangle([cx - r * 0.75, cy + r * 0.22, cx + r * 0.75, cy + r * 0.62], fill=color)
    else:
        draw.rounded_rectangle([cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72], radius=3, fill=color)


def _render_sign_slot(
    da: ImageDraw.ImageDraw,
    de: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    name: str,
    category: str,
) -> str:
    """Render one multilingual shopfront fascia slot and return its detected script."""
    x1 = x0 + SLOT_W
    y1 = y0 + SLOT_H
    pad = SLOT_INSET_PX
    bg, fg, accent, icon = CATEGORY_PALETTES.get(category, CATEGORY_PALETTES["default"])
    script = detect_script(name)

    # Dark fascia housing bezel
    da.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(22, 24, 28, 255))
    ix0, iy0 = x0 + pad, y0 + pad
    ix1, iy1 = x1 - pad - 1, y1 - pad - 1
    da.rounded_rectangle([ix0, iy0, ix1, iy1], radius=4, fill=bg + (255,), outline=accent + (255,), width=2)

    em_bg = tuple(min(255, int(c * 0.42)) for c in bg)
    de.rounded_rectangle([ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2], radius=3, fill=em_bg + (255,))

    # Place icon badge on right for RTL Arabic, left for LTR scripts
    is_rtl = script == "arabic"
    icon_r = 13.0
    if is_rtl:
        icx = ix1 - 22.0
        tx0, tx1 = ix0 + 8, ix1 - 42
    else:
        icx = ix0 + 22.0
        tx0, tx1 = ix0 + 42, ix1 - 8
    icy = (iy0 + iy1) * 0.5

    _draw_category_icon(da, icon, icx, icy, icon_r, accent, bg)
    _draw_category_icon(de, icon, icx, icy, icon_r, accent, em_bg)

    label = name.strip()
    if len(label) > 26:
        label = label[:25].rstrip() + "…"

    avail_w = max(40, tx1 - tx0)
    avail_h = max(20, (iy1 - iy0) - 10)
    text_kwargs = {}
    if is_rtl and _RAQM_AVAILABLE:
        text_kwargs = {"direction": "rtl", "language": "ar"}
    elif is_rtl and not _RAQM_AVAILABLE:
        label = label[::-1]

    font = _load_font(script, 22)
    bx = (0, 0, 1, 1)
    for sz in (24, 21, 19, 17, 15, 13, 11):
        font = _load_font(script, sz)
        try:
            bx = da.textbbox((0, 0), label, font=font, **text_kwargs)
        except Exception:
            text_kwargs = {}
            bx = da.textbbox((0, 0), label, font=font)
        if (bx[2] - bx[0]) <= avail_w and (bx[3] - bx[1]) <= avail_h:
            break

    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    tx = tx0 + max(0.0, (avail_w - tw) * 0.5) - bx[0]
    ty = (iy0 + 5) + max(0.0, (avail_h - th) * 0.5) - bx[1]

    da.text((tx, ty), label, font=font, fill=fg + (255,), **text_kwargs)
    em_fg = tuple(min(255, int(c * 0.95) + 10) for c in fg)
    de.text((tx, ty), label, font=font, fill=em_fg + (255,), **text_kwargs)
    return script


_ATLAS_CACHE_MAX = 64
_ATLAS_CACHE: OrderedDict[tuple, dict] = OrderedDict()


def synthesize_tile_sign_atlas(
    entries: list[tuple[str, str]],
    fast_mode: bool = True,
) -> dict:
    """Synthesize a compact per-tile BC7 DDS atlas (`512x512` or `1024x512`) for `(name, category)` pairs.

    Returns dict with `atlas_b_dds`, `atlas_e_dds`, `width`, `height`, `uv_map` (`(name, cat) -> uv_rect`),
    `scripts` (`(name, cat) -> script`).
    """
    unique: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for name, cat in entries:
        key = (str(name).strip(), str(cat or "default").strip().lower())
        if not key[0] or key in seen:
            continue
        seen.add(key)
        unique.append(key)
        if len(unique) >= 32:
            break

    if not unique:
        return {"atlas_b_dds": b"", "atlas_e_dds": b"", "width": 0, "height": 0, "uv_map": {}, "scripts": {}}

    cache_key = (bool(fast_mode), tuple(unique))
    cached = _ATLAS_CACHE.get(cache_key)
    if cached is not None:
        _ATLAS_CACHE.move_to_end(cache_key)
        return cached

    cols = 2 if len(unique) <= 16 else 4
    rows = 8
    atlas_w = cols * SLOT_W   # 512 or 1024
    atlas_h = rows * SLOT_H   # 512

    albedo = Image.new("RGBA", (atlas_w, atlas_h), (24, 26, 30, 255))
    emissive = Image.new("RGBA", (atlas_w, atlas_h), (0, 0, 0, 255))
    da = ImageDraw.Draw(albedo)
    de = ImageDraw.Draw(emissive)

    uv_map: dict[tuple[str, str], tuple[float, float, float, float]] = {}
    scripts: dict[tuple[str, str], str] = {}
    inv_w = 1.0 / float(atlas_w)
    inv_h = 1.0 / float(atlas_h)

    for idx, (name, cat) in enumerate(unique):
        col = idx % cols
        row = idx // cols
        x0 = col * SLOT_W
        y0 = row * SLOT_H
        script = _render_sign_slot(da, de, x0, y0, name, cat)
        u0 = (x0 + SLOT_INSET_PX) * inv_w
        v0 = (y0 + SLOT_INSET_PX) * inv_h
        u1 = (x0 + SLOT_W - SLOT_INSET_PX) * inv_w
        v1 = (y0 + SLOT_H - SLOT_INSET_PX) * inv_h
        uv_map[(name, cat)] = (u0, v0, u1, v1)
        scripts[(name, cat)] = script

    b_dds = bc7.encode_bc7_dds(np.asarray(albedo, dtype=np.uint8), srgb=True, fast_mode=fast_mode)
    e_dds = bc7.encode_bc7_dds(np.asarray(emissive, dtype=np.uint8), srgb=True, fast_mode=fast_mode)

    res = {
        "atlas_b_dds": b_dds,
        "atlas_e_dds": e_dds,
        "width": atlas_w,
        "height": atlas_h,
        "uv_map": uv_map,
        "scripts": scripts,
    }
    _ATLAS_CACHE[cache_key] = res
    while len(_ATLAS_CACHE) > _ATLAS_CACHE_MAX:
        _ATLAS_CACHE.popitem(last=False)
    return res


def _find_street_facing_wall(ring_xy: np.ndarray, cdata) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], float] | None:
    """Pick the longest/closest street-facing wall of a building polygon ring.

    Returns `(mid_xy, tangent_xy, outward_normal_xy, wall_len)` or `None`.
    """
    pts = np.asarray(ring_xy, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 3:
        return None
    if np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    if len(pts) < 3:
        return None

    # Signed area to determine winding so outward normal always points outside building
    x = pts[:, 0]
    y = pts[:, 1]
    signed_area = 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
    ccw = signed_area >= 0.0

    best = None
    best_score = -1e18
    n = len(pts)
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        dx = float(b[0] - a[0])
        dy = float(b[1] - a[1])
        seg_len = math.hypot(dx, dy)
        if seg_len < 3.2:
            continue
        tx, ty = dx / seg_len, dy / seg_len
        # Outward normal: right-hand of CCW edge, left-hand of CW edge
        nx, ny = (ty, -tx) if ccw else (-ty, tx)
        mx, my = 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[1]) + float(b[1]))

        if cdata is not None:
            ec, _, _, _, _, _, in_apron = furniture._nearest_edge_info(mx + nx * 0.18, my + ny * 0.18, cdata)
            if in_apron or ec < MIN_CARRIAGEWAY_CLEAR_M:
                continue
            # Prefer walls close to street (1..18 m) and wide enough for a fascia
            score = min(seg_len, 12.0) * 0.3 - abs(ec - 3.5)
        else:
            score = seg_len

        if score > best_score:
            best_score = score
            best = ((mx, my), (tx, ty), (nx, ny), seg_len)
    return best


def build_tile_local_signboards(
    pois: list[dict],
    buildings_list: list[dict] | None = None,
    roads_or_cdata=None,
    tile_key: str = "tile",
    fast_mode: bool = True,
) -> dict | None:
    """Synthesize local signboards for a tile and batch them into 1 combined static mesh + 1 BC7 atlas.

    Each POI dict in `pois` may contain:
      - OSM tags: `name`, `shop`, `amenity`, `brand`, `brand:wikidata`
      - Optional geometry: `xy` `(x, y)`, `z` (ground height), or explicit `facade`
        (`center`, `tangent`, `normal`, `wall_len`).
    Each building dict in `buildings_list` (optional) may contain:
      - `ring_xy`: (N, 2) array, `z`: ground height, `height`: building height.
    """
    cdata = None
    if roads_or_cdata is not None:
        cdata = (
            roads_or_cdata
            if (isinstance(roads_or_cdata, tuple) and len(roads_or_cdata) == 2 and isinstance(roads_or_cdata[0], tuple))
            else furniture.prepare_carriageway_clearance(roads_or_cdata)
        )

    eligible_items: list[tuple[dict, str, str]] = []
    for p in pois or ():
        ok, cat, name = is_eligible_local_poi(p)
        if ok:
            eligible_items.append((p, cat, name))

    if not eligible_items:
        return None

    # Pre-compute building centroids for fast nearest-building lookup
    bld_rings = []
    bld_centers = []
    for b in buildings_list or ():
        ring = np.asarray(b.get("ring_xy"), dtype=np.float64)
        if ring.ndim == 2 and len(ring) >= 3:
            bld_rings.append((ring, float(b.get("z", 0.0)), float(b.get("height", 6.0))))
            bld_centers.append((float(ring[:, 0].mean()), float(ring[:, 1].mean())))
    bld_centers_arr = np.asarray(bld_centers, dtype=np.float64) if bld_centers else None

    placed: list[dict] = []
    for poi, cat, name in eligible_items:
        facade = poi.get("facade")
        if facade is not None:
            cx, cy = float(facade["center"][0]), float(facade["center"][1])
            cz = float(facade["center"][2])
            tx, ty = float(facade["tangent"][0]), float(facade["tangent"][1])
            nx, ny = float(facade["normal"][0]), float(facade["normal"][1])
            wall_len = float(facade.get("wall_len", 5.0))
        else:
            pxy = poi.get("xy")
            if pxy is None or bld_centers_arr is None:
                continue
            px, py = float(pxy[0]), float(pxy[1])
            d2 = (bld_centers_arr[:, 0] - px) ** 2 + (bld_centers_arr[:, 1] - py) ** 2
            bi = int(np.argmin(d2))
            if float(d2[bi]) > 25.0 * 25.0:
                continue
            ring, gz, bh = bld_rings[bi]
            if bh < 3.6:
                continue
            wall = _find_street_facing_wall(ring, cdata)
            if wall is None:
                continue
            (cx, cy), (tx, ty), (nx, ny), wall_len = wall
            # Mount cleanly between ground-floor storefront and upper-floor windows
            cz = gz + min(2.85, max(2.2, bh - 1.15))

        # Final carriageway clearance check on the mounted sign center + corners
        sign_w = min(3.4, max(1.8, wall_len * 0.55))
        sign_h = 0.72
        ox = cx + nx * 0.12
        oy = cy + ny * 0.12
        if cdata is not None:
            hw = 0.5 * sign_w
            ok_clear = True
            for sx, sy in (
                (ox, oy),
                (ox - tx * hw, oy - ty * hw),
                (ox + tx * hw, oy + ty * hw),
            ):
                ec, _, _, _, _, _, in_apron = furniture._nearest_edge_info(sx, sy, cdata)
                if in_apron or ec < MIN_CARRIAGEWAY_CLEAR_M:
                    ok_clear = False
                    break
            if not ok_clear:
                continue

        placed.append({
            "name": name,
            "category": cat,
            "center": (ox, oy, cz),
            "tangent": (tx, ty),
            "normal": (nx, ny),
            "width": sign_w,
            "height": sign_h,
        })
        if len(placed) >= 32:
            break

    if not placed:
        return None

    atlas = synthesize_tile_sign_atlas([(p["name"], p["category"]) for p in placed], fast_mode=fast_mode)
    if not atlas["atlas_b_dds"]:
        return None

    h_hex = hashlib.sha1(str(tile_key).encode("utf-8")).hexdigest()[:10]
    mat_name = f"bne_de_sh_{h_hex}"

    n = len(placed)
    verts = np.empty((n * 4, 3), dtype=np.float32)
    norms = np.empty((n * 4, 3), dtype=np.float32)
    uvs = np.empty((n * 4, 2), dtype=np.float32)
    tris = np.empty((n * 2, 3), dtype=np.int32)
    colors = np.full((n * 4, 4), 255, dtype=np.uint8)

    sign_meta = []
    for i, item in enumerate(placed):
        key = (item["name"], item["category"])
        u0, v0, u1, v1 = atlas["uv_map"][key]
        ox, oy, cz = item["center"]
        tx, ty = item["tangent"]
        nx, ny = item["normal"]
        nlen = math.hypot(nx, ny)
        if nlen > 1e-6:
            nx, ny = nx / nlen, ny / nlen
            tx, ty = -ny, nx
        hw = 0.5 * item["width"]
        h = item["height"]

        b = i * 4
        verts[b + 0] = (ox - tx * hw, oy - ty * hw, cz)
        verts[b + 1] = (ox + tx * hw, oy + ty * hw, cz)
        verts[b + 2] = (ox + tx * hw, oy + ty * hw, cz + h)
        verts[b + 3] = (ox - tx * hw, oy - ty * hw, cz + h)
        norms[b : b + 4] = (nx, ny, 0.0)
        # cdae.py flips V on write (tvert_v = 1 - uv_v) for top-down DDS atlases.
        vb, vt = 1.0 - v1, 1.0 - v0
        uvs[b + 0] = (u0, vb)
        uvs[b + 1] = (u1, vb)
        uvs[b + 2] = (u1, vt)
        uvs[b + 3] = (u0, vt)

        t = i * 2
        tris[t + 0] = (b + 0, b + 1, b + 2)
        tris[t + 1] = (b + 0, b + 2, b + 3)

        sign_meta.append({
            "name": item["name"],
            "category": item["category"],
            "script": atlas["scripts"][key],
            "uv_rect": (u0, v0, u1, v1),
            "center": item["center"],
        })

    mesh = (verts, norms, uvs, {mat_name: tris}, [mat_name], colors)
    return {
        "mesh": mesh,
        "material": mat_name,
        "atlas_b_dds": atlas["atlas_b_dds"],
        "atlas_e_dds": atlas["atlas_e_dds"],
        "atlas_size": (atlas["width"], atlas["height"]),
        "signs": sign_meta,
    }


def build_tile_place_global_brands(
    pois: list[dict],
    buildings_list: list[dict] | None = None,
    roads_or_cdata=None,
) -> tuple | None:
    """Build batched `bne_global_brands` fascia mesh for Overture/OSM POIs that match Tier-1 global brands."""
    if not pois or not buildings_list:
        return None
    cdata = None
    if roads_or_cdata is not None:
        cdata = (
            roads_or_cdata
            if (isinstance(roads_or_cdata, tuple) and len(roads_or_cdata) == 2 and isinstance(roads_or_cdata[0], tuple))
            else furniture.prepare_carriageway_clearance(roads_or_cdata)
        )
    bld_rings = []
    bld_centers = []
    for b in buildings_list:
        ring = np.asarray(b.get("ring_xy"), dtype=np.float64)
        if ring.ndim == 2 and len(ring) >= 3:
            bld_rings.append((ring, float(b.get("z", 0.0)), float(b.get("height", 6.0))))
            bld_centers.append((float(ring[:, 0].mean()), float(ring[:, 1].mean())))
    if not bld_centers:
        return None
    bld_centers_arr = np.asarray(bld_centers, dtype=np.float64)

    sign_quads: list[dict] = []
    used_blds: set[int] = set()
    for p in pois:
        pxy = p.get("xy")
        if pxy is None:
            continue
        cat = str(p.get("category") or p.get("taxonomy") or p.get("basic_category") or p.get("shop") or p.get("amenity") or "").strip().lower()
        sp, _lbl, uv_rect = global_brands.match_global_brand(
            brand_wikidata=p.get("brand:wikidata") or p.get("brand_wikidata"),
            brand_name=p.get("brand") or p.get("brand_name"),
            name=p.get("name"),
            category=cat,
            lat=p.get("lat"),
            lon=p.get("lon"),
        )
        if sp is None or uv_rect is None:
            continue
        px, py = float(pxy[0]), float(pxy[1])
        d2 = (bld_centers_arr[:, 0] - px) ** 2 + (bld_centers_arr[:, 1] - py) ** 2
        bi = int(np.argmin(d2))
        if float(d2[bi]) > 28.0 * 28.0 or bi in used_blds:
            continue
        ring, gz, bh = bld_rings[bi]
        if bh < 3.6:
            continue
        wall = _find_street_facing_wall(ring, cdata)
        if wall is None:
            continue
        (cx, cy), (tx, ty), (nx, ny), wall_len = wall
        cz = gz + min(2.9, max(2.2, bh - 1.1))
        used_blds.add(bi)
        sign_quads.append({
            "center": (cx, cy, cz),
            "tangent": (tx, ty),
            "normal": (nx, ny),
            "width": min(3.4, max(2.0, wall_len * 0.55)),
            "height": 0.78,
            "uv_rect": uv_rect,
        })
    if not sign_quads:
        return None
    return global_brands.build_brand_fascia_mesh(sign_quads)
