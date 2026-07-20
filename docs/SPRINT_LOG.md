# Sprint 5 - paying down the code-review debt

A sprint with no new functionality. Goal: close the recommendations from
`CODE_REVIEW.md` in the order I set for myself. Two things surfaced along the way
and matter more than the plan.

---

## Recommendation #1: smoke-test through the CLI - DONE

`tests/test_smoke.py`, 16 tests. The key decision: **subprocess, not import**.
All three bugs this project ever shipped were integration bugs - unit calls did
not see them:

- BUG-1: `cmd_meta` called an unimported module → NameError on the first CLI
  run, while `meta.detect_meta_clusters()` tested fine.
- BUG-2: `--engine` was parsed but ignored; `cmd_detect` hardcoded the pairwise
  engine, while both engines worked when called directly.
- BUG-3: the CLI printed the Leiden `cluster_id` as the ranking label, so "#0"
  meant different clusters in different engines.

The rule that follows: **if a user can run it, a test must run it the same way.**

### Mutation verification - and a defect in my own test

The tests were verified by deliberately re-introducing each bug. That exposed
that **the first version of the BUG-2 test was tautological**: it checked
`params.engine == requested`, but that field is an echo from argparse, written
regardless of which code actually ran. The mutation (disabling the engine branch)
left the suite green - the test validated nothing.

Fix: `test_engine_flag_actually_routes` requires the flag to **change behaviour**
(the engines produce measurably different `density`), not to come back in the
report. After the fix the mutation fails correctly.

[inference] A test that passes while catching nothing is worse than no test - it
gives false confidence in coverage. Mutation is the only cheap way to detect it.

## Recommendation #2: scoring in one home (Debt-2) - DONE

`scoring.py`. The `density x corroboration x mass` formula existed **twice**
(detect.py, detect_bipartite.py), and `MASS_KNEE` in **three** versions: 20.0 in
the main scorer, a hardcoded 5.0 in `meta.py`. Changing the model meant editing
2-3 sites and hoping none was missed.

Now: one `score_cluster` function, three modules import it. Drift is structurally
impossible. The knee divergence for the meta layer (`META_MASS_KNEE=5.0`) is
**intentional and named** - coordinated source sets are inherently small (5-10),
and knee=20 would damp every legitimate meta-cluster to zero - but it is now
visible in one place instead of a magic number buried in meta.py.

Guard: `test_scoring_has_exactly_one_home` scans the package and fails if the
formula escapes `scoring.py`. Mutation-verified.

## Recommendation #4: calibrating role thresholds with a sweep - DONE, two defects

`tools/sweep_roles.py`. The channel weights were calibrated by sweep
(shared_source=4.0 is an inflection point, not a hunch); the role thresholds were
**not** - eyeballed on the fixture. That methodological inconsistency was flagged
in review as an overfitting risk. The sweep did not confirm the thresholds - it
**overturned** them.

### Defect 1: `origin_in_ratio` was a dead parameter

The sweep gave an identical result for **every** value 1.0-8.0. Cause: the
condition read `total_in >= ratio * max(1, oc) AND oc == 0`. Since `oc == 0`,
`max(1,0) = 1`, so the test reduced to `49 >= ratio` (the origin had
in_cluster=49). The parameter would have to exceed 49 to change anything.

[measured] The real discriminator was `oc == 0`. `origin_in_ratio` looked like a
tuned threshold and was decoration.

### Defect 2: `oc == 0` was a knife-edge hidden behind a dead parameter

Injecting **one** in-cluster retweet to the origin flipped its role from `origin`
to `amplifier` - the system lost the seeder entirely. On a real feed, narrative
sources routinely boost their own amplifiers (cross-promotion, reach farming), so
this condition would fail constantly.

### Fix

Origin is now a **ratio test** that `origin_in_ratio` actually governs:
`in_cluster >= 2 AND total_in >= ratio * out_cluster`. It degrades gracefully
instead of snapping.

[measured] Re-sweep after the fix - a plateau under rising origin self-promotion:

```
 origin_rt  |  1.0   2.0   3.0   5.0  10.0     <- origin_in_ratio
          0 |  OK    OK    OK    OK    OK
          3 |  OK    OK    OK    OK    OK
          5 |  OK    OK    OK    OK    --
          6 |  OK    OK    OK    OK    --
```

`origin_in_ratio=3.0` sits in the middle of a wide plateau [1.0, 5.0] and
tolerates up to 6 self-retweets. Ratio 10.0 breaks at 5 - correctly, it demands a
tenfold advantage. This is calibration; before it was decoration.

The regression is guarded by two tests: `test_origin_survives_self_promotion`
(brittleness) and `test_origin_ratio_is_a_live_parameter` (dead parameter).

### Side finding: `bridge_min_external_out` IS a knife-edge

The sweep showed only the value 1 detects the bridge; 2 and 3 lose it. Cause: the
real bridge has `in_external=1` (only the influencer retweets it). This is an
[inference] fixture artifact - a real bridge would have more external receivers -
but it means the **threshold is not calibratable on the current synthetic set**.
I keep 1 with an explicit note: it is a minimum by definition (a straddler must
have at least one external receiver), not a tuned threshold. Real calibration
needs a feed where the bridge has a reach distribution, not a single retweet.

---

## What I did NOT do and why

**Debt-1 (two parallel engines) - left for a decision.** The review said: either
pairwise into `tests/` as an oracle, or remove it. I did not do this unilaterally,
because removing `--engine pairwise` changes the user interface, and pairwise has
real value as a regression oracle proving the bipartite core correct
(`test_engines_agree_on_top_ranked_cluster`). That is a project-owner decision,
not cleanup.

**Recommendation #5 (a token-popularity sanity threshold before projection)** -
untouched. Memory protection on a real feed, where IDF alone is not enough when
k >> n. It cannot be meaningfully calibrated on a 50-account synthetic set.

---

## State of the test suite

16 tests, all through the CLI where the user touches them. Coverage of error
classes, not lines:

- integration: every command must run (BUG-1, BUG-2)
- recovery contracts: thresholds as **floors**, not targets - set below measured
  values so honest small changes do not break the build, but a real regression
  does
- engine equivalence: decisions must be engine-independent (BUG-3); bit-identical
  noise is explicitly NOT required
- determinism: same input snapshot + seed = same answer
- provenance: the report never claims attribution - an invariant with legal
  weight, so enforced by a test, not by discipline
- debt guards: scoring does not escape scoring.py, channels stay consistent with
  weights
- role brittleness: origin survives self-promotion, ratio actually bites

## Meta-lesson

The role-threshold sweep was meant to be a routine close-out of a recommendation.
It exposed a parameter that pretended to be calibration, and a knife-edge that
parameter masked - both invisible on the fixture, both fatal on a real feed. This
is the third time in this project that **a systematic check found something
observation could not**: the adversarial fixture refuted "infra holds longest",
mutation refuted my own test, the sweep refuted the role thresholds. The pattern
is consistent enough to treat as a rule: **if a parameter was not swept, assume
you do not know what it does.**
