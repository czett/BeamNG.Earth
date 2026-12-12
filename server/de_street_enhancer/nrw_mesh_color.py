"""NRW OpenGeodata 3D-Mesh (b3dm) wall-color extractor with offline disk cache.

Parses Cesium 3D Tiles `b3dm` payloads and embedded glTF 2.0 `glTF` binary
chunks to extract median vertical-face (`|nz| < 0.35`) wall RGB colors and
brick-like texture/color contrast. Strictly guarded to North Rhine-Westphalia
(`50.3 <= lat <= 52.6`, `5.8 <= lon <= 9.5`) with graceful offline fallback.
"""

import json
import math
import os
import struct
import urllib.request
import numpy as np

NRW_LAT_MIN = 50.3
NRW_LAT_MAX = 52.6
NRW_LON_MIN = 5.8
NRW_LON_MAX = 9.5

# NRW OpenGeodata 3D-Mesh (LoD2 textured / 3D Tiles) base endpoint
NRW_3DMESH_BASE_URL = "https://www.opengeodata.nrw.de/produkte/geobasis/3dg/3d-mesh"

_B3DM_HEADER_FMT = "<4s6I"
_B3DM_HEADER_SIZE = struct.calcsize(_B3DM_HEADER_FMT)  # 28 bytes
_GLB_HEADER_FMT = "<4s2I"
_GLB_HEADER_SIZE = struct.calcsize(_GLB_HEADER_FMT)    # 12 bytes
_GLB_CHUNK_HDR_FMT = "<2I"
_GLB_CHUNK_HDR_SIZE = struct.calcsize(_GLB_CHUNK_HDR_FMT)

_GLB_CHUNK_JSON = 0x4E4F534A  # b"JSON"
_GLB_CHUNK_BIN = 0x004E4942   # b"BIN\x00"

_ACCESSOR_TYPE_COUNTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}

_COMPONENT_DTYPES = {
    5120: np.dtype("<i1"),
    5121: np.dtype("<u1"),
    5122: np.dtype("<i2"),
    5123: np.dtype("<u2"),
    5125: np.dtype("<u4"),
    5126: np.dtype("<f4"),
}


def is_in_nrw(lat: float | None, lon: float | None) -> bool:
    """True when `(lat, lon)` falls within North Rhine-Westphalia bounds."""
    if lat is None or lon is None:
        return False
    try:
        la = float(lat)
        lo = float(lon)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    return NRW_LAT_MIN <= la <= NRW_LAT_MAX and NRW_LON_MIN <= lo <= NRW_LON_MAX


def _read_accessor(gltf: dict, bin_buf: bytes, accessor_idx: int) -> np.ndarray | None:
    accessors = gltf.get("accessors") or []
    buffer_views = gltf.get("bufferViews") or []
    if not (0 <= accessor_idx < len(accessors)):
        return None
    acc = accessors[accessor_idx]
    bv_idx = acc.get("bufferView")
    if bv_idx is None or not (0 <= bv_idx < len(buffer_views)):
        return None
    bv = buffer_views[bv_idx]
    comp_type = acc.get("componentType")
    acc_type = acc.get("type")
    count = int(acc.get("count") or 0)
    if comp_type not in _COMPONENT_DTYPES or acc_type not in _ACCESSOR_TYPE_COUNTS or count <= 0:
        return None

    dtype = _COMPONENT_DTYPES[comp_type]
    n_comp = _ACCESSOR_TYPE_COUNTS[acc_type]
    elem_size = dtype.itemsize * n_comp
    stride = int(bv.get("byteStride") or elem_size)
    offset = int(bv.get("byteOffset") or 0) + int(acc.get("byteOffset") or 0)
    if offset < 0 or stride < elem_size:
        return None
    end_needed = offset + (count - 1) * stride + elem_size
    if end_needed > len(bin_buf):
        return None

    if stride == elem_size:
        arr = np.frombuffer(bin_buf, dtype=dtype, count=count * n_comp, offset=offset)
        out = arr.reshape((count, n_comp)) if n_comp > 1 else arr.copy()
    else:
        raw = np.frombuffer(bin_buf, dtype=np.uint8, count=(count - 1) * stride + elem_size, offset=offset)
        idx_grid = np.arange(count)[:, None] * stride + np.arange(elem_size)[None, :]
        out = raw[idx_grid].view(dtype)
        out = out.reshape((count, n_comp)) if n_comp > 1 else out.reshape((count,))
    return out


