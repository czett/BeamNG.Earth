-- luajit mod/tests/test_emergency_corridor.lua  (Rettungsgasse corridor shaping)
local T = dofile((arg[0]:match('^(.*)[/\\]') or '.') .. '/testlib.lua')
local E = require('beamngEarth/emergencyCorridor')

T.check(E.TRIGGER_KPH == 15 and E.MIN_LANES == 2, 'trigger is < 15 km/h on >= 2 lanes')
T.check(math.abs(E.CORRIDOR_FRACTION - 0.55) < 1e-9, 'corridor fraction is 0.55 lane widths')

T.check(E.active(10, 3), 'active: crawling on a 3-lane carriageway')
T.check(E.active(14.9, 2), 'active: just under the trigger')
T.check(not E.active(15, 3), 'inactive: at the trigger speed')
T.check(not E.active(10, 1), 'inactive: single lane')
T.check(not E.active(nil, 3), 'inactive: unknown speed')

local w = 3.6
-- Right-hand traffic (leftHand false/nil): leftmost pulls left, rightmost pulls right, middle holds.
T.check(E.corridorShift(0, 3, w, false) == -0.55 * w, 'RHT: leftmost lane pulls left')
T.check(E.corridorShift(1, 3, w, false) == 0, 'RHT: middle lane holds')
T.check(E.corridorShift(2, 3, w, false) == 0.55 * w, 'RHT: rightmost lane pulls right')
T.check(E.corridorShift(0, 2, w, nil) == -0.55 * w, 'RHT: two lanes, left one pulls left')
T.check(E.corridorShift(1, 2, w, nil) == 0.55 * w, 'RHT: two lanes, right one pulls right')
-- Left-hand traffic mirrored.
T.check(E.corridorShift(0, 3, w, true) == 0.55 * w, 'LHT: leftmost lane pulls right')
T.check(E.corridorShift(2, 3, w, true) == -0.55 * w, 'LHT: rightmost lane pulls left')
T.check(E.corridorShift(0, 1, w, false) == nil, 'one lane: no corridor shift')
T.check(E.corridorShift(0, 3, nil, false) == nil, 'no lane width: nil')

T.check(E.guidance(true, 0, 3, w, false) == -0.55 * w, 'guidance: active left pull')
T.check(E.guidance(false, 0, 3, w, false) == nil, 'guidance: inactive -> nil')
T.check(E.warning() == 'Rettungsgasse', 'warning text')

T.done('test_emergency_corridor')
