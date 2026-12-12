//! Phase 2B: 3D Facade & BldMesh emitter (`emit_building_walls_3d`, LOD1 culling/AO, 256-entry sRGB<->linear LUT).
//!
//! Determinism: uses `crate::dm::Dm` and `crate::py_hypot` (no platform `f64::powf`/`hypot`/`sin`/`cos`, no `HashMap`).

use std::sync::OnceLock;

use numpy::PyReadonlyArray2;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use crate::bldmesh::{BldMesh, Mat};
use crate::dm::Dm;
use crate::{py_hash01_fints, py_hypot};

const UV_PLAIN: [[f64; 2]; 4] = [[0.002, 0.995], [0.012, 0.995], [0.012, 0.999], [0.002, 0.999]];
const UV_PLINTH_BAND: [[f64; 2]; 4] = [[0.02, 0.02], [0.48, 0.02], [0.48, 0.18], [0.02, 0.18]];
const UV_TRIM_BAND: [[f64; 2]; 4] = [[0.02, 0.22], [0.48, 0.22], [0.48, 0.34], [0.02, 0.34]];
const UV_FASCIA_BAND: [[f64; 2]; 4] = [[0.02, 0.38], [0.48, 0.38], [0.48, 0.50], [0.02, 0.50]];
const PLINTH_OUT_M: f64 = 0.035;
const PLINTH_BEVEL_H_M: f64 = 0.05;
const SOCKEL_H_M: f64 = 0.65;
const EAVE_AO_H_M: f64 = 0.35;
const EAVE_FRIEZE_OUT_M: f64 = 0.04;
const BELT_CORNICE_OUT_M: f64 = 0.04;
const BELT_CORNICE_H_M: f64 = 0.14;
const BELT_CORNICE_AO: f64 = 0.72;
const WIN_RECESS_M: f64 = 0.15; // 12-18 cm window bay recess
const DOOR_NICHE_M: f64 = 0.30; // 30 cm door niche
const SHOP_WIN_H_M: f64 = 2.60;
const SHOP_FASCIA_H_M: f64 = 0.45;
const CANOPY_PROJ_M: f64 = 0.85;
const CANOPY_THICK_M: f64 = 0.10;
const SILL_OUT_M: f64 = 0.04;
const SILL_THICK_M: f64 = 0.04;
const BALCONY_PROJ_M: f64 = 1.10;
const BALCONY_SLAB_H_M: f64 = 0.16;
const BALCONY_RAIL_H_M: f64 = 1.00;
const BALCONY_RAIL_T_M: f64 = 0.06;
const BALCONY_UNDERSIDE_AO: f64 = 0.68;

/// German architectural archetype for 3-zone facade detailing.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Archetype {
    RuhrBrick,
    Gruenderzeit,
    Postwar50s,
    Panel70s,
    #[default]
    ModernPlaster,
    BavarianTimber,
    CommercialHall,
}

impl Archetype {
    pub fn from_opt(s: Option<&str>) -> Self {
        match s {
            Some("ruhr_brick") => Self::RuhrBrick,
            Some("gruenderzeit") => Self::Gruenderzeit,
            Some("postwar_50s") => Self::Postwar50s,
            Some("panel_70s") => Self::Panel70s,
            Some("modern_plaster") => Self::ModernPlaster,
            Some("bavarian_timber") => Self::BavarianTimber,
            Some("commercial_hall") => Self::CommercialHall,
            _ => Self::ModernPlaster,
        }
    }

    /// Window bay recess depth in meters (`0.12..=0.18`).
    #[inline]
    pub fn recess_depth(self) -> f64 {
        match self {
            Self::Gruenderzeit => 0.18,
            Self::RuhrBrick => 0.16,
            Self::ModernPlaster => WIN_RECESS_M,
            Self::Postwar50s | Self::BavarianTimber => 0.14,
            Self::Panel70s | Self::CommercialHall => 0.12,
        }
    }

    #[inline]
    pub fn default_plinth_rgba(self) -> [u8; 4] {
        match self {
            Self::RuhrBrick => [78, 56, 52, 255],
            Self::Gruenderzeit => [128, 122, 114, 255],
            Self::Postwar50s => [112, 110, 106, 255],
            Self::Panel70s => [102, 104, 106, 255],
            Self::ModernPlaster => [118, 118, 116, 255],
            Self::BavarianTimber => [122, 114, 104, 255],
            Self::CommercialHall => [96, 98, 100, 255],
        }
    }
}

/// Ground-floor composition mode (Zone 1b).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum GfMode {
    Shopfront,
    #[default]
    RaisedResidential,
    Hall,
}

impl GfMode {
    pub fn from_opt(s: Option<&str>, shop: bool, is_wall_plain: bool, plain: bool) -> Self {
        match s {
            Some("shopfront") => Self::Shopfront,
            Some("raised_residential") => Self::RaisedResidential,
            Some("hall") => Self::Hall,
            _ => {
                if shop {
                    Self::Shopfront
                } else if is_wall_plain || plain {
                    Self::Hall
                } else {
                    Self::RaisedResidential
                }
            }
        }
    }
}

/// Horizontal belt cornice style between Zone 1b and Zone 2.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum CorniceStyle {
    None,
    #[default]
    Simple,
    Profiled,
}

impl CorniceStyle {
    pub fn from_opt(s: Option<&str>, archetype: Archetype) -> Self {
        match s {
            Some("none") => Self::None,
            Some("simple") => Self::Simple,
            Some("profiled") => Self::Profiled,
            _ => match archetype {
                Archetype::Gruenderzeit | Archetype::BavarianTimber => Self::Profiled,
                Archetype::CommercialHall => Self::None,
                _ => Self::Simple,
            },
        }
    }
}

/// Edge classification from neighbor / party-wall analysis.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum EdgeClass {
    Free = 0,
    NarrowGap = 1,
    PartyOccluded = 2,
    PartyExposedAbove = 3,
}

impl EdgeClass {
    #[inline]
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::NarrowGap,
            2 => Self::PartyOccluded,
            3 => Self::PartyExposedAbove,
            _ => Self::Free,
        }
    }
}

/// A normalized `[t0, t1]` span along a footprint edge with its party-wall classification.
#[derive(Clone, Copy, Debug)]
pub struct EdgeSpan {
    pub t0: f64,
    pub t1: f64,
    pub class: EdgeClass,
    pub z_neighbor: f64,
}

/// 256-entry sRGB <-> linear-light lookup table.
pub struct SrgbLut {
    pub to_lin: [f64; 256],
}

impl SrgbLut {
    fn build() -> Self {
        let mut to_lin = [0.0f64; 256];
        for (i, slot) in to_lin.iter_mut().enumerate() {
            let s = i as f64 / 255.0;
            *slot = if s <= 0.04045 {
                s / 12.92
            } else {
                ((s + 0.055) / 1.055).dpowf(2.4)
            };
        }
        Self { to_lin }
    }

