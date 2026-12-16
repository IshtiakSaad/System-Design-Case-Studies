# API rate limiter

| | |
|---|---|
| **Category** | Hot-path infrastructure, distributed counting, Redis |
| **Complexity** | Intermediate |
| **Status** | Library built and measured locally; system around it designed only |
| **Last updated** | 2026-12-16 |
| **Numbers** | Measured locally on 2026-12-16 (laptop, Docker, Redis 7.4.12), before the first commit; capacity figures are estimates built on those measurements |
| **Source** | The problem, the library-not-service decision, the Redis TTL store and sharding come from lecture 27 of a system design course. The algorithm choice per rule, the Lua implementation, failure handling, experiments and the corrections in section 10 are mine. |

## 1. TL;DR

A rate limiter for a public API (50k requests/s at peak, 10M API keys) that caps each client without adding a box
to the request path. The key decision is to make the limiter **a library, not a service**: the gateway and each
service run one atomic Lua script on a Redis Cluster shard, one network hop per check. Each rule gets the algorithm
that fits it: **token bucket** per API key and route, **fixed window** for a coarse per-IP ceiling, **sliding log**
for logins. Headline results: under a 20-thread race the scripts allowed exactly 100 of 100 every time, while the
naive read-then-write version let through 105–113. The hop, not the script, is most of a check's latency. Compute,
not memory, decides the shard count (about 5). The biggest gap: no load test on production hardware, and multi-region
is not designed.

## 2. Context and problem

A public weather-data API runs on a fleet of servers behind a load balancer. In one week:

1. A customer shipped a mobile app with a retry bug. Each install sent about 50 requests/s, the database hit 100% CPU
   and **every** customer saw timeouts.
2. A botnet tried 2 million passwords against `POST /login` in an hour.
3. Free-tier users scraped the whole dataset, on compute nobody paid for.

A rate limiter caps how many requests one client may make in a period and rejects the rest at once with
`429 Too Many Requests`. What makes it interesting is where it sits: **every request passes through it**, so
whatever it costs, every request pays. A limiter that protects the system but adds milliseconds to every call has
partly defeated its own purpose. So the question is: *how do you cap requests per client, accurately across many
servers, without adding latency or needless boxes?*

## 3. Goals and non-goals

**Goals**

1. Cap requests per API key and per route, with different limits per pricing tier.
2. Stop login brute force: limit attempts per account and per IP, exactly.
3. Stop floods before authentication with a coarse per-IP ceiling at the gateway.
4. Add at most one network hop to a request.
5. An outage of the limiter must not become an outage of the API.

**Non-goals**

1. **Billing quotas** ("1M calls per month"). Metering belongs to the billing pipeline and can be counted
   asynchronously; this limiter protects capacity in real time. Mixing them would put a third check on the hot path.
2. **Network-layer DDoS** (SYN floods, volumetric attacks). That is for the CDN or a scrubbing service; this limiter
   works at layer 7, after TLS, and is only as strong as the servers it runs on.
3. **Exact global limits across regions.** One region; see section 13.
4. **Queueing or delaying requests.** Over the limit means an immediate 429, not a wait (ADR 0002 on leaky bucket).
5. **Adaptive limits based on system load** (load shedding). Plausible, but a different control loop.

## 4. Requirements and numbers

| ID | Requirement | Kind |
|---|---|---|
| FR-01 | Limit each API key per route, with a burst size and a sustained rate per tier | Functional |
| FR-02 | Limit login attempts per account and per IP, exactly | Functional |
| FR-03 | Enforce a per-IP ceiling at the gateway, before authentication | Functional |
| FR-04 | Over the limit: `429`, `Retry-After`, `X-RateLimit-Limit/-Remaining/-Reset` | Functional |
| FR-05 | Developers declare limits per route, next to the route | Functional |
| FR-06 | Operators can see who is limited, reset a counter and allow-list a client | Functional |
| NFR-01 | Limits are global: N servers must not mean N times the limit | Accuracy |
| NFR-02 | At most one network hop per check; check p99 under 2 ms in the data centre (target) | Latency |
| NFR-03 | With Redis down, a check degrades within one timeout, then costs nothing | Availability |
| NFR-04 | Memory bounded by *active* clients, not all clients ever seen | Cost |
| NFR-05 | Throughput scales by adding nodes | Scalability |

