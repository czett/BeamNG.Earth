"""build_facade_trims.py: 2K PBR architectural trim sheet atlas for German 3-zone facades.

Generates a single pooled 2048x2048 PBR trim sheet set in
mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/trims/:
  - bne_facade_trim_b.dds  (BC7 sRGB baseColor, full mip chain)
  - bne_facade_trim_n.dds  (BC7 linear tangent-space normal map, full mip chain)
  - bne_facade_trim_r.dds  (BC7 linear roughness map, full mip chain)

Layout: 8 horizontally tileable 2048x256 bands (V = 0..1 in 0.125 increments):
  0 (y=   0.. 256): Plinth stone / dark clinker / precast concrete ashlar
  1 (y= 256.. 512): Ruhrgebiet red/yellow clinker brick (neutral-warm for vertColor)
  2 (y= 512.. 768): 50s rough plaster (Kratzputz / Rauhputz)
  3 (y= 768..1024): Smooth modern plaster (Glattputz / WDVS)
  4 (y=1024..1280): 70s precast concrete panels (Plattenbau)
  5 (y=1280..1536): Gruenderzeit stucco & cornice profiles
  6 (y=1536..1792): Bavarian timber / wood cladding
  7 (y=1792..2048): Shopfront mullions & transom fascia

Deterministic (seeded PRNG, no external assets). Usage:
    python3 tools/build_facade_trims.py [--out DIR] [--check] [--fast]
"""
import argparse
import os
import sys

import npyfirst  # noqa: F401
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "server"))
import bc7  # noqa: E402

DEFAULT_OUT = os.path.join(
    HERE, "..", "mod", "beamng_earth", "levels", "beamng_earth",
    "art", "shapes", "beamngEarth", "trims",
)
SIZE = 2048
BAND_H = 256
BANDS = 8
NAMES = ("bne_facade_trim_b.dds", "bne_facade_trim_n.dds", "bne_facade_trim_r.dds")