    #[inline]
    pub fn global() -> &'static Self {
        static LUT: OnceLock<SrgbLut> = OnceLock::new();
        LUT.get_or_init(SrgbLut::build)
    }

    #[inline]
    pub fn srgb_to_linear(&self, c: u8) -> f64 {
        self.to_lin[c as usize]
    }

    #[inline]
    pub fn linear_to_srgb(&self, lin: f64) -> u8 {
        let v = lin.clamp(0.0, 1.0);
        // Binary search against the 256-entry LUT using midpoints.
        let mut lo = 0usize;
        let mut hi = 255usize;
        while lo < hi {
            let mid = (lo + hi) / 2;
            let thresh = 0.5 * (self.to_lin[mid] + self.to_lin[mid + 1]);
            if v > thresh {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        lo as u8
    }

    /// Bake linear-light AO into an sRGB RGBA color and stamp `alpha` into `.a`.
    #[inline]
    pub fn bake_rgba(&self, base: [u8; 4], ao: f64, alpha: u8) -> [u8; 4] {
        let k = ao.clamp(0.0, 1.0);
        [
            self.linear_to_srgb(self.to_lin[base[0] as usize] * k),
            self.linear_to_srgb(self.to_lin[base[1] as usize] * k),
            self.linear_to_srgb(self.to_lin[base[2] as usize] * k),
            alpha,
        ]
    }
}

/// Encode `vcol.a = (interior_subtype_3bit << 5) | bld_seed_5bit`, with `bld_seed_5bit >= 1` (`1..=31`).
#[inline]
pub fn encode_vcol_alpha(interior_subtype_3bit: u8, bld_seed_5bit: u8) -> u8 {
    let sub = interior_subtype_3bit & 0x07;
    let seed = bld_seed_5bit.clamp(1, 31);
    (sub << 5) | seed
}

/// Deterministic 5-bit building seed (`1..=31`) from an `f64` seed.
#[inline]
pub fn seed_5bit_from_f64(seed: f64) -> u8 {
    let bits = seed.to_bits() ^ 0x9E37_79B9_7F4A_7C15;
    let h = (bits ^ (bits >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    ((h % 31) + 1) as u8
}

/// Unified linear-light AO components.
#[derive(Clone, Copy, Debug)]
pub struct AoFactors {
    pub ground: f64,
    pub eave: f64,
    pub corner: f64,
    pub balcony: f64,
    pub cavity: f64,
}

impl AoFactors {
    #[inline]
    pub fn total(self) -> f64 {
        (self.ground * self.eave * self.corner * self.balcony * self.cavity).clamp(0.20, 1.0)
    }
}

#[inline]
pub fn ao_ground(z: f64, z_ground: f64, is_shop: bool) -> f64 {
    let h = z - z_ground;
    if h <= 0.0 {
        if is_shop { 0.68 } else { 0.24 }
    } else if h <= SOCKEL_H_M {
        let t = h / SOCKEL_H_M;
        if is_shop { 0.68 + 0.18 * t } else { 0.24 + 0.14 * t }
    } else if h <= SOCKEL_H_M + 0.65 {
        let u = (h - SOCKEL_H_M) / 0.65;
        if is_shop { 0.90 + 0.10 * u } else { 0.82 + 0.18 * u }
    } else {
        1.0
    }
}

#[inline]
pub fn ao_eave(z: f64, z_eave: f64, roof_flat: bool) -> f64 {
    let lo = z_eave - EAVE_AO_H_M;
    if z <= lo {
        1.0
    } else {
        let t = ((z - lo) / EAVE_AO_H_M).clamp(0.0, 1.0);
        let ao_min = if roof_flat { 0.78 } else { 0.72 };
        1.0 - (1.0 - ao_min) * t
    }
}

#[inline]
pub fn ao_corner(s: f64, edge_len: f64) -> f64 {
    let d = s.min(edge_len - s);
    if d >= 0.45 || d < 0.0 {
        1.0
    } else {
        0.86 + 0.14 * (d / 0.45)
    }
}

/// Parameters for `emit_building_walls_3d` (LOD0) and `emit_building_walls_lod1` (LOD1).
#[derive(Clone, Debug)]
pub struct FacadeParams {
    pub z0: f64,
    pub gmin: f64,
    pub gmax: f64,
    pub z_eave: f64,
    pub floors: i64,
    pub floor_h: f64,
    pub min_h: f64,
    pub is_wall_plain: bool,
    pub plain: bool,
    pub is_curtain_wall: bool,
    pub band_k: i64,
    pub bpt: i64,
    pub good: Vec<i64>,
    pub shop: bool,
    pub shop_edges: Vec<i64>,
    pub street_edges: Vec<i64>,
    pub front_edge: i64,
    pub door_edge: i64,
    pub door_pos: f64,
    pub roof_flat: bool,
    pub seed: f64,
    pub windows_false: bool,
    pub lite: bool,
    pub interior_subtype: u8,
    pub bld_seed_5bit: u8,
    // Constants matching buildings.py
    pub siding_uv_m: f64,
    pub tile_px_m: f64,
    pub foundation_m: f64,
    pub bands: f64,
    pub shop_k: i64,
    pub shop_bpt: i64,
    pub door_gap_m: f64,
    pub plain_strip: f64,
    pub gf_shop_m: f64,
    pub win_w: f64,
    pub win_h: f64,
    pub win_sill: f64,
    pub win_uv: [f64; 4], // [u0, u1, v0, v1]
    // Materials
    pub mat_facade: Mat,
    pub mat_shop: Option<Mat>,
    pub mat_trim: Mat,
    pub mat_balcony: Mat,
    // 3-Zone Facade Composer options
    pub archetype: Archetype,
    pub gf_mode: GfMode,
    pub plinth_h: f64,
    pub cornice_style: CorniceStyle,
    pub plinth_rgb: Option<[u8; 3]>,
    pub trim_rgb: Option<[u8; 3]>,
}

impl FacadeParams {
    #[inline]
    pub fn vcol_alpha(&self) -> u8 {
        encode_vcol_alpha(self.interior_subtype, self.bld_seed_5bit)
    }

    #[inline]
    pub fn shop_vcol_alpha(&self) -> u8 {
        let sub = if self.interior_subtype >= 1 && self.interior_subtype <= 4 {
            self.interior_subtype
        } else {
            1 + (self.bld_seed_5bit % 3)
        };
        encode_vcol_alpha(sub, self.bld_seed_5bit)
    }

    #[inline]
    pub fn mat_plinth(&self) -> Mat {
        let rgba = match self.plinth_rgb {
            Some(rgb) => [rgb[0], rgb[1], rgb[2], 255],
            None => self.archetype.default_plinth_rgba(),
        };
        Mat { idx: self.mat_trim.idx, rgba }
    }

    #[inline]
    pub fn mat_trim_resolved(&self) -> Mat {
        match self.trim_rgb {
            Some(rgb) => Mat { idx: self.mat_trim.idx, rgba: [rgb[0], rgb[1], rgb[2], 255] },
            None => self.mat_trim,
        }
    }

    #[inline]
    fn band_v(&self, k: i64) -> (f64, f64) {
        let eps = 1.5 / 1024.0;
        (1.0 - (k + 1) as f64 / self.bands + eps, 1.0 - k as f64 / self.bands - eps)
    }

    #[inline]
    fn is_street_edge(&self, edge_idx: usize) -> bool {
        let ei = edge_idx as i64;
        self.front_edge == ei
            || self.door_edge == ei
            || self.street_edges.contains(&ei)
            || (self.street_edges.is_empty() && self.front_edge < 0 && edge_idx == 0)
    }

    #[inline]
    fn is_shop_edge(&self, edge_idx: usize) -> bool {
        (self.shop || self.gf_mode == GfMode::Shopfront)
            && (self.shop_edges.is_empty() || self.shop_edges.contains(&(edge_idx as i64)))
    }
}

#[inline]
fn quad_cols(
    lut: &SrgbLut,
    base: [u8; 4],
    alpha: u8,
    ao0: f64,
    ao1: f64,
    ao2: f64,
    ao3: f64,
) -> [[u8; 4]; 4] {
    [
        lut.bake_rgba(base, ao0, alpha),
        lut.bake_rgba(base, ao1, alpha),
        lut.bake_rgba(base, ao2, alpha),
        lut.bake_rgba(base, ao3, alpha),
    ]
}

#[inline]
fn emit_ao_quad(
    mesh: &mut BldMesh,
    p: [[f64; 3]; 4],
    uv: [[f64; 2]; 4],
    mat: Mat,
    lut: &SrgbLut,
    alpha: u8,
    ao: [f64; 4],
) {
    let cols = quad_cols(lut, mat.rgba, alpha, ao[0], ao[1], ao[2], ao[3]);
    mesh.put_quad_vc(p, uv, cols, mat.idx);
}

#[inline]
#[allow(clippy::too_many_arguments)]
fn emit_wall_quad(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    z_bot: f64,
    z_top: f64,
    uv: [[f64; 2]; 4],
    mat: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
    z_ground: f64,
    is_shop: bool,
    s_a: f64,
    s_b: f64,
    edge_len: f64,
    cavity_ao: f64,
    balcony_ao: f64,
) {
    let alpha = params.vcol_alpha();
    let ao_ga = ao_ground(z_bot, z_ground, is_shop);
    let ao_gb = ao_ground(z_top, z_ground, is_shop);
    let ao_ea = ao_eave(z_bot, params.z_eave, params.roof_flat);
    let ao_eb = ao_eave(z_top, params.z_eave, params.roof_flat);
    let ao_ca = ao_corner(s_a, edge_len);
    let ao_cb = ao_corner(s_b, edge_len);

    let f0 = AoFactors { ground: ao_ga, eave: ao_ea, corner: ao_ca, balcony: balcony_ao, cavity: cavity_ao }.total();
    let f1 = AoFactors { ground: ao_ga, eave: ao_ea, corner: ao_cb, balcony: balcony_ao, cavity: cavity_ao }.total();
    let f2 = AoFactors { ground: ao_gb, eave: ao_eb, corner: ao_cb, balcony: balcony_ao, cavity: cavity_ao }.total();
    let f3 = AoFactors { ground: ao_gb, eave: ao_eb, corner: ao_ca, balcony: balcony_ao, cavity: cavity_ao }.total();

    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], z_bot], [pb[0], pb[1], z_bot], [pb[0], pb[1], z_top], [pa[0], pa[1], z_top]],
        uv,
        mat,
        lut,
        alpha,
        [f0, f1, f2, f3],
    );
}

/// Emit a `+0.035 m` 3D beveled plinth (`Sockel`) along `[pa, pb]` from `z0` to `z_sockel`.
#[allow(clippy::too_many_arguments)]
fn emit_beveled_plinth(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    out: [f64; 2],
    z0: f64,
    z_sockel: f64,
    mat: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
    z_ground: f64,
    s_a: f64,
    s_b: f64,
    edge_len: f64,
) {
    if z_sockel - z0 <= PLINTH_BEVEL_H_M + 0.05 {
        return;
    }
    let alpha = params.vcol_alpha();
    let z_bev = z_sockel - PLINTH_BEVEL_H_M;
    let pa_out = [pa[0] + out[0] * PLINTH_OUT_M, pa[1] + out[1] * PLINTH_OUT_M];
    let pb_out = [pb[0] + out[0] * PLINTH_OUT_M, pb[1] + out[1] * PLINTH_OUT_M];

    // Front face (outward at +0.035 m) using plinth UV band
    emit_wall_quad(
        mesh, pa_out, pb_out, z0, z_bev, UV_PLINTH_BAND, mat, lut, params, z_ground, false, s_a, s_b, edge_len, 1.0, 1.0,
    );

    // Beveled top cap from out=+0.035 m (z_bev) back to out=0.0 (z_sockel)
    let ao_b = AoFactors {
        ground: ao_ground(z_bev, z_ground, false),
        eave: 1.0,
        corner: ao_corner(s_a, edge_len),
        balcony: 1.0,
        cavity: 0.96,
    }
    .total();
    let ao_t = AoFactors {
        ground: ao_ground(z_sockel, z_ground, false),
        eave: 1.0,
        corner: ao_corner(s_b, edge_len),
        balcony: 1.0,
        cavity: 1.0,
    }
    .total();
    emit_ao_quad(
        mesh,
        [
            [pa_out[0], pa_out[1], z_bev],
            [pb_out[0], pb_out[1], z_bev],
            [pb[0], pb[1], z_sockel],
            [pa[0], pa[1], z_sockel],
        ],
        UV_PLINTH_BAND,
        mat,
        lut,
        alpha,
        [ao_b, ao_b, ao_t, ao_t],
    );

    // Bottom cap for watertightness
    emit_ao_quad(
        mesh,
        [
            [pa[0], pa[1], z0],
            [pb[0], pb[1], z0],
            [pb_out[0], pb_out[1], z0],
            [pa_out[0], pa_out[1], z0],
        ],
        UV_PLAIN,
        mat,
        lut,
        alpha,
        [ao_b, ao_b, ao_b, ao_b],
    );

    // Left and right end caps for watertightness
    emit_ao_quad(
        mesh,
        [
            [pa[0], pa[1], z0],
            [pa_out[0], pa_out[1], z0],
            [pa_out[0], pa_out[1], z_bev],
            [pa[0], pa[1], z_bev],
        ],
        UV_PLAIN,
        mat,
        lut,
        alpha,
        [ao_b, ao_b, ao_b, ao_b],
    );
    emit_ao_quad(
        mesh,
        [
            [pb_out[0], pb_out[1], z0],
            [pb[0], pb[1], z0],
            [pb[0], pb[1], z_bev],
            [pb_out[0], pb_out[1], z_bev],
        ],
        UV_PLAIN,
        mat,
        lut,
        alpha,
        [ao_b, ao_b, ao_b, ao_b],
    );
}

