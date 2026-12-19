-- GPU-instanced Vanilla BeamNG street/roadside props via Forest (TSForestItemData).
-- Zero per-prop TSStatic objects. Every shapeFile is guarded by FS:fileExists at
-- registration time so a moved/missing vanilla asset silently skips instead of
-- showing orange "NO MESH" boxes. All props are non-collidable (collisionType="None",
-- collidable="0") so vehicles never hit invisible hitbox traps.
local M = {}

local types = {}       -- shapeFile -> TSForestItemData (or false if missing/skipped)
local tiles = {}       -- tileKey -> { forestId = id, items = { {fd = fd, it = it}, ... } }
local pool = {}        -- reusable empty Forest object IDs
local forestCount = 0

M.FOREST_NAME = 'bngEarthVanillaProps'
M.made, M.removed, M.skipped, M.errors = 0, 0, 0, 0

local function fileExists(path)
  if type(path) ~= 'string' or path == '' then return false end
  if FS and type(FS.fileExists) == 'function' then
    local ok, exists = pcall(FS.fileExists, FS, path)
    if ok then return exists == true end
  end
  return false
end

function M.typeName(shapeFile)
  return 'bngEarthVProp_' .. tostring(shapeFile):gsub('[^%w]', '_')
end

-- Register (once) a non-collidable TSForestItemData for shapeFile.
-- Returns nil if FS:fileExists(shapeFile) is false (silently skips missing assets).
function M.ensureType(shapeFile)
  if type(shapeFile) ~= 'string' or shapeFile == '' then return nil end
  local cached = types[shapeFile]
  if cached == false then return nil end
  if cached then return cached end

  if not fileExists(shapeFile) then
    types[shapeFile] = false
    M.skipped = M.skipped + 1
    return nil
  end

  local name = M.typeName(shapeFile)
  local d = scenetree and scenetree.findObject and scenetree.findObject(name)
  if not d then
    d = (worldEditorCppApi and worldEditorCppApi.createObject) and worldEditorCppApi.createObject('TSForestItemData')
      or (createObject and createObject('TSForestItemData'))
    if not d then
      types[shapeFile] = false
      M.errors = M.errors + 1
      return nil
    end
    d:setField('shapeFile', 0, shapeFile)
    d:setField('collidable', 0, '0')
    d:setField('collisionType', 0, 'None')
    d:setField('windScale', 0, '0')
    d:setField('branchAmp', 0, '0')
    d:setField('detailAmp', 0, '0')
    if d.registerObject then d:registerObject(name) end
    if Sim and Sim.getDataBlockSet then Sim.getDataBlockSet():addObject(d) end
  end
  types[shapeFile] = d
  return d
end

local function acquireForest()
  local f
  while not f and #pool > 0 do
    local id = table.remove(pool)
    f = scenetree and scenetree.findObjectById and scenetree.findObjectById(id)
    if f and f.setPosRot then f:setPosRot(0, 0, 0, 0, 0, 0, 1) end
  end
  if not f then
    if not createObject then return nil end
    forestCount = forestCount + 1
    f = createObject('Forest')
    if not f then return nil end
    if f.registerObject then f:registerObject(M.FOREST_NAME .. '_' .. tostring(forestCount)) end
    if scenetree and scenetree.MissionGroup and scenetree.MissionGroup.addObject then
      scenetree.MissionGroup:addObject(f)
    end
  end
  return f
end

local function getForestData(f)
  if not f then return nil end
  if f.getData then
    local ok, fd = pcall(f.getData, f)
    if ok and fd then return fd end
  end
  return f
end

local function makeMatrix(x, y, z, yaw)
  local m
  if MatrixF then
    m = MatrixF(true)
    if vec3 and m.setFromEuler then
      local v = vec3(0, 0, yaw or 0)
      m:setFromEuler(v)
    end
    if vec3 and m.setPosition then
      m:setPosition(vec3(x, y, z))
    end
    return m
  end
  return { x = x, y = y, z = z, yaw = yaw or 0 }
end

function M.dropKey(key)
  local t = tiles[key]
  if not t then return false end
  local f = t.forestId and scenetree and scenetree.findObjectById and scenetree.findObjectById(t.forestId)
  local fd = getForestData(f)
  for i = #t.items, 1, -1 do
    local rec = t.items[i]
    if fd and fd.removeItem then
      pcall(fd.removeItem, fd, rec.it)
    end
    M.removed = M.removed + 1
  end
  if t.forestId then
    pool[#pool + 1] = t.forestId
  end
  tiles[key] = nil
  return true
end

function M.onRows(key, rows)
  if tiles[key] then M.dropKey(key) end
  if type(rows) ~= 'table' or #rows == 0 then return 0 end

  local f, fd
  local made = {}
  for _, r in ipairs(rows) do
    local shape = r.shape or r[1]
    local d = M.ensureType(shape)
    if d then
      if not f then
        f = acquireForest()
        fd = getForestData(f)
        if not f or not fd then return 0 end
      end
      local x = tonumber(r.x or r[2]) or 0
      local y = tonumber(r.y or r[3]) or 0
      local z = tonumber(r.z or r[4]) or 0
      local yaw = tonumber(r.yaw or r[5]) or 0
      local sc = tonumber(r.scale or r[6]) or 1.0
      local m = makeMatrix(x, y, z, yaw)
      local ok, it = pcall(fd.createNewItem, fd, d, m, sc)
      if ok and it ~= nil then
        made[#made + 1] = { it = it }
        M.made = M.made + 1
      else
        M.errors = M.errors + 1
      end
    end
  end

  if #made > 0 then
    tiles[key] = { forestId = f and f.getID and f:getID() or nil, items = made }
  elseif f and f.getID then
    pool[#pool + 1] = f:getID()
  end
  return #made
end

function M.clear()
  local keys = {}
  for k in pairs(tiles) do keys[#keys + 1] = k end
  for _, k in ipairs(keys) do M.dropKey(k) end
end

function M.resetTypes()
  types = {}
end

function M.status()
  local tileCount, itemCount = 0, 0
  for _, t in pairs(tiles) do
    tileCount = tileCount + 1
    itemCount = itemCount + #t.items
  end
  return {
    tiles = tileCount,
    items = itemCount,
    pool = #pool,
    made = M.made,
    removed = M.removed,
    skipped = M.skipped,
    errors = M.errors,
  }
end

return M
