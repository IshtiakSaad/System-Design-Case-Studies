# 0004. Choose the delivery guarantee per priority: at-least-once for transactional, at-most-once for campaigns

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

Duplicates come from two places. A crashed iterator redoes its chunk and enqueues messages again. The queue itself
delivers at least once: a worker that sends and then crashes before deleting the message causes a second send.

No design can promise exactly-once delivery to a third-party provider: a crash between "the provider accepted it" and
"we recorded that" leaves the worker unable to know whether it was sent. So for each kind of message we must choose
which failure is worse, a **duplicate** or a **loss**.

- A payment receipt or appointment reminder must not be lost. A duplicate is tolerable.
- A marketing campaign must not be sent twice ("the worst kind of marketing"). Losing it for one user is tolerable.

The source material checks a tracker only in the iterator, before enqueueing. That removes most wasted work, but
messages enqueued and not yet sent when an iterator crashed are not in the tracker yet, and the queue's own
redeliveries bypass it entirely.

## Considered options

1. **Check in the iterator only** (source material). Cheap; leaks duplicates (above).
2. **Check in the worker only.** Catches every duplicate, but duplicates are built, queued and consumed first.
3. **Iterator filters, worker decides, and the worker's rule depends on the priority:**
   - P3 campaigns, **claim, then send**: the worker atomically sets the user's bit in the campaign's tracker
     (`SETBIT` returns the old bit). Old bit 1: drop. Old bit 0: send. A crash after the claim loses that user's
     message: **at most once**.
   - P1/P2, **send, then mark**: the worker skips if `sent:{notification_id}` exists, otherwise sends and then sets it
     with a 24-hour expiry. A crash after sending, before marking, causes a duplicate: **at least once**.

## Decision

In the context of at-least-once queues and crash-prone iterators, facing duplicates that hurt campaigns and losses
that hurt transactional messages, I chose to filter in the iterator and decide in the worker with a different rule per
priority (claim-then-send for campaigns, send-then-mark for transactional), over checking in only one place, to give
each kind of message the failure it can tolerate, accepting two rules to explain and a Redis call on every send.

## Consequences

| Priority | Guarantee | Duplicate possible? | Loss possible? |
|---|---|---|---|
| P1, P2 | At least once | Rarely: crash between send and mark | Only if retries run out (dead-letter queue, alerted) |
| P3 | At most once per user per campaign | No | Rarely: crash between claim and send |

- The iterator's check (`GETBIT`) is only an optimisation that keeps already-claimed users out of the queue. The
  worker's atomic claim is what makes the guarantee.
- **Revisit** for P1 if a provider supports idempotency keys: passing the notification ID would let the provider drop
  the duplicate itself.
