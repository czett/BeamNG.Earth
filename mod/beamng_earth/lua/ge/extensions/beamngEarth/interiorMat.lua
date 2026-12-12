-- Interior-atlas material binding (the photoreal building phase 3).
-- The four global building materials get the flat room atlas as a detail map and their own sheet's glass mask as an
-- opacity map; the patched shader reads detailScale's sentinel (.x) and depth ratio (.y) to sample one of the atlas's 8 rooms
-- and parallax it behind the pane. There are deliberately 0 per-tile materials: only these 4 global material objects,
-- ever (the seed already baked into vertex-colour alpha by facade3d.rs picks the room, no material per room).
-- With no engine patch (interiorpatch_flag absent) the module is a no-op: the stock materials are untouched.

local M = {}

M.MATERIALS = { 'bne_bld_facade', 'bne_bld_shop', 'bne_bld_office', 'bne_bld_lobby' }
M.ATLAS = '/levels/beamng_earth/art/shapes/beamngEarth/bne_interior_atlas.dds'
-- Each material samples a DIFFERENT window sheet (buildings.py's band tables), so it needs its own mask in that
-- sheet's UV layout. A mask from another sheet would put glass on mullions and masonry.
local MASK_DIR = '/levels/beamng_earth/art/shapes/beamngEarth/'
M.MASK = {
  bne_bld_facade = MASK_DIR .. 'bne_facade_glass_mask.dds',   -- t_highrise_plaster
  bne_bld_shop = MASK_DIR .. 'bne_shop_glass_mask.dds',       -- t_highrise_metal
  bne_bld_office = MASK_DIR .. 'bne_office_glass_mask.dds',   -- t_highrise_metal_02
  bne_bld_lobby = MASK_DIR .. 'bne_lobby_glass_mask.dds',     -- m_facade_corporate / t_windows_corporate
}

-- The sentinel and the atlas-depth ratio, per material (setField takes strings, not numbers).
M.SENTINEL = {
  bne_bld_facade = '-10 0.9 0 0',
  bne_bld_shop = '-20 1.8 0 0',
  bne_bld_office = '-30 1.2 0 0',
  bne_bld_lobby = '-30 1.2 0 0',
}

M.FIELDS = {}
for _, name in ipairs(M.MATERIALS) do
  M.FIELDS[name] = {
    detailMap = M.ATLAS,
    detailMapUseUV = '1',                       -- the atlas on UV1 (the shader's own atlas sample passes the tile UV
                                                -- in both xy and zw, so the flag does not matter to it)
    detailScale = M.SENTINEL[name],             -- .x sentinel, .y depth ratio
    detailBaseColorMapStrength = '0',           -- the stock detail blend must not read the atlas on masonry (the
                                                -- engine's default strength 1 would wash the facade with it)
    opacityMap = M.MASK[name],
    metallicFactor = '0.0',
    roughnessFactor = '0.06',
    clearCoatFactor = '1',
    clearCoatRoughnessFactor = '0.04',
    dynamicCubemap = 'true',
  }
end

M.errors = 0
local patchCached = nil                         -- nil: not checked yet; false: checked, no patch (a false sentinel)
local saved = {}                                -- matName -> { field -> original value or false }
local active = false

function M.patchActive()
  if patchCached == nil then
    local ok, v = pcall(require, 'beamngEarth/interiorpatch_flag')
    patchCached = (ok and v ~= false) and true or false
  end
  return patchCached
end

local function flushReload(m, name)
  local ok, err = pcall(m.flush, m)
  if not ok then
    M.errors = M.errors + 1
    log('W', 'beamngEarth', 'interiorMat flush failed for ' .. name .. ': ' .. tostring(err))
  end
  ok, err = pcall(m.reload, m)
  if not ok then
    M.errors = M.errors + 1
    log('W', 'beamngEarth', 'interiorMat reload failed for ' .. name .. ': ' .. tostring(err))
  end
end

local function setFieldIfChanged(m, k, val)
  local cur = type(m.getField) == 'function' and m:getField(k, 0) or nil
  if cur ~= val then
    m:setField(k, 0, val)
    return true
  end
  return false
end

function M.apply()
  if not M.patchActive() then return false end  -- the 100% graceful unpatched fallback: touch nothing
  if active then return true end
  if not scenetree or type(scenetree.findObject) ~= 'function' then return true end
  for _, name in ipairs(M.MATERIALS) do
    local m = scenetree.findObject(name)
    if m then
      local fields = M.FIELDS[name]
      local orig = {}
      saved[name] = orig
      for k in pairs(fields) do
        local v = m:getField(k, 0)
        orig[k] = (v ~= nil and v ~= '') and v or false
      end
      local changed = false
      for k, v in pairs(fields) do
        if setFieldIfChanged(m, k, v) then changed = true end
      end
      if changed then
        flushReload(m, name)
      end
    end
  end
  active = true
  return true
end

function M.restore()
  local n = 0
  if scenetree and type(scenetree.findObject) == 'function' then
    for name, orig in pairs(saved) do
      local m = scenetree.findObject(name)
      if m then
        local changed = false
        for k, v in pairs(orig) do
          if setFieldIfChanged(m, k, v == false and '' or v) then changed = true end
        end
        if changed then
          flushReload(m, name)
        end
        n = n + 1
      end
    end
  end
  saved = {}
  active = false
  return n
end

function M.status()
  return { active = active, patched = M.patchActive(), materials = #M.MATERIALS, errors = M.errors }
end

return M
