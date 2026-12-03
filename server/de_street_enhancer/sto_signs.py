"""Deterministic OSM-driven German StVO sign planner (`server/de_street_enhancer/sto_signs.py`).

Complements junction signs (`designs.py`) and roadworks (`roadworks.py`) by planning:
  1. `plan_de_stvo_signs(...)` -> 8-element Forest prop rows `[group, x, y, z, yaw_deg, 1.0, height_m, 0.0]`
     using ONLY existing `trees.lua` Forest groups (`de_z205`, `de_z206`, `de_z301`, `de_z306`,
     `de_z205_z215`, `de_sign_123`, `de_sign_274_30`, `de_sign_274_50`). Never invents new group names.
  2. `synthetic_sign_nodes(...)` -> synthetic OSM-style `(lon, lat, tags_dict)` tuples for StVO signs
     whose artwork lives in the batched `roadsigns` atlas (`sign_roles.json` / `bne_signs_vienna`):
       - `DE:625-10` / `DE:625-20`: chevron boards on sharp rural curves (circumradius < 90 m over 40 m spans;
         both sides where curve deflection > 90 deg).
       - `DE:357`: dead-end sign on `noexit=yes` streets near their entrance.
       - `DE:325.1`: living-street sign at both ends of `highway=living_street`.
       - `DE:156`: 3/2/1-stripe countdown beacons 150/100/50 m before `railway=level_crossing` on rural
         approaches with posted speed >= 50 km/h.
  3. `synthetic_nodes_to_mesh_rows(...)` -> converts `(lon, lat, tags_dict)` tuples into `(N, 10)` rows
     ready for `fast._ef.road_sign_mesh(...)`.
"""

from __future__ import annotations

import json
import math
import numpy as np

import dmath
import germany
import mapgeom
import railtags
import signcodes


ALLOWED_FOREST_GROUPS = frozenset({
    "de_z205",
    "de_z206",
    "de_z301",
    "de_z306",
    "de_z205_z215",
    "de_sign_123",
    "de_sign_274_30",
    "de_sign_274_50",
})

RURAL_CURVE_CLASSES = frozenset({"trunk", "primary", "secondary", "tertiary", "unclassified"})
DEAD_END_CLASSES = frozenset({"residential", "unclassified", "living_street", "service", "tertiary"})
CURVE_MAX_RADIUS_M = 90.0
CURVE_SPAN_M = 40.0
CURVE_SAMPLE_STEP_M = 5.0
CURVE_BOTH_SIDES_DEG = 90.0
COUNTDOWN_DISTANCES = ((150.0, 3), (100.0, 2), (50.0, 1))
EXISTING_SIGN_DEDUP_M = 25.0
ENDPOINT_JOIN_M = 3.5


def _finite_2d(pts, min_pts: int = 2) -> np.ndarray | None:
    if pts is None:
        return None
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < min_pts or arr.shape[1] < 2:
        return None
    xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
    return xy if (xy.size > 0 and np.isfinite(xy).all()) else None


