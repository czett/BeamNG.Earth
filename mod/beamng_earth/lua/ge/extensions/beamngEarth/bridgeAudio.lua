-- Tactile bridge audio: expansion-joint & abutment axle thumps (ba-dum delayed by wheelbase / v)
-- from a 4-emitter pool, plus subtle steel-truss deck hum on kind == 1 bridges.
-- Consumes `deck_spans` messages from server/deckspans.py.
local M = {}

M.ON = true
M.MIN_SPEED_MS = 4.0
M.FULL_SPEED_MS = 34.0
M.LAT_M = 9.0
M.APPROACH_M = 12.0
M.COS_MIN = 0.75
M.JOINT_COOLDOWN_S = 0.6
M.POOL_SIZE = 4
M.DEFAULT_WHEELBASE_M = 2.7
M.THUMP_FILE = '/levels/beamng_earth/art/sound/expansion_joint.wav'
M.TRUSS_HUM_FILE = '/levels/beamng_earth/art/sound/steel_truss_hum.wav'
M.THUMP_BASE_VOL = 0.28
M.THUMP_MAX_VOL = 0.80
M.TRUSS_HUM_GAIN = 0.22
M.TRUSS_HUM_FADE_S = 0.35

local sqrt, min, max, abs, floor = math.sqrt, math.min, math.max, math.abs, math.floor

local spans = {}
local aid = nil
local clock = 0
local prevSpanS = {}
local lastHit = {}
local pendingRear = {}
local pool = {}
local poolIdx = 0
local humEm = nil
local humVol = 0
local warnedMissing = {}
local lastOnBridge = false
local lastSpanId = nil

M.stats = { spans = 0, hits = 0, frontThumps = 0, rearThumps = 0, poolCreates = 0 }

local function clamp(v, lo, hi)
  return max(lo, min(hi, v))
end

