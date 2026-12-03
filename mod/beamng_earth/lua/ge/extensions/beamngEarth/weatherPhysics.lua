-- Live surface physics: road grip from precipitation, wetness and air temperature; aquaplaning
-- above ~90 km/h; bridge black ice ("Brückenglätte") on bridge decks at <= +2.5 C, while ground
-- roads only freeze at <= 0 C. Pure Lua, no engine dependencies at load: the engine's ground
-- models (be:setGroundModel / getGroundModel) are reached through pcall, only when present.
--
-- weather.lua builds env once per cadence: { tempC, dewC, rainMmH, snowCmH, windMs, wetness,
-- speedKph, bridge, inTunnel } and calls M.update(dt, env); statusbar shows the surface.
local M = {}

M.TICK_S = 0.5
M.APPLY_S = 2.0
M.BRIDGE_ICE_C = 2.5
M.GROUND_ICE_C = 0.0
M.AQUAPLANE_KPH = 90
M.PUDDLE_START = 0.25
M.DRY_RATE = 0.020
M.MIN_GRIP = 0.15
M.GROUND_NAMES = { 'ASPHALT_OLD', 'ASPHALT', 'COBBLESTONE', 'DIRT', 'GRASS' }

local function clamp(v, lo, hi)
  if v < lo then return lo elseif v > hi then return hi end
  return v
end

-- Layer 12: humidity from the air and dew-point temperatures (Magnus); 0..1, 0 without both.
function M.humidity(tempC, dewC)
  local t, d = tonumber(tempC), tonumber(dewC)
  if not t or not d then return 0 end
  local es = math.exp(17.625 * d / (243.04 + d))
  local e = math.exp(17.625 * t / (243.04 + t))
  return clamp(es / e, 0, 1)
end

-- One step of road wetness: rain adds at most 0.5/s, drying removes DRY_RATE/s scaled by warmth
-- (colder dries slower) and wind. Clamped to 0..1.
function M.wetnessStep(wetness, dt, rainMmH, tempC, windMs)
  local w = tonumber(wetness) or 0
  local d = tonumber(dt) or 0
  local rain = tonumber(rainMmH) or 0
  if rain < 0 then rain = 0 end
  local t = tonumber(tempC)
  if t == nil then t = 15 end
  local wind = tonumber(windMs) or 0
  local add = math.min(0.5, rain / 20) * d
  local tempFactor = clamp((t - 2) / 20, 0.15, 1.5)
  local windFactor = clamp(wind / 10, 0, 1)
  local dry = M.DRY_RATE * d * tempFactor * (1 + 0.25 * windFactor)
  return clamp(w + add - dry, 0, 1)
end

-- Standing-water depth in metres: what the road cannot drain, plus the rain falling now.
function M.puddleDepth(wetness, rainMmH)
  local wet = tonumber(wetness) or 0
  return math.max(0, (wet - 0.55) * 0.9) + math.min(0.2, (tonumber(rainMmH) or 0) * 0.004)
end

-- Snow cover 0..1 from the hourly snow depth / fall (5 cm = fully covered).
function M.snowCover(snowCmH)
  return clamp((tonumber(snowCmH) or 0) / 5, 0, 1)
end

-- Grip 0..1 for a surface state s at speedKph: wetness, aquaplaning above ~90 km/h, snow, and a
-- strong multiplier loss on ice. Never below MIN_GRIP.
function M.gripFor(s, speedKph)
  s = type(s) == 'table' and s or {}
  local speed = tonumber(speedKph) or 0
  local wet = tonumber(s.wetness) or 0
  local puddle = tonumber(s.puddle) or 0
  local snow = tonumber(s.snow) or 0
  local ice = tonumber(s.ice) or 0
  local g = 1.0
  g = g - 0.30 * wet
  if speed >= M.AQUAPLANE_KPH and puddle > M.PUDDLE_START then
    local ag = math.min(1, (speed - M.AQUAPLANE_KPH) / 70)
    g = g - (0.22 + 0.20 * ag) * math.min(1, puddle / 0.5)
  end
  g = g - 0.45 * snow
  g = g * (1 - 0.65 * ice)
  return clamp(g, M.MIN_GRIP, 1)
end

-- The surface rules on explicit wetness / snow values (surfaceState and step share them).
local function evaluate(env, wetness, snow)
  if env.inTunnel then
    return { surface = 'dry', grip = 1, aquaplane = false, blackIce = false, warning = nil,
      wetness = 0, puddle = 0, snow = 0, ice = 0 }
  end
  local tempC = tonumber(env.tempC)
  if tempC == nil then tempC = 15 end
  local dewC = tonumber(env.dewC)
  local rain = tonumber(env.rainMmH) or 0
  local speed = tonumber(env.speedKph) or 0
  local wet = tonumber(wetness) or 0
  local sn = tonumber(snow) or 0
  local puddle = M.puddleDepth(wet, rain)
  local hum = M.humidity(tempC, dewC)
  local ice, surface, aquaplane, blackIce, warning = 0, 'dry', false, false, nil
  if env.bridge and tempC <= M.BRIDGE_ICE_C and (wet > 0.1 or sn > 0 or rain > 0 or hum >= 0.80) then
    ice, surface, blackIce, warning = 1, 'bridge_ice', true, 'Brückenglätte'
  elseif tempC <= M.GROUND_ICE_C and wet > 0.2 then
    ice, surface = 1, 'ice'
  elseif sn >= 0.15 then
    surface = 'snow'
  elseif speed >= M.AQUAPLANE_KPH and puddle > M.PUDDLE_START and wet > 0.55 then
    surface, aquaplane = 'aquaplaning', true
  elseif wet > 0.05 then
    surface = 'wet'
  else
    surface = 'dry'
  end
  local grip = M.gripFor({ wetness = wet, puddle = puddle, snow = sn, ice = ice }, speed)
  return { surface = surface, grip = grip, aquaplane = aquaplane, blackIce = blackIce, warning = warning,
    wetness = wet, puddle = puddle, snow = sn, ice = ice }
