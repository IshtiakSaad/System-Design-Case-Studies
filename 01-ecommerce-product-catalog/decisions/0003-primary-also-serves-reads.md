# 0003. Let the primary serve customer reads; send admin reads to the primary

- **Status:** Accepted
- **Date:** 2026-12-12

## Context

A common rule of thumb says the primary should only take writes. Here writes are a few per day, so the primary has
nearly all its capacity free. Replication is asynchronous, so replicas briefly lag behind edits.

## Considered options

1. **Primary takes writes only;** all reads go to replicas.
2. **Primary joins the read pool;** each customer read picks primary or a replica at random.
3. Option 2, **plus admin reads always go to the primary.**

## Decision

Option 3. Whether the primary serves reads is just which connection pool the backend uses, not a rule of the
database. Excluding it wastes a node. Sending the owner's reads to the primary gives read-your-writes: after saving
an edit, the admin screen shows the new value.

## Consequences

- One fewer replica needed for the same read capacity.
- Customer reads compete with writes on the primary; harmless at a few writes per day.
- Two customer page loads can briefly disagree (one from the primary, one from a lagging replica). Acceptable for a
  catalogue.
- **Revisit when** write volume grows enough that reads on the primary slow writes down.
