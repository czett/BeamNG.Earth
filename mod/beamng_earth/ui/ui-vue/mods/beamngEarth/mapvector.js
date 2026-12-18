// Crisp HiDPI Canvas vector map renderer for zoom >= 14.0 (replaces upscaled zoom-12 EOX raster tiles).
// Renders water, landuse/parks, railways, batched cased roads, and decluttered street name labels in Apple Maps Light & Dark palettes.

export const VECTOR_MIN_Z = 14.0
export const ZOOM_SMOOTH_ALPHA = 0.22
export const MOTION_MAX_DPR = 1.0
export const SETTLE_MAX_DPR = 1.5
export const DEBOUNCE_REDRAW_MS = 150
export const MAX_OVERSCAN_PX = 96
export const MAX_CANVAS_PIXELS = 2600000

// Tight overscan padding (logical CSS px around the viewport) for the vector/building canvases.
export function overscanPad(w, h, maxPad = MAX_OVERSCAN_PX) {
  const base = Math.max(Number(w) || 0, Number(h) || 0)
  if (!(base > 0)) return 0
  return Math.min(maxPad, Math.max(24, Math.round(base * 0.06)))
}

// Hard-capped backing-store DPR so overscan canvases can never exceed MAX_CANVAS_PIXELS.
export function canvasDpr(w, h, dpr = 1, motion = false) {
  const baseW = Math.max(1, Number(w) || 1)
  const baseH = Math.max(1, Number(h) || 1)
  const maxDpr = motion ? MOTION_MAX_DPR : SETTLE_MAX_DPR
  const pixelCap = Math.sqrt(MAX_CANVAS_PIXELS / (baseW * baseH))
  const userDpr = Math.max(0.5, Math.min(Number(dpr) || 1, SETTLE_MAX_DPR))
  return Math.max(0.5, Math.min(userDpr, maxDpr, pixelCap))
}

export function smoothZoomStep(curZ, targetZ, alpha = ZOOM_SMOOTH_ALPHA) {
  const dz = targetZ - curZ
  if (Math.abs(dz) < 0.002) return { z: targetZ, settled: true }
  return { z: curZ + dz * alpha, settled: false }
}

export function subZoomTransform(snap, curZ, screenFn, w, h) {
  if (!snap || typeof screenFn !== "function") return "none"
  const scale = Math.pow(2, curZ - snap.z)
  if (!Number.isFinite(scale) || Math.abs(scale - 1) < 1e-4) return "none"
  const p1 = screenFn(snap.lat, snap.lon)
  const tx = p1.x - scale * (w * 0.5)
  const ty = p1.y - scale * (h * 0.5)
  return `matrix(${scale.toFixed(6)}, 0, 0, ${scale.toFixed(6)}, ${tx.toFixed(2)}, ${ty.toFixed(2)})`
}

// GPU-accelerated CSS translate3d + scale transform from a committed snapshot to a live view.
export function gestureTransform(snap, live, screenFn, w, h) {
  if (!snap || !live || typeof screenFn !== "function") return "none"
  const scale = Math.pow(2, live.z - snap.z)
  if (!Number.isFinite(scale) || scale <= 0) return "none"
  const p = screenFn(snap.lat, snap.lon)
  const tx = p.x - scale * (w * 0.5)
  const ty = p.y - scale * (h * 0.5)
  if (Math.abs(scale - 1) < 1e-4 && Math.abs(tx) < 0.25 && Math.abs(ty) < 0.25) return "none"
  return `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(2)}px, 0) scale(${scale.toFixed(6)})`
}