end

-- The surface state for an env (see the header): surface, grip, aquaplane, blackIce, warning,
-- wetness, puddle, snow, ice. In a tunnel always dry.
function M.surfaceState(env)
  env = type(env) == 'table' and env or {}
  if env.inTunnel then
    return { surface = 'dry', grip = 1, aquaplane = false, blackIce = false, warning = nil,
      wetness = 0, puddle = 0, snow = 0, ice = 0 }
  end
  local wet = tonumber(env.wetness) or 0
  return evaluate(env, wet, M.snowCover(env.snowCmH))
end

-- One smoothed step of a state: wetness and snow approach their targets with k = 1 - exp(-dt/2);
-- the surface, grip and booleans come from that step directly.
function M.step(state, dt, env)
  state = type(state) == 'table' and state or {}
  env = type(env) == 'table' and env or {}
  dt = tonumber(dt) or 0
  local k = 1 - math.exp(-dt / 2)
  local curWet = tonumber(state.wetness) or 0
  local curSnow = tonumber(state.snow) or 0
  local tgtWet = M.wetnessStep(curWet, dt, env.rainMmH, env.tempC, env.windMs)
  local tgtSnow = M.snowCover(env.snowCmH)
  local newWet = curWet + (tgtWet - curWet) * k
  local newSnow = curSnow + (tgtSnow - curSnow) * k
  local ev = evaluate(env, newWet, newSnow)
  local new = {}
  for key, val in pairs(state) do new[key] = val end
  new.wetness = newWet
  new.puddle = ev.puddle
  new.snow = newSnow
  new.ice = ev.ice
  new.bridge = env.bridge == true
  new.surface = ev.surface
  new.grip = ev.grip
  new.aquaplane = ev.aquaplane
  new.blackIce = ev.blackIce
  new.warning = ev.warning
  new.t = (tonumber(state.t) or 0) + dt
  new.applyT = tonumber(state.applyT) or 0
  return new
end

local function freshState()
  return { wetness = 0, puddle = 0, snow = 0, ice = 0, bridge = false, surface = 'dry', grip = 1,
    aquaplane = false, blackIce = false, warning = nil, t = 0, applyT = 0 }
end

local S = freshState()
M.stats = { applies = 0, skipped = 0, lastError = nil }
M.applyEnabled = true

-- A shallow copy of the module state.
function M.state()
  local out = {}
  for key, val in pairs(S) do out[key] = val end
  return out
end

function M.reset()
  S = freshState()
  M.stats = { applies = 0, skipped = 0, lastError = nil }
  M._prev = nil
end

function M.setApplyEnabled(on)
  M.applyEnabled = on ~= false
end

-- The engine reaches the ground models through the global be (BeamNG.Earth's own extension).
function M.available()
  local be = rawget(_G, 'be')
  return type(be) == 'table' and type(be.setGroundModel) == 'function'
end

-- Push the live grip onto every ground type we own. On the first call, snapshot the engine's
-- current models for M.restore(). Only when available and applyEnabled.
function M.applyGroundModels(state)
  if not M.applyEnabled then
    M.stats.skipped = M.stats.skipped + 1
    return false
  end
  local be = rawget(_G, 'be')
  if not (type(be) == 'table' and type(be.setGroundModel) == 'function') then
    M.stats.skipped = M.stats.skipped + 1
    return false
  end
  state = state or S
  local grip = tonumber(state.grip) or 1
  if not M._prev then
    M._prev = {}
    if type(be.getGroundModel) == 'function' then
      for _, name in ipairs(M.GROUND_NAMES) do
        local ok, prev = pcall(be.getGroundModel, be, name)
        if ok and prev ~= nil then M._prev[name] = prev end
      end
    end
  end
  local any = false
  for _, name in ipairs(M.GROUND_NAMES) do
    -- Scale the engine's own coefficient (wet asphalt is the asphalt's friction times the weather's grip), so
    -- cobblestone/dirt/grass keep their material differences instead of all becoming one absolute value.
    local prev = M._prev and M._prev[name]
    local model = {}
    if type(prev) == 'table' then
      for k, v in pairs(prev) do model[k] = v end
    end
    model.frictionCoef = (tonumber(prev and prev.frictionCoef) or 0.95) * grip
    local ok, err = pcall(be.setGroundModel, be, name, model)
    if ok then
      any = true
    else
      M.stats.skipped = M.stats.skipped + 1
      M.stats.lastError = tostring(err)
    end
  end
  if any then M.stats.applies = M.stats.applies + 1 end
  return any
end

-- Put the engine's ground models back to their snapshots (a level change, physics off).
function M.restore()
  local be = rawget(_G, 'be')
  if not (type(be) == 'table' and type(be.setGroundModel) == 'function') then return false end
  if not M._prev then return false end
  for name, prev in pairs(M._prev) do
    pcall(be.setGroundModel, be, name, prev)
  end
  M._prev = nil
  return true
end

-- Advance the module state by dtReal against env; every APPLY_S push the grip to the ground models.
function M.update(dtReal, env)
  local dt = tonumber(dtReal) or 0
  S = M.step(S, dt, env)
  if S.t - (S.applyT or 0) >= M.APPLY_S then
    S.applyT = S.t
    M.applyGroundModels(S)
  end
  return M.state()
end

return M
