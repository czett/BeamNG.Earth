-- luajit mod/tests/test_weather_physics.lua (weatherPhysics.lua: live grip, aquaplaning, bridge black ice)
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local WP = require('beamngEarth/weatherPhysics')

-- constants
T.check(WP.TICK_S == 0.5 and WP.APPLY_S == 2.0 and WP.BRIDGE_ICE_C == 2.5 and WP.GROUND_ICE_C == 0.0
  and WP.AQUAPLANE_KPH == 90 and WP.PUDDLE_START == 0.25, 'the documented constants')
T.check(type(WP.GROUND_NAMES) == 'table' and #WP.GROUND_NAMES == 6, 'six ground names (incl. ASPHALT_BRIDGE)')

-- humidity (Magnus)
T.near(WP.humidity(20, 20), 1, 1e-9, 'saturated air at the dew point')
T.check(WP.humidity(nil, 10) == 0 and WP.humidity(10, nil) == 0, 'humidity without a dew point is 0')

-- wetnessStep
T.check(WP.wetnessStep(0, 1, 20, 15, 0) > 0, 'rain wets the road')
T.check(WP.wetnessStep(1, 10, 50, 15, 0) == 1, 'wetness clamps at 1')
T.check(WP.wetnessStep(0.5, 10, 0, 20, 0) < 0.5, 'dries without rain')
local dry20 = WP.wetnessStep(0.5, 10, 0, 20, 0)
local dryCold = WP.wetnessStep(0.5, 10, 0, -5, 0)
T.check(dry20 < dryCold, 'colder dries slower (' .. dry20 .. ' < ' .. dryCold .. ')')

-- puddleDepth
T.check(WP.puddleDepth(0.5, 0) == 0, 'no puddle below the threshold')
T.check(WP.puddleDepth(1.0, 0) > 0.3, 'a soaked road has depth')
T.check(WP.puddleDepth(0.0, 100) <= 0.2, 'the rain term is capped')

-- snowCover
T.near(WP.snowCover(2.5), 0.5, 1e-9, 'half cover at 2.5 cm')
T.check(WP.snowCover(99) == 1 and WP.snowCover(nil) == 0, 'snow cover clamps 0..1')

-- gripFor
local dry = WP.gripFor({ wetness = 0, snow = 0, ice = 0 }, 100)
T.near(dry, 1, 1e-9, 'dry grip 1')
local wetGrip = WP.gripFor({ wetness = 0.5, snow = 0, ice = 0 }, 80)
T.check(wetGrip < 1 and wetGrip > 0.5, 'wet grip below dry')
local aqua120 = WP.gripFor({ wetness = 0.8, puddle = 0.5, snow = 0, ice = 0 }, 95)
local aqua130 = WP.gripFor({ wetness = 0.8, puddle = 0.5, snow = 0, ice = 0 }, 130)
T.check(aqua130 < aqua120, 'aquaplaning is worse the faster (130 < 95)')
local snowGrip = WP.gripFor({ wetness = 0.2, snow = 1, ice = 0 }, 50)
T.check(snowGrip < wetGrip, 'snow grip much lower')
local iceGrip = WP.gripFor({ wetness = 0.5, snow = 0, ice = 1 }, 0)
T.check(iceGrip <= 0.4, 'bridge ice grip at or below 0.4 (' .. iceGrip .. ')')

-- surfaceState: the ordinary states
T.check(WP.surfaceState({ tempC = 20, rainMmH = 0, wetness = 0, speedKph = 0 }).surface == 'dry', 'dry')
T.check(WP.surfaceState({ tempC = 20, wetness = 0.3, speedKph = 50 }).surface == 'wet', 'wet')
local aqua = WP.surfaceState({ tempC = 20, wetness = 0.95, rainMmH = 0, speedKph = 130 })
T.check(aqua.surface == 'aquaplaning' and aqua.aquaplane == true, 'aquaplaning above 90 km/h on a soaked road')
T.check(WP.surfaceState({ tempC = 20, snowCmH = 5, wetness = 0, speedKph = 0 }).surface == 'snow', 'snow cover')

-- bridge ice at +2 C only on a bridge
local bridge = WP.surfaceState({ tempC = 2.0, rainMmH = 0, wetness = 0.4, speedKph = 40, bridge = true })
T.check(bridge.surface == 'bridge_ice' and bridge.blackIce == true and bridge.warning == 'Brückenglätte'
  and bridge.ice == 1, 'bridge deck ices at +2.0 C')
local ground = WP.surfaceState({ tempC = 2.0, rainMmH = 0, wetness = 0.4, speedKph = 40, bridge = false })
T.check(ground.surface ~= 'bridge_ice' and ground.blackIce == false, 'off the bridge it does not ice at +2.0 C')
local groundIce = WP.surfaceState({ tempC = -1.0, rainMmH = 0, wetness = 0.4, speedKph = 40, bridge = false })
T.check(groundIce.surface == 'ice' and groundIce.ice == 1, 'ground road ices at -1.0 C')

-- tunnel: always dry
local tun = WP.surfaceState({ tempC = -2, rainMmH = 5, wetness = 0.9, snowCmH = 5, speedKph = 120,
  bridge = true, inTunnel = true })
T.check(tun.surface == 'dry' and tun.grip == 1 and tun.blackIce == false and tun.aquaplane == false,
  'a tunnel is always dry')

-- hysteresis: the bridge ices before the ground
local b2 = WP.surfaceState({ tempC = 2.0, wetness = 0.3, bridge = true })
local g2 = WP.surfaceState({ tempC = 2.0, wetness = 0.3, bridge = false })
T.check(b2.blackIce == true and g2.ice == 0, 'bridge ices at 2.0 C, ground does not')
local g1 = WP.surfaceState({ tempC = -1.0, wetness = 0.3, bridge = false })
T.check(g1.ice == 1, 'ground ices at -1.0 C')

-- step smooths wetness
local st0 = WP.state()
local st1 = WP.step(st0, 1.0, { rainMmH = 10, tempC = 15, wetness = 0, speedKph = 0 })
T.check(st1.wetness > 0 and st1.wetness < 1, 'step approaches the wetness target')

-- update / apply: the engine ground models
local calls, getCalls = 0, 0
local sent = {}
be = {
  setGroundModel = function(_, name, model) calls = calls + 1; sent[#sent + 1] = { name = name, model = model } end,
  getGroundModel = function(_, name) getCalls = getCalls + 1; return { staticFrictionCoefficient = 0.96, slidingFrictionCoefficient = 0.67 } end,
}
WP.reset()
WP.setApplyEnabled(true)
T.check(WP.available() == true, 'available with be.setGroundModel')
T.check(#WP.GROUND_NAMES == 6, 'the bridge deck ground model is in the apply set')
local bridgeSeen = false
for _, n in ipairs(WP.GROUND_NAMES) do if n == 'ASPHALT_BRIDGE' then bridgeSeen = true end end
T.check(bridgeSeen, 'ASPHALT_BRIDGE is applied, or bridge black ice never reaches the deck')
local total = 0
for _ = 1, 20 do WP.update(0.5, { tempC = 15, rainMmH = 4, wetness = 0.2, speedKph = 60 }); total = total + 0.5 end
T.check(WP.stats.applies > 0, 'grip applied when available (' .. WP.stats.applies .. ')')
T.check(WP.stats.applies <= math.floor(total / WP.APPLY_S) + 1, 'throttled to at most one apply per APPLY_S')
T.check(getCalls == #WP.GROUND_NAMES, 'the engine models were snapshotted once')
local scaled = sent[#sent]
T.check(scaled and scaled.model.staticFrictionCoefficient <= 0.96 and scaled.model.slidingFrictionCoefficient <= 0.67,
  'the engine coefficients are scaled by grip, not replaced by an absolute value')
local before = calls
T.check(WP.restore() == true and calls - before >= #WP.GROUND_NAMES, 'restore re-applies the snapshots')

-- engine shape: be.getGroundModel returns { data = <ground_model userdata/table> }, not a bare table
local wrapped = {}
be = {
  setGroundModel = function(_, name, model) wrapped[#wrapped + 1] = { name = name, model = model } end,
  getGroundModel = function(_, name) return { data = { name = name, staticFrictionCoefficient = 0.96, slidingFrictionCoefficient = 0.67 } } end,
}
WP.reset()
WP.setApplyEnabled(true)
WP.update(2.0, { tempC = 15, rainMmH = 8, wetness = 0.4 })
local w = wrapped[#wrapped]
T.check(w and w.model.staticFrictionCoefficient and w.model.staticFrictionCoefficient <= 0.96,
  'the { data = model } engine shape is read and scaled')

-- a stale server seed (wetness0 constant between 10-minute reports) must not stop the road drying
WP.reset()
WP.setApplyEnabled(false)
local ds = WP.update(0.5, { tempC = 22, rainMmH = 0, wetness = 0.6, speedKph = 0 })
for _ = 1, 60 do ds = WP.update(0.5, { tempC = 22, rainMmH = 0, wetness = 0.6, speedKph = 0 }) end
T.check(ds.wetness < 0.5, 'a stale seed does not floor the wetness for ever')
WP.setApplyEnabled(true)

-- not available: no writes, counted as skipped
be = nil
WP.reset()
WP.setApplyEnabled(true)
T.check(WP.available() == false, 'not available without be')
WP.update(3.0, { tempC = 15, rainMmH = 4 })
T.check(WP.stats.skipped > 0 and WP.stats.applies == 0, 'skipped when the engine is absent')

-- disabled: nothing applied
be = { setGroundModel = function() end, getGroundModel = function() return {} end }
WP.reset()
WP.setApplyEnabled(false)
WP.update(3.0, { tempC = 15, rainMmH = 4 })
T.check(WP.stats.applies == 0 and WP.stats.skipped > 0, 'apply disabled skips')

-- state copy / reset
WP.setApplyEnabled(true)
WP.reset()
T.check(WP.state().wetness == 0 and WP.state().surface == 'dry', 'reset clears the state')

T.done('test_weather_physics')
