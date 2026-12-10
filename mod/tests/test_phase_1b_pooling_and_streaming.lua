-- luajit mod/tests/test_phase_1b_pooling_and_streaming.lua
-- Phase 1B unit tests:
--   1) deEnhancer.lua: pooled bne_de_slot_* Material recycling (<= 1.0 ms/frame via governor),
--      msg.merge == true non-release, M.count no-underflow, missing-texture reuse, duskMatState clear,
--      frame-budgeted applyBldPbr/restoreBldPbr, dielectric glass PBR, canopy non-glow, def.emissiveMap.
--   2) roads.lua: M._deEnh.step() runs every frame even when #deleteQ > 0, ensureReady() before
--      destreets/deshops spawn, and evictMicroTiles() past 548m releases pooled shapes/materials + slotsGone.
--   3) nightlights.lua: unified dusk/night monotonic glow ramp (no clobber race) & bne_bld_facade 16-24 nits.
--   4) trees.lua: evictAndActivateMicroGrid respects per-item budget and allow(sh) guard.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local clock = 10.0
os.clockhp = function() return clock end

local stepMs = 0.0
HighPerfTimer = function()
  local first = true
  return {
    stopAndReset = function()
      if first then
        first = false
        return 0
      end
      return stepMs
    end,
  }
end

