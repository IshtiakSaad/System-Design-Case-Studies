-- Sliding window counter: two fixed-window counts, with the previous one
-- weighted by how much of it still overlaps the sliding window.
--
--   estimate = curr + prev * (window - into) / window
--
-- It assumes requests in the previous window were spread evenly, so it is an
-- approximation, but it removes the fixed window's 2x edge burst with only
-- three small fields per key. Windows are aligned to Redis's clock
-- (floor(now / window_ms)), and all state lives in one hash, so the script
-- touches only the key it was given.
--
-- KEYS[1]  hash with fields `win` (window index), `curr`, `prev`
-- ARGV[1]  limit       requests allowed per sliding window (integer > 0)
-- ARGV[2]  window_ms   window length in ms (integer > 0)
-- ARGV[3]  cost        units this request uses (1 <= cost <= limit)
--
-- Returns { allowed, remaining, retry_after_ms, reset_ms }
--   retry_after_ms  a hint: the estimate decays smoothly, so it is computed,
--                   not exact, and may be optimistic near a window edge
--   reset_ms        ms until the current aligned window rolls over

local limit  = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local cost   = tonumber(ARGV[3])

local t    = redis.call('TIME')
local now  = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)   -- integer ms
local win  = math.floor(now / window)
local into = now - win * window                     -- ms elapsed in the current window

local h      = redis.call('HMGET', KEYS[1], 'win', 'curr', 'prev')
local stored = tonumber(h[1])
local curr   = tonumber(h[2]) or 0
local prev   = tonumber(h[3]) or 0

if stored == nil then
  curr, prev = 0, 0
elseif win == stored + 1 then
  prev, curr = curr, 0                              -- rolled into the next window
elseif win > stored + 1 then
  prev, curr = 0, 0                                 -- idle for more than a window
elseif win < stored then
  win, into = stored, 0                             -- Redis's clock stepped back: stay put, weigh prev fully
end

local weight   = (window - into) / window           -- share of prev still inside the sliding window
local estimate = curr + prev * weight

local allowed, retry_after = 0, 0
if estimate + cost <= limit then
  curr    = curr + cost
  allowed = 1
else
  local room = limit - cost - curr
  if room >= 0 and prev > 0 then
    -- Wait until prev * (window - into') / window <= room.
    retry_after = math.ceil(window * (1 - room / prev)) - into
  else
    retry_after = window - into                     -- nothing frees up before the rollover
  end
  if retry_after < 1 then retry_after = 1 end
end

redis.call('HSET', KEYS[1], 'win', win, 'curr', curr, 'prev', prev)
redis.call('PEXPIRE', KEYS[1], window * 2)          -- after two idle windows the state is all zeros anyway

local remaining = math.max(0, math.floor(limit - (curr + prev * weight)))
return { allowed, remaining, retry_after, window - into }
