-- luajit mod/tests/test_phase_e3_frame_budget.lua
-- Verifies HighPerfTimer-based <= 1.5 ms/frame budget slicing in deEnhancer, nightlights, and trees.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local clock = 10.0
os.clockhp = function() return clock end

-- Mock HighPerfTimer: each stopAndReset() advances by `stepMs` after the initial reset.
local stepMs = 0.6
local hpCalls = 0
HighPerfTimer = function()
  local first = true
  return {
    stopAndReset = function()
      hpCalls = hpCalls + 1
      if first then
        first = false
        return 0
      end
      return stepMs
    end,
  }
end

FS = { fileExists = function() return true end }
local realCreate = createObject
createObject = function(class)
  local o = realCreate(class)
  if class == 'Forest' then
    local fdata = {}
    function fdata:createNewItem(d, m, sc) return { d = d, m = m, sc = sc } end
    function fdata:removeItem() end
    function o:getData() return fdata end
  end
  function o:getId() return self.id end
  return o
end
worldEditorCppApi = { createObject = function(class) return createObject(class) end }
Sim = { getDataBlockSet = function() return { addObject = function() end } end }
MatrixF = function()
  return {
    setFromEuler = function(self, e) self.e = vec3(e) end,
    setPosition = function(self, p) self.p = vec3(p) end,
    setColumn = function() end,
  }
end

local nightlights = require('beamngEarth/nightlights')
local deEnhancer = require('beamngEarth/deEnhancer')
local trees = require('beamngEarth/trees')

-- 1. deEnhancer.retain() slices dense town material creation to <= 1.5 ms/frame
deEnhancer.clearAll()
nightlights.reset()

T.check(deEnhancer.FRAME_BUDGET_MS == 1.5, 'deEnhancer FRAME_BUDGET_MS is 1.5')

local denseFaces = {}
for i = 1, 8 do
  denseFaces['bne_de_sh_dense_' .. i] = {
    texture = '/temp/beamngEarth/s1/de_sh_' .. i .. '.dds',
    emissive = true,
    nits = 35,
    glowColor = '1 0.94 0.84',
  }
end

local madeFrame1 = deEnhancer.retain('0:50_50', denseFaces)
local st1 = deEnhancer.status()
T.check(madeFrame1 > 0 and madeFrame1 < 8, 'retain slices dense tile within 1.5 ms budget (made=' .. madeFrame1 .. ')')
T.check(st1.count == madeFrame1 and st1.queued == (8 - madeFrame1), 'remaining materials stay queued in pendingMake')

local frames = 1
while deEnhancer.status().queued > 0 and frames < 20 do
  deEnhancer.step()
  frames = frames + 1
end
T.check(deEnhancer.status().count == 8 and deEnhancer.status().queued == 0, 'step() drains all 8 queued materials across frames')
T.check(frames >= 3, 'dense tile activation spread across >= 3 frames (frames=' .. frames .. ')')

-- 2. deEnhancer.sweep() slices material deletion to <= 1.5 ms/frame
local queuedDel = deEnhancer.release('0:50_50')
T.check(queuedDel == 8, 'release queues all 8 materials for sweep')
local delFrame1 = deEnhancer.sweep()
T.check(delFrame1 > 0 and delFrame1 < 8, 'sweep slices deletions within 1.5 ms budget (deleted=' .. delFrame1 .. ')')
local totalDeleted = delFrame1
local sweepFrames = 1
while deEnhancer.status().count > 0 and sweepFrames < 20 do
  totalDeleted = totalDeleted + deEnhancer.sweep()
  sweepFrames = sweepFrames + 1
end
T.check(totalDeleted == 8 and deEnhancer.status().count == 0, 'sweep drains all 8 deletions across frames')
T.check(sweepFrames >= 3, 'deletions spread across >= 3 frames (frames=' .. sweepFrames .. ')')

deEnhancer.clearAll()

-- 3. nightlights.update() slices dynamic material apply() across frames when HighPerfTimer > 1.5 ms
nightlights.reset()
T.check(nightlights.FRAME_BUDGET_MS == 1.5, 'nightlights FRAME_BUDGET_MS is 1.5')

for i = 1, 8 do
  local name = 'bne_dyn_budget_' .. i
  local m = S.newObject('Material')
  m:registerObject(name)
  nightlights.addDynamic(name, '1 0.94 0.84', 35)
