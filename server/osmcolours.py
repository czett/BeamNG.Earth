"""OpenStreetMap's mapped colours of buildings and building parts (building:colour, roof:colour) where Overture drops
them: buildings.tile_buildings fills a building's or a part's facade_color / roof_color from these only when Overture's
is empty (a colour Overture kept wins); the parts take their building's as before (PART_OWN, p_rcol).

Why (the Plaza investigation, 2026-11-14): Overture 2026-10-21.0 empties roof_color / facade_color for the colour names
its table does not have (DarkGreen, beige, lightgray, darkgray, light_gray, lightgrey, gold, lightblue ...): of 14,604
Manhattan buildings and parts matched to OSM by way id, 340 facade and 170 roof colours (the Plaza's green mansard,
City Hall's and the Tweed Courthouse's light grey roofs, the gold tops of New York Life and Met Life, the Empire State
Building's beige). tools/build_osm_building_colours.py reads them from the planet (Layercake's buildings file, which
osmyears reads, has no parts), as RGB, into zoom-12 tiles in PMTiles parts: the same layout, reader and checks as the
construction years' (osmyears.YearShards: the build frozen per process and pinned by its parts' digests and sizes).

A tile's buildings ask for the colour tiles under it, MARGIN_M round it (a building's parts lie in its outline, not in
the tile's box: one across a z12 tile's edge takes its parts' colours from the next tile), on a thread as the tile
starts (Fetch), and wait WAIT_S at most; a row's key is its way's or relation's (2 x id, + 1 for a relation).

The build is the building tiles' key (identity(): MapData.versions(buildings=True), blockworker._md_versions(True)),
"off" / "none" without one, as osmyears'.
- Off (BNE_OSMCOLOURS=off, BNE_RAILTAGS=off), nothing pinned at the process's first ask (not published yet, a first
  run), or a manifest this cannot read: no colours (Overture's alone, as before), nothing faulted.
- A tile that could not be had: no colours, the building tile faulted (revisit.fault: built again later).

    BNE_OSMCOLOURS_BASE   the dataset's folder elsewhere than <BNE_DATA_PAGES>/osmcolours (a staged build)

Data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import logging
import math
import os
import struct
import threading

import numpy as np

import fast
import osmyears

log = logging.getLogger("earthd.osmcolours")

ON = os.environ.get("BNE_OSMCOLOURS", "on") != "off"
BASE = os.environ.get("BNE_OSMCOLOURS_BASE")
NATIVE = 301                    # earthfast.VERSION of obc_decode
MARGIN_M = 500.0                # m round a tile its colour tiles are asked for (its buildings' parts reach out of it)

_EMPTY = (np.zeros(0, np.uint64), np.zeros(0, np.int32), np.zeros(0, np.int32))
COLOUR_KEYS = ("facade_color", "roof_color")
OBC2_MAGIC = b"OBC2"
OBC2_STR_COLS = (
    ("building_material", "facade_material"),
    ("roof_material", "roof_material"),
    ("denomination", "denomination"),
    ("historic", "historic"),
    ("tower_type", "tower:type"),
)
OBC2_FLT_COLS = (
    ("roof_levels", "roof_levels"),
    ("roof_angle", "roof_angle"),
    ("ridge_az", "ridge_az"),
)


def _uv(v, out):
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)


def encode_obc2_section(rows):
    """Encode trailing OBC2 bytes from [(key_int, tags_dict), ...] (for builders & tests)."""
    items = sorted((int(k), t) for k, t in rows if t)
    parsed = []
    dict_list = []
    dict_idx = {}
    str_aliases = (
        ("building:material", "building_material", "facade_material"),
        ("roof:material", "roof_material"),
        ("denomination",),
        ("historic",),
        ("tower:type", "tower_type"),
    )
    flt_aliases = (
        ("roof:levels", "roof_levels"),
        ("roof:angle", "roof_angle"),
        ("ridge_az",),
    )
    for k, t in items:
        mask = 0
        s_vals = []
        for bit, names in enumerate(str_aliases):
            val = next((t.get(n) for n in names if t.get(n) not in (None, "")), None)
            if val is not None:
                s = str(val)
                if s:
                    mask |= 1 << bit
                    idx = dict_idx.get(s)
                    if idx is None:
                        idx = len(dict_list)
                        dict_idx[s] = idx
                        dict_list.append(s)
                    s_vals.append((bit, idx))
        f_vals = []
        for i, names in enumerate(flt_aliases):
            bit = 5 + i
            raw = next((t.get(n) for n in names if t.get(n) not in (None, "")), None)
            if raw is not None:
                fv = float(raw)
                if math.isfinite(fv):
                    mask |= 1 << bit
                    f_vals.append((bit, fv))
        if mask:
            parsed.append((k, mask, dict(s_vals), dict(f_vals)))
    if not parsed:
        return b""
    out = bytearray(OBC2_MAGIC)
    _uv(len(parsed), out)
    prev = 0
    for k, _, _, _ in parsed:
        _uv(k - prev, out)
        prev = k
    for _, mask, _, _ in parsed:
        out.append(mask)
    _uv(len(dict_list), out)
    for s in dict_list:
        sb = s.encode("utf-8")
        _uv(len(sb), out)
        out.extend(sb)
    for bit in range(5):
        for _, mask, s_vals, _ in parsed:
            if mask & (1 << bit):
                _uv(s_vals[bit], out)
    for bit in range(5, 8):
        for _, mask, _, f_vals in parsed:
            if mask & (1 << bit):
                out.extend(struct.pack("<f", f_vals[bit]))
    return bytes(out)


class ColourShards(osmyears.YearShards):
    NAME, FORMAT, NATIVE, LABEL = "osmcolours", 1, NATIVE, "osm colours shards"

    def _on(self):
        return ON

    def _base(self):
        return BASE

    def _decode(self, b, m):
        if len(b) > self.MAX_TILE_BYTES:
            raise ValueError(f"tile of {len(b)} bytes")
        v2 = getattr(fast._ef, "obc_decode_v2", None)
        if v2 is not None:
            return v2(b)
        k, f, r = fast._ef.obc_decode(b)
        return (k, f, r, None)


_SHARDS = {}
_LOCK = threading.Lock()


def shards(md):
    """The colour shards of map data md (one per cache folder and fetcher), None when off or md has no fetcher."""
    fetcher = getattr(md, "fetcher", None)
    cache_dir = getattr(md, "cache_dir", None)
    if not ON or fetcher is None or not isinstance(cache_dir, str) or not cache_dir:
        return None
    k = (cache_dir, id(fetcher), BASE)
    with _LOCK:
        got = _SHARDS.get(k)
        if got is None:
            got = _SHARDS[k] = ColourShards(cache_dir, fetcher)
        return got


def identity(md):
    """The building tiles' key for the colours of map data md: "off", "none" (nothing frozen), or the frozen build."""
    return osmyears.identity(md, shards)


