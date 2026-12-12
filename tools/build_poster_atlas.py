#!/usr/bin/env python3
"""Offline/build-time 2K BC7 + emissive commercial poster atlas generator.

Generates 16 high-taste fictional/stylized commercial posters in a 4x4 grid
(512x512 px per poster) covering automotive, coffee/bakery, travel/airlines,
telecom, music/culture, and sports with regional variants:
  - mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/bne_posters_b.dds
  - mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/bne_posters_e.dds

Usage:
    .venv/bin/python tools/build_poster_atlas.py
"""

from __future__ import annotations

import functools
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

OUT_DIR = ROOT / "mod" / "beamng_earth" / "levels" / "beamng_earth" / "art" / "shapes" / "beamngEarth"
ATLAS_SIZE = 2048
GRID = 4
CELL = ATLAS_SIZE // GRID  # 512

POSTERS = (
    # (slot, category, region, title, subtitle, top_rgb, bot_rgb, accent_rgb, motif)
    (0,  "automotive", "global",        "SOLARIS GT",       "ELECTRIC PERFORMANCE",     (12, 24, 48),   (28, 62, 112),  (255, 194, 42),  "car"),
    (1,  "automotive", "temperate_eu",  "KRONOS EV",        "ZERO EMISSION DRIVE",      (18, 22, 30),   (44, 52, 68),   (64, 212, 244),  "car"),
    (2,  "automotive", "north_america", "VELOCE TURBO",     "BUILT FOR THE OPEN ROAD",  (76, 16, 22),   (24, 14, 20),   (255, 92, 54),   "car"),
    (3,  "coffee",     "global",        "ROAST & CO.",      "SINGLE ORIGIN ESPRESSO",   (52, 32, 22),   (96, 62, 40),   (242, 196, 122), "coffee"),
    (4,  "coffee",     "temperate_eu",  "LEVAIN ARTISAN",   "FRESH SOURDOUGH DAILY",    (118, 68, 32),  (68, 38, 18),   (252, 220, 142), "coffee"),
    (5,  "coffee",     "levant_mena",   "QAHWA AL-SHAM",    "CARDAMOM ROASTERY",        (34, 48, 36),   (84, 56, 30),   (244, 198, 92),  "coffee"),
    (6,  "travel",     "global",        "AERO MERIDIAN",    "DIRECT TO 90 CITIES",      (14, 56, 116),  (32, 124, 182), (255, 216, 72),  "plane"),
    (7,  "travel",     "balkan_med",    "ADRIATIC LINES",   "SUMMER COASTAL ESCAPES",   (12, 82, 134),  (28, 152, 168), (255, 188, 64),  "plane"),
    (8,  "travel",     "levant_mena",   "LEVANT WINGS",     "AMMAN · BEIRUT · CAIRO",   (24, 42, 84),   (142, 92, 48),  (255, 222, 126), "plane"),
    (9,  "telecom",    "global",        "NOVA 5G",          "GIGABIT EVERYWHERE",       (28, 18, 72),   (86, 28, 136),  (48, 232, 204),  "signal"),
    (10, "telecom",    "balkan_med",    "LINKWAVE FIBER",   "ULTRA FAST HOME NET",      (12, 46, 86),   (22, 108, 152), (168, 244, 58),  "signal"),
    (11, "telecom",    "east_asia",     "HYPERNET 6G",      "NEXT-GEN CONNECTIVITY",    (18, 24, 56),   (168, 32, 92),  (82, 228, 255),  "signal"),
    (12, "culture",    "temperate_eu",  "SYMPHONY HALL",    "AUTUMN CONCERT SEASON",    (32, 22, 42),   (94, 34, 56),   (246, 206, 114), "music"),
    (13, "culture",    "global",        "NOCTURNE FEST",    "LIVE MUSIC · OPEN AIR",    (16, 20, 38),   (132, 34, 82),  (255, 112, 172), "music"),
    (14, "sports",     "global",        "APEX RUNNING",     "LIGHTER · FASTER · PRO",   (18, 28, 36),   (34, 88, 72),   (188, 252, 48),  "sport"),
    (15, "sports",     "east_asia",     "ALPINE TRAIL",     "OUTDOOR TECHNICAL GEAR",   (20, 48, 68),   (48, 102, 82),  (255, 162, 44),  "sport"),
)

