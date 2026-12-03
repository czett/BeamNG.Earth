-- luajit mod/tests/test_phase_e2_bridges_tunnels.lua
-- Verifies Phase E2 bridge descriptors, 420m microGrid culling compatibility,
-- and warm-amber overhead tunnel light fixtures in nightlights.lua & roads.lua.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
dofile(dir .. '/stubs.lua')

local clock = 100.0
os.clockhp = function() return clock end

local nightlights = require('beamngEarth/nightlights')
local roads = require('beamngEarth/roads')

nightlights.reset()
roads.reset()

-- 1. Warm-amber tunnel light profile and 24/7 daytime activation
T.check(type(nightlights.TUNNEL_LIGHT) == 'table', 'TUNNEL_LIGHT profile exists')
T.check(nightlights.TUNNEL_LIGHT.color == '1 0.68 0.24 1', 'TUNNEL_LIGHT uses warm-amber color')

core_environment = {
  getLightState = function() return { isNight = false } end,
  getTimeOfDay = function() return { time = 0.0, elevation = 45.0 } end, -- bright noon
}
core_camera = {
  getPosition = function() return { x = 10, y = 0, z = 4 } end,
  getForward = function() return { x = 1, y = 0, z = 0 } end,
}

nightlights.onTunnelLights('0:0_0', {
  { 20, 0, 4.8, 0, 28.0, 6.5, '1 0.68 0.24 1' },
  { 38, 0, 4.8, 0, 28.0, 6.5, '1 0.68 0.24 1' },
})
local st = nightlights.status()
T.check(st.tunnelLights == 2, 'registered 2 tunnel lights')

-- Daytime update should still activate tunnel lights even when street lamps are off
nightlights.update()
local stDay = nightlights.status()
T.check(stDay.lit == 2, 'tunnel lights stay lit during daytime')
T.check(stDay.errors == 0, 'zero nightlights errors during daytime tunnel lighting')

-- Nearest filter respects includeStreet=false, includeTunnel=true
nightlights.onRows('0:0_0', { { 0, 5, 0, 5.0, 0 } }, { 'lamplens' })
local onlyTunnel = nightlights.nearest(10, 0, 100, 10, 1, 0, 100, false, true)
T.check(#onlyTunnel == 2, 'onlyTunnel excludes street lamps during day')
local both = nightlights.nearest(10, 0, 100, 10, 1, 0, 100, true, true)
T.check(#both == 3, 'nighttime includes both street lamps and tunnel lights')

-- Drop cleans up tunnel lights
nightlights.dropTunnelLights('0:0_0')
T.check(nightlights.status().tunnelLights == 0, 'dropTunnelLights removes tile tunnel lights')

-- 2. roads.lua microGrid 420m culling & bridge/tunnel tile ingestion
T.check(roads.MAX_MICRO_PROP_M == 420, 'MAX_MICRO_PROP_M is 420 m')
local tilePath = '/temp/beamngEarth/test_e2_0_0.json'
local json = dofile(dir .. '/minijson.lua')
local prevReadFile, prevJsonDecode = rawget(_G, 'readFile'), rawget(_G, 'jsonDecode')
_G.readFile = function(p)
  if p == tilePath then
    return json.encode({
      v = 1,
      chunks = {},
      deTunnelLights = { { 25, 0, 4.8, 0, 28.0, 6.5, '1 0.68 0.24 1' } },
      deBridges = { { length_m = 80.0, railing_style = 'steel', piers = { { x = 40, y = 0 } } } },
    })
  end
  return prevReadFile and prevReadFile(p) or nil
end
_G.jsonDecode = json.decode
roads.onTile({
  anchorId = 1,
  key = '0_0',
  path = tilePath,
  n = 0,
}, 1)
T.check(roads.bridgeDescriptorCount() == 1, 'onTile ingested deBridges descriptor')
T.check(nightlights.status().tunnelLights == 1, 'onTile ingested deTunnelLights into nightlights')

roads.registerMicroTile('1:0_0', 128, 128, 128)
T.check(roads.isMicroTileVisible('1:0_0') == true, 'micro tile active on registration')
local ev, act = roads.evictMicroTiles(2000, 2000)
T.check(ev == 1 and act == 0, 'micro tile evicted beyond 420 m + halfTile')
T.check(roads.isMicroTileVisible('1:0_0') == false, 'evicted micro tile is not visible')
local ev2, act2 = roads.evictMicroTiles(128, 128)
T.check(ev2 == 0 and act2 == 1, 'micro tile re-activated within 420 m')
T.check(roads.isMicroTileVisible('1:0_0') == true, 're-activated micro tile is visible')

roads.onDrop({ anchorId = 1, key = '0_0' })
T.check(roads.bridgeDescriptorCount() == 0, 'onDrop clears deBridges')
T.check(nightlights.status().tunnelLights == 0, 'onDrop clears deTunnelLights')

_G.readFile = prevReadFile
_G.jsonDecode = prevJsonDecode
roads.reset()
T.check(roads.bridgeDescriptorCount() == 0, 'bridge descriptors cleared on reset')
T.done('test_phase_e2_bridges_tunnels')
