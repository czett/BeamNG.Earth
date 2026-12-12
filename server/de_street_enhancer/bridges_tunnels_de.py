"""Phase E2: German Bridge Railings, Abutments, Piers & Tunnel Portals/Lighting (`BNE_DE_STREET_IMMERSION`).

Deterministic, pure tile planner + mesh-baking + sign-rendering helpers for:
1. **Bridges (`bridge=yes`, `viaduct`, etc.)**:
   - Steel/concrete bridge railings along elevated bridge edges
   - Sloped concrete abutments at bridge start/end transitions
   - Vertical support piers under elevated spans reaching terrain below
2. **Tunnels (`tunnel=yes`, excluding short underpasses)**:
   - Concrete tunnel portal facades at tunnel entries/exits
   - German `DE:327` (Tunnel) traffic signs mounted at portals
   - Reflective wall markers along tunnel interior walls
   - Warm-amber overhead tunnel light fixtures + `nightlights.lua` descriptors
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

import dmath
import germany
import mapgeom
import roads as roadsmod

from . import furniture_de
from . import texture_atlas


DE327_ATLAS_KEY = "de327|tunnel"

BRIDGE_MIN_LEN_M = 6.0
BRIDGE_PIER_MIN_LEN_M = 18.0
BRIDGE_PIER_SPAN_M = 28.0
BRIDGE_RAILING_HEIGHT_M = 1.05
BRIDGE_DEFAULT_CLEAR_Z_M = 5.2
BRIDGE_ABUTMENT_DEPTH_M = 3.2

TUNNEL_PORTAL_MIN_LEN_M = 25.0
TUNNEL_LIGHT_MIN_LEN_M = 35.0
TUNNEL_LIGHT_SPACING_M = 18.0
TUNNEL_MARKER_SPACING_M = 15.0
TUNNEL_DEFAULT_HEIGHT_M = 5.2
TUNNEL_LIGHT_COLOR = "1 0.68 0.24 1"
TUNNEL_LIGHT_RANGE_M = 28.0
TUNNEL_LIGHT_BRIGHTNESS = 6.5

_CONCRETE_BRIDGE_TYPES = frozenset({"viaduct", "aqueduct", "trestle", "cantilever"})
_CONCRETE_ROAD_CLASSES = frozenset({"motorway", "motorway_link", "trunk", "trunk_link"})
_SKIP_TUNNEL_VALUES = frozenset({"no", "false", "0", "building_passage", "avalanche_protector"})


@dataclass(frozen=True)
class BridgeRailingItem:
    segments: tuple[tuple[np.ndarray, np.ndarray, float, float], ...]  # (a_2d, b_2d, za, zb)
    side: int  # -1 left, +1 right
    style: str = "steel"  # "steel" | "concrete"
    height_m: float = BRIDGE_RAILING_HEIGHT_M
    post_spacing_m: float = 2.5


@dataclass(frozen=True)
class BridgeAbutmentItem:
    xy: np.ndarray
    z_deck: float
    z_ground: float
    along: np.ndarray  # pointing into bridge
    normal: np.ndarray
    half_width_m: float
    depth_m: float = BRIDGE_ABUTMENT_DEPTH_M
    is_start: bool = True


@dataclass(frozen=True)
class BridgePierItem:
    xy: np.ndarray
    z_deck: float
    z_ground: float
    along: np.ndarray
    normal: np.ndarray
    width_m: float
    thick_m: float = 1.1
    style: str = "concrete"


@dataclass(frozen=True)
class TunnelPortalItem:
    xy: np.ndarray
    z_floor: float
    along: np.ndarray  # pointing into tunnel
    normal: np.ndarray
    half_width_m: float
    height_m: float = TUNNEL_DEFAULT_HEIGHT_M
    is_entry: bool = True
    name: str = ""


@dataclass(frozen=True)
class TunnelSignItem:
    xy: np.ndarray
    z: float
    along: np.ndarray
    toward_traffic: np.ndarray
    atlas_key: str = DE327_ATLAS_KEY


@dataclass(frozen=True)
class TunnelMarkerItem:
    xy: np.ndarray
    z: float
    along: np.ndarray
    normal: np.ndarray
    side: int  # -1 or +1
    color: str = "amber"  # "amber" | "white"


@dataclass(frozen=True)
class TunnelLightItem:
    xy: np.ndarray
    z: float
    yaw_deg: float
    along: np.ndarray
    normal: np.ndarray
    tunnel_len_m: float
    color: str = TUNNEL_LIGHT_COLOR
    range_m: float = TUNNEL_LIGHT_RANGE_M
    brightness: float = TUNNEL_LIGHT_BRIGHTNESS


@dataclass
class BridgeTunnelPlan:
    railings: tuple[BridgeRailingItem, ...] = ()
    abutments: tuple[BridgeAbutmentItem, ...] = ()
    piers: tuple[BridgePierItem, ...] = ()
    portals: tuple[TunnelPortalItem, ...] = ()
    de327_signs: tuple[TunnelSignItem, ...] = ()
    wall_markers: tuple[TunnelMarkerItem, ...] = ()
    tunnel_lights: tuple[TunnelLightItem, ...] = ()
    prop_rows: list[list] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.prop_rows is None:
            self.prop_rows = []

    @property
    def has_any(self) -> bool:
        return bool(
            self.railings
            or self.abutments
            or self.piers
            or self.portals
            or self.de327_signs
            or self.wall_markers
            or self.tunnel_lights
            or self.prop_rows
        )


def _parse_tags(raw) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k).strip().lower(): str(v).strip() for k, v in raw.items() if v is not None}
    if not raw:
        return {}
    try:
        got = json.loads(str(raw))
        if isinstance(got, dict):
            return {str(k).strip().lower(): str(v).strip() for k, v in got.items() if v is not None}
    except Exception:
        pass
    return {}


def _in_box(x: float, y: float, box: tuple[float, float, float, float], pad: float = 0.0) -> bool:
    x0, y0, x1, y1 = box[:4]
    return (x0 - pad) <= x <= (x1 + pad) and (y0 - pad) <= y <= (y1 + pad)


def _in_de_point(frame, x: float, y: float) -> bool:
    if frame is None:
        return True
    try:
        la, lo, _ = frame.enu_to_geodetic(
            np.array([float(x)], dtype=np.float64),
            np.array([float(y)], dtype=np.float64),
            0.0,
        )
        return bool(germany.contains(lo, la).any())
    except Exception:
        return True


def _sample_ground_one(ground, x: float, y: float, fallback: float = 0.0) -> float:
    if ground is None or not (math.isfinite(x) and math.isfinite(y)):
        return float(fallback)
    try:
        zs = np.asarray(
            ground(np.array([x], dtype=np.float64), np.array([y], dtype=np.float64)),
            dtype=np.float64,
        ).reshape(-1)
        if len(zs) and math.isfinite(float(zs[0])):
            return float(zs[0])
    except Exception:
        pass
    return float(fallback)


def _yaw_deg(dx: float, dy: float) -> float:
    return math.degrees(dmath.atan2(float(dy), float(dx))) % 360.0


def _polyline_metrics(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    d = np.diff(pts[:, :2], axis=0)
    seg_l = np.hypot(d[:, 0], d[:, 1])
    cum = np.r_[0.0, np.cumsum(seg_l)]
    return seg_l, cum, float(cum[-1])


def _interp_along(pts: np.ndarray, zs: np.ndarray | None, cum: np.ndarray, s: float) -> tuple[np.ndarray, float, np.ndarray]:
    """Return `(xy, z, unit_tangent)` at arc-length `s` along `pts`."""
    total = float(cum[-1])
    s_c = max(0.0, min(total, float(s)))
    idx = int(np.searchsorted(cum, s_c, side="right")) - 1
    idx = max(0, min(len(pts) - 2, idx))
    s0, s1 = float(cum[idx]), float(cum[idx + 1])
    seg_len = max(s1 - s0, 1e-6)
    t = max(0.0, min(1.0, (s_c - s0) / seg_len))
    p0, p1 = pts[idx, :2], pts[idx + 1, :2]
    xy = p0 + (p1 - p0) * t
    dv = p1 - p0
    ln = max(float(math.hypot(float(dv[0]), float(dv[1]))), 1e-6)
    tan = dv / ln
    if zs is not None and len(zs) == len(pts):
        z = float(zs[idx] + (zs[idx + 1] - zs[idx]) * t)
    else:
        z = 0.0
    return xy, z, tan


def _extract_candidates(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect deduplicated bridge and tunnel candidates from `near_roads` and `md`."""
    bridges: list[dict[str, Any]] = []
    tunnels: list[dict[str, Any]] = []
    seen_b: set[str] = set()
    seen_t: set[str] = set()

    for item in near_roads or ():
        if len(item) < 3:
            continue
        fid, sp, raw_pts = str(item[0]), item[1], item[2]
        arr = np.asarray(raw_pts, dtype=np.float64)
        if arr.ndim != 2 or len(arr) < 2 or arr.shape[1] < 2 or not np.isfinite(arr[:, :2]).all():
            continue
        xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
        zs = np.ascontiguousarray(arr[:, 2], dtype=np.float64) if arr.shape[1] >= 3 and np.isfinite(arr[:, 2]).all() else None
        tags = _parse_tags(getattr(sp, "tags", None))
        cls = str(getattr(sp, "cls", "") or tags.get("highway", "")).lower()
        hw = float(getattr(sp, "width", 6.5) or 6.5) * 0.5
        oneway = bool(getattr(sp, "oneway", False))

        b_tag = str(tags.get("bridge", "") or "").lower()
        is_bridge = bool(getattr(sp, "bridge", False)) or (b_tag not in ("", "no", "false", "0"))
        if is_bridge and fid not in seen_b:
            seen_b.add(fid)
            bridges.append({
                "fid": fid,
                "xy": xy,
                "zs": zs,
                "hw": max(1.8, hw),
                "cls": cls,
                "bridge_type": b_tag or "yes",
                "name": str(getattr(sp, "bridge_name", "") or tags.get("name", "") or ""),
            })

        t_tag = str(tags.get("tunnel", "") or "").lower()
        is_tunnel = (bool(getattr(sp, "tunnel", False)) and t_tag not in _SKIP_TUNNEL_VALUES) or (
            t_tag not in ("", *_SKIP_TUNNEL_VALUES)
        )
        if is_tunnel and fid not in seen_t:
            seen_t.add(fid)
            tunnels.append({
                "fid": fid,
                "xy": xy,
                "zs": zs,
                "hw": max(2.2, hw),
                "cls": cls,
                "oneway": oneway,
                "name": str(tags.get("name", "") or ""),
            })

    if md is not None and frame is not None:
        try:
            cells = roadsmod.cells_of_tile(frame, *roadsmod.tile_of_xy(0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])), 35.0)
        except Exception:
            cells = ()
        for k in cells:
            try:
                rl = md.cell(k, layers=("roads",), kind="demand").layers.get("roads")
            except Exception:
                rl = None
            if rl is None or len(rl) == 0:
                continue
            tags_col = rl.attrs.get("tags") if hasattr(rl, "attrs") else None
            cls_col = rl.attrs.get("class") if hasattr(rl, "attrs") else None
            ranges = roadsmod._tag_ranges_list(rl)
            for i in range(len(rl)):
                if rl.kind[i] != mapgeom.LINE:
                    continue
                fid = str(rl.ids[i])
                tags = _parse_tags(tags_col[i] if tags_col is not None and i < len(tags_col) else None)
                cls = str(cls_col[i] if cls_col is not None and i < len(cls_col) else tags.get("highway", "")).lower()
                for part in rl.parts(i):
                    for ring in part:
                        if len(ring) < 2:
                            continue
                        for a, b, kind in ranges[i]:
                            if b - a <= roadsmod.MIN_PART:
                                continue
                            sub_r = ring if (a, b) == (0.0, 1.0) else roadsmod.sub_polyline(ring, a, b)
                            if len(sub_r) < 2:
                                continue
                            r_arr = np.asarray(sub_r, dtype=np.float64)
                            xw, yw, _ = frame.geodetic_to_enu(r_arr[:, 1], r_arr[:, 0], 0.0)
                            xy = np.stack([np.asarray(xw, dtype=np.float64), np.asarray(yw, dtype=np.float64)], axis=1)
                            if not np.isfinite(xy).all():
                                continue
                            if kind == "bridge" and fid not in seen_b:
                                seen_b.add(fid)
                                bridges.append({
                                    "fid": fid,
                                    "xy": xy,
                                    "zs": None,
                                    "hw": 3.5 if cls not in _CONCRETE_ROAD_CLASSES else 5.0,
                                    "cls": cls,
                                    "bridge_type": str(tags.get("bridge", "yes")).lower(),
                                    "name": str(tags.get("name", "") or ""),
                                })
                            elif kind == "tunnel" and fid not in seen_t:
                                t_tag = str(tags.get("tunnel", "yes")).lower()
                                if t_tag in _SKIP_TUNNEL_VALUES:
                                    continue
                                seen_t.add(fid)
                                tunnels.append({
                                    "fid": fid,
                                    "xy": xy,
                                    "zs": None,
                                    "hw": 3.8 if cls not in _CONCRETE_ROAD_CLASSES else 5.2,
                                    "cls": cls,
                                    "oneway": str(tags.get("oneway", "")).lower() in ("yes", "1", "true"),
                                    "name": str(tags.get("name", "") or ""),
                                })

    return bridges, tunnels


