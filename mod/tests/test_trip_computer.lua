-- luajit mod/tests/test_trip_computer.lua
-- Trip A / Trip B computer (tripComputer.lua): distance & moving time, fuel / EV averages,
-- refuel handling, remaining range, and independent resets.
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local TC = require('beamngEarth/tripComputer')

local function fresh()
  TC.reset('all')
  TC.setKind('fuel')
end

------------------------------------------------------------------------------------------
-- 1. Distance integrates speed * dt; time only while moving; average speed
------------------------------------------------------------------------------------------
do
  fresh()
  TC.update(1, { speedKph = 72, fuelVolumeL = 50 })
  local s = TC.state()
  T.near(s.a.distKm, 0.02, 1e-9, '72 km/h for 1 s -> 0.02 km')
  T.near(s.b.distKm, 0.02, 1e-9, 'both trips accumulate distance')
  T.near(s.a.timeS, 1, 1e-9, 'moving time accrues')

  TC.update(1, { speedKph = 0 })
  s = TC.state()
  T.near(s.a.timeS, 1, 1e-9, 'stopped: no time added')

  -- 10 km in 0.5 h -> 20 km/h average over trip A
  fresh()
  TC.update(1800, { speedKph = 20 })
  s = TC.state()
  T.near(s.a.distKm, 10, 1e-9, '10 km travelled')
  T.near(s.a.timeS, 1800, 1e-9, '1800 s moving time')
  T.near(s.a.distKm / (s.a.timeS / 3600), 20, 1e-9, 'average speed 20 km/h')
end

------------------------------------------------------------------------------------------
-- 2. Fuel consumption: 0.8 L over 10 km -> 8.0 L/100km; refuel does not go negative
------------------------------------------------------------------------------------------
do
  fresh()
  TC.update(0, { fuelVolumeL = 50, capacityL = 50 })
  TC.update(3600, { speedKph = 10, fuelVolumeL = 49.2, capacityL = 50 })
  local s = TC.state()
  T.near(s.a.fuelL, 0.8, 1e-9, 'used 0.8 L')
  T.near(s.avg, 8.0, 1e-9, '8.0 L/100km average')
  T.check(s.a.rangeKm == nil, 'range lives on the module state, not the trip')

  -- Refuel: volume increases; baseline resets without creating a negative
  TC.update(3600, { speedKph = 0, fuelVolumeL = 60, capacityL = 60 })
  s = TC.state()
  T.near(s.a.fuelL, 0.8, 1e-9, 'refuel does not add a negative consumption')
  T.check(s.avg >= 0, 'average stays non-negative after refuel')
end

------------------------------------------------------------------------------------------
-- 3. EV kWh/100km path
------------------------------------------------------------------------------------------
do
  TC.reset('all')
  TC.setKind('ev')
  TC.update(0, { energyKwh = 80, capacityKwh = 80 })
  TC.update(3600, { speedKph = 10, energyKwh = 78, capacityKwh = 80 })
  local s = TC.state()
  T.check(s.kind == 'ev', 'kind stays ev')
  T.near(s.a.energyKwh, 2, 1e-9, 'used 2 kWh')
  T.near(s.avg, 20.0, 1e-9, '20.0 kWh/100km average')
end

------------------------------------------------------------------------------------------
-- 4. Remaining range from remaining / average
------------------------------------------------------------------------------------------
do
  fresh()
  TC.update(0, { fuelVolumeL = 50, capacityL = 50 })
  TC.update(3600, { speedKph = 10, fuelVolumeL = 49.2, capacityL = 50 })
  local s = TC.state()
  T.near(s.avg, 8.0, 1e-9, 'average 8 L/100km before range')
  T.near(s.rangeKm, 49.2 / 8.0 * 100, 1e-6, 'range = remaining 49.2 L / 8 * 100 = 615 km')
end

------------------------------------------------------------------------------------------
-- 5. reset('a') zeroes A only; reset('all') zeroes both
------------------------------------------------------------------------------------------
do
  fresh()
  TC.update(3600, { speedKph = 10 })
  TC.update(3600, { speedKph = 10 })
  T.near(TC.state().a.distKm, 20, 1e-9, '20 km on A')

  TC.reset('a')
  local s = TC.state()
  T.near(s.a.distKm, 0, 1e-12, 'reset(a) zeroes A')
  T.near(s.b.distKm, 20, 1e-9, 'reset(a) leaves B intact')

  TC.reset('all')
  s = TC.state()
  T.near(s.a.distKm, 0, 1e-12, 'reset(all) zeroes A')
  T.near(s.b.distKm, 0, 1e-12, 'reset(all) zeroes B')
end

T.done('test_trip_computer')
