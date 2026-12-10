//! OpenStreetMap's mapped colours and architectural tags of buildings and building parts
//! (tools/build_osm_building_colours.py, read by server/osmcolours.py): one zoom-12 tile's blob
//! decoded into its rows' keys, facade / roof colours (OBC1), and optional trailing OBC2 metadata.
//!
//! Blob ("OBC1", then LEB128 varints): uv n; n x uv key deltas (the first from 0; each later one at least 1: the keys
//! ascend, one row a key); n flag bytes (FACADE 1, ROOF 2, no other bit); uv m; the palette, m x 3 bytes r, g, b
//! (ascending as 0xRRGGBB, each once); then for every row with FACADE, in key order, uv its palette index, then
//! likewise for ROOF. A key is 2 x the OSM id, + 1 for a relation. Stored as raw deflate (the builder's), or plain
//! (starting with the magic). Bytes after the roof indices may carry an optional "OBC2" trailing section.
//!
//! Trailing "OBC2" section: "OBC2", uv m (rows ascending by key); m x uv key deltas; m flag bytes (bitmask:
//! 0=building:material, 1=roof:material, 2=denomination, 3=historic, 4=tower:type,
//! 5=roof:levels (f32), 6=roof:angle (f32), 7=ridge_az (f32)); uv d (unique UTF-8 string dictionary count);
//! d x (uv byte_len, byte_len UTF-8 bytes); then for each bit 0..=4 in row order uv dict index for set rows;
//! then for each bit 5..=7 in row order 4-byte LE finite f32 for set rows.

use numpy::IntoPyArray;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

use crate::buildyears;

pub const MAGIC: &[u8; 4] = b"OBC1";
pub const MAGIC2: &[u8; 4] = b"OBC2";
const FACADE: u8 = 1;
const ROOF: u8 = 2;
const ROW_BYTES: u64 = 8 + 4 + 4; // a row decoded: its key, facade and roof
const PAL_BYTES: u64 = 4; // a palette colour decoded
const OBC2_STR_COLS: usize = 5;
const OBC2_FLT_COLS: usize = 3;
const OBC2_ROW_BYTES: u64 = 8 + (OBC2_STR_COLS as u64) * 4 + (OBC2_FLT_COLS as u64) * 4;
const MAX_STR_LEN: u64 = 4096;

struct R<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> R<'a> {
    fn uv(&mut self) -> Result<u64, String> {
        let mut v: u64 = 0;
        let mut s = 0u32;
        loop {
            let c = *self.b.get(self.i).ok_or("truncated varint")?;
            self.i += 1;
            if s == 63 && c > 1 {
                return Err("varint past 64 bits".into());
            }
            v |= ((c & 0x7f) as u64) << s;
            if c < 0x80 {
                return Ok(v);
            }
            s += 7;
            if s > 63 {
                return Err("varint too long".into());
            }
        }
    }
    fn left(&self) -> usize {
        self.b.len() - self.i
    }
    fn bytes(&mut self, n: usize) -> Result<&'a [u8], String> {
        if n > self.left() {
            return Err(format!("{n} bytes past the tile's {} left", self.left()));
        }
        let s = &self.b[self.i..self.i + n];
        self.i += n;
        Ok(s)
    }
}

#[derive(Debug, PartialEq)]
pub struct Obc2Data {
    pub keys: Vec<u64>,
    pub dict: Vec<String>,
    pub str_cols: [Vec<i32>; OBC2_STR_COLS], // building_material, roof_material, denomination, historic, tower_type
    pub flt_cols: [Vec<f32>; OBC2_FLT_COLS], // roof_levels, roof_angle, ridge_az
}

