"""Pillow-based German sign/fascia typography rendering & BC7/BC1 DDS atlases.

Generates dynamic texture atlases for street name signs (`de_st_<hash>.dds`),
illuminated & matte commercial shopfront fascias (`de_sh_<hash>_b.dds` + `_e.dds`,
`de_shm_<hash>_b.dds`), and portrait 1:3 fuel price totems (`de_fp_<hash>_b.dds` + `_e.dds`),
using bundled DIN / DejaVu fonts, compiled SVG vector emblems (`brand_logos.json`),
and direct BC7 / BC1 DDS encoding (`bc7.write_dds` / `imagery.write_dds`).
"""

import functools
import hashlib
import json
import logging
import os
import re
from typing import Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import bc7
import imagery


log = logging.getLogger("earthd.de_enhancer")


_HERE = os.path.dirname(os.path.abspath(__file__))
_SERVER_DIR = os.path.dirname(_HERE)
_REPO_ROOT = os.path.dirname(_SERVER_DIR)
_BRAND_LOGOS_JSON = os.path.join(_SERVER_DIR, "data", "brand_logos.json")

FONT_CANDIDATES_BOLD = (
    os.path.join(_REPO_ROOT, "tools", "fonts", "D-DIN-Bold.otf"),
    os.path.join(_SERVER_DIR, "data", "fonts", "D-DIN.ttf"),
    os.path.join(_REPO_ROOT, "tools", "fonts", "DejaVuSans-Bold.ttf"),
)
FONT_CANDIDATES_CONDENSED = (
    os.path.join(_SERVER_DIR, "data", "fonts", "D-DINCondensed.ttf"),
    os.path.join(_REPO_ROOT, "tools", "fonts", "town", "D-DINCondensed.ttf"),
    os.path.join(_REPO_ROOT, "tools", "fonts", "DejaVuSans-Bold.ttf"),
)

SLOT_W = 512
SLOT_H = 64
ATLAS_W = 1024
MAX_SLOTS_16 = 16
MAX_SLOTS_32 = 32
INNER_PAD = 4  # DXT1 uses 4x4 texel blocks; keeping 4px border inset prevents neighbor mip bleed.

SHOP_SLOT_W = 1024
SHOP_SLOT_H = 128
SHOP_INNER_PAD = 8  # 2 BC7 4x4 blocks; UV inset 6px inside 8px border prevents neighbor bleed.

FUEL_SLOT_W = 256
FUEL_SLOT_H = 768
FUEL_INNER_PAD = 8

# Authentic German street name sign color schemes.
STREET_PALETTE_BLUE = {
    "bg": (14, 52, 108),       # RAL 5010 Enzianblau
    "fg": (248, 250, 252),     # Pure reflective white
    "border": (236, 240, 245),
}
STREET_PALETTE_WHITE = {
    "bg": (244, 244, 238),     # Municipal cream-white variant
    "fg": (18, 22, 28),
    "border": (24, 28, 36),
}

_ABBREV_RULES = (
    (re.compile(r"straße\b", re.IGNORECASE), "str."),
    (re.compile(r"strasse\b", re.IGNORECASE), "str."),
    (re.compile(r"\bBürgermeister-", re.IGNORECASE), "Bgm.-"),
    (re.compile(r"\bSankt\s+", re.IGNORECASE), "St. "),
)


