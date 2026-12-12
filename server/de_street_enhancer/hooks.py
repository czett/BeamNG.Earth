"""Orchestration hooks connecting `de_street_enhancer` cleanly to tile workers."""

import inspect
import logging
import math
import numpy as np

from . import bridges_tunnels_de
from . import classifier
from . import furniture_de
from . import landmarks_de
from . import landscape_de
from . import parking_de
from . import placement
from . import rail_and_landmarks
from . import rest_areas
from . import roadworks
from . import speed_cameras
from . import sto_signs
from . import texture_atlas
from . import town_edge_de


log = logging.getLogger("earthd.de_enhancer")


def prepare_commercial_fascias(
    md,
    frame,
    tx,
    ty,
    items: list,
    out_dir: str | None,
    vfs_dir: str | None,
    de_detail=None,
) -> tuple[dict | None, bytes | None, set[int]]:
    """Build Germany (`DE`) illuminated shopfront fascia mesh & atlas for one tile.

    Must execute AFTER `buildings.doors(...)` (which populates `spec.street`,
    `spec.front`, `spec.sign`) and BEFORE `buildings.road_tile(...)` (so generic
    flat `buildings._signs()` boxes are suppressed on enhanced walls).

    Returns:
        `(face_entry, shop_cdae_bytes, suppressed_spec_ids)`.
    """
    import de_enhancer
    import roads as roadsmod

    if not items or out_dir is None or vfs_dir is None:
        return None, None, set()

    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    box = roadsmod.tile_bbox(tx, ty)
    x0, y0, x1, y1 = box[:4]
    margin_m = float(getattr(classifier, "TILE_POI_MARGIN_M", 48.0))
    cells = roadsmod.cells_of_tile(frame, tx, ty, margin_m)
    tile_pois = classifier.load_tile_pois(md, frame, cells, x0, y0, box=box)
    near_road_lines = []
    if md is not None:
        road_layers = []
        for k in cells:
            try:
                rl = md.cell(k, layers=("roads",), kind="demand").layers.get("roads")
                if rl is not None:
                    road_layers.append(rl)
            except Exception:
                continue
        if road_layers:
            import buildings as buildingsmod
            import mapgeom
            size_m = max(float(x1 - x0), float(y1 - y0))
            near_road_lines = list(buildingsmod.road_lines(
                frame,
                road_layers,
                float(x0),
                float(y0),
                margin=margin_m,
                size=size_m,
                classes=buildingsmod.THROUGH_CLASSES | {"pedestrian", "service"},
                skip_sub=("parking_aisle",),
            ))
            # Also retain parking_aisle centerlines separately so setback supermarkets match their lot entrance wall.
            for rl in road_layers:
                if rl is None or len(rl.kind) == 0:
                    continue
                cls_col = rl.attrs.get("class")
                sub_col = rl.attrs.get("subclass")
                if cls_col is None or sub_col is None:
                    continue
                bb = rl.boxes(frame)
                near_idx = np.flatnonzero(
                    (bb[:, 2] - x0 >= -margin_m) & (bb[:, 0] - x0 <= size_m + margin_m)
                    & (bb[:, 3] - y0 >= -margin_m) & (bb[:, 1] - y0 <= size_m + margin_m)
                )
                aisle_lls = [
                    np.asarray(rl.lonlat[rl.coord_off[rl.ring_off[rl.part_off[i]]]:rl.coord_off[rl.ring_off[rl.part_off[i + 1]]]], np.float64)
                    for i in near_idx.tolist()
                    if str(sub_col[i] or "").lower() == "parking_aisle"
                ]
                aisle_lls = [ll for ll in aisle_lls if len(ll) >= 2]
                for en in (mapgeom.enu_rings(rl, frame, aisle_lls) if aisle_lls else ()):
                    xy = np.stack([en[:, 0] - float(x0), en[:, 1] - float(y0)], 1)
                    if np.isfinite(xy).all() and len(xy) >= 2:
                        near_road_lines.append({"cls": "service", "sub": "parking_aisle", "pts": xy})
    targets, suppress_ids = classifier.classify_commercial_buildings(
        items,
        tile_pois,
        frame,
        float(x0),
        float(y0),
        tile_size=max(float(x1 - x0), float(y1 - y0)),
        box=box,
        roads=near_road_lines,
    )
    hn_targets = [] if (level == "low" or fast_pass) else classifier.collect_housenumbers(items, suppress_ids=suppress_ids)
    if not targets and not hn_targets:
        return None, None, set()

    lit_entries: list[tuple[str, object]] = []
    matte_entries: list[tuple[str, object]] = []
    for t in targets:
        key = f"shop|{t.spec_brand.key}|{t.label}"
        is_lit = getattr(t.spec_brand, "illuminated", True) and (getattr(t, "illuminated", None) is not False)
        if is_lit:
            lit_entries.append((key, (t.spec_brand, t.label)))
        else:
            matte_entries.append((key, (t.spec_brand, t.label)))

    # Compactly pack up to 4 unique house numbers per 512x64 atlas slot (128x64 each) in a separate atlas
    # so dense residential house-number grids never starve commercial shop fascias.
    unique_nums = sorted({h.number for h in hn_targets})
    hn_groups: list[tuple[str, list[str]]] = []
    hn_entries: list[tuple[str, object]] = []
    for i in range(0, len(unique_nums), 4):
        chunk = unique_nums[i : i + 4]
        g_key = f"hngrid|{i // 4}|" + ",".join(chunk)
        hn_groups.append((g_key, chunk))
        hn_entries.append((g_key, chunk))

    sh_pages: list[dict] = []
    shm_pages: list[dict] = []
    uv_map: dict[str, tuple[float, float, float, float]] = {}
    shop_mat_by_key: dict[str, str] = {}

    if lit_entries:
        sh_pages = texture_atlas.pack_atlas_pages(
            lit_entries,
            lambda item: texture_atlas.render_shop_fascia_pair(item[0], item[1]),
            out_dir,
            vfs_dir,
            prefix="sh",
            skip_render_if_cached=True,
            slot_w=texture_atlas.SHOP_SLOT_W,
            slot_h=texture_atlas.SHOP_SLOT_H,
            pad_px=texture_atlas.SHOP_INNER_PAD,
            use_bc7=True,
            bc7_fast_mode=True,
            emissive_pair=True,
        )
        for pg in sh_pages:
            uv_map.update(pg["uv_map"])
            for k in pg["uv_map"]:
                shop_mat_by_key[k] = pg["mat_name"]

    if matte_entries:
        shm_pages = texture_atlas.pack_atlas_pages(
            matte_entries,
            lambda item: texture_atlas.render_shop_fascia_pair(item[0], item[1]),
            out_dir,
            vfs_dir,
            prefix="shm",
            skip_render_if_cached=True,
            slot_w=texture_atlas.SHOP_SLOT_W,
            slot_h=texture_atlas.SHOP_SLOT_H,
            pad_px=texture_atlas.SHOP_INNER_PAD,
            use_bc7=True,
            bc7_fast_mode=True,
            emissive_pair=False,
        )
        for pg in shm_pages:
            uv_map.update(pg["uv_map"])
            for k in pg["uv_map"]:
                shop_mat_by_key[k] = pg["mat_name"]

    hn_mat = None
    hn_vfs = None
    if hn_entries:
        hn_mat, _hn_dds, hn_vfs, hn_uv, _hn_img = texture_atlas.pack_atlas(
            hn_entries,
            texture_atlas.render_housenumber_grid,
            out_dir,
            vfs_dir,
            prefix="hn",
            skip_render_if_cached=True,
            max_slots=128,
        )
        if hn_mat and hn_vfs and hn_uv:
            for g_key, chunk in hn_groups:
                slot_uv = hn_uv.get(g_key)
                if slot_uv is None:
                    continue
                for col, num in enumerate(chunk):
                    uv_map[f"hn|{num}"] = texture_atlas.uv_subrect(
                        slot_uv,
                        col * 0.25 + 0.008,
                        0.06,
                        (col + 1) * 0.25 - 0.008,
                        0.94,
                    )
        else:
            hn_mat = None
            hn_vfs = None

    atlas_primary = (
        sh_pages[0]["mat_name"] if sh_pages
        else (shm_pages[0]["mat_name"] if shm_pages else hn_mat)
    )
    if not atlas_primary or not uv_map:
        return None, None, set()

    missing_shops = sum(1 for t in targets if f"shop|{t.spec_brand.key}|{t.label}" not in uv_map)
    missing_hns = sum(1 for h in hn_targets if f"hn|{h.number}" not in uv_map)
    if missing_shops or missing_hns:
        log.warning(
            "de_enhancer hooks: tile %s_%s skipped %d shop(s) and %d house number(s) without atlas UV",
            tx, ty, missing_shops, missing_hns,
        )

    # Clear legacy generic sign bands so enhanced brand panels never z-fight.
    for spec, _, _ in items:
        if id(spec) in suppress_ids:
            spec.sign = None

    enc_params = inspect.signature(placement.encode_shop_and_housenumbers_mesh).parameters
    enc_kwargs: dict[str, object] = {"hn_mat": hn_mat}
    if "matte_mat" in enc_params and shm_pages:
        enc_kwargs["matte_mat"] = shm_pages[0]["mat_name"]
    if "shop_mat_by_key" in enc_params:
        enc_kwargs["shop_mat_by_key"] = shop_mat_by_key
    elif "mat_by_key" in enc_params:
        enc_kwargs["mat_by_key"] = shop_mat_by_key
    shop_blob = placement.encode_shop_and_housenumbers_mesh(
        targets, hn_targets, atlas_primary, uv_map, **enc_kwargs
    )
    if shop_blob is None:
        return None, None, set()

    face: dict[str, dict] = {}
    for pg in sh_pages:
        mat_entry = {
            "texture": pg["vfs_path"],
            "emissive": True,
            "nits": 35,
            "glowColor": "1 0.94 0.84",
        }
        if pg.get("emissive_vfs_path"):
            mat_entry["emissiveMap"] = pg["emissive_vfs_path"]
        face[pg["mat_name"]] = mat_entry
    for pg in shm_pages:
        face[pg["mat_name"]] = {"texture": pg["vfs_path"], "emissive": False}
    if hn_mat and hn_vfs:
        face[hn_mat] = {"texture": hn_vfs, "emissive": False}
    return face, shop_blob, suppress_ids