const THEMES = {
  light: {
    bg: "#F3F2ED",
    park: "#D9ECCB",
    forest: "#D1E6C2",
    grass: "#E2EFD6",
    farmland: "#ECEFE0",
    industrial: "#E7E8EC",
    commercial: "#EDE9EE",
    residential: "#EFEFEA",
    water: "#B6D9FA",
    waterStroke: "#9AC8F5",
    rail: "rgba(100, 116, 139, 0.45)",
    foot: "rgba(148, 163, 184, 0.55)",
    casingMinor: "#D6D8DE",
    fillMinor: "#FFFFFF",
    casingMajor: "#D7B98E",
    fillTertiary: "#FEF7DA",
    fillSecondary: "#FCE6A6",
    fillPrimary: "#F8CF81",
    casingMotorway: "#D6822E",
    fillMotorway: "#F6AA52",
    labelText: "#1E293B",
    labelHalo: "rgba(255, 255, 255, 0.92)",
  },
  dark: {
    bg: "#151921",
    park: "#1D3225",
    forest: "#192A20",
    grass: "#1F3428",
    farmland: "#1A221E",
    industrial: "#1D222B",
    commercial: "#21242E",
    residential: "#1B2028",
    water: "#162C46",
    waterStroke: "#1E3B5C",
    rail: "rgba(148, 163, 184, 0.35)",
    foot: "rgba(100, 116, 139, 0.45)",
    casingMinor: "#121720",
    fillMinor: "#2C3544",
    casingMajor: "#171B24",
    fillTertiary: "#394456",
    fillSecondary: "#4C4738",
    fillPrimary: "#605033",
    casingMotorway: "#4A2E14",
    fillMotorway: "#9E6327",
    labelText: "#E2E8F0",
    labelHalo: "rgba(15, 23, 42, 0.9)",
  },
}

function landColor(cls, pal) {
  if (!cls) return null
  if (cls.includes("forest") || cls.includes("wood")) return pal.forest
  if (cls.includes("park") || cls.includes("garden") || cls.includes("recreation")) return pal.park
  if (cls.includes("grass") || cls.includes("meadow") || cls.includes("cemetery")) return pal.grass
  if (cls.includes("farm") || cls.includes("orchard") || cls.includes("vineyard")) return pal.farmland
  if (cls.includes("industrial") || cls.includes("quarry")) return pal.industrial
  if (cls.includes("commercial") || cls.includes("retail")) return pal.commercial
  if (cls.includes("residential")) return pal.residential
  return null
}

function roadStyle(cls, z, pal, overlayOnly) {
  const s = Math.max(0.65, Math.min(2.6, Math.pow(2, z - 15.5)))
  const base = (w, c, f, tier) => ({
    w: w * s,
    casing: overlayOnly ? "rgba(15, 23, 42, 0.65)" : c,
    fill: overlayOnly ? "rgba(255, 255, 255, 0.22)" : f,
    tier,
  })
  switch (cls) {
    case "motorway":
      return { ...base(6.8, pal.casingMotorway, pal.fillMotorway, 4), major: true }
    case "motorway_link":
    case "trunk":
    case "trunk_link":
      return { ...base(5.8, pal.casingMotorway, pal.fillMotorway, 4), major: true }
    case "primary":
    case "primary_link":
      return { ...base(5.4, pal.casingMajor, pal.fillPrimary, 3), major: true }
    case "secondary":
    case "secondary_link":
      return { ...base(4.6, pal.casingMajor, pal.fillSecondary, 2), major: true }
    case "tertiary":
    case "tertiary_link":
      return { ...base(3.9, pal.casingMinor, pal.fillTertiary, 1), major: false }
    case "residential":
    case "unclassified":
    case "living_street":
      return { ...base(3.1, pal.casingMinor, pal.fillMinor, 1), major: false }
    case "service":
    case "track":
      return { ...base(2.0, pal.casingMinor, pal.fillMinor, 0), minor: true }
    default:
      return { w: 1.2 * s, casing: null, fill: overlayOnly ? "rgba(255,255,255,0.18)" : pal.foot, dashed: true, tier: 0 }
  }
}