**Traffic (assumption).** Peak 50k requests/s. Every request gets two checks: the gateway's per-IP fixed window and
the service's per-key token bucket. Login checks are a rounding error. So: 50k fixed window + 50k token bucket checks/s.

**Throughput (measured, E5).** One Redis node, this laptop: fixed window 64–91k checks/s, token bucket 38–40k
checks/s. Using the low ends, and a 50% utilisation target for headroom:

```text
busy nodes = 50k / 64k + 50k / 38k = 0.78 + 1.32 = 2.10
shards     = ceil(2.10 / 0.5)      = 5
```

**Memory (measured, E4).** Fixed window 101 B per key, token bucket 173 B per key. Assume 2M buckets and 1M IPs are
active at once (idle keys expire, NFR-04):

```text
2M x 173 B + 1M x 101 B = 346 MB + 101 MB = about 0.45 GB in total, about 90 MB per shard
even if all 10M keys were active: 10M x 173 B = 1.7 GB
```

**Conclusion: shard for compute, not data.** Every check is a write, and one node only runs so many scripts a
second; the data would fit on one node.

## 5. Design

![Architecture: clients reach the API gateway, whose limiter library checks a per-IP fixed window; the API service and auth service each run their own limiter library; all libraries talk directly to Redis Cluster shards; an admin service sits off the hot path](diagrams/architecture.svg)

*Each caller holds the limiter as a library and runs one atomic Lua script on the shard that owns the key: one hop.
The braces in `rl:{identity}:…` keep all of one identity's keys on one shard. Over the limit, the caller answers 429
at once; the gateway's rejections never reach a service. Limit rules are read from config at startup. Each caller box
stands for several identical servers.*

### Every box and its job

| Component | Its one job | Why it exists |
|---|---|---|
| Limiter library (in the gateway) | Per-IP fixed window; answer 429 before the request goes further | Cut work as early as possible: a rejected request never reaches a service |
| Limiter library (in each service) | Per-key token bucket and login sliding log; answer 429 | Per-route rules live with the route; one hop to Redis ([ADR 0001](decisions/0001-library-not-service.md)) |
| Lua scripts (in Redis) | Read, decide and write each counter as one atomic step | Concurrent servers must not race (E1, section 7) |
| Redis Cluster shards | Hold counters that expire when idle | Key-value, TTL, fast single-threaded writes; sharded for throughput ([ADR 0003](decisions/0003-redis-cluster-shard-for-throughput.md)) |
| One replica per shard | Take over if the primary fails | Failover only; never read from |
| Limit rules | Say which rule, algorithm and numbers apply to each route | Developers declare limits next to the code (FR-05) |
| Admin service | Show metrics; reset counters; allow-list clients | Humans need a UI; one server, off the hot path (FR-06) |

### The rules

| Layer | Identity | Algorithm | Limit | Why this algorithm ([ADR 0002](decisions/0002-algorithm-per-rule.md)) |
|---|---|---|---|---|
| Gateway | Client IP (IPv6: the /64 prefix) | Fixed window | 1,000 per 10 s | Far above honest traffic, so the 2x edge burst is harmless; cheapest script on every request |
| API service | API key + route, free tier | Token bucket | Burst 20, refill 100/min | Allows the app-startup burst, stops a retry loop within seconds |
| API service | API key + route, paid tier | Token bucket | Burst 100, refill 1,000/min | Same shape, bigger numbers |
| Auth service | Account, on `POST /login` | Sliding log | 5 per 15 min | Exact, and a 5-entry log is tiny |
| Auth service | Client IP, on `POST /login` | Sliding log | 20 per 15 min | Catches one IP spraying many accounts |

### Deliberately excluded

| Component | Decision | Reason |
|---|---|---|
| Rate limiter service (own load balancer and servers) | Excluded | 3 hops per check instead of 1; two tiers to run ([ADR 0001](decisions/0001-library-not-service.md)) |
| Read replicas for scale | Excluded | Every check writes; replicas copy load without removing any ([ADR 0003](decisions/0003-redis-cluster-shard-for-throughput.md)) |
| Client-side `hash mod N` with a shard list file | Excluded | Adding a shard needs every caller to reload at once; Cluster moves slots with their data |
| Disk-backed database | Excluded | Counters expire in seconds to minutes; losing them only resets windows |
| Local in-process counters | Excluded | N servers would allow N times the limit (NFR-01) |
| Leaky bucket queue | Excluded | Delays instead of rejecting; holds connections open on the hot path |

