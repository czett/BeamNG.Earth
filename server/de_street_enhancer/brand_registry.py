"""Curated German/European retail, service, fuel & local archetype brand registry."""

from dataclasses import dataclass
import functools
import json
import math
import os
import re
import unicodedata


_HERE = os.path.dirname(os.path.abspath(__file__))
_SERVER_DIR = os.path.dirname(_HERE)
_BRANDS_JSON = os.path.join(_SERVER_DIR, "data", "brands_eu.json")

ALDI_BORDER_LAT = 51.55  # Fallback Aldi-Äquator latitude when longitude is unavailable
GENERIC_ALDI_WIKIDATAS = frozenset({"Q125054"})


@dataclass(frozen=True)
class BrandSpec:
    """Visual specification and matching rules for a German/European storefront brand."""

    key: str
    title: str
    bg_rgb: tuple[int, int, int]
    fg_rgb: tuple[int, int, int]
    accent_rgb: tuple[int, int, int] | None
    border_rgb: tuple[int, int, int] | None
    emblem: str
    wikidata: str | None
    aliases: tuple[str, ...]
    categories: tuple[str, ...]
    weight: float = 1.0
    emissive_nits: float = 35.0
    north_south: str = "all"  # "all" | "north" | "south"
    wikidatas: tuple[str, ...] = ()
    exclude_tokens: tuple[str, ...] = ()
    exclude_categories: tuple[str, ...] = ()
    category_group: str = "retail"
    is_local: bool = False
    illuminated: bool = True
    sign_style: str = "fascia"
    interior_subtype: int = 1


_GERMAN_FOLD_TRANS = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
})


def _fold_text(text: str) -> str:
    """Lowercase and fold German umlauts/ß + diacritics for matching while preserving display text."""
    s = " ".join(str(text or "").split()).lower().translate(_GERMAN_FOLD_TRANS)
    nfd = unicodedata.normalize("NFD", s)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return " ".join(stripped.split())


def _opt_rgb(val) -> tuple[int, int, int] | None:
    if val is None:
        return None
    return (int(val[0]), int(val[1]), int(val[2]))