key_of = osmyears.key_of


def _unpack_obc2(ext, out):
    """Unpack an OBC2 raw dict into {key_int: {attrs_key: val}}, keeping first-seen per key."""
    if not ext:
        return
    ks = ext["keys"].tolist()
    if not ks:
        return
    d = ext["dict"]
    s_cols = [(ak, ext[ek].tolist()) for ek, ak in OBC2_STR_COLS]
    f_cols = [(ak, ext[ek].tolist()) for ek, ak in OBC2_FLT_COLS]
    for i, k in enumerate(ks):
        if k in out:
            continue
        row = {}
        for ak, col in s_cols:
            idx = col[i]
            if idx >= 0:
                row[ak] = d[idx]
        for ak, col in f_cols:
            v = col[i]
            if math.isfinite(v):
                row[ak] = float(v)
        if row:
            out[k] = row


def tiles_all(sh, lat0, lon0, lat1, lon1):
    """Fetch (colours_3tuple_or_None, obc2_by_key_or_None); returns (_EMPTY, None) if off, (None, None) on fault."""
    import mapcells
    got = sh.usable()
    if not got:
        return (_EMPTY, None) if got is False else (None, None)
    z = got[1]["zoom"]
    sh_ = max(0, osmyears.CELL_ZOOM - z)
    tiles = sorted({(c.x >> sh_, c.y >> sh_)
                    for c in mapcells.cells_for_bbox(lat0, lon0, lat1, lon1, z=osmyears.CELL_ZOOM)})
    had = []
    for x, y in tiles:
        try:
            t = sh.tile(mapcells.CellKey(z, x, y))
        except osmyears.osmtagshards.NotInUse:
            return (None, None)
        except Exception as e:
            log.debug("%s tile %d/%d/%d: %s: %s", sh.LABEL, z, x, y, type(e).__name__, e)
            if not isinstance(e, osmyears.netfetch.Deferred):
                sh.down(e)
            return (None, None)
        if t is not None:
            had.append(t)
    if not had:
        return (_EMPTY, None)
    cols = [np.concatenate([np.asarray(t[c], _EMPTY[c].dtype) for t in had]) for c in range(len(_EMPTY))]
    k, first = np.unique(cols[0], return_index=True)
    colours = (k,) + tuple(c[first] for c in cols[1:])
    extras = {}
    for t in had:
        if len(t) > 3 and t[3] is not None:
            _unpack_obc2(t[3], extras)
    return colours, (extras or None)


