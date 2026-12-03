"""Germany (DE) Street-Level Immersion Enhancer (`BNE_DE_STREET_IMMERSION`).

Modular Python-side package adding German street name signs, illuminated
commercial shopfront fascias, and residential front-yard hedges/fences inside
German national borders (`server/germany.py`). Completely inert when disabled.

Also provides the deterministic `TileDiskCache` (`get_cached_tile` /
`put_cached_tile`) keyed by tile coordinates `(tx, ty)` and a content/package
hash so revisited routes and towns stream in `< 5 ms` with zero Python/OSM
recomputation.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile

PACKAGE_VERSION = 1

_DTILE_MAGIC = b"BNGE_DTILE_V1\x00"
_HEADER_FMT = "<14sII"  # magic (14), meta_len (4), file_count (4)
_FILE_NAME_FMT = "<H"
_FILE_DATA_FMT = "<I"


def enabled() -> bool:
    """Return whether `BNE_DE_STREET_IMMERSION` is enabled."""
    try:
        import de_enhancer

        return bool(de_enhancer.enabled())
    except Exception:
        return False


def _canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def compute_tile_content_hash(
    tx: int,
    ty: int,
    *,
    package_version: int = PACKAGE_VERSION,
    detail_level: str | None = None,
    content_parts: tuple | list = (),
) -> str:
    """Compute a deterministic 24-hex-char SHA-256 content hash for a tile."""
    h = hashlib.sha256()
    payload = {
        "tx": int(tx),
        "ty": int(ty),
        "pkg": int(package_version),
        "detail": detail_level,
        "parts": list(content_parts),
    }
    h.update(_canonical_json(payload).encode("utf-8"))
    return h.hexdigest()[:24]


def _apply_subs(data: bytes, subs: list[tuple[str, str]] | None) -> bytes:
    if not subs:
        return data
    text = data.decode("utf-8")
    for src, dst in subs:
        if src in text:
            text = text.replace(src, dst)
    return text.encode("utf-8")


def _write_atomic(path: str, data: bytes) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".dtile_", dir=parent or ".")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class TileDiskCache:
    """Deterministic binary disk cache for built road/immersion tiles.

    Each entry is stored at `<cache_dir>/<namespace>/<tx>_<ty>_<hash>.dtile`
    using a flat length-prefixed binary envelope so cache hits unpack and
    materialize in `< 5 ms` with zero Python/OSM recomputation.
    """

    def __init__(self, cache_dir: str, namespace: str = "de_tiles") -> None:
        self.cache_dir = str(cache_dir)
        self.namespace = str(namespace)
        self.root = os.path.join(self.cache_dir, self.namespace)

    def path_for(self, tx: int, ty: int, content_hash: str) -> str:
        safe_hash = "".join(c for c in str(content_hash) if c.isalnum() or c in ("-", "_"))[:64]
        return os.path.join(self.root, f"{int(tx)}_{int(ty)}_{safe_hash}.dtile")

    def has(self, tx: int, ty: int, content_hash: str) -> bool:
        return os.path.isfile(self.path_for(tx, ty, content_hash))

    def get(
        self,
        tx: int,
        ty: int,
        content_hash: str,
        *,
        out_dir: str | None = None,
        subs: list[tuple[str, str]] | None = None,
    ) -> dict | None:
        path = self.path_for(tx, ty, content_hash)
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            return None

        hdr_size = struct.calcsize(_HEADER_FMT)
        if len(raw) < hdr_size:
            return None
        magic, meta_len, file_count = struct.unpack_from(_HEADER_FMT, raw, 0)
        if magic != _DTILE_MAGIC:
            return None
        pos = hdr_size
        if pos + meta_len > len(raw):
            return None
        try:
            meta = json.loads(raw[pos : pos + meta_len].decode("utf-8"))
        except Exception:
            return None
        pos += meta_len

        if out_dir is not None and file_count > 0:
            os.makedirs(out_dir, exist_ok=True)
            name_hdr = struct.calcsize(_FILE_NAME_FMT)
            data_hdr = struct.calcsize(_FILE_DATA_FMT)
            for _ in range(file_count):
                if pos + name_hdr > len(raw):
                    return None
                (name_len,) = struct.unpack_from(_FILE_NAME_FMT, raw, pos)
                pos += name_hdr
                if pos + name_len + data_hdr > len(raw):
                    return None
                rel_name = raw[pos : pos + name_len].decode("utf-8")
                pos += name_len
                (data_len,) = struct.unpack_from(_FILE_DATA_FMT, raw, pos)
                pos += data_hdr
                if pos + data_len > len(raw):
                    return None
                blob = raw[pos : pos + data_len]
                pos += data_len
                out_name = rel_name
                if subs:
                    for src, dst in subs:
                        if src in out_name:
                            out_name = out_name.replace(src, dst)
                if out_name.endswith(".json") and subs:
                    blob = _apply_subs(blob, subs)
                _write_atomic(os.path.join(out_dir, os.path.basename(out_name)), blob)

        return meta

    def put(
        self,
        tx: int,
        ty: int,
        content_hash: str,
        meta: dict,
        *,
        files: dict[str, bytes] | None = None,
    ) -> str:
        meta_bytes = json.dumps(meta, separators=(",", ":")).encode("utf-8")
        file_items = list((files or {}).items())
        chunks = [
            struct.pack(_HEADER_FMT, _DTILE_MAGIC, len(meta_bytes), len(file_items)),
            meta_bytes,
        ]
        for name, data in file_items:
            name_b = str(name).encode("utf-8")
            data_b = bytes(data)
            chunks.append(struct.pack(_FILE_NAME_FMT, len(name_b)))
            chunks.append(name_b)
            chunks.append(struct.pack(_FILE_DATA_FMT, len(data_b)))
            chunks.append(data_b)

        dest = self.path_for(tx, ty, content_hash)
        _write_atomic(dest, b"".join(chunks))
        return dest


def get_cached_tile(
    cache_dir: str,
    tx: int,
    ty: int,
    content_hash: str,
    *,
    out_dir: str | None = None,
    subs: list[tuple[str, str]] | None = None,
    namespace: str = "de_tiles",
) -> dict | None:
    """Fetch a cached tile from `TileDiskCache` or return `None` on miss."""
    if not cache_dir or not content_hash:
        return None
    return TileDiskCache(cache_dir, namespace=namespace).get(
        tx, ty, content_hash, out_dir=out_dir, subs=subs
    )


def put_cached_tile(
    cache_dir: str,
    tx: int,
    ty: int,
    content_hash: str,
    meta: dict,
    *,
    files: dict[str, bytes] | None = None,
    namespace: str = "de_tiles",
) -> str | None:
    """Persist a built tile into `TileDiskCache`."""
    if not cache_dir or not content_hash:
        return None
    return TileDiskCache(cache_dir, namespace=namespace).put(
        tx, ty, content_hash, meta, files=files
    )


__all__ = [
    "PACKAGE_VERSION",
    "TileDiskCache",
    "bridges_tunnels_de",
    "compute_tile_content_hash",
    "enabled",
    "get_cached_tile",
    "put_cached_tile",
]
