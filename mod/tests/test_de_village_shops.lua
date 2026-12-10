-- luajit mod/tests/test_de_village_shops.lua
-- Verifies PBR 1.5 material creation (version='1.5', baseColorMap, metallicFactor,
-- roughnessFactor, emissiveMap/Factor/Nits, flush/reload) and day/night behavior
-- for German shop fascias and fuel pylons in deEnhancer.lua.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local clock = 20.0
os.clockhp = function() return clock end

local nightlights = require('beamngEarth/nightlights')
local deEnhancer = require('beamngEarth/deEnhancer')

deEnhancer.clearAll()
nightlights.reset()
S.calls = {}

FS = {
  fileExists = function(_, p)
    return p == '/temp/beamngEarth/s1/de_sh_edeka1.dds'
      or p == '/temp/beamngEarth/s1/de_sh_edeka1_e.dds'
      or p == '/temp/beamngEarth/s1/de_hn_nums1.dds'
      or p == '/temp/beamngEarth/s1/de_fp_aral1.dds'
      or p == '/temp/beamngEarth/s1/de_fp_aral1_e.dds'
  end,
}

local defs = {
  bne_de_sh_edeka1 = {
    texture = '/temp/beamngEarth/s1/de_sh_edeka1.dds',
    emissive = true,
    emissiveMap = '/temp/beamngEarth/s1/de_sh_edeka1_e.dds',
    nits = 35,
    glowColor = '1 0.94 0.84',
  },
  bne_de_hn_nums1 = {
    texture = '/temp/beamngEarth/s1/de_hn_nums1.dds',
    emissive = false,
  },
  bne_de_fp_aral1 = {
    texture = '/temp/beamngEarth/s1/de_fp_aral1.dds',
    emissive = true,
    emissiveMap = '/temp/beamngEarth/s1/de_fp_aral1_e.dds',
    nits = 48,
    glowColor = '1 0.88 0.66',
  },
}

T.check(deEnhancer.retain('0:100_200', defs) == 3, 'retained 3 PBR 1.5 materials')
T.check((S.calls.flush_Material or 0) >= 3, 'flush() called on created Material objects')
T.check((S.calls.reload_Material or 0) >= 3, 'reload() called on created Material objects')

local mSh = scenetree.findObject('bne_de_sh_edeka1')
T.check(mSh ~= nil, 'shop material exists')
T.check(mSh:getField('mapTo', 0) == 'bne_de_sh_edeka1', 'mapTo matches material name')
T.check(mSh:getField('version', 0) == '1.5', 'shop material uses PBR version 1.5')
T.check(mSh:getField('baseColorMap', 0) == '/temp/beamngEarth/s1/de_sh_edeka1.dds', 'shop material sets baseColorMap')
T.check(mSh:getField('baseColorFactor', 0) == '1 1 1 1', 'shop material sets baseColorFactor')
T.check(mSh:getField('metallicFactor', 0) == '0', 'shop material sets metallicFactor=0')
T.check(mSh:getField('roughnessFactor', 0) == '0.6', 'shop material sets roughnessFactor=0.6')
T.check(mSh:getField('emissiveMap', 0) == '/temp/beamngEarth/s1/de_sh_edeka1_e.dds', 'shop material sets emissiveMap')
T.check(mSh:getField('emissiveFactor', 0) == '0 0 0', 'shop emissiveFactor off (0 0 0) on creation')
T.check(mSh:getField('emissiveIntensityNits', 0) == '-1', 'shop emissiveIntensityNits=-1 by day')

local mHn = scenetree.findObject('bne_de_hn_nums1')
T.check(mHn ~= nil and mHn:getField('version', 0) == '1.5', 'house number material uses PBR 1.5')
T.check(mHn:getField('baseColorMap', 0) == '/temp/beamngEarth/s1/de_hn_nums1.dds', 'house number sets baseColorMap')
T.check(mHn:getField('emissiveMap', 0) == nil, 'house number material has no emissiveMap')

local mFp = scenetree.findObject('bne_de_fp_aral1')
T.check(mFp ~= nil and mFp:getField('version', 0) == '1.5', 'fuel pylon material uses PBR 1.5')
T.check(mFp:getField('emissiveMap', 0) == '/temp/beamngEarth/s1/de_fp_aral1_e.dds', 'fuel pylon sets emissiveMap')

-- Day vs night switching via nightlights.update()
T.check(nightlights.DYNAMIC.bne_de_sh_edeka1 ~= nil, 'shop registered in nightlights.DYNAMIC')
T.check(nightlights.DYNAMIC.bne_de_fp_aral1 ~= nil, 'fuel pylon registered in nightlights.DYNAMIC')

local isNight = false
core_environment = {
  getLightState = function() return { isNight = isNight } end,
  getTimeOfDay = function() return { time = 0.0 } end, -- noon
}
nightlights.update()
T.check(mSh:getField('emissiveFactor', 0) == '0 0 0', 'by day shop emissiveFactor remains 0 0 0')
T.check(mSh:getField('emissiveIntensityNits', 0) == '-1', 'by day shop emissiveIntensityNits remains -1')

isNight = true
clock = clock + nightlights.CHECK_S + 0.2
nightlights.update()
T.check(mSh:getField('emissiveFactor', 0) == '1 0.94 0.84', 'at night shop glow turns on')
T.check(tonumber(mSh:getField('emissiveIntensityNits', 0)) <= 48, 'shop nits stay <= 48')
T.check(mFp:getField('emissiveFactor', 0) == '1 0.88 0.66', 'at night fuel pylon glow turns on')
T.check(mFp:getField('emissiveIntensityNits', 0) == '48', 'fuel pylon nits == 48')

-- Refcounting & sweep
T.check(deEnhancer.retain('0:101_200', { bne_de_sh_edeka1 = defs.bne_de_sh_edeka1 }) == 0, 'shared material reuses existing instance')
T.check(deEnhancer.release('0:100_200') == 2, 'releasing first tile queues 2 unique materials')
T.check(deEnhancer.sweep() == 2, 'sweep deletes unreferenced materials')
T.check(scenetree.findObject('bne_de_sh_edeka1') ~= nil, 'shared shop material kept while second tile retains it')
T.check(deEnhancer.release('0:101_200') == 1, 'releasing last tile queues shared shop material')
T.check(deEnhancer.sweep() == 1, 'sweep deletes last material')
T.check(nightlights.DYNAMIC.bne_de_sh_edeka1 == nil, 'nightlights unregistered on sweep')

deEnhancer.clearAll()
T.done('test_de_village_shops')
