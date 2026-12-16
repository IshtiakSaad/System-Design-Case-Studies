# 0001. Deliver asynchronously: self-contained messages, stateless workers

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

Sending means calling a third-party provider (email, push, SMS) over the network. Those calls are slow and sometimes
fail; providers go down for minutes at a time. The control service also has to accept new requests from every team.
If it sends itself, every request waits on the slowest provider, and a provider outage turns into a control-service
outage while it retries.

## Considered options

1. **Control service sends directly** through provider SDKs.
2. **Queue + workers, workers look things up.** The message holds only IDs; each worker reads the template, the user
   and their contact details before sending.
3. **Queue + workers, self-contained messages.** Control (or the iterator, [ADR 0002](0002-chunked-bulk-iterators.md))
   resolves everything first. The message holds the rendered body, the channel and the destination address. Workers
   only send.

| | Direct | Workers look up | Self-contained |
|---|---|---|---|
| Control blocked by slow providers | Yes | No | No |
| Database reads per send | 0 (in control) | 2-3 per worker per send | 0 in workers |
| Worker state / dependencies | n/a | Template DB, users DB | Provider SDKs only |
| Message size | n/a | Small (IDs) | Larger (rendered body, about 1-5 KB) |
| Retry on provider failure | Control retries, blocks | Worker retries | Worker retries |

## Decision

In the context of slow, unreliable providers and a control service that must stay responsive, I chose a queue with
self-contained messages and stateless workers over direct sends or workers that look up data, to keep control free and
let workers scale by count alone, accepting larger messages and the fact that a message reflects the user's data at
render time, not at send time.

## Consequences

- Workers can be added or removed freely; any worker can take any message.
- A provider outage delays delivery instead of losing it: the worker does not delete the message, and it reappears
  after the visibility timeout. After 5 failed attempts it moves to a dead-letter queue and an alert fires.
- The queue gives at-least-once delivery, so a message can be delivered to a worker twice. Duplicates are handled by
  [ADR 0004](0004-guarantee-per-priority.md).
- A user who changes their email between render and send gets the message at the old address. Acceptable for the
  minutes a message normally waits; **revisit** if queues routinely hold messages for hours.
