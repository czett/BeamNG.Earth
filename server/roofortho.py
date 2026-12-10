"""High-resolution z19 (~0.19 m/px) roof orthophoto fetcher & ENU warp (Phase 2C).

Fetches z19 DOP20 WMS (``roof_export=2`` per z17 parent, 1024x1024 px) and
regional XYZ tiles asynchronously under ``RoofPhotoFuture``, warps them via
``earthfast.PhotoCanvas.warp_mesh`` into a tile ENU buffer (1536x1536, ~0.18 m/px,
12 m pad), and automatically falls back to z17 when z19 is unavailable or fails.
"""
from concurrent.futures import ThreadPoolExecutor
import io
import logging
import os
import threading

import numpy as np
from PIL import Image

import cache as cachemod
import fast
import imagery
import missindex
import netfetch
import staging

log = logging.getLogger("earthd.roofortho")

ROOF_ORTHO_PX = 1536
ROOF_ORTHO_RES_M = 0.18
ROOF_ORTHO_PAD_M = 12.0
ROOF_ORTHO_MIN_COVERAGE = 0.45
ROOF_ORTHO_WAIT_S = 8.0
ROOF_ORTHO_Z19 = 19
ROOF_ORTHO_MAX_MOSAIC = 256

_POOL = None
_POOL_LOCK = threading.Lock()
_FETCHER = None
_FETCHER_LOCK = threading.Lock()
_EXPORT_LOCKS = {}
_EXPORT_LOCKS_LOCK = threading.Lock()


class RoofOrthoBuffer:
    """Warped ENU roof orthophoto buffer (rows north to south over [x0, x0+size] x [y0, y0+size])."""

    def __init__(self, rgb, x0, y0, size, res_m=None, zoom_used=19, source="", coverage=1.0):
        self.rgb = np.ascontiguousarray(rgb, np.uint8)
        self.x0 = float(x0)
        self.y0 = float(y0)
        self.size = float(size)
        w = max(1, int(self.rgb.shape[1]))
        self.res_m = float(res_m) if res_m is not None else self.size / w
        self.zoom_used = int(zoom_used)
        self.source = str(source)
        self.coverage = float(coverage)

    def colours(self, rings):
        """(n, 3) sRGB roof colours for footprint rings, compatible with buildings.RoofPhoto."""
        import buildings
        return buildings.RoofPhoto(self.rgb, self.x0, self.y0, self.size).colours(rings)


def _get_fetcher():
    global _FETCHER
    with _FETCHER_LOCK:
        if _FETCHER is None:
            _FETCHER = netfetch.Fetcher()
        return _FETCHER


def _tile_paths(cache_dir, src_name, z, tx, ty):
    root = os.path.join(os.fspath(cache_dir), "roofortho", src_name, str(z), str(tx))
    return os.path.join(root, f"{ty}.jpg"), os.path.join(root, f"{ty}.miss")


def _is_nodata_tile(arr, nodata):
    """True when an export/XYZ tile is uniform/blank or outside service coverage."""
    if arr.size == 0:
        return True
    span = int(arr.max()) - int(arr.min())
    if span <= imagery.BLANK_RANGE:
        return True
    if nodata == "white":
        white = (arr[:, :, 0] >= imagery.NODATA_WHITE_MIN) & (arr[:, :, 1] >= imagery.NODATA_WHITE_MIN) & (
            arr[:, :, 2] >= imagery.NODATA_WHITE_MIN
        )
        if float(np.mean(white)) > imagery.NODATA_WHITE_SHARE:
            return True
    else:
        dark = (arr[:, :, 0] <= imagery.NODATA_MAX) & (arr[:, :, 1] <= imagery.NODATA_MAX) & (
            arr[:, :, 2] <= imagery.NODATA_MAX
        )
        if float(np.mean(dark)) > imagery.NODATA_SHARE:
            return True
    return False


def _write_jpeg(path, arr):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=92)
    data = buf.getvalue()
    tmp = staging.tmp_for(path)
    with open(tmp, "wb") as f:
        f.write(data)
    staging.replace(tmp, path)
    return data


