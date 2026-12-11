-- Night lighting (the user, 2026-10-27: "work on night lighting"; GitHub #3): after dusk the buildings' windows light
-- up. Their materials carry night emissive maps (tools/build_night_windows.py: about half the plaster sheet's windows,
-- the curtain walls and shopfronts with some bays dimmed), dark by day (emissiveFactor 0 in buildings.materials.json);
-- this turns them on and off with the stock environment's own day / night (core_environment.getLightState, the switch
-- the stock maps' night lights follow), checked every CHECK_S, and swaps the window maps for fewer lit windows late at
-- night (M.MAPS): a material set again only when something changes, a few times a night, no per-frame cost.
local M = {}

M.CHECK_S = 1.0
M.FRAME_BUDGET_MS = 1.5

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
-- the materials and their night glow (emissive factor, nits: West Coast USA's highrise windows glow at 200)
M.MATERIALS = {
  bne_fr_house_glass_lit = { '1 0.82 0.60', 60 },
  bne_bld_facade = { '1 1 1', 20 },
  -- (offices: 150 nits drew Manhattan's curtain-wall towers as white lanterns, TGForever Discord 2026-10-28)
  bne_bld_office = { '0.95 0.97 1', 70 },
  -- (shopfronts: their whole band lights up; at 320 nits, then 90, a grey-white strip along every street)
  bne_bld_shop = { '1 0.80 0.58', 30 },
  -- the skyline's walls (buildings.py _sky_mesh, tools/build_sky_windows.py: 1-3 miles off)
  bne_bld_sky = { '1 1 1', 200 },
  bne_bld_skywin = { '1 1 1', 200 },     -- (the same walls with day windows: the far packs' sky style)
  -- the street lamps' lenses (furniture.py G_LENS; tools/build_lamp_lens.py): sodium-warm, bright
  bne_lamp_lens = { '1 0.66 0.33', 4000 },
  bne_fr_glass = { '1 0.68 0.12', 900 },
  -- the Eiffel Tower's lamps (server landmarks.py, on its lattice: its iron stays dark): its gold lighting since 1985,
  -- sodium-warm points of light all night, static (no sparkle: the hourly light show is not drawn)
  bne_lm_lamp = { '1 0.72 0.36', 1500 },
  -- ... and the Colosseum's (in its arches and along its storeys' edges: its stone, bne_lm_stone, stays dark). The
  -- floodlit stone (the Arc de Triomphe, Big Ben): warm white and dim, as their floodlights wash them; Big Ben's dials,
  -- lit from behind: whiter
  bne_lm_floodlit = { '1 0.86 0.66', 25 },
  bne_lm_dial = { '1 0.97 0.88', 160 },
}
-- the street lamps' far glow balls (tools/build_lamp_glow.py, nearest first: bne_lamp_glow0 ..): each carries the
-- lens's light over its disc, so a far lamp dims with its distance squared, down to 25 nits (all at the lens's 4000
-- nits, the far balls bloomed into blobs; the user, 2026-11-07: "look blown out from afar"; a 200-nit floor, the lit
-- windows', kept the skyline's lamps too bright, 2026-11-08)
M.GLOW_NITS = { 20400, 7970, 3020, 1160, 454, 169, 66.6, 26 }
for k, nits in ipairs(M.GLOW_NITS) do
  M.MATERIALS['bne_lamp_glow' .. (k - 1)] = { M.MATERIALS.bne_lamp_lens[1], nits }
end

-- Late at night fewer windows are lit (the user, 2026-11-08: "have less lit windows depending on how late it is, peaking
-- at 5 am"): each window material's emissive map in three steps of the night (tools/build_night_windows.py,
-- build_sky_windows.py, build_french_houses.py: each window or room its own level and its own step to go dark, a later
-- step's map lighting a subset of the one before), swapped at the clock hours of M.LATE ({ hour, step }: the evening's
-- until 23:15, from then about two thirds of its windows, from 3:00 about a third (the skyline three fifths: it never
-- goes dark), the evening's again from 6:30). (S-moreo's PR #916 split each window sheet into three materials dimmed
-- by their factors at their own hours: the materials cost 9 % of the frame rate in Times Square at night, 2026-11-08;
-- one map per step keeps one material per sheet.)
local SHAPES = '/levels/beamng_earth/art/shapes/beamngEarth/'
local function steps(base, ext)
  return { SHAPES .. base .. ext, SHAPES .. base .. '_late' .. ext, SHAPES .. base .. '_dawn' .. ext }
end
M.MAPS = {
  bne_bld_facade = steps('bne_facade_night_e', '.dds'),
  bne_bld_office = steps('bne_office_night_e', '.dds'),
  bne_bld_shop = steps('bne_office_night_e', '.dds'),
  bne_bld_sky = steps('bne_sky_night_e', '.dds'),
  bne_bld_skywin = steps('bne_sky_night_e', '.dds'),
  bne_fr_house_glass_lit = steps('fr_houses/glass', '.emissive.dds'),
}
M.LATE = { { 23.25, 2 }, { 3, 3 }, { 6.5, 1 } }

-- The clock hour by the stock environment (0 .. 24; its time 0 is noon), nil without one.
function M.hour()
  local env = rawget(_G, 'core_environment')
  if type(env) ~= 'table' or type(env.getTimeOfDay) ~= 'function' then return nil end
  local ok, tod = pcall(env.getTimeOfDay)
  if not ok or type(tod) ~= 'table' or type(tod.time) ~= 'number' then return nil end
  return (tod.time * 24 + 12) % 24
end

-- Pure: the night's step (M.MAPS' index) at the clock hour (the evening's without one).
function M.step(hour)
  if not hour then return 1 end
  local function since(h) return (h - 12) % 24 end    -- (hours from noon: the night in one piece)
  local t = since(hour)
  local step, at, last, lastAt = nil, -1, 1, -1
  for _, e in ipairs(M.LATE) do
    local s = since(e[1])
    if s <= t and s > at then step, at = e[2], s end
    if s > lastAt then last, lastAt = e[2], s end
  end
  return step or last
end

-- The street lamps' light: a pool of LIGHTS_MAX spot lights (no shadows), every LIGHTS_S moved to the lamps nearest
-- the camera (their lenses: the road tiles' lamplens rows, furniture.py), pointing down: within AROUND_M all round, and
-- out to NEAR_M in front of the camera (within VIEW_COS of its heading; the user, 2026-10-27: "at night street lamps
-- only turn on when close to the camera", the pool had 40 within 180 m all round). A moved light costs nothing new: the
-- pool is made once (a few a frame) and only switched off by day. (After MihneaTeodorStoica's PR #340, which kept 24
-- point lights within 90 m.) Farther lamps show their glow (furniture.py G_GLOW, out to where the road tiles end).
M.HARD_LIGHTS_CAP = 24
M.STREET_LAMP_MAX_M = 220
M.LIGHTS_MAX = 24
-- the quality setting's lamp light counts (settings.lua 'nightLights')
M.QUALITY_LIGHTS = { few = 12, normal = 24, many = 24 }
function M.setLightCount(level)
  M.LIGHTS_MAX = math.min(M.QUALITY_LIGHTS[level] or M.QUALITY_LIGHTS.normal, M.HARD_LIGHTS_CAP)
end
M.LIGHTS_S = 0.25
M.NEAR_M = 220
M.AROUND_M = 220
M.VIEW_COS = 0.42           -- (65 degrees off the heading: a wide picture's side, and a little more)
M.MAKE_PER_STEP = 4
M.DUSK_SUN_ELEV_DEG = 6.0
M.NIGHT_FULL_ELEV_DEG = -6.0
-- Warm-white (~3000K) downward street lamp emitter; aimed tilt degrees toward the road.
M.LIGHT = { range = 36, inner = 50, outer = 130, brightness = 8.0, color = '1 0.88 0.72 1', drop = 0.12, tilt = 12 }

M.HIGH_MAST = { range = 70, inner = 70, outer = 150, brightness = 12.0, color = '1 0.82 0.60 1', drop = 0.12, tilt = 0 }
-- the mapped lamps' own colours (BNE_LAMP_TAGS: light:colour / lamp_type; server furniture.LENS_COLOURS): an LED's cool
-- white, a warm white / yellow; the stock profile otherwise
M.LIGHT_WHITE = { range = 36, inner = 50, outer = 130, brightness = 8.0, color = '0.86 0.92 1 1', drop = 0.12, tilt = 12 }
M.LIGHT_YELLOW = { range = 36, inner = 50, outer = 130, brightness = 8.0, color = '1 0.86 0.55 1', drop = 0.12, tilt = 12 }
local LENS_PROFILE = { lamplens_white = 'LIGHT_WHITE', lamplens_yellow = 'LIGHT_YELLOW' }
M.LANTERN = { range = 20, inner = 65, outer = 150, brightness = 4.0, color = '1 0.68 0.12 1', drop = 0.12, tilt = 0 }
-- Warm-amber (~2400K) overhead tunnel light fixtures, active 24/7 inside tunnel=yes bores.
M.TUNNEL_LIGHT = { range = 28, inner = 60, outer = 145, brightness = 6.5, color = '1 0.68 0.24 1', drop = 0.08, tilt = 0 }

local lastCheck = -1e9
local shown = {}         -- material name -> the factor and nits set (set again only when they change)
local shownMap = {}      -- material name -> the emissive map set (none: its materials.json's, M.MAPS' first)
local deEnhMod = nil
M.DYNAMIC = {}           -- runtime-created emissive Materials (deEnhancer shop fascias): name -> { color, nits }

function M.addDynamic(name, color, nits)
  if type(name) ~= 'string' then return end
  M.DYNAMIC[name] = { tostring(color or '1 0.94 0.84'), tonumber(nits) or 35 }
  shown[name] = nil
end

function M.removeDynamic(name)
  if type(name) ~= 'string' then return end
  M.DYNAMIC[name] = nil
  shown[name] = nil
  shownMap[name] = nil
end
local lastLights = -1e9
local applyPending = false
local pendingApplyArgs = nil
local lightsPending = false
M.night = nil            -- the state applied (nil: none yet)
M.duskOrNight = nil      -- true when sun elevation indicates dusk or night (street lamps active)
M.errors = 0
local lenses = {}        -- road tile key -> { {x, y, z}, ... }
local tunnelLights = {}  -- road tile key -> { {x, y, z, yaw, false, false, true, range, brightness, color}, ... }
-- other lights' places: name -> function returning { {x, y, z}, ... } (gasstations.lua: the pump islands under their canopy)
M.providers = {}
local pool = {}          -- { id, at (lens table or nil) }

-- Sun elevation in degrees above the horizon from core_environment.getTimeOfDay() (nil when unavailable).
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

-- Pure: emissive intensity scale in [0, 1] from sun elevation (deg) and optional isNight flag.
function M.emissiveScale(sunElevDeg, isNight)
  if sunElevDeg == nil then return isNight and 1.0 or 0.0 end
  if isNight == false and sunElevDeg < -12.0 then return 0.0 end
  if isNight == true and sunElevDeg > M.DUSK_SUN_ELEV_DEG then return 1.0 end
  if sunElevDeg >= M.DUSK_SUN_ELEV_DEG then return 0.0 end
  if sunElevDeg <= M.NIGHT_FULL_ELEV_DEG then return 1.0 end
  local t = (M.DUSK_SUN_ELEV_DEG - sunElevDeg) / (M.DUSK_SUN_ELEV_DEG - M.NIGHT_FULL_ELEV_DEG)
  return math.max(0.0, math.min(1.0, t))
end

-- Whether it is night by the stock environment (nil when there is no time of day, as in the main menu), or dark enough
-- by the weather before it (beamngEarth_weather.duskDark: a thick deck in rain widens the night window by up to 1.5 h,
-- as street lamps' photocells switch on under a storm's sky; the weather plan's 4.11).
function M.isNight()
  local env = rawget(_G, 'core_environment')
  if type(env) ~= 'table' or type(env.getLightState) ~= 'function' then return nil end
  local ok, st = pcall(env.getLightState)
  if not ok or type(st) ~= 'table' then return nil end
  if st.isNight == true then return true end
  local w = rawget(_G, 'beamngEarth_weather')
  if w and w.duskDark then
    local okd, dark = pcall(w.duskDark, st)
    if okd and dark then return true end
  end
  return false
end

-- Whether street lamps / dusk atmosphere should be active based on sun elevation or isNight.
function M.isDuskOrNight()
  local night = M.isNight()
  if night == true then return true end
  local elev = M.sunElevationDeg()
  if elev ~= nil then
    if night == false then
      return elev <= M.DUSK_SUN_ELEV_DEG and elev >= -12.0
    end
    return elev <= M.DUSK_SUN_ELEV_DEG
  end
  return night
end

-- Day / night and the night's step onto the materials, each set (and reloaded) only when its glow or map changes. (By
-- day a map stays: the glow is off, and the evening's comes back at dusk with the glow.)
local function apply(night, step, scale, elapsed, budgetMs)
  local timer = elapsed or makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS
  local effScale = scale
  if effScale == nil then effScale = night and 1.0 or 0.0 end
  local lit = effScale > 0
  local updated = 0
  local hitBudget = false
  local function updateMat(name, glow)
    if hitBudget then return end
    local nits = glow[2]
    if lit and effScale < 1 then
      nits = math.max(1, math.floor(nits * effScale + 0.5))
    end
    local want = lit and (glow[1] .. '|' .. nits) or 'off'
    local maps = M.MAPS[name]
    local map = lit and maps and maps[step or 1] or nil
    if map == (shownMap[name] or (maps and maps[1])) then map = nil end
    if shown[name] ~= want or map then
      if updated > 0 and timer() >= budget then
        hitBudget = true
        return
      end
      local m = scenetree.findObject(name)
      if m then
        local ok = pcall(function()
          if map then m:setField('emissiveMap', 0, map) end
          m:setField('emissiveFactor', 0, lit and glow[1] or '0 0 0')
          m:setField('emissiveIntensityNits', 0, tostring(lit and nits or -1))
          m:flush()
          m:reload()
        end)
        if ok then
          shown[name] = want
          if map then shownMap[name] = map end
          updated = updated + 1
        else
          M.errors = M.errors + 1
        end
        if timer() >= budget then hitBudget = true end
      end
    end
  end
  for name, glow in pairs(M.MATERIALS) do
    if hitBudget then break end
    updateMat(name, glow)
  end
  for name, glow in pairs(M.DYNAMIC) do
    if hitBudget then break end
    updateMat(name, glow)
  end
  if hitBudget then
    applyPending = true
    pendingApplyArgs = { night = night, step = step, scale = scale }
    return false
  end
  applyPending = false
  pendingApplyArgs = nil
  if night ~= M.night then
    -- the lamps' far glow (trees.lua's lampglow group, off by day)
    local okt, trees = pcall(require, 'beamngEarth/trees')
    if okt and trees.setGroupEnabled then pcall(trees.setGroupEnabled, { 'lampglow' }, night) end
  end
  M.night = night
  M.nightStep = night and step or nil
  return true
end

-- A road tile's furniture rows (roads.lua: { group index, x, y, z, yaw, ... } with its groups): its lenses.
function M.onRows(key, items, groups)
  local groupsById = {}
  for i, g in ipairs(type(groups) == 'table' and groups or {}) do
    if g == 'lamplens' or g == 'high_mast_light' or g == 'fr_lantern_light' or LENS_PROFILE[g] then groupsById[i - 1] = g end
  end
  if type(items) ~= 'table' then lenses[key] = nil; return end
  local out = {}
  for _, r in ipairs(items) do
    if type(r) == 'table' and groupsById[r[1]] and r[2] and r[3] and r[4] then
      out[#out + 1] = { r[2], r[3], r[4], r[5], groupsById[r[1]] == 'fr_lantern_light', groupsById[r[1]] == 'high_mast_light',
                        LENS_PROFILE[groupsById[r[1]]] }
    end
  end
  lenses[key] = #out > 0 and out or nil
end

function M.dropKey(key) lenses[key] = nil end

-- Warm-amber overhead tunnel light descriptors (roads.lua `data.deTunnelLights`).
function M.onTunnelLights(key, items)
  if type(items) ~= 'table' then tunnelLights[key] = nil; return end
  local out = {}
  for _, it in ipairs(items) do
    if type(it) == 'table' then
      local x = tonumber(it[1] or it.x)
      local y = tonumber(it[2] or it.y)
      local z = tonumber(it[3] or it.z)
      if x and y and z then
        local yaw = tonumber(it[4] or it.yaw)
        local range = tonumber(it[5] or it.range) or M.TUNNEL_LIGHT.range
        local bright = tonumber(it[6] or it.brightness) or M.TUNNEL_LIGHT.brightness
        local color = tostring(it[7] or it.color or M.TUNNEL_LIGHT.color)
        out[#out + 1] = { x, y, z, yaw, false, false, true, range, bright, color }
      end
    end
  end
  tunnelLights[key] = #out > 0 and out or nil
end

function M.dropTunnelLights(key) tunnelLights[key] = nil end

-- Origin rebase (core.lua finishRebase): p_new = R*p + t.
function M.transform(xf)
  for _, list in pairs(lenses) do
    for _, l in ipairs(list) do l[1], l[2], l[3] = xf:apply(l[1], l[2], l[3]) end
  end
  for _, list in pairs(tunnelLights) do
    for _, l in ipairs(list) do l[1], l[2], l[3] = xf:apply(l[1], l[2], l[3]) end
  end
  for _, e in ipairs(pool) do e.at = nil end           -- (placed again at the next step)
end

-- Pure: the n nearest lenses (and providers' places) to (x, y) within r (their tables, nearest first). With a heading
-- (fx, fy) (unit): those within `around` all round, the others only within VIEW_COS of it.
function M.nearest(x, y, r, n, fx, fy, around, includeStreet, includeTunnel)
  local cand, r2 = {}, r * r
  local limit = math.max(0, math.floor(n))
  if limit == 0 then return cand end
  local wantStreet = (includeStreet ~= false)
  local wantTunnel = (includeTunnel ~= false)
  local a2 = (around or r) ^ 2
  local function consider(l)
    local dx, dy = l[1] - x, l[2] - y
    local d = dx * dx + dy * dy
    if d <= r2 and (d <= a2 or not fx or dx * fx + dy * fy >= M.VIEW_COS * math.sqrt(d)) then
      -- Retain only the pool's nearest lights in a max heap. Distant lenses
      -- need no candidate allocation, and only pool-sized arrays are sorted.
      local count = #cand
      if count < limit then
        local i, entry = count + 1, { l, d }
        while i > 1 do
          local parent = math.floor(i / 2)
          if cand[parent][2] >= d then break end
          cand[i] = cand[parent]; i = parent
        end
        cand[i] = entry
      elseif d < cand[1][2] then
        local i, entry = 1, cand[1]
        entry[1], entry[2] = l, d
        while i * 2 <= count do
          local child = i * 2
          if child < count and cand[child + 1][2] > cand[child][2] then child = child + 1 end
          if cand[child][2] <= d then break end
          cand[i] = cand[child]; i = child
        end
        cand[i] = entry
      end
    end
  end
  if wantStreet then
    for _, list in pairs(lenses) do
      for _, l in ipairs(list) do consider(l) end
    end
    for _, fn in pairs(M.providers) do
      local ok, pts = pcall(fn)
      if ok and type(pts) == 'table' then for _, l in ipairs(pts) do consider(l) end end
    end
  end
  if wantTunnel then
    for _, list in pairs(tunnelLights) do
      for _, l in ipairs(list) do consider(l) end
    end
  end
  table.sort(cand, function(a, b) return a[2] < b[2] end)
  local out = {}
  for i = 1, math.min(n, #cand) do out[i] = cand[i][1] end
  return out
end

local function newLight()
  local o = createObject('SpotLight')
  if not o then return nil end
  local L = M.LIGHT
  o:setField('range', 0, tostring(L.range))
  o:setField('innerAngle', 0, tostring(L.inner))
  o:setField('outerAngle', 0, tostring(L.outer))
  o:setField('brightness', 0, tostring(L.brightness))
  o:setField('color', 0, L.color)
  o:setField('castShadows', 0, 'false')
  o:setField('isEnabled', 0, 'false')
  o.canSave = false
  o:registerObject('')
  if scenetree.MissionGroup then scenetree.MissionGroup:addObject(o) end
  return o:getID()
end

local function place(e, l)
  local o = scenetree.findObjectById(e.id)
  if not o then return end
  if l then
    local L = l[6] and M.HIGH_MAST or l[5] and M.LANTERN or (type(l[7]) == 'string' and M[l[7]]) or (l[7] and M.TUNNEL_LIGHT) or M.LIGHT
    -- Reapply on reuse: a light previously serving a lantern can serve a stock lamp or tunnel fixture.
    if e.profile ~= L or l[7] == true then
      for field, value in pairs({ range = l[8] or L.range, innerAngle = L.inner, outerAngle = L.outer,
                                  brightness = l[9] or L.brightness, color = l[10] or L.color }) do
        o:setField(field, 0, tostring(value))
      end
      e.profile = L
    end
    if l[4] then                                        -- (its forward, local y: down, tilted toward the road)
      local a, t = math.rad(l[4]), math.rad(L.tilt or 0)
      local c, s = math.cos(a), math.sin(a)
      local q = quatFromDir(vec3(c * math.sin(t), s * math.sin(t), -math.cos(t)), vec3(c, s, 0))
      o:setPosRot(l[1], l[2], l[3] - L.drop, q.x, q.y, q.z, q.w)
    else
      local m = MatrixF(true)
      m:setFromEuler(vec3(math.pi / 2, 0, 0))           -- (straight down: -pi/2 pointed it up)
      m:setPosition(vec3(l[1], l[2], l[3] - L.drop))
      o:setTransform(m)
    end
  end
  if (l ~= nil) ~= (e.at ~= nil) then o:setField('isEnabled', 0, l and 'true' or 'false') end
  e.at = l
end

local function stepLights(streetOn, tunnelOn, elapsed, budgetMs)
  local timer = elapsed or makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS
  local work = 0
  if not streetOn and not tunnelOn then
    for _, e in ipairs(pool) do
      if e.at then
        if work > 0 and timer() >= budget then lightsPending = true; return end
        place(e, nil)
        work = work + 1
        if timer() >= budget then lightsPending = true; return end
      end
    end
    lightsPending = false
    return
  end
  local cx, cy, fx, fy = 0, 0, nil, nil
  local ok, p = pcall(core_camera.getPosition)
  if ok and p then cx, cy = p.x, p.y end
  local okf, f = pcall(core_camera.getForward)
  if okf and f then
    local h = math.sqrt(f.x * f.x + f.y * f.y)
    if h > 0.3 then fx, fy = f.x / h, f.y / h end     -- (looking nearly straight down: all round)
  end
  local cap = math.min(math.max(0, math.floor(M.LIGHTS_MAX)), M.HARD_LIGHTS_CAP)
  local reach = math.min(M.NEAR_M, M.STREET_LAMP_MAX_M)
  local around = math.min(M.AROUND_M or reach, reach)
  local want = M.nearest(cx, cy, reach, cap, fx, fy, around, streetOn, tunnelOn)
  local made = 0
  while #pool < #want and made < M.MAKE_PER_STEP do
    if (work > 0 or made > 0) and timer() >= budget then lightsPending = true; break end
    local id = newLight()
    if not id then M.errors = M.errors + 1; break end
    pool[#pool + 1] = { id = id }
    made = made + 1
    work = work + 1
    if timer() >= budget then lightsPending = true; break end
  end
  -- the lights already on a wanted lens stay; the others take the rest
  local keep, free = {}, {}
  local wanted = {}
  for _, l in ipairs(want) do wanted[l] = true end
  for _, e in ipairs(pool) do
    if e.at and wanted[e.at] then keep[e.at] = true else free[#free + 1] = e end
  end
  for _, l in ipairs(want) do
    if not keep[l] then
      if work > 0 and timer() >= budget then lightsPending = true; return end
      local e = table.remove(free)
      if not e then break end
      place(e, l)
      work = work + 1
      if timer() >= budget then lightsPending = true; return end
    end
  end
  for _, e in ipairs(free) do
    if e.at then
      if work > 0 and timer() >= budget then lightsPending = true; return end
      place(e, nil)
      work = work + 1
      if timer() >= budget then lightsPending = true; return end
    end
  end
  lightsPending = false
end

-- Every frame (core.lua; cheap: day / night and the night's step looked at every CHECK_S, a material set only when its
-- glow or map changes, or when it is first found (a material file loaded after a check); the lights every LIGHTS_S).
function M.update(budgetMs)
  local now = (os and type(os.clockhp) == 'function') and os.clockhp() or os.clock()
  local timer = makeFrameTimer()
  local budget = budgetMs or M.FRAME_BUDGET_MS
  if now - lastCheck >= M.CHECK_S then
    lastCheck = now
    local night = M.isNight()
    local duskOrNight = M.isDuskOrNight()
    M.duskOrNight = duskOrNight
    local scale = M.emissiveScale(M.sunElevationDeg(), night)
    if night ~= nil then
      apply(night, night and M.step(M.hour()) or nil, scale, timer, budget)
    elseif duskOrNight ~= nil then
      apply(false, nil, scale, timer, budget)
    end
  elseif applyPending and pendingApplyArgs then
    apply(pendingApplyArgs.night, pendingApplyArgs.step, pendingApplyArgs.scale, timer, budget)
  end
  local streetOn = (M.duskOrNight == true or M.night == true)
  local tunnelOn = next(tunnelLights) ~= nil
  if (now - lastLights >= M.LIGHTS_S or lightsPending) and (streetOn or tunnelOn or #pool > 0) then
    if applyPending and timer() >= budget then
      lightsPending = true
    else
      lastLights = now
      local ok = pcall(stepLights, streetOn, tunnelOn, timer, budget)
      if not ok then M.errors = M.errors + 1 end
    end
  end
end

-- A new level or session: the materials are new (applied again at the next check), the lights gone.
function M.reset()
  M.night, M.duskOrNight, M.nightStep, lastCheck, lastLights, shown, shownMap, M.DYNAMIC = nil, nil, nil, -1e9, -1e9, {}, {}, {}
  applyPending, pendingApplyArgs, lightsPending = false, nil, false
  for _, e in ipairs(pool) do
    local o = scenetree.findObjectById(e.id)
    if o then o:delete() end
  end
  pool, lenses, tunnelLights = {}, {}, {}
end

function M.status()
  local on, n, tn = 0, 0, 0
  for _, e in ipairs(pool) do if e.at then on = on + 1 end end
  for _, list in pairs(lenses) do n = n + #list end
  for _, list in pairs(tunnelLights) do tn = tn + #list end
  return { night = M.night, step = M.nightStep, errors = M.errors, lights = #pool, lit = on, lenses = n, tunnelLights = tn }
end

return M