### Hot path: one request

![Hops per check: a limiter service costs 3 hops, the library costs 1](diagrams/hops.svg)

*Measured locally (E3): a bare `PING` to Redis is p50 0.53 ms; a limiter script is p50 0.58–0.69 ms. The hop is most
of a check's cost, so the service design would roughly triple it. Cost of the choice: every caller knows the Redis
layout ([ADR 0001](decisions/0001-library-not-service.md)).*

1. **Gateway.** The library takes the client IP, runs `fixed_window` on the shard that owns `rl:{ip:...}`. Over the
   limit: `429` with `Retry-After`, and the request stops here.
2. The gateway authenticates the request and forwards it.
3. **Service middleware.** The route's rule gives the identity (`key:<api key>:<route>`) and numbers. The library
   runs `token_bucket`. Over the limit: `429` with headers.
4. The handler runs. Every response carries `X-RateLimit-*` headers, so well-behaved clients slow down before they
   hit the limit.

If Redis is unreachable, the first check in each process waits one 50 ms timeout. A circuit breaker then skips Redis
for 1 s and allows requests at no cost ([ADR 0004](decisions/0004-fail-open-with-breaker.md)).

### Library API

```python
from limiter import RateLimiter, connect

limiter = RateLimiter(connect("redis://redis:6379/0", timeout_ms=50))   # no retries, 1 s breaker, fail open

d = limiter.token_bucket(f"key:{api_key}:GET /forecast", capacity=20, refill_per_sec=100 / 60)
if not d.allowed:
    return Response(status=429, headers=d.headers())      # Retry-After, X-RateLimit-*
```

`fixed_window`, `sliding_log` and `sliding_counter` have the same shape. Each returns a `Decision`
(`allowed, limit, remaining, retry_after_ms, reset_ms, degraded`). Code: [`limiter/ratelimit.py`](limiter/ratelimit.py).

### Data model

| Key | Type | Fields | Expiry | Measured size |
|---|---|---|---|---|
| `rl:{ip:203.0.113.7}:fixed_window` | string | count | the window, set on its first request | 101 B |
| `rl:{key:abc123:GET /forecast}:token_bucket` | hash | `tokens`, `ts` | time until full again, + 1 s | 173 B |
| `rl:{acct:42:login}:sliding_window_log` | sorted set | one member per allowed request, scored by time | the window | about 51 B per entry, plus the key |

The braces are a Redis Cluster hash tag: only the part inside them picks the slot, so all of one identity's keys sit
on one shard and no script ever spans two.

## 6. Key decisions

| Decision | Chosen | Rejected | Cost of the choice | Record |
|---|---|---|---|---|
| Where the logic runs | Library in each caller | Rate limiter service | Every caller knows the Redis layout; upgrades roll out to all callers | [ADR 0001](decisions/0001-library-not-service.md) |
| Which algorithm | One per rule; token bucket by default | One algorithm everywhere | Three scripts to maintain; token bucket costs about 2x the CPU of fixed window | [ADR 0002](decisions/0002-algorithm-per-rule.md) |
| How to scale Redis | Cluster, sized by checks/s; replicas for failover only | Bigger node; read replicas; `mod N` | A cluster to operate; cluster-aware clients | [ADR 0003](decisions/0003-redis-cluster-shard-for-throughput.md) |
| Redis unreachable | Fail open: no retries, 50 ms timeout, 1 s breaker | Fail closed; local fallback limiter | API unprotected during a Redis outage | [ADR 0004](decisions/0004-fail-open-with-breaker.md) |

## 7. Deep dive

### 7.1 Why every algorithm is a Lua script

Every algorithm reads state, decides, then writes. Two servers checking the same key at the same moment can both read
"99", both decide "under 100" and both write: the limit leaks. E1 measured exactly this with the lecture's
"count, then check" approach: 105–113 allowed out of a limit of 100, in all 10 trials.

Three ways to make it atomic in Redis:

| Option | Can branch on what it read? | Under contention |
|---|---|---|
| `MULTI` / `EXEC` | No: commands are queued before any of them runs | n/a |
| `WATCH` + retry | Yes | Retries pile up exactly when traffic is highest |
| **Lua script** | **Yes** | **Runs to completion with no other command in between** |

