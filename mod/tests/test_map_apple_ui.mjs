// node mod/tests/test_map_apple_ui.mjs
// Tests for BeamNG Dev Look × Apple map settings persistence, theme switching,
// 3D building footprints, route chevrons, POI clustering/brand badges, and minimap HUD syntax.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import * as mt from "../beamng_earth/ui/ui-vue/mods/beamngEarth/maptheme.js"
import * as mb from "../beamng_earth/ui/ui-vue/mods/beamngEarth/mapbuildings.js"
import * as mv from "../beamng_earth/ui/ui-vue/mods/beamngEarth/mapvector.js"
import * as poi from "../beamng_earth/ui/ui-vue/mods/beamngEarth/mappois.js"

// 1. Persisted map & navigation settings
{
  const mem = new Map()
  const storage = {
    getItem: k => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
  }
  const def = mt.loadMapSettings(storage)
  assert.equal(def.theme, "auto")
  assert.equal(def.style, "standard")
  assert.equal(def.buildings3d, true)
  assert.equal(def.poiPins, true)
  assert.equal(def.speedCameras, true)
  assert.equal(def.telemetryGrid, false, "Lat/Lon grid defaults OFF")
  assert.equal(def.routeChevrons, true)
  assert.equal(def.autoZoom, true)
  assert.equal(def.chimeEnabled, true)
  assert.equal(def.units, "metric")

  mt.saveMapSettings(storage, {
    ...def,
    theme: "light",
    style: "hybrid",
    buildings3d: false,
    telemetryGrid: true,
    units: "imperial",
  })
  const reloaded = mt.loadMapSettings(storage)
  assert.equal(reloaded.theme, "light")
  assert.equal(reloaded.style, "hybrid")
  assert.equal(reloaded.buildings3d, false)
  assert.equal(reloaded.telemetryGrid, true)
  assert.equal(reloaded.units, "imperial")

  // Invalid values are sanitized cleanly
  const clean = mt.sanitizeMapSettings({ theme: "neon", style: "wireframe", units: "knots", telemetryGrid: "yes" })
  assert.equal(clean.theme, "auto")
  assert.equal(clean.style, "standard")
  assert.equal(clean.units, "metric")
  assert.equal(clean.telemetryGrid, false)

  // Remote nav prefs merge cleanly
  const merged = mt.mergeNavPrefs(def, { mapTheme: "dark", mapStyle: "terrain", routeChevrons: false, units: "imperial" })
  assert.equal(merged.theme, "dark")
  assert.equal(merged.style, "terrain")
  assert.equal(merged.routeChevrons, false)
  assert.equal(merged.units, "imperial")
}

// 2. Theme switching (Light / Dark / Auto synced with weather & time-of-day)
{
  assert.equal(mt.resolveTheme("light", { night: true }), "light")
  assert.equal(mt.resolveTheme("dark", { night: false }), "dark")
  assert.equal(mt.resolveTheme("auto", { night: true }), "dark")
  assert.equal(mt.resolveTheme("auto", { night: false }), "light")
  assert.equal(mt.resolveTheme("auto", { localTime: "22:15" }), "dark")
  assert.equal(mt.resolveTheme("auto", { localTime: "13:30" }), "light")
  assert.equal(mt.resolveTheme("auto", null, true), "dark")
  assert.equal(mt.resolveTheme("auto", null, false), "light")

  // Map styles
  assert.equal(mt.mapStyleConfig("standard", "light").tileBase, "map")
  assert.equal(mt.mapStyleConfig("standard", "dark").tileClass, "tile-standard-dark")
  assert.equal(mt.mapStyleConfig("hybrid", "dark").tileBase, "sat")
  assert.equal(mt.mapStyleConfig("hybrid", "light").useLabels, true)
  assert.equal(mt.mapStyleConfig("terrain", "light").tileClass, "tile-terrain-light")

  // Speed-adaptive auto-zoom & smooth fly-to
  assert.ok(mt.speedAdaptiveZoom(15) > mt.speedAdaptiveZoom(120))
  const mid = mt.flyToStep({ lat0: 51, lon0: 7, z0: 12, lat1: 52, dLon: 1, z1: 16, t0: 1000, durationMs: 400 }, 1200)
  assert.ok(mid.lat > 51.5 && mid.lat < 52 && mid.done === false)
  const end = mt.flyToStep({ lat0: 51, lon0: 7, z0: 12, lat1: 52, dLon: 1, z1: 16, t0: 1000, durationMs: 400 }, 1500)
  assert.equal(end.done, true)
  assert.equal(end.lat, 52)
  assert.equal(end.z, 16)
}