def _normalize_colors(arr: np.ndarray, comp_type: int) -> np.ndarray:
    rgb = arr[:, :3].astype(np.float64)
    if comp_type == 5121:  # uint8
        rgb = rgb / 255.0
    elif comp_type == 5123:  # uint16
        rgb = rgb / 65535.0
    return np.clip(rgb, 0.0, 1.0) * 255.0


def _compute_vertex_normals_from_triangles(pos: np.ndarray, indices: np.ndarray | None) -> np.ndarray | None:
    if len(pos) < 3:
        return None
    if indices is None:
        n_tri = len(pos) // 3
        if n_tri == 0:
            return None
        tris = pos[: n_tri * 3].reshape((n_tri, 3, 3))
        v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
        fn = np.cross(v1 - v0, v2 - v0)
        lens = np.linalg.norm(fn, axis=1, keepdims=True)
        fn = np.where(lens > 1e-8, fn / np.maximum(lens, 1e-8), 0.0)
        return np.repeat(fn, 3, axis=0)

    idx_flat = indices.reshape(-1).astype(np.int64)
    n_tri = len(idx_flat) // 3
    if n_tri == 0:
        return None
    idx_tris = idx_flat[: n_tri * 3].reshape((n_tri, 3))
    if idx_tris.max() >= len(pos) or idx_tris.min() < 0:
        return None
    v0 = pos[idx_tris[:, 0]]
    v1 = pos[idx_tris[:, 1]]
    v2 = pos[idx_tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    lens = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = np.where(lens > 1e-8, fn / np.maximum(lens, 1e-8), 0.0)
    v_norm = np.zeros_like(pos, dtype=np.float64)
    np.add.at(v_norm, idx_tris[:, 0], fn)
    np.add.at(v_norm, idx_tris[:, 1], fn)
    np.add.at(v_norm, idx_tris[:, 2], fn)
    v_lens = np.linalg.norm(v_norm, axis=1, keepdims=True)
    return np.where(v_lens > 1e-8, v_norm / np.maximum(v_lens, 1e-8), 0.0)


def extract_b3dm_wall_color(b3dm_bytes: bytes) -> dict | None:
    """Extract median vertical-face wall RGB and brick-likeness from a `b3dm` payload."""
    if not isinstance(b3dm_bytes, (bytes, bytearray, memoryview)) or len(b3dm_bytes) < _B3DM_HEADER_SIZE:
        return None

    magic, version, byte_len, ft_json_len, ft_bin_len, bt_json_len, bt_bin_len = struct.unpack_from(
        _B3DM_HEADER_FMT, b3dm_bytes, 0
    )
    if magic != b"b3dm" or version != 1:
        return None

    glb_offset = _B3DM_HEADER_SIZE + ft_json_len + ft_bin_len + bt_json_len + bt_bin_len
    if glb_offset + _GLB_HEADER_SIZE > len(b3dm_bytes):
        return None

    glb_magic, glb_version, glb_len = struct.unpack_from(_GLB_HEADER_FMT, b3dm_bytes, glb_offset)
    if glb_magic != b"glTF" or glb_version != 2:
        return None

    glb_end = min(len(b3dm_bytes), glb_offset + glb_len)
    pos = glb_offset + _GLB_HEADER_SIZE
    gltf = None
    bin_buf = b""

    while pos + _GLB_CHUNK_HDR_SIZE <= glb_end:
        chunk_len, chunk_type = struct.unpack_from(_GLB_CHUNK_HDR_FMT, b3dm_bytes, pos)
        pos += _GLB_CHUNK_HDR_SIZE
        if pos + chunk_len > glb_end:
            break
        chunk_data = bytes(b3dm_bytes[pos : pos + chunk_len])
        if chunk_type == _GLB_CHUNK_JSON and gltf is None:
            try:
                gltf = json.loads(chunk_data.decode("utf-8").rstrip("\x00 "))
            except Exception:
                return None
        elif chunk_type == _GLB_CHUNK_BIN and not bin_buf:
            bin_buf = chunk_data
        pos += chunk_len

    if not isinstance(gltf, dict):
        return None

    materials = gltf.get("materials") or []
    accessors = gltf.get("accessors") or []
    rgb_samples: list[np.ndarray] = []

    for mesh in gltf.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            pos_idx = attrs.get("POSITION")
            if pos_idx is None:
                continue
            pos_arr = _read_accessor(gltf, bin_buf, int(pos_idx))
            if pos_arr is None or pos_arr.ndim != 2 or pos_arr.shape[1] < 3:
                continue

            norm_idx = attrs.get("NORMAL")
            norm_arr = _read_accessor(gltf, bin_buf, int(norm_idx)) if norm_idx is not None else None
            if norm_arr is None or len(norm_arr) != len(pos_arr):
                ind_idx = prim.get("indices")
                ind_arr = _read_accessor(gltf, bin_buf, int(ind_idx)) if ind_idx is not None else None
                norm_arr = _compute_vertex_normals_from_triangles(pos_arr, ind_arr)
                if norm_arr is None:
                    continue

            n_len = min(len(pos_arr), len(norm_arr))
            vert_mask = np.abs(norm_arr[:n_len, 2]) < 0.35
            if not np.any(vert_mask):
                continue

            col_idx = attrs.get("COLOR_0")
            if col_idx is not None and 0 <= int(col_idx) < len(accessors):
                col_arr = _read_accessor(gltf, bin_buf, int(col_idx))
                if col_arr is not None and len(col_arr) >= n_len and col_arr.shape[1] >= 3:
                    comp_t = int(accessors[int(col_idx)].get("componentType") or 5126)
                    c255 = _normalize_colors(col_arr[:n_len], comp_t)[vert_mask]
                    rgb_samples.append(c255)
                    continue

            # Fall back to material baseColorFactor
            base_rgb = np.array([204.0, 200.0, 192.0], dtype=np.float64)
            mat_idx = prim.get("material")
            if mat_idx is not None and 0 <= int(mat_idx) < len(materials):
                mat = materials[int(mat_idx)]
                pbr = mat.get("pbrMetallicRoughness") or {}
                bcf = pbr.get("baseColorFactor")
                if not bcf:
                    ext = (mat.get("extensions") or {}).get("KHR_materials_pbrSpecularGlossiness") or {}
                    bcf = ext.get("diffuseFactor")
                if isinstance(bcf, (list, tuple)) and len(bcf) >= 3:
                    base_rgb = np.clip(np.asarray(bcf[:3], dtype=np.float64), 0.0, 1.0) * 255.0
            n_vert = int(np.count_nonzero(vert_mask))
            rgb_samples.append(np.repeat(base_rgb[None, :], n_vert, axis=0))

    if not rgb_samples:
        return None

    all_rgb = np.concatenate(rgb_samples, axis=0)
    med = np.median(all_rgb, axis=0)
    wall_rgb = (
        max(0, min(255, int(round(float(med[0]))))),
        max(0, min(255, int(round(float(med[1]))))),
        max(0, min(255, int(round(float(med[2]))))),
    )
    lum = 0.2126 * all_rgb[:, 0] + 0.7152 * all_rgb[:, 1] + 0.0722 * all_rgb[:, 2]
    contrast = float(np.std(lum)) if len(lum) > 1 else 0.0
    r, g, b = wall_rgb
    is_brick_like = bool(contrast >= 10.0 and r > g >= b and (r - b) >= 18)

    return {
        "wall_rgb": wall_rgb,
        "contrast": round(contrast, 3),
        "is_brick_like": is_brick_like,
        "sample_count": int(len(all_rgb)),
    }


def _cache_path(cache_dir: str, lat: float, lon: float) -> str:
    key = f"{float(lat):.5f}_{float(lon):.5f}"
    return os.path.join(str(cache_dir), "nrw_b3dm", f"{key}.json")


def _read_cached(cache_dir: str | None, lat: float, lon: float) -> dict | None:
    if not cache_dir:
        return None
    path = _cache_path(cache_dir, lat, lon)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("wall_rgb"), (list, tuple)) and len(data["wall_rgb"]) == 3:
            data["wall_rgb"] = tuple(int(c) for c in data["wall_rgb"])
            return data
    except Exception:
        return None
    return None


