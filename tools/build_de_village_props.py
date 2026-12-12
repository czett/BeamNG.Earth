"""Generate lightweight DE village & cultural landscape meshes with `server/dae.py`.

Outputs into `mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/de_village/`:
  - `bne_de_hop_pole.dae`      (8.0 m Bavarian hop-garden timber pole, 32 tris)
  - `bne_de_hop_string.dae`    (8.0 m tall / 2.1 m span hop-trellis wire & training strings, 60 tris)
  - `bne_de_stream_bank.dae`   (0.9 m mossy bank stone cluster, 60 tris)
  - `bne_de_stream_bridge.dae` (1.1 m x 4.0 m railed stream-bridge parapet, 72 tris)
  - `main.materials.json`      (PBR materials referenced by the meshes)

Run:
    PYTHONPATH=server .venv/bin/python tools/build_de_village_props.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import uuid

import npyfirst  # noqa: F401
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
import dae  # noqa: E402

VFS_DIR = "/levels/beamng_earth/art/shapes/beamngEarth/de_village"
OUT_DIR = ROOT / "mod/beamng_earth" / VFS_DIR.lstrip("/")

MAT_HOP_POLE = "bne_de_hop_pole"
MAT_HOP_STRING = "bne_de_hop_string"
MAT_STREAM_BANK = "bne_de_stream_bank"
MAT_STREAM_BRIDGE = "bne_de_stream_bridge"


class _Mesh:
    """Simple Z-up mesh accumulator exported via `dae.write_grid_dae`."""

    def __init__(self) -> None:
        self.positions: list[float] = []
        self.normals: list[float] = []
        self.uvs: list[float] = []
        self.tris: list[int] = []

    def add_quad(self, p0, p1, p2, p3, uv=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))) -> None:
        pts = [np.asarray(p, dtype=np.float64) for p in (p0, p1, p2, p3)]
        nrm = np.cross(pts[1] - pts[0], pts[2] - pts[0])
        norm = float(np.linalg.norm(nrm))
        if norm > 1e-12:
            nrm /= norm
        else:
            nrm = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        base = len(self.positions) // 3
        for pt, (u, v) in zip(pts, uv):
            self.positions.extend((float(pt[0]), float(pt[1]), float(pt[2])))
            self.normals.extend((float(nrm[0]), float(nrm[1]), float(nrm[2])))
            self.uvs.extend((float(u), float(v)))
        self.tris.extend((base, base + 1, base + 2, base, base + 2, base + 3))

    def add_poly(self, pts, uvs=None) -> None:
        arr = [np.asarray(p, dtype=np.float64) for p in pts]
        if len(arr) < 3:
            return
        nrm = np.cross(arr[1] - arr[0], arr[2] - arr[0])
        norm = float(np.linalg.norm(nrm))
        if norm > 1e-12:
            nrm /= norm
        else:
            nrm = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        base = len(self.positions) // 3
        for idx, pt in enumerate(arr):
            self.positions.extend((float(pt[0]), float(pt[1]), float(pt[2])))
            self.normals.extend((float(nrm[0]), float(nrm[1]), float(nrm[2])))
            if uvs is not None:
                self.uvs.extend((float(uvs[idx][0]), float(uvs[idx][1])))
            else:
                self.uvs.extend((float(pt[0] + pt[2]), float(pt[1] + pt[2])))
        for i in range(1, len(arr) - 1):
            self.tris.extend((base, base + i, base + i + 1))

    def add_box(self, center, half, axes=None) -> None:
        c = np.asarray(center, dtype=np.float64)
        h = np.asarray(half, dtype=np.float64)
        ax = np.eye(3, dtype=np.float64) if axes is None else np.asarray(axes, dtype=np.float64)
        v = lambda sx, sy, sz: c + ax[0] * (sx * h[0]) + ax[1] * (sy * h[1]) + ax[2] * (sz * h[2])
        for a, b, d, e in (
            ((-1, -1, -1), (-1, -1, 1), (-1, 1, 1), (-1, 1, -1)),
            ((1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)),
            ((-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)),
            ((-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)),
            ((-1, -1, -1), (-1, 1, -1), (1, 1, -1), (1, -1, -1)),
            ((-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)),
        ):
            self.add_quad(v(*a), v(*b), v(*d), v(*e))

    def add_segment_box(self, p0, p1, half_w: float, half_t: float) -> None:
        a = np.asarray(p0, dtype=np.float64)
        b = np.asarray(p1, dtype=np.float64)
        d = b - a
        ln = float(np.linalg.norm(d))
        if ln < 1e-6:
            return
        u = d / ln
        ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        if abs(float(np.dot(u, ref))) > 0.95:
            ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        side = np.cross(ref, u)
        side /= max(float(np.linalg.norm(side)), 1e-9)
        up = np.cross(u, side)
        self.add_box(0.5 * (a + b), (0.5 * ln, half_w, half_t), axes=(u, side, up))

    def add_frustum(self, x: float, y: float, z0: float, z1: float, r0: float, r1: float, segs: int = 6) -> None:
        ang = [2.0 * math.pi * i / segs for i in range(segs)]
        bot = [(x + r0 * math.cos(a), y + r0 * math.sin(a), z0) for a in ang]
        top = [(x + r1 * math.cos(a), y + r1 * math.sin(a), z1) for a in ang]
        for i in range(segs):
            j = (i + 1) % segs
            self.add_quad(bot[i], bot[j], top[j], top[i])
        self.add_poly(top)
        self.add_poly(list(reversed(bot)))

    @property
    def tri_count(self) -> int:
        return len(self.tris) // 3


def build_hop_pole() -> _Mesh:
    """8.0 m tapered Bavarian hop pole with top wire cross-bar (32 tris)."""
    m = _Mesh()
    m.add_frustum(0.0, 0.0, -0.25, 8.0, 0.11, 0.065, segs=6)
    m.add_box((0.0, 0.0, 7.72), (0.04, 0.22, 0.04))
    return m


def build_hop_string() -> _Mesh:
    """2.1 m hop-trellis wire & training strings spanning local X, height 8.0 m (60 tris)."""
    m = _Mesh()
    # Overhead carrier wire along local X (-1.05 .. +1.05 m)
    m.add_box((0.0, 0.0, 7.82), (1.05, 0.018, 0.018))
    # Two angled V-training cords rising from ground anchor toward carrier wire
    m.add_segment_box((-0.35, -0.10, 0.18), (-0.12, 0.0, 7.82), 0.022, 0.022)
    m.add_segment_box((0.35, 0.10, 0.18), (0.12, 0.0, 7.82), 0.022, 0.022)
    # Minimal ground/top markers so mesh Z bounds span [0.0, 8.0] exactly
    m.add_box((0.0, 0.0, 0.075), (0.03, 0.03, 0.075))
    m.add_box((0.0, 0.0, 7.925), (0.02, 0.02, 0.075))
    return m


def build_stream_bank() -> _Mesh:
    """Low mossy bank stone/earth cluster along local X, height 0.9 m (60 tris)."""
    m = _Mesh()
    m.add_frustum(0.0, 0.0, -0.15, 0.90, 0.55, 0.28, segs=6)
    m.add_frustum(-1.25, 0.16, -0.15, 0.58, 0.45, 0.22, segs=6)
    m.add_frustum(1.25, -0.14, -0.15, 0.52, 0.42, 0.20, segs=6)
    return m


def build_stream_bridge() -> _Mesh:
    """4.0 m x 1.1 m railed bridge parapet segment along local X (72 tris)."""
    m = _Mesh()
    for sx in (-1.75, 0.0, 1.75):
        m.add_box((sx, 0.0, 0.475), (0.045, 0.045, 0.625))
    m.add_box((0.0, 0.0, 1.04), (2.0, 0.055, 0.04))
    m.add_box((0.0, 0.0, 0.58), (2.0, 0.04, 0.03))
    m.add_box((0.0, 0.0, 0.04), (2.0, 0.08, 0.14))
    return m


def _material(name: str, rgba: list[float], metallic: float, roughness: float, ground_type: str = "METAL") -> dict:
    return {
        "name": name,
        "mapTo": name,
        "class": "Material",
        "persistentId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"beamngEarth:de_village:{name}")),
        "Stages": [
            {
                "baseColorFactor": rgba,
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
            {},
            {},
            {},
        ],
        "groundType": ground_type,
        "materialTag0": "beamng",
        "materialTag1": "beamngEarth",
        "version": 1.5,
    }


def write_assets(out_dir: Path | str = OUT_DIR) -> dict[str, int]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    specs = (
        ("bne_de_hop_pole.dae", MAT_HOP_POLE, build_hop_pole()),
        ("bne_de_hop_string.dae", MAT_HOP_STRING, build_hop_string()),
        ("bne_de_stream_bank.dae", MAT_STREAM_BANK, build_stream_bank()),
        ("bne_de_stream_bridge.dae", MAT_STREAM_BRIDGE, build_stream_bridge()),
    )
    counts: dict[str, int] = {}
    for filename, mat, mesh in specs:
        assert mesh.tri_count < 200, f"{filename} exceeded 200 tris ({mesh.tri_count})"
        dae.write_grid_dae(
            str(out / filename),
            mesh.positions,
            mesh.uvs,
            mesh.tris,
            material=mat,
            normals=mesh.normals,
        )
        counts[filename] = mesh.tri_count

    materials = {
        MAT_HOP_POLE: _material(MAT_HOP_POLE, [0.38, 0.28, 0.18, 1.0], 0.0, 0.86, "WOOD"),
        MAT_HOP_STRING: _material(MAT_HOP_STRING, [0.22, 0.34, 0.16, 1.0], 0.2, 0.65, "WOOD"),
        MAT_STREAM_BANK: _material(MAT_STREAM_BANK, [0.36, 0.38, 0.31, 1.0], 0.0, 0.88, "ROCK"),
        MAT_STREAM_BRIDGE: _material(MAT_STREAM_BRIDGE, [0.54, 0.56, 0.58, 1.0], 0.65, 0.42, "METAL"),
    }
    (out / "main.materials.json").write_text(json.dumps(materials, indent=2) + "\n", encoding="utf-8")
    return counts


if __name__ == "__main__":
    summary = write_assets()
    print("Wrote DE village props:", json.dumps(summary))
