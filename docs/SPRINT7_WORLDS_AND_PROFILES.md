# Sprint 7 - three steps at once: multi-narrative, weight profiles, Doppelganger

Three natural follow-ons from Sprint 6, done together because they interlock: the
multi-narrative fixture reveals why weight profiles are needed, and Doppelganger
proves that the channel-availability profile is a property of the source, not the
system.

---

## Step 1: the multi-narrative fixture - confirmation

Sprint 6 on real IRA data showed that one attributed actor is NOT one cluster - it
is several sub-operations with different narratives (LeftTroll/RightTroll/
NonEnglish/HashtagGamer). I built this as a controlled fixture: one operator, N
parallel narratives, each with its own sub-botnet, hashtag bubble and front domain;
the sub-botnets are linked only by the operator's weak shared back-end
infrastructure.

The ground truth records BOTH layers: the per-narrative sub-clusters (what the
detector should recover) and the full actor set (what attribution would join - done
separately by a human). This lets us measure the RIGHT metric: intra-cluster purity
per narrative, not recall against the monolith.

[measured] The detector splits 3 narratives into 3 clean sub-clusters (purity 1.00
each), organic noise separately. Exactly the behaviour it learned on IRA, now
reproduced in synthetic data with ground truth.

Side finding: the organic cluster (30 accounts) held together on shared organic
hashtags - but its score was 28x lower than the narrative ones, so triage filters
it out. This is NOT a false positive, just a weak cluster. But it revealed a risk:
on a source where hashtag is the dominant live channel, organic hashtags can
generate junk clusters. This is the argument for step 2.

## Step 2: per-source weight profiles - hypothesis REFUTED, then fixed

Sprint 6: different sources have different live channels (full API vs public dump).
I added `WEIGHT_PROFILES` (`full_api`, `public_dump`) and wired `--profile` into
detection (fusion + scoring).

**The first version of the profile was wrong and the data showed it.** I reasoned:
"on a public dump the hashtag is organic-noisy, so lower its weight (2.0->1.5) and
raise the knee (20->35) to damp weak hashtag clusters". [measured] On real IRA this
WORSENED the result: purity 0.82 -> 0.79, lost the clean HashtagGamer cluster.

**Why:** HashtagGamer is a sub-operation DEFINED by hashtags. Penalizing hashtag hit
the real signal, not the noise. `content_neardup` promoted to 3.0 did not compensate,
because it is a hashtag group, not a text-duplicate one.

[inference] This is exactly the same mistake the project has already caught three
times: **weights built from reasoning about the threat model, not from measurement
on data, repeat the mistake they were meant to fix.** Fix: `public_dump` now
corrects ONLY the provably-dead channel (`shared_source`, whose retweet structure
the export strips) and otherwise tracks `full_api`. Hashtag is NOT penalized,
because it is sometimes the defining signal. Knee equal to full_api. [measured]
After the fix: 0.82 = 0.82, the profile breaks nothing it does not have to.

The proper status of step 2: profiles are **scaffolding for future CALIBRATED
weights**, not finished tuning. The full_api/public_dump difference will only reveal
itself on a dataset where shared_source is partly live and would introduce noise -
which IRA does not test. I deliberately do NOT tune weights to a threat model; they
wait on a sweep on a real dataset with a live shared_source.

## Step 3: Doppelganger - a different threat model, an inverted channel profile

[design/synthetic] IMPORTANT: I do not have access to real Doppelganger IOCs from
this environment (the Qurium/EU DisinfoLab domain lists are not in the allowed
network domains). I built a REALISTIC fixture from PUBLICLY DOCUMENTED operation
TTPs (typosquat "news" domains cloning real outlets, a shared back-end, asset
recycling), NOT from real indicators. The fixture labels itself as synthetic
(`provenance` in the ground truth), so no one mistakes its domains for real IOCs.

Doppelganger differs from IRA in threat model: it is INFRASTRUCTURAL (fake "news"
domains, not hashtag campaigns) and recycles assets (the same article images across
many fake outlets).

[measured] The same detector, no code changes, inverted the channel profile:

| channel | IRA (public dump) | Doppelganger |
|---|---|---|
| content_hashtag | dominant | **0** |
| infra_domain | ~dead (2) | **106, dominant** |
| content_phash | 0 | **100, live** |

Recovery on Doppelganger: F1=0.97 (P=0.94, R=1.00) on infra+phash. The cluster
catches 15 amplifiers + the outlet, one FP (the bridge - semi-coordinated,
correctly).

[inference] This proves two things at once: (1) the channel architecture generalizes
to a different threat model with no code changes; (2) the channel-availability
profile is a property of the SOURCE/OPERATION, not the system - which is the whole
justification for step 2.

---

## State and limits

- 26 tests (6 added), all synthetic, no network. The profile and Doppelganger tests
  are mutation-verified.
- Doppelganger is synthetic from TTPs, not real data. Real validation needs a domain
  list from Qurium/EU DisinfoLab - outside this environment's network reach.
- Weight profiles are scaffolding, not calibration. `public_dump` differs from
  `full_api` only on the dead channel; real tuning waits on a dataset with a live
  shared_source and a sweep.
- The multi-narrative metric (sub-cluster purity) depends on account_category as a
  proxy for sub-operation truth on IRA - an approximation (Clemson categories are
  labels, not coordination boundaries).

## Meta-lesson

Step 2 is the fourth time measurement refuted an assumption built from reasoning.
Earlier: the adversarial fixture ("infra holds longest"), mutation (my tautological
test), real data (the channel hierarchy + the recovery metric). Now: the public_dump
profile built from a threat model worsened the result, because it penalized a signal
I took for noise. The rule is no longer a hypothesis but a pattern: **any weight,
threshold or profile built from reasoning, not measurement, is suspect until swept
on data you do not control.**
