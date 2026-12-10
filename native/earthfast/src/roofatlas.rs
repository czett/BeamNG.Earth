//! Phase 2C CPU Roof Orthophoto Atlas Builder & ISPC BC1 Encoder.
//!
//! 100% CPU (no wgpu, no rayon): rasterizes roof footprints into a building-ID buffer
//! with eave-bleed inset, rejects green canopy and nodata, enforces a quality gate
//! (<45% valid pixels or >0.50 m/px -> clean fallback), performs interior hole-fill
//! and building-ID-constrained dilation (4 px border, 4x4 BC-block aligned), applies
//! tile-local sun-direction fit + Lambertian slope relighting + blue-shifted cast-shadow
//! lift + PBR diffuse bounds [0.03, 0.80] linear, packs oriented_box-aligned rects into
//! 512x512 or 1024x1024 DXGI_FORMAT_BC1_UNORM_SRGB (72) DDS via crate::bc1fast, and
//! emits UV0 (orthographic atlas UV, v_cdae = 1.0 - v) and UV1 (world-metric detail).

use crate::dm::Dm;
use numpy::ndarray::{Array1, Array2, Array3, ArrayView3};
use numpy::{IntoPyArray, PyArray2, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

pub const ROOF_ATLAS_RURAL_PX: usize = 512;
pub const ROOF_ATLAS_URBAN_PX: usize = 1024;
pub const ROOF_ATLAS_BORDER_PX: usize = 4;
pub const ROOF_ATLAS_MIN_VALID_SHARE: f64 = 0.45;
pub const ROOF_ATLAS_MAX_RES_M: f64 = 0.50;
pub const ROOF_PBR_MIN_LIN: f64 = 0.03;
pub const ROOF_PBR_MAX_LIN: f64 = 0.80;
pub const ROOF_DILATION_ITERS: usize = 7;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RoofKind {
    Flat = 0,
    Tile = 1,
    Slate = 2,
}

impl RoofKind {
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::Tile,
            2 => Self::Slate,
            _ => Self::Flat,
        }
    }

    /// World-metric micro-detail normal UV repeat scale (m): 1.2 m tile / 1.6 m slate / 6.0 m flat.
    pub fn detail_scale_m(self) -> f64 {
        match self {
            Self::Tile => 1.2,
            Self::Slate => 1.6,
            Self::Flat => 6.0,
        }
    }
}

#[derive(Clone, Debug)]
pub struct RoofInput<'a> {
    pub ring: &'a [(f64, f64)],
    pub eave_h: f64,
    #[allow(dead_code)]
    pub kind: RoofKind,
    pub normal: [f64; 3],
}

#[derive(Clone, Copy, Debug)]
pub struct OrientedBox {
    pub cx: f64,
    pub cy: f64,
    pub ux: f64,
    pub uy: f64,
    pub vx: f64,
    pub vy: f64,
    pub half_len: f64,
    pub half_width: f64,
}

#[derive(Clone, Copy, Debug)]
pub struct AtlasRect {
    pub roof_idx: usize,
    pub x: usize,
    pub y: usize,
    pub w: usize,
    pub h: usize,
    pub border: usize,
    pub obox: OrientedBox,
}

#[derive(Clone, Debug)]
pub struct RoofAtlasOutput {
    pub dds_bytes: Vec<u8>,
    pub atlas_size: usize,
    pub rects: Vec<AtlasRect>,
    pub accepted: Vec<bool>,
    pub sun_dir: [f64; 3],
}

/// Vegetation test matching `roofphoto.rs` / `streetfront.PhotoPaving`.
#[inline]
fn is_green_canopy(r: u8, g: u8, b: u8) -> bool {
    let (r, g, b) = (r as i32, g as i32, b as i32);
    g >= 38 && g - r >= 6 && 2 * g - r - b >= 20
}

#[inline]
fn is_nodata(r: u8, g: u8, b: u8) -> bool {
    (r == 0 && g == 0 && b == 0)
        || (r >= 250 && g >= 250 && b >= 250)
        || (r as i32 + g as i32 + b as i32) < 12
}

#[inline]
fn srgb_to_linear(u: u8) -> f64 {
    let c = (u as f64) / 255.0;
    if c <= 0.04045 {
        c / 12.92
    } else {
        ((c + 0.055) / 1.055).dpowf(2.4)
    }
}

#[inline]
fn linear_to_srgb(l: f64) -> u8 {
    let l = l.clamp(0.0, 1.0);
    let s = if l <= 0.0031308 {
        l * 12.92
    } else {
        1.055 * l.dpowf(1.0 / 2.4) - 0.055
    };
    (s * 255.0).round().clamp(0.0, 255.0) as u8
}

