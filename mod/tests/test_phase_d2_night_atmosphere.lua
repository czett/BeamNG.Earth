-- luajit mod/tests/test_phase_d2_night_atmosphere.lua
-- Phase D2: Night & Dusk Atmosphere unit tests:
--   1) Proximity street lamps (<= 24 active SpotLights within 220 m, warm-white downward, rural dark)
--   2) 420 m microGrid culling for street lamp groups in trees.lua & clean pooling/teardown
--   3) Time-of-day (sun elevation) emissive scaling for brand lightboxes, gas station canopies,
--      and deterministic warm residential window glow without daytime bloom glare.

local dir = (arg[0]:match('^(.*)[/\\]') or '.')
local T = dofile(dir .. '/testlib.lua')
local S = dofile(dir .. '/stubs.lua')

local clock = 10.0
os.clockhp = function() return clock end

-- Track Forest items for microGrid culling verification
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
  end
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

local nightlights = require('beamngEarth/nightlights')
local deEnhancer = require('beamngEarth/deEnhancer')
local trees = require('beamngEarth/trees')
local settings = require('beamngEarth/settings')

local function countForestItems()
  local n = 0
  for _ in pairs(forestItems) do n = n + 1 end
  return n
end

local function countActiveSpotLights()
  local total, enabled = 0, 0
  for _, o in pairs(S.objects) do
    if o.class == 'SpotLight' then
      total = total + 1
      if o.fields.isEnabled == 'true' then enabled = enabled + 1 end
    end
  end
  return total, enabled
end

local function makeMat(name, fields)
  local m = createObject('Material')
  for k, v in pairs(fields or {}) do m:setField(k, 0, v) end
  m.canSave = false
  m:registerObject(name)
  return m
end

-- ============================================================================
-- 1. Night-only & dusk street light pool cap (<= 24 lights within 220 m)
-- ============================================================================
nightlights.reset()
deEnhancer.clearAll()

-- Verify hard caps even if 'many' quality is requested
nightlights.setLightCount('many')
T.check(nightlights.HARD_LIGHTS_CAP == 24, 'hard pool cap is 24 lights')
T.check(nightlights.LIGHTS_MAX <= 24, 'setLightCount(many) respects <= 24 cap')
T.check(nightlights.STREET_LAMP_MAX_M == 220, 'street lamp reach is 220 m')
T.check(nightlights.NEAR_M <= 220, 'NEAR_M <= 220 m')

-- Warm-white emitter color (R > G > B, not harsh pure white or deep orange)
do
  local r, g, b = nightlights.LIGHT.color:match('([%d%.]+)%s+([%d%.]+)%s+([%d%.]+)')
  r, g, b = tonumber(r), tonumber(g), tonumber(b)
  T.check(r == 1.0 and g >= 0.80 and g <= 0.92 and b >= 0.65 and b < g, 'street lamp color is warm-white')
end

