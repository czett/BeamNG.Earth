-- luajit mod/tests/test_phase_d3_ambience.lua
-- Unit tests for Phase D3 Environmental Audio in ambience.lua:
--   - level_crossing_bell.wav trigger on approaching active railway=level_crossing nodes
--   - subtle village/garden ambient soundscape (village_garden_loop.wav) at < 55 km/h inside towns
--   - acoustic underpass reverb/echo (underpass_reverb.wav + Level_Tunnel_Open SFXSpace) on maxheight railway underpasses
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

package.preload['kdtreepoint3d'] = function()
  return { new = function() return { n = 0, preLoad = function(self) self.n = self.n + 1 end, build = function() end } end }
end

local clock = 0
os.clockhp = function() return clock end
local lx, ly, lz = 0, 0, 0
SFXSystem = { getPositionXYZ = function() return lx, ly, lz end }
MatrixF = function()
  local m = { yaw = 0, pos = vec3(0, 0, 0) }
  function m:setFromEuler(v) self.yaw = v.z end
  function m:setPosition(p) self.pos = p end
  return m
end
Sim = { upcast = function(o) return o end }
Engine = { generateUUID = function() return 'u' end }
function simObjectExists(o) return o and S.objects[o.id] ~= nil end

local soundDir = dir .. '/../beamng_earth/levels/beamng_earth/art/sound/'
local function fileExistsReal(name)
  local f = io.open(soundDir .. name, 'rb')
  if f then f:close() return true end
  return false
end

T.check(fileExistsReal('level_crossing_bell.wav'), 'level_crossing_bell.wav asset exists')
T.check(fileExistsReal('village_garden_loop.wav'), 'village_garden_loop.wav asset exists')
T.check(fileExistsReal('underpass_reverb.wav'), 'underpass_reverb.wav asset exists')

FS = {
  fileExists = function(_, p)
    return p == '/levels/beamng_earth/art/sound/level_crossing_bell.wav'
        or p == '/levels/beamng_earth/art/sound/village_garden_loop.wav'
        or p == '/levels/beamng_earth/art/sound/underpass_reverb.wav'
  end,
}

local navProf = nil
local ngStub = {
  speedProfileAt = function() return navProf end,
}
local vehSpeed = 0
local vehStub = {
  getVelocity = function() return vec3(vehSpeed, 0, 0) end,
}
getPlayerVehicle = function() return vehStub end

local bsMuted = false
local settingsStub = {
  get = function(k)
    if k == 'ambientSound' then return not bsMuted end
    return nil
  end,
}
extensions = {
  beamngEarth_navgraph = ngStub,
  beamngEarth_settings = settingsStub,
}

local function patch(o)
  function o:setTransform(m) self.xf = m; if m and m.pos then self.pos = m.pos end end
  function o:getId() return self.id end
  function o:play() self.playing = true end
  function o:setVolumePitchCT(v, p) self.vol = v; self.pitch = p end
  return o
end
local newObject = S.newObject
S.newObject = function(class) return patch(newObject(class)) end
createObject = function(class) return S.newObject(class) end

local amb = require('beamngEarth/ambience')

