# 0002. Expand bulk sends in a separate iterator tier, in chunks

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

A campaign ("users inactive for 7 days, on Android, in Bangalore") must be turned into one message per matching user,
up to 100 million. Walking that many user rows takes a long time and a lot of read load. The control service's job is
to accept requests; the users database's job is to serve the product.

## Considered options

1. **Control service iterates** over the users table itself.
2. **Iterator tier, one job per campaign.** Control puts one bulk job on a bulk queue; an iterator takes it and walks
   the whole cohort.
3. **Iterator tier, chunked jobs.** Control splits the campaign into user-ID ranges of 100,000 and enqueues one job per
   range. Many iterators work on one campaign at once.

| | Control iterates | One job per campaign | Chunked jobs |
|---|---|---|---|
| Control blocked during a campaign | Yes | No | No |
| Parallelism within one campaign | 1 | 1 iterator | Up to 1,000 iterators (100M / 100k) |
| Work redone if an iterator crashes | Whole campaign | Up to the whole campaign | At most one chunk (100k users) |
| Progress reporting | Hard | Coarse | Chunks done / chunks total |

## Decision

In the context of campaigns of up to 100 million users, facing long scans and crashes mid-scan, I chose a separate
iterator tier fed by chunked jobs on its own bulk queue, reading a replica of the users database, over iterating in
the control service or one job per campaign, to keep control and the production database unaffected and to bound the
work a crash can repeat, accepting a second queue, a second worker type, and range splitting in control.

## Consequences

- A crashed iterator redoes at most one chunk. The duplicates that chunk could produce are removed by the tracker
  ([ADR 0004](0004-guarantee-per-priority.md)).
- Iterators read a **replica**, so a campaign scan never competes with product traffic. Replica lag only means a user
  who signed up seconds ago may miss the campaign. Acceptable.
- The iterator also applies opt-outs and channel preferences while building the cohort, so an unsubscribed user is
  never enqueued.
- The queue the workers read never changes shape. A new kind of send (scheduled, event-triggered) is a new producer in
  front of it, not a change to the workers.
- **Revisit** the chunk size if ID ranges are very uneven (for example, most users in a few ranges after a migration):
  split by count instead of by range.
