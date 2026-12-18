#!/usr/bin/env python3
"""Procedural tileable 512x512 PBR granite/basalt sett cobblestone texture set.

Generates BC7_SRGB albedo (_b.dds), BC5 tangent-space normal (_n.dds), and BC4
roughness (_r.dds) into:
    mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/eu_surfaces/

Designed specifically to eliminate Moire shimmering at grazing angles and 60+ km/h:
  - Realistic European road-sett scale (12 x 16 stones per 3.0 m tile -> ~25 x 19 cm)
  - Low-to-medium albedo contrast (soft weathered granite/basalt tones, no static noise)
  - Smoothly beveled stone crowns and matte mortar joints (no micro-noise normal spikes)
  - Full 10-level mipmap chains (Lanczos/linear-box albedo, renormalized distance-faded
    normals, box-filtered roughness)

Usage:
    .venv/bin/python tools/make_cobble_pbr.py
"""
import io
from pathlib import Path
import sys

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import modtextures  # noqa: E402

OUT_DIR = ROOT / "mod" / "beamng_earth" / "levels" / "beamng_earth" / "art" / "shapes" / "beamngEarth" / "eu_surfaces"
N = 512
COLS = 12
ROWS = 16
REPEAT_M = 3.0

# Progressive normal attenuation across mip levels to prevent specular Moire at speed/distance
NORMAL_MIP_FADE = {0: 1.0, 1: 0.88, 2: 0.70, 3: 0.48, 4: 0.26, 5: 0.10}


def _fft_smooth(rng, n, lo, hi, slope=1.2):
    """Seamless tileable band-limited noise (zero mean, unit std), no pixel-level static."""
    fx = np.fft.fftfreq(n) * n / REPEAT_M
    fy = np.fft.fftfreq(n) * n / REPEAT_M
    r = np.hypot(*np.meshgrid(fx, fy))
    band = np.where(r > 0, 1.0 / np.maximum(r, 1e-6) ** slope, 0.0) * (r >= lo) * (r <= hi)
    spec = np.fft.fft2(rng.standard_normal((n, n))) * band
    a = np.real(np.fft.ifft2(spec))
    std = float(a.std())
    return (a - float(a.mean())) / (std if std > 1e-8 else 1.0)


