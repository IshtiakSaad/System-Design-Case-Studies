# 0003. Scale Redis with Cluster sharding sized for throughput; replicas only for failover

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Every check is a write: each script updates its key. Peak load is about 50k API requests/s, each checked twice (the
gateway's per-IP fixed window and the service's token bucket), so about 100k script runs/s.

Measured locally (README E4, E5): one Redis node runs 38–40k token bucket checks/s and 64–91k fixed window checks/s.
Active state is about 0.45 GB in total (2M active buckets x 173 B + 1M active IPs x 101 B). Data fits on one node;
compute does not.

## Considered options

1. **One bigger node (vertical).** Redis runs scripts on one thread, so more cores do not help; a faster core helps a
   little. Not enough for 100k script runs/s on these numbers.
2. **Read replicas.** Add read capacity. Every check writes, so each replica would copy the load without removing any.
3. **Client-side sharding, `hash(key) mod N`, with the shard list read from a config file at startup.** Simple. But
   adding a shard means every caller must reload the list at once, callers disagree while the change rolls out, and
   about 1 - 1/(N+1) of keys move and reset.
4. **Redis Cluster.** 16,384 hash slots spread over shards. Cluster-aware clients learn the slot map and follow
   `MOVED` redirects. Resharding moves slots *with their data* while serving traffic.

## Decision

In the context of a write-only workload whose data fits one node but whose script throughput does not, I chose Redis
Cluster, sized by checks per second, with one replica per shard used only for failover, over a bigger node, read
replicas, or client-side `mod N` sharding, to scale the bottleneck (writes) and add shards without restarting callers,
accepting the cost of running a cluster and a cluster-aware client in every caller.

## Consequences

- Sizing rule: shards = ceil(sum over rules of checks/s / measured checks/s per node / 0.5). The 0.5 leaves headroom
  for spikes and for a shard taking over a failed peer's slots. With this design's numbers:
  50k/64k + 50k/38k = 2.1 busy nodes, so 2.1 / 0.5 = 4.2, rounded up to **5 shards**.
- Each script touches one key, and keys carry a hash tag (`rl:{identity}:...`), so no check ever spans shards.
- Replicas are never read from. They exist so a failed primary is replaced in seconds. Replication is asynchronous, so
  a failover can lose the last few counter updates: some clients get a small extra allowance once. Acceptable.
- The laptop throughput figures are an upper bound from pipelined `redis-benchmark`. **Revisit** the shard count after
  measuring on production hardware with unpipelined traffic from many clients.
