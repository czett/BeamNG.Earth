"""The planned GPS route's upcoming corridor (routing.py's road route), fetched into the disk caches well
before the player drives it (the user, 2026-10-22: picking a route should start loading its road, bridges
etc. right away). download_ahead only looks a minute or so along the player's current heading; a 20 km
road route can wander off that heading entirely (a bridge, a one-way detour), and a player can cover it
in a few minutes at speed. Reuses netfetch "prefetch" priority exactly like download_ahead: only a host's
spare tokens, never ahead of a build's own demand fetch. Pure point/key generation only; earthd.py owns
the actual fetch loop and its pool.
"""
import math

import numpy as np

import fast
import dmath
import dnp
import mapcells

ROUTE_SAMPLE_M = 250.0      # spacing of corridor sample points along the route's cumulative arc length
SLICE_M = 500.0             # sliding-window slice width along route
WINDOW_M = 4000.0           # sliding-window lookahead [routeS, routeS + WINDOW_M]
ROUTE_SNAP_M = 250.0        # max distance from route_xy to snap car position onto the route
HIGHWAY_CLASSES = frozenset(("motorway", "trunk"))


def arc_length_points(points, max_m, step_m=ROUTE_SAMPLE_M):
    """points [[lat, lon], ...] (routing.py's simplified geometry, starting at the player) -> [(lat, lon), ...]
    sampled every step_m along the route's cumulative length, nearest first, stopping at min(max_m, the
    route's own length). Rust: earthfast route_samples."""
    if not points:
        return []
    fast.require(72, "route_samples")
    p = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    la, lo = fast._ef.route_samples(np.ascontiguousarray(p[:, 0]), np.ascontiguousarray(p[:, 1]), float(max_m),
                                    float(step_m))
    return list(zip(la.tolist(), lo.tolist()))


def need(dem, mapdata, pts, reach_m, zoom, layers):
    """No network: the deduped (nearest-first) DEM tile keys and (cell key, layer) pairs the corridor's
    sample points need. dem_keys: dict.fromkeys so order survives the dedupe, as keys_around itself does
    for its ground-parent tiles."""
    dem_keys = {}
    for la, lo in pts:
        for k in dem.keys_around(la, lo, reach_m, zoom):
            dem_keys.setdefault(k, None)
    cell_layer_pairs = []
    if layers and pts:
        lats = np.array([p[0] for p in pts])
        lons = np.array([p[1] for p in pts])
        dlat = reach_m / 111320.0
        dlon = reach_m / (111320.0 * max(0.05, dmath.cos(math.radians(float(lats[0])))))
        for key in mapcells.cells_near_points(lats, lons, dlat, dlon):
            for layer in layers:
                cell_layer_pairs.append((key, layer))
    return list(dem_keys.keys()), cell_layer_pairs


def done_count(dem, mapdata, dem_keys, cell_layer_pairs):
    """No network: how many of need()'s keys are already on disk (dem.has / mapdata.has)."""
    return (sum(1 for k in dem_keys if dem.has(*k)) +
            sum(1 for key, layer in cell_layer_pairs if mapdata.has(key, layer)))


def slice_from_s(points, start_s):
    """Return [[lat, lon], ...] starting at arc-length `start_s` m along `points`, or [] past the end."""
    if not points or len(points) < 2:
        return []
    start_s = float(start_s or 0.0)
    if start_s <= 0.0:
        return [(float(p[0]), float(p[1])) for p in points]
    p = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    dlat = np.diff(p[:, 0]) * 111320.0
    cos_lat = dnp.cos(np.radians(0.5 * (p[:-1, 0] + p[1:, 0])))
    dlon = np.diff(p[:, 1]) * 111320.0 * np.maximum(0.05, cos_lat)
    seg = dnp.hypot(dlat, dlon)
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    if start_s >= float(cum[-1]):
        return []
    i = int(np.searchsorted(cum, start_s, side="right")) - 1
    i = max(0, min(i, len(seg) - 1))
    s_len = float(seg[i])
    t = (start_s - float(cum[i])) / s_len if s_len > 1e-9 else 0.0
    lat0 = float(p[i, 0] + t * (p[i + 1, 0] - p[i, 0]))
    lon0 = float(p[i, 1] + t * (p[i + 1, 1] - p[i, 1]))
    out = [(lat0, lon0)]
    out.extend((float(la), float(lo)) for la, lo in p[i + 1:])
    return out


