-- luajit mod/tests/test_building_flicker.lua
-- Stage B1 regression tests against whole-building 1-ms flicker:
--   1. roofmat.lua: repeated retain() with nil detailNormalMap never re-flushes live pooled roof slots;
--      ensureReady(..., math.huge) prepares all roof materials before bld TSStatic spawns.
--   2. interiorMat.lua: no-op apply()/restore() never redundantly flushes/reloads unchanged materials.
--   3. deEnhancer.lua: ensureBuildingMaterialsReady() finishes before bld spawn, skips duplicate flushes
--      on interiorMat materials when patched, keeps PBR active while building tiles live past micro
--      eviction, and never redundantly flushes in syncNightGlow / makeMaterial.
--   4. roads.lua: evictMicroTiles() applies hysteresis past 548 m so boundary jitter cannot thrash.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local existing = {}
FS = { fileExists = function(_, p) return existing[p] == true end }

local function makeMat(name, fields)
  local m = createObject('Material')
  for k, v in pairs(fields or {}) do m:setField(k, 0, v) end
  m.canSave = false
  m:registerObject(name)
  m.flushCount = 0
  m.reloadCount = 0
  local origFlush, origReload = m.flush, m.reload
  m.flush = function(self)
    self.flushCount = self.flushCount + 1
    if origFlush then return origFlush(self) end
  end
  m.reload = function(self)
    self.reloadCount = self.reloadCount + 1
    if origReload then return origReload(self) end
  end
  return m
end

-- 1. roofmat: repeated retain() with nil detailNormalMap does not flush live material
package.loaded['beamngEarth/roofmat'] = nil
local roofmat = require('beamngEarth/roofmat')
roofmat.clearAll()
roofmat.setSession('s1')
existing = {
  ['/t/roof_0.dds'] = true,
  [roofmat.DEFAULT_DETAIL_NORMAL] = true,
}
roofmat.retain('1:0_0', {
  bngEarthRoof_00s1_000 = { texture = '/t/roof_0.dds', slot = 0, slotSerial = 1 },
})
roofmat.ensureReady('1:0_0', nil, math.huge)
local mRoof = scenetree.findObject('bngEarthRoof_00s1_000')
T.check(mRoof ~= nil, 'roof material realized')
local rfFlushes, rfReloads = 0, 0
mRoof.flush = function() rfFlushes = rfFlushes + 1 end
mRoof.reload = function() rfReloads = rfReloads + 1 end
roofmat.retain('1:0_0', {
  bngEarthRoof_00s1_000 = { texture = '/t/roof_0.dds', slot = 0, slotSerial = 1 },
}, nil, true)
roofmat.step(1.0)
T.check(rfFlushes == 0 and rfReloads == 0,
  'roofmat re-retain with nil detailNormalMap must not flush/reload live slot (got ' .. rfFlushes .. ')')

-- Also ensureReady(..., math.huge) realizes >1 materials in one pass without budget cutoff
existing['/t/roof_1.dds'] = true
existing['/t/roof_2.dds'] = true
roofmat.retain('1:1_0', {
  bngEarthRoof_00s1_001 = { texture = '/t/roof_1.dds', slot = 1, slotSerial = 2 },
  bngEarthRoof_00s1_002 = { texture = '/t/roof_2.dds', slot = 2, slotSerial = 3 },
})
local made = roofmat.ensureReady('1:1_0', nil, math.huge)
T.check(made == 2 and scenetree.findObject('bngEarthRoof_00s1_001') ~= nil and scenetree.findObject('bngEarthRoof_00s1_002') ~= nil,
  'ensureReady with math.huge realizes all roof slots before bld TSStatic spawns')
roofmat.clearAll()

-- 2. interiorMat: second apply / unchanged restore avoids redundant flush/reload
package.loaded['beamngEarth/interiorpatch_flag'] = true
package.loaded['beamngEarth/interiorMat'] = nil
local interiorMat = require('beamngEarth/interiorMat')
local imMats = {}
for _, name in ipairs(interiorMat.MATERIALS) do imMats[name] = makeMat(name, {}) end
interiorMat.apply()
for _, name in ipairs(interiorMat.MATERIALS) do
  T.check(imMats[name].flushCount == 1 and imMats[name].reloadCount == 1, name .. ' flushed once on initial interiorMat.apply')
end
T.check(interiorMat.apply() == true, 'repeat interiorMat.apply returns true')
for _, name in ipairs(interiorMat.MATERIALS) do
  T.check(imMats[name].flushCount == 1, name .. ' not re-flushed on repeat interiorMat.apply')
end
interiorMat.restore()