def _parse_tags(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        got = json.loads(str(raw))
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


def _polyline_metrics(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    seg = np.diff(pts, axis=0)
    seg_l = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate(([0.0], np.cumsum(seg_l)))
    return seg, seg_l, cum, float(cum[-1])


def _sample_along(
    pts: np.ndarray,
    seg: np.ndarray,
    seg_l: np.ndarray,
    cum: np.ndarray,
    s: float,
) -> tuple[np.ndarray, np.ndarray]:
    total = float(cum[-1])
    sc = max(0.0, min(total, float(s)))
    idx = max(0, min(len(seg_l) - 1, int(np.searchsorted(cum, sc, side="right") - 1)))
    sl = max(float(seg_l[idx]), 1e-9)
    t = (sc - float(cum[idx])) / sl
    pos = pts[idx] + t * seg[idx]
    tang = seg[idx] / sl
    return pos, tang


def _bearing_deg(tx: float, ty: float) -> float:
    """Compass bearing (0 = north/+Y, 90 = east/+X) from ENU travel vector."""
    return (math.degrees(dmath.atan2(float(tx), float(ty))) % 360.0)


def _in_box(box: tuple[float, float, float, float], x: float, y: float) -> bool:
    x0, y0, x1, y1 = box
    return float(x0) <= x <= float(x1) and float(y0) <= y <= float(y1)


def _bbox_cells(frame, box: tuple[float, float, float, float], margin_m: float = 160.0) -> list:
    import mapcells

    x0, y0, x1, y1 = box
    la, lo, _ = frame.enu_to_geodetic(
        np.array([x0 - margin_m, x1 + margin_m], dtype=np.float64),
        np.array([y0 - margin_m, y1 + margin_m], dtype=np.float64),
        0.0,
    )
    return list(mapcells.cells_for_bbox(float(la.min()), float(lo.min()), float(la.max()), float(lo.max())))


def _cell_layer(md, cell_key, layer_name: str):
    if md is None:
        return None
    try:
        cd = md.cell(cell_key, layers=(layer_name,), kind="demand")
        if hasattr(cd, "layers"):
            return cd.layers.get(layer_name)
        return cd.get(layer_name) if isinstance(cd, dict) else None
    except Exception:
        return None


def _collect_existing_osm(md, frame, box: tuple[float, float, float, float]):
    """Collect existing OSM sign nodes, noexit flags/points, and level crossings around `box`."""
    existing_signs: list[tuple[float, float, set[str]]] = []
    noexit_fids: set[str] = set()
    noexit_pts: list[np.ndarray] = []
    crossings: list[np.ndarray] = []
    seen_xing: set[tuple[int, int]] = set()

    if md is None:
        return existing_signs, noexit_fids, noexit_pts, crossings

    for cell_key in _bbox_cells(frame, box):
        r_feats = _cell_layer(md, cell_key, "roads")
        if r_feats is not None and len(r_feats):
            for lo, la, tags in railtags.sign_nodes(r_feats):
                ts = str((tags or {}).get("traffic_sign", ""))
                if ts:
                    e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                    codes = {c.strip() for c in ts.replace(";", ",").split(",") if c.strip()}
                    existing_signs.append((float(e), float(n), codes))
            for lo, la, tags in r_feats.__dict__.get("_rail_nodes", ()) or ():
                if isinstance(tags, dict) and tags.get("railway") == "level_crossing":
                    e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                    k = (round(float(e)), round(float(n)))
                    if k not in seen_xing:
                        seen_xing.add(k)
                        crossings.append(np.array([float(e), float(n)], dtype=np.float64))
            attrs = getattr(r_feats, "attrs", {}) or {}
            ids = getattr(r_feats, "ids", None)
            noexit_col = attrs.get("noexit") or attrs.get("osm_noexit")
            tags_col = attrs.get("tags")
            if ids is not None and (noexit_col is not None or tags_col is not None):
                for i in range(len(r_feats)):
                    nx_val = str(noexit_col[i] or "").lower() if noexit_col is not None else ""
                    if nx_val != "yes" and tags_col is not None:
                        nx_val = str(_parse_tags(tags_col[i]).get("noexit", "")).lower()
                    if nx_val == "yes":
                        noexit_fids.add(str(ids[i]))

        i_feats = _cell_layer(md, cell_key, "infrastructure")
        if i_feats is not None and len(i_feats):
            attrs = getattr(i_feats, "attrs", {}) or {}
            cls_col = attrs.get("class")
            tags_col = attrs.get("tags")
            for i in range(len(i_feats)):
                cls_v = str(cls_col[i] or "").lower() if cls_col is not None else ""
                tags = _parse_tags(tags_col[i] if tags_col is not None else None)
                rw = str(tags.get("railway", "")).lower()
                nx = str(tags.get("noexit", "")).lower()
                ts = str(tags.get("traffic_sign", ""))
                if not (rw == "level_crossing" or cls_v == "level_crossing" or nx == "yes" or cls_v == "noexit" or ts):
                    continue
                parts = i_feats.parts(i)
                if not parts or not parts[0] or len(parts[0][0]) < 1:
                    continue
                e, n = mapgeom.enu_xy(i_feats, frame, np.asarray(parts[0][0], dtype=np.float64))
                if len(e) == 0:
                    continue
                px, py = float(np.mean(e)), float(np.mean(n))
                if not (math.isfinite(px) and math.isfinite(py)):
                    continue
                if rw == "level_crossing" or cls_v == "level_crossing":
                    k = (round(px), round(py))
                    if k not in seen_xing:
                        seen_xing.add(k)
                        crossings.append(np.array([px, py], dtype=np.float64))
                if nx == "yes" or cls_v == "noexit":
                    noexit_pts.append(np.array([px, py], dtype=np.float64))
                if ts:
                    codes = {c.strip() for c in ts.replace(";", ",").split(",") if c.strip()}
                    existing_signs.append((px, py, codes))

    return existing_signs, noexit_fids, noexit_pts, crossings


def _has_nearby_osm(existing_signs: list[tuple[float, float, set[str]]], x: float, y: float, code: str) -> bool:
    base = code.split("-")[0]
    for ex, ey, codes in existing_signs:
        if math.hypot(ex - x, ey - y) <= EXISTING_SIGN_DEDUP_M:
            if any(c == code or c.startswith(base) for c in codes):
                return True
    return False


def _road_entries(near_roads: list) -> list[tuple[str, object, np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]]:
    out = []
    for item in near_roads or ():
        fid, sp, raw_pts = str(item[0]), item[1], item[2]
        pts = _finite_2d(raw_pts, min_pts=2)
        if pts is None:
            continue
        seg, seg_l, cum, total = _polyline_metrics(pts)
        if total < 1e-3:
            continue
        out.append((fid, sp, pts, seg, seg_l, cum, total))
    return out


def _circumradius_and_turn(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> tuple[float, float]:
    """Return `(circumradius_m, signed_turn_rad)` for 3 consecutive span points `(a, b, c)`."""
    v1 = b - a
    v2 = c - b
    cross = float(v1[0] * v2[1] - v1[1] * v2[0])
    turn = math.atan2(cross, float(v1[0] * v2[0] + v1[1] * v2[1]))
    if abs(cross) < 1e-6:
        return math.inf, turn
    la = float(math.hypot(b[0] - c[0], b[1] - c[1]))
    lb = float(math.hypot(a[0] - c[0], a[1] - c[1]))
    lc = float(math.hypot(a[0] - b[0], a[1] - b[1]))
    tri2 = abs(float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])))
    if tri2 < 1e-6:
        return math.inf, turn
    return (la * lb * lc) / (2.0 * tri2), turn


