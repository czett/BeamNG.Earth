//! LoD2 3D roof mesh builder: closes stepped gables watertight down to `z_eave`,
//! projects free eaves overhangs (`0.35–0.60 m`), and emits darkened soffits and fascia boards.

use crate::dm::Dm;
use numpy::{IntoPyArray, PyArray1, PyArray2};
use pyo3::prelude::*;
use std::collections::BTreeMap;

pub const SHARED_EDGE_TOL_M: f64 = 0.06;
pub const EAVE_Z_TOL_M: f64 = 0.25;
pub const OVERHANG_MIN_M: f64 = 0.35;
pub const OVERHANG_MAX_M: f64 = 0.60;
pub const DEFAULT_FASCIA_H_M: f64 = 0.18;
pub const SOFFIT_AO: f32 = 0.55;
pub const FASCIA_AO: f32 = 0.85;
pub const GABLE_CLOSURE_AO: f32 = 0.95;

pub const KIND_ROOF: u8 = 0;
pub const KIND_SOFFIT: u8 = 1;
pub const KIND_FASCIA: u8 = 2;
pub const KIND_GABLE_CLOSURE: u8 = 3;

#[derive(Clone, Debug)]
pub struct Lod2RoofMesh {
    /// Flattened triangles: 9 f64 per triangle [x0,y0,z0, x1,y1,z1, x2,y2,z2]
    pub tris: Vec<[f64; 9]>,
    /// Per-triangle slope (gx, gy)
    pub grads: Vec<[f64; 2]>,
    /// Per-triangle part kind: 0=roof, 1=soffit, 2=fascia, 3=gable_closure
    pub kinds: Vec<u8>,
    /// Per-triangle AO multiplier
    pub ao: Vec<f32>,
}

type P3 = (f64, f64, f64);

fn quant_pt(p: P3) -> (i64, i64, i64) {
    // 2 cm quantization for deterministic edge-matching
    (
        (p.0 * 50.0).round() as i64,
        (p.1 * 50.0).round() as i64,
        (p.2 * 50.0).round() as i64,
    )
}

fn face_normal(poly: &[P3]) -> (f64, f64, f64) {
    if poly.len() < 3 {
        return (0.0, 0.0, 1.0);
    }
    let mut nx = 0.0;
    let mut ny = 0.0;
    let mut nz = 0.0;
    let n = poly.len();
    for i in 0..n {
        let a = poly[i];
        let b = poly[(i + 1) % n];
        nx += (a.1 - b.1) * (a.2 + b.2);
        ny += (a.2 - b.2) * (a.0 + b.0);
        nz += (a.0 - b.0) * (a.1 + b.1);
    }
    let len = (nx * nx + ny * ny + nz * nz).sqrt();
    if len < 1e-12 {
        (0.0, 0.0, 1.0)
    } else {
        (nx / len, ny / len, nz / len)
    }
}

fn tri_grad(a: P3, b: P3, c: P3) -> [f64; 2] {
    let (ux, uy, uz) = (b.0 - a.0, b.1 - a.1, b.2 - a.2);
    let (vx, vy, vz) = (c.0 - a.0, c.1 - a.1, c.2 - a.2);
    let nz = ux * vy - uy * vx;
    if nz.abs() < 1e-9 {
        return [0.0, 0.0];
    }
    [-(uy * vz - uz * vy) / nz, -(uz * vx - ux * vz) / nz]
}

fn push_tri(mesh: &mut Lod2RoofMesh, a: P3, b: P3, c: P3, kind: u8, ao: f32) {
    let (ux, uy, uz) = (b.0 - a.0, b.1 - a.1, b.2 - a.2);
    let (vx, vy, vz) = (c.0 - a.0, c.1 - a.1, c.2 - a.2);
    let cx = uy * vz - uz * vy;
    let cy = uz * vx - ux * vz;
    let cz = ux * vy - uy * vx;
    if (cx * cx + cy * cy + cz * cz).sqrt() < 1e-8 {
        return;
    }
    mesh.tris.push([a.0, a.1, a.2, b.0, b.1, b.2, c.0, c.1, c.2]);
    mesh.grads.push(tri_grad(a, b, c));
    mesh.kinds.push(kind);
    mesh.ao.push(ao);
}