def _smoothstep(edge0, edge1, x):
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def synthesize_cobble():
    """Return (albedo_srgb (N,N,3) [0..1], normal (N,N,3) [0..1], roughness (N,N) [0..1])."""
    rng = np.random.default_rng(20261218)
    yy, xx = np.mgrid[0:N, 0:N].astype(np.float64) / float(N)

    # Subtle seamless organic warp so rows/joints aren't laser-straight CG lines
    warp_x = 0.0045 * _fft_smooth(rng, N, 1.0, 6.0, slope=1.4)
    warp_y = 0.0035 * _fft_smooth(rng, N, 1.0, 6.0, slope=1.4)

    u = (xx + warp_x) % 1.0
    v = (yy + warp_y) % 1.0

    # Running-bond sett grid (COLS x ROWS)
    row_f = v * ROWS
    row_i = np.floor(row_f).astype(np.int32) % ROWS
    dy = row_f - np.floor(row_f)

    # Half-stone running bond with tiny per-row organic phase jitter
    row_jitter = rng.uniform(-0.08, 0.08, ROWS)
    col_f = u * COLS + 0.5 * (row_i % 2) + row_jitter[row_i]
    col_i = np.floor(col_f).astype(np.int32) % COLS
    dx = col_f - np.floor(col_f)

    # Distance from nearest stone edge in [0, 0.5]
    # Account for aspect ratio so horizontal and vertical joints have similar physical width
    aspect = (COLS / float(ROWS))  # 0.75: stones are slightly wider than tall
    ex = np.minimum(dx, 1.0 - dx) / aspect
    ey = np.minimum(dy, 1.0 - dy)

    # Smooth rounded rectangle distance for realistic chamfered granite corners
    r_corner = 0.085
    cx = np.maximum(r_corner - ex, 0.0)
    cy = np.maximum(r_corner - ey, 0.0)
    edge_dist = np.minimum(ex, ey) - (np.hypot(cx, cy) - np.maximum(cx, cy)) * 0.55

    # Mortar groove + beveled stone crown profile (smooth, no hard 1-px cliffs)
    mortar_half = 0.042
    bevel_end = 0.145
    stone_mask = _smoothstep(mortar_half * 0.65, mortar_half * 1.45, edge_dist)
    bevel = _smoothstep(mortar_half, bevel_end, edge_dist)

    # Gentle pillowed dome across each stone top
    dome = np.sin(np.pi * np.clip(dx, 0.0, 1.0)) * np.sin(np.pi * np.clip(dy, 0.0, 1.0))
    dome = np.power(np.clip(dome, 0.0, 1.0), 0.55)

    # Per-stone height offset (subtle, prevents flat synthetic look)
    stone_h_var = rng.normal(0.0, 0.055, (ROWS, COLS))[row_i, col_i]
    # Low-frequency mineral undulation (band-limited, no pixel static)
    surf_detail = 0.055 * _fft_smooth(rng, N, 2.5, 16.0, slope=1.25)
    mortar_grit = 0.025 * _fft_smooth(rng, N, 6.0, 26.0, slope=1.1)

    height = (
        0.10
        + 0.68 * bevel
        + 0.14 * dome * stone_mask
        + (stone_h_var + surf_detail) * stone_mask
        + mortar_grit * (1.0 - stone_mask)
    )
    height = np.clip(height, 0.0, 1.0)

    # Albedo: weathered European granite/basalt (soft low-to-medium contrast)
    # Per-stone base tint: neutral warm-cool granite grays around sRGB 105..128
    base_lum = rng.normal(0.455, 0.032, (ROWS, COLS))
    warmth = rng.normal(0.0, 0.014, (ROWS, COLS))  # slight warm/cool mineral shift per stone
    stone_r = np.clip(base_lum + warmth + 0.008, 0.34, 0.56)[row_i, col_i]
    stone_g = np.clip(base_lum + 0.002, 0.34, 0.55)[row_i, col_i]
    stone_b = np.clip(base_lum - warmth - 0.006, 0.33, 0.54)[row_i, col_i]

    # Broad subtle weathering mottling across the road surface + gentle mineral grain
    broad_mottle = 0.022 * _fft_smooth(rng, N, 0.5, 3.5, slope=1.3)
    mineral_grain = 0.015 * _fft_smooth(rng, N, 3.0, 18.0, slope=1.2)
    crown_wear = 0.020 * dome  # lightly tire-polished brighter crown centers

    stone_rgb = np.stack([stone_r, stone_g, stone_b], axis=-1)
    stone_rgb = stone_rgb + (broad_mottle + mineral_grain + crown_wear)[..., None]

    # Dusty warm-grey mortar joints (softly recessed, not pitch black)
    mortar_base = np.array([0.325, 0.318, 0.305], dtype=np.float64)
    mortar_rgb = mortar_base[None, None, :] + (0.014 * _fft_smooth(rng, N, 2.0, 14.0, slope=1.2))[..., None]

    # Subtle ambient occlusion in the bevel transition
    ao = 0.88 + 0.12 * bevel
    albedo = (stone_mask[..., None] * stone_rgb + (1.0 - stone_mask[..., None]) * mortar_rgb) * ao[..., None]
    albedo = np.clip(albedo, 0.18, 0.72)

    # Tangent-space normal map from smooth heightfield (central differences, periodic)
    # Balanced strength: crisp close-up joints, smooth bevels, no micro-noise spikes
    normal_strength = 1.75
    dh_dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * (N / 64.0)
    dh_dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5 * (N / 64.0)
    nx = -dh_dx * normal_strength
    ny = dh_dy * normal_strength  # OpenGL +Y up
    nz = np.ones_like(height)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    normal = np.stack([nx / nlen, ny / nlen, nz / nlen], axis=-1) * 0.5 + 0.5

    # Roughness: slightly worn/satin granite tops (~0.64-0.74), rougher matte mortar (~0.90-0.94)
    stone_rough_var = rng.normal(0.0, 0.025, (ROWS, COLS))[row_i, col_i]
    stone_rough = 0.72 - 0.06 * dome + stone_rough_var + 0.018 * _fft_smooth(rng, N, 2.0, 14.0, slope=1.2)
    mortar_rough = 0.92 + 0.015 * _fft_smooth(rng, N, 3.0, 16.0, slope=1.2)
    roughness = stone_mask * stone_rough + (1.0 - stone_mask) * mortar_rough
    roughness = np.clip(roughness, 0.55, 0.96)

    return albedo, normal, roughness


