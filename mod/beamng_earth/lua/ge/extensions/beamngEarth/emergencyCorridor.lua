-- Emergency corridor (`Rettungsgasse`, StVO § 11 Abs. 2): below 15 km/h on a multi-lane carriageway the leftmost
-- lane pulls left and the right lanes pull right, opening a middle corridor for responders. Pure module: no engine
-- requires, so the tests run the decisions directly.
local M = {}

M.TRIGGER_KPH = 15
M.MIN_LANES = 2
M.CORRIDOR_FRACTION = 0.55

-- Active when traffic crawls below the trigger on a road going at least two lanes our way.
function M.active(speedKph, lanesMyWay)
  local v, n = tonumber(speedKph), tonumber(lanesMyWay)
  if not v or not n then return false end
  return v < M.TRIGGER_KPH and n >= M.MIN_LANES
end

-- The sideways shift (m, + right): right-hand traffic pulls the leftmost lane left and the rightmost lane right,
-- middle lanes keep their line. Left-hand traffic mirrors it.
function M.corridorShift(laneIndex, laneCount, laneWidth, leftHand)
  local n, w = tonumber(laneCount), tonumber(laneWidth)
  if not n or n < 2 or not w then return nil end
  local k = tonumber(laneIndex) or 0
  local left = leftHand == true
  if k == 0 then
    return (left and 1 or -1) * M.CORRIDOR_FRACTION * w
  elseif k == n - 1 then
    return (left and -1 or 1) * M.CORRIDOR_FRACTION * w
  end
  return 0
end

-- The shift to queue when the corridor is active, else nil.
function M.guidance(active, laneIndex, laneCount, laneWidth, leftHand)
  if not active then return nil end
  return M.corridorShift(laneIndex, laneCount, laneWidth, leftHand)
end

-- The warning text the HUD/announcements show.
function M.warning() return 'Rettungsgasse' end

return M