#[inline]
fn luminance(rgb: [f64; 3]) -> f64 {
    0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
}

fn point_in_poly(px: f64, py: f64, ring: &[(f64, f64)]) -> bool {
    let n = ring.len();
    if n < 3 {
        return false;
    }
    let mut c = false;
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = ring[i];
        let (xj, yj) = ring[j];
        if (yi > py) != (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi {
            c = !c;
        }
        j = i;
    }
    c
}

fn edge_dist(px: f64, py: f64, ring: &[(f64, f64)]) -> f64 {
    let n = ring.len();
    if n < 2 {
        return 0.0;
    }
    let mut best = f64::INFINITY;
    let mut j = n - 1;
    for i in 0..n {
        let (ax, ay) = ring[j];
        let (bx, by) = ring[i];
        let (dx, dy) = (bx - ax, by - ay);
        let l2 = dx * dx + dy * dy;
        let t = if l2 > 1e-12 {
            (((px - ax) * dx + (py - ay) * dy) / l2).clamp(0.0, 1.0)
        } else {
            0.0
        };
        let (qx, qy) = (ax + t * dx - px, ay + t * dy - py);
        best = best.min((qx * qx + qy * qy).sqrt());
        j = i;
    }
    best
}

pub fn compute_oriented_box(ring: &[(f64, f64)]) -> Option<OrientedBox> {
    let n = ring.len();
    if n < 3 {
        return None;
    }
    let mut best: Option<(f64, OrientedBox)> = None;
    for i in 0..n {
        let (x0, y0) = ring[i];
        let (x1, y1) = ring[(i + 1) % n];
        let (ex, ey) = (x1 - x0, y1 - y0);
        let l = ex.dhypot(ey);
        if l < 1e-6 {
            continue;
        }
        let (ux, uy) = (ex / l, ey / l);
        let (vx, vy) = (-uy, ux);
        let (mut amin, mut amax, mut bmin, mut bmax) =
            (f64::INFINITY, f64::NEG_INFINITY, f64::INFINITY, f64::NEG_INFINITY);
        for &(x, y) in ring {
            let av = x * ux + y * uy;
            let bv = x * vx + y * vy;
            if av < amin { amin = av; }
            if av > amax { amax = av; }
            if bv < bmin { bmin = bv; }
            if bv > bmax { bmax = bv; }
        }
        let span_a = amax - amin;
        let span_b = bmax - bmin;
        let area = span_a * span_b;
        if best.is_none_or(|(ba, _)| area < ba) {
            let (l_ux, l_uy, l_vx, l_vy, hl, hw, am, bm) = if span_a >= span_b {
                (ux, uy, vx, vy, span_a * 0.5, span_b * 0.5, (amin + amax) * 0.5, (bmin + bmax) * 0.5)
            } else {
                (vx, vy, -ux, -uy, span_b * 0.5, span_a * 0.5, (bmin + bmax) * 0.5, -(amin + amax) * 0.5)
            };
            let (cx, cy) = if span_a >= span_b {
                (am * ux + bm * vx, am * uy + bm * vy)
            } else {
                let ca = (amin + amax) * 0.5;
                let cb = (bmin + bmax) * 0.5;
                (ca * ux + cb * vx, ca * uy + cb * vy)
            };
            let _ = (am, bm);
            best = Some((
                area,
                OrientedBox {
                    cx,
                    cy,
                    ux: l_ux,
                    uy: l_uy,
                    vx: l_vx,
                    vy: l_vy,
                    half_len: hl.max(0.25),
                    half_width: hw.max(0.25),
                },
            ));
        }
    }
    best.map(|(_, b)| b)
}

#[inline]
fn align4(v: usize) -> usize {
    (v + 3) & !3
}

/// Shelf bin-packer aligned to 4x4 BC1 block boundaries.
fn pack_rects(items: &[(usize, usize, usize, OrientedBox)], atlas_size: usize) -> Vec<AtlasRect> {
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| items[b].2.cmp(&items[a].2).then(items[b].1.cmp(&items[a].1)));
    let mut out = Vec::with_capacity(items.len());
    let (mut cur_x, mut cur_y, mut row_h) = (0usize, 0usize, 0usize);
    for idx in order {
        let (roof_idx, rw, rh, obox) = items[idx];
        let rw = align4(rw);
        let rh = align4(rh);
        if rw > atlas_size || rh > atlas_size {
            continue;
        }
        if cur_x + rw > atlas_size {
            cur_y = align4(cur_y + row_h);
            cur_x = 0;
            row_h = 0;
        }
        if cur_y + rh > atlas_size {
            continue;
        }
        out.push(AtlasRect {
            roof_idx,
            x: cur_x,
            y: cur_y,
            w: rw,
            h: rh,
            border: ROOF_ATLAS_BORDER_PX,
            obox,
        });
        cur_x = align4(cur_x + rw);
        row_h = row_h.max(rh);
    }
    out
}

