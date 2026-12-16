# Notification service

| | |
|---|---|
| **Category** | Asynchronous processing, fan-out, queues, delivery guarantees |
| **Complexity** | Intermediate |
| **Status** | Designed only (not built, not measured) |
| **Last updated** | 2026-12-17 |
| **Numbers** | Estimates and illustrative figures, labelled where used. Tracker sizes are computed from formulas; nothing is measured yet. |
| **Source** | The evolution from direct sends to queues, an iterator tier, priority lanes and a sent-tracker comes from lecture 28 of a system design course. The requirements analysis, chunked campaigns, the guarantee per priority, the bitmap tracker, provider budgets per lane and the corrections in section 10 are mine. |

## 1. TL;DR

A service that sends templated email, push and SMS notifications, to one user or to a cohort of 100 million. Control
renders and routes; **self-contained messages** go on queues; **stateless workers** call the providers. Campaigns are
split into 100k-user chunks that an **iterator tier** expands, reading a replica. Three **priority lanes** (queue,
worker pool and provider budget each) keep a reminder from waiting 5.6 hours behind a campaign. The key decision is to
**choose the delivery guarantee per priority**: transactional messages are sent at least once, campaigns at most once
per user, enforced by an atomic claim in a 12.5 MB per-campaign bitmap. The biggest known gap: none of it is built or
measured yet.

## 2. Context and problem

Product teams want to reach users: a password reset for one user, a payment receipt, or "everyone in Bangalore who has
not logged in for 7 days". One request can turn into 1 delivery or 100 million (its **fan-out**). Nobody runs their
own SMS network, so every delivery is a call to a third-party **provider** API: slow, rate-limited and sometimes down.

The stated problem asks for multiple channels, horizontal scaling and high fan-out. The two requirements that shape
the design most were never stated: **urgent messages must not wait behind bulk ones**, and **nobody should get the
same campaign twice**. Both were found by asking what would make users angry.

**The design in one table.** Each step is forced by the problem the step before it leaves behind:

| Step | Pressure | What it adds | Record |
|---|---|---|---|
| v0 | Control sends directly and blocks on slow, failing providers | (the starting point) | |
| v1 | Control must stay free while providers are slow | Queue + stateless workers, self-contained messages | [ADR 0001](decisions/0001-async-self-contained-messages.md) |
| v2 | Looping over 100M users blocks control | Bulk queue + iterator tier, chunked, on a replica | [ADR 0002](decisions/0002-chunked-bulk-iterators.md) |
| v3 | A campaign makes a reminder wait 5.6 hours | A queue and worker pool per priority | [ADR 0003](decisions/0003-priority-lanes-end-to-end.md) |
| v4 | A crashed iterator re-sends a campaign | Tracker; claim before send | [ADR 0004](decisions/0004-guarantee-per-priority.md), [ADR 0005](decisions/0005-bitmap-tracker.md) |
| v5 | Campaigns use up the provider quota | A provider budget per lane | [ADR 0003](decisions/0003-priority-lanes-end-to-end.md) |

## 3. Goals and non-goals

**Goals**

1. Teams create templates once and send by template ID, to one user or to a cohort.
2. Transactional messages arrive within seconds, whatever campaigns are running.
3. No user receives the same campaign twice; no transactional message is silently lost.
4. Users who opted out of marketing never receive it.
5. Scale horizontally to 100-million-user campaigns.

**Non-goals**

1. **Scheduling and quiet hours** ("send at 9 am local time"). A real need, but a scheduler in front of the bulk queue,
   not a change to delivery. See section 13.
2. **Delivery analytics** (opens, clicks, bounces). Providers report these by webhook; storing and reporting them is a
   separate pipeline.
3. **In-app notification inbox.** A stored feed users read later is a different product with a different data model.
4. **Frequency caps across campaigns** ("at most 3 marketing messages a week"). Plausible, and it would need a
   per-user counter; see section 13.
5. **Automatic failover between providers.** Each channel uses one provider account; section 13.

## 4. Requirements and numbers

