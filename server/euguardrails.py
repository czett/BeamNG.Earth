"""Optional European steel profiles and estimated motorway outer-edge rails.

Mapped concrete/cable barriers remain authoritative. Country presets follow the
user's community reference map, not an engineering inventory of every road.
"""
import hashlib
import math
import os
import numpy as np
import dmath
import dnp
import geotiles

VERSION='eu-road-details-2026-11-v5-motorway-verges'
VERGE_CONTEXT_M = 32.0
PROFILES={c:('a','red') for c in
          'AD AL AM AT AX AZ BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GE GG GI GR HR HU IE IM IS IT JE LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM TR UA VA XK'.split()}
for c in 'DE IE ME TR'.split():PROFILES[c]=('mixed','red')
for c in 'DK PL HR RS'.split():PROFILES[c]=('b','red')
for c in 'CZ SK'.split():PROFILES[c]=('thin','red')
for c in 'FR IS SE LU MC'.split():PROFILES[c]=(PROFILES[c][0],'white')
for c in 'ES BE GI AD'.split():PROFILES[c]=(PROFILES[c][0],'yellow')
for c in 'IT SM VA'.split():PROFILES[c]=(PROFILES[c][0],'orange_red')
for c in 'GB IE IM JE GG DK NO FI AX FO NL DE CH LI PT EE'.split():PROFILES[c]=(PROFILES[c][0],'none')
PROFILES['LT']=('a','orange');PROFILES['LV']=('a','white_red')
FAMILIES=('a','b','thin');REFLECTORS=('white','red','yellow','orange','orange_red','white_red','none')
# Prefix keeps trees.lua's continuous barrier collision/thinning treatment.
GROUPS=tuple('guardrail_eu_'+f+'_'+r+'_'+part for f in FAMILIES for r in REFLECTORS
             for part in ('run','start','end'))


def enabled():
    return os.environ.get('BNE_EU_ROAD_DETAILS','off').lower() in {'1','on','true'}


def country_at(frame,point):
    import countrybounds
    lat,lon,_=frame.enu_to_geodetic(*point)
    return countrybounds.bundled().at(float(lat),float(lon))


_DEFAULT_COUNTRY_AT = country_at


def _countries_at(frame, pts):
    """Vectorized country lookup for an (n, 3) array of ENU points; honors test mocks on country_at."""
    if not len(pts):
        return []
    if country_at is not _DEFAULT_COUNTRY_AT:
        return [country_at(frame, p) for p in pts]
    import countrybounds
    arr = np.asarray(pts, np.float64).reshape(-1, 3)
    la, lo, _ = frame.enu_to_geodetic(arr[:, 0], arr[:, 1], arr[:, 2])
    la_a = np.asarray(la, np.float64).reshape(-1)
    lo_a = np.asarray(lo, np.float64).reshape(-1)
    return countrybounds.bundled().codes_at(list(zip(la_a.tolist(), lo_a.tolist())))


def preset(country,key=''):
    family,colour=PROFILES.get(country,('a','white'))
    if family=='mixed':family=('a','b')[hashlib.blake2s(str(key).encode(),digest_size=1).digest()[0]%2]
    return family,colour


def group_index(country,key='',part='run'):
    import guardrails
    family,colour=preset(country,key)
    return len(guardrails.STOCK_GROUPS)+GROUPS.index('guardrail_eu_'+family+'_'+colour+'_'+part)


def localize(frame,rows):
    if not enabled():return rows
    if not rows:return []
    result=[list(row) for row in rows]
    idxs=[i for i,r in enumerate(result) if int(r[0])<6]
    if not idxs:
        return result
    pts=np.asarray([result[i][1:4] for i in idxs],np.float64)
    countries=_countries_at(frame,pts)
    la,lo,_=frame.enu_to_geodetic(pts[:,0],pts[:,1],pts[:,2])
    la_a=np.asarray(la,np.float64).reshape(-1)
    lo_a=np.asarray(lo,np.float64).reshape(-1)
    for idx,country,lat,lon in zip(idxs,countries,la_a,lo_a):
        if country in PROFILES:
            r=result[idx];g=int(r[0])
            # Basis of reverse-facing rails already carries its rotation.
            part=('run','start','end','run','end','start')[g]
            key=f'{float(lat):.2f}/{float(lon):.2f}'
            r[0]=group_index(country,key,part)
    return result