-- Populate 40 street lamps within 220 m + 10 lamps beyond 220 m (240..380 m)
local townLenses = {}
for i = 1, 40 do
  townLenses[#townLenses + 1] = { 0, i * 5, 0, 8.5, 0 } -- 5 m .. 200 m (< 220 m)
end
for i = 1, 10 do
  townLenses[#townLenses + 1] = { 0, 230 + i * 15, 0, 8.5, 0 } -- 245 m .. 380 m (> 220 m)
end
nightlights.onRows('town_0_0', townLenses, { 'lamplens' })

core_camera = {
  getPosition = function() return vec3(0, 0, 0) end,
  getForward = function() return vec3(1, 0, 0) end,
}

-- 1a. Daytime (sun high, tod.time = 0.0 -> noon, +90 deg): 0 lights enabled
local fakeNight = false
local fakeTod = 0.0
core_environment = {
  getLightState = function() return { isNight = fakeNight } end,
  getTimeOfDay = function() return { time = fakeTod } end,
}
clock = clock + 2.0
nightlights.update()
local _, enabledDay = countActiveSpotLights()
T.check(enabledDay == 0, 'daytime: 0 street lights active')

-- 1b. Dusk (tod.time = 0.24 -> ~3.6 deg sun elevation, isNight = false): street lights activate, capped at <= 24
fakeTod = 0.24
nightlights.MAKE_PER_STEP = 32 -- allow immediate pool fill in unit test
clock = clock + 2.0
nightlights.update()
local totalDusk, enabledDusk = countActiveSpotLights()
T.check(enabledDusk == 24 and totalDusk <= 24, 'dusk activates <= 24 street lights: ' .. enabledDusk)

-- 1c. Night (tod.time = 0.50 -> -90 deg, isNight = true): capped at 24 within 220 m
fakeNight = true
fakeTod = 0.50
clock = clock + 2.0
nightlights.update()
local totalNight, enabledNight = countActiveSpotLights()
T.check(enabledNight == 24 and totalNight <= 24, 'night caps active street lights at 24')

-- 1d. Only lamps within 220 m are eligible: replace with only >220 m lamps -> 0 lit
nightlights.dropKey('town_0_0')
local farLenses = {}
for i = 1, 10 do
  farLenses[#farLenses + 1] = { 0, 225 + i * 10, 0, 8.5, 0 } -- 235 m .. 325 m (> 220 m)
end
nightlights.onRows('far_town', farLenses, { 'lamplens' })
clock = clock + 2.0
nightlights.update()
local _, enabledFar = countActiveSpotLights()
T.check(enabledFar == 0, 'lamps beyond 220 m stay off: ' .. enabledFar)

-- 1e. Rural roads outside towns (only road poles / no street_lamp / no lamplens): 0 lit
nightlights.dropKey('far_town')
nightlights.onRows('rural_0_0', { { 0, 15, 0, 6 }, { 1, 35, 0, 6 } }, { 'eu_wood_pole', 'de_guide_post' })
clock = clock + 2.0
nightlights.update()
local _, enabledRural = countActiveSpotLights()
T.check(enabledRural == 0, 'rural roads outside towns stay dark: ' .. enabledRural)

-- 1f. Clean teardown: reset deletes all pooled SpotLight objects
nightlights.reset()
local totalAfterReset, _ = countActiveSpotLights()
T.check(totalAfterReset == 0, 'nightlights.reset() deletes all pooled SpotLights')

-- ============================================================================
-- 2. Street lamps respect 420 m microGrid culling in trees.lua
-- ============================================================================
trees.clear()
trees.EVERY_N = 1
trees.SHAPE_ITEMS_PER_FRAME = 10000
trees.PER_FRAME = 10000
trees.NEW_SHAPES_PER_FRAME = 100
trees.FORESTS_PER_FRAME = 10

for _, g in ipairs({ 'lamplens', 'streetlight', 'street_lamp', 'eu_lamp_steel', 'eu_lamp_concrete', 'polelamp', 'fr_lantern', 'fr_lantern_light' }) do
  T.check(trees.isMicroPropGroup(g), g .. ' is classified as micro-prop for 420 m culling')
  T.check(trees.effectiveMaxM(g) <= 420, g .. ' effectiveMaxM <= 420 m')
end

trees.onRows(1, 'lamp_tile_0', {
  { 0, 128, 128, 0, 0, 1, 9.0, 0 },
  { 1, 128, 128, 8.5, 0, 1, 1.0, 0 },
}, { 'eu_lamp_steel', 'lamplens' })

trees.update(1, { x = 128, y = 128, z = 0 })
T.check(countForestItems() == 2, 'street lamp & lens spawned within 420 m')

trees.update(1, { x = 1000, y = 128, z = 0 })
T.check(countForestItems() == 0 and trees.microGridStats().evicted == 1, 'street lamp tile evicted beyond 420 m via microGrid')

trees.update(1, { x = 128, y = 128, z = 0 })
T.check(countForestItems() == 2, 'street lamp tile re-activated within 420 m')
trees.clear()

-- ============================================================================
-- 3. Day/night emissive scaling: brand lightboxes, fuel canopies & residential windows
-- ============================================================================
FS = {
  fileExists = function(_, p)
    return p == '/temp/de_sh_edeka_rewe.dds'
      or p == '/temp/de_sh_edeka_rewe_e.dds'
      or p == '/temp/de_fp_aral_shell.dds'
      or p == '/temp/de_fp_aral_shell_e.dds'
  end,
}

local mFacade = makeMat('bne_bld_facade', {})
local mShopWin = makeMat('bne_bld_shop', {})
local mCanopy = makeMat('m_gasstation_tyrannos', {})

settings.set('expDeStreetImmersion', true)
deEnhancer.retain('0:50_0', {
  bne_de_sh_edeka_rewe = { texture = '/temp/de_sh_edeka_rewe.dds', emissive = true, emissiveMap = '/temp/de_sh_edeka_rewe_e.dds', nits = 35, glowColor = '1 0.94 0.84' },
  bne_de_fp_aral_shell = { texture = '/temp/de_fp_aral_shell.dds', emissive = true, emissiveMap = '/temp/de_fp_aral_shell_e.dds', nits = 48, glowColor = '1 0.94 0.84' },
})
local mBrand = scenetree.findObject('bne_de_sh_edeka_rewe')
local mPylon = scenetree.findObject('bne_de_fp_aral_shell')

-- 3a. Sun elevation emissive scale curve
T.check(deEnhancer.emissiveScale(25.0, false) == 0.0, 'daytime sun +25 deg -> 0.0 emissive scale')
local duskScale = deEnhancer.emissiveScale(0.0, false)
T.check(duskScale > 0.4 and duskScale < 0.6, 'horizon sun 0 deg -> mid dusk scale (~0.5)')
T.check(deEnhancer.emissiveScale(-10.0, true) == 1.0, 'night sun -10 deg -> 1.0 emissive scale')

-- 3b. Daytime: zero bloom glare on brand lightboxes, fuel pylons, canopies, and residential windows
deEnhancer.syncNightGlow(25.0, false)
T.check(mBrand:getField('emissiveFactor', 0) == '0 0 0' and mBrand:getField('emissiveIntensityNits', 0) == '-1',
  'brand lightbox (EDEKA/REWE) off by day (no bloom glare)')
T.check(mPylon:getField('emissiveFactor', 0) == '0 0 0' and mPylon:getField('emissiveIntensityNits', 0) == '-1',
  'fuel pylon (Aral/Shell) off by day')
T.check(mCanopy:getField('emissiveFactor', 0) == nil and mCanopy:getField('emissiveIntensityNits', 0) == nil,
  'gas station canopy stays untouched (no unmasked glow)')
T.check(mFacade:getField('emissiveFactor', 0) == '0 0 0' and mFacade:getField('emissiveIntensityNits', 0) == '-1',
  'residential windows off by day')

-- 3c. Dusk (0 deg): partial modulated intensity
deEnhancer.syncNightGlow(0.0, false)
local brandDuskNits = tonumber(mBrand:getField('emissiveIntensityNits', 0))
local resDuskNits = tonumber(mFacade:getField('emissiveIntensityNits', 0))
T.check(brandDuskNits and brandDuskNits > 0 and brandDuskNits < 35, 'brand lightbox modulated at dusk: ' .. tostring(brandDuskNits))
T.check(mCanopy:getField('emissiveIntensityNits', 0) == nil, 'gas canopy does not get unmasked glow at dusk')
T.check(resDuskNits and resDuskNits > 0 and resDuskNits < deEnhancer.NIGHT_RES_WIN_NITS,
  'residential windows modulated at dusk: ' .. tostring(resDuskNits))

-- 3d. Full night (-15 deg): clean calibrated night nits
deEnhancer.syncNightGlow(-15.0, true)
T.check(tonumber(mBrand:getField('emissiveIntensityNits', 0)) == 35, 'brand lightbox at full night = 35 nits')
T.check(tonumber(mPylon:getField('emissiveIntensityNits', 0)) == 48, 'fuel pylon at full night = 48 nits')
T.check(mCanopy:getField('emissiveIntensityNits', 0) == nil, 'gas canopy stays free of unmasked glow at full night')
T.check(tonumber(mFacade:getField('emissiveIntensityNits', 0)) == deEnhancer.NIGHT_RES_WIN_NITS,
  'residential windows at full night calibrated warm glow')
T.check(mFacade:getField('emissiveFactor', 0) == deEnhancer.DUSK_GLOW_COLOR, 'residential windows use warm interior glow color')

-- 3e. Deterministic subset of residential windows lit after dusk
local litA, litB = {}, {}
local litCount = 0
for i = 0, 99 do
  litA[i] = deEnhancer.isResidentialWindowLit(12345, i)
  litB[i] = deEnhancer.isResidentialWindowLit(12345, i)
  if litA[i] then litCount = litCount + 1 end
  T.check(litA[i] == litB[i], 'residential window glow subset is deterministic')
end
T.check(litCount >= 20 and litCount <= 55, 'residential window subset is partial (~38%): ' .. litCount .. '/100')

deEnhancer.clearAll()
settings.set('expDeStreetImmersion', false)
nightlights.reset()
T.done('test_phase_d2_night_atmosphere')
