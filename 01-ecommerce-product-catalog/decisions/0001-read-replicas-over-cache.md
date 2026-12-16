# 0001. Scale catalogue reads with read replicas, not a cache

- **Status:** Accepted
- **Date:** 2026-12-12

## Context

Customers only read; one owner writes a few times a day. When one database node cannot take the read load,
something has to absorb it. The catalogue is hot and tolerates brief staleness, but reading 100 KB from a database
is not expensive.

## Considered options

1. **Read replicas.** The primary streams every change to replicas; the backend spreads reads across them.
2. **Cache in front of the database** (e.g. Redis). The backend reads from the cache and falls back to the database
   on a miss.

| | Read replicas | Cache |
|---|---|---|
| Keeping copies fresh | Automatic: the primary replicates every write | Application must invalidate or update keys on every write |
| Staleness | Replication lag, usually short | Until invalidation or TTL |
| Scaling reads | Add a replica | Add cache capacity |
| New code | Two connection pools, random choice | Cache reads, miss handling, invalidation on every write path |

## Decision

Use read replicas. In the context of a read-heavy catalogue with rare writes, facing read load beyond one node, I
chose read replicas over a cache, to scale reads without invalidation code, accepting a short replication lag and
one more database node to operate.

## Consequences

- No invalidation logic to write or get wrong.
- Customers may see an old value for the length of the replication lag; acceptable for a catalogue.
- The owner must not read from a replica right after editing; handled in [ADR 0003](0003-primary-also-serves-reads.md).
- **Revisit when** reads become expensive (large joins, rendered pages) or replicas stop keeping up; then a cache
  earns its invalidation cost.