def build_streets_and_yards(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    street_names: dict,
    props: list,
    walks: list | None,
    items: list | None,
    drives: list[dict] | None,
    garage_drives: list[dict] | None,
    rings: list[np.ndarray] | None,
    ground,
    out_dir: str | None,
    vfs_dir: str | None,
    de_detail=None,
) -> tuple[dict | None, bytes | None, list[list], list[list[float]]]:
    """Build Feature A (street name signs `.cdae` bytes + atlas), landmarks/bells, and Feature C (residential yard props)."""
    import de_enhancer
    import furniture

    level, fast_pass = de_enhancer.normalize_detail(de_detail)

    x0, y0, _, _ = box
    street_face = None
    street_blob = None
    church_bells: list[list[float]] = []
    rings_arr = [rr for r in (rings or ()) if (rr := placement._finite_2d(r, min_pts=3)) is not None]
    arms_map = furniture._arms(near_roads) if near_roads else {}

    if near_roads and out_dir is not None and vfs_dir is not None:
        posts = (
            placement.plan_street_signs(
                frame,
                near_roads,
                box,
                street_names,
                props,
                ground,
                rings=rings,
                drives=drives,
                style_variant="blue",
                arms_map=arms_map,
                rings_arr=rings_arr,
            )
            if street_names
            else []
        )
        furn_plan = furniture_de.plan_de_street_furniture(
            md,
            frame,
            box,
            near_roads,
            walks,
            props,
            drives,
            garage_drives,
            rings,
            ground,
            items=items,
            tx=tx,
            ty=ty,
            arms_map=arms_map,
            rings_arr=rings_arr,
            level=level,
            fast_pass=fast_pass,
        )
        if furn_plan.suppressed_recycle_xy and isinstance(props, list):
            props[:] = [
                r
                for r in props
                if not (
                    str(r[0]) == "recyclebin"
                    and any(math.hypot(float(r[1]) - sx, float(r[2]) - sy) < 5.0 for sx, sy in furn_plan.suppressed_recycle_xy)
                )
            ]

        lm_plan = None
        if items and near_roads:
            lm_plan = landmarks_de.plan_landmarks(
                md, frame, box, items, near_roads, ground, level=level, fast_pass=fast_pass
            )
            if lm_plan.prop_rows and isinstance(props, list):
                props.extend(list(r) for r in lm_plan.prop_rows)
            if lm_plan.church_bells:
                church_bells.extend(list(b) for b in lm_plan.church_bells)

        park_plan = parking_de.plan(
            md,
            frame,
            box,
            near_roads,
            items=items,
            drives=list(drives or ()) + list(garage_drives or ()),
            rings=rings_arr,
            ground=ground,
            level=level,
            fast_pass=fast_pass,
        )
        if park_plan.prop_rows and isinstance(props, list):
            props.extend(list(r) for r in park_plan.prop_rows)

        rl_plan = rail_and_landmarks.plan_rail_and_landmarks(
            md, frame, box, near_roads, ground, level=level, fast_pass=fast_pass, existing_props=props
        )
        if rl_plan.prop_rows and isinstance(props, list):
            props.extend(list(r) for r in rl_plan.prop_rows)

        te_plan = town_edge_de.plan_town_edge(
            md,
            frame,
            box,
            items=items,
            near_roads=near_roads,
            ground=ground,
            existing_props=props,
            furn_plan=furn_plan,
            level=level,
            fast_pass=fast_pass,
        )
        if te_plan.prop_rows and isinstance(props, list):
            props.extend(list(r) for r in te_plan.prop_rows)

        bt_plan = bridges_tunnels_de.plan_bridges_and_tunnels(
            md, frame, box, near_roads, ground=ground, level=level, fast_pass=fast_pass, existing_props=props
        )
        if bt_plan.prop_rows and isinstance(props, list):
            props.extend(list(r) for r in bt_plan.prop_rows)

        has_lm = lm_plan is not None and lm_plan.has_any
        has_rl = rl_plan is not None and rl_plan.has_any
        has_te = te_plan is not None and te_plan.has_any
        has_bt = bt_plan is not None and bt_plan.has_any
        if posts or furn_plan.has_any or park_plan.has_any or has_lm or has_rl or has_te or has_bt:
            entries: list[tuple[str, object]] = [
                (f"street|{variant}|{name}", ("street", name, variant))
                for p in posts
                for name, _d, _z, variant in p.blades
            ]
            if furn_plan.has_any or has_lm or has_rl or has_te or has_bt:
                entries.append((furniture_de.FURNITURE_SWATCH_KEY, ("swatch", None, None)))
            if furn_plan.has_any:
                for stop in furn_plan.bus_stops:
                    entries.append((f"busstop|{stop.name}", ("busstop", stop.name, None)))
            if park_plan.has_any:
                entries.append((parking_de.PARKING_SWATCH_KEY, ("park_swatch", None, None)))
            if has_rl:
                entries.extend(rail_and_landmarks.get_sign_entries(rl_plan))
            if has_bt:
                entries.extend(bridges_tunnels_de.get_sign_entries(bt_plan))

            fuel_entries: list[tuple[str, object]] = [
                (
                    f"fuel|{fp.brand_key}|{fp.e10}|{fp.e5}|{fp.diesel}",
                    ("fuel", fp, None),
                )
                for fp in furn_plan.fuel_pylons
            ]

            def _render_street_slot(item):
                kind, a, b = item
                if kind == "swatch":
                    return texture_atlas.render_furniture_swatch()
                if kind == "park_swatch":
                    return texture_atlas.render_parking_swatch()
                if kind == "busstop":
                    return texture_atlas.render_bus_stop_panel(a)
                if kind == "fuel":
                    return texture_atlas.render_fuel_pylon(a.brand_key, a.brand_label, a.e10, a.e5, a.diesel)
                if kind in ("railstation", "de265"):
                    return rail_and_landmarks.render_sign_slot(item)
                if kind == "de327":
                    return bridges_tunnels_de.render_sign_slot(item)
                return texture_atlas.render_street_plate(a, variant=b)

            def _render_fuel_slot_pair(item):
                _kind, a, _b = item
                svcs = tuple(
                    s
                    for ok, s in (
                        (getattr(a, "is_24h", True), "24h"),
                        (getattr(a, "has_shop", True), "Shop"),
                        (getattr(a, "car_wash", False), "Wash"),
                    )
                    if ok
                ) or ("24h", "Shop")
                return texture_atlas.render_fuel_pylon_pair(
                    a.brand_key, a.brand_label, a.e10, a.e5, a.diesel, services=svcs
                )

            mat_name, _dds, vfs_tex, uv_map, _img = texture_atlas.pack_atlas(
                entries,
                _render_street_slot,
                out_dir,
                vfs_dir,
                prefix="st",
                skip_render_if_cached=True,
            )
            fp_mat_name = None
            fp_vfs_tex = None
            fp_em_vfs = None
            if mat_name and vfs_tex and fuel_entries:
                fp_pages = texture_atlas.pack_atlas_pages(
                    fuel_entries,
                    _render_fuel_slot_pair,
                    out_dir,
                    vfs_dir,
                    prefix="fp",
                    skip_render_if_cached=True,
                    slot_w=texture_atlas.FUEL_SLOT_W,
                    slot_h=texture_atlas.FUEL_SLOT_H,
                    pad_px=texture_atlas.FUEL_INNER_PAD,
                    use_bc7=True,
                    bc7_fast_mode=True,
                    emissive_pair=True,
                )
                if fp_pages:
                    fp_mat_name = fp_pages[0]["mat_name"]
                    fp_vfs_tex = fp_pages[0]["vfs_path"]
                    fp_em_vfs = fp_pages[0].get("emissive_vfs_path")
                    for fp_pg in fp_pages:
                        uv_map.update(fp_pg["uv_map"])

            fc_mat_name = None
            fc_vfs_tex = None
            fc_em_vfs = None
            canopy_collars = getattr(furn_plan, "canopy_collars", ()) or ()
            if mat_name and vfs_tex and canopy_collars:
                from . import fuel_station_de

                fc_entries: list[tuple[str, object]] = [
                    (f"canopy|{col.brand_key}|{col.brand_label}", ("collar", col))
                    for col in canopy_collars
                ]
                fc_entries.append((fuel_station_de.CANOPY_SOFFIT_KEY, ("soffit", None)))

                def _render_fc_pair(item):
                    fc_kind, col_obj = item
                    if fc_kind == "soffit":
                        return (
                            fuel_station_de.render_canopy_soffit(
                                w=texture_atlas.SHOP_SLOT_W, h=texture_atlas.SHOP_SLOT_H
                            ),
                            fuel_station_de.render_canopy_soffit_emissive(
                                w=texture_atlas.SHOP_SLOT_W, h=texture_atlas.SHOP_SLOT_H
                            ),
                        )
                    return (
                        fuel_station_de.render_canopy_collar(
                            col_obj.brand_key,
                            col_obj.brand_label,
                            w=texture_atlas.SHOP_SLOT_W,
                            h=texture_atlas.SHOP_SLOT_H,
                        ),
                        fuel_station_de.render_canopy_collar_emissive(
                            col_obj.brand_key,
                            col_obj.brand_label,
                            w=texture_atlas.SHOP_SLOT_W,
                            h=texture_atlas.SHOP_SLOT_H,
                        ),
                    )

                fc_pages = texture_atlas.pack_atlas_pages(
                    fc_entries,
                    _render_fc_pair,
                    out_dir,
                    vfs_dir,
                    prefix="fc",
                    skip_render_if_cached=True,
                    slot_w=texture_atlas.SHOP_SLOT_W,
                    slot_h=texture_atlas.SHOP_SLOT_H,
                    pad_px=texture_atlas.SHOP_INNER_PAD,
                    use_bc7=True,
                    bc7_fast_mode=True,
                    emissive_pair=True,
                )
                if fc_pages:
                    fc_mat_name = fc_pages[0]["mat_name"]
                    fc_vfs_tex = fc_pages[0]["vfs_path"]
                    fc_em_vfs = fc_pages[0].get("emissive_vfs_path")
                    for fc_pg in fc_pages:
                        uv_map.update(fc_pg["uv_map"])

            if mat_name and vfs_tex:
                street_blob = placement.encode_streets_and_furniture_mesh(
                    posts,
                    furn_plan,
                    mat_name,
                    uv_map,
                    (x0, y0, 0.0),
                    fuel_mat=fp_mat_name,
                    fc_mat=fc_mat_name,
                    park_plan=park_plan,
                    lm_plan=lm_plan,
                    ground=ground,
                    rl_plan=rl_plan,
                    te_plan=te_plan,
                    bt_plan=bt_plan,
                )
                if street_blob is not None:
                    street_face = {mat_name: {"texture": vfs_tex, "emissive": False}}
                    if fp_mat_name and fp_vfs_tex:
                        fp_entry = {
                            "texture": fp_vfs_tex,
                            "emissive": True,
                            "nits": 48,
                            "glowColor": "1 0.88 0.66",
                        }
                        if fp_em_vfs:
                            fp_entry["emissiveMap"] = fp_em_vfs
                        street_face[fp_mat_name] = fp_entry
                    if fc_mat_name and fc_vfs_tex:
                        fc_entry = {
                            "texture": fc_vfs_tex,
                            "emissive": True,
                            "nits": 32,
                            "glowColor": "1 0.96 0.90",
                        }
                        if fc_em_vfs:
                            fc_entry["emissiveMap"] = fc_em_vfs
                        street_face[fc_mat_name] = fc_entry

    yard_rows: list[list] = []
    if items and near_roads:
        yard_rows = placement.place_residential_yards(
            frame,
            box,
            items,
            near_roads,
            walks,
            drives or [],
            garage_drives,
            rings or [],
            ground,
            md=md,
            rings_arr=rings_arr,
            level=level,
            fast_pass=fast_pass,
        )

    return street_face, street_blob, yard_rows, church_bells