/// Emit optional basement window grilles on `raised_residential` plinths (Zone 1a).
#[allow(clippy::too_many_arguments)]
fn emit_basement_grilles(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    dir: [f64; 2],
    out: [f64; 2],
    span_len: f64,
    z_ground: f64,
    z_sockel: f64,
    mat_trim: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
) {
    let h_avail = z_sockel - z_ground;
    if h_avail < 0.45 || span_len < 2.0 {
        return;
    }
    let alpha = params.vcol_alpha();
    let grille_mat = Mat { idx: mat_trim.idx, rgba: [42, 44, 48, 255] };
    let z_g0 = z_ground + 0.14;
    let z_g1 = (z_g0 + 0.28).min(z_sockel - PLINTH_BEVEL_H_M - 0.04);
    if z_g1 <= z_g0 + 0.12 {
        return;
    }
    let count = if span_len >= 6.0 { 2 } else { 1 };
    let d_out = PLINTH_OUT_M + 0.006;
    let half_w = 0.36;
    let ao = ao_ground(z_g0, z_ground, false).max(0.32);
    for idx in 0..count {
        let s_mid = span_len * ((idx as f64 + 1.0) / (count as f64 + 1.0));
        let ga = [pa[0] + dir[0] * (s_mid - half_w) + out[0] * d_out, pa[1] + dir[1] * (s_mid - half_w) + out[1] * d_out];
        let gb = [pa[0] + dir[0] * (s_mid + half_w) + out[0] * d_out, pa[1] + dir[1] * (s_mid + half_w) + out[1] * d_out];
        emit_ao_quad(
            mesh,
            [[ga[0], ga[1], z_g0], [gb[0], gb[1], z_g0], [gb[0], gb[1], z_g1], [ga[0], ga[1], z_g1]],
            UV_TRIM_BAND,
            grille_mat,
            lut,
            alpha,
            [ao, ao, ao * 1.1, ao * 1.1],
        );
    }
}

/// Emit `+0.04 m` horizontal belt cornice (`Gurtgesims`) separating Zone 1b and Zone 2.
#[allow(clippy::too_many_arguments)]
fn emit_belt_cornice(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    out: [f64; 2],
    z_belt: f64,
    full_3d: bool,
    mat_trim: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
    z_ground: f64,
    s_a: f64,
    s_b: f64,
    edge_len: f64,
) {
    let alpha = params.vcol_alpha();
    let half_h = BELT_CORNICE_H_M * 0.5;
    let z0 = z_belt - half_h;
    let z1 = z_belt + half_h;
    let pa_out = [pa[0] + out[0] * BELT_CORNICE_OUT_M, pa[1] + out[1] * BELT_CORNICE_OUT_M];
    let pb_out = [pb[0] + out[0] * BELT_CORNICE_OUT_M, pb[1] + out[1] * BELT_CORNICE_OUT_M];

    // Front face
    emit_wall_quad(
        mesh, pa_out, pb_out, z0, z1, UV_TRIM_BAND, mat_trim, lut, params, z_ground, false, s_a, s_b, edge_len, 1.0,
        1.0,
    );
    // Underside shadow quad (baked AO <= 0.78)
    let ao_ca = ao_corner(s_a, edge_len);
    let ao_cb = ao_corner(s_b, edge_len);
    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], z0], [pb[0], pb[1], z0], [pb_out[0], pb_out[1], z0], [pa_out[0], pa_out[1], z0]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [BELT_CORNICE_AO * ao_ca, BELT_CORNICE_AO * ao_cb, BELT_CORNICE_AO * ao_cb, BELT_CORNICE_AO * ao_ca],
    );
    if full_3d {
        // Top cap
        emit_ao_quad(
            mesh,
            [[pa_out[0], pa_out[1], z1], [pb_out[0], pb_out[1], z1], [pb[0], pb[1], z1], [pa[0], pa[1], z1]],
            UV_TRIM_BAND,
            mat_trim,
            lut,
            alpha,
            [0.96 * ao_ca, 0.96 * ao_cb, 0.90 * ao_cb, 0.90 * ao_ca],
        );
    }
}

/// Emit profiled eave frieze (`Traufe`) at `z_eave - 0.35 .. z_eave` with under-eave AO (Zone 3).
#[allow(clippy::too_many_arguments)]
fn emit_eave_frieze(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    out: [f64; 2],
    z_eave: f64,
    mat_trim: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
    s_a: f64,
    s_b: f64,
    edge_len: f64,
) {
    let z_lo = z_eave - EAVE_AO_H_M;
    if z_lo <= params.z0 + 0.5 {
        return;
    }
    let alpha = params.vcol_alpha();
    let pa_out = [pa[0] + out[0] * EAVE_FRIEZE_OUT_M, pa[1] + out[1] * EAVE_FRIEZE_OUT_M];
    let pb_out = [pb[0] + out[0] * EAVE_FRIEZE_OUT_M, pb[1] + out[1] * EAVE_FRIEZE_OUT_M];
    let ao_under = ao_eave(z_eave, z_eave, params.roof_flat);
    let ao_ca = ao_corner(s_a, edge_len);
    let ao_cb = ao_corner(s_b, edge_len);
    // Frieze front face
    emit_ao_quad(
        mesh,
        [[pa_out[0], pa_out[1], z_lo], [pb_out[0], pb_out[1], z_lo], [pb_out[0], pb_out[1], z_eave], [pa_out[0], pa_out[1], z_eave]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.92 * ao_ca, 0.92 * ao_cb, ao_under * ao_cb, ao_under * ao_ca],
    );
    // Under-eave soffit
    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], z_lo], [pb[0], pb[1], z_lo], [pb_out[0], pb_out[1], z_lo], [pa_out[0], pa_out[1], z_lo]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [ao_under * ao_ca, ao_under * ao_cb, ao_under * ao_cb, ao_under * ao_ca],
    );
}

/// Emit doorframe header and small entry canopy (`Vordach`) for `raised_residential` door niche.
#[allow(clippy::too_many_arguments)]
fn emit_door_frame_and_canopy(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    dir: [f64; 2],
    out: [f64; 2],
    bay_len: f64,
    open_w: f64,
    z_open_top: f64,
    z_floor_top: f64,
    mat_trim: Mat,
    lut: &SrgbLut,
    alpha: u8,
) {
    let margin = ((bay_len - open_w) * 0.5).max(0.15);
    let w_start = margin;
    let w_end = (bay_len - margin).max(w_start + 0.3);
    let pt_at = |s: f64, d_out: f64| -> [f64; 2] {
        [pa[0] + dir[0] * s + out[0] * d_out, pa[1] + dir[1] * s + out[1] * d_out]
    };

    // Doorframe header strip inside outer plane
    let f0 = pt_at(w_start, -0.02);
    let f1 = pt_at(w_end, -0.02);
    let z_fh0 = (z_open_top - 0.08).max(0.0);
    emit_ao_quad(
        mesh,
        [[f0[0], f0[1], z_fh0], [f1[0], f1[1], z_fh0], [f1[0], f1[1], z_open_top], [f0[0], f0[1], z_open_top]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.82, 0.82, 0.88, 0.88],
    );

    // Entry canopy (Vordach) above door
    let z_c0 = (z_open_top + 0.04).min(z_floor_top - CANOPY_THICK_M - 0.02);
    let z_c1 = z_c0 + CANOPY_THICK_M;
    if z_c1 > z_floor_top - 0.01 {
        return;
    }
    let cs0 = (w_start - 0.12).max(0.0);
    let cs1 = (w_end + 0.12).min(bay_len);
    let c0_in = pt_at(cs0, 0.0);
    let c1_in = pt_at(cs1, 0.0);
    let c0_out = pt_at(cs0, CANOPY_PROJ_M);
    let c1_out = pt_at(cs1, CANOPY_PROJ_M);

    // Canopy top
    emit_ao_quad(
        mesh,
        [[c0_in[0], c0_in[1], z_c1], [c0_out[0], c0_out[1], z_c1], [c1_out[0], c1_out[1], z_c1], [c1_in[0], c1_in[1], z_c1]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.90, 0.98, 0.98, 0.90],
    );
    // Canopy underside
    emit_ao_quad(
        mesh,
        [[c0_out[0], c0_out[1], z_c0], [c0_in[0], c0_in[1], z_c0], [c1_in[0], c1_in[1], z_c0], [c1_out[0], c1_out[1], z_c0]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.68; 4],
    );
    // Canopy front fascia
    emit_ao_quad(
        mesh,
        [[c0_out[0], c0_out[1], z_c0], [c1_out[0], c1_out[1], z_c0], [c1_out[0], c1_out[1], z_c1], [c0_out[0], c0_out[1], z_c1]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.88, 0.88, 0.96, 0.96],
    );
}

/// Emit Zone 1b `shopfront` ground floor: 2.6 m display windows, slim mullions, 0.45 m fascia band, and shop interior alpha.
#[allow(clippy::too_many_arguments)]
fn emit_shopfront_ground_floor(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    dir: [f64; 2],
    out: [f64; 2],
    span_len: f64,
    za: f64,
    zb: f64,
    z_ground: f64,
    s0: f64,
    s1: f64,
    edge_len: f64,
    mat_shop: Mat,
    mat_trim: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
) {
    let shop_alpha = params.shop_vcol_alpha();
    let z_win_bot = (z_ground + 0.12).max(za);
    let z_fascia_bot = (zb - SHOP_FASCIA_H_M).max(z_win_bot + 1.20);
    let z_win_top = (z_win_bot + SHOP_WIN_H_M).min(z_fascia_bot);

    // Optional low stallriser below display window
    if z_win_bot > za + 0.02 {
        let ao_b = ao_ground(za, z_ground, true);
        let ao_t = ao_ground(z_win_bot, z_ground, true);
        emit_ao_quad(
            mesh,
            [[pa[0], pa[1], za], [pb[0], pb[1], za], [pb[0], pb[1], z_win_bot], [pa[0], pa[1], z_win_bot]],
            UV_PLINTH_BAND,
            mat_trim,
            lut,
            shop_alpha,
            [ao_b, ao_b, ao_t, ao_t],
        );
    }

    // Display window band with shop_vcol_alpha() for retail/bakery/cafe HLSL interiors
    let (v0, v1) = params.band_v(params.shop_k);
    let u1 = (span_len / (params.tile_px_m / params.shop_bpt.max(1) as f64)).round_ties_even().max(1.0)
        / params.shop_bpt.max(1) as f64;
    let ao_wb = ao_ground(z_win_bot, z_ground, true);
    let ao_wt = ao_ground(z_win_top, z_ground, true);
    let ao_ca = ao_corner(s0, edge_len);
    let ao_cb = ao_corner(s1, edge_len);
    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], z_win_bot], [pb[0], pb[1], z_win_bot], [pb[0], pb[1], z_win_top], [pa[0], pa[1], z_win_top]],
        [[0.0, v0], [u1, v0], [u1, v1], [0.0, v1]],
        mat_shop,
        lut,
        shop_alpha,
        [ao_wb * ao_ca, ao_wb * ao_cb, ao_wt * ao_cb, ao_wt * ao_ca],
    );

    // Slim vertical mullions (+0.012 m proud)
    let n_mullions = ((span_len / 2.8).trunc() as i64).clamp(1, 3);
    let mul_hw = 0.03;
    for m in 1..=n_mullions {
        let sm = span_len * (m as f64 / (n_mullions + 1) as f64);
        let ma = [pa[0] + dir[0] * (sm - mul_hw) + out[0] * 0.012, pa[1] + dir[1] * (sm - mul_hw) + out[1] * 0.012];
        let mb = [pa[0] + dir[0] * (sm + mul_hw) + out[0] * 0.012, pa[1] + dir[1] * (sm + mul_hw) + out[1] * 0.012];
        emit_ao_quad(
            mesh,
            [[ma[0], ma[1], z_win_bot], [mb[0], mb[1], z_win_bot], [mb[0], mb[1], z_win_top], [ma[0], ma[1], z_win_top]],
            UV_TRIM_BAND,
            mat_trim,
            lut,
            shop_alpha,
            [ao_wb, ao_wb, ao_wt, ao_wt],
        );
    }

    // Clean 0.45 m transom/fascia band aligned for Phase 4B shop signs & awnings
    if zb > z_win_top + 0.02 {
        let fa = [pa[0] + out[0] * 0.015, pa[1] + out[1] * 0.015];
        let fb = [pb[0] + out[0] * 0.015, pb[1] + out[1] * 0.015];
        emit_ao_quad(
            mesh,
            [[fa[0], fa[1], z_win_top], [fb[0], fb[1], z_win_top], [fb[0], fb[1], zb], [fa[0], fa[1], zb]],
            UV_FASCIA_BAND,
            mat_trim,
            lut,
            shop_alpha,
            [0.90 * ao_ca, 0.90 * ao_cb, 0.96 * ao_cb, 0.96 * ao_ca],
        );
    }
}

