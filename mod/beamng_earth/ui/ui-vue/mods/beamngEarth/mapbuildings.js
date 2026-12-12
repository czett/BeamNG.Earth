// 2.5D/3D building footprint extrusions (z >= 15.5) and directional route chevrons.
// Pure canvas/geometry helpers — tested directly under Node (mod/tests/test_mapbuildings.mjs).

export const BUILDING_MIN_Z = 15.5

const PALETTES = {
  light: {
    shadow: "rgba(15, 23, 42, 0.14)",
    wallDark: "#cbd5e1",
    wallLight: "#dde4ee",
    roofDefault: "#eef2f6",
    roofCommercial: "#e8edf5",
    roofResidential: "#f3f4f6",
    roofLandmark: "#fde8d7",
    stroke: "rgba(100, 116, 139, 0.42)",
    roofRim: "rgba(255, 255, 255, 0.88)",
  },
  dark: {
    shadow: "rgba(0, 0, 0, 0.42)",
    wallDark: "#1c2430",
    wallLight: "#283344",
    roofDefault: "#313d4f",
    roofCommercial: "#36455a",
    roofResidential: "#2c3747",
    roofLandmark: "#4a3b32",
    stroke: "rgba(148, 163, 184, 0.24)",
    roofRim: "rgba(226, 232, 240, 0.22)",
  },
}

// Compute 2.5D extrusion screen offset (NW roof lift) for a building height at zoom z.
export function extrusionOffset(heightM, z) {
  if (z < BUILDING_MIN_Z) return { dx: 0, dy: 0 }
  const h = Math.max(3, Math.min(260, Number(heightM) || 9))
  const zoomScale = Math.min(2.2, Math.max(0.35, (z - BUILDING_MIN_Z + 0.5) * 0.55))
  const lift = Math.min(34, Math.pow(h, 0.72) * 0.85 * zoomScale)
  return { dx: -lift * 0.42, dy: -lift * 0.92 }
}

function roofColor(kind, pal) {
  if (kind === "landmark") return pal.roofLandmark
  if (kind === "commercial") return pal.roofCommercial
  if (kind === "residential") return pal.roofResidential
  return pal.roofDefault
}

function tracePoly(ctx, pts, ox, oy) {
  ctx.beginPath()
  ctx.moveTo(pts[0].x + ox, pts[0].y + oy)
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x + ox, pts[i].y + oy)
  ctx.closePath()
}

