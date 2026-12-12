"""Spatial k-NN neighborhood color and material propagation for German buildings.

Uses `BoxGrid(cell=40.0)` to propagate explicit OSM, NRW 3D-mesh, or Mapillary
facade colors from seeded buildings to untagged neighbors within `radius_m`,
applying subtle deterministic per-parcel variation so entire streets read
cohesively instead of random pastel noise.
"""

import json
import math
import numpy as np

try:
    from spatialgrid import BoxGrid
except ImportError:
    from server.spatialgrid import BoxGrid


def _safe_set(obj, name: str, value) -> None:
    try:
        setattr(obj, name, value)
    except AttributeError:
        pass


def _clamp_rgb255(r: float, g: float, b: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(round(r)))),
        max(0, min(255, int(round(g)))),
        max(0, min(255, int(round(b)))),
    )


def _parcel_jitter(seed, idx: int) -> tuple[int, int, int]:
    """Fast deterministic per-parcel RGB variation in [-7, +7] sRGB units."""
    try:
        s_int = int(float(seed) * 2654435761.0) & 0xFFFFFFFF
    except (TypeError, ValueError):
        s_int = hash(seed) & 0xFFFFFFFF
    x = (s_int ^ ((idx + 1) * 0x9E3779B1)) & 0xFFFFFFFF
    x = ((x ^ (x >> 16)) * 0x85EBCA6B) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 0xC2B2AE35) & 0xFFFFFFFF
    x ^= x >> 16
    # Base luminance shift (±6) plus tiny channel warmth shift (±2)
    lum = ((x & 0xFF) / 255.0 - 0.5) * 12.0
    dr = int(round(lum + (((x >> 8) & 0xF) / 15.0 - 0.5) * 4.0))
    dg = int(round(lum + (((x >> 12) & 0xF) / 15.0 - 0.5) * 2.0))
    db = int(round(lum - (((x >> 16) & 0xF) / 15.0 - 0.5) * 4.0))
    return (dr, dg, db)


def _has_explicit_seed(attrs: dict | None) -> bool:
    if not attrs:
        return False
    for k in (
        "facade_color",
        "building:colour",
        "facade_material",
        "building:material",
        "_nrw_wall_rgb",
        "_mapillary_wall_rgb",
    ):
        v = attrs.get(k)
        if v is not None and str(v).strip():
            return True
    tags = attrs.get("tags")
    if tags:
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except Exception:
                tags = None
        if isinstance(tags, dict):
            for k in ("building:colour", "building:material"):
                v = tags.get(k)
                if v is not None and str(v).strip():
                    return True
    return False


def _extract_xy_bounds(spec) -> tuple[float, float, float, float, float, float] | None:
    ring = getattr(spec, "ring", None)
    if ring is None:
        ring = getattr(spec, "gring", None)
    if ring is None:
        return None
    try:
        arr = np.asarray(ring, dtype=np.float64)
    except Exception:
        return None
    if arr.ndim != 2 or arr.shape[0] < 1 or arr.shape[1] < 2:
        return None
    xs = arr[:, 0]
    ys = arr[:, 1]
    x0 = float(xs.min())
    y0 = float(ys.min())
    x1 = float(xs.max())
    y1 = float(ys.max())
    if not (math.isfinite(x0) and math.isfinite(y0) and math.isfinite(x1) and math.isfinite(y1)):
        return None
    return (0.5 * (x0 + x1), 0.5 * (y0 + y1), x0, y0, x1, y1)


def _resolve_wall_rgb(spec, attrs: dict | None, bld_mod) -> tuple[int, int, int] | None:
    if attrs:
        for k in ("_nrw_wall_rgb", "_mapillary_wall_rgb"):
            v = attrs.get(k)
            if isinstance(v, (tuple, list)) and len(v) >= 3:
                return _clamp_rgb255(v[0], v[1], v[2])
    w = getattr(spec, "wall_rgb", None)
    if isinstance(w, (tuple, list)) and len(w) >= 3:
        return _clamp_rgb255(w[0], w[1], w[2])
    if bld_mod is not None:
        facade = getattr(spec, "facade", None)
        if facade is not None:
            look = bld_mod.LOOKS.get(facade)
            if look is not None and len(look) >= 2:
                rgb = look[1]
                return _clamp_rgb255(rgb[0] * 255.0, rgb[1] * 255.0, rgb[2] * 255.0)
    return None


