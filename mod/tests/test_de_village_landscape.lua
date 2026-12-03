-- luajit mod/tests/test_de_village_landscape.lua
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
    function fdata:removeItem(it) items[it] = nil; mine[it] = nil end
    function o:getData() return fdata end
    local del = o.delete
    function o:delete() for it in pairs(mine) do items[it] = nil end; if del then del(self) end end
  end
  return o
end
worldEditorCppApi = { createObject = function(class) return createObject(class) end }
Sim = { getDataBlockSet = function() return { addObject = function() end } end }
local loadedMaterials = {}
loadJsonMaterialsFile = function(path) loadedMaterials[path] = true end
MatrixF = function()
  return {
    setFromEuler = function(self, e) self.e = vec3(e) end,
    setPosition = function(self, p) self.p = vec3(p) end,
    setColumn = function() end,
  }
end
local files = {}
readFile = function(p) return files[p] end
jsonDecode = function(s) return assert(load('return ' .. s))() end

local trees = require('beamngEarth/trees')
trees.PROP_LEAD_S, trees.NEAR_URGENT_MS, trees.POOL_SPARE_DRIVE, trees.NEW_SHAPES_PER_FRAME = 0, 0, 0, 1
trees.EVERY_N = 1
trees.FRAME_MS, trees.POOL_SPARE = math.huge, 0

-- 1. Registered DE village groups & existing DE:201 crossing groups
local expected = {
  de_hop_pole = { path = '/levels/beamng_earth/art/shapes/beamngEarth/de_village/bne_de_hop_pole', h = 8.0, noCollide = false },
  de_hop_string = { path = '/levels/beamng_earth/art/shapes/beamngEarth/de_village/bne_de_hop_string', h = 8.0, noCollide = true },
  de_stream_bank = { path = '/levels/beamng_earth/art/shapes/beamngEarth/de_village/bne_de_stream_bank', h = 0.9, noCollide = true },
  de_stream_bridge = { path = '/levels/beamng_earth/art/shapes/beamngEarth/de_village/bne_de_stream_bridge', h = 1.1, noCollide = false },
}
for group, spec in pairs(expected) do
  T.check(trees.CATALOG[group] ~= nil, group .. ' registered in CATALOG')
  T.check(trees.GROUP_MAX_M[group] ~= nil and trees.GROUP_MAX_M[group] > 0, group .. ' has GROUP_MAX_M')
  T.check(trees.ONE_SPELLING[group] == true, group .. ' has ONE_SPELLING')
  T.check(trees.isBarrier(group) == true, group .. ' bypasses TILE_CAP via isBarrier')
  T.check((trees.NO_COLLIDE[group] == true) == spec.noCollide, group .. ' NO_COLLIDE matches spec')
  local shape, sc = trees.pick(group, spec.h, 0)
  T.check(shape == spec.path and sc == 1, group .. ' pick resolves shape at 1:1 scale')
end

-- Existing DE:201 assets remain untouched
T.check(trees.CATALOG.rrcross_eu ~= nil and trees.ONE_SPELLING.rrcross_eu == true, 'rrcross_eu remains registered')
T.check(trees.CATALOG.rrflash_eu ~= nil and trees.ONE_SPELLING.rrflash_eu == true, 'rrflash_eu remains registered')

-- 2. Tile with DE village props spawns Forest items & loads de_village materials
files['/t/de_village.json'] = [[{
  groups = { 'de_hop_pole', 'de_hop_string', 'de_stream_bank', 'de_stream_bridge', 'rrcross_eu' },
  items = {
    { 0, 50, 50, 10, 90, 1, 8.0, 0 },
    { 1, 51.05, 50, 10, 90, 1, 8.0, 0 },
    { 2, 70, 60, 10, 0, 1, 0.9, 0 },
    { 3, 80, 60, 10, 0, 1, 1.1, 0 },
    { 4, 90, 70, 10, 180, 1, 3.263, 0 }
  }
}]]
trees.onTile({ anchorId = 1, key = '1_1', path = '/t/de_village.json', n = 5 }, 1)
trees.update(1, { x = 60, y = 60 })

local n = 0
for _ in pairs(items) do n = n + 1 end
T.check(n == 5, 'all 5 DE village & crossing items spawned near player')
T.check(loadedMaterials['/levels/beamng_earth/art/shapes/beamngEarth/de_village/main.materials.json'] == true,
  'de_village/main.materials.json loaded on setup')

T.done('test_de_village_landscape')