local forestItems = {}
local realCreate = createObject
createObject = function(class)
  local o = realCreate(class)
  if class == 'Forest' then
    local mine = {}
    local fdata = {}
    function fdata:createNewItem(d, m, sc)
      local it = { d = d, m = { p = m.p, e = m.e }, sc = sc }
      forestItems[it] = true
      mine[it] = true
      return it
    end
    function fdata:removeItem(it)
      forestItems[it] = nil
      mine[it] = nil
    end
    function o:getData() return fdata end
    local del = o.delete
    function o:delete()
      for it in pairs(mine) do forestItems[it] = nil end
      if del then del(self) end
    end
  elseif class == 'TSStatic' then
    o.hidden = false
    function o:setHidden(v) self.hidden = v and true or false end
  end
  o.nodes = {}
  function o:insertNodeNoRegen(p, w) self.nodes[#self.nodes + 1] = { p.x, p.y, p.z, w } end
  function o:regenerate() end
  function o:getId() return self.id end
  return o
end
worldEditorCppApi = { createObject = function(class) return createObject(class) end }
Sim = { getDataBlockSet = function() return { addObject = function() end } end }
loadJsonMaterialsFile = function() end
MatrixF = function()
  return {
    setFromEuler = function(self, e) self.e = vec3(e) end,
    setPosition = function(self, p) self.p = vec3(p) end,
    setColumn = function() end,
  }
end

local existing = {}
FS = { fileExists = function(_, p) return existing[p] == true end }

local deEnhancer = require('beamngEarth/deEnhancer')
local nightlights = require('beamngEarth/nightlights')
local governor = require('beamngEarth/governor')
local roads = require('beamngEarth/roads')
local settings = require('beamngEarth/settings')
local trees = require('beamngEarth/trees')

local function makeMat(name)
  local m = createObject('Material')
  m.canSave = false
  m:registerObject(name)
  return m
end

-- ============================================================================
-- 1. deEnhancer: Pooled Material recycling via governor, <= 1.0 ms/frame
-- ============================================================================
deEnhancer.clearAll()
deEnhancer.takeSlotsGone('s1')
nightlights.reset()
deEnhancer.setSession('s1')
existing = {
  ['/temp/beamngEarth/s1/tex_a.dds'] = true,
  ['/temp/beamngEarth/s1/tex_b.dds'] = true,
  ['/temp/beamngEarth/s1/tex_c.dds'] = true,
  ['/temp/beamngEarth/s1/tex_b_e.dds'] = true,
}

T.check(deEnhancer.SLOT_BUDGET_MS == 1.0, 'deEnhancer SLOT_BUDGET_MS <= 1.0 ms')
T.check(deEnhancer.isPooled('bne_de_slot_s1_000') == true, 'isPooled detects bne_de_slot_*')
T.check(deEnhancer.isPooled('bne_de_st_0123456789') == false, 'isPooled false for non-pooled')

-- Retain 2 pooled materials on tile 1
stepMs = 0.0
deEnhancer.retain('1:0_0', {
  bne_de_slot_00s1_000 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false, slot = 0, slotSerial = 10 },
  bne_de_slot_00s1_048 = {
    texture = '/temp/beamngEarth/s1/tex_b.dds',
    emissive = true,
    emissiveMap = '/temp/beamngEarth/s1/tex_b_e.dds',
    nits = 35,
    glowColor = '1 0.94 0.84',
    slot = 48,
    slotSerial = 11,
  },
})
local mSlot0 = scenetree.findObject('bne_de_slot_00s1_000')
local mSlot48 = scenetree.findObject('bne_de_slot_00s1_048')
T.check(mSlot0 ~= nil and mSlot48 ~= nil, 'pooled slot Materials created')
T.check(#deEnhancer.slotsHeld('s1') == 2, 'slotsHeld reports 2 active DE slots')
T.check(deEnhancer.count == 2, 'M.count tracks 2 live Materials')

-- Release & sweep pooled materials: NOT deleted from scenetree, deSlotsGone emitted
deEnhancer.release('1:0_0')
T.check(#deEnhancer.slotsHeld('s1') == 2, 'slotsHeld retains slots until sweep emits slotsGone')
deEnhancer.sweep()
T.check(scenetree.findObject('bne_de_slot_00s1_000') == mSlot0, 'pooled slot Material stays alive in scenetree after sweep')
T.check(scenetree.findObject('bne_de_slot_00s1_048') == mSlot48, 'pooled emissive slot Material stays alive after sweep')
T.check(deEnhancer.count == 2, 'M.count stays 2 for recycled pool')
local gone1 = deEnhancer.takeSlotsGone('s1')
T.check(#gone1 == 2, 'takeSlotsGone emits both released DE slots')
T.check(#deEnhancer.slotsHeld('s1') == 0, 'slotsHeld empty after slotsGone reported')

-- Recycle pooled slot 0 with a new texture via governor & <= 1.0 ms/frame slicing
stepMs = 0.6
local gov = governor.new({ clock = function() return clock * 1000 end })
gov:beginFrame(true, 16)
gov.tokens = 10
gov.b = 10
deEnhancer.retain('1:1_0', {
  bne_de_slot_00s1_000 = { texture = '/temp/beamngEarth/s1/tex_c.dds', emissive = false, slot = 0, slotSerial = 20 },
  bne_de_slot_00s1_048 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false, slot = 48, slotSerial = 21 },
}, 0.1) -- tiny budget so at least 1 stays queued for step(gov)
T.check(deEnhancer.status().queued == 1, 'one pooled rebind queued for governor-paced step')
local retexCallsBefore = gov.stats.units
deEnhancer.step(gov)
T.check(gov.stats.units > retexCallsBefore, 'step(gov) charges material/retex unit through governor')
T.check(mSlot0:getField('colorMap', 0) == '/temp/beamngEarth/s1/tex_c.dds', 'recycled slot 0 rebound to tex_c')
T.check(mSlot48:getField('emissiveMap', 0) == '', 'recycled slot 48 clears stale emissiveMap when reused non-emissive')
T.check(scenetree.findObject('bne_de_slot_00s1_000') == mSlot0 and deEnhancer.count == 2, 'same Material objects reused without delete')

-- ============================================================================
-- 2. Bug fixes: merge=true, M.count underflow, missing-texture reuse, duskMatState, PBR
-- ============================================================================
deEnhancer.clearAll()
deEnhancer.takeSlotsGone('s1')

-- 2a. msg.merge == true must NOT prematurely release existing retained materials on same tile
deEnhancer.retain('1:2_0', {
  bne_de_slot_00s1_000 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false, slot = 0, slotSerial = 30 },
})
deEnhancer.retain('1:2_0', {
  bne_de_slot_00s1_048 = { texture = '/temp/beamngEarth/s1/tex_b.dds', emissive = false, slot = 48, slotSerial = 31 },
}, nil, true)
deEnhancer.sweep()
T.check(#deEnhancer.takeSlotsGone('s1') == 0, 'merge=true keeps slot 0 active (no premature release)')
T.check(#deEnhancer.slotsHeld('s1') == 2, 'merge=true holds both slot 0 and slot 48')

-- 2b. M.count must NEVER underflow if queued materials are released & swept before creation
deEnhancer.clearAll()
deEnhancer.takeSlotsGone('s1')
stepMs = 0.0
deEnhancer.retain('1:3_0', {
  bne_de_st_live = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false },
})
T.check(deEnhancer.count == 1, '1 live material created')
stepMs = 10.0
deEnhancer.retain('1:4_0', {
  bne_de_st_queued1 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false },
  bne_de_st_queued2 = { texture = '/temp/beamngEarth/s1/tex_b.dds', emissive = false },
}, 0.0) -- force remaining items queued? Note drainMakeQueue runs 1st item; check with empty budget=0 after 1st:
-- Queue with gov blocking or verify M.count after release+sweep
deEnhancer.release('1:4_0')
deEnhancer.sweep()
T.check(deEnhancer.count == 1, 'M.count stays 1 (no underflow from uncreated queued items)')
deEnhancer.clearAll()

-- 2c. Missing-texture reuse: fallback sets FALLBACK_COLOR; reusing with valid texture resets diffuseColor='1 1 1 1'
stepMs = 0.0
deEnhancer.retain('1:5_0', {
  bne_de_slot_00s1_001 = { texture = '/temp/beamngEarth/s1/missing.dds', emissive = false, slot = 1, slotSerial = 40 },
})
local mMiss = scenetree.findObject('bne_de_slot_00s1_001')
T.check(mMiss:getField('diffuseColor', 0) == deEnhancer.FALLBACK_COLOR, 'missing texture applies FALLBACK_COLOR')
deEnhancer.release('1:5_0')
deEnhancer.sweep()
deEnhancer.retain('1:6_0', {
  bne_de_slot_00s1_001 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false, slot = 1, slotSerial = 41 },
})
T.check(mMiss:getField('diffuseColor', 0) == '1 1 1 1', 'valid texture reuse clears FALLBACK_COLOR on diffuseColor')
T.check(mMiss:getField('colorMap', 0) == '/temp/beamngEarth/s1/tex_a.dds', 'valid texture reuse sets colorMap')
-- And reusing valid Material with missing texture clears stale texture fields
deEnhancer.release('1:6_0')
deEnhancer.sweep()
deEnhancer.retain('1:7_0', {
  bne_de_slot_00s1_001 = { texture = '/temp/beamngEarth/s1/missing2.dds', emissive = false, slot = 1, slotSerial = 42 },
})
T.check(mMiss:getField('colorMap', 0) == '' and mMiss:getField('diffuseColor', 0) == deEnhancer.FALLBACK_COLOR,
  'missing texture reuse clears stale colorMap and restores FALLBACK_COLOR')

-- 2d. def.emissiveMap required (never binds diffuse tex when emissiveMap is absent)
deEnhancer.clearAll()
deEnhancer.retain('1:8_0', {
  bne_de_sh_nomap = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = true, nits = 35 },
})
local mNoMap = scenetree.findObject('bne_de_sh_nomap')
T.check(mNoMap:getField('emissiveMap', 0) == nil or mNoMap:getField('emissiveMap', 0) == '',
  'emissive=true without def.emissiveMap never binds diffuse tex as emissiveMap')
