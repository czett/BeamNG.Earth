-- luajit mod/tests/test_bridge_audio.lua (bridgeAudio.lua: abutment & expansion joint ba-dum thumps, 4-emitter pool, truss hum)
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

MatrixF = function() return {} end
Sim = { upcast = function(o) return o end }
simObjectExists = function(o) return S.objects[o.id] ~= nil end
local origNew = S.newObject
createObject = function(cls)
  local o = origNew(cls)
  o.plays = 0
  function o:setTransform() end
  function o:stop() end
  function o:play() self.playing = true; self.plays = self.plays + 1 end
  function o:setVolumePitchCT(v, p) self.vol = v; self.pitch = p end
  return o
end

local BA = require('beamngEarth/bridgeAudio')

-- 1. Pure speed scaling
local v1, p1 = BA.thumpParams(5)
local v2, p2 = BA.thumpParams(30)
T.check(v2 > v1 and p2 > p1, 'thump volume and pitch scale up with speed')

-- 2. Vehicle stub
local pos = vec3(-5, 0, 0)
local vel = vec3(20, 0, 0)
local veh = {
  wheelbase = 3.0,
  getPosition = function() return pos end,
  getVelocity = function() return vel end,
}
getPlayerVehicle = function() return veh end

-- 3. Wrong anchor ignored; valid deck_spans parsed
T.check(not BA.onSpans({ anchorId = 2, spans = { { 0, 0, 100, 0 } } }, 1), 'wrong anchorId ignored')
T.check(BA.onSpans({
  anchorId = 1,
  spans = { { 0, 0, 100, 0 } },
  abut = { 3 },
  kind = { 1 },
  joints = { { 33.3, 66.7 } },
}, 1), 'valid deck_spans accepted')
T.check(BA.status().spans == 1, 'one span active')

-- 4. Below MIN_SPEED_MS (<= 4 m/s): crossing abutment does NOT fire thumps
pos = vec3(-2, 0, 0); vel = vec3(3.5, 0, 0)
BA.update(0.1, true)
pos = vec3(2, 0, 0)
BA.update(0.1, true)
T.check(BA.stats.hits == 0, 'v <= 4 m/s: no thump fired')

-- 5. Above MIN_SPEED_MS (20 m/s, wheelbase 3.0 m -> rear delay = 0.15 s):
--    start abutment -> joint 1 -> joint 2 -> end abutment
pos = vec3(-4, 0, 0); vel = vec3(20, 0, 0)
BA.update(0.05, true)
pos = vec3(1, 0, 0)
BA.update(0.05, true)
T.check(BA.stats.hits == 1 and BA.stats.frontThumps == 1 and BA.stats.rearThumps == 0,
  'crossing start abutment fires immediate front-axle thump')
T.check(BA.status().pendingRear == 1, 'rear-axle thump queued for wheelbase / v delay')

-- advance 0.10 s (total 0.10 < 0.15 s): rear thump not fired yet
pos = vec3(3, 0, 0)
BA.update(0.10, true)
T.check(BA.stats.rearThumps == 0, 'rear thump waits until wheelbase / v elapsed')

-- advance 0.06 s (total 0.16 >= 0.15 s): rear thump fires
pos = vec3(4.2, 0, 0)
BA.update(0.06, true)
T.check(BA.stats.rearThumps == 1, 'rear thump fires at wheelbase / v (ba-dum)')

-- steel-truss deck hum (kind == 1) ramps up while on bridge
T.check(BA.status().humVol > 0, 'steel-truss hum active on kind == 1 bridge')
local humEm = nil
for _, o in ipairs(S.liveOf('SFXEmitter')) do
  if o.fields.fileName == BA.TRUSS_HUM_FILE then humEm = o end
end
T.check(humEm ~= nil and humEm.playing and humEm.fields.isLooping == '1', 'steel-truss looping emitter active')

-- cross expansion joints 1 (33.3 m), 2 (66.7 m), and end abutment (100 m) -> 4 hits total (8 thumps)
local steps = { 32, 35, 65, 68, 99, 102 }
for _, x in ipairs(steps) do
  pos = vec3(x, 0, 0)
  BA.update(0.20, true)
end
BA.update(0.25, true)
T.check(BA.stats.hits == 4 and BA.stats.frontThumps == 4 and BA.stats.rearThumps == 4,
  'all 4 crossings (start abut + 2 joints + end abut) fired ba-dum pairs: '
  .. tostring(BA.stats.frontThumps) .. '/' .. tostring(BA.stats.rearThumps))
T.check(BA.stats.poolCreates <= BA.POOL_SIZE, '4-emitter pool reused (' .. tostring(BA.stats.poolCreates) .. ' created)')

-- exit bridge -> steel-truss hum fades out
pos = vec3(130, 0, 0)
for _ = 1, 5 do BA.update(0.2, true) end
T.check(BA.status().humVol == 0, 'steel-truss hum fades to 0 off bridge')

-- 6. Perpendicular underpass crossing does NOT trigger thumps
BA.reset()
BA.onSpans({ anchorId = 1, spans = { { 0, 0, 100, 0 } }, abut = { 3 }, kind = { 0 }, joints = { { 50 } } }, 1)
pos = vec3(50, -5, 0); vel = vec3(0, 20, 0)
BA.update(0.1, true)
pos = vec3(50, 5, 0)
BA.update(0.1, true)
T.check(BA.stats.hits == 0, 'perpendicular underpass crossing does not fire bridge joint thumps')

-- 7. Plain bridge (kind == 0) produces no truss hum
pos = vec3(10, 0, 0); vel = vec3(20, 0, 0)
BA.update(0.1, true)
pos = vec3(30, 0, 0)
BA.update(0.1, true)
T.check(BA.status().humVol == 0, 'kind == 0 bridge has no steel-truss hum')

BA.clear()
T.check(#S.liveOf('SFXEmitter') == 0, 'clear removes all pool and hum emitters')

T.done('test_bridge_audio')
