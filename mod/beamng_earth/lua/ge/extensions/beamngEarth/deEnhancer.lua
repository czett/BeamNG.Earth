-- Germany (DE) street-level immersion enhancer runtime materials & lifecycle.
-- Manages pooled & ref-counted dynamic Materials for per-tile street sign atlases and
-- emissive shopfront fascia atlases, integrating day/night switching via nightlights.lua.

local M = {}

M.FIELDS = {
  { 'baseColorFactor', '1 1 1 1' },
  { 'metallicFactor', '0' },
  { 'roughnessFactor', '0.6' },
  { 'useAnisotropic', '1' },
}
M.FALLBACK_COLOR = '0.08 0.22 0.45 1'
M.DEFAULT_GLOW_COLOR = '1 0.94 0.84'
M.DEFAULT_GLOW_NITS = 35
M.DUSK_GLOW_COLOR = '1 0.82 0.56'
M.DUSK_SHOP_NITS = 22
M.DUSK_PYLON_NITS = 34
M.DUSK_CANOPY_NITS = 26
M.NIGHT_CANOPY_NITS = 32
M.DUSK_WIN_NITS = 14
M.NIGHT_RES_WIN_NITS = 20
M.DUSK_SUN_ELEV_DEG = 6.0
M.NIGHT_FULL_ELEV_DEG = -6.0
M.RESIDENTIAL_LIT_SHARE = 0.38
M.CANOPY_MATERIALS = {
  'm_gasstation_tyrannos',
  'bne_canopy_white', 'bne_canopy_blue', 'bne_canopy_red',
  'bne_canopy_green', 'bne_canopy_grey', 'bne_canopy_dark',
}
local DUSK_SHOP_NITS_STR = tostring(M.DUSK_SHOP_NITS)
local DUSK_PYLON_NITS_STR = tostring(M.DUSK_PYLON_NITS)
local DUSK_CANOPY_NITS_STR = tostring(M.DUSK_CANOPY_NITS)
local DUSK_WIN_NITS_STR = tostring(M.DUSK_WIN_NITS)
M.CHECK_S = 1.0
M.FRAME_BUDGET_MS = 1.5
M.SLOT_BUDGET_MS = 1.0
M.SWEEP_MAX_PER_FRAME = 2

local function makeFrameTimer()
  local hpt = rawget(_G, 'HighPerfTimer') or rawget(_G, 'hptimer')
  if type(hpt) == 'function' then
    local ok, t = pcall(hpt)
    if ok and t and type(t.stopAndReset) == 'function' then
      local acc = 0
      t:stopAndReset()
      return function()
        acc = acc + (tonumber(t:stopAndReset()) or 0)
        return acc
      end
    end
  end
  local clk = (os and type(os.clockhp) == 'function') and os.clockhp or os.clock
  local t0 = clk()
  return function() return (clk() - t0) * 1000 end
end

M.NO_SHADOW_WHATS = { destreets = true, deshops = true, streetlife = true, signboards = true, curb_drains = true, rooftop_props = true }
M.NO_COLLIDE_WHATS = { destreets = true, deshops = true, streetlife = true, signboards = true, curb_drains = true, rooftop_props = true }
function M.isNoCollideWhat(what)
  return what ~= nil and M.NO_COLLIDE_WHATS[what] == true
end
M.CULL_DIST = {
  low = { deshops = 140, destreets = 100, streetlife = 150, signboards = 130, hedge = 0, curb_drains = 90 },
  medium = { deshops = 180, destreets = 160, streetlife = 220, signboards = 180, hedge = 160, curb_drains = 115 },
  high = { deshops = 240, destreets = 200, streetlife = 280, signboards = 220, hedge = 160, curb_drains = 150 },
}

local mats = {}          -- matName -> { refs, texture, emissive, emissiveMap, glowColor, nits, slot, slotSerial, session, pooled, fallback, def }
local byTile = {}        -- tileKey -> { matName, ... }
local pendingDel = {}    -- matName -> true
local pendingMake = {}   -- ordered array of { name, def }
local pendingMakeSet = {} -- matName -> entry in pendingMake
local createdMats = {}   -- matName -> true for every live Material created/adopted in scenetree
local bldTiles = {}        -- tileKey -> true (live building tiles keeping BLD_PBR + interiorMat active)
local savedBldPbr = {}   -- matName -> { field -> origVal_or_false }
local pbrApplied = {}    -- matName -> true once checked/applied in current pbr cycle
local savedDuskShop = nil
local savedDuskMats = {} -- matName -> { emissiveFactor, emissiveIntensityNits }
local duskMatState = {}  -- matName -> true when dusk emissive applied
local duskActive = false
local lastDuskCheck = -1e9
local settingsMod = nil
local nightlightsMod = nil
local interiorMatMod = nil
local function getInteriorMat()
  if interiorMatMod == nil then
    local ok, im = pcall(require, 'beamngEarth/interiorMat')
    interiorMatMod = (ok and type(im) == 'table') and im or false
  end
  return interiorMatMod
end
local function withInteriorMat(fn)
  local im = getInteriorMat()
  if im ~= false and type(im[fn]) == 'function' then im[fn]() end
