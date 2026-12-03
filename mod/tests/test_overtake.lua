-- luajit mod/tests/test_overtake.lua  (overtaking on multi-lane highways: the pure decisions)
local T = dofile((arg[0]:match('^(.*)[/\\]') or '.') .. '/testlib.lua')
local O = require('beamngEarth/overtake')

T.check(O.lanesMyWay('++', true) == 2 and O.lanesMyWay('-++', true) == 2 and O.lanesMyWay('-++', false) == 1,
  'lanes my way: the + lanes along, the - lanes against')
T.check(O.lanesMyWay(nil, true) == 0, 'no lanes string: none')

-- a 2-lane carriageway 7.2 m wide (radius 3.6): the right lane's centre at +1.8, the left's at -1.8 (as on I-94)
local k, w = O.laneOf(1.8, 3.6, 2)
T.check(k == 1 and math.abs(w - 3.6) < 1e-9, 'right lane: index 1, 3.6 m wide')
T.check(O.laneOf(-1.5, 3.6, 2) == 0, 'left lane: index 0')
T.check(O.laneOf(9, 3.6, 2) == 1 and O.laneOf(-9, 3.6, 2) == 0, 'past the edges: the outer lanes')
T.check(O.laneOf(0, 0, 2) == nil, 'no width: nil')

T.check(O.passShift(1, 2, 3.6, false) == -3.6, 'right-hand traffic: from the right lane, one lane left')
T.check(O.passShift(0, 2, 3.6, false) == nil, '... from the left lane: nowhere to pass')
T.check(O.passShift(0, 2, 3.6, true) == 3.6, 'left-hand traffic: from the left lane, one lane right')
T.check(O.passShift(0, 1, 3.6, false) == nil, 'one lane: no passing')

-- held: behind a truck at 42 mph (18.8 m/s) on an 80 mph road (35.8 m/s), 30 m ahead, the car at 19 m/s
T.check(O.isHeld(19, 35.8, 30, 18.8), 'held behind a slow truck')
T.check(not O.isHeld(19, 35.8, 90, 18.8), 'not held: the truck 90 m ahead')
T.check(not O.isHeld(33, 35.8, 30, 32), 'not held: the one ahead near the limit')
T.check(not O.isHeld(10, 35.8, 30, 20), 'not held: the one ahead pulling away')

-- the left lane clear? others in the car's frame (ahead m, side m right of it, speed)
local shift = -3.6
T.check(O.laneClear({ { ahead = 30, side = 0, v = 18 } }, shift, 25, 70, 19), 'the truck in our lane does not block the left one')
T.check(not O.laneClear({ { ahead = 40, side = -3.5, v = 30 } }, shift, 25, 70, 19), 'a car in the left lane 40 m ahead: not clear')
T.check(not O.laneClear({ { ahead = -20, side = -3.6, v = 20 } }, shift, 25, 70, 19), 'one beside us, 20 m back: not clear')
T.check(O.laneClear({ { ahead = -60, side = -3.6, v = 20 } }, shift, 25, 70, 19), 'one 60 m back at our speed: clear')
T.check(not O.laneClear({ { ahead = -60, side = -3.6, v = 36 } }, shift, 25, 70, 19),
  'one 60 m back closing at 17 m/s: not clear (it needs the room)')

-- Loop 8: Rechtsfahrgebot keep-right lane shift logic
T.check(O.rechtsfahrgebotShift(0, 2, 3.6, false, 'truck', false) == 3.6, 'RHT truck in left lane merges right')
T.check(O.rechtsfahrgebotShift(1, 2, 3.6, false, 'truck', false) == nil, 'RHT truck in rightmost lane stays')
T.check(O.rechtsfahrgebotShift(0, 3, 3.6, false, 'bus', false) == 3.6, 'RHT bus in passing lane merges right')
T.check(O.rechtsfahrgebotShift(1, 3, 3.6, false, 'courier', false) == nil, 'RHT courier allowed in middle lane')
T.check(O.rechtsfahrgebotShift(0, 3, 3.6, false, 'courier', false) == 3.6, 'RHT courier leaves leftmost passing lane')
T.check(O.rechtsfahrgebotShift(0, 2, 3.6, false, 'speeder', false) == 3.6, 'RHT speeder merges right when not passing')
T.check(O.rechtsfahrgebotShift(0, 2, 3.6, false, 'speeder', true) == nil, 'RHT speeder stays left while passing')
T.check(O.rechtsfahrgebotShift(1, 2, 3.6, true, 'truck', false) == -3.6, 'LHT truck in outer passing lane merges left')

