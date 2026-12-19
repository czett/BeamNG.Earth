-- luajit mod/tests/test_vanilla_props.lua
local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

-- Mock FS:fileExists so we can test graceful skipping of missing vanilla meshes
local existingFiles = {
  ['/levels/italy/art/shapes/buildings/italy_clutter_metalbench.DAE'] = true,
  ['/levels/west_coast_usa/art/shapes/objects/hydrant1.dae'] = true,
}
FS = {
  fileExists = function(_, p) return existingFiles[p] == true end,
}

-- Extend stub createObject for Forest / TSForestItemData
local realCreate = createObject
local createdTypes = {}
local createdItems = 0
local removedItems = 0
createObject = function(class)
  local o = realCreate(class)
  if class == 'TSForestItemData' then
    o.fields = {}
    function o:setField(k, idx, v) self.fields[k] = v end
    createdTypes[#createdTypes + 1] = o
  elseif class == 'Forest' then
    o.items = {}
    o.nextItem = 1
    function o:getData() return self end
    function o:createNewItem(data, mat, sc)
      local id = self.nextItem
      self.nextItem = id + 1
      self.items[id] = { data = data, mat = mat, scale = sc }
      createdItems = createdItems + 1
      return id
    end
    function o:removeItem(id)
      if self.items[id] then
        self.items[id] = nil
        removedItems = removedItems + 1
      end
    end
    function o:setPosRot() end
  end
  return o
end

local vp = require('beamngEarth/vanillaProps')

-- 1. Missing asset silently skipped via FS:fileExists
local missingType = vp.ensureType('/levels/italy/art/shapes/buildings/DOES_NOT_EXIST.dae')
T.check(missingType == nil, 'missing vanilla prop returns nil')
T.check(vp.status().skipped == 1 and vp.status().errors == 0, 'missing asset increments skipped, not errors')

-- 2. Existing asset registered as non-collidable TSForestItemData
local benchType = vp.ensureType('/levels/italy/art/shapes/buildings/italy_clutter_metalbench.DAE')
T.check(benchType ~= nil, 'existing vanilla prop registered')
T.check(benchType.fields.collidable == '0', 'vanilla prop collidable=0')
T.check(benchType.fields.collisionType == 'None', 'vanilla prop collisionType=None')
T.check(benchType.fields.shapeFile == '/levels/italy/art/shapes/buildings/italy_clutter_metalbench.DAE', 'shapeFile set')

-- 3. Mixed valid/missing rows create only valid Forest items
local made = vp.onRows('1:0_0', {
  { shape = '/levels/italy/art/shapes/buildings/italy_clutter_metalbench.DAE', x = 10, y = 20, z = 1, yaw = 0.5, scale = 1.0 },
  { shape = '/levels/italy/art/shapes/buildings/MISSING.dae', x = 15, y = 25, z = 1, yaw = 0.0, scale = 1.0 },
  { shape = '/levels/west_coast_usa/art/shapes/objects/hydrant1.dae', x = 30, y = 40, z = 2, yaw = 1.0, scale = 1.0 },
})
T.check(made == 2 and vp.status().items == 2 and vp.status().tiles == 1, 'onRows creates only existing props in Forest')

-- 4. dropKey cleans up all Forest items and returns Forest to pool
T.check(vp.dropKey('1:0_0') == true, 'dropKey returns true for active tile')
T.check(removedItems == 2 and vp.status().items == 0 and vp.status().tiles == 0 and vp.status().pool == 1,
  'dropKey removes Forest items and pools Forest')

-- 5. Dropping unknown tile is safe no-op
T.check(vp.dropKey('1:9_9') == false, 'dropKey returns false for unknown tile')

-- 6. Re-adding reuses pooled Forest without creating a second Forest
local beforeForests = 0
for _, o in pairs(S.objects) do if o.class == 'Forest' then beforeForests = beforeForests + 1 end end
vp.onRows('1:0_1', {
  { shape = '/levels/west_coast_usa/art/shapes/objects/hydrant1.dae', x = 5, y = 5, z = 0, yaw = 0, scale = 1 },
})
local afterForests = 0
for _, o in pairs(S.objects) do if o.class == 'Forest' then afterForests = afterForests + 1 end end
T.check(afterForests == beforeForests and vp.status().pool == 0, 'pooled Forest reused')
vp.clear()
T.check(vp.status().items == 0 and vp.status().tiles == 0, 'clear removes all tiles')

T.done()
