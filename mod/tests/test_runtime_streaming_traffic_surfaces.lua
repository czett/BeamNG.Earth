-- luajit mod/tests/test_runtime_streaming_traffic_surfaces.lua
-- Integration tests for the three play/all-features runtime fixes (47.67-47.72 N, 11.28-11.32 E):
-- 1. Forward-corridor & bridge priority in deckguard.lua + roads.lua (proactive 0..1200 m waitKeys, never parking ahead decks).
-- 2. AI traffic startup & continuous recycling on A 95 (1 km block with forward halo) and curved rural B 472 / Kochelstrasse
--    without waiting for the 400-tile distant land ring to reach 100%.
-- 3. Crisp road materials/meshes & asphalt terrain detail in roads.lua + terrain.lua (motorway & secondary).

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
dofile(dir .. '/stubs.lua')

local N = require('beamngEarth/navgraph')
local roads = require('beamngEarth/roads')
local terrain = require('beamngEarth/terrain')
local deckguard = require('beamngEarth/deckguard')
local loadprogress = require('beamngEarth/loadprogress')

local function v(x, y, z)
  return {
    x = x, y = y, z = z or 0,
    length = function(self) return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z) end,
  }
end

local function makeCar(id, x, y, vx, vy, dx, dy)
  local pos = v(x, y, 0)
  local vel = v(vx or 0, vy or 0, 0)
  local fdir = v(dx or 1, dy or 0, 0)
  return {
    getID = function() return id end,
    getActive = function() return true end,
    getPosition = function() return pos end,
    getVelocity = function() return vel end,
    getDirectionVector = function() return fdir end,
    queueLuaCommand = function() end,
  }
end

-- =========================================================================
-- 1. AI traffic spawns on loaded local roads while distant land is 88/457
--    and roads & buildings is 7/56 (Loading 33-44% active), AND retries
--    if the very first clipped graph had 0 road edges.
-- =========================================================================
do
  N.reset()
  N.enabled = true

  -- Simulate active loading progress: roads & buildings 7/56, trees 118/125, distant land 88/457
  loadprogress.reset()
  loadprogress.start(10, 'teleport')
  local line = loadprogress.line(11, {
    placed = true,
    progress = {
      ground = { 1, 1 },
      roads = { 7, 56 },
      trees = { 118, 125 },
      far = { 88, 457 },
    },
  })
  T.check(loadprogress.active() == true and type(line) == 'string' and line:find('roads & buildings 7/56', 1, true) ~= nil,
    'loadprogress reflects partial loading (roads 7/56, distant land 88/457)')

  local setupCalls = 0
  local trafficState = 'off'
  local opts = { trafficMode = 'enabled', trafficParked = 'disabled', trafficPolice = 'disabled', trafficAmount = 5 }
  N.takeChoice(opts)
  T.check(N.choice.traffic == true, 'takeChoice captured traffic=true')

  gameplay_traffic = {
    getState = function() return trafficState end,
    setupTraffic = function(amount, o)
      setupCalls = setupCalls + 1
      trafficState = 'on'
    end,
    setTrafficVars = function() end,
    getTrafficData = function() return {} end,
  }
  core_multiSpawn = {}
  gameplay_walk = {}
  map = {
    reset = function() end,
    getMap = function() return { nodes = {} } end,
  }
  path = { getPathLevelInfo = function() return '' end }
  be = {
    getPlayerVehicleID = function() return 1 end,
    queueAllObjectLua = function() end,
  }
  readFile = function() return '{}' end
  jsonEncode = function() return '{}' end
  writeFile = function() end
  table.clear = table.clear or function(t) for k in pairs(t) do t[k] = nil end end

  -- First navgraph has 0 edges (before local road tile loaded): must NOT lock started=true
  jsonDecode = function() return { nodes = {}, edges = {} } end
  N.onMessage({ anchorId = 1, path = 'empty.json', serial = 1 }, 1)
  local gov = { frame = 1, heavyFrame = 0, frameSpent = 0 }
  N.update(1, { -512, -512, 512, 512 }, gov)
  T.check(setupCalls == 0, 'empty initial navgraph does not prematurely start or lock traffic')

  -- Second navgraph arrives with loaded local A 95 / B 472 road segments while distant land is still 88/457
  jsonDecode = function()
    return {
      nodes = { n1 = { -300, 0, 0, 5 }, n2 = { 300, 0, 0, 5 } },
      edges = { { 'n1', 'n2', 1, 2, 0, 36.1, 1, 2 } },
    }
  end
  os.clock = function() return 100 end
  N.onMessage({ anchorId = 1, path = 'loaded.json', serial = 2 }, 1)
  gov.frame = 2
  N.update(1, { -512, -512, 512, 512 }, gov)
  T.check(setupCalls == 1 and trafficState == 'on',
    'AI traffic spawns immediately once local roads load, without waiting for distant land 457/457')
