"""Global & regional Tier-1 brand registry + pooled 2K BC7 atlas UV lookup.

Extends the existing 192 DACH Phase 4A/4B brands (`server/data/brands_eu.json`)
with 120+ Global, Levant/MENA, Balkan/Eastern Europe, North America, and East Asia
chains (`server/data/brands_global.json`) -> 310+ chains total, without breaking any
existing DACH brand IDs, aliases, Aldi-Äquator behavior, or UVs.

Zero live HTTP requests during driving: all logos are pre-baked at build time into
`mod/beamng_earth/levels/beamng_earth/art/shapes/beamngEarth/global_brands_b.dds`
and `global_brands_e.dds` via `tools/build_global_brands.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
import functools
import json
import math
import os
import re
import unicodedata

import numpy as np

from de_street_enhancer import brand_registry

_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.join(_SERVER_DIR, "data")
_EU_JSON = os.path.join(_DATA_DIR, "brands_eu.json")
_GLOBAL_JSON = os.path.join(_DATA_DIR, "brands_global.json")
_ATLAS_MANIFEST_JSON = os.path.join(_DATA_DIR, "global_brands_atlas.json")

GLOBAL_BRAND_MATERIAL = "bne_global_brands"

ATLAS_SIZE = 2048
ATLAS_COLS = 16
ATLAS_ROWS = 24
SLOT_W = 128        # 16 * 128 = 2048 (exact 4px BC7 block alignment)
SLOT_H = 84         # 24 * 84 = 2016 <= 2048 (exact 4px BC7 block alignment)
SLOT_INSET_PX = 4   # 1 BC7 block inner inset to prevent neighbor mip bleed


@dataclass(frozen=True)
class GlobalBrandSpec:
    """Visual and matching specification for a Tier-1 global or regional brand."""

    key: str
    title: str
    region: str
    bg_rgb: tuple[int, int, int]
    fg_rgb: tuple[int, int, int]
    accent_rgb: tuple[int, int, int] | None
    border_rgb: tuple[int, int, int] | None
    emblem: str
    wikidatas: tuple[str, ...]
    aliases: tuple[str, ...]
    categories: tuple[str, ...]
    category_group: str = "retail"
    exclude_tokens: tuple[str, ...] = ()
    exclude_categories: tuple[str, ...] = ()
    is_local: bool = False
    illuminated: bool = True
    atlas_slot: int = 0
    uv_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)


def slot_uv_rect(slot_idx: int) -> tuple[float, float, float, float]:
    """Return Collada/GL-style `(u0, v0, u1, v1)` UV rect for atlas slot `slot_idx`."""
    col = slot_idx % ATLAS_COLS
    row = slot_idx // ATLAS_COLS
    x0 = col * SLOT_W + SLOT_INSET_PX
    y0 = row * SLOT_H + SLOT_INSET_PX
    x1 = (col + 1) * SLOT_W - SLOT_INSET_PX
    y1 = (row + 1) * SLOT_H - SLOT_INSET_PX
    inv = 1.0 / float(ATLAS_SIZE)
    return (x0 * inv, y0 * inv, x1 * inv, y1 * inv)


_ARABIC_NORM_TRANS = str.maketrans({
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ى": "ي",
    "ة": "ه",
    "ؤ": "و",
    "ئ": "ي",
})

_GERMAN_FOLD_TRANS = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
})


def fold_global_text(text: str) -> str:
    """Normalize Latin/German/Arabic/Cyrillic/Greek text for deterministic matching."""
    s = " ".join(str(text or "").split()).lower()
    if not s:
        return ""
    s = s.translate(_GERMAN_FOLD_TRANS).translate(_ARABIC_NORM_TRANS)
    nfd = unicodedata.normalize("NFD", s)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return " ".join(stripped.split())


def _opt_rgb(val) -> tuple[int, int, int] | None:
    if val is None:
        return None
    return (int(val[0]), int(val[1]), int(val[2]))


def _load_global_registry():
    with open(_EU_JSON, "r", encoding="utf-8") as fh:
        eu_raw = json.load(fh)
    with open(_GLOBAL_JSON, "r", encoding="utf-8") as fh:
        gl_raw = json.load(fh)

    alias_ext = gl_raw.get("alias_extensions", {})
    specs: list[GlobalBrandSpec] = []
    seen_keys: set[str] = set()

    # 1. Preserve all existing DACH/EU brands in exact order (slots 0..N-1)
    for item in eu_raw["brands"]:
        key = str(item["key"])
        seen_keys.add(key)
        ext = alias_ext.get(key, {})
        qids = list(str(q).strip().upper() for q in item.get("wikidatas", ()) if str(q).strip())
        if not qids and item.get("wikidata"):
            qids.append(str(item["wikidata"]).strip().upper())
        for q in ext.get("wikidatas", ()):
            qu = str(q).strip().upper()
            if qu and qu not in qids:
                qids.append(qu)

        aliases = list(str(a) for a in item.get("aliases", ()))
        for a in ext.get("aliases", ()):
            sa = str(a)
            if sa and sa not in aliases:
                aliases.append(sa)

        slot = len(specs)
        specs.append(
            GlobalBrandSpec(
                key=key,
                title=str(item["title"]),
                region="dach_eu",
                bg_rgb=(int(item["bg_rgb"][0]), int(item["bg_rgb"][1]), int(item["bg_rgb"][2])),
                fg_rgb=(int(item["fg_rgb"][0]), int(item["fg_rgb"][1]), int(item["fg_rgb"][2])),
                accent_rgb=_opt_rgb(item.get("accent_rgb")),
                border_rgb=_opt_rgb(item.get("border_rgb")),
                emblem=str(item.get("emblem", "none")),
                wikidatas=tuple(qids),
                aliases=tuple(aliases),
                categories=tuple(str(c).lower() for c in item.get("categories", ())),
                category_group=str(item.get("category_group", "retail")),
                exclude_tokens=tuple(str(t) for t in item.get("exclude_tokens", ())),
                exclude_categories=tuple(str(c).lower() for c in item.get("exclude_categories", ())),
                is_local=bool(item.get("is_local", False)),
                illuminated=bool(item.get("illuminated", True)),
                atlas_slot=slot,
                uv_rect=slot_uv_rect(slot),
            )
        )

    # 2. Append global & regional chains (slots N..)
    for item in gl_raw["brands"]:
        key = str(item["key"])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        qids = tuple(str(q).strip().upper() for q in item.get("wikidatas", ()) if str(q).strip())
        slot = len(specs)
        specs.append(
            GlobalBrandSpec(
                key=key,
                title=str(item["title"]),
                region=str(item.get("region", "global")),
                bg_rgb=(int(item["bg_rgb"][0]), int(item["bg_rgb"][1]), int(item["bg_rgb"][2])),
                fg_rgb=(int(item["fg_rgb"][0]), int(item["fg_rgb"][1]), int(item["fg_rgb"][2])),
                accent_rgb=_opt_rgb(item.get("accent_rgb")),
                border_rgb=_opt_rgb(item.get("border_rgb")),
                emblem=str(item.get("emblem", "square")),
                wikidatas=qids,
                aliases=tuple(str(a) for a in item.get("aliases", ())),
                categories=tuple(str(c).lower() for c in item.get("categories", ())),
                category_group=str(item.get("category_group", "retail")),
                exclude_tokens=tuple(str(t) for t in item.get("exclude_tokens", ())),
                exclude_categories=tuple(str(c).lower() for c in item.get("exclude_categories", ())),
                is_local=bool(item.get("is_local", False)),
                illuminated=bool(item.get("illuminated", True)),
                atlas_slot=slot,
                uv_rect=slot_uv_rect(slot),
            )
        )

    return tuple(specs)


GLOBAL_BRANDS: tuple[GlobalBrandSpec, ...] = _load_global_registry()
GLOBAL_CHAINS: tuple[GlobalBrandSpec, ...] = tuple(b for b in GLOBAL_BRANDS if not b.is_local)
BY_KEY: dict[str, GlobalBrandSpec] = {b.key: b for b in GLOBAL_BRANDS}
BY_WIKIDATA: dict[str, GlobalBrandSpec] = {}
for _b in GLOBAL_BRANDS:
    for _q in _b.wikidatas:
        BY_WIKIDATA.setdefault(_q, _b)

_WORD_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _word_re(tok: str) -> re.Pattern[str]:
    pat = _WORD_RE_CACHE.get(tok)
    if pat is None:
        pat = re.compile(rf"(?<!\w){re.escape(tok)}(?!\w)", re.UNICODE)
        _WORD_RE_CACHE[tok] = pat
    return pat


# Precompile non-local chain alias rules sorted longest-first
_CHAIN_ALIAS_RULES: list[tuple[str, re.Pattern[str], GlobalBrandSpec]] = []
for _b in GLOBAL_CHAINS:
    if _b.key in ("aldi_nord", "aldi_sued"):
        continue
    _seen: set[str] = set()
    for _raw in _b.aliases:
        _fa = fold_global_text(_raw)
        if not _fa or _fa in _seen:
            continue
        _seen.add(_fa)
        _CHAIN_ALIAS_RULES.append((_fa, _word_re(_fa), _b))
_CHAIN_ALIAS_RULES.sort(key=lambda item: (-len(item[0]), item[0] != item[2].key, item[0] != fold_global_text(item[2].title)))

_EXCLUDE_RES: dict[str, tuple[re.Pattern[str], ...]] = {
    b.key: tuple(_word_re(fold_global_text(t)) for t in b.exclude_tokens if fold_global_text(t))
    for b in GLOBAL_CHAINS
}

_ALDI_RE = _word_re("aldi")
_ALDI_NORD_RE = _word_re("aldi nord")
_ALDI_SUED_RE = _word_re("aldi sued")


def _is_excluded(spec: GlobalBrandSpec, folded_text: str, cat: str) -> bool:
    if cat and spec.exclude_categories and cat in spec.exclude_categories:
        return True
    excl = _EXCLUDE_RES.get(spec.key, ())
    if not excl:
        return False
    check = f"{folded_text} {cat}".strip() if cat else folded_text
    return any(p.search(check) for p in excl)


@functools.lru_cache(maxsize=8192)
def _match_global_cached(
    qid: str,
    raw_brand: str,
    raw_name: str,
    cat: str,
    is_north: bool,
) -> tuple[GlobalBrandSpec | None, str]:
    # Tier 1: Exact Wikidata QID match (preserving Aldi-Äquator for generic Aldi QID)
    if qid:
        if qid in brand_registry.GENERIC_ALDI_WIKIDATAS:
            sp = BY_KEY["aldi_nord"] if is_north else BY_KEY["aldi_sued"]
            return sp, sp.title
        sp = BY_WIKIDATA.get(qid)
        if sp is not None and not sp.is_local:
            return sp, sp.title

    fb = fold_global_text(raw_brand)
    fn = fold_global_text(raw_name)
    fj = f"{fb} {fn}".strip()
    if not fj:
        return None, ""

    # Aldi special-case (preserves DACH Aldi-Äquator behavior)
    for txt in (fb, fj) if fb else (fj,):
        if _ALDI_RE.search(txt):
            if _ALDI_NORD_RE.search(txt):
                sp = BY_KEY["aldi_nord"]
                return sp, sp.title
            if _ALDI_SUED_RE.search(txt):
                sp = BY_KEY["aldi_sued"]
                return sp, sp.title
            sp = BY_KEY["aldi_nord"] if is_north else BY_KEY["aldi_sued"]
            return sp, sp.title

    # Tier 2: Word-boundary alias matching across Latin, Arabic, Cyrillic, Greek
    for search_txt in (fb, fj) if fb else (fj,):
        for _alias, pat, sp in _CHAIN_ALIAS_RULES:
            if pat.search(search_txt) and not _is_excluded(sp, fj, cat):
                return sp, sp.title

    # Tier 3: Fallback to DACH brand_registry fuzzy match if it resolves to a chain
    eu_sp, eu_lbl = brand_registry.match_poi(qid or None, raw_brand or None, raw_name or None, cat or None)
    if eu_sp is not None and not eu_sp.is_local and eu_sp.key in BY_KEY:
        gsp = BY_KEY[eu_sp.key]
        return gsp, eu_lbl or gsp.title

    return None, ""


def match_global_brand(
    brand_wikidata: str | None = None,
    brand_name: str | None = None,
    name: str | None = None,
    category: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> tuple[GlobalBrandSpec | None, str, tuple[float, float, float, float] | None]:
    """Match an OSM/Overture POI to a pre-baked Tier-1 global/regional brand.

    Returns `(spec, display_label, uv_rect)` or `(None, "", None)` if no Tier-1 chain matches.
    """
    qid = str(brand_wikidata or "").strip().upper()
    rb = " ".join(str(brand_name or "").split())
    rn = " ".join(str(name or "").split())
    cat = str(category or "").strip().lower()
    is_north = brand_registry.is_aldi_north(lat, lon)
    sp, lbl = _match_global_cached(qid, rb, rn, cat, is_north)
    if sp is None:
        return None, "", None
    return sp, lbl, sp.uv_rect


def get_brand_uv(key: str) -> tuple[float, float, float, float] | None:
    sp = BY_KEY.get(str(key))
    return sp.uv_rect if sp is not None else None


def build_brand_fascia_mesh(
    sign_quads: list[dict],
    material: str = GLOBAL_BRAND_MATERIAL,
):
    """Batch Tier-1 global brand fascia quads into 1 combined static mesh (1 draw call).

    Each item in `sign_quads` has:
      - `center`: (x, y, z) bottom-center of sign box on the building facade
      - `tangent`: (tx, ty) unit vector along the facade wall
      - `normal`: (nx, ny) outward unit normal facing the street
      - `width`: sign width in meters (default 3.2)
      - `height`: sign height in meters (default 0.78)
      - `uv_rect`: (u0, v0, u1, v1) in `global_brands_b.dds`
    """
    if not sign_quads:
        return None

    n = len(sign_quads)
    verts = np.empty((n * 4, 3), dtype=np.float32)
    norms = np.empty((n * 4, 3), dtype=np.float32)
    uvs = np.empty((n * 4, 2), dtype=np.float32)
    tris = np.empty((n * 2, 3), dtype=np.int32)
    colors = np.full((n * 4, 4), 255, dtype=np.uint8)

    for i, sq in enumerate(sign_quads):
        cx, cy, cz = float(sq["center"][0]), float(sq["center"][1]), float(sq["center"][2])
        tx, ty = float(sq["tangent"][0]), float(sq["tangent"][1])
        nx, ny = float(sq["normal"][0]), float(sq["normal"][1])
        nlen = math.hypot(nx, ny)
        if nlen > 1e-6:
            nx, ny = nx / nlen, ny / nlen
            tx, ty = -ny, nx
        hw = 0.5 * float(sq.get("width", 3.2))
        h = float(sq.get("height", 0.78))
        u0, v0, u1, v1 = sq["uv_rect"]

        # Slight outward offset (0.12 m) to prevent z-fighting with facade wall
        ox = cx + nx * 0.12
        oy = cy + ny * 0.12
        b = i * 4
        verts[b + 0] = (ox - tx * hw, oy - ty * hw, cz)
        verts[b + 1] = (ox + tx * hw, oy + ty * hw, cz)
        verts[b + 2] = (ox + tx * hw, oy + ty * hw, cz + h)
        verts[b + 3] = (ox - tx * hw, oy - ty * hw, cz + h)

        norms[b : b + 4] = (nx, ny, 0.0)
        # cdae.py flips V on write (tvert_v = 1 - uv_v) for top-down DDS atlases.
        vb, vt = 1.0 - v1, 1.0 - v0
        uvs[b + 0] = (u0, vb)
        uvs[b + 1] = (u1, vb)
        uvs[b + 2] = (u1, vt)
        uvs[b + 3] = (u0, vt)

        t = i * 2
        tris[t + 0] = (b + 0, b + 1, b + 2)
        tris[t + 1] = (b + 0, b + 2, b + 3)

    return (
        verts,
        norms,
        uvs,
        {material: tris},
        [material],
        colors,
    )
