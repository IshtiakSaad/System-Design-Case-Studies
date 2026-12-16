-- Token bucket with lazy refill. The default algorithm (ADR 0002).
--
-- A bucket holds up to `capacity` tokens and refills at `rate` tokens/second.
-- Each request spends `cost` tokens; an empty bucket means reject.
-- Nothing refills in the background: each call adds whatever accrued since the
-- previous call, so one key stores only two numbers.
--
-- KEYS[1]  bucket key, a hash with fields `tokens` and `ts`
-- ARGV[1]  capacity     largest burst allowed, in tokens (integer > 0)
-- ARGV[2]  rate         sustained refill, tokens per second (> 0, may be fractional)
-- ARGV[3]  cost         tokens this request needs (1 <= cost <= capacity)
--
-- Returns { allowed, remaining, retry_after_ms, reset_ms }
--   allowed         1 or 0
--   remaining       whole tokens left after this call
--   retry_after_ms  0 if allowed, else ms until `cost` tokens will be there
--   reset_ms        ms until the bucket is full again
--
-- Needs Redis >= 5: the script calls TIME before writing, which requires
-- effects replication (the default from 5.0, the only mode from 7.0).

local capacity = tonumber(ARGV[1])
local rate     = tonumber(ARGV[2])
local cost     = tonumber(ARGV[3])

-- Use Redis's clock, not the caller's: many app servers mean many drifting clocks.
local t   = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + tonumber(t[2]) / 1000      -- ms, fractional

local state  = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts     = tonumber(state[2])
if tokens == nil or ts == nil then
  tokens, ts = capacity, now                                   -- unknown key = full bucket
end

-- Lazy refill. max(0, ...) guards against Redis's clock stepping backwards.
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate / 1000)

local allowed, retry_after = 0, 0
if tokens >= cost then
  tokens  = tokens - cost
  allowed = 1
else
  retry_after = math.ceil((cost - tokens) * 1000 / rate)
end

local reset = math.ceil((capacity - tokens) * 1000 / rate)

redis.call('HSET', KEYS[1], 'tokens', string.format('%.6f', tokens),
                            'ts',     string.format('%.3f', now))
-- Once the bucket would be full again, a missing key means exactly the same
-- thing, so idle keys can expire and memory stays bounded by *active* clients.
redis.call('PEXPIRE', KEYS[1], reset + 1000)

return { allowed, math.floor(tokens), retry_after, reset }
