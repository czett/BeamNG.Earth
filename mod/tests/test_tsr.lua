-- luajit mod/tests/test_tsr.lua
-- Traffic Sign Recognition (tsr.lua): priority resolution, Autobahn unlimited, overspeed
-- tolerance & severity, curve advisory, and the chime-once alert transition.
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local TSR = require('beamngEarth/tsr')

------------------------------------------------------------------------------------------
-- 1. Sign priority
------------------------------------------------------------------------------------------
do
  local rw = TSR.resolve({ roadworksKph = 30, unlimited = true, zoneKph = 60, inTown = true, posted = 100 })
  T.check(rw and rw.kind == 'roadworks' and rw.kph == 30 and rw.source == 'roadworks', 'roadworks beats unlimited')

  local vms = TSR.resolve({ vmsKph = 80, unlimited = true, posted = 100 })
  T.check(vms and vms.kind == 'vms' and vms.kph == 80, 'vms beats unlimited')

  local unl = TSR.resolve({ unlimited = true, zoneKph = 60, inTown = true, posted = 100 })
  T.check(unl and unl.kind == 'unlimited' and unl.unlimited == true and unl.kph == nil, 'unlimited beats zone/town/posted')

  local zone = TSR.resolve({ zoneKph = 60, inTown = true, posted = 100 })
  T.check(zone and zone.kind == 'zone' and zone.kph == 60, 'zone beats town/posted')

  local town = TSR.resolve({ inTown = true, posted = 100 })
  T.check(town and town.kind == 'town' and town.kph == 50 and town.label == '50', 'town -> 50')

  local posted = TSR.resolve({ posted = 70 })
  T.check(posted and posted.kind == 'posted' and posted.kph == 70, 'posted is the last resort')

  T.check(TSR.resolve({}) == nil, 'nothing -> nil')
  T.check(TSR.resolve({ posted = 0, zoneKph = -5 }) == nil, 'non-positive limits -> nil')
end

------------------------------------------------------------------------------------------
-- 2. Autobahn infinity
------------------------------------------------------------------------------------------
do
  local sign = TSR.resolve({ unlimited = true })
  T.check(sign.kind == 'unlimited' and sign.label == 'Autobahn ∞', 'unlimited label is Autobahn ∞')
  local over = TSR.overspeed(300, sign, 10)
  T.check(over.over == false and over.alert == false and over.severity == 'none', 'no overspeed at 300 km/h on unlimited')
end

------------------------------------------------------------------------------------------
-- 3. Overspeed tolerance & severity
------------------------------------------------------------------------------------------
do
  local sign = TSR.resolve({ posted = 50 })
  local at60 = TSR.overspeed(60, sign, 10)
  T.check(at60.over == false and at60.alert == false and at60.delta == 10, '50 limit at 60: 10 delta but not over (tol 10)')

  local at61 = TSR.overspeed(61, sign, 10)
  T.check(at61.over == true and at61.alert == true and at61.severity == 'warn', '50 limit at 61: over, warn')

  local at95 = TSR.overspeed(95, sign, 10)
  T.check(at95.over == true and at95.severity == 'critical', '50 limit at 95: critical')

  T.check(TSR.overspeed(300, nil, 10).over == false, 'no sign -> never over')
end

------------------------------------------------------------------------------------------
-- 4. Curve advisory
------------------------------------------------------------------------------------------
do
  local dry = TSR.curveAdvisory(100, false)
  local wet = TSR.curveAdvisory(100, true)
  T.check(dry and dry % 10 == 0, 'dry advisory is floored to 10 (' .. tostring(dry) .. ')')
  T.check(wet and dry and wet < dry, 'wet advisory is lower than dry')
  T.check(TSR.curveAdvisory(10, false) == nil, 'tiny radius -> nil')
  T.check(TSR.curveAdvisory(nil, false) == nil, 'nil radius -> nil')
end

------------------------------------------------------------------------------------------
-- 5. Town road classes
------------------------------------------------------------------------------------------
do
  for _, cls in ipairs({ 'residential', 'living_street', 'unclassified', 'service', 'pedestrian', 'tertiary', 'TERTIARY' }) do
    T.check(TSR.townFromClass(cls) == true, 'town class: ' .. cls)
  end
  for _, cls in ipairs({ 'motorway', 'trunk', 'primary', 'secondary', '', nil }) do
    T.check(TSR.townFromClass(cls) == false, 'not town class: ' .. tostring(cls))
  end
end

------------------------------------------------------------------------------------------
-- 6. Stateful update: alert chime fires once per overspeed episode
------------------------------------------------------------------------------------------
do
  TSR.reset()
  local s = TSR.update(0.1, { posted = 50 }, { speedKph = 70 })
  T.check(s.chimeSeq == 1 and s.chimeKind == 'overspeed', 'first overspeed increments chimeSeq')
  T.check(s.sign.kind == 'posted' and s.overspeed.alert == true, 'update resolves sign and alert')

  s = TSR.update(0.1, { posted = 50 }, { speedKph = 75 })
  T.check(s.chimeSeq == 1, 'still over: chimeSeq does not increment again')

  s = TSR.update(0.1, { posted = 50 }, { speedKph = 55 })
  T.check(s.chimeSeq == 1 and s.overspeed.alert == false, 'slowing down clears the alert without a new chime')

  s = TSR.update(0.1, { posted = 50 }, { speedKph = 70 })
  T.check(s.chimeSeq == 2 and s.chimeKind == 'overspeed', 'a new overspeed episode bumps chimeSeq again')

  TSR.reset()
  local r = TSR.state()
  T.check(r.chimeSeq == 0 and r.sign == nil and r.overspeed == nil, 'reset clears state')
end

T.done('test_tsr')