def _plan_chevrons(entries, box, frame, existing_signs) -> list[tuple[float, float, float, float, dict]]:
    """Heuristic 1: DE:625-10 / DE:625-20 on sharp rural curves (R < 90 m over 40 m spans)."""
    out = []
    half_span = 0.5 * CURVE_SPAN_M
    for fid, sp, pts, seg, seg_l, cum, total in entries:
        if getattr(sp, "urban", False) or getattr(sp, "bridge", False) or getattr(sp, "tunnel", False):
            continue
        if getattr(sp, "cls", "") not in RURAL_CURVE_CLASSES:
            continue
        if total < CURVE_SPAN_M + 1.0:
            continue
        hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
        s_vals = np.arange(half_span, total - half_span + 1e-6, CURVE_SAMPLE_STEP_M)
        if not len(s_vals):
            continue
        samples = []
        for s in s_vals:
            pa, _ = _sample_along(pts, seg, seg_l, cum, float(s) - half_span)
            pb, _ = _sample_along(pts, seg, seg_l, cum, float(s))
            pc, _ = _sample_along(pts, seg, seg_l, cum, float(s) + half_span)
            r, turn = _circumradius_and_turn(pa, pb, pc)
            samples.append((float(s), r, turn))

        # Group contiguous sharp samples with consistent bend direction.
        runs = []
        cur = None
        for s, r, turn in samples:
            if r < CURVE_MAX_RADIUS_M and abs(turn) > 1e-3:
                sgn = 1 if turn > 0.0 else -1
                if cur is None or cur[0] != sgn or (s - cur[1][-1][0]) > CURVE_SAMPLE_STEP_M * 1.5:
                    cur = (sgn, [(s, r, turn)])
                    runs.append(cur)
                else:
                    cur[1].append((s, r, turn))
            else:
                cur = None

        for sgn, grp in runs:
            s_start, s_end = grp[0][0], grp[-1][0]
            _, t_in = _sample_along(pts, seg, seg_l, cum, max(0.0, s_start - half_span))
            _, t_out = _sample_along(pts, seg, seg_l, cum, min(total, s_end + half_span))
            deflection_deg = abs(math.degrees(math.atan2(
                float(t_in[0] * t_out[1] - t_in[1] * t_out[0]),
                float(t_in[0] * t_out[0] + t_in[1] * t_out[1]),
            )))
            mid_s = 0.5 * (s_start + s_end)
            pos, tang = _sample_along(pts, seg, seg_l, cum, mid_s)
            right_n = np.array([tang[1], -tang[0]], dtype=np.float64)
            # Forward driver: sgn > 0 => curve turns LEFT (DE:625-20), board stands on right outer shoulder.
            fwd_code = "DE:625-20" if sgn > 0 else "DE:625-10"
            fwd_pos = pos + right_n * (hw + 0.80) if sgn > 0 else pos - right_n * (hw + 0.80)
            candidates = [(fwd_pos, tang, fwd_code)]
            if deflection_deg > CURVE_BOTH_SIDES_DEG:
                rev_code = "DE:625-10" if sgn > 0 else "DE:625-20"
                rev_pos = pos - right_n * (hw + 0.80) if sgn > 0 else pos + right_n * (hw + 0.80)
                candidates.append((rev_pos, -tang, rev_code))
            for c_pos, c_tang, code in candidates:
                cx, cy = float(c_pos[0]), float(c_pos[1])
                if not _in_box(box, cx, cy):
                    continue
                if not germany.de_at(frame, cx, cy)[0]:
                    continue
                if _has_nearby_osm(existing_signs, cx, cy, code):
                    continue
                out.append((cx, cy, float(c_tang[0]), float(c_tang[1]), {"traffic_sign": code}))
    return out


