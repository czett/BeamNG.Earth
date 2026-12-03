-- Offline unit tests for PBR 1.5 town-sign material generation (Mission A).
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')
local townsigns = require('beamngEarth/townsigns')

local exists = { ['/temp/beamngEarth/de/townin_de_barbing.dds'] = true }
FS = { fileExists = function(_, p) return exists[p] == true end }
local trees = { CATALOG = {}, GROUP_MAX_M = {} }

local defs = {
  townin_de_barbing = {
    shape = '/temp/beamngEarth/de/townin_de_barbing.dae',
    texture = '/temp/beamngEarth/de/townin_de_barbing.dds',
    material = 'bne_townin_de_barbing',
  },
  townout_de_missing = {
    shape = '/temp/beamngEarth/de/townout_de_missing.dae',
    texture = '/temp/beamngEarth/de/missing.dds',
    material = 'bne_townout_de_missing',
  },
}

T.check(townsigns.register(trees, defs) == 2, 'registers both town sign faces')

local m = scenetree.findObject('bne_townin_de_barbing')
T.check(m ~= nil, 'Material object created')
T.check(m.fields.version == '1.5', 'Material uses PBR version 1.5')
T.check(m.fields.baseColorMap == '/temp/beamngEarth/de/townin_de_barbing.dds', 'baseColorMap points to DDS texture')
T.check(m.fields.roughnessFactor == '0.48', 'roughnessFactor is 0.48')
T.check(m.fields.emissiveFactor == '0 0 0', 'emissiveFactor is 0 0 0 (zero daytime blowout)')

local nits = tonumber(m.fields.emissiveIntensityNits)
T.check(nits == nil or nits <= 0, 'no positive emissiveIntensityNits by day')

local met = tonumber(m.fields.metallicFactor)
T.check(met ~= nil and met >= 0.30 and met <= 0.40, 'metallicFactor ~0.35')

local retro = tonumber(m.fields.retroreflectivity)
T.check(retro ~= nil and retro >= 0.15 and retro <= 0.25, 'retroreflectivity in 0.15..0.25')

T.check(m.fields.useAnisotropic == '1', 'anisotropic filtering enabled')
T.check((S.calls.flush_Material or 0) >= 1 and (S.calls.reload_Material or 0) >= 1, 'flush() and reload() called')

-- Fallback path when texture is missing
local w = scenetree.findObject('bne_townout_de_missing')
T.check(w ~= nil, 'fallback Material created')
T.check(w.fields.version == '1.5', 'fallback Material still PBR 1.5')
T.check(w.fields.baseColorMap == nil, 'fallback Material has no baseColorMap')
T.check(w.fields.baseColorFactor == townsigns.FALLBACK_COLOR, 'fallback Material uses FALLBACK_COLOR')
T.check(w.fields.emissiveFactor == '0 0 0', 'fallback Material has zero emissiveFactor')

-- Re-registering with a new session texture flushes & reloads again
exists['/temp/beamngEarth/de2/townin_de_barbing.dds'] = true
local flushBefore = S.calls.flush_Material or 0
local reloadBefore = S.calls.reload_Material or 0
townsigns.register(trees, {
  townin_de_barbing = {
    shape = '/temp/beamngEarth/de2/townin_de_barbing.dae',
    texture = '/temp/beamngEarth/de2/townin_de_barbing.dds',
    material = 'bne_townin_de_barbing',
  },
})
T.check(m.fields.baseColorMap == '/temp/beamngEarth/de2/townin_de_barbing.dds', 'updated baseColorMap')
T.check((S.calls.flush_Material or 0) > flushBefore and (S.calls.reload_Material or 0) > reloadBefore,
  'flush() and reload() called on texture update')

T.done('test_de_village_signs')
