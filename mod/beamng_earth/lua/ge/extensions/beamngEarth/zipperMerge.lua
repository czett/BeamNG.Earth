-- Zipper merge (`Reißverschlussverfahren`) guidance for Autobahn roadworks (`Baustellen`).
-- Autobahn work zones close the left lane by default; the legal approach is a stepped speed cascade
-- (120 -> 100 -> 80 ...) before a taper, then cars already in the closing lane merge right only at the taper while the
-- through lane lets them in. Pure module: no engine requires, so the tests run the decisions directly.
local M = {}

M.CLOSING_SIDE = 'left'      -- Autobahn roadworks close the left lane by default
M.STEPS = { 120, 100, 80, 60, 50, 30 }

-- Highest step strictly below limitKph (120 -> 100, 100 -> 80, 80 -> 60, 50 -> 30), nil when none.
function M.nextStep(limitKph)
  local l = tonumber(limitKph)
  if not l then return nil end
  local best
  for _, s in ipairs(M.STEPS) do
    if s < l and (not best or s > best) then best = s end
  end
  return best
end

-- The cascade of steps between the approach limit and the Autobahn work limit (80): 120 -> {100, 80}. The lowest
-- Autobahn work limit is 80, so the cascade never runs below it (Clamp to the steps present).
function M.stepSteps(limitKph)
  local l = tonumber(limitKph)
  if not l then return {} end
  local out = {}
  for _, s in ipairs(M.STEPS) do
    if s < l and s >= 80 then out[#out + 1] = s end
  end
  return out
end

-- Metres before the zone to start a step: at least 150 m, else 2.2 s of the step's own limit.
function M.stepDownDistance(limitKph)
  return math.max(150, (tonumber(limitKph) or 80) * 2.2)
end

-- The taper the closing lane feeds into: at least 80 m, else 2.5 s of the approach speed.
function M.taperLength(speedKph)
  return math.max(80, (tonumber(speedKph) or 0) * 2.5)
end

-- Active inside the taper and just past its start (distanceToTaper in metres, positive before the taper).
function M.active(distanceToTaper, speedKph)
  local d = tonumber(distanceToTaper)
  if not d then return false end
  return d <= M.taperLength(speedKph) and d >= -10
end

-- The sideways shift (m, + right) that takes a car in the closing lane into the open lane at the taper.
-- Closing-side 'left' (right-hand traffic): lane 0 moves right (+0.90 lane widths); closing-side 'right': the
-- rightmost lane moves left (-0.90 lane widths). Other lanes keep their line (0).
function M.zipperShift(laneIndex, laneCount, laneWidth, closingSide)
  local n, w = tonumber(laneCount), tonumber(laneWidth)
  if not n or n < 2 or not w then return nil end
  local k = tonumber(laneIndex) or 0
  local side = closingSide or M.CLOSING_SIDE
  if side == 'right' then
    if k == n - 1 then return -0.90 * w end
    return 0
  end
  if k == 0 then return 0.90 * w end
  return 0
end

-- The shift to queue when the taper is active, else nil.
function M.zipperGuidance(distanceToTaper, laneIndex, laneCount, laneWidth, speedKph, closingSide)
  if not M.active(distanceToTaper, speedKph) then return nil end
  return M.zipperShift(laneIndex, laneCount, laneWidth, closingSide)
end

return M
