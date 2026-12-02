-- luajit mod/tests/test_rumble.lua (rumble.lua: only actual carriageway edges/undivided centerlines are candidates)
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')
local R = require('beamngEarth/rumble')

local twoWayMiddle = R.hitZones(0.4, 3.4, false)
T.check(twoWayMiddle.centre and not twoWayMiddle.edge, 'undivided centerline: near center stripe')
local twoWayLane = R.hitZones(1.7, 3.4, false)
T.check(not twoWayLane.centre and not twoWayLane.edge, 'normal lane position: no sound zone')
local twoWayEdge = R.hitZones(2.7, 3.4, false)
T.check(not twoWayEdge.centre and twoWayEdge.edge, 'outer edge line: candidate')
local dividedMiddle = R.hitZones(0.4, 6.0, true)
T.check(not dividedMiddle.centre and not dividedMiddle.edge, 'divided carriageway: no median/centerline sound')
local innerLaneDivider = R.hitZones(3.0, 6.0, true)
T.check(not innerLaneDivider.centre and not innerLaneDivider.edge, 'same-direction lane divider: ignored')
local freewayOuterEdge = R.hitZones(5.4, 6.0, true)
T.check(freewayOuterEdge.edge, 'outer freeway line: candidate')

-- continuous speed-scaled pitch & volume via setVolumePitchCT
do
  local vLo, pLo = R.audioParams(5)
  local vHi, pHi = R.audioParams(40)
  T.check(vHi > vLo and pHi > pLo, 'higher speed raises both rumble volume and pitch')

  local clock = 0
  os.clockhp = function() return clock end
  MatrixF = function() return {} end
  Sim = { upcast = function(o) return o end }
  Engine = { generateUUID = function() return 'r' end }
  simObjectExists = function(o) return S.objects[o.id] ~= nil end
  local origNew = S.newObject
  createObject = function(cls)
    local o = origNew(cls)
    o.ctCalls = {}
    function o:setTransform() end
    function o:play() self.playing = true end
    function o:setVolumePitchCT(v, p) self.vol = v; self.pitch = p; self.ctCalls[#self.ctCalls + 1] = { v, p } end
    return o
  end
  local vehSpeed = 12
  local veh = {
    getPosition = function() return vec3(0, 0, 0) end,
    getVelocity = function() return vec3(vehSpeed, 0, 0) end,
  }
  getPlayerVehicle = function() return veh end
  package.loaded['beamngEarth/navgraph'] = {
    rumbleLineAt = function() return { lateral = 5.4, halfWidth = 6.0, oneWay = true } end,
  }
  R.reset()
  clock = 1.0
  R.update(0.1, {}, true)
  local ems = S.liveOf('SFXEmitter')
  T.check(#ems == 1 and ems[1].playing and ems[1].vol and ems[1].pitch, 'rumble emitter created with speed-scaled setVolumePitchCT')
  local firstPitch = ems[1].pitch
  vehSpeed = 42
  clock = 1.15
  R.update(0.05, {}, true)
  T.check(ems[1].pitch > firstPitch and #ems[1].ctCalls >= 2, 'subsequent tick updates pitch continuously with speed')
  R.reset()
  package.loaded['beamngEarth/navgraph'] = nil
end

T.done('test_rumble')