T.check(nightlights.DYNAMIC.bne_de_sh_nomap == nil, 'emissive=true without emissiveMap does not register unmasked glow')

-- 2e. Glass dielectric PBR + frame-budgeted applyBldPbr / restoreBldPbr + duskMatState clear
deEnhancer.clearAll()
local mShop = makeMat('bne_bld_shop')
local mOffice = makeMat('bne_bld_office')
local mLobby = makeMat('bne_bld_lobby')
local mFacade = makeMat('bne_bld_facade')
local mPanel = makeMat('bne_bld_panel')
settings.set('expDeStreetImmersion', true)

stepMs = 0.6 -- with SLOT_BUDGET_MS = 1.0, each call processes 2 materials at most
deEnhancer.retain('1:9_0', {
  bne_de_slot_00s1_048 = {
    texture = '/temp/beamngEarth/s1/tex_b.dds',
    emissive = true,
    emissiveMap = '/temp/beamngEarth/s1/tex_b_e.dds',
    nits = 35,
    slot = 48,
    slotSerial = 50,
  },
})
T.check(deEnhancer.status().pbrActive == false, 'applyBldPbr slices across frames within 1.0 ms budget')
for _ = 1, 6 do deEnhancer.step() end
T.check(deEnhancer.status().pbrActive == true, 'applyBldPbr finishes across step() frames')
for _, gm in ipairs({ mShop, mOffice, mLobby }) do
  T.check(gm:getField('metallicFactor', 0) == '0.0', gm.name .. ' uses dielectric metallicFactor=0.0')
  T.check(gm:getField('clearCoatFactor', 0) == '0.75', gm.name .. ' uses clearCoatFactor=0.75')