def build_landscape(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    ground,
    existing_props: list[list] | None = None,
    de_detail=None,
) -> list[list]:
    """Build German cultural & village landscape props (hop gardens, stream banks/bridges, DE:201 crossings)."""
    import de_enhancer

    if md is None:
        return []
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    if fast_pass:
        return []
    rows: list[list] = []
    if level != "low":
        rows.extend(landscape_de.plan_hop_gardens(md, frame, box, ground))
        rows.extend(landscape_de.plan_stream_banks(md, frame, box, ground))
    rows.extend(landscape_de.plan_de_stvo201(md, frame, box, ground, existing_props=existing_props))
    return rows


def build_speed_cameras(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    rings: list[np.ndarray] | None,
    ground,
    de_detail=None,
) -> tuple[list[list], list[list]]:
    """Build German OSM speed-camera pillars (`de_radar`) and client enforcement gates (`deSpeedCameras`)."""
    import de_enhancer

    if not near_roads:
        return [], []
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    rings_arr = [rr for r in (rings or ()) if (rr := placement._finite_2d(r, min_pts=3)) is not None]
    return speed_cameras.plan_de_speed_cameras(
        md,
        frame,
        box,
        near_roads,
        rings_arr,
        ground,
        tx=tx,
        ty=ty,
        level=level,
        fast_pass=fast_pass,
    )


