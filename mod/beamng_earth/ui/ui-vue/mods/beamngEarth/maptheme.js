// Theme, map style, persisted map/nav settings, speed-adaptive auto-zoom, and smooth fly-to math.
// Pure module — tested directly under Node (mod/tests/test_maptheme.mjs).
import { clampLat, wrapLon, MIN_Z, MAX_Z } from "./mapmath.js"

export const SETTINGS_KEY = "beamngEarth.map.settings.v1"
export const CACHE_OVERLAY_KEY = "beamngEarth.map.cacheOverlay.v2"
export const LEGACY_CACHE_KEYS = Object.freeze([
  "beamngEarth.map.cacheOverlay",
  "beamngEarth.map.cacheMode",
  "beamngEarthMapCache",
])

export const VALID_THEMES = new Set(["light", "dark", "auto"])
export const VALID_STYLES = new Set(["standard", "hybrid", "terrain"])
export const VALID_UNITS = new Set(["metric", "imperial"])
export const VALID_CACHE_OVERLAYS = new Set(["off", "world", "elevation"])

export const DEFAULT_MAP_SETTINGS = Object.freeze({
  theme: "auto",           // "light" | "dark" | "auto"
  style: "standard",       // "standard" | "hybrid" | "terrain"
  buildings3d: true,       // 2.5D/3D building footprints & extrusions when z >= 15.5
  poiPins: true,           // Interactive POI pins (fuel, EV, supermarkets, transit, landmarks)
  speedCameras: true,      // Speed camera / Blitzer pins
  telemetryGrid: false,    // Lat/Lon telemetry grid overlay (default OFF)
  routeChevrons: true,     // Directional chevrons along active route polyline
  autoZoom: true,          // Speed-adaptive auto-zoom when Follow Vehicle is active
  chimeEnabled: true,      // Turn-by-turn approach audio chimes
  units: "metric",         // "metric" (km/h, m/km) | "imperial" (mph, ft/mi)
  cacheOverlay: "off",     // "off" (default) | "world" | "elevation"
})

export function sanitizeCacheOverlay(val) {
  return typeof val === "string" && VALID_CACHE_OVERLAYS.has(val) ? val : "off"
}

export function clearLegacyCacheKeys(storage) {
  if (!storage || typeof storage.removeItem !== "function") return
  for (const k of LEGACY_CACHE_KEYS) {
    try { storage.removeItem(k) } catch (e) { /* storage blocked */ }
  }
}

export function loadCacheOverlay(storage) {
  if (!storage || typeof storage.getItem !== "function") return "off"
  // Reset/migrate any previously stuck legacy cache flags so existing profiles open clean
  clearLegacyCacheKeys(storage)
  try {
    return sanitizeCacheOverlay(storage.getItem(CACHE_OVERLAY_KEY))
  } catch (e) {
    return "off"
  }
}

export function saveCacheOverlay(storage, val) {
  const clean = sanitizeCacheOverlay(val)
  clearLegacyCacheKeys(storage)
  if (storage && typeof storage.setItem === "function") {
    try { storage.setItem(CACHE_OVERLAY_KEY, clean) } catch (e) { /* storage blocked */ }
  }
  return clean
}

export function sanitizeMapSettings(raw) {
  const src = raw && typeof raw === "object" ? raw : {}
  return {
    theme: VALID_THEMES.has(src.theme) ? src.theme : DEFAULT_MAP_SETTINGS.theme,
    style: VALID_STYLES.has(src.style) ? src.style : DEFAULT_MAP_SETTINGS.style,
    buildings3d: typeof src.buildings3d === "boolean" ? src.buildings3d : DEFAULT_MAP_SETTINGS.buildings3d,
    poiPins: typeof src.poiPins === "boolean" ? src.poiPins : DEFAULT_MAP_SETTINGS.poiPins,
    speedCameras: typeof src.speedCameras === "boolean" ? src.speedCameras : DEFAULT_MAP_SETTINGS.speedCameras,
    telemetryGrid: typeof src.telemetryGrid === "boolean" ? src.telemetryGrid : DEFAULT_MAP_SETTINGS.telemetryGrid,
    routeChevrons: typeof src.routeChevrons === "boolean" ? src.routeChevrons : DEFAULT_MAP_SETTINGS.routeChevrons,
    autoZoom: typeof src.autoZoom === "boolean" ? src.autoZoom : DEFAULT_MAP_SETTINGS.autoZoom,
    chimeEnabled: typeof src.chimeEnabled === "boolean" ? src.chimeEnabled : DEFAULT_MAP_SETTINGS.chimeEnabled,
    units: VALID_UNITS.has(src.units) ? src.units : DEFAULT_MAP_SETTINGS.units,
    cacheOverlay: sanitizeCacheOverlay(src.cacheOverlay),
  }
}

export function loadMapSettings(storage) {
  if (!storage || typeof storage.getItem !== "function") return { ...DEFAULT_MAP_SETTINGS }
  const cacheOverlay = loadCacheOverlay(storage)
  try {
    const raw = storage.getItem(SETTINGS_KEY)
    if (!raw) return { ...DEFAULT_MAP_SETTINGS, cacheOverlay }
    const parsed = sanitizeMapSettings(JSON.parse(raw))
    return { ...parsed, cacheOverlay }
  } catch (e) {
    return { ...DEFAULT_MAP_SETTINGS, cacheOverlay }
  }
}

