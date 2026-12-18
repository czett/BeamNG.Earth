#!/usr/bin/env python3
"""Render regional HTML/CSS poster packs into 2048x2048 BC1/DXT1 DDS atlases.

Reads `tools/poster_gen/regions/<region>.html` (each containing 24 `.ad-landscape`
512x256 cards in the top 2048x1536 [4x6 grid] and 8 `.ad-portrait` 256x512 cards in
the bottom 2048x512 [8x1 row]), runs a strict headless-Chrome JS DOM overflow/clipping
and currency-wrap audit, verifies installed system fonts for all scripts, applies
subtle per-slot physical paper/print weathering, packs into
`mod/beamng_earth/art/earth/posters/bne_posters_<region>_b.dds` (2048x2048 BC1/DXT1
with Lanczos mipmaps) plus a shared 1024x1024 emissive backlight mask
`bne_posters_e.dds`, and writes 32-ad contact-sheet PNGs to
`/tmp/poster_previews/<region>.png`.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
REGIONS_DIR = REPO_ROOT / "tools" / "poster_gen" / "regions"
OUT_DDS_DIR = REPO_ROOT / "mod" / "beamng_earth" / "art" / "earth" / "posters"
PREVIEW_DIR = Path("/tmp/poster_previews")

ATLAS_SIZE = 2048
LANDSCAPE_COLS = 4
LANDSCAPE_ROWS = 6
LANDSCAPE_W = 512
LANDSCAPE_H = 256
LANDSCAPE_COUNT = LANDSCAPE_COLS * LANDSCAPE_ROWS  # 24

PORTRAIT_COLS = 8
PORTRAIT_ROWS = 1
PORTRAIT_W = 256
PORTRAIT_H = 512
PORTRAIT_COUNT = PORTRAIT_COLS * PORTRAIT_ROWS  # 8

TOTAL_SLOTS = LANDSCAPE_COUNT + PORTRAIT_COUNT  # 32

REQUIRED_FONT_LANGS = ("en", "de", "bg", "kk", "uz", "ar", "ja", "ko", "zh-tw")

# Injected into a temporary copy of each HTML file during --dump-dom QA audit.
# Checks exact slot counts, slot dimensions/positions, scrollWidth/scrollHeight
# overflow, bounding-rect clipping against the card, and orphan currency wrapping.
_DOM_AUDIT_SCRIPT = r"""
<script>
(function() {
  const issues = [];
  const landscapes = Array.from(document.querySelectorAll('.ad-landscape'));
  const portraits = Array.from(document.querySelectorAll('.ad-portrait'));

  if (landscapes.length !== 24) {
    issues.push({ slot: -1, text: '', reason: `Expected 24 .ad-landscape cards, found ${landscapes.length}` });
  }
  if (portraits.length !== 8) {
    issues.push({ slot: -1, text: '', reason: `Expected 8 .ad-portrait cards, found ${portraits.length}` });
  }

  const allCards = [];
  landscapes.forEach((el, i) => allCards.push({ el, slot: i, kind: 'landscape', ew: 512, eh: 256 }));
  portraits.forEach((el, i) => allCards.push({ el, slot: 24 + i, kind: 'portrait', ew: 256, eh: 512 }));

  const currencyRe = /(\d[\d\s.,]*\s*(?:€|CHF|лв\.|£|\$|¥|₩|NT\$|₸|R\$|DA|DH|SAR|AED|JOD|so'm)|(?:€|CHF|£|\$|¥|₩|NT\$|R\$)\s*\d[\d\s.,]*)/g;

  for (const card of allCards) {
    const { el, slot, kind, ew, eh } = card;
    const cr = el.getBoundingClientRect();
    if (Math.abs(cr.width - ew) > 1.5 || Math.abs(cr.height - eh) > 1.5) {
      issues.push({
        slot,
        text: el.id || kind,
        reason: `Card ${kind} size ${cr.width.toFixed(1)}x${cr.height.toFixed(1)} != ${ew}x${eh}`
      });
    }
    if (cr.left < -1 || cr.top < -1 || cr.right > 2049 || cr.bottom > 2049) {
      issues.push({
        slot,
        text: el.id || kind,
        reason: `Card outside 2048x2048 bounds: [${cr.left.toFixed(1)}, ${cr.top.toFixed(1)}, ${cr.right.toFixed(1)}, ${cr.bottom.toFixed(1)}]`
      });
    }
    if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) {
      issues.push({
        slot,
        text: (el.innerText || '').trim().slice(0, 80),
        reason: `Card self-overflow: scroll=${el.scrollWidth}x${el.scrollHeight} > client=${el.clientWidth}x${el.clientHeight}`
      });
    }

    const descendants = el.querySelectorAll('*');
    for (const child of descendants) {
      const tag = child.tagName.toUpperCase();
      if (tag === 'SVG' || child.closest('svg')) continue;
      if (child.clientWidth > 0 && child.clientHeight > 0) {
        if (child.scrollWidth > child.clientWidth + 1 || child.scrollHeight > child.clientHeight + 1) {
          issues.push({
            slot,
            text: (child.innerText || child.textContent || '').trim().slice(0, 80),
            reason: `Child <${tag.toLowerCase()}> overflow: scroll=${child.scrollWidth}x${child.scrollHeight} > client=${child.clientWidth}x${child.clientHeight}`
          });
        }
      }
      // Check leaf/text-bearing nodes against card bounds
      const hasDirectText = Array.from(child.childNodes).some(n => n.nodeType === 3 && n.textContent.trim().length > 0);
      if (hasDirectText) {
        const r = child.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          if (r.left < cr.left - 2 || r.top < cr.top - 2 || r.right > cr.right + 2 || r.bottom > cr.bottom + 2) {
            issues.push({
              slot,
              text: (child.innerText || child.textContent || '').trim().slice(0, 80),
              reason: `Text element clipped by card bounds (elem=[${r.left.toFixed(1)},${r.top.toFixed(1)},${r.right.toFixed(1)},${r.bottom.toFixed(1)}] card=[${cr.left.toFixed(1)},${cr.top.toFixed(1)},${cr.right.toFixed(1)},${cr.bottom.toFixed(1)}])`
            });
          }
        }
      }
    }

    // Check currency symbol orphan line-wrapping via Range.getClientRects()
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null);
    let node;
    while ((node = walker.nextNode())) {
      const txt = node.textContent;
      if (!txt || !txt.trim()) continue;
      if (txt.includes('\uFFFD')) {
        issues.push({ slot, text: txt.trim().slice(0, 80), reason: 'Unicode replacement character (U+FFFD) found' });
      }
      currencyRe.lastIndex = 0;
      let m;
      while ((m = currencyRe.exec(txt)) !== null) {
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        const rects = Array.from(range.getClientRects()).filter(r => r.width > 0.5 && r.height > 0.5);
        if (rects.length > 1) {
          const top0 = rects[0].top;
          if (rects.some(r => Math.abs(r.top - top0) > 4)) {
            issues.push({
              slot,
              text: m[0],
              reason: `Currency price wrapped across lines (${rects.length} line rects)`
            });
          }
        }
      }
    }
  }

  const marker = document.createElement('div');
  marker.id = '__qa_audit_result__';
  marker.setAttribute('data-issues', JSON.stringify(issues));
  document.body.appendChild(marker);
})();
</script>
"""


def find_chrome_binary() -> str:
    """Locate an installed Chrome/Chromium binary on the host."""
    candidates = [
        "/opt/google/chrome/chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("No Chrome/Chromium binary found on host.")


def verify_system_fonts() -> None:
    """Verify installed system fonts (fc-list) for all required scripts."""
    fc_list = shutil.which("fc-list")
    if not fc_list:
        raise RuntimeError("fc-list not found; cannot verify system fonts.")
    missing = []
    for lang in REQUIRED_FONT_LANGS:
        res = subprocess.run([fc_list, f":lang={lang}"], capture_output=True, text=True, timeout=10)
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if not lines:
            missing.append(lang)
    if missing:
        raise RuntimeError(f"Missing system fonts for required script(s): {', '.join(missing)}")


def run_dom_audit(chrome_bin: str, html_path: Path, region: str) -> None:
    """Run headless-Chrome JS DOM audit on all 32 cards; raise on any overflow or currency wrap."""
    raw_html = html_path.read_text(encoding="utf-8")
    if "\ufffd" in raw_html:
        raise RuntimeError(f"[{region}] HTML contains Unicode replacement character U+FFFD.")

    if "</body>" in raw_html:
        audited_html = raw_html.replace("</body>", f"{_DOM_AUDIT_SCRIPT}\n</body>")
    else:
        audited_html = raw_html + _DOM_AUDIT_SCRIPT

    with tempfile.NamedTemporaryFile(suffix=".html", mode="w", encoding="utf-8", delete=False) as tmp:
        tmp.write(audited_html)
        tmp_html = Path(tmp.name)

    try:
        cmd = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--window-size={ATLAS_SIZE},{ATLAS_SIZE}",
            "--virtual-time-budget=1500",
            "--dump-dom",
            tmp_html.resolve().as_uri(),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise RuntimeError(f"[{region}] Chrome DOM audit failed (rc={res.returncode}): {res.stderr.strip()}")
        m = re.search(r'id="__qa_audit_result__"\s+data-issues="([^"]*)"', res.stdout)
        if not m:
            raise RuntimeError(f"[{region}] DOM audit marker missing from Chrome output.")
        issues = json.loads(html_lib.unescape(m.group(1)))
        if issues:
            lines = [f"[{region}] DOM QA audit failed with {len(issues)} issue(s):"]
            for iss in issues[:20]:
                lines.append(f"  - slot {iss['slot']}: {iss['reason']} | text={iss['text']!r}")
            if len(issues) > 20:
                lines.append(f"  ... and {len(issues) - 20} more")
            raise RuntimeError("\n".join(lines))
    finally:
        tmp_html.unlink(missing_ok=True)


def render_html_to_png(chrome_bin: str, html_path: Path, png_path: Path) -> None:
    """Render a 2048x2048 HTML file to PNG using headless Chrome."""
    cmd = [
        chrome_bin,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        f"--window-size={ATLAS_SIZE},{ATLAS_SIZE}",
        f"--screenshot={png_path}",
        html_path.resolve().as_uri(),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0 or not png_path.exists():
        raise RuntimeError(
            f"Chrome render failed for {html_path.name} (rc={res.returncode}): {res.stderr.strip()}"
        )


def _slot_rect(slot: int) -> tuple[int, int, int, int]:
    """Return `(x0, y0, w, h)` in the 2048x2048 atlas for slot 0..31."""
    if slot < LANDSCAPE_COUNT:
        col = slot % LANDSCAPE_COLS
        row = slot // LANDSCAPE_COLS
        return (col * LANDSCAPE_W, row * LANDSCAPE_H, LANDSCAPE_W, LANDSCAPE_H)
    pidx = slot - LANDSCAPE_COUNT
    return (pidx * PORTRAIT_W, LANDSCAPE_ROWS * LANDSCAPE_H, PORTRAIT_W, PORTRAIT_H)


def apply_paper_print_weathering(img: Image.Image, seed: int) -> Image.Image:
    """Apply subtle per-slot physical paper grain, halftone micro-noise, sun-fade, and border seams."""
    rng = np.random.default_rng(seed)
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)

    for slot in range(TOTAL_SLOTS):
        x0, y0, w, h = _slot_rect(slot)
        patch = arr[y0 : y0 + h, x0 : x0 + w]

        # Subtle paper fiber / print grain
        grain = rng.normal(0.0, 2.6, size=(h, w, 1)).astype(np.float32)
        # Per-slot slight sun-fade variation (between 0.92 and 0.96 contrast, +6..9 lift)
        fade_mul = float(rng.uniform(0.92, 0.96))
        fade_lift = float(rng.uniform(6.0, 9.0))
        patch = patch * fade_mul + fade_lift + grain

        # Subtle print-roller micro-variation
        stripe = rng.normal(0.0, 1.0, size=(1, w, 1)).astype(np.float32)
        patch = patch + stripe

        # Subtle halftone dot micro-pattern (2x2 screen)
        yy, xx = np.ogrid[:h, :w]
        halftone = (((xx + yy) & 1) * 1.4 - 0.7).astype(np.float32)[:, :, None]
        patch = patch + halftone

        # Crisp 2px physical paper/frame seam around each slot (prevents mipmap bleed)
        patch[:2, :, :] *= 0.84
        patch[-2:, :, :] *= 0.84
        patch[:, :2, :] *= 0.84
        patch[:, -2:, :] *= 0.84

        arr[y0 : y0 + h, x0 : x0 + w] = patch

    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def encode_dxt1_dds(img: Image.Image, dds_path: Path, mipmaps: int) -> None:
    """Write a BC1/DXT1 DDS with Lanczos mipmaps using ImageMagick."""
    magick_bin = shutil.which("magick") or shutil.which("convert")
    if not magick_bin:
        raise RuntimeError("ImageMagick (magick/convert) not found for DXT1 DDS encoding.")

    dds_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_png = Path(tmp.name)
    try:
        img.save(tmp_png, format="PNG")
        cmd = [
            magick_bin,
            str(tmp_png),
            "-filter",
            "Lanczos",
            "-define",
            "dds:compression=dxt1",
            "-define",
            f"dds:mipmaps={mipmaps}",
            str(dds_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0 or not dds_path.exists():
            raise RuntimeError(f"DDS encode failed for {dds_path.name}: {res.stderr.strip()}")
    finally:
        tmp_png.unlink(missing_ok=True)


def generate_shared_emissive_mask() -> Path:
    """Generate shared 1024x1024 BC1/DXT1 emissive backlight mask (`bne_posters_e.dds`)."""
    size = 1024
    mask = Image.new("RGB", (size, size), (0, 0, 0))
    draw = ImageDraw.Draw(mask)
    # Top 1024x768: 4x6 landscape billboards (256x128 each) -> gentle warm backlight
    for row in range(LANDSCAPE_ROWS):
        for col in range(LANDSCAPE_COLS):
            x0, y0 = col * 256, row * 128
            draw.rectangle([x0 + 2, y0 + 2, x0 + 253, y0 + 125], fill=(52, 50, 46))
    # Bottom 1024x256: 8x1 portrait City-Light vitrines (128x256 each) -> brighter backlight
    for col in range(PORTRAIT_COLS):
        x0, y0 = col * 128, 768
        draw.rectangle([x0 + 2, y0 + 2, x0 + 125, y0 + 253], fill=(78, 76, 70))
    out_e = OUT_DDS_DIR / "bne_posters_e.dds"
    encode_dxt1_dds(mask, out_e, mipmaps=10)
    return out_e


def make_contact_sheet(atlas_img: Image.Image, region: str, out_png: Path) -> None:
    """Create a labeled 32-ad contact-sheet PNG preview of all slots in the atlas."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pad = 12
    header_h = 44
    gap = 8
    # 4 cols of 512x256 landscapes (width = 2048 + 3*gap), 8 cols of 256x512 portraits (width = 2048 + 7*gap)
    w = pad * 2 + 2048 + 7 * gap
    h = header_h + pad * 3 + LANDSCAPE_ROWS * LANDSCAPE_H + (LANDSCAPE_ROWS - 1) * gap + PORTRAIT_H
    sheet = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/google-noto/NotoSans-Bold.ttf", 22)
        tag_font = ImageFont.truetype("/usr/share/fonts/google-noto/NotoSans-Bold.ttf", 14)
    except OSError:
        font = ImageFont.load_default()
        tag_font = ImageFont.load_default()

    draw.text(
        (pad, 10),
        f"Region: {region}  |  24x Landscape 18/1 (512x256, slots 00-23) + 8x Portrait CLP (256x512, slots 24-31)",
        fill=(235, 238, 242),
        font=font,
    )

    for slot in range(TOTAL_SLOTS):
        sx, sy, sw, sh = _slot_rect(slot)
        crop = atlas_img.crop((sx, sy, sx + sw, sy + sh))
        if slot < LANDSCAPE_COUNT:
            col = slot % LANDSCAPE_COLS
            row = slot // LANDSCAPE_COLS
            dx = pad + col * (LANDSCAPE_W + gap)
            dy = header_h + pad + row * (LANDSCAPE_H + gap)
        else:
            pidx = slot - LANDSCAPE_COUNT
            dx = pad + pidx * (PORTRAIT_W + gap)
            dy = header_h + pad * 2 + LANDSCAPE_ROWS * LANDSCAPE_H + (LANDSCAPE_ROWS - 1) * gap
        sheet.paste(crop, (dx, dy))
        draw.rectangle([dx + 4, dy + 4, dx + 32, dy + 24], fill=(0, 0, 0))
        draw.text((dx + 8, dy + 6), f"{slot:02d}", fill=(255, 220, 60), font=tag_font)

    sheet.save(out_png, format="PNG")