def build_roadworks(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    rings: list[np.ndarray] | None,
    ground,
    de_detail=None,
) -> tuple[list[list], list[list]]:
    """Build German roadwork barriers/signs (`de_barrier`, `de_sign_*`) and `deRoadworks` corridors."""
    import de_enhancer

    if not near_roads:
        return [], []
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    rings_arr = [rr for r in (rings or ()) if (rr := placement._finite_2d(r, min_pts=3)) is not None]
    return roadworks.plan_de_roadworks(
        md,
        frame,
        box,
        near_roads,
        rings_arr,
        ground,
        tx=tx,
        ty=ty,
        level=level,
        fast_pass=fast_pass,
    )


def build_rest_areas(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    rings: list[np.ndarray] | None,
    ground,
    de_detail=None,
) -> list[list]:
    """Build German Autobahn rest-area & parking-area props (`Raststätten & Parkplätze`)."""
    import de_enhancer

    if md is None or not near_roads:
        return []
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    rings_arr = [rr for r in (rings or ()) if (rr := placement._finite_2d(r, min_pts=3)) is not None]
    return rest_areas.plan_de_rest_areas(
        md,
        frame,
        box,
        near_roads,
        rings_arr,
        ground,
        tx=tx,
        ty=ty,
        level=level,
        fast_pass=fast_pass,
    )