// 3. 3D Building footprints & extrusions (z >= 16.0) + route chevrons
{
  assert.equal(mb.BUILDING_MIN_Z, 16.0)
  assert.deepEqual(mb.extrusionOffset(20, 14.5), { dx: 0, dy: 0 }, "no extrusion below z 16")
  assert.deepEqual(mb.extrusionOffset(20, 15.9), { dx: 0, dy: 0 }, "no 3D extrusion below z 16.0")
  const offTall = mb.extrusionOffset(60, 16.5)
  const offShort = mb.extrusionOffset(8, 16.5)
  assert.ok(Math.abs(offTall.dy) > Math.abs(offShort.dy), "taller buildings extrude further")

  let fills = 0, strokes = 0, clears = 0
  const fakeCtx = {
    clearRect() { clears++ },
    save() {}, restore() {},
    beginPath() {}, moveTo() {}, lineTo() {}, closePath() {},
    fill() { fills++ }, stroke() { strokes++ },
  }
  const buildings = [
    { pts: [[51.500, 7.460], [51.500, 7.461], [51.501, 7.461], [51.501, 7.460]], h: 18, kind: "commercial" },
    { pts: [[51.502, 7.460], [51.502, 7.461], [51.503, 7.461], [51.503, 7.460]], h: 32, kind: "landmark" },
  ]
  const screen = (lat, lon) => ({ x: 400 + (lon - 7.460) * 50000, y: 300 - (lat - 51.500) * 50000 })

  assert.equal(mb.paintBuildings3d(fakeCtx, buildings, { screen, z: 15.9, theme: "light", width: 800, height: 600 }), 0)
  const drawn = mb.paintBuildings3d(fakeCtx, buildings, { screen, z: 16.2, theme: "dark", width: 800, height: 600 })
  assert.equal(drawn, 2, "draws visible 3D buildings at z >= 16.0")
  assert.ok(clears >= 2 && fills > 4 && strokes >= 4)

  // 2D footprints only (no extrusion) at z >= 16 while a gesture is in motion
  let motionFills = 0, motionStrokes = 0
  const motionCtx = {
    clearRect() {}, setTransform() {}, save() {}, restore() {}, scale() {},
    beginPath() {}, moveTo() {}, lineTo() {}, closePath() {},
    fill() { motionFills++ }, stroke() { motionStrokes++ },
  }
  const motionDrawn = mb.paintBuildings3d(motionCtx, buildings, {
    screen, z: 16.2, theme: "dark", width: 800, height: 600, footprintsMinZ: 14.0, motion: true,
  })
  assert.equal(motionDrawn, 2, "still draws 2D footprints during motion")
  assert.ok(motionFills <= 6 && motionStrokes <= 2, "motion disables 3D extrusions/shadows")

  // Route chevrons
  const chevrons = mb.routeChevrons([{ x: 0, y: 0 }, { x: 200, y: 0 }, { x: 200, y: 200 }], 50, 20)
  assert.ok(chevrons.length >= 6, "generates evenly-spaced route chevrons")
  assert.equal(chevrons[0].angleDeg, 0)
  assert.equal(chevrons[chevrons.length - 1].angleDeg, 90)
}

