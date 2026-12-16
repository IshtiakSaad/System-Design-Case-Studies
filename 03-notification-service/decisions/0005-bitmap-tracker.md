# 0005. Track campaign sends in one bitmap per campaign, not a Bloom filter or an exact set

- **Status:** Accepted
- **Date:** 2026-12-17

## Context

The tracker answers one question per user: was this user already claimed for this campaign? It must answer for up to
100 million users per campaign, for several campaigns at once, quickly, and the answer "no" must be certain or users
miss campaigns for no reason.

User IDs are 32-bit integers assigned in sequence, so they are dense: the largest ID is close to the number of users.

## Considered options

Sizes for one campaign of 100 million users:

| Option | Size | Exact? | Supports atomic claim? |
|---|---|---|---|
| Exact set of user IDs (Redis set) | 800 MB of raw IDs; several GB in Redis, given the per-key overhead measured in [case study 02](../../02-api-rate-limiter/) | Yes | Yes (`SADD` returns whether it was new) |
| Bloom filter, 5% false positives | 77.9 MB (6.24 bits per user, 4 hashes) | No: wrongly skips up to about 5% of users never sent | Yes (`BF.ADD` returns 0 if the user may already be in it), but every false positive becomes a user who never gets the campaign |
| Bloom filter, 1% false positives | 119.8 MB (9.59 bits per user, 7 hashes) | No: wrongly skips up to about 1% | Same |
| **Bitmap, one bit per user ID** | **12.5 MB** (10^8 / 8) | **Yes** | **Yes (`SETBIT` returns the old bit)** |

The source material picks a Bloom filter and estimates it at 1-5 MB; the formula gives 78-180 MB depending on the
false-positive rate. A Bloom filter only wins when IDs are sparse (UUIDs, or 64-bit IDs), where a bitmap would be huge.

## Decision

In the context of dense integer user IDs and a tracker that must support an atomic claim, I chose one Redis bitmap per
campaign over an exact set or a Bloom filter, to get an exact answer, with the atomic test-and-set that
[ADR 0004](0004-guarantee-per-priority.md) needs, in a sixth to a tenth of a Bloom filter's memory, accepting that it
only works because user IDs are dense integers.

## Consequences

- No user misses a campaign because of a false positive.
- Deleting a finished campaign's tracker is deleting one key (`sent:{campaign_id}`), after the campaign ends plus a
  retention period for support questions.
- Redis limits one string to 512 MB, so one bitmap covers user IDs below 2^32, exactly the 32-bit ID range.
- Each bitmap lives on one shard; with many large campaigns at once, campaigns spread across shards by key.
- **Revisit** if user IDs stop being dense (a move to UUIDs): then a Bloom filter at 1% (about 120 MB) becomes the
  better trade, with `BF.ADD` as the claim, accepting that about 1% of users miss each campaign.