end

core_environment = {
  getLightState = function() return { isNight = true } end,
  getTimeOfDay = function() return { time = 0.5 } end,
}

local reloadsBefore = S.calls.reload_Material or 0
clock = clock + nightlights.CHECK_S + 0.1
nightlights.update()
local reloadsFrame1 = (S.calls.reload_Material or 0) - reloadsBefore
T.check(reloadsFrame1 > 0 and reloadsFrame1 < 8, 'nightlights apply() stops at 1.5 ms budget (reloads=' .. reloadsFrame1 .. ')')
T.check(nightlights.night == nil, 'nightlights.night stays nil until sliced apply completes')

-- Subsequent frames resume pending apply without waiting CHECK_S
local nlFrames = 1
while nightlights.night ~= true and nlFrames < 20 do
  nightlights.update()
  nlFrames = nlFrames + 1
end
T.check(nightlights.night == true, 'nightlights completes apply across subsequent frames')
T.check(nlFrames >= 3, 'nightlights apply spread across >= 3 frames (frames=' .. nlFrames .. ')')

-- 4. nightlights stepLights() slices SpotLight creation & placement within 1.5 ms/frame
nightlights.reset()
stepMs = 0.8
nightlights.LIGHTS_MAX = 4
nightlights.MAKE_PER_STEP = 4
core_camera = {
  getPosition = function() return vec3(0, 0, 0) end,
  getForward = function() return vec3(1, 0, 0) end,
}
nightlights.onRows('1:0_0', {
  { 0, 10, 0, 8, 0 },
  { 0, 20, 0, 8, 0 },
  { 0, 30, 0, 8, 0 },
  { 0, 40, 0, 8, 0 },
}, { 'lamplens' })

clock = clock + nightlights.CHECK_S + 1.0
nightlights.update()
T.check(nightlights.status().lights < 4, 'stepLights slices SpotLight creation within 1.5 ms (lights=' .. nightlights.status().lights .. ')')
for _ = 1, 10 do nightlights.update() end
T.check(nightlights.status().lights == 4, 'stepLights finishes creating all 4 lights across subsequent frames')

nightlights.reset()

-- 5. trees.lua microGrid reactivation respects 1.5 ms budget and preserves 420 m culling
trees.clear()
trees.EVERY_N = 1
T.check(trees.MAX_MICRO_PROP_M == 420, 'trees preserves 420 m MAX_MICRO_PROP_M')
T.check(trees.MICRO_ACTIVATE_BUDGET_MS == 1.5, 'trees MICRO_ACTIVATE_BUDGET_MS is 1.5')

stepMs = 0.6
local nearKeys = { 'p0_0', 'p0_1', 'p1_0', 'p1_1', 'p-1_0', 'p-1_1' }
for _, key in ipairs(nearKeys) do
  local tx, ty = key:match('^p(%-?%d+)_(%-?%d+)$')
  local ix, iy = tonumber(tx) * 256 + 128, tonumber(ty) * 256 + 128
  trees.onRows(1, key, {
    { 0, ix, iy, 0, 0, 1, 1.5, 0.0 },
  }, { 'fence' })
end

-- First move far away (> 420 m) to evict all 6 microOnly tiles into microGrid
trees.evictMicroProps(5000, 0)
T.check(trees.microGridStats().evicted == 6, 'all 6 microOnly tiles evicted beyond 420 m')

-- Enter town at (0, 0) via trees.update() with HighPerfTimer advancing 0.6 ms per check
trees.update(1, { x = 0, y = 0, z = 0, vx = 30, vy = 0, speed = 30 }, nil, 1.5, false, false)
local after1 = trees.microGridStats().evicted
T.check(after1 > 0 and after1 < 6, 'trees.update slices microGrid reactivation within 1.5 ms (still evicted=' .. after1 .. ')')

-- Subsequent frames finish reactivating all 6 tiles
for _ = 1, 10 do
  trees.update(1, { x = 0, y = 0, z = 0, vx = 30, vy = 0, speed = 30 }, nil, 1.5, false, false)
end
T.check(trees.microGridStats().evicted == 0, 'all 6 microOnly tiles reactivated across subsequent frames')

-- Restore clean globals
HighPerfTimer = nil
T.done('test_phase_e3_frame_budget')