class Fetch(osmyears.Fetch):
    """A tile's colour tiles asked for on a thread as the tile starts; colours()/extras() wait WAIT_S at most."""
    EMPTY, LABEL, MARGIN_M = _EMPTY, "osm colours", MARGIN_M

    @staticmethod
    def _shards(md):
        return shards(md)

    def __init__(self, frame, x0, y0, x1, y1, md):
        self.fut = None
        self._resolved = None
        try:
            sh = self._shards(md)
        except Exception as e:
            log.warning("%s: %s: %s", self.LABEL, type(e).__name__, e)
            return
        if sh is None:
            return
        m = float(self.MARGIN_M)
        la, lo, _ = frame.enu_to_geodetic(np.array([x0 - m, x1 + m, x0 - m, x1 + m], np.float64),
                                          np.array([y0 - m, y0 - m, y1 + m, y1 + m], np.float64), 0.0)
        box = (float(np.min(la)), float(np.min(lo)), float(np.max(la)), float(np.max(lo)))
        with osmyears._LOCK:
            pool = osmyears.Fetch._POOLS.get(self.LABEL)
            if pool is None:
                from concurrent.futures import ThreadPoolExecutor
                pool = osmyears.Fetch._POOLS[self.LABEL] = ThreadPoolExecutor(
                    max_workers=2, thread_name_prefix=self.LABEL.replace(" ", ""))
        self.fut = pool.submit(tiles_all, sh, *box)

    def _resolve(self):
        if self._resolved is not None:
            return self._resolved
        if self.fut is None:
            self._resolved = (None, None)
            return self._resolved
        try:
            cols, ext = self.fut.result(timeout=self.WAIT_S)
        except Exception as e:
            log.debug("%s: %s: %s", self.LABEL, type(e).__name__, e)
            cols, ext = None, None
        if cols is None and ext is None:
            import revisit
            revisit.fault()
            self._resolved = (None, None)
            return self._resolved
        c_out = cols if (cols is not None and len(cols[0])) else None
        self._resolved = (c_out, ext or None)
        return self._resolved

    def colours(self):
        """(keys, facade, roof: 0xRRGGBB, -1 none) of the tile's buildings and parts, or None (none in use; one not had
        faults the tile)."""
        return self._resolve()[0]

    def extras(self):
        """OBC2 architectural tag dict `{key_int: {attr: val}}` or None."""
        return self._resolve()[1]


def hex_of(v):
    return f"#{int(v):06x}"


class Index:
    """The colours and OBC2 extras of a Fetch by source record: made at the first ask."""

    def __init__(self, colours, extras=None):
        self.c = colours
        self.e = extras
        self._by = None

    def _of(self, record):
        if self.c is None:
            return (None, None)
        if self._by is None:
            k, f, r = (c.tolist() for c in self.c)
            self._by = {kk: (hex_of(ff) if ff >= 0 else None, hex_of(rr) if rr >= 0 else None)
                        for kk, ff, rr in zip(k, f, r)}
        key = key_of(str(record)) if record is not None else None
        return self._by.get(key, (None, None)) if key is not None else (None, None)

    def _extra_of(self, record):
        if not self.e or record is None:
            return None
        key = key_of(str(record))
        return self.e.get(key) if key is not None else None

    def lookup(self, records):
        """[(facade, roof)] of src_record strings records: "#rrggbb" or None each."""
        if self.c is None:
            return [(None, None)] * len(records)
        return [self._of(r) for r in records]

    def fill(self, attrs, record):
        """attrs' facade_color / roof_color / OBC2 tags from the record where attrs has none: attrs
        itself, or a copy with them."""
        if (self.c is None and not self.e) or record is None:
            return attrs
        got = self._of(record)
        ext = self._extra_of(record)
        if got == (None, None) and not ext:
            return attrs
        out = fill_from(attrs, got) if got != (None, None) else attrs
        if ext:
            out = fill_extras_from(out, ext)
        return out


def _is_missing(val):
    return val is None or val == "" or (isinstance(val, float) and math.isnan(val))


def fill_from(attrs, got):
    """attrs with got's (facade, roof) where it has none (a copy when one is filled)."""
    out = attrs
    for k, v in zip(COLOUR_KEYS, got):
        if v is not None and not out.get(k):
            if out is attrs:
                out = dict(attrs)
            out[k] = v
    return out


def fill_extras_from(attrs, ext):
    """attrs with OBC2 tags where missing (a copy only when at least one tag is filled)."""
    out = attrs
    for k, v in ext.items():
        if v is not None and _is_missing(out.get(k)):
            if out is attrs:
                out = dict(attrs)
            out[k] = v
    return out
