-- Overtaking on multi-lane highways (Tann2019, 2026-11-05, I-94 in Montana: "the slow thing is a truck. can traffic pass
-- these guys?"). The stock AI never overtakes: it changes lanes only for a turn or an exit, so traffic (and the map's
-- autodrive, the same AI) queued for miles behind a truck in the right lane while the left lane was empty.
--
-- Every SCAN_S, for each traffic car and the player's car while it autodrives (gps.lua): on a one-way carriageway of 2+
-- lanes, held HELD_S behind a slower vehicle in its lane (within LOOK_M, slower than HELD_SHARE of the limit), with the
-- lane to its left clear (CLEAR_BACK_M behind to CLEAR_AHEAD_M ahead) and no junction within JUNCTION_M: the car's AI
-- is told to move one lane left (vehicle ai.laneChange: its plan's nodes shifted sideways, kept within the lanes going its
-- way); its plan's later nodes come in its own lane again, so it drifts back right by itself (keep right except to
-- pass). One shift per pass: a second one is added to the first (laneChange moves the plan's nodes from where they are,
-- clamped only at the lanes' outer edge) and in the live test (I-90 at Billings, 2026-11-05) the repeated shifts took a
-- car past its lane; one that drifts back too soon is held again and passes after COOLDOWN_S. Right-hand traffic: left
-- to pass; left-hand: right.
-- Not the player's car (PLAYER = false): the autodrive's AI drives a given path (gps.lua, ai.driveUsingPath), whose plan
-- the shift is not clamped to the carriageway in: in the same test it ran 10 m left of its lane into the median.
local M = {}

M.enabled = true
M.PLAYER = false
M.SCAN_S = 0.5
M.LOOK_M = 50
M.HELD_S = 2.0
M.HELD_SHARE = 0.85
M.MIN_MS = 8            -- the passer at least this fast (no passing in a queue at a standstill)
M.LANE_TOL_M = 1.6      -- the vehicle ahead counts as in the lane within this sideways
M.CLEAR_BACK_M = 25
M.CLEAR_AHEAD_M = 70
M.JUNCTION_M = 120
M.SHIFT_S = 2.5         -- the move over takes this long at the car's speed (ai.laneChange's distance), at least SHIFT_MIN_M
M.SHIFT_MIN_M = 30
M.PAST_M = 15
M.COOLDOWN_S = 8
M.LANE_CHANGE_COOLDOWN_S = 2.0
M.LOOKAHEAD_MIN_M = 80
M.LOOKAHEAD_TIME_S = 2.2
M.GIVE_UP_S = 25
M.MERGE_RIGHT_S = 2.0
M.SPEEDER_HELD_S = 0.8
M.SPEEDER_LOOK_M = 80
M.MAX_LANE_CHANGE_SPEED_MS = 25.0   -- 90 km/h: suppress forced ai.laneChange impulses at or above this speed
M.MAX_LANE_CHANGE_LIMIT_MS = 27.7   -- 100 km/h: suppress forced ai.laneChange impulses on high-speed roads
M.BLINK_DURATION_S = 2.0

local held = {}         -- car id -> os.clock() it started being held
local passing = {}      -- car id -> { lead, at }: passing it
local lastPass = {}     -- car id -> os.clock() of its last pass
local lastLaneChange = {} -- car id -> os.clock() of its last lane change (pass or merge-right)
local campSince = {}    -- car id -> os.clock() it has been camping in a passing lane with no lead car
local laneHoldSent = {} -- car id -> true once ai.driveInLane("on") has been enforced on highway/high-speed road
local signalOffAt = {}  -- car id -> { at = number, fn = 'toggle_left_signal' | 'toggle_right_signal' }
local lastScan = -math.huge
local stats = { passes = 0, mergesRight = 0 }

-- Pure: true only where a lane change to pass is physically impossible/dangerous: fewer than two lanes our way
-- (2-lane rural roads, single-lane one-way streets). Highways/unlimited roads and high speeds are NOT suppressed —
-- the Rechtsfahrgebot and passing must work there too (cars camped in the left lane of an Autobahn under the old rule).
function M.shouldSuppressLaneChange(v, limit, roadProfile)
  if type(roadProfile) ~= 'table' then return false end
  local lanesOut = tonumber(roadProfile.lanesOut)
  local myWay = tonumber(roadProfile.n) or tonumber(roadProfile.lanesMyWay)
  if type(roadProfile.lanes) == 'string' then
    local fromString = M.lanesMyWay(roadProfile.lanes, true)
    if myWay == nil then myWay = fromString end
    if lanesOut == nil then lanesOut = fromString end
  elseif type(roadProfile.lanes) == 'number' then
    -- (a numeric `lanes` is the total lane count; our way is lanesOut, else the whole width)
    if lanesOut == nil then lanesOut = tonumber(roadProfile.lanes) end
    if myWay == nil then myWay = lanesOut end
  end
  if lanesOut == nil and myWay == nil then return false end
  if (lanesOut or myWay or 0) < 2 and (myWay or 0) < 2 then return true end
  if roadProfile.oneWay == true and (myWay or 0) < 2 then return true end
  return false