def _plan_dead_ends(entries, box, frame, existing_signs, noexit_fids, noexit_pts) -> list[tuple[float, float, float, float, dict]]:
    """Heuristic 2: DE:357 dead-end near the entrance of `noexit=yes` streets."""
    out = []
    if not noexit_fids and not noexit_pts:
        return out

    # Endpoint adjacency across all near_roads to tell the connected entrance from the dead end.
    endpoints = [(fid, pts[0], pts[-1]) for fid, _sp, pts, *_ in entries]

    def _is_connected(fid_self: str, p: np.ndarray) -> bool:
        for fid_other, p0, p1 in endpoints:
            if fid_other == fid_self:
                continue
            if math.hypot(p[0] - p0[0], p[1] - p0[1]) <= ENDPOINT_JOIN_M:
                return True
            if math.hypot(p[0] - p1[0], p[1] - p1[1]) <= ENDPOINT_JOIN_M:
                return True
        return False

    for fid, sp, pts, seg, seg_l, cum, total in entries:
        if total < 12.0 or getattr(sp, "cls", "") not in DEAD_END_CLASSES:
            continue
        matched_end = None  # "start" or "end" = which end has noexit=yes
        for np_pt in noexit_pts:
            d0 = math.hypot(float(pts[0, 0] - np_pt[0]), float(pts[0, 1] - np_pt[1]))
            d1 = math.hypot(float(pts[-1, 0] - np_pt[0]), float(pts[-1, 1] - np_pt[1]))
            if min(d0, d1) <= 8.0:
                matched_end = "start" if d0 < d1 else "end"
                break
        if matched_end is None and fid in noexit_fids:
            c0, c1 = _is_connected(fid, pts[0]), _is_connected(fid, pts[-1])
            if c0 and not c1:
                matched_end = "end"
            elif c1 and not c0:
                matched_end = "start"
            else:
                matched_end = "end"
        if matched_end is None:
            continue
        hw = float(getattr(sp, "width", 5.0) or 5.0) * 0.5
        if matched_end == "end":
            s_in = min(8.0, total * 0.3)
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_in)
            travel = tang
        else:
            s_in = max(total - 8.0, total * 0.7)
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_in)
            travel = -tang
        right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
        spos = pos + right_n * (hw + 0.65)
        cx, cy = float(spos[0]), float(spos[1])
        if not _in_box(box, cx, cy) or not germany.de_at(frame, cx, cy)[0]:
            continue
        if _has_nearby_osm(existing_signs, cx, cy, "DE:357"):
            continue
        out.append((cx, cy, float(travel[0]), float(travel[1]), {"traffic_sign": "DE:357"}))
    return out


