#!/usr/bin/env python3
"""Compile curated SVG brand emblems into normalized `[0..1]` vector primitives (`server/data/brand_logos.json`).

Uses Python's built-in `xml.etree.ElementTree` and a deterministic SVG path parser
(`M/m`, `L/l`, `H/h`, `V/v`, `C/c`, `Q/q`, `Z/z`) so no native `cairosvg`/`librsvg`
dependency is required at build or runtime.
"""

from __future__ import annotations

import json
import math
import os
import re
import xml.etree.ElementTree as ET


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRANDS_JSON = os.path.join(ROOT, "server", "data", "brands_eu.json")
OUT_JSON = os.path.join(ROOT, "server", "data", "brand_logos.json")

_PATH_TOKEN_RE = re.compile(r"[MmLlHhVvCcQqAaZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


def _rgb_hex(rgb: list[int] | tuple[int, int, int]) -> str:
    return f"#{int(rgb[0]):02x}{int(rgb[1]):02x}{int(rgb[2]):02x}"


def _parse_color(val: str | None) -> tuple[int, int, int] | None:
    if not val:
        return None
    s = val.strip()
    if s.lower() in ("none", "transparent"):
        return None
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    if s.lower().startswith("rgb(") and s.endswith(")"):
        parts = [int(float(x.strip())) for x in s[4:-1].split(",")]
        if len(parts) >= 3:
            return (parts[0], parts[1], parts[2])
    named = {
        "white": (255, 255, 255),
        "black": (16, 16, 20),
        "red": (220, 20, 32),
        "yellow": (255, 212, 0),
        "blue": (0, 72, 154),
        "green": (0, 128, 64),
        "gold": (218, 165, 32),
    }
    return named.get(s.lower())


def _flatten_cubic(p0, p1, p2, p3, steps: int = 8):
    pts = []
    for k in range(1, steps + 1):
        t = k / float(steps)
        u = 1.0 - t
        x = (u ** 3) * p0[0] + 3 * (u ** 2) * t * p1[0] + 3 * u * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (u ** 3) * p0[1] + 3 * (u ** 2) * t * p1[1] + 3 * u * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))
    return pts


def _flatten_quad(p0, p1, p2, steps: int = 6):
    pts = []
    for k in range(1, steps + 1):
        t = k / float(steps)
        u = 1.0 - t
        x = (u ** 2) * p0[0] + 2 * u * t * p1[0] + (t ** 2) * p2[0]
        y = (u ** 2) * p0[1] + 2 * u * t * p1[1] + (t ** 2) * p2[1]
        pts.append((x, y))
    return pts