def _fetch_z19_export_parent(src, z, tx, ty, cache_dir, fetcher, kind):
    """Fetch one z17 parent (roof_export=2 -> 1024x1024) and split into 4x4 z19 256x256 tiles."""
    k = src.roof_export
    px_p, py_p = tx >> k, ty >> k
    pkey = (src.name, z - k, px_p, py_p)
    with _EXPORT_LOCKS_LOCK:
        lock = _EXPORT_LOCKS.setdefault(pkey, threading.Lock())
    with lock:
        path, miss = _tile_paths(cache_dir, src.name, z, tx, ty)
        if os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        if missindex.when(miss) is not None:
            return None
        mb = imagery.mercator_bbox(z - k, px_p, py_p)
        url = src.url.format(
            bbox=",".join(f"{v:.3f}" for v in mb),
            bbox4326=imagery.lat_lon_bbox(mb),
            size=imagery.TILE << k,
        )
        if fetcher.miss_alive(miss, url):
            return None
        try:
            r = fetcher.get(url, kind=kind)
            im = Image.open(io.BytesIO(r.body)).convert("RGB")
        except netfetch.NotFound:
            missindex.record(miss, cachemod.DiskCache(os.path.join(os.fspath(cache_dir), "roofortho")))
            return None
        except (netfetch.FetchError, OSError, ValueError):
            return None
        target = imagery.TILE << k
        if im.size != (target, target):
            im = im.resize((target, target), Image.BILINEAR)
        arr = np.asarray(im, dtype=np.uint8)
        n_sub = 1 << k
        bx, by = px_p << k, py_p << k
        req_bytes = None
        for sy in range(n_sub):
            for sx in range(n_sub):
                cx, cy = bx + sx, by + sy
                sub = arr[sy * imagery.TILE:(sy + 1) * imagery.TILE, sx * imagery.TILE:(sx + 1) * imagery.TILE]
                cpath, cmiss = _tile_paths(cache_dir, src.name, z, cx, cy)
                if _is_nodata_tile(sub, src.nodata):
                    os.makedirs(os.path.dirname(cmiss), exist_ok=True)
                    missindex.record(cmiss, cachemod.DiskCache(os.path.join(os.fspath(cache_dir), "roofortho")))
                    continue
                data = _write_jpeg(cpath, sub)
                if cx == tx and cy == ty:
                    req_bytes = data
        return req_bytes


def _fetch_z19_xyz_tile(src, z, tx, ty, cache_dir, fetcher, kind):
    """Fetch one z19 XYZ/TMS tile and cache on disk."""
    path, miss = _tile_paths(cache_dir, src.name, z, tx, ty)
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    if missindex.when(miss) is not None:
        return None
    tms_y = (1 << z) - 1 - ty
    url = src.url.format(z=z, x=tx, y=ty, ty=tms_y)
    if fetcher.miss_alive(miss, url):
        return None
    try:
        r = fetcher.get(url, kind=kind)
        im = Image.open(io.BytesIO(r.body)).convert("RGB")
    except netfetch.NotFound:
        os.makedirs(os.path.dirname(miss), exist_ok=True)
        missindex.record(miss, cachemod.DiskCache(os.path.join(os.fspath(cache_dir), "roofortho")))
        return None
    except (netfetch.FetchError, OSError, ValueError):
        return None
    if im.size != (imagery.TILE, imagery.TILE):
        im = im.resize((imagery.TILE, imagery.TILE), Image.BILINEAR)
    arr = np.asarray(im, dtype=np.uint8)
    if _is_nodata_tile(arr, src.nodata):
        os.makedirs(os.path.dirname(miss), exist_ok=True)
        missindex.record(miss, cachemod.DiskCache(os.path.join(os.fspath(cache_dir), "roofortho")))
        return None
    return _write_jpeg(path, arr)


def _fetch_z19_source(src, frame, qx0, qy0, size, px, cache_dir, online, urgent):
    """Try fetching and warping z19 imagery for `src` via PhotoCanvas.warp_mesh."""
    cells = min(imagery.MESH_CELLS, px)
    cw = px // cells
    where = imagery.EnuSquare(frame, qx0, qy0, size)
    grid = imagery._photo_grid(where, cells)
    mesh = grid.project(ROOF_ORTHO_Z19, ROOF_ORTHO_MAX_MOSAIC)
    if mesh is None:
        return None
    tx0, ty0, nx, ny = mesh.tiles
    fetcher = _get_fetcher() if online else None
    kind = "urgent" if urgent else "demand"
    tiles = []
    for dy in range(ny):
        ty = ty0 + dy
        for dx in range(nx):
            tx = tx0 + dx
            if not imagery.in_bounds(src, ROOF_ORTHO_Z19, tx, ty):
                continue
            path, _ = _tile_paths(cache_dir, src.name, ROOF_ORTHO_Z19, tx, ty)
            raw = None
            if os.path.exists(path):
                try:
                    with open(path, "rb") as f:
                        raw = f.read()
                except OSError:
                    raw = None
            elif online and fetcher is not None:
                if src.roof_export > 0:
                    raw = _fetch_z19_export_parent(src, ROOF_ORTHO_Z19, tx, ty, cache_dir, fetcher, kind)
                else:
                    raw = _fetch_z19_xyz_tile(src, ROOF_ORTHO_Z19, tx, ty, cache_dir, fetcher, kind)
            if raw is not None:
                tiles.append((dx, dy, raw, 255, None))
    if not tiles:
        return None
    fast.require(559, "PhotoCanvas")
    canvas = fast._ef.PhotoCanvas(px, 0)
    hits, _rh, _full, _decoded = canvas.warp_mesh(tiles, mesh, cells, cw)
    canvas.fill(list(imagery.FALLBACK_RGB), list(imagery.POLAR_RGB), None)
    cov = float(hits) / float(px * px)
    if cov < ROOF_ORTHO_MIN_COVERAGE:
        return None
    rgb = canvas.take_rgb()
    return RoofOrthoBuffer(
        rgb=rgb,
        x0=qx0,
        y0=qy0,
        size=size,
        res_m=size / float(px),
        zoom_used=ROOF_ORTHO_Z19,
        source=src.name,
        coverage=cov,
    )


