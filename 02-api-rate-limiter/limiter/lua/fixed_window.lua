-- Fixed window counter. Used where the window *is* the business rule, such as
-- a daily quota (ADR 0002). It allows up to 2x the limit across a window edge.
--
-- The window is anchored: it opens at a key's first request and lasts
-- `window_ms`. That needs no client clock and no window index in the key name,
-- so the script touches only the key it was given (safe on Redis Cluster).
-- Rejected requests are not counted, so retrying while blocked does not
-- extend the block.
--
-- KEYS[1]  counter key (string)
-- ARGV[1]  limit       requests allowed per window (integer > 0)
-- ARGV[2]  window_ms   window length in ms (integer > 0)
-- ARGV[3]  cost        units this request uses (1 <= cost <= limit)
--
-- Returns { allowed, remaining, retry_after_ms, reset_ms }

local limit  = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local cost   = tonumber(ARGV[3])

local current = tonumber(redis.call('GET', KEYS[1])) or 0

if current + cost > limit then
  local ttl = redis.call('PTTL', KEYS[1])
  if ttl == -1 then
    -- A counter without an expiry would block this client forever. It cannot
    -- come from this script, but repair it rather than trust every writer.
    redis.call('PEXPIRE', KEYS[1], window)
    ttl = window
  elseif ttl < 0 then
    ttl = 0
  end
  return { 0, math.max(0, limit - current), ttl, ttl }
end

if current == 0 then
  -- First request of the window: the counter and its expiry are created in
  -- one command, so no crash can leave a counter that never expires.
  redis.call('SET', KEYS[1], cost, 'PX', window)
else
  redis.call('INCRBY', KEYS[1], cost)        -- INCRBY keeps the existing TTL
end

return { 1, limit - current - cost, 0, redis.call('PTTL', KEYS[1]) }