def _plan_living_streets(entries, box, frame, existing_signs) -> list[tuple[float, float, float, float, dict]]:
    """Heuristic 3: DE:325.1 living street on `highway=living_street` at both ends."""
    out = []
    living = [e for e in entries if getattr(e[1], "cls", "") == "living_street"]
    if not living:
        return out

    def _shares_living_end(fid_self: str, p: np.ndarray) -> bool:
        for fid_o, _sp, opts, *_ in living:
            if fid_o == fid_self:
                continue
            if math.hypot(p[0] - opts[0, 0], p[1] - opts[0, 1]) <= ENDPOINT_JOIN_M:
                return True
            if math.hypot(p[0] - opts[-1, 0], p[1] - opts[-1, 1]) <= ENDPOINT_JOIN_M:
                return True
        return False

    for fid, sp, pts, seg, seg_l, cum, total in living:
        if total < 10.0:
            continue
        hw = float(getattr(sp, "width", 4.5) or 4.5) * 0.5
        ends = []
        if not _shares_living_end(fid, pts[0]):
            pos, tang = _sample_along(pts, seg, seg_l, cum, min(6.0, total * 0.25))
            ends.append((pos, tang))
        if not _shares_living_end(fid, pts[-1]):
            pos, tang = _sample_along(pts, seg, seg_l, cum, max(total - 6.0, total * 0.75))
            ends.append((pos, -tang))
        for pos, travel in ends:
            right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
            spos = pos + right_n * (hw + 0.60)
            cx, cy = float(spos[0]), float(spos[1])
            if not _in_box(box, cx, cy) or not germany.de_at(frame, cx, cy)[0]:
                continue
            if _has_nearby_osm(existing_signs, cx, cy, "DE:325.1"):
                continue
            out.append((cx, cy, float(travel[0]), float(travel[1]), {"traffic_sign": "DE:325.1"}))
    return out