export function saveMapSettings(storage, settings) {
  const clean = sanitizeMapSettings(settings)
  if (storage && typeof storage.setItem === "function") {
    try { storage.setItem(SETTINGS_KEY, JSON.stringify(clean)) } catch (e) { /* storage blocked */ }
  }
  return clean
}

export function mergeNavPrefs(current, nav) {
  if (!nav || typeof nav !== "object") return sanitizeMapSettings(current)
  const next = { ...sanitizeMapSettings(current) }
  if (VALID_THEMES.has(nav.mapTheme)) next.theme = nav.mapTheme
  if (VALID_STYLES.has(nav.mapStyle)) next.style = nav.mapStyle
  if (typeof nav.buildings3d === "boolean") next.buildings3d = nav.buildings3d
  if (typeof nav.poiPins === "boolean") next.poiPins = nav.poiPins
  if (typeof nav.speedCameras === "boolean") next.speedCameras = nav.speedCameras
  if (typeof nav.telemetryGrid === "boolean") next.telemetryGrid = nav.telemetryGrid
  if (typeof nav.routeChevrons === "boolean") next.routeChevrons = nav.routeChevrons
  if (typeof nav.autoZoom === "boolean") next.autoZoom = nav.autoZoom
  if (typeof nav.chimeEnabled === "boolean") next.chimeEnabled = nav.chimeEnabled
  if (VALID_UNITS.has(nav.units)) next.units = nav.units
  if (typeof nav.cacheOverlay === "string" && VALID_CACHE_OVERLAYS.has(nav.cacheOverlay)) next.cacheOverlay = nav.cacheOverlay
  return next
}

// Resolve "light" | "dark" | "auto" against in-game weather/time-of-day.
export function resolveTheme(pref, weather, navIsNight = false) {
  if (pref === "light") return "light"
  if (pref === "dark") return "dark"
  if (weather && typeof weather.night === "boolean") return weather.night ? "dark" : "light"
  if (weather && typeof weather.localTime === "string") {
    const m = weather.localTime.match(/^(\d{1,2}):(\d{2})/)
    if (m) {
      const hr = Number(m[1])
      return (hr < 6 || hr >= 20) ? "dark" : "light"
    }
  }
  return navIsNight ? "dark" : "light"
}

// Map style -> tile layers & CSS tile filter class for the active theme.
export function mapStyleConfig(style, resolvedTheme) {
  const dark = resolvedTheme === "dark"
  if (style === "hybrid") {
    return {
      style: "hybrid",
      tileBase: "sat",
      useLabels: true,
      tileClass: dark ? "tile-hybrid-dark" : "tile-hybrid-light",
    }
  }
  if (style === "terrain") {
    return {
      style: "terrain",
      tileBase: "map",
      useLabels: true,
      tileClass: dark ? "tile-terrain-dark" : "tile-terrain-light",
    }
  }
  // "standard": crisp Apple-Maps-style vector Light / Dark
  return {
    style: "standard",
    tileBase: "map",
    useLabels: true,
    tileClass: dark ? "tile-standard-dark" : "tile-standard-light",
  }
}

// Speed-adaptive target zoom when Follow Vehicle + Auto-Zoom are enabled.
export function speedAdaptiveZoom(speedKph) {
  const s = Math.max(0, Number(speedKph) || 0)
  if (s <= 25) return 16.4
  if (s <= 55) return 15.6
  if (s <= 95) return 14.7
  if (s <= 135) return 13.8
  return 13.0
}

// Smooth cubic ease-out fly-to interpolation.
export function flyToStep(anim, nowMs) {
  if (!anim) return null
  const dur = Math.max(1, anim.durationMs || 420)
  const rawT = Math.max(0, Math.min(1, (nowMs - anim.t0) / dur))
  const ease = 1 - Math.pow(1 - rawT, 3)
  const lat = clampLat(anim.lat0 + (anim.lat1 - anim.lat0) * ease)
  const lon = wrapLon(anim.lon0 + anim.dLon * ease)
  const z = Math.max(MIN_Z, Math.min(MAX_Z, anim.z0 + (anim.z1 - anim.z0) * ease))
  return { lat, lon, z, done: rawT >= 1 }
}

// Format distance in metric (m / km) or imperial (ft / mi).
export function formatDistance(meters, units = "metric") {
  const m = Math.max(0, Number(meters) || 0)
  if (units === "imperial") {
    const ft = m * 3.28084
    if (ft < 1000) return `${Math.max(10, Math.round(ft / 10) * 10)} ft`
    const mi = m / 1609.344
    return `${mi >= 10 ? Math.round(mi) : mi.toFixed(1)} mi`
  }
  if (m < 1000) {
    if (m >= 100) return `${Math.round(m / 10) * 10} m`
    if (m >= 20) return `${Math.round(m / 5) * 5} m`
    return `${Math.round(m)} m`
  }
  const km = m / 1000
  return `${km >= 10 ? Math.round(km) : km.toFixed(1)} km`
}

export function formatSpeed(speedKph, units = "metric") {
  const k = Math.max(0, Number(speedKph) || 0)
  return units === "imperial" ? `${Math.round(k * 0.621371)} mph` : `${Math.round(k)} km/h`
}
