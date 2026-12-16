# 0003. Priority lanes end to end: queue, worker pool and provider budget per priority

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

An appointment reminder and a 100-million-user marketing campaign must not share a line. With one queue drained at
5,000 sends/s, a reminder enqueued just after the campaign waits 10^8 / 5,000 = 20,000 s, about **5.6 hours**. Adding
workers shortens the wait but keeps every campaign message in front of the reminder.

There is a second shared resource the source material does not mention: **the provider account's send-rate limit**.
If the campaign's workers use the whole limit, reminders wait at the provider instead of in the queue, and the
provider answers 429.

## Considered options

1. **One queue.** Starves urgent messages (above).
2. **One queue with a priority field**, consumers pick high priority first. Managed queues such as SQS have no
   priority ordering, and even with it, a busy worker pool still processes in batches already fetched.
3. **Separate queue and worker pool per priority** (P1 transactional, P2 default, P3 marketing), sharing the
   provider limit.
4. **Option 3, plus a provider send budget per lane**: the account limit is split into one token bucket per lane,
   shared by all of that lane's workers.

## Decision

In the context of urgent and bulk messages that share queues, workers and provider quotas, I chose a separate lane per
priority with its own queue, worker pool and provider budget, over one queue, a priority field, or lanes that share the
provider limit, so that no amount of bulk traffic can stand in front of an urgent message anywhere on its path,
accepting three sets of queues and pools to run and provider capacity that sits unused when a lane is idle.

## Consequences

- With the illustrative provider limit of 5,000 sends/s split P1 1,000 / P2 1,000 / P3 3,000, a reminder waits only
  behind other P1 traffic (seconds), and a 100M campaign takes 10^8 / 3,000 = 33,333 s, about 9.3 hours. Campaigns
  are slow by design; their pace is a setting.
- Budgets are token buckets in Redis, the same mechanism as [case study 02](../../02-api-rate-limiter/). Workers take a
  token before each call and, if the provider still answers 429, back off for its `Retry-After`.
- Email transactional and marketing traffic often also use separate sending domains, so a campaign's spam complaints
  cannot damage the delivery of receipts.
- **Revisit** when P1 and P2 budgets sit idle most of the time: let P3 borrow unused tokens, with P1 able to reclaim
  them at once.