def _plan_level_crossing_beacons(
    entries,
    box,
    frame,
    existing_signs,
    crossings: list[np.ndarray],
) -> list[tuple[float, float, float, float, dict]]:
    """Heuristic 4: DE:156 countdown beacons (3/2/1 stripes) 150/100/50 m before `railway=level_crossing`."""
    out = []
    if not crossings:
        return out
    for xing in crossings:
        px, py = float(xing[0]), float(xing[1])
        for fid, sp, pts, seg, seg_l, cum, total in entries:
            if getattr(sp, "urban", False) or getattr(sp, "bridge", False) or getattr(sp, "tunnel", False):
                continue
            if getattr(sp, "cls", "") not in RURAL_CURVE_CLASSES:
                continue
            kmh = getattr(sp, "kmh", None)
            if kmh is None or float(kmh) < 50.0:
                continue
            a = pts[:-1]
            l2 = np.maximum((seg * seg).sum(1), 1e-12)
            t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * seg
            dist = np.hypot(px - q[:, 0], py - q[:, 1])
            k = int(np.argmin(dist))
            if float(dist[k]) > 12.0:
                continue
            s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
            hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
            oneway = bool(getattr(sp, "oneway", False))
            rw_dir = int(getattr(sp, "dir", 0) or 0)
            # Forward approach (+tang toward s_hit): beacon at s_hit - dist_m
            approaches = []
            if not oneway or rw_dir >= 0:
                approaches.append((-1.0, 1.0))   # step backwards along s, travel is +tang
            # Reverse approach (-tang toward s_hit): beacon at s_hit + dist_m
            if not oneway or rw_dir < 0:
                approaches.append((1.0, -1.0))   # step forwards along s, travel is -tang
            for s_sign, t_sign in approaches:
                for dist_m, stripes in COUNTDOWN_DISTANCES:
                    s_at = s_hit + s_sign * dist_m
                    if s_at < 0.0 or s_at > total:
                        continue
                    pos, tang = _sample_along(pts, seg, seg_l, cum, s_at)
                    travel = tang * t_sign
                    right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
                    spos = pos + right_n * (hw + 0.75)
                    cx, cy = float(spos[0]), float(spos[1])
                    if not _in_box(box, cx, cy) or not germany.de_at(frame, cx, cy)[0]:
                        continue
                    if _has_nearby_osm(existing_signs, cx, cy, "DE:156"):
                        continue
                    out.append((
                        cx,
                        cy,
                        float(travel[0]),
                        float(travel[1]),
                        {
                            "traffic_sign": "DE:156",
                            "stripes": str(stripes),
                            "distance": f"{int(dist_m)} m",
                        },
                    ))
    return out


def _dedup_candidates(cands: list[tuple[float, float, float, float, dict]]) -> list[tuple[float, float, float, float, dict]]:
    kept = []
    for cx, cy, tx, ty, tags in cands:
        code = tags.get("traffic_sign", "")
        stripes = tags.get("stripes", "")
        dup = False
        for kx, ky, ktx, kty, ktags in kept:
            if ktags.get("traffic_sign") == code and ktags.get("stripes", "") == stripes:
                if math.hypot(kx - cx, ky - cy) < 12.0 and (tx * ktx + ty * kty) > 0.7:
                    dup = True
                    break
        if not dup:
            kept.append((cx, cy, tx, ty, tags))
    return kept