fn push_quad(mesh: &mut Lod2RoofMesh, a: P3, b: P3, c: P3, d: P3, kind: u8, ao: f32) {
    push_tri(mesh, a, b, c, kind, ao);
    push_tri(mesh, a, c, d, kind, ao);
}

fn ear_clip_3d(poly: &[P3]) -> Vec<[usize; 3]> {
    let n = poly.len();
    if n < 3 {
        return Vec::new();
    }
    if n == 3 {
        return vec![[0, 1, 2]];
    }
    // Project onto XY (roof faces are non-vertical)
    let pts2: Vec<(f64, f64)> = poly.iter().map(|p| (p.0, p.1)).collect();
    let area2: f64 = (0..n)
        .map(|i| pts2[i].0 * pts2[(i + 1) % n].1 - pts2[(i + 1) % n].0 * pts2[i].1)
        .sum();
    let ccw = area2 >= 0.0;
    let orient = |a: (f64, f64), b: (f64, f64), c: (f64, f64)| -> f64 {
        let o = (b.0 - a.0) * (c.1 - a.1) - (b.1 - a.1) * (c.0 - a.0);
        if ccw { o } else { -o }
    };

    let mut idx: Vec<usize> = (0..n).collect();
    let mut out = Vec::with_capacity(n - 2);
    let mut guard = 0usize;
    while idx.len() > 3 && guard < 4 * n * n {
        guard += 1;
        let m = idx.len();
        let mut found = false;
        for k in 0..m {
            let (i0, i1, i2) = (idx[(k + m - 1) % m], idx[k], idx[(k + 1) % m]);
            let (pa, pb, pc) = (pts2[i0], pts2[i1], pts2[i2]);
            if orient(pa, pb, pc) <= 1e-10 {
                continue;
            }
            let ear = idx.iter().all(|&j| {
                if j == i0 || j == i1 || j == i2 {
                    return true;
                }
                let q = pts2[j];
                !(orient(pa, pb, q) >= 0.0 && orient(pb, pc, q) >= 0.0 && orient(pc, pa, q) >= 0.0)
            });
            if ear {
                out.push([i0, i1, i2]);
                idx.remove(k);
                found = true;
                break;
            }
        }
        if !found {
            break;
        }
    }
    if idx.len() == 3 {
        out.push([idx[0], idx[1], idx[2]]);
    } else if out.is_empty() {
        // Fallback fan
        for i in 1..n - 1 {
            out.push([0, i, i + 1]);
        }
    }
    out
}