end

-- =========================================================================
-- 2. AI traffic recycles ahead on A 95 (1 km block right before swap, reach=260 m)
--    AND on curved rural B 472 / Kochelstrasse (90 km/h) instead of stranding behind.
-- =========================================================================
do
  -- 2a. Autobahn A 95 on 1 km block where block edge is only 260 m ahead (below 380 m)
  N.reset()
  N.enabled = true
  local hwyEdge = {
    inNode = 'h0', outNode = 'h1', oneWay = true, highway = true, unlimited = true,
    speedLimit = 36.1, lanes = '++', lanesOut = 2, lanesIn = 0, inRadius = 4.5, outRadius = 4.5,
  }
  local hwyNodes = {
    h0 = { pos = v(-500, 0, 0), radius = 4.5, links = { h1 = hwyEdge } },
    h1 = { pos = v(900, 0, 0), radius = 4.5, links = {} },
  }
  map = {
    getMap = function() return { nodes = hwyNodes } end,
    findClosestRoad = function() return 'h0', 'h1' end,
  }
  local hwyTports = {}
  local aiHwy = makeCar(501, -460, 0, 35, 0, 1, 0)
  getObjectByID = function(id) return id == 501 and aiHwy or nil end
  core_camera = { getPosition = function() return v(-10, 0, 2) end }
  gameplay_traffic = {
    getState = function() return 'on' end,
    getTrafficData = function()
      return { [501] = { isAi = true, model = 'etk800', config = '854t', respawnCount = 0 } }
    end,
    forceTeleport = function(id, pos, dir, dmin, dmax)
      hwyTports[#hwyTports + 1] = { id = id, pos = pos, dir = dir, dmin = dmin, dmax = dmax }
    end,
  }
  os.clock = function() return 200 end
  -- 1 km block [-764, -512, 260, 512]: player at (0,0) has only 260 m to block edge, moving 42 m/s (151 km/h)
  N.updateTrafficDirector(0.30, { x = 0, y = 0, z = 0, vx = 42, vy = 0 }, { -764, -512, 260, 512 })
  T.check(#hwyTports == 1 and hwyTports[1].dmin >= 320 and hwyTports[1].dmax <= 480,
    'A 95 traffic recycles ahead via forward halo even when 1 km block edge is 260 m away')

  -- 2b. Curved rural B 472 / Kochelstrasse at 90 km/h (25 m/s): road bends 48 m north at 250 m ahead
  N.reset()
  N.enabled = true
  local ruralEdge = {
    inNode = 'b0', outNode = 'b1', oneWay = false, highway = false, unlimited = false,
    speedLimit = 27.8, lanes = '-+', lanesOut = 1, lanesIn = 1, inRadius = 3.5, outRadius = 3.5,
  }
  local ruralNodes = {
    b0 = { pos = v(-200, 48, 0), radius = 3.5, links = { b1 = ruralEdge } },
    b1 = { pos = v(500, 48, 0), radius = 3.5, links = { b0 = ruralEdge } },
  }
  map = {
    getMap = function() return { nodes = ruralNodes } end,
    findClosestRoad = function(p)
      -- Simulate straight tangent (y=0) being > 35 m from the curved road at y=48
      return 'b0', 'b1'
    end,
  }
  local ruralTports = {}
  local aiRural = makeCar(502, -480, 48, 20, 0, 1, 0)
  getObjectByID = function(id) return id == 502 and aiRural or nil end
  core_camera = { getPosition = function() return v(-10, 0, 2) end }
  gameplay_traffic = {
    getState = function() return 'on' end,
    getTrafficData = function()
      return { [502] = { isAi = true, model = 'vivace', config = '160_diesel', respawnCount = 0 } }
    end,
    forceTeleport = function(id, pos, dir, dmin, dmax)
      ruralTports[#ruralTports + 1] = { id = id, pos = pos, dir = dir, dmin = dmin, dmax = dmax }
    end,
  }
  os.clock = function() return 300 end
  N.updateTrafficDirector(0.30, { x = 0, y = 0, z = 0, vx = 25, vy = 0 }, { -512, -512, 512, 512 })
  T.check(#ruralTports == 1 and ruralTports[1].dmin >= 160 and ruralTports[1].dmax <= 340,
    'curved rural B 472 / Kochelstrasse recycles traffic ahead instead of stranding behind')
end

-- =========================================================================
-- 3. Proactive forward bridge priority (deckguard.waitKeys 0..1200 m &
--    roads.deckAheadNear keeping ahead bridges out of parked).
-- =========================================================================
do
  local g = deckguard.new()
  deckguard.onSpans(g, {
    anchorId = 1,
    spans = { { 900, 0, 980, 0 } },
    abut = { 3 },
  }, 1)
  -- Car at (0, 0) moving east at 20 m/s: look reach L < 900 m (no braking yet!),
  -- yet proactive waitKeys must already report the missing bridge tile 900 m ahead!
  local grid = {
    xy = function(x, y) return math.floor(x / 256), math.floor(y / 256) end,
    at = function(ix, iy) return 'missing', string.format('g17_%d_%d', ix, iy) end,
  }
  local dg = deckguard.look(g, {
    clock = 1.0, x = 0, y = 0, z = 10, vx = 20, vy = 0, vehId = 1,
    grid = grid, groundAt = function() return 0 end,
  })
  local wk = deckguard.waitKeys(g)
  T.check(dg == nil, 'no braking triggered 900 m away at 20 m/s')
  T.check(wk ~= nil and wk[1] == 'g17_3_0',
    'deckguard.waitKeys proactively prioritizes missing bridge tile 900 m ahead before braking')

  -- roads.deckAheadNear keeps an ahead bridge 900 m away eligible for walkQ (never parked)
  getPlayerVehicle = function()
    return {
      getPosition = function() return v(0, 0, 0) end,
      getVelocity = function() return v(25, 0, 0) end,
    }
  end
  roads.behindStep({ dir = nil, slowMs = 0 }, 0, 0, 25, 0, 100, false)
  T.check(roads.deckAheadNear({ cx = 900, cy = 40 }) == true,
    'roads.deckAheadNear keeps ahead bridge within 1200 m eligible for walkQ')
end

-- =========================================================================
-- 4. Crisp road surfaces: roads.lua SURFACE_PROFILES / fieldsFor on
--    motorway (A 95) and secondary (Kochelstrasse) + terrain asphalt detail.
-- =========================================================================
do
  local pA95 = roads.surfaceProfileFor({ surf_profile = 'autobahn_asphalt' })
  local pKochel = roads.surfaceProfileFor({ cls = 'secondary' })
  local pMwayCls = roads.surfaceProfileFor({ highway = 'motorway' })
  T.check(pA95 ~= nil and pA95.material == 'road_asphalt_2lane' and pA95.groundType == 'ASPHALT',
    'autobahn_asphalt resolves crisp road_asphalt_2lane + ASPHALT')
  T.check(pKochel ~= nil and pKochel.material == 'road_asphalt_2lane' and pKochel.groundType == 'ASPHALT_OLD',
    'secondary road (Kochelstrasse) resolves crisp road_asphalt_2lane + ASPHALT_OLD')
  T.check(pMwayCls ~= nil and pMwayCls.material == 'road_asphalt_2lane' and pMwayCls.groundType == 'ASPHALT',
    'motorway class (A 95) resolves crisp road_asphalt_2lane + ASPHALT')

  -- fieldsFor guarantees non-nil valid material even when chunk.m is omitted
  local fA95 = roads.fieldsFor({ surf_profile = 'autobahn_asphalt', tl = 10, p = 20 })
  local mA95 = {}
  for _, kv in ipairs(fA95) do mA95[kv[1]] = kv[2] end
  T.check(mA95.material == 'road_asphalt_2lane' and mA95.groundType == 'ASPHALT',
    'fieldsFor assigns valid road_asphalt_2lane material + ASPHALT groundType on A 95')

  local fKochel = roads.fieldsFor({ cls = 'secondary', tl = 10, p = 20 })
  local mKochel = {}
  for _, kv in ipairs(fKochel) do mKochel[kv[1]] = kv[2] end
  T.check(mKochel.material == 'road_asphalt_2lane' and mKochel.groundType == 'ASPHALT_OLD',
    'fieldsFor assigns valid road_asphalt_2lane material + ASPHALT_OLD groundType on secondary road')

  -- Terrain asphalt detail must not fade out at 50 m or stay at weak 0.30 strength
  local asp = terrain.LOOKS.bngEarthGroundAsphalt
  T.check(asp ~= nil and asp.detailDistances == '0 0 150 250',
    'terrain bngEarthGroundAsphalt detail extends to 150-250 m')
  local nearStrength = tonumber(tostring(asp.baseColorDetailStrength):match('^([%d%.]+)')) or 0
  T.check(nearStrength >= 0.60,
    'terrain bngEarthGroundAsphalt near detail strength >= 0.60 (got ' .. tostring(nearStrength) .. ')')
end

T.done('test_runtime_streaming_traffic_surfaces')