def _box_in_germany(frame, box: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = box
    la, lo, _ = frame.enu_to_geodetic(
        np.array([x0, x1, x0, x1], dtype=np.float64),
        np.array([y0, y0, y1, y1], dtype=np.float64),
        0.0,
    )
    return germany.touches(lo, la)


def synthetic_sign_nodes(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    rings=None,
    tx: int = 0,
    ty: int = 0,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[tuple[float, float, dict]]:
    """Return synthetic `(lon, lat, tags_dict)` sign nodes for roadsigns atlas injection.

    Covers StVO signs without an existing Forest prop shape in `trees.lua`:
      - `DE:625-10` / `DE:625-20` chevron boards on sharp rural curves
      - `DE:357` dead-end signs on `noexit=yes` streets
      - `DE:325.1` living street signs on both ends of `highway=living_street`
      - `DE:156` countdown beacons (3/2/1 stripes) 150/100/50 m before `railway=level_crossing`
    """
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []

    entries = _road_entries(near_roads)
    if not entries:
        return []

    existing_signs, noexit_fids, noexit_pts, crossings = _collect_existing_osm(md, frame, box)
    raw: list[tuple[float, float, float, float, dict]] = []
    raw.extend(_plan_chevrons(entries, box, frame, existing_signs))
    raw.extend(_plan_dead_ends(entries, box, frame, existing_signs, noexit_fids, noexit_pts))
    raw.extend(_plan_living_streets(entries, box, frame, existing_signs))
    raw.extend(_plan_level_crossing_beacons(entries, box, frame, existing_signs, crossings))
    kept = _dedup_candidates(raw)

    out: list[tuple[float, float, dict]] = []
    for cx, cy, tx_u, ty_u, tags in kept:
        la, lo, _ = frame.enu_to_geodetic(cx, cy, 0.0)
        node_tags = dict(tags)
        node_tags["direction"] = str(round(_bearing_deg(tx_u, ty_u)) % 360)
        node_tags["bne:tx"] = f"{tx_u:.6f}"
        node_tags["bne:ty"] = f"{ty_u:.6f}"
        out.append((float(lo), float(la), node_tags))
    return out


def synthetic_nodes_to_mesh_rows(
    nodes: list[tuple[float, float, dict]],
    frame,
    elev,
    sys_row: dict,
    country: str = "DE",
) -> np.ndarray:
    """Convert `(lon, lat, tags_dict)` sign nodes into `(K, 10)` rows for `fast._ef.road_sign_mesh`."""
    import roadsigns

    if not nodes or sys_row is None:
        return np.zeros((0, 10), dtype=np.float64)

    roles, systems, by_id = roadsigns.tables()
    variants = roles.get("variant_cells", {}).get(roles["systems"].get(sys_row["atlas"]), {})
    sizes = systems["sizes"]["default"]
    mount_m = float(sys_row["mount"][1])

    parsed_rows = []
    coords = []
    for lo, la, tags in nodes:
        if not isinstance(tags, dict):
            continue
        signs = signcodes.parse(tags.get("traffic_sign", ""), country)
        if not signs:
            continue
        tx_s, ty_s = tags.get("bne:tx"), tags.get("bne:ty")
        if tx_s is not None and ty_s is not None:
            tx_u, ty_u = float(tx_s), float(ty_s)
        else:
            d = tags.get("direction")
            try:
                ang = math.radians(float(d))
                tx_u, ty_u = math.sin(ang), math.cos(ang)
            except (TypeError, ValueError):
                tx_u, ty_u = 0.0, 1.0
        for s in signs:
            role_id = sys_row.get("roles", {}).get(s["role"], s["role"])
            if role_id not in by_id:
                continue
            cell, role = by_id[role_id]
            cell = variants.get(role["id"], cell)
            shape_name = role["shape"]
            shape_id = roadsigns.SHAPES[shape_name]
            width_m = float(sizes[shape_name][1])
            coords.append((float(lo), float(la)))
            parsed_rows.append((tx_u, ty_u, float(cell), float(shape_id), width_m, mount_m))

    if not parsed_rows:
        return np.zeros((0, 10), dtype=np.float64)

    ll = np.asarray(coords, dtype=np.float64)
    h = np.asarray(elev(ll[:, 1], ll[:, 0]), dtype=np.float64).ravel()
    e, n, z = frame.geodetic_to_enu(ll[:, 1], ll[:, 0], h)
    e = np.asarray(e, dtype=np.float64).ravel()
    n = np.asarray(n, dtype=np.float64).ravel()
    z = np.asarray(z, dtype=np.float64).ravel()

    out = np.zeros((len(parsed_rows), 10), dtype=np.float64)
    for k, (tx_u, ty_u, cell, shape_id, width_m, mount) in enumerate(parsed_rows):
        out[k] = (e[k], n[k], z[k], z[k], tx_u, ty_u, cell, shape_id, width_m, mount)
    return np.ascontiguousarray(out, dtype=np.float64)


def plan_de_stvo_signs(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    rings,
    ground,
    tx: int = 0,
    ty: int = 0,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[list]:
    """Plan Forest prop rows `[group, x_world, y_world, z, yaw_deg, 1.0, height_m, 0.0]` for DE StVO signs.

    Only emits groups that already exist in `trees.lua` (`ALLOWED_FOREST_GROUPS`). Codes whose shapes
    live in the batched `roadsigns` atlas (`DE:625`, `DE:357`, `DE:325.1`, `DE:156`) are returned by
    `synthetic_sign_nodes(...)` for `roadsigns.py` instead of inventing Forest group names.
    """
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    # All four heuristic sign families (DE:625, DE:357, DE:325.1, DE:156) have exact artwork in the
    # batched `roadsigns` atlas and no dedicated Forest meshes in trees.lua; emit them via
    # `synthetic_sign_nodes(...)` rather than misusing `de_sign_123` or inventing group names.
    return []