| ID | Requirement | Where it came from |
|---|---|---|
| FR-01 | Create and edit templates with named variables | Stated |
| FR-02 | Send one notification to one user on a channel | Stated |
| FR-03 | Send a campaign to a cohort defined by a filter | Stated |
| FR-04 | The caller sets a priority: transactional, default or marketing | Unstated: found by asking what users would hate |
| FR-05 | Marketing skips users who opted out | Unstated: required by law in most markets |
| FR-06 | Campaign progress is visible while it runs | Unstated: a 9-hour job needs a progress bar |
| NFR-01 | Transactional latency: seconds, independent of campaign load | Unstated |
| NFR-02 | At most one copy of a campaign per user | Unstated |
| NFR-03 | Transactional messages never silently lost | Unstated |
| NFR-04 | Provider outages delay delivery, never lose it | Stated (as "reliable") |
| NFR-05 | Throughput scales by adding workers, up to the provider limit | Stated (as "horizontally scalable") |

**Templates (estimate).** Even 10,000 templates at about 500 B each:

```text
10,000 x 500 B = 5 MB   -> one small relational database
```

**The real ceiling: provider limits (illustrative).** Each provider account allows a fixed number of sends per
second, raised only on request. Assume 5,000 sends/s across the account. Workers beyond what that limit needs add
nothing, so pools are sized by the limit, not by CPU:

```text
calls in flight = 5,000/s x 0.1 s per call (assumed) = 500
workers         = 500 / 50 concurrent calls each     = 10
```

**Starvation with one queue.** A 100M campaign drained at 5,000/s holds the queue for

```text
10^8 / 5,000 = 20,000 s = 5.6 hours   -> any reminder queued behind it waits that long
```

**Campaign duration with lanes.** Split the limit P1 1,000/s, P2 1,000/s, P3 3,000/s:

```text
10^8 / 3,000 = 33,333 s = 9.3 hours per 100M campaign   -> slow by design, and a setting
```

**Tracker size per campaign** (100M users, computed; [ADR 0005](decisions/0005-bitmap-tracker.md)):

```text
exact set:          100M x 8 B = 800 MB raw, several GB in Redis
Bloom filter, 1%:   100M x 9.59 bits = 119.8 MB, and 1% of users wrongly skipped
bitmap:             100M x 1 bit     = 12.5 MB, exact
```

## 5. Design

### Final architecture

![Final architecture: control service, meta DB, users replica, bulk queue, iterators, three priority queues and worker pools, Redis for tracker bitmaps and send budgets, providers, dead-letter queue. Numbered badges mark the design step that added each part.](diagrams/architecture.svg)

