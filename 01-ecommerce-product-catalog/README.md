# E-commerce product catalog

| | |
|---|---|
| **Category** | Web architecture, database scaling |
| **Complexity** | Beginner |
| **Status** | Designed only (not built, not measured) |
| **Last updated** | 2026-12-12 |
| **Numbers** | Estimates and illustrative figures, labelled where used. Nothing here is measured yet. |

## 1. TL;DR

A shop with 100 products: one owner edits the catalogue, every customer reads it. The design is a customer
frontend and an admin UI in front of one stateless catalogue backend, backed by one PostgreSQL primary and a read
replica. The key decision is **read replicas instead of a cache**: the workload is read-heavy, and replicas scale
reads without any invalidation code. The known weak point is the single primary: if it dies, browsing continues but
the owner cannot edit until it is restored.

## 2. Context and problem

A small online shop needs a public catalogue. The owner adds, edits and removes products; customers browse them and
expect pages to load quickly. The point of the exercise is not that the system is hard. Almost any design works at
this size. The point is to give every component a stated reason to exist, and to scale only the part that is
actually busy.

## 3. Goals and non-goals

**Goals**

1. The owner can add, update and delete products.
2. Customers can list and view all products.
3. Catalogue pages load quickly under many concurrent visitors.
4. Every component has one job that can be stated in a sentence.

**Non-goals**