// Render 2D footprints (when `footprintsMinZ` <= z < 15.5) and 2.5D/3D building footprints with subtle shadow, walls, and roof tinting.
export function paintBuildings3d(ctx, buildings, { screen, z, theme = "dark", width = 1280, height = 720, dpr = 1, footprintsMinZ = BUILDING_MIN_Z } = {}) {
  if (!ctx) return 0
  if (typeof ctx.setTransform === "function") ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, Math.round(width * dpr), Math.round(height * dpr))
  if (z < footprintsMinZ || !Array.isArray(buildings) || !buildings.length || typeof screen !== "function") return 0

  const pal = theme === "light" ? PALETTES.light : PALETTES.dark
  const extrude3d = z >= BUILDING_MIN_Z
  const fade = extrude3d
    ? Math.max(0, Math.min(1, (z - BUILDING_MIN_Z) / 0.6 + 0.25))
    : Math.max(0.25, Math.min(0.85, (z - footprintsMinZ) / 1.5 + 0.35))

  // Project and cull to viewport with margin; sort south-to-north (larger screen y drawn last) for painter's order.
  const projected = []
  for (let i = 0; i < buildings.length; i++) {
    const b = buildings[i]
    const raw = b && b.pts
    if (!Array.isArray(raw) || raw.length < 3) continue
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity
    const pts = new Array(raw.length)
    for (let j = 0; j < raw.length; j++) {
      const p = screen(raw[j][0], raw[j][1])
      pts[j] = p
      if (p.x < minX) minX = p.x
      if (p.x > maxX) maxX = p.x
      if (p.y < minY) minY = p.y
      if (p.y > maxY) maxY = p.y
    }
    if (maxX < -40 || minX > width + 40 || maxY < -40 || minY > height + 40) continue
    // Skip sub-pixel footprints
    if (maxX - minX < 2.5 && maxY - minY < 2.5) continue
    projected.push({ pts, h: Number(b.h) || 9, kind: b.kind || "", cy: (minY + maxY) * 0.5 })
  }

  projected.sort((a, b) => a.cy - b.cy)

  ctx.save()
  if (dpr !== 1 && typeof ctx.scale === "function") ctx.scale(dpr, dpr)
  ctx.globalAlpha = fade
  ctx.lineJoin = "round"

  if (!extrude3d) {
    for (let i = 0; i < projected.length; i++) {
      const item = projected[i]
      tracePoly(ctx, item.pts, 0, 0)
      ctx.fillStyle = roofColor(item.kind, pal)
      ctx.fill()
      ctx.strokeStyle = pal.stroke
      ctx.lineWidth = 0.8
      ctx.stroke()
    }
    ctx.restore()
    return projected.length
  }

  // Pass 1: subtle SE ground shadows
  ctx.fillStyle = pal.shadow
  for (let i = 0; i < projected.length; i++) {
    const item = projected[i]
    const off = extrusionOffset(item.h, z)
    tracePoly(ctx, item.pts, -off.dx * 0.75, -off.dy * 0.55)
    ctx.fill()
  }

  // Pass 2: extruded side walls + roof polygons
  for (let i = 0; i < projected.length; i++) {
    const item = projected[i]
    const pts = item.pts
    const off = extrusionOffset(item.h, z)

    for (let j = 0; j < pts.length; j++) {
      const a = pts[j]
      const b = pts[(j + 1) % pts.length]
      // Only draw walls facing generally south/east (visible from our NW roof lift)
      const ex = b.x - a.x, ey = b.y - a.y
      const cross = ex * off.dy - ey * off.dx
      if (cross === 0) continue
      ctx.fillStyle = ex >= 0 ? pal.wallLight : pal.wallDark
      ctx.beginPath()
      ctx.moveTo(a.x, a.y)
      ctx.lineTo(b.x, b.y)
      ctx.lineTo(b.x + off.dx, b.y + off.dy)
      ctx.lineTo(a.x + off.dx, a.y + off.dy)
      ctx.closePath()
      ctx.fill()
    }

    // Roof polygon
    tracePoly(ctx, pts, off.dx, off.dy)
    ctx.fillStyle = roofColor(item.kind, pal)
    ctx.fill()
    ctx.strokeStyle = pal.stroke
    ctx.lineWidth = 0.9
    ctx.stroke()

    // Crisp architectural highlight on roof rim
    ctx.strokeStyle = pal.roofRim
    ctx.lineWidth = 0.5
    ctx.stroke()
  }

  ctx.restore()
  return projected.length
}

// Compute evenly-spaced directional chevrons [{ x, y, angleDeg }] along a screen-space route polyline.
export function routeChevrons(screenPts, spacingPx = 56, maxChevrons = 48) {
  if (!Array.isArray(screenPts) || screenPts.length < 2) return []
  const step = Math.max(24, Number(spacingPx) || 56)
  const out = []
  let acc = step * 0.5
  for (let i = 0; i < screenPts.length - 1 && out.length < maxChevrons; i++) {
    const a = screenPts[i], b = screenPts[i + 1]
    const dx = b.x - a.x, dy = b.y - a.y
    const len = Math.hypot(dx, dy)
    if (len < 1e-3) continue
    const angleDeg = Math.atan2(dy, dx) * (180 / Math.PI)
    let d = acc
    while (d <= len && out.length < maxChevrons) {
      const t = d / len
      out.push({
        x: Number((a.x + dx * t).toFixed(1)),
        y: Number((a.y + dy * t).toFixed(1)),
        angleDeg: Number(angleDeg.toFixed(1)),
      })
      d += step
    }
    acc = d - len
  }
  return out
}
