# Sprint 8 - closing Debt-1: one engine, pairwise as the oracle

A housekeeping sprint, no new functionality. It closes the oldest open debt from
the code review (Sprint 5), which waited three sprints for a decision: two parallel
detection engines (`detect.py` pairwise + `detect_bipartite.py`).

## Decision

The review offered a choice: pairwise into `tests/` as an oracle, or remove it. The
dependency map settled it for me - **pairwise could not be removed cleanly**,
because `channels.py` was load-bearing independently: `_simhash64` was imported from
it by bipartite and meta, and `CHANNELS` went to many places. "Remove pairwise"
would have torn out the foundation under bipartite.

So the decision: **pairwise stays as a correctness oracle, but moves from the role
of a peer production engine to a test-only role.**

## What was done

1. **`text.py`** - extracted `simhash64` / `hamming` from channels. Bipartite and
   meta now import from a neutral module, not from legacy. Removing pairwise in the
   future can no longer break the primitives the rest depends on. (This also closes
   Debt-3 from the review: `_simhash64` in limbo.)

2. **`CHANNELS` derived from `CHANNEL_WEIGHTS`** in scoring.py. The channel list is
   now the weight keys - "a channel without a weight" is structurally impossible,
   not something a test catches after the fact. One source of truth about channels.

3. **`--engine` removed from the CLI.** Bipartite is the only production engine. The
   report's channel statistic now comes from the bipartite matrices (nnz), not from
   a separate pairwise pass - cmd_detect no longer calls `channels.extract_all` at
   all. The old flag gives a clean argparse error, not a crash.

4. **The oracle as a library, not a CLI.** The equivalence test
   (`test_engines_agree_as_a_library_oracle`) calls pairwise directly via import and
   compares the top-ranked cluster with bipartite. Pairwise lives as a library for
   the test, not as a user command. Mutation-verified: breaking the bipartite
   ranking blows up the oracle.

## State

- 24 tests green (was 26; net -2: removed 3 CLI-engine tests, added 2 oracle/detect
  ones - because the flag left the interface).
- Recovery unchanged: F1=0.963 naive, profiles wired in, the real pipeline works.
- Dependency graph: no cycle, bipartite/meta untangled from legacy channels for the
  primitives.

## What remains of the debt (deliberately)

- `detect.py` + the pairwise-specific parts of `channels.py` (`extract_all`,
  `*_edges`) stay as the oracle. This is NOT dead code - it is a verifiable second
  way of computing the same thing, run in a test on every CI. If bipartite ever
  broke subtly, the oracle would catch it.
- The weight profiles (`public_dump`) are still scaffolding, not calibration - they
  wait on a dataset with a live shared_source and a sweep. That is a substantive
  debt, not architectural; a separate matter from Debt-1.

## Meta-lesson

A debt that for three sprints looked like "remove or keep" turned out to have a
third option the review did not foresee: **reduce the role, not the entity.**
Pairwise is neither a production engine (removed from the CLI) nor dead code (a live
oracle in CI). The dependency map - not preference - showed that clean removal was
impossible, and that extracting the primitives was the precondition for considering
removal at all, ever.
