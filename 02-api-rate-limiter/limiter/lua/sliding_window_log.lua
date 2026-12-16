-- Sliding window log: exact, but stores one entry per allowed request.
-- Used only for small limits where exactness matters, such as login attempts
-- (ADR 0002). Memory per key grows with the limit.
--
-- KEYS[1]  sorted set: member = request id, score = time in ms
-- ARGV[1]  limit       requests allowed in any window (integer > 0)
-- ARGV[2]  window_ms   window length in ms (integer > 0)
-- ARGV[3]  request_id  unique per request. Two requests with the same id would
--                      collapse into one entry and undercount.
--
-- Returns { allowed, remaining, retry_after_ms, reset_ms }
--   reset_ms  ms until the oldest entry leaves the window and frees a slot

local limit  = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local member = ARGV[3]

local t   = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)   -- integer ms

-- Keep entries in (now - window, now]; drop everything older.
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local count = redis.call('ZCARD', KEYS[1])

if count < limit then
  redis.call('ZADD', KEYS[1], now, member)
  redis.call('PEXPIRE', KEYS[1], window)
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return { 1, limit - count - 1, 0, tonumber(oldest[2]) + window - now }
end

local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
local retry  = tonumber(oldest[2]) + window - now
return { 0, 0, retry, retry }