/// Build a watertight LoD2 roof mesh from 3D roof faces.
///
/// - `faces`: list of 3D polygons (each `>= 3` vertices, in tile-local metres).
/// - `face_flags`: optional per-face flags (`bit 0 = sloped`, `bit 1 = flat`). If empty, inferred from face normal.
/// - `z_eave`: eave height (m) down to which stepped gables / open boundary edges are closed watertight.
/// - `overhang_m`: free overhang projection (m). If `> 0.01`, clamped to `[0.35, 0.60]` m; `0.0` disables overhang.
/// - `fascia_h`: fascia board height (m), defaults to `0.18 m` if `<= 0.0`.
pub fn build_lod2_roof(
    faces: &[Vec<P3>],
    face_flags: &[u8],
    z_eave: f64,
    overhang_m: f64,
    fascia_h: f64,
) -> Lod2RoofMesh {
    let mut mesh = Lod2RoofMesh {
        tris: Vec::new(),
        grads: Vec::new(),
        kinds: Vec::new(),
        ao: Vec::new(),
    };
    if faces.is_empty() {
        return mesh;
    }

    let oh = if overhang_m > 0.01 {
        overhang_m.clamp(OVERHANG_MIN_M, OVERHANG_MAX_M)
    } else {
        0.0
    };
    let fh = if fascia_h > 0.01 {
        fascia_h
    } else {
        DEFAULT_FASCIA_H_M
    };

    // Orient all faces upward (nz > 0) and deduplicate consecutive vertices
    let mut clean_faces: Vec<Vec<P3>> = Vec::with_capacity(faces.len());
    let mut is_sloped: Vec<bool> = Vec::with_capacity(faces.len());

    for (fi, f) in faces.iter().enumerate() {
        let mut pts: Vec<P3> = Vec::with_capacity(f.len());
        for &p in f {
            if pts.last().map_or(true, |&l| {
                (l.0 - p.0).abs() > 1e-5 || (l.1 - p.1).abs() > 1e-5 || (l.2 - p.2).abs() > 1e-5
            }) {
                pts.push(p);
            }
        }
        if pts.len() > 1 {
            let first = pts[0];
            let last = pts[pts.len() - 1];
            if (first.0 - last.0).abs() <= 1e-5
                && (first.1 - last.1).abs() <= 1e-5
                && (first.2 - last.2).abs() <= 1e-5
            {
                pts.pop();
            }
        }
        if pts.len() < 3 {
            continue;
        }
        let mut n = face_normal(&pts);
        if n.2 < 0.0 {
            pts.reverse();
            n = (-n.0, -n.1, -n.2);
        }
        if n.2 < 0.10 {
            // Skip nearly-vertical wall slivers in LoD2 roof input
            continue;
        }
        let sloped = if fi < face_flags.len() {
            (face_flags[fi] & 1) != 0 && (face_flags[fi] & 2) == 0
        } else {
            n.2 < 0.995
        };
        clean_faces.push(pts);
        is_sloped.push(sloped);
    }

    // Build directed edge map to detect boundary (unshared) edges
    // Key: (quant(a), quant(b)) -> count; an edge is boundary if its reverse (quant(b), quant(a)) is absent.
    let mut edge_counts: BTreeMap<((i64, i64, i64), (i64, i64, i64)), usize> = BTreeMap::new();
    for f in &clean_faces {
        let m = f.len();
        for i in 0..m {
            let ka = quant_pt(f[i]);
            let kb = quant_pt(f[(i + 1) % m]);
            if ka != kb {
                *edge_counts.entry((ka, kb)).or_insert(0) += 1;
            }
        }
    }

    // Emit roof faces, plus overhang extensions, soffits, fascia, and watertight gable-step closures
    for (fi, f) in clean_faces.iter().enumerate() {
        let tris = ear_clip_3d(f);
        for [i0, i1, i2] in tris {
            push_tri(&mut mesh, f[i0], f[i1], f[i2], KIND_ROOF, 1.0);
        }

        let n = face_normal(f);
        let horiz_len = n.0.dhypot(n.1);
        // Plane slope along outward horizontal normal (n.0, n.1)
        let slope_dz_per_m = if is_sloped[fi] && horiz_len > 1e-4 && n.2 > 0.15 {
            horiz_len / n.2
        } else {
            0.0
        };

        let m = f.len();
        for i in 0..m {
            let a = f[i];
            let b = f[(i + 1) % m];
            let ka = quant_pt(a);
            let kb = quant_pt(b);
            if ka == kb {
                continue;
            }
            let is_boundary = edge_counts.get(&(kb, ka)).copied().unwrap_or(0) == 0;
            if !is_boundary {
                continue;
            }

            let dx = b.0 - a.0;
            let dy = b.1 - a.1;
            let elen = dx.dhypot(dy);
            if elen < 1e-4 {
                continue;
            }

            // Outward horizontal normal for CCW face from above: (dy/elen, -dx/elen)
            let out_n = (dy / elen, -dx / elen);
            let is_level_eave = (a.2 - b.2).abs() <= EAVE_Z_TOL_M && (a.2 - z_eave).abs() <= EAVE_Z_TOL_M + 0.35;

            if oh > 0.01 && is_sloped[fi] && is_level_eave {
                // Project eave outward by `oh` along out_n and down along the roof slope
                let dz = -slope_dz_per_m * oh;
                let a_ov: P3 = (a.0 + out_n.0 * oh, a.1 + out_n.1 * oh, a.2 + dz);
                let b_ov: P3 = (b.0 + out_n.0 * oh, b.1 + out_n.1 * oh, b.2 + dz);

                // Overhang top roof strip
                push_quad(&mut mesh, a, a_ov, b_ov, b, KIND_ROOF, 1.0);

                // Fascia board on outer rim
                let a_bot: P3 = (a_ov.0, a_ov.1, a_ov.2 - fh);
                let b_bot: P3 = (b_ov.0, b_ov.1, b_ov.2 - fh);
                push_quad(&mut mesh, a_bot, b_bot, b_ov, a_ov, KIND_FASCIA, FASCIA_AO);

                // Darkened soffit underneath (facing downward)
                let a_wall_bot: P3 = (a.0, a.1, a_bot.2.min(a.2));
                let b_wall_bot: P3 = (b.0, b.1, b_bot.2.min(b.2));
                push_quad(&mut mesh, a_wall_bot, a_bot, b_bot, b_wall_bot, KIND_SOFFIT, SOFFIT_AO);
            } else if a.2 > z_eave + 0.02 || b.2 > z_eave + 0.02 {
                // Close stepped gable / rake / dormer cheek watertight down to z_eave
                let za = a.2.max(z_eave);
                let zb = b.2.max(z_eave);
                let a0: P3 = (a.0, a.1, z_eave);
                let b0: P3 = (b.0, b.1, z_eave);
                let a1: P3 = (a.0, a.1, za);
                let b1: P3 = (b.0, b.1, zb);
                if (za - z_eave) > 0.01 && (zb - z_eave) > 0.01 {
                    push_quad(&mut mesh, a0, b0, b1, a1, KIND_GABLE_CLOSURE, GABLE_CLOSURE_AO);
                } else if (za - z_eave) > 0.01 {
                    push_tri(&mut mesh, a0, b0, a1, KIND_GABLE_CLOSURE, GABLE_CLOSURE_AO);
                } else if (zb - z_eave) > 0.01 {
                    push_tri(&mut mesh, a0, b0, b1, KIND_GABLE_CLOSURE, GABLE_CLOSURE_AO);
                }
            }
        }
    }

    mesh
}