end
local sweepBuf = {}
local session = nil
local deSlotsGone = {}   -- { slotNum, serial, session } waiting for pose.deSlotsGone
M.count = 0
M.pbrActive = false

M.BLD_PBR = {
  bne_bld_facade = {
    metallicFactor = '0',
    roughnessFactor = '0.92',
    normalMapStrength = '1.15',
  },
  bne_bld_shop = {
    metallicFactor = '0.0',
    roughnessFactor = '1',
    dynamicCubemap = 'true',
    clearCoatFactor = '0.75',
    clearCoatRoughnessFactor = '0.08',
  },
  bne_bld_office = {
    metallicFactor = '0.0',
    roughnessFactor = '1',
    dynamicCubemap = 'true',
    clearCoatFactor = '0.75',
    clearCoatRoughnessFactor = '0.08',
  },
  bne_bld_roof_flat = {
    normalMap = '/assets/materials/tileable/roofing/asphalt_roof/t_asphalt_roof_nm.normal.png',
    roughnessMap = '/assets/materials/tileable/roofing/asphalt_roof/t_asphalt_roof_r.data.png',
    ambientOcclusionMap = '/assets/materials/tileable/roofing/asphalt_roof/t_asphalt_roof_ao.data.png',
    roughnessFactor = '1',
  },
  bne_bld_panel = {
    normalMap = '/assets/materials/tileable/concrete/concrete_precast1/t_concrete_precast1_nm.normal.png',
    roughnessMap = '/assets/materials/tileable/concrete/concrete_precast1/t_concrete_precast1_r.data.png',
    ambientOcclusionMap = '/assets/materials/tileable/concrete/concrete_precast1/t_concrete_precast1_ao.data.png',
    roughnessFactor = '0.90',
  },
  bne_bld_metalwall = {
    normalMap = '/assets/materials/tileable/metal/m_metal_wall_corrugate/t_metal_wall_corrugated_nm.normal.png',
    roughnessMap = '/assets/materials/tileable/metal/m_metal_wall_corrugate/t_metal_wall_corrugated_r.data.png',
    ambientOcclusionMap = '/assets/materials/tileable/metal/m_metal_wall_corrugate/t_metal_wall_corrugated_ao.data.png',
    metallicMap = '/assets/materials/tileable/metal/m_metal_wall_corrugate/t_metal_wall_corrugated_m.data.png',
    roughnessFactor = '0.88',
    metallicFactor = '0.65',
  },
  bne_bld_lobby = {
    metallicFactor = '0.0',
    roughnessFactor = '1',
    dynamicCubemap = 'true',
    clearCoatFactor = '0.75',
    clearCoatRoughnessFactor = '0.08',
  },
}

