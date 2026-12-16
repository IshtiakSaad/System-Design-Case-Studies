# 0001. Ship the rate limiter as a library, not a service

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Every request passes through the rate limit check, so its cost is paid on every request: it sits on the hot path.
The check itself is small: build a key, run one atomic script on Redis, compare. All shared state already lives in
Redis, which every caller can reach directly.

Measured locally (README E3): a bare `PING` to Redis takes p50 0.53 ms; running a limiter script instead takes p50
0.58–0.69 ms. The network hop is most of the check's latency. The script is not.

## Considered options

1. **Rate limiter service.** Its own load balancer and servers; callers make an HTTP call that returns allow or reject.
2. **Library.** Code inside the gateway and each service that talks to Redis directly.

| | Service | Library |
|---|---|---|
| Hops per check | 3 (caller → limiter LB → limiter server → Redis), each crossed twice | 1 (caller → Redis) |
| Extra tiers to deploy, monitor, scale | 2 | 0 |
| Changing key layout or Redis addresses | One deploy | Roll out a new library version to every caller |
| Callers know Redis internals | No | Yes |

## Decision

In the context of a check that runs on every request, facing a requirement to add no more than one network hop, I
chose a library over a service, to keep the check at one Redis round trip with no extra tiers, accepting that every
caller holds the Redis layout and must upgrade the library to change it.

## Consequences

- One hop per check; nothing to scale except Redis ([ADR 0003](0003-redis-cluster-shard-for-throughput.md)).
- Key layout changes need care: version the key prefix (`rl:v2:...`) so old and new library versions never read each
  other's state with different meanings during a rollout.
- Every caller needs the library in its language. Keeping the logic in Lua means the Python, Go or Java wrapper is
  only key-building and argument passing, so a port is small and the algorithms cannot diverge.
- **Revisit when** callers in many languages make the wrapper a maintenance burden, or when the limiter needs state
  that cannot live in Redis (for example, adaptive limits computed from fleet-wide load).
