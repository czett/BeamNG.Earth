-- luajit mod/tests/test_roofmat.lua
-- Phase 2C unit tests for roofmat.lua and roads.lua pooled roof material wiring.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local stepMs = 0.0
HighPerfTimer = function()
  local first = true
  return {
    stopAndReset = function()
      if first then first = false; return 0 end
      return stepMs
    end,
  }
end

local existing = {}
FS = { fileExists = function(_, p) return existing[p] == true end }

local roofmat = require('beamngEarth/roofmat')
local roads = require('beamngEarth/roads')
local governor = require('beamngEarth/governor')

roofmat.clearAll()
roofmat.takeSlotsGone('s1')
roofmat.setSession('s1')

existing = {
  ['/temp/beamngEarth/s1/de_rf_1_0_0.dds'] = true,
  ['/temp/beamngEarth/s1/de_rf_1_1_0.dds'] = true,
  [roofmat.DEFAULT_DETAIL_NORMAL] = true,
}

-- 1. Constants & naming
T.check(roofmat.MAX_SLOTS == 64, 'MAX_SLOTS == 64')
T.check(roofmat.SLOT_BUDGET_MS <= 1.0, 'SLOT_BUDGET_MS <= 1.0 ms')
T.check(roofmat.isPooled('bngEarthRoof_00s1_000') == true, 'isPooled detects bngEarthRoof_*')
T.check(roofmat.isPooled('bne_bld_roof_flat') == false, 'isPooled false for static PBR roof')

-- 2. Retain & ensureReady creates v1.5 Material with baseColorMap on UV0 and detailNormalMap on UV1
roofmat.retain('1:0_0', {
  bngEarthRoof_00s1_000 = {
    texture = '/temp/beamngEarth/s1/de_rf_1_0_0.dds',
    slot = 0,
    slotSerial = 11,
  },
})
local clock = 10.0
local gov = governor.new({ clock = function() return clock * 1000 end })
gov:beginFrame(true, 16)
gov.tokens = 10
gov.b = 10
local made = roofmat.ensureReady('1:0_0', gov)
T.check(made == 1, 'ensureReady creates 1 material')

local m = scenetree.findObject('bngEarthRoof_00s1_000')
T.check(m ~= nil, 'Material exists in scenetree')
T.check(m:getField('version', 0) == '1.5', 'Material is v1.5')
T.check(m:getField('baseColorMap', 0) == '/temp/beamngEarth/s1/de_rf_1_0_0.dds', 'baseColorMap bound')
T.check(m:getField('normalDetailMapUseUV', 0) == '1', 'detailNormalMap uses UV1')
T.check(m:getField('detailNormalMap', 0) == roofmat.DEFAULT_DETAIL_NORMAL, 'detailNormalMap bound')

-- 3. Held snapshot & release -> recycled (NOT deleted), slotsGone emitted
local held = roofmat.slotsHeld('s1')
T.check(#held == 1 and held[1][1] == 0 and held[1][2] == 11, 'slotsHeld reports active slot')

roofmat.release('1:0_0')
roofmat.sweep(1.0, nil, gov)
T.check(scenetree.findObject('bngEarthRoof_00s1_000') ~= nil, 'pooled material is recycled, not deleted')
local gone = roofmat.takeSlotsGone('s1')
T.check(#gone == 1 and gone[1][1] == 0 and gone[1][2] == 11, 'takeSlotsGone emits {slot, serial}')

-- 4. Pool cap <= 64 enforced
roofmat.clearAll()
roofmat.setSession('s2')
local bulk = {}
for i = 0, 70 do
  local name = string.format('bngEarthRoof_00s2_%03d', i)
  bulk[name] = { texture = '/temp/beamngEarth/s1/de_rf_1_0_0.dds', slot = i, slotSerial = 100 + i }
end
roofmat.retain('1:9_9', bulk)
while roofmat.step(1.0) > 0 do end
T.check(roofmat.count <= 64, 'pool count capped at <= 64 (got ' .. tostring(roofmat.count) .. ')')

-- 5. roads.lua integration
T.check(roads._roofMat == roofmat, 'roads._roofMat wired')
roads.setSession('s2')
T.check(type(roads.roofSlotsHeld('s2')) == 'table', 'roads.roofSlotsHeld works')

roofmat.clearAll()
print('test_roofmat.lua: ALL PASSED')