def plan_bridges_and_tunnels(
    md,
    frame,
    box: tuple[float, float, float, float],
    near_roads: list | None,
    ground=None,
    *,
    level: str = "medium",
    fast_pass: bool = False,
    existing_props: list | None = None,
) -> BridgeTunnelPlan:
    """Plan German bridge railings/abutments/piers and tunnel portals/DE:327/markers/lights for one tile."""
    bridges, tunnels = _extract_candidates(md, frame, box, near_roads)
    if not bridges and not tunnels:
        return BridgeTunnelPlan()

    railings_out: list[BridgeRailingItem] = []
    abutments_out: list[BridgeAbutmentItem] = []
    piers_out: list[BridgePierItem] = []
    portals_out: list[TunnelPortalItem] = []
    de327_out: list[TunnelSignItem] = []
    markers_out: list[TunnelMarkerItem] = []
    lights_out: list[TunnelLightItem] = []

    post_step = 3.5 if level == "low" else (2.5 if level == "medium" else 2.0)

    # --- 1. Bridges: Railings, Abutments, and Piers ---
    for br in bridges:
        xy = br["xy"]
        _, cum, total = _polyline_metrics(xy)
        if total < BRIDGE_MIN_LEN_M:
            continue
        hw = float(br["hw"])
        zs = br["zs"]
        btype = br["bridge_type"]
        style = "concrete" if (btype in _CONCRETE_BRIDGE_TYPES or br["cls"] in _CONCRETE_ROAD_CLASSES) else "steel"

        # Resolve deck elevations (fallback to terrain + clearance if polyline is 2D)
        if zs is None:
            g_pts = np.array([_sample_ground_one(ground, float(p[0]), float(p[1]), 0.0) for p in xy], dtype=np.float64)
            # Smooth raised profile over span: 0 at ends if short, or elevated clearance in middle
            frac = cum / max(total, 1e-6)
            arch_lift = BRIDGE_DEFAULT_CLEAR_Z_M * np.sin(np.pi * frac) ** 0.65
            deck_zs = g_pts + np.maximum(1.2, arch_lift)
        else:
            deck_zs = zs

        # Railings along left (-1) and right (+1) edges inside tile box
        for side in (-1, 1):
            segs: list[tuple[np.ndarray, np.ndarray, float, float]] = []
            for idx in range(len(xy) - 1):
                p0, p1 = xy[idx], xy[idx + 1]
                dv = p1 - p0
                ln = float(math.hypot(float(dv[0]), float(dv[1])))
                if ln < 0.25:
                    continue
                tan = dv / ln
                nrm = np.array([-tan[1], tan[0]], dtype=np.float64)
                off = nrm * (side * (hw + 0.14))
                a_e = p0 + off
                b_e = p1 + off
                mid = 0.5 * (a_e + b_e)
                if not _in_box(float(mid[0]), float(mid[1]), box, pad=12.0):
                    continue
                if not _in_de_point(frame, float(mid[0]), float(mid[1])):
                    continue
                segs.append((a_e, b_e, float(deck_zs[idx]), float(deck_zs[idx + 1])))
            if segs:
                railings_out.append(BridgeRailingItem(
                    segments=tuple(segs),
                    side=side,
                    style=style,
                    height_m=BRIDGE_RAILING_HEIGHT_M,
                    post_spacing_m=post_step,
                ))

        # Abutments at start and end transitions
        for is_start, end_idx in ((True, 0), (False, len(xy) - 1)):
            ex, ey = float(xy[end_idx, 0]), float(xy[end_idx, 1])
            if not _in_box(ex, ey, box, pad=8.0) or not _in_de_point(frame, ex, ey):
                continue
            if end_idx == 0:
                dv = xy[1] - xy[0]
            else:
                dv = xy[-2] - xy[-1]
            ln = max(float(math.hypot(float(dv[0]), float(dv[1]))), 1e-6)
            along_in = dv / ln
            nrm = np.array([-along_in[1], along_in[0]], dtype=np.float64)
            z_deck = float(deck_zs[end_idx])
            z_gnd = _sample_ground_one(ground, ex, ey, z_deck - 2.5)
            abutments_out.append(BridgeAbutmentItem(
                xy=np.array([ex, ey], dtype=np.float64),
                z_deck=z_deck,
                z_ground=min(z_gnd, z_deck - 0.35),
                along=along_in,
                normal=nrm,
                half_width_m=hw + 0.45,
                depth_m=BRIDGE_ABUTMENT_DEPTH_M,
                is_start=is_start,
            ))

        # Support piers along elevated spans
        if not fast_pass and (total >= BRIDGE_PIER_MIN_LEN_M or btype == "viaduct"):
            n_spans = max(2, int(round(total / BRIDGE_PIER_SPAN_M)))
            for k in range(1, n_spans):
                s_pos = total * (k / n_spans)
                pxy, pz_deck, ptan = _interp_along(xy, deck_zs, cum, s_pos)
                px, py = float(pxy[0]), float(pxy[1])
                if not _in_box(px, py, box, pad=6.0) or not _in_de_point(frame, px, py):
                    continue
                pz_gnd = _sample_ground_one(ground, px, py, pz_deck - BRIDGE_DEFAULT_CLEAR_Z_M)
                if pz_deck - pz_gnd < 1.2:
                    continue
                pnrm = np.array([-ptan[1], ptan[0]], dtype=np.float64)
                piers_out.append(BridgePierItem(
                    xy=pxy,
                    z_deck=pz_deck,
                    z_ground=pz_gnd,
                    along=ptan,
                    normal=pnrm,
                    width_m=max(2.2, hw * 1.55),
                    thick_m=1.15,
                    style="viaduct" if btype == "viaduct" else "concrete",
                ))

    # --- 2. Tunnels: Portals, DE:327 Signs, Wall Markers, Overhead Warm-Amber Lights ---
    for tn in tunnels:
        xy = tn["xy"]
        _, cum, total = _polyline_metrics(xy)
        if total < TUNNEL_PORTAL_MIN_LEN_M:
            continue
        hw = float(tn["hw"])
        zs = tn["zs"]
        if zs is None:
            t_zs = np.array([_sample_ground_one(ground, float(p[0]), float(p[1]), 0.0) for p in xy], dtype=np.float64)
        else:
            t_zs = zs

        # Portals + DE:327 signs at entry and exit
        for is_entry, end_idx in ((True, 0), (False, len(xy) - 1)):
            ex, ey = float(xy[end_idx, 0]), float(xy[end_idx, 1])
            if not _in_box(ex, ey, box, pad=8.0) or not _in_de_point(frame, ex, ey):
                continue
            if end_idx == 0:
                dv = xy[1] - xy[0]
            else:
                dv = xy[-2] - xy[-1]
            ln = max(float(math.hypot(float(dv[0]), float(dv[1]))), 1e-6)
            into_tunnel = dv / ln
            out_tunnel = -into_tunnel
            nrm = np.array([-into_tunnel[1], into_tunnel[0]], dtype=np.float64)
            z_fl = float(t_zs[end_idx])

            portals_out.append(TunnelPortalItem(
                xy=np.array([ex, ey], dtype=np.float64),
                z_floor=z_fl,
                along=into_tunnel,
                normal=nrm,
                half_width_m=hw + 0.6,
                height_m=TUNNEL_DEFAULT_HEIGHT_M,
                is_entry=is_entry,
                name=tn["name"],
            ))

            # Mount DE:327 sign on the right-hand side of the portal facing approaching traffic
            if is_entry or not tn["oneway"]:
                right = np.array([into_tunnel[1], -into_tunnel[0]], dtype=np.float64)
                sign_xy = np.array([ex, ey], dtype=np.float64) + out_tunnel * 1.4 + right * (hw + 1.05)
                sx, sy = float(sign_xy[0]), float(sign_xy[1])
                if _in_box(sx, sy, box, pad=10.0):
                    sz = _sample_ground_one(ground, sx, sy, z_fl)
                    de327_out.append(TunnelSignItem(
                        xy=sign_xy,
                        z=sz,
                        along=right,
                        toward_traffic=out_tunnel,
                        atlas_key=DE327_ATLAS_KEY,
                    ))

        # Interior reflective wall markers
        if not fast_pass:
            n_markers = max(2, int(math.floor(total / TUNNEL_MARKER_SPACING_M)))
            for k in range(1, n_markers):
                s_pos = total * (k / n_markers)
                mxy, mz, mtan = _interp_along(xy, t_zs, cum, s_pos)
                mx, my = float(mxy[0]), float(mxy[1])
                if not _in_box(mx, my, box, pad=4.0):
                    continue
                mnrm = np.array([-mtan[1], mtan[0]], dtype=np.float64)
                for side in (-1, 1):
                    w_xy = mxy + mnrm * (side * (hw + 0.36))
                    markers_out.append(TunnelMarkerItem(
                        xy=w_xy,
                        z=mz + 1.05,
                        along=mtan,
                        normal=mnrm,
                        side=side,
                        color="amber" if side == 1 else "white",
                    ))

        # Overhead warm-amber tunnel lights along longer tunnels
        if total >= TUNNEL_LIGHT_MIN_LEN_M:
            light_step = 24.0 if level == "low" else TUNNEL_LIGHT_SPACING_M
            n_lights = max(2, int(math.floor(total / light_step)))
            for k in range(1, n_lights):
                s_pos = total * (k / n_lights)
                lxy, lz, ltan = _interp_along(xy, t_zs, cum, s_pos)
                lx, ly = float(lxy[0]), float(lxy[1])
                if not _in_box(lx, ly, box, pad=4.0):
                    continue
                lnrm = np.array([-ltan[1], ltan[0]], dtype=np.float64)
                lights_out.append(TunnelLightItem(
                    xy=lxy,
                    z=lz + TUNNEL_DEFAULT_HEIGHT_M - 0.35,
                    yaw_deg=_yaw_deg(float(ltan[0]), float(ltan[1])),
                    along=ltan,
                    normal=lnrm,
                    tunnel_len_m=total,
                ))

    return BridgeTunnelPlan(
        railings=tuple(railings_out),
        abutments=tuple(abutments_out),
        piers=tuple(piers_out),
        portals=tuple(portals_out),
        de327_signs=tuple(de327_out),
        wall_markers=tuple(markers_out),
        tunnel_lights=tuple(lights_out),
    )