def window_slices(points, start_s=0.0, window_m=WINDOW_M, slice_m=SLICE_M, step_m=ROUTE_SAMPLE_M):
    """Partition [start_s, start_s + window_m] along `points` into nearest-first `slice_m` slices:
    [(s0, s1, [(lat, lon), ...]), ...]."""
    sub = slice_from_s(points, start_s)
    if len(sub) < 2:
        return []
    pts = arc_length_points(sub, window_m, step_m=step_m)
    if not pts:
        return []
    per_slice = max(1, int(round(float(slice_m) / float(step_m))))
    s_base = max(0.0, float(start_s or 0.0))
    slices = []
    for idx in range(0, len(pts), per_slice):
        s0 = s_base + idx * float(step_m)
        if slices and s0 >= s_base + float(window_m) - 1e-6:
            slices[-1][2].extend(pts[idx:])
            break
        chunk = list(pts[idx:idx + per_slice])
        s1 = min(s_base + float(window_m), s0 + float(slice_m))
        slices.append((s0, s1, chunk))
    return slices


def prepare_route_xy(route_xy):
    """Precompute segment geometry and cumulative arc lengths for `route_xy` (N>=2, 2), or None if invalid.
    Returns (xy, a, d, seg2, seg_len, cum, sig) so repeated projections avoid recomputing np.sqrt/np.cumsum."""
    if route_xy is None or len(route_xy) < 2:
        return None
    xy = np.asarray(route_xy, dtype=np.float64).reshape(-1, 2)
    if len(xy) < 2:
        return None
    a = xy[:-1]
    d = xy[1:] - a
    seg2 = np.maximum((d * d).sum(1), 1e-12)
    seg_len = np.sqrt(seg2)
    cum = np.concatenate(([0.0], np.cumsum(seg_len)))
    sig = (len(xy), float(xy[0, 0]), float(xy[0, 1]), float(xy[-1, 0]), float(xy[-1, 1]), float(cum[-1]))
    return (xy, a, d, seg2, seg_len, cum, sig)


def project_prepared(prep, px, py):
    """Project (px, py) onto precomputed route geometry from `prepare_route_xy`.
    Returns (seg_idx, qx, qy, min_dist, s_along, cum)."""
    xy, a, d, seg2, seg_len, cum, _sig = prep
    t = np.clip(((px - a[:, 0]) * d[:, 0] + (py - a[:, 1]) * d[:, 1]) / seg2, 0.0, 1.0)
    q = a + d * t[:, None]
    dists = dnp.hypot(q[:, 0] - px, q[:, 1] - py)
    j = int(np.argmin(dists))
    s_along = float(cum[j] + t[j] * seg_len[j])
    return j, float(q[j, 0]), float(q[j, 1]), float(dists[j]), s_along, cum


def _project_xy(xy, px, py):
    """Project (px, py) onto polyline `xy` (N>=2, 2). Returns (seg_idx, qx, qy, min_dist, s_along, cum_s)."""
    prep = prepare_route_xy(xy)
    return project_prepared(prep, float(px), float(py))


def corridor_points_xy(route_xy, x, y, max_m, step_m=128.0, snap_m=ROUTE_SNAP_M):
    """Sample [(px, py, dist_along), ...] forward along `route_xy` up to `max_m` from (x, y)'s projection,
    or [] if `route_xy` is invalid or farther than `snap_m` from (x, y)."""
    if max_m <= 0.0:
        return []
    prep = prepare_route_xy(route_xy)
    if prep is None:
        return []
    xy = prep[0]
    j, qx, qy, min_d, _s0, _cum = project_prepared(prep, float(x), float(y))
    if min_d > snap_m:
        return []
    step_m = max(1.0, float(step_m))
    out = [(qx, qy, 0.0)]
    gone = 0.0
    next_mark = step_m
    cx, cy = qx, qy
    k = j
    while k < len(xy) - 1 and gone < max_m:
        bx, by = float(xy[k + 1, 0]), float(xy[k + 1, 1])
        dx, dy = bx - cx, by - cy
        rem = math.hypot(dx, dy)
        if rem <= 1e-6:
            k += 1
            continue
        ux, uy = dx / rem, dy / rem
        while next_mark <= gone + rem + 1e-6 and next_mark <= max_m + 1e-6:
            adv = next_mark - gone
            out.append((cx + ux * adv, cy + uy * adv, next_mark))
            next_mark += step_m
        gone += rem
        cx, cy = bx, by
        k += 1
    if gone < max_m and (cx != out[-1][0] or cy != out[-1][1]):
        out.append((cx, cy, min(float(max_m), gone)))
    return out


