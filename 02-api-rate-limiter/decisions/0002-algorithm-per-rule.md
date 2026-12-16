# 0002. Choose the algorithm per rule: token bucket by default

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The system has three different limits, and they want different things:

- **Per API key and route** (the main limit). Legitimate clients are bursty: a mobile app fires about 10 calls when it
  opens. A retry-loop bug must still be stopped within seconds.
- **Per client IP at the gateway.** A coarse ceiling far above any honest client, there to stop floods before
  authentication. It runs on every request, so its cost matters most.
- **Login attempts per account and per IP.** Small limits (5 per 15 minutes) that attackers will probe for slack.

Measured locally (README section 8):

| | Edge burst, limit 10 (E2) | Memory per key (E4) | Checks/s per node (E5) |
|---|---|---|---|
| Fixed window | 19 | 101 B | 64–91k |
| Token bucket | 11 (capacity + refill) | 173 B | 38–40k |
| Sliding window counter | 9 | 173 B | 38–60k |
| Sliding window log | 10 | about 51 B per entry, plus the key | not measured |

## Considered options

1. **One algorithm for every rule** (whichever it is). Simpler to explain, but every rule then pays the costs of a
   choice made for a different rule.
2. **An algorithm per rule.**
   - Token bucket for API key + route: its two settings separate the burst (`capacity`) from the sustained rate
     (`refill`), which is exactly the bursty-but-bounded shape of real clients.
   - Fixed window for the per-IP ceiling: the cheapest script, and its 2x edge burst does not matter on a ceiling set
     far above honest traffic.
   - Sliding log for login: exact, and with a limit of 5 the per-key memory is tiny.

Sliding window counter was the close alternative for the main limit: similar cost, no edge burst. It lost because
"N per minute" cannot express "allow 20 at once, then about 1.7 per second", and the startup burst is real traffic.

Leaky bucket as a queue was excluded: it delays requests instead of rejecting them, which adds latency on the hot path
and holds connections open. It suits shaping our own calls *to* a strict third-party API, not admitting requests.

## Decision

In the context of three limits with different shapes, facing bursty legitimate clients, a hot-path cost budget and
small security limits, I chose a different algorithm for each rule (token bucket for API key + route, fixed window for
the per-IP ceiling, sliding log for login) over one algorithm everywhere, to fit each rule's traffic, accepting
three scripts to maintain and test instead of one.

## Consequences

- Each algorithm is one Lua script with the same return shape `{allowed, remaining, retry_after_ms, reset_ms}`, so
  callers do not care which one a rule uses.
- The token bucket costs about 1.5–2.4x the CPU of the fixed window per check on Redis (E5); this adds about one
  shard at peak ([ADR 0003](0003-redis-cluster-shard-for-throughput.md)).
- The 2x edge burst of the per-IP ceiling is accepted on purpose; it must never be used for a tight limit.
- **Revisit when** shard count is driven by token bucket CPU: GCRA (one timestamp per key) gives the same behaviour
  and is likely cheaper. Not yet measured.