// 4. POI brand badges & spatial clustering / decluttering
{
  assert.equal(poi.poiMeta({ kind: "fuel", name: "Aral Tankstelle" }).color, "#0066B3")
  assert.equal(poi.poiMeta({ kind: "shop", name: "REWE City" }).label, "REWE")
  assert.equal(poi.poiMeta({ kind: "camera", name: "Blitzer" }).color, "#EF4444")

  const screen = (lat, lon) => ({ x: 400 + (lon - 7.46) * 10000, y: 300 - (lat - 51.5) * 10000 })
  const items = [
    { lat: 51.5000, lon: 7.4600, name: "Aral", kind: "fuel" },
    { lat: 51.5002, lon: 7.4602, name: "REWE", kind: "shop" },
    { lat: 51.5001, lon: 7.4601, name: "Hbf", kind: "transit" },
    { lat: 51.5080, lon: 7.4700, name: "Blitzer B1", kind: "camera" },
  ]

  // Zoomed out (13.0..15.0) -> tier 1 items (fuel, transit, camera) cluster; tier 2 shop filtered out
  const clustered = poi.clusterPois(items, { z: 13.0, screen, width: 800, height: 600, poiPins: true, speedCameras: true })
  assert.ok(clustered.some(m => m.cluster && m.count === 2), "tier-1 POIs cluster below z 15.2")
  assert.ok(clustered.some(m => !m.cluster && m.kind === "camera"), "isolated camera stays individual")

  // Zoomed in (15.0..16.8) -> tier 2 supermarkets/retail included and expanded individually
  const expanded = poi.clusterPois(items, { z: 16.0, screen, width: 800, height: 600, poiPins: true, speedCameras: true })
  assert.equal(expanded.length, 4)
  assert.ok(expanded.every(m => !m.cluster))

  // Progressive zoom tiers & caps (<= 25, <= 45, <= 70)
  const many = [
    { lat: 51.5, lon: 7.46, name: "Dortmund", kind: "place", subkind: "city" },
    ...Array.from({ length: 40 }, (_, i) => ({ lat: 51.5, lon: 7.46 + i * 0.0001, name: `Station ${i}`, kind: "transit" })),
    ...Array.from({ length: 40 }, (_, i) => ({ lat: 51.5, lon: 7.46 + i * 0.0001, name: `REWE ${i}`, kind: "shop", subkind: "supermarket" })),
    ...Array.from({ length: 40 }, (_, i) => ({ lat: 51.5, lon: 7.46 + i * 0.0001, name: `EV ${i}`, kind: "ev" })),
  ]
  const t0 = poi.filterPoisByZoom(many, 11.5)
  assert.equal(t0.length, 1, "z < 13.0 shows cities/interchanges only")
  const t1 = poi.filterPoisByZoom(many, 14.0)
  assert.equal(t1.length, 25, "13.0..15.0 caps at 25 pins")
  assert.ok(t1.every(it => it.kind === "place" || it.kind === "transit"))
  const t2 = poi.filterPoisByZoom(many, 15.8)
  assert.equal(t2.length, 45, "15.0..16.8 caps at 45 pins")
  assert.ok(t2.every(it => it.kind !== "ev"))
  const t3 = poi.filterPoisByZoom(many, 17.2)
  assert.equal(t3.length, 70, "z >= 16.8 reveals EV/ATM/small shops up to 70 pins")

  // Smooth continuous inertia zoom & sub-zoom / GPU gesture transforms
  assert.equal(mv.ZOOM_SMOOTH_ALPHA, 0.22)
  assert.equal(mv.MOTION_MAX_DPR, 1.0)
  assert.equal(mv.DEBOUNCE_REDRAW_MS, 150)
  assert.equal(mv.SETTLE_MAX_DPR, 1.5)
  assert.ok(mv.overscanPad(1280, 720) <= mv.MAX_OVERSCAN_PX, "overscan padding capped tightly (<= 96px)")
  assert.equal(mv.overscanPad(1280, 720), 77)
  assert.ok(mv.canvasDpr(1472, 912, 2, false) <= 1.5, "settle DPR capped")
  assert.equal(mv.canvasDpr(1472, 912, 2, true), 1.0, "motion DPR capped to 1.0")
  assert.ok(mv.canvasDpr(1472, 912, 2, false) * 1472 * 912 <= mv.MAX_CANVAS_PIXELS + 1000, "canvas pixel budget enforced")
  const step1 = mv.smoothZoomStep(14.0, 16.0)
  assert.equal(step1.settled, false)
  assert.ok(Math.abs(step1.z - 14.44) < 1e-6)
  const stepDone = mv.smoothZoomStep(15.999, 16.0)
  assert.equal(stepDone.settled, true)
  assert.equal(stepDone.z, 16.0)
  const mat = mv.subZoomTransform({ lat: 51.5, lon: 7.46, z: 15.0 }, 16.0, () => ({ x: 400, y: 300 }), 800, 600)
  assert.ok(mat.startsWith("matrix(2.000000, 0, 0, 2.000000,"), `expected 2x scale matrix, got ${mat}`)

  // GPU-accelerated translate3d + scale gestureTransform
  assert.equal(mv.gestureTransform({ lat: 51.5, lon: 7.46, z: 15.0 }, { lat: 51.5, lon: 7.46, z: 15.0 }, () => ({ x: 400, y: 300 }), 800, 600), "none")
  const panTr = mv.gestureTransform({ lat: 51.5, lon: 7.46, z: 15.0 }, { lat: 51.5, lon: 7.45, z: 15.0 }, () => ({ x: 520, y: 340 }), 800, 600)
  assert.equal(panTr, "translate3d(120.00px, 40.00px, 0) scale(1.000000)")
  const zoomTr = mv.gestureTransform({ lat: 51.5, lon: 7.46, z: 15.0 }, { lat: 51.5, lon: 7.46, z: 16.0 }, () => ({ x: 400, y: 300 }), 800, 600)
  assert.equal(zoomTr, "translate3d(-400.00px, -300.00px, 0) scale(2.000000)")

  // Viewport bbox segment clipping
  assert.equal(mv.clipSegment(-200, -200, -100, -100, -48, -48, 848, 648), null, "offscreen segment culled")
  const clipped = mv.clipSegment(-200, 300, 1000, 300, -48, -48, 848, 648)
  assert.deepEqual(clipped, [-48, 300, 848, 300], "crossing segment clipped to padded viewport")

  // Independent toggles
  const camsOnly = poi.clusterPois(items, { z: 16.0, screen, width: 800, height: 600, poiPins: false, speedCameras: true })
  assert.deepEqual(camsOnly.map(m => m.kind), ["camera"])
  const poisOnly = poi.clusterPois(items, { z: 16.0, screen, width: 800, height: 600, poiPins: true, speedCameras: false })
  assert.ok(poisOnly.every(m => m.kind !== "camera"))
}

