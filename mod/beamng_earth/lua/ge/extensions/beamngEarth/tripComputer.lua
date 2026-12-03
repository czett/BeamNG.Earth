-- Trip A / Trip B computer: distance, moving time, fuel / energy use, instantaneous and
-- average L/100km or kWh/100km, and remaining range. Pure module, no engine requires.
local M = {}

function M.newTrip()
  return { distKm = 0, timeS = 0, fuelL = 0, energyKwh = 0, movingS = 0 }
end

local function copyTrip(t)
  return {
    distKm = t.distKm, timeS = t.timeS, fuelL = t.fuelL,
    energyKwh = t.energyKwh, movingS = t.movingS,
  }
end

local st = {
  a = M.newTrip(),
  b = M.newTrip(),
  instant = 0,
  avg = 0,
  rangeKm = nil,
  kind = 'fuel',
  capacityL = nil,
  capacityKwh = nil,
  lastFuelL = nil,
  lastEnergyKwh = nil,
  lastSpeed = 0,
}

local function addConsumption(trips, field, amount)
  if amount and amount > 0 then
    trips.a[field] = trips.a[field] + amount
    trips.b[field] = trips.b[field] + amount
  end
end

-- Advance both trips by dt seconds and a sample { speedKph, fuelVolumeL, energyKwh,
-- kind, capacityL, capacityKwh }. Returns the state.
function M.update(dt, sample)
  dt = tonumber(dt) or 0
  if type(sample) ~= 'table' then sample = {} end

  local speedKph = tonumber(sample.speedKph) or 0
  if type(sample.kind) == 'string' and (sample.kind == 'fuel' or sample.kind == 'ev') then
    st.kind = sample.kind
  end
  local capacityL = tonumber(sample.capacityL)
  if capacityL and capacityL > 0 then st.capacityL = capacityL end
  local capacityKwh = tonumber(sample.capacityKwh)
  if capacityKwh and capacityKwh > 0 then st.capacityKwh = capacityKwh end

  local distKm = 0
  if dt > 0 then
    distKm = speedKph / 3600 * dt
    st.a.distKm = st.a.distKm + distKm
    st.b.distKm = st.b.distKm + distKm
    if speedKph > 1 then
      st.a.timeS = st.a.timeS + dt
      st.a.movingS = st.a.movingS + dt
      st.b.timeS = st.b.timeS + dt
      st.b.movingS = st.b.movingS + dt
    end
  end
  st.lastSpeed = speedKph

  -- Fuel / energy use from the drop in stored volume since the previous sample.
  local usedSinceLast = 0
  local fuelNow = tonumber(sample.fuelVolumeL)
  if fuelNow then
    if st.lastFuelL and fuelNow < st.lastFuelL then
      local used = st.lastFuelL - fuelNow
      addConsumption(st, 'fuelL', used)
      if st.kind ~= 'ev' then usedSinceLast = usedSinceLast + used end
    end
    st.lastFuelL = fuelNow
  end
  local energyNow = tonumber(sample.energyKwh)
  if energyNow then
    if st.kind == 'ev' and st.lastEnergyKwh and energyNow < st.lastEnergyKwh then
      local used = st.lastEnergyKwh - energyNow
      addConsumption(st, 'energyKwh', used)
      usedSinceLast = usedSinceLast + used
    end
    st.lastEnergyKwh = energyNow
  end

  -- Instantaneous consumption (smoothed), only when enough distance has accrued.
  if usedSinceLast > 0 and distKm > 0.0005 then
    local fresh = usedSinceLast / distKm * 100
    st.instant = 0.7 * st.instant + 0.3 * fresh
  end

  -- Average over both trips (they accumulate the same deltas until reset separately).
  local totalDist = st.a.distKm + st.b.distKm
  local totalUse = (st.kind == 'ev') and (st.a.energyKwh + st.b.energyKwh) or (st.a.fuelL + st.b.fuelL)
  st.avg = totalDist > 0 and (totalUse / totalDist * 100) or 0

  -- Remaining range from the current store and the average.
  local capacity = (st.kind == 'ev') and st.capacityKwh or st.capacityL
  local remaining = (st.kind == 'ev') and st.lastEnergyKwh or st.lastFuelL
  if capacity and capacity > 0 then
    if remaining and st.avg > 0.5 then
      st.rangeKm = remaining / st.avg * 100
    else
      st.rangeKm = capacity / ((st.kind == 'ev') and 20 or 8) * 100
    end
  end

  return M.state()
end

-- Zero one trip ('a' | 'b' | 'all', default 'all'). Range is left untouched.
function M.reset(which)
  which = which or 'all'
  if which == 'a' then
    st.a = M.newTrip()
  elseif which == 'b' then
    st.b = M.newTrip()
  else
    st.a, st.b = M.newTrip(), M.newTrip()
    -- Both trips start fresh: the next fuel/energy sample becomes the baseline, so a
    -- volume carried over from before the reset cannot read as phantom consumption.
    st.lastFuelL, st.lastEnergyKwh = nil, nil
  end
  -- The smoothed instantaneous value belongs to the pre-reset distance; the average is
  -- recomputed over what is left so a partial reset cannot mix a zeroed trip with the other.
  st.instant = 0
  local totalDist = st.a.distKm + st.b.distKm
  local totalUse = (st.kind == 'ev') and (st.a.energyKwh + st.b.energyKwh) or (st.a.fuelL + st.b.fuelL)
  st.avg = totalDist > 0 and (totalUse / totalDist * 100) or 0
  return M.state()
end

function M.setKind(kind)
  if kind == 'fuel' or kind == 'ev' then st.kind = kind end
  return st.kind
end

function M.state()
  return {
    a = copyTrip(st.a),
    b = copyTrip(st.b),
    instant = st.instant,
    avg = st.avg,
    rangeKm = st.rangeKm,
    kind = st.kind,
  }
end

return M