1. **Payments and orders.** Leaving them out is what makes the workload read-only for customers; with orders, the
   database decision below would change (see [section 13](#13-scaling-and-open-questions)).
2. **Search, filtering, recommendations.** 100 products fit on one page.
3. **Multiple shop owners or roles.** One admin account.
4. **Multi-region deployment.**

## 4. Requirements and numbers

| ID | Requirement | Who | Kind | Frequency |
|---|---|---|---|---|
| FR-01 | Add a product | Owner | Write | Rare |
| FR-02 | Update a product | Owner | Write | Rare |
| FR-03 | Delete a product | Owner | Write | Rare |
| FR-04 | List the catalogue | Customers | Read | Every page view |
| NFR-01 | Catalogue loads quickly | Customers | Read latency | Every page view |

One person writes and everyone else reads, so the workload is **read-heavy**: read capacity, not write capacity,
decides how this scales.

**Storage (estimate).** About 1 KB per product (title, description, colour, a few reviews):

```text
100 products x 1 KB = 100 KB
```

100 KB fits on one database node with enormous headroom, so **sharding is ruled out**. Size alone does not pick the
database type; the shape of the data does. Every product has the same few fields and the only queries are simple
listings and lookups by id, so a relational table fits.

**Read traffic (illustrative, not from the source and not measured).** Assume a peak of 6,000 reads/s and one node
comfortably serving 2,500 reads/s:

```text
nodes = ceil(6000 / 2500) = 3   -> primary + 2 replicas, ~2000 reads/s each
at 9000 reads/s: ceil(9000 / 2500) = 4   -> add one replica, no code change
```

## 5. Design

![Architecture: customer and owner front ends over one catalog backend, with a database primary and a read replica](diagrams/architecture.svg)

Convention: each service box means several identical stateless servers behind their own load balancer, which is not
drawn.

### Every box and its job

| Component | Its one job | Why it exists |
|---|---|---|
| Catalog frontend | Render pages for customers | Customers need pages, not JSON |
| Admin UI | Render management screens for the owner | Different screens, separate code, smaller attack surface ([ADR 0002](decisions/0002-separate-admin-ui.md)) |
| Catalog backend | Expose the REST-style API, validate requests, authorize every write, manage database connections and route each query | The only component that talks to the database |
| Catalog DB primary | Hold the catalogue; take every write; serve a share of reads | 100 KB of structured data fits one relational node |
| Catalog DB replica | Serve reads | Read-heavy load ([ADR 0001](decisions/0001-read-replicas-over-cache.md)) |

### Read/write routing

The routing lives in the backend, which keeps one connection pool for the primary and one for the replicas.

| Operation | Caller | Goes to |
|---|---|---|
| `SELECT` (browse) | Customer frontend | The primary or a replica, chosen at random |
| `SELECT` (right after an edit) | Admin UI | The primary, so the owner sees their own change |
| `INSERT`, `UPDATE`, `DELETE` | Admin UI | The primary only |

The primary is not restricted to writes: with a few edits a day it has nearly all its capacity free
([ADR 0003](decisions/0003-primary-also-serves-reads.md)).

### Deliberately excluded

| Component | Decision | Reason |
|---|---|---|
| Database sharding | Excluded | 100 KB of data |
| Cache (Redis) | Excluded | Replicas scale reads without invalidation code ([ADR 0001](decisions/0001-read-replicas-over-cache.md)) |
| Message queue | Excluded | Nothing slow to move off the request path |
| Per-feature microservices | Excluded | One catalogue domain; the only split is frontend, admin and backend ([ADR 0002](decisions/0002-separate-admin-ui.md)) |
| Search engine | Excluded | 100 products fit on one page |
| API gateway | Excluded | One backend; the load balancers are enough |
| Kubernetes | Excluded | Orchestration overhead the load does not justify |

Each absence is a decision with a reason, not an oversight.

### API

The source names list, add, update and delete operations; the exact routes below are my definition.

| Method | Path | Caller | Notes |
|---|---|---|---|
| `GET` | `/products` | Frontend | Whole catalogue (100 items, no pagination needed) |
| `GET` | `/products/{id}` | Frontend | One product |
| `POST` | `/products` | Admin UI | Admin token required |
| `PUT` | `/products/{id}` | Admin UI | Admin token required |
| `DELETE` | `/products/{id}` | Admin UI | Admin token required |

### Data model

PostgreSQL, chosen because streaming replication is built in. At this size any relational database would do.

```sql
CREATE TABLE products (
    id          BIGSERIAL PRIMARY KEY,
    title       TEXT        NOT NULL,
    description TEXT        NOT NULL,
    colour      TEXT,
    reviews     JSONB       NOT NULL DEFAULT '[]',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Request flows

**Customer page view**

![Customer read path: frontend calls backend, backend reads from the primary or a replica at random](diagrams/customer-read.svg)

**Owner edit**

![Owner edit path: admin UI calls backend, backend checks admin rights, writes to the primary, the primary replicates to the replica](diagrams/owner-edit.svg)

## 6. Key decisions

| Decision | Chosen | Rejected | Cost of the choice | Record |
|---|---|---|---|---|
| How to scale reads | Read replicas | Cache in front of the DB | Brief replication lag; one more database node to run | [ADR 0001](decisions/0001-read-replicas-over-cache.md) |
| One frontend or two | Separate admin UI, shared backend | One combined frontend | A second service to deploy | [ADR 0002](decisions/0002-separate-admin-ui.md) |
| Should the primary serve reads | Yes, chosen at random with replicas | Primary takes writes only | Reads compete with rare writes; two page loads may briefly disagree | [ADR 0003](decisions/0003-primary-also-serves-reads.md) |

## 7. Deep dive: scaling the read path

**Only the database needs a real decision.** Frontend, backend and admin UI keep no state between requests, so any
copy can serve any request and more load means more copies. The database holds state, so it is the one box with a
hard question, and the question is about reads.

| Component | State | Scales by |
|---|---|---|
| Catalog frontend | Stateless | Add servers behind its load balancer |
| Catalog backend | Stateless | Add servers; auto-scale on request count |
| Admin UI | Stateless | One server, with an auto-scaling minimum of 1 so a crashed server is replaced without anyone being paged |
| DB primary | Stateful | Vertically; it is the single write node |
| DB replicas | Stateful (copies of the primary) | Add replicas |

**Adding a replica changes nothing else.** The backend adds the new node to its list of read connections and the
random choice includes it from then on.

**Why admin reads go to the primary.** Replication is asynchronous, so a replica can serve the old title for a short
moment after an edit. Customers will not notice. The owner will: they save an edit, the admin screen reloads, and
the old value comes back. Routing admin reads to the primary removes that case at no real cost, because the owner
generates almost no traffic.

**Honest scale check.** A 100 KB catalogue fits in the memory of every backend server, and one modest node could
likely serve a busy shop's reads on its own. At this size the replica, like a cache, is arguably unnecessary. The
design keeps it because the reasoning (find the traffic shape, scale that dimension, prefer the option with fewer
moving parts) is what transfers to larger systems. Experiment E1 below is designed to test this directly.

## 8. Results

Not built yet. These are the experiments the implementation will run, with predictions written down first so they
can be compared against measurement.

| # | Experiment | Prediction | Method | Actual |
|---|---|---|---|---|
| E1 | Max read throughput, primary alone | One node handles far more than the shop needs; replica not required at this size | k6 `GET /products`, ramp until p99 > 100 ms | not measured |
| E2 | Read throughput, primary + 1 replica | Roughly double E1 if the DB is the bottleneck; flat if the backend is | Same script, random routing on | not measured |
| E3 | Replication lag | Well under 1 s on one machine | Write timestamp on primary, poll replica | not measured |
| E4 | Primary stopped | Customer reads keep working on the replica; admin writes fail | `docker stop` primary during a k6 run | not measured |
| E5 | Cache variant | Invalidation adds code on every write path and at least one stale-read bug | Add Redis, count lines and stale reads | not measured |

## 9. Failure modes

| Failure | Expected behaviour | Acceptable? | Verified |
|---|---|---|---|
| One frontend or backend server dies | Load balancer health check removes it; auto-scaling replaces it | Yes | no |
| Admin UI server dies | Auto-scaling minimum of 1 starts a replacement; owner waits briefly | Yes | no |
| Replica dies | Backend must stop routing to it; reads fall back to the primary | Yes, **if** the backend health-checks its pools (not designed yet, see section 13) | no |
| Primary dies | Browsing continues on the replica; owner edits fail until restored | Yes for this shop | no (E4) |
| Replica lags | Customers briefly see an old title | Yes; admin reads go to the primary | no (E3) |
| Someone calls `DELETE /products/{id}` directly with curl | Backend rejects it without an admin token | Required | no |

**Known limitation.** The primary is a single point of failure for writes, and a replica does not take over by
itself. If write availability ever matters, add a standby with promotion (failover). For this shop, losing owner
edits for a while while customers keep browsing is acceptable.

## 10. Corrections found in review

The design has not run, so nothing has broken in production yet. These are errors I found in the source material
while writing it up.

1. **"Writes are replicated immediately."** With the usual asynchronous replication there is a short lag. Fix: admin
   reads go to the primary ([ADR 0003](decisions/0003-primary-also-serves-reads.md)).
2. **"The replica takes care of reads and writes."** A slip in the lecture: replicas are read-only; every write goes
   to the primary.
3. **"A target group with at least five servers."** In AWS the minimum server count belongs to an Auto Scaling group;
   a target group is the set of servers a load balancer routes to, with health checks. They work as a pair.
4. **"A separate admin UI keeps attackers out."** It reduces exposure, but the real control is the backend's
   authorization check on every write ([ADR 0002](decisions/0002-separate-admin-ui.md)).

## 11. Cross-cutting concerns

- **Security.** Every write endpoint checks for an admin token; this is the control, not the frontend split. Admin
  UI served on a separate host so its code never ships to customers.
- **Consistency.** Eventual on customer reads (replication lag); read-your-writes for the owner.
- **Observability.** I would alert on: replication lag, backend p99 latency on `GET /products`, 5xx rate, primary
  availability.
- **Cost.** Not estimated. Three stateless services plus two small database nodes.

## 12. Built / not measured / designed only

| Built and measured | Built, not measured | Designed only |
|---|---|---|
| none | none | Everything in this document |

## 13. Scaling and open questions

- **At 10x reads:** add replicas; the routing code does not change.
- **If customers could place orders:** customers become writers, the workload stops being read-heavy, and the
  single-primary design and the replica-vs-cache trade-off both need revisiting.
- **Open:** how should the backend detect a dead replica and stop routing to it? Health checks on the pool are
  assumed but not designed.
- **Open:** is the replica worth its cost at 100 products at all? E1 should answer this.

## 14. Key takeaways

1. **Estimate before choosing infrastructure.** One line of arithmetic (100 KB) ruled out sharding.
2. **Scale the dimension under pressure.** Reads are the load, so reads get replicas; the rare writes stay on one node.
3. **Prefer the option with less code to get wrong.** Replicas copy data automatically; a cache needs invalidation on
   every write path.
4. **Separating the frontends is not security.** The backend's authorization check on every write is.

## 15. Revision history

| Date | Change |
|---|---|
| 2026-12-12 | First version: design, three ADRs, corrections from review, planned experiments |
| 2026-12-12 | Hand-drawn SVG diagrams; added requirement IDs, routing table, excluded-components table, scaling table, known limitation and takeaways |
| 2026-12-17 | Redrew diagrams in the shared style (`tools/diagrams.py`) |