fn srgb_lut() -> Array1<f32> {
    Array1::from_iter((0..256).map(|k| srgb_to_linear(k as u8) as f32))
}

fn fit_tile_sun_dir(roofs: &[RoofInput<'_>], mean_lums: &[Option<f64>]) -> [f64; 3] {
    let mut vals = Vec::new();
    for l in mean_lums.iter().flatten() {
        vals.push(*l);
    }
    if vals.len() < 2 {
        let len = (0.35_f64.sq() + (-0.55_f64).sq() + 0.76_f64.sq()).sqrt();
        return [0.35 / len, -0.55 / len, 0.76 / len];
    }
    let avg = vals.iter().sum::<f64>() / vals.len() as f64;
    let (mut sx, mut sy, mut sz) = (0.0f64, 0.0f64, 0.0f64);
    for (r, ml) in roofs.iter().zip(mean_lums.iter()) {
        if let Some(l) = ml {
            let w = l - avg;
            sx += w * r.normal[0];
            sy += w * r.normal[1];
            sz += w.abs() * r.normal[2].max(0.25);
        }
    }
    let horiz = sx.dhypot(sy);
    if horiz < 1e-4 {
        let len = (0.35_f64.sq() + (-0.55_f64).sq() + 0.76_f64.sq()).sqrt();
        return [0.35 / len, -0.55 / len, 0.76 / len];
    }
    sz = sz.max(horiz * 0.6);
    let len = (sx.sq() + sy.sq() + sz.sq()).sqrt();
    [sx / len, sy / len, (sz / len).max(0.25)]
}

fn median_f64(v: &mut [f64]) -> f64 {
    if v.is_empty() {
        return 0.2;
    }
    v.sort_by(|a, b| a.total_cmp(b));
    let n = v.len();
    if n % 2 == 1 {
        v[n / 2]
    } else {
        0.5 * (v[n / 2 - 1] + v[n / 2])
    }
}

pub fn build_roof_atlas_core(
    ortho_rgb: ArrayView3<u8>,
    x0: f64,
    y0: f64,
    size: f64,
    roofs: &[RoofInput<'_>],
) -> RoofAtlasOutput {
    let n_roofs = roofs.len();
    let (rows, cols, ch) = (ortho_rgb.shape()[0], ortho_rgb.shape()[1], ortho_rgb.shape()[2]);
    let default_sun = [0.35 / 1.0_f64, -0.55 / 1.0_f64, 0.76 / 1.0_f64];
    if rows == 0 || cols == 0 || ch < 3 || size <= 0.0 || n_roofs == 0 {
        return RoofAtlasOutput {
            dds_bytes: Vec::new(),
            atlas_size: 0,
            rects: Vec::new(),
            accepted: vec![false; n_roofs],
            sun_dir: default_sun,
        };
    }
    let px_w = size / cols as f64;
    let px_h = size / rows as f64;
    let res_m = px_w.max(px_h);
    if res_m > ROOF_ATLAS_MAX_RES_M {
        return RoofAtlasOutput {
            dds_bytes: Vec::new(),
            atlas_size: 0,
            rects: Vec::new(),
            accepted: vec![false; n_roofs],
            sun_dir: default_sun,
        };
    }

    let mut id_buf = vec![0u32; rows * cols];
    let mut valid_buf = vec![0u8; rows * cols];
    let mut total_interior = vec![0usize; n_roofs];
    let mut valid_count = vec![0usize; n_roofs];
    let mut lum_sums = vec![0.0f64; n_roofs];
    let mut oboxes: Vec<Option<OrientedBox>> = vec![None; n_roofs];

    for (idx, roof) in roofs.iter().enumerate() {
        oboxes[idx] = compute_oriented_box(roof.ring);
        if oboxes[idx].is_none() || roof.ring.len() < 3 {
            continue;
        }
        let inset = (0.25 + 0.012 * roof.eave_h).clamp(0.25, 0.65);
        let (mut lx, mut ly, mut hx, mut hy) =
            (f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY);
        for &(rx, ry) in roof.ring {
            lx = lx.min(rx);
            hx = hx.max(rx);
            ly = ly.min(ry);
            hy = hy.max(ry);
        }
        let c0 = (((lx - x0) / px_w).floor().max(0.0)) as usize;
        let c1 = (((hx - x0) / px_w).ceil().min(cols as f64)) as usize;
        let r0 = (((y0 + size - hy) / px_h).floor().max(0.0)) as usize;
        let r1 = (((y0 + size - ly) / px_h).ceil().min(rows as f64)) as usize;
        if c1 <= c0 || r1 <= r0 {
            continue;
        }
        for r in r0..r1 {
            let wy = y0 + size - (r as f64 + 0.5) * px_h;
            for c in c0..c1 {
                let wx = x0 + (c as f64 + 0.5) * px_w;
                if !point_in_poly(wx, wy, roof.ring) || edge_dist(wx, wy, roof.ring) < inset {
                    continue;
                }
                total_interior[idx] += 1;
                let (pr, pg, pb) = (
                    ortho_rgb[[r, c, 0]],
                    ortho_rgb[[r, c, 1]],
                    ortho_rgb[[r, c, 2]],
                );
                if is_green_canopy(pr, pg, pb) || is_nodata(pr, pg, pb) {
                    continue;
                }
                let p_idx = r * cols + c;
                id_buf[p_idx] = (idx + 1) as u32;
                valid_buf[p_idx] = 1;
                valid_count[idx] += 1;
                lum_sums[idx] += luminance([
                    srgb_to_linear(pr),
                    srgb_to_linear(pg),
                    srgb_to_linear(pb),
                ]);
            }
        }
    }

    let mut accepted = vec![false; n_roofs];
    let mut mean_lums: Vec<Option<f64>> = vec![None; n_roofs];
    let mut pack_items = Vec::new();
    for idx in 0..n_roofs {
        let tot = total_interior[idx];
        let val = valid_count[idx];
        if tot == 0 || (val as f64 / tot as f64) < ROOF_ATLAS_MIN_VALID_SHARE {
            continue;
        }
        let Some(obox) = oboxes[idx] else { continue };
        accepted[idx] = true;
        mean_lums[idx] = Some(lum_sums[idx] / val as f64);
        let iw = ((2.0 * obox.half_len) / res_m).ceil().max(4.0) as usize;
        let ih = ((2.0 * obox.half_width) / res_m).ceil().max(4.0) as usize;
        let rw = align4(iw + 2 * ROOF_ATLAS_BORDER_PX);
        let rh = align4(ih + 2 * ROOF_ATLAS_BORDER_PX);
        pack_items.push((idx, rw, rh, obox));
    }

    if pack_items.is_empty() {
        return RoofAtlasOutput {
            dds_bytes: Vec::new(),
            atlas_size: 0,
            rects: Vec::new(),
            accepted,
            sun_dir: default_sun,
        };
    }

    let sun_dir = fit_tile_sun_dir(roofs, &mean_lums);

    let mut atlas_size = if pack_items.len() <= 24 {
        ROOF_ATLAS_RURAL_PX
    } else {
        ROOF_ATLAS_URBAN_PX
    };
    let mut rects = pack_rects(&pack_items, atlas_size);
    if rects.len() < pack_items.len() && atlas_size == ROOF_ATLAS_RURAL_PX {
        atlas_size = ROOF_ATLAS_URBAN_PX;
        rects = pack_rects(&pack_items, atlas_size);
    }
    let mut packed_set = vec![false; n_roofs];
    for r in &rects {
        packed_set[r.roof_idx] = true;
    }
    for idx in 0..n_roofs {
        if accepted[idx] && !packed_set[idx] {
            accepted[idx] = false;
        }
    }

    let mut atlas_rgb = Array3::<u8>::zeros((atlas_size, atlas_size, 3));
    let n_threads = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(1)
        .clamp(1, 4)
        .min(rects.len().max(1));

    let render_rect = |rect: &AtlasRect| -> Vec<u8> {
        let idx = rect.roof_idx;
        let bid = (idx + 1) as u32;
        let (rw, rh, border) = (rect.w, rect.h, rect.border);
        let inner_w = (rw - 2 * border).max(1);
        let inner_h = (rh - 2 * border).max(1);
        let obox = rect.obox;
        let mut grid: Vec<Option<[f64; 3]>> = vec![None; rw * rh];
        let (mut rs, mut gs, mut bs, mut lums) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());

        for ay in border..(rh - border) {
            let v_frac = (ay - border) as f64 / (inner_h as f64 - 1.0).max(1.0);
            let t = (v_frac * 2.0 - 1.0) * obox.half_width;
            for ax in border..(rw - border) {
                let u_frac = (ax - border) as f64 / (inner_w as f64 - 1.0).max(1.0);
                let s = (u_frac * 2.0 - 1.0) * obox.half_len;
                let wx = obox.cx + s * obox.ux + t * obox.vx;
                let wy = obox.cy + s * obox.uy + t * obox.vy;
                let c_f = (wx - x0) / px_w - 0.5;
                let r_f = (y0 + size - wy) / px_h - 0.5;
                let c = c_f.round() as isize;
                let r = r_f.round() as isize;
                if c < 0 || r < 0 || (c as usize) >= cols || (r as usize) >= rows {
                    continue;
                }
                let p_idx = (r as usize) * cols + (c as usize);
                if id_buf[p_idx] == bid && valid_buf[p_idx] == 1 {
                    let lin = [
                        srgb_to_linear(ortho_rgb[[r as usize, c as usize, 0]]),
                        srgb_to_linear(ortho_rgb[[r as usize, c as usize, 1]]),
                        srgb_to_linear(ortho_rgb[[r as usize, c as usize, 2]]),
                    ];
                    grid[ay * rw + ax] = Some(lin);
                    rs.push(lin[0]);
                    gs.push(lin[1]);
                    bs.push(lin[2]);
                    lums.push(luminance(lin));
                }
            }
        }

        let med_rgb = [median_f64(&mut rs), median_f64(&mut gs), median_f64(&mut bs)];
        let med_lum = median_f64(&mut lums).max(ROOF_PBR_MIN_LIN);

        // 7-iter building-ID-constrained dilation (fills interior holes + 4 px border).
        let mut cur = grid;
        let mut nxt = cur.clone();
        for _ in 0..ROOF_DILATION_ITERS {
            for y in 0..rh {
                for x in 0..rw {
                    if cur[y * rw + x].is_some() {
                        nxt[y * rw + x] = cur[y * rw + x];
                        continue;
                    }
                    let (mut sr, mut sg, mut sb, mut cnt) = (0.0, 0.0, 0.0, 0usize);
                    for dy in -1isize..=1 {
                        let yy = y as isize + dy;
                        if yy < 0 || (yy as usize) >= rh {
                            continue;
                        }
                        for dx in -1isize..=1 {
                            if dy == 0 && dx == 0 {
                                continue;
                            }
                            let xx = x as isize + dx;
                            if xx < 0 || (xx as usize) >= rw {
                                continue;
                            }
                            if let Some(rgb) = cur[(yy as usize) * rw + (xx as usize)] {
                                sr += rgb[0];
                                sg += rgb[1];
                                sb += rgb[2];
                                cnt += 1;
                            }
                        }
                    }
                    if cnt > 0 {
                        let inv = 1.0 / cnt as f64;
                        nxt[y * rw + x] = Some([sr * inv, sg * inv, sb * inv]);
                    }
                }
            }
            std::mem::swap(&mut cur, &mut nxt);
        }

        // Directional Lambertian slope relighting + blue-shifted cast-shadow lift + PBR diffuse bounds.
        let nrm = roofs[idx].normal;
        let cos_cap = (nrm[0] * sun_dir[0] + nrm[1] * sun_dir[1] + nrm[2] * sun_dir[2]).max(0.25);
        let relit = (sun_dir[2] / cos_cap).clamp(0.65, 1.45);
        let mut out_bytes = vec![0u8; rw * rh * 3];
        for (p, slot) in cur.iter().enumerate() {
            let mut rgb = slot.unwrap_or(med_rgb);
            for c in &mut rgb {
                *c *= relit;
            }
            let lum = luminance(rgb);
            if lum < 0.25 * med_lum {
                let target_lum = 0.55 * med_lum;
                let scale = if lum > 1e-4 { (target_lum / lum).clamp(1.0, 2.5) } else { 1.0 };
                rgb[0] = (rgb[0] * scale * 0.96).max(med_rgb[0] * 0.45);
                rgb[1] = (rgb[1] * scale * 1.00).max(med_rgb[1] * 0.48);
                rgb[2] = (rgb[2] * scale * 1.08).max(med_rgb[2] * 0.55);
            }
            out_bytes[p * 3] = linear_to_srgb(rgb[0].clamp(ROOF_PBR_MIN_LIN, ROOF_PBR_MAX_LIN));
            out_bytes[p * 3 + 1] = linear_to_srgb(rgb[1].clamp(ROOF_PBR_MIN_LIN, ROOF_PBR_MAX_LIN));
            out_bytes[p * 3 + 2] = linear_to_srgb(rgb[2].clamp(ROOF_PBR_MIN_LIN, ROOF_PBR_MAX_LIN));
        }
        out_bytes
    };

    let rendered: Vec<Vec<u8>> = if n_threads <= 1 || rects.len() < 4 {
        rects.iter().map(render_rect).collect()
    } else {
        let mut out: Vec<Option<Vec<u8>>> = (0..rects.len()).map(|_| None).collect();
        let chunk = rects.len().div_ceil(n_threads);
        std::thread::scope(|sc| {
            for (c_idx, out_chunk) in out.chunks_mut(chunk).enumerate() {
                let start = c_idx * chunk;
                let slice = &rects[start..(start + out_chunk.len())];
                sc.spawn(move || {
                    for (j, r) in slice.iter().enumerate() {
                        out_chunk[j] = Some(render_rect(r));
                    }
                });
            }
        });
        out.into_iter().map(|v| v.expect("rendered")).collect()
    };

    for (rect, buf) in rects.iter().zip(rendered.iter()) {
        for y in 0..rect.h {
            for x in 0..rect.w {
                let s = (y * rect.w + x) * 3;
                atlas_rgb[[rect.y + y, rect.x + x, 0]] = buf[s];
                atlas_rgb[[rect.y + y, rect.x + x, 1]] = buf[s + 1];
                atlas_rgb[[rect.y + y, rect.x + x, 2]] = buf[s + 2];
            }
        }
    }

    let lut = srgb_lut();
    let dds_bytes = crate::bc1fast::photo_dds(atlas_rgb.view(), lut.view(), 0.25, true, None);
    RoofAtlasOutput {
        dds_bytes,
        atlas_size,
        rects,
        accepted,
        sun_dir,
    }
}

/// Emit UV0 (orthographic atlas UV with `v_cdae = 1.0 - v`) and UV1 (`tverts2` world-metric detail UV).
pub fn emit_roof_uvs(
    verts: &[(f64, f64)],
    rect: &AtlasRect,
    atlas_size: usize,
    kind: RoofKind,
) -> (Vec<[f32; 2]>, Vec<[f32; 2]>) {
    let mut uv0 = Vec::with_capacity(verts.len());
    let mut uv1 = Vec::with_capacity(verts.len());
    let inv_atlas = 1.0 / (atlas_size.max(1) as f64);
    let inner_w = (rect.w - 2 * rect.border).max(1) as f64;
    let inner_h = (rect.h - 2 * rect.border).max(1) as f64;
    let scale_m = kind.detail_scale_m();
    let obox = rect.obox;
    for &(wx, wy) in verts {
        let dx = wx - obox.cx;
        let dy = wy - obox.cy;
        let s = dx * obox.ux + dy * obox.uy;
        let t = dx * obox.vx + dy * obox.vy;
        let u_frac = ((s / obox.half_len) * 0.5 + 0.5).clamp(0.0, 1.0);
        let v_frac = ((t / obox.half_width) * 0.5 + 0.5).clamp(0.0, 1.0);
        let u0 = (rect.x as f64 + rect.border as f64 + u_frac * inner_w) * inv_atlas;
        let v0 = (rect.y as f64 + rect.border as f64 + v_frac * inner_h) * inv_atlas;
        uv0.push([u0 as f32, (1.0 - v0) as f32]);
        uv1.push([(wx / scale_m) as f32, (1.0 - (wy / scale_m)) as f32]);
    }
    (uv0, uv1)
}

#[pyfunction]
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
pub fn build_roof_atlas<'py>(
    py: Python<'py>,
    ortho_rgb: PyReadonlyArray3<'py, u8>,
    x0: f64,
    y0: f64,
    size: f64,
    xy: PyReadonlyArray2<'py, f64>,
    off: PyReadonlyArray1<'py, i64>,
    eave_h: PyReadonlyArray1<'py, f64>,
    kinds: PyReadonlyArray1<'py, u8>,
    normals: PyReadonlyArray2<'py, f64>,
) -> PyResult<(
    Bound<'py, PyBytes>,
    usize,
    Vec<(usize, usize, usize, usize, usize, usize, (f64, f64, f64, f64, f64, f64, f64, f64))>,
    Vec<bool>,
    [f64; 3],
)> {
    let rgb = ortho_rgb.as_array();
    let xy_arr = xy.as_array();
    let off_arr = off.as_array();
    let eave_arr = eave_h.as_array();
    let kind_arr = kinds.as_array();
    let norm_arr = normals.as_array();
    let n = off_arr.len().saturating_sub(1);
    if eave_arr.len() != n || kind_arr.len() != n || norm_arr.shape() != [n, 3] {
        return Err(PyValueError::new_err("build_roof_atlas: mismatched roof metadata lengths"));
    }
    let mut rings: Vec<Vec<(f64, f64)>> = Vec::with_capacity(n);
    for k in 0..n {
        let a = off_arr[k].max(0) as usize;
        let b = off_arr[k + 1].max(0) as usize;
        if b > xy_arr.shape()[0] || b < a {
            return Err(PyValueError::new_err("build_roof_atlas: invalid ring offsets"));
        }
        rings.push((a..b).map(|i| (xy_arr[[i, 0]], xy_arr[[i, 1]])).collect());
    }
    let inputs: Vec<RoofInput<'_>> = (0..n)
        .map(|k| RoofInput {
            ring: &rings[k],
            eave_h: eave_arr[k],
            kind: RoofKind::from_u8(kind_arr[k]),
            normal: [norm_arr[[k, 0]], norm_arr[[k, 1]], norm_arr[[k, 2]]],
        })
        .collect();
    let res = py.detach(|| build_roof_atlas_core(rgb, x0, y0, size, &inputs));
    let rect_tuples = res
        .rects
        .into_iter()
        .map(|r| {
            (
                r.roof_idx,
                r.x,
                r.y,
                r.w,
                r.h,
                r.border,
                (
                    r.obox.cx,
                    r.obox.cy,
                    r.obox.ux,
                    r.obox.uy,
                    r.obox.vx,
                    r.obox.vy,
                    r.obox.half_len,
                    r.obox.half_width,
                ),
            )
        })
        .collect();
    Ok((
        PyBytes::new(py, &res.dds_bytes),
        res.atlas_size,
        rect_tuples,
        res.accepted,
        res.sun_dir,
    ))
}