end

-- duskMatState cleared on release so recycled slot re-applies dusk glow
core_environment = {
  getLightState = function() return { isNight = false } end,
  getTimeOfDay = function() return { time = 0.24 } end,
}
clock = clock + 2.0
deEnhancer.syncDuskGlow(false, true)
local mRec = scenetree.findObject('bne_de_slot_00s1_048')
T.check(mRec:getField('emissiveFactor', 0) == deEnhancer.DUSK_GLOW_COLOR, 'dusk glow applied before release')
deEnhancer.release('1:9_0')
deEnhancer.sweep()
deEnhancer.retain('1:10_0', {
  bne_de_slot_00s1_048 = {
    texture = '/temp/beamngEarth/s1/tex_b.dds',
    emissive = true,
    emissiveMap = '/temp/beamngEarth/s1/tex_b_e.dds',
    nits = 35,
    slot = 48,
    slotSerial = 51,
  },
})
T.check(mRec:getField('emissiveFactor', 0) == '0 0 0', 'rebind resets dusk emissiveFactor')
clock = clock + 2.0
deEnhancer.syncDuskGlow(false, true)
T.check(mRec:getField('emissiveFactor', 0) == deEnhancer.DUSK_GLOW_COLOR, 'duskMatState cleared on release so recycled slot re-applies dusk glow')

-- ============================================================================
-- 3. roads.lua: step() not gated on #deleteQ == 0, ensureReady, evictMicroTiles() > 548m
-- ============================================================================
stepMs = 0.0
deEnhancer.clearAll()
deEnhancer.takeSlotsGone('s1')
roads.clear()
roads.setSession('s1')
settings.set('expDeStreetImmersion', true)
local json = dofile(dir .. '/minijson.lua')
local prevReadFile, prevJsonDecode = rawget(_G, 'readFile'), rawget(_G, 'jsonDecode')
local files = {
  ['/t/de_1.json'] = json.encode({
    v = 1,
    chunks = {},
    destreets = { shape = '/temp/beamngEarth/s1/slot_00007.cdae', pos = { 0, 0, 0 } },
    deFaces = {
      bne_de_slot_00s1_000 = { texture = '/temp/beamngEarth/s1/tex_a.dds', emissive = false, slot = 0, slotSerial = 60 },
    },
  }),
  ['/t/de_2.json'] = json.encode({
    v = 1,
    chunks = {},
    deshops = { shape = '/temp/beamngEarth/s1/slot_00008.cdae', pos = { 0, 0, 0 } },
    deFaces = {
      bne_de_slot_00s1_048 = {
        texture = '/temp/beamngEarth/s1/tex_b.dds',
        emissive = true,
        emissiveMap = '/temp/beamngEarth/s1/tex_b_e.dds',
        nits = 35,
        slot = 48,
        slotSerial = 61,
      },
    },
  }),
}
_G.readFile = function(p) return files[p] or (prevReadFile and prevReadFile(p) or nil) end
_G.jsonDecode = json.decode

