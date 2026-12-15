#!/usr/bin/env python3
"""Offline/build-time BC7 + emissive commercial & civic poster atlas generator.

Generates 32 realistic, multi-layered editorial 18/1 Plakatwand & City-Light
advertising, civic, cultural, and local-business campaigns in an 8x4 grid
(4096x2048 px, 512x512 px per poster):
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
GRID_COLS = 8
GRID_ROWS = 4
CELL = 512
ATLAS_W = GRID_COLS * CELL  # 4096
ATLAS_H = GRID_ROWS * CELL  # 2048
ATLAS_SIZE = ATLAS_W  # backwards-compat alias

# Each entry:
# (slot, brand, region, headline_1, headline_2, subline, badge_text, footer,
#  bg_primary, bg_secondary, accent_rgb, badge_bg, badge_fg, text_rgb, layout, motif)
POSTERS = (
    (
        0, "REWE", "temperate_eu",
        "FRISCHE AUS", "DER REGION.",
        "JEDEN TAG BESTE QUALITÄT", "AB 1,99 €", "rewe.de  ·  Mo–Sa bis 22 Uhr",
        (198, 18, 32), (246, 242, 234), (255, 210, 48), (255, 210, 48), (26, 22, 20), (255, 255, 255),
        "diag_split", "fresh",
    ),
    (
        1, "EDEKA", "temperate_eu",
        "WIR LIEBEN", "LEBENSMITTEL.",
        "WOCHENEND-KNALLER", "-35 %", "edeka.de  ·  Nur diese Woche",
        (0, 78, 152), (250, 204, 24), (255, 220, 42), (218, 28, 36), (255, 255, 255), (255, 255, 255),
        "ribbon_band", "fresh",
    ),
    (
        2, "LIDL", "global",
        "LIDL LOHNT", "SICH.",
        "SUPER SAMSTAG ANGEBOTE", "1,49 €", "lidl.de  ·  In deiner Filiale",
        (0, 80, 170), (14, 44, 108), (255, 240, 0), (230, 10, 20), (255, 255, 255), (255, 255, 255),
        "corner_wedge", "discount",
    ),
    (
        3, "ALDI", "temperate_eu",
        "GUTES FÜR", "ALLE.",
        "ORIGINAL PREIS-KRACHER", "AB 0,99 €", "aldi-nord.de  ·  Ab Montag",
        (12, 42, 118), (0, 148, 216), (255, 134, 24), (255, 134, 24), (18, 20, 26), (255, 255, 255),
        "diag_split", "discount",
    ),
    (
        4, "TELEKOM", "temperate_eu",
        "JETZT IM", "BESTEN NETZ.",
        "MAGENTA MOBIL UNLIMITED", "JETZT 5G", "telekom.de/5g  ·  Testsieger",
        (226, 0, 116), (26, 24, 34), (255, 92, 176), (255, 255, 255), (226, 0, 116), (255, 255, 255),
        "bold_slash", "signal5g",
    ),
    (
        5, "VODAFONE", "global",
        "GIGASPEED", "FÜR ALLE.",
        "CABLEMAX 1000 MBIT/S", "39,99 €", "vodafone.de/gigabit",
        (220, 0, 0), (32, 34, 42), (255, 255, 255), (255, 255, 255), (200, 0, 0), (255, 255, 255),
        "diag_split", "signal5g",
    ),
    (
        6, "DEUTSCHE BAHN", "temperate_eu",
        "DEUTSCHLAND-", "TICKET.",
        "EINFACH LOSFAHREN IM NAHVERKEHR", "58 € / MONAT", "bahn.de/d-ticket  ·  Jetzt im DB Navigator",
        (244, 246, 250), (218, 224, 234), (236, 0, 22), (236, 0, 22), (255, 255, 255), (22, 26, 36),
        "header_editorial", "train",
    ),
    (
        7, "IKEA", "global",
        "ENTDECKE", "NEUES ZUHAUSE.",
        "FRÜHLINGS- & SOMMERKOLLEKTION", "NEU", "ikea.de  ·  Jetzt im Einrichtungshaus",
        (0, 88, 163), (255, 219, 0), (255, 219, 0), (255, 219, 0), (14, 34, 68), (255, 255, 255),
        "ribbon_band", "home",
    ),
    (
        8, "MEDIAMARKT", "temperate_eu",
        "LET'S GO", "TECH!",
        "MWST. GESCHENKT AUF FAST ALLES", "-19 %", "mediamarkt.de  ·  Online & im Markt",
        (223, 0, 0), (18, 18, 22), (255, 224, 32), (255, 224, 32), (18, 18, 22), (255, 255, 255),
        "bold_slash", "tech",
    ),
    (
        9, "McDONALD'S", "global",
        "ICH LIEBE", "ES.",
        "BIG MAC MENÜ KLASSIKER", "6,99 €", "mcdonalds.de  ·  Auch im McDrive",
        (24, 52, 34), (16, 28, 22), (255, 199, 44), (255, 199, 44), (28, 22, 12), (255, 255, 255),
        "corner_wedge", "burger",
    ),
    (
        10, "ARAL", "temperate_eu",
        "ALLES", "SUPER.",
        "ARAL PULSE ULTRA-SCHNELLLADEN", "300 kW", "aral.de  ·  Über 2.400 Stationen",
        (0, 96, 178), (0, 152, 218), (94, 234, 255), (255, 255, 255), (0, 84, 160), (255, 255, 255),
        "diag_split", "ev_fuel",
    ),
    (
        11, "SIXT", "global",
        "DRIVE FIRST", "CLASS.",
        "PAY ECONOMY. PREMIUM MIETWAGEN", "AB 29 €", "sixt.de  ·  Jetzt buchen",
        (255, 95, 0), (20, 20, 24), (255, 140, 48), (20, 20, 24), (255, 255, 255), (255, 255, 255),
        "bold_slash", "car",
    ),
    (
        12, "SPARKASSE", "temperate_eu",
        "WENN'S UM", "GELD GEHT.",
        "GIROKONTO DIGITAL & FAIR", "0 € / MONAT", "sparkasse.de  ·  Vor Ort & per App",
        (230, 0, 26), (174, 0, 22), (255, 255, 255), (255, 255, 255), (210, 0, 24), (255, 255, 255),
        "header_editorial", "card",
    ),
    (
        13, "HORNBACH", "temperate_eu",
        "ES GIBT IMMER", "WAS ZU TUN.",
        "DAUERTIEFPREISE FÜR DEIN PROJEKT", "PROJEKT!", "hornbach.de  ·  Yippie Ya Ya",
        (36, 38, 42), (62, 66, 72), (255, 102, 0), (255, 102, 0), (18, 18, 20), (255, 255, 255),
        "corner_wedge", "diy",
    ),
    (
        14, "OBI", "temperate_eu",
        "ALLES", "MACHBAR.",
        "GARTEN, TERRASSE & WERKZEUG", "AB 14,99 €", "obi.de  ·  Dein Baumarkt",
        (248, 244, 236), (234, 226, 212), (255, 114, 0), (255, 114, 0), (255, 255, 255), (28, 26, 24),
        "ribbon_band", "diy",
    ),
    (
        15, "SHELL V-POWER", "global",
        "100 %", "PERFORMANCE.",
        "SHELL V-POWER SMARTDEAL", "V-POWER", "shell.de/vpower  ·  Jetzt tanken",
        (216, 24, 24), (42, 16, 20), (255, 212, 0), (255, 212, 0), (28, 16, 12), (255, 255, 255),
        "bold_slash", "car",
    ),
    (
        16, "STADTTHEATER", "temperate_eu",
        "NEUE SPIELZEIT", "AB OKTOBER.",
        "SCHAUSPIEL · OPER · TANZ", "PREMIERE", "stadttheater.de  ·  Abendkasse ab 18 Uhr",
        (96, 18, 38), (32, 14, 24), (236, 196, 118), (236, 196, 118), (28, 16, 18), (255, 255, 255),
        "header_editorial", "home",
    ),
    (
        17, "KUNSTMUSEUM", "global",
        "LICHT &", "MODERNE.",
        "SONDERAUSSTELLUNG IM HAUPTHAUS", "AUSSTELLUNG", "Di–So 10–18 Uhr  ·  Eintritt frei Fr",
        (242, 238, 230), (222, 216, 206), (34, 68, 112), (34, 68, 112), (255, 255, 255), (24, 26, 32),
        "header_editorial", "home",
    ),
    (
        18, "PHILHARMONIE", "global",
        "SYMPHONIE-", "KONZERT.",
        "KLASSIK & FILMMUSIK LIVE", "SA 20 UHR", "Karten ab 19 €  ·  philharmonie.de",
        (16, 26, 56), (34, 52, 98), (238, 194, 72), (238, 194, 72), (18, 22, 34), (255, 255, 255),
        "diag_split", "signal5g",
    ),
    (
        19, "STADTFEST", "temperate_eu",
        "SOMMER IN", "DER CITY.",
        "LIVE-MUSIK · STREETFOOD · MARKT", "EINTRITT FREI", "Fr–So Innenstadt  ·  Für die ganze Familie",
        (18, 112, 118), (234, 152, 34), (255, 220, 82), (218, 56, 42), (255, 255, 255), (255, 255, 255),
        "ribbon_band", "fresh",
    ),
    (
        20, "DM DROGERIE", "temperate_eu",
        "HIER BIN ICH", "MENSCH.",
        "DAUERPREISE FÜR JEDEN TAG", "DAUERPREIS", "dm.de  ·  Über 2.100 Märkte",
        (246, 244, 238), (228, 234, 244), (0, 56, 132), (224, 24, 46), (255, 255, 255), (18, 28, 52),
        "header_editorial", "fresh",
    ),
    (
        21, "ROSSMANN", "temperate_eu",
        "MEIN", "DROGERIEMARKT.",
        "APP-COUPONS & WOCHENDEALS", "-20 % APP", "rossmann.de  ·  Gültig bis Samstag",
        (196, 18, 36), (244, 240, 236), (255, 212, 56), (196, 18, 36), (255, 255, 255), (255, 255, 255),
        "diag_split", "discount",
    ),
    (
        22, "BAUHAUS", "temperate_eu",
        "WENN'S GUT", "WERDEN MUSS.",
        "WERKZEUG · HOLZ · GARTEN", "PROFI-TIPP", "bauhaus.info  ·  Fachcentrum vor Ort",
        (188, 16, 28), (32, 34, 38), (242, 242, 244), (255, 214, 36), (22, 22, 24), (255, 255, 255),
        "corner_wedge", "diy",
    ),
    (
        23, "DECATHLON", "global",
        "READY TO", "PLAY.",
        "OUTDOOR · LAUFEN · RADSPORT", "AB 19,99 €", "decathlon.de  ·  Sport für alle",
        (0, 118, 206), (14, 52, 114), (112, 228, 255), (255, 255, 255), (0, 96, 178), (255, 255, 255),
        "bold_slash", "car",
    ),
    (
        24, "VOLKSBANK", "temperate_eu",
        "MORGEN KANN", "KOMMEN.",
        "PERSÖNLICHE BERATUNG VOR ORT", "FAIR & NAH", "vr.de  ·  Ihre Genossenschaftsbank",
        (12, 56, 134), (0, 102, 178), (255, 118, 24), (255, 118, 24), (255, 255, 255), (255, 255, 255),
        "diag_split", "card",
    ),
    (
        25, "STADTWERKE", "temperate_eu",
        "100 %", "ÖKOSTROM.",
        "REGIONALER TARIF & WALLBOX", "REGIONAL", "stadtwerke.de  ·  Energie aus der Region",
        (20, 98, 62), (38, 146, 94), (178, 244, 126), (255, 255, 255), (20, 92, 56), (255, 255, 255),
        "diag_split", "ev_fuel",
    ),
    (
        26, "BÄCKEREI", "temperate_eu",
        "OFENFRISCH", "SEIT 1928.",
        "HANDWERKSBROT · KAFFEE & KUCHEN", "AB 6 UHR", "Täglich frisch gebacken im Ort",
        (78, 46, 28), (128, 84, 48), (246, 208, 126), (246, 208, 126), (48, 28, 16), (255, 255, 255),
        "ribbon_band", "burger",
    ),
    (
        27, "OPEN AIR KINO", "global",
        "SOMMERNACHTS-", "KINO.",
        "KLASSIKER & NEUSTARTS IM PARK", "AB 21:30", "Stadtpark  ·  Tickets ab 9 €",
        (24, 22, 62), (62, 34, 96), (255, 198, 56), (255, 198, 56), (22, 18, 36), (255, 255, 255),
        "bold_slash", "tech",
    ),
    (
        28, "STADTRADELN", "temperate_eu",
        "KLIMAFREUNDLICH", "UNTERWEGS.",
        "GEMEINSAM KILOMETER SAMMELN", "MITMACHEN!", "stadtradeln.de  ·  Aktion deiner Stadt",
        (22, 118, 78), (240, 244, 236), (255, 204, 44), (22, 118, 78), (255, 255, 255), (255, 255, 255),
        "corner_wedge", "train",
    ),
    (
        29, "KAUFLAND", "temperate_eu",
        "HIER BIN ICH", "RICHTIG.",
        "GROSSE AUSWAHL · KLEINE PREISE", "WOCHEN-DEAL", "kaufland.de  ·  Mo–Sa 7–22 Uhr",
        (246, 246, 248), (228, 230, 236), (224, 0, 26), (224, 0, 26), (255, 255, 255), (24, 24, 28),
        "ribbon_band", "discount",
    ),
    (
        30, "ADAC", "temperate_eu",
        "SICHER", "ANS ZIEL.",
        "PANNENHILFE & MOBILITÄTSGARANTIE", "24/7 HILFE", "adac.de  ·  Immer an deiner Seite",
        (252, 204, 0), (226, 174, 0), (26, 28, 34), (26, 28, 34), (255, 214, 0), (24, 24, 26),
        "bold_slash", "car",
    ),
    (
        31, "BOTANISCHER GARTEN", "global",
        "BLÜTENPRACHT", "ENTDECKEN.",
        "GEWÄCHSHÄUSER & SOMMERPARK", "TÄGLICH", "9–19 Uhr  ·  Führungen am Wochenende",
        (32, 92, 54), (236, 242, 228), (194, 232, 96), (32, 92, 54), (255, 255, 255), (255, 255, 255),
        "header_editorial", "fresh",
    ),
)

FONT_EXTRABOLD = (
    "/usr/share/fonts/open-sans/OpenSans-ExtraBold.ttf",
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    str(ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
)
FONT_BOLD = (
    "/usr/share/fonts/open-sans/OpenSans-Bold.ttf",
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    str(ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
)
FONT_SEMI = (
    "/usr/share/fonts/open-sans/OpenSans-Semibold.ttf",
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Regular.ttf",
    str(ROOT / "tools" / "fonts" / "DejaVuSans-Bold.ttf"),
)


@functools.lru_cache(maxsize=64)
def _font(size: int, weight: str = "extrabold") -> ImageFont.FreeTypeFont:
    cands = FONT_EXTRABOLD if weight == "extrabold" else FONT_BOLD if weight == "bold" else FONT_SEMI
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _fill_cell_background(
    arr: np.ndarray,
    x0: int, y0: int, w: int, h: int,
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    layout: str,
):
    """Fill a 512x512 poster cell with multi-layered editorial gradient + subtle paper vignette."""
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    p1 = np.array(c1, dtype=np.float32)[None, None, :]
    p2 = np.array(c2, dtype=np.float32)[None, None, :]

    if layout == "diag_split":
        # Rich directional gradient on primary side, clean diagonal editorial block on lower-right
        t = np.clip(yy * 0.65 + xx * 0.35, 0.0, 1.0)[:, :, None]
        base = p1 * (1.0 - 0.18 * t) + np.array([12.0, 14.0, 18.0], dtype=np.float32) * (0.18 * t)
        mask = (xx * 0.62 + yy * 0.85) > 0.92
        rgb = np.where(mask[:, :, None], p2, base)
    elif layout == "bold_slash":
        # Dark high-contrast top/bottom split with bold diagonal color slash
        t = yy[:, :, None]
        base = p1 * (1.0 - 0.25 * t) + p2 * (0.25 * t)
        mask = (yy - 0.48 * xx) > 0.44
        rgb = np.where(mask[:, :, None], p2, base)
    elif layout == "ribbon_band":
        # Primary editorial field with secondary horizontal lower band + subtle vertical gradient
        t = yy[:, :, None]
        base = p1 * (1.0 - 0.14 * t) + np.array([18.0, 20.0, 24.0], dtype=np.float32) * (0.14 * t)
        mask = yy > 0.64
        rgb = np.where(mask[:, :, None], p2, base)
    elif layout == "corner_wedge":
        # Deep gradient base with geometric wedge in top-right
        t = np.clip(0.5 * yy + 0.5 * xx, 0.0, 1.0)[:, :, None]
        base = p1 * (1.0 - t) + p2 * t
        mask = (xx - 0.55 * yy) > 0.56
        wedge_col = np.clip(p1 * 1.18 + 18.0, 0, 255)
        rgb = np.where(mask[:, :, None], wedge_col, base)
    else:  # header_editorial
        t = yy[:, :, None]
        rgb = p1 * (1.0 - t * 0.65) + p2 * (t * 0.65)

    # Subtle paper vignette & soft studio highlight (breaks flat digital look)
    dx = (xx - 0.5) * 2.0
    dy = (yy - 0.42) * 2.0
    r2 = dx * dx + dy * dy
    vignette = np.clip(1.04 - 0.14 * r2, 0.82, 1.04)[:, :, None]
    rgb = np.clip(np.rint(rgb * vignette), 0, 255).astype(np.uint8)
    arr[y0 : y0 + h, x0 : x0 + w, :3] = rgb
    arr[y0 : y0 + h, x0 : x0 + w, 3] = 255


def _draw_campaign_graphic(
    draw: ImageDraw.ImageDraw,
    motif: str,
    cx: float, cy: float,
    accent: tuple[int, int, int],
    light_bg: bool,
):
    """Draw a clean editorial product/brand visual in the right/mid composition zone."""
    acc = accent + (255,)
    white = (250, 252, 255, 255)
    dark = (22, 24, 30, 255)
    fg = dark if light_bg else white

    if motif == "fresh":
        # Stylized organic leaf + citrus/market basket badge
        draw.ellipse([cx - 64, cy - 52, cx + 64, cy + 76], fill=acc, outline=fg, width=4)
        draw.pieslice([cx - 50, cy - 38, cx + 50, cy + 62], start=200, end=20, fill=(56, 168, 72, 255))
        draw.ellipse([cx - 18, cy - 66, cx + 30, cy - 32], fill=(64, 182, 78, 255))
        draw.line([(cx, cy - 48), (cx - 12, cy - 72)], fill=fg, width=5)
    elif motif == "discount":
        # Bold geometric starburst + shopping bag silhouette
        pts = []
        for i in range(16):
            ang = i * math.pi / 8.0
            rr = 72.0 if i % 2 == 0 else 54.0
            pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
        draw.polygon(pts, fill=acc)
        draw.rounded_rectangle([cx - 28, cy - 16, cx + 28, cy + 34], radius=6, fill=dark, outline=white, width=3)
        draw.arc([cx - 16, cy - 36, cx + 16, cy - 4], start=180, end=0, fill=dark, width=5)
    elif motif == "signal5g":
        # Concentric glowing 5G waves + speed bars
        draw.ellipse([cx - 16, cy + 28, cx + 16, cy + 60], fill=acc)
        for idx, rr in enumerate((42, 68, 94)):
            col = white if idx == 1 else acc
            draw.arc([cx - rr, cy + 44 - rr, cx + rr, cy + 44 + rr], start=210, end=330, fill=col, width=9)
        for i in range(4):
            bh = 22 + i * 16
            bx = cx - 70 + i * 18
            draw.rounded_rectangle([bx, cy + 62 - bh, bx + 11, cy + 62], radius=3, fill=white)
    elif motif == "train":
        # Sleek ICE high-speed train nose with iconic red stripe
        body = [
            (cx - 108, cy + 38), (cx - 108, cy - 34), (cx + 28, cy - 34),
            (cx + 86, cy - 6), (cx + 108, cy + 22), (cx + 96, cy + 38),
        ]
        draw.polygon(body, fill=(255, 255, 255, 255), outline=(48, 56, 70, 255), width=3)
        draw.polygon([(cx + 16, cy - 26), (cx + 62, cy - 6), (cx + 42, cy + 2), (cx + 10, cy - 8)], fill=(30, 38, 52, 255))
        draw.rectangle([cx - 106, cy + 6, cx + 92, cy + 19], fill=(236, 0, 22, 255))
        for wx in (-86, -46, -6):
            draw.rounded_rectangle([cx + wx, cy - 22, cx + wx + 30, cy - 4], radius=4, fill=(46, 58, 76, 255))
        draw.line([(cx - 120, cy + 44), (cx + 118, cy + 44)], fill=(90, 98, 112, 255), width=5)
    elif motif == "home":
        # Minimalist Nordic pendant lamp + armchair
        draw.line([(cx, cy - 78), (cx, cy - 34)], fill=fg, width=4)
        draw.polygon([(cx - 46, cy - 6), (cx + 46, cy - 6), (cx + 20, cy - 36), (cx - 20, cy - 36)], fill=acc)
        draw.polygon([(cx - 44, cy - 4), (cx + 44, cy - 4), (cx + 76, cy + 64), (cx - 76, cy + 64)], fill=(255, 246, 196, 95))
        draw.rounded_rectangle([cx - 38, cy + 24, cx + 38, cy + 56], radius=8, fill=white)
        draw.line([(cx - 30, cy + 56), (cx - 34, cy + 74)], fill=fg, width=5)
        draw.line([(cx + 30, cy + 56), (cx + 34, cy + 74)], fill=fg, width=5)
    elif motif == "tech":
        # Sleek laptop + smartphone tech duo
        draw.rounded_rectangle([cx - 76, cy - 46, cx + 44, cy + 32], radius=8, fill=(28, 32, 42, 255), outline=white, width=4)
        draw.rectangle([cx - 66, cy - 36, cx + 34, cy + 22], fill=(42, 136, 224, 255))
        draw.polygon([(cx - 88, cy + 34), (cx + 56, cy + 34), (cx + 68, cy + 46), (cx - 100, cy + 46)], fill=white)
        draw.rounded_rectangle([cx + 30, cy - 20, cx + 80, cy + 52], radius=10, fill=(20, 22, 28, 255), outline=acc, width=4)
        draw.rectangle([cx + 38, cy - 8, cx + 72, cy + 40], fill=acc)
    elif motif == "burger":
        # Stylized golden arches + warm glow
        draw.arc([cx - 72, cy - 52, cx + 6, cy + 78], start=180, end=0, fill=acc, width=16)
        draw.arc([cx - 6, cy - 52, cx + 72, cy + 78], start=180, end=0, fill=acc, width=16)
        draw.line([(cx - 84, cy + 48), (cx + 84, cy + 48)], fill=white, width=4)
    elif motif == "ev_fuel":
        # Aral-style diamond + lightning bolt
        diamond = [(cx, cy - 66), (cx + 72, cy), (cx, cy + 66), (cx - 72, cy)]
        draw.polygon(diamond, fill=(0, 74, 152, 255), outline=white, width=5)
        bolt = [(cx + 8, cy - 38), (cx - 22, cy + 4), (cx - 2, cy + 4), (cx - 14, cy + 40), (cx + 24, cy - 6), (cx + 2, cy - 6)]
        draw.polygon(bolt, fill=acc)
    elif motif == "card":
        # Crisp contactless bank card graphic
        draw.rounded_rectangle([cx - 84, cy - 48, cx + 84, cy + 52], radius=14, fill=(255, 255, 255, 255), outline=(210, 0, 24, 255), width=4)
        draw.rectangle([cx - 84, cy - 26, cx + 84, cy - 8], fill=(220, 0, 24, 255))
        draw.rounded_rectangle([cx - 64, cy + 4, cx - 32, cy + 26], radius=4, fill=(238, 194, 72, 255))
        for rr in (12, 22, 32):
            draw.arc([cx + 42 - rr, cy + 16 - rr, cx + 42 + rr, cy + 16 + rr], start=310, end=50, fill=(210, 0, 24, 255), width=4)
    elif motif == "diy":
        # Industrial wrench + triangle project mark
        draw.polygon([(cx - 68, cy + 54), (cx, cy - 58), (cx + 68, cy + 54)], fill=acc, outline=fg, width=4)
        draw.line([(cx - 26, cy + 32), (cx + 26, cy - 16)], fill=dark, width=12)
        draw.ellipse([cx - 38, cy + 18, cx - 12, cy + 44], fill=dark)
        draw.ellipse([cx + 12, cy - 30, cx + 38, cy - 4], fill=dark)
    else:  # car
        # Sleek editorial sports coupe silhouette + dynamic speed lines
        body = [
            (cx - 102, cy + 28), (cx - 78, cy - 6), (cx - 26, cy - 36),
            (cx + 36, cy - 36), (cx + 80, cy - 2), (cx + 108, cy + 14),
            (cx + 102, cy + 34), (cx - 102, cy + 34),
        ]
        draw.polygon(body, fill=acc, outline=white, width=3)
        draw.polygon([(cx - 22, cy - 26), (cx + 30, cy - 26), (cx + 58, cy - 4), (cx - 52, cy - 4)], fill=dark)
        for wx in (-58, 58):
            draw.ellipse([cx + wx - 20, cy + 14, cx + wx + 20, cy + 54], fill=(16, 18, 22, 255), outline=white, width=4)
            draw.ellipse([cx + wx - 8, cy + 26, cx + wx + 8, cy + 42], fill=acc)
        draw.line([(cx - 112, cy + 58), (cx + 112, cy + 58)], fill=white, width=4)


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start_size: int, weight: str = "extrabold") -> ImageFont.FreeTypeFont:
    for sz in range(start_size, 15, -2):
        f = _font(sz, weight=weight)
        bb = draw.textbbox((0, 0), text, font=f)
        if (bb[2] - bb[0]) <= max_w:
            return f
    return _font(16, weight=weight)


def render_poster_atlases() -> tuple[Image.Image, Image.Image]:
    albedo_arr = np.zeros((ATLAS_H, ATLAS_W, 4), dtype=np.uint8)
    albedo_arr[:, :, :3] = 22
    albedo_arr[:, :, 3] = 255

    for entry in POSTERS:
        slot = entry[0]
        bg1, bg2 = entry[8], entry[9]
        layout = entry[14]
        col, row = slot % GRID_COLS, slot // GRID_COLS
        x0, y0 = col * CELL + 8, row * CELL + 8
        _fill_cell_background(albedo_arr, x0, y0, CELL - 16, CELL - 16, bg1, bg2, layout)

    albedo = Image.fromarray(albedo_arr, mode="RGBA")
    emissive = Image.new("RGBA", (ATLAS_W, ATLAS_H), (0, 0, 0, 255))
    da = ImageDraw.Draw(albedo)
    de = ImageDraw.Draw(emissive)

    for entry in POSTERS:
        (
            slot, brand, _reg, hl1, hl2, subline, badge_txt, footer,
            bg1, bg2, acc, badge_bg, badge_fg, text_rgb, layout, motif,
        ) = entry
        col, row = slot % GRID_COLS, slot // GRID_COLS
        x0, y0 = col * CELL, row * CELL
        ix0, iy0 = x0 + 8, y0 + 8
        ix1, iy1 = x0 + CELL - 8, y0 + CELL - 8
        cw = ix1 - ix0  # 496

        lum = 0.299 * bg1[0] + 0.587 * bg1[1] + 0.114 * bg1[2]
        light_bg = lum > 175.0

        # Subtle backlit City-Light emissive base
        em_bg = tuple(min(255, int((bg1[k] * 0.24 + bg2[k] * 0.14))) for k in range(3))
        de.rectangle([ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2], fill=em_bg + (255,))

        # Clean outer poster paper frame
        da.rectangle([ix0, iy0, ix1, iy1], outline=(238, 240, 244, 255), width=4)

        # Top brand wordmark header pill / bar
        f_brand = _fit_font(da, brand, 260, 30, weight="extrabold")
        bb_br = da.textbbox((0, 0), brand, font=f_brand)
        bw = bb_br[2] - bb_br[0]
        bh = bb_br[3] - bb_br[1]
        pill_x0, pill_y0 = ix0 + 22, iy0 + 20
        pill_x1 = pill_x0 + bw + 32
        pill_y1 = pill_y0 + bh + 22
        pill_fill = (255, 255, 255, 255) if not light_bg else (acc + (255,))
        pill_fg = (bg1 + (255,)) if not light_bg else (255, 255, 255, 255)
        da.rounded_rectangle([pill_x0, pill_y0, pill_x1, pill_y1], radius=8, fill=pill_fill)
        da.text((pill_x0 + 16 - bb_br[0], pill_y0 + 11 - bb_br[1]), brand, font=f_brand, fill=pill_fg)
        de.rounded_rectangle([pill_x0, pill_y0, pill_x1, pill_y1], radius=8, fill=pill_fill)
        de.text((pill_x0 + 16 - bb_br[0], pill_y0 + 11 - bb_br[1]), brand, font=f_brand, fill=pill_fg)

        # Top-right promotional offer / price badge
        f_badge = _fit_font(da, badge_txt, 170, 26, weight="extrabold")
        bb_bd = da.textbbox((0, 0), badge_txt, font=f_badge)
        bdw = bb_bd[2] - bb_bd[0]
        bdh = bb_bd[3] - bb_bd[1]
        bx1 = ix1 - 20
        bx0 = bx1 - bdw - 30
        by0 = iy0 + 20
        by1 = by0 + bdh + 24
        # Drop shadow behind badge
        da.rounded_rectangle([bx0 + 4, by0 + 5, bx1 + 4, by1 + 5], radius=12, fill=(0, 0, 0, 95))
        da.rounded_rectangle([bx0, by0, bx1, by1], radius=12, fill=badge_bg + (255,), outline=(255, 255, 255, 255), width=3)
        da.text((bx0 + 15 - bb_bd[0], by0 + 12 - bb_bd[1]), badge_txt, font=f_badge, fill=badge_fg + (255,))
        de.rounded_rectangle([bx0, by0, bx1, by1], radius=12, fill=badge_bg + (255,))
        de.text((bx0 + 15 - bb_bd[0], by0 + 12 - bb_bd[1]), badge_txt, font=f_badge, fill=badge_fg + (255,))

        # Right/lower-middle campaign visual motif
        _draw_campaign_graphic(da, motif, ix1 - 122, iy0 + 225, acc, light_bg=light_bg)
        _draw_campaign_graphic(de, motif, ix1 - 122, iy0 + 225, acc, light_bg=light_bg)

        # Bold multi-line editorial campaign headline on left/center
        max_hl_w = cw - 52
        f_hl1 = _fit_font(da, hl1, max_hl_w, 52, weight="extrabold")
        f_hl2 = _fit_font(da, hl2, max_hl_w, 54, weight="extrabold")
        hl_x = ix0 + 24
        hl1_y = iy0 + 104
        hl2_y = iy0 + 162
        # Soft drop shadow for readability over diagonal splits
        if not light_bg:
            da.text((hl_x + 3, hl1_y + 3), hl1, font=f_hl1, fill=(0, 0, 0, 120))
            da.text((hl_x + 3, hl2_y + 3), hl2, font=f_hl2, fill=(0, 0, 0, 120))
        da.text((hl_x, hl1_y), hl1, font=f_hl1, fill=text_rgb + (255,))
        da.text((hl_x, hl2_y), hl2, font=f_hl2, fill=acc + (255,) if not light_bg else text_rgb + (255,))
        de.text((hl_x, hl1_y), hl1, font=f_hl1, fill=text_rgb + (255,))
        de.text((hl_x, hl2_y), hl2, font=f_hl2, fill=acc + (255,) if not light_bg else text_rgb + (255,))

        # Accent divider bar under headline
        da.rectangle([hl_x, iy0 + 232, hl_x + 120, iy0 + 239], fill=acc + (255,))
        de.rectangle([hl_x, iy0 + 232, hl_x + 120, iy0 + 239], fill=acc + (255,))

        # Campaign subline strip in lower third
        sub_y0 = iy1 - 118
        sub_y1 = iy1 - 66
        sub_bg = (16, 18, 24, 220) if not light_bg else (255, 255, 255, 235)
        sub_fg = (255, 255, 255, 255) if not light_bg else (24, 26, 32, 255)
        da.rounded_rectangle([ix0 + 20, sub_y0, ix1 - 20, sub_y1], radius=8, fill=sub_bg)
        f_sub = _fit_font(da, subline, cw - 68, 22, weight="bold")
        sbb = da.textbbox((0, 0), subline, font=f_sub)
        sx = ix0 + 34 - sbb[0]
        sy = sub_y0 + (sub_y1 - sub_y0 - (sbb[3] - sbb[1])) * 0.5 - sbb[1]
        da.text((sx, sy), subline, font=f_sub, fill=sub_fg)
        de.text((sx, sy), subline, font=f_sub, fill=sub_fg)

        # Clean call-to-action footer bar
        ft_y0 = iy1 - 52
        da.rectangle([ix0 + 4, ft_y0, ix1 - 4, iy1 - 4], fill=(18, 20, 26, 255))
        f_ft = _fit_font(da, footer, cw - 44, 18, weight="semi")
        fbb = da.textbbox((0, 0), footer, font=f_ft)
        fx = ix0 + (cw - (fbb[2] - fbb[0])) * 0.5 - fbb[0]
        fy = ft_y0 + (iy1 - 4 - ft_y0 - (fbb[3] - fbb[1])) * 0.5 - fbb[1]
        da.text((fx, fy), footer, font=f_ft, fill=(234, 238, 244, 255))
        de.text((fx, fy), footer, font=f_ft, fill=(192, 198, 210, 255))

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
