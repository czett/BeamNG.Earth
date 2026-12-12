#!/usr/bin/env python3
"""Compact z14 LoD2 roof-mesh shard builder for server/lod2mesh.py.

Packs per-building 3D roof faces at centimetre precision (`int16` local coordinates
relative to building centroid + eave) together with `ridge_az` and `face_flags` into
z14 `.npz` shards (`<out_dir>/<x>/<y>.npz`).

Usage:
  python tools/build_lod2_mesh.py <input.json> <out_dir>
"""
import io
import json
import math
import os
import sys

import npyfirst  # noqa: F401
import numpy as np

ZOOM = 14
FLAG_SLOPED = 1 << 0
FLAG_FLAT = 1 << 1
FLAG_MINOR = 1 << 2


def tile_of(lat, lon, zoom=ZOOM):
    """(x, y) of the web-mercator z14 tile at lat, lon."""
    n = 1 << zoom
    r = math.radians(float(lat))
    x = int((float(lon) + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(r)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def _face_flag(pts):
    """Infer face_flags bitmask (SLOPED | FLAT | MINOR) from a 3D face polygon."""
    if len(pts) < 3:
        return FLAG_MINOR
    p = np.asarray(pts, np.float64)
    c = p - p.mean(0, keepdims=True)
    cq = np.roll(c, -1, 0)
    nv = np.array([
        np.sum((c[:, 1] - cq[:, 1]) * (c[:, 2] + cq[:, 2])),
        np.sum((c[:, 2] - cq[:, 2]) * (c[:, 0] + cq[:, 0])),
        np.sum((c[:, 0] - cq[:, 0]) * (c[:, 1] + cq[:, 1])),
    ])
    norm = float(np.linalg.norm(nv))
    if norm < 1e-6:
        return FLAG_MINOR
    nz = abs(float(nv[2]) / norm)
    if nz >= 0.995:
        return FLAG_FLAT
    if nz >= 0.17:
        return FLAG_SLOPED
    return FLAG_MINOR


def encode_shard(buildings):
    """Encode a list of building dicts into compressed `.npz` bytes.

    Each building dict:
      - lat, lon: float centroid degrees
      - z_eave: float eave elevation (m, relative to ground or datum)
      - ridge_az: float (0..180) or None
      - faces: list of [(dx, dy, z), ...] in local metres relative to (lat, lon)
      - face_flags (optional): list of uint8 flags matching `faces`
    """
    n = len(buildings)
    if n == 0:
        return b""

    lats = np.zeros(n, np.int32)
    lons = np.zeros(n, np.int32)
    z_eave_cm = np.zeros(n, np.int16)
    ridge_az = np.full(n, 65535, np.uint16)
    face_off = np.zeros(n + 1, np.int32)

    all_flags = []
    vert_off = [0]
    all_verts = []

    for i, b in enumerate(buildings):
        lats[i] = int(round(float(b["lat"]) * 1e7))
        lons[i] = int(round(float(b["lon"]) * 1e7))
        ze = float(b.get("z_eave", 0.0))
        z_eave_cm[i] = int(np.clip(round(ze * 100.0), -32768, 32767))
        raz = b.get("ridge_az")
        if raz is not None and math.isfinite(float(raz)):
            ridge_az[i] = int(round((float(raz) % 180.0) * 100.0))
        faces = b.get("faces") or ()
        flags = b.get("face_flags")
        face_off[i] = len(all_flags)
        for fi, face in enumerate(faces):
            if len(face) < 3:
                continue
            fl = int(flags[fi]) if flags is not None and fi < len(flags) else _face_flag(face)
            all_flags.append(fl)
            for pt in face:
                dx_cm = int(np.clip(round(float(pt[0]) * 100.0), -32768, 32767))
                dy_cm = int(np.clip(round(float(pt[1]) * 100.0), -32768, 32767))
                dz_cm = int(np.clip(round((float(pt[2]) - ze) * 100.0), -32768, 32767))
                all_verts.append((dx_cm, dy_cm, dz_cm))
            vert_off.append(len(all_verts))
    face_off[n] = len(all_flags)

    buf = io.BytesIO()
    np.savez_compressed(
        buf,
        lat=lats,
        lon=lons,
        z_eave_cm=z_eave_cm,
        ridge_az=ridge_az,
        face_off=face_off,
        face_flags=np.array(all_flags, np.uint8),
        vert_off=np.array(vert_off, np.int32),
        verts_cm=np.array(all_verts, np.int16).reshape(-1, 3) if all_verts else np.zeros((0, 3), np.int16),
    )
    return buf.getvalue()


def write_shards(buildings, out_dir):
    """Partition `buildings` into z14 `.npz` shards under `<out_dir>/<x>/<y>.npz`."""
    by_tile = {}
    for b in buildings:
        sq = tile_of(b["lat"], b["lon"])
        by_tile.setdefault(sq, []).append(b)
    written = 0
    for (x, y), blds in by_tile.items():
        body = encode_shard(blds)
        if not body:
            continue
        p = os.path.join(out_dir, str(x), f"{y}.npz")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(body)
        written += 1
    return written


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    if len(args) < 2:
        raise SystemExit("Usage: build_lod2_mesh.py <input.json> <out_dir>")
    with open(args[0], "r", encoding="utf-8") as fh:
        buildings = json.load(fh)
    n = write_shards(buildings, args[1])
    print(f"Wrote {n} z14 LoD2 mesh shard(s) to {args[1]}")


if __name__ == "__main__":
    main()