-- Populate tile 0_0 (destreets) and tile 1_0 (deshops)
roads.onTile({
  anchorId = 1,
  key = '0_0',
  path = '/t/de_1.json',
  n = 0,
  slots = { destreets = { '/temp/beamngEarth/s1/slot_00007.cdae', 70 } },
}, 1)
-- Force material creation slice so ensureReady must realize bne_de_slot_00s1_048 before spawn
stepMs = 10.0
roads.onTile({
  anchorId = 1,
  key = '1_0',
  path = '/t/de_2.json',
  n = 0,
  slots = { deshops = { '/temp/beamngEarth/s1/slot_00008.cdae', 71 } },
}, 1)
stepMs = 0.0

local gov2 = governor.new({ clock = function() return clock * 1000 end })
gov2:beginFrame(true, 16)
gov2.tokens = 50
gov2.b = 50
roads.update(gov2, 1, { x = 128, y = 128, z = 0 })
T.check(scenetree.findObject('bne_de_slot_00s1_048') ~= nil, 'ensureReady created material before deshops TSStatic spawned')

-- Move > 548m away -> evictMicroTiles deletes destreets/deshops + drops pooled slots + notifies deEnhancer
roads.registerMicroTile('1:0_0', 128, 128, 128)
roads.registerMicroTile('1:1_0', 384, 128, 128)
local ev, _ = roads.evictMicroTiles(2000, 128)
T.check(ev == 2, 'evictMicroTiles evicted both tiles beyond 548 m')
-- Run update steps to drain deleteQ & step deEnhancer
for _ = 1, 5 do
  gov2:beginFrame(true, 16)
  gov2.tokens = 50
  gov2.b = 50
  roads.update(gov2, 1, { x = 2000, y = 128, z = 0 })
