-- luajit mod/tests/test_phase_c3_culling.lua
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local items = {}
local realCreate = createObject
createObject = function(class)
  local o = realCreate(class)
  if class == 'Forest' then
    local mine = {}
    local fdata = {}
    function fdata:createNewItem(d, m, sc)
      local it = { d = d, m = { p = m.p, e = m.e }, sc = sc }
      items[it] = true
      mine[it] = true
      return it
    end
    function fdata:removeItem(it)
      items[it] = nil
      mine[it] = nil
    end
    function o:getData() return fdata end
    local del = o.delete
    function o:delete()
      for it in pairs(mine) do items[it] = nil end
      if del then del(self) end
    end
  elseif class == 'TSStatic' then
    o.hidden = false
    function o:setHidden(v) self.hidden = v and true or false end
  end
  o.nodes = {}
  function o:insertNodeNoRegen(p, w) self.nodes[#self.nodes + 1] = { p.x, p.y, p.z, w } end
  function o:regenerate() end
  function o:getId() return self.id end
  return o
end
worldEditorCppApi = { createObject = function(class) return createObject(class) end }
Sim = { getDataBlockSet = function() return { addObject = function() end } end }
loadJsonMaterialsFile = function() end
MatrixF = function()
  return {
    setFromEuler = function(self, e) self.e = vec3(e) end,
    setPosition = function(self, p) self.p = vec3(p) end,
    setColumn = function() end,
  }
end

local function countItems()
  local n = 0
  for _ in pairs(items) do n = n + 1 end
  return n
end

local trees = require('beamngEarth/trees')
local roads = require('beamngEarth/roads')

trees.EVERY_N = 1
trees.SHAPE_ITEMS_PER_FRAME = 10000
trees.PER_FRAME = 10000
trees.NEW_SHAPES_PER_FRAME = 100
trees.FORESTS_PER_FRAME = 10

-- 1. Constants check
T.check(trees.MAX_MICRO_PROP_M == 420, 'trees.MAX_MICRO_PROP_M == 420')
T.check(trees.MAX_SKYLINE_M == 2500, 'trees.MAX_SKYLINE_M == 2500')
T.check(roads.MAX_MICRO_PROP_M == 420, 'roads.MAX_MICRO_PROP_M == 420')
T.check(roads.MAX_SKYLINE_M == 2500, 'roads.MAX_SKYLINE_M == 2500')

-- 2. Micro-props hard-capped at <= 420m, skyline landmarks retained to >= 2500m
for _, g in ipairs({ 'fence', 'chainlink', 'de_hedge', 'fr_hedge', 'kantstolpe', 'eu_marker_de', 'catmast', 'catmast_eu', 'bench', 'bollard', 'crosswalk', 'stop', 'signal', 'fr_signpost' }) do
  T.check(trees.isMicroPropGroup(g), g .. ' classified as micro-prop')
  T.check(trees.effectiveMaxM(g) <= 420, g .. ' effectiveMaxM <= 420m')
end
for _, g in ipairs({ 'pylon', 'celltower', 'de_church', 'church_steeple', 'onion_dome', 'wind_turbine', 'telecom_mast' }) do
  T.check(trees.isSkylineGroup(g), g .. ' classified as skyline landmark')
  T.check(trees.effectiveMaxM(g) >= 2500, g .. ' effectiveMaxM >= 2500m')
end

-- 3. Two-tier culling & spatial-hash eviction in trees.lua
trees.clear()
-- Town micro-prop tile at (0..256, 0..256), center (128, 128)
trees.onRows(1, 'p0_0', {
  { 0, 128, 128, 0, 0, 1, 1.2, 0.0 },
  { 1, 130, 128, 0, 0, 1, 6.0, 0.0 },
  { 2, 132, 128, 0, 0, 1, 1.0, 0.0 },
}, { 'fence', 'catmast_eu', 'bench' })

-- Skyline landmark tile at (0..256, 0..256), center (128, 128)
trees.onRows(1, 's0_0', {
  { 0, 128, 128, 0, 0, 1, 28.0, 0.0 },
  { 1, 140, 128, 0, 0, 1, 25.0, 0.0 },
}, { 'pylon', 'celltower' })

-- Inside town (distance = 0 m): both micro-props (3) and skyline landmarks (2) are rendered
trees.update(1, { x = 128, y = 128, z = 0 })
T.check(countItems() == 5, 'inside town: all 5 items (3 micro + 2 skyline) rendered')
T.check(trees.activeTileCount() == 2, 'inside town: both tiles active')

-- Leave town to 1000 m away (boxDist = 1000 - 256 = 744 m > 420 m, <= 2500 m):
-- Micro-prop tile is immediately evicted from active iteration; skyline landmarks remain!
trees.update(1, { x = 1000, y = 128, z = 0 })
T.check(countItems() == 2, 'at 1000m: micro-props culled, 2 skyline landmarks retained')
T.check(trees.activeTileCount() == 1, 'at 1000m: micro-prop tile evicted from active tileList')
T.check(trees.microGridStats().evicted == 1, 'at 1000m: spatial hash records 1 evicted micro tile')

-- Beyond 2500 m (x = 3000, boxDist = 2744 m > 2500 m): skyline landmarks also culled
trees.update(1, { x = 3000, y = 128, z = 0 })
T.check(countItems() == 0, 'beyond 2500m: skyline landmarks culled too')

-- Return to town (x = 128): spatial hash re-activates micro-prop tile
trees.update(1, { x = 128, y = 128, z = 0 })
T.check(countItems() == 5, 'return to town: micro-props and skyline landmarks restored')
T.check(trees.activeTileCount() == 2, 'return to town: both tiles active again')

-- 4. Spatial-hash eviction in roads.lua
roads.clear()
roads.registerMicroTile('1:0_0', 128, 128, 128)
T.check(roads.activeMicroTileCount() == 1, 'roads: micro tile registered active')
T.check(roads.isMicroTileVisible('1:0_0'), 'roads: micro tile visible')

-- Move 1000 m away (> 420 + 128 = 548 m): evicted from activeMicroTiles
local evicted, _ = roads.evictMicroTiles(1000, 128)
T.check(evicted == 1, 'roads: 1 micro tile evicted beyond 420m')
T.check(roads.activeMicroTileCount() == 0, 'roads: activeMicroTileCount == 0 after leaving town')
T.check(not roads.isMicroTileVisible('1:0_0'), 'roads: micro tile no longer active')

T.done('test_phase_c3_culling')