def _rail_segments(rows):
    """Only barrier modules, including mapped concrete/cable, for suppression."""
    a=[];b=[]
    for r in rows:
        if len(r)<17:continue
        t=np.array(r[11:13] if int(r[0]) in (6,7) else r[8:10])
        a.append(np.array(r[1:3])-t*1.5);b.append(np.array(r[1:3])+t*1.5)
    return np.asarray(a).reshape(-1,2),np.asarray(b).reshape(-1,2)


def _near_barrier(q,segments,reach=2.0):
    a,b=segments
    if not len(a):return False
    d=b-a;t=np.clip(((q-a)*d).sum(1)/np.maximum((d*d).sum(1),1e-9),0,1)
    return bool((dnp.norm(q-a-t[:,None]*d,axis=1)<reach).any())


HIGHWAY_GUARDRAIL_CLASSES = ("motorway", "motorway_link", "trunk", "trunk_link")
HIGH_SPEED_ARTERIAL_CLASSES = ("primary", "secondary", "primary_link", "secondary_link")
EMBANKMENT_DROP_M = 1.8         # m drop-off beside carriageway that warrants an outer W-beam guardrail
EMBANKMENT_SLOPE_MIN = 0.33     # ~1:3 slope drop-off beside carriageway
EMBANKMENT_PROBE_M = 4.0        # m outward from guardrail line to probe embankment slope
CUT_WALL_PROBE_M = 1.25         # m outward from guardrail line to probe rising cut-hillside wall
CUT_WALL_RISE_M = 0.45          # m adjacent terrain rise above carriageway that suppresses guardrail segment
BRIDGE_APPROACH_M = 24.0        # m approach lead before/after a bridge deck endpoint


def is_motorway_mainline(spec):
    return spec.cls == 'motorway' and spec.oneway and not spec.link and spec.kind == 'paved'


def _has_dense_sidewalk(spec):
    """True when the road actually has an adjacent sidewalk (not merely Spec's default 2.5 m walk width).
    On motorways/ramps, Spec.walk defaults to 2.5 even with urban=False and sides=None."""
    walk = float(getattr(spec, "walk", 0.0) or 0.0)
    if walk <= 0.1:
        return False
    sides = getattr(spec, "sides", None)
    if sides is not None:
        return bool(sides)
    cls = getattr(spec, "cls", None)
    if cls in ("motorway", "motorway_link"):
        return False
    return bool(getattr(spec, "urban", False))


def needs_outer_guardrail(spec, *, bridge_approach=False, embankment_drop_m=0.0, slope=0.0):
    """Emit continuous outer steel W-beam guardrails along:
    - motorway, trunk, and highway ramps (motorway_link, trunk_link, or link on motorway/trunk),
    - rural/suburban high-speed arterials (primary/secondary with maxspeed >= 70 outside dense sidewalks),
    - divided high-speed roads (oneway with maxspeed >= 70),
    - bridge approaches, and
    - embankment edges (slope drop-off beside carriageway)
    where there is no adjacent dense sidewalk."""
    if getattr(spec, "kind", None) != "paved":
        return False
    if _has_dense_sidewalk(spec):
        return False
    cls = getattr(spec, "cls", None)
    if cls in HIGHWAY_GUARDRAIL_CLASSES:
        return True
    if getattr(spec, "link", False) and cls in ("motorway", "trunk"):
        return True
    speed_kmh = getattr(spec, "kmh", None)
    if speed_kmh is None:
        speed_kmh = getattr(spec, "maxspeed", 0)
    speed_val = float(speed_kmh or 0.0)
    if cls in HIGH_SPEED_ARTERIAL_CLASSES and speed_val >= 70.0:
        return True
    if getattr(spec, "oneway", False) and speed_val >= 70.0:
        return True
    if bridge_approach or getattr(spec, "bridge_approach", False):
        return True
    spec_drop = float(getattr(spec, "embankment_drop_m", 0.0) or 0.0)
    spec_slope = float(getattr(spec, "slope", 0.0) or 0.0)
    if (float(embankment_drop_m or 0.0) >= EMBANKMENT_DROP_M
            or spec_drop >= EMBANKMENT_DROP_M
            or float(slope or 0.0) >= EMBANKMENT_SLOPE_MIN
            or spec_slope >= EMBANKMENT_SLOPE_MIN
            or getattr(spec, "embankment", False)):
        return True
    return False