-- Polish Pass: dynamic speed-scaled overtake lookahead & 2.0 s post-lane-change cooldown
T.check(O.lookaheadFor(25) == 80, 'lookaheadFor: floors at 80 m at moderate speed')
T.check(math.abs(O.lookaheadFor(50) - 110) < 1e-6, 'lookaheadFor: scales to 110 m at 180 km/h (50 m/s)')
T.check(O.lookaheadFor(56.94) > 125, 'lookaheadFor: > 125 m at 205 km/h Autobahn speed')
T.check(O.laneChangeReady(nil, 100), 'laneChangeReady: true with no prior change')
T.check(not O.laneChangeReady(100, 101.5), 'laneChangeReady: blocked within 2.0 s cooldown')
T.check(O.laneChangeReady(100, 102.0), 'laneChangeReady: ready at >= 2.0 s cooldown')

-- Rechtsfahrgebot / passing: suppress only where a pass is physically impossible (fewer than 2 lanes our way).
-- Highways, unlimited Autobahns and high speeds must allow lane changes now.
T.check(not O.shouldSuppressLaneChange(15, 22, { highway = true, lanes = '++', lanesOut = 2 }),
  'shouldSuppressLaneChange: highway multi-lane is NOT suppressed')
T.check(not O.shouldSuppressLaneChange(15, 22, { unlimited = true, lanes = '++', lanesOut = 2 }),
  'shouldSuppressLaneChange: unlimited Autobahn multi-lane is NOT suppressed')
T.check(not O.shouldSuppressLaneChange(25.0, 22, { highway = false, lanes = '++', lanesOut = 2 }),
  'shouldSuppressLaneChange: >= 25 m/s (90 km/h) multi-lane is NOT suppressed')
T.check(not O.shouldSuppressLaneChange(18.0, 27.7, { highway = false, lanes = '++', lanesOut = 2 }),
  'shouldSuppressLaneChange: road limit >= 27.7 m/s multi-lane is NOT suppressed')
T.check(not O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, unlimited = false, lanes = '++', lanesOut = 2 }),
  'shouldSuppressLaneChange: active on non-highway multi-lane roads')
T.check(O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, lanes = 2, lanesOut = 1 }),
  'shouldSuppressLaneChange: suppressed on 2-lane rural roads (lanes==2, lanesOut==1)')
T.check(O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, lanes = '-+', lanesOut = 1 }),
  'shouldSuppressLaneChange: suppressed on 2-lane opposing carriageway (lanes=="-+", lanesOut==1)')
T.check(O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, oneWay = true, lanes = '+', lanesOut = 1 }),
  'shouldSuppressLaneChange: suppressed on a single-lane one-way street')
T.check(not O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, lanes = 4, lanesOut = 2 }),
  'shouldSuppressLaneChange: allowed on 4-lane non-highway urban/suburban road')
T.check(not O.shouldSuppressLaneChange(16.0, 22.2, { highway = false, lanesOut = 2 }),
  'shouldSuppressLaneChange: allowed on 2-lane same-direction urban carriageway')
T.check(not O.shouldSuppressLaneChange(16.0, 22.2, {}),
  'shouldSuppressLaneChange: no lane metadata does not suppress')

-- Trucks/buses hold back where a slow pass is pointless or unsafe (uphill / no-overtake)
T.check(O.truckRestraint('truck', 80, 70, 0, true), 'truckRestraint: no-overtake context restrains a truck')
T.check(O.truckRestraint('truck', 100, 80, 2.5, false), 'truckRestraint: cannot hold speed on a 2.5% climb')
T.check(not O.truckRestraint('truck', 100, 100, 2.5, false), 'truckRestraint: lead holds speed on a shallow climb')
T.check(O.truckRestraint('truck', 100, 100, 4.0, false), 'truckRestraint: any 4%+ grade restrains a truck')
T.check(O.truckRestraint('bus', 100, 80, 2.5, false), 'truckRestraint: buses obey the same uphill rule')
T.check(not O.truckRestraint('speeder', 100, 80, 6.0, true), 'truckRestraint: does not apply to cars')