def points_at_distances(route_xy, x, y, distances, snap_m=ROUTE_SNAP_M):
    """Return [(px, py), ...] at `distances` m ahead along `route_xy` from (x, y)'s projection, or None if off-route."""
    prep = prepare_route_xy(route_xy)
    if prep is None:
        return None
    xy = prep[0]
    j, qx, qy, min_d, s0, cum = project_prepared(prep, float(x), float(y))
    if min_d > snap_m:
        return None
    fwd_s = np.concatenate(([0.0], cum[j + 1:] - s0))
    fwd_x = np.concatenate(([qx], xy[j + 1:, 0]))
    fwd_y = np.concatenate(([qy], xy[j + 1:, 1]))
    ds = np.maximum(0.0, np.asarray(distances, dtype=np.float64))
    xs = dnp.interp(ds, fwd_s, fwd_x)
    ys = dnp.interp(ds, fwd_s, fwd_y)
    return list(zip(xs.tolist(), ys.tolist()))


def along_side_route(route_xy, x, y, px, py, snap_m=ROUTE_SNAP_M):
    """Return (along_m, side_m) of (px, py) relative to (x, y) along `route_xy`, or None if (x, y) is off-route."""
    prep = prepare_route_xy(route_xy)
    if prep is None:
        return None
    _j0, _qx0, _qy0, car_d, car_s, _cum = project_prepared(prep, float(x), float(y))
    if car_d > snap_m:
        return None
    _j1, _qx1, _qy1, pt_d, pt_s, _ = project_prepared(prep, float(px), float(py))
    return pt_s - car_s, pt_d


def bridge_highway_geotiles(mapdata, slice_pts, slice_cells, pad_m=500.0):
    """Return deduped [(gx, gy), ...] of zoom-Z road geotiles in this slice that contain bridge or highway
    (motorway/trunk) features from on-disk `roads` cells."""
    if mapdata is None or not slice_pts or not slice_cells:
        return []
    import geotiles
    lats = [p[0] for p in slice_pts]
    lons = [p[1] for p in slice_pts]
    dlat = pad_m / 111320.0
    dlon = pad_m / (111320.0 * max(0.05, dmath.cos(math.radians(float(lats[0])))))
    s_lat, n_lat = min(lats) - dlat, max(lats) + dlat
    w_lon, e_lon = min(lons) - dlon, max(lons) + dlon

    def _tile_for(la, lo):
        try:
            return geotiles.tile_of(float(la), float(lo))
        except Exception:
            return None

    layer_arrays = getattr(mapdata, "layer_arrays", None)
    if not callable(layer_arrays):
        return []
    out = {}
    for cell_key in slice_cells:
        try:
            if not mapdata.has(cell_key, "roads"):
                continue
            arrays, _ = layer_arrays(cell_key, "roads", kind="prefetch")
        except Exception:
            continue
        if not isinstance(arrays, dict):
            continue
        cls = arrays.get("attr.class")
        ids = arrays.get("ids")
        if cls is None or ids is None or len(ids) == 0:
            continue
        n = len(ids)
        subtype = arrays.get("attr.subtype")
        keep = np.fromiter((str(c) in HIGHWAY_CLASSES for c in cls.tolist()), bool, n)
        if subtype is not None:
            keep &= np.asarray(subtype) == "road"
        f_flags = arrays.get("rule.flags.feature")
        if f_flags is not None and len(f_flags):
            v_flags = arrays.get("rule.flags.value")
            if v_flags is not None:
                br_mask = np.fromiter(("bridge" in str(v) for v in v_flags.tolist()), bool, len(v_flags))
                hit = np.asarray(f_flags, np.int64)[br_mask]
                hit = hit[(hit >= 0) & (hit < n)]
                if len(hit):
                    br = np.zeros(n, bool)
                    br[hit] = True
                    if subtype is not None:
                        br &= np.asarray(subtype) == "road"
                    keep |= br
        idx = np.flatnonzero(keep)
        if not len(idx):
            continue
        po, ro, co = arrays.get("part_off"), arrays.get("ring_off"), arrays.get("coord_off")
        lonlat = arrays.get("lonlat")
        if po is None or ro is None or co is None or lonlat is None:
            continue
        first_ring = ro[po[idx]]
        c0 = co[first_ring].astype(np.int64)
        c1 = co[first_ring + 1].astype(np.int64)
        for a, b in zip(c0.tolist(), c1.tolist()):
            if b <= a:
                continue
            pts_ll = lonlat[a:b]
            in_box = ((pts_ll[:, 1] >= s_lat) & (pts_ll[:, 1] <= n_lat)
                      & (pts_ll[:, 0] >= w_lon) & (pts_ll[:, 0] <= e_lon))
            if not np.any(in_box):
                continue
            for lon_v, lat_v in pts_ll[in_box]:
                gt = _tile_for(lat_v, lon_v)
                if gt is not None:
                    out.setdefault(gt, None)
    return list(out.keys())