*The numbered badges match the steps in [section 2](#2-context-and-problem): ① queue and stateless workers (v1),
② bulk tier (v2), ③ priority lanes (v3), ④ tracker (v4), ⑤ provider budgets (v5). Single sends go straight from
control to P1 or P2; campaigns go through the bulk queue and iterators to P3. All three worker pools use Redis and
the dead-letter queue; only P3's arrows are drawn. Iterators also read templates from the meta DB, and control reads
contact details from the users replica for single sends.*

Convention: each service box stands for several identical stateless servers; queues are managed (for example SQS).

### Every box and its job

| Component | Its one job | What forced it |
|---|---|---|
| Control service | Accept requests; render single messages; route by priority; split campaigns into chunks | Teams need one place to create and trigger notifications |
| Meta DB | Store templates and campaigns (status, chunk progress) | 5 MB of structured data: one relational node |
| Users replica | Serve contact details, opt-outs and cohort scans | Campaign scans must not load the production database |
| Bulk queue | Hold campaign chunks until an iterator is free | Iterating inside control blocked it ([ADR 0002](decisions/0002-chunked-bulk-iterators.md)) |
| Iterators | Turn one chunk into one rendered message per eligible user | Same |
| P1 / P2 / P3 queues | Hold messages per priority | One queue lets campaigns starve reminders ([ADR 0003](decisions/0003-priority-lanes-end-to-end.md)) |
| Worker pools | Take a budget token, check the tracker, call the provider | Slow, failing providers ([ADR 0001](decisions/0001-async-self-contained-messages.md)) |
| Redis | Tracker bitmaps per campaign; `sent:` keys for P1/P2; one send budget per lane | Duplicates ([ADR 0004](decisions/0004-guarantee-per-priority.md)); shared provider quota |
| Dead-letter queue | Hold messages that failed 5 times, for inspection and replay | A message that always fails must not retry forever |

### Deliberately excluded

| Component | Decision | Reason |
|---|---|---|
| Workers that look up templates and users | Excluded | Database reads on every send; workers stay dumb ([ADR 0001](decisions/0001-async-self-contained-messages.md)) |
| One priority-ordered queue | Excluded | Managed queues do not order by priority; batches already fetched still go first ([ADR 0003](decisions/0003-priority-lanes-end-to-end.md)) |
| Bloom filter tracker | Excluded | Dense user IDs make a bitmap exact and about 10x smaller ([ADR 0005](decisions/0005-bitmap-tracker.md)) |
| Exact-once delivery | Excluded | Impossible with external providers; each priority gets the failure it can tolerate instead ([ADR 0004](decisions/0004-guarantee-per-priority.md)) |
| Sharding the meta DB | Excluded | 5 MB |
| Stream processor (Kafka) for fan-out | Excluded | Per-message retries and visibility timeouts are what workers need; replay is not |

### API

| Method | Path | Caller | Notes |
|---|---|---|---|
| `POST` | `/templates` | Teams | Body: name, channel, subject and body with `{{ variables }}`. Returns `template_id` |
| `POST` | `/notifications` | Services | `user_id`, `template_id`, variables, priority (`P1` or `P2`). Returns `202` and `notification_id` |
| `POST` | `/campaigns` | Teams | `template_id`, cohort filter, priority (`P3` by default). Returns `202` and `campaign_id` |
| `GET` | `/campaigns/{id}` | Teams | Status, chunks done of total, sent and skipped counts |

### The message on a lane queue

Everything a worker needs, and nothing it must look up ([ADR 0001](decisions/0001-async-self-contained-messages.md)):

```json
{
  "notification_id": "c42-u81234567",
  "campaign_id": 42,
  "user_id": 81234567,
  "priority": "P3",
  "channel": "email",
  "to": "user@example.com",
  "subject": "We miss you",
  "body": "Hello Asha, order from XYZ and get 20% off!",
  "attempt": 1
}
```

### Data model

```sql
CREATE TABLE templates (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT        NOT NULL,
    channel     TEXT        NOT NULL,          -- email | android_push | ios_push | sms
    subject     TEXT,
    body        TEXT        NOT NULL,          -- Jinja-style {{ variables }}
    created_by  TEXT        NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE campaigns (
    id           BIGSERIAL PRIMARY KEY,
    template_id  BIGINT      NOT NULL REFERENCES templates(id),
    filter       JSONB       NOT NULL,         -- cohort definition
    priority     TEXT        NOT NULL DEFAULT 'P3',
    status       TEXT        NOT NULL,         -- queued | running | done | cancelled
    chunks_total INT         NOT NULL,
    chunks_done  INT         NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

| Redis key | Type | Meaning | Lifetime |
|---|---|---|---|
| `sent:{campaign_id}` | bitmap | Bit `user_id` is 1 once that user is claimed for the campaign | Campaign end + 30 days |
| `sent:n:{notification_id}` | string | A P1/P2 message was sent | 24 hours |
| `budget:{provider}:{lane}` | hash | Token bucket for the lane's share of the provider limit | While in use |

### Request flows

**An appointment reminder (P1).**

1. A service calls `POST /notifications` with priority `P1`.
2. Control reads the template (cached) and the user's contact details, renders the message and puts it on the P1
   queue. It returns `202`.
3. A P1 worker takes a token from `budget:{provider}:P1`, skips if `sent:n:{id}` exists, calls the provider, then sets
   `sent:n:{id}`. The reminder waits only behind other P1 traffic: seconds.

**A campaign (P3) to 100M users.**

1. A team calls `POST /campaigns`. Control stores the campaign, splits the user-ID space into 1,000 chunks of 100k and
   puts one job per chunk on the bulk queue. It returns `202` with the campaign ID.
2. An iterator takes a chunk and reads that ID range from the users replica, keeping only users who match the filter
   and have not opted out.
3. For each user, it checks `GETBIT sent:{campaign} user_id`. If the bit is 1, skip. Otherwise it renders and enqueues
   one message on P3.
4. When the chunk is done, it increments `chunks_done` and deletes the chunk job.
5. A P3 worker takes a token from the P3 budget and claims the user with `SETBIT sent:{campaign} user_id 1`. If the old
   bit was 1, it drops the message. Otherwise it calls the provider.

**An iterator crashes halfway through a chunk.** The chunk job was not deleted, so it reappears on the bulk queue and
another iterator starts the chunk again. Users already claimed are filtered out at step 3; users enqueued twice are
dropped by the claim at step 5. Section 7.1 counts the duplicates under each design.

## 6. Key decisions

| Decision | Chosen | Rejected | Cost of the choice | Record |
|---|---|---|---|---|
| How sends happen | Queue, self-contained messages, stateless workers | Control sends; workers look up data | Bigger messages; data is as of render time | [ADR 0001](decisions/0001-async-self-contained-messages.md) |
| How campaigns expand | Iterator tier, 100k-user chunks, on a replica | Control iterates; one job per campaign | A second queue and worker type | [ADR 0002](decisions/0002-chunked-bulk-iterators.md) |
| How urgent work is protected | A lane per priority: queue, pool and provider budget | One queue; priority field; shared provider quota | Idle reserved capacity; three pools to run | [ADR 0003](decisions/0003-priority-lanes-end-to-end.md) |
| What is guaranteed | At least once for P1/P2; at most once for P3 | One check in the iterator or the worker only | Two rules; a Redis call per send | [ADR 0004](decisions/0004-guarantee-per-priority.md) |
| How sends are tracked | One bitmap per campaign | Exact set; Bloom filter | Depends on dense integer user IDs | [ADR 0005](decisions/0005-bitmap-tracker.md) |

## 7. Deep dive

### 7.1 Guarantees: which failure does each message prefer?

A worker that crashes after the provider accepted a message, but before recording it, cannot know whether it was
sent. So exactly-once delivery to an external provider is impossible, and each kind of message must choose which
failure it can live with:

![Transactional messages: skip if marked, call the provider, then mark; a crash between sending and marking sends the message twice (at least once). Campaigns: claim the user, then call the provider; a crash between claiming and sending loses that one message (at most once).](diagrams/guarantees.svg)

*The only difference is the order of two steps. Where the crash window falls decides whether a failure becomes a
duplicate or a loss.*

| | Payment receipt, reminder (P1/P2) | Marketing campaign (P3) |
|---|---|---|
| Worse failure | Loss | Duplicate |
| Worker rule | Send, then mark (`sent:n:{id}`) | Claim (`SETBIT`), then send |
| Crash in the gap | Duplicate (rare) | One user misses one campaign (rare) |
| Guarantee | At least once | At most once per user per campaign |

**Counting duplicates after a crash** (illustrative). An iterator is enqueueing a 100k-user chunk. It has enqueued
60k when it crashes; workers have sent 40k of those. Another iterator restarts the chunk:

| Design | What the restart enqueues | Duplicates delivered |
|---|---|---|
| No tracker | All 100k | **60k** (everyone enqueued before the crash) |
| Iterator checks, worker marks after sending (source material) | 60k: the 40k never enqueued plus the 20k enqueued but not yet sent, since those are not marked | **20k**, plus any queue redeliveries |
| Iterator filters, P3 worker claims before sending (this design) | Same 60k | **0**: the second copy of each of the 20k finds its bit already set |

The iterator's check is an optimisation that keeps most duplicates out of the queue. **The worker's atomic claim is
the guarantee.**

### 7.2 Priority isolation must reach the provider

Separate queues and worker pools fix starvation in the queue. But all three pools call the same provider account,
and that account has one rate limit. If P3 workers use all of it, a reminder leaves the P1 queue at once and is then
rejected by the provider with `429`: starvation has moved, not gone.

So the provider limit is split into one token bucket per lane, shared by all of that lane's workers (the mechanism of
[case study 02](../02-api-rate-limiter/)):

| Lane | Budget (of 5,000/s, illustrative) | Effect |
|---|---|---|
| P1 transactional | 1,000/s | Reminders never compete with campaigns, anywhere on their path |
| P2 default | 1,000/s | |
| P3 marketing | 3,000/s | A 100M campaign takes 9.3 hours, at a pace you chose |

Workers take a token before each call; if the provider still answers `429`, they back off for its `Retry-After`.
For email, transactional and marketing traffic also go out on separate sending domains, so spam complaints about a
campaign cannot hurt the delivery of receipts.

## 8. Results

Not built yet. These are the experiments an implementation would run, with predictions written down first.

| # | Experiment | Prediction | Method | Actual |
|---|---|---|---|---|
| E1 | Reminder latency during a large campaign, one queue vs lanes | One queue: about queue depth / send rate (hours at full scale); lanes: seconds | Local queue, fake provider at a fixed rate, 1M-message campaign, then 1 P1 message | not measured |
| E2 | Duplicates after an iterator crash mid-chunk | No tracker 60%, iterator-only 20%, iterator + claim 0% of the chunk (7.1) | Kill the iterator at 60% enqueued and 40% sent; count provider calls per user | not measured |
| E3 | Tracker memory for 100M users | Bitmap 12.5 MB; Bloom 1% about 120 MB; set several GB | Fill each in Redis; `MEMORY USAGE` | not measured |
| E4 | Throughput as workers are added | Rises until the provider budget, then flat | Fake provider with a 5,000/s limit; 1 to 50 workers | not measured |
| E5 | P1 latency when P3 has used its whole budget | Unaffected | Saturate P3; send P1 messages; measure end to end | not measured |

## 9. Failure modes

| Failure | Expected behaviour | Acceptable? | Verified |
|---|---|---|---|
| Provider down | Workers fail; messages reappear after the visibility timeout; after 5 attempts they go to the dead-letter queue; alert | Yes: delayed, not lost (within queue retention) | no |
| Provider throttles (`429`) | Workers back off for `Retry-After`; lane budgets keep P1 within its share | Yes | no (E5) |
| Worker crashes after sending, before deleting the message | P1/P2: the message is redelivered, the `sent:n` check usually stops a second send; P3: the claim stops it | Yes | no |
| Iterator crashes mid-chunk | Chunk job reappears; the restart redoes at most 100k users; no duplicate delivered | Yes | no (E2) |
| Redis (tracker) down | P3 workers cannot claim: **pause P3** rather than risk duplicates. P1/P2 send without the `sent:n` check (more duplicates, no losses) | Yes | no |
| Users replica lagging | Users who just signed up or opted out seconds ago are handled on stale data | Opt-out lag: only seconds; worth alerting if lag grows | no |
| Control service down | No new requests accepted; queued messages keep flowing | Yes: stateless, several servers behind a load balancer | no |
| A campaign template renders badly | Every user gets the broken message | **Not acceptable**: preview and a test send to the team are required before launch (section 11) | no |

## 10. Corrections found in review

The design has not run, so nothing has broken yet. These are errors and gaps in the source material, and what each one
changed in this design:

| # | The source says | Actually | What it changed |
|---|---|---|---|
| 1 | 10,000 templates x 500 B is "about 50 KB" | It is 5 MB | Nothing: still one small database |
| 2 | The queue is first in, first out, and a failed message returns "at the head" | An SQS standard queue orders only best effort; a message reappears when its visibility timeout ends, not at the front | The design never depends on order |
| 3 | Delivery is guaranteed | At least once, within the queue's retention (SQS: 4 days by default, 14 at most), only if retries continue | Dead-letter queue after 5 attempts, with an alert |
| 4 | Check the tracker in the iterator, before enqueueing | Messages enqueued but not yet sent when an iterator crashes are not in the tracker yet; queue redeliveries skip the check | P3 workers claim atomically before sending ([ADR 0004](decisions/0004-guarantee-per-priority.md)) |
| 5 | A Bloom filter per campaign takes "1 MB, 2 MB, 5 MB" | For 100M users: 78 MB at 5%, 120 MB at 1% false positives | Bitmap: exact and 12.5 MB, because user IDs are dense ([ADR 0005](decisions/0005-bitmap-tracker.md)) |
| 6 | Dropping 5% of a campaign is fine | The 5% is a sizing choice, not a property of the filter | With a bitmap, 0% are dropped |
| 7 | An exact tracker is 800 MB per campaign | That is raw data; Redis per-key overhead makes a 100M-member set several GB ([case study 02](../02-api-rate-limiter/) measured about 100 B per key) | Strengthens the case for the bitmap |
| 8 | Add workers to scale | Throughput stops at the provider account's rate limit | Pools sized by provider budget, not CPU |
| 9 | Priority lanes end starvation | Not while lanes share one provider quota | A provider budget per lane ([ADR 0003](decisions/0003-priority-lanes-end-to-end.md)) |
| 10 | One bulk job per campaign | A crash can repeat the whole campaign's work; no parallelism within a campaign | 100k-user chunks ([ADR 0002](decisions/0002-chunked-bulk-iterators.md)) |
| 11 | (Not mentioned) | Marketing to users who opted out is illegal in many markets; workers need a destination address | Iterators apply opt-outs; messages carry `to` |

## 11. Cross-cutting concerns

- **Compliance.** Marketing honours opt-outs at cohort time and carries an unsubscribe link; transactional messages
  are exempt only when genuinely transactional. Unsubscribes write to the users primary at once.
- **Security and privacy.** Queue messages contain email addresses, phone numbers and message bodies: queues are
  encrypted at rest, retention is kept short, and the dead-letter queue is access-controlled. Templates are rendered
  in a sandboxed engine with escaped variables, so user data cannot inject markup or template code.
- **Safety of campaigns.** A campaign launches only after a preview and a test send to the team, and can be cancelled
  while running (iterators check `status` before each chunk).
- **Consistency.** Messages reflect user data as of render time; replica lag of seconds is accepted (section 9).
- **Observability.** Per lane: queue depth, age of the oldest message, send rate against budget, provider error rate,
  dead-letter count. Alerts: P1 oldest message over 30 s; any dead-letter growth; replica lag over 60 s.
- **Cost.** Not estimated. Dominated by provider fees per message, not by this system's servers.

## 12. Built / not measured / designed only

| Built and measured | Built, not measured | Designed only |
|---|---|---|
| none | none | Everything in this document |

## 13. Scaling and open questions

- **At 10x:** more provider accounts or higher limits first (the real ceiling), then more iterators and workers; no
  component holds state that stops it scaling out.
- **Open: lending idle budget.** P1 and P2 budgets sit unused most of the time. Letting P3 borrow them, with P1 able to
  take them back at once, would shorten campaigns; not designed.
- **Open: scheduling and quiet hours.** A scheduler that releases chunks by the recipient's local time, in front of
  the bulk queue.
- **Open: frequency caps** across campaigns ("at most 3 a week"): a per-user counter checked by iterators, with the
  same claim problem as the tracker.
- **Open: provider failover.** When a channel's provider is down for long, switch to a second provider rather than wait;
  needs per-provider budgets and templates that render for both.

## 14. Key takeaways

1. **Find the unstated requirements first.** "Urgent messages arrive on time" and "no duplicate campaigns" were never
   asked for, and they shaped more of this design than anything that was.
2. **Isolation must cover the whole path.** Separate queues fixed starvation in the queue; the shared provider quota
   would have moved it to the provider. Every shared resource needs a lane.
3. **Pick the failure each message can live with.** Exactly-once is not available; at-least-once for receipts and
   at-most-once for campaigns are, and an atomic claim in the right place delivers them.
4. **Check the cheap exact option before the clever one.** For dense IDs a bitmap beats a Bloom filter on size and
   on correctness.
5. **More boxes are fine when each has a job.** Every tier here does work no other tier does.

## 15. Revision history

| Date | Change |
|---|---|
| 2026-12-17 | First version: requirements with unstated needs, evolution diagram, final design, five ADRs, guarantees deep dive, planned experiments, corrections from review |
| 2026-12-17 | Redrew diagrams in the shared style (`tools/diagrams.py`): step badges on the architecture replace the six-panel evolution diagram; added the guarantees diagram |