FONT_CANDIDATES = (
    "/usr/share/fonts/open-sans/OpenSans-ExtraBold.ttf",
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    str(ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
)


@functools.lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _fill_vertical_gradient(arr: np.ndarray, x0: int, y0: int, w: int, h: int, c_top: tuple[int, int, int], c_bot: tuple[int, int, int]):
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top = np.array(c_top, dtype=np.float32)[None, None, :]
    bot = np.array(c_bot, dtype=np.float32)[None, None, :]
    grad = np.clip(np.rint(top * (1.0 - t) + bot * t), 0, 255).astype(np.uint8)
    arr[y0 : y0 + h, x0 : x0 + w, :3] = grad
    arr[y0 : y0 + h, x0 : x0 + w, 3] = 255


def _draw_motif(draw: ImageDraw.ImageDraw, motif: str, cx: float, cy: float, r: float, accent: tuple[int, int, int]):
    white = (248, 250, 252, 255)
    acc = accent + (255,)
    if motif == "car":
        # Stylized sleek coupe silhouette + glowing headlight streaks
        body = [
            (cx - r * 1.15, cy + r * 0.28),
            (cx - r * 0.92, cy - r * 0.08),
            (cx - r * 0.35, cy - r * 0.42),
            (cx + r * 0.38, cy - r * 0.42),
            (cx + r * 0.88, cy - r * 0.04),
            (cx + r * 1.18, cy + r * 0.14),
            (cx + r * 1.12, cy + r * 0.35),
            (cx - r * 1.15, cy + r * 0.35),
        ]
        draw.polygon(body, fill=acc)
        draw.polygon([(cx - r * 0.30, cy - r * 0.32), (cx + r * 0.32, cy - r * 0.32), (cx + r * 0.62, cy - r * 0.06), (cx - r * 0.62, cy - r * 0.06)], fill=white)
        for wx in (-0.64, 0.64):
            draw.ellipse([cx + wx * r - 24, cy + r * 0.16, cx + wx * r + 24, cy + r * 0.16 + 48], fill=(20, 22, 28, 255), outline=white, width=4)
        draw.line([(cx - r * 1.2, cy + r * 0.65), (cx + r * 1.2, cy + r * 0.65)], fill=white, width=4)
    elif motif == "coffee":
        draw.rounded_rectangle([cx - r * 0.65, cy - r * 0.25, cx + r * 0.55, cy + r * 0.72], radius=22, fill=acc)
        draw.arc([cx + r * 0.32, cy - r * 0.10, cx + r * 0.95, cy + r * 0.48], start=270, end=90, fill=acc, width=10)
        draw.rounded_rectangle([cx - r * 0.85, cy + r * 0.72, cx + r * 0.75, cy + r * 0.86], radius=6, fill=white)
        for dx in (-0.28, 0.0, 0.28):
            draw.arc([cx + dx * r - 12, cy - r * 0.88, cx + dx * r + 12, cy - r * 0.34], start=110, end=290, fill=white, width=5)
    elif motif == "plane":
        draw.ellipse([cx - r * 0.82, cy - r * 0.82, cx + r * 0.82, cy + r * 0.82], outline=white, width=4)
        draw.polygon([
            (cx - r * 0.95, cy + r * 0.22),
            (cx + r * 0.95, cy - r * 0.38),
            (cx + r * 0.15, cy + r * 0.18),
            (cx + r * 0.42, cy + r * 0.62),
            (cx - r * 0.12, cy + r * 0.24),
        ], fill=acc)
    elif motif == "signal":
        draw.ellipse([cx - 18, cy + r * 0.35 - 18, cx + 18, cy + r * 0.35 + 18], fill=acc)
        for mult in (0.45, 0.75, 1.05):
            rr = r * mult
            draw.arc([cx - rr, cy + r * 0.35 - rr, cx + rr, cy + r * 0.35 + rr], start=210, end=330, fill=acc if mult != 0.75 else white, width=9)
    elif motif == "music":
        for i, h_frac in enumerate((0.35, 0.72, 0.95, 0.60, 0.88, 0.48, 0.76)):
            bx = cx + (i - 3) * (r * 0.30)
            bh = r * h_frac
            draw.rounded_rectangle([bx - 10, cy - bh * 0.5, bx + 10, cy + bh * 0.5], radius=6, fill=acc if i % 2 == 0 else white)
    else:  # sport / mountain
        draw.polygon([(cx - r * 1.0, cy + r * 0.65), (cx - r * 0.25, cy - r * 0.68), (cx + r * 0.45, cy + r * 0.65)], fill=acc)
        draw.polygon([(cx - r * 0.15, cy + r * 0.65), (cx + r * 0.42, cy - r * 0.35), (cx + r * 1.05, cy + r * 0.65)], fill=white)


def render_poster_atlases() -> tuple[Image.Image, Image.Image]:
    albedo_arr = np.zeros((ATLAS_SIZE, ATLAS_SIZE, 4), dtype=np.uint8)
    albedo_arr[:, :, :3] = 20
    albedo_arr[:, :, 3] = 255

    for slot, _cat, _reg, _title, _sub, c_top, c_bot, _acc, _motif in POSTERS:
        col, row = slot % GRID, slot // GRID
        x0, y0 = col * CELL + 8, row * CELL + 8
        _fill_vertical_gradient(albedo_arr, x0, y0, CELL - 16, CELL - 16, c_top, c_bot)

    albedo = Image.fromarray(albedo_arr, mode="RGBA")
    emissive = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 255))
    da = ImageDraw.Draw(albedo)
    de = ImageDraw.Draw(emissive)

    f_title = _font(44)
    f_sub = _font(22)
    f_tag = _font(16)

    for slot, cat, _reg, title, sub, c_top, c_bot, acc, motif in POSTERS:
        col, row = slot % GRID, slot // GRID
        x0, y0 = col * CELL, row * CELL
        ix0, iy0 = x0 + 8, y0 + 8
        ix1, iy1 = x0 + CELL - 8, y0 + CELL - 8

        # Subtle backlit poster glow in emissive map
        em_bg = tuple(min(255, int((c_top[k] + c_bot[k]) * 0.26)) for k in range(3))
        de.rectangle([ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2], fill=em_bg + (255,))

        # Clean editorial border & accent bar
        da.rectangle([ix0, iy0, ix1, iy1], outline=(232, 236, 242, 255), width=3)
        da.rectangle([ix0 + 22, iy0 + 22, ix0 + 170, iy0 + 50], fill=acc + (255,))
        da.text((ix0 + 32, iy0 + 27), cat.upper(), font=f_tag, fill=(18, 20, 24, 255))
        de.rectangle([ix0 + 22, iy0 + 22, ix0 + 170, iy0 + 50], fill=acc + (255,))

        # Graphic motif in center
        _draw_motif(da, motif, x0 + CELL * 0.5, y0 + CELL * 0.44, 108.0, acc)
        _draw_motif(de, motif, x0 + CELL * 0.5, y0 + CELL * 0.44, 108.0, acc)

        # Headline & subline at lower third
        bx = da.textbbox((0, 0), title, font=f_title)
        tw = bx[2] - bx[0]
        tx = x0 + (CELL - tw) * 0.5 - bx[0]
        ty = iy1 - 122
        da.text((tx, ty), title, font=f_title, fill=(255, 255, 255, 255))
        de.text((tx, ty), title, font=f_title, fill=(248, 250, 255, 255))

        sbx = da.textbbox((0, 0), sub, font=f_sub)
        sw = sbx[2] - sbx[0]
        stx = x0 + (CELL - sw) * 0.5 - sbx[0]
        sty = iy1 - 64
        da.text((stx, sty), sub, font=f_sub, fill=acc + (255,))
        de.text((stx, sty), sub, font=f_sub, fill=acc + (255,))

    return albedo, emissive


def build_and_save(out_dir: Path = OUT_DIR) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    albedo, emissive = render_poster_atlases()
    b_path = out_dir / "bne_posters_b.dds"
    e_path = out_dir / "bne_posters_e.dds"
    b_bytes = bc7.write_dds(str(b_path), np.asarray(albedo, dtype=np.uint8), srgb=True, fast_mode=False)
    e_bytes = bc7.write_dds(str(e_path), np.asarray(emissive, dtype=np.uint8), srgb=True, fast_mode=False)
    return {
        "albedo_path": str(b_path),
        "emissive_path": str(e_path),
        "albedo_bytes": b_bytes,
        "emissive_bytes": e_bytes,
        "poster_count": len(POSTERS),
    }


def main():
    res = build_and_save()
    print(f"Built poster atlas: {res['poster_count']} posters | albedo={res['albedo_bytes']}B | emissive={res['emissive_bytes']}B")


if __name__ == "__main__":
    main()