end
local shapeGone = roads.takeSlotsGone('s1')
local matGone = roads.takeDeSlotsGone('s1')
T.check(#shapeGone == 2, 'evictMicroTiles released both pooled shape slots via slotsGone: ' .. #shapeGone)
T.check(matGone ~= nil and #matGone == 2, 'evictMicroTiles released both pooled DE material slots via deSlotsGone')

_G.readFile = prevReadFile
_G.jsonDecode = prevJsonDecode
roads.clear()
deEnhancer.clearAll()

-- ============================================================================
-- 4. nightlights.lua: unified dusk/night monotonic glow ramp & facade 16-24 nits
-- ============================================================================
nightlights.reset()
local mFacNL = makeMat('bne_bld_facade')
local mShopNL = makeMat('bne_bld_shop')
local facNits = nightlights.MATERIALS.bne_bld_facade[2]
T.check(facNits >= 16 and facNits <= 24, 'bne_bld_facade night nits calibrated in 16..24: ' .. tostring(facNits))

-- Monotonic ramp across daytime -> early dusk -> late dusk -> night (no clobber to 0 during dusk!)
local prevNits = -1
local elevs = { 20.0, 4.0, 0.0, -3.0, -10.0 }
for idx, elev in ipairs(elevs) do
  local isN = (elev <= -6.0)
  core_environment = {
    getLightState = function() return { isNight = isN } end,
    getTimeOfDay = function() return { time = isN and 0.5 or 0.24, elevation = elev } end,
  }
  clock = clock + nightlights.CHECK_S + 0.2
  nightlights.update()
  local cur = tonumber(mFacNL:getField('emissiveIntensityNits', 0))
  local effective = (cur == -1) and 0 or cur
  T.check(effective >= prevNits, 'nightlights glow ramp monotonic at step ' .. idx .. ' (' .. prevNits .. ' -> ' .. effective .. ')')
  if elev == 0.0 then
    T.check(effective > 0 and effective < facNits, 'dusk glow stays lit (no clobber race to 0): ' .. effective)
  elseif elev == -10.0 then
    T.check(effective == facNits, 'full night reaches calibrated facade nits: ' .. effective)
  end
  prevNits = effective
end
nightlights.reset()

-- ============================================================================
-- 5. trees.lua: evictAndActivateMicroGrid respects per-item budget and allow(sh)
-- ============================================================================
trees.clear()
trees.EVERY_N = 1
trees.PER_FRAME = 2
trees.SHAPE_ITEMS_PER_FRAME = 10000
trees.NEW_SHAPES_PER_FRAME = 100
trees.FORESTS_PER_FRAME = 10

-- Spawn 6 fence items on tile p0_0
local rows = {}
for i = 1, 6 do
  rows[#rows + 1] = { 0, 100 + i * 2, 100, 0, 0, 1, 1.5, 0.0 }
end
trees.onRows(1, 'p0_0', rows, { 'fence' })
-- Use large budget to spawn all 6 initially
trees.PER_FRAME = 100
trees.update(1, { x = 100, y = 100, z = 0 })
T.check(trees.microGridStats().evicted == 0, 'tile active inside 420 m')

-- Now cap per-frame item budget to 2 and move > 420 m away: eviction must slice across passes
trees.PER_FRAME = 2
trees.update(1, { x = 1000, y = 100, z = 0 }, nil, 10.0, false, false)
T.check(trees.microGridStats().evicted == 0, 'item budget slices micro-tile eviction across frames before releasing Forest')
for _ = 1, 5 do
  trees.update(1, { x = 1000, y = 100, z = 0 }, nil, 10.0, false, false)
end
T.check(trees.microGridStats().evicted == 1, 'sliced micro-tile eviction finishes cleanly across subsequent passes')

-- Also verify allow(sh) guard in evictAndActivateMicroGrid defers a second shape past SHAPE_ITEMS_PER_FRAME
trees.clear()
trees.EVERY_N = 1
trees.PER_FRAME = 100
trees.SHAPE_ITEMS_PER_FRAME = 2
trees.NEW_SHAPES_PER_FRAME = 100
trees.FORESTS_PER_FRAME = 10
trees.onRows(1, 'p0_0', {
  { 0, 120, 120, 0, 0, 1, 1.5, 0.0 },
  { 0, 122, 120, 0, 0, 1, 1.5, 0.0 },
  { 0, 124, 120, 0, 0, 1, 1.5, 0.0 },
  { 1, 126, 120, 0, 0, 1, 1.0, 0.0 },
}, { 'fence', 'bench' })
trees.SHAPE_ITEMS_PER_FRAME = 10000
local madeBefore = trees.made
trees.update(1, { x = 120, y = 120, z = 0 })
T.check(trees.microGridStats().evicted == 0 and (trees.made - madeBefore) == 4, 'two-shape micro tile spawned 4 items inside 420 m')
trees.SHAPE_ITEMS_PER_FRAME = 2
trees.update(1, { x = 1000, y = 120, z = 0 }, nil, 10.0, false, false)
T.check(trees.microGridStats().evicted == 0, 'allow(sh) defers second shape past SHAPE_ITEMS_PER_FRAME during micro-tile eviction')
trees.update(1, { x = 1000, y = 120, z = 0 }, nil, 10.0, false, false)
T.check(trees.microGridStats().evicted == 1, 'second pass finishes micro-tile eviction once shape budget resets')

HighPerfTimer = nil
trees.clear()
T.done('test_phase_1b_pooling_and_streaming')