def _parse_path_subpaths(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    tokens = _PATH_TOKEN_RE.findall(d or "")
    subpaths: list[tuple[list[tuple[float, float]], bool]] = []
    cur: list[tuple[float, float]] = []
    x, y = 0.0, 0.0
    sx, sy = 0.0, 0.0
    cmd = ""
    i = 0

    def _is_num(idx: int) -> bool:
        return idx < len(tokens) and not tokens[idx].isalpha()

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        elif not cmd:
            i += 1
            continue

        if cmd in ("M", "m"):
            if cur:
                subpaths.append((cur, False))
                cur = []
            nx, ny = float(tokens[i]), float(tokens[i + 1])
            i += 2
            if cmd == "m":
                nx += x
                ny += y
            x, y = nx, ny
            sx, sy = x, y
            cur.append((x, y))
            cmd = "L" if cmd == "M" else "l"
        elif cmd in ("L", "l"):
            while _is_num(i):
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if cmd == "l":
                    nx += x
                    ny += y
                x, y = nx, ny
                cur.append((x, y))
        elif cmd in ("H", "h"):
            while _is_num(i):
                nx = float(tokens[i])
                i += 1
                x = nx if cmd == "H" else x + nx
                cur.append((x, y))
        elif cmd in ("V", "v"):
            while _is_num(i):
                ny = float(tokens[i])
                i += 1
                y = ny if cmd == "V" else y + ny
                cur.append((x, y))
        elif cmd in ("C", "c"):
            while _is_num(i):
                x1, y1, x2, y2, nx, ny = (float(tokens[i + k]) for k in range(6))
                i += 6
                if cmd == "c":
                    x1 += x
                    y1 += y
                    x2 += x
                    y2 += y
                    nx += x
                    ny += y
                cur.extend(_flatten_cubic((x, y), (x1, y1), (x2, y2), (nx, ny)))
                x, y = nx, ny
        elif cmd in ("Q", "q"):
            while _is_num(i):
                x1, y1, nx, ny = (float(tokens[i + k]) for k in range(4))
                i += 4
                if cmd == "q":
                    x1 += x
                    y1 += y
                    nx += x
                    ny += y
                cur.extend(_flatten_quad((x, y), (x1, y1), (nx, ny)))
                x, y = nx, ny
        elif cmd in ("A", "a"):
            while _is_num(i):
                rx, ry, _rot, _large, sweep, nx, ny = (float(tokens[i + k]) for k in range(7))
                i += 7
                if cmd == "a":
                    nx += x
                    ny += y
                # Approximate arc cleanly via midpoint chord deflection
                mx, my = 0.5 * (x + nx), 0.5 * (y + ny)
                dx, dy = nx - x, ny - y
                dist = math.hypot(dx, dy)
                if dist > 1e-6 and (rx > 0 or ry > 0):
                    r_avg = 0.5 * (abs(rx) + abs(ry))
                    h = max(0.0, r_avg - math.sqrt(max(0.0, r_avg * r_avg - 0.25 * dist * dist)))
                    sign = 1.0 if sweep else -1.0
                    cx = mx - sign * h * (dy / dist)
                    cy = my + sign * h * (dx / dist)
                    cur.extend(_flatten_quad((x, y), (cx, cy), (nx, ny)))
                else:
                    cur.append((nx, ny))
                x, y = nx, ny
        elif cmd in ("Z", "z"):
            if cur:
                subpaths.append((cur, True))
                cur = []
            x, y = sx, sy
            cmd = ""
        else:
            i += 1

    if cur:
        subpaths.append((cur, False))
    return subpaths


def compile_svg_xml(svg_xml: str) -> list[dict]:
    """Compile an SVG XML string into normalized `[0..1]` vector primitives."""
    root = ET.fromstring(svg_xml)
    vb = root.attrib.get("viewBox", "0 0 100 100").replace(",", " ").split()
    vx, vy, vw, vh = (float(vb[0]), float(vb[1]), float(vb[2]), float(vb[3])) if len(vb) == 4 else (0.0, 0.0, 100.0, 100.0)
    vw = max(1e-6, vw)
    vh = max(1e-6, vh)

    def nx(px: float) -> float:
        return round((px - vx) / vw, 4)

    def ny(py: float) -> float:
        return round((py - vy) / vh, 4)

    primitives: list[dict] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "svg":
            continue
        fill = _parse_color(elem.attrib.get("fill"))
        stroke = _parse_color(elem.attrib.get("stroke"))
        sw = float(elem.attrib.get("stroke-width", "0") or 0.0) / vw
        emissive = elem.attrib.get("data-emissive", "true").strip().lower() != "false"
        base = {
            "fill": list(fill) if fill is not None else None,
            "stroke": list(stroke) if stroke is not None else None,
            "sw": round(sw, 4),
            "emissive": emissive,
        }

        if tag == "rect":
            x = float(elem.attrib.get("x", 0))
            y = float(elem.attrib.get("y", 0))
            w = float(elem.attrib.get("width", 0))
            h = float(elem.attrib.get("height", 0))
            rx = float(elem.attrib.get("rx", 0))
            primitives.append({
                "kind": "rounded_rect" if rx > 0 else "rect",
                "box": [nx(x), ny(y), nx(x + w), ny(y + h)],
                "rx": round(rx / vw, 4),
                **base,
            })
        elif tag == "circle":
            cx = float(elem.attrib.get("cx", 50))
            cy = float(elem.attrib.get("cy", 50))
            r = float(elem.attrib.get("r", 25))
            primitives.append({
                "kind": "ellipse",
                "box": [nx(cx - r), ny(cy - r), nx(cx + r), ny(cy + r)],
                **base,
            })
        elif tag == "ellipse":
            cx = float(elem.attrib.get("cx", 50))
            cy = float(elem.attrib.get("cy", 50))
            rx = float(elem.attrib.get("rx", 25))
            ry = float(elem.attrib.get("ry", 25))
            primitives.append({
                "kind": "ellipse",
                "box": [nx(cx - rx), ny(cy - ry), nx(cx + rx), ny(cy + ry)],
                **base,
            })
        elif tag == "line":
            x1 = float(elem.attrib.get("x1", 0))
            y1 = float(elem.attrib.get("y1", 0))
            x2 = float(elem.attrib.get("x2", 0))
            y2 = float(elem.attrib.get("y2", 0))
            primitives.append({
                "kind": "polyline",
                "pts": [[nx(x1), ny(y1)], [nx(x2), ny(y2)]],
                **base,
            })
        elif tag in ("polygon", "polyline"):
            nums = [float(v) for v in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)", elem.attrib.get("points", ""))]
            pts = [[nx(nums[k]), ny(nums[k + 1])] for k in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                primitives.append({
                    "kind": "polygon" if tag == "polygon" else "polyline",
                    "pts": pts,
                    **base,
                })
        elif tag == "path":
            for sub_pts, closed in _parse_path_subpaths(elem.attrib.get("d", "")):
                if len(sub_pts) < 2:
                    continue
                pts = [[nx(px), ny(py)] for px, py in sub_pts]
                primitives.append({
                    "kind": "polygon" if (closed and fill is not None) else "polyline",
                    "pts": pts,
                    **base,
                })
        elif tag == "text":
            txt = (elem.text or "").strip()
            if txt:
                x = float(elem.attrib.get("x", 50))
                y = float(elem.attrib.get("y", 52))
                fs = float(elem.attrib.get("font-size", 42))
                primitives.append({
                    "kind": "text",
                    "pos": [nx(x), ny(y)],
                    "size": round(fs / vh, 4),
                    "text": txt,
                    "fill": list(fill or (255, 255, 255)),
                    "emissive": emissive,
                })
    return primitives


# Hand-authored iconic European/German SVG vector emblems (100x100 viewBox).
SVG_EMBLEMS: dict[str, str] = {
    "apotheke_a": """<svg viewBox="0 0 100 100">
      <rect x="6" y="6" width="88" height="88" rx="12" fill="#ffffff" stroke="#e30613" stroke-width="5" data-emissive="false"/>
      <path d="M20 84 L44 16 L60 16 L82 84 L66 84 L61 68 L37 68 L32 84 Z" fill="#e30613" data-emissive="true"/>
      <rect x="41" y="42" width="18" height="7" fill="#ffffff" data-emissive="true"/>
      <rect x="46.5" y="36.5" width="7" height="18" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "sparkasse_s": """<svg viewBox="0 0 100 100">
      <rect x="6" y="6" width="88" height="88" rx="12" fill="#ffffff" data-emissive="false"/>
      <circle cx="50" cy="24" r="11" fill="#ff0000" data-emissive="true"/>
      <path d="M68 42 C32 36, 24 52, 50 57 C76 62, 68 84, 30 78" fill="none" stroke="#ff0000" stroke-width="13" data-emissive="true"/>
      <rect x="30" y="52" width="40" height="8" fill="#ff0000" data-emissive="true"/>
    </svg>""",
    "vr_v": """<svg viewBox="0 0 100 100">
      <rect x="6" y="6" width="88" height="88" rx="12" fill="#003883" stroke="#ec6608" stroke-width="4" data-emissive="false"/>
      <path d="M20 26 L44 76 L58 76 L80 26 L65 26 L51 58 L35 26 Z" fill="#ffffff" data-emissive="true"/>
      <rect x="20" y="79" width="60" height="6" fill="#ec6608" data-emissive="true"/>
    </svg>""",
    "db_slash": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" fill="none" stroke="#ffffff" stroke-width="10" data-emissive="true"/>
      <polygon points="30,78 58,22 70,22 42,78" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "commerzbank_tri": """<svg viewBox="0 0 100 100">
      <polygon points="50,12 88,78 12,78" fill="#ffcc00" stroke="#002e3c" stroke-width="6" data-emissive="true"/>
      <polygon points="50,32 70,68 30,68" fill="#002e3c" data-emissive="false"/>
    </svg>""",
    "postbank_p": """<svg viewBox="0 0 100 100">
      <rect x="6" y="6" width="88" height="88" rx="10" fill="#ffcc00" stroke="#002e6c" stroke-width="4" data-emissive="false"/>
      <rect x="18" y="20" width="64" height="10" fill="#002e6c" data-emissive="true"/>
      <text x="50" y="64" font-size="44" fill="#002e6c" data-emissive="true">PB</text>
    </svg>""",
    "post_horn": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#ffcc00" stroke="#111111" stroke-width="4" data-emissive="false"/>
      <circle cx="52" cy="54" r="18" fill="none" stroke="#111111" stroke-width="8" data-emissive="true"/>
      <polygon points="22,38 44,44 26,56" fill="#111111" data-emissive="true"/>
      <line x1="66" y1="42" x2="80" y2="30" stroke="#111111" stroke-width="7" data-emissive="true"/>
    </svg>""",
    "dhl_bars": """<svg viewBox="0 0 100 100">
      <rect x="4" y="16" width="92" height="68" rx="8" fill="#ffcc00" data-emissive="false"/>
      <polygon points="8,36 22,36 18,44 6,44" fill="#d40511" data-emissive="true"/>
      <polygon points="8,50 20,50 16,58 6,58" fill="#d40511" data-emissive="true"/>
      <polygon points="78,36 94,36 92,44 74,44" fill="#d40511" data-emissive="true"/>
      <polygon points="76,50 94,50 92,58 72,58" fill="#d40511" data-emissive="true"/>
      <text x="50" y="53" font-size="30" fill="#d40511" data-emissive="true">DHL</text>
    </svg>""",
    "dpd_cube": """<svg viewBox="0 0 100 100">
      <polygon points="50,12 86,32 86,70 50,88 14,70 14,32" fill="#dc0032" stroke="#ffffff" stroke-width="4" data-emissive="true"/>
      <polyline points="14,32 50,52 86,32" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <line x1="50" y1="52" x2="50" y2="88" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
    </svg>""",
    "hermes_wing": """<svg viewBox="0 0 100 100">
      <rect x="6" y="18" width="88" height="64" rx="10" fill="#0091cd" data-emissive="false"/>
      <polygon points="16,32 82,32 72,42 16,42" fill="#ffffff" data-emissive="true"/>
      <polygon points="22,48 76,48 66,58 22,58" fill="#ffffff" data-emissive="true"/>
      <polygon points="28,64 68,64 58,74 28,74" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "gls_arrow": """<svg viewBox="0 0 100 100">
      <rect x="8" y="14" width="84" height="72" rx="10" fill="#061a7c" stroke="#ffb600" stroke-width="4" data-emissive="false"/>
      <polygon points="18,36 62,36 82,50 62,64 18,64 36,50" fill="#ffb600" data-emissive="true"/>
    </svg>""",
    "ups_shield": """<svg viewBox="0 0 100 100">
      <path d="M18 16 L82 16 L82 58 C82 76, 50 88, 50 88 C50 88, 18 76, 18 58 Z" fill="#351c15" stroke="#ffb500" stroke-width="6" data-emissive="true"/>
      <text x="50" y="53" font-size="28" fill="#ffb500" data-emissive="true">ups</text>
    </svg>""",
    "rewe_bar": """<svg viewBox="0 0 100 100">
      <rect x="14" y="18" width="18" height="64" fill="#ffffff" data-emissive="true"/>
      <rect x="42" y="30" width="18" height="52" fill="#ffffff" data-emissive="true"/>
      <rect x="70" y="44" width="16" height="38" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "edeka_e": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="10" fill="#003b7e" data-emissive="false"/>
      <polygon points="24,20 78,20 74,34 40,34 40,44 68,44 64,57 40,57 40,67 76,67 72,81 24,81" fill="#ffed00" data-emissive="true"/>
    </svg>""",
    "aldi_a": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="12" fill="#0078c1" stroke="#f28500" stroke-width="6" data-emissive="false"/>
      <rect x="20" y="24" width="60" height="10" fill="#ffffff" data-emissive="true"/>
      <rect x="20" y="45" width="60" height="10" fill="#ffffff" data-emissive="true"/>
      <rect x="20" y="66" width="60" height="10" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "lidl_disc": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#fff000" stroke="#e30613" stroke-width="7" data-emissive="true"/>
      <text x="50" y="54" font-size="38" fill="#0050aa" data-emissive="true">L</text>
    </svg>""",
    "penny_dot": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#ffe000" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <text x="50" y="54" font-size="42" fill="#ce1126" data-emissive="true">P</text>
    </svg>""",
    "netto_ribbon": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#ffd500" stroke="#ce1126" stroke-width="7" data-emissive="true"/>
      <rect x="10" y="38" width="80" height="24" fill="#ce1126" data-emissive="true"/>
      <text x="50" y="52" font-size="34" fill="#ffffff" data-emissive="true">N</text>
    </svg>""",
    "netto_scottie": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="10" fill="#f8d200" stroke="#141414" stroke-width="5" data-emissive="false"/>
      <polygon points="22,68 28,44 42,44 50,32 62,32 64,22 74,28 70,42 78,52 72,68 62,68 62,56 36,56 36,68" fill="#141414" data-emissive="true"/>
    </svg>""",
    "kaufland_sq": """<svg viewBox="0 0 100 100">
      <rect x="10" y="10" width="80" height="80" fill="#e30613" data-emissive="true"/>
      <rect x="20" y="20" width="26" height="26" fill="#ffffff" data-emissive="true"/>
      <polygon points="54,20 80,20 54,46" fill="#ffffff" data-emissive="true"/>
      <rect x="20" y="54" width="26" height="26" fill="#ffffff" data-emissive="true"/>
      <polygon points="54,54 80,80 54,80" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "dm_wave": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="48" rx="42" ry="32" fill="#ffffff" stroke="#002664" stroke-width="4" data-emissive="false"/>
      <path d="M16 74 Q50 58 84 74" fill="none" stroke="#d10074" stroke-width="7" data-emissive="true"/>
      <text x="50" y="48" font-size="34" fill="#002664" data-emissive="true">dm</text>
    </svg>""",
    "rossmann_dot": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#c8102e" data-emissive="true"/>
      <path d="M36 70 L36 30 L56 30 C68 30, 68 50, 54 50 L68 70" fill="none" stroke="#ffffff" stroke-width="8" data-emissive="true"/>
    </svg>""",
    "mueller_flower": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="24" r="14" fill="#ffffff" data-emissive="true"/>
      <circle cx="74" cy="42" r="14" fill="#ffffff" data-emissive="true"/>
      <circle cx="65" cy="72" r="14" fill="#ffffff" data-emissive="true"/>
      <circle cx="35" cy="72" r="14" fill="#ffffff" data-emissive="true"/>
      <circle cx="26" cy="42" r="14" fill="#ffffff" data-emissive="true"/>
      <circle cx="50" cy="50" r="14" fill="#f68622" data-emissive="true"/>
    </svg>""",
    "obi_beaver": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="14" fill="#ee7203" stroke="#ffffff" stroke-width="4" data-emissive="false"/>
      <circle cx="50" cy="50" r="28" fill="none" stroke="#ffffff" stroke-width="11" data-emissive="true"/>
    </svg>""",
    "bauhaus_houses": """<svg viewBox="0 0 100 100">
      <polygon points="10,50 32,26 54,50 54,82 10,82" fill="#ffffff" data-emissive="true"/>
      <polygon points="46,50 68,26 90,50 90,82 46,82" fill="#d61822" stroke="#ffffff" stroke-width="4" data-emissive="true"/>
    </svg>""",
    "hornbach_h": """<svg viewBox="0 0 100 100">
      <rect x="10" y="10" width="80" height="80" fill="#181818" stroke="#ffffff" stroke-width="4" data-emissive="false"/>
      <polygon points="22,22 38,22 38,44 62,44 62,22 78,22 78,78 62,78 62,56 38,56 38,78 22,78" fill="#ec6210" data-emissive="true"/>
    </svg>""",
    "toom_t": """<svg viewBox="0 0 100 100">
      <rect x="10" y="10" width="80" height="80" rx="10" fill="#d8122a" stroke="#ffffff" stroke-width="4" data-emissive="false"/>
      <rect x="22" y="24" width="56" height="14" fill="#ffffff" data-emissive="true"/>
      <rect x="42" y="24" width="16" height="54" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "hagebau_roof": """<svg viewBox="0 0 100 100">
      <polygon points="50,14 90,48 76,48 76,84 24,84 24,48 10,48" fill="#e01c22" stroke="#ffd600" stroke-width="5" data-emissive="true"/>
      <rect x="40" y="54" width="20" height="30" fill="#ffd600" data-emissive="true"/>
    </svg>""",
    "mediamarkt_swirl": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="38" fill="none" stroke="#ffffff" stroke-width="9" data-emissive="true"/>
      <circle cx="50" cy="50" r="21" fill="none" stroke="#ffffff" stroke-width="7" data-emissive="true"/>
      <circle cx="50" cy="50" r="7" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "saturn_ring": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="24" fill="#eb6610" data-emissive="true"/>
      <ellipse cx="50" cy="50" rx="44" ry="14" fill="none" stroke="#ffffff" stroke-width="6" data-emissive="true"/>
    </svg>""",
    "telekom_t": """<svg viewBox="0 0 100 100">
      <rect x="18" y="20" width="64" height="14" fill="#ffffff" data-emissive="true"/>
      <rect x="42" y="20" width="16" height="62" fill="#ffffff" data-emissive="true"/>
      <rect x="18" y="46" width="12" height="12" fill="#ffffff" data-emissive="true"/>
      <rect x="70" y="46" width="12" height="12" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "vodafone_q": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#ffffff" data-emissive="true"/>
      <circle cx="50" cy="54" r="18" fill="#e60000" data-emissive="false"/>
      <path d="M52 22 C66 22, 66 44, 52 46" fill="none" stroke="#e60000" stroke-width="10" data-emissive="false"/>
    </svg>""",
    "o2_bubble": """<svg viewBox="0 0 100 100">
      <circle cx="48" cy="52" r="34" fill="none" stroke="#00a8e8" stroke-width="9" data-emissive="true"/>
      <circle cx="76" cy="28" r="10" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "apple_bite": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="56" r="28" fill="#ffffff" data-emissive="true"/>
      <ellipse cx="56" cy="22" rx="8" ry="12" fill="#ffffff" data-emissive="true"/>
      <circle cx="76" cy="52" r="12" fill="#1c1e22" data-emissive="false"/>
    </svg>""",
    "ikea_oval": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="50" rx="44" ry="28" fill="#ffdb00" stroke="#0058a3" stroke-width="4" data-emissive="true"/>
      <text x="50" y="52" font-size="24" fill="#0058a3" data-emissive="true">IKEA</text>
    </svg>""",
    "xxx_chair": """<svg viewBox="0 0 100 100">
      <polygon points="32,14 68,14 68,48 80,58 76,86 64,86 64,62 36,62 36,86 24,86 20,58 32,48" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "mcd_m": """<svg viewBox="0 0 100 100">
      <path d="M16 82 C16 20, 44 20, 48 64 C52 20, 84 20, 84 82" fill="none" stroke="#ffcc00" stroke-width="11" data-emissive="true"/>
    </svg>""",
    "bk_bun": """<svg viewBox="0 0 100 100">
      <path d="M16 42 C16 14, 84 14, 84 42 Z" fill="#ffb220" data-emissive="true"/>
      <rect x="14" y="46" width="72" height="12" rx="4" fill="#dc2a18" data-emissive="true"/>
      <path d="M16 62 L84 62 C84 86, 16 86, 16 62 Z" fill="#ffb220" data-emissive="true"/>
    </svg>""",
    "subway_arrows": """<svg viewBox="0 0 100 100">
      <polygon points="12,34 62,34 62,22 88,42 62,62 62,50 12,50" fill="#ffce00" data-emissive="true"/>
      <polygon points="88,60 38,60 38,48 12,68 38,88 38,76 88,76" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "starbucks_cup": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#00704a" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <polygon points="50,20 58,42 82,42 63,56 70,78 50,64 30,78 37,56 18,42 42,42" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "dominos_tile": """<svg viewBox="0 0 100 100">
      <polygon points="50,8 92,50 50,92 8,50" fill="#006491" stroke="#ffffff" stroke-width="4" data-emissive="true"/>
      <polygon points="50,50 92,50 50,92" fill="#e31837" data-emissive="true"/>
      <circle cx="50" cy="34" r="6" fill="#ffffff" data-emissive="true"/>
      <circle cx="42" cy="64" r="5" fill="#ffffff" data-emissive="true"/>
      <circle cx="58" cy="64" r="5" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "pizzahut_roof": """<svg viewBox="0 0 100 100">
      <polygon points="12,66 36,36 64,36 88,66" fill="#da1822" data-emissive="true"/>
      <rect x="8" y="66" width="84" height="10" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "aral_diamond": """<svg viewBox="0 0 100 100">
      <polygon points="50,6 94,50 50,94 6,50" fill="#00489a" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <text x="50" y="54" font-size="38" fill="#ffffff" data-emissive="true">A</text>
    </svg>""",
    "shell_pecten": """<svg viewBox="0 0 100 100">
      <polygon points="32,84 12,42 26,18 50,12 74,18 88,42 68,84" fill="#fbce07" stroke="#da161c" stroke-width="6" data-emissive="true"/>
      <line x1="50" y1="80" x2="26" y2="26" stroke="#da161c" stroke-width="4" data-emissive="true"/>
      <line x1="50" y1="80" x2="50" y2="20" stroke="#da161c" stroke-width="4" data-emissive="true"/>
      <line x1="50" y1="80" x2="74" y2="26" stroke="#da161c" stroke-width="4" data-emissive="true"/>
    </svg>""",
    "esso_oval": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="50" rx="44" ry="30" fill="#ffffff" stroke="#e01822" stroke-width="6" data-emissive="true"/>
      <text x="50" y="53" font-size="36" fill="#0c3680" data-emissive="true">E</text>
    </svg>""",
    "total_te": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#ffffff" data-emissive="true"/>
      <path d="M18 46 C24 18, 76 18, 82 46" fill="none" stroke="#e02024" stroke-width="9" data-emissive="true"/>
      <path d="M18 54 C24 82, 76 82, 82 54" fill="none" stroke="#0072bc" stroke-width="9" data-emissive="true"/>
      <text x="50" y="53" font-size="34" fill="#e02024" data-emissive="true">T</text>
    </svg>""",
    "jet_wing": """<svg viewBox="0 0 100 100">
      <polygon points="18,22 92,22 80,78 8,78" fill="#10307c" stroke="#ffffff" stroke-width="4" data-emissive="true"/>
      <text x="50" y="53" font-size="36" fill="#fcd00a" data-emissive="true">J</text>
    </svg>""",
    "avia_a": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#d41620" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <polygon points="50,18 76,78 60,78 54,64 46,64 40,78 24,78" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "star_fuel": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#e41c24" stroke="#ffffff" stroke-width="4" data-emissive="true"/>
      <polygon points="50,16 59,40 84,40 64,55 72,80 50,65 28,80 36,55 16,40 41,40" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "orlen_eagle": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="12" fill="#dc1420" data-emissive="false"/>
      <polygon points="20,66 36,30 74,24 58,44 82,50 48,68" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "hem_h": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#008040" stroke="#ffd600" stroke-width="6" data-emissive="true"/>
      <text x="50" y="53" font-size="38" fill="#ffffff" data-emissive="true">H</text>
    </svg>""",
    "q1_badge": """<svg viewBox="0 0 100 100">
      <rect x="10" y="10" width="80" height="80" rx="14" fill="#16307c" stroke="#e41e24" stroke-width="6" data-emissive="true"/>
      <text x="50" y="53" font-size="34" fill="#ffffff" data-emissive="true">Q1</text>
    </svg>""",
    "oil_drop": """<svg viewBox="0 0 100 100">
      <path d="M50 12 C74 44, 80 62, 74 74 C66 88, 34 88, 26 74 C20 62, 26 44, 50 12 Z" fill="#ffffff" stroke="#003886" stroke-width="6" data-emissive="true"/>
    </svg>""",
    "agip_dog": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="10" fill="#ffd000" stroke="#18181c" stroke-width="5" data-emissive="true"/>
      <polygon points="22,68 32,42 54,42 64,28 76,34 68,50 78,68 64,68 58,56 36,56 30,68" fill="#18181c" data-emissive="true"/>
      <polygon points="74,34 90,26 84,38" fill="#e01822" data-emissive="true"/>
    </svg>""",
    "raiffeisen_cross": """<svg viewBox="0 0 100 100">
      <rect x="8" y="8" width="84" height="84" rx="10" fill="#005c3e" stroke="#ffd600" stroke-width="5" data-emissive="false"/>
      <polygon points="22,32 50,52 78,32 82,42 56,60 74,78 62,82 50,66 38,82 26,78 44,60 18,42" fill="#ffd600" data-emissive="true"/>
    </svg>""",
    "vw_roundel": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#001e50" stroke="#ffffff" stroke-width="7" data-emissive="true"/>
      <polyline points="26,26 50,76 74,26" fill="none" stroke="#ffffff" stroke-width="7" data-emissive="true"/>
      <polyline points="34,24 50,52 66,24" fill="none" stroke="#ffffff" stroke-width="6" data-emissive="true"/>
    </svg>""",
    "audi_rings": """<svg viewBox="0 0 100 100">
      <circle cx="23" cy="50" r="14" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <circle cx="41" cy="50" r="14" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <circle cx="59" cy="50" r="14" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <circle cx="77" cy="50" r="14" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
    </svg>""",
    "bmw_roundel": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#1c2026" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <circle cx="50" cy="50" r="28" fill="#ffffff" data-emissive="true"/>
      <path d="M50 50 L50 22 A28 28 0 0 0 22 50 Z" fill="#0066b1" data-emissive="true"/>
      <rect x="22" y="22" width="28" height="28" fill="#0066b1" data-emissive="true"/>
      <rect x="50" y="50" width="28" height="28" fill="#0066b1" data-emissive="true"/>
    </svg>""",
    "mercedes_star": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="none" stroke="#d8dde4" stroke-width="6" data-emissive="true"/>
      <polygon points="50,12 56,46 84,68 50,54 16,68 44,46" fill="#d8dde4" data-emissive="true"/>
    </svg>""",
    "opel_blitz": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="36" fill="none" stroke="#16181c" stroke-width="7" data-emissive="true"/>
      <polygon points="10,46 56,42 46,54 90,54 44,58 54,46" fill="#16181c" data-emissive="true"/>
    </svg>""",
    "renault_diamond": """<svg viewBox="0 0 100 100">
      <polygon points="50,10 82,50 50,90 18,50" fill="none" stroke="#16181c" stroke-width="8" data-emissive="true"/>
      <polygon points="50,26 68,50 50,74 32,50" fill="none" stroke="#16181c" stroke-width="5" data-emissive="true"/>
    </svg>""",
    "ford_oval": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="50" rx="44" ry="26" fill="#003478" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <text x="50" y="52" font-size="24" fill="#ffffff" data-emissive="true">Ford</text>
    </svg>""",
    "toyota_oval": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="50" rx="42" ry="28" fill="none" stroke="#ffffff" stroke-width="6" data-emissive="true"/>
      <ellipse cx="50" cy="50" rx="14" ry="28" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
      <ellipse cx="50" cy="36" rx="28" ry="11" fill="none" stroke="#ffffff" stroke-width="5" data-emissive="true"/>
    </svg>""",
    "hyundai_h": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="50" rx="42" ry="26" fill="none" stroke="#ffffff" stroke-width="6" data-emissive="true"/>
      <polygon points="30,34 40,34 36,66 26,66" fill="#ffffff" data-emissive="true"/>
      <polygon points="62,34 72,34 68,66 58,66" fill="#ffffff" data-emissive="true"/>
      <polygon points="32,48 66,44 64,54 30,58" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "skoda_arrow": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="none" stroke="#ffffff" stroke-width="6" data-emissive="true"/>
      <polygon points="22,52 78,42 56,64 26,62" fill="#ffffff" data-emissive="true"/>
      <circle cx="56" cy="40" r="6" fill="#ffffff" data-emissive="true"/>
    </svg>""",
    "porsche_crest": """<svg viewBox="0 0 100 100">
      <path d="M20 14 L80 14 L80 56 C80 76, 50 88, 50 88 C50 88, 20 76, 20 56 Z" fill="#d4af37" stroke="#f8f4e8" stroke-width="4" data-emissive="true"/>
      <rect x="34" y="34" width="32" height="28" fill="#c8102e" data-emissive="true"/>
    </svg>""",
    "adac_box": """<svg viewBox="0 0 100 100">
      <rect x="8" y="20" width="84" height="60" rx="8" fill="#ffcc00" stroke="#141418" stroke-width="6" data-emissive="true"/>
      <text x="50" y="52" font-size="24" fill="#141418" data-emissive="true">ADAC</text>
    </svg>""",
    "pretzel": """<svg viewBox="0 0 100 100">
      <ellipse cx="33" cy="50" rx="22" ry="26" fill="none" stroke="#daa520" stroke-width="7" data-emissive="false"/>
      <ellipse cx="67" cy="50" rx="22" ry="26" fill="none" stroke="#daa520" stroke-width="7" data-emissive="false"/>
      <line x1="22" y1="74" x2="78" y2="26" stroke="#daa520" stroke-width="7" data-emissive="false"/>
      <line x1="78" y1="74" x2="22" y2="26" stroke="#daa520" stroke-width="7" data-emissive="false"/>
    </svg>""",
    "metzgerei_crest": """<svg viewBox="0 0 100 100">
      <polygon points="16,14 84,14 84,58 50,88 16,58" fill="#daac3a" stroke="#fcf4e4" stroke-width="4" data-emissive="false"/>
      <text x="50" y="50" font-size="36" fill="#74161e" data-emissive="false">M</text>
    </svg>""",
    "hanging_crest": """<svg viewBox="0 0 100 100">
      <polygon points="16,14 84,14 84,58 50,88 16,58" fill="#d6a838" stroke="#fcf4dc" stroke-width="4" data-emissive="false"/>
      <text x="50" y="50" font-size="36" fill="#1a3e28" data-emissive="false">G</text>
    </svg>""",
    "beer_stein": """<svg viewBox="0 0 100 100">
      <rect x="14" y="14" width="72" height="72" rx="12" fill="#0080c8" stroke="#ffffff" stroke-width="4" data-emissive="false"/>
      <polygon points="50,22 76,50 50,78 24,50" fill="#ffffff" data-emissive="false"/>
    </svg>""",
    "flame_badge": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#daa520" data-emissive="true"/>
      <path d="M50 18 C68 40, 74 58, 66 72 C58 84, 42 84, 34 72 C26 58, 34 40, 50 18 Z" fill="#1c482a" data-emissive="false"/>
    </svg>""",
    "scissors": """<svg viewBox="0 0 100 100">
      <circle cx="28" cy="70" r="14" fill="none" stroke="#ccae6c" stroke-width="6" data-emissive="false"/>
      <circle cx="72" cy="70" r="14" fill="none" stroke="#ccae6c" stroke-width="6" data-emissive="false"/>
      <line x1="36" y1="60" x2="74" y2="18" stroke="#f8f2e6" stroke-width="6" data-emissive="false"/>
      <line x1="64" y1="60" x2="26" y2="18" stroke="#f8f2e6" stroke-width="6" data-emissive="false"/>
    </svg>""",
    "flower": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="24" r="14" fill="#e88694" data-emissive="false"/>
      <circle cx="74" cy="44" r="14" fill="#e88694" data-emissive="false"/>
      <circle cx="64" cy="72" r="14" fill="#e88694" data-emissive="false"/>
      <circle cx="36" cy="72" r="14" fill="#e88694" data-emissive="false"/>
      <circle cx="26" cy="44" r="14" fill="#e88694" data-emissive="false"/>
      <circle cx="50" cy="50" r="12" fill="#d4af37" data-emissive="false"/>
    </svg>""",
    "glasses": """<svg viewBox="0 0 100 100">
      <circle cx="28" cy="54" r="18" fill="none" stroke="#00723e" stroke-width="6" data-emissive="true"/>
      <circle cx="72" cy="54" r="18" fill="none" stroke="#00723e" stroke-width="6" data-emissive="true"/>
      <line x1="46" y1="52" x2="54" y2="52" stroke="#00723e" stroke-width="6" data-emissive="true"/>
    </svg>""",
    "book": """<svg viewBox="0 0 100 100">
      <polygon points="12,24 48,30 48,78 12,72" fill="#ffffff" stroke="#d6ac3e" stroke-width="4" data-emissive="false"/>
      <polygon points="88,24 52,30 52,78 88,72" fill="#ffffff" stroke="#d6ac3e" stroke-width="4" data-emissive="false"/>
    </svg>""",
    "ice_cream": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="34" r="22" fill="#f8d46c" data-emissive="true"/>
      <polygon points="32,46 68,46 50,88" fill="#fff8ec" data-emissive="true"/>
    </svg>""",
    "medical_cross": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#b49448" stroke="#162a44" stroke-width="4" data-emissive="false"/>
      <rect x="26" y="42" width="48" height="16" fill="#162a44" data-emissive="false"/>
      <rect x="42" y="26" width="16" height="48" fill="#162a44" data-emissive="false"/>
    </svg>""",
    "scales_justice": """<svg viewBox="0 0 100 100">
      <line x1="50" y1="16" x2="50" y2="82" stroke="#927630" stroke-width="6" data-emissive="false"/>
      <line x1="20" y1="30" x2="80" y2="30" stroke="#927630" stroke-width="5" data-emissive="false"/>
      <polygon points="20,30 12,54 28,54" fill="none" stroke="#1c1e22" stroke-width="4" data-emissive="false"/>
      <polygon points="80,30 72,54 88,54" fill="none" stroke="#1c1e22" stroke-width="4" data-emissive="false"/>
      <rect x="34" y="78" width="32" height="8" fill="#927630" data-emissive="false"/>
    </svg>""",
    "wrench_gear": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="32" fill="none" stroke="#e08018" stroke-width="10" data-emissive="true"/>
      <circle cx="50" cy="50" r="12" fill="#f8f8f4" data-emissive="true"/>
      <line x1="20" y1="80" x2="80" y2="20" stroke="#ffffff" stroke-width="10" data-emissive="true"/>
    </svg>""",
    "wine_glass": """<svg viewBox="0 0 100 100">
      <path d="M30 18 L70 18 C70 46, 56 54, 50 54 C44 54, 30 46, 30 18 Z" fill="#d4af37" data-emissive="false"/>
      <line x1="50" y1="54" x2="50" y2="82" stroke="#d4af37" stroke-width="6" data-emissive="false"/>
      <rect x="34" y="80" width="32" height="6" fill="#d4af37" data-emissive="false"/>
    </svg>""",
    "shoe_mark": """<svg viewBox="0 0 100 100">
      <path d="M16 66 L26 36 L44 36 L58 56 L84 60 L84 72 L16 72 Z" fill="#d0ac5c" data-emissive="false"/>
    </svg>""",
    "needle_thread": """<svg viewBox="0 0 100 100">
      <line x1="22" y1="78" x2="78" y2="22" stroke="#d4af37" stroke-width="6" data-emissive="false"/>
      <path d="M70 28 C88 44, 24 64, 54 84" fill="none" stroke="#faf4e8" stroke-width="4" data-emissive="false"/>
    </svg>""",
    "coffee_cup": """<svg viewBox="0 0 100 100">
      <path d="M22 36 L72 36 L66 78 L28 78 Z" fill="#d8ae48" data-emissive="true"/>
      <circle cx="74" cy="52" r="10" fill="none" stroke="#d8ae48" stroke-width="5" data-emissive="true"/>
    </svg>""",
    "kiosk_star": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#f2b822" data-emissive="true"/>
      <text x="50" y="53" font-size="34" fill="#18426c" data-emissive="true">K</text>
    </svg>""",
    "paw_print": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="64" rx="22" ry="18" fill="#ffd600" data-emissive="true"/>
      <circle cx="24" cy="40" r="9" fill="#ffd600" data-emissive="true"/>
      <circle cx="41" cy="26" r="9" fill="#ffd600" data-emissive="true"/>
      <circle cx="59" cy="26" r="9" fill="#ffd600" data-emissive="true"/>
      <circle cx="76" cy="40" r="9" fill="#ffd600" data-emissive="true"/>
    </svg>""",
    "croissant": """<svg viewBox="0 0 100 100">
      <ellipse cx="50" cy="52" rx="36" ry="20" fill="#d6ae3e" data-emissive="true"/>
      <line x1="36" y1="34" x2="36" y2="70" stroke="#9c1824" stroke-width="4" data-emissive="false"/>
      <line x1="64" y1="34" x2="64" y2="70" stroke="#9c1824" stroke-width="4" data-emissive="false"/>
    </svg>""",
    "pizza_slice": """<svg viewBox="0 0 100 100">
      <polygon points="18,22 82,22 50,86" fill="#d4af37" stroke="#cc1c22" stroke-width="5" data-emissive="true"/>
      <circle cx="44" cy="40" r="6" fill="#cc1c22" data-emissive="true"/>
      <circle cx="58" cy="48" r="6" fill="#cc1c22" data-emissive="true"/>
    </svg>""",
    "spar_tree": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="42" fill="#ffffff" stroke="#008040" stroke-width="5" data-emissive="true"/>
      <polygon points="50,18 76,68 24,68" fill="#008040" data-emissive="true"/>
      <rect x="44" y="68" width="12" height="14" fill="#008040" data-emissive="true"/>
    </svg>""",
    "carrefour_c": """<svg viewBox="0 0 100 100">
      <polygon points="10,50 48,14 48,86" fill="#e41c24" data-emissive="true"/>
      <polygon points="90,50 52,14 52,86" fill="#004e9e" stroke="#ffffff" stroke-width="3" data-emissive="true"/>
    </svg>""",
    "alnatura_leaf": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#38761d" data-emissive="true"/>
      <path d="M30 68 C30 34, 68 26, 74 26 C72 58, 52 72, 30 68 Z" fill="#e67616" data-emissive="true"/>
    </svg>""",
    "denns_leaf": """<svg viewBox="0 0 100 100">
      <circle cx="50" cy="50" r="40" fill="#f0b222" data-emissive="true"/>
      <path d="M30 68 C30 34, 68 26, 74 26 C72 58, 52 72, 30 68 Z" fill="#2a7030" data-emissive="true"/>
    </svg>""",
    "local_badge": """<svg viewBox="0 0 100 100">
      <rect x="14" y="14" width="72" height="72" rx="14" fill="none" stroke="#d2af69" stroke-width="6" data-emissive="false"/>
      <polygon points="50,24 76,50 50,76 24,50" fill="#d2af69" data-emissive="false"/>
    </svg>""",
}


def _synthesize_brand_svg(brand: dict) -> str:
    """Generate a deterministic brand monogram SVG for any emblem without a hand-authored SVG."""
    bg = brand.get("accent_rgb") or brand["fg_rgb"]
    fg = brand["bg_rgb"]
    if bg == fg:
        bg = brand["fg_rgb"]
    # Keep monogram concise (1-2 chars)
    title = str(brand["title"]).strip()
    words = [w for w in re.split(r"[\s.&-]+", title) if w]
    if len(words) >= 2 and len(words[0]) > 1:
        mono = (words[0][0] + words[1][0]).upper()
    else:
        mono = title[:2].upper() if len(title) >= 2 and title[:2].isalpha() else title[:1].upper()
    bg_hex = _rgb_hex(bg)
    fg_hex = _rgb_hex(fg)
    border_hex = _rgb_hex(brand.get("border_rgb") or brand["fg_rgb"])
    em_str = "true" if brand.get("illuminated", True) else "false"
    group = brand.get("category_group", "retail")
    if group in ("bank", "hotel"):
        return (
            f'<svg viewBox="0 0 100 100">'
            f'<rect x="10" y="10" width="80" height="80" rx="12" fill="{bg_hex}" stroke="{border_hex}" stroke-width="5" data-emissive="{em_str}"/>'
            f'<text x="50" y="53" font-size="34" fill="{fg_hex}" data-emissive="{em_str}">{mono}</text>'
            f'</svg>'
        )
    if group == "fuel":
        return (
            f'<svg viewBox="0 0 100 100">'
            f'<polygon points="50,8 92,50 50,92 8,50" fill="{bg_hex}" stroke="{border_hex}" stroke-width="5" data-emissive="{em_str}"/>'
            f'<text x="50" y="53" font-size="32" fill="{fg_hex}" data-emissive="{em_str}">{mono}</text>'
            f'</svg>'
        )
    return (
        f'<svg viewBox="0 0 100 100">'
        f'<circle cx="50" cy="50" r="41" fill="{bg_hex}" stroke="{border_hex}" stroke-width="5" data-emissive="{em_str}"/>'
        f'<text x="50" y="53" font-size="34" fill="{fg_hex}" data-emissive="{em_str}">{mono}</text>'
        f'</svg>'
    )


def build_brand_logos() -> dict:
    with open(BRANDS_JSON, "r", encoding="utf-8") as fh:
        brands_data = json.load(fh)

    emblems: dict[str, list[dict]] = {}
    brands_map: dict[str, str] = {}

    # Compile all hand-authored SVGs first
    for emb_key, svg_xml in sorted(SVG_EMBLEMS.items()):
        emblems[emb_key] = compile_svg_xml(svg_xml)

    # Ensure every brand in brands_eu.json resolves to a compiled emblem
    for brand in brands_data["brands"]:
        b_key = brand["key"]
        emb_key = brand.get("emblem") or b_key
        if emb_key == "none":
            emb_key = "local_badge"
        brands_map[b_key] = emb_key
        if emb_key not in emblems:
            emblems[emb_key] = compile_svg_xml(_synthesize_brand_svg(brand))

    return {
        "version": 1,
        "emblems": emblems,
        "brands": brands_map,
    }


def main() -> int:
    payload = build_brand_logos()
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"Compiled {len(payload['emblems'])} emblems covering {len(payload['brands'])} brands -> {OUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