@functools.lru_cache(maxsize=1)
def _load_brand_logos() -> dict:
    try:
        with open(_BRAND_LOGOS_JSON, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return {"emblems": {}, "brands": {}}


@functools.lru_cache(maxsize=128)
def _load_font(size: int, condensed: bool = False):
    """Load bundled DIN / DejaVu font with graceful Pillow default fallback."""
    candidates = FONT_CANDIDATES_CONDENSED if condensed else FONT_CANDIDATES_BOLD
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except (OSError, TypeError):
        return ImageFont.load_default()


def _shorten_german_street(name: str, max_px: int, draw: ImageDraw.ImageDraw, min_size: int = 24) -> tuple[str, ImageFont.FreeTypeFont]:
    """Fit German street name inside slot width using DIN Bold -> Condensed -> standard abbreviations."""
    text = " ".join(str(name or "").split())
    if not text:
        return "", _load_font(28, condensed=False)

    candidates = [text]
    short = text
    for pat, repl in _ABBREV_RULES:
        nxt = pat.sub(repl, short)
        if nxt != short:
            short = nxt
            candidates.append(short)

    for cand in candidates:
        for size in (36, 33, 30, 27):
            font = _load_font(size, condensed=False)
            bx = draw.textbbox((0, 0), cand, font=font)
            if (bx[2] - bx[0]) <= max_px:
                return cand, font
        for size in (36, 33, 30, 27, 24, 21):
            font = _load_font(size, condensed=True)
            bx = draw.textbbox((0, 0), cand, font=font)
            if (bx[2] - bx[0]) <= max_px:
                return cand, font

    best = candidates[-1]
    font = _load_font(max(18, min_size - 4), condensed=True)
    return best, font


def _fit_text(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_h: int, sizes=None):
    """Select largest font fitting inside `(max_w, max_h)`."""
    clean = " ".join(str(text or "").split()) or "Shop"
    if sizes is None:
        top = max(18, min(140, int(max_h * 0.78)))
        sizes = tuple(sorted({top, int(top * 0.86), int(top * 0.72), int(top * 0.58), 38, 34, 30, 26, 22, 18}, reverse=True))
    for condensed in (False, True):
        for sz in sizes:
            if sz < 10:
                continue
            f = _load_font(sz, condensed=condensed)
            bx = draw.textbbox((0, 0), clean, font=f)
            if (bx[2] - bx[0]) <= max_w and (bx[3] - bx[1]) <= max_h:
                return clean, f, bx
    min_sz = max(12, min(sizes)) if sizes else 16
    f = _load_font(min_sz, condensed=True)
    return clean, f, draw.textbbox((0, 0), clean, font=f)


@functools.lru_cache(maxsize=256)
def render_street_plate(name: str, variant: str = "blue", w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Render a crisp `w x h` German street name plate (RAL 5010 blue or white municipal style)."""
    pal = STREET_PALETTE_WHITE if variant == "white" else STREET_PALETTE_BLUE
    img = Image.new("RGB", (w, h), pal["bg"])
    draw = ImageDraw.Draw(img)

    pad = INNER_PAD
    draw.rounded_rectangle(
        [pad, pad, w - 1 - pad, h - 1 - pad],
        radius=8,
        fill=pal["bg"],
        outline=pal["border"],
        width=2,
    )
    if variant == "white":
        draw.rounded_rectangle(
            [pad + 3, pad + 3, w - 4 - pad, h - 4 - pad],
            radius=6,
            outline=pal["border"],
            width=1,
        )

    inner_w = w - 2 * (pad + 14)
    fitted, font = _shorten_german_street(name, inner_w, draw)
    bx = draw.textbbox((0, 0), fitted, font=font)
    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    tx = (w - tw) / 2.0 - bx[0]
    ty = (h - th) / 2.0 - bx[1]
    draw.text((tx, ty), fitted, font=font, fill=pal["fg"])
    return img


def _draw_vector_emblem(
    draw: ImageDraw.ImageDraw,
    emblem_key: str,
    x0: float,
    y0: float,
    size: float,
    brand_key: str | None = None,
    emissive_only: bool = False,
) -> bool:
    """Rasterize compiled SVG primitives from `brand_logos.json` inside `[x0, y0, x0+size, y0+size]`."""
    logos = _load_brand_logos()
    emblems = logos.get("emblems", {})
    prims = emblems.get(emblem_key)
    if prims is None and brand_key:
        mapped = logos.get("brands", {}).get(brand_key)
        if mapped:
            prims = emblems.get(mapped)
    if not prims:
        return False

    for prim in prims:
        if emissive_only and not prim.get("emissive", True):
            continue
        kind = prim.get("kind")
        fill = tuple(prim["fill"]) if prim.get("fill") is not None else None
        stroke = tuple(prim["stroke"]) if prim.get("stroke") is not None else None
        sw = max(1, int(round(float(prim.get("sw", 0.0)) * size))) if stroke is not None else 0

        if kind in ("rect", "rounded_rect", "ellipse"):
            bx0, by0, bx1, by1 = prim["box"]
            rect = [x0 + bx0 * size, y0 + by0 * size, x0 + bx1 * size, y0 + by1 * size]
            if kind == "rect":
                draw.rectangle(rect, fill=fill, outline=stroke, width=sw)
            elif kind == "rounded_rect":
                rad = max(1, int(round(float(prim.get("rx", 0.08)) * size)))
                draw.rounded_rectangle(rect, radius=rad, fill=fill, outline=stroke, width=sw)
            else:
                draw.ellipse(rect, fill=fill, outline=stroke, width=sw)
        elif kind == "polygon":
            pts = [(x0 + px * size, y0 + py * size) for px, py in prim["pts"]]
            if len(pts) >= 3:
                draw.polygon(pts, fill=fill, outline=stroke, width=sw)
        elif kind == "polyline":
            pts = [(x0 + px * size, y0 + py * size) for px, py in prim["pts"]]
            if len(pts) >= 2:
                col = stroke or fill or (255, 255, 255)
                draw.line(pts, fill=col, width=max(1, sw))
        elif kind == "text":
            txt = str(prim.get("text", ""))
            if not txt:
                continue
            px, py = prim["pos"]
            fs = max(10, int(round(float(prim.get("size", 0.36)) * size)))
            f = _load_font(fs, condensed=(len(txt) >= 3))
            bx = draw.textbbox((0, 0), txt, font=f)
            tx = x0 + px * size - (bx[2] - bx[0]) / 2.0 - bx[0]
            ty = y0 + py * size - (bx[3] - bx[1]) / 2.0 - bx[1]
            draw.text((tx, ty), txt, font=f, fill=fill or (255, 255, 255))
    return True


def _draw_emblem(draw: ImageDraw.ImageDraw, spec, x0: int, y0: int, size: int, emissive_only: bool = False) -> bool:
    """Draw a vector/raster brand emblem inside `[x0, y0, x0+size, y0+size]`. Returns True if drawn."""
    emb = getattr(spec, "emblem", "none")
    b_key = getattr(spec, "key", None)
    if (not emb or emb == "none") and not b_key:
        return False
    if _draw_vector_emblem(draw, emb, float(x0), float(y0), float(size), brand_key=b_key, emissive_only=emissive_only):
        return True
    if emissive_only or not emb or emb == "none":
        return False

    cx, cy = x0 + size / 2.0, y0 + size / 2.0
    r = size * 0.44
    accent = getattr(spec, "accent_rgb", None) or spec.fg_rgb
    draw.ellipse([cx - r * 0.85, cy - r * 0.85, cx + r * 0.85, cy + r * 0.85], fill=accent)
    return True


def _clamp_border_black(img: Image.Image, pad: int) -> Image.Image:
    if pad <= 0:
        return img
    arr = np.array(img, dtype=np.uint8, copy=True)
    arr[:pad, :, :] = 0
    arr[-pad:, :, :] = 0
    arr[:, :pad, :] = 0
    arr[:, -pad:, :] = 0
    return Image.fromarray(arr, mode="RGB")


@functools.lru_cache(maxsize=512)
def _render_shop_fascia_pair_cached(
    brand_key: str,
    emblem: str,
    bg_rgb: tuple[int, int, int],
    fg_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int] | None,
    accent_rgb: tuple[int, int, int] | None,
    sign_style: str,
    illuminated: bool,
    label: str,
    w: int,
    h: int,
    pad: int,
) -> tuple[Image.Image, Image.Image | None]:
    """Render 2x supersampled commercial fascia `(base_img, emissive_img)` and downsample via LANCZOS."""
    from types import SimpleNamespace

    r, g, b = bg_rgb
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if lum > 222.0:
        scale = 222.0 / lum
        bg_rgb = (int(round(r * scale)), int(round(g * scale)), int(round(b * scale)))

    spec = SimpleNamespace(
        key=brand_key,
        emblem=emblem,
        bg_rgb=bg_rgb,
        fg_rgb=fg_rgb,
        border_rgb=border_rgb,
        accent_rgb=accent_rgb,
    )

    # 2x supersampling for razor-sharp typography & vector curves.
    ss = 2
    sw, sh = w * ss, h * ss
    spad = pad * ss
    base_ss = Image.new("RGB", (sw, sh), spec.bg_rgb)
    draw_b = ImageDraw.Draw(base_ss)

    border_col = spec.border_rgb or spec.fg_rgb
    bevel_col = (
        max(0, int(round(bg_rgb[0] * 0.52))),
        max(0, int(round(bg_rgb[1] * 0.52))),
        max(0, int(round(bg_rgb[2] * 0.52))),
    )
    radius_outer = max(6, int(round(sh * 0.08)))
    radius_inner = max(4, int(round(sh * 0.05)))
    draw_b.rounded_rectangle(
        [spad, spad, sw - 1 - spad, sh - 1 - spad],
        radius=radius_outer,
        fill=spec.bg_rgb,
        outline=bevel_col,
        width=max(2, ss * 2),
    )
    draw_b.rounded_rectangle(
        [spad + ss * 2, spad + ss * 2, sw - 1 - spad - ss * 2, sh - 1 - spad - ss * 2],
        radius=radius_inner,
        outline=border_col,
        width=max(1, ss),
    )

    # Subtle authentic style accents on the housing frame (always unlit on emissive mask).
    if sign_style == "brass_plaque":
        rivet_r = max(3, ss * 2)
        inset = spad + ss * 6
        for rx in (inset, sw - 1 - inset):
            for ry in (inset, sh - 1 - inset):
                draw_b.ellipse([rx - rivet_r, ry - rivet_r, rx + rivet_r, ry + rivet_r], fill=border_col)
    elif sign_style == "awning":
        stripe_h = max(4, sh // 12)
        stripe_w = max(12, sh // 4)
        for sx in range(spad + ss * 4, sw - spad - ss * 4, stripe_w * 2):
            draw_b.rectangle(
                [sx, spad + ss * 3, min(sw - spad - ss * 4, sx + stripe_w), spad + ss * 3 + stripe_h],
                fill=accent_rgb or border_col,
            )

    emb_size = sh - 2 * (spad + ss * 4)
    emb_x0 = spad + ss * 10
    emb_y0 = spad + ss * 4
    has_emb = _draw_emblem(draw_b, spec, emb_x0, emb_y0, emb_size, emissive_only=False)

    h_pad = int(round(sw * 0.038))
    text_left = spad + (ss * 18 + emb_size if has_emb else ss * 16) + h_pad
    text_w = (sw - spad - ss * 14 - h_pad) - text_left
    fitted, font, bx = _fit_text(draw_b, label, max(120, text_w), sh - 2 * (spad + ss * 6))
    tw, th = bx[2] - bx[0], bx[3] - bx[1]
    tx = text_left + max(0.0, (text_w - tw) / 2.0) - bx[0]
    ty = (sh - th) / 2.0 - bx[1]
    draw_b.text((tx, ty), fitted, font=font, fill=spec.fg_rgb)

    base_img = base_ss.resize((w, h), Image.Resampling.LANCZOS)

    em_img: Image.Image | None = None
    if illuminated:
        em_ss = Image.new("RGB", (sw, sh), (0, 0, 0))
        draw_e = ImageDraw.Draw(em_ss)
        # ONLY glowing logo marks and illuminated letters (frame, housing, bevels, borders stay pure black (0,0,0)).
        _draw_emblem(draw_e, spec, emb_x0, emb_y0, emb_size, emissive_only=True)
        draw_e.text((tx, ty), fitted, font=font, fill=spec.fg_rgb)
        em_img = _clamp_border_black(em_ss.resize((w, h), Image.Resampling.LANCZOS), pad)

    return base_img, em_img


def render_shop_fascia_pair(
    spec,
    label: str,
    w: int = SHOP_SLOT_W,
    h: int = SHOP_SLOT_H,
    pad: int | None = None,
) -> tuple[Image.Image, Image.Image | None]:
    """Render 2x supersampled shop fascia `(base_img, emissive_img)` at `w x h` (default `1024x128`)."""
    eff_pad = SHOP_INNER_PAD if pad is None and w >= 1024 else (INNER_PAD if pad is None else int(pad))
    return _render_shop_fascia_pair_cached(
        getattr(spec, "key", ""),
        getattr(spec, "emblem", ""),
        tuple(spec.bg_rgb),
        tuple(spec.fg_rgb),
        tuple(spec.border_rgb) if spec.border_rgb is not None else None,
        tuple(spec.accent_rgb) if spec.accent_rgb is not None else None,
        str(getattr(spec, "sign_style", "fascia")),
        bool(getattr(spec, "illuminated", True)),
        str(label),
        int(w),
        int(h),
        eff_pad,
    )


def render_shop_fascia(spec, label: str, w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Render an illuminated commercial fascia banner into a `w x h` RGB image."""
    base_img, _em = render_shop_fascia_pair(spec, label, w=w, h=h)
    return base_img


def uv_subrect(uv: tuple[float, float, float, float], rx0: float, ry0: float, rx1: float, ry1: float) -> tuple[float, float, float, float]:
    """Slice a top-down `[0..1]` sub-rectangle `(rx0, ry0, rx1, ry1)` out of a slot's Collada UV rect."""
    u0, v_bot, u1, v_top = uv
    du = u1 - u0
    dv = v_top - v_bot
    return (
        u0 + rx0 * du,
        v_top - ry1 * dv,
        u0 + rx1 * du,
        v_top - ry0 * dv,
    )


@functools.lru_cache(maxsize=128)
def render_bus_stop_panel(stop_name: str, w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Render German StVO 224 `H` Haltestelle sign (left 25%) + timetable & stop name (right 75%)."""
    img = Image.new("RGB", (w, h), (236, 238, 232))
    draw = ImageDraw.Draw(img)
    pad = INNER_PAD

    split_x = w // 4
    draw.rectangle([pad, pad, split_x - pad, h - pad], fill=(244, 198, 12))
    cx, cy = split_x // 2, h // 2
    rad = min(split_x // 2 - pad - 2, h // 2 - pad - 2)
    draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(244, 198, 12), outline=(12, 108, 52), width=4)
    font_h = _load_font(max(18, int(rad * 1.45)), condensed=False)
    bx_h = draw.textbbox((0, 0), "H", font=font_h)
    draw.text((cx - (bx_h[2] - bx_h[0]) / 2.0 - bx_h[0], cy - (bx_h[3] - bx_h[1]) / 2.0 - bx_h[1]), "H", font=font_h, fill=(12, 108, 52))

    tx0 = split_x + pad
    tx1 = w - pad
    hdr_h = int((h - 2 * pad) * 0.46)
    draw.rectangle([tx0, pad, tx1, pad + hdr_h], fill=(12, 108, 52))
    label = " ".join(str(stop_name or "Haltestelle").split()) or "Haltestelle"
    fitted, font_lbl, bx_l = _fit_text(draw, label, max(60, tx1 - tx0 - 10), max(12, hdr_h - 4))
    draw.text((tx0 + 6 - bx_l[0], pad + (hdr_h - (bx_l[3] - bx_l[1])) / 2.0 - bx_l[1]), fitted, font=font_lbl, fill=(255, 255, 255))

    tt_y0 = pad + hdr_h + 2
    draw.rectangle([tx0, tt_y0, tx1, h - pad], fill=(248, 248, 244), outline=(140, 148, 142))
    for row_i, y_frac in enumerate((0.25, 0.55, 0.82)):
        ry = int(tt_y0 + (h - pad - tt_y0) * y_frac)
        draw.line([(tx0 + 6, ry), (tx1 - 6, ry)], fill=(120, 130, 126) if row_i % 2 == 0 else (180, 186, 182), width=1)
    return img


@functools.lru_cache(maxsize=4)
def render_furniture_swatch(w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Render 8x 64x64 micro-prop material swatches inside one 512x64 atlas slot."""
    img = Image.new("RGB", (w, h), (46, 52, 58))
    draw = ImageDraw.Draw(img)
    sw = w // 8

    x0 = 0
    draw.rectangle([x0, 0, x0 + sw - 1, h - 1], fill=(178, 182, 176))
    for y_l in range(14, 38, 5):
        draw.line([(x0 + 10, y_l), (x0 + sw - 11, y_l)], fill=(96, 102, 98), width=2)
    draw.rectangle([x0 + 6, h - 12, x0 + sw - 7, h - 1], fill=(116, 120, 118))

    x0 = sw
    draw.rectangle([x0, 0, x0 + sw - 1, h - 1], fill=(245, 200, 12))
    draw.rectangle([x0, 4, x0 + sw - 1, 14], fill=(208, 18, 28))
    for gx in (x0 + 16, x0 + 32, x0 + 48):
        draw.line([(gx, 16), (gx, h - 4)], fill=(184, 148, 8), width=1)
    for gy in (24, 38, 50):
        draw.line([(x0 + 4, gy), (x0 + sw - 5, gy)], fill=(184, 148, 8), width=1)
    draw.rectangle([x0 + 20, 26, x0 + 42, 42], fill=(42, 48, 56))

    x0 = sw * 2
    draw.rectangle([x0, 0, x0 + 20, h - 1], fill=(224, 226, 220))
    draw.rectangle([x0 + 21, 0, x0 + 42, h - 1], fill=(118, 68, 36))
    draw.rectangle([x0 + 43, 0, x0 + sw - 1, h - 1], fill=(34, 106, 52))
    for cx_b in (x0 + 10, x0 + 31, x0 + 53):
        draw.ellipse([cx_b - 5, 16, cx_b + 5, 26], fill=(24, 28, 30))

    x0 = sw * 3
    draw.rectangle([x0, 0, x0 + sw - 1, h - 1], fill=(44, 48, 54))
    draw.rectangle([x0, 10, x0 + sw - 1, 18], fill=(214, 34, 34))
    draw.rectangle([x0, 19, x0 + sw - 1, 27], fill=(240, 240, 236))
    draw.rectangle([x0, 28, x0 + sw - 1, 36], fill=(214, 34, 34))

    x0 = sw * 4
    draw.rectangle([x0, 0, x0 + sw - 1, h - 1], fill=(108, 138, 162))
    draw.line([(x0 + 10, 4), (x0 + 26, h - 5)], fill=(142, 174, 198), width=4)
    for dx in range(x0 + 6, x0 + sw - 4, 10):
        draw.rectangle([dx, h // 2 - 2, dx + 4, h // 2 + 2], fill=(220, 228, 234))

    draw.rectangle([sw * 5, 0, sw * 6 - 1, h - 1], fill=(46, 52, 58))
    draw.rectangle([sw * 6, 0, sw * 7 - 1, h - 1], fill=(134, 88, 52))
    draw.rectangle([sw * 7, 0, sw * 8 - 1, h - 1], fill=(136, 138, 134))
    return img


FUEL_PYLON_PALETTES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], str]] = {
    "aral": ((0, 72, 154), (255, 255, 255), "ARAL"),
    "shell": ((251, 206, 7), (218, 22, 28), "SHELL"),
    "esso": ((12, 54, 128), (255, 255, 255), "ESSO"),
    "jet": ((252, 208, 10), (16, 48, 124), "JET"),
    "totalenergies": ((228, 30, 36), (255, 255, 255), "TOTAL"),
    "avia": ((212, 22, 32), (255, 255, 255), "AVIA"),
    "bft": ((18, 86, 152), (255, 255, 255), "bft"),
    "star": ((228, 28, 36), (255, 255, 255), "STAR"),
    "orlen": ((220, 20, 32), (255, 255, 255), "ORLEN"),
    "hem": ((0, 128, 64), (255, 255, 255), "HEM"),
    "westfalen": ((206, 20, 34), (255, 255, 255), "Westfalen"),
    "q1": ((22, 48, 124), (255, 255, 255), "Q1"),
    "classic": ((18, 62, 134), (255, 255, 255), "CLASSIC"),
    "hoyer": ((214, 24, 34), (255, 255, 255), "HOYER"),
    "oil": ((228, 30, 36), (255, 255, 255), "OIL!"),
    "agip": ((255, 208, 0), (24, 24, 28), "Agip Eni"),
    "omv": ((0, 88, 154), (255, 255, 255), "OMV"),
    "raiffeisen": ((0, 92, 62), (255, 255, 255), "Raiffeisen"),
    "raiffeisen_tank": ((0, 92, 62), (255, 255, 255), "Raiffeisen"),
    "fuel_generic": ((24, 62, 118), (255, 255, 255), "TANKSTELLE"),
}

# 7-segment bitmasks: segments (a=top, b=tr, c=br, d=bot, e=bl, f=tl, g=mid)
_SEG7_MASKS: dict[str, int] = {
    "0": 0b0111111,
    "1": 0b0000110,
    "2": 0b1011011,
    "3": 0b1001111,
    "4": 0b1100110,
    "5": 0b1101101,
    "6": 0b1111101,
    "7": 0b0000111,
    "8": 0b1111111,
    "9": 0b1101111,
    "-": 0b1000000,
    " ": 0b0000000,
}


def _draw_7seg_digit(
    draw: ImageDraw.ImageDraw,
    ch: str,
    x: float,
    y: float,
    dw: float,
    dh: float,
    lit_rgb: tuple[int, int, int],
    off_rgb: tuple[int, int, int] | None = None,
) -> None:
    """Draw one crisp 7-segment LED digit inside `[x, y, x+dw, y+dh]`."""
    mask = _SEG7_MASKS.get(ch, 0)
    t = max(2.5, min(dw * 0.20, dh * 0.12))
    ht = t * 0.5
    gap = max(1.0, t * 0.22)
    ym = y + dh * 0.5
    # Segment polygons (a, b, c, d, e, f, g)
    segs = (
        # a (top)
        [(x + gap, y), (x + dw - gap, y), (x + dw - gap - t, y + t), (x + gap + t, y + t)],
        # b (top-right)
        [(x + dw, y + gap), (x + dw, ym - gap), (x + dw - t, ym - gap - ht), (x + dw - t, y + gap + t)],
        # c (bottom-right)
        [(x + dw, ym + gap), (x + dw, y + dh - gap), (x + dw - t, y + dh - gap - t), (x + dw - t, ym + gap + ht)],
        # d (bottom)
        [(x + gap + t, y + dh - t), (x + dw - gap - t, y + dh - t), (x + dw - gap, y + dh), (x + gap, y + dh)],
        # e (bottom-left)
        [(x, ym + gap), (x + t, ym + gap + ht), (x + t, y + dh - gap - t), (x, y + dh - gap)],
        # f (top-left)
        [(x, y + gap), (x + t, y + gap + t), (x + t, ym - gap - ht), (x, ym - gap)],
        # g (middle)
        [(x + gap, ym), (x + gap + ht, ym - ht), (x + dw - gap - ht, ym - ht), (x + dw - gap, ym), (x + dw - gap - ht, ym + ht), (x + gap + ht, ym + ht)],
    )
    for bit, poly in enumerate(segs):
        active = bool((mask >> bit) & 1)
        if active:
            draw.polygon(poly, fill=lit_rgb)
        elif off_rgb is not None:
            draw.polygon(poly, fill=off_rgb)


def _draw_7seg_price(
    draw: ImageDraw.ImageDraw,
    price_str: str,
    x_right: float,
    y_top: float,
    digit_h: float,
    lit_rgb: tuple[int, int, int],
    off_rgb: tuple[int, int, int] | None = None,
) -> None:
    """Right-align a German fuel price (e.g. `1.759` with superscript `9` tenth-cent) in 7-segment LEDs."""
    s = " ".join(str(price_str or "-.--").split())
    # Detect trailing 3rd decimal digit (German tenth-cent superscript, e.g. 1.75⁹)
    super_idx = -1
    if "." in s or "," in s:
        sep_idx = max(s.rfind("."), s.rfind(","))
        if len(s) - sep_idx - 1 == 3 and s[-1].isdigit():
            super_idx = len(s) - 1

    dw = digit_h * 0.56
    step = dw * 1.24
    dot_w = dw * 0.34
    items: list[tuple[str, float, float, float]] = []
    for idx, ch in enumerate(s):
        if ch in (".", ","):
            items.append((".", dot_w, digit_h, 0.0))
        elif idx == super_idx:
            sdh = digit_h * 0.62
            sdw = sdh * 0.56
            items.append((ch, sdw * 1.18, sdh, 0.0))
        else:
            items.append((ch, step, digit_h, 0.0))

    total_w = sum(w_i for _, w_i, _, _ in items)
    cx = x_right - total_w
    for ch, w_i, dh_i, y_off in items:
        if ch == ".":
            r = max(2.0, digit_h * 0.08)
            dot_x = cx + w_i * 0.45
            dot_y = y_top + digit_h - r * 1.2
            draw.ellipse([dot_x - r, dot_y - r, dot_x + r, dot_y + r], fill=lit_rgb)
        else:
            dw_i = dh_i * 0.56
            _draw_7seg_digit(draw, ch, cx, y_top + y_off, dw_i, dh_i, lit_rgb, off_rgb=off_rgb)
        cx += w_i


@functools.lru_cache(maxsize=128)
def _render_fuel_pylon_pair_cached(
    brand_key: str,
    brand_label: str,
    e10: str,
    e5: str,
    diesel: str,
    lpg: str | None,
    adblue: str | None,
    services: tuple[str, ...],
    w: int,
    h: int,
) -> tuple[Image.Image, Image.Image]:
    """Render 2x supersampled portrait 1:3 fuel price totem (`256x768`) `(base_img, emissive_img)`."""
    bg_hdr, fg_hdr, def_lbl = FUEL_PYLON_PALETTES.get(brand_key, FUEL_PYLON_PALETTES["fuel_generic"])
    ss = 2
    sw, sh = w * ss, h * ss
    spad = FUEL_INNER_PAD * ss

    base_ss = Image.new("RGB", (sw, sh), (26, 30, 36))
    em_ss = Image.new("RGB", (sw, sh), (0, 0, 0))
    db = ImageDraw.Draw(base_ss)
    de = ImageDraw.Draw(em_ss)

    # Outer metal casing (strictly unlit on emissive mask)
    db.rounded_rectangle([spad, spad, sw - 1 - spad, sh - 1 - spad], radius=18, fill=(28, 32, 38), outline=(66, 72, 82), width=4)

    # Top brand header (~28% height)
    hdr_y0 = spad + 4
    hdr_y1 = int(sh * 0.28)
    db.rounded_rectangle([spad + 4, hdr_y0, sw - 1 - spad - 4, hdr_y1], radius=14, fill=bg_hdr)
    emb_sz = int((hdr_y1 - hdr_y0) * 0.54)
    emb_x = (sw - emb_sz) // 2
    emb_y = hdr_y0 + int((hdr_y1 - hdr_y0) * 0.08)
    from types import SimpleNamespace
    b_spec = SimpleNamespace(key=brand_key, emblem="", bg_rgb=bg_hdr, fg_rgb=fg_hdr, accent_rgb=fg_hdr, border_rgb=fg_hdr)
    # Try lookup in brand_logos.json via brand_key
    logos = _load_brand_logos()
    b_spec.emblem = logos.get("brands", {}).get(brand_key, "")
    has_emb = _draw_emblem(db, b_spec, emb_x, emb_y, emb_sz, emissive_only=False)
    _draw_emblem(de, b_spec, emb_x, emb_y, emb_sz, emissive_only=True)

    lbl = " ".join(str(brand_label or def_lbl).split()) or def_lbl
    lbl_top = emb_y + emb_sz + 8 if has_emb else hdr_y0 + 16
    lbl_h = max(24, hdr_y1 - lbl_top - 10)
    fitted, font_hdr, bx_h = _fit_text(db, lbl, sw - 2 * (spad + 16), lbl_h, sizes=(58, 50, 42, 36, 30))
    tx = (sw - (bx_h[2] - bx_h[0])) / 2.0 - bx_h[0]
    ty = lbl_top + (lbl_h - (bx_h[3] - bx_h[1])) / 2.0 - bx_h[1]
    db.text((tx, ty), fitted, font=font_hdr, fill=fg_hdr)
    de.text((tx, ty), fitted, font=font_hdr, fill=fg_hdr)

    # Middle LED price rows
    rows: list[tuple[str, str, tuple[int, int, int]]] = [
        ("Super E10", str(e10), (255, 198, 48)),
        ("Super E5", str(e5), (255, 198, 48)),
        ("Diesel", str(diesel), (236, 242, 248)),
    ]
    if lpg:
        rows.append(("LPG", str(lpg), (110, 224, 150)))
    if adblue:
        rows.append(("AdBlue", str(adblue), (110, 196, 255)))

    rows_top = hdr_y1 + 14
    rows_bot = int(sh * 0.86)
    n_rows = len(rows)
    row_gap = 12
    row_h = (rows_bot - rows_top - row_gap * (n_rows - 1)) // n_rows
    font_name = _load_font(max(24, int(row_h * 0.24)), condensed=True)

    for idx, (fuel_name, price_str, led_col) in enumerate(rows):
        ry0 = rows_top + idx * (row_h + row_gap)
        ry1 = ry0 + row_h
        # Fuel label pill at top-left of row
        db.rounded_rectangle([spad + 10, ry0, sw - 1 - spad - 10, ry1], radius=10, fill=(36, 40, 48), outline=(58, 64, 74), width=2)
        bx_f = db.textbbox((0, 0), fuel_name, font=font_name)
        fn_x = spad + 22 - bx_f[0]
        fn_y = ry0 + 10 - bx_f[1]
        db.text((fn_x, fn_y), fuel_name, font=font_name, fill=(236, 240, 246))
        de.text((fn_x, fn_y), fuel_name, font=font_name, fill=(180, 186, 196))

        # Recessed dark LED window (pure black on emissive mask; only 7-segment LEDs glow)
        led_y0 = ry0 + int(row_h * 0.36)
        led_y1 = ry1 - 12
        db.rounded_rectangle([spad + 20, led_y0, sw - 1 - spad - 20, led_y1], radius=8, fill=(10, 12, 16), outline=(20, 24, 30), width=2)
        digit_h = max(28.0, (led_y1 - led_y0) * 0.72)
        dy_top = led_y0 + (led_y1 - led_y0 - digit_h) * 0.5
        _draw_7seg_price(db, price_str, sw - spad - 34, dy_top, digit_h, led_col, off_rgb=(22, 24, 28))
        _draw_7seg_price(de, price_str, sw - spad - 34, dy_top, digit_h, led_col, off_rgb=None)

    # Bottom service icon badges (24h, Shop, Wash)
    foot_y0 = rows_bot + 16
    foot_y1 = sh - spad - 12
    svc_labels = list(services[:3]) if services else ["24h", "Shop", "Wash"]
    n_svc = max(1, len(svc_labels))
    pill_w = (sw - 2 * (spad + 14) - (n_svc - 1) * 12) // n_svc
    font_svc = _load_font(max(20, int((foot_y1 - foot_y0) * 0.36)), condensed=True)
    for si, svc in enumerate(svc_labels):
        px0 = spad + 14 + si * (pill_w + 12)
        px1 = px0 + pill_w
        db.rounded_rectangle([px0, foot_y0, px1, foot_y1], radius=10, fill=(20, 52, 98), outline=(72, 118, 178), width=2)
        bx_s = db.textbbox((0, 0), svc.upper(), font=font_svc)
        sx = px0 + (pill_w - (bx_s[2] - bx_s[0])) / 2.0 - bx_s[0]
        sy = foot_y0 + ((foot_y1 - foot_y0) - (bx_s[3] - bx_s[1])) / 2.0 - bx_s[1]
        db.text((sx, sy), svc.upper(), font=font_svc, fill=(238, 244, 252))
        de.text((sx, sy), svc.upper(), font=font_svc, fill=(140, 192, 255))

    base_img = base_ss.resize((w, h), Image.Resampling.LANCZOS)
    em_img = _clamp_border_black(em_ss.resize((w, h), Image.Resampling.LANCZOS), FUEL_INNER_PAD)
    return base_img, em_img


def render_fuel_pylon_pair(
    brand_key: str,
    brand_label: str,
    e10: str,
    e5: str,
    diesel: str,
    w: int = FUEL_SLOT_W,
    h: int = FUEL_SLOT_H,
    lpg: str | None = None,
    adblue: str | None = None,
    services: tuple[str, ...] = ("24h", "Shop", "Wash"),
) -> tuple[Image.Image, Image.Image]:
    """Render portrait `256x768` (1:3) fuel price totem `(base_img, emissive_img)` with 7-segment LED digits."""
    return _render_fuel_pylon_pair_cached(
        str(brand_key),
        str(brand_label),
        str(e10),
        str(e5),
        str(diesel),
        str(lpg) if lpg is not None else None,
        str(adblue) if adblue is not None else None,
        tuple(services),
        int(w),
        int(h),
    )


@functools.lru_cache(maxsize=128)
def render_fuel_pylon(
    brand_key: str,
    brand_label: str,
    e10: str,
    e5: str,
    diesel: str,
    w: int = FUEL_SLOT_W,
    h: int = FUEL_SLOT_H,
) -> Image.Image:
    """Render a German fuel-station price totem (`Preistafel`) into a portrait `256x768` RGB image."""
    base_img, _em = render_fuel_pylon_pair(brand_key, brand_label, e10, e5, diesel, w=w, h=h)
    return base_img


def render_canopy_fascia_pair(
    brand_spec,
    label: str = "",
    w: int = SHOP_SLOT_W,
    h: int = SHOP_SLOT_H,
) -> tuple[Image.Image, Image.Image | None]:
    """Render branded fuel-station canopy fascia collar (`de_fc_<hash>`) `(base_img, emissive_img)`."""
    title = label or getattr(brand_spec, "title", "TANKSTELLE")
    return render_shop_fascia_pair(brand_spec, title, w=w, h=h, pad=SHOP_INNER_PAD)


def render_canopy_fascia(brand_spec, label: str = "", w: int = SHOP_SLOT_W, h: int = SHOP_SLOT_H) -> Image.Image:
    base_img, _em = render_canopy_fascia_pair(brand_spec, label=label, w=w, h=h)
    return base_img


@functools.lru_cache(maxsize=128)
def _render_housenumber_grid_cached(numbers: tuple[str, ...], w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Pack up to 4 German royal-blue/white enamel house number plaques (4x1 grid, 128x64 each) into one 512x64 slot."""
    img = Image.new("RGB", (w, h), (16, 48, 96))
    draw = ImageDraw.Draw(img)
    cell_w, cell_h = w // 4, h
    for col, num in enumerate(numbers[:4]):
        cx0, cy0 = col * cell_w, 0
        draw.rectangle([cx0 + 3, cy0 + 4, cx0 + cell_w - 4, cy0 + cell_h - 5], fill=(14, 54, 114), outline=(238, 240, 244), width=3)
        txt = str(num).strip()[:6]
        fitted, font, bx = _fit_text(draw, txt, cell_w - 18, cell_h - 14, sizes=(44, 38, 34, 30, 26, 22, 18))
        tw, th = bx[2] - bx[0], bx[3] - bx[1]
        draw.text((cx0 + (cell_w - tw) / 2.0 - bx[0], cy0 + (cell_h - th) / 2.0 - bx[1]), fitted, font=font, fill=(250, 250, 250))
    return img


@functools.lru_cache(maxsize=4)
def render_parking_swatch(w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    """Render 8x 64x64 parking/driveway swatches (asphalt, white paint, kerb, steel, polycarbonate)."""
    img = Image.new("RGB", (w, h), (48, 50, 54))
    draw = ImageDraw.Draw(img)
    sw = w // 8
    draw.rectangle([0, 0, sw - 1, h - 1], fill=(54, 56, 60))
    draw.rectangle([sw, 0, sw * 2 - 1, h - 1], fill=(236, 238, 240))
    draw.rectangle([sw * 2, 0, sw * 3 - 1, h - 1], fill=(148, 150, 146))
    draw.rectangle([sw * 3, 0, sw * 4 - 1, h - 1], fill=(46, 52, 58))
    draw.rectangle([sw * 4, 0, sw * 5 - 1, h - 1], fill=(118, 150, 174))
    draw.rectangle([sw * 5, 0, sw * 6 - 1, h - 1], fill=(72, 74, 78))
    draw.rectangle([sw * 6, 0, sw * 7 - 1, h - 1], fill=(128, 130, 128))
    draw.rectangle([sw * 7, 0, sw * 8 - 1, h - 1], fill=(214, 170, 42))
    return img


def render_housenumber_grid(numbers: list[str], w: int = SLOT_W, h: int = SLOT_H) -> Image.Image:
    return _render_housenumber_grid_cached(tuple(numbers[:4]), w, h)


def _atlas_dims(count: int, slot_w: int = SLOT_W, slot_h: int = SLOT_H) -> tuple[int, int, int]:
    """Return `(atlas_w, atlas_h, max_slots)` power-of-two dimensions for slot packing."""
    if slot_w == SLOT_W and slot_h == SLOT_H:
        if count <= MAX_SLOTS_16:
            return ATLAS_W, 512, MAX_SLOTS_16
        if count <= MAX_SLOTS_32:
            return ATLAS_W, 1024, MAX_SLOTS_32
        if count <= 64:
            return ATLAS_W, 2048, 64
        return 2048, 2048, 128

    candidates = ((1024, 512), (1024, 1024), (2048, 1024), (2048, 2048))
    best = (2048, 2048, max(1, (2048 // slot_w) * (2048 // slot_h)))
    for aw, ah in candidates:
        cap = (aw // slot_w) * (ah // slot_h)
        if cap >= count and cap > 0:
            return aw, ah, cap
    return best


def _pack_single_page(
    unique_chunk: list[tuple[str, object]],
    render_fn,
    out_dir: str | None,
    vfs_dir: str | None,
    prefix: str,
    page_idx: int,
    skip_render_if_cached: bool,
    slot_w: int,
    slot_h: int,
    pad_px: int,
    uv_inset_px: float,
    use_bc7: bool,
    bc7_fast_mode: bool,
    emissive_pair: bool,
    bg_rgb: tuple[int, int, int],
) -> dict:
    atlas_w, atlas_h, _ = _atlas_dims(len(unique_chunk), slot_w=slot_w, slot_h=slot_h)
    cols = max(1, atlas_w // slot_w)

    ver_tag = "v2" if (use_bc7 or emissive_pair or slot_w != SLOT_W or slot_h != SLOT_H or page_idx > 0) else "v1"
    page_tag = f"|p{page_idx}" if page_idx > 0 else ""
    digest_input = f"{ver_tag}|{prefix}|{atlas_w}x{atlas_h}|{slot_w}x{slot_h}{page_tag}|" + "|".join(
        k for k, _ in unique_chunk
    )
    h = hashlib.blake2b(digest_input.encode("utf-8"), digest_size=5).hexdigest()
    suffix_p = f"_p{page_idx}" if page_idx > 0 else ""
    mat_name = f"bne_de_{prefix}_{h}{suffix_p}"
    if use_bc7 or emissive_pair:
        filename_b = f"de_{prefix}_{h}{suffix_p}_b.dds"
        filename_e = f"de_{prefix}_{h}{suffix_p}_e.dds" if emissive_pair else None
    else:
        filename_b = f"de_{prefix}_{h}{suffix_p}.dds"
        filename_e = None

    disk_b = os.path.join(out_dir, filename_b) if out_dir else None
    vfs_b = f"{vfs_dir}/{filename_b}" if vfs_dir else None
    disk_e = os.path.join(out_dir, filename_e) if (out_dir and filename_e) else None
    vfs_e = f"{vfs_dir}/{filename_e}" if (vfs_dir and filename_e) else None

    uv_map: dict[str, tuple[float, float, float, float]] = {}
    for idx, (key, _payload) in enumerate(unique_chunk):
        col = idx % cols
        row = idx // cols
        px0 = col * slot_w
        py0 = row * slot_h
        u0 = (px0 + uv_inset_px) / float(atlas_w)
        u1 = (px0 + slot_w - uv_inset_px) / float(atlas_w)
        v_top_dae = 1.0 - (py0 + uv_inset_px) / float(atlas_h)
        v_bot_dae = 1.0 - (py0 + slot_h - uv_inset_px) / float(atlas_h)
        uv_map[key] = (u0, v_bot_dae, u1, v_top_dae)

    b_cached = bool(disk_b and os.path.exists(disk_b))
    e_cached = (not emissive_pair) or bool(disk_e and os.path.exists(disk_e))
    if skip_render_if_cached and b_cached and e_cached:
        return {
            "mat_name": mat_name,
            "dds_path": disk_b,
            "vfs_path": vfs_b,
            "emissive_dds_path": disk_e,
            "emissive_vfs_path": vfs_e,
            "uv_map": uv_map,
            "image": None,
            "emissive_image": None,
        }

    atlas_b = Image.new("RGB", (atlas_w, atlas_h), bg_rgb)
    atlas_e = Image.new("RGB", (atlas_w, atlas_h), (0, 0, 0)) if emissive_pair else None

    for idx, (_key, payload) in enumerate(unique_chunk):
        col = idx % cols
        row = idx // cols
        px0 = col * slot_w
        py0 = row * slot_h
        rendered = render_fn(payload)
        if isinstance(rendered, tuple):
            tile_b, tile_e = rendered[0], rendered[1]
        else:
            tile_b, tile_e = rendered, None
        if tile_b.size != (slot_w, slot_h):
            tile_b = tile_b.resize((slot_w, slot_h), Image.Resampling.LANCZOS)
        atlas_b.paste(tile_b, (px0, py0))
        if atlas_e is not None and tile_e is not None:
            if tile_e.size != (slot_w, slot_h):
                tile_e = tile_e.resize((slot_w, slot_h), Image.Resampling.LANCZOS)
            atlas_e.paste(tile_e, (px0, py0))

    if disk_b and not os.path.exists(disk_b):
        os.makedirs(out_dir, exist_ok=True)
        if use_bc7:
            rgba = np.asarray(atlas_b.convert("RGBA"), dtype=np.uint8)
            bc7.write_dds(disk_b, rgba, srgb=True, fast_mode=bc7_fast_mode)
        else:
            imagery.write_dds(disk_b, np.asarray(atlas_b.convert("RGB"), dtype=np.uint8))

    if disk_e and atlas_e is not None and not os.path.exists(disk_e):
        os.makedirs(out_dir, exist_ok=True)
        imagery.write_dds(disk_e, np.asarray(atlas_e, dtype=np.uint8), srgb=True)

    return {
        "mat_name": mat_name,
        "dds_path": disk_b,
        "vfs_path": vfs_b,
        "emissive_dds_path": disk_e,
        "emissive_vfs_path": vfs_e,
        "uv_map": uv_map,
        "image": atlas_b,
        "emissive_image": atlas_e,
    }


def pack_atlas_pages(
    entries: Iterable[tuple[str, object]],
    render_fn,
    out_dir: str | None,
    vfs_dir: str | None,
    prefix: str,
    skip_render_if_cached: bool = False,
    slot_w: int = SLOT_W,
    slot_h: int = SLOT_H,
    pad_px: int = INNER_PAD,
    uv_inset_px: float | None = None,
    use_bc7: bool = False,
    bc7_fast_mode: bool = True,
    emissive_pair: bool = False,
    bg_rgb: tuple[int, int, int] = (24, 30, 40),
) -> list[dict]:
    """Pack all unique items across one or more power-of-two DDS atlas pages with ZERO truncation."""
    unique: list[tuple[str, object]] = []
    seen: set[str] = set()
    for key, payload in entries:
        if key in seen:
            continue
        seen.add(key)
        unique.append((key, payload))

    if not unique:
        return []

    unique.sort(key=lambda kv: kv[0])
    max_per_page = max(1, (2048 // slot_w) * (2048 // slot_h))
    inset = float(uv_inset_px if uv_inset_px is not None else max(3.0, pad_px - 2.0))

    pages: list[dict] = []
    for p_idx, start in enumerate(range(0, len(unique), max_per_page)):
        chunk = unique[start : start + max_per_page]
        pages.append(
            _pack_single_page(
                chunk,
                render_fn,
                out_dir,
                vfs_dir,
                prefix,
                p_idx,
                skip_render_if_cached,
                slot_w,
                slot_h,
                pad_px,
                inset,
                use_bc7,
                bc7_fast_mode,
                emissive_pair,
                bg_rgb,
            )
        )
    return pages


def pack_atlas(
    entries: Iterable[tuple[str, object]],
    render_fn,
    out_dir: str | None,
    vfs_dir: str | None,
    prefix: str,
    skip_render_if_cached: bool = False,
    max_slots: int = 128,
    slot_w: int = SLOT_W,
    slot_h: int = SLOT_H,
    pad_px: int = INNER_PAD,
) -> tuple[str | None, str | None, str | None, dict[str, tuple[float, float, float, float]], Image.Image | None]:
    """Pack unique items into one DDS atlas and compute Collada UV rects (legacy single-page API)."""
    unique: list[tuple[str, object]] = []
    seen: set[str] = set()
    for key, payload in entries:
        if key in seen:
            continue
        seen.add(key)
        unique.append((key, payload))

    if not unique:
        return None, None, None, {}, None

    unique.sort(key=lambda kv: kv[0])
    max_cap = max(1, (2048 // slot_w) * (2048 // slot_h))
    cap = max(1, min(max_cap, int(max_slots)))
    if len(unique) > cap:
        log.warning(
            "de_street_enhancer pack_atlas(%s): %d unique entries exceed %d slot budget; truncating %d entries",
            prefix, len(unique), cap, len(unique) - cap,
        )
        unique = unique[:cap]

    inset = float(max(3.0, pad_px - 2.0))
    page = _pack_single_page(
        unique,
        render_fn,
        out_dir,
        vfs_dir,
        prefix,
        0,
        skip_render_if_cached,
        slot_w,
        slot_h,
        pad_px,
        inset,
        use_bc7=False,
        bc7_fast_mode=True,
        emissive_pair=False,
        bg_rgb=(24, 30, 40),
    )
    return page["mat_name"], page["dds_path"], page["vfs_path"], page["uv_map"], page["image"]
