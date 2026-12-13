// Interactive POI categorization, brand colors, crisp SVG icon paths, and spatial clustering.
// Pure module — tested directly under Node (mod/tests/test_mappois.mjs).

export const POI_ICONS = {
  fuel: "M4 20V5a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v15M3 20h13M7 7h5v4H7zM15 9h1.5a1.5 1.5 0 0 1 1.5 1.5V16a2 2 0 0 0 4 0V9.5L19.5 7",
  ev: "M13 2 4 14h7l-1 8 9-12h-7l1-8Z",
  shop: "M6 8h12l-1 11a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2L6 8Zm3 0V6a3 3 0 0 1 6 0v2",
  transit: "M6 4h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm0 8h12M9 15h.01M15 15h.01M8 18l-2 3m10-3 2 3",
  camera: "M4 8a2 2 0 0 1 2-2h2l1.5-2h5L16 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8Zm8 2a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z",
  landmark: "M12 3 4 8h16l-8-5ZM6 10v7m4-7v7m4-7v7m4-7v7M4 20h16",
  place: "M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 1 1 13 0c0 5.4-6.5 11-6.5 11Zm0-8.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
}

const BRAND_COLORS = [
  // German / European & US fuel brands
  ["aral", "#0066B3", "Aral"],
  ["shell", "#DD1D21", "Shell"],
  ["esso", "#E31837", "Esso"],
  ["total", "#EF4444", "TotalEnergies"],
  ["jet", "#CA8A04", "JET"],
  ["bp", "#15803D", "BP"],
  ["omv", "#005AA9", "OMV"],
  ["hem", "#047857", "HEM"],
  ["avia", "#C8102E", "AVIA"],
  ["star", "#DC2626", "star"],
  ["agip", "#D97706", "Eni"],
  ["eni", "#D97706", "Eni"],
  ["chevron", "#005DAA", "Chevron"],
  ["exxon", "#E31837", "Exxon"],
  ["mobil", "#0066B2", "Mobil"],
  // EV networks
  ["tesla", "#E31937", "Tesla"],
  ["ionity", "#1D4ED8", "IONITY"],
  ["enbw", "#D97706", "EnBW"],
  ["fastned", "#CA8A04", "Fastned"],
  // Supermarkets / retail
  ["rewe", "#CC071E", "REWE"],
  ["edeka", "#005CA9", "EDEKA"],
  ["aldi", "#004494", "ALDI"],
  ["lidl", "#0050AA", "LIDL"],
  ["kaufland", "#E10915", "Kaufland"],
  ["netto", "#D92B2B", "Netto"],
  ["penny", "#CD1719", "PENNY"],
  ["rossmann", "#C8102E", "Rossmann"],
  ["dm", "#1E3A8A", "dm"],
]

const KIND_META = {
  fuel: { label: "Fuel Station", color: "#FF6600" },
  ev: { label: "EV Charger", color: "#0EA5E9" },
  shop: { label: "Shop", color: "#10B981" },
  transit: { label: "Transit", color: "#2563EB" },
  camera: { label: "Speed Camera", color: "#EF4444" },
  landmark: { label: "Landmark", color: "#D97706" },
  place: { label: "Saved Place", color: "#FF6600" },
}

const metaCache = new WeakMap()

export function poiMeta(item) {
  if (item && typeof item === "object") {
    const cached = metaCache.get(item)
    if (cached) return cached
  }
  const kind = (item && item.kind) || "place"
  const base = KIND_META[kind] || KIND_META.place
  const hay = `${item && item.brand ? item.brand : ""} ${item && item.name ? item.name : ""}`.toLowerCase()
  let res = null
  for (let i = 0; i < BRAND_COLORS.length; i++) {
    const [key, color, badge] = BRAND_COLORS[i]
    if (hay.includes(key)) {
      res = { kind, label: badge, color, icon: POI_ICONS[kind] || POI_ICONS.place }
      break
    }
  }
  if (!res) res = { kind, label: base.label, color: base.color, icon: POI_ICONS[kind] || POI_ICONS.place }
  if (item && typeof item === "object") metaCache.set(item, res)
  return res
}

// Progressive Google-Maps-style zoom tiers & importance scoring.
export function zoomTierConfig(z) {
  if (z < 13.0) return { maxTier: 0, maxPins: 25 }
  if (z < 15.0) return { maxTier: 1, maxPins: 25 }
  if (z < 16.8) return { maxTier: 2, maxPins: 45 }
  return { maxTier: 3, maxPins: 70 }
}

const TIER2_SUBKINDS = new Set(["supermarket", "retail", "restaurant", "cafe", "parking", "mall", "department_store"])
const TIER3_SUBKINDS = new Set(["atm", "kiosk", "convenience", "bakery", "small_shop", "vending_machine"])

export function poiTierAndScore(item) {
  if (!item) return { tier: 3, score: 0 }
  const kind = item.kind || "place"
  const sub = String(item.subkind || item.category || "").toLowerCase()
  const imp = Number.isFinite(Number(item.importance)) ? Number(item.importance) : 0
  const hasBrand = Boolean(item.brand)
  const hasName = Boolean(item.name && String(item.name).trim())

  // Tier 0: cities & highway interchanges
  if (item.tier === 0 || kind === "place" || sub === "city" || sub === "town" || sub === "interchange" || sub === "motorway_junction") {
    return { tier: 0, score: 100 + imp }
  }
  // Tier 1: rail stations, major fuel, landmarks, speed cameras
  if (kind === "landmark" || kind === "transit" || kind === "fuel" || kind === "camera") {
    const base = kind === "landmark" ? 85 : kind === "transit" ? 80 : kind === "fuel" ? 75 : 70
    return { tier: 1, score: base + (hasBrand ? 10 : 0) + (hasName ? 3 : 0) + imp }
  }
  // Tier 2: supermarkets, retail, restaurants, parking
  if (kind === "restaurant" || kind === "parking" || kind === "supermarket" || TIER2_SUBKINDS.has(sub) || (kind === "shop" && !TIER3_SUBKINDS.has(sub) && (hasBrand || hasName))) {
    return { tier: 2, score: 55 + (hasBrand ? 10 : 0) + (hasName ? 3 : 0) + imp }
  }
  // Tier 3: EV chargers, ATMs, small shops
  return { tier: 3, score: (kind === "ev" ? 40 : 30) + (hasBrand ? 8 : 0) + imp }
}