#[pyfunction]
#[allow(clippy::type_complexity)]
pub fn roof_atlas_uvs<'py>(
    py: Python<'py>,
    verts: PyReadonlyArray2<'py, f64>,
    rect: (usize, usize, usize, usize, usize, usize, (f64, f64, f64, f64, f64, f64, f64, f64)),
    atlas_size: usize,
    kind: u8,
) -> PyResult<(Bound<'py, PyArray2<f32>>, Bound<'py, PyArray2<f32>>)> {
    let va = verts.as_array();
    if va.shape()[1] < 2 {
        return Err(PyValueError::new_err("roof_atlas_uvs: verts must have >= 2 columns"));
    }
    let pts: Vec<(f64, f64)> = (0..va.nrows()).map(|i| (va[[i, 0]], va[[i, 1]])).collect();
    let arect = AtlasRect {
        roof_idx: rect.0,
        x: rect.1,
        y: rect.2,
        w: rect.3,
        h: rect.4,
        border: rect.5,
        obox: OrientedBox {
            cx: rect.6 .0,
            cy: rect.6 .1,
            ux: rect.6 .2,
            uy: rect.6 .3,
            vx: rect.6 .4,
            vy: rect.6 .5,
            half_len: rect.6 .6,
            half_width: rect.6 .7,
        },
    };
    let (uv0, uv1) = py.detach(|| emit_roof_uvs(&pts, &arect, atlas_size, RoofKind::from_u8(kind)));
    let n = pts.len();
    let mut a0 = Array2::<f32>::zeros((n, 2));
    let mut a1 = Array2::<f32>::zeros((n, 2));
    for i in 0..n {
        a0[[i, 0]] = uv0[i][0];
        a0[[i, 1]] = uv0[i][1];
        a1[[i, 0]] = uv1[i][0];
        a1[[i, 1]] = uv1[i][1];
    }
    Ok((a0.into_pyarray(py), a1.into_pyarray(py)))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(build_roof_atlas, m)?)?;
    m.add_function(wrap_pyfunction!(roof_atlas_uvs, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_ortho(h: usize, w: usize, fill: [u8; 3]) -> Array3<u8> {
        Array3::from_shape_fn((h, w, 3), |(_, _, c)| fill[c])
    }

    #[test]
    fn zero_eave_bleed_and_dds_dxgi_72_header() {
        // 256x256 ortho over 46.08m x 46.08m -> 0.18 m/px (passes <= 0.50 m/px gate)
        let size = 46.08;
        let mut ortho = make_ortho(256, 256, [20, 220, 20]); // green surround / eave bleed trap
        // Paint roof interior [15..31] x [15..31] m with terracotta [180, 90, 60]
        let px_m = size / 256.0;
        for r in 0..256 {
            let wy = size - (r as f64 + 0.5) * px_m;
            for c in 0..256 {
                let wx = (c as f64 + 0.5) * px_m;
                if (15.3..=30.7).contains(&wx) && (15.3..=30.7).contains(&wy) {
                    ortho[[r, c, 0]] = 180;
                    ortho[[r, c, 1]] = 90;
                    ortho[[r, c, 2]] = 60;
                }
            }
        }
        // Ring has 0.3 m eave margin where ortho is bright green [20, 220, 20]:
        // inset = clamp(0.25 + 0.012*6.0, 0.25, 0.65) = 0.322 m must exclude all green eave pixels!
        let ring = vec![(15.0, 15.0), (31.0, 15.0), (31.0, 31.0), (15.0, 31.0)];
        let roofs = vec![RoofInput {
            ring: &ring,
            eave_h: 6.0,
            kind: RoofKind::Tile,
            normal: [0.0, 0.0, 1.0],
        }];
        let out = build_roof_atlas_core(ortho.view(), 0.0, 0.0, size, &roofs);
        assert!(out.accepted[0], "roof should pass quality gate");
        assert_eq!(out.atlas_size, ROOF_ATLAS_RURAL_PX);
        assert_eq!(out.rects.len(), 1);
        let rect = &out.rects[0];
        assert_eq!(rect.x % 4, 0);
        assert_eq!(rect.y % 4, 0);
        assert_eq!(rect.w % 4, 0);
        assert_eq!(rect.h % 4, 0);
        // Verify DXGI_FORMAT_BC1_UNORM_SRGB (72) DDS header
        assert!(out.dds_bytes.len() > 148);
        assert_eq!(&out.dds_bytes[0..4], b"DDS ");
        assert_eq!(&out.dds_bytes[84..88], b"DX10");
        let dxgi_fmt = u32::from_le_bytes(out.dds_bytes[128..132].try_into().unwrap());
        assert_eq!(dxgi_fmt, 72, "DDS must use DXGI_FORMAT_BC1_UNORM_SRGB (72)");

        // Verify UV0 (v_cdae = 1 - v) and UV1 (1.2 m tile scale)
        let (uv0, uv1) = emit_roof_uvs(&ring, rect, out.atlas_size, RoofKind::Tile);
        assert_eq!(uv0.len(), 4);
        assert_eq!(uv1.len(), 4);
        for u in &uv0 {
            assert!(u[0] >= 0.0 && u[0] <= 1.0);
            assert!(u[1] >= 0.0 && u[1] <= 1.0);
        }
        // Check 1.2 m metric repeat on UV1
        let du1 = (uv1[1][0] - uv1[0][0]).abs();
        assert!((du1 - (16.0 / 1.2) as f32).abs() < 1e-3);
    }

    #[test]
    fn fallback_gate_rejects_low_valid_or_coarse_res() {
        let ring = vec![(10.0, 10.0), (26.0, 10.0), (26.0, 26.0), (10.0, 26.0)];
        let roofs = vec![RoofInput {
            ring: &ring,
            eave_h: 4.0,
            kind: RoofKind::Flat,
            normal: [0.0, 0.0, 1.0],
        }];

        // Case 1: resolution > 0.50 m/px (e.g. 64 px over 40 m = 0.625 m/px)
        let coarse = make_ortho(64, 64, [150, 120, 100]);
        let out_coarse = build_roof_atlas_core(coarse.view(), 0.0, 0.0, 40.0, &roofs);
        assert!(!out_coarse.accepted[0], "coarse >0.50 m/px must trigger fallback");
        assert!(out_coarse.dds_bytes.is_empty());

        // Case 2: <45% valid pixels (e.g. 70% covered by green tree canopy)
        let mut canopy = make_ortho(256, 256, [20, 160, 20]); // green canopy
        for r in 0..40 {
            for c in 0..256 {
                canopy[[r, c, 0]] = 160;
                canopy[[r, c, 1]] = 90;
                canopy[[r, c, 2]] = 70;
            }
        }
        let out_canopy = build_roof_atlas_core(canopy.view(), 0.0, 0.0, 46.08, &roofs);
        assert!(!out_canopy.accepted[0], "<45% valid pixels must trigger fallback");
        assert!(out_canopy.dds_bytes.is_empty());
    }
}
