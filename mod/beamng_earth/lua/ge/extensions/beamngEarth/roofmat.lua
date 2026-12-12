-- Pooled roof orthophoto v1.5 Materials (Phase 2C).
-- Manages a fixed pool of <= 64 `bngEarthRoof_<sess>_<NNN>` Materials:
--   - UV0: shared per-tile DDS `baseColorMap` (DXGI_FORMAT_BC1_UNORM_SRGB)
--   - UV1: stock `detailNormalMap` on `normalDetailMapUseUV = 1` (world-metric repeat)
--   - Ref-counted per tile, governor-throttled (<= 1.0 ms/frame), recycled without deletion.

local M = {}

M.MAX_SLOTS = 64
M.SLOT_BUDGET_MS = 1.0
M.FRAME_BUDGET_MS = 1.0
M.FALLBACK_COLOR = '0.32 0.30 0.28 1'
M.DEFAULT_DETAIL_NORMAL = '/assets/materials/tileable/roofing/asphalt_roof/t_asphalt_roof_nm.normal.png'

M.FIELDS = {
  { 'version', '1.5' },
  { 'baseColorFactor', '1 1 1 1' },
  { 'metallicFactor', '0' },
  { 'roughnessFactor', '0.88' },
  { 'useAnisotropic', '1' },
  { 'normalDetailMapUseUV', '1' },
  { 'detailNormalMapStrength', '0.7' },
  { 'detailScale', '1 1' },
}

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

local function hasFile(path)
  return type(path) == 'string' and path ~= '' and FS ~= nil and FS:fileExists(path)
end

local mats = {}          -- matName -> { refs, texture, detailNormalMap, slot, slotSerial, session, pooled, fallback, def }
local byTile = {}        -- tileKey -> { matName, ... }
local pendingDel = {}    -- matName -> true
local pendingMake = {}   -- ordered array of { name, def }
local pendingMakeSet = {} -- matName -> entry in pendingMake
local createdMats = {}   -- matName -> true
local sweepBuf = {}
local slotsGone = {}     -- { slotNum, serial, session }
local session = nil
M.count = 0

function M.isPooled(name)
  return type(name) == 'string' and name:find('^bngEarthRoof_') ~= nil
end

function M.setSession(s)
  session = s
end