/// Emit archetype-matched shutter / roller-blind header quad above a window opening.
#[allow(clippy::too_many_arguments)]
fn emit_window_header(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    dir: [f64; 2],
    out: [f64; 2],
    bay_len: f64,
    open_w: f64,
    z_open_top: f64,
    z_floor_top: f64,
    mat_trim: Mat,
    lut: &SrgbLut,
    alpha: u8,
) {
    let z_h1 = (z_open_top + 0.14).min(z_floor_top - 0.03);
    if z_h1 <= z_open_top + 0.05 {
        return;
    }
    let margin = ((bay_len - open_w) * 0.5).max(0.15);
    let w_start = (margin - 0.03).max(0.0);
    let w_end = (bay_len - margin + 0.03).min(bay_len);
    let ha = [pa[0] + dir[0] * w_start + out[0] * 0.015, pa[1] + dir[1] * w_start + out[1] * 0.015];
    let hb = [pa[0] + dir[0] * w_end + out[0] * 0.015, pa[1] + dir[1] * w_end + out[1] * 0.015];
    emit_ao_quad(
        mesh,
        [[ha[0], ha[1], z_open_top], [hb[0], hb[1], z_open_top], [hb[0], hb[1], z_h1], [ha[0], ha[1], z_h1]],
        UV_TRIM_BAND,
        mat_trim,
        lut,
        alpha,
        [0.84, 0.84, 0.94, 0.94],
    );
}

/// Emit a 3D recessed opening (window bay 12-18 cm or door niche 30 cm) with jambs, lintel, and optional proud sill.
#[allow(clippy::too_many_arguments)]
fn emit_recessed_bay(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    dir: [f64; 2],
    out: [f64; 2],
    bay_len: f64,
    z_bot: f64,
    z_top: f64,
    open_w: f64,
    z_open_bot: f64,
    z_open_top: f64,
    recess_depth: f64,
    with_sill: bool,
    uv_pane: [[f64; 2]; 4],
    mat_wall: Mat,
    mat_pane: Mat,
    mat_trim: Mat,
    lut: &SrgbLut,
    params: &FacadeParams,
    z_ground: f64,
    s_bay_start: f64,
    edge_len: f64,
    balcony_ao: f64,
) {
    let alpha = params.vcol_alpha();
    let margin = ((bay_len - open_w) * 0.5).max(0.15);
    let w_start = margin;
    let w_end = (bay_len - margin).max(w_start + 0.3);

    let pt_at = |s: f64, d_out: f64| -> [f64; 2] {
        [pa[0] + dir[0] * s + out[0] * d_out, pa[1] + dir[1] * s + out[1] * d_out]
    };

    let p_w0 = pt_at(w_start, 0.0);
    let p_w1 = pt_at(w_end, 0.0);

    // Left pier, right pier, bottom spandrel, top lintel on outer wall plane
    if w_start > 1e-3 {
        emit_wall_quad(
            mesh, pa, p_w0, z_bot, z_top, UV_PLAIN, mat_wall, lut, params, z_ground, false,
            s_bay_start, s_bay_start + w_start, edge_len, 1.0, balcony_ao,
        );
    }
    if bay_len - w_end > 1e-3 {
        emit_wall_quad(
            mesh, p_w1, pb, z_bot, z_top, UV_PLAIN, mat_wall, lut, params, z_ground, false,
            s_bay_start + w_end, s_bay_start + bay_len, edge_len, 1.0, balcony_ao,
        );
    }
    if z_open_bot > z_bot + 1e-3 {
        emit_wall_quad(
            mesh, p_w0, p_w1, z_bot, z_open_bot, UV_PLAIN, mat_wall, lut, params, z_ground, false,
            s_bay_start + w_start, s_bay_start + w_end, edge_len, 1.0, balcony_ao,
        );
    }
    if z_top > z_open_top + 1e-3 {
        emit_wall_quad(
            mesh, p_w0, p_w1, z_open_top, z_top, UV_PLAIN, mat_wall, lut, params, z_ground, false,
            s_bay_start + w_start, s_bay_start + w_end, edge_len, 1.0, balcony_ao,
        );
    }

    // Recessed pane at out = -recess_depth
    let r_w0 = pt_at(w_start, -recess_depth);
    let r_w1 = pt_at(w_end, -recess_depth);
    emit_wall_quad(
        mesh, r_w0, r_w1, z_open_bot, z_open_top, uv_pane, mat_pane, lut, params, z_ground, false,
        s_bay_start + w_start, s_bay_start + w_end, edge_len, 0.72, balcony_ao,
    );

    // Left jamb (connecting r_w0 -> p_w0)
    let ao_in = 0.78 * balcony_ao;
    let ao_out = 0.96 * balcony_ao;
    emit_ao_quad(
        mesh,
        [
            [p_w0[0], p_w0[1], z_open_bot],
            [r_w0[0], r_w0[1], z_open_bot],
            [r_w0[0], r_w0[1], z_open_top],
            [p_w0[0], p_w0[1], z_open_top],
        ],
        UV_PLAIN,
        mat_wall,
        lut,
        alpha,
        [ao_out, ao_in, ao_in, ao_out],
    );
    // Right jamb (connecting p_w1 -> r_w1)
    emit_ao_quad(
        mesh,
        [
            [r_w1[0], r_w1[1], z_open_bot],
            [p_w1[0], p_w1[1], z_open_bot],
            [p_w1[0], p_w1[1], z_open_top],
            [r_w1[0], r_w1[1], z_open_top],
        ],
        UV_PLAIN,
        mat_wall,
        lut,
        alpha,
        [ao_in, ao_out, ao_out, ao_in],
    );
    // Top lintel soffit (facing down)
    emit_ao_quad(
        mesh,
        [
            [p_w0[0], p_w0[1], z_open_top],
            [r_w0[0], r_w0[1], z_open_top],
            [r_w1[0], r_w1[1], z_open_top],
            [p_w1[0], p_w1[1], z_open_top],
        ],
        UV_PLAIN,
        mat_wall,
        lut,
        alpha,
        [ao_out * 0.9, ao_in * 0.9, ao_in * 0.9, ao_out * 0.9],
    );

    // Proud windowsill or bottom threshold
    if with_sill {
        let s0 = (w_start - 0.04).max(0.0);
        let s1 = (w_end + 0.04).min(bay_len);
        let sp0_in = pt_at(s0, -recess_depth);
        let sp1_in = pt_at(s1, -recess_depth);
        let sp0_out = pt_at(s0, SILL_OUT_M);
        let sp1_out = pt_at(s1, SILL_OUT_M);
        let z_s0 = z_open_bot - SILL_THICK_M;
        let z_s1 = z_open_bot;
        // Sill top
        emit_ao_quad(
            mesh,
            [
                [sp0_out[0], sp0_out[1], z_s1],
                [sp1_out[0], sp1_out[1], z_s1],
                [sp1_in[0], sp1_in[1], z_s1],
                [sp0_in[0], sp0_in[1], z_s1],
            ],
            UV_PLAIN,
            mat_trim,
            lut,
            alpha,
            [1.0, 1.0, 0.85, 0.85],
        );
        // Sill front
        emit_ao_quad(
            mesh,
            [
                [sp0_out[0], sp0_out[1], z_s0],
                [sp1_out[0], sp1_out[1], z_s0],
                [sp1_out[0], sp1_out[1], z_s1],
                [sp0_out[0], sp0_out[1], z_s1],
            ],
            UV_PLAIN,
            mat_trim,
            lut,
            alpha,
            [0.92, 0.92, 1.0, 1.0],
        );
        // Sill underside
        emit_ao_quad(
            mesh,
            [
                [sp0_in[0], sp0_in[1], z_s0],
                [sp1_in[0], sp1_in[1], z_s0],
                [sp1_out[0], sp1_out[1], z_s0],
                [sp0_out[0], sp0_out[1], z_s0],
            ],
            UV_PLAIN,
            mat_trim,
            lut,
            alpha,
            [0.72, 0.72, 0.78, 0.78],
        );
    } else {
        // Door/bottom reveal sill
        emit_ao_quad(
            mesh,
            [
                [r_w0[0], r_w0[1], z_open_bot],
                [r_w1[0], r_w1[1], z_open_bot],
                [p_w1[0], p_w1[1], z_open_bot],
                [p_w0[0], p_w0[1], z_open_bot],
            ],
            UV_PLAIN,
            mat_trim,
            lut,
            alpha,
            [0.75, 0.75, 0.90, 0.90],
        );
    }
}