def tunnel_light_descriptors(plan: BridgeTunnelPlan | None) -> list[list]:
    """Serialize planned tunnel lights as `[x, y, z, yaw_deg, range_m, brightness, color]` for `deTunnelLights`."""
    if plan is None or not plan.tunnel_lights:
        return []
    out: list[list] = []
    for lt in plan.tunnel_lights:
        out.append([
            round(float(lt.xy[0]), 2),
            round(float(lt.xy[1]), 2),
            round(float(lt.z), 2),
            round(float(lt.yaw_deg), 1),
            round(float(lt.range_m), 1),
            round(float(lt.brightness), 2),
            str(lt.color),
        ])
    return out


def bridge_descriptors(plan: BridgeTunnelPlan | None) -> dict[str, list[dict[str, Any]]]:
    """Return JSON-serializable bridge & tunnel descriptors for tile metadata / tests."""
    if plan is None:
        return {"railings": [], "abutments": [], "piers": [], "portals": [], "tunnel_lights": []}
    return {
        "railings": [
            {"side": r.side, "style": r.style, "height_m": r.height_m, "segments": len(r.segments)}
            for r in plan.railings
        ],
        "abutments": [
            {
                "x": round(float(a.xy[0]), 2),
                "y": round(float(a.xy[1]), 2),
                "z_deck": round(float(a.z_deck), 2),
                "z_ground": round(float(a.z_ground), 2),
                "half_width_m": round(float(a.half_width_m), 2),
                "is_start": bool(a.is_start),
            }
            for a in plan.abutments
        ],
        "piers": [
            {
                "x": round(float(p.xy[0]), 2),
                "y": round(float(p.xy[1]), 2),
                "z_deck": round(float(p.z_deck), 2),
                "z_ground": round(float(p.z_ground), 2),
                "width_m": round(float(p.width_m), 2),
                "style": p.style,
            }
            for p in plan.piers
        ],
        "portals": [
            {
                "x": round(float(pt.xy[0]), 2),
                "y": round(float(pt.xy[1]), 2),
                "z_floor": round(float(pt.z_floor), 2),
                "half_width_m": round(float(pt.half_width_m), 2),
                "height_m": round(float(pt.height_m), 2),
                "is_entry": bool(pt.is_entry),
                "name": pt.name,
            }
            for pt in plan.portals
        ],
        "tunnel_lights": tunnel_light_descriptors(plan),
    }


