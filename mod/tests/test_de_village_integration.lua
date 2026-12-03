-- luajit mod/tests/test_de_village_integration.lua
-- Integration tests for roads.lua <-> ambience.lua church-bell lifecycle (onTile, onGeoTile, dropTile).
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local realCreate = createObject
createObject = function(class)
  local o = realCreate(class)
  o.nodes = {}
  function o:insertNodeNoRegen(p, w) self.nodes[#self.nodes + 1] = { p.x, p.y, p.z, w } end
  function o:regenerate() self.regenerated = (self.regenerated or 0) + 1 end
  function o:getId() return self.id end
  return o
end

local files = {}
readFile = function(p) return files[p] end
jsonDecode = function(s) return assert(load('return ' .. s))() end

local churchCalls = {}
local dropChurchCalls = {}
package.loaded['beamngEarth/ambience'] = {
  onSpaces = function() end,
  dropSpaces = function() end,
  placeSpaces = function() end,
  onChurches = function(key, list)
    churchCalls[#churchCalls + 1] = { key = key, list = list }
  end,
  dropChurches = function(key)
    dropChurchCalls[#dropChurchCalls + 1] = key
  end,
}

package.loaded['beamngEarth/windturbines'] = {
  onRows = function() end,
  placeRows = function() end,
  dropKey = function() end,
}

local roads = require('beamngEarth/roads')
local gov = { try = function() return true end, charge = function() end, chargeMotion = function() end }

files['/t/church.json'] = [[{
  chunks = {},
  deChurches = { { 100, 200, 420, 450 } }
}]]
files['/t/plain.json'] = [[{
  chunks = {}
}]]

-- 1. onTile with deChurches forwards to ambience.onChurches and dropTile calls dropChurches
T.check(roads.onTile({ anchorId = 1, key = '0_0', path = '/t/church.json', n = 0 }, 1) == true, 'onTile church accepted')
T.check(#churchCalls == 1, 'ambience.onChurches called once')
T.check(churchCalls[1].key == '1:0_0', 'onChurches key matches tile key')
T.check(#churchCalls[1].list == 1 and churchCalls[1].list[1][1] == 100 and churchCalls[1].list[1][4] == 450,
  'onChurches list forwarded intact')

-- 2. onTile without deChurches leaves ambience.onChurches untouched
T.check(roads.onTile({ anchorId = 1, key = '1_0', path = '/t/plain.json', n = 0 }, 1) == true, 'onTile plain accepted')
T.check(#churchCalls == 1, 'tile without deChurches does not call onChurches')

-- 3. Dropping the church tile calls dropChurches; dropping plain tile does not
roads.onDrop({ anchorId = 1, key = '0_0' })
roads.update(gov, 1)
T.check(#dropChurchCalls == 1 and dropChurchCalls[1] == '1:0_0', 'dropTile calls dropChurches for church tile')

roads.onDrop({ anchorId = 1, key = '1_0' })
roads.update(gov, 1)
T.check(#dropChurchCalls == 1, 'dropTile does not call dropChurches for plain tile')

-- 4. onGeoTile path forwards deChurches via geoRows and clear() drops it
local geodesy = require('beamngEarth/geodesy')
local geotile = require('beamngEarth/geotile')
local fakeAnchor = geodesy.newAnchor(48.1351, 11.5820)
local gx, gy = geotile.tileOf(48.1351, 11.5820, 17)
local gkey = geotile.key(gx, gy, 17)
T.check(roads.onGeoTile({
  anchorId = 1,
  key = gkey,
  h = 'h1',
  data = {
    chunks = {},
    deChurches = { { 50, 60, 12, 450 } },
  },
}, 1, fakeAnchor) == true, 'onGeoTile church accepted')
T.check(#churchCalls == 2, 'onGeoTile calls ambience.onChurches')
T.check(#churchCalls[2].list == 1 and churchCalls[2].list[1][4] == 450, 'onGeoTile preserves bell radius')

roads.clear()
T.check(#dropChurchCalls == 2, 'clear/dropTile calls dropChurches for geo church tile')

T.done()