def _srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4))


def _linear_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)


def build_mip_chain_srgb(rgb):
    """Box-filter mip chain in linear light down to 1x1, converted back to sRGB."""
    out = []
    cur = _srgb_to_linear(rgb.astype(np.float64))
    while True:
        out.append(_linear_to_srgb(cur))
        if cur.shape[0] == 1:
            return out
        cur = cur.reshape(cur.shape[0] // 2, 2, cur.shape[1] // 2, 2, 3).mean((1, 3))


def build_mip_chain_scalar(arr):
    """Box-filter scalar mip chain down to 1x1."""
    out = []
    cur = arr.astype(np.float64)
    while True:
        out.append(cur)
        if cur.shape[0] == 1:
            return out
        cur = cur.reshape(cur.shape[0] // 2, 2, cur.shape[1] // 2, 2).mean((1, 3))


def build_mip_chain_normal(nrm):
    """Renormalized box-filter normal mip chain down to 1x1 with distance attenuation."""
    out = []
    cur = nrm.astype(np.float64) * 2.0 - 1.0
    k = 0
    while True:
        w = NORMAL_MIP_FADE.get(k, 0.0)
        v = cur.copy()
        v[..., 0] *= w
        v[..., 1] *= w
        v[..., 2] = 1.0 + (v[..., 2] - 1.0) * w
        ln = np.sqrt(np.maximum(np.sum(v * v, axis=-1, keepdims=True), 1e-8))
        v /= ln
        out.append(v * 0.5 + 0.5)
        if cur.shape[0] == 1:
            return out
        cur = cur.reshape(cur.shape[0] // 2, 2, cur.shape[1] // 2, 2, 3).mean((1, 3))
        ln2 = np.sqrt(np.maximum(np.sum(cur * cur, axis=-1, keepdims=True), 1e-8))
        cur /= ln2
        k += 1


def encode_dds_mips(levels, fmt, role, block_bytes):
    """Encode each authored mip level via earthfast.texture_dds and stitch into one DX10 DDS."""
    header_size = 148
    compressor = modtextures.native().texture_dds
    body = []
    for level in levels:
        if level.ndim == 2:
            u8 = np.clip(np.rint(level * 255.0), 0, 255).astype(np.uint8)
            im = Image.fromarray(u8, mode="L").convert("RGB")
            h, w = u8.shape
        else:
            u8 = np.clip(np.rint(level * 255.0), 0, 255).astype(np.uint8)
            im = Image.fromarray(u8, mode="RGB")
            h, w = u8.shape[:2]
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        dds = compressor(buf.getvalue(), fmt, role)
        if not body:
            body.append(dds[:header_size])
        size = ((w + 3) // 4) * ((h + 3) // 4) * block_bytes
        body.append(dds[header_size:header_size + size])
    return b"".join(body)


def build(out_dir=OUT_DIR):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    albedo, normal, roughness = synthesize_cobble()

    b_mips = build_mip_chain_srgb(albedo)
    b_dds = encode_dds_mips(b_mips, "BC7_SRGB", "color", 16)
    (out_dir / "bne_cobble_pbr_b.dds").write_bytes(b_dds)

    n_mips = build_mip_chain_normal(normal)
    n_dds = encode_dds_mips(n_mips, "BC5", "normal", 16)
    (out_dir / "bne_cobble_pbr_n.dds").write_bytes(n_dds)

    r_mips = build_mip_chain_scalar(roughness)
    r_dds = encode_dds_mips(r_mips, "BC4", "data", 8)
    (out_dir / "bne_cobble_pbr_r.dds").write_bytes(r_dds)

    print(
        f"bne_cobble_pbr: _b.dds={len(b_dds)}B (BC7_SRGB, {len(b_mips)} mips, "
        f"mean={albedo.mean()*255:.1f}, std={albedo.std()*255:.1f}), "
        f"_n.dds={len(n_dds)}B (BC5, {len(n_mips)} mips), "
        f"_r.dds={len(r_dds)}B (BC4, {len(r_mips)} mips, "
        f"mean={roughness.mean():.2f}, std={roughness.std():.2f})"
    )


if __name__ == "__main__":
    build()