def _is_brick_spec(spec, attrs: dict | None, bld_mod) -> bool:
    if getattr(spec, "facade_archetype", None) == "ruhr_brick":
        return True
    band = getattr(spec, "band", None)
    if bld_mod is not None and band == getattr(bld_mod, "BAND_BRICK", None):
        return True
    if band == "brick":
        return True
    if attrs and str(attrs.get("facade_material") or attrs.get("building:material") or "").strip().lower() == "brick":
        return True
    return False


def propagate_tile_palettes(
    items: list,
    *,
    radius_m: float = 120.0,
    nrw_samples: dict | None = None,
) -> int:
    """Propagate seeded wall colors/materials to untagged neighbors within `radius_m`.

    `items` may be a sequence of `(spec, attrs)` tuples, `(spec, ...)` tuples, or
    `spec` objects. Returns the number of untagged buildings updated.
    """
    if not items:
        return 0

    try:
        import buildings as bld_mod
    except Exception:
        bld_mod = None

    r_max = max(1.0, float(radius_m))
    r2_max = r_max * r_max

    grid = BoxGrid(cell=40.0)
    untagged: list[tuple[int, object, dict | None, float, float, str | None]] = []

    for idx, entry in enumerate(items):
        if isinstance(entry, tuple):
            spec = entry[0]
            attrs = entry[1] if len(entry) >= 2 and isinstance(entry[1], dict) else None
        else:
            spec = entry
            attrs = None

        ring = getattr(spec, "ring", None)
        if ring is None:
            ring = getattr(spec, "gring", None)
        if ring is None:
            continue
        if isinstance(ring, np.ndarray):
            if ring.ndim != 2 or ring.shape[0] < 1 or ring.shape[1] < 2:
                continue
            mid_i = ring.shape[0] >> 1
            cx = 0.5 * (float(ring[0, 0]) + float(ring[mid_i, 0]))
            cy = 0.5 * (float(ring[0, 1]) + float(ring[mid_i, 1]))
            x0 = x1 = cx
            y0 = y1 = cy
        else:
            bounds = _extract_xy_bounds(spec)
            if bounds is None:
                continue
            cx, cy, x0, y0, x1, y1 = bounds
        arch = getattr(spec, "facade_archetype", None)

        # Check nrw_samples override first
        nrw_hit = None
        if nrw_samples:
            nrw_hit = nrw_samples.get(idx) or nrw_samples.get(id(spec))
            if nrw_hit is None:
                name = getattr(spec, "name", None)
                if name is not None:
                    nrw_hit = nrw_samples.get(name)

        seeded = bool(getattr(spec, "is_color_seeded", False)) or (bool(attrs) and _has_explicit_seed(attrs))
        if isinstance(nrw_hit, dict) and nrw_hit.get("wall_rgb") is not None:
            w_rgb = _clamp_rgb255(*nrw_hit["wall_rgb"][:3])
            _safe_set(spec, "wall_rgb", w_rgb)
            is_brick = bool(nrw_hit.get("is_brick_like", False))
            seeded = True
        elif seeded:
            w_rgb = _resolve_wall_rgb(spec, attrs, bld_mod)
            is_brick = _is_brick_spec(spec, attrs, bld_mod)
        else:
            w_rgb = None
            is_brick = False

        if seeded and w_rgb is not None:
            try:
                spec.is_color_seeded = True
            except AttributeError:
                pass
            grid.add_box(x0, y0, x1, y1, (cx, cy, arch, w_rgb, is_brick))
        else:
            untagged.append((idx, spec, attrs, cx, cy, arch))

    if len(grid) == 0 or not untagged:
        return 0

    use_buckets = len(grid) >= grid.grain
    grid_items = grid._items
    buckets = grid._buckets
    cell_sz = grid.cell
    inv_cell = 1.0 / cell_sz
    gx_min = int(math.floor(grid.x0 * inv_cell))
    gx_max = int(math.floor(grid.x1 * inv_cell))
    gy_min = int(math.floor(grid.y0 * inv_cell))
    gy_max = int(math.floor(grid.y1 * inv_cell))
    updated = 0
    for idx, spec, _attrs, cx, cy, my_arch in untagged:
        same_w = 0.0
        same_r = same_g = same_b = same_brick = 0.0
        any_w = 0.0
        any_r = any_g = any_b = any_brick = 0.0

        if not use_buckets:
            for sx, sy, s_arch, s_rgb, s_brick in grid_items:
                dx = sx - cx
                dy = sy - cy
                d2 = dx * dx + dy * dy
                if d2 > r2_max:
                    continue
                w = 0.25 if d2 <= 16.0 else 1.0 / (d2 ** 0.5)
                sr, sg, sb = s_rgb
                any_w += w
                any_r += w * sr
                any_g += w * sg
                any_b += w * sb
                if s_brick:
                    any_brick += w
                if my_arch is not None and s_arch == my_arch:
                    same_w += w
                    same_r += w * sr
                    same_g += w * sg
                    same_b += w * sb
                    if s_brick:
                        same_brick += w
        else:
            ix0 = max(gx_min, int(math.floor((cx - r_max) * inv_cell)))
            ix1 = min(gx_max, int(math.floor((cx + r_max) * inv_cell)))
            iy0 = max(gy_min, int(math.floor((cy - r_max) * inv_cell)))
            iy1 = min(gy_max, int(math.floor((cy + r_max) * inv_cell)))
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    got = buckets.get((ix, iy))
                    if not got:
                        continue
                    for item_i in got:
                        sx, sy, s_arch, s_rgb, s_brick = grid_items[item_i]
                        dx = sx - cx
                        dy = sy - cy
                        d2 = dx * dx + dy * dy
                        if d2 > r2_max:
                            continue
                        w = 0.25 if d2 <= 16.0 else 1.0 / (d2 ** 0.5)
                        sr, sg, sb = s_rgb
                        any_w += w
                        any_r += w * sr
                        any_g += w * sg
                        any_b += w * sb
                        if s_brick:
                            any_brick += w
                        if my_arch is not None and s_arch == my_arch:
                            same_w += w
                            same_r += w * sr
                            same_g += w * sg
                            same_b += w * sb
                            if s_brick:
                                same_brick += w

        if same_w > 0.0:
            inv_w = 1.0 / same_w
            mr, mg, mb = same_r * inv_w, same_g * inv_w, same_b * inv_w
            brick_ratio = same_brick * inv_w
        elif any_w > 0.0:
            inv_w = 1.0 / any_w
            mr, mg, mb = any_r * inv_w, any_g * inv_w, any_b * inv_w
            brick_ratio = any_brick * inv_w
        else:
            continue

        dr, dg, db = _parcel_jitter(getattr(spec, "seed", 0.5), idx)
        r_out = int(mr + dr + 0.5)
        g_out = int(mg + dg + 0.5)
        b_out = int(mb + db + 0.5)
        new_rgb = (
            0 if r_out < 0 else (255 if r_out > 255 else r_out),
            0 if g_out < 0 else (255 if g_out > 255 else g_out),
            0 if b_out < 0 else (255 if b_out > 255 else b_out),
        )
        try:
            spec.wall_rgb = new_rgb
            spec.propagated_brick_ratio = round(brick_ratio, 3)
        except AttributeError:
            pass

        if bld_mod is not None:
            facade = getattr(spec, "facade", None)
            if facade is not None:
                cur_mat = bld_mod.LOOKS.get(facade, (bld_mod.FACADE, None))[0]
                rgb01 = (new_rgb[0] / 255.0, new_rgb[1] / 255.0, new_rgb[2] / 255.0)
                new_look = bld_mod.custom_look(cur_mat, bld_mod.tex_tint(cur_mat, rgb01))
                try:
                    spec.facade = new_look
                    if getattr(spec, "wall", None) is not None:
                        spec.wall = new_look
                except AttributeError:
                    pass

        updated += 1

    return updated