def _deck_endpoints(decks):
    """Collect (xy, half_width) of bridge deck start/end points for bridge-approach guardrail detection."""
    pts = []
    for deck in decks or ():
        line = np.asarray(deck.get("n", ()), float)
        if len(line) < 2 or line.shape[1] < 2:
            continue
        half = float(deck.get("w", 0.0)) * 0.5
        pts.append((line[0, :2], half))
        pts.append((line[-1, :2], half))
    return pts


def _near_bridge_approach(q_xy, endpoints, reach=BRIDGE_APPROACH_M):
    """True when 2D point q_xy lies within reach of a bridge deck endpoint."""
    for ep, half in endpoints:
        if float(dnp.hypot(q_xy[0] - ep[0], q_xy[1] - ep[1])) <= reach + half + 2.0:
            return True
    return False


def _embankment_drop_and_slope(frame, p, n, half_width, elev, probe_m=EMBANKMENT_PROBE_M):
    """Return (drop_m, slope) from road edge p to terrain probe_m beyond the guardrail line."""
    try:
        edge = p[:2] + n * (half_width + 1.0)
        outer = p[:2] + n * (half_width + 1.0 + probe_m)
        la, lo, _ = frame.enu_to_geodetic(np.array([edge[0], outer[0]], float),
                                          np.array([edge[1], outer[1]], float),
                                          np.zeros(2, float))
        h = np.asarray(elev(la, lo), float).reshape(-1)
        z = np.asarray(frame.geodetic_to_enu(la, lo, h)[2], float).reshape(-1)
        drop = max(0.0, float(z[0] - z[1]))
        return drop, drop / max(float(probe_m), 1e-6)
    except Exception:
        return 0.0, 0.0


def _verge_evidence(rows):
    """Mapped modules and short openings between facing mapped terminals."""
    a, b = _rail_segments(rows)
    xyz = np.asarray([r[1:4] for r in rows if len(r) >= 17], float).reshape(-1, 3)
    lines = np.column_stack((b - a, np.zeros(len(a))))
    terminals = [(np.asarray(r[1:4]), np.asarray(r[8:10]) * (-1 if r[0] in (1, 5) else 1))
                 for r in rows if len(r) >= 17 and r[0] in (1, 2, 4, 5)]
    if terminals:
        ends, outward = map(np.asarray, zip(*terminals))
        gaps, spans = [], []
        for i, (end, heading) in enumerate(terminals):
            d = ends[i+1:] - end
            along = dnp.matmul(d[:, :2], heading)
            across = d[:, 0] * heading[1] - d[:, 1] * heading[0]
            match = ((along >= 4.) & (along <= 25.) & (np.abs(across) <= 1.5)
                     & (np.abs(d[:, 2]) <= 1.8) & (dnp.matmul(outward[i+1:], heading) < -.94))
            gaps.extend(end + .5 * d[match])
            spans.extend(d[match])
        if gaps:
            xyz = np.vstack((xyz, gaps))
            lines = np.vstack((lines, spans))
    half = .5 * dnp.norm(lines[:, :2], axis=1)
    return xyz, lines / np.maximum(2. * half[:, None], 1e-9), half