A single `INCR` is atomic and enough for the simplest fixed window, but nothing that reads two values (the token
bucket's `tokens` and `ts`) can do without a script. So every algorithm here is a script, with the same rules:

- **One key per script, passed in `KEYS`.** Redis Cluster routes a script by its declared keys; touching an undeclared
  key would break on a cluster. This is why the fixed window is *anchored* (it opens at a key's first request) and
  the sliding counter keeps its two windows in one hash, rather than putting a window number in the key name.
- **Redis's clock, not the caller's.** Scripts call `TIME`, so drift between app servers cannot skew a refill. (Needs
  Redis 5+, where scripts replicate their effects rather than their code.)
- **Expiry on every write.** Every key gets an expiry after which a missing key means the same as its state. Memory is
  bounded by active clients, with no cleanup job.
- **Short and O(1)** (the sliding log is O(log n) in its small window). A script blocks its shard while it runs.
- **Loaded once** with `EVALSHA`; after a restart wipes the script cache, the client reloads on `NOSCRIPT`
  (tested: `test_survives_script_cache_flush`).

### 7.2 Choosing the algorithm, with numbers

All four algorithms are implemented ([`limiter/lua/`](limiter/lua/)) and were measured the same way:

| Algorithm | Edge burst, limit 10/s (E2) | Memory per key (E4) | Checks/s per node (E5) | Bursts | Used for |
|---|---|---|---|---|---|
| Fixed window | **19** let through in 150 ms | 101 B | 64–91k | Uncontrolled, up to 2x | Per-IP gateway ceiling |
| Token bucket | 11 (10 refilled + 1.5 accrued) | 173 B | 38–40k | Tunable: `capacity` | API key + route (default) |
| Sliding window counter | 9 | 173 B | 38–60k | None | Not used; the close alternative |
| Sliding window log | 10 (exact) | about 51 B per entry | not measured | None | Login |

The E2 schedule: 1 request at t=0, 20 at t=0.90 s, 20 at t=1.05 s, all against a limit of 10 per second. The fixed
window let 19 through in 150 ms, because the second burst landed in a fresh window. The token bucket let through what
it is designed to allow: a full bucket (it had refilled), plus the rate times 0.15 s. Its burst is a parameter you
choose, not an accident of where the window edge falls.

**Why token bucket is the default:** real clients are bursty (an app fires about 10 calls on startup) but must be held
to a sustained rate. The token bucket expresses exactly that: `capacity` is the burst, `refill` the rate. The sliding
counter has no burst setting, so "100 per minute" either rejects the startup burst or lets a retry loop run
for most of a minute.

**Why fixed window at the gateway anyway:** it is the cheapest script (it is checked on every request), and its known
flaw, a 2x edge burst, is harmless on a ceiling of 1,000 per 10 s that honest clients never approach. Using it for a
tight limit would be a bug; ADR 0002 says so.

## 8. Results

**Test conditions.** Windows 10 laptop, Docker Desktop 29.7.2 with 8 CPUs, Redis 7.4.12 (`redis:7-alpine`), Python
3.12.10, redis-py 8.2.1. E1–E4 and E6 run from the host against the container. E5 runs `redis-benchmark` inside the
container (50 clients, pipeline 16, 1M random keys), so it is an **upper bound** for one node on this machine, not a
production figure. Each experiment was run 2–3 times; ranges are across runs.

| # | Experiment | Expected | Actual |
|---|---|---|---|
| E1 | 20 threads x 25 calls, limit 100: naive `GET` then `INCR` vs Lua scripts | Naive over 100; Lua exactly 100 | Naive **105–113** in 10/10 trials; fixed window and token bucket scripts **100** in 10/10 each |
| E2 | Window-edge burst, limit 10/s (schedule in 7.2) | Fixed 19, bucket 11, log 10, counter 9 | **19, 11, 10, 9** |
| E3 | Latency of one check from the host (p50 / p99) | Script adds little over the hop | PING 0.49–0.53 / 1.0–1.2 ms; scripts 0.58–0.69 / 1.0–2.2 ms |
| E4 | Redis memory per active key | Far more than the 8–20 B of raw data | Fixed window 101 B; token bucket 173 B; sliding counter 173 B; sliding log 5,240 B at 100 entries |
| E5 | Checks/s, one node | Scripts slower than `INCR` | `INCR` 338–608k; fixed window 64–91k; token bucket 38–40k; sliding counter 38–60k |
| E6 | Checks with Redis unreachable | About 50 ms (the timeout) | **4.4–5.5 s** with redis-py defaults (section 10); 60 ms with `connect()`; 0.00 ms after the first with the breaker |

Correctness tests: 21 pass against a real Redis ([`tests/test_ratelimit.py`](tests/test_ratelimit.py)), including
the concurrency race for all four algorithms, refill, expiry, edge cases, fail open and closed, the breaker, and
reload after a script cache flush.

**Reproduce**

```bash
docker run -d --rm --name rl-redis -p 6379:6379 redis:7-alpine
pip install -e ".[dev]"
pytest                                        # correctness (uses DB 15, flushes it)
python experiments/run_experiments.py         # E1-E4, E6
sh experiments/throughput.sh rl-redis         # E5
```

`REDIS_URL` overrides the default `redis://localhost:6379/15`.

## 9. Failure modes

| Failure | Expected behaviour | Acceptable? | Verified |
|---|---|---|---|
| Redis unreachable (all shards) | First check per process waits 50 ms, then the breaker allows everything at no cost; retry Redis every 1 s | Yes: API stays up, unprotected; alert fires | Yes (E6, breaker tests) |
| One shard's primary fails | Replica promoted after Cluster's node timeout; checks for that shard's keys fail open meanwhile | Yes | Fail-open path yes; failover no |
| Failover loses recent writes | Async replication drops the last updates; some clients get a small extra allowance once | Yes: counters are disposable | No |
| Redis slow, not down | Checks wait up to 50 ms; a timeout trips the breaker | Yes, but p99 suffers until it trips | Timeout path yes (E6) |
| Redis restarted: script cache empty | Client sees `NOSCRIPT`, reloads the script, carries on | Required | Yes (test) |
| One huge client (hot key) | All its checks hit one shard; at about 38k checks/s it saturates that shard | Needs a mitigation if it happens; see section 13 | No |
| Redis clock steps backwards | Token bucket ignores negative elapsed time; sliding counter holds the current window | Yes | Code review only |
| Library versions disagree during a rollout | Different key meanings could corrupt state | Not without care: version the key prefix (`rl:v2:`) | No |
| Abuser rotates IPs | Per-IP ceiling bypassed; per-key and per-account limits still hold | Yes: the per-IP rule is only a ceiling | No |

## 10. What broke, and corrections from review

**Broke: failing open took about 5 seconds per request.**

- *Symptom.* E6 expected a check against an unreachable Redis to fail open in about 50 ms (the socket timeout). It
  took 4.4–5.5 s, every time. Under a Redis outage, every API request would have stalled for 5 s: the limiter's
  outage *would* have become the API's outage, the opposite of ADR 0004.
- *Cause.* In redis-py 8.2.1, connections created by `redis.Redis(host=...)` retry a failed command **10 times** with
  exponential backoff capped at 1 s. Connections created by `redis.Redis.from_url(...)` retry **0 times**. Same
  library, same timeouts, a 75x difference depending only on which constructor the caller used.
- *Fix.* `connect()` builds the client and pins `retry=Retry(NoBackoff(), 0)` explicitly, so nothing depends on a
  constructor's defaults. A circuit breaker skips Redis for 1 s after a failure, so during an outage only the first
  check per process waits at all.
- *Regression tests.* `test_fails_open_quickly_when_redis_unreachable`, `test_breaker_skips_redis_during_cooldown`.

**Broke (by design, to measure it): read-then-write leaks.** The lecture's "count++, then check" written as `GET`,
compare, `INCR` let through 105–113 requests against a limit of 100 (E1). Every algorithm is now one Lua script;
`test_no_overshoot_under_concurrency` holds all four to exactly 100.

**Corrections to the source material:**

1. **Memory per key.** The lecture sizes entries as raw data: 8 B (user id + count) to 20 B (IP + count). Redis
   measured 101 B for a fixed window counter and 173 B for a token bucket hash (E4): 5–9x more, because each key also
   pays for its hash table entry, object header and expiry entry. The lecture's conclusion, *compute is the concern,
   not data*, still holds, because the TTL keeps only active keys in memory.
2. **`hash(user) mod 3` with a shard list in a config file.** Fine for teaching, and the lecture is right that moved
   counters just reset. But adding a shard means every caller must reload the list at the same moment, and callers
   disagree while the change rolls out. Redis Cluster's hash slots move with their data and clients follow
   redirects (ADR 0003).
3. **"Check at the proxy and in the service, combined."** Only with *different* identities per layer. If both increment
   the same key, every request counts twice and the effective limit halves. Here the gateway counts per IP and the
   service per API key.
4. **Fixed window as the algorithm.** Right as a starting point, but it allows 2x the limit across a window edge
   (E2: 19 against a limit of 10). Used here only where that is harmless.

## 11. Cross-cutting concerns

- **Security.** Client IP is taken from `X-Forwarded-For` only as written by our own load balancer, never as sent by
  the client. IPv6 clients are counted by /64, or one host could rotate through millions of addresses. Redis requires
  AUTH and TLS and is not reachable from the internet. Allow-listing in the admin service is a deliberate back door:
  admin login required, every change audited.
- **Consistency.** Best effort, by design: a limit holds exactly while Redis is healthy (E1). It can be exceeded
  slightly after a failover (lost async writes) and entirely during an outage (fail open). This trade is right for a
  capacity guard; it would be wrong for an authorization check.
- **Observability.** Metrics per rule: checks/s, 429 rate, degraded decisions, breaker trips, script latency;
  per shard: CPU and memory. Alerts: any degraded decisions for 1 min (the API is unprotected); a 429 spike on one
  rule (an attack, or a limit set too low); shard CPU above 50% (time to add a shard, ADR 0003).
- **Cost.** Five small-memory nodes plus replicas, sized by CPU. The token bucket's extra CPU over a fixed window costs
  about one shard at peak (ADR 0002).

## 12. Built / not measured / designed only

| Built and measured | Built, tested, not measured | Designed only |
|---|---|---|
| Four Lua scripts; Python library (`connect`, breaker, headers); E1–E6 | Fail-closed mode; `cost` weights; `NOSCRIPT` reload; key expiry | Gateway and middleware integration; rule config; Redis Cluster deployment and failover; admin service; metrics and alerts |

## 13. Scaling and open questions

- **At 10x traffic** (500k checks/s), these numbers give about 50 shards. Before adding them: measure on production
  hardware, then try **GCRA**, which behaves like the token bucket but stores one timestamp per key and is likely
  cheaper per check. Not yet measured.
- **Hot keys.** One client big enough to saturate a shard needs either a higher-level limit that stops it first, or
  local token leasing (each server takes 10 tokens at a time from Redis and spends them locally, trading accuracy for
  fewer calls).
- **Open: should login fail closed?** Failing open lets credential stuffing through during a Redis outage. A separate
  fail-closed limiter for `/login` may be the better trade (ADR 0004).
- **Open: multi-region.** One Redis per region with per-region budgets (global limit split by traffic share), or a
  global store with cross-region latency on every check. Not designed.
- **Open: changing limits without a deploy.** Rules are read at startup; a config push or a rules key in Redis would
  let operators tighten a limit during an incident.

## 14. Key takeaways

1. **Count the hops on the hot path.** The network hop is most of a check's latency (E3), so a separate limiter
   service with 3 hops would roughly triple it for nothing. A function plus shared state is a library, not a service.
2. **Atomicity first, algorithm second.** Read-then-write leaked 5–13% under concurrency (E1). One Lua script per
   check fixes it for every algorithm.
3. **Choose the algorithm per rule.** A bursty client limit, a cheap flood ceiling and an exact login limit want three
   different algorithms. One for all would get two of them wrong.
4. **Measure the defaults you inherit.** A client library's default retries turned "fail open in 50 ms" into a 5 s
   stall, and which default you got depended on the constructor.
5. **Shard for the bottleneck.** With every check a write and per-key memory measured, compute, not data, sets
   the shard count.

## 15. Revision history

| Date | Change |
|---|---|
| 2026-12-16 | First version: design, four ADRs, Lua scripts and Python library, 21 tests, experiments E1–E6, corrections from review |
| 2026-12-17 | Redrew diagrams in the shared style (`tools/diagrams.py`); explanations moved from the images into captions |
