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
ROADSIDE_SIGN_OFFSET_M = 0.65
MIN_PHYSICAL_MEDIAN_M = 1.2


def _has_physical_widened_median(sp) -> bool:
    """Return True only when `sp` is part of a divided carriageway with a physical widened median."""
    if not bool(getattr(sp, "oneway", False)):
        return False
    med = getattr(sp, "median", None)
    if isinstance(med, bool):
        return med
    if med is None:
        return False
    try:
        rw = float(getattr(sp, "width", 0.0) or 0.0)
        return float(med) - rw >= MIN_PHYSICAL_MEDIAN_M
    except (TypeError, ValueError):
        return False


def _clears_all_carriageways(
    x: float,
    y: float,
    entries: list,
    min_edge_clear_m: float = ROADSIDE_SIGN_OFFSET_M,
) -> bool:
    """Return True iff `(x, y)` sits outside `half_width + min_edge_clear_m` of every carriageway and apron in `entries`."""
    import furniture as furnituremod
    px, py = float(x), float(y)
    for _fid, sp, pts, seg, _seg_l, _cum, _total in entries:
        rw = float(getattr(sp, "width", 5.0) or 5.0)
        req = rw * 0.5 + float(min_edge_clear_m)
        a = pts[:-1]
        l2 = np.maximum((seg * seg).sum(1), 1e-12)
        t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * seg
        if float(np.min(np.hypot(px - q[:, 0], py - q[:, 1]))) < req - 1e-6:
            return False
    cdata = furnituremod.prepare_carriageway_clearance([(fid, sp, pts) for fid, sp, pts, *_ in entries])
    if cdata is not None and furnituremod._inside_apron(px, py, cdata[1], float(min_edge_clear_m)):
        return False
    return True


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
    """Collect existing OSM sign nodes, noexit flags/points, level crossings, and zebra crossings around `box`."""
    existing_signs: list[tuple[float, float, set[str]]] = []
    noexit_fids: set[str] = set()
    noexit_pts: list[np.ndarray] = []
    crossings: list[np.ndarray] = []
    zebra_pts: list[np.ndarray] = []
    seen_xing: set[tuple[int, int]] = set()
    seen_zebra: set[tuple[int, int]] = set()

    if md is None:
        return existing_signs, noexit_fids, noexit_pts, crossings, zebra_pts

    def _is_zebra_tags(tags: dict) -> bool:
        if not isinstance(tags, dict):
            return False
        hw = str(tags.get("highway", "")).lower()
        cr = str(tags.get("crossing", "")).lower()
        cref = str(tags.get("crossing_ref", "")).lower()
        return (hw == "crossing" and (cr == "zebra" or cref == "zebra")) or cref == "zebra"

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
                if (
                    isinstance(tags, dict)
                    and tags.get("railway") == "level_crossing"
                    and str(tags.get("tram", "")).lower() not in ("yes", "only")
                    and str(tags.get("light_rail", "")).lower() not in ("yes", "only")
                ):
                    e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                    k = (round(float(e)), round(float(n)))
                    if k not in seen_xing:
                        seen_xing.add(k)
                        crossings.append(np.array([float(e), float(n)], dtype=np.float64))
                if _is_zebra_tags(tags):
                    e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                    k = (round(float(e)), round(float(n)))
                    if k not in seen_zebra:
                        seen_zebra.add(k)
                        zebra_pts.append(np.array([float(e), float(n)], dtype=np.float64))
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
                is_zeb = _is_zebra_tags(tags)
                if not (rw == "level_crossing" or cls_v == "level_crossing" or nx == "yes" or cls_v == "noexit" or ts or is_zeb):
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
                if is_zeb:
                    k = (round(px), round(py))
                    if k not in seen_zebra:
                        seen_zebra.add(k)
                        zebra_pts.append(np.array([px, py], dtype=np.float64))
                if nx == "yes" or cls_v == "noexit":
                    noexit_pts.append(np.array([px, py], dtype=np.float64))
                if ts:
                    codes = {c.strip() for c in ts.replace(";", ",").split(",") if c.strip()}
                    existing_signs.append((px, py, codes))

    return existing_signs, noexit_fids, noexit_pts, crossings, zebra_pts