def _verge_covered(q, tangent, outward, evidence):
    xyz, axes, half = evidence
    delta = q - xyz
    along = np.clip((delta[:, :2] * axes[:, :2]).sum(1), -half, half)
    offset = delta - along[:, None] * axes
    across = dnp.matmul(offset[:, :2], outward)
    return bool(((np.abs(dnp.matmul(axes[:, :2], tangent)) > .85)
                 & (np.abs(dnp.matmul(offset[:, :2], tangent)) < 1.75)
                 & (np.abs(offset[:, 2]) < 2.)
                 & (across > -6.) & (across < 1.5)).any())


def _clear(q,segments,margin=.55):
    if segments is None:return True
    v=q[:2]-segments['a'];s=np.clip((v*segments['unit']).sum(1),0,segments['len'])
    return not (dnp.norm(v-s[:,None]*segments['unit'],axis=1)<segments['half']+margin).any()


def sos_access(rows,phones,road_segments=None):
    """Recess existing and estimated steel rails; two sloped ends leave access.

    The dimensions are scenery estimates. Concrete, cable, bridge-level rails
    and phones in the carriageway are untouched. The phone's source position
    remains fixed; only the local steel run adapts around it.
    """
    import guardrails as g
    rows=[list(r)for r in rows];removed=set();caps=[]
    for phone in phones:
        p=phone['point'];t=phone['travel'];n=phone['normal'];sides={}
        for i,r in enumerate(rows):
            if i in removed or len(r)<17 or int(r[0])<len(g.STOCK_GROUPS):continue
            local=int(r[0])-len(g.STOCK_GROUPS)
            if local%3:continue                         # an existing terminal
            q=np.asarray(r[1:4],float);delta=p[:2]-q[:2]
            along=float(dnp.matmul(delta, t));across=float(dnp.matmul(delta, n))
            if not 0.<across<5. or abs(along)>22 or abs(p[2]-q[2])>1.8:continue
            if abs(along)<6.:
                removed.add(i);continue
            amount=min(.85,max(0.,across-.6))*dnp.sq(1-abs(along)/22.)
            moved=q.copy();moved[:2]+=n*amount
            if not _clear(moved,road_segments):continue
            r[1:4]=list(map(float,moved))
            # Chords follow the shallow bend instead of keeping the old tangent.
            forward=np.array(r[8:11],float)
            slope=2*min(.85,max(0.,across-.6))*(1-abs(along)/22.)/22.*np.sign(along)
            forward[:2]+=n*slope*float(dnp.matmul(forward[:2], t))
            forward/=max(dnp.norm(forward),1e-9)
            back=np.cross([0.,0.,1.],forward);back/=max(dnp.norm(back),1e-9)
            r[8:17]=list(forward)+list(back)+list(np.cross(forward,back))
            if abs(along)<8.79:
                side=1 if along>0 else -1
                if side not in sides or abs(along)<sides[side][0]:sides[side]=(abs(along),r)
        for _,r in sides.values():
            cap=list(r);forward=np.array(r[8:11]);direction=1 if dnp.matmul(p[:2]-r[1:3], forward[:2])>0 else -1
            pos=np.array(r[1:4])+forward*direction*1.45
            cap[1:4]=list(map(float,pos));cap[0]=int(r[0])+(2 if direction>0 else 1)
            caps.append(cap)
    return [r for i,r in enumerate(rows)if i not in removed]+caps