/// Emit a bay-aligned 3D balcony (slab + underside AO 0.68 + railing) spanning `[pa, pb]`.
#[allow(clippy::too_many_arguments)]
fn emit_balcony(
    mesh: &mut BldMesh,
    pa: [f64; 2],
    pb: [f64; 2],
    out: [f64; 2],
    z_floor: f64,
    mat_slab: Mat,
    mat_rail: Mat,
    lut: &SrgbLut,
    alpha: u8,
) {
    let z0 = z_floor - BALCONY_SLAB_H_M * 0.5;
    let z1 = z_floor + BALCONY_SLAB_H_M * 0.5;
    let pa_out = [pa[0] + out[0] * BALCONY_PROJ_M, pa[1] + out[1] * BALCONY_PROJ_M];
    let pb_out = [pb[0] + out[0] * BALCONY_PROJ_M, pb[1] + out[1] * BALCONY_PROJ_M];

    // Slab top
    emit_ao_quad(
        mesh,
        [
            [pa[0], pa[1], z1],
            [pa_out[0], pa_out[1], z1],
            [pb_out[0], pb_out[1], z1],
            [pb[0], pb[1], z1],
        ],
        UV_PLAIN,
        mat_slab,
        lut,
        alpha,
        [0.90, 0.98, 0.98, 0.90],
    );
    // Slab underside (explicit 0.68 AO)
    emit_ao_quad(
        mesh,
        [
            [pa_out[0], pa_out[1], z0],
            [pa[0], pa[1], z0],
            [pb[0], pb[1], z0],
            [pb_out[0], pb_out[1], z0],
        ],
        UV_PLAIN,
        mat_slab,
        lut,
        alpha,
        [BALCONY_UNDERSIDE_AO; 4],
    );
    // Slab front, left, right
    emit_ao_quad(
        mesh,
        [
            [pa_out[0], pa_out[1], z0],
            [pb_out[0], pb_out[1], z0],
            [pb_out[0], pb_out[1], z1],
            [pa_out[0], pa_out[1], z1],
        ],
        UV_PLAIN,
        mat_slab,
        lut,
        alpha,
        [0.85, 0.85, 0.96, 0.96],
    );
    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], z0], [pa_out[0], pa_out[1], z0], [pa_out[0], pa_out[1], z1], [pa[0], pa[1], z1]],
        UV_PLAIN,
        mat_slab,
        lut,
        alpha,
        [0.82, 0.85, 0.94, 0.92],
    );
    emit_ao_quad(
        mesh,
        [[pb_out[0], pb_out[1], z0], [pb[0], pb[1], z0], [pb[0], pb[1], z1], [pb_out[0], pb_out[1], z1]],
        UV_PLAIN,
        mat_slab,
        lut,
        alpha,
        [0.85, 0.82, 0.92, 0.94],
    );

    // Railing (front + two side parapets)
    let zr0 = z1;
    let zr1 = z1 + BALCONY_RAIL_H_M;
    let pa_in = [pa_out[0] - out[0] * BALCONY_RAIL_T_M, pa_out[1] - out[1] * BALCONY_RAIL_T_M];
    let pb_in = [pb_out[0] - out[0] * BALCONY_RAIL_T_M, pb_out[1] - out[1] * BALCONY_RAIL_T_M];
    // Front rail outer & inner
    emit_ao_quad(
        mesh,
        [
            [pa_out[0], pa_out[1], zr0],
            [pb_out[0], pb_out[1], zr0],
            [pb_out[0], pb_out[1], zr1],
            [pa_out[0], pa_out[1], zr1],
        ],
        UV_PLAIN,
        mat_rail,
        lut,
        alpha,
        [0.92, 0.92, 1.0, 1.0],
    );
    emit_ao_quad(
        mesh,
        [
            [pb_in[0], pb_in[1], zr0],
            [pa_in[0], pa_in[1], zr0],
            [pa_in[0], pa_in[1], zr1],
            [pb_in[0], pb_in[1], zr1],
        ],
        UV_PLAIN,
        mat_rail,
        lut,
        alpha,
        [0.86, 0.86, 0.98, 0.98],
    );
    // Side rails (left & right)
    emit_ao_quad(
        mesh,
        [[pa[0], pa[1], zr0], [pa_out[0], pa_out[1], zr0], [pa_out[0], pa_out[1], zr1], [pa[0], pa[1], zr1]],
        UV_PLAIN,
        mat_rail,
        lut,
        alpha,
        [0.88, 0.92, 0.98, 0.96],
    );
    emit_ao_quad(
        mesh,
        [[pb_out[0], pb_out[1], zr0], [pb[0], pb[1], zr0], [pb[0], pb[1], zr1], [pb_out[0], pb_out[1], zr1]],
        UV_PLAIN,
        mat_rail,
        lut,
        alpha,
        [0.92, 0.88, 0.96, 0.98],
    );
}

