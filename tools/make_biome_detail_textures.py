#!/usr/bin/env python3
"""Procedural tileable 512x512 PBR micro-detail texture sets for 4 global terrain biomes.

Generates BC7 albedo contrast (_b.dds, DXGI 98), BC5 tangent-space normal (_n.dds, DXGI 83),
and BC4 roughness (_r.dds, DXGI 80) into mod/beamng_earth/art/beamngEarth/biomes/.

Each mip chain smoothly fades to neutral (0.5 albedo, flat (0.5, 0.5, 1.0) normal, 0.5 roughness)
by mip level 6 (~180 m camera distance at 4 m repeat), giving razor-sharp close-up PBR ground
detail on low-res Sentinel-2 regions with zero CPU overhead and zero distant tiling shimmer.

Usage:
    .venv/bin/python tools/make_biome_detail_textures.py
"""
import io
import os
from pathlib import Path
import sys

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import modtextures  # noqa: E402

OUT_DIR = ROOT / "mod" / "beamng_earth" / "art" / "beamngEarth" / "biomes"
N = 512
REPEAT_M = 4.0

# Smooth mip-chain distance fade (512 px / 4 m = 7.8 mm texel at mip 0; mip 6 = 50 cm texel ~180 m)
FADE = {0: 1.0, 1: 0.92, 2: 0.76, 3: 0.52, 4: 0.28, 5: 0.10}

BIOME_SPECS = {
    "arid_limestone": {
        "seed": 101,
        "albedo_amp": 0.065,
        "normal_strength": 3.4,
        "roughness_amp": 0.14,
        "roughness_base": 0.56,
        "aniso_x": 1.0,
        "aniso_y": 2.4,      # horizontal limestone bedding strata
        "pebbles": 550,
        "pebble_rad": (1.4, 5.5),
        "strata_weight": 0.42,
        "ripple_weight": 0.0,
        "tuft_weight": 0.0,
    },
    "mediterranean_balkan": {
        "seed": 202,
        "albedo_amp": 0.058,
        "normal_strength": 2.8,
        "roughness_amp": 0.13,
        "roughness_base": 0.54,
        "aniso_x": 1.0,
        "aniso_y": 1.3,
        "pebbles": 420,
        "pebble_rad": (1.2, 4.2),
        "strata_weight": 0.15,
        "ripple_weight": 0.0,
        "tuft_weight": 0.35,  # warm dry grass tufts + pale scree
    },
    "temperate_eu": {
        "seed": 303,
        "albedo_amp": 0.052,
        "normal_strength": 2.6,
        "roughness_amp": 0.12,
        "roughness_base": 0.52,
        "aniso_x": 1.0,
        "aniso_y": 1.0,
        "pebbles": 260,
        "pebble_rad": (1.0, 3.2),
        "strata_weight": 0.0,
        "ripple_weight": 0.0,
        "tuft_weight": 0.48,  # rich grass/loam micro-clumps
    },
    "arid_desert": {
        "seed": 404,
        "albedo_amp": 0.050,
        "normal_strength": 2.9,
        "roughness_amp": 0.11,
        "roughness_base": 0.50,
        "aniso_x": 0.7,
        "aniso_y": 2.8,       # wind-sculpted sand ripples
        "pebbles": 320,
        "pebble_rad": (1.0, 2.8),
        "strata_weight": 0.0,
        "ripple_weight": 0.55,
        "tuft_weight": 0.0,
    },
}


def _fft_band(rng, n, lo, hi, slope=0.75, aniso_x=1.0, aniso_y=1.0):
    fx = np.fft.fftfreq(n) * n / REPEAT_M * aniso_x
    fy = np.fft.fftfreq(n) * n / REPEAT_M * aniso_y
    r = np.hypot(*np.meshgrid(fx, fy))
    band = np.where(r > 0, 1.0 / np.maximum(r, 1e-6) ** slope, 0.0) * (r > lo) * (r < hi)
    spec = np.fft.fft2(rng.standard_normal((n, n))) * band
    a = np.real(np.fft.ifft2(spec))
    std = float(a.std())
    return (a - float(a.mean())) / (std if std > 1e-8 else 1.0)