local function makeSpan(flat, bits, bkind, jts)
  if type(flat) ~= 'table' then return nil end
  local n = floor(#flat / 2)
  if n < 2 then return nil end
  local pts, cum = {}, { 0 }
  local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
  for i = 1, 2 * n do
    local v = tonumber(flat[i])
    if not v or v ~= v or abs(v) > 1e7 then return nil end
    pts[i] = v
  end
  for k = 1, n do
    local x, y = pts[2 * k - 1], pts[2 * k]
    x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    if k > 1 then
      local dx, dy = x - pts[2 * k - 3], y - pts[2 * k - 2]
      cum[k] = cum[k - 1] + sqrt(dx * dx + dy * dy)
    end
  end
  local len = cum[n]
  if len <= 1e-3 then return nil end
  local joints = {}
  if type(jts) == 'table' then
    for _, j in ipairs(jts) do
      local u = tonumber(j)
      if u and u > 0 and u < len then
        joints[#joints + 1] = u
      end
    end
    table.sort(joints)
  end
  bits = tonumber(bits) or 0
  return {
    pts = pts, n = n, cum = cum, len = len,
    box = { x0, y0, x1, y1 },
    abut0 = bits % 2 == 1,
    abut1 = floor(bits / 2) % 2 == 1,
    kind = tonumber(bkind) or 0,
    joints = joints,
    id = string.format('%.0f_%.0f_%.0f_%.0f', pts[1], pts[2], pts[2 * n - 1], pts[2 * n]),
  }
end

function M.onSpans(msg, currentAnchor)
  if type(msg) ~= 'table' or msg.anchorId ~= currentAnchor or type(msg.spans) ~= 'table' then return false end
  local out = {}
  local abut = type(msg.abut) == 'table' and msg.abut or {}
  local kinds = type(msg.kind) == 'table' and msg.kind or {}
  local allJoints = type(msg.joints) == 'table' and msg.joints or {}
  for i, flat in ipairs(msg.spans) do
    local sp = makeSpan(flat, abut[i], kinds[i], allJoints[i])
    if sp then out[#out + 1] = sp end
  end
  spans = out
  aid = msg.anchorId
  M.stats.spans = #out
  return true
end

function M.thumpParams(speedMs)
  local s = max(0, tonumber(speedMs) or 0)
  local t = clamp((s - M.MIN_SPEED_MS) / (M.FULL_SPEED_MS - M.MIN_SPEED_MS), 0, 1)
  local vol = M.THUMP_BASE_VOL + (M.THUMP_MAX_VOL - M.THUMP_BASE_VOL) * t
  local pitch = 0.85 + 0.30 * t
  return vol, pitch
end

local function hasSoundFile(path)
  if not (FS and FS.fileExists and FS:fileExists(path)) then
    if not warnedMissing[path] then
      log('W', 'beamngEarth', 'bridgeAudio sound file not available: ' .. tostring(path))
      warnedMissing[path] = true
    end
    return false
  end
  return true
end

local function acquirePoolEmitter(slot)
  local existing = pool[slot]
  if existing and simObjectExists and simObjectExists(existing) then return existing end
  if not (createObject and Sim and hasSoundFile(M.THUMP_FILE)) then return nil end
  local ok, emitter = pcall(function()
    local e = Sim.upcast(createObject('SFXEmitter'))
    if not e then return nil end
    e:setTransform(MatrixF(true))
    e:setField('fileName', 0, M.THUMP_FILE)
    e:setField('playOnAdd', 0, '0')
    e:setField('is3D', 0, '0')
    e:setField('isLooping', 0, '0')
    e:setField('volume', 0, tostring(M.THUMP_BASE_VOL))
    e.canSave = false
    e:registerObject('bngEarthBridgeThump_' .. tostring(slot))
    return e
  end)
  if ok and emitter then
    pool[slot] = emitter
    M.stats.poolCreates = M.stats.poolCreates + 1
    return emitter
  end
  return nil
end

local function playThump(vol, pitch)
  poolIdx = (poolIdx % M.POOL_SIZE) + 1
  local e = acquirePoolEmitter(poolIdx)
  if not e then return false end
  if e.stop then pcall(e.stop, e) end
  if e.setVolumePitchCT then pcall(e.setVolumePitchCT, e, vol, pitch, 0, 0) end
  if e.setField then pcall(e.setField, e, 'volume', 0, tostring(vol)) end
  e:play()
  return true
end

local function updateHum(dt, wantVol, pitch)
  local step = max(M.TRUSS_HUM_GAIN, humVol) * dt / max(0.05, M.TRUSS_HUM_FADE_S)
  if humVol < wantVol then
    humVol = min(wantVol, humVol + step)
  else
    humVol = max(wantVol, humVol - step)
  end
  if humEm and simObjectExists and not simObjectExists(humEm) then humEm = nil end
  if humVol > 0.001 and not humEm then
    if createObject and Sim and hasSoundFile(M.TRUSS_HUM_FILE) then
      local ok, emitter = pcall(function()
        local e = Sim.upcast(createObject('SFXEmitter'))
        if not e then return nil end
        e:setTransform(MatrixF(true))
        e:setField('fileName', 0, M.TRUSS_HUM_FILE)
        e:setField('playOnAdd', 0, '1')
        e:setField('is3D', 0, '0')
        e:setField('isLooping', 0, '1')
        e:setField('volume', 0, tostring(humVol))
        e.canSave = false
        e:registerObject('bngEarthBridgeTrussHum')
        e:play()
        return e
      end)
      if ok and emitter then humEm = emitter end
    end
  end
  if humEm then
    if humVol <= 0.001 and wantVol <= 0 then
      pcall(humEm.delete, humEm)
      humEm = nil
    else
      if humEm.setVolumePitchCT then pcall(humEm.setVolumePitchCT, humEm, humVol, pitch, 0, 0) end
    end
  end
end

local function spanProjection(sp, x, y, ux, uy)
  local p = sp.pts
  local bestD2, bestU, bestSx, bestSy, bestSeg = math.huge, 0, 1, 0, 1
  for k = 1, sp.n - 1 do
    local ax, ay, bx, by = p[2 * k - 1], p[2 * k], p[2 * k + 1], p[2 * k + 2]
    local dx, dy = bx - ax, by - ay
    local l2 = dx * dx + dy * dy
    local t = l2 > 1e-9 and ((x - ax) * dx + (y - ay) * dy) / l2 or 0
    if t < 0 then t = 0 elseif t > 1 then t = 1 end
    local qx, qy = ax + t * dx, ay + t * dy
    local ex, ey = x - qx, y - qy
    local d2 = ex * ex + ey * ey
    if d2 < bestD2 then
      local l = sqrt(l2)
      bestD2 = d2
      bestU = sp.cum[k] + t * l
      bestSeg = k
      if l > 1e-6 then bestSx, bestSy = dx / l, dy / l end
    end
  end
  local sSigned, perpDist = bestU, sqrt(bestD2)
  if bestSeg == 1 and bestU <= 1e-6 then
    local dx, dy = x - p[1], y - p[2]
    local proj = dx * bestSx + dy * bestSy
    if proj < 0 then
      if proj < -M.APPROACH_M then return math.huge, 0, 0 end
      sSigned = proj
      perpDist = abs(-dx * bestSy + dy * bestSx)
    end
  elseif bestSeg == sp.n - 1 and bestU >= sp.len - 1e-6 then
    local ex, ey = p[2 * sp.n - 1], p[2 * sp.n]
    local dx, dy = x - ex, y - ey
    local proj = dx * bestSx + dy * bestSy
    if proj > 0 then
      if proj > M.APPROACH_M then return math.huge, sp.len, 0 end
      sSigned = sp.len + proj
      perpDist = abs(-dx * bestSy + dy * bestSx)
    end
  end
  local absDot = abs(ux * bestSx + uy * bestSy)
  return perpDist, sSigned, absDot
end

-- The span covering x, y (within maxPerp metres of its centreline, and within 5 m of its ends), or nil.
function M.spanAt(x, y, maxPerp)
  x, y = tonumber(x), tonumber(y)
  if not x or not y then return nil end
  local mp = tonumber(maxPerp) or 8
  for _, sp in ipairs(spans) do
    local b = sp.box
    if x >= b[1] - mp and x <= b[3] + mp and y >= b[2] - mp and y <= b[4] + mp then
      local perp, sSigned = spanProjection(sp, x, y, 1, 0)
      if perp <= mp and sSigned >= -5 and sSigned <= sp.len + 5 then return sp end
    end
  end
  return nil
end

-- Is x, y on a bridge deck (any span)?
function M.isOnBridge(x, y)
  return M.spanAt(x, y) ~= nil
end

local function vehicleWheelbase(veh)
  if type(veh) == 'table' and tonumber(veh.wheelbase) then
    return max(1.2, min(12.0, tonumber(veh.wheelbase)))
  end
  if veh and veh.getWheelbase then
    local ok, wb = pcall(veh.getWheelbase, veh)
    if ok and tonumber(wb) and tonumber(wb) > 1.0 then
      return max(1.2, min(12.0, tonumber(wb)))
    end
  end
  return M.DEFAULT_WHEELBASE_M
end

local function fireCrossing(speed, wheelbase)
  local vol, pitch = M.thumpParams(speed)
  playThump(vol, pitch)
  M.stats.hits = M.stats.hits + 1
  M.stats.frontThumps = M.stats.frontThumps + 1
  local delay = clamp(wheelbase / max(speed, M.MIN_SPEED_MS), 0.02, 1.0)
  pendingRear[#pendingRear + 1] = {
    at = clock + delay,
    vol = vol * 0.90,
    pitch = pitch * 0.94,
  }
end

local function flushPending()
  for i = #pendingRear, 1, -1 do
    local item = pendingRear[i]
    if clock >= item.at then
      table.remove(pendingRear, i)
      playThump(item.vol, item.pitch)
      M.stats.rearThumps = M.stats.rearThumps + 1
    end
  end
end

function M.setEnabled(on)
  M.ON = on ~= false
  if not M.ON then
    pendingRear = {}
    prevSpanS = {}
    updateHum(1, 0, 1)
  end
end

function M.update(dtReal, running)
  local dt = max(0, min(0.25, tonumber(dtReal) or 0))
  if not M.ON or running == false then
    updateHum(dt, 0, 1)
    return
  end
  clock = clock + dt
  flushPending()

  local veh = getPlayerVehicle and getPlayerVehicle(0)
  if not veh then
    prevSpanS = {}
    lastOnBridge, lastSpanId = false, nil
    updateHum(dt, 0, 1)
    return
  end
  local ok, pos, vel = pcall(function() return veh:getPosition(), veh:getVelocity() end)
  if not ok or not pos or not vel then
    prevSpanS = {}
    lastOnBridge, lastSpanId = false, nil
    updateHum(dt, 0, 1)
    return
  end
  local speed = sqrt((vel.x or 0) ^ 2 + (vel.y or 0) ^ 2 + (vel.z or 0) ^ 2)
  local speed2d = sqrt((vel.x or 0) ^ 2 + (vel.y or 0) ^ 2)
  local spAt = M.spanAt(pos.x, pos.y)
  lastOnBridge = spAt ~= nil
  lastSpanId = spAt and spAt.id or nil
  if speed <= M.MIN_SPEED_MS or speed2d <= 0.5 then
    prevSpanS = {}
    updateHum(dt, 0, 1)
    return
  end

  local ux, uy = vel.x / speed2d, vel.y / speed2d
  local wb = vehicleWheelbase(veh)
  local nextS = {}
  local onTruss = false
  local reach = M.LAT_M + M.APPROACH_M

  for _, sp in ipairs(spans) do
    local b = sp.box
    if pos.x >= b[1] - reach and pos.x <= b[3] + reach and pos.y >= b[2] - reach and pos.y <= b[4] + reach then
      local perp, sSigned, absDot = spanProjection(sp, pos.x, pos.y, ux, uy)
      if perp <= M.LAT_M and absDot >= M.COS_MIN then
        nextS[sp.id] = sSigned
        if sp.kind == 1 and sSigned >= 0 and sSigned <= sp.len then
          onTruss = true
        end
        local pS = prevSpanS[sp.id]
        if pS ~= nil and pS ~= sSigned then
          local function checkTarget(tag, target)
            if (pS < target and sSigned >= target) or (pS > target and sSigned <= target) then
              local hk = sp.id .. ':' .. tag
              if (lastHit[hk] or -math.huge) + M.JOINT_COOLDOWN_S <= clock then
                lastHit[hk] = clock
                fireCrossing(speed, wb)
              end
            end
          end
          if sp.abut0 then checkTarget('a0', 0) end
          if sp.abut1 then checkTarget('a1', sp.len) end
          for idx, ju in ipairs(sp.joints) do
            checkTarget('j' .. tostring(idx), ju)
          end
        end
      end
    end
  end
  prevSpanS = nextS

  local wantHum, humPitch = 0, 1
  if onTruss then
    local t = clamp((speed - M.MIN_SPEED_MS) / (M.FULL_SPEED_MS - M.MIN_SPEED_MS), 0, 1)
    wantHum = M.TRUSS_HUM_GAIN * t
    humPitch = 0.85 + 0.30 * t
  end
  updateHum(dt, wantHum, humPitch)
end

function M.newFrame()
  spans = {}
  aid = nil
  prevSpanS = {}
  lastHit = {}
  pendingRear = {}
  lastOnBridge, lastSpanId = false, nil
  M.stats.spans = 0
  updateHum(1, 0, 1)
end

local function clearEmitters()
  for i = 1, M.POOL_SIZE do
    local e = pool[i]
    if e and simObjectExists and simObjectExists(e) then pcall(e.delete, e) end
    pool[i] = nil
  end
  poolIdx = 0
  if humEm and simObjectExists and simObjectExists(humEm) then pcall(humEm.delete, humEm) end
  humEm = nil
  humVol = 0
end

function M.clear()
  M.newFrame()
  clearEmitters()
end

function M.reset()
  M.clear()
  clock = 0
  M.stats = { spans = 0, hits = 0, frontThumps = 0, rearThumps = 0, poolCreates = 0 }
end

function M.status()
  return {
    enabled = M.ON,
    aid = aid,
    spans = #spans,
    pendingRear = #pendingRear,
    humVol = humVol,
    onBridge = lastOnBridge,
    span = lastSpanId,
    stats = M.stats,
  }
end

return M