def fetch_roof_ortho(frame, x0, y0, x1, y1, cache_dir, online=True, urgent=False,
                     px=ROOF_ORTHO_PX, pad=ROOF_ORTHO_PAD_M):
    """Fetch and warp z19 roof ortho into an ENU buffer (1536x1536, ~0.18 m/px, 12 m pad),
    with automatic z17 fallback when z19 is unavailable or fails."""
    if cache_dir is None:
        return None
    import buildings
    if not buildings.ROOF_PHOTO_ON:
        return None
    cells = imagery.MESH_CELLS
    px = int(-(-int(px) // cells) * cells)
    qx0 = float(x0) - float(pad)
    qy0 = float(y0) - float(pad)
    size = max(float(x1) - float(x0), float(y1) - float(y0)) + 2.0 * float(pad)
    sources = buildings._photo_sources(frame, x0, y0, x1, y1)
    for src_name in sources:
        src = imagery.SOURCES.get(src_name)
        if src is None or src.roof_max_zoom < ROOF_ORTHO_Z19:
            continue
        try:
            buf = _fetch_z19_source(src, frame, qx0, qy0, size, px, cache_dir, online, urgent)
            if buf is not None:
                return buf
        except Exception as ex:
            log.debug("z19 roof ortho %s failed (%s: %s), falling back to z17", src_name, type(ex).__name__, ex)
    # Automatic z17 fallback
    ph, _final, _until = buildings.roof_photo_final(frame, x0, y0, x1, y1, cache_dir, online=online, px=px, urgent=urgent)
    if ph is None:
        return None
    w = max(1, int(ph.rgb.shape[1]))
    return RoofOrthoBuffer(
        rgb=ph.rgb,
        x0=ph.x0,
        y0=ph.y0,
        size=ph.size,
        res_m=ph.size / float(w),
        zoom_used=17,
        source="z17_fallback",
        coverage=1.0,
    )


class RoofPhotoFuture:
    """Async z19 roof orthophoto fetcher (with automatic z17 fallback) started when a tile begins."""

    def __init__(self, frame, x0, y0, x1, y1, cache_dir, online=True, urgent=None,
                 px=ROOF_ORTHO_PX, pad=ROOF_ORTHO_PAD_M):
        global _POOL
        self.fut = None
        if cache_dir is None:
            return
        import buildings
        if not buildings.ROOF_PHOTO_ON or not buildings._photo_sources(frame, x0, y0, x1, y1):
            return
        if urgent is None:
            urgent = getattr(buildings._URGENT, "on", False)
        with _POOL_LOCK:
            if _POOL is None:
                _POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="roofortho")
        self.fut = _POOL.submit(fetch_roof_ortho, frame, x0, y0, x1, y1, cache_dir, online, bool(urgent), px, pad)

    def ortho(self, timeout=ROOF_ORTHO_WAIT_S):
        """Wait up to `timeout` seconds and return RoofOrthoBuffer or None."""
        if self.fut is None:
            return None
        try:
            return self.fut.result(timeout=timeout)
        except Exception:
            return None

    def result(self, timeout=ROOF_ORTHO_WAIT_S):
        return self.ortho(timeout=timeout)

    def colours(self, rings, timeout=ROOF_ORTHO_WAIT_S):
        """Compatibility helper returning (n, 3) sRGB colours like buildings.RoofPhotoFuture."""
        buf = self.ortho(timeout=timeout)
        if buf is None:
            return None
        return buf.colours(rings)
