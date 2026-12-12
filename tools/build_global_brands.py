#!/usr/bin/env python3
"""Offline/build-time global & regional brand logo atlas generator (2048x2048 BC7 DDS).

Renders crisp vector emblems + wordmarks + backlit lightbox borders for all 310+
Global, DACH/EU, Levant/MENA, Balkan/Eastern Europe, North America, and East Asia
brands into:
  - mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/global_brands_b.dds (BC7 sRGB)
  - mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/global_brands_e.dds (BC7 sRGB emissive mask)
  - server/data/global_brands_atlas.json (deterministic slot & UV manifest)

Usage:
    .venv/bin/python tools/build_global_brands.py
"""

from __future__ import annotations

import functools
import json
import math
import os
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import bc7  # noqa: E402
import global_brands  # noqa: E402

OUT_DIR = ROOT / "mod" / "beamng_earth" / "levels" / "beamng_earth" / "art" / "shapes" / "beamngEarth"
OUT_ALBEDO = OUT_DIR / "global_brands_b.dds"
OUT_EMISSIVE = OUT_DIR / "global_brands_e.dds"
OUT_MANIFEST = SERVER_DIR / "data" / "global_brands_atlas.json"

FONT_CANDIDATES = (
    str(ROOT / "tools" / "fonts" / "D-DIN-Bold.otf"),
    str(ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    "/usr/share/fonts/open-sans/OpenSans-ExtraBold.ttf",
    "/usr/share/fonts/open-sans/OpenSans-Bold.ttf",
)


@functools.lru_cache(maxsize=64)
def _get_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_emblem(draw: ImageDraw.ImageDraw, emblem: str, cx: float, cy: float, r: float, color: tuple[int, int, int], bg: tuple[int, int, int]):
    """Render a crisp geometric vector emblem centered at `(cx, cy)` with radius `r`."""
    e = (emblem or "square").lower()
    if e in ("none", ""):
        return
    if "cross" in e or "apotheke" in e or "pharmacy" in e:
        t = max(2.0, r * 0.34)
        draw.rectangle([cx - t, cy - r, cx + t, cy + r], fill=color)
        draw.rectangle([cx - r, cy - t, cx + r, cy + t], fill=color)
    elif "droplet" in e or "fuel" in e or "shell" in e or "aral" in e:
        pts = [
            (cx, cy - r),
            (cx + r * 0.72, cy + r * 0.22),
            (cx + r * 0.42, cy + r * 0.85),
            (cx, cy + r),
            (cx - r * 0.42, cy + r * 0.85),
            (cx - r * 0.72, cy + r * 0.22),
        ]
        draw.polygon(pts, fill=color)
    elif "pillars" in e or "bank" in e:
        draw.polygon([(cx, cy - r), (cx + r, cy - r * 0.32), (cx - r, cy - r * 0.32)], fill=color)
        draw.rectangle([cx - r, cy + r * 0.65, cx + r, cy + r], fill=color)
        for dx in (-0.62, 0.0, 0.62):
            px = cx + dx * r
            pw = max(1.5, r * 0.16)
            draw.rectangle([px - pw, cy - r * 0.22, px + pw, cy + r * 0.60], fill=color)
    elif "wave" in e or "telecom" in e:
        draw.ellipse([cx - r * 0.26, cy + r * 0.35, cx + r * 0.26, cy + r * 0.87], fill=color)
        for mult in (0.58, 0.96):
            rr = r * mult
            draw.arc([cx - rr, cy + r * 0.60 - rr, cx + rr, cy + r * 0.60 + rr], start=215, end=325, fill=color, width=max(2, int(r * 0.16)))
    elif "star" in e or "sunburst" in e:
        pts = []
        n_pts = 8 if "sunburst" in e else 5
        for k in range(n_pts * 2):
            ang = -math.pi * 0.5 + k * math.pi / n_pts
            rad = r if k % 2 == 0 else r * 0.45
            pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
        draw.polygon(pts, fill=color)
    elif "diamond" in e or "aral" in e:
        draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=color)
    elif "chevron" in e:
        w = max(2, int(r * 0.30))
        draw.line([(cx - r * 0.85, cy - r * 0.25), (cx, cy + r * 0.45), (cx + r * 0.85, cy - r * 0.25)], fill=color, width=w)
        draw.line([(cx - r * 0.85, cy - r * 0.78), (cx, cy - r * 0.08), (cx + r * 0.85, cy - r * 0.78)], fill=color, width=w)
    elif "bullseye" in e:
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
        draw.ellipse([cx - r * 0.62, cy - r * 0.62, cx + r * 0.62, cy + r * 0.62], fill=bg)
        draw.ellipse([cx - r * 0.30, cy - r * 0.30, cx + r * 0.30, cy + r * 0.30], fill=color)
    elif "circle" in e or "oval" in e:
        ry = r * 0.72 if "oval" in e else r
        draw.ellipse([cx - r, cy - ry, cx + r, cy + ry], fill=color)
        draw.ellipse([cx - r * 0.45, cy - ry * 0.45, cx + r * 0.45, cy + ry * 0.45], fill=bg)
    elif "triangle" in e:
        draw.polygon([(cx, cy - r), (cx + r, cy + r * 0.82), (cx - r, cy + r * 0.82)], fill=color)
    elif "cart" in e:
        draw.polygon([(cx - r * 0.85, cy - r * 0.50), (cx + r * 0.90, cy - r * 0.50), (cx + r * 0.62, cy + r * 0.32), (cx - r * 0.55, cy + r * 0.32)], fill=color)
        draw.ellipse([cx - r * 0.52, cy + r * 0.46, cx - r * 0.14, cy + r * 0.84], fill=color)
        draw.ellipse([cx + r * 0.22, cy + r * 0.46, cx + r * 0.60, cy + r * 0.84], fill=color)
    elif "coffee" in e:
        draw.rounded_rectangle([cx - r * 0.68, cy - r * 0.42, cx + r * 0.52, cy + r * 0.76], radius=max(2, int(r * 0.22)), fill=color)
        draw.arc([cx + r * 0.25, cy - r * 0.22, cx + r * 0.92, cy + r * 0.48], start=270, end=90, fill=color, width=max(2, int(r * 0.16)))
    elif "leaf" in e:
        draw.ellipse([cx - r * 0.72, cy - r * 0.92, cx + r * 0.72, cy + r * 0.72], fill=color)
        draw.line([(cx, cy + r * 0.92), (cx, cy - r * 0.45)], fill=bg, width=max(2, int(r * 0.14)))
    elif "stripe" in e or "stripes" in e:
        for k, dy in enumerate((-0.55, 0.0, 0.55)):
            h = max(2.0, r * 0.22)
            draw.rectangle([cx - r * 0.90, cy + dy * r - h * 0.5, cx + r * 0.90, cy + dy * r + h * 0.5], fill=color)
    elif "shield" in e:
        pts = [(cx - r * 0.8, cy - r * 0.85), (cx + r * 0.8, cy - r * 0.85), (cx + r * 0.8, cy + r * 0.05), (cx, cy + r), (cx - r * 0.8, cy + r * 0.05)]
        draw.polygon(pts, fill=color)
    else:
        draw.rounded_rectangle([cx - r * 0.78, cy - r * 0.78, cx + r * 0.78, cy + r * 0.78], radius=max(2, int(r * 0.22)), fill=color)