end

-- Pure: heavy vehicles (trucks/buses) hold back instead of starting a slow pass when overtaking is banned or they
-- cannot hold their speed up a grade: no-overtake context, a lead slower than 95% of their speed on a >= 2% climb,
-- or any >= 4% grade.
function M.truckRestraint(persona, vKph, leadVKph, gradePct, noOvertake)
  if persona ~= 'truck' and persona ~= 'bus' then return false end
  if noOvertake then return true end
  local v = tonumber(vKph) or 0
  local lead = tonumber(leadVKph)
  local grade = tonumber(gradePct) or 0
  if grade >= 4.0 then return true end
  if grade >= 2.0 and lead ~= nil and lead < v * 0.95 then return true end
  return false
end

-- Pure: dynamic speed-scaled overtake lookahead distance (m): math.max(80, v * 2.2).
function M.lookaheadFor(v)
  return math.max(M.LOOKAHEAD_MIN_M, (tonumber(v) or 0) * M.LOOKAHEAD_TIME_S)
end

-- Pure: true when the per-vehicle 2.0 s post-lane-change cooldown has elapsed.
function M.laneChangeReady(lastAt, now)
  return not lastAt or ((now or 0) - lastAt) >= M.LANE_CHANGE_COOLDOWN_S
end

-- Pure: the lanes going the car's way on an edge (lanes string: '+' along in -> out, '-' against; research §2.2),
-- whether it drives along in -> out.
function M.lanesMyWay(lanes, along)
  if type(lanes) ~= 'string' then return 0 end
  local n = 0
  for ch in lanes:gmatch(along and '%+' or '%-') do n = n + 1 end
  return n
end