/// Core Rust LOD0 3D facade emitter.
pub fn emit_building_walls_3d_rs(
    mesh: &mut BldMesh,
    ring: &[[f64; 2]],
    edge_spans: &[Vec<EdgeSpan>],
    params: &FacadeParams,
) {
    let n = ring.len();
    if n < 3 {
        return;
    }
    let lut = SrgbLut::global();
    let alpha = params.vcol_alpha();
    let mat_plinth = params.mat_plinth();
    let mat_trim = params.mat_trim_resolved();
    let z_ground = 0.5 * (params.gmin + params.gmax);
    let base_floor_z = params.z_eave - params.floors as f64 * params.floor_h;
    let has_ground_sockel = params.min_h <= 0.5;
    let z_sockel = (z_ground + params.plinth_h).min(params.z_eave - 0.15);

    for (edge_idx, _) in ring.iter().enumerate() {
        let a = ring[edge_idx];
        let b = ring[(edge_idx + 1) % n];
        let edge_len = py_hypot(b[0] - a[0], b[1] - a[1]);
        if edge_len < 0.05 {
            continue;
        }
        let dir = [(b[0] - a[0]) / edge_len, (b[1] - a[1]) / edge_len];
        let out = [dir[1], -dir[0]]; // CCW ring outward normal

        let default_spans = [EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: params.z0 }];
        let spans: &[EdgeSpan] = if edge_idx < edge_spans.len() && !edge_spans[edge_idx].is_empty() {
            &edge_spans[edge_idx]
        } else {
            &default_spans
        };

        for span in spans {
            let t0 = span.t0.clamp(0.0, 1.0);
            let t1 = span.t1.clamp(0.0, 1.0);
            if t1 - t0 < 1e-4 {
                continue;
            }
            let s0 = t0 * edge_len;
            let s1 = t1 * edge_len;
            let span_len = s1 - s0;
            if span_len < 0.05 {
                continue;
            }
            let pa = [a[0] + dir[0] * s0, a[1] + dir[1] * s0];
            let pb = [a[0] + dir[0] * s1, a[1] + dir[1] * s1];

            match span.class {
                EdgeClass::PartyOccluded => continue,
                EdgeClass::PartyExposedAbove => {
                    // Brandwand: plain fire wall above neighbor roof, no windows/recesses/balconies.
                    let z_start = span.z_neighbor.max(params.z0).min(params.z_eave - 0.05);
                    if params.z_eave - z_start > 0.05 {
                        emit_wall_quad(
                            mesh, pa, pb, z_start, params.z_eave, UV_PLAIN, params.mat_facade, lut, params,
                            z_ground, false, s0, s1, edge_len, 1.0, 1.0,
                        );
                    }
                    continue;
                }
                EdgeClass::NarrowGap => {
                    // Flat wall in narrow gap (no 3D projections/recesses that would clip neighbor).
                    emit_wall_quad(
                        mesh, pa, pb, params.z0, params.z_eave, UV_PLAIN, params.mat_facade, lut, params,
                        z_ground, false, s0, s1, edge_len, 1.0, 1.0,
                    );
                    continue;
                }
                EdgeClass::Free => {}
            }

            let is_street = params.is_street_edge(edge_idx);

            // Zone 1a: +0.035 m 3D beveled plinth (Sockel) + optional basement grilles on raised_residential
            if has_ground_sockel && params.plinth_h > 0.05 && z_sockel > params.z0 + 0.10 {
                emit_beveled_plinth(
                    mesh, pa, pb, out, params.z0, z_sockel, mat_plinth, lut, params, z_ground, s0, s1, edge_len,
                );
                if is_street && params.gf_mode == GfMode::RaisedResidential && !params.windows_false && !params.lite {
                    emit_basement_grilles(mesh, pa, dir, out, span_len, z_ground, z_sockel, mat_trim, lut, params);
                }
            }

            // Tall curtain-wall / secondary / plain facades stay flat for zero-vertex HLSL Interior Mapping
            let do_3d_recess = !params.lite
                && !params.plain
                && !params.is_curtain_wall
                && params.floors <= 6
                && is_street
                && span_len >= 1.5;

            if !do_3d_recess || params.plain {
                // Flat wall with linear-light AO + vcol.a (zero extra recess vertices)
                let mut za = params.z0;
                if params.plain || params.is_wall_plain {
                    let u1 = span_len / params.siding_uv_m.max(0.5);
                    let uv = [
                        [0.0, za / params.siding_uv_m.max(0.5)],
                        [u1, za / params.siding_uv_m.max(0.5)],
                        [u1, params.z_eave / params.siding_uv_m.max(0.5)],
                        [0.0, params.z_eave / params.siding_uv_m.max(0.5)],
                    ];
                    emit_wall_quad(
                        mesh, pa, pb, za, params.z_eave, uv, params.mat_facade, lut, params, z_ground, false, s0, s1,
                        edge_len, 1.0, 1.0,
                    );
                    continue;
                }
                for f in 0..params.floors {
                    let zb = if f == params.floors - 1 {
                        params.z_eave
                    } else {
                        base_floor_z + (f + 1) as f64 * params.floor_h
                    };
                    let is_shop_f = f == 0 && params.is_shop_edge(edge_idx);
                    let (mat, bk, bpt) = if is_shop_f {
                        (params.mat_shop.unwrap_or(params.mat_facade), params.shop_k, params.shop_bpt.max(1))
                    } else {
                        (params.mat_facade, params.band_k, params.bpt.max(1))
                    };
                    let (v0, v1) = params.band_v(bk);
                    let bay = params.tile_px_m / bpt as f64;
                    let nb = (span_len / bay).round_ties_even().max(1.0);
                    let u1 = nb / bpt as f64;
                    emit_wall_quad(
                        mesh,
                        pa,
                        pb,
                        za,
                        zb,
                        [[0.0, v0], [u1, v0], [u1, v1], [0.0, v1]],
                        mat,
                        lut,
                        params,
                        z_ground,
                        is_shop_f,
                        s0,
                        s1,
                        edge_len,
                        1.0,
                        1.0,
                    );
                    if f == 0
                        && params.floors >= 2
                        && params.cornice_style != CorniceStyle::None
                        && !params.lite
                        && !params.is_curtain_wall
                    {
                        emit_belt_cornice(
                            mesh, pa, pb, out, zb, false, mat_trim, lut, params, z_ground, s0, s1, edge_len,
                        );
                    }
                    za = zb;
                }
                if !params.lite && !params.is_curtain_wall {
                    emit_eave_frieze(mesh, pa, pb, out, params.z_eave, mat_trim, lut, params, s0, s1, edge_len);
                }
                continue;
            }

            // 3D recessed masonry facade (<= 6 floors, street-facing)
            let bay_target = (params.tile_px_m / params.bpt.max(1) as f64).max(1.8);
            let nb = ((span_len / bay_target).round_ties_even() as i64).max(1);
            let bay_w = span_len / nb as f64;
            let recess_depth = params.archetype.recess_depth();
            let (arch_win_w, arch_win_h) = match params.archetype {
                Archetype::Gruenderzeit => (params.win_w, params.win_h * 1.06),
                Archetype::Panel70s => (params.win_w * 1.12, params.win_h * 0.95),
                Archetype::CommercialHall => (params.win_w * 1.20, params.win_h),
                _ => (params.win_w, params.win_h),
            };
            let win_uv = [
                [params.win_uv[0], params.win_uv[2]],
                [params.win_uv[1], params.win_uv[2]],
                [params.win_uv[1], params.win_uv[3]],
                [params.win_uv[0], params.win_uv[3]],
            ];

            let mut za = params.z0;
            if base_floor_z - params.z0 > params.foundation_m + 0.4 {
                let (pv0, pv1) = params.band_v(params.band_k);
                let z_fnd = base_floor_z - 0.3;
                emit_wall_quad(
                    mesh, pa, pb, za, z_fnd, [[0.0, pv0], [0.5, pv0], [0.5, pv1], [0.0, pv1]],
                    params.mat_facade, lut, params, z_ground, false, s0, s1, edge_len, 1.0, 1.0,
                );
                za = z_fnd;
            }

            // Decide which floor & bay range gets a balcony (1-2 bays wide on floors 1..floors-1)
            let mut balcony_plan: Vec<(i64, i64, i64)> = Vec::new(); // (floor, bay_start, bay_end_excl)
            if params.floors >= 2 && nb >= 1 && params.gf_mode != GfMode::Hall && !params.shop {
                if nb >= 2 {
                    for f in 1..params.floors {
                        if py_hash01_fints(params.seed, &[edge_idx as i64, f, 99]) < 0.32 {
                            let width_bays = if nb >= 3 && py_hash01_fints(params.seed, &[edge_idx as i64, f, 100]) < 0.45 {
                                2
                            } else {
                                1
                            };
                            let max_start = nb - width_bays;
                            let b0 = (py_hash01_fints(params.seed, &[edge_idx as i64, f, 101]) * (max_start + 1) as f64)
                                .trunc() as i64;
                            let b0 = b0.clamp(0, max_start);
                            balcony_plan.push((f, b0, b0 + width_bays));
                        }
                    }
                }
                if balcony_plan.is_empty() && params.door_edge >= 0 && edge_idx as i64 == params.door_edge {
                    let b0 = ((params.door_pos / bay_w).trunc() as i64).clamp(0, nb - 1);
                    balcony_plan.push((1, b0, b0 + 1));
                }
            }

            for f in 0..params.floors {
                let zb = if f == params.floors - 1 {
                    params.z_eave
                } else {
                    base_floor_z + (f + 1) as f64 * params.floor_h
                };
                // Zone 1b: Shopfront ground floor
                let is_shop_f = f == 0 && params.is_shop_edge(edge_idx);
                if is_shop_f {
                    let mat_s = params.mat_shop.unwrap_or(params.mat_facade);
                    emit_shopfront_ground_floor(
                        mesh, pa, pb, dir, out, span_len, za, zb, z_ground, s0, s1, edge_len, mat_s, mat_trim, lut,
                        params,
                    );
                    if params.floors >= 2 && params.cornice_style != CorniceStyle::None {
                        emit_belt_cornice(
                            mesh, pa, pb, out, zb, true, mat_trim, lut, params, z_ground, s0, s1, edge_len,
                        );
                    }
                    za = zb;
                    continue;
                }

                // Door bay on floor 0 only for raised_residential (not hall)
                let mut door_bay: i64 = -1;
                if f == 0 && params.gf_mode == GfMode::RaisedResidential && params.door_edge == edge_idx as i64 {
                    let rel = (params.door_pos - s0) / span_len;
                    if (0.0..=1.0).contains(&rel) {
                        door_bay = ((rel * nb as f64).trunc() as i64).clamp(0, nb - 1);
                    }
                }

                // Emit any balconies on this floor
                for &(bf, b0, b1) in &balcony_plan {
                    if bf == f {
                        let ba = [pa[0] + dir[0] * (b0 as f64 * bay_w), pa[1] + dir[1] * (b0 as f64 * bay_w)];
                        let bb = [pa[0] + dir[0] * (b1 as f64 * bay_w), pa[1] + dir[1] * (b1 as f64 * bay_w)];
                        emit_balcony(mesh, ba, bb, out, za, params.mat_balcony, mat_trim, lut, alpha);
                    }
                }

                for k in 0..nb {
                    let bs0 = k as f64 * bay_w;
                    let bs1 = (k + 1) as f64 * bay_w;
                    let bpa = [pa[0] + dir[0] * bs0, pa[1] + dir[1] * bs0];
                    let bpb = [pa[0] + dir[0] * bs1, pa[1] + dir[1] * bs1];
                    let behind_balcony = balcony_plan.iter().any(|&(bf, b0, b1)| bf == f && k >= b0 && k < b1);
                    let under_balcony = balcony_plan.iter().any(|&(bf, b0, b1)| bf == f + 1 && k >= b0 && k < b1);
                    let bal_ao = if under_balcony { BALCONY_UNDERSIDE_AO } else { 1.0 };

                    if k == door_bay {
                        let z_d0 = za.max(z_ground - 0.05);
                        let z_d1 = (z_d0 + 2.25).min(zb - 0.15);
                        if z_d1 > z_d0 + 1.0 {
                            let open_w = 1.15f64.min(bay_w - 0.35);
                            let door_leaf_mat = Mat { idx: mat_trim.idx, rgba: [84, 62, 48, 255] };
                            emit_recessed_bay(
                                mesh, bpa, bpb, dir, out, bay_w, za, zb,
                                open_w, z_d0, z_d1, DOOR_NICHE_M, false,
                                win_uv, params.mat_facade, door_leaf_mat, mat_trim,
                                lut, params, z_ground, s0 + bs0, edge_len, bal_ao,
                            );
                            emit_door_frame_and_canopy(
                                mesh, bpa, dir, out, bay_w, open_w, z_d1, zb, mat_trim, lut, alpha,
                            );
                            continue;
                        }
                    }

                    if behind_balcony {
                        // Full-height balcony door
                        let z_d0 = za + 0.05;
                        let z_d1 = (za + params.win_sill + arch_win_h).min(zb - 0.15);
                        if z_d1 > z_d0 + 1.0 {
                            emit_recessed_bay(
                                mesh, bpa, bpb, dir, out, bay_w, za, zb,
                                arch_win_w.min(bay_w - 0.35), z_d0, z_d1, recess_depth, false,
                                win_uv, params.mat_facade, mat_trim, mat_trim,
                                lut, params, z_ground, s0 + bs0, edge_len, bal_ao,
                            );
                            continue;
                        }
                    }

                    let mut z_w0 = za + params.win_sill;
                    if f == 0 && params.gf_mode == GfMode::RaisedResidential {
                        z_w0 = z_w0.max(z_sockel + 0.25);
                    }
                    let z_w1 = (z_w0 + arch_win_h).min(zb - 0.15);
                    if !params.windows_false && z_w1 > z_w0 + 0.4 && bay_w >= 1.2 {
                        let open_w = arch_win_w.min(bay_w - 0.35);
                        emit_recessed_bay(
                            mesh, bpa, bpb, dir, out, bay_w, za, zb,
                            open_w, z_w0, z_w1, recess_depth, true,
                            win_uv, params.mat_facade, mat_trim, mat_trim,
                            lut, params, z_ground, s0 + bs0, edge_len, bal_ao,
                        );
                        if f >= 1 && params.archetype != Archetype::CommercialHall {
                            emit_window_header(
                                mesh, bpa, dir, out, bay_w, open_w, z_w1, zb, mat_trim, lut, alpha,
                            );
                        }
                    } else {
                        emit_wall_quad(
                            mesh, bpa, bpb, za, zb, UV_PLAIN, params.mat_facade, lut, params, z_ground, false,
                            s0 + bs0, s0 + bs1, edge_len, 1.0, bal_ao,
                        );
                    }
                }
                // Zone 2: Horizontal belt cornice (Gurtgesims) between Zone 1b and Zone 2
                if f == 0 && params.floors >= 2 && params.cornice_style != CorniceStyle::None {
                    emit_belt_cornice(
                        mesh, pa, pb, out, zb, true, mat_trim, lut, params, z_ground, s0, s1, edge_len,
                    );
                }
                za = zb;
            }
            // Zone 3: Profiled eave frieze (Traufe) at z_eave - 0.35 .. z_eave
            emit_eave_frieze(mesh, pa, pb, out, params.z_eave, mat_trim, lut, params, s0, s1, edge_len);
        }
    }
}