def _fit_wordmark(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_h: int) -> tuple[ImageFont.FreeTypeFont, tuple[int, int, int, int]]:
    for size in (24, 21, 19, 17, 15, 13, 11, 10):
        font = _get_font(size)
        bx = draw.textbbox((0, 0), text, font=font)
        tw, th = bx[2] - bx[0], bx[3] - bx[1]
        if tw <= max_w and th <= max_h:
            return font, bx
    font = _get_font(9)
    return font, draw.textbbox((0, 0), text, font=font)


def render_global_brand_atlases() -> tuple[Image.Image, Image.Image, dict]:
    """Render 2048x2048 albedo & emissive PIL images + slot manifest for all global brands."""
    size = global_brands.ATLAS_SIZE
    cols = global_brands.ATLAS_COLS
    sw = global_brands.SLOT_W
    sh = global_brands.SLOT_H
    pad = global_brands.SLOT_INSET_PX

    albedo = Image.new("RGBA", (size, size), (24, 26, 30, 255))
    emissive = Image.new("RGBA", (size, size), (0, 0, 0, 255))
    da = ImageDraw.Draw(albedo)
    de = ImageDraw.Draw(emissive)

    manifest_slots = {}
    for spec in global_brands.GLOBAL_BRANDS:
        slot = spec.atlas_slot
        col = slot % cols
        row = slot // cols
        x0 = col * sw
        y0 = row * sh
        x1 = x0 + sw
        y1 = y0 + sh

        bg = spec.bg_rgb
        fg = spec.fg_rgb
        accent = spec.accent_rgb or fg
        border = spec.border_rgb or (max(0, bg[0] - 32), max(0, bg[1] - 32), max(0, bg[2] - 32))

        # Outer dark housing frame (non-emissive bezel)
        da.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(20, 22, 26, 255))
        # Inner backlit lightbox panel
        ix0, iy0 = x0 + pad, y0 + pad
        ix1, iy1 = x1 - pad - 1, y1 - pad - 1
        da.rounded_rectangle([ix0, iy0, ix1, iy1], radius=5, fill=bg + (255,), outline=border + (255,), width=2)

        # Emissive backlight glow for illuminated signs (matte local plaques stay dark at night)
        if spec.illuminated:
            em_bg = tuple(min(255, int(c * 0.42)) for c in bg)
            de.rounded_rectangle([ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2], radius=4, fill=em_bg + (255,))

        # Accent bar along bottom of lightbox
        bar_y0 = iy1 - 6
        da.rectangle([ix0 + 4, bar_y0, ix1 - 4, iy1 - 2], fill=accent + (255,))
        if spec.illuminated:
            de.rectangle([ix0 + 4, bar_y0, ix1 - 4, iy1 - 2], fill=accent + (255,))

        # Vector emblem on left side of slot
        has_emb = spec.emblem not in ("", "none")
        text_x0 = ix0 + 8
        if has_emb:
            emb_cx = ix0 + 22
            emb_cy = (iy0 + bar_y0) * 0.5
            emb_r = 14.0
            _draw_emblem(da, spec.emblem, emb_cx, emb_cy, emb_r, accent, bg)
            if spec.illuminated:
                em_emb = tuple(min(255, int(c * 0.92)) for c in accent)
                _draw_emblem(de, spec.emblem, emb_cx, emb_cy, emb_r, em_emb, tuple(int(c * 0.42) for c in bg))
            text_x0 = ix0 + 41

        # Crisp centered wordmark
        avail_w = max(24, (ix1 - 6) - text_x0)
        avail_h = max(18, (bar_y0 - 4) - (iy0 + 4))
        title = spec.title.strip() or spec.key.upper()
        font, bx = _fit_wordmark(da, title, avail_w, avail_h)
        tw, th = bx[2] - bx[0], bx[3] - bx[1]
        tx = text_x0 + max(0.0, (avail_w - tw) * 0.5) - bx[0]
        ty = (iy0 + 4) + max(0.0, (avail_h - th) * 0.5) - bx[1]

        da.text((tx, ty), title, font=font, fill=fg + (255,))
        if spec.illuminated:
            em_fg = tuple(min(255, int(c * 0.95) + 12) for c in fg)
            de.text((tx, ty), title, font=font, fill=em_fg + (255,))

        manifest_slots[spec.key] = {
            "slot": slot,
            "region": spec.region,
            "uv_rect": [round(v, 6) for v in spec.uv_rect],
            "illuminated": bool(spec.illuminated),
        }

    manifest = {
        "version": 1,
        "atlas_size": size,
        "cols": cols,
        "rows": global_brands.ATLAS_ROWS,
        "slot_w": sw,
        "slot_h": sh,
        "total_brands": len(global_brands.GLOBAL_BRANDS),
        "total_chains": len(global_brands.GLOBAL_CHAINS),
        "slots": manifest_slots,
    }
    return albedo, emissive, manifest