def synthesize_height(spec):
    """Synthesize a seamless tileable 512x512 heightfield normalized to zero mean, unit std."""
    rng = np.random.default_rng(spec["seed"])
    h = 0.65 * _fft_band(rng, N, 1.0, 55.0, slope=0.72,
                         aniso_x=spec["aniso_x"], aniso_y=spec["aniso_y"])
    h += 0.35 * _fft_band(rng, N, 12.0, 62.0, slope=0.45)

    yy, xx = np.mgrid[0:N, 0:N]

    if spec["strata_weight"] > 0.0:
        # Layered limestone bedding cracks (periodic in y with subtle x-warp)
        warp = 0.35 * _fft_band(rng, N, 0.5, 4.0, slope=1.1)
        phase = 2.0 * np.pi * (yy / float(N) * 6.0 + warp)
        strata = np.sin(phase) + 0.45 * np.sin(2.0 * phase + 0.7)
        strata -= strata.mean()
        strata /= max(float(strata.std()), 1e-6)
        h += spec["strata_weight"] * strata

    if spec["ripple_weight"] > 0.0:
        # Wind-blown desert sand ripples (periodic in y with gentle x modulation)
        warp = 0.25 * _fft_band(rng, N, 0.5, 3.0, slope=1.2)
        phase = 2.0 * np.pi * (yy / float(N) * 14.0 + warp)
        ripples = np.sin(phase) + 0.25 * np.sin(2.0 * phase - 0.5)
        ripples -= ripples.mean()
        ripples /= max(float(ripples.std()), 1e-6)
        h += spec["ripple_weight"] * ripples

    if spec["tuft_weight"] > 0.0:
        # Fine organic grass / scrub clump modulation
        tufts = _fft_band(rng, N, 4.0, 36.0, slope=0.55)
        tufts = np.tanh(1.4 * tufts)
        tufts -= tufts.mean()
        tufts /= max(float(tufts.std()), 1e-6)
        h += spec["tuft_weight"] * tufts

    # Periodic pebbles / rock clasts
    rmin, rmax = spec["pebble_rad"]
    for _ in range(spec["pebbles"]):
        cx, cy = rng.integers(0, N, 2)
        rad = rng.uniform(rmin, rmax)
        dx = (xx - cx + N // 2) % N - N // 2
        dy = (yy - cy + N // 2) % N - N // 2
        amp = rng.choice((-1.4, 1.3))
        h += amp * np.exp(-(dx * dx + dy * dy) / (2.0 * rad * rad))

    h -= h.mean()
    h /= max(float(h.std()), 1e-6)
    return h


def height_to_normal(h, strength):
    """Compute tileable tangent-space normal map (N, N, 3) in [0, 1] from heightfield h."""
    dx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5 * strength
    dy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 0.5 * strength
    nx = -dx
    ny = -dy
    nz = np.ones_like(h)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len
    return np.stack([nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5], axis=-1)


def build_mip_chain_scalar(img, neutral=0.5):
    """Box-filter mip chain down to 1x1, smoothly fading toward neutral."""
    out, cur, k = [], img.astype(np.float64), 0
    while True:
        w = FADE.get(k, 0.0)
        out.append(neutral + (cur - neutral) * w)
        if cur.shape[0] == 1:
            return out
        cur = cur.reshape(cur.shape[0] // 2, 2, cur.shape[1] // 2, 2).mean((1, 3))
        k += 1


def build_mip_chain_normal(nrm):
    """Renormalized box-filter normal mip chain down to 1x1, fading to flat (0.5, 0.5, 1.0)."""
    out = []
    cur = nrm.astype(np.float64) * 2.0 - 1.0
    k = 0
    while True:
        w = FADE.get(k, 0.0)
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


def encode_dds_mips(levels_, fmt, role, block_bytes):
    """Encode each authored mip level via earthfast.texture_dds and stitch into one DDS."""
    header_size = 148  # DDS header + DX10 extension
    compressor = modtextures.native().texture_dds
    body = []
    for level in levels_:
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


def generate_biome(name, spec, out_dir=OUT_DIR):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    h = synthesize_height(spec)

    # 1. Albedo micro-detail (_b.dds): BC7 UNORM (DXGI 98), zero-mean around 0.5
    albedo = np.clip(0.5 + spec["albedo_amp"] * h, 0.0, 1.0)
    b_mips = build_mip_chain_scalar(albedo, neutral=0.5)
    b_dds = encode_dds_mips(b_mips, "BC7", "data", 16)
    (out_dir / f"{name}_b.dds").write_bytes(b_dds)

    # 2. Normal micro-detail (_n.dds): BC5 UNORM (DXGI 83, never DXT1!)
    normal = height_to_normal(h, spec["normal_strength"])
    n_mips = build_mip_chain_normal(normal)
    n_dds = encode_dds_mips(n_mips, "BC5", "normal", 16)
    (out_dir / f"{name}_n.dds").write_bytes(n_dds)

    # 3. Roughness micro-detail (_r.dds): BC4 UNORM (DXGI 80); cavities rougher than ridges
    rough = np.clip(spec["roughness_base"] - spec["roughness_amp"] * h, 0.05, 0.98)
    r_mips = build_mip_chain_scalar(rough, neutral=0.5)
    r_dds = encode_dds_mips(r_mips, "BC4", "data", 8)
    (out_dir / f"{name}_r.dds").write_bytes(r_dds)

    return len(b_dds), len(n_dds), len(r_dds)


def main():
    for name, spec in BIOME_SPECS.items():
        sb, sn, sr = generate_biome(name, spec)
        print(f"{name}: _b.dds={sb}B (BC7), _n.dds={sn}B (BC5), _r.dds={sr}B (BC4)")


if __name__ == "__main__":
    main()