/// Core Rust LOD1 (`lite=True`) emitter: party-wall culling + top/bottom linear-light AO (`0` extra verts).
pub fn emit_building_walls_lod1_rs(
    mesh: &mut BldMesh,
    ring: &[[f64; 2]],
    edge_classes: &[EdgeClass],
    params: &FacadeParams,
) {
    let n = ring.len();
    if n < 3 {
        return;
    }
    let lut = SrgbLut::global();
    let z_ground = 0.5 * (params.gmin + params.gmax);

    for i in 0..n {
        let cls = edge_classes.get(i).copied().unwrap_or(EdgeClass::Free);
        if cls == EdgeClass::PartyOccluded {
            continue;
        }
        let a = ring[i];
        let b = ring[(i + 1) % n];
        let l = py_hypot(b[0] - a[0], b[1] - a[1]);
        if l < 0.05 {
            continue;
        }
        if cls == EdgeClass::PartyExposedAbove || params.plain || params.is_wall_plain {
            let u1 = l / params.siding_uv_m.max(0.5);
            let uv = if cls == EdgeClass::PartyExposedAbove {
                UV_PLAIN
            } else {
                [
                    [0.0, params.z0 / params.siding_uv_m.max(0.5)],
                    [u1, params.z0 / params.siding_uv_m.max(0.5)],
                    [u1, params.z_eave / params.siding_uv_m.max(0.5)],
                    [0.0, params.z_eave / params.siding_uv_m.max(0.5)],
                ]
            };
            emit_wall_quad(
                mesh, a, b, params.z0, params.z_eave, uv, params.mat_facade, lut, params, z_ground, false, 0.0, l, l,
                1.0, 1.0,
            );
            continue;
        }

        let base = params.z_eave - params.floors as f64 * params.floor_h;
        let mut za = params.z0;
        if base - params.z0 > params.foundation_m + 0.4 {
            let (pv0, pv1) = params.band_v(params.band_k);
            let z_fnd = base - 0.3;
            emit_wall_quad(
                mesh, a, b, za, z_fnd, [[0.0, pv0], [0.5, pv0], [0.5, pv1], [0.0, pv1]],
                params.mat_facade, lut, params, z_ground, false, 0.0, l, l, 1.0, 1.0,
            );
            za = z_fnd;
        }
        let bay = params.tile_px_m / params.bpt.max(1) as f64;
        let nb = (l / bay).round_ties_even().max(1.0);
        let u1 = nb / params.bpt.max(1) as f64;
        for f in 0..params.floors {
            let zb = if f == params.floors - 1 {
                params.z_eave
            } else {
                base + (f + 1) as f64 * params.floor_h
            };
            let is_shop_f = f == 0 && params.is_shop_edge(i);
            let (mat, bk) = if is_shop_f {
                (params.mat_shop.unwrap_or(params.mat_facade), params.shop_k)
            } else {
                (params.mat_facade, params.band_k)
            };
            let (v0, v1) = params.band_v(bk);
            emit_wall_quad(
                mesh, a, b, za, zb, [[0.0, v0], [u1, v0], [u1, v1], [0.0, v1]],
                mat, lut, params, z_ground, is_shop_f, 0.0, l, l, 1.0, 1.0,
            );
            za = zb;
        }
    }
}

fn parse_mat(o: &Bound<'_, PyAny>) -> PyResult<Mat> {
    let idx: i64 = o.get_item(0)?.extract()?;
    let c = o.get_item(1)?;
    if c.len()? != 4 {
        return Err(PyValueError::new_err("mat rgba must have 4 elements"));
    }
    let mut rgba = [0u8; 4];
    for (k, slot) in rgba.iter_mut().enumerate() {
        let v: i64 = c.get_item(k)?.extract()?;
        *slot = v.clamp(0, 255) as u8;
    }
    Ok(Mat { idx, rgba })
}

/// PyO3 LOD0 3D facade wall emitter.
#[pyfunction]
#[pyo3(signature = (
    mesh, ring, z0, gmin, gmax, z_eave, floors, floor_h, min_h,
    is_wall_plain, plain, is_curtain_wall, band_k, bpt, good,
    shop, shop_edges, street_edges, front_edge, door_edge, door_pos,
    roof_flat, seed, windows_false, lite, interior_subtype,
    consts, win_uv, mat_facade, mat_shop, mat_trim, mat_balcony,
    edge_classes=Vec::new(), edge_spans=Vec::new(),
    archetype=None, gf_mode=None, plinth_h=None, cornice_style=None,
    plinth_rgb=None, trim_rgb=None
))]
#[allow(clippy::too_many_arguments)]
pub fn emit_building_walls_3d(
    mesh: &Bound<'_, BldMesh>,
    ring: PyReadonlyArray2<'_, f64>,
    z0: f64,
    gmin: f64,
    gmax: f64,
    z_eave: f64,
    floors: i64,
    floor_h: f64,
    min_h: f64,
    is_wall_plain: bool,
    plain: bool,
    is_curtain_wall: bool,
    band_k: i64,
    bpt: i64,
    good: Vec<i64>,
    shop: bool,
    shop_edges: Vec<i64>,
    street_edges: Vec<i64>,
    front_edge: i64,
    door_edge: i64,
    door_pos: f64,
    roof_flat: bool,
    seed: f64,
    windows_false: bool,
    lite: bool,
    interior_subtype: u8,
    consts: Vec<f64>,
    win_uv: Vec<f64>,
    mat_facade: &Bound<'_, PyAny>,
    mat_shop: Option<&Bound<'_, PyAny>>,
    mat_trim: &Bound<'_, PyAny>,
    mat_balcony: &Bound<'_, PyAny>,
    edge_classes: Vec<u8>,
    edge_spans: Vec<(usize, f64, f64, u8, f64)>,
    archetype: Option<String>,
    gf_mode: Option<String>,
    plinth_h: Option<f64>,
    cornice_style: Option<String>,
    plinth_rgb: Option<[u8; 3]>,
    trim_rgb: Option<[u8; 3]>,
) -> PyResult<()> {
    if consts.len() < 12 {
        return Err(PyValueError::new_err("emit_building_walls_3d: consts needs >= 12 elements"));
    }
    if win_uv.len() != 4 {
        return Err(PyValueError::new_err("emit_building_walls_3d: win_uv needs 4 elements"));
    }
    let arr = ring.as_array();
    if arr.ncols() < 2 {
        return Err(PyValueError::new_err("emit_building_walls_3d: ring must have >= 2 columns"));
    }
    let pts: Vec<[f64; 2]> = arr.rows().into_iter().map(|r| [r[0], r[1]]).collect();
    let arch = Archetype::from_opt(archetype.as_deref());
    let gf = GfMode::from_opt(gf_mode.as_deref(), shop, is_wall_plain, plain);
    let resolved_plinth_h = plinth_h
        .unwrap_or(if matches!(gf, GfMode::Shopfront | GfMode::Hall) { 0.0 } else { SOCKEL_H_M })
        .max(0.0);
    let resolved_cornice = CorniceStyle::from_opt(cornice_style.as_deref(), arch);
    let params = FacadeParams {
        z0,
        gmin,
        gmax,
        z_eave,
        floors,
        floor_h,
        min_h,
        is_wall_plain,
        plain,
        is_curtain_wall,
        band_k,
        bpt,
        good,
        shop,
        shop_edges,
        street_edges,
        front_edge,
        door_edge,
        door_pos,
        roof_flat,
        seed,
        windows_false,
        lite,
        interior_subtype,
        bld_seed_5bit: seed_5bit_from_f64(seed),
        siding_uv_m: consts[0],
        tile_px_m: consts[1],
        foundation_m: consts[2],
        bands: consts[3],
        shop_k: consts[4] as i64,
        shop_bpt: consts[5] as i64,
        door_gap_m: consts[6],
        plain_strip: consts[7],
        gf_shop_m: consts[8],
        win_w: consts[9],
        win_h: consts[10],
        win_sill: consts[11],
        win_uv: [win_uv[0], win_uv[1], win_uv[2], win_uv[3]],
        mat_facade: parse_mat(mat_facade)?,
        mat_shop: mat_shop.map(parse_mat).transpose()?,
        mat_trim: parse_mat(mat_trim)?,
        mat_balcony: parse_mat(mat_balcony)?,
        archetype: arch,
        gf_mode: gf,
        plinth_h: resolved_plinth_h,
        cornice_style: resolved_cornice,
        plinth_rgb,
        trim_rgb,
    };

    let mut spans_per_edge: Vec<Vec<EdgeSpan>> = vec![Vec::new(); pts.len()];
    for (ei, c) in edge_classes.iter().enumerate() {
        if ei < spans_per_edge.len() {
            spans_per_edge[ei].push(EdgeSpan {
                t0: 0.0,
                t1: 1.0,
                class: EdgeClass::from_u8(*c),
                z_neighbor: z0,
            });
        }
    }
    for (ei, t0, t1, c, zn) in edge_spans {
        if ei < spans_per_edge.len() {
            spans_per_edge[ei].push(EdgeSpan {
                t0,
                t1,
                class: EdgeClass::from_u8(c),
                z_neighbor: zn,
            });
        }
    }

    let mut bm = mesh.borrow_mut();
    if lite {
        let classes: Vec<EdgeClass> = (0..pts.len())
            .map(|i| {
                spans_per_edge
                    .get(i)
                    .and_then(|v| v.first())
                    .map(|s| s.class)
                    .unwrap_or(EdgeClass::Free)
            })
            .collect();
        emit_building_walls_lod1_rs(&mut bm, &pts, &classes, &params);
    } else {
        emit_building_walls_3d_rs(&mut bm, &pts, &spans_per_edge, &params);
    }
    Ok(())
}