fn parse_obc1<'a>(r: &mut R<'a>) -> Result<(Vec<u64>, Vec<i32>, Vec<i32>), String> {
    let n = r.uv()?;
    if n > buildyears::MAX_ROWS || n.saturating_mul(ROW_BYTES) > buildyears::MAX_DECODED {
        return Err(format!("{n} rows, past the {} a tile may have", buildyears::MAX_ROWS));
    }
    // (each row: a key delta byte, a flag byte and a palette index byte at least)
    if n > (r.left() / 3) as u64 {
        return Err(format!("{n} rows past the tile's {} bytes", r.left()));
    }
    let n = n as usize;
    let mut keys = Vec::with_capacity(n);
    let mut acc: u64 = 0;
    for k in 0..n {
        let d = r.uv()?;
        if k > 0 && d == 0 {
            return Err("keys not ascending".into());
        }
        acc = acc.checked_add(d).ok_or("key past 64 bits")?;
        keys.push(acc);
    }
    let flags = r.bytes(n)?;
    if let Some(f) = flags.iter().find(|&&f| f & !(FACADE | ROOF) != 0 || f == 0) {
        return Err(if *f == 0 { "a row with no colour".to_string() } else { format!("unknown flags {f:#x}") });
    }
    let m = r.uv()?;
    // (each colour used by a row at least: 2 a row at most)
    let decoded = (n as u64 * ROW_BYTES).saturating_add(m.saturating_mul(PAL_BYTES));
    if m > (r.left() / 3) as u64 || m > 2 * n as u64 || decoded > buildyears::MAX_DECODED {
        return Err(format!("a palette of {m} past the tile's {} bytes or its {n} rows", r.left()));
    }
    let pal: Vec<i32> = r
        .bytes(3 * m as usize)?
        .chunks_exact(3)
        .map(|c| ((c[0] as i32) << 16) | ((c[1] as i32) << 8) | c[2] as i32)
        .collect();
    let mut col = |bit: u8| -> Result<Vec<i32>, String> {
        let mut out = vec![-1i32; n];
        for (k, &f) in flags.iter().enumerate() {
            if f & bit != 0 {
                let j = r.uv()?;
                out[k] = *pal
                    .get(usize::try_from(j).map_err(|_| "palette index past the platform")?)
                    .ok_or_else(|| format!("palette index {j} of {}", pal.len()))?;
            }
        }
        Ok(out)
    };
    let facade = col(FACADE)?;
    let roof = col(ROOF)?;
    Ok((keys, facade, roof))
}

fn parse_obc2<'a>(r: &mut R<'a>) -> Result<Obc2Data, String> {
    let m = r.uv()?;
    if m > buildyears::MAX_ROWS || m.saturating_mul(OBC2_ROW_BYTES) > buildyears::MAX_DECODED {
        return Err(format!("OBC2 {m} rows, past the {} a tile may have", buildyears::MAX_ROWS));
    }
    // (each OBC2 row: at least 1 byte key delta + 1 byte mask + 1 byte payload)
    if m > (r.left() / 3) as u64 {
        return Err(format!("OBC2 {m} rows past the tile's {} bytes", r.left()));
    }
    let m_usize = m as usize;
    let mut keys = Vec::with_capacity(m_usize);
    let mut acc: u64 = 0;
    for k in 0..m_usize {
        let d = r.uv()?;
        if k > 0 && d == 0 {
            return Err("OBC2 keys not ascending".into());
        }
        acc = acc.checked_add(d).ok_or("OBC2 key past 64 bits")?;
        keys.push(acc);
    }
    let masks = r.bytes(m_usize)?;
    if masks.iter().any(|&b| b == 0) {
        return Err("OBC2 row with no fields".into());
    }
    let d = r.uv()?;
    if d > (OBC2_STR_COLS as u64).saturating_mul(m) || d > r.left() as u64 {
        return Err(format!("OBC2 dict of {d} past the tile's {} bytes or {m} rows", r.left()));
    }
    let d_usize = d as usize;
    let mut dict = Vec::with_capacity(d_usize);
    let mut str_bytes: u64 = 0;
    let base_decoded = (m as u64).saturating_mul(OBC2_ROW_BYTES);
    for _ in 0..d_usize {
        let slen = r.uv()?;
        if slen > MAX_STR_LEN || slen > r.left() as u64 {
            return Err(format!("OBC2 string len {slen} past bounds ({} left)", r.left()));
        }
        str_bytes = str_bytes.saturating_add(slen);
        if base_decoded.saturating_add(str_bytes) > buildyears::MAX_DECODED {
            return Err("OBC2 dict past MAX_DECODED".into());
        }
        let raw_s = r.bytes(slen as usize)?;
        let s = std::str::from_utf8(raw_s).map_err(|_| "OBC2 invalid UTF-8 string")?.to_owned();
        dict.push(s);
    }
    let mut str_cols: [Vec<i32>; OBC2_STR_COLS] = std::array::from_fn(|_| vec![-1i32; m_usize]);
    for (bit, col) in str_cols.iter_mut().enumerate() {
        let bitmask = 1u8 << bit;
        for (row_idx, &mask) in masks.iter().enumerate() {
            if mask & bitmask != 0 {
                let idx = r.uv()?;
                let idx_usize = usize::try_from(idx).map_err(|_| "OBC2 dict index past platform")?;
                if idx_usize >= d_usize {
                    return Err(format!("OBC2 dict index {idx} of {d_usize}"));
                }
                col[row_idx] = i32::try_from(idx_usize).map_err(|_| "OBC2 dict index past i32")?;
            }
        }
    }
    let mut flt_cols: [Vec<f32>; OBC2_FLT_COLS] = std::array::from_fn(|_| vec![f32::NAN; m_usize]);
    for (i, col) in flt_cols.iter_mut().enumerate() {
        let bitmask = 1u8 << (OBC2_STR_COLS + i);
        for (row_idx, &mask) in masks.iter().enumerate() {
            if mask & bitmask != 0 {
                let bs = r.bytes(4)?;
                let v = f32::from_le_bytes([bs[0], bs[1], bs[2], bs[3]]);
                if !v.is_finite() {
                    return Err("OBC2 non-finite float".into());
                }
                col[row_idx] = v;
            }
        }
    }
    Ok(Obc2Data { keys, dict, str_cols, flt_cols })
}

