# System design case studies

Designs I have worked through, each with its requirements, the decisions and what they cost, failure modes, and an
honest status. Designs marked "Designed only" have not been built or measured yet; their numbers are estimates.

| # | System | What it explores | Status |
|---|---|---|---|
| 01 | [E-commerce product catalog](01-ecommerce-product-catalog/) | Read-heavy scaling, read replicas vs a cache, separating admin from customer traffic | Designed only |
| 02 | [API rate limiter](02-api-rate-limiter/) | Counting hops on the hot path (library vs service), choosing an algorithm per rule, atomic Redis Lua scripts, failing open | Library built + measured locally; system designed only |
| 03 | [Notification service](03-notification-service/) | Finding unstated requirements, fan-out through an iterator tier, priority lanes that reach the provider quota, a delivery guarantee per priority | Designed only |

## How each case study is laid out

Every case study follows [the same template](_template/case-study.md): TL;DR, context, goals and non-goals,
requirements and numbers, design, key decisions, a deep dive, results, failure modes, what broke, cross-cutting
concerns, what is built vs designed only, open questions, key takeaways, and revision history. Major decisions get their own short
record in `decisions/`, using [this format](_template/adr.md).

All diagrams share one style and are generated from [`tools/diagrams.py`](tools/diagrams.py): edit the layout there
and run `python tools/diagrams.py`, rather than editing the SVG files.