export function filterPoisByZoom(items, z = 14, { poiPins = true, speedCameras = true } = {}) {
  if (!Array.isArray(items) || !items.length) return []
  const { maxTier, maxPins } = zoomTierConfig(z)
  const out = []
  for (let i = 0; i < items.length; i++) {
    const it = items[i]
    if (!it || !Number.isFinite(Number(it.lat)) || !Number.isFinite(Number(it.lon))) continue
    const isCam = it.kind === "camera"
    if (isCam && !speedCameras) continue
    if (!isCam && !poiPins) continue
    const { tier, score } = poiTierAndScore(it)
    if (tier > maxTier) continue
    out.push({ item: it, score, idx: i })
  }
  out.sort((a, b) => (b.score - a.score) || (a.idx - b.idx))
  return out.slice(0, maxPins).map(e => e.item)
}

// Grid-based spatial clustering & decluttering for interactive POI pins.
// Viewport-culls and caps candidates BEFORE resolving brand metadata; at z >= 15.2 pins expand with decluttered labels.
export function clusterPois(items, { z = 14, screen, width = 1280, height = 720, poiPins = true, speedCameras = true } = {}) {
  if (!Array.isArray(items) || !items.length || typeof screen !== "function") return []
  const { maxTier, maxPins } = zoomTierConfig(z)
  const rawCands = []
  const maxX = width + 36, maxY = height + 36
  for (let i = 0; i < items.length; i++) {
    const it = items[i]
    if (!it) continue
    const lat = Number(it.lat), lon = Number(it.lon)
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue
    const isCam = it.kind === "camera"
    if (isCam && !speedCameras) continue
    if (!isCam && !poiPins) continue
    const { tier, score } = poiTierAndScore(it)
    if (tier > maxTier) continue
    const s = screen(lat, lon)
    if (s.x < -36 || s.y < -36 || s.x > maxX || s.y > maxY) continue
    rawCands.push({ it, sx: s.x, sy: s.y, score, idx: i })
  }
  if (!rawCands.length) return []
  rawCands.sort((a, b) => (b.score - a.score) || (a.idx - b.idx))
  const limit = Math.min(rawCands.length, maxPins)
  const filtered = new Array(limit)
  for (let i = 0; i < limit; i++) {
    const c = rawCands[i]
    const meta = poiMeta(c.it)
    filtered[i] = { ...c.it, sx: c.sx, sy: c.sy, color: meta.color, badge: meta.label, icon: meta.icon }
  }

  if (z >= 15.2) {
    return declutterLabels(filtered, width, height)
  }

  // Spatial cell clustering (44 px grid)
  const cellPx = z < 13.5 ? 52 : 42
  const buckets = new Map()
  for (let i = 0; i < filtered.length; i++) {
    const m = filtered[i]
    const key = `${Math.floor(m.sx / cellPx)},${Math.floor(m.sy / cellPx)}`
    let b = buckets.get(key)
    if (!b) { b = []; buckets.set(key, b) }
    b.push(m)
  }

  const out = []
  for (const list of buckets.values()) {
    if (list.length === 1) {
      out.push({ ...list[0], cluster: false, count: 1, showLabel: false })
    } else {
      let sx = 0, sy = 0, lat = 0, lon = 0
      for (const it of list) { sx += it.sx; sy += it.sy; lat += Number(it.lat); lon += Number(it.lon) }
      const n = list.length
      out.push({
        id: `cl_${Math.round(sx / n)}_${Math.round(sy / n)}_${n}`,
        cluster: true,
        count: n,
        sx: sx / n,
        sy: sy / n,
        lat: lat / n,
        lon: lon / n,
        kind: list[0].kind,
        color: list[0].color,
        name: `${n} places`,
        items: list,
        showLabel: false,
      })
    }
  }
  return out
}

function declutterLabels(markers, width, height) {
  const ICON_R = 13
  const hit = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1
  const icons = markers.map(m => ({ x0: m.sx - ICON_R, x1: m.sx + ICON_R, y0: m.sy - ICON_R, y1: m.sy + ICON_R }))
  const order = markers.map((m, i) => ({ m, i, d: (m.sx - width / 2) ** 2 + (m.sy - height / 2) ** 2 }))
    .sort((a, b) => a.d - b.d)
  const boxes = []
  const show = new Set()
  for (const { m, i } of order) {
    const label = String(m.name || m.badge || "")
    if (!label) continue
    const box = { x0: m.sx + ICON_R + 2, x1: m.sx + ICON_R + 12 + label.length * 6.8, y0: m.sy - 10, y1: m.sy + 10 }
    if (boxes.some(b => hit(box, b)) || icons.some((b, j) => j !== i && hit(box, b))) continue
    boxes.push(box)
    show.add(i)
  }
  return markers.map((m, i) => ({ ...m, cluster: false, count: 1, showLabel: show.has(i) }))
}