def render_de327_sign(w: int = 128, h: int = 128) -> Image.Image:
    """Render German StVO Zeichen 327 (Tunnel): blue square with white border and tunnel arch."""
    stvo_blue = (0, 82, 155)
    white = (248, 248, 246)
    dark = (22, 26, 32)
    img = Image.new("RGB", (w, h), stvo_blue)
    draw = ImageDraw.Draw(img)
    pad = max(4, w // 18)
    draw.rounded_rectangle([pad, pad, w - 1 - pad, h - 1 - pad], radius=8, fill=stvo_blue, outline=white, width=max(3, w // 24))

    # White portal surround + dark tunnel bore arch
    cx = w // 2
    arch_w = int(w * 0.56)
    arch_h = int(h * 0.52)
    x0 = cx - arch_w // 2
    x1 = cx + arch_w // 2
    y_bot = int(h * 0.80)
    y_top = y_bot - arch_h
    draw.rectangle([x0, y_top + arch_w // 4, x1, y_bot], fill=white)
    draw.pieslice([x0, y_top, x1, y_top + arch_w // 2], 180, 360, fill=white)

    bore_pad = max(6, w // 14)
    bx0, bx1 = x0 + bore_pad, x1 - bore_pad
    by_top = y_top + bore_pad
    draw.rectangle([bx0, by_top + (bx1 - bx0) // 4, bx1, y_bot], fill=dark)
    draw.pieslice([bx0, by_top, bx1, by_top + (bx1 - bx0) // 2], 180, 360, fill=dark)
    return img


def get_sign_entries(plan: BridgeTunnelPlan | None) -> list[tuple[str, object]]:
    """Return atlas entries needed by `plan` (DE:327 tunnel signs)."""
    if plan is None or not plan.de327_signs:
        return []
    return [(DE327_ATLAS_KEY, ("de327", None, None))]


def render_sign_slot(item: tuple) -> Image.Image:
    """Render an atlas slot requested by `get_sign_entries`."""
    return render_de327_sign()


def _emit_prism(
    mb,
    center: np.ndarray,
    ax: np.ndarray,
    ay: np.ndarray,
    az: np.ndarray,
    hx: float,
    hy: float,
    hz: float,
    mat_idx: int,
    uv_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    skip_bottom: bool = False,
) -> None:
    if hasattr(mb, "add_box"):
        mb.add_box(center, ax, ay, az, hx, hy, hz, uv_rect, uv_rect, body_mat=mat_idx, face_mat=mat_idx)
        return
    ox = getattr(mb, "ox", 0.0)
    oy = getattr(mb, "oy", 0.0)
    oz = getattr(mb, "oz", 0.0)
    c = np.asarray(center, dtype=np.float64) - np.array([ox, oy, oz], dtype=np.float64)
    u0, v0, u1, v1 = uv_rect
    faces = [
        (ax, ay, az, hx, hy, hz),
        (-ax, -ay, az, hx, hy, hz),
        (ay, -ax, az, hy, hx, hz),
        (-ay, ax, az, hy, hx, hz),
        (az, ax, ay, hz, hx, hy),
    ]
    if not skip_bottom:
        faces.append((-az, ax, -ay, hz, hx, hy))
    for fn, u_ax, v_ax, dn, du, dv in faces:
        base = len(mb.pos)
        fc = c + fn * dn
        for su, sv, uu, vv in (
            (-1.0, -1.0, u0, v0),
            (1.0, -1.0, u1, v0),
            (1.0, 1.0, u1, v1),
            (-1.0, 1.0, u0, v1),
        ):
            p = fc + u_ax * (su * du) + v_ax * (sv * dv)
            mb.pos.append((float(p[0]), float(p[1]), float(p[2])))
            if hasattr(mb, "norms"):
                mb.norms.append((float(fn[0]), float(fn[1]), float(fn[2])))
            if hasattr(mb, "uvs"):
                mb.uvs.append((uu, vv))
        mb.tris.append((base, base + 1, base + 2))
        mb.tris.append((base, base + 2, base + 3))
        if hasattr(mb, "tm"):
            mb.tm.extend((mat_idx, mat_idx))


def bake(mb, plan: BridgeTunnelPlan | None, ground=None, uv_map: dict | None = None, mat_idx: int = 0) -> None:
    """Append mesh-baked bridge railings, abutments, piers, tunnel portals, DE:327 signs, markers, and light fixtures."""
    if mb is None or plan is None or not plan.has_any:
        return

    axis_z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    uvm = uv_map or {}
    swatch = uvm.get(furniture_de.FURNITURE_SWATCH_KEY)
    atlas_mat = 1 if swatch is not None else mat_idx

    def _uv(key: str) -> tuple[float, float, float, float]:
        if swatch is None:
            return (0.0, 0.0, 1.0, 1.0)
        sub = furniture_de._SWATCH_COORDS.get(key)
        if sub is None:
            return swatch
        u0, v0, u1, v1 = swatch
        return (
            u0 + sub[0] * (u1 - u0),
            v0 + sub[1] * (v1 - v0),
            u0 + sub[2] * (u1 - u0),
            v0 + sub[3] * (v1 - v0),
        )

    conc_uv = _uv("concrete")
    steel_uv = _uv("steel")
    amber_uv = _uv("stromkasten")
    white_uv = _uv("altglas_w")
    blue_uv = _uv("altglas_b")

    # 1. Bridge railings (posts + top/mid rails or concrete parapet)
    for rail in plan.railings:
        r_uv = conc_uv if rail.style == "concrete" else steel_uv
        for a2, b2, za, zb in rail.segments:
            dv = b2 - a2
            seg_l = float(math.hypot(float(dv[0]), float(dv[1])))
            if seg_l < 0.25:
                continue
            du = dv / seg_l
            ax = np.array([float(du[0]), float(du[1]), 0.0], dtype=np.float64)
            ay = np.array([-float(du[1]), float(du[0]), 0.0], dtype=np.float64)
            mid = 0.5 * (a2 + b2)
            zm = 0.5 * (za + zb)
            if rail.style == "concrete":
                _emit_prism(
                    mb,
                    np.array([float(mid[0]), float(mid[1]), zm + 0.5 * rail.height_m], dtype=np.float64),
                    ax, ay, axis_z,
                    0.5 * seg_l, 0.14, 0.5 * rail.height_m,
                    mat_idx=atlas_mat,
                    uv_rect=conc_uv,
                    skip_bottom=True,
                )
            else:
                # Top & mid horizontal steel rails
                for h_frac in (0.52, 0.94):
                    _emit_prism(
                        mb,
                        np.array([float(mid[0]), float(mid[1]), zm + rail.height_m * h_frac], dtype=np.float64),
                        ax, ay, axis_z,
                        0.5 * seg_l, 0.035, 0.04,
                        mat_idx=atlas_mat,
                        uv_rect=r_uv,
                    )
                # Vertical posts along segment
                n_posts = max(1, int(math.floor(seg_l / max(1.0, rail.post_spacing_m))))
                for k in range(n_posts + 1):
                    t = k / max(1, n_posts)
                    p = a2 + dv * t
                    zp = za + (zb - za) * t
                    _emit_prism(
                        mb,
                        np.array([float(p[0]), float(p[1]), zp + 0.5 * rail.height_m], dtype=np.float64),
                        ax, ay, axis_z,
                        0.04, 0.04, 0.5 * rail.height_m,
                        mat_idx=atlas_mat,
                        uv_rect=steel_uv,
                        skip_bottom=True,
                    )

    # 2. Sloped concrete bridge abutments
    for abut in plan.abutments:
        ax = np.array([float(abut.along[0]), float(abut.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(abut.normal[0]), float(abut.normal[1]), 0.0], dtype=np.float64)
        zg = _sample_ground_one(ground, float(abut.xy[0]), float(abut.xy[1]), abut.z_ground)
        h_tot = max(0.8, float(abut.z_deck - zg) + 0.4)
        z_bot = float(abut.z_deck) - h_tot
        # Stepped sloped abutment tiers (headwall + wing blocks)
        for tier, (len_f, h_f, off_f) in enumerate(((1.0, 0.45, 0.0), (0.65, 0.78, -0.35), (0.35, 1.0, -0.7))):
            hz = 0.5 * h_tot * h_f
            hx = 0.5 * abut.depth_m * len_f
            cx = float(abut.xy[0]) + ax[0] * off_f
            cy = float(abut.xy[1]) + ax[1] * off_f
            _emit_prism(
                mb,
                np.array([cx, cy, z_bot + hz], dtype=np.float64),
                ax, ay, axis_z,
                hx, abut.half_width_m, hz,
                mat_idx=atlas_mat,
                uv_rect=conc_uv,
                skip_bottom=(tier == 0),
            )

    # 3. Vertical bridge support piers reaching terrain below
    for pier in plan.piers:
        ax = np.array([float(pier.along[0]), float(pier.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(pier.normal[0]), float(pier.normal[1]), 0.0], dtype=np.float64)
        px, py = float(pier.xy[0]), float(pier.xy[1])
        zg = _sample_ground_one(ground, px, py, pier.z_ground)
        z_top = float(pier.z_deck) - 0.30
        z_bot = min(zg, z_top - 0.8) - 0.8
        col_h = max(1.0, z_top - z_bot)
        # Pier shaft (twin columns for wide decks, single column for narrow)
        col_offsets = (-0.28 * pier.width_m, 0.28 * pier.width_m) if pier.width_m >= 5.0 else (0.0,)
        for coff in col_offsets:
            _emit_prism(
                mb,
                np.array([px + ay[0] * coff, py + ay[1] * coff, z_bot + 0.5 * col_h], dtype=np.float64),
                ax, ay, axis_z,
                0.5 * pier.thick_m, 0.55, 0.5 * col_h,
                mat_idx=atlas_mat,
                uv_rect=conc_uv,
                skip_bottom=True,
            )
        # Pier cap beam under deck
        _emit_prism(
            mb,
            np.array([px, py, z_top - 0.22], dtype=np.float64),
            ax, ay, axis_z,
            0.5 * (pier.thick_m + 0.35), 0.5 * pier.width_m, 0.28,
            mat_idx=atlas_mat,
            uv_rect=conc_uv,
        )

    # 4. Concrete tunnel portal facades (left/right buttress, extended headwall, and flared cut-slope wing-walls)
    for pt in plan.portals:
        ax = np.array([float(pt.along[0]), float(pt.along[1]), 0.0], dtype=np.float64)
        ay = np.array([float(pt.normal[0]), float(pt.normal[1]), 0.0], dtype=np.float64)
        px, py = float(pt.xy[0]), float(pt.xy[1])
        z0 = float(pt.z_floor)
        pillar_w = 1.05
        portal_d = 1.60
        headwall_h = 2.00
        # Side concrete portal piers
        for sgn in (-1.0, 1.0):
            off = sgn * (pt.half_width_m + 0.5 * pillar_w)
            _emit_prism(
                mb,
                np.array([px + ay[0] * off, py + ay[1] * off, z0 + 0.5 * (pt.height_m + headwall_h)], dtype=np.float64),
                ax, ay, axis_z,
                0.5 * portal_d, 0.5 * pillar_w, 0.5 * (pt.height_m + headwall_h),
                mat_idx=atlas_mat,
                uv_rect=conc_uv,
                skip_bottom=True,
            )
            # Flared wing-walls extending smoothly outward into the surrounding cut slope
            for tier, (out_d, lat_extra, w_len, w_h) in enumerate((
                (2.2, 1.35, 2.8, pt.height_m * 0.85),
                (4.4, 2.55, 2.8, pt.height_m * 0.55),
                (6.4, 3.60, 2.4, pt.height_m * 0.35),
            )):
                wx = px - ax[0] * out_d + ay[0] * (sgn * (pt.half_width_m + pillar_w + lat_extra))
                wy = py - ax[1] * out_d + ay[1] * (sgn * (pt.half_width_m + pillar_w + lat_extra))
                zg_w = _sample_ground_one(ground, wx, wy, z0)
                z_base = min(z0, zg_w) - 0.8
                tot_h = max(1.2, (z0 + w_h) - z_base)
                _emit_prism(
                    mb,
                    np.array([wx, wy, z_base + 0.5 * tot_h], dtype=np.float64),
                    ax, ay, axis_z,
                    0.5 * w_len, 0.45, 0.5 * tot_h,
                    mat_idx=atlas_mat,
                    uv_rect=conc_uv,
                    skip_bottom=True,
                )
        # Extended overhead portal headwall / lintel into cut slope
        _emit_prism(
            mb,
            np.array([px, py, z0 + pt.height_m + 0.5 * headwall_h], dtype=np.float64),
            ax, ay, axis_z,
            0.5 * (portal_d + 0.4), pt.half_width_m + pillar_w + 1.8, 0.5 * headwall_h,
            mat_idx=atlas_mat,
            uv_rect=conc_uv,
        )

    # 5. DE:327 German tunnel signs at portals
    for sg in plan.de327_signs:
        sx, sy = float(sg.xy[0]), float(sg.xy[1])
        sz = _sample_ground_one(ground, sx, sy, sg.z)
        ax_s = np.array([float(sg.along[0]), float(sg.along[1]), 0.0], dtype=np.float64)
        ay_s = np.array([float(sg.toward_traffic[0]), float(sg.toward_traffic[1]), 0.0], dtype=np.float64)
        _emit_prism(
            mb,
            np.array([sx, sy, sz + 1.25], dtype=np.float64),
            ax_s, ay_s, axis_z,
            0.032, 0.032, 1.25,
            mat_idx=atlas_mat,
            uv_rect=steel_uv,
            skip_bottom=True,
        )
        sign_uv = uvm.get(sg.atlas_key, blue_uv)
        sign_mat = 1 if (sg.atlas_key in uvm or swatch is not None) else mat_idx
        _emit_prism(
            mb,
            np.array([sx, sy, sz + 2.25], dtype=np.float64),
            ax_s, ay_s, axis_z,
            0.32, 0.02, 0.32,
            mat_idx=sign_mat,
            uv_rect=sign_uv,
        )

    # 6. Reflective wall markers along tunnel interior walls
    for mk in plan.wall_markers:
        ax_m = np.array([float(mk.along[0]), float(mk.along[1]), 0.0], dtype=np.float64)
        ay_m = np.array([float(mk.normal[0]), float(mk.normal[1]), 0.0], dtype=np.float64)
        _emit_prism(
            mb,
            np.array([float(mk.xy[0]), float(mk.xy[1]), float(mk.z)], dtype=np.float64),
            ax_m, ay_m, axis_z,
            0.08, 0.025, 0.14,
            mat_idx=atlas_mat,
            uv_rect=amber_uv if mk.color == "amber" else white_uv,
        )

    # 7. Overhead warm-amber tunnel light fixture housings
    for lt in plan.tunnel_lights:
        ax_l = np.array([float(lt.along[0]), float(lt.along[1]), 0.0], dtype=np.float64)
        ay_l = np.array([float(lt.normal[0]), float(lt.normal[1]), 0.0], dtype=np.float64)
        _emit_prism(
            mb,
            np.array([float(lt.xy[0]), float(lt.xy[1]), float(lt.z)], dtype=np.float64),
            ax_l, ay_l, axis_z,
            0.42, 0.16, 0.06,
            mat_idx=atlas_mat,
            uv_rect=amber_uv,
        )
