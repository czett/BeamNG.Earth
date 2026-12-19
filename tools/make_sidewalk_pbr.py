#!/usr/bin/env python3
"""Procedural tileable PBR texture sets for sidewalks, curbs, and road asphalt.

Generates DX10 BC7_SRGB / BC5 / BC4 DDS textures with full mipmap chains down to 1x1 into:
    mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/eu_surfaces/

Sets generated:
  1. bne_sidewalk_pbr_{b,n,r}.dds (1024x1024, 11 mips, ~3.50 MB total)
     Concrete paver / Gehwegplatten slabs (4x6 running bond per ~2.0 m repeat).
     - _b.dds (BC7_SRGB): weathered light-to-medium grey concrete (mean ~142-150, std ~14-18)
       so zero Moire shimmering at speed while reading distinctly lighter than asphalt.
     - _n.dds (BC5): beveled paver joints + band-limited concrete micro-grain, faded across mips.
     - _r.dds (BC4): matte concrete (~0.82-0.90), rougher joints (~0.95), worn sheen (~0.76).

  2. bne_curb_pbr_{b,n,r}.dds (512x512, 10 mips, ~0.87 MB total)
     Weathered granite/concrete curb trim sheet matching sidewalks.py's 8-band UV layout
     (rows 0-40 light curb top, 40-64 darker vertical face, 3 stone joints per 9.0 m width).

  3. bne_asphalt_macro_r.dds (1024x1024, 11 mips, ~0.70 MB total)
     Longitudinal 2-lane wheel-track roughness map (BC4):
     - Polished tire tracks (~0.58-0.64) around u ~ 0.14, 0.36, 0.64, 0.86
     - Rougher aggregate crown/centerline/shoulders (~0.82-0.88)
     - Subtle band-limited macro patch variation along the carriageway

Total VRAM footprint: ~5.07 MB (well under the 12 MB budget).

Usage:
    .venv/bin/python tools/make_sidewalk_pbr.py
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

# Progressive normal attenuation across mip levels to prevent specular Moire at speed/distance.
NORMAL_MIP_FADE_1024 = {0: 1.0, 1: 0.90, 2: 0.74, 3: 0.54, 4: 0.34, 5: 0.16, 6: 0.06}
NORMAL_MIP_FADE_512 = {0: 1.0, 1: 0.86, 2: 0.66, 3: 0.44, 4: 0.22, 5: 0.08}


def _fft_smooth(rng, n, lo, hi, repeat_m=2.0, slope=1.25):
    """Seamless tileable band-limited noise (zero mean, unit std), no pixel static."""
    fx = np.fft.fftfreq(n) * n / repeat_m
    fy = np.fft.fftfreq(n) * n / repeat_m
    r = np.hypot(*np.meshgrid(fx, fy))
    band = np.where(r > 0, 1.0 / np.maximum(r, 1e-6) ** slope, 0.0) * (r >= lo) * (r <= hi)
    spec = np.fft.fft2(rng.standard_normal((n, n))) * band
    a = np.real(np.fft.ifft2(spec))
    std = float(a.std())
    return (a - float(a.mean())) / (std if std > 1e-8 else 1.0)


def _fft_aniso(rng, n, lo_x, hi_x, lo_y, hi_y, slope=1.3):
    """Seamless anisotropic noise stretched longitudinally along V (axis 0) for road streaks."""
    fx = np.abs(np.fft.fftfreq(n) * n)
    fy = np.abs(np.fft.fftfreq(n) * n)
    gx, gy = np.meshgrid(fx, fy)
    rx = gx / max(hi_x, 1e-6)
    ry = gy / max(hi_y, 1e-6)
    r = np.hypot(rx, ry)
    mask = (gx >= lo_x) & (gx <= hi_x) & (gy >= lo_y) & (gy <= hi_y)
    band = np.where(mask & (r > 0), 1.0 / np.maximum(r, 1e-6) ** slope, 0.0)
    spec = np.fft.fft2(rng.standard_normal((n, n))) * band
    a = np.real(np.fft.ifft2(spec))
    std = float(a.std())
    return (a - float(a.mean())) / (std if std > 1e-8 else 1.0)


def _smoothstep(edge0, edge1, x):
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _height_to_normal(height, strength=1.5):
    n = height.shape[0]
    scale = n / 64.0
    dh_dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * scale
    dh_dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5 * scale
    nx = -dh_dx * strength
    ny = dh_dy * strength  # OpenGL +Y up
    nz = np.ones_like(height)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz)
    return np.stack([nx / nlen, ny / nlen, nz / nlen], axis=-1) * 0.5 + 0.5


def synthesize_sidewalk(n=1024):
    """Concrete paver / Gehwegplatten PBR maps (1024x1024, ~2.0 m tile repeat).

    Returns (albedo_srgb (n,n,3), normal (n,n,3), roughness (n,n)) all float64 in [0, 1].
    """
    rng = np.random.default_rng(20261219)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64) / float(n)
    cols, rows = 4, 6  # Classic European Gehwegplatten (~50 x 33 cm per 2.0 m tile)

    # Very gentle organic warp so joints look laid by hand without looking wavy.
    warp_x = 0.0018 * _fft_smooth(rng, n, 1.0, 5.0, repeat_m=2.0, slope=1.5)
    warp_y = 0.0016 * _fft_smooth(rng, n, 1.0, 5.0, repeat_m=2.0, slope=1.5)
    u = (xx + warp_x) % 1.0
    v = (yy + warp_y) % 1.0

    # Running bond (half-slab stagger every row)
    row_f = v * rows
    row_i = np.floor(row_f).astype(np.int32) % rows
    dy = row_f - np.floor(row_f)

    col_f = u * cols + 0.5 * (row_i % 2)
    col_i = np.floor(col_f).astype(np.int32) % cols
    dx = col_f - np.floor(col_f)

    # Aspect-corrected edge distances so vertical and horizontal joints match physical width.
    aspect = cols / float(rows)  # 0.667
    ex = np.minimum(dx, 1.0 - dx) / aspect
    ey = np.minimum(dy, 1.0 - dy)

    # Chamfered slab corners for authentic concrete paver bevels.
    r_corner = 0.032
    cx = np.maximum(r_corner - ex, 0.0)
    cy = np.maximum(r_corner - ey, 0.0)
    edge_dist = np.minimum(ex, ey) - (np.hypot(cx, cy) - np.maximum(cx, cy)) * 0.55

    # Clean recessed joint + smooth chamfer bevel (no jagged 1-px cliffs -> no Moire).
    joint_half = 0.014
    bevel_end = 0.052
    slab_mask = _smoothstep(joint_half * 0.60, joint_half * 1.45, edge_dist)
    bevel = _smoothstep(joint_half * 0.90, bevel_end, edge_dist)

    # Subtle per-slab height tilt / seating + band-limited concrete micro-grain.
    slab_h = rng.normal(0.0, 0.022, (rows, cols))[row_i, col_i]
    concrete_macro = 0.026 * _fft_smooth(rng, n, 2.0, 12.0, repeat_m=2.0, slope=1.35)
    concrete_micro = 0.016 * _fft_smooth(rng, n, 12.0, 48.0, repeat_m=2.0, slope=1.15)
    joint_grit = 0.012 * _fft_smooth(rng, n, 10.0, 40.0, repeat_m=2.0, slope=1.15)

    height = (
        0.16
        + 0.72 * bevel
        + (slab_h + concrete_macro + concrete_micro) * slab_mask
        + joint_grit * (1.0 - slab_mask)
    )
    height = np.clip(height, 0.0, 1.0)

    # Albedo (sRGB): light-to-medium weathered concrete, target mean ~145/255, std ~15-17/255.
    slab_lum = rng.normal(0.582, 0.020, (rows, cols))
    warmth = rng.normal(0.0, 0.009, (rows, cols))
    sr = np.clip(slab_lum + warmth + 0.008, 0.50, 0.66)[row_i, col_i]
    sg = np.clip(slab_lum + 0.003, 0.50, 0.65)[row_i, col_i]
    sb = np.clip(slab_lum - warmth - 0.007, 0.49, 0.64)[row_i, col_i]

    weather_mottle = 0.022 * _fft_smooth(rng, n, 0.6, 3.8, repeat_m=2.0, slope=1.35)
    sand_speck = 0.012 * _fft_smooth(rng, n, 6.0, 32.0, repeat_m=2.0, slope=1.2)
    # Soft central foot-traffic brightening (gentle, broad).
    wear_band = 0.014 * np.exp(-((yy - 0.5) / 0.34) ** 2) * (0.65 + 0.35 * np.sin(2.0 * np.pi * xx))
    # Subtle bevel darkening/highlight around slab edges.
    ao = 0.89 + 0.11 * bevel

    slab_rgb = np.stack([sr, sg, sb], axis=-1) + (weather_mottle + sand_speck + wear_band)[..., None]

    # Darker recessed sandy mortar joints (warm grey, never pitch black to avoid aliasing).
    joint_base = np.array([0.378, 0.369, 0.355], dtype=np.float64)
    joint_rgb = joint_base[None, None, :] + (0.016 * _fft_smooth(rng, n, 4.0, 24.0, repeat_m=2.0, slope=1.2))[..., None]

    albedo = (slab_mask[..., None] * slab_rgb + (1.0 - slab_mask[..., None]) * joint_rgb) * ao[..., None]
    albedo = np.clip(albedo, 0.24, 0.78)

    # Normal: crisp beveled joints + gentle concrete grain (distance-attenuated in mip builder).
    normal = _height_to_normal(height, strength=1.15)

    # Roughness: matte concrete (~0.82-0.90), slightly rougher joints (~0.95), worn sheen (~0.76).
    slab_rough_var = rng.normal(0.0, 0.018, (rows, cols))[row_i, col_i]
    center_dist = np.hypot(dx - 0.5, dy - 0.5)
    foot_polish = np.clip(1.0 - center_dist / 0.55, 0.0, 1.0)
    micro_rough = 0.022 * _fft_smooth(rng, n, 3.0, 22.0, repeat_m=2.0, slope=1.2)
    slab_rough = 0.875 - 0.095 * foot_polish * (0.45 + 0.55 * _smoothstep(0.0, 1.0, wear_band / 0.016 + 0.5))
    slab_rough = np.clip(slab_rough + slab_rough_var + micro_rough, 0.76, 0.91)
    joint_rough = np.clip(0.95 + 0.012 * _fft_smooth(rng, n, 4.0, 22.0, repeat_m=2.0, slope=1.2), 0.92, 0.98)
    roughness = slab_mask * slab_rough + (1.0 - slab_mask) * joint_rough
    roughness = np.clip(roughness, 0.74, 0.98)

    return albedo, normal, roughness


def synthesize_curb(n=512):
    """Weathered granite/concrete curb trim sheet matching sidewalks.py's 8-band UV layout.

    Each 64 px band has rows 0..40 light top, 40..64 darker face, with 3 stone joints per width
    (CURB_REPEAT_M = 9.0 -> 3.0 m per curb stone).
    """
    rng = np.random.default_rng(20261220)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64) / float(n)
    band_y = (np.arange(n) % 64)[:, None]  # 0..63 within each trim band

    # 3 granite curb stones per tile width
    stones = 3
    col_f = xx * stones
    col_i = np.floor(col_f).astype(np.int32) % stones
    dx = col_f - np.floor(col_f)
    ex = np.minimum(dx, 1.0 - dx)

    joint_half = 0.008
    stone_mask = _smoothstep(joint_half * 0.5, joint_half * 1.6, ex)
    bevel = _smoothstep(joint_half, 0.028, ex)

    # Top-to-face transition at row 40 inside each 64-px band.
    top_mask = 1.0 - _smoothstep(38.0, 42.0, band_y.astype(np.float64))
    top_mask = np.broadcast_to(top_mask, (n, n))

    # Heightfield: subtle stone seating, bevel at vertical joints, rounded bullnose near row 39.
    stone_h = rng.normal(0.0, 0.02, stones)[col_i]
    granite_macro = 0.025 * _fft_smooth(rng, n, 2.0, 14.0, repeat_m=3.0, slope=1.3)
    granite_micro = 0.015 * _fft_smooth(rng, n, 12.0, 42.0, repeat_m=3.0, slope=1.15)
    nose_ridge = 0.04 * np.exp(-((band_y - 36.0) / 4.5) ** 2)
    height = np.clip(0.22 + 0.62 * bevel + (stone_h + granite_macro + granite_micro + nose_ridge) * stone_mask, 0.0, 1.0)

    # Albedo: clean weathered light-medium granite grey (light top, slightly darker road-facing side).
    base_lum = rng.normal(0.59, 0.018, stones)[col_i]
    warmth = rng.normal(0.0, 0.007, stones)[col_i]
    grain = 0.019 * _fft_smooth(rng, n, 2.0, 20.0, repeat_m=3.0, slope=1.25)
    speck = 0.012 * _fft_smooth(rng, n, 10.0, 40.0, repeat_m=3.0, slope=1.15)
    # Slight lower-face road splash darkening near bottom of each band (rows 52..63).
    face_grime = 1.0 - 0.12 * _smoothstep(48.0, 63.0, band_y.astype(np.float64))
    top_vs_face = 0.87 + 0.13 * top_mask

    stone_rgb = np.stack([base_lum + warmth + 0.005, base_lum + 0.002, base_lum - warmth - 0.005], axis=-1)
    stone_rgb = stone_rgb + (grain + speck)[..., None]
    joint_rgb = np.array([0.37, 0.36, 0.35], dtype=np.float64)[None, None, :]
    albedo = (stone_mask[..., None] * stone_rgb + (1.0 - stone_mask[..., None]) * joint_rgb)
    albedo *= (top_vs_face * face_grime * (0.91 + 0.09 * bevel))[..., None]
    albedo = np.clip(albedo, 0.22, 0.78)

    normal = _height_to_normal(height, strength=1.05)

    # Roughness: slightly tire/shoe-worn granite top (~0.76-0.84), rougher lower face (~0.88), joints (~0.94).
    granite_r = 0.86 - 0.08 * top_mask + 0.020 * _fft_smooth(rng, n, 3.0, 22.0, repeat_m=3.0, slope=1.2)
    roughness = stone_mask * granite_r + (1.0 - stone_mask) * 0.94
    roughness = np.clip(roughness, 0.74, 0.97)

    return albedo, normal, roughness


def synthesize_asphalt_macro_roughness(n=1024):
    """Longitudinal 2-lane wheel-track roughness map (1024x1024 BC4).

    U (axis 1) spans the carriageway [0..1] (2 lanes centered at 0.25 and 0.75):
      - Wheel tracks centered at u = 0.14, 0.36, 0.64, 0.86 -> smoother (~0.58-0.64)
      - Aggregate centerline, lane midlines, and edges -> rougher (~0.82-0.88)
      - Subtle longitudinal macro patch variation so sunlit/low-angle asphalt reads organically.
    """
    rng = np.random.default_rng(20261221)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64) / float(n)

    # Smooth Gaussian ruts across the 4 wheel tracks of a 2-lane road.
    track_centers = (0.14, 0.36, 0.64, 0.86)
    track_sigma = 0.056
    tracks = np.zeros((n, n), dtype=np.float64)
    for tc in track_centers:
        du = np.abs(xx - tc)
        du = np.minimum(du, 1.0 - du)
        tracks = np.maximum(tracks, np.exp(-0.5 * (du / track_sigma) ** 2))

    # Subtle edge roughening near gutters/shoulders (u near 0, 0.5, 1.0).
    center_line = np.exp(-0.5 * ((xx - 0.5) / 0.032) ** 2)
    outer_edges = np.maximum(
        np.exp(-0.5 * (xx / 0.045) ** 2),
        np.exp(-0.5 * ((1.0 - xx) / 0.045) ** 2),
    )

    # Longitudinal asphalt paving/seal streaks + isotropic macro patch mottling.
    long_streak = _fft_aniso(rng, n, lo_x=2.0, hi_x=20.0, lo_y=0.0, hi_y=4.0, slope=1.25)
    macro_patch = _fft_smooth(rng, n, 1.0, 7.0, repeat_m=10.0, slope=1.35)
    agg_grain = _fft_smooth(rng, n, 10.0, 48.0, repeat_m=10.0, slope=1.15)

    # Base rougher aggregate (~0.845), polished wheel tracks down to ~0.605.
    r = 0.845 - 0.240 * tracks + 0.025 * center_line + 0.030 * outer_edges
    r += 0.028 * macro_patch + 0.018 * long_streak + 0.018 * agg_grain

    # Subtle longitudinal dark-tarred lane-joint variation at u=0.5 (never harsh).
    joint_strip = np.exp(-0.5 * ((xx - 0.5) / 0.009) ** 2)
    r -= 0.045 * joint_strip * (0.5 + 0.5 * np.tanh(long_streak))

    return np.clip(r, 0.54, 0.92)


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


def build_mip_chain_normal(nrm, fade_table):
    """Renormalized box-filter normal mip chain down to 1x1 with distance attenuation."""
    out = []
    cur = nrm.astype(np.float64) * 2.0 - 1.0
    k = 0
    while True:
        w = fade_table.get(k, 0.0)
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
    total_bytes = 0

    # 1. Sidewalk concrete pavers (1024x1024, 11 mips)
    sw_b, sw_n, sw_r = synthesize_sidewalk(1024)
    sw_b_mips = build_mip_chain_srgb(sw_b)
    sw_b_dds = encode_dds_mips(sw_b_mips, "BC7_SRGB", "color", 16)
    (out_dir / "bne_sidewalk_pbr_b.dds").write_bytes(sw_b_dds)

    sw_n_mips = build_mip_chain_normal(sw_n, NORMAL_MIP_FADE_1024)
    sw_n_dds = encode_dds_mips(sw_n_mips, "BC5", "normal", 16)
    (out_dir / "bne_sidewalk_pbr_n.dds").write_bytes(sw_n_dds)

    sw_r_mips = build_mip_chain_scalar(sw_r)
    sw_r_dds = encode_dds_mips(sw_r_mips, "BC4", "data", 8)
    (out_dir / "bne_sidewalk_pbr_r.dds").write_bytes(sw_r_dds)
    total_bytes += len(sw_b_dds) + len(sw_n_dds) + len(sw_r_dds)

    print(
        f"bne_sidewalk_pbr: _b.dds={len(sw_b_dds)}B (BC7_SRGB, {len(sw_b_mips)} mips, "
        f"mean={sw_b.mean()*255:.1f}, std={sw_b.std()*255:.1f}), "
        f"_n.dds={len(sw_n_dds)}B (BC5, {len(sw_n_mips)} mips), "
        f"_r.dds={len(sw_r_dds)}B (BC4, {len(sw_r_mips)} mips, "
        f"mean={sw_r.mean():.3f}, min={sw_r.min():.3f}, max={sw_r.max():.3f})"
    )

    # 2. Granite/concrete curb trim sheet (512x512, 10 mips)
    cb_b, cb_n, cb_r = synthesize_curb(512)
    cb_b_mips = build_mip_chain_srgb(cb_b)
    cb_b_dds = encode_dds_mips(cb_b_mips, "BC7_SRGB", "color", 16)
    (out_dir / "bne_curb_pbr_b.dds").write_bytes(cb_b_dds)

    cb_n_mips = build_mip_chain_normal(cb_n, NORMAL_MIP_FADE_512)
    cb_n_dds = encode_dds_mips(cb_n_mips, "BC5", "normal", 16)
    (out_dir / "bne_curb_pbr_n.dds").write_bytes(cb_n_dds)

    cb_r_mips = build_mip_chain_scalar(cb_r)
    cb_r_dds = encode_dds_mips(cb_r_mips, "BC4", "data", 8)
    (out_dir / "bne_curb_pbr_r.dds").write_bytes(cb_r_dds)
    total_bytes += len(cb_b_dds) + len(cb_n_dds) + len(cb_r_dds)

    print(
        f"bne_curb_pbr: _b.dds={len(cb_b_dds)}B (BC7_SRGB, {len(cb_b_mips)} mips, "
        f"mean={cb_b.mean()*255:.1f}, std={cb_b.std()*255:.1f}), "
        f"_n.dds={len(cb_n_dds)}B (BC5, {len(cb_n_mips)} mips), "
        f"_r.dds={len(cb_r_dds)}B (BC4, {len(cb_r_mips)} mips, "
        f"mean={cb_r.mean():.3f}, min={cb_r.min():.3f}, max={cb_r.max():.3f})"
    )

    # 3. Asphalt macro wheel-track roughness (1024x1024, 11 mips)
    as_r = synthesize_asphalt_macro_roughness(1024)
    as_r_mips = build_mip_chain_scalar(as_r)
    as_r_dds = encode_dds_mips(as_r_mips, "BC4", "data", 8)
    (out_dir / "bne_asphalt_macro_r.dds").write_bytes(as_r_dds)
    total_bytes += len(as_r_dds)

    track_cols = np.concatenate([as_r[:, 123:164], as_r[:, 348:389], as_r[:, 635:676], as_r[:, 860:901]], axis=1)
    print(
        f"bne_asphalt_macro_r.dds={len(as_r_dds)}B (BC4, {len(as_r_mips)} mips, "
        f"mean={as_r.mean():.3f}, tracks={track_cols.mean():.3f}, "
        f"center={as_r[:, 492:532].mean():.3f}, min={as_r.min():.3f}, max={as_r.max():.3f})"
    )
    print(f"Total new DDS size: {total_bytes / (1024 * 1024):.2f} MB")


if __name__ == "__main__":
    build()