// Liang-Barsky segment clip to viewport bbox [minX, maxX] x [minY, maxY]. Returns null if completely outside.
export function clipSegment(x0, y0, x1, y1, minX, minY, maxX, maxY) {
  if (Math.max(x0, x1) < minX || Math.min(x0, x1) > maxX || Math.max(y0, y1) < minY || Math.min(y0, y1) > maxY) {
    return null
  }
  const dx = x1 - x0
  const dy = y1 - y0
  let t0 = 0
  let t1 = 1
  const checks = [
    [-dx, x0 - minX],
    [dx, maxX - x0],
    [-dy, y0 - minY],
    [dy, maxY - y0],
  ]
  for (let i = 0; i < 4; i++) {
    const p = checks[i][0]
    const q = checks[i][1]
    if (p === 0) {
      if (q < 0) return null
    } else {
      const r = q / p
      if (p < 0) {
        if (r > t1) return null
        if (r > t0) t0 = r
      } else {
        if (r < t0) return null
        if (r < t1) t1 = r
      }
    }
  }
  return [x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy]
}

export function paintVectorMap(ctx, data, {
  screen,
  z,
  theme = "dark",
  style = "standard",
  width = 1280,
  height = 720,
  dpr = 1,
  pad = 48,
} = {}) {
  if (!ctx) return 0
  const pw = Math.max(1, Math.round(width * dpr))
  const ph = Math.max(1, Math.round(height * dpr))
  if (typeof ctx.setTransform === "function") ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, pw, ph)
  if (z < VECTOR_MIN_Z || typeof screen !== "function") return 0

  const roads = (data && Array.isArray(data.roads)) ? data.roads : []
  const water = (data && Array.isArray(data.water)) ? data.water : []
  const landuse = (data && Array.isArray(data.landuse)) ? data.landuse : []
  if (!roads.length && !water.length && !landuse.length) return 0

  const pal = theme === "light" ? THEMES.light : THEMES.dark
  const hybrid = style === "hybrid"
  const minX = -pad, minY = -pad, maxX = width + pad, maxY = height + pad

  ctx.save()
  if (dpr !== 1 && typeof ctx.scale === "function") ctx.scale(dpr, dpr)

  // Solid base when replacing upscaled low-res raster tiles (Standard / Terrain modes)
  if (!hybrid) {
    ctx.fillStyle = pal.bg
    ctx.fillRect(0, 0, width, height)
  }

  const projectRing = (raw) => {
    const pts = new Array(raw.length)
    let bMinX = Infinity, bMaxX = -Infinity, bMinY = Infinity, bMaxY = -Infinity
    for (let j = 0; j < raw.length; j++) {
      const p = screen(raw[j][0], raw[j][1])
      pts[j] = p
      if (p.x < bMinX) bMinX = p.x
      if (p.x > bMaxX) bMaxX = p.x
      if (p.y < bMinY) bMinY = p.y
      if (p.y > bMaxY) bMaxY = p.y
    }
    if (bMaxX < minX || bMinX > maxX || bMaxY < minY || bMinY > maxY) return null
    return pts
  }

  // 1. Landuse polygons batched by fill color
  if (!hybrid && landuse.length) {
    const landBuckets = new Map()
    for (let i = 0; i < landuse.length; i++) {
      const lu = landuse[i]
      if (!lu || lu.line || !Array.isArray(lu.pts) || lu.pts.length < 3) continue
      const fill = landColor(lu.cls, pal)
      if (!fill) continue
      const pts = projectRing(lu.pts)
      if (!pts) continue
      let list = landBuckets.get(fill)
      if (!list) { list = []; landBuckets.set(fill, list) }
      list.push(pts)
    }
    for (const [fill, polys] of landBuckets) {
      ctx.beginPath()
      for (let i = 0; i < polys.length; i++) {
        const pts = polys[i]
        ctx.moveTo(pts[0].x, pts[0].y)
        for (let j = 1; j < pts.length; j++) ctx.lineTo(pts[j].x, pts[j].y)
        ctx.closePath()
      }
      ctx.fillStyle = fill
      ctx.fill()
    }
  }

  // 2. Water polygons & batched streams
  if (!hybrid && water.length) {
    ctx.lineCap = "round"
    ctx.lineJoin = "round"
    const streamSegs = []
    const waterPolys = []
    for (let i = 0; i < water.length; i++) {
      const w = water[i]
      if (!w || !Array.isArray(w.pts) || w.pts.length < (w.line ? 2 : 3)) continue
      const pts = projectRing(w.pts)
      if (!pts) continue
      if (w.line) {
        for (let j = 0; j < pts.length - 1; j++) {
          const seg = clipSegment(pts[j].x, pts[j].y, pts[j + 1].x, pts[j + 1].y, minX, minY, maxX, maxY)
          if (seg) streamSegs.push(seg)
        }
      } else {
        waterPolys.push(pts)
      }
    }
    if (waterPolys.length) {
      ctx.beginPath()
      for (let i = 0; i < waterPolys.length; i++) {
        const pts = waterPolys[i]
        ctx.moveTo(pts[0].x, pts[0].y)
        for (let j = 1; j < pts.length; j++) ctx.lineTo(pts[j].x, pts[j].y)
        ctx.closePath()
      }
      ctx.fillStyle = pal.water
      ctx.fill()
      ctx.strokeStyle = pal.waterStroke
      ctx.lineWidth = 0.8
      ctx.stroke()
    }
    if (streamSegs.length) {
      ctx.beginPath()
      for (let i = 0; i < streamSegs.length; i++) {
        const seg = streamSegs[i]
        ctx.moveTo(seg[0], seg[1])
        ctx.lineTo(seg[2], seg[3])
      }
      ctx.strokeStyle = pal.water
      ctx.lineWidth = Math.max(1.8, (z - 13) * 1.4)
      ctx.stroke()
    }
  }

  // 3. Pre-clipped cased roads + rails batched by class (single beginPath/stroke per bucket)
  ctx.lineCap = "round"
  ctx.lineJoin = "round"
  const screenRoads = []
  const styleCache = new Map()
  const getStyle = cls => {
    const k = cls || ""
    let st = styleCache.get(k)
    if (!st) { st = roadStyle(cls, z, pal, hybrid); styleCache.set(k, st) }
    return st
  }

  const casingBuckets = new Map()
  const fillBuckets = new Map()
  const dashedSegs = []
  let dashedStyle = null
  const railBuckets = new Map()

  for (let i = 0; i < roads.length; i++) {
    const r = roads[i]
    if (!r || !Array.isArray(r.pts) || r.pts.length < 2) continue
    const pts = projectRing(r.pts)
    if (!pts) continue
    screenRoads.push({ r, pts })

    if (r.sub === "rail") {
      const rw = r.cls === "tram" ? 1.1 : 1.5
      let rb = railBuckets.get(rw)
      if (!rb) { rb = []; railBuckets.set(rw, rb) }
      for (let j = 0; j < pts.length - 1; j++) {
        const seg = clipSegment(pts[j].x, pts[j].y, pts[j + 1].x, pts[j + 1].y, minX, minY, maxX, maxY)
        if (seg) rb.push(seg)
      }
      continue
    }

    const st = getStyle(r.cls)
    if (st.dashed) {
      dashedStyle = st
      for (let j = 0; j < pts.length - 1; j++) {
        const seg = clipSegment(pts[j].x, pts[j].y, pts[j + 1].x, pts[j + 1].y, minX, minY, maxX, maxY)
        if (seg) dashedSegs.push(seg)
      }
      continue
    }

    const ck = `${st.tier}|${st.casing}|${st.w.toFixed(2)}`
    let cb = st.casing ? casingBuckets.get(ck) : null
    if (st.casing && !cb) {
      cb = { tier: st.tier, color: st.casing, lw: st.w + 2.0, segs: [] }
      casingBuckets.set(ck, cb)
    }

    const fk = `${st.tier}|${st.fill}|${st.w.toFixed(2)}`
    let fb = fillBuckets.get(fk)
    if (!fb) {
      fb = { tier: st.tier, color: st.fill, lw: st.w, segs: [] }
      fillBuckets.set(fk, fb)
    }

    for (let j = 0; j < pts.length - 1; j++) {
      const seg = clipSegment(pts[j].x, pts[j].y, pts[j + 1].x, pts[j + 1].y, minX, minY, maxX, maxY)
      if (!seg) continue
      if (cb) cb.segs.push(seg)
      fb.segs.push(seg)
    }
  }

  const strokeBucket = (color, lw, segs) => {
    if (!segs.length) return
    ctx.beginPath()
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i]
      ctx.moveTo(s[0], s[1])
      ctx.lineTo(s[2], s[3])
    }
    ctx.strokeStyle = color
    ctx.lineWidth = lw
    ctx.stroke()
  }

  // Pass A: casings (ordered minor -> major)
  const orderedCasings = Array.from(casingBuckets.values()).sort((a, b) => a.tier - b.tier)
  for (let i = 0; i < orderedCasings.length; i++) {
    const b = orderedCasings[i]
    strokeBucket(b.color, b.lw, b.segs)
  }

  // Pass B: dashed paths, rails, then solid road fills (ordered minor -> major)
  if (dashedSegs.length && dashedStyle) {
    ctx.save()
    ctx.setLineDash([2.5, 3.0])
    strokeBucket(dashedStyle.fill, dashedStyle.w, dashedSegs)
    ctx.restore()
  }
  if (railBuckets.size) {
    ctx.save()
    ctx.setLineDash([4, 4])
    for (const [rw, segs] of railBuckets) {
      strokeBucket(pal.rail, rw, segs)
    }
    ctx.restore()
  }
  const orderedFills = Array.from(fillBuckets.values()).sort((a, b) => a.tier - b.tier)
  for (let i = 0; i < orderedFills.length; i++) {
    const b = orderedFills[i]
    strokeBucket(b.color, b.lw, b.segs)
  }

  // 4. Crisp decluttered street labels along longer segments (z >= 14.5)
  if (z >= 14.5 && typeof ctx.fillText === "function") {
    ctx.font = z >= 16 ? "600 11px -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif" : "600 10px -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    ctx.textAlign = "center"
    ctx.textBaseline = "middle"
    const placed = []
    for (let i = screenRoads.length - 1; i >= 0 && placed.length < 40; i--) {
      const { r, pts } = screenRoads[i]
      if (!r.name || r.sub === "rail") continue
      let bestLen = 0, bestSeg = null
      for (let j = 0; j < pts.length - 1; j++) {
        const dx = pts[j + 1].x - pts[j].x, dy = pts[j + 1].y - pts[j].y
        const l = Math.hypot(dx, dy)
        if (l > bestLen) { bestLen = l; bestSeg = [pts[j], pts[j + 1], dx, dy] }
      }
      if (!bestSeg || bestLen < 56) continue
      const mx = (bestSeg[0].x + bestSeg[1].x) * 0.5
      const my = (bestSeg[0].y + bestSeg[1].y) * 0.5
      if (mx < 36 || mx > width - 36 || my < 36 || my > height - 36) continue
      if (placed.some(q => Math.hypot(q.x - mx, q.y - my) < 92)) continue
      placed.push({ x: mx, y: my })
      let ang = Math.atan2(bestSeg[3], bestSeg[2])
      if (ang > Math.PI / 2) ang -= Math.PI
      if (ang < -Math.PI / 2) ang += Math.PI
      ctx.save()
      ctx.translate(mx, my)
      ctx.rotate(ang)
      ctx.strokeStyle = pal.labelHalo
      ctx.lineWidth = 3.2
      ctx.lineJoin = "round"
      ctx.strokeText(r.name, 0, 0)
      ctx.fillStyle = pal.labelText
      ctx.fillText(r.name, 0, 0)
      ctx.restore()
    }
  }

  ctx.restore()
  return screenRoads.length
}