def verify_non_blank(img: Image.Image, region: str) -> None:
    """Ensure every slot in the rendered atlas is non-blank and not uniform."""
    arr = np.asarray(img, dtype=np.uint8)
    if arr.std() < 8.0:
        raise RuntimeError(f"Rendered atlas for '{region}' appears blank/uniform (std={arr.std():.2f}).")
    for slot in range(TOTAL_SLOTS):
        x0, y0, w, h = _slot_rect(slot)
        patch = arr[y0 : y0 + h, x0 : x0 + w]
        if patch.std() < 6.0:
            raise RuntimeError(f"[{region}] Slot {slot} appears blank/uniform (std={patch.std():.2f}).")


def process_region(chrome_bin: str, html_path: Path) -> None:
    region = html_path.stem
    run_dom_audit(chrome_bin, html_path, region)

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        raw_png = Path(tmp.name)
    try:
        render_html_to_png(chrome_bin, html_path, raw_png)
        img = Image.open(raw_png).convert("RGB")
        if img.size != (ATLAS_SIZE, ATLAS_SIZE):
            raise RuntimeError(f"[{region}] Expected {ATLAS_SIZE}x{ATLAS_SIZE} PNG, got {img.size}")
        verify_non_blank(img, region)
        seed = sum(ord(c) for c in region) * 1337
        weathered = apply_paper_print_weathering(img, seed=seed)

        dds_path = OUT_DDS_DIR / f"bne_posters_{region}_b.dds"
        encode_dxt1_dds(weathered, dds_path, mipmaps=11)

        preview_path = PREVIEW_DIR / f"{region}.png"
        make_contact_sheet(weathered, region, preview_path)
        print(f"[OK] {region}: DDS -> {dds_path} ({dds_path.stat().st_size // 1024} KB), Preview -> {preview_path}")
    finally:
        raw_png.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render regional poster HTMLs to 2048x2048 BC1 DDS atlases.")
    parser.add_argument("regions", nargs="*", help="Optional region names to render (default: all in regions/).")
    parser.add_argument("--skip-emissive", action="store_true", help="Skip regenerating shared bne_posters_e.dds.")
    args = parser.parse_args()

    verify_system_fonts()
    chrome_bin = find_chrome_binary()
    if args.regions:
        html_files = [REGIONS_DIR / f"{r}.html" for r in args.regions]
    else:
        html_files = sorted(REGIONS_DIR.glob("*.html"))

    if not html_files:
        print(f"No region HTML files found in {REGIONS_DIR}", file=sys.stderr)
        return 1

    for html_path in html_files:
        if not html_path.exists():
            print(f"Missing region file: {html_path}", file=sys.stderr)
            return 1
        process_region(chrome_bin, html_path)

    if not args.skip_emissive:
        out_e = generate_shared_emissive_mask()
        print(f"[OK] shared emissive -> {out_e} ({out_e.stat().st_size // 1024} KB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
