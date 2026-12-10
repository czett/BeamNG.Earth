-- luajit mod/tests/test_interior_mat.lua
-- Verifies the interior atlas / glass-mask material binding, the per-material sentinel, and the 100% graceful
-- fallback when the engine patch (interiorpatch_flag) is absent.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local FLAG = 'beamngEarth/interiorpatch_flag'
local MOD = 'beamngEarth/interiorMat'

local function resetObjects()
  for id in pairs(S.objects) do S.objects[id] = nil end
end

local function stock(name, fields)
  local m = createObject('Material')
  for k, v in pairs(fields or {}) do m:setField(k, 0, v) end
  m.canSave = false
  m:registerObject(name)
  return m
end

local WANT = {
  bne_bld_facade = '-10 0.9 0 0',
  bne_bld_shop = '-20 1.8 0 0',
  bne_bld_office = '-30 1.2 0 0',
  bne_bld_lobby = '-30 1.2 0 0',
}
local WANTMASK = {
  bne_bld_facade = '/levels/beamng_earth/art/shapes/beamngEarth/bne_facade_glass_mask.dds',
  bne_bld_shop = '/levels/beamng_earth/art/shapes/beamngEarth/bne_shop_glass_mask.dds',
  bne_bld_office = '/levels/beamng_earth/art/shapes/beamngEarth/bne_office_glass_mask.dds',
  bne_bld_lobby = '/levels/beamng_earth/art/shapes/beamngEarth/bne_lobby_glass_mask.dds',
}

-- 1. Flag absent (there is no interiorpatch_flag.lua on disk, so require fails): patchActive false and apply()
--    returns false without setting even one field.
package.loaded[FLAG] = nil
local im = require(MOD)
T.check(im.patchActive() == false, 'patchActive false when the engine patch flag module is absent')
local first = {}
for _, name in ipairs(im.MATERIALS) do first[name] = stock(name, {}) end
T.check(im.apply() == false, 'apply returns false when unpatched')
for name, m in pairs(first) do
  T.check(m:getField('detailMap', 0) == nil, name .. ' untouched when unpatched')
  T.check(next(m.fields) == nil, name .. ' has no fields when unpatched')
end
T.check(im.status().active == false and im.status().patched == false, 'status inactive and unpatched')
resetObjects()

-- 2. Flag present. Inject a fake loaded module: package.loaded short-circuits require, so patchActive sees true.
--    Drop the memoised interiorMat instance so its cached flag check is made again with the flag in place.
package.loaded[FLAG] = true
package.loaded[MOD] = nil
im = require(MOD)
T.check(im.patchActive() == true, 'patchActive true with the injected flag module')
T.check(im.ATLAS == '/levels/beamng_earth/art/shapes/beamngEarth/bne_interior_atlas.dds', 'atlas path')
for name, path in pairs(WANTMASK) do
  T.check(im.MASK[name] == path, name .. ' bound to its own sheet mask ' .. path)
end
T.check(#im.MATERIALS == 4, 'exactly four global building materials')

local mats = {}
for _, name in ipairs(im.MATERIALS) do mats[name] = stock(name, {}) end
local decoy = stock('bne_bld_other', {})
T.check(im.apply() == true, 'apply returns true when patched')
for name, m in pairs(mats) do
  T.check(m:getField('detailMap', 0) == im.ATLAS, name .. ' gets the atlas as detailMap')
  T.check(m:getField('detailMapUseUV', 0) == '1', name .. ' detail atlas on UV1 (shader passes the tile UV in xy and zw)')
  T.check(m:getField('opacityMap', 0) == WANTMASK[name], name .. ' gets its own sheet glass mask as opacityMap')
  T.check(m:getField('detailScale', 0) == WANT[name], name .. ' detailScale sentinel ' .. WANT[name])
  T.check(m:getField('detailBaseColorMapStrength', 0) == '0', name .. ' stock detail blend disabled')
  T.check(m:getField('metallicFactor', 0) == '0.0', name .. ' metallicFactor')
  T.check(m:getField('roughnessFactor', 0) == '0.06', name .. ' roughnessFactor')
  T.check(m:getField('clearCoatFactor', 0) == '1', name .. ' clearCoatFactor')
  T.check(m:getField('clearCoatRoughnessFactor', 0) == '0.04', name .. ' clearCoatRoughnessFactor')
  T.check(m:getField('dynamicCubemap', 0) == 'true', name .. ' dynamicCubemap')
end
T.check(decoy:getField('detailMap', 0) == nil and next(decoy.fields) == nil, 'decoy material has no fields')

-- 3. status and restore: every bound field goes back to '' (the original was empty) and active clears.
local st = im.status()
T.check(st.active == true and st.patched == true and st.materials == 4 and st.errors == 0, 'status while applied')
T.check(im.restore() == 4, 'restore counts the four materials restored')
for name, m in pairs(mats) do
  for k in pairs(im.FIELDS[name]) do
    T.check(m:getField(k, 0) == '', name .. ' ' .. k .. ' restored to empty')
  end
end
T.check(im.status().active == false, 'status inactive after restore')
T.check(next(decoy.fields) == nil, 'decoy still untouched after restore')

-- 4. Guard: with no scenetree, apply() is safe (the patched fallback must never raise).
local savedScenetree = scenetree
scenetree = nil
local ok, err = pcall(im.apply)
T.check(ok, 'apply does not raise with scenetree nil: ' .. tostring(err))
scenetree = savedScenetree

T.done('test_interior_mat')
