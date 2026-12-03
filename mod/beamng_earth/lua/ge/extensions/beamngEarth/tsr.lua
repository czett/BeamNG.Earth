-- German Traffic Sign Recognition (TSR): resolves the effective speed limit from the
-- (posted) OSM limit, Autobahn unlimited signs (`Zeichen 282`, "Autobahn ∞"), town 50,
-- temporary roadworks limits and variable-message-sign limits, and evaluates overspeed.
-- Pure module (no engine requires), so it runs under plain luajit for the unit tests.
local M = {}

M.TOLERANCE_KPH = 10
M.PRIORITY = { roadworks = 5, unlimited = 4, zone = 3, town = 2, posted = 1 }

local TOWN_CLASSES = {
  residential = true, living_street = true, unclassified = true,
  service = true, pedestrian = true, tertiary = true,
}

local function positive(v)
  local n = tonumber(v)
  return (n and n > 0) and n or nil
end

-- Pure: the active sign from an input snapshot (all fields optional).
-- Priority: roadworks > vms > unlimited > zone > town > posted.
function M.resolve(input)
  if type(input) ~= 'table' then input = {} end

  local rw = positive(input.roadworksKph)
  if rw then
    return { kind = 'roadworks', kph = rw, label = tostring(rw), source = 'roadworks' }
  end
  local vms = positive(input.vmsKph)
  if vms then
    return { kind = 'vms', kph = vms, label = tostring(vms), source = 'vms' }
  end
  if input.unlimited == true then
    return { kind = 'unlimited', kph = nil, unlimited = true, label = 'Autobahn ∞', source = 'unlimited' }
  end
  local zone = positive(input.zoneKph)
  if zone then
    return { kind = 'zone', kph = zone, label = tostring(zone), source = 'zone' }
  end
  if input.inTown == true then
    return { kind = 'town', kph = 50, label = '50', source = 'town' }
  end
  local posted = positive(input.posted)
  if posted then
    return { kind = 'posted', kph = posted, label = tostring(posted), source = 'posted' }
  end
  return nil
end

-- Pure: overspeed state for a speed and the active sign. Unlimited signs never overspeed.
-- `delta` is the speed over the posted limit (may be > 0 even while inside the tolerance).
function M.overspeed(speedKph, sign, toleranceKph)
  local speed = tonumber(speedKph) or 0
  local tol = tonumber(toleranceKph)
  if tol == nil then tol = M.TOLERANCE_KPH end
  if type(sign) ~= 'table' or sign.unlimited == true then
    return { over = false, delta = 0, severity = 'none', alert = false }
  end
  local limit = tonumber(sign.kph)
  if not limit then
    return { over = false, delta = 0, severity = 'none', alert = false }
  end
  local delta = math.max(0, speed - limit)
  local overBy = speed - (limit + tol)
  if overBy <= 0 then
    return { over = false, delta = delta, severity = 'none', alert = false }
  end
  local severity = overBy <= 20 and 'warn' or 'critical'
  return { over = true, delta = delta, severity = severity, alert = true }
end

-- Pure: a comfortable curve advisory speed (km/h, floored to 10), or nil for no/tiny radius.
function M.curveAdvisory(radiusM, wet)
  local radius = tonumber(radiusM)
  if not radius or radius < 20 then return nil end
  local aLat = wet and 2.2 or 3.2
  local v = math.sqrt(aLat * radius) * 3.6
  return math.floor(v / 10) * 10
end

-- Pure: whether an OSM road class counts as inside a town (50 km/h default).
function M.townFromClass(roadClass)
  if type(roadClass) ~= 'string' then return false end
  return TOWN_CLASSES[roadClass:lower()] == true
end

local defaultState = function()
  return { sign = nil, overspeed = nil, chimeSeq = 0, chimeKind = nil }
end

local st = defaultState()
local wasAlert = false

-- Stateful: recompute the sign and overspeed. A false -> true alert transition bumps
-- chimeSeq once (until the alert clears).
function M.update(dt, input, opts)
  opts = type(opts) == 'table' and opts or {}
  st.sign = M.resolve(input)
  local tol = tonumber(opts.toleranceKph) or M.TOLERANCE_KPH
  st.overspeed = M.overspeed(opts.speedKph, st.sign, tol)
  local alert = st.overspeed.alert == true
  if alert and not wasAlert then
    st.chimeSeq = st.chimeSeq + 1
    st.chimeKind = 'overspeed'
  end
  wasAlert = alert
  return M.state()
end

-- Copy of the current state.
function M.state()
  return {
    sign = st.sign and {
      kind = st.sign.kind, kph = st.sign.kph, unlimited = st.sign.unlimited,
      label = st.sign.label, source = st.sign.source,
    } or nil,
    overspeed = st.overspeed and {
      over = st.overspeed.over, delta = st.overspeed.delta,
      severity = st.overspeed.severity, alert = st.overspeed.alert,
    } or nil,
    chimeSeq = st.chimeSeq,
    chimeKind = st.chimeKind,
  }
end

function M.reset()
  st = defaultState()
  wasAlert = false
end

return M