-- End-to-end overtake.update: highway & >= 90 km/h suppress ai.laneChange and enforce ai.driveInLane("on"),
-- while rural/urban < 90 km/h passing remains intact.
do
  local sg = { map = rawget(_G, 'map'), getObjectByID = rawget(_G, 'getObjectByID'), vec3 = rawget(_G, 'vec3') }
  local vecMt
  vecMt = {
    __sub = function(a, b) return setmetatable({ x = a.x - b.x, y = a.y - b.y, z = (a.z or 0) - (b.z or 0) }, vecMt) end,
    __index = {
      length = function(s) return math.sqrt(s.x * s.x + s.y * s.y + (s.z or 0) * (s.z or 0)) end,
      dot = function(a, b) return a.x * b.x + a.y * b.y + (a.z or 0) * (b.z or 0) end,
      normalized = function(s)
        local l = s:length()
        if l < 1e-9 then return setmetatable({ x = 0, y = 0, z = 0 }, vecMt) end
        return setmetatable({ x = s.x / l, y = s.y / l, z = (s.z or 0) / l }, vecMt)
      end,
    },
  }
  vec3 = function(x, y, z) return setmetatable({ x = x, y = y, z = z or 0 }, vecMt) end

  local function runScenario(edgeOpts, passerV, leadV, passerGrade, personaFn)
    O.reset()
    local edge = {
      inNode = 'a', outNode = 'b', oneWay = edgeOpts.oneWay ~= false,
      lanes = edgeOpts.lanes or '++',
      lanesOut = edgeOpts.lanesOut, lanesIn = edgeOpts.lanesIn,
      speedLimit = edgeOpts.limit, inRadius = 3.6, outRadius = 3.6,
      highway = edgeOpts.highway, unlimited = edgeOpts.unlimited,
    }
    local nodes = {
      a = { pos = vec3(0, 0, 0), radius = 3.6, links = { b = edge } },
      b = { pos = vec3(500, 0, 0), radius = 3.6, links = { a = edge } },
    }
    map = {
      getMap = function() return { nodes = nodes } end,
      findClosestRoad = function() return 'a', 'b' end,
    }
    local cmds = {}
    local grade = passerGrade or 0
    -- Eastbound road (dir = +x, right = -y): right lane centre at y = -1.8 (lat = +1.8)
    local objs = {
      [1] = {
        getActive = function() return true end,
        getPosition = function() return vec3(100, -1.8, 0) end,
        getDirectionVector = function() return vec3(1, 0, 0) end,
        getVelocity = function() return vec3(passerV, 0, passerV * grade) end,
        queueLuaCommand = function(_, c) cmds[#cmds + 1] = c end,
      },
      [2] = {
        getActive = function() return true end,
        getPosition = function() return vec3(125, -1.8, 0) end,
        getDirectionVector = function() return vec3(1, 0, 0) end,
        getVelocity = function() return vec3(leadV, 0, 0) end,
        queueLuaCommand = function() end,
      },
    }
    getObjectByID = function(id) return objs[id] end
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, personaFn, nil)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, personaFn, nil)
    local laneChangeCount, driveInLaneCount = 0, 0
    for _, c in ipairs(cmds) do
      if c:find('ai.laneChange', 1, true) then laneChangeCount = laneChangeCount + 1 end
      if c:find('ai.driveInLane("on")', 1, true) then driveInLaneCount = driveInLaneCount + 1 end
    end
    return laneChangeCount, driveInLaneCount
  end

  local hwyLC, hwyHold = runScenario({ highway = true, unlimited = true, limit = 36.11 }, 20, 15)
  T.check(hwyLC >= 1 and hwyHold == 0,
    'overtake.update (highway): produces ai.laneChange and no forced ai.driveInLane("on") hold')

  local fastLC, fastHold = runScenario({ highway = false, unlimited = false, limit = 22.2 }, 26, 16)
  T.check(fastLC >= 1 and fastHold == 0,
    'overtake.update (>= 90 km/h): produces ai.laneChange and no forced ai.driveInLane("on") hold')

  local highLimLC, highLimHold = runScenario({ highway = false, unlimited = false, limit = 27.8 }, 20, 15)
  T.check(highLimLC >= 1 and highLimHold == 0,
    'overtake.update (limit >= 100 km/h): produces ai.laneChange and no forced ai.driveInLane("on") hold')

  local urbanLC, urbanHold = runScenario({ highway = false, unlimited = false, limit = 22.2, lanes = '++', lanesOut = 2 }, 16, 10)
  T.check(urbanLC == 1 and urbanHold == 0,
    'overtake.update (multi-lane non-highway < 90 km/h): keeps controlled passing intact')

  local rural2LC = runScenario({ highway = false, unlimited = false, oneWay = false, limit = 22.2, lanes = '-+', lanesOut = 1, lanesIn = 1 }, 16, 10)
  T.check(rural2LC == 0,
    'overtake.update (2-lane rural road, lanes==2, lanesOut==1): never triggers ai.laneChange into oncoming traffic')

  -- A truck that cannot hold the grade behind a slow car does not start the pass.
  local truckPersona = function(id) return id == 1 and { persona = 'truck', overtakeAllowed = true } or nil end
  local truckUphillLC = runScenario({ highway = false, unlimited = false, limit = 27.8 }, 20, 10, 0.06, truckPersona)
  T.check(truckUphillLC == 0,
    'overtake.update (truck on a 6% grade): does not pass a slow car it cannot out-pull uphill')

  -- Pass 2 P2.3: dwelling-vehicle exclusion and turn-signal blinks
  do
    local function setupScene(edgeOpts, v1Pos, v1Vel, v2Pos, v2Vel)
      O.reset()
      local edge = {
        inNode = 'a', outNode = 'b', oneWay = edgeOpts.oneWay ~= false,
        lanes = edgeOpts.lanes or '++',
        lanesOut = edgeOpts.lanesOut or 2, lanesIn = edgeOpts.lanesIn,
        speedLimit = edgeOpts.limit or 22.2, inRadius = 3.6, outRadius = 3.6,
        highway = edgeOpts.highway == true, unlimited = edgeOpts.unlimited == true,
      }
      local nodes = {
        a = { pos = vec3(0, 0, 0), radius = 3.6, links = { b = edge } },
        b = { pos = vec3(500, 0, 0), radius = 3.6, links = { a = edge } },
      }
      map = {
        getMap = function() return { nodes = nodes } end,
        findClosestRoad = function() return 'a', 'b' end,
      }
      local cmds1, cmds2 = {}, {}
      local objs = {
        [1] = {
          getActive = function() return true end,
          getPosition = function() return v1Pos end,
          getDirectionVector = function() return vec3(1, 0, 0) end,
          getVelocity = function() return vec3(v1Vel, 0, 0) end,
          queueLuaCommand = function(_, c) cmds1[#cmds1 + 1] = c end,
        },
      }
      if v2Pos then
        objs[2] = {
          getActive = function() return true end,
          getPosition = function() return v2Pos end,
          getDirectionVector = function() return vec3(1, 0, 0) end,
          getVelocity = function() return vec3(v2Vel, 0, 0) end,
          queueLuaCommand = function(_, c) cmds2[#cmds2 + 1] = c end,
        }
      end
      getObjectByID = function(id) return objs[id] end
      return cmds1, cmds2
    end

    local function countPat(list, pat)
      local n = 0
      for _, s in ipairs(list) do
        if s:find(pat, 1, true) then n = n + 1 end
      end
      return n
    end

    -- 1a. Dwelling vehicle excluded from ai.laneChange on multi-lane non-highway road
    local dwellCmds = setupScene({ highway = false }, vec3(100, -1.8, 0), 16, vec3(125, -1.8, 0), 10)
    local isDwell1 = function(id) return id == 1 end
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell1)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell1)
    T.check(countPat(dwellCmds, 'ai.laneChange') == 0 and countPat(dwellCmds, 'ai.driveInLane("on")') == 0,
      'dwelling exclusion (urban): dwelling vehicle receives neither ai.laneChange nor ai.driveInLane("on")')

    -- 1b. Dwelling vehicle excluded from ai.driveInLane("on") on highway
    local dwellHwyCmds = setupScene({ highway = true, unlimited = true, limit = 36.11 }, vec3(100, -1.8, 0), 20, vec3(125, -1.8, 0), 15)
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell1)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell1)
    T.check(countPat(dwellHwyCmds, 'ai.laneChange') == 0 and countPat(dwellHwyCmds, 'ai.driveInLane("on")') == 0,
      'dwelling exclusion (highway): dwelling vehicle receives neither ai.laneChange nor ai.driveInLane("on")')

    -- 1c. Non-dwelling car still sees dwelling vehicle in `all` and overtakes it
    local passerCmds, dwellLeadCmds = setupScene({ highway = false }, vec3(100, -1.8, 0), 16, vec3(125, -1.8, 0), 5)
    local isDwell2 = function(id) return id == 2 end
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell2)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, isDwell2)
    T.check(countPat(passerCmds, 'ai.laneChange') == 1 and countPat(dwellLeadCmds, 'ai.laneChange') == 0,
      'dwelling exclusion: passing car still sees and overtakes slow dwelling vehicle')

    -- 2. Left lane-change overtake in RHT queues toggle_left_signal(1) and auto-cancels after BLINK_DURATION_S (2.0 s)
    local rhtPassCmds = setupScene({ highway = false }, vec3(100, -1.8, 0), 16, vec3(125, -1.8, 0), 10)
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, nil)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, nil)
    T.check(countPat(rhtPassCmds, 'toggle_left_signal(1)') == 1 and countPat(rhtPassCmds, 'ai.laneChange(') == 1,
      'RHT overtake pass: queues toggle_left_signal(1) alongside ai.laneChange')
    O.update(14.5, { [1] = true, [2] = true }, nil, nil, false, nil, nil, nil)
    T.check(countPat(rhtPassCmds, 'toggle_left_signal(0)') == 0,
      'RHT overtake pass: does not cancel signal before BLINK_DURATION_S (2.0 s)')
    O.update(15.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, nil)
    T.check(countPat(rhtPassCmds, 'toggle_left_signal(0)') == 1,
      'RHT overtake pass: auto-cancels with toggle_left_signal(0) at BLINK_DURATION_S (2.0 s)')

    -- 3a. Rechtsfahrgebot merge-right in RHT queues toggle_right_signal(1) and cancels after 2.0 s
    local rhtMergeCmds = setupScene({ highway = false }, vec3(100, 1.8, 0), 16, nil, nil)
    local truckPersona = function(id) return id == 1 and { persona = 'truck', overtakeAllowed = false } or nil end
    O.update(10.0, { [1] = true }, nil, nil, false, nil, truckPersona, nil)
    O.update(11.0, { [1] = true }, nil, nil, false, nil, truckPersona, nil)
    T.check(countPat(rhtMergeCmds, 'toggle_right_signal(1)') == 1 and countPat(rhtMergeCmds, 'ai.laneChange(') == 1,
      'RHT Rechtsfahrgebot merge-right: queues toggle_right_signal(1) alongside ai.laneChange')
    O.update(12.5, { [1] = true }, nil, nil, false, nil, truckPersona, nil)
    T.check(countPat(rhtMergeCmds, 'toggle_right_signal(0)') == 0,
      'RHT Rechtsfahrgebot merge-right: holds signal before BLINK_DURATION_S')
    O.update(13.0, { [1] = true }, nil, nil, false, nil, truckPersona, nil)
    T.check(countPat(rhtMergeCmds, 'toggle_right_signal(0)') == 1,
      'RHT Rechtsfahrgebot merge-right: cancels with toggle_right_signal(0) after BLINK_DURATION_S')

    -- 3b. Rechtsfahrgebot merge in LHT queues toggle_left_signal(1) and cancels after 2.0 s
    local lhtMergeCmds = setupScene({ highway = false }, vec3(100, -1.8, 0), 16, nil, nil)
    O.update(10.0, { [1] = true }, nil, nil, true, nil, truckPersona, nil)
    O.update(11.0, { [1] = true }, nil, nil, true, nil, truckPersona, nil)
    T.check(countPat(lhtMergeCmds, 'toggle_left_signal(1)') == 1 and countPat(lhtMergeCmds, 'ai.laneChange(') == 1,
      'LHT Rechtsfahrgebot merge: queues toggle_left_signal(1) alongside ai.laneChange')
    O.update(13.0, { [1] = true }, nil, nil, true, nil, truckPersona, nil)
    T.check(countPat(lhtMergeCmds, 'toggle_left_signal(0)') == 1,
      'LHT Rechtsfahrgebot merge: cancels with toggle_left_signal(0) after BLINK_DURATION_S')

    -- 4. Becoming dwelling clears pending blink without sending toggle_*_signal(0)
    local becomeDwellCmds = setupScene({ highway = false }, vec3(100, -1.8, 0), 16, vec3(125, -1.8, 0), 10)
    local dwellingActive = false
    local dynDwell = function(id) return id == 1 and dwellingActive end
    O.update(10.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, dynDwell)
    O.update(13.0, { [1] = true, [2] = true }, nil, nil, false, nil, nil, dynDwell)
    dwellingActive = true
    O.update(13.5, { [1] = true, [2] = true }, nil, nil, false, nil, nil, dynDwell)
    O.update(15.5, { [1] = true, [2] = true }, nil, nil, false, nil, nil, dynDwell)
    T.check(countPat(becomeDwellCmds, 'toggle_left_signal(1)') == 1 and countPat(becomeDwellCmds, 'toggle_left_signal(0)') == 0,
      'becoming dwelling clears pending signalOffAt without overwriting courier blinkers/hazards')
  end

  O.reset()
  for k, val in pairs(sg) do _G[k] = val end
end

T.done('test_overtake')