def _load_brands_data() -> tuple[tuple[tuple[float, float], ...], tuple[BrandSpec, ...]]:
    with open(_BRANDS_JSON, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    polyline = tuple((float(lon), float(lat)) for lon, lat in raw["aldi_equator"])
    specs: list[BrandSpec] = []
    for item in raw["brands"]:
        qids = tuple(str(q).strip().upper() for q in item.get("wikidatas", ()) if str(q).strip())
        if not qids and item.get("wikidata"):
            qids = (str(item["wikidata"]).strip().upper(),)
        specs.append(
            BrandSpec(
                key=str(item["key"]),
                title=str(item["title"]),
                bg_rgb=(int(item["bg_rgb"][0]), int(item["bg_rgb"][1]), int(item["bg_rgb"][2])),
                fg_rgb=(int(item["fg_rgb"][0]), int(item["fg_rgb"][1]), int(item["fg_rgb"][2])),
                accent_rgb=_opt_rgb(item.get("accent_rgb")),
                border_rgb=_opt_rgb(item.get("border_rgb")),
                emblem=str(item.get("emblem", "none")),
                wikidata=qids[0] if qids else None,
                aliases=tuple(str(a) for a in item.get("aliases", ())),
                categories=tuple(str(c).lower() for c in item.get("categories", ())),
                weight=float(item.get("weight", 1.0)),
                emissive_nits=float(item.get("emissive_nits", 35.0)),
                north_south=str(item.get("north_south", "all")),
                wikidatas=qids,
                exclude_tokens=tuple(str(t) for t in item.get("exclude_tokens", ())),
                exclude_categories=tuple(str(c).lower() for c in item.get("exclude_categories", ())),
                category_group=str(item.get("category_group", "retail")),
                is_local=bool(item.get("is_local", False)),
                illuminated=bool(item.get("illuminated", True)),
                sign_style=str(item.get("sign_style", "fascia")),
                interior_subtype=int(item.get("interior_subtype", 1)),
            )
        )
    return polyline, tuple(specs)


ALDI_EQUATOR_POLYLINE, BRANDS = _load_brands_data()

BY_KEY: dict[str, BrandSpec] = {b.key: b for b in BRANDS}
BY_WIKIDATA: dict[str, BrandSpec] = {}
for _b in BRANDS:
    for _q in _b.wikidatas:
        BY_WIKIDATA[_q] = _b
    if _b.wikidata:
        BY_WIKIDATA.setdefault(_b.wikidata, _b)

LOCAL_ARCHETYPES: tuple[BrandSpec, ...] = tuple(b for b in BRANDS if b.is_local)

# Tier 4: ONLY local non-chain archetypes may resolve from category alone (ZERO category-to-chain hijacking).
_LOCAL_CAT_TO_BRAND: dict[str, BrandSpec] = {}
for _b in LOCAL_ARCHETYPES:
    for _c in _b.categories:
        _LOCAL_CAT_TO_BRAND.setdefault(_c, _b)

# Category-appropriate German titles when an unnamed POI has a commercial category but no brand.
_GENERIC_CATEGORY_TITLES: dict[str, str] = {
    "supermarket": "Lebensmittel",
    "grocery": "Lebensmittel",
    "convenience_store": "Nahkauf & Shop",
    "discount_store": "Sonderposten",
    "department_store": "Kaufhaus",
    "drugstore": "Drogerie",
    "cosmetics": "Kosmetik",
    "hardware_store": "Baumarkt",
    "home_improvement": "Heimwerkerbedarf",
    "electronics_store": "Elektronik",
    "mobile_phone_store": "Mobilfunk",
    "clothing_store": "Modehaus",
    "shoe_store": "Schuhhaus",
    "sporting_goods_store": "Sporthaus",
    "furniture_store": "Möbelhaus",
    "home_goods_store": "Einrichtung",
    "pet_store": "Zoohandlung",
    "fast_food": "Imbiss",
    "bank": "Bankfiliale",
    "financial_service": "Finanzberatung",
    "post_office": "Postfiliale",
    "car_dealer": "Autohaus",
    "car_rental": "Autovermietung",
    "hotel": "Hotel",
    "hostel": "Gästehaus",
    "gas_station": "Tankstelle",
    "fueling_station": "Tankstelle",
    "fuel": "Tankstelle",
}

_BOUNDARY_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _word_regex(token: str) -> re.Pattern[str]:
    pat = _BOUNDARY_RE_CACHE.get(token)
    if pat is None:
        pat = re.compile(rf"(?<!\w){re.escape(token)}(?!\w)", re.UNICODE)
        _BOUNDARY_RE_CACHE[token] = pat
    return pat


# Pre-compile Tier 2 folded aliases sorted longest-first so specific chains ("globus baumarkt",
# "netto scottie", "baywa bau") always win over shorter prefixes ("globus", "netto").
_TIER2_ALIAS_RULES: list[tuple[str, re.Pattern[str], BrandSpec]] = []
for _idx, _b in enumerate(BRANDS):
    if _b.key in ("aldi_sued", "aldi_nord"):
        continue
    _seen_folded: set[str] = set()
    for _raw_alias in _b.aliases:
        _fa = _fold_text(_raw_alias)
        if not _fa or _fa in _seen_folded:
            continue
        _seen_folded.add(_fa)
        _TIER2_ALIAS_RULES.append((_fa, _word_regex(_fa), _b))
_TIER2_ALIAS_RULES.sort(key=lambda item: (-len(item[0]), item[2].is_local))

# Pre-compile Tier 3 fuzzy candidates (chain aliases length >= 5, plus folded exclude_tokens).
_TIER3_GENERIC_WORDS = frozenset({
    "supermarkt", "baumarkt", "drogerie", "tankstelle", "apotheke", "baeckerei",
    "metzgerei", "restaurant", "gasthaus", "gasthof", "friseur", "laden",
    "markt", "shop", "store", "haus", "platz", "strasse", "center", "zentrum",
    "filiale", "fachmarkt", "gmbh", "deutschland", "germany", "station",
})
_TIER3_CANDIDATES: list[tuple[str, BrandSpec]] = []
for _b in BRANDS:
    if _b.is_local or _b.key in ("aldi_sued", "aldi_nord"):
        continue
    _seen_t3: set[str] = set()
    for _raw_alias in _b.aliases:
        _fa = _fold_text(_raw_alias)
        if len(_fa) >= 5 and _fa not in _seen_t3 and _fa not in _TIER3_GENERIC_WORDS:
            _seen_t3.add(_fa)
            _TIER3_CANDIDATES.append((_fa, _b))
    _ft = _fold_text(_b.title)
    if len(_ft) >= 5 and _ft not in _seen_t3 and _ft not in _TIER3_GENERIC_WORDS:
        _TIER3_CANDIDATES.append((_ft, _b))

_SPEC_EXCLUDE_RES: dict[str, tuple[re.Pattern[str], ...]] = {
    b.key: tuple(_word_regex(_fold_text(tok)) for tok in b.exclude_tokens if _fold_text(tok))
    for b in BRANDS
}

_ALDI_WORD_RE = _word_regex("aldi")
_ALDI_NORD_RE = _word_regex("aldi nord")
_ALDI_SUED_RE = _word_regex("aldi sued")
_TOKEN_SPLIT_RE = re.compile(r"[^\w]+", re.UNICODE)


def aldi_border_lat_at(lon: float | None) -> float:
    """Interpolate the 14-point Aldi-Äquator latitude at longitude `lon`."""
    if lon is None or not ALDI_EQUATOR_POLYLINE:
        return ALDI_BORDER_LAT
    x = float(lon)
    if x <= ALDI_EQUATOR_POLYLINE[0][0]:
        return ALDI_EQUATOR_POLYLINE[0][1]
    if x >= ALDI_EQUATOR_POLYLINE[-1][0]:
        return ALDI_EQUATOR_POLYLINE[-1][1]
    for i in range(len(ALDI_EQUATOR_POLYLINE) - 1):
        lon0, lat0 = ALDI_EQUATOR_POLYLINE[i]
        lon1, lat1 = ALDI_EQUATOR_POLYLINE[i + 1]
        if lon0 <= x <= lon1:
            span = lon1 - lon0
            if span <= 1e-12:
                return lat0
            t = (x - lon0) / span
            return lat0 + t * (lat1 - lat0)
    return ALDI_BORDER_LAT


def is_aldi_north(lat: float | None, lon: float | None = None) -> bool:
    """Return True if `(lat, lon)` lies north of the Aldi-Äquator."""
    if lat is None:
        return False
    border = aldi_border_lat_at(lon) if lon is not None else ALDI_BORDER_LAT
    return float(lat) >= border


def _regional_aldi_flag(is_north: bool) -> BrandSpec:
    return BY_KEY["aldi_nord"] if is_north else BY_KEY["aldi_sued"]


def _regional_aldi(lat: float | None, lon: float | None = None) -> BrandSpec:
    return _regional_aldi_flag(is_aldi_north(lat, lon))


def normalize_label(text: str, max_len: int = 24) -> str:
    """Trim whitespace and shorten overly long commercial POI names cleanly."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip(" -/") + "."


def _is_excluded(spec: BrandSpec, folded_text: str, cat: str) -> bool:
    if cat and spec.exclude_categories and cat in spec.exclude_categories:
        return True
    excl_res = _SPEC_EXCLUDE_RES.get(spec.key, ())
    if not excl_res:
        return False
    check_text = f"{folded_text} {cat}".strip() if cat else folded_text
    return any(pat.search(check_text) for pat in excl_res)


def _damerau_levenshtein_bounded(a: str, b: str, max_dist: int = 2) -> int:
    """Optimal String Alignment (Damerau-Levenshtein) bounded by `max_dist`."""
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if a == b:
        return 0
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        dp[i][0] = i
    for j in range(lb + 1):
        dp[0][j] = j
    for i in range(1, la + 1):
        row_min = max_dist + 1
        ai = a[i - 1]
        for j in range(1, lb + 1):
            bj = b[j - 1]
            cost = 0 if ai == bj else 1
            val = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == bj:
                val = min(val, dp[i - 2][j - 2] + cost)
            dp[i][j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
    return dp[la][lb]


def _fuzzy_match(folded_brand: str, folded_name: str, cat: str) -> BrandSpec | None:
    """Tier 3 bounded Damerau-Levenshtein (>= 0.88) match against chain aliases."""
    queries: list[str] = []
    for s in (folded_brand, folded_name):
        if not s:
            continue
        if len(s) >= 5 and s not in _TIER3_GENERIC_WORDS:
            queries.append(s)
        for tok in _TOKEN_SPLIT_RE.split(s):
            if len(tok) >= 5 and tok not in _TIER3_GENERIC_WORDS and tok not in queries:
                queries.append(tok)
    if not queries:
        return None

    joined_for_excl = f"{folded_brand} {folded_name}".strip()
    best_sim = 0.88 - 1e-9
    best_spec: BrandSpec | None = None
    for q in queries:
        lq = len(q)
        for alias, spec in _TIER3_CANDIDATES:
            la = len(alias)
            if abs(lq - la) > 2:
                continue
            dist = _damerau_levenshtein_bounded(q, alias, max_dist=2)
            if dist > 2:
                continue
            sim = 1.0 - (dist / float(max(lq, la)))
            if sim > best_sim and not _is_excluded(spec, joined_for_excl, cat):
                best_sim = sim
                best_spec = spec
    return best_spec


def _match_aldi_text(folded_text: str, is_north: bool) -> BrandSpec | None:
    if not _ALDI_WORD_RE.search(folded_text):
        return None
    if _ALDI_NORD_RE.search(folded_text):
        return BY_KEY["aldi_nord"]
    if _ALDI_SUED_RE.search(folded_text):
        return BY_KEY["aldi_sued"]
    return _regional_aldi_flag(is_north)


@functools.lru_cache(maxsize=4096)
def _match_poi_cached(
    qid: str,
    raw_brand: str,
    raw_name: str,
    cat: str,
    is_north: bool,
) -> tuple[BrandSpec | None, str]:
    # Tier 1: Multi-QID Wikidata exact lookup (NEVER override explicit Aldi Nord / Aldi Süd QIDs)
    if qid:
        if qid in GENERIC_ALDI_WIKIDATAS:
            spec = _regional_aldi_flag(is_north)
            return spec, spec.title
        if qid in BY_WIKIDATA:
            spec = BY_WIKIDATA[qid]
            label = normalize_label(raw_name) if (raw_name and spec.is_local) else spec.title
            return spec, label

    folded_brand = _fold_text(raw_brand)
    folded_name = _fold_text(raw_name)
    folded_joined = f"{folded_brand} {folded_name}".strip()

    # Tier 2: Unicode/German-fold word-boundary matching with exclude_tokens & longest-alias priority
    if folded_joined:
        aldi_spec = _match_aldi_text(folded_brand or folded_joined, is_north) or _match_aldi_text(folded_joined, is_north)
        if aldi_spec is not None:
            return aldi_spec, aldi_spec.title

        for search_text in (folded_brand, folded_joined) if folded_brand else (folded_joined,):
            for _alias, pat, spec in _TIER2_ALIAS_RULES:
                if pat.search(search_text) and not _is_excluded(spec, folded_joined, cat):
                    label = normalize_label(raw_name) if (raw_name and spec.is_local) else spec.title
                    return spec, label

        # Tier 3: Bounded Damerau-Levenshtein (>= 0.88) typo resilience on chain brands
        fuzzy_spec = _fuzzy_match(folded_brand, folded_name, cat)
        if fuzzy_spec is not None:
            return fuzzy_spec, fuzzy_spec.title

    # Tier 4: Local non-chain archetype only (ZERO category-to-chain hijacking)
    if cat:
        local_spec = _LOCAL_CAT_TO_BRAND.get(cat)
        if local_spec is not None:
            label = normalize_label(raw_name or raw_brand) if (raw_name or raw_brand) else local_spec.title
            return local_spec, label
        if raw_name or raw_brand:
            return BY_KEY["local_shop"], normalize_label(raw_name or raw_brand)
        if cat in _GENERIC_CATEGORY_TITLES:
            return BY_KEY["local_shop"], _GENERIC_CATEGORY_TITLES[cat]

    if raw_name:
        return BY_KEY["local_shop"], normalize_label(raw_name)
    return None, ""


def match_poi(
    brand_wikidata: str | None,
    brand_name: str | None,
    name: str | None,
    category: str | None,
    lat: float | None = None,
    lon: float | None = None,
) -> tuple[BrandSpec | None, str]:
    """Resolve an Overture `places` POI onto a curated `BrandSpec` and display text."""
    qid = str(brand_wikidata or "").strip().upper()
    raw_brand = " ".join(str(brand_name or "").split())
    raw_name = " ".join(str(name or "").split())
    cat = str(category or "").strip().lower()
    north = is_aldi_north(lat, lon)
    return _match_poi_cached(qid, raw_brand, raw_name, cat, north)


LOCAL_INDEPENDENT_SHOPS: tuple[tuple[str, str], ...] = (
    ("baeckerei", "Bäckerei"),
    ("metzgerei", "Metzgerei"),
    ("gasthof", "Gasthof"),
    ("dorfkrug", "Dorfkrug"),
    ("biergarten", "Biergarten"),
    ("friseur", "Friseur"),
    ("blumen", "Blumen"),
    ("buchhandlung", "Buchhandlung"),
    ("optiker", "Optiker"),
    ("eiscafe", "Eiscafé"),
    ("kiosk_local", "Kiosk"),
    ("schneider", "Schneiderei"),
    ("schuhhaus", "Schuhhaus"),
    ("weinhandlung", "Weinhandlung"),
    ("arztpraxis", "Arztpraxis"),
    ("rechtsanwalt", "Rechtsanwalt"),
    ("autowerkstatt", "Autowerkstatt"),
    ("cafe_local", "Café"),
)


_NO_RANDOM_FALLBACK_GROUPS = frozenset({"fuel", "hotel"})
_NO_RANDOM_FALLBACK_KEYS = frozenset({"local_shop"})


def fallback_brand(
    seed: float,
    lat: float | None,
    cls: str = "",
    local_seed: float | None = None,
    lon: float | None = None,
) -> tuple[BrandSpec, str]:
    """Deterministically select an authentic regional German brand or local storefront for an unnamed facade."""
    low_cls = (cls or "").lower()
    is_north = is_aldi_north(lat, lon)
    if low_cls == "supermarket":
        pool = [BY_KEY["rewe"], BY_KEY["edeka"], _regional_aldi_flag(is_north), BY_KEY["lidl"], BY_KEY["penny"], BY_KEY["netto"]]
    elif low_cls in ("restaurant", "cafe", "fast_food"):
        pool = [BY_KEY["baeckerei"], BY_KEY["backwerk"], BY_KEY["kamps"], BY_KEY["doener"], BY_KEY["gasthof"]]
    else:
        ls = float(seed if local_seed is None else local_seed)
        if ls < 0.42:
            idx = int(max(0.0, min(0.999999, ls / 0.42)) * len(LOCAL_INDEPENDENT_SHOPS))
            b_key, b_lbl = LOCAL_INDEPENDENT_SHOPS[idx]
            return BY_KEY[b_key], b_lbl
        ns = "north" if is_north else "south"
        pool = [
            b
            for b in BRANDS
            if b.key not in _NO_RANDOM_FALLBACK_KEYS
            and b.category_group not in _NO_RANDOM_FALLBACK_GROUPS
            and (b.north_south == "all" or b.north_south == ns)
        ]

    total = math.fsum(b.weight for b in pool)
    target = max(0.0, min(0.999999, float(seed))) * total
    acc = 0.0
    for b in pool:
        acc += b.weight
        if target <= acc:
            return b, b.title
    return pool[-1], pool[-1].title