def build_road_identity(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground,
    de_detail=None,
) -> dict[str, list[dict]]:
    """Build German Autobahn exit signs, stream/river bridge nameplates, and road markings."""
    import de_enhancer

    if not near_roads:
        return {"exit_signs": [], "bridge_nameplates": [], "markings": []}
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    return {
        "exit_signs": sto_signs.plan_autobahn_exit_signs(
            md, frame, box, near_roads, ground=ground, level=level, fast_pass=fast_pass
        ),
        "bridge_nameplates": sto_signs.plan_bridge_nameplates(
            md, frame, box, near_roads, ground=ground, level=level, fast_pass=fast_pass
        ),
        "markings": sto_signs.plan_road_markings(
            md, frame, box, near_roads, ground=ground, level=level, fast_pass=fast_pass
        ),
    }


def build_calming_and_turning(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    cells=None,
    de_detail=None,
) -> dict[str, list[dict]]:
    """Build German town-entry traffic calming islands and cul-de-sac turning circles."""
    import de_enhancer

    if not near_roads:
        return {"calming_islands": [], "turning_circles": []}
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    return {
        "calming_islands": sto_signs.plan_calming_islands(
            md, frame, box, near_roads, ground=ground, cells=cells, level=level, fast_pass=fast_pass
        ),
        "turning_circles": sto_signs.plan_turning_circles(
            md, frame, box, near_roads, ground=ground, cells=cells, level=level, fast_pass=fast_pass
        ),
    }


def build_bridges_and_tunnels(
    md,
    frame,
    tx,
    ty,
    box: tuple[float, float, float, float],
    near_roads: list,
    ground=None,
    de_detail=None,
) -> dict[str, list]:
    """Build German bridge railings/abutments/piers and tunnel portals/DE:327/lights descriptors."""
    import de_enhancer

    if not near_roads and md is None:
        return {"railings": [], "abutments": [], "piers": [], "portals": [], "tunnel_lights": []}
    level, fast_pass = de_enhancer.normalize_detail(de_detail)
    plan = bridges_tunnels_de.plan_bridges_and_tunnels(
        md, frame, box, near_roads, ground=ground, level=level, fast_pass=fast_pass
    )
    return bridges_tunnels_de.bridge_descriptors(plan)
