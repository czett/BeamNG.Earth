//! Party-wall, narrow-gap, overhang, and corner-AO analysis for building footprints.
//!
//! Uses a deterministic 16 m spatial grid (`BTreeMap`) over the tile's buildings plus a 2.5 m
//! cross-tile halo of neighboring buildings to classify every edge into `WallSpan` segments
//! (`Free`, `PartyOccluded`, `PartyExposedAbove` / Brandwand, `NarrowGap`), compute per-edge
//! roof overhang (`0.0` on party/narrow-gap edges, `free_overhang_m` otherwise), and compute
//! per-corner ambient occlusion (`corner_ao: [f64; 2]`) from reflex corners and adjacent buildings.

use crate::dm::Dm;
use numpy::PyReadonlyArray2;
use pyo3::prelude::*;
use std::collections::{BTreeMap, BTreeSet};

pub const CELL_M: f64 = 16.0;
pub const HALO_M: f64 = 2.5;
pub const PARTY_GAP_M: f64 = 0.15;
pub const NARROW_GAP_M: f64 = 1.25;
pub const PARALLEL_DOT_MIN: f64 = 0.90;
pub const MIN_SPAN_LEN_M: f64 = 0.15;
pub const CORNER_AO_DIST_M: f64 = 1.5;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum WallClass {
    Free = 0,
    PartyOccluded = 1,
    PartyExposedAbove = 2,
    NarrowGap = 3,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct WallSpan {
    pub t0: f64,
    pub t1: f64,
    pub kind: WallClass,
    pub z_top_other: f64,
    pub gap_m: f64,
}

#[derive(Clone, Debug, PartialEq)]
pub struct EdgeAnalysis {
    pub overhang_m: f64,
    pub corner_ao: [f64; 2],
    pub spans: Vec<WallSpan>,
}

#[derive(Clone, Debug)]
pub struct BuildingFootprint {
    pub ring: Vec<(f64, f64)>,
    pub z_base: f64,
    pub z_eave: f64,
    pub z_top: f64,
}

#[derive(Clone, Copy)]
struct Seg {
    a: (f64, f64),
    b: (f64, f64),
    dir: (f64, f64),
    out_n: (f64, f64), // outward normal for CCW ring
    len: f64,
}

fn ring_area2(ring: &[(f64, f64)]) -> f64 {
    let n = ring.len();
    if n < 3 {
        return 0.0;
    }
    (0..n)
        .map(|i| {
            let j = (i + 1) % n;
            ring[i].0 * ring[j].1 - ring[j].0 * ring[i].1
        })
        .sum()
}

fn make_ccw(ring: &[(f64, f64)]) -> Vec<(f64, f64)> {
    let mut r = ring.to_vec();
    if r.len() >= 3 && ring_area2(&r) < 0.0 {
        r.reverse();
    }
    r
}

fn build_segs(ring: &[(f64, f64)]) -> Vec<Seg> {
    let n = ring.len();
    let mut segs = Vec::with_capacity(n);
    for i in 0..n {
        let a = ring[i];
        let b = ring[(i + 1) % n];
        let dx = b.0 - a.0;
        let dy = b.1 - a.1;
        let len = dx.dhypot(dy);
        if len < 1e-6 {
            segs.push(Seg {
                a,
                b,
                dir: (1.0, 0.0),
                out_n: (0.0, -1.0),
                len: 0.0,
            });
        } else {
            let dir = (dx / len, dy / len);
            // For CCW ring, outward normal is (dy/len, -dx/len)
            let out_n = (dir.1, -dir.0);
            segs.push(Seg { a, b, dir, out_n, len });
        }
    }
    segs
}

fn bbox_of_ring(ring: &[(f64, f64)]) -> (f64, f64, f64, f64) {
    let mut min_x = f64::INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    for &(x, y) in ring {
        if x < min_x { min_x = x; }
        if y < min_y { min_y = y; }
        if x > max_x { max_x = x; }
        if y > max_y { max_y = y; }
    }
    (min_x, min_y, max_x, max_y)
}

fn cell_range(min_x: f64, min_y: f64, max_x: f64, max_y: f64, pad: f64) -> (i32, i32, i32, i32) {
    let ix0 = ((min_x - pad) / CELL_M).floor() as i32;
    let iy0 = ((min_y - pad) / CELL_M).floor() as i32;
    let ix1 = ((max_x + pad) / CELL_M).floor() as i32;
    let iy1 = ((max_y + pad) / CELL_M).floor() as i32;
    (ix0, iy0, ix1, iy1)
}

fn point_to_seg_dist(p: (f64, f64), s: &Seg) -> f64 {
    if s.len < 1e-6 {
        return (p.0 - s.a.0).dhypot(p.1 - s.a.1);
    }
    let vx = p.0 - s.a.0;
    let vy = p.1 - s.a.1;
    let u = ((vx * s.dir.0 + vy * s.dir.1) / s.len).clamp(0.0, 1.0);
    let px = s.a.0 + s.dir.0 * (u * s.len);
    let py = s.a.1 + s.dir.1 * (u * s.len);
    (p.0 - px).dhypot(p.1 - py)
}

fn merge_spans(raw: &[(f64, f64, WallClass, f64, f64)], edge_len: f64) -> Vec<WallSpan> {
    if raw.is_empty() || edge_len < 1e-6 {
        return vec![WallSpan {
            t0: 0.0,
            t1: 1.0,
            kind: WallClass::Free,
            z_top_other: 0.0,
            gap_m: 0.0,
        }];
    }
    // Collect sorted breakpoints in [0, 1]
    let mut pts: Vec<f64> = Vec::with_capacity(raw.len() * 2 + 2);
    pts.push(0.0);
    pts.push(1.0);
    for &(t0, t1, _, _, _) in raw {
        pts.push(t0.clamp(0.0, 1.0));
        pts.push(t1.clamp(0.0, 1.0));
    }
    pts.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mut uniq: Vec<f64> = Vec::with_capacity(pts.len());
    for p in pts {
        if uniq.last().map_or(true, |&last| (p - last) > 1e-6) {
            uniq.push(p);
        }
    }
    if uniq.len() < 2 {
        return vec![WallSpan {
            t0: 0.0,
            t1: 1.0,
            kind: WallClass::Free,
            z_top_other: 0.0,
            gap_m: 0.0,
        }];
    }

    // Priority: PartyOccluded (highest) > PartyExposedAbove > NarrowGap > Free
    let rank = |k: WallClass| -> u8 {
        match k {
            WallClass::PartyOccluded => 3,
            WallClass::PartyExposedAbove => 2,
            WallClass::NarrowGap => 1,
            WallClass::Free => 0,
        }
    };

    let mut spans: Vec<WallSpan> = Vec::new();
    for w in uniq.windows(2) {
        let (a, b) = (w[0], w[1]);
        if (b - a) * edge_len < 1e-4 {
            continue;
        }
        let mid = 0.5 * (a + b);
        let mut best_kind = WallClass::Free;
        let mut best_z = 0.0f64;
        let mut best_gap = 0.0f64;
        for &(t0, t1, k, z_other, gap) in raw {
            if mid >= t0 - 1e-7 && mid <= t1 + 1e-7 {
                let rk = rank(k);
                let rb = rank(best_kind);
                if rk > rb || (rk == rb && (z_other > best_z || (z_other == best_z && gap < best_gap))) {
                    best_kind = k;
                    best_z = z_other;
                    best_gap = gap;
                }
            }
        }
        if let Some(last) = spans.last_mut() {
            if last.kind == best_kind
                && (last.z_top_other - best_z).abs() < 0.05
                && (last.gap_m - best_gap).abs() < 0.05
                && (last.t1 - a).abs() < 1e-5
            {
                last.t1 = b;
                continue;
            }
        }
        spans.push(WallSpan {
            t0: a,
            t1: b,
            kind: best_kind,
            z_top_other: best_z,
            gap_m: best_gap,
        });
    }
    if spans.is_empty() {
        spans.push(WallSpan {
            t0: 0.0,
            t1: 1.0,
            kind: WallClass::Free,
            z_top_other: 0.0,
            gap_m: 0.0,
        });
    }
    spans
}

/// Analyze all buildings in a tile against each other and a 2.5 m halo of neighboring-tile buildings.
///
/// `tile_blds`: buildings owned by this tile.
/// `halo_blds`: neighboring buildings within ~2.5 m of the tile (cross-tile occlusion).
/// `free_overhang_m`: nominal roof overhang in metres for free edges (0.0 on party/narrow-gap edges).
///
/// Returns `Vec<Vec<EdgeAnalysis>>` indexed by `[building_idx][edge_idx]`.
pub fn analyze_tile_walls(
    tile_blds: &[BuildingFootprint],
    halo_blds: &[BuildingFootprint],
    free_overhang_m: f64,
) -> Vec<Vec<EdgeAnalysis>> {
    let n_tile = tile_blds.len();
    if n_tile == 0 {
        return Vec::new();
    }
    let n_total = n_tile + halo_blds.len();

    let mut all_rings: Vec<Vec<(f64, f64)>> = Vec::with_capacity(n_total);
    let mut all_segs: Vec<Vec<Seg>> = Vec::with_capacity(n_total);
    let mut all_z: Vec<(f64, f64, f64)> = Vec::with_capacity(n_total);
    let mut grid: BTreeMap<(i32, i32), Vec<usize>> = BTreeMap::new();

    for (idx, b) in tile_blds.iter().chain(halo_blds.iter()).enumerate() {
        let ccw = make_ccw(&b.ring);
        let segs = build_segs(&ccw);
        if ccw.len() >= 3 {
            let (x0, y0, x1, y1) = bbox_of_ring(&ccw);
            let (cx0, cy0, cx1, cy1) = cell_range(x0, y0, x1, y1, HALO_M);
            for ix in cx0..=cx1 {
                for iy in cy0..=cy1 {
                    grid.entry((ix, iy)).or_default().push(idx);
                }
            }
        }
        all_rings.push(ccw);
        all_segs.push(segs);
        all_z.push((b.z_base, b.z_eave, b.z_top));
    }

    let mut result = Vec::with_capacity(n_tile);

    for i in 0..n_tile {
        let ring = &all_rings[i];
        let segs = &all_segs[i];
        let n_edges = segs.len();
        let (_zi_base, zi_eave, _zi_top) = all_z[i];

        if n_edges < 3 {
            result.push(Vec::new());
            continue;
        }

        // Precompute reflex-corner AO for each vertex of building i
        let mut vert_ao = vec![1.0f64; n_edges];
        for v in 0..n_edges {
            let s_prev = &segs[(v + n_edges - 1) % n_edges];
            let s_next = &segs[v];
            if s_prev.len > 1e-6 && s_next.len > 1e-6 {
                // CCW: cross > 0 is convex turn, cross < 0 is reflex (concave) corner
                let cross = s_prev.dir.0 * s_next.dir.1 - s_prev.dir.1 * s_next.dir.0;
                if cross < -0.05 {
                    // Concave corner: darker AO proportional to concavity
                    let dot = (s_prev.dir.0 * s_next.dir.0 + s_prev.dir.1 * s_next.dir.1).clamp(-1.0, 1.0);
                    let turn = dot.dacos(); // 0..pi
                    let ao = (0.85 - 0.15 * (turn / std::f64::consts::PI)).clamp(0.65, 0.85);
                    vert_ao[v] = vert_ao[v].min(ao);
                }
            }
        }

        let mut bld_edges = Vec::with_capacity(n_edges);
        for e in 0..n_edges {
            let s = &segs[e];
            if s.len < 1e-6 {
                bld_edges.push(EdgeAnalysis {
                    overhang_m: 0.0,
                    corner_ao: [vert_ao[e], vert_ao[(e + 1) % n_edges]],
                    spans: vec![WallSpan {
                        t0: 0.0,
                        t1: 1.0,
                        kind: WallClass::Free,
                        z_top_other: 0.0,
                        gap_m: 0.0,
                    }],
                });
                continue;
            }

            let ex0 = s.a.0.min(s.b.0);
            let ey0 = s.a.1.min(s.b.1);
            let ex1 = s.a.0.max(s.b.0);
            let ey1 = s.a.1.max(s.b.1);
            let (cx0, cy0, cx1, cy1) = cell_range(ex0, ey0, ex1, ey1, HALO_M);

            let mut candidates: BTreeSet<usize> = BTreeSet::new();
            for ix in cx0..=cx1 {
                for iy in cy0..=cy1 {
                    if let Some(list) = grid.get(&(ix, iy)) {
                        for &j in list {
                            if j != i {
                                candidates.insert(j);
                            }
                        }
                    }
                }
            }

            let mut raw_spans: Vec<(f64, f64, WallClass, f64, f64)> = Vec::new();
            let mut ao0 = vert_ao[e];
            let mut ao1 = vert_ao[(e + 1) % n_edges];

            for j in candidates {
                let (zj_base, _zj_eave, zj_top) = all_z[j];
                // Skip neighbors completely below our base
                if zj_top <= all_z[i].0 + 0.05 || zj_base >= all_z[i].2 - 0.05 {
                    continue;
                }
                for sj in &all_segs[j] {
                    if sj.len < 1e-6 {
                        continue;
                    }
                    // Adjacent-building corner AO check for both endpoints of edge e
                    let d0 = point_to_seg_dist(s.a, sj);
                    if d0 < CORNER_AO_DIST_M {
                        let f = 0.70 + 0.30 * (d0 / CORNER_AO_DIST_M);
                        ao0 = ao0.min(f);
                    }
                    let d1 = point_to_seg_dist(s.b, sj);
                    if d1 < CORNER_AO_DIST_M {
                        let f = 0.70 + 0.30 * (d1 / CORNER_AO_DIST_M);
                        ao1 = ao1.min(f);
                    }

                    // Check if edges face opposite directions (outward normals oppose)
                    let ndot = s.out_n.0 * sj.out_n.0 + s.out_n.1 * sj.out_n.1;
                    if ndot > -PARALLEL_DOT_MIN {
                        continue;
                    }

                    // Signed perpendicular distance from sj endpoints to edge s along s.out_n
                    let da_perp = (sj.a.0 - s.a.0) * s.out_n.0 + (sj.a.1 - s.a.1) * s.out_n.1;
                    let db_perp = (sj.b.0 - s.a.0) * s.out_n.0 + (sj.b.1 - s.a.1) * s.out_n.1;
                    let gap_perp = 0.5 * (da_perp + db_perp);
                    // Allow slight overlap (-0.25 m) up to NARROW_GAP_M
                    if gap_perp < -0.25 || gap_perp > NARROW_GAP_M {
                        continue;
                    }
                    let gap_m = gap_perp.max(0.0);

                    // Project sj onto edge s parameter t in [0, 1]
                    let ta = ((sj.a.0 - s.a.0) * s.dir.0 + (sj.a.1 - s.a.1) * s.dir.1) / s.len;
                    let tb = ((sj.b.0 - s.a.0) * s.dir.0 + (sj.b.1 - s.a.1) * s.dir.1) / s.len;
                    let t_lo = ta.min(tb).clamp(0.0, 1.0);
                    let t_hi = ta.max(tb).clamp(0.0, 1.0);
                    if (t_hi - t_lo) * s.len < MIN_SPAN_LEN_M {
                        continue;
                    }

                    let kind = if gap_m <= PARTY_GAP_M {
                        if zj_top >= zi_eave - 0.10 {
                            WallClass::PartyOccluded
                        } else {
                            WallClass::PartyExposedAbove
                        }
                    } else {
                        WallClass::NarrowGap
                    };
                    raw_spans.push((t_lo, t_hi, kind, zj_top, gap_m));
                }
            }

            let spans = merge_spans(&raw_spans, s.len);
            let has_occl_or_gap = spans.iter().any(|sp| sp.kind != WallClass::Free);
            let overhang_m = if has_occl_or_gap { 0.0 } else { free_overhang_m };

            let _ = ring;
            bld_edges.push(EdgeAnalysis {
                overhang_m,
                corner_ao: [ao0.clamp(0.5, 1.0), ao1.clamp(0.5, 1.0)],
                spans,
            });
        }
        result.push(bld_edges);
    }

    result
}

/// PyO3 binding for `analyze_tile_walls`.
///
/// - `tile_rings`: list of `(n, 2)` float64 arrays for tile-owned buildings.
/// - `tile_z`: list of `(z_base, z_eave, z_top)` tuples matching `tile_rings`.
/// - `halo_rings`: list of `(n, 2)` float64 arrays for neighboring-tile buildings within 2.5 m.
/// - `halo_z`: list of `(z_base, z_eave, z_top)` tuples matching `halo_rings`.
/// - `free_overhang_m`: nominal overhang (m) for unobstructed edges.
///
/// Returns per-building, per-edge `(overhang_m, [ao0, ao1], [(t0, t1, kind_u8, z_top_other, gap_m)])`.
#[pyfunction]
#[allow(clippy::type_complexity)]
pub fn analyze_tile_walls_py<'py>(
    py: Python<'py>,
    tile_rings: Vec<PyReadonlyArray2<'py, f64>>,
    tile_z: Vec<(f64, f64, f64)>,
    halo_rings: Vec<PyReadonlyArray2<'py, f64>>,
    halo_z: Vec<(f64, f64, f64)>,
    free_overhang_m: f64,
) -> PyResult<Vec<Vec<(f64, [f64; 2], Vec<(f64, f64, u8, f64, f64)>)>>> {
    if tile_rings.len() != tile_z.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "analyze_tile_walls: tile_rings and tile_z length mismatch",
        ));
    }
    if halo_rings.len() != halo_z.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "analyze_tile_walls: halo_rings and halo_z length mismatch",
        ));
    }
    let to_fps = |rings: Vec<PyReadonlyArray2<'py, f64>>, zs: Vec<(f64, f64, f64)>| -> Vec<BuildingFootprint> {
        rings
            .into_iter()
            .zip(zs)
            .map(|(r, (z_base, z_eave, z_top))| {
                let a = r.as_array();
                let ring = (0..a.nrows()).map(|i| (a[[i, 0]], a[[i, 1]])).collect();
                BuildingFootprint {
                    ring,
                    z_base,
                    z_eave,
                    z_top,
                }
            })
            .collect()
    };
    let tb = to_fps(tile_rings, tile_z);
    let hb = to_fps(halo_rings, halo_z);
    let out = py.detach(|| analyze_tile_walls(&tb, &hb, free_overhang_m));
    Ok(out
        .into_iter()
        .map(|edges| {
            edges
                .into_iter()
                .map(|ea| {
                    let sp = ea
                        .spans
                        .into_iter()
                        .map(|s| (s.t0, s.t1, s.kind as u8, s.z_top_other, s.gap_m))
                        .collect();
                    (ea.overhang_m, ea.corner_ao, sp)
                })
                .collect()
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rect(x0: f64, y0: f64, x1: f64, y1: f64) -> Vec<(f64, f64)> {
        vec![(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    }

    #[test]
    fn cross_tile_occlusion_and_overhang() {
        // Tile building [0, 10] x [0, 10], halo building [10, 20] x [0, 10] sharing edge x=10 (edge 1)
        let tile = vec![BuildingFootprint {
            ring: rect(0.0, 0.0, 10.0, 10.0),
            z_base: 0.0,
            z_eave: 8.0,
            z_top: 11.0,
        }];
        let halo = vec![BuildingFootprint {
            ring: rect(10.0, 0.0, 20.0, 10.0),
            z_base: 0.0,
            z_eave: 8.0,
            z_top: 11.0,
        }];
        let res = analyze_tile_walls(&tile, &halo, 0.45);
        assert_eq!(res.len(), 1);
        let edges = &res[0];
        assert_eq!(edges.len(), 4);
        // Edge 1 (x=10) is PartyOccluded with overhang_m == 0.0
        assert_eq!(edges[1].overhang_m, 0.0);
        assert_eq!(edges[1].spans.len(), 1);
        assert_eq!(edges[1].spans[0].kind, WallClass::PartyOccluded);
        // Other 3 edges are Free with overhang 0.45
        for &ei in &[0, 2, 3] {
            assert!((edges[ei].overhang_m - 0.45).abs() < 1e-9);
            assert_eq!(edges[ei].spans[0].kind, WallClass::Free);
        }
    }

    #[test]
    fn party_exposed_above_brandwand() {
        // Tall building [0, 10] x [0, 10] (eave 12m) beside shorter building [10, 20] x [0, 10] (top 6m)
        let tile = vec![
            BuildingFootprint {
                ring: rect(0.0, 0.0, 10.0, 10.0),
                z_base: 0.0,
                z_eave: 12.0,
                z_top: 15.0,
            },
            BuildingFootprint {
                ring: rect(10.0, 0.0, 20.0, 10.0),
                z_base: 0.0,
                z_eave: 4.0,
                z_top: 6.0,
            },
        ];
        let res = analyze_tile_walls(&tile, &[], 0.40);
        // Building 0 edge 1 (x=10) rises above building 1 (z_top=6.0) -> PartyExposedAbove (Brandwand)
        assert_eq!(res[0][1].overhang_m, 0.0);
        assert_eq!(res[0][1].spans[0].kind, WallClass::PartyExposedAbove);
        assert!((res[0][1].spans[0].z_top_other - 6.0).abs() < 1e-6);
        // Building 1 edge 3 (x=10) is occluded by taller building 0 -> PartyOccluded
        assert_eq!(res[1][3].overhang_m, 0.0);
        assert_eq!(res[1][3].spans[0].kind, WallClass::PartyOccluded);
    }

    #[test]
    fn narrow_gap_classifies_and_zeroes_overhang() {
        // Two buildings separated by 0.6 m gap along x=10..10.6
        let tile = vec![
            BuildingFootprint {
                ring: rect(0.0, 0.0, 10.0, 10.0),
                z_base: 0.0,
                z_eave: 8.0,
                z_top: 10.0,
            },
            BuildingFootprint {
                ring: rect(10.6, 0.0, 20.6, 10.0),
                z_base: 0.0,
                z_eave: 8.0,
                z_top: 10.0,
            },
        ];
        let res = analyze_tile_walls(&tile, &[], 0.45);
        assert_eq!(res[0][1].overhang_m, 0.0);
        assert_eq!(res[0][1].spans[0].kind, WallClass::NarrowGap);
        assert!((res[0][1].spans[0].gap_m - 0.6).abs() < 1e-6);
        assert_eq!(res[1][3].overhang_m, 0.0);
        assert_eq!(res[1][3].spans[0].kind, WallClass::NarrowGap);
    }

    #[test]
    fn reflex_corner_ao_darkens_concave_vertex() {
        // L-shaped footprint: reflex corner at (5, 5) (vertex index 2)
        let l_ring = vec![
            (0.0, 0.0),
            (10.0, 0.0),
            (10.0, 5.0),
            (5.0, 5.0), // reflex corner (index 3)
            (5.0, 10.0),
            (0.0, 10.0),
        ];
        let tile = vec![BuildingFootprint {
            ring: l_ring,
            z_base: 0.0,
            z_eave: 6.0,
            z_top: 9.0,
        }];
        let res = analyze_tile_walls(&tile, &[], 0.45);
        let edges = &res[0];
        // Vertex 3 is end of edge 2 and start of edge 3
        assert!(edges[2].corner_ao[1] < 0.85, "expected reflex AO < 0.85, got {}", edges[2].corner_ao[1]);
        assert!(edges[3].corner_ao[0] < 0.85, "expected reflex AO < 0.85, got {}", edges[3].corner_ao[0]);
        // Convex corner (vertex 0) has AO == 1.0
        assert!((edges[0].corner_ao[0] - 1.0).abs() < 1e-9);
    }
}