def _collect_stop_and_signal_nodes(
    md, frame, box: tuple[float, float, float, float]
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Collect `(e, n)` positions of `highway=traffic_signals` and `highway=stop` / `DE:206` nodes around `box`."""
    signal_pts: list[np.ndarray] = []
    stop_pts: list[np.ndarray] = []
    seen_sig: set[tuple[int, int]] = set()
    seen_stop: set[tuple[int, int]] = set()
    if md is None or frame is None:
        return signal_pts, stop_pts

    def _classify(tags: dict, cls_v: str = "") -> tuple[bool, bool]:
        hw = str((tags or {}).get("highway", "")).lower()
        ts = str((tags or {}).get("traffic_sign", "")).upper()
        is_sig = hw == "traffic_signals" or cls_v == "traffic_signals"
        is_stop = hw == "stop" or cls_v == "stop" or "DE:206" in ts or "STOP" in ts.split(",")
        return is_sig, is_stop

    for cell_key in _bbox_cells(frame, box):
        r_feats = _cell_layer(md, cell_key, "roads")
        if r_feats is not None and len(r_feats):
            for lo, la, tags in list(railtags.sign_nodes(r_feats)) + list(r_feats.__dict__.get("_rail_nodes", ()) or ()):
                is_sig, is_stop = _classify(tags or {})
                if not (is_sig or is_stop):
                    continue
                e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                px, py = float(e), float(n)
                k = (round(px), round(py))
                if is_sig and k not in seen_sig:
                    seen_sig.add(k)
                    signal_pts.append(np.array([px, py], dtype=np.float64))
                if is_stop and k not in seen_stop:
                    seen_stop.add(k)
                    stop_pts.append(np.array([px, py], dtype=np.float64))

        i_feats = _cell_layer(md, cell_key, "infrastructure")
        if i_feats is not None and len(i_feats):
            attrs = getattr(i_feats, "attrs", {}) or {}
            cls_col = attrs.get("class")
            tags_col = attrs.get("tags")
            for i in range(len(i_feats)):
                cls_v = str(cls_col[i] or "").lower() if cls_col is not None else ""
                tags = _parse_tags(tags_col[i] if tags_col is not None else None)
                is_sig, is_stop = _classify(tags, cls_v)
                if not (is_sig or is_stop):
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
                k = (round(px), round(py))
                if is_sig and k not in seen_sig:
                    seen_sig.add(k)
                    signal_pts.append(np.array([px, py], dtype=np.float64))
                if is_stop and k not in seen_stop:
                    seen_stop.add(k)
                    stop_pts.append(np.array([px, py], dtype=np.float64))

    return signal_pts, stop_pts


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
                if not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M):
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
        spos = pos + right_n * (hw + ROADSIDE_SIGN_OFFSET_M)
        cx, cy = float(spos[0]), float(spos[1])
        if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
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
            spos = pos + right_n * (hw + ROADSIDE_SIGN_OFFSET_M)
            cx, cy = float(spos[0]), float(spos[1])
            if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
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
                    if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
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


def _plan_zebra_crossings(
    entries,
    box,
    frame,
    existing_signs,
    zebra_pts: list[np.ndarray],
) -> list[tuple[float, float, float, float, dict]]:
    """Heuristic 5: DE:350 pedestrian crossing signs at `highway=crossing` + `crossing=zebra`."""
    out = []
    if not zebra_pts:
        return out
    for zpt in zebra_pts:
        px, py = float(zpt[0]), float(zpt[1])
        best = None
        best_d = 12.0
        for fid, sp, pts, seg, seg_l, cum, total in entries:
            if getattr(sp, "cls", "") in ("motorway", "motorway_link", "trunk", "trunk_link"):
                continue
            a = pts[:-1]
            l2 = np.maximum((seg * seg).sum(1), 1e-12)
            t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * seg
            dist = np.hypot(px - q[:, 0], py - q[:, 1])
            k = int(np.argmin(dist))
            if float(dist[k]) < best_d:
                best_d = float(dist[k])
                s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
                best = (sp, pts, seg, seg_l, cum, total, s_hit)
        if best is None:
            continue
        sp, pts, seg, seg_l, cum, total, s_hit = best
        hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
        oneway = bool(getattr(sp, "oneway", False))
        rw_dir = int(getattr(sp, "dir", 0) or 0)
        approaches = []
        if not oneway or rw_dir >= 0:
            approaches.append((-1.0, 1.0))
        if not oneway or rw_dir < 0:
            approaches.append((1.0, -1.0))
        for s_sign, t_sign in approaches:
            s_at = max(0.0, min(total, s_hit + s_sign * 4.0))
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_at)
            travel = tang * t_sign
            right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
            spos = pos + right_n * (hw + ROADSIDE_SIGN_OFFSET_M)
            cx, cy = float(spos[0]), float(spos[1])
            if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
                continue
            if _has_nearby_osm(existing_signs, cx, cy, "DE:350"):
                continue
            out.append((cx, cy, float(travel[0]), float(travel[1]), {"traffic_sign": "DE:350"}))
    return out


def _sample_z(ground, x: float, y: float) -> float:
    if ground is None:
        return 0.0
    try:
        z = ground(np.array([x], dtype=np.float64), np.array([y], dtype=np.float64))
        zv = float(np.asarray(z, dtype=np.float64).ravel()[0])
        return zv if math.isfinite(zv) else 0.0
    except Exception:
        return 0.0


def _collect_motorway_junctions(md, frame, box: tuple[float, float, float, float]) -> list[tuple[float, float, str, str]]:
    """Collect `(x, y, name, ref)` for `highway=motorway_junction` nodes around `box`."""
    out: list[tuple[float, float, str, str]] = []
    if md is None:
        return out
    seen: set[tuple[int, int, str]] = set()
    for cell_key in _bbox_cells(frame, box, margin_m=1100.0):
        for layer_name in ("infrastructure", "roads"):
            feats = _cell_layer(md, cell_key, layer_name)
            if feats is None or not len(feats):
                continue
            if layer_name == "roads":
                for lo, la, tags in feats.__dict__.get("_rail_nodes", ()) or ():
                    if isinstance(tags, dict) and str(tags.get("highway", "")).lower() == "motorway_junction":
                        e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                        name = str(tags.get("name", "") or "").strip()
                        ref = str(tags.get("ref", "") or tags.get("junction:ref", "") or "").strip()
                        k = (round(float(e)), round(float(n)), ref)
                        if k not in seen and (name or ref):
                            seen.add(k)
                            out.append((float(e), float(n), name, ref))
                continue
            attrs = getattr(feats, "attrs", {}) or {}
            cls_col = attrs.get("class")
            tags_col = attrs.get("tags")
            name_col = attrs.get("name")
            for i in range(len(feats)):
                cls_v = str(cls_col[i] or "").lower() if cls_col is not None else ""
                tags = _parse_tags(tags_col[i] if tags_col is not None else None)
                hw = str(tags.get("highway", "")).lower()
                if hw != "motorway_junction" and cls_v != "motorway_junction":
                    continue
                parts = feats.parts(i)
                if not parts or not parts[0] or len(parts[0][0]) < 1:
                    continue
                e, n = mapgeom.enu_xy(feats, frame, np.asarray(parts[0][0], dtype=np.float64))
                if len(e) == 0:
                    continue
                px, py = float(np.mean(e)), float(np.mean(n))
                if not (math.isfinite(px) and math.isfinite(py)):
                    continue
                name = str(tags.get("name") or (name_col[i] if name_col is not None else "") or "").strip()
                ref = str(tags.get("ref") or tags.get("junction:ref") or "").strip()
                k = (round(px), round(py), ref)
                if k not in seen and (name or ref):
                    seen.add(k)
                    out.append((px, py, name, ref))
    return out


def plan_autobahn_exit_signs(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    junctions: list[tuple[float, float, str, str]] | None = None,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[dict]:
    """Plan blue German Autobahn exit advance signs (1000 m, 500 m) and gore arrow boards.

    Each returned dict describes a sign ready for `townsigns.lua` / `texture_atlas` / mesh encoding:
      - `kind`: `"advance_1000"` | `"advance_500"` | `"gore_arrow"`
      - `code`: `"DE:448"` (advance) or `"DE:333"` (gore arrow)
      - `color`: `"blue"`
      - `name`: OSM `name=*`
      - `ref`: OSM `ref=*`
      - `distance_m`: 1000 | 500 | 0
      - `x, y, z, tx, ty, yaw_deg`
      - `text_lines`: list of formatted German sign lines
    """
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    entries = _road_entries(near_roads)
    mw_entries = [e for e in entries if getattr(e[1], "cls", "") in ("motorway", "trunk")]
    if not mw_entries:
        return []

    juncs = list(junctions) if junctions is not None else _collect_motorway_junctions(md, frame, box)
    if not juncs:
        return []

    signs: list[dict] = []
    seen_keys: set[tuple[str, int, str, str]] = set()
    for jx, jy, jname, jref in juncs:
        best = None
        best_d = 35.0
        for fid, sp, pts, seg, seg_l, cum, total in mw_entries:
            a = pts[:-1]
            l2 = np.maximum((seg * seg).sum(1), 1e-12)
            t = np.clip(((jx - a[:, 0]) * seg[:, 0] + (jy - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * seg
            dist = np.hypot(jx - q[:, 0], jy - q[:, 1])
            k = int(np.argmin(dist))
            if float(dist[k]) < best_d:
                best_d = float(dist[k])
                s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
                best = (sp, pts, seg, seg_l, cum, total, s_hit)
        if best is None:
            continue
        sp, pts, seg, seg_l, cum, total, s_hit = best
        hw = float(getattr(sp, "width", 8.0) or 8.0) * 0.5
        rw_dir = int(getattr(sp, "dir", 0) or 0)
        s_sign, t_sign = (1.0, -1.0) if rw_dir < 0 else (-1.0, 1.0)

        header = f"Ausfahrt {jref}".strip() if jref else "Ausfahrt"
        label = jname or header
        stations = (
            ("advance_1000", "DE:448", 1000.0, [header, label, "1000 m"] if jname else [header, "1000 m"]),
            ("advance_500", "DE:448", 500.0, [header, label, "500 m"] if jname else [header, "500 m"]),
            ("gore_arrow", "DE:333", 12.0, [f"{label} ↗", header] if jname else [f"{header} ↗"]),
        )
        for kind, code, dist_m, lines in stations:
            s_at = s_hit + s_sign * dist_m
            if s_at < 0.0 or s_at > total:
                continue
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_at)
            travel = tang * t_sign
            right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
            offset = hw + (0.90 if kind == "gore_arrow" else 1.40)
            spos = pos + right_n * offset
            cx, cy = float(spos[0]), float(spos[1])
            if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
                continue
            dedup_k = (kind, round(cx), jname, jref)
            if dedup_k in seen_keys:
                continue
            seen_keys.add(dedup_k)
            cz = _sample_z(ground, cx, cy)
            signs.append({
                "kind": kind,
                "code": code,
                "color": "blue",
                "name": jname,
                "ref": jref,
                "distance_m": 0 if kind == "gore_arrow" else int(dist_m),
                "x": cx,
                "y": cy,
                "z": cz,
                "tx": float(travel[0]),
                "ty": float(travel[1]),
                "yaw_deg": _bearing_deg(float(travel[0]), float(travel[1])),
                "text_lines": lines,
            })
    return signs


def _seg_intersect_2d(a0: np.ndarray, a1: np.ndarray, b0: np.ndarray, b1: np.ndarray) -> np.ndarray | None:
    d1 = a1 - a0
    d2 = b1 - b0
    denom = float(d1[0] * d2[1] - d1[1] * d2[0])
    if abs(denom) < 1e-9:
        return None
    diff = b0 - a0
    t = float(diff[0] * d2[1] - diff[1] * d2[0]) / denom
    u = float(diff[0] * d1[1] - diff[1] * d1[0]) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return a0 + t * d1
    return None


def _collect_named_waterways(md, frame, box: tuple[float, float, float, float]) -> list[tuple[str, np.ndarray]]:
    """Collect `(name, pts_enu)` for named rivers, streams, and canals around `box`."""
    out: list[tuple[str, np.ndarray]] = []
    if md is None:
        return out
    for cell_key in _bbox_cells(frame, box, margin_m=80.0):
        for layer_name in ("water", "waterways", "infrastructure"):
            feats = _cell_layer(md, cell_key, layer_name)
            if feats is None or not len(feats):
                continue
            attrs = getattr(feats, "attrs", {}) or {}
            tags_col = attrs.get("tags")
            name_col = attrs.get("name")
            cls_col = attrs.get("class")
            for i in range(len(feats)):
                tags = _parse_tags(tags_col[i] if tags_col is not None else None)
                ww = str(tags.get("waterway", "")).lower()
                cls_v = str(cls_col[i] or "").lower() if cls_col is not None else ""
                if ww not in ("river", "stream", "canal") and cls_v not in ("river", "stream", "canal"):
                    continue
                wname = str(tags.get("name") or (name_col[i] if name_col is not None else "") or "").strip()
                if not wname:
                    continue
                parts = feats.parts(i)
                if not parts or not parts[0] or len(parts[0][0]) < 2:
                    continue
                e, n = mapgeom.enu_xy(feats, frame, np.asarray(parts[0][0], dtype=np.float64))
                pts = _finite_2d(np.column_stack([e, n]), min_pts=2)
                if pts is not None:
                    out.append((wname, pts))
    return out


def plan_bridge_nameplates(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    waterways: list[tuple[str, np.ndarray]] | None = None,
    bridge_names: dict[str, str] | None = None,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[dict]:
    """Plan small white bridge nameplates (`bridge:name` or intersecting `waterway` `name=*`) before bridges."""
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    entries = _road_entries(near_roads)
    if not entries:
        return []

    wws = list(waterways) if waterways is not None else _collect_named_waterways(md, frame, box)
    road_bnames: dict[str, str] = dict(bridge_names or {})
    if md is not None:
        for cell_key in _bbox_cells(frame, box, margin_m=40.0):
            r_feats = _cell_layer(md, cell_key, "roads")
            if r_feats is None or not len(r_feats):
                continue
            attrs = getattr(r_feats, "attrs", {}) or {}
            ids = getattr(r_feats, "ids", None)
            tags_col = attrs.get("tags")
            if ids is None or tags_col is None:
                continue
            for i in range(len(r_feats)):
                tags = _parse_tags(tags_col[i])
                bn = str(tags.get("bridge:name") or "").strip()
                if bn:
                    road_bnames[str(ids[i])] = bn

    plates: list[dict] = []
    seen: set[tuple[str, int, int]] = set()
    for fid, sp, pts, seg, seg_l, cum, total in entries:
        bname = road_bnames.get(fid) or str(getattr(sp, "bridge_name", "") or "").strip()
        cross_s = None
        if wws:
            for wname, wpts in wws:
                for i in range(len(pts) - 1):
                    for j in range(len(wpts) - 1):
                        hit = _seg_intersect_2d(pts[i], pts[i + 1], wpts[j], wpts[j + 1])
                        if hit is not None:
                            seg_len = max(float(seg_l[i]), 1e-9)
                            t = float(np.dot(hit - pts[i], seg[i])) / (seg_len * seg_len)
                            cross_s = float(cum[i]) + max(0.0, min(1.0, t)) * seg_len
                            if not bname:
                                bname = wname
                            break
                    if cross_s is not None:
                        break
                if cross_s is not None:
                    break
        is_bridge = bool(getattr(sp, "bridge", False)) or cross_s is not None
        if not is_bridge or not bname:
            continue

        hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
        oneway = bool(getattr(sp, "oneway", False))
        rw_dir = int(getattr(sp, "dir", 0) or 0)
        if cross_s is not None:
            s_fwd = max(0.0, cross_s - 8.0)
            s_rev = min(total, cross_s + 8.0)
        else:
            s_fwd = max(0.0, min(total, 6.0))
            s_rev = max(0.0, min(total, total - 6.0))

        approaches = []
        if not oneway or rw_dir >= 0:
            approaches.append((s_fwd, 1.0))
        if not oneway or rw_dir < 0:
            approaches.append((s_rev, -1.0))
        for s_at, t_sign in approaches:
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_at)
            travel = tang * t_sign
            right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
            spos = pos + right_n * (hw + ROADSIDE_SIGN_OFFSET_M)
            cx, cy = float(spos[0]), float(spos[1])
            if not _in_box(box, cx, cy) or not _clears_all_carriageways(cx, cy, entries, ROADSIDE_SIGN_OFFSET_M) or not germany.de_at(frame, cx, cy)[0]:
                continue
            k = (bname, round(cx / 10.0), round(cy / 10.0))
            if k in seen:
                continue
            seen.add(k)
            plates.append({
                "kind": "bridge_nameplate",
                "color": "white",
                "name": bname,
                "width_m": 1.1,
                "height_m": 0.45,
                "x": cx,
                "y": cy,
                "z": _sample_z(ground, cx, cy),
                "tx": float(travel[0]),
                "ty": float(travel[1]),
                "yaw_deg": _bearing_deg(float(travel[0]), float(travel[1])),
            })
    return plates


def _turn_arrow_polyline(cx: float, cy: float, cz: float, tx: float, ty: float, turn_tok: str) -> list[list[float]]:
    """Return a simplified arrow polyline `[[x, y, z], ...]` for a `turn:lanes` token."""
    fwd = np.array([tx, ty], dtype=np.float64)
    right = np.array([ty, -tx], dtype=np.float64)
    p0 = np.array([cx - fwd[0] * 1.4, cy - fwd[1] * 1.4], dtype=np.float64)
    p1 = np.array([cx + fwd[0] * 0.4, cy + fwd[1] * 0.4], dtype=np.float64)
    tok = str(turn_tok).strip().lower()
    if "merge_to_left" in tok:
        tip = p1 + fwd * 0.45 - right * 1.1
    elif "merge_to_right" in tok:
        tip = p1 + fwd * 0.45 + right * 1.1
    elif "left" in tok:
        tip = p1 + fwd * (0.5 if "sharp" in tok else 0.7) - right * (0.5 if "slight" in tok else 1.1 if "sharp" in tok else 0.9)
    elif "right" in tok:
        tip = p1 + fwd * (0.5 if "sharp" in tok else 0.7) + right * (0.5 if "slight" in tok else 1.1 if "sharp" in tok else 0.9)
    elif "reverse" in tok:
        tip = p1 - fwd * 0.8 - right * 0.7
    else:
        tip = p1 + fwd * 1.1
    return [
        [float(p0[0]), float(p0[1]), cz],
        [float(p1[0]), float(p1[1]), cz],
        [float(tip[0]), float(tip[1]), cz],
    ]


def plan_road_markings(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    zebra_pts: list[np.ndarray] | None = None,
    turn_lanes: dict[str, str] | None = None,
    signal_pts: list[np.ndarray] | None = None,
    stop_pts: list[np.ndarray] | None = None,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[dict]:
    """Plan painted zebra crosswalk stripes (`crossing=zebra`), `turn:lanes=*` bay markings, and `Haltelinie` stop lines."""
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    entries = _road_entries(near_roads)
    if not entries:
        return []

    markings: list[dict] = []

    # 1. Zebra crosswalk stripes
    if zebra_pts is None:
        _, _, _, _, zpts = _collect_existing_osm(md, frame, box)
    else:
        zpts = list(zebra_pts)

    for zpt in zpts:
        px, py = float(zpt[0]), float(zpt[1])
        best = None
        best_d = 12.0
        for fid, sp, pts, seg, seg_l, cum, total in entries:
            if getattr(sp, "cls", "") in ("motorway", "motorway_link", "trunk", "trunk_link"):
                continue
            a = pts[:-1]
            l2 = np.maximum((seg * seg).sum(1), 1e-12)
            t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * seg
            dist = np.hypot(px - q[:, 0], py - q[:, 1])
            k = int(np.argmin(dist))
            if float(dist[k]) < best_d:
                best_d = float(dist[k])
                s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
                best = (sp, pts, seg, seg_l, cum, total, s_hit)
        if best is None:
            continue
        sp, pts, seg, seg_l, cum, total, s_hit = best
        pos, tang = _sample_along(pts, seg, seg_l, cum, s_hit)
        if not _in_box(box, float(pos[0]), float(pos[1])) or not germany.de_at(frame, float(pos[0]), float(pos[1]))[0]:
            continue
        hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
        right_n = np.array([tang[1], -tang[0]], dtype=np.float64)
        stripe_half_len = 1.5
        step = 1.0
        span = max(0.8, hw - 0.35)
        lat_offs = np.arange(-span, span + 1e-6, step)
        cz = _sample_z(ground, float(pos[0]), float(pos[1]))
        for lat_o in lat_offs:
            c = pos + right_n * float(lat_o)
            p0 = c - tang * stripe_half_len
            p1 = c + tang * stripe_half_len
            markings.append({
                "kind": "zebra_stripe",
                "color": "white",
                "w": 0.50,
                "n": [[float(p0[0]), float(p0[1]), cz], [float(p1[0]), float(p1[1]), cz]],
            })

    # 2. Turn-lane bay markings (`turn:lanes=*`, `turn:lanes:forward=*`, `turn:lanes:backward=*`)
    tl_map: dict[str, list[tuple[str, str, bool]]] = {}
    if turn_lanes:
        for fid, val in turn_lanes.items():
            key = str(fid)
            if isinstance(val, dict):
                lst = []
                if val.get("forward"):
                    lst.append((str(val["forward"]), "fwd", True))
                if val.get("backward"):
                    lst.append((str(val["backward"]), "rev", True))
                if val.get("both"):
                    lst.append((str(val["both"]), "fwd", False))
                if lst:
                    tl_map[key] = lst
            else:
                tl_map[key] = [(str(val), "fwd", False)]
    if md is not None:
        for cell_key in _bbox_cells(frame, box, margin_m=40.0):
            r_feats = _cell_layer(md, cell_key, "roads")
            if r_feats is None or not len(r_feats):
                continue
            attrs = getattr(r_feats, "attrs", {}) or {}
            ids = getattr(r_feats, "ids", None)
            tags_col = attrs.get("tags")
            if ids is None or tags_col is None:
                continue
            for i in range(len(r_feats)):
                tags = _parse_tags(tags_col[i])
                entries_for_id: list[tuple[str, str, bool]] = []
                if tags.get("turn:lanes:forward"):
                    entries_for_id.append((str(tags["turn:lanes:forward"]), "fwd", True))
                if tags.get("turn:lanes:backward"):
                    entries_for_id.append((str(tags["turn:lanes:backward"]), "rev", True))
                if not entries_for_id and tags.get("turn:lanes"):
                    entries_for_id.append((str(tags["turn:lanes"]), "fwd", False))
                if entries_for_id:
                    tl_map[str(ids[i])] = entries_for_id

    for fid, sp, pts, seg, seg_l, cum, total in entries:
        dir_entries = tl_map.get(fid)
        if not dir_entries:
            raw_tl = getattr(sp, "turn_lanes", None)
            if not raw_tl:
                continue
            dir_entries = [(str(raw_tl), "fwd", False)]
        if total < 12.0:
            continue
        hw = float(getattr(sp, "width", 6.5) or 6.5) * 0.5
        is_oneway = bool(getattr(sp, "oneway", False))
        for tl_str, direction, split_dir in dir_entries:
            lanes = [ln.strip().lower() for ln in tl_str.split("|")]
            n_lanes = len(lanes)
            if n_lanes == 0:
                continue
            use_half = split_dir and not is_oneway
            span_w = hw if use_half else (2.0 * hw)
            lane_w = span_w / n_lanes
            lat_start = 0.0 if use_half else -hw
            s_at = max(6.0, total - 18.0) if direction == "fwd" else min(total - 6.0, 18.0)
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_at)
            travel = tang if direction == "fwd" else -tang
            right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
            for li, tok in enumerate(lanes):
                if not tok or tok == "none":
                    continue
                lat_o = lat_start + (li + 0.5) * lane_w
                apos = pos + right_n * lat_o
                ax, ay = float(apos[0]), float(apos[1])
                if not _in_box(box, ax, ay) or not germany.de_at(frame, ax, ay)[0]:
                    continue
                az = _sample_z(ground, ax, ay)
                markings.append({
                    "kind": "turn_arrow",
                    "color": "white",
                    "turn": tok,
                    "direction": direction,
                    "lane_idx": li,
                    "n_lanes": n_lanes,
                    "x": ax,
                    "y": ay,
                    "z": az,
                    "tx": float(travel[0]),
                    "ty": float(travel[1]),
                    "yaw_deg": _bearing_deg(float(travel[0]), float(travel[1])),
                    "w": 0.25,
                    "n": _turn_arrow_polyline(ax, ay, az, float(travel[0]), float(travel[1]), tok),
                })

    # 3. Stop lines (`Haltelinie`, StVO Z 294) ahead of traffic signals & DE:206 stop signs
    if signal_pts is None or stop_pts is None:
        osm_sig, osm_stop = _collect_stop_and_signal_nodes(md, frame, box)
        if signal_pts is None:
            signal_pts = osm_sig
        if stop_pts is None:
            stop_pts = osm_stop

    stop_cands = [(pt, "traffic_signals") for pt in (signal_pts or ())] + [(pt, "stop") for pt in (stop_pts or ())]
    placed_stops: list[tuple[float, float]] = []
    for spt, reason in stop_cands:
        px, py = float(spt[0]), float(spt[1])
        best = None
        best_d = 12.0
        for fid, sp, pts, seg, seg_l, cum, total in entries:
            if getattr(sp, "cls", "") in ("motorway", "motorway_link", "trunk", "trunk_link"):
                continue
            a = pts[:-1]
            l2 = np.maximum((seg * seg).sum(1), 1e-12)
            t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
            q = a + t[:, None] * seg
            dist = np.hypot(px - q[:, 0], py - q[:, 1])
            k = int(np.argmin(dist))
            if float(dist[k]) < best_d:
                best_d = float(dist[k])
                s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
                best = (sp, pts, seg, seg_l, cum, total, s_hit)
        if best is None:
            continue
        sp, pts, seg, seg_l, cum, total, s_hit = best
        s_stop = max(0.5, s_hit - 1.5)
        pos, tang = _sample_along(pts, seg, seg_l, cum, s_stop)
        sx, sy = float(pos[0]), float(pos[1])
        if not _in_box(box, sx, sy) or not germany.de_at(frame, sx, sy)[0]:
            continue
        if any((sx - ox) ** 2 + (sy - oy) ** 2 < 9.0 for ox, oy in placed_stops):
            continue
        placed_stops.append((sx, sy))
        hw = float(getattr(sp, "width", 6.0) or 6.0) * 0.5
        right_n = np.array([tang[1], -tang[0]], dtype=np.float64)
        is_oneway = bool(getattr(sp, "oneway", False))
        lo = -(hw - 0.25) if is_oneway else 0.10
        hi = max(lo + 0.8, hw - 0.25)
        p0 = pos + right_n * lo
        p1 = pos + right_n * hi
        mid = 0.5 * (p0 + p1)
        cz = _sample_z(ground, float(mid[0]), float(mid[1]))
        markings.append({
            "kind": "stop_line",
            "reason": reason,
            "color": "white",
            "w": 0.50,
            "x": float(mid[0]),
            "y": float(mid[1]),
            "z": cz,
            "tx": float(tang[0]),
            "ty": float(tang[1]),
            "n": [[float(p0[0]), float(p0[1]), cz], [float(p1[0]), float(p1[1]), cz]],
        })

    return markings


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


def _collect_calming_and_turning(
    md,
    frame,
    box: tuple[float, float, float, float],
    cells=None,
) -> tuple[list[tuple[float, float, str]], list[tuple[float, float]]]:
    """Collect `traffic_calming=island`/`choker` and `highway=turning_circle` points in ENU."""
    calming_pts: list[tuple[float, float, str]] = []
    turning_pts: list[tuple[float, float]] = []
    seen_calm: set[tuple[int, int, str]] = set()
    seen_turn: set[tuple[int, int]] = set()

    def _add_calm(e: float, n: float, kind: str):
        if not (math.isfinite(e) and math.isfinite(n)):
            return
        k = (round(e), round(n), kind)
        if k not in seen_calm:
            seen_calm.add(k)
            calming_pts.append((float(e), float(n), kind))

    def _add_turn(e: float, n: float):
        if not (math.isfinite(e) and math.isfinite(n)):
            return
        k = (round(e), round(n))
        if k not in seen_turn:
            seen_turn.add(k)
            turning_pts.append((float(e), float(n)))

    def _scan_roads_feats(r_feats):
        if r_feats is None or not len(r_feats):
            return
        for lo, la, tags in list(railtags.sign_nodes(r_feats) or ()) + list(r_feats.__dict__.get("_rail_nodes", ()) or ()):
            if not isinstance(tags, dict):
                continue
            tc = str(tags.get("traffic_calming", "")).strip().lower()
            hw = str(tags.get("highway", "")).strip().lower()
            if tc in ("island", "choker") or hw == "turning_circle":
                e, n, _ = frame.geodetic_to_enu(float(la), float(lo), 0.0)
                if tc in ("island", "choker"):
                    _add_calm(float(e), float(n), tc)
                if hw == "turning_circle":
                    _add_turn(float(e), float(n))
        attrs = getattr(r_feats, "attrs", {}) or {}
        tags_col = attrs.get("tags")
        tc_col = attrs.get("traffic_calming")
        if tags_col is not None or tc_col is not None:
            for i in range(len(r_feats)):
                tc = str(tc_col[i] or "").strip().lower() if tc_col is not None else ""
                tags = _parse_tags(tags_col[i]) if tags_col is not None else {}
                if tc not in ("island", "choker"):
                    tc = str(tags.get("traffic_calming", "")).strip().lower()
                hw = str(tags.get("highway", "")).strip().lower()
                if tc not in ("island", "choker") and hw != "turning_circle":
                    continue
                parts = r_feats.parts(i) if hasattr(r_feats, "parts") else None
                if not parts or not parts[0] or len(parts[0][0]) < 1:
                    continue
                e, n = mapgeom.enu_xy(r_feats, frame, np.asarray(parts[0][0], dtype=np.float64))
                if len(e) == 0:
                    continue
                px, py = float(np.mean(e)), float(np.mean(n))
                if tc in ("island", "choker"):
                    _add_calm(px, py, tc)
                if hw == "turning_circle":
                    _add_turn(px, py)

    if cells is not None:
        for r_feats in cells:
            _scan_roads_feats(r_feats)

    if md is not None:
        for cell_key in _bbox_cells(frame, box):
            _scan_roads_feats(_cell_layer(md, cell_key, "roads"))
            i_feats = _cell_layer(md, cell_key, "infrastructure")
            if i_feats is None or not len(i_feats):
                continue
            attrs = getattr(i_feats, "attrs", {}) or {}
            cls_col = attrs.get("class")
            tags_col = attrs.get("tags")
            for i in range(len(i_feats)):
                cls_v = str(cls_col[i] or "").strip().lower() if cls_col is not None else ""
                tags = _parse_tags(tags_col[i] if tags_col is not None else None)
                tc = str(tags.get("traffic_calming", "")).strip().lower()
                if tc not in ("island", "choker") and cls_v in ("island", "choker"):
                    tc = cls_v
                hw = str(tags.get("highway", "")).strip().lower()
                is_turn = hw == "turning_circle" or cls_v == "turning_circle"
                if tc not in ("island", "choker") and not is_turn:
                    continue
                parts = i_feats.parts(i)
                if not parts or not parts[0] or len(parts[0][0]) < 1:
                    continue
                e, n = mapgeom.enu_xy(i_feats, frame, np.asarray(parts[0][0], dtype=np.float64))
                if len(e) == 0:
                    continue
                px, py = float(np.mean(e)), float(np.mean(n))
                if tc in ("island", "choker"):
                    _add_calm(px, py, tc)
                if is_turn:
                    _add_turn(px, py)

    return calming_pts, turning_pts


def _snap_point_to_road(
    px: float,
    py: float,
    entries: list,
    max_dist_m: float = 15.0,
    skip_motorway: bool = True,
):
    """Return `(fid, sp, pts, seg, seg_l, cum, total, s_hit, pos, tang, dist)` for nearest road."""
    best = None
    best_d = float(max_dist_m)
    for fid, sp, pts, seg, seg_l, cum, total in entries:
        if skip_motorway and getattr(sp, "cls", "") in ("motorway", "motorway_link", "trunk", "trunk_link"):
            continue
        a = pts[:-1]
        l2 = np.maximum((seg * seg).sum(1), 1e-12)
        t = np.clip(((px - a[:, 0]) * seg[:, 0] + (py - a[:, 1]) * seg[:, 1]) / l2, 0.0, 1.0)
        q = a + t[:, None] * seg
        dist = np.hypot(px - q[:, 0], py - q[:, 1])
        k = int(np.argmin(dist))
        d_k = float(dist[k])
        if d_k < best_d:
            best_d = d_k
            s_hit = float(cum[k]) + float(t[k]) * float(seg_l[k])
            pos, tang = _sample_along(pts, seg, seg_l, cum, s_hit)
            best = (fid, sp, pts, seg, seg_l, cum, total, s_hit, pos, tang, d_k)
    return best


def _plan_traffic_calming_signs(
    entries: list,
    box: tuple[float, float, float, float],
    frame,
    existing_signs: list[tuple[float, float, set[str]]],
    calming_pts: list[tuple[float, float, str]],
) -> list[tuple[float, float, float, float, dict]]:
    """Plan `DE:222` keep-right signs only on divided carriageways backed by a physical widened median."""
    out: list[tuple[float, float, float, float, dict]] = []
    for px, py, tc_kind in calming_pts:
        if tc_kind != "island":
            continue
        hit = _snap_point_to_road(px, py, entries, max_dist_m=15.0, skip_motorway=True)
        if hit is None:
            continue
        _fid, sp, _pts, _seg, _seg_l, _cum, _total, _s_hit, pos, tang, _d = hit
        if not _has_physical_widened_median(sp):
            continue
        if not _in_box(box, float(pos[0]), float(pos[1])) or not germany.de_at(frame, float(pos[0]), float(pos[1]))[0]:
            continue
        rw = float(getattr(sp, "width", 6.5) or 6.5)
        hw = rw * 0.5
        med_val = getattr(sp, "median", None)
        med_gap = float(med_val) - rw if (med_val is not None and not isinstance(med_val, bool)) else 2.0
        rw_dir = int(getattr(sp, "dir", 0) or 0)
        travel = -tang if rw_dir < 0 else tang
        # Place DE:222 onto the physical median (left of travel direction for right-hand traffic), never on the carriageway centerline.
        median_left = np.array([-travel[1], travel[0]], dtype=np.float64)
        lat_off = hw + max(ROADSIDE_SIGN_OFFSET_M, min(1.0, med_gap * 0.5))
        head_off = 3.2
        base_pos = pos + median_left * lat_off - travel * head_off
        sx, sy = float(base_pos[0]), float(base_pos[1])
        if not _in_box(box, sx, sy):
            continue
        if not _clears_all_carriageways(sx, sy, entries, ROADSIDE_SIGN_OFFSET_M):
            continue
        if _has_nearby_osm(existing_signs, sx, sy, "DE:222"):
            continue
        out.append((
            sx,
            sy,
            float(travel[0]),
            float(travel[1]),
            {"traffic_sign": "DE:222", "bne:calming": tc_kind},
        ))
    return out


def plan_calming_islands(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    calming_pts: list[tuple[float, float, str]] | None = None,
    cells=None,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[dict]:
    """Plan paved median splitter islands only when a physical widened median separates carriageways."""
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    entries = _road_entries(near_roads)
    if not entries:
        return []

    if calming_pts is None:
        cpts, _ = _collect_calming_and_turning(md, frame, box, cells=cells)
    else:
        cpts = list(calming_pts)

    islands_out: list[dict] = []
    for px, py, tc_kind in cpts:
        if tc_kind != "island":
            continue
        hit = _snap_point_to_road(px, py, entries, max_dist_m=15.0, skip_motorway=True)
        if hit is None:
            continue
        fid, sp, _pts, _seg, _seg_l, _cum, _total, _s_hit, pos, tang, _d = hit
        if not _has_physical_widened_median(sp):
            continue
        if not _in_box(box, float(pos[0]), float(pos[1])) or not germany.de_at(frame, float(pos[0]), float(pos[1]))[0]:
            continue
        rw = float(getattr(sp, "width", 6.5) or 6.5)
        hw = rw * 0.5
        med_val = getattr(sp, "median", None)
        med_gap = float(med_val) - rw if (med_val is not None and not isinstance(med_val, bool)) else 2.0
        rw_dir = int(getattr(sp, "dir", 0) or 0)
        travel = -tang if rw_dir < 0 else tang
        median_left = np.array([-travel[1], travel[0]], dtype=np.float64)
        right_n = np.array([travel[1], -travel[0]], dtype=np.float64)
        center = pos + median_left * (hw + max(0.75, min(1.5, med_gap * 0.5)))
        half_len = 3.5
        isl_hw = min(0.85, max(0.42, med_gap * 0.25))
        cz = _sample_z(ground, float(center[0]), float(center[1]))

        # Elongated tapered splitter island polygon (counter-clockwise).
        st = np.linspace(-half_len, half_len, 9)
        taper = 1.0 - 0.55 * (np.abs(st) / half_len) ** 2
        w_prof = isl_hw * taper
        spine = center[None, :] + st[:, None] * travel[None, :]
        left_pts = spine - right_n[None, :] * w_prof[:, None]
        right_pts = spine + right_n[None, :] * w_prof[:, None]
        outline_xy = np.vstack([right_pts, left_pts[::-1]])
        area = 0.5 * float(
            np.dot(outline_xy[:, 0], np.roll(outline_xy[:, 1], -1))
            - np.dot(outline_xy[:, 1], np.roll(outline_xy[:, 0], -1))
        )
        if area < 0:
            outline_xy = outline_xy[::-1]
        outline = [[float(q[0]), float(q[1]), cz] for q in outline_xy]
        nose = center - travel * (half_len - 0.3)
        islands_out.append({
            "kind": tc_kind,
            "fid": fid,
            "x": float(center[0]),
            "y": float(center[1]),
            "z": cz,
            "tx": float(travel[0]),
            "ty": float(travel[1]),
            "length_m": float(2.0 * half_len),
            "half_width_m": float(isl_hw),
            "outline": outline,
            "sign_xy": [float(nose[0]), float(nose[1]), cz],
        })
    return islands_out


def plan_turning_circles(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    turning_pts: list[tuple[float, float]] | None = None,
    cells=None,
    level: str = "medium",
    fast_pass: bool = False,
) -> list[dict]:
    """Plan paved cul-de-sac turning circles on `highway=turning_circle` nodes."""
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []
    entries = _road_entries(near_roads)
    if not entries:
        return []

    if turning_pts is None:
        _, tpts = _collect_calming_and_turning(md, frame, box, cells=cells)
    else:
        tpts = list(turning_pts)

    circles_out: list[dict] = []
    for px, py in tpts:
        hit = _snap_point_to_road(px, py, entries, max_dist_m=15.0, skip_motorway=True)
        if hit is None:
            continue
        fid, sp, _pts, _seg, _seg_l, _cum, _total, _s_hit, pos, _tang, _d = hit
        if not _in_box(box, float(px), float(py)) or not germany.de_at(frame, float(px), float(py))[0]:
            continue
        rw = float(getattr(sp, "width", 5.5) or 5.5)
        radius = max(6.5, min(11.0, rw * 0.5 + 4.0))
        cx, cy = float(px), float(py)
        cz = _sample_z(ground, cx, cy)
        angles = np.linspace(0.0, 2.0 * math.pi, 18, endpoint=False)
        poly = [[float(cx + radius * math.cos(a)), float(cy + radius * math.sin(a)), cz] for a in angles]
        circles_out.append({
            "kind": "turning_circle",
            "fid": fid,
            "x": cx,
            "y": cy,
            "z": cz,
            "radius": float(radius),
            "poly": poly,
        })
    return circles_out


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
    calming_pts: list[tuple[float, float, str]] | None = None,
) -> list[tuple[float, float, dict]]:
    """Return synthetic `(lon, lat, tags_dict)` sign nodes for roadsigns atlas injection.

    Covers StVO signs without an existing Forest prop shape in `trees.lua`:
      - `DE:625-10` / `DE:625-20` chevron boards on sharp rural curves
      - `DE:357` dead-end signs on `noexit=yes` streets
      - `DE:325.1` living street signs on both ends of `highway=living_street`
      - `DE:156` countdown beacons (3/2/1 stripes) 150/100/50 m before `railway=level_crossing`
      - `DE:222` keep-right signs on `traffic_calming=island`/`choker` splitter heads
    """
    if fast_pass or not near_roads or frame is None:
        return []
    if not _box_in_germany(frame, box):
        return []

    entries = _road_entries(near_roads)
    if not entries:
        return []

    existing_signs, noexit_fids, noexit_pts, crossings, zebra_pts = _collect_existing_osm(md, frame, box)
    if calming_pts is None:
        calming_pts, _ = _collect_calming_and_turning(md, frame, box)
    raw: list[tuple[float, float, float, float, dict]] = []
    raw.extend(_plan_chevrons(entries, box, frame, existing_signs))
    raw.extend(_plan_dead_ends(entries, box, frame, existing_signs, noexit_fids, noexit_pts))
    raw.extend(_plan_living_streets(entries, box, frame, existing_signs))
    raw.extend(_plan_level_crossing_beacons(entries, box, frame, existing_signs, crossings))
    raw.extend(_plan_zebra_crossings(entries, box, frame, existing_signs, zebra_pts))
    raw.extend(_plan_traffic_calming_signs(entries, box, frame, existing_signs, calming_pts))
    kept = _dedup_candidates(raw)

    import furniture as furnituremod
    cdata = furnituremod.prepare_carriageway_clearance([(fid, sp, pts) for fid, sp, pts, *_ in entries])
    out: list[tuple[float, float, dict]] = []
    for cx, cy, tx_u, ty_u, tags in kept:
        if cdata is not None:
            adj = furnituremod.shift_or_drop_sign_xy(
                cx, cy, cdata,
                min_edge_clear_m=max(0.55, ROADSIDE_SIGN_OFFSET_M),
                target_clear_m=ROADSIDE_SIGN_OFFSET_M,
            )
            if adj is None:
                continue
            cx, cy = adj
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