local function emittersWithFile(fname)
  local out = {}
  for _, o in ipairs(S.liveOf('SFXEmitter')) do
    if o.fields.fileName == fname then out[#out + 1] = o end
  end
  return out
end

-- 1. Level-crossing warning bell tests
T.check(amb.crossingBellVolume(0, 85) > 0.65, 'max crossing bell volume at crossing center')
T.check(amb.crossingBellVolume(100, 85) == 0, 'zero crossing bell volume outside trigger radius')
T.check(amb.shouldTriggerCrossingBell(60, 50, 85, 10, -math.huge) == true, 'approaching crossing triggers bell')
T.check(amb.shouldTriggerCrossingBell(50, 60, 85, 10, -math.huge) == false, 'receding from crossing does not trigger')
T.check(amb.shouldTriggerCrossingBell(50, 45, 85, 12, 10) == false, 'cooldown suppresses rapid re-trigger')

amb.clear()
lx, ly, lz = 0, 0, 0
vehSpeed = 12
amb.onCrossings('1:0_0', { { 60, 0, 0, 85, true }, { 200, 0, 0, 85, true }, { 30, 0, 0, 85, false } })
clock = 10
amb.update(1)
T.check(amb.crossingBellCount == 1, 'triggers crossing bell once for active crossing within 85 m')
local bells = emittersWithFile(amb.CROSSING_BELL_FILE)
T.check(#bells == 1 and bells[1].playing and bells[1].fields.is3D == '1', '3D SFXEmitter plays level_crossing_bell.wav')

-- Approaching closer within cooldown does not double-trigger
lx = 40
clock = 12
amb.update(1)
T.check(amb.crossingBellCount == 1, 'cooldown prevents re-trigger within 5 s')

-- Past cooldown and still approaching triggers again
lx = 50
clock = 16
amb.update(1)
T.check(amb.crossingBellCount == 2, 're-triggers after cooldown while approaching')

-- 2. Village/garden ambient soundscape at < 55 km/h inside towns
amb.clear()
navProf = { urban = true, distance = 5, roadClass = 'residential' }
T.check(amb.villageAmbienceVolume(10, true) > 0.1, 'audible in town below 55 km/h')
T.check(amb.villageAmbienceVolume(56 / 3.6, true) == 0, 'silent at or above 55 km/h')
T.check(amb.villageAmbienceVolume(5, false) == 0, 'silent outside towns')

lx, ly, lz = 0, 0, 0
vehSpeed = 8.0 -- ~28.8 km/h
clock = 20
amb.update(1)
clock = 20.4
amb.update(1)
clock = 20.8
amb.update(1)
T.check(amb.villageVol > 0.15, 'village/garden ambient fades in below 55 km/h in town')
local vg = emittersWithFile(amb.VILLAGE_FILE)
T.check(#vg == 1 and vg[1].playing and vg[1].fields.isLooping == '1', 'looping village_garden_loop.wav emitter active')

-- Speed >= 55 km/h fades out
vehSpeed = 16.0 -- 57.6 km/h
clock = 21.3
amb.update(1)
clock = 21.8
amb.update(1)
clock = 22.3
amb.update(1)
T.check(amb.villageVol == 0, 'village/garden ambient fades out above 55 km/h')

-- 3. Acoustic underpass reverb/echo on maxheight railway underpasses
amb.clear()
lx, ly, lz = -30, 0, 0
vehSpeed = 14.0
amb.onUnderpasses('1:0_0', { { 0, 0, 0, 20, 10, 5, 0, 3.8 } })
local spList = S.liveOf('SFXSpace')
local hasOpenTunnelSpace = false
for _, sp in ipairs(spList) do
  if sp.fields.soundAmbience == 'Level_Tunnel_Open' then hasOpenTunnelSpace = true end
end
T.check(hasOpenTunnelSpace, 'maxheight railway underpass creates Level_Tunnel_Open SFXSpace')

clock = 30
amb.update(1)
T.check(amb.underpassReverbCount == 0, 'no underpass reverb before entering underpass')

lx = 0
clock = 31
amb.update(1)
T.check(amb.underpassReverbCount == 1, 'triggers underpass reverb on entering maxheight railway underpass')
local revs = emittersWithFile(amb.UNDERPASS_REVERB_FILE)
T.check(#revs == 1 and revs[1].playing, 'underpass_reverb.wav SFXEmitter plays')

-- Origin rebase transforms underpasses
amb.transform({ apply = function(_, x, y, z) return x + 500, y, z end })
T.check(amb.inMaxHeightUnderpass(500, 0, 0) == true, 'underpass box moves on origin rebase')
T.check(amb.inMaxHeightUnderpass(0, 0, 0) == false, 'old underpass position cleared after rebase')

amb.clear()
T.check(amb.status().crossingBells == 0 and amb.status().underpassReverbs == 0, 'clear resets Phase D3 counters')

T.done('test_phase_d3_ambience')