// 5. In-game minimap / TBT HUD app: Dark-First high-contrast palette, uncluttered layout & ring controls
{
  const appSrc = readFileSync(new URL("../beamng_earth/ui/modules/apps/BeamNGEarthNav/app.js", import.meta.url), "utf8")
  new Function("angular", appSrc) // Syntax-check app.js
  assert.match(appSrc, /rgba\(15,\s*18,\s*24,\s*0\.88\)/, "minimap uses deep obsidian dark-first circular disc")
  assert.match(appSrc, /#5B6675/, "minor streets use crisp #5B6675")
  assert.match(appSrc, /#8A96A6/, "secondary streets use #8A96A6")
  assert.match(appSrc, /#D2DCE8/, "primary roads use #D2DCE8")
  assert.match(appSrc, /#D4C38A/, "highways use warm muted gold #D4C38A")
  assert.match(appSrc, /#3B82F6/, "minimap uses vivid Navigation Blue #3B82F6 route")
  assert.match(appSrc, /#FF6600/, "minimap uses glowing BeamNG Orange vehicle arrow")
  assert.match(appSrc, /bng-nav-route-chev/, "minimap renders directional route chevrons")
  assert.match(appSrc, /bng-nav-route-conn/, "minimap renders subtle dotted off-route connector")
  assert.match(appSrc, /stroke-dasharray/, "off-route connector uses dotted/dashed stroke")
  assert.match(appSrc, /MM_THEMES/, "minimap defines theme palette")
  assert.doesNotMatch(appSrc, /nav\.mapTheme\s*===\s*'light'/, "HUD minimap does NOT force light full-screen mapTheme")
  assert.match(appSrc, /nav\.hudTheme\s*===\s*'light'/, "HUD stays dark-first independent of full-screen mapTheme")
  assert.match(appSrc, /bng-nav-ring-ctrls/, "round minimap tucks view-mode and mute controls on the ring edge")
  assert.match(appSrc, /bng-nav-hover-ctrls/, "cards tuck view-mode and mute controls into hover controls")
  assert.match(appSrc, /bng-nav-street-full\{[^}]*white-space:nowrap;overflow:hidden;text-overflow:ellipsis/, "maneuver street name is strictly single-line clamped with ellipsis")
  assert.match(appSrc, /\.bng-nav-root\{[^}]*height:100%;[^}]*display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box/, "nav root is a strict flex column with hidden overflow")
  assert.match(appSrc, /\.bng-nav-mm-body\{flex:1 1 auto;min-height:0;/, "minimap wrapper flexes and can shrink (min-height:0) without pushing footer out")
  assert.match(appSrc, /\.bng-nav-mm-footer\{[^}]*flex:0 0 auto;/, "speed-limit badge and ETA pill footer is pinned flex:0 0 auto")
  assert.match(appSrc, /bng-nav-mm-head\{flex:0 0 auto;/, "turn-by-turn header is fixed flex:0 0 auto")
  assert.match(appSrc, /bng-nav-mm-footer/, "speed-limit badge and ETA pill align cleanly below the minimap ring")
  assert.match(appSrc, /Math\.floor\(Math\.min\(mmBodyW, mmBodyH\)\) - 8/, "circle diameter dynamically sized to min(availableWidth, availableHeight)")
  assert.match(appSrc, /bng-nav-mm-body/, "minimap body is measured by ResizeObserver")
  assert.match(appSrc, /backdrop-filter:var\(--nav-blur\)/, "HUD app uses frosted-glass backdrop blur")
  assert.match(appSrc, /blur\(18px\)/, "HUD app matches 18px frosted glass blur")
  assert.match(appSrc, /bng-nav-bezel/, "round minimap has frosted-glass circular bezel")
  assert.match(appSrc, /bng-nav-pill/, "round minimap has frosted-glass ETA/distance pill")
  assert.doesNotMatch(appSrc, /#14532d|#125c32/, "flat green legacy banner removed")
  assert.doesNotMatch(appSrc, /"AUTOBAHN EXIT" : "NAVIGATION"/, "disjointed top floating strip removed")

  const earthNavSrc = readFileSync(new URL("../beamng_earth/ui/ui-vue/mods/beamngEarth/EarthNav.vue", import.meta.url), "utf8")
  assert.match(earthNavSrc, /Full-Screen Map Theme/, "EarthNav clarifies theme setting is for full-screen map")

  // Runtime check of BeamNGEarthNav directive link: stays dark-first even when mapTheme === 'light' and isNight === false
  let directiveFactory = null
  const angularStub = {
    module() {
      return {
        directive(name, arr) {
          if (name === "beamngEarthNav") directiveFactory = arr[arr.length - 1]
          return this
        },
      }
    },
  }
  const prevWin = globalThis.window
  const prevBng = globalThis.bngApi
  globalThis.window = { requestAnimationFrame: () => 0, cancelAnimationFrame: () => {} }
  globalThis.bngApi = { engineLua: () => {} }
  try {
    new Function("angular", appSrc)(angularStub)
    assert.ok(directiveFactory, "beamngEarthNav directive registered")
    const def = directiveFactory()
    const handlers = {}
    const scope = {
      $on(ev, fn) { handlers[ev] = fn },
      $evalAsync(fn) { fn() },
    }
    def.link(scope, [null])
    assert.ok(typeof handlers.BeamNGEarthHud === "function", "subscribes to BeamNGEarthHud")
    handlers.BeamNGEarthHud(null, {
      hidden: false,
      nav: {
        enabled: true, active: true, navDesign: "round_minimap",
        mapTheme: "light", isNight: false, units: "metric",
        streetName: "Marsbruchstraße · A 44", distToTurnM: 250,
        remainingM: 4000, etaSec: 360, approachProgress: 0.5,
      },
    })
    assert.equal(scope.isLightTheme, false, "in-game nav stays dark-first even when mapTheme=light & daytime")
    assert.equal(scope.mmTheme.bg, "rgba(15, 18, 24, 0.88)")
    assert.equal(scope.mmTheme.rf3, "#5B6675")
    assert.equal(scope.mmTheme.rf2, "#8A96A6")
    assert.equal(scope.mmTheme.rf1, "#D2DCE8")
    assert.equal(scope.mmTheme.rf0, "#D4C38A")
    assert.equal(scope.primaryTitle, "Marsbruchstraße · A 44")
    assert.equal(scope.remText, "4.0 km")
    assert.equal(scope.etaText, "6 min")
    handlers.$destroy()
  } finally {
    globalThis.window = prevWin
    globalThis.bngApi = prevBng
  }
}

// 6. Crisp HiDPI batched vector renderer (z >= 14.0), GPU pan/zoom in EarthMap.vue, cache overlay & infoBar
{
  assert.equal(mv.VECTOR_MIN_Z, 14.0)
  let fills = 0, strokes = 0, texts = 0
  const fakeCtx = {
    clearRect() {}, setTransform() {}, save() {}, restore() {}, scale() {},
    translate() {}, rotate() {}, setLineDash() {},
    beginPath() {}, moveTo() {}, lineTo() {}, closePath() {},
    fillRect() { fills++ }, fill() { fills++ }, stroke() { strokes++ },
    strokeText() { strokes++ }, fillText() { texts++ },
  }
  const screen = (lat, lon) => ({ x: 400 + (lon - 7.46) * 50000, y: 300 - (lat - 51.5) * 50000 })
  const vecData = {
    water: [{ pts: [[51.499, 7.459], [51.499, 7.460], [51.500, 7.460], [51.500, 7.459]], cls: "water", line: false }],
    landuse: [{ pts: [[51.500, 7.460], [51.500, 7.462], [51.502, 7.462], [51.502, 7.460]], cls: "park", line: false }],
    roads: [
      { pts: [[51.500, 7.458], [51.500, 7.464]], sub: "road", cls: "primary", name: "Marsbruchstrasse", rank: 7 },
      ...Array.from({ length: 12 }, (_, i) => ({
        pts: [[51.500 + i * 0.0002, 7.459], [51.500 + i * 0.0002, 7.463]],
        sub: "road", cls: "residential", name: "",
      })),
    ],
  }
  assert.equal(mv.paintVectorMap(fakeCtx, vecData, { screen, z: 13.5, theme: "light" }), 0)
  const drawn = mv.paintVectorMap(fakeCtx, vecData, { screen, z: 16.0, theme: "dark", dpr: 2 })
  assert.equal(drawn, 13)
  // Batched strokes: 1 water + 2 casing buckets (primary, residential) + 2 fill buckets + 1 text halo = 6 strokes (NOT 26+!)
  assert.ok(fills > 0 && strokes <= 8 && texts === 1, `expected batched strokes <= 8, got ${strokes}`)

  // Cache overlay defaults strictly to "off" and migrates/clears legacy stuck flags
  const mem = new Map([
    ["beamngEarth.map.cacheOverlay", "1"],
    ["beamngEarth.map.cacheMode", "world"],
    ["beamngEarthMapCache", "1"],
  ])
  const storage = {
    getItem: k => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
    removeItem: k => mem.delete(k),
  }
  assert.equal(mt.DEFAULT_MAP_SETTINGS.cacheOverlay, "off", "cacheOverlay defaults strictly to off")
  assert.equal(mt.loadCacheOverlay(storage), "off", "legacy stuck cacheOverlay=1 resets to off")
  assert.equal(mem.has("beamngEarth.map.cacheOverlay"), false, "legacy cacheOverlay key cleared")
  assert.equal(mem.has("beamngEarth.map.cacheMode"), false, "legacy cacheMode key cleared")
  assert.equal(mem.has("beamngEarthMapCache"), false, "legacy MapCache key cleared")

  // Explicit user selection persists under v2 key
  assert.equal(mt.saveCacheOverlay(storage, "world"), "world")
  assert.equal(mt.loadCacheOverlay(storage), "world")
  assert.equal(mt.saveCacheOverlay(storage, "elevation"), "elevation")
  assert.equal(mt.loadCacheOverlay(storage), "elevation")
  assert.equal(mt.saveCacheOverlay(storage, "summary"), "off", "invalid/legacy modes sanitize to off")

  const earthMapSrc = readFileSync(new URL("../beamng_earth/ui/ui-vue/mods/beamngEarth/EarthMap.vue", import.meta.url), "utf8")
  assert.match(earthMapSrc, /loadCacheOverlay/)
  assert.match(earthMapSrc, /Cache Overlay/)
  assert.match(earthMapSrc, /World Built/)
  assert.match(earthMapSrc, /Elevation/)
  assert.match(earthMapSrc, /class="map-stage"/, "EarthMap wraps moving layers in GPU-composited .map-stage")
  assert.match(earthMapSrc, /mv\.gestureTransform/, "EarthMap applies GPU translate3d/scale transform during drag & zoom")
  assert.match(earthMapSrc, /scheduleSettleCommit/, "EarthMap debounces vector/building redraw until gesture settles")
  assert.match(earthMapSrc, /mv\.canvasDpr\(cw, ch, dpr\.value, gestureMotion\)/, "EarthMap uses hard pixel-budgeted canvas DPR (capped during motion)")
  assert.match(earthMapSrc, /mv\.overscanPad/, "EarthMap caps vector/building overscan tightly")
  assert.match(earthMapSrc, /motion: gestureMotion/, "EarthMap disables 3D building extrusion while moving")
  assert.match(earthMapSrc, /isGestureActive\(\)/, "EarthMap defers canvas repaints during active gestures")

  // (b) No backdrop-filter over the live map canvas (CEF/Linux full-viewport readback)
  assert.doesNotMatch(earthMapSrc, /backdrop-filter/i, "no backdrop-filter on overlays over the live map canvas")
  assert.match(earthMapSrc, /linear-gradient\(180deg, rgba\(255, 255, 255, 0\.075\)/, "floating controls use crisp semi-opaque gradient fills")

  // (c) Zero reactive redraws / canvas paints during active pan & zoom ticks
  assert.doesNotMatch(earthMapSrc, /maybeThrottleCommit/, "mid-gesture reactive commits removed")
  const sliceBetween = (a, b) => {
    const i = earthMapSrc.indexOf(a)
    const j = earthMapSrc.indexOf(b, i + 1)
    assert.ok(i >= 0 && j > i, `missing slice ${a}`)
    return earthMapSrc.slice(i, j)
  }
  const applyPanSrc = sliceBetween("function applyPan()", "function onMove(ev)")
  assert.doesNotMatch(applyPanSrc, /view\.value\s*=/, "applyPan mutates zero reactive view refs")
  assert.doesNotMatch(applyPanSrc, /drawVectorAndBuildings|commitLiveView|paintVectorMap|paintBuildings3d/, "applyPan never repaints canvases")
  const onMoveSrc = sliceBetween("function onMove(ev)", "function onUp(ev)")
  assert.doesNotMatch(onMoveSrc, /view\.value\s*=|drawVectorAndBuildings|commitLiveView|paintVectorMap|paintBuildings3d/, "pointermove mutates no reactive view refs or repaints")
  const stepZoomSrc = sliceBetween("function stepContinuousZoom()", "function onWheel(ev)")
  assert.doesNotMatch(stepZoomSrc, /view\.value\s*=|drawVectorAndBuildings|paintVectorMap|paintBuildings3d/, "zoom ticks mutate no reactive view refs or repaint")
  const onWheelSrc = sliceBetween("function onWheel(ev)", "function onDblClick(ev)")
  assert.doesNotMatch(onWheelSrc, /view\.value\s*=|drawVectorAndBuildings|commitLiveView|paintVectorMap|paintBuildings3d/, "wheel never mutates reactive view refs or repaints")
  const drawSrc = sliceBetween("function drawVectorAndBuildings()", "function queueBuildingsDraw()")
  assert.match(drawSrc, /isGestureActive\(\)/, "canvas painter refuses to run during active gestures")
  assert.match(drawSrc, /mv\.paintVectorMap/, "vector paint is isolated to the settle draw path")
  assert.match(drawSrc, /mb\.paintBuildings3d/, "building paint is isolated to the settle draw path")
  const idxSrc = readFileSync(new URL("../beamng_earth/ui/ui-vue/mods/beamngEarth/index.js", import.meta.url), "utf8")
  assert.match(idxSrc, /infoBar:\s*\{\s*visible:\s*false\s*\}/)
}

console.log("test_map_apple_ui ok")