local BLD_PBR_KEYS = {}
for k in pairs(M.BLD_PBR) do BLD_PBR_KEYS[#BLD_PBR_KEYS + 1] = k end
table.sort(BLD_PBR_KEYS)

local function hasFile(path)
  return type(path) == 'string' and path ~= '' and FS ~= nil and FS:fileExists(path)
end

function M.isPooled(name)
  return type(name) == 'string' and name:find('^bne_de_slot_') ~= nil
end

function M.setSession(s)
  session = s
end

function M.isEnabled()
  if settingsMod == nil then
    local ok, s = pcall(require, 'beamngEarth/settings')
    settingsMod = (ok and type(s) == 'table') and s or false
  end
  return settingsMod ~= false and type(settingsMod.get) == 'function' and settingsMod.get('expDeStreetImmersion') == true
end

function M.detailLevel()
  if settingsMod == nil then
    local ok, s = pcall(require, 'beamngEarth/settings')
    settingsMod = (ok and type(s) == 'table') and s or false
  end
  local v = settingsMod ~= false and type(settingsMod.get) == 'function' and settingsMod.get('expDeDetailLevel') or nil
  if v == 'low' or v == 'medium' or v == 'high' then return v end
  return 'medium'
end

function M.setDetailLevel(level)
  local lvl = (level == 'low' or level == 'medium' or level == 'high') and level or 'medium'
  local ok, trees = pcall(require, 'beamngEarth/trees')
  if ok and type(trees) == 'table' and type(trees.setDeHedgeMaxM) == 'function' then
    trees.setDeHedgeMaxM(M.CULL_DIST[lvl].hedge)
  end
  return lvl
end

function M.cullDistance(what)
  local row = M.CULL_DIST[M.detailLevel()]
  return row and row[what] or nil
end

function M.applyStaticOpts(obj, what)
  if obj and M.NO_SHADOW_WHATS[what] and obj.setField then
    obj:setField('castShadows', 0, 'false')
  end
end

function M.sunElevationDeg()
  local env = rawget(_G, 'core_environment')
  if type(env) ~= 'table' or type(env.getTimeOfDay) ~= 'function' then return nil end
  local ok, tod = pcall(env.getTimeOfDay)
  if not ok or type(tod) ~= 'table' then return nil end
  if type(tod.elevation) == 'number' then return tod.elevation end
  local t = tonumber(tod.time)
  if not t then return nil end
  local c = math.cos(2 * math.pi * (t % 1))
  if c > 1 then c = 1 elseif c < -1 then c = -1 end
  return math.deg(math.asin(c))
end

function M.emissiveScale(sunElevDeg, isNight)
  if sunElevDeg == nil then return isNight and 1.0 or 0.0 end
  if isNight == false and sunElevDeg < -12.0 then return 0.0 end
  if isNight == true and sunElevDeg > M.DUSK_SUN_ELEV_DEG then return 1.0 end
  if sunElevDeg >= M.DUSK_SUN_ELEV_DEG then return 0.0 end
  if sunElevDeg <= M.NIGHT_FULL_ELEV_DEG then return 1.0 end
  local t = (M.DUSK_SUN_ELEV_DEG - sunElevDeg) / (M.DUSK_SUN_ELEV_DEG - M.NIGHT_FULL_ELEV_DEG)
  return math.max(0.0, math.min(1.0, t))
end

function M.scaledNits(baseNits, scale)
  local s = tonumber(scale) or 0
  if s <= 0 then return -1 end
  return math.max(1, math.floor((tonumber(baseNits) or M.DEFAULT_GLOW_NITS) * s + 0.5))
end

function M.isResidentialWindowLit(seed, windowIdx, share)
  local limit = tonumber(share) or M.RESIDENTIAL_LIT_SHARE
  if limit <= 0 then return false end
  if limit >= 1 then return true end
  local s = tostring(seed or 0) .. '|' .. tostring(windowIdx or 0)
  local h = 2166136261
  for i = 1, #s do
    h = (h * 16777619 + s:byte(i)) % 4294967296
  end
  return (h / 4294967296) < limit
end

function M.isDusk(isNight)
  if not M.isEnabled() then return false end
  local env = rawget(_G, 'core_environment')
  if type(env) ~= 'table' or type(env.getTimeOfDay) ~= 'function' then return false end
  if isNight == nil and type(env.getLightState) == 'function' then
    local ok, st = pcall(env.getLightState)
    if ok and type(st) == 'table' then isNight = (st.isNight == true) end
  end
  if isNight == true then return false end
  local ok, tod = pcall(env.getTimeOfDay)
  if not ok or type(tod) ~= 'table' then return false end
  local t = tonumber(tod.time)
  if not t then return false end
  return (t >= 0.21 and t <= 0.28) or (t >= 0.72 and t <= 0.79)
end

local function hasActiveTiles()
  return next(byTile) ~= nil or next(bldTiles) ~= nil
end

local function setFieldIfChanged(m, k, val)
  local want = tostring(val)
  local cur = type(m.getField) == 'function' and m:getField(k, 0) or nil
  if cur ~= want then
    m:setField(k, 0, want)
    return true
  end
  return false
end

local function applyBldPbr(elapsed, budgetMs)
  if M.pbrActive then return end
  if not scenetree or type(scenetree.findObject) ~= 'function' then return end
  local timer = elapsed or makeFrameTimer()
  local budget = budgetMs or M.SLOT_BUDGET_MS
  local unlimited = budget == math.huge
  local im = getInteriorMat()
  local imPatched = im ~= false and type(im.patchActive) == 'function' and im.patchActive() == true
  local imFields = imPatched and type(im.FIELDS) == 'table' and im.FIELDS or nil
  local done = 0
  local allDone = true
  for _, matName in ipairs(BLD_PBR_KEYS) do
    if not pbrApplied[matName] then
      if not unlimited and done > 0 and timer() >= budget then
        allDone = false
        break
      end
      local fields = M.BLD_PBR[matName]
      local m = scenetree.findObject(matName)
      if m then
        local orig = savedBldPbr[matName]
        if not orig then
          orig = {}
          savedBldPbr[matName] = orig
          for k in pairs(fields) do
            local v = m:getField(k, 0)
            orig[k] = (v ~= nil and v ~= '') and v or false
          end
        end
        local over = imFields and imFields[matName] or nil
        local changed = false
        for k, v in pairs(fields) do
          if not (over and over[k] ~= nil) then
            if setFieldIfChanged(m, k, v) then changed = true end
          end
        end
        if changed then
          pcall(m.flush, m)
          pcall(m.reload, m)
        end
        done = done + 1
      end
      pbrApplied[matName] = true
      if not unlimited and timer() >= budget then
        for _, rem in ipairs(BLD_PBR_KEYS) do
          if not pbrApplied[rem] then allDone = false; break end
        end
        if not allDone then break end
      end
    end
  end
  if allDone then
    M.pbrActive = true
    withInteriorMat('apply')   -- the interior atlas binds once, after the building PBR fields are set
  end
end

local function restoreBldPbr(elapsed, budgetMs)
  if not M.pbrActive and next(savedBldPbr) == nil and next(pbrApplied) == nil then return end
  withInteriorMat('restore')   -- hand the overlapping fields back before the stock PBR values are written
  pbrApplied = {}
  if not scenetree or type(scenetree.findObject) ~= 'function' then
    savedBldPbr = {}
    M.pbrActive = false
    return
  end
  local timer = elapsed or makeFrameTimer()
  local budget = budgetMs or M.SLOT_BUDGET_MS
  local done = 0
  local toClear = {}
  for matName, orig in pairs(savedBldPbr) do
    if done > 0 and timer() >= budget then break end
    local m = scenetree.findObject(matName)
    if m then
      local changed = false
      for k, v in pairs(orig) do
        if setFieldIfChanged(m, k, v == false and '' or v) then changed = true end
      end
      if changed then
        pcall(m.flush, m)
        pcall(m.reload, m)
      end
      done = done + 1
    end
    toClear[#toClear + 1] = matName
    if timer() >= budget then break end
  end
  for _, matName in ipairs(toClear) do
    savedBldPbr[matName] = nil
  end
  if next(savedBldPbr) == nil then
    M.pbrActive = false
  end
end

local function hasPbrPending()
  if M.isEnabled() and hasActiveTiles() then
    return not M.pbrActive
  end
  return M.pbrActive or next(savedBldPbr) ~= nil
end

local function saveAndSetMatGlow(matName, color, nitsStr)
  local m = scenetree.findObject(matName)
  if not m then return end
  if not savedDuskMats[matName] then
    local ef = m:getField('emissiveFactor', 0)
    local en = m:getField('emissiveIntensityNits', 0)
    savedDuskMats[matName] = {
      emissiveFactor = (ef ~= nil and ef ~= '') and ef or false,
      emissiveIntensityNits = (en ~= nil and en ~= '') and en or false,
    }
  end
  m:setField('emissiveFactor', 0, color)
  m:setField('emissiveIntensityNits', 0, nitsStr)
  pcall(m.flush, m)
  pcall(m.reload, m)
end

local function restoreDuskGlow(isNight)
  if not duskActive and not savedDuskShop and next(savedDuskMats) == nil and next(duskMatState) == nil then return end
  if scenetree and type(scenetree.findObject) == 'function' then
    if savedDuskShop then
      local m = scenetree.findObject('bne_bld_shop')
      if m then
        for k, v in pairs(savedDuskShop) do
          m:setField(k, 0, v == false and '' or v)
        end
        pcall(m.flush, m)
        pcall(m.reload, m)
      end
    end
    for matName, orig in pairs(savedDuskMats) do
      local m = scenetree.findObject(matName)
      if m then
        for k, v in pairs(orig) do
          m:setField(k, 0, v == false and '' or v)
        end
        pcall(m.flush, m)
        pcall(m.reload, m)
      end
    end
    if not isNight then
      for name in pairs(duskMatState) do
        local m = scenetree.findObject(name)
        if m then
          m:setField('emissiveFactor', 0, '0 0 0')
          m:setField('emissiveIntensityNits', 0, '-1')
          pcall(m.flush, m)
          pcall(m.reload, m)
        end
      end
    end
  end
  savedDuskShop = nil
  savedDuskMats = {}
  duskMatState = {}
  duskActive = false
end

function M.syncDuskGlow(isNight, force, budgetMs)
  local now = (os and type(os.clockhp) == 'function') and os.clockhp() or 0
  if not force and (now - lastDuskCheck) < M.CHECK_S then return duskActive end
  lastDuskCheck = now

  local active = M.isEnabled() and hasActiveTiles() and not isNight and M.isDusk(isNight)
  if not active then
    restoreDuskGlow(isNight)
    return false
  end
  if not scenetree or type(scenetree.findObject) ~= 'function' then return false end

  local elapsed = makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS

  if not duskActive then
    local mShop = scenetree.findObject('bne_bld_shop')
    if mShop then
      savedDuskShop = {
        emissiveFactor = mShop:getField('emissiveFactor', 0) or false,
        emissiveIntensityNits = mShop:getField('emissiveIntensityNits', 0) or false,
      }
      if savedDuskShop.emissiveFactor == '' then savedDuskShop.emissiveFactor = false end
      if savedDuskShop.emissiveIntensityNits == '' then savedDuskShop.emissiveIntensityNits = false end
      mShop:setField('emissiveFactor', 0, M.DUSK_GLOW_COLOR)
      mShop:setField('emissiveIntensityNits', 0, DUSK_WIN_NITS_STR)
      pcall(mShop.flush, mShop)
      pcall(mShop.reload, mShop)
    end
    saveAndSetMatGlow('bne_bld_facade', M.DUSK_GLOW_COLOR, DUSK_WIN_NITS_STR)
  end

  local updated = 0
  for name, entry in pairs(mats) do
    if entry.refs > 0 and entry.emissive and entry.hasEmissiveMap and not duskMatState[name] then
      if updated > 0 and elapsed() >= budget then break end
      local m = scenetree.findObject(name)
      if m then
        local nitsStr = name:sub(1, 10) == 'bne_de_fp_' and DUSK_PYLON_NITS_STR
          or (name:sub(1, 10) == 'bne_de_fc_' and DUSK_CANOPY_NITS_STR
          or (tonumber(entry.nits) and tonumber(entry.nits) >= 40 and DUSK_PYLON_NITS_STR or DUSK_SHOP_NITS_STR))
        m:setField('emissiveFactor', 0, M.DUSK_GLOW_COLOR)
        m:setField('emissiveIntensityNits', 0, nitsStr)
        pcall(m.flush, m)
        pcall(m.reload, m)
        duskMatState[name] = true
        updated = updated + 1
        if elapsed() >= budget then break end
      end
    end
  end

  duskActive = true
  return true
end

function M.syncNightGlow(sunElevDeg, isNight, budgetMs)
  if not scenetree or type(scenetree.findObject) ~= 'function' then return 0 end
  local scale = M.emissiveScale(sunElevDeg, isNight)
  local active = M.isEnabled() and hasActiveTiles() and scale > 0
  local updated = 0
  local elapsed = makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS
  local function setScaled(name, color, baseNits)
    local m = scenetree.findObject(name)
    if not m then return end
    local changed = false
    if active then
      if setFieldIfChanged(m, 'emissiveFactor', color) then changed = true end
      if setFieldIfChanged(m, 'emissiveIntensityNits', tostring(M.scaledNits(baseNits, scale))) then changed = true end
    else
      if setFieldIfChanged(m, 'emissiveFactor', '0 0 0') then changed = true end
      if setFieldIfChanged(m, 'emissiveIntensityNits', '-1') then changed = true end
    end
    if changed then
      pcall(m.flush, m)
      pcall(m.reload, m)
    end
    updated = updated + 1
  end
  for name, entry in pairs(mats) do
    if entry.refs > 0 and entry.emissive and entry.hasEmissiveMap then
      if updated > 0 and elapsed() >= budget then break end
      setScaled(name, entry.glowColor or M.DEFAULT_GLOW_COLOR, entry.nits or M.DEFAULT_GLOW_NITS)
      if elapsed() >= budget then break end
    end
  end
  if updated == 0 or elapsed() < budget then
    setScaled('bne_bld_facade', M.DUSK_GLOW_COLOR, M.NIGHT_RES_WIN_NITS)
  end
  return updated
end

function M.ensureBuildingMaterialsReady(gov)
  if M.isEnabled() and hasActiveTiles() then
    local budget = gov ~= nil and M.SLOT_BUDGET_MS or M.FRAME_BUDGET_MS
    applyBldPbr(nil, budget)
  end
end

function M.retainBuildingTile(tileKey)
  if type(tileKey) ~= 'string' then return end
  bldTiles[tileKey] = true
end

function M.releaseBuildingTile(tileKey, skipSync)
  if type(tileKey) ~= 'string' or not bldTiles[tileKey] then return end
  bldTiles[tileKey] = nil
  if not skipSync then
    M.syncBuildingMaterials(nil, M.SLOT_BUDGET_MS)
  end
end

function M.syncBuildingMaterials(elapsed, budgetMs)
  if M.isEnabled() and hasActiveTiles() then
    applyBldPbr(elapsed, budgetMs or M.SLOT_BUDGET_MS)
  else
    restoreDuskGlow(false)
    if M.pbrActive or next(savedBldPbr) ~= nil or next(pbrApplied) ~= nil then
      restoreBldPbr(elapsed, budgetMs or M.SLOT_BUDGET_MS)
    end
  end
end

local function syncNightlights(name, def, active)
  if nightlightsMod == nil then
    local ok, nl = pcall(require, 'beamngEarth/nightlights')
    nightlightsMod = (ok and type(nl) == 'table') and nl or false
  end
  local nl = nightlightsMod
  if not nl then return end
  if active and def and def.emissive == true then
    if type(nl.addDynamic) == 'function' then
      nl.addDynamic(name, def.glowColor or M.DEFAULT_GLOW_COLOR, tonumber(def.nits) or M.DEFAULT_GLOW_NITS)
    end
  elseif type(nl.removeDynamic) == 'function' then
    nl.removeDynamic(name)
  end
end

local function makeMaterial(name, def)
  local tex = type(def) == 'table' and def.texture or nil
  local exists = hasFile(tex)
  if not exists then
    log('W', 'beamngEarth', 'deEnhancer texture missing: ' .. tostring(tex))
  end
  local emap = type(def) == 'table' and type(def.emissiveMap) == 'string' and def.emissiveMap ~= '' and def.emissiveMap or nil
  local hasEmap = exists and type(def) == 'table' and def.emissive == true and hasFile(emap)
  local entry = mats[name]
  if entry then
    entry.fallback = not exists
    entry.hasEmissiveMap = hasEmap
  end
  duskMatState[name] = nil

  local m = scenetree.findObject(name)
  if m then
    local dirty = false
    if setFieldIfChanged(m, 'mapTo', name) then dirty = true end
    if setFieldIfChanged(m, 'version', '1.5') then dirty = true end
    for _, f in ipairs(M.FIELDS) do
      if setFieldIfChanged(m, f[1], f[2]) then dirty = true end
    end
    if exists then
      if setFieldIfChanged(m, 'diffuseColor', '1 1 1 1') then dirty = true end
      if setFieldIfChanged(m, 'baseColorMap', tex) then dirty = true end
      if setFieldIfChanged(m, 'colorMap', tex) then dirty = true end
      if hasEmap then
        if setFieldIfChanged(m, 'emissiveMap', emap) then dirty = true end
      else
        if setFieldIfChanged(m, 'emissiveMap', '') then dirty = true end
      end
      if setFieldIfChanged(m, 'emissiveFactor', '0 0 0') then dirty = true end
      if setFieldIfChanged(m, 'emissiveIntensityNits', '-1') then dirty = true end
    else
      if setFieldIfChanged(m, 'baseColorMap', '') then dirty = true end
      if setFieldIfChanged(m, 'colorMap', '') then dirty = true end
      if setFieldIfChanged(m, 'emissiveMap', '') then dirty = true end
      if setFieldIfChanged(m, 'emissiveFactor', '0 0 0') then dirty = true end
      if setFieldIfChanged(m, 'emissiveIntensityNits', '-1') then dirty = true end
      if setFieldIfChanged(m, 'baseColorFactor', M.FALLBACK_COLOR) then dirty = true end
      if setFieldIfChanged(m, 'diffuseColor', M.FALLBACK_COLOR) then dirty = true end
    end
    if dirty then
      pcall(m.flush, m)
      pcall(m.reload, m)
    end
    if not createdMats[name] then
      createdMats[name] = true
      M.count = M.count + 1
    end
    syncNightlights(name, def, hasEmap)
    return
  end

  m = createObject('Material')
  m:setField('mapTo', 0, name)
  m:setField('version', 0, '1.5')
  for _, f in ipairs(M.FIELDS) do m:setField(f[1], 0, f[2]) end
  if exists then
    m:setField('baseColorMap', 0, tex)
    m:setField('colorMap', 0, tex)
    if hasEmap then
      m:setField('emissiveMap', 0, emap)
    end
    m:setField('emissiveFactor', 0, '0 0 0')
    m:setField('emissiveIntensityNits', 0, '-1')
  else
    m:setField('baseColorFactor', 0, M.FALLBACK_COLOR)
    m:setField('diffuseColor', 0, M.FALLBACK_COLOR)
    m:setField('emissiveFactor', 0, '0 0 0')
    m:setField('emissiveIntensityNits', 0, '-1')
  end
  m.canSave = false
  m:registerObject(name)
  pcall(m.flush, m)
  pcall(m.reload, m)
  createdMats[name] = true
  M.count = M.count + 1
  syncNightlights(name, def, hasEmap)
end

local function enqueueMake(name, def)
  local existing = pendingMakeSet[name]
  if existing then
    existing.def = def
    return
  end
  local item = { name = name, def = def }
  pendingMake[#pendingMake + 1] = item
  pendingMakeSet[name] = item
end

local function queueBudget(defaultMs)
  for _, item in ipairs(pendingMake) do
    if M.isPooled(item.name) then return M.SLOT_BUDGET_MS end
  end
  return defaultMs or M.FRAME_BUDGET_MS
end

local function drainMakeQueue(elapsed, budgetMs, gov)
  if #pendingMake == 0 then return 0 end
  local budget = budgetMs or queueBudget(M.FRAME_BUDGET_MS)
  local made = 0
  while #pendingMake > 0 do
    if made > 0 and elapsed() >= budget then break end
    local item = pendingMake[1]
    local entry = mats[item.name]
    if not entry or entry.refs <= 0 then
      table.remove(pendingMake, 1)
      pendingMakeSet[item.name] = nil
    else
      local unitKind = (scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(item.name)) and 'retex' or 'material'
      if gov and gov.try and not gov:try(unitKind) then break end
      table.remove(pendingMake, 1)
      pendingMakeSet[item.name] = nil
      local t0 = elapsed()
      makeMaterial(item.name, item.def)
      if gov and gov.charge then gov:charge(unitKind, math.max(0, elapsed() - t0)) end
      made = made + 1
      if elapsed() >= budget then break end
    end
  end
  return made
end

local function defsDiffer(entry, def)
  local emap = type(def.emissiveMap) == 'string' and def.emissiveMap ~= '' and def.emissiveMap or nil
  local em = def.emissive == true
  local gc = def.glowColor or M.DEFAULT_GLOW_COLOR
  local nits = tonumber(def.nits) or M.DEFAULT_GLOW_NITS
  if entry.texture ~= def.texture or entry.emissive ~= em or entry.emissiveMap ~= emap
      or entry.glowColor ~= gc or entry.nits ~= nits then
    return true
  end
  if entry.fallback and hasFile(def.texture) then return true end
  if entry.pooled and scenetree and type(scenetree.findObject) == 'function' and not scenetree.findObject(entry.name or '') then
    return true
  end
  return false
end

local function assignEntryDef(entry, def)
  local emap = type(def.emissiveMap) == 'string' and def.emissiveMap ~= '' and def.emissiveMap or nil
  entry.texture = def.texture
  entry.emissive = def.emissive == true
  entry.emissiveMap = emap
  entry.glowColor = def.glowColor or M.DEFAULT_GLOW_COLOR
  entry.nits = tonumber(def.nits) or M.DEFAULT_GLOW_NITS
  entry.def = def
  if tonumber(def.slot) then entry.slot = tonumber(def.slot) end
  if tonumber(def.slotSerial) then entry.slotSerial = tonumber(def.slotSerial) end
  if session ~= nil then entry.session = session end
end

local function tileHasMat(list, name)
  if not list then return false end
  for _, n in ipairs(list) do
    if n == name then return true end
  end
  return false
end

-- Retain materials referenced by tileKey's deFaces table ({ matName -> { texture, emissive, emissiveMap, nits, glowColor, slot, slotSerial } }).
-- When merge == true (additive roads_scenery), existing materials retained on tileKey stay intact without premature release().
-- Returns count of newly registered or updated materials processed within this frame's budget.
function M.retain(tileKey, deFaces, budgetOrOpts, merge)
  if type(tileKey) ~= 'string' then return 0 end
  local budgetMs, isMerge
  if type(budgetOrOpts) == 'table' then
    budgetMs = budgetOrOpts.budgetMs
    isMerge = budgetOrOpts.merge == true
  else
    budgetMs = budgetOrOpts
    isMerge = merge == true
  end

  local prevList = byTile[tileKey]
  if not isMerge and prevList then
    M.release(tileKey, true)
    prevList = nil
  end
  if type(deFaces) ~= 'table' then
    M.syncBuildingMaterials()
    return 0
  end

  local list = prevList or {}
  local hasPooled = false
  for name, def in pairs(deFaces) do
    if type(name) == 'string' and type(def) == 'table' and type(def.texture) == 'string' then
      local pooled = M.isPooled(name)
      if pooled then hasPooled = true end
      pendingDel[name] = nil
      local alreadyOnTile = isMerge and tileHasMat(list, name)
      if not alreadyOnTile then
        list[#list + 1] = name
      end
      local entry = mats[name]
      if not entry then
        entry = {
          name = name,
          refs = 1,
          pooled = pooled,
          fallback = false,
          hasEmissiveMap = false,
        }
        assignEntryDef(entry, def)
        mats[name] = entry
        enqueueMake(name, def)
      else
        local wasIdle = (entry.refs <= 0)
        if not alreadyOnTile then
          entry.refs = entry.refs + 1
        end
        if defsDiffer(entry, def) or (wasIdle and entry.pooled and (not scenetree or not scenetree.findObject or not scenetree.findObject(name))) then
          assignEntryDef(entry, def)
          enqueueMake(name, def)
        else
          if tonumber(def.slot) then entry.slot = tonumber(def.slot) end
          if tonumber(def.slotSerial) then entry.slotSerial = tonumber(def.slotSerial) end
          if session ~= nil then entry.session = session end
          if wasIdle then
            duskMatState[name] = nil
            syncNightlights(name, def, entry.hasEmissiveMap == true)
          end
        end
      end
    end
  end
  if #list > 0 then byTile[tileKey] = list end
  if budgetMs == 0 then
    return 0
  end
  local elapsed = makeFrameTimer()
  local effectiveBudget = budgetMs or (hasPooled and M.SLOT_BUDGET_MS or M.FRAME_BUDGET_MS)
  local changed = drainMakeQueue(elapsed, effectiveBudget)
  M.syncBuildingMaterials(elapsed, M.SLOT_BUDGET_MS)
  return changed
end

-- Decrement material refcounts when a tile is dropped. Materials with 0 refs wait for sweep() after TSStatic deletion.
function M.release(tileKey, skipSync)
  local list = byTile[tileKey]
  if not list then return 0 end
  byTile[tileKey] = nil
  local queued = 0
  for _, name in ipairs(list) do
    local entry = mats[name]
    if entry then
      entry.refs = entry.refs - 1
      if entry.refs <= 0 then
        entry.refs = 0
        duskMatState[name] = nil
        pendingDel[name] = true
        queued = queued + 1
      end
    end
  end
  if not skipSync then
    M.syncBuildingMaterials(nil, M.SLOT_BUDGET_MS)
  end
  return queued
end

-- Check whether all materials for tileKey exist and are ready for TSStatic spawn.
function M.isReady(tileKey)
  local list = byTile[tileKey]
  if not list then return true end
  for _, name in ipairs(list) do
    if pendingMakeSet[name] then return false end
    local entry = mats[name]
    if entry and entry.refs > 0 and scenetree and type(scenetree.findObject) == 'function' and not scenetree.findObject(name) then
      return false
    end
  end
  return true
end

-- Immediately realize any queued materials for tileKey right before destreets/deshops TSStatic creation.
function M.ensureReady(tileKey, gov)
  local list = byTile[tileKey]
  if not list then return 0 end
  local realized = 0
  local timer = gov and gov.charge and makeFrameTimer() or nil
  for _, name in ipairs(list) do
    local entry = mats[name]
    if entry and entry.refs > 0 then
      local queued = pendingMakeSet[name]
      if queued then
        pendingMakeSet[name] = nil
        for i = 1, #pendingMake do
          if pendingMake[i] == queued then
            table.remove(pendingMake, i)
            break
          end
        end
        local unitKind = (scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name)) and 'retex' or 'material'
        local t0 = timer and timer() or 0
        makeMaterial(name, queued.def)
        if gov and gov.charge then gov:charge(unitKind, math.max(0, timer() - t0)) end
        realized = realized + 1
      elseif scenetree and type(scenetree.findObject) == 'function' and not scenetree.findObject(name) and entry.def then
        local t0 = timer and timer() or 0
        makeMaterial(name, entry.def)
        if gov and gov.charge then gov:charge('material', math.max(0, timer() - t0)) end
        realized = realized + 1
      end
    end
  end
  return realized
end

-- Release or delete materials whose tiles & TSStatic objects are gone, within this frame's budget, and drain queued makes.
-- Pooled bne_de_slot_* materials are recycled (never deleted) and reported via deSlotsGone.
function M.sweep(budgetMs, elapsed, gov)
  local timer = elapsed or makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS
  local deleted = 0
  local maxDeletes = (budget == math.huge) and math.huge or M.SWEEP_MAX_PER_FRAME
  if next(pendingDel) ~= nil then
    local n = 0
    for name in pairs(pendingDel) do
      n = n + 1
      sweepBuf[n] = name
    end
    for i = n + 1, #sweepBuf do sweepBuf[i] = nil end
    for i = 1, n do
      if deleted >= maxDeletes or (deleted > 0 and timer() >= budget) then break end
      local name = sweepBuf[i]
      local entry = mats[name]
      if not entry or entry.refs > 0 then
        pendingDel[name] = nil
      elseif entry.pooled then
        pendingDel[name] = nil
        syncNightlights(name, nil, false)
        duskMatState[name] = nil
        local m = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
        if m then
          m:setField('emissiveFactor', 0, '0 0 0')
          m:setField('emissiveIntensityNits', 0, '-1')
        end
        if entry.slot and entry.slotSerial then
          deSlotsGone[#deSlotsGone + 1] = { entry.slot, entry.slotSerial, entry.session }
          entry.slotSerial = nil
        end
        deleted = deleted + 1
        if timer() >= budget then break end
      else
        if gov and gov.try and not gov:try('matDelete') then break end
        pendingDel[name] = nil
        syncNightlights(name, nil, false)
        duskMatState[name] = nil
        mats[name] = nil
        local t0 = timer()
        local m = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
        if m then
          if m.setField then
            pcall(m.setField, m, 'baseColorMap', 0, '')
            pcall(m.setField, m, 'colorMap', 0, '')
            pcall(m.setField, m, 'emissiveMap', 0, '')
          end
          if m.flush then pcall(m.flush, m) end
          m:delete()
        end
        if createdMats[name] then
          createdMats[name] = nil
          M.count = math.max(0, M.count - 1)
        end
        if gov and gov.charge then gov:charge('matDelete', math.max(0, timer() - t0)) end
        deleted = deleted + 1
        if timer() >= budget then break end
      end
    end
  end
  if #pendingMake > 0 and (deleted == 0 or timer() < budget) then
    drainMakeQueue(timer, budgetMs or queueBudget(M.FRAME_BUDGET_MS), gov)
  end
  return deleted
end

-- Process queued material activations, releases, and PBR updates within the per-frame budget / governor.
function M.step(govOrBudget)
  local pbrPending = hasPbrPending()
  if #pendingMake == 0 and next(pendingDel) == nil and not pbrPending then
    return 0
  end
  local gov = type(govOrBudget) == 'table' and govOrBudget or nil
  local budgetMs = type(govOrBudget) == 'number' and govOrBudget or nil
  local timer = makeFrameTimer()
  local budget = budgetMs or queueBudget(M.FRAME_BUDGET_MS)
  local made = drainMakeQueue(timer, budget, gov)
  if next(pendingDel) ~= nil and (made == 0 or timer() < budget) then
    M.sweep(budgetMs or M.FRAME_BUDGET_MS, timer, gov)
  end
  if pbrPending and (made == 0 or timer() < (budgetMs or M.SLOT_BUDGET_MS)) then
    M.syncBuildingMaterials(timer, budgetMs or M.SLOT_BUDGET_MS)
  end
  return made
end

function M.takeSlotsGone(sess)
  if #deSlotsGone == 0 then return {} end
  local out = {}
  for _, g in ipairs(deSlotsGone) do
    if g[3] ~= nil and g[3] == sess then
      out[#out + 1] = { g[1], g[2] }
    end
  end
  deSlotsGone = {}
  return out
end

function M.slotsHeld(sess)
  local out = {}
  for _, entry in pairs(mats) do
    if entry.pooled and entry.slot and entry.slotSerial and entry.session == sess then
      out[#out + 1] = { entry.slot, entry.slotSerial }
    end
  end
  return out
end

function M.eachTexture(fn)
  if type(fn) ~= 'function' then return end
  for _, entry in pairs(mats) do
    if entry.refs > 0 or not entry.pooled then
      if entry.texture then fn(entry.texture) end
      if entry.emissiveMap then fn(entry.emissiveMap) end
    end
  end
end

-- Clear all tracked runtime materials (level unload / extension reset).
function M.clearAll()
  restoreDuskGlow(false)
  for name, entry in pairs(mats) do
    syncNightlights(name, nil, false)
    if entry.pooled and entry.slot and entry.slotSerial then
      deSlotsGone[#deSlotsGone + 1] = { entry.slot, entry.slotSerial, entry.session }
      entry.slotSerial = nil
    end
    local m = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
    if m then m:delete() end
  end
  mats, byTile, bldTiles, pendingDel, pendingMake, pendingMakeSet, createdMats, M.count = {}, {}, {}, {}, {}, {}, {}, 0
  lastDuskCheck = -1e9
  restoreBldPbr(nil, math.huge)
end

function M.status()
  local active, pooled = 0, 0
  for _, entry in pairs(mats) do
    if entry.refs > 0 then active = active + 1 end
    if entry.pooled then pooled = pooled + 1 end
  end
  return { count = M.count, active = active, pooled = pooled, queued = #pendingMake, pbrActive = M.pbrActive, duskActive = duskActive }
end

return M