/// (keys ascending, facade, roof: 0xRRGGBB or -1 where none) of a tile's bytes as stored.
pub fn parse(raw: &[u8]) -> Result<(Vec<u64>, Vec<i32>, Vec<i32>), String> {
    let b = buildyears::inflate_magic(raw, MAGIC)?;
    if !b.starts_with(MAGIC) {
        return Err("not an OBC1 tile".into());
    }
    let mut r = R { b: &b, i: MAGIC.len() };
    parse_obc1(&mut r)
}

/// OBC1 colours plus optional trailing OBC2 metadata section.
pub fn parse_v2(raw: &[u8]) -> Result<(Vec<u64>, Vec<i32>, Vec<i32>, Option<Obc2Data>), String> {
    let b = buildyears::inflate_magic(raw, MAGIC)?;
    if !b.starts_with(MAGIC) {
        return Err("not an OBC1 tile".into());
    }
    let mut r = R { b: &b, i: MAGIC.len() };
    let (keys, facade, roof) = parse_obc1(&mut r)?;
    let obc2 = if r.left() >= MAGIC2.len() && &r.b[r.i..r.i + MAGIC2.len()] == MAGIC2 {
        r.i += MAGIC2.len();
        Some(parse_obc2(&mut r)?)
    } else {
        None
    };
    Ok((keys, facade, roof, obc2))
}

/// One OSM building-colour tile (as stored: raw deflate or plain) decoded: (keys uint64 ascending, facade int32,
/// roof int32: 0xRRGGBB, -1 where the row has none).
#[pyfunction]
pub fn obc_decode<'py>(py: Python<'py>, data: &[u8]) -> PyResult<(Py<PyAny>, Py<PyAny>, Py<PyAny>)> {
    if data.len() > buildyears::MAX_STORED {
        return Err(PyValueError::new_err(format!(
            "tile of {} bytes stored, past {}",
            data.len(),
            buildyears::MAX_STORED
        )));
    }
    let raw = data.to_vec();
    let (k, f, r) = py.detach(move || parse(&raw)).map_err(PyValueError::new_err)?;
    Ok((
        k.into_pyarray(py).into_any().unbind(),
        f.into_pyarray(py).into_any().unbind(),
        r.into_pyarray(py).into_any().unbind(),
    ))
}

