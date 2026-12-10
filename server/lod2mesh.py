"""Compact z14 LoD2 3D roof-mesh shard loader and lookup.

Reads z14 `.npz` shards built by `tools/build_lod2_mesh.py`, storing cm-precision
`int16` 3D roof faces, `ridge_az`, and `face_flags` per building.
"""
import io
import math
import os
import threading

import numpy as np
import dmath

ZOOM = 14
CELL_M = 32.0
MATCH_M = 12.0


def tile_of(lat, lon, zoom=ZOOM):
    """(x, y) of the web-mercator z14 tile at lat, lon."""
    n = 1 << zoom
    r = math.radians(float(lat))
    x = int((float(lon) + 180.0) / 360.0 * n)
    y = int((1.0 - dmath.asinh(dmath.tan(r)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def tiles_over(south, west, north, east, zoom=ZOOM):
    """[(x, y)] of z14 tiles covering the lat/lon bounding box."""
    x0, y0 = tile_of(north, west, zoom)
    x1, y1 = tile_of(south, east, zoom)
    return [(x, y) for x in range(min(x0, x1), max(x0, x1) + 1)
            for y in range(min(y0, y1), max(y0, y1) + 1)]


def decode(body):
    """Decode compressed `.npz` bytes into a dict of numpy arrays (empty dict if `body` is empty)."""
    if not body:
        return {}
    with np.load(io.BytesIO(body), allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


class Source:
    """Thread-safe LRU-cached loader for z14 LoD2 mesh shards."""

    def __init__(self, cache_dir=None, local=None, folder="lod2mesh"):
        self.cache_dir = cache_dir
        self.local = local or os.environ.get("BNE_LOD2_MESH_DIR") or None
        self.folder = folder
        self.lock = threading.Lock()
        self.shards = {}

    def shard(self, x, y):
        with self.lock:
            got = self.shards.get((x, y))
        if got is not None:
            return got
        path = (
            os.path.join(self.local, str(x), f"{y}.npz")
            if self.local
            else (os.path.join(self.cache_dir, "pagesdata", self.folder, f"{x}_{y}.npz")
                  if self.cache_dir else None)
        )
        body = b""
        if path:
            try:
                with open(path, "rb") as fh:
                    body = fh.read()
            except OSError:
                body = b""
        got = decode(body)
        with self.lock:
            self.shards[(x, y)] = got
        return got


class Matcher:
    """Spatial-grid lookup of LoD2 3D roof faces by building centroid `(lat, lon)`."""

    def __init__(self, shards):
        self.shards = [s for s in shards if s and len(s.get("lat", ()))]
        self.grid = {}
        self.lat0 = 0.0
        self.k = 111320.0
        if self.shards:
            self.lat0 = float(self.shards[0]["lat"][0]) * 1e-7
            self.k = 111320.0 * max(0.1, dmath.cos(math.radians(self.lat0)))
        for si, s in enumerate(self.shards):
            lats = s["lat"].astype(np.float64) * 1e-7
            lons = s["lon"].astype(np.float64) * 1e-7
            for bi in range(len(lats)):
                cell = self._cell(float(lats[bi]), float(lons[bi]))
                self.grid.setdefault(cell, []).append((si, bi, float(lats[bi]), float(lons[bi])))

    def _cell(self, lat, lon):
        return int(math.floor(lat * 111320.0 / CELL_M)), int(math.floor(lon * self.k / CELL_M))

    def match(self, lat, lon, max_dist_m=MATCH_M):
        """Return `{faces, face_flags, ridge_az, z_eave}` in local metres, or None."""
        if not self.shards:
            return None
        cy, cx = self._cell(lat, lon)
        best = None
        best_d = float(max_dist_m)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for si, bi, rlat, rlon in self.grid.get((cy + dy, cx + dx), ()):
                    d = math.hypot((rlat - lat) * 111320.0, (rlon - lon) * self.k)
                    if d < best_d:
                        best_d = d
                        best = (si, bi)
        if best is None:
            return None
        si, bi = best
        s = self.shards[si]
        f0, f1 = int(s["face_off"][bi]), int(s["face_off"][bi + 1])
        ze = float(s["z_eave_cm"][bi]) * 0.01
        raz_raw = int(s["ridge_az"][bi])
        raz = None if raz_raw == 65535 else float(raz_raw) * 0.01
        faces = []
        flags = []
        verts = s["verts_cm"]
        voff = s["vert_off"]
        for fi in range(f0, f1):
            v0, v1 = int(voff[fi]), int(voff[fi + 1])
            pts = verts[v0:v1].astype(np.float64) * 0.01
            pts[:, 2] += ze
            faces.append(pts.tolist())
            flags.append(int(s["face_flags"][fi]))
        return {
            "faces": faces,
            "face_flags": flags,
            "ridge_az": raz,
            "z_eave": ze,
        }