/// PyO3 binding for `build_lod2_roof`.
///
/// Returns `(tris (m*3, 3), grads (m, 2), kinds (m,), ao (m,))`.
#[pyfunction]
#[allow(clippy::type_complexity)]
pub fn build_lod2_roof_py<'py>(
    py: Python<'py>,
    faces: Vec<Vec<[f64; 3]>>,
    face_flags: Vec<u8>,
    z_eave: f64,
    overhang_m: f64,
    fascia_h: f64,
) -> (
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray1<u8>>,
    Bound<'py, PyArray1<f32>>,
) {
    let f3: Vec<Vec<P3>> = faces
        .into_iter()
        .map(|poly| poly.into_iter().map(|p| (p[0], p[1], p[2])).collect())
        .collect();
    let mesh = py.detach(|| build_lod2_roof(&f3, &face_flags, z_eave, overhang_m, fascia_h));
    let m = mesh.kinds.len();
    let tri_flat: Vec<f64> = mesh.tris.into_iter().flat_map(|t| t.into_iter()).collect();
    let grad_flat: Vec<f64> = mesh.grads.into_iter().flat_map(|g| g.into_iter()).collect();
    (
        numpy::ndarray::Array2::from_shape_vec((m * 3, 3), tri_flat)
            .unwrap()
            .into_pyarray(py),
        numpy::ndarray::Array2::from_shape_vec((m, 2), grad_flat)
            .unwrap()
            .into_pyarray(py),
        numpy::ndarray::Array1::from_vec(mesh.kinds).into_pyarray(py),
        numpy::ndarray::Array1::from_vec(mesh.ao).into_pyarray(py),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn watertight_multi_ridge_roof_closes_gable_steps() {
        // Two intersecting gable wings (L-shaped / multi-ridge) with eave at z=6.0 and ridge at z=10.0
        let f1 = vec![
            (0.0, 0.0, 6.0),
            (10.0, 0.0, 6.0),
            (10.0, 4.0, 10.0),
            (0.0, 4.0, 10.0),
        ];
        let f2 = vec![
            (0.0, 4.0, 10.0),
            (10.0, 4.0, 10.0),
            (10.0, 8.0, 6.0),
            (0.0, 8.0, 6.0),
        ];
        // Stepped cross-wing ridge at x=4..6, y=8..12
        let f3 = vec![
            (2.0, 8.0, 6.0),
            (5.0, 8.0, 9.0),
            (5.0, 12.0, 9.0),
            (2.0, 12.0, 6.0),
        ];
        let f4 = vec![
            (5.0, 8.0, 9.0),
            (8.0, 8.0, 6.0),
            (8.0, 12.0, 6.0),
            (5.0, 12.0, 9.0),
        ];
        let mesh = build_lod2_roof(&[f1, f2, f3, f4], &[1, 1, 1, 1], 6.0, 0.0, 0.18);
        assert!(!mesh.tris.is_empty());
        let closure_count = mesh.kinds.iter().filter(|&&k| k == KIND_GABLE_CLOSURE).count();
        assert!(closure_count >= 4, "expected gable closure triangles, got {closure_count}");
        // Every gable closure vertex should be >= z_eave
        for (i, &k) in mesh.kinds.iter().enumerate() {
            if k == KIND_GABLE_CLOSURE {
                let t = mesh.tris[i];
                assert!(t[2] >= 6.0 - 1e-9 && t[5] >= 6.0 - 1e-9 && t[8] >= 6.0 - 1e-9);
            }
        }
    }

    #[test]
    fn soffits_and_fascia_on_free_overhang() {
        let f1 = vec![
            (0.0, 0.0, 5.0),
            (10.0, 0.0, 5.0),
            (10.0, 4.0, 8.0),
            (0.0, 4.0, 8.0),
        ];
        let f2 = vec![
            (0.0, 4.0, 8.0),
            (10.0, 4.0, 8.0),
            (10.0, 8.0, 5.0),
            (0.0, 8.0, 5.0),
        ];
        let mesh = build_lod2_roof(&[f1, f2], &[1, 1], 5.0, 0.45, 0.18);
        let soffit_tris: Vec<usize> = mesh
            .kinds
            .iter()
            .enumerate()
            .filter_map(|(i, &k)| if k == KIND_SOFFIT { Some(i) } else { None })
            .collect();
        let fascia_tris: Vec<usize> = mesh
            .kinds
            .iter()
            .enumerate()
            .filter_map(|(i, &k)| if k == KIND_FASCIA { Some(i) } else { None })
            .collect();
        assert_eq!(soffit_tris.len(), 4, "expected 2 eave edges * 2 tris = 4 soffit tris");
        assert_eq!(fascia_tris.len(), 4, "expected 2 eave edges * 2 tris = 4 fascia tris");
        for i in soffit_tris {
            assert!(mesh.ao[i] < 0.7, "soffit AO should be darkened, got {}", mesh.ao[i]);
        }
        for i in fascia_tris {
            assert!((mesh.ao[i] - FASCIA_AO).abs() < 1e-6);
        }
        // Check overhang extends beyond y=0 by 0.45 m
        let min_y = mesh
            .tris
            .iter()
            .flat_map(|t| [t[1], t[4], t[7]])
            .fold(f64::INFINITY, f64::min);
        assert!((min_y - (-0.45)).abs() < 1e-6, "expected overhang to y=-0.45, got {min_y}");
    }
}