def extend(frame,roads,box,elev,mapped,decks=(),*,context=None):
    """Outer rail estimates: no crossing carriageways, ramps, bridges or mapped barriers.

    Uses full feature station origins then half-open tile ownership. This is
    intentionally a visual motorway fallback, not a claim rails exist everywhere.
    Vectorizes country, embankment-probe, and final post elevation queries into
    at most two batched elev() calls per tile.
    """
    if not enabled():return mapped
    from europeinfra import LEFT_HAND
    import furniture as f
    import guardrails as g
    from roadphones import on_highways
    phones=on_highways(frame,roads,box,50)
    rsegs=g._road_segments(roads)
    evidence=_verge_evidence(mapped if context is None else context)
    deck_segments=g._deck_segments(decks)
    deck_ends=_deck_endpoints(decks)
    x0, y0, x1, y1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    result=list(mapped);seen=set()
    # Collect candidate stations across all roads first so embankment probes and
    # final post heights run in single batched elev() calls instead of per-2.8m scalar calls.
    pending_emb = []   # (cand_idx, edge_xy, outer_xy, spec)
    candidates = []    # [fid, spec, side, country, q, t, a, b, needs_emb_check, span_key]
    for fid,spec,line,*_ in roads:
        if getattr(spec, "kind", None) != "paved" or _has_dense_sidewalk(spec):
            continue
        base_needed = needs_outer_guardrail(spec)
        line=np.asarray(line,float)
        if len(line)<2 or line.shape[1]<3:continue
        identity=(str(fid),tuple(np.round(line[0,:2],2)),tuple(np.round(line[-1,:2],2)))
        if identity in seen:continue
        seen.add(identity)
        bands = getattr(elev, "content_bands", None)
        if bands and bands.intersects(line, spec.width / 2 + 3.0):
            continue
        length=f._arclen(line)[-1]
        if length<4:continue
        count=max(1,int(math.ceil(length/2.8)))
        stations=(np.arange(count)+.5)*(length/count)
        # Existing source direction is preserved; dir chooses the driving side.
        pts,tans=f._at(line,stations);before,_=f._at(line,stations-1.5);after,_=f._at(line,stations+1.5)
        outer_side=(1 if country_at(frame,pts[len(pts)//2]) in LEFT_HAND else -1)*(spec.dir or 1)
        sides = (-1, 1) if (spec.cls in ("motorway_link", "trunk_link") or getattr(spec, "link", False) or not spec.oneway) else (outer_side,)
        half_w = float(spec.width) / 2.0
        off = half_w + 1.0
        # Keep guardrail segments merged/batched per road span (one Forest group per span fid)
        for side in sides:
            ns = np.column_stack((-tans[:, 1], tans[:, 0])) * side
            qs = pts.copy()
            qs[:, :2] += ns * off
            in_box = (qs[:, 0] >= x0) & (qs[:, 0] < x1) & (qs[:, 1] >= y0) & (qs[:, 1] < y1)
            if not in_box.any():
                continue
            idxs = np.flatnonzero(in_box)
            countries = _countries_at(frame, qs[idxs])
            for ii, country in zip(idxs, countries):
                if country not in PROFILES:
                    continue
                q = qs[ii]
                t = tans[ii]
                n = ns[ii]
                # Clearance & coverage checks BEFORE any elevation probe so rejected
                # stations never trigger embankment or post elev() queries.
                if any(not _clear(q+np.r_[t*step,0.],rsegs)for step in (-1.5,0.,1.5)):continue
                if _verge_covered(q,t[:2],n,evidence):continue
                if deck_segments is not None and g._relate(q[:2],deck_segments,t[:2]) is not None:continue
                needs_emb = False
                if not base_needed:
                    is_approach = bool(deck_ends) and _near_bridge_approach(q[:2], deck_ends)
                    if not needs_outer_guardrail(spec, bridge_approach=is_approach):
                        needs_emb = True
                cand_idx = len(candidates)
                p = pts[ii]
                candidates.append((str(fid), spec, side, country, q, t, before[ii], after[ii], needs_emb, p, n))
                if needs_emb:
                    pending_emb.append((cand_idx, p[:2] + n * off, p[:2] + n * (off + EMBANKMENT_PROBE_M), spec))

    # Batch 1: single vectorized elev() for all embankment probes across the tile
    keep_mask = [not c[8] for c in candidates]
    if pending_emb:
        try:
            n_emb = len(pending_emb)
            probe_xy = np.empty((n_emb * 2, 2), np.float64)
            for k, (_ci, edge_xy, outer_xy, _sp) in enumerate(pending_emb):
                probe_xy[k * 2] = edge_xy
                probe_xy[k * 2 + 1] = outer_xy
            la, lo, _ = frame.enu_to_geodetic(probe_xy[:, 0], probe_xy[:, 1], np.zeros(n_emb * 2, np.float64))
            h = np.asarray(elev(la, lo), np.float64).reshape(-1)
            z = np.asarray(frame.geodetic_to_enu(la, lo, h)[2], np.float64).reshape(-1)
            for k, (ci, _e, _o, sp) in enumerate(pending_emb):
                drop = max(0.0, float(z[k * 2] - z[k * 2 + 1]))
                slope = drop / max(float(EMBANKMENT_PROBE_M), 1e-6)
                if needs_outer_guardrail(sp, embankment_drop_m=drop, slope=slope):
                    keep_mask[ci] = True
        except Exception:
            pass

    # Batch 2: single vectorized elev() for all surviving guardrail posts, road centerline Z, and outward cut-wall probes
    surviving = [candidates[i] for i, ok in enumerate(keep_mask) if ok]
    if surviving:
        n_surv = len(surviving)
        sq = np.asarray([c[4] for c in surviving], np.float64)
        sp = np.asarray([c[9] for c in surviving], np.float64)
        sn = np.asarray([c[10] for c in surviving], np.float64)
        outer_xy = sq[:, :2] + sn * CUT_WALL_PROBE_M
        all_x = np.concatenate([sq[:, 0], sp[:, 0], outer_xy[:, 0]])
        all_y = np.concatenate([sq[:, 1], sp[:, 1], outer_xy[:, 1]])
        all_z = np.zeros(n_surv * 3, np.float64)
        la, lo, _ = frame.enu_to_geodetic(all_x, all_y, all_z)
        h = np.asarray(elev(la, lo), np.float64).reshape(-1)
        z_all = np.asarray(frame.geodetic_to_enu(la, lo, h)[2], np.float64).reshape(-1)
        qz_all = z_all[:n_surv]
        road_z_all = z_all[n_surv:2 * n_surv]
        outer_z_all = z_all[2 * n_surv:]
        span_groups = {}
        for (fid_s, _spec, side, country, q, t, a, b, _ne, _p, _n), qz, road_z, outer_z in zip(
                surviving, qz_all, road_z_all, outer_z_all):
            # Suppress guardrail segments against rising hillside cut walls (ground_z > road_z + CUT_WALL_RISE_M).
            if math.isfinite(road_z) and ((math.isfinite(outer_z) and outer_z > road_z + CUT_WALL_RISE_M)
                                          or (math.isfinite(qz) and qz > road_z + CUT_WALL_RISE_M)):
                continue
            forward=np.r_[t[:2],(b[2]-a[2])/3.];forward/=max(dnp.norm(forward),1e-9)
            # The model's smooth side is -local Y; face it toward the road.
            if side<0:forward=-forward
            back=np.cross([0,0,1],forward);back/=max(dnp.norm(back),1e-9)
            up=np.cross(forward,back)
            gk = (fid_s, side, country)
            sg = span_groups.get(gk)
            if sg is None:
                sg = span_groups[gk] = group_index(country, fid_s)
            row=[sg,float(q[0]),float(q[1]),float(qz),math.degrees(dmath.atan2(forward[1],forward[0])),0.,.9,0.,*forward,*back,*up]
            result.append(row)
    return sos_access(localize(frame,result),phones,rsegs)