local function queueMake(name, def)
  local existing = pendingMakeSet[name]
  if existing then
    existing.def = def
    return
  end
  local item = { name = name, def = def }
  pendingMake[#pendingMake + 1] = item
  pendingMakeSet[name] = item
end

local function setFieldIfChanged(m, k, v)
  local want = tostring(v)
  local cur = type(m.getField) == 'function' and m:getField(k, 0) or nil
  if cur ~= want then
    m:setField(k, 0, want)
    return true
  end
  return false
end

local function applyMaterialFields(m, name, def, isNew)
  local dirty = isNew == true
  for _, f in ipairs(M.FIELDS) do
    if setFieldIfChanged(m, f[1], f[2]) then dirty = true end
  end
  local tex = type(def) == 'table' and def.texture or nil
  if tex and hasFile(tex) then
    if setFieldIfChanged(m, 'baseColorMap', tex) then dirty = true end
    if setFieldIfChanged(m, 'colorMap', tex) then dirty = true end
    if setFieldIfChanged(m, 'diffuseColor', '1 1 1 1') then dirty = true end
  else
    if setFieldIfChanged(m, 'baseColorMap', '') then dirty = true end
    if setFieldIfChanged(m, 'colorMap', '') then dirty = true end
    if setFieldIfChanged(m, 'diffuseColor', M.FALLBACK_COLOR) then dirty = true end
  end
  local dnm = (type(def) == 'table' and def.detailNormalMap) or M.DEFAULT_DETAIL_NORMAL
  if dnm and hasFile(dnm) then
    if setFieldIfChanged(m, 'detailNormalMap', dnm) then dirty = true end
  else
    if setFieldIfChanged(m, 'detailNormalMap', '') then dirty = true end
  end
  if type(def) == 'table' and def.detailNormalMapStrength then
    if setFieldIfChanged(m, 'detailNormalMapStrength', def.detailNormalMapStrength) then dirty = true end
  end
  if type(def) == 'table' and def.roughnessFactor then
    if setFieldIfChanged(m, 'roughnessFactor', def.roughnessFactor) then dirty = true end
  end
  if dirty and not isNew then
    if type(m.flush) == 'function' then m:flush() end
    if type(m.reload) == 'function' then m:reload() end
  end
  return dirty
end

local function makeMaterial(name, def)
  local existing = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
  local m = existing
  if not m then
    if M.isPooled(name) and M.count >= M.MAX_SLOTS then
      return nil
    end
    if type(createObject) ~= 'function' then return nil end
    m = createObject('Material')
    if not m then return nil end
    m:setField('mapTo', 0, name)
    m.canSave = false
    applyMaterialFields(m, name, def, true)
    m:registerObject(name)
    if type(m.flush) == 'function' then m:flush() end
    if type(m.reload) == 'function' then m:reload() end
  else
    applyMaterialFields(m, name, def, false)
  end
  if not createdMats[name] then
    createdMats[name] = true
    M.count = M.count + 1
  end
  return m
end

local function drainMakeQueue(timer, budgetMs, gov)
  local realized = 0
  while #pendingMake > 0 do
    if realized > 0 and timer and timer() >= budgetMs then break end
    if gov and gov.try and not gov:try('material') then break end
    local item = table.remove(pendingMake, 1)
    pendingMakeSet[item.name] = nil
    local entry = mats[item.name]
    if entry and entry.refs > 0 then
      local t0 = timer and timer() or 0
      makeMaterial(item.name, item.def)
      if gov and gov.charge then gov:charge('material', math.max(0, (timer and timer() or 0) - t0)) end
      realized = realized + 1
    end
  end
  return realized
end

function M.retain(tileKey, roofFaces, gov, keepOnMerge)
  if type(roofFaces) ~= 'table' then return end
  local prevList = byTile[tileKey]
  local prevSet = {}
  if prevList then
    for _, name in ipairs(prevList) do prevSet[name] = true end
  end
  local newList = {}
  local seen = {}
  for name, def in pairs(roofFaces) do
    if type(name) == 'string' and type(def) == 'table' and not seen[name] then
      local pooled = M.isPooled(name)
      local slotNum = tonumber(def.slot) or (pooled and tonumber(name:match('_(%d+)$'))) or nil
      if pooled and not mats[name] and M.count >= M.MAX_SLOTS then
        -- Pool cap enforced at <= 64 Materials
        log('W', 'beamngEarth', 'roofmat: pool cap reached (' .. tostring(M.MAX_SLOTS) .. '), skipping ' .. name)
      else
        seen[name] = true
        newList[#newList + 1] = name
        pendingDel[name] = nil
        local entry = mats[name]
        if not entry then
          entry = { refs = 0, pooled = pooled }
          mats[name] = entry
        end
        if not prevSet[name] then
          entry.refs = entry.refs + 1
        end
        local dnm = def.detailNormalMap or M.DEFAULT_DETAIL_NORMAL
        local dnmStr = def.detailNormalMapStrength ~= nil and tostring(def.detailNormalMapStrength) or nil
        local roughStr = def.roughnessFactor ~= nil and tostring(def.roughnessFactor) or nil
        local changed = (entry.texture ~= def.texture) or (entry.detailNormalMap ~= dnm)
          or (entry.detailNormalMapStrength ~= dnmStr) or (entry.roughnessFactor ~= roughStr)
        entry.texture = def.texture
        entry.detailNormalMap = dnm
        entry.detailNormalMapStrength = dnmStr
        entry.roughnessFactor = roughStr
        entry.slot = slotNum
        entry.slotSerial = tonumber(def.slotSerial) or entry.slotSerial
        entry.session = def.session or session
        entry.def = def
        local liveObj = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
        if changed or not liveObj then
          queueMake(name, def)
        end
      end
    end
  end
  if not keepOnMerge and prevList then
    for _, name in ipairs(prevList) do
      if not seen[name] then
        local entry = mats[name]
        if entry then
          entry.refs = math.max(0, entry.refs - 1)
          if entry.refs == 0 then
            pendingDel[name] = true
          end
        end
      end
    end
  end
  if #newList > 0 then
    byTile[tileKey] = newList
  elseif not keepOnMerge then
    byTile[tileKey] = nil
  end
end

function M.release(tileKey)
  local list = byTile[tileKey]
  if not list then return 0 end
  byTile[tileKey] = nil
  local released = 0
  for _, name in ipairs(list) do
    local entry = mats[name]
    if entry then
      entry.refs = math.max(0, entry.refs - 1)
      if entry.refs == 0 then
        pendingDel[name] = true
        released = released + 1
      end
    end
  end
  return released
end

function M.ensureReady(tileKey, gov, budgetMs)
  local list = byTile[tileKey]
  if not list or #list == 0 then return 0 end
  local timer = makeFrameTimer()
  local budget = budgetMs or M.SLOT_BUDGET_MS
  local unlimited = budget == math.huge
  local realized = 0
  for _, name in ipairs(list) do
    if not unlimited and realized > 0 and timer() >= budget then break end
    local entry = mats[name]
    if entry and entry.refs > 0 then
      local queued = pendingMakeSet[name]
      if queued then
        if not unlimited and gov and gov.try and not gov:try('material') then break end
        pendingMakeSet[name] = nil
        for i = #pendingMake, 1, -1 do
          if pendingMake[i] == queued then
            table.remove(pendingMake, i)
            break
          end
        end
        local t0 = timer()
        makeMaterial(name, queued.def)
        if gov and gov.charge then gov:charge('material', math.max(0, timer() - t0)) end
        realized = realized + 1
      elseif scenetree and type(scenetree.findObject) == 'function' and not scenetree.findObject(name) and entry.def then
        if not unlimited and gov and gov.try and not gov:try('material') then break end
        local t0 = timer()
        makeMaterial(name, entry.def)
        if gov and gov.charge then gov:charge('material', math.max(0, timer() - t0)) end
        realized = realized + 1
      end
    end
  end
  return realized
end

function M.sweep(budgetMs, elapsed, gov)
  local timer = elapsed or makeFrameTimer()
  local budget = math.min(budgetMs or M.FRAME_BUDGET_MS, M.SLOT_BUDGET_MS)
  local deleted = 0
  if next(pendingDel) ~= nil then
    local n = 0
    for name in pairs(pendingDel) do
      n = n + 1
      sweepBuf[n] = name
    end
    for i = n + 1, #sweepBuf do sweepBuf[i] = nil end
    for i = 1, n do
      if deleted > 0 and timer() >= budget then break end
      local name = sweepBuf[i]
      local entry = mats[name]
      if not entry or entry.refs > 0 then
        pendingDel[name] = nil
      elseif entry.pooled then
        pendingDel[name] = nil
        if entry.slot and entry.slotSerial then
          slotsGone[#slotsGone + 1] = { entry.slot, entry.slotSerial, entry.session }
          entry.slotSerial = nil
        end
        deleted = deleted + 1
        if timer() >= budget then break end
      else
        if gov and gov.try and not gov:try('matDelete') then break end
        pendingDel[name] = nil
        mats[name] = nil
        local t0 = timer()
        local m = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
        if m then m:delete() end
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
    drainMakeQueue(timer, budget, gov)
  end
  return deleted
end

function M.step(govOrBudget)
  if #pendingMake == 0 and next(pendingDel) == nil then
    return 0
  end
  local gov = type(govOrBudget) == 'table' and govOrBudget or nil
  local budget = math.min(type(govOrBudget) == 'number' and govOrBudget or M.SLOT_BUDGET_MS, M.SLOT_BUDGET_MS)
  local timer = makeFrameTimer()
  local made = drainMakeQueue(timer, budget, gov)
  if next(pendingDel) ~= nil and (made == 0 or timer() < budget) then
    M.sweep(budget, timer, gov)
  end
  return made
end

function M.takeSlotsGone(sess)
  if #slotsGone == 0 then return {} end
  local out = {}
  local keep = {}
  for _, g in ipairs(slotsGone) do
    if g[3] ~= nil and g[3] == sess then
      out[#out + 1] = { g[1], g[2] }
    else
      keep[#keep + 1] = g
    end
  end
  slotsGone = keep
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
    if (entry.refs > 0 or not entry.pooled) and entry.texture then
      fn(entry.texture)
    end
  end
end

function M.clearAll()
  for name, entry in pairs(mats) do
    if entry.pooled and entry.slot and entry.slotSerial then
      slotsGone[#slotsGone + 1] = { entry.slot, entry.slotSerial, entry.session }
      entry.slotSerial = nil
    end
    local m = scenetree and type(scenetree.findObject) == 'function' and scenetree.findObject(name) or nil
    if m then m:delete() end
  end
  mats, byTile, pendingDel, pendingMake, pendingMakeSet, createdMats, M.count = {}, {}, {}, {}, {}, {}, 0
end

function M.status()
  local active, pooled = 0, 0
  for _, entry in pairs(mats) do
    if entry.refs > 0 then active = active + 1 end
    if entry.pooled then pooled = pooled + 1 end
  end
  return { count = M.count, active = active, pooled = pooled, queued = #pendingMake, maxSlots = M.MAX_SLOTS }
end

return M