/// Stamp `vcol.a = (interior_subtype << 5) | bld_seed_5bit` on a range of vertices in `BldMesh`.
#[pyfunction]
pub fn stamp_bld_vcol_alpha(
    mesh: &Bound<'_, BldMesh>,
    start_vert: usize,
    end_vert: usize,
    interior_subtype: u8,
    seed: f64,
) {
    let alpha = encode_vcol_alpha(interior_subtype, seed_5bit_from_f64(seed));
    mesh.borrow_mut().set_alpha_range_rs(start_vert, end_vert, alpha);
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(emit_building_walls_3d, m)?)?;
    m.add_function(wrap_pyfunction!(stamp_bld_vcol_alpha, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_params() -> FacadeParams {
        FacadeParams {
            z0: -0.5,
            gmin: 0.0,
            gmax: 0.0,
            z_eave: 9.5,
            floors: 3,
            floor_h: 3.1,
            min_h: 0.0,
            is_wall_plain: false,
            plain: false,
            is_curtain_wall: false,
            band_k: 2,
            bpt: 8,
            good: vec![0, 1, 2],
            shop: false,
            shop_edges: vec![],
            street_edges: vec![0],
            front_edge: 0,
            door_edge: 0,
            door_pos: 2.0,
            roof_flat: true,
            seed: 42.0,
            windows_false: false,
            lite: false,
            interior_subtype: 3,
            bld_seed_5bit: 17,
            siding_uv_m: 3.0,
            tile_px_m: 24.0,
            foundation_m: 0.5,
            bands: 4.0,
            shop_k: 0,
            shop_bpt: 4,
            door_gap_m: 0.75,
            plain_strip: 0.3,
            gf_shop_m: 3.6,
            win_w: 1.05,
            win_h: 1.75,
            win_sill: 0.85,
            win_uv: [0.05, 0.15, 0.25, 0.45],
            mat_facade: Mat { idx: 0, rgba: [210, 200, 190, 255] },
            mat_shop: Some(Mat { idx: 1, rgba: [180, 180, 185, 255] }),
            mat_trim: Mat { idx: 2, rgba: [235, 235, 235, 255] },
            mat_balcony: Mat { idx: 3, rgba: [195, 195, 200, 255] },
            archetype: Archetype::ModernPlaster,
            gf_mode: GfMode::RaisedResidential,
            plinth_h: SOCKEL_H_M,
            cornice_style: CorniceStyle::Simple,
            plinth_rgb: None,
            trim_rgb: None,
        }
    }

    #[test]
    fn test_vcol_alpha_encoding_all_seeds_nonzero() {
        for sub in 0u8..=7 {
            for seed in 0u8..=35 {
                let a = encode_vcol_alpha(sub, seed);
                let dec_sub = a >> 5;
                let dec_seed = a & 0x1F;
                assert_eq!(dec_sub, sub);
                assert!(dec_seed >= 1 && dec_seed <= 31);
            }
        }
        assert_ne!(seed_5bit_from_f64(0.0), 0);
        assert_ne!(seed_5bit_from_f64(12345.678), 0);
    }

    #[test]
    fn test_srgb_lut_roundtrip_and_ao_factors() {
        let lut = SrgbLut::global();
        for c in 0u8..=255 {
            let lin = lut.srgb_to_linear(c);
            let back = lut.linear_to_srgb(lin);
            assert_eq!(c, back, "LUT roundtrip failed at {c}");
        }
        let ao = AoFactors {
            ground: ao_ground(0.0, 0.0, false),
            eave: ao_eave(9.5, 9.5, true),
            corner: ao_corner(0.0, 10.0),
            balcony: BALCONY_UNDERSIDE_AO,
            cavity: 0.72,
        };
        assert!(ao.total() < 0.5);
        let baked = lut.bake_rgba([200, 200, 200, 255], ao.total(), encode_vcol_alpha(5, 9));
        assert!(baked[0] < 200);
        assert_eq!(baked[3], (5 << 5) | 9);
    }

    #[test]
    fn test_party_occluded_skipped_and_brandwand_emitted() {
        let ring = [[0.0, 0.0], [10.0, 0.0], [10.0, 8.0], [0.0, 8.0]];
        let p = test_params();

        let mut bm_occ = BldMesh::default();
        let spans_occ = vec![
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
        ];
        emit_building_walls_3d_rs(&mut bm_occ, &ring, &spans_occ, &p);
        assert_eq!(bm_occ.vert_count(), 0, "all-occluded building must emit 0 vertices");

        let mut bm_bw = BldMesh::default();
        let spans_bw = vec![
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyExposedAbove, z_neighbor: 4.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::PartyOccluded, z_neighbor: 10.0 }],
        ];
        emit_building_walls_3d_rs(&mut bm_bw, &ring, &spans_bw, &p);
        assert_eq!(bm_bw.vert_count(), 4, "Brandwand must emit exactly 1 plain quad (4 verts)");
    }

    #[test]
    fn test_plinth_recesses_and_balconies_lod0() {
        let ring = [[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]];
        let mut p = test_params();
        // Find a seed that triggers at least one balcony on edge 0
        p.seed = 7.0;
        p.bld_seed_5bit = seed_5bit_from_f64(7.0);
        let spans = vec![
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
        ];
        let mut bm = BldMesh::default();
        emit_building_walls_3d_rs(&mut bm, &ring, &spans, &p);
        // Must have more than a flat box (plinth + recessed windows + door niche)
        assert!(bm.vert_count() > 40, "LOD0 3D facade should emit plinth + recessed bays, got {}", bm.vert_count());

        // Check every vertex has vcol.a == (3 << 5) | seed
        let expected_a = p.vcol_alpha();
        let cols = bm.colours_slice();
        assert_eq!(cols.len(), bm.vert_count() * 4);
        for rgba in cols.chunks_exact(4) {
            assert_eq!(rgba[3], expected_a, "every vertex must encode vcol.a");
        }
        // Verify plinth projects +0.035 m in -Y on edge 0 (out = [0, -1])
        let pos_min_y = bm
            .positions_slice()
            .chunks_exact(3)
            .map(|xyz| xyz[1])
            .fold(f64::INFINITY, f64::min);
        assert!(pos_min_y <= -0.034, "expected +0.035 m plinth outward projection on edge 0, min_y={pos_min_y}");

        // Verify explicit balcony underside AO (0.68) on emit_balcony
        let mut bm_bal = BldMesh::default();
        emit_balcony(
            &mut bm_bal,
            [2.0, 0.0],
            [6.0, 0.0],
            [0.0, -1.0],
            3.1,
            p.mat_balcony,
            p.mat_trim,
            SrgbLut::global(),
            expected_a,
        );
        assert!(bm_bal.vert_count() >= 36, "balcony slab + railing should emit >= 36 verts");
        // Slab underside is the 2nd quad (verts 4..8), darkened by BALCONY_UNDERSIDE_AO (0.68)
        let lut = SrgbLut::global();
        let expected_under = lut.bake_rgba(p.mat_balcony.rgba, BALCONY_UNDERSIDE_AO, expected_a);
        assert_eq!(&bm_bal.colours_slice()[16..20], &expected_under);
    }

    #[test]
    fn test_lod1_party_wall_culling_and_zero_extra_verts() {
        let ring = [[0.0, 0.0], [10.0, 0.0], [10.0, 8.0], [0.0, 8.0]];
        let mut p = test_params();
        p.lite = true;
        let mut bm_full = BldMesh::default();
        emit_building_walls_lod1_rs(&mut bm_full, &ring, &[EdgeClass::Free; 4], &p);

        let mut bm_culled = BldMesh::default();
        emit_building_walls_lod1_rs(
            &mut bm_culled,
            &ring,
            &[EdgeClass::Free, EdgeClass::PartyOccluded, EdgeClass::Free, EdgeClass::PartyOccluded],
            &p,
        );
        assert_eq!(bm_culled.vert_count() * 2, bm_full.vert_count());
    }

    #[test]
    fn test_3zone_geometry_plinth_belt_eave_and_modes() {
        let ring = [[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]];
        let spans = vec![
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
        ];

        // 1) Raised residential: +0.035m plinth, 0.30m door niche + canopy (0.85m), +0.04m belt cornice, eave frieze
        let mut p_res = test_params();
        p_res.archetype = Archetype::Gruenderzeit;
        p_res.gf_mode = GfMode::RaisedResidential;
        p_res.cornice_style = CorniceStyle::Profiled;
        let mut bm_res = BldMesh::default();
        emit_building_walls_3d_rs(&mut bm_res, &ring, &spans, &p_res);
        let pos_res = bm_res.positions_slice();
        let has_plinth = pos_res.chunks_exact(3).any(|xyz| (xyz[1] + PLINTH_OUT_M).abs() < 1e-4);
        let has_belt_or_eave = pos_res.chunks_exact(3).any(|xyz| (xyz[1] + BELT_CORNICE_OUT_M).abs() < 1e-4);
        let has_canopy = pos_res.chunks_exact(3).any(|xyz| (xyz[1] + CANOPY_PROJ_M).abs() < 1e-4);
        let has_door_niche = pos_res.chunks_exact(3).any(|xyz| (xyz[1] - DOOR_NICHE_M).abs() < 1e-4);
        assert!(has_plinth, "raised_residential must emit +0.035m plinth");
        assert!(has_belt_or_eave, "must emit +0.04m belt cornice / eave frieze");
        assert!(has_canopy, "raised_residential must emit entry canopy (Vordach)");
        assert!(has_door_niche, "raised_residential must emit 0.30m door niche");

        // 2) Shopfront mode: no residential door canopy, uses shop_vcol_alpha on ground floor
        let mut p_shop = test_params();
        p_shop.shop = true;
        p_shop.gf_mode = GfMode::Shopfront;
        p_shop.plinth_h = 0.0;
        let mut bm_shop = BldMesh::default();
        emit_building_walls_3d_rs(&mut bm_shop, &ring, &spans, &p_shop);
        let pos_shop = bm_shop.positions_slice();
        let has_shop_canopy = pos_shop.chunks_exact(3).any(|xyz| (xyz[1] + CANOPY_PROJ_M).abs() < 1e-4);
        assert!(!has_shop_canopy, "shopfront must not emit residential door canopy");
        let expected_shop_a = p_shop.shop_vcol_alpha();
        assert!(
            bm_shop.colours_slice().chunks_exact(4).any(|rgba| rgba[3] == expected_shop_a),
            "shopfront must encode shop_vcol_alpha for HLSL retail/bakery/cafe interiors"
        );

        // 3) Hall mode: no residential door niche or canopy
        let mut p_hall = test_params();
        p_hall.archetype = Archetype::CommercialHall;
        p_hall.gf_mode = GfMode::Hall;
        p_hall.plinth_h = 0.0;
        let mut bm_hall = BldMesh::default();
        emit_building_walls_3d_rs(&mut bm_hall, &ring, &spans, &p_hall);
        let pos_hall = bm_hall.positions_slice();
        let has_hall_niche = pos_hall.chunks_exact(3).any(|xyz| (xyz[1] - DOOR_NICHE_M).abs() < 1e-4);
        assert!(!has_hall_niche, "hall mode must not emit residential door niche");
    }

    #[test]
    fn test_3zone_uv_bounds_and_vertex_budget() {
        // Verify all trim/plinth/fascia UV bands are finite and within [0.0, 1.0]
        for uv_band in [UV_PLAIN, UV_PLINTH_BAND, UV_TRIM_BAND, UV_FASCIA_BAND] {
            for [u, v] in uv_band {
                assert!(u.is_finite() && v.is_finite(), "UV must be finite");
                assert!((0.0..=1.0).contains(&u) && (0.0..=1.0).contains(&v), "UV out of [0,1]: ({u}, {v})");
            }
        }

        // Verify belt cornice underside AO <= 0.78
        assert!(BELT_CORNICE_AO <= 0.78);

        // Vertex budget check: 3-zone LOD0 vs baseline (without cornice/headers/canopy/grilles) <= +20%
        let ring = [[0.0, 0.0], [12.0, 0.0], [12.0, 10.0], [0.0, 10.0]];
        let spans = vec![
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
            vec![EdgeSpan { t0: 0.0, t1: 1.0, class: EdgeClass::Free, z_neighbor: -0.5 }],
        ];
        let p = test_params();
        let mut bm = BldMesh::default();
        emit_building_walls_3d_rs(&mut bm, &ring, &spans, &p);
        let baseline_verts = 676usize;
        let max_budget = (baseline_verts as f64 * 1.20) as usize;
        assert!(
            bm.vert_count() <= max_budget,
            "LOD0 3-zone vertex count {} exceeded +20% budget ({max_budget})",
            bm.vert_count()
        );
    }
}
