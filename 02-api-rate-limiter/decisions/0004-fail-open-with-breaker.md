# 0004. When Redis is unreachable, fail open fast, behind a circuit breaker

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The limiter cannot decide without Redis. Every request waits for the check, so a slow or failed check is felt by
every user. The limiter protects the API from overload; it is not an authorization check.

Measured locally (README E6), with Redis unreachable:

| Client setup | First check | Each later check |
|---|---|---|
| `redis.Redis(host=...)` defaults, 50 ms timeouts | 4.4–4.6 s | 4.4–5.5 s |
| `connect()`: no retries, 50 ms timeouts | 60 ms | 63 ms |
| `connect()` + 1 s circuit breaker | 60 ms | 0.00 ms |

## Considered options

1. **Fail closed:** reject everything while Redis is down. Protected, but the limiter's outage becomes a full API
   outage.
2. **Fail open:** allow everything while Redis is down. The API stays up but is unprotected for the duration.
3. **Fail open with a local fallback limiter** in each process. Rough protection during the outage, but per-process
   limits leak N times (N = number of servers), and it is a second implementation to keep correct.

And independently: whether each check during an outage waits for a timeout, or a circuit breaker skips Redis for a
cooldown after the first failure.

## Decision

In the context of a limiter that guards capacity rather than access, facing Redis outages, I chose to fail open, with
a no-retry client, a 50 ms timeout and a 1 s circuit breaker, over failing closed or a local fallback limiter, to keep
the API up and add no latency during the outage, accepting that the API is unprotected until Redis returns.

## Consequences

- During an outage the first check per process waits about one timeout; later checks cost nothing until the
  cooldown ends, when one check tries Redis again.
- Retries must stay off on this client: the library's defaults retried 10 times with backoff and turned a 50 ms
  fail-open into a stall of about 5 s (README section 10). `connect()` sets this explicitly.
- Every degraded decision is counted and alerted on: an unprotected API must be visible.
- `fail_open=False` exists per limiter for rules where a wrong "allow" is worse than an outage. **Revisit for login:**
  failing open there lets credential stuffing through during the outage, so a login-only fail-closed limiter may be
  the better choice.
