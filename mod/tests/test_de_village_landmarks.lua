-- luajit mod/tests/test_de_village_landmarks.lua
-- Unit tests for German village soundscape in ambience.lua:
--   - bell scheduler pure functions (hour change only, 07:00/12:00/18:00, 30 s cooldown, distance attenuation)
--   - data.deChurches 3D SFXEmitter lifecycle, origin rebase, mute/settings honouring
--   - cobble_roll_loop.wav speed-scaled 2D emitter fade-in/out on cobblestone/paving_stones surface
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

local todTime = 0.0  -- 0.0 = 12:00 noon in BeamNG
core_environment = {
  getTimeOfDay = function() return { time = todTime } end,
}
FS = {
  fileExists = function(_, p)
    return p == '/levels/beamng_earth/art/sound/church_bell.wav'
        or p == '/levels/beamng_earth/art/sound/cobble_roll_loop.wav'
  end,
}

local navProf = nil
local ngStub = {
  speedProfileAt = function() return navProf end,
}
local vehSpeed = 0
local vehGroundModel = nil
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

-- 1. Pure bell scheduler tests
T.check(math.abs(amb.clockHour({ time = 0.0 }) - 12.0) < 1e-6, 'tod 0.0 is 12:00 noon')
T.check(math.abs(amb.clockHour({ time = -5 / 24 }) - 7.0) < 1e-6, 'tod -5/24 is 07:00')
T.check(math.abs(amb.clockHour({ time = 6 / 24 }) - 18.0) < 1e-6, 'tod +6/24 is 18:00')

T.check(amb.shouldRingBell(nil, 7.0, 100, -math.huge) == false, 'initial observation does not strike')
T.check(amb.shouldRingBell(6.95, 6.99, 100, -math.huge) == false, 'no strike within same hour')
local ok7, kind7 = amb.shouldRingBell(6.99, 7.01, 100, -math.huge)
T.check(ok7 == true and kind7 == 'angelus', 'strike on 07:00 hour change')
local ok12, kind12 = amb.shouldRingBell(11.99, 12.01, 140, 100)
T.check(ok12 == true and kind12 == 'angelus', 'strike on 12:00 hour change after cooldown')
local ok18, kind18 = amb.shouldRingBell(17.99, 18.01, 200, 140)
T.check(ok18 == true and kind18 == 'angelus', 'strike on 18:00 hour change')
local ok14, kind14 = amb.shouldRingBell(13.99, 14.01, 250, 200)
T.check(ok14 == true and kind14 == 'hour', 'strike on regular hour change')
T.check(amb.shouldRingBell(14.99, 15.01, 260, 250) == false, 'suppressed within 30 s cooldown')

-- Distance attenuation
T.check(math.abs(amb.bellVolume(0, 450) - amb.BELL_MAX_VOL) < 1e-9, 'max volume at church center')
T.check(amb.bellVolume(225, 450) > 0 and amb.bellVolume(225, 450) < amb.BELL_MAX_VOL, 'attenuated inside radius')
T.check(amb.bellVolume(500, 450) == 0, 'zero outside radius')

-- 2. Backward compatibility when deChurches absent and no cobble surface
amb.clear()
clock = 10
todTime = (6.99 - 12) / 24
amb.update(1)
todTime = (7.01 - 12) / 24
clock = 11
amb.update(1)
T.check(amb.bellCount == 0 and #S.liveOf('SFXEmitter') == 0, 'no churches & no cobble: zero emitters')

-- 3. Church bell 3D SFXEmitter inside radius on hour change
amb.onTile(1, '0_0', { biome = { 0, 0 }, audio = {}, deChurches = { { 100, 50, 12, 450 } } })
lx, ly = 150, 50
todTime = (6.98 - 12) / 24
clock = 20
amb.update(1) -- prime prevBellHour at 06:xx
T.check(amb.bellCount == 0, 'prime frame does not ring')
todTime = (7.01 - 12) / 24
clock = 21
amb.update(1)
local bells = emittersWithFile(amb.BELL_FILE)
T.check(amb.bellCount == 1 and #bells == 1 and bells[1].playing, '3D bell emitter plays on 07:00 hour change')
T.check(bells[1].fields.is3D == '1' and bells[1].pos.x == 100 and bells[1].pos.y == 50, 'bell emitter positioned at church')

-- Cooldown prevents another ring within 30 s
todTime = (8.01 - 12) / 24
clock = 25
amb.update(1)
T.check(amb.bellCount == 1, '30 s cooldown prevents rapid hour-skip spam')

-- Expiry cleans up bell emitter
clock = 30
amb.update(1)
T.check(#emittersWithFile(amb.BELL_FILE) == 0, 'expired bell emitter cleaned up')

-- Origin rebase moves church position; mute suppresses strike
amb.transform({ apply = function(_, x, y, z) return x + 1000, y, z end })
lx, ly = 1150, 50
bsMuted = true
todTime = (12.01 - 12) / 24
clock = 80
amb.update(1)
T.check(amb.bellCount == 1, 'muted setting suppresses church bell')
bsMuted = false
todTime = (18.01 - 12) / 24
clock = 120
amb.update(1)
bells = emittersWithFile(amb.BELL_FILE)
T.check(amb.bellCount == 2 and #bells == 1 and bells[1].pos.x == 1100, 'rebased church rings at moved coordinates')

-- 4. Cobblestone surface roll loop (navgraph fallback + game groundModel hook)
amb.clear()
lx, ly = 0, 0
vehSpeed = 10.0
navProf = { distance = 1.0, rough = true, highway = false, roadClass = 'residential' }
clock = 200
amb.update(1)
clock = 200.2
amb.update(1)
local cobbles = emittersWithFile(amb.COBBLE_FILE)
T.check(#cobbles == 1 and cobbles[1].playing and cobbles[1].fields.isLooping == '1' and cobbles[1].fields.is3D == '0',
  'cobblestone surface starts looping 2D cobble_roll emitter')
T.check(amb.cobbleVol > 0 and cobbles[1].pitch > 0.75, 'cobble volume and pitch scale with speed')

-- Asphalt / non-rough road fades cobble out and deletes emitter
navProf = { distance = 1.0, rough = false, highway = false, roadClass = 'residential' }
for i = 1, 6 do
  clock = 200.2 + i * 0.2
  amb.update(1)
end
T.check(amb.cobbleVol == 0 and #emittersWithFile(amb.COBBLE_FILE) == 0, 'leaving cobblestone fades out and deletes emitter')

-- GroundModel hook takes precedence when vehicle exposes it
vehStub.getGroundModelName = function() return 'COBBLESTONE' end
clock = 205.0; amb.update(1)
clock = 205.2; amb.update(1)
T.check(amb.cobbleVol > 0 and #emittersWithFile(amb.COBBLE_FILE) == 1, 'vehicle groundModel COBBLESTONE triggers loop')

-- Mute fades cobble out cleanly
bsMuted = true
for i = 1, 6 do
  clock = 205.2 + i * 0.2
  amb.update(1)
end
T.check(amb.cobbleVol == 0 and #emittersWithFile(amb.COBBLE_FILE) == 0, 'mute stops cobble emitter')
bsMuted = false
vehStub.getGroundModelName = nil

amb.clear()
T.check(#S.liveOf('SFXEmitter') == 0, 'clear removes all emitters')
T.done('test_de_village_landmarks')