-- 3. deEnhancer + roads: single flush with patched interiorMat & PBR retained past micro eviction
for id in pairs(S.objects) do S.objects[id] = nil end
package.loaded['beamngEarth/deEnhancer'] = nil
package.loaded['beamngEarth/roads'] = nil
local settings = require('beamngEarth/settings')
local deEnhancer = require('beamngEarth/deEnhancer')
local roads = require('beamngEarth/roads')
local governor = require('beamngEarth/governor')

settings.set('expDeStreetImmersion', true)
local bldMats = {
  bne_bld_facade = makeMat('bne_bld_facade', {}),
  bne_bld_shop = makeMat('bne_bld_shop', {}),
  bne_bld_office = makeMat('bne_bld_office', {}),
  bne_bld_lobby = makeMat('bne_bld_lobby', {}),
  bne_bld_roof_flat = makeMat('bne_bld_roof_flat', {}),
  bne_bld_panel = makeMat('bne_bld_panel', {}),
  bne_bld_metalwall = makeMat('bne_bld_metalwall', {}),
}

deEnhancer.retainBuildingTile('1:0_0')
deEnhancer.ensureBuildingMaterialsReady()
T.check(deEnhancer.status().pbrActive == true, 'ensureBuildingMaterialsReady completes all PBR mats synchronously')
for _, name in ipairs({ 'bne_bld_shop', 'bne_bld_office', 'bne_bld_lobby' }) do
  T.check(bldMats[name].flushCount == 1 and bldMats[name].reloadCount == 1,
    name .. ' flushed once when PBR + interiorMat are both active (got ' .. bldMats[name].flushCount .. ')')
end
deEnhancer.ensureBuildingMaterialsReady()
for name, m in pairs(bldMats) do
  local before = m.flushCount
  deEnhancer.syncBuildingMaterials()
  T.check(m.flushCount == before, name .. ' not re-flushed on syncBuildingMaterials')
end

-- syncNightGlow repeated day checks do not flush bne_bld_facade
local facFlushesBefore = bldMats.bne_bld_facade.flushCount
deEnhancer.syncNightGlow(25.0, false)
local facFlushesAfter1 = bldMats.bne_bld_facade.flushCount
deEnhancer.syncNightGlow(25.0, false)
T.check(bldMats.bne_bld_facade.flushCount == facFlushesAfter1,
  'repeated daytime syncNightGlow does not re-flush bne_bld_facade (' .. facFlushesBefore .. ' -> ' .. facFlushesAfter1 .. ')')

-- Keeping a building tile retained prevents micro-tile release from tearing down global PBR/interior mats
existing['/t/de_st_a.dds'] = true
deEnhancer.retain('1:0_0', { bne_de_st_a = { texture = '/t/de_st_a.dds', emissive = false } })
local flushesMid = bldMats.bne_bld_facade.flushCount
deEnhancer.release('1:0_0')
deEnhancer.sweep()
T.check(deEnhancer.status().pbrActive == true and bldMats.bne_bld_facade.flushCount == flushesMid,
  'micro release does not restore/flush global building PBR while building tile remains live')
deEnhancer.releaseBuildingTile('1:0_0')
deEnhancer.sweep()
T.check(deEnhancer.status().pbrActive == false, 'global building PBR restores once building tile is dropped')

-- 4. roads.lua micro-tile eviction hysteresis (548 m activate vs > 572 m evict)
deEnhancer.clearAll()
roads.clear()
local json = dofile(dir .. '/minijson.lua')
local prevRF, prevJD = rawget(_G, 'readFile'), rawget(_G, 'jsonDecode')
local f4 = { ['/t/flicker_hyst.json'] = json.encode({ v = 1, chunks = {}, destreets = { shape = '/t/st.cdae', pos = { 0, 0, 0 } } }) }
_G.readFile = function(p) return f4[p] or (prevRF and prevRF(p) or nil) end
_G.jsonDecode = json.decode
roads.onTile({ anchorId = 1, key = '0_0', path = '/t/flicker_hyst.json', n = 0 }, 1) -- cx=128, cy=128; maxR=548; evictR=572
roads.registerMicroTile('1:0_0', 128, 128, 128)
local evAt555 = roads.evictMicroTiles(128 + 555, 128)
T.check(evAt555 == 0, 'evictMicroTiles does not evict at 555 m (inside 572 m hysteresis band)')
local evAt580 = roads.evictMicroTiles(128 + 580, 128)
T.check(evAt580 == 1, 'evictMicroTiles evicts beyond 572 m')
_G.readFile, _G.jsonDecode = prevRF, prevJD

roads.clear()
deEnhancer.clearAll()
settings.set('expDeStreetImmersion', false)
package.loaded['beamngEarth/interiorpatch_flag'] = nil
T.done('test_building_flicker')
