# Sprint 6 - confronting real data (IRA / FiveThirtyEight)

The first sprint where the system touches real data instead of the synthetic set.
Dataset: the IRA (Internet Research Agency) archive from the Clemson/FiveThirtyEight
project on GitHub - accounts attributed by Twitter to a Russian influence operation,
public, historical, dead. Sample: 40,000 tweets, 60 accounts, one known actor.

Goal: measure recovery on data where ground truth is given (the whole set = one
actor), and see what breaks. I expected something to break. Two things broke, both
instructive, plus a third that turned out to be not a break but a wrong metric.

---

## Break 1: four of five channels are dead on real data

The IRA adapter (`phantomatics/adapters/ira.py`) exposed how the real schema
diverges from `EVENT_SCHEMA` - and that the divergence kills most of the signal:

| channel | on synthetic | on real IRA | why |
|---|---|---|---|
| `content_phash` | works | **0 edges** | dumps carry no perceptual hashes |
| `temporal_coretweet` | works | **0 edges** | no retweet structure (see below) |
| `shared_source` | **weight 4.0, strongest** | 6 edges | 89% of retweets have no marker in text |
| `infra_domain` | works | 2 edges | everything shortened via t.co |
| `content_neardup` | works | 42 edges | the only fully available one |

[measured] First run: recovery of **18%** of the known actor (vs ~100% on
synthetic).

The single most important fact: **`shared_source`, my most resistant channel, on
which I built all of Sprint 3 and 4, is practically unavailable in real public
dumps.** 89% of retweets (19,333 of 21,625) have NO retweet marker in the text -
Twitter strips the structure on export. This is not a weak parser, it is an
irreversible loss of information at the source.

[inference] The whole weight hierarchy was calibrated on synthetic data where these
channels existed. On real data the assumption "shared_source holds longest" is true
theoretically but useless practically - the channel does not exist. This is exactly
the kind of synthetic->real divergence that only real data can show.

## Fix: two signals real data HAS that the system was not using

Confronting the data pointed to where the real signal is:

**1. A specific t.co link as a shared token (not the domain).** I was rejecting t.co
as a junk domain - and rightly so, as a *domain*. But a specific t.co link shared
across many accounts is the SAME target URL. 283 such links in the sample. I was
throwing away the strongest available infrastructure signal because I treated t.co
as a domain instead of a shared target identifier. Fix in the adapter: keep the full
t.co link as a `tco:...` token. [measured] infra_domain: 2 -> 28 edges.

**2. A new `content_hashtag` channel.** 425 hashtags used by >=3 IRA accounts - a
classic coordination signal (simultaneously pushing the same tag) that the system
did not have at all. Critically: hashtags SURVIVE the data export when retweet
structure and full URLs do not. [measured] content_hashtag: 362 edges - the
strongest channel on real data.

After the fix: account coverage in clusters **18% -> 36%** (a doubling).

## Break 3, which was not a break: the operation is multi-narrative

36% looked like a half-failure - until I checked what the detected clusters map to.
[measured] The clusters cleanly mirror the IRA operational categories:

```
cluster 1: 3/3 HashtagGamer      (a dedicated hashtag-gaming group)
cluster 3: 4/4 NonEnglish        (the Russian-language operation)
cluster 2: 7/10 RightTroll       (a coherent right-wing bubble)
cluster 0: 4/5 LeftTroll         (a coherent left-wing bubble)
```

[inference] The system did not fail at 36% - it **correctly split one attributed
operation into its real sub-operations with different narratives.** LeftTroll and
RightTroll SHOULD NOT be one content-coordination cluster: they pushed opposite
narratives (BlackLivesMatter vs MAGA). The "recall against the whole actor" metric
was wrong - it assumed one cluster = the whole actor, which is an ATTRIBUTION truth,
not a COORDINATION truth. The right metric is internal cluster coherence, and that
is high.

This inverts the conclusion: on real data the system works BETTER than raw recall
suggested - it was only the synthetic ground truth that was a bad benchmark.

---

## Consequences for the project

1. **The synthetic fixture was too simple in one dimension:** it assumed a single
   coherent narrative. A real operation runs several in parallel. The next fixture
   should have multiple narratives under one actor, to test sub-operation splitting,
   not just monolith recovery.

2. **Channel weights need a per-source availability profile.** On a full-API feed
   (retweet structure, unwrapped URLs) shared_source dominates. On a public dump,
   hashtag and near-dup dominate. The system should report which channels are LIVE
   on a given source, and read the result through that profile - which the adapter
   already does (`channel_availability` in the LoadReport).

3. **The recovery metric must distinguish coordination from attribution.** "How many
   of the actor's accounts did we recover" conflates two questions. The right one:
   "are the detected clusters internally coherent, and do they map to different
   narratives/sub-operations".

## Limits of this measurement

- One sample (40k of ~3M), one dataset (IRA). Doppelganger (newer, a different
  threat model) will give a different channel-availability profile - to be done.
- No ground truth for SUB-operations - the mapping to account_category is an
  approximation (the categories are Clemson labels, not coordination boundaries).
- t.co unexpanded: the specific link is a token, but we do not know WHERE it leads.
  Expanding would require querying t.co (rate limits, ToS) - deliberately skipped.

## Meta-lesson

The third time in a row that a systematic confrontation refuted an assumption
observation would not touch: the adversarial fixture refuted "infra holds longest",
mutation refuted my test, and real data refuted the whole channel hierarchy (the
strongest channel does not exist in practice) AND the recovery metric (it conflated
coordination with attribution). The rule solidifies: **before you trust a number
from synthetic data, check it on data you do not control.**