/// Like `obc_decode`, returning `(keys, facade, roof, obc2_dict_or_None)`.
#[pyfunction]
pub fn obc_decode_v2<'py>(
    py: Python<'py>,
    data: &[u8],
) -> PyResult<(Py<PyAny>, Py<PyAny>, Py<PyAny>, Option<Py<PyAny>>)> {
    if data.len() > buildyears::MAX_STORED {
        return Err(PyValueError::new_err(format!(
            "tile of {} bytes stored, past {}",
            data.len(),
            buildyears::MAX_STORED
        )));
    }
    let raw = data.to_vec();
    let (k, f, r, obc2) = py.detach(move || parse_v2(&raw)).map_err(PyValueError::new_err)?;
    let extra = match obc2 {
        None => None,
        Some(o) => {
            let [s0, s1, s2, s3, s4] = o.str_cols;
            let [f0, f1, f2] = o.flt_cols;
            let d = PyDict::new(py);
            d.set_item("keys", o.keys.into_pyarray(py))?;
            d.set_item("dict", o.dict)?;
            d.set_item("building_material", s0.into_pyarray(py))?;
            d.set_item("roof_material", s1.into_pyarray(py))?;
            d.set_item("denomination", s2.into_pyarray(py))?;
            d.set_item("historic", s3.into_pyarray(py))?;
            d.set_item("tower_type", s4.into_pyarray(py))?;
            d.set_item("roof_levels", f0.into_pyarray(py))?;
            d.set_item("roof_angle", f1.into_pyarray(py))?;
            d.set_item("ridge_az", f2.into_pyarray(py))?;
            Some(d.into_any().unbind())
        }
    };
    Ok((
        k.into_pyarray(py).into_any().unbind(),
        f.into_pyarray(py).into_any().unbind(),
        r.into_pyarray(py).into_any().unbind(),
        extra,
    ))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(obc_decode, m)?)?;
    m.add_function(wrap_pyfunction!(obc_decode_v2, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn uv(mut v: u64, out: &mut Vec<u8>) {
        while v >= 0x80 {
            out.push((v as u8 & 0x7f) | 0x80);
            v >>= 7;
        }
        out.push(v as u8);
    }

    /// rows (key, facade, roof) ascending by key, -1 none
    fn blob(rows: &[(u64, i32, i32)]) -> Vec<u8> {
        let mut pal: Vec<i32> = rows.iter().flat_map(|r| [r.1, r.2]).filter(|&c| c >= 0).collect();
        pal.sort();
        pal.dedup();
        let mut b = MAGIC.to_vec();
        uv(rows.len() as u64, &mut b);
        let mut prev = 0;
        for r in rows {
            uv(r.0 - prev, &mut b);
            prev = r.0;
        }
        for r in rows {
            b.push((r.1 >= 0) as u8 * FACADE + (r.2 >= 0) as u8 * ROOF);
        }
        uv(pal.len() as u64, &mut b);
        for c in &pal {
            b.extend_from_slice(&[(c >> 16) as u8, (c >> 8) as u8, *c as u8]);
        }
        for col in [1, 2] {
            for r in rows {
                let c = if col == 1 { r.1 } else { r.2 };
                if c >= 0 {
                    uv(pal.binary_search(&c).unwrap() as u64, &mut b);
                }
            }
        }
        b
    }

    #[test]
    fn round_trip() {
        let rows = [
            (2 * 703143170, -1, 0x006400),
            (2 * 9771573 + 1, 0xf5f5dc, -1),
            (2 * 34633854, 0xf5f5dc, 0xd3d3d3),
            (u64::MAX / 2, 0x000000, 0xffffff),
        ];
        let mut rows = rows.to_vec();
        rows.sort();
        let (k, f, r) = parse(&blob(&rows)).unwrap();
        assert_eq!(k, rows.iter().map(|r| r.0).collect::<Vec<_>>());
        assert_eq!(f, rows.iter().map(|r| r.1).collect::<Vec<_>>());
        assert_eq!(r, rows.iter().map(|r| r.2).collect::<Vec<_>>());
    }

    #[test]
    fn deflated_and_empty() {
        use flate2::write::DeflateEncoder;
        use std::io::Write;
        let b = blob(&[(4, 0x123456, -1), (10, -1, 0x654321)]);
        let mut e = DeflateEncoder::new(Vec::new(), flate2::Compression::default());
        e.write_all(&b).unwrap();
        let (k, f, r) = parse(&e.finish().unwrap()).unwrap();
        assert_eq!((k, f, r), (vec![4, 10], vec![0x123456, -1], vec![-1, 0x654321]));
        let (k, f, r) = parse(&blob(&[])).unwrap();
        assert!(k.is_empty() && f.is_empty() && r.is_empty());
    }

    fn deflate(b: &[u8]) -> Vec<u8> {
        use flate2::write::DeflateEncoder;
        use std::io::Write;
        let mut e = DeflateEncoder::new(Vec::new(), flate2::Compression::best());
        e.write_all(b).unwrap();
        e.finish().unwrap()
    }

    #[test]
    fn allocation_bombs_are_refused_before_allocating() {
        // the review's bomb: 32 M rows of one-byte deltas, no colours, an empty palette (~62 KB deflated)
        let n: usize = 32 << 20;
        let mut big = MAGIC.to_vec();
        uv(n as u64, &mut big);
        big.resize(big.len() + n, 1);
        big.resize(big.len() + n, 0);
        uv(0, &mut big);
        let z = deflate(&big);
        drop(big);
        assert!(z.len() < 200_000, "{}", z.len());
        assert!(parse(&z).unwrap_err().contains("inflates past"));
        // MAX_ROWS + 1 rows with the bytes for every row, inside MAX_BLOB: refused by the count
        let rows = |n: usize| {
            let mut b = MAGIC.to_vec();
            uv(n as u64, &mut b);
            b.resize(b.len() + n, 1); // (deltas)
            b.resize(b.len() + n, FACADE);
            uv(1, &mut b);
            b.extend_from_slice(&[1, 2, 3]);
            b.resize(b.len() + n, 0); // (palette indices)
            b
        };
        let over = rows(buildyears::MAX_ROWS as usize + 1);
        assert!(over.len() < buildyears::MAX_BLOB);
        assert!(parse(&deflate(&over)).unwrap_err().contains("rows, past"));
        let (k, f, r) = parse(&deflate(&rows(buildyears::MAX_ROWS as usize))).unwrap();
        assert_eq!((k.len(), f[0], r[0]), (buildyears::MAX_ROWS as usize, 0x010203, -1), "MAX_ROWS decodes");
        assert!(buildyears::MAX_ROWS * ROW_BYTES <= buildyears::MAX_DECODED);
        // rows with neither colour
        let mut b = MAGIC.to_vec();
        uv(3, &mut b);
        b.extend_from_slice(&[1, 1, 1, 0, 0, 0]);
        uv(0, &mut b);
        b.extend_from_slice(&[0, 0, 0]);
        assert!(parse(&b).unwrap_err().contains("no colour"));
        // a palette past twice the rows
        let mut b = MAGIC.to_vec();
        uv(1, &mut b);
        b.extend_from_slice(&[1, FACADE]);
        uv(3, &mut b);
        b.extend_from_slice(&[0; 9]);
        b.push(0);
        assert!(parse(&b).unwrap_err().contains("palette of 3"));
    }

    #[test]
    fn bad_tiles_are_errors() {
        assert!(parse(b"").is_err());
        assert!(parse(b"OBC1").is_err());
        assert!(parse(b"OBY1\x00\x00").is_err(), "another dataset's tile");
        let good = blob(&[(4, 0x123456, -1), (10, -1, 0x654321)]);
        for cut in 1..good.len() - MAGIC.len() {
            assert!(parse(&good[..good.len() - cut]).is_err(), "cut by {cut}");
        }
        // a row count far past the bytes
        let mut b = MAGIC.to_vec();
        uv(1 << 40, &mut b);
        assert!(parse(&b).is_err());
        // keys not ascending
        let mut b = good.clone();
        b[6] = 0; // (the second key's delta)
        assert!(parse(&b).is_err());
        // an unknown flag
        let mut b = good.clone();
        b[7] |= 4; // (the first row's flags)
        assert!(parse(&b).unwrap_err().contains("flags"));
        // a palette index past the palette
        let mut b = good.clone();
        let last = b.len() - 1;
        b[last] = 2;
        assert!(parse(&b).unwrap_err().contains("palette index"));
        // a palette longer than the bytes
        let mut b = MAGIC.to_vec();
        uv(1, &mut b);
        uv(4, &mut b);
        b.push(FACADE);
        uv(1 << 30, &mut b);
        assert!(parse(&b).is_err());
    }

    fn append_obc2(
        b: &mut Vec<u8>,
        rows: &[(u64, [Option<&str>; OBC2_STR_COLS], [Option<f32>; OBC2_FLT_COLS])],
    ) {
        b.extend_from_slice(MAGIC2);
        uv(rows.len() as u64, b);
        let mut prev = 0u64;
        for r in rows {
            uv(r.0 - prev, b);
            prev = r.0;
        }
        let mut masks = Vec::with_capacity(rows.len());
        let mut dict: Vec<&str> = Vec::new();
        for r in rows {
            let mut m = 0u8;
            for (i, s) in r.1.iter().enumerate() {
                if let Some(sv) = s {
                    m |= 1u8 << i;
                    if !dict.contains(sv) {
                        dict.push(sv);
                    }
                }
            }
            for (i, f) in r.2.iter().enumerate() {
                if f.is_some() {
                    m |= 1u8 << (OBC2_STR_COLS + i);
                }
            }
            masks.push(m);
            b.push(m);
        }
        uv(dict.len() as u64, b);
        for s in &dict {
            uv(s.len() as u64, b);
            b.extend_from_slice(s.as_bytes());
        }
        for i in 0..OBC2_STR_COLS {
            for r in rows {
                if let Some(sv) = r.1[i] {
                    let idx = dict.iter().position(|&d| d == sv).unwrap();
                    uv(idx as u64, b);
                }
            }
        }
        for i in 0..OBC2_FLT_COLS {
            for r in rows {
                if let Some(fv) = r.2[i] {
                    b.extend_from_slice(&fv.to_le_bytes());
                }
            }
        }
    }

    #[test]
    fn obc2_round_trip_and_obc1_compat() {
        let c_rows = [(4u64, 0xf5f5dc, -1), (10u64, -1, 0x006400)];
        let mut b = blob(&c_rows);
        // Unknown future section before/without OBC2 returns None in parse_v2 and is ignored by parse
        let mut unknown = b.clone();
        unknown.extend_from_slice(b"OBC9\x01\x02");
        assert!(parse(&unknown).is_ok());
        assert_eq!(parse_v2(&unknown).unwrap().3, None);

        let e_rows = [
            (
                4u64,
                [Some("brick"), Some("roof_tiles"), None, Some("yes"), None],
                [Some(2.0f32), Some(38.5f32), Some(0.0f32)],
            ),
            (
                12u64,
                [None, Some("slate"), Some("catholic"), None, Some("bell_tower")],
                [None, None, Some(135.25f32)],
            ),
        ];
        append_obc2(&mut b, &e_rows);
        let z = deflate(&b);
        // Old OBC1 parser still reads OBC1 cleanly on OBC1+OBC2 blobs
        let (k1, f1, r1) = parse(&z).unwrap();
        assert_eq!((k1, f1, r1), (vec![4, 10], vec![0xf5f5dc, -1], vec![-1, 0x006400]));

        let (k2, f2, r2, ext) = parse_v2(&z).unwrap();
        assert_eq!((k2, f2, r2), (vec![4, 10], vec![0xf5f5dc, -1], vec![-1, 0x006400]));
        let o = ext.expect("OBC2 present");
        assert_eq!(o.keys, vec![4, 12]);
        assert_eq!(o.dict[o.str_cols[0][0] as usize], "brick");
        assert_eq!(o.str_cols[0][1], -1);
        assert_eq!(o.dict[o.str_cols[1][0] as usize], "roof_tiles");
        assert_eq!(o.dict[o.str_cols[1][1] as usize], "slate");
        assert_eq!(o.dict[o.str_cols[2][1] as usize], "catholic");
        assert_eq!(o.dict[o.str_cols[3][0] as usize], "yes");
        assert_eq!(o.dict[o.str_cols[4][1] as usize], "bell_tower");
        assert_eq!(o.flt_cols[0][0], 2.0);
        assert!(o.flt_cols[0][1].is_nan());
        assert_eq!(o.flt_cols[1][0], 38.5);
        assert_eq!(o.flt_cols[2][0], 0.0);
        assert_eq!(o.flt_cols[2][1], 135.25);

        // Empty OBC1 + non-empty OBC2 works too
        let mut b0 = blob(&[]);
        append_obc2(&mut b0, &e_rows[..1]);
        let (ek, _, _, ext0) = parse_v2(&b0).unwrap();
        assert!(ek.is_empty());
        assert_eq!(ext0.unwrap().keys, vec![4]);
    }

    #[test]
    fn obc2_bad_tiles_are_errors() {
        let mut good = blob(&[(4, 0x123456, -1)]);
        append_obc2(
            &mut good,
            &[(4, [Some("brick"), None, None, None, None], [Some(1.0), None, None])],
        );
        let obc1_len = blob(&[(4, 0x123456, -1)]).len();
        // Truncating inside OBC2 returns error
        for cut in 1..(good.len() - obc1_len - MAGIC2.len()) {
            assert!(parse_v2(&good[..good.len() - cut]).is_err(), "cut {cut}");
        }
        // Row with mask 0 is rejected
        let mut zero_mask = blob(&[(4, 0x123456, -1)]);
        zero_mask.extend_from_slice(MAGIC2);
        uv(1, &mut zero_mask);
        zero_mask.extend_from_slice(&[4, 0, 0]);
        assert!(parse_v2(&zero_mask).unwrap_err().contains("no fields"));
        // Non-finite float rejected
        let mut nan_f = blob(&[(4, 0x123456, -1)]);
        nan_f.extend_from_slice(MAGIC2);
        uv(1, &mut nan_f);
        nan_f.extend_from_slice(&[4, 1 << 5, 0]);
        nan_f.extend_from_slice(&f32::NAN.to_le_bytes());
        assert!(parse_v2(&nan_f).unwrap_err().contains("non-finite"));
    }
}