def build_and_save(out_dir: Path = OUT_DIR, manifest_path: Path = OUT_MANIFEST) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    albedo, emissive, manifest = render_global_brand_atlases()

    albedo_arr = np.asarray(albedo, dtype=np.uint8)
    emissive_arr = np.asarray(emissive, dtype=np.uint8)

    b_path = out_dir / "global_brands_b.dds"
    e_path = out_dir / "global_brands_e.dds"
    b_bytes = bc7.write_dds(str(b_path), albedo_arr, srgb=True, fast_mode=False)
    e_bytes = bc7.write_dds(str(e_path), emissive_arr, srgb=True, fast_mode=False)

    manifest_path = Path(manifest_path)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return {
        "albedo_path": str(b_path),
        "emissive_path": str(e_path),
        "albedo_bytes": b_bytes,
        "emissive_bytes": e_bytes,
        "manifest_path": str(manifest_path),
        "total_brands": manifest["total_brands"],
        "total_chains": manifest["total_chains"],
    }


def main():
    res = build_and_save()
    print(
        f"Built global brand atlas: {res['total_chains']} chains ({res['total_brands']} total entries) | "
        f"albedo={res['albedo_bytes']}B | emissive={res['emissive_bytes']}B"
    )


if __name__ == "__main__":
    main()
