-- luajit mod/tests/test_phase_e1_surfaces.lua
-- Verifies Phase E1: surface profiles / groundType grip mapping in roads.lua,
-- and 420 m microGrid culling for curb_drains & destreets in deEnhancer.lua / roads.lua.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
dofile(dir .. '/stubs.lua')

local origCreateObject = createObject
local hiddenState = {}
local nextObjId = 9000

createObject = function(cls)
  local o = origCreateObject(cls)
  nextObjId = nextObjId + 1
  local oid = nextObjId
  o.id = oid
  function o:getId() return oid end
  function o:setHidden(v) hiddenState[oid] = v and true or false end
  return o
end

local settings = require('beamngEarth/settings')
local deEnhancer = require('beamngEarth/deEnhancer')
local roads = require('beamngEarth/roads')

-- 1. Surface profile differentiation & groundType
local pAuto = roads.surfaceProfileFor({ m = 'road_asphalt_2lane', surf_profile = 'autobahn_asphalt', gt = 'ASPHALT' })
local pWeath = roads.surfaceProfileFor({ m = 'road_asphalt_2lane', surf_profile = 'weathered_asphalt', gt = 'ASPHALT_OLD' })
local pCobble = roads.surfaceProfileFor({ m = 'italy_cobblestone' })
local pGravel = roads.surfaceProfileFor({ m = 'bne_dirt_gravel' })
local pDirt = roads.surfaceProfileFor({ m = 'bne_dirt_variation_01' })

T.check(pAuto ~= nil and pAuto.groundType == 'ASPHALT', 'autobahn_asphalt maps to ASPHALT')
T.check(pWeath ~= nil and pWeath.groundType == 'ASPHALT_OLD', 'weathered_asphalt maps to ASPHALT_OLD')
T.check(pCobble ~= nil and pCobble.groundType == 'COBBLESTONE', 'italy_cobblestone maps to COBBLESTONE')
T.check(pGravel ~= nil and pGravel.groundType == 'GRAVEL', 'bne_dirt_gravel maps to GRAVEL')
T.check(pDirt ~= nil and pDirt.groundType == 'DIRT', 'bne_dirt_variation_01 maps to DIRT')
T.check(pAuto.friction > pWeath.friction and pWeath.friction > pGravel.friction and pGravel.friction > pDirt.friction,
  'friction decreases from autobahn -> weathered -> gravel -> dirt')
T.check(pAuto.roughness < pWeath.roughness and pWeath.roughness < pGravel.roughness and pGravel.roughness < pDirt.roughness,
  'roughness increases from autobahn -> weathered -> gravel -> dirt')

-- 2. fieldsFor preserves 8 standard fields when no gt/surf_profile, and adds groundType when present
local fPlain = roads.fieldsFor({ m = 'road_asphalt_2lane', tl = 11, p = 20 })
T.check(#fPlain == 8, 'plain chunk keeps 8 standard fields')

local fGravel = roads.fieldsFor({ m = 'bne_dirt_gravel', tl = 8, p = 21, surf_profile = 'gravel', gt = 'GRAVEL' })
local fMap = {}
for _, kv in ipairs(fGravel) do fMap[kv[1]] = kv[2] end
T.check(fMap.groundType == 'GRAVEL', 'fieldsFor emits groundType=GRAVEL when surf_profile/gt present')

-- 3. deEnhancer curb_drains culling & no-shadow config
T.check(deEnhancer.NO_SHADOW_WHATS.curb_drains == true, 'curb_drains disables shadow casting')
T.check(deEnhancer.CULL_DIST.medium.curb_drains <= roads.MAX_MICRO_PROP_M, 'curb_drains cull dist <= 420 m')

-- 4. 420 m microGrid culling for curb_drains & micro-tiles
roads.clear()
deEnhancer.clearAll()
if settings.set then settings.set('expDeStreetImmersion', true) end

local tileKey = '0:0_0'
roads.registerMicroTile(tileKey, 128, 128, 128)
T.check(roads.isMicroTileVisible(tileKey) == true, 'tile visible within 420 m')
T.check(roads.activeMicroTileCount() == 1, '1 active micro tile')

local evicted = roads.evictMicroTiles(1000, 128)
T.check(evicted == 1, 'tile evicted beyond 420 m')
T.check(roads.isMicroTileVisible(tileKey) == false, 'tile hidden beyond 420 m')
T.check(roads.activeMicroTileCount() == 0, '0 active micro tiles beyond 420 m')

roads.clear()
T.done('test_phase_e1_surfaces')