-- Pure: the car's lane index (0 = leftmost going its way) and the lane width on a one-way carriageway of half width
-- radius with n lanes, the car at lat m right of its centre line (looking the car's way).
function M.laneOf(lat, radius, n)
  if not lat or not radius or radius <= 0 or not n or n < 1 then return nil end
  local w = 2 * radius / n
  local k = math.floor((lat + radius) / w)
  return math.max(0, math.min(n - 1, k)), w
end

-- Pure: the sideways shift (m, + right) that takes a car in lane k of n one lane over to pass (left in right-hand
-- traffic, right in left-hand traffic), or nil when there is no lane that side.
function M.passShift(k, n, w, leftHand)
  if not k or not n or n < 2 then return nil end
  if leftHand then return k < n - 1 and w or nil end
  return k > 0 and -w or nil
end

-- Pure: Rechtsfahrgebot (keep-right) merge shift (m, + right) toward the slow/outer lane when not actively passing,
-- or nil when the vehicle is already in its preferred cruising lane.
function M.rechtsfahrgebotShift(k, n, w, leftHand, persona, isPassing)
  if not k or not n or n < 2 or not w or w <= 0 or isPassing then return nil end
  local outer = leftHand and 0 or (n - 1)
  local inner = leftHand and (n - 1) or 0
  local step = leftHand and -w or w
  if persona == 'truck' or persona == 'bus' then
    return k ~= outer and step or nil
  elseif persona == 'courier' then
    -- Couriers use right/middle lanes; only merge out of the leftmost passing lane on 3+ lane highways
    if n >= 3 and k == inner then return step end
    return nil
  elseif persona == 'commuter' or persona == 'speeder' then
    -- Return from passing lane when clear
    return k == inner and step or nil
  end
  return nil
end

-- Pure: is a car (speed v m/s, road limit m/s) held by a vehicle ahead in its lane at gap m doing leadV m/s?
function M.isHeld(v, limit, gap, leadV)
  if not v or not limit or not gap or not leadV then return false end
  return gap <= M.LOOK_M and v >= M.MIN_MS * 0.5 and leadV < limit * M.HELD_SHARE and leadV < v + 1.5
end

-- Pure: others [{ahead = m along the car, side = m right of it, v = m/s}]: is the band [lat - tol, lat + tol] sideways
-- (relative to the car) clear from back m behind to ahead m ahead? A car closing fast from behind needs more room.
function M.laneClear(others, shift, back, ahead, v)
  for _, o in ipairs(others) do
    if math.abs(o.side - shift) < M.LANE_TOL_M then
      local room = back + math.max(0, (o.v or 0) - (v or 0)) * 3
      if o.ahead > -room and o.ahead < ahead then return false end
    end
  end
  return true
end

local function stockGraphNode(m, name) return m and m.nodes and m.nodes[name] end

-- The car's edge on the game's map: lanes its way, its lane, lane width, the edge's limit, its heading along the edge.
local function onRoad(m, o, p, f)
  local n1, n2 = map.findClosestRoad(p)
  local a, c = stockGraphNode(m, n1), stockGraphNode(m, n2)
  local e = a and c and (a.links[n2] or c.links[n1])
  if not e or not e.oneWay then return nil end
  local inN, outN = m.nodes[e.inNode or n1], m.nodes[e.outNode or n2]
  if not inN or not outN then return nil end
  local d = outN.pos - inN.pos
  d.z = 0
  if d:length() < 0.1 then return nil end
  d = d:normalized()
  local along = d:dot(f) > 0
  if not along then return nil end           -- (a one-way road driven the wrong way: not ours to sort out)
  local n = M.lanesMyWay(e.lanes, true)
  if n < 2 then return nil end
  local r = vec3(d.y, -d.x, 0)
  local lat = (p - inN.pos):dot(r)
  local radius = math.min(inN.radius or e.inRadius or 0, outN.radius or e.outRadius or 0)
  if radius <= 0 then radius = e.inRadius or 0 end
  local k, w = M.laneOf(lat, radius, n)
  if not k then return nil end
  local totalLanes = type(e.lanes) == 'string' and #e.lanes or ((tonumber(e.lanesOut) or 0) + (tonumber(e.lanesIn) or 0))
  local lanesOut = tonumber(e.lanesOut) or n
  return { n = n, k = k, w = w, lat = lat, limit = e.speedLimit or 0, dir = d, right = r,
           highway = e.highway == true, unlimited = e.unlimited == true,
           lanesOut = lanesOut, lanes = totalLanes }
end

local function blinkSignalForShift(shift)
  return shift > 0 and 'toggle_right_signal' or 'toggle_left_signal'
end

local function queueLaneChangeWithBlink(c, shift, now)
  local sigFn = blinkSignalForShift(shift)
  local prevSig = signalOffAt[c.id]
  local offPrefix = ''
  if prevSig and prevSig.fn ~= sigFn then
    offPrefix = string.format('if electrics and electrics.%s then electrics.%s(0) end ', prevSig.fn, prevSig.fn)
  end
  c.o:queueLuaCommand(offPrefix .. string.format(
    'if electrics and electrics.%s then electrics.%s(1) end ai.laneChange(nil, %.1f, %.2f)',
    sigFn, sigFn, math.max(M.SHIFT_MIN_M, c.v * M.SHIFT_S), shift))
  signalOffAt[c.id] = { at = now + M.BLINK_DURATION_S, fn = sigFn }
end

-- Is a scan due (navgraph's overtakeScan asks first: the traffic list and the snapshots it builds for a scan are
-- worth making only every SCAN_S, not every frame)?
function M.due(now)
  return M.enabled and now - lastScan >= M.SCAN_S
end

-- One scan (navgraph.update calls it every frame; it runs every SCAN_S). cars: {id = true} of the traffic cars; player:
-- the player's car id while it autodrives, else nil. nearJunction(x, y, r) -> bool. leftHand: traffic on the left.
-- personaFn(id) -> persona table (optional: enforces Rechtsfahrgebot & speeder pass thresholds).
-- dwellingFn(id) -> boolean (optional: excludes dwelling vans/buses from passing/lane-hold commands).
function M.update(now, carIds, playerAuto, nearJunction, leftHand, controlledFn, personaFn, dwellingFn, ctx)
  if not M.enabled then return end
  ctx = type(ctx) == 'table' and ctx or {}
  local function shaped(id)
    return ctx.corridor == true or ctx.roadwork ~= nil
      or (type(ctx.corridorIds) == 'table' and ctx.corridorIds[id] ~= nil)
      or (type(ctx.roadworkIds) == 'table' and ctx.roadworkIds[id] ~= nil)
  end
  if simTimeAuthority and simTimeAuthority.getPause and simTimeAuthority.getPause() then return end
  for id, sig in pairs(signalOffAt) do
    if now >= sig.at then
      local o = getObjectByID(id)
      if o and o:getActive() and o.queueLuaCommand and not (dwellingFn and dwellingFn(id)) then
        o:queueLuaCommand(string.format('if electrics and electrics.%s then electrics.%s(0) end', sig.fn, sig.fn))
      end
      signalOffAt[id] = nil
    end
  end
  if now - lastScan < M.SCAN_S then return end
  lastScan = now
  local m = map and map.getMap and map.getMap()
  if not m or not m.nodes then return end
  -- every vehicle that may block or be passed: positions, headings, speeds
  local all = {}
  local function add(id, passer)
    local o = getObjectByID(id)
    if o and o:getActive() then
      local f = o:getDirectionVector()
      f.z = 0
      if f:length() > 0.1 then
        local dwelling = dwellingFn and dwellingFn(id) and true or false
        all[#all + 1] = { id = id, o = o, p = o:getPosition(), f = f:normalized(), v = o:getVelocity():length(),
                          dwelling = dwelling, passer = passer and (not dwelling) }
      end
    end
  end
  for id in pairs(carIds) do add(id, not (controlledFn and controlledFn(id))) end
  -- (the player's car is a blocker whether or not it autodrives; while autodriving it may also pass)
  if playerAuto then add(playerAuto, true) end
  for _, c in ipairs(all) do
    local ok, err = pcall(function()
      if c.dwelling then
        held[c.id], passing[c.id], campSince[c.id], laneHoldSent[c.id], signalOffAt[c.id] = nil, nil, nil, nil, nil
        return
      end
      if not c.passer then return end
      local road = onRoad(m, c.o, c.p, c.f)
      if not road then held[c.id], passing[c.id], campSince[c.id] = nil, nil, nil return end
      local suppressed = M.shouldSuppressLaneChange(c.v, road.limit, road)
      local external = shaped(c.id)
      if external then suppressed = false end   -- (corridor/roadwork shaping is navgraph's; legal merge-right still runs)
      if suppressed then
        held[c.id], passing[c.id], campSince[c.id] = nil, nil, nil
        if not laneHoldSent[c.id] then
          laneHoldSent[c.id] = true
          c.o:queueLuaCommand('ai.driveInLane("on")')
        end
      else
        laneHoldSent[c.id] = nil
      end
      local pinfo = personaFn and personaFn(c.id) or nil
      local pkind = pinfo and pinfo.persona or nil
      local isSpeeder = pkind == 'speeder'
      local lookM = isSpeeder and M.lookaheadFor(c.v) or math.max(M.LOOK_M, (c.v or 0) * M.LOOKAHEAD_TIME_S)
      local scanAhead = math.max(120, lookM + 25)
      -- the others round it, in its frame
      local others, lead, gap = {}, nil, nil
      for _, o in ipairs(all) do
        if o ~= c then
          local d = o.p - c.p
          local ahead = d:dot(road.dir)
          local side = d:dot(road.right)
          if math.abs(ahead) < scanAhead and o.f:dot(c.f) > 0.5 then
            others[#others + 1] = { ahead = ahead, side = side, v = o.v, id = o.id }
            if ahead > 0 and math.abs(side) < M.LANE_TOL_M and (not gap or ahead < gap) then lead, gap = o, ahead end
          end
        end
      end
      local p = passing[c.id]
      if p then
        local l
        for _, o in ipairs(others) do if o.id == p.lead then l = o end end
        if not l or l.ahead < -M.PAST_M or now - p.at > M.GIVE_UP_S then
          passing[c.id] = nil                 -- past it (or it is gone)
        end
        return
      end
      -- Rechtsfahrgebot: trucks/buses strictly favor rightmost lane; commuters/speeders merge back right when clear.
      -- A faster vehicle closing from behind in our lane also draws us right, with a short wait for every persona.
      local behindClosing = false
      for _, o in ipairs(others) do
        if o.ahead < 0 and o.ahead > -M.SPEEDER_LOOK_M and math.abs(o.side) < M.LANE_TOL_M
            and o.v > (c.v or 0) + 3 then
          behindClosing = true
          break
        end
      end
      local rightmost = leftHand and road.k == 0 or (not leftHand and road.k == road.n - 1)
      local rightShift = M.rechtsfahrgebotShift(road.k, road.n, road.w, leftHand, pkind, false)
      if not rightShift and behindClosing and not rightmost then
        rightShift = leftHand and -road.w or road.w
      end
      local canMergeRight = rightShift ~= nil and ((not lead or gap > lookM) or behindClosing)
      if canMergeRight and c.v >= M.MIN_MS then
        campSince[c.id] = campSince[c.id] or now
        local waitS = behindClosing and 0.4
          or ((pkind == 'truck' or pkind == 'bus') and 0.5 or M.MERGE_RIGHT_S)
        if now - campSince[c.id] >= waitS and M.laneChangeReady(lastLaneChange[c.id], now)
            and now - (lastPass[c.id] or -math.huge) >= M.LANE_CHANGE_COOLDOWN_S then
          if not (nearJunction and nearJunction(c.p.x + road.dir.x * 60, c.p.y + road.dir.y * 60, M.JUNCTION_M))
              and M.laneClear(others, rightShift, M.CLEAR_BACK_M, M.CLEAR_AHEAD_M * 0.75, c.v) then
            queueLaneChangeWithBlink(c, rightShift, now)
            lastLaneChange[c.id], lastPass[c.id], campSince[c.id], held[c.id] = now, now, nil, nil
            stats.mergesRight = (stats.mergesRight or 0) + 1
            return
          end
        end
      else
        campSince[c.id] = nil
      end
      -- a lane change to pass is unsafe/illegal here, or the corridor/roadwork shaping owns the lanes: stop here
      if suppressed or external then return end
      if pinfo and pinfo.overtakeAllowed == false then
        held[c.id] = nil
        return
      end
      local isCarHeld = false
      if lead and gap <= lookM and c.v >= M.MIN_MS * 0.5 then
        if isSpeeder then
          local want = (pinfo.highwayCruiseMs or (road.limit + 5.5))
          isCarHeld = lead.v < want - 3.0 and lead.v < c.v + 2.5
        else
          isCarHeld = M.isHeld(c.v, road.limit, gap, lead.v)
        end
      end
      if not isCarHeld then
        held[c.id] = nil
        return
      end
      held[c.id] = held[c.id] or now
      local heldWait = isSpeeder and M.SPEEDER_HELD_S or M.HELD_S
      if now - held[c.id] < heldWait or not M.laneChangeReady(lastLaneChange[c.id], now)
          or now - (lastPass[c.id] or -math.huge) < M.COOLDOWN_S then return end
      -- heavy vehicles do not start a slow pass uphill (cannot hold the grade) or where overtaking is banned
      local vz = c.o.getVelocity and c.o:getVelocity().z or 0
      local gradePct = c.v > 5 and (vz / c.v * 100) or 0
      if M.truckRestraint(pkind, c.v * 3.6, lead and lead.v * 3.6, gradePct, false) then
        held[c.id] = nil
        return
      end
      local shift = M.passShift(road.k, road.n, road.w, leftHand)
      if not shift or c.v < M.MIN_MS then return end
      if nearJunction and nearJunction(c.p.x + road.dir.x * 60, c.p.y + road.dir.y * 60, M.JUNCTION_M) then return end
      if not M.laneClear(others, shift, M.CLEAR_BACK_M, M.CLEAR_AHEAD_M, c.v) then return end
      queueLaneChangeWithBlink(c, shift, now)
      passing[c.id] = { lead = lead.id, at = now }
      lastLaneChange[c.id], lastPass[c.id], held[c.id], campSince[c.id] = now, now, nil, nil
      stats.passes = stats.passes + 1
    end)
    if not ok then log('W', 'beamngEarth', 'overtake: ' .. tostring(err)) end
  end
  -- forget the cars that are gone
  for id in pairs(lastPass) do
    if not carIds[id] and id ~= playerAuto then
      lastPass[id], lastLaneChange[id], held[id], passing[id], campSince[id] = nil, nil, nil, nil, nil
    end
  end
  for id in pairs(laneHoldSent) do
    if not carIds[id] and id ~= playerAuto then
      laneHoldSent[id] = nil
    end
  end
  for id in pairs(signalOffAt) do
    if not carIds[id] and id ~= playerAuto then
      signalOffAt[id] = nil
    end
  end
end

function M.status() return { passes = stats.passes, mergesRight = stats.mergesRight or 0 } end

function M.reset()
  held, passing, lastPass, lastLaneChange, campSince, laneHoldSent, signalOffAt, lastScan = {}, {}, {}, {}, {}, {}, {}, -math.huge
end

return M