def _write_cached(cache_dir: str | None, lat: float, lon: float, data: dict) -> None:
    if not cache_dir or not data:
        return
    path = _cache_path(cache_dir, lat, lon)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, separators=(",", ":"))
        os.replace(tmp, path)
    except Exception:
        pass


def sample_wall_color(
    lat: float | None,
    lon: float | None,
    *,
    cache_dir: str | None = None,
    allow_network: bool = False,
    timeout_s: float = 1.5,
) -> dict | None:
    """Sample NRW 3D-Mesh wall RGB at `(lat, lon)` with disk cache and offline fallback."""
    if not is_in_nrw(lat, lon):
        return None
    la, lo = float(lat), float(lon)

    cached = _read_cached(cache_dir, la, lo)
    if cached is not None:
        return cached

    if not allow_network:
        return None

    timeout = max(0.1, min(1.5, float(timeout_s)))
    url = f"{NRW_3DMESH_BASE_URL}/tile_{la:.4f}_{lo:.4f}.b3dm"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BeamNG.Earth/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            raw = resp.read()
    except Exception:
        return None

    parsed = extract_b3dm_wall_color(raw)
    if parsed is not None:
        _write_cached(cache_dir, la, lo, parsed)
    return parsed


def sample_tile_wall_colors(
    buildings,
    *,
    cache_dir: str | None = None,
    allow_network: bool = False,
    timeout_s: float = 1.5,
) -> dict:
    """Batch-sample NRW 3D-Mesh wall colors for a tile's buildings.

    `buildings` may yield `(key, lat, lon)`, dicts with `lat`/`lon`, or `spec`
    objects with `_de_lat`/`_de_lon` (or `lat`/`lon`). Returns `{key: result}`.
    """
    if not buildings or (not allow_network and not cache_dir):
        return {}

    out: dict = {}
    for idx, item in enumerate(buildings):
        key = idx
        lat = lon = None
        if isinstance(item, tuple):
            if len(item) >= 3:
                key, lat, lon = item[0], item[1], item[2]
            elif len(item) == 2:
                lat, lon = item[0], item[1]
        elif isinstance(item, dict):
            key = item.get("key", item.get("id", idx))
            lat = item.get("_de_lat", item.get("lat"))
            lon = item.get("_de_lon", item.get("lon"))
        else:
            key = getattr(item, "name", None) or id(item)
            lat = getattr(item, "_de_lat", getattr(item, "lat", None))
            lon = getattr(item, "_de_lon", getattr(item, "lon", None))

        if not is_in_nrw(lat, lon):
            continue
        res = sample_wall_color(
            lat,
            lon,
            cache_dir=cache_dir,
            allow_network=allow_network,
            timeout_s=timeout_s,
        )
        if res is not None:
            out[key] = res
    return out
