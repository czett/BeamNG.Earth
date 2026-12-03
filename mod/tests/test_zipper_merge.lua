-- luajit mod/tests/test_zipper_merge.lua  (Autobahn roadwork stepped limits & Reißverschluss merge guidance)
local T = dofile((arg[0]:match('^(.*)[/\\]') or '.') .. '/testlib.lua')
local Z = require('beamngEarth/zipperMerge')

T.check(Z.CLOSING_SIDE == 'left', 'default closing side is the left lane')
T.check(#Z.STEPS >= 3 and Z.STEPS[1] == 120, 'step ladder starts at 120 km/h')

-- nextStep: the highest step strictly below the given limit
T.check(Z.nextStep(120) == 100, 'nextStep(120) -> 100')
T.check(Z.nextStep(100) == 80, 'nextStep(100) -> 80')
T.check(Z.nextStep(80) == 60, 'nextStep(80) -> 60')
T.check(Z.nextStep(60) == 50, 'nextStep(60) -> 50')
T.check(Z.nextStep(50) == 30, 'nextStep(50) -> 30')
T.check(Z.nextStep(30) == nil, 'nextStep(30) -> none')
T.check(Z.nextStep(nil) == nil, 'nextStep(nil) -> none')

-- stepSteps: the cascade down to the Autobahn work limit
local s120 = Z.stepSteps(120)
T.check(#s120 == 2 and s120[1] == 100 and s120[2] == 80, 'stepSteps(120) -> {100, 80}')
local s100 = Z.stepSteps(100)
T.check(#s100 == 1 and s100[1] == 80, 'stepSteps(100) -> {80}')
T.check(#Z.stepSteps(nil) == 0, 'stepSteps(nil) -> empty')

-- stepDownDistance: at least 150 m, else 2.2 s of the step
T.check(Z.stepDownDistance(80) == 176, 'stepDownDistance(80) = 176 m')
T.check(Z.stepDownDistance(120) == 264, 'stepDownDistance(120) = 264 m')
T.check(Z.stepDownDistance(10) == 150, 'stepDownDistance floors at 150 m')
T.check(Z.stepDownDistance(nil) == 176, 'stepDownDistance(nil) uses the 80 km/h default')

-- taperLength: at least 80 m, else 2.5 s of the approach
T.check(Z.taperLength(0) == 80, 'taperLength floors at 80 m')
T.check(Z.taperLength(100) == 250, 'taperLength(100) = 250 m')
T.check(Z.taperLength(110) > Z.taperLength(100), 'taperLength is monotonic in speed')

-- active: inside the taper and just past its start
T.check(Z.active(100, 100), 'active 100 m before a 100 km/h taper')
T.check(Z.active(-5, 100), 'active just past the taper start')
T.check(not Z.active(-11, 100), 'inactive 11 m past the taper start')
T.check(not Z.active(300, 100), 'inactive far before the taper')
T.check(not Z.active(nil, 100), 'inactive with no distance')

-- zipperShift: closing-left moves lane 0 right, others hold their line
local w = 3.6
T.check(Z.zipperShift(0, 3, w, 'left') == 0.90 * w, 'closing-left: lane 0 moves right by 0.90 lane widths')
T.check(Z.zipperShift(1, 3, w, 'left') == 0, 'closing-left: middle lane holds')
T.check(Z.zipperShift(2, 3, w, 'left') == 0, 'closing-left: right lane holds')
T.check(Z.zipperShift(2, 3, w, 'right') == -0.90 * w, 'closing-right: rightmost lane moves left')
T.check(Z.zipperShift(0, 3, w, 'right') == 0, 'closing-right: left lane holds')
T.check(Z.zipperShift(0, 1, w, 'left') == nil, 'one lane: no zipper shift')
T.check(Z.zipperShift(0, 3, nil, 'left') == nil, 'no lane width: nil')

-- guidance combines both
T.check(Z.zipperGuidance(100, 0, 3, w, 100, 'left') == 0.90 * w, 'guidance: active closing-left lane 0 shift')
T.check(Z.zipperGuidance(400, 0, 3, w, 100, 'left') == nil, 'guidance: inactive far before the taper')
T.check(Z.zipperGuidance(-20, 0, 3, w, 100, 'left') == nil, 'guidance: inactive past the taper start')

T.done('test_zipper_merge')