def _tile_noise(rng, h, w, scale_y, scale_x):
    """Smooth horizontally-tileable value noise in [0, 1] of shape (h, w)."""
    gh = max(2, h // scale_y)
    gw = max(2, w // scale_x)
    grid = rng.random((gh, gw), dtype=np.float32)
    # Bilinear upsample with horizontal wrap
    yi = np.linspace(0, gh - 1, h, endpoint=False, dtype=np.float32)
    xi = np.linspace(0, gw, w, endpoint=False, dtype=np.float32)
    y0 = np.floor(yi).astype(np.int32) % gh
    y1 = np.minimum(y0 + 1, gh - 1)
    fy = (yi - np.floor(yi))[:, None]
    x0 = np.floor(xi).astype(np.int32) % gw
    x1 = (x0 + 1) % gw
    fx = (xi - np.floor(xi))[None, :]
    v00 = grid[y0[:, None], x0[None, :]]
    v01 = grid[y0[:, None], x1[None, :]]
    v10 = grid[y1[:, None], x0[None, :]]
    v11 = grid[y1[:, None], x1[None, :]]
    top = v00 * (1.0 - fx) + v01 * fx
    bot = v10 * (1.0 - fx) + v11 * fx
    return top * (1.0 - fy) + bot * fy


def _fbm(rng, h, w, scales=((32, 32, 0.5), (16, 16, 0.3), (4, 4, 0.2))):
    acc = np.zeros((h, w), dtype=np.float32)
    for sy, sx, wt in scales:
        acc += wt * _tile_noise(rng, h, w, sy, sx)
    return acc


def _height_to_normal(height, strength=3.0):
    """Convert a (BAND_H, SIZE) float32 heightfield into tangent-space RGBA uint8."""
    # Horizontal wrap-around, vertical clamp to avoid cross-band bleeding
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * strength
    pad_y = np.pad(height, ((1, 1), (0, 0)), mode="edge")
    dy = (pad_y[2:, :] - pad_y[:-2, :]) * 0.5 * strength
    nx = -dx
    ny = -dy
    nz = np.ones_like(height)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-8)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len
    out = np.empty((height.shape[0], height.shape[1], 4), dtype=np.uint8)
    out[:, :, 0] = np.clip((nx * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 1] = np.clip((ny * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 2] = np.clip((nz * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 3] = 255
    return out


def _band_plinth_stone(rng):
    """Band 0: Plinth ashlar stone / dark clinker / precast base blocks."""
    h, w = BAND_H, SIZE
    rows, cols = 4, 16
    rh, cw = h // rows, w // cols
    yy, xx = np.mgrid[0:h, 0:w]
    row_id = yy // rh
    x_shift = xx + (row_id % 2) * (cw // 2)
    col_id = (x_shift // cw) % cols
    ly = yy % rh
    lx = x_shift % cw

    mortar = (ly < 4) | (ly >= rh - 3) | (lx < 4) | (lx >= cw - 3)
    bevel = np.minimum(np.minimum(ly, rh - 1 - ly), np.minimum(lx, cw - 1 - lx))
    bevel_h = np.clip((bevel - 3) / 6.0, 0.0, 1.0).astype(np.float32)

    block_var = rng.uniform(-0.08, 0.08, size=(rows, cols)).astype(np.float32)
    bvar = block_var[row_id, col_id]
    grain = _fbm(rng, h, w, ((16, 16, 0.45), (8, 8, 0.35), (2, 2, 0.20)))

    height = np.where(mortar, 0.15, 0.55 + 0.30 * bevel_h + 0.15 * grain + bvar * 0.3)
    albedo = np.where(mortar, 0.48, 0.68 + bvar + (grain - 0.5) * 0.14)
    rgb = np.stack([albedo * 0.98, albedo * 0.97, albedo * 0.95], axis=-1)
    rough = np.where(mortar, 0.94, 0.80 + (1.0 - grain) * 0.10)
    return rgb, height, rough, 4.5


def _band_clinker_brick(rng):
    """Band 1: Ruhrgebiet running-bond clinker brick (neutral-warm for vertColor)."""
    h, w = BAND_H, SIZE
    rows, cols = 8, 32
    rh, cw = h // rows, w // cols
    yy, xx = np.mgrid[0:h, 0:w]
    row_id = yy // rh
    x_shift = xx + (row_id % 2) * (cw // 2)
    col_id = (x_shift // cw) % cols
    ly = yy % rh
    lx = x_shift % cw

    mortar = (ly < 3) | (ly >= rh - 2) | (lx < 3) | (lx >= cw - 2)
    bevel = np.minimum(np.minimum(ly, rh - 1 - ly), np.minimum(lx, cw - 1 - lx))
    bevel_h = np.clip((bevel - 2) / 4.0, 0.0, 1.0).astype(np.float32)

    bvar = rng.uniform(-0.09, 0.09, size=(rows, cols)).astype(np.float32)[row_id, col_id]
    grain = _fbm(rng, h, w, ((8, 8, 0.5), (4, 4, 0.3), (2, 2, 0.2)))

    height = np.where(mortar, 0.10, 0.60 + 0.28 * bevel_h + 0.12 * grain)
    base = np.where(mortar, 0.58, 0.78 + bvar + (grain - 0.5) * 0.10)
    rgb = np.stack([base * 1.02, base * 0.95, base * 0.88], axis=-1)
    rough = np.where(mortar, 0.93, 0.72 + (1.0 - grain) * 0.14)
    return rgb, height, rough, 4.0


def _band_rough_plaster(rng):
    """Band 2: 50s rough plaster (Kratzputz / Rauhputz)."""
    h, w = BAND_H, SIZE
    coarse = _fbm(rng, h, w, ((32, 32, 0.4), (16, 16, 0.35), (4, 4, 0.25)))
    stipple = rng.random((h, w), dtype=np.float32)
    height = 0.55 * coarse + 0.45 * stipple
    albedo = 0.78 + (height - 0.5) * 0.14
    rgb = np.stack([albedo * 1.00, albedo * 0.99, albedo * 0.96], axis=-1)
    rough = 0.86 + (1.0 - height) * 0.10
    return rgb, height, rough, 3.2


def _band_smooth_plaster(rng):
    """Band 3: Smooth modern plaster (Glattputz / WDVS) with subtle control joints."""
    h, w = BAND_H, SIZE
    fine = _fbm(rng, h, w, ((64, 64, 0.5), (16, 16, 0.3), (4, 4, 0.2)))
    yy, xx = np.mgrid[0:h, 0:w]
    joint = (yy % 128 < 2) | (xx % 512 < 2)
    height = np.where(joint, 0.35, 0.68 + (fine - 0.5) * 0.10)
    albedo = np.where(joint, 0.72, 0.85 + (fine - 0.5) * 0.06)
    rgb = np.stack([albedo, albedo, albedo * 0.99], axis=-1)
    rough = np.where(joint, 0.88, 0.78 + (1.0 - fine) * 0.08)
    return rgb, height, rough, 1.8


def _band_precast_concrete(rng):
    """Band 4: 70s precast concrete panels (Plattenbau) with expansion joints & tie holes."""
    h, w = BAND_H, SIZE
    ph, pw = 128, 256
    yy, xx = np.mgrid[0:h, 0:w]
    ly, lx = yy % ph, xx % pw
    seam = (ly < 4) | (ly >= ph - 3) | (lx < 4) | (lx >= pw - 3)
    pvar = rng.uniform(-0.05, 0.05, size=(h // ph, w // pw)).astype(np.float32)[yy // ph, xx // pw]
    grain = _fbm(rng, h, w, ((32, 32, 0.4), (8, 8, 0.35), (2, 2, 0.25)))

    # Tie-rod dimples near panel corners
    dy1 = np.minimum(np.abs(ly - 24), np.abs(ly - (ph - 24)))
    dx1 = np.minimum(np.abs(lx - 28), np.abs(lx - (pw - 28)))
    dimple = (dy1 * dy1 + dx1 * dx1) < 20

    height = np.where(seam, 0.12, np.where(dimple, 0.28, 0.65 + (grain - 0.5) * 0.16))
    albedo = np.where(seam, 0.48, np.where(dimple, 0.54, 0.74 + pvar + (grain - 0.5) * 0.12))
    rgb = np.stack([albedo * 0.98, albedo * 0.98, albedo * 0.96], axis=-1)
    rough = np.where(seam, 0.92, 0.82 + (1.0 - grain) * 0.10)
    return rgb, height, rough, 3.6


def _band_gruenderzeit_stucco(rng):
    """Band 5: Gruenderzeit stucco & horizontal cornice / dentil profiles."""
    h, w = BAND_H, SIZE
    yy, xx = np.mgrid[0:h, 0:w]
    y_norm = yy.astype(np.float32) / h

    # Moulded horizontal profile: upper cornice, dentil band, ovolo, rusticated lower band
    prof = np.full((h, w), 0.55, dtype=np.float32)
    prof[(yy >= 8) & (yy < 36)] = 0.85
    prof[(yy >= 36) & (yy < 52)] = 0.70 + 0.15 * np.sin((yy[(yy >= 36) & (yy < 52)] - 36) / 16.0 * np.pi)
    # Dentil blocks
    dentil_mask = (yy >= 56) & (yy < 88) & ((xx % 32) < 18)
    prof[(yy >= 56) & (yy < 88)] = 0.42
    prof[dentil_mask] = 0.82
    # Mid belt course
    prof[(yy >= 96) & (yy < 120)] = 0.78
    prof[(yy >= 120) & (yy < 132)] = 0.48
    # Rusticated lower stucco courses
    rust_seam = (yy >= 132) & ((yy % 31 < 3) | ((yy >= 164) & (yy < 226) & ((xx % 128) < 3)))
    prof[yy >= 132] = 0.66
    prof[rust_seam] = 0.30

    grain = _fbm(rng, h, w, ((16, 16, 0.5), (4, 4, 0.5)))
    height = prof + (grain - 0.5) * 0.06
    albedo = 0.72 + 0.16 * prof + (grain - 0.5) * 0.05
    rgb = np.stack([albedo * 1.00, albedo * 0.98, albedo * 0.94], axis=-1)
    rough = 0.82 - 0.08 * (prof - 0.5)
    return rgb, height, rough, 4.2


def _band_bavarian_timber(rng):
    """Band 6: Bavarian vertical tongue-and-groove timber cladding."""
    h, w = BAND_H, SIZE
    cols = 32
    cw = w // cols
    yy, xx = np.mgrid[0:h, 0:w]
    col_id = xx // cw
    lx = xx % cw
    seam = (lx < 2) | (lx >= cw - 2)
    bevel = np.clip((np.minimum(lx, cw - 1 - lx) - 1) / 4.0, 0.0, 1.0).astype(np.float32)

    pvar = rng.uniform(-0.08, 0.08, size=(1, cols)).astype(np.float32)[0, col_id]
    # Vertical woodgrain (stretched along Y)
    grain = _fbm(rng, h, w, ((64, 4, 0.55), (32, 2, 0.30), (8, 1, 0.15)))
    ring = 0.5 + 0.5 * np.sin((lx * 0.6 + grain * 8.0))

    height = np.where(seam, 0.15, 0.58 + 0.22 * bevel + 0.12 * grain + 0.06 * ring)
    albedo = np.where(seam, 0.42, 0.66 + pvar + (grain - 0.5) * 0.14 + (ring - 0.5) * 0.06)
    rgb = np.stack([albedo * 1.06, albedo * 0.93, albedo * 0.78], axis=-1)
    rough = np.where(seam, 0.92, 0.76 + (1.0 - grain) * 0.12)
    return rgb, height, rough, 3.5


def _band_shopfront_mullions(rng):
    """Band 7: Shopfront mullions & transom fascia (anodized metal profiles)."""
    h, w = BAND_H, SIZE
    yy, xx = np.mgrid[0:h, 0:w]
    # Horizontal transom fascia + vertical mullions every 256 px
    transom = (yy < 44) | ((yy >= 108) & (yy < 136)) | (yy >= h - 24)
    mullion = (xx % 256 < 14) | (xx % 256 >= 242)
    gasket = ((yy == 44) | (yy == 45) | (yy == 106) | (yy == 107) |
              (yy == 136) | (yy == 137) | (yy == h - 25) | (yy == h - 26))
    frame = transom | mullion

    brush = _tile_noise(rng, h, w, 2, 64)
    height = np.where(gasket, 0.25, np.where(frame, 0.80 + (brush - 0.5) * 0.03, 0.45))
    albedo = np.where(gasket, 0.20, np.where(frame, 0.62 + (brush - 0.5) * 0.06, 0.48))
    rgb = np.stack([albedo * 0.97, albedo * 0.98, albedo * 1.01], axis=-1)
    rough = np.where(gasket, 0.85, np.where(frame, 0.34 + (brush - 0.5) * 0.08, 0.22))
    return rgb, height, rough, 3.5


def build_maps(seed=20261212):
    """Build (base_rgba, normal_rgba, rough_rgba) uint8 arrays of shape (2048, 2048, 4)."""
    rng = np.random.default_rng(seed)
    builders = (
        _band_plinth_stone,
        _band_clinker_brick,
        _band_rough_plaster,
        _band_smooth_plaster,
        _band_precast_concrete,
        _band_gruenderzeit_stucco,
        _band_bavarian_timber,
        _band_shopfront_mullions,
    )
    base_rgba = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
    norm_rgba = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
    rough_rgba = np.empty((SIZE, SIZE, 4), dtype=np.uint8)

    for idx, fn in enumerate(builders):
        y0, y1 = idx * BAND_H, (idx + 1) * BAND_H
        rgb, height, rough, n_strength = fn(rng)
        base_rgba[y0:y1, :, :3] = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
        base_rgba[y0:y1, :, 3] = 255
        norm_rgba[y0:y1, :, :] = _height_to_normal(height, strength=n_strength)
        r_u8 = np.clip(rough * 255.0, 0, 255).astype(np.uint8)
        rough_rgba[y0:y1, :, 0] = r_u8
        rough_rgba[y0:y1, :, 1] = r_u8
        rough_rgba[y0:y1, :, 2] = r_u8
        rough_rgba[y0:y1, :, 3] = 255

    return base_rgba, norm_rgba, rough_rgba


def main():
    ap = argparse.ArgumentParser(description="Build 2K PBR facade trim sheet DDS textures.")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output directory for trim DDS files.")
    ap.add_argument("--check", action="store_true", help="Verify existing DDS files match deterministic output.")
    ap.add_argument("--fast", action="store_true", help="Use fast BC7 encoding mode.")
    args = ap.parse_args()

    base_rgba, norm_rgba, rough_rgba = build_maps()
    specs = (
        ("bne_facade_trim_b.dds", base_rgba, True),
        ("bne_facade_trim_n.dds", norm_rgba, False),
        ("bne_facade_trim_r.dds", rough_rgba, False),
    )

    if args.check:
        for fname, img, srgb in specs:
            path = os.path.join(args.out, fname)
            if not os.path.isfile(path):
                sys.exit(f"missing: {path}")
            want = bc7.encode_bc7_dds(img, srgb=srgb, fast_mode=args.fast)
            with open(path, "rb") as f:
                got = f.read()
            if got != want:
                sys.exit(f"mismatch: {path} ({len(got)} vs {len(want)} bytes)")
        print(f"OK: {len(specs)} trim DDS files in {args.out}")
        return

    os.makedirs(args.out, exist_ok=True)
    for fname, img, srgb in specs:
        path = os.path.join(args.out, fname)
        nbytes = bc7.write_dds(path, img, srgb=srgb, fast_mode=args.fast)
        print(f"wrote {path} ({nbytes:,} bytes, srgb={srgb})")


if __name__ == "__main__":
    main()
