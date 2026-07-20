# Phantomatics - Code review and component description

State: after Sprint 4. Review on the code from disk, not from memory (in this
project the code has already drifted from the narrative once, so every file is
read fresh).

One-sentence verdict: the core is solid and well-tested against ground truth, but
Sprint 4 left two real integration bugs in the CLI (fixed during this review) and
one architectural debt (two parallel detection engines) that needs closing before
the project grows further.

---

## Bugs caught and fixed during the review

**BUG-1 (critical, fixed): `cmd_meta` called an unimported module.** `cli.py`
imported `channels, detect, evaluate, fixture, roles` - without `meta` and without
`detect_bipartite`. The `meta` command (all of Sprint 4) would crash with a
`NameError` on first run. The fact that it passed my sprint tests only means I
tested the `meta.detect_meta_clusters` function directly, not through the CLI.
This is exactly the class of bug that only end-to-end testing catches.

**BUG-2 (serious, fixed): `--engine` was ignored.** I added an
`--engine {pairwise,bipartite}` flag defaulting to `bipartite`, but `cmd_detect`
hardcoded a call to `detect.detect_clusters` (pairwise, O(k^2)). All the work on
the efficient bipartite engine - which was an explicit request - was not wired in.
The user got the legacy engine despite the default flag. Fixed: `cmd_detect`
branches on the engine and records the choice in `params.engine`.

Both bugs are the same pattern: **the code worked in a unit, not in integration.**
Process lesson: every sprint must end with a run of all commands through the CLI,
not just a test of the core function.

---

## Components - step by step

### `schema.py` (26 lines) - the data contract

Defines `EVENT_SCHEMA` (pyarrow): one normalized event shape (post_id, author,
created_at, text, is_retweet, retweeted_*, domains, media_phashes, lang, source).
This is the **adapter boundary** - any Parquet snapshot conforming to this schema
is a valid input, whether fixture or real vendor. Assessment: clean, minimal,
load-bearing. No reservations.

### `fixture.py` (400 lines) - three synthetic worlds + ground truth

The largest file, and rightly so - it is the substrate of all validation. Three
generators:

- `build_world(adversarial=False)` - naive world: 12 amplifiers + origin + bridge
  + influencer, three clean signatures (typosquat domain, co-retweet <=15s, reused
  phash) plus a laundering path (bridge -> influencer -> organic reach).
- `build_world(adversarial=True)` - the same cluster under adaptation: domain
  rotation, time jitter, unique text, phash perturbation. The world that actually
  tests the channel weights (the naive one only tests whether infra was injected
  cleanly).
- `build_multi_origin_world()` - the Sprint 4 world: N sources seeding the same
  narrative, each with an isolated sub-botnet. shared_source deliberately fails (no
  amplifier shares a source with another), the coordination is at the origin level.

Assessment: a strength of the project. Ground truth kept next to the data, the
base truth explicit. Two reservations:
1. Duplicated write logic: `write_fixture` and `write_multi_origin` have an
   identical atomic-write pattern (tmp + replace). To be extracted into a helper.
2. `build_world` is dense (two modes via flags inside one function).
   `build_multi_origin_world` is rightly split out - the same move would help the
   adversarial mode if a third dimension of variation were added.

### `channels.py` (227 lines) - LEGACY: five channels as O(k^2) pairs

The original detection core: five channels (infra_domain, content_phash,
content_neardup, temporal_coretweet, shared_source), each emitting account-account
edges. `CHANNELS`, `CHANNEL_WEIGHTS` (via detect), and `_simhash64` live here.

**Status: partly legacy, still load-bearing.** The default engine (bipartite) does
NOT use it for detection, but:
- `_simhash64` from this file is imported by `bipartite` and `meta`
- `extract_all` is called in `cmd_detect` to count `edges_per_channel` (a report
  statistic) EVEN when engine=bipartite
- the pairwise engine (`--engine pairwise`) still needs it as a regression oracle

The O(k^2) problem: any token shared by k accounts generates k(k-1)/2 pairs. A
token in 500 accounts = 125k edges. This is a DoS vector on your own detector (an
adversary injects a popular token, blows up memory). A popularity cap damps this
but cuts legitimate coordination >25 accounts. That was the reason for the rewrite
to bipartite.

Assessment: correct and well-commented code (red-team notes in the docstrings),
but architecturally in limbo - neither fully alive nor dead. See Debt-1.

### `bipartite.py` (178 lines) - the EFFICIENT core: sparse account-token matrix

Replaces pair materialization with a sparse incidence matrix B (accounts x
tokens), IDF-weighted per token. The coordination graph is the projection
A = B·Bᵀ computed as a sparse matmul - cost scales with nnz, not with sum_t k_t^2.
IDF lives IN the matrix, so popular tokens are damped continuously, not hard-capped
(a 40-account campaign does not vanish, it just gets a lower weight). B is retained,
so **which token links which accounts** is known - the structure the flat pair
graph discarded.

Five tokenizers under one mechanism (`TOKENIZERS` dict): infra->domain,
phash->hash, shared_source->source, coretweet->(post, time_bucket), neardup->
SimHash band bucket. Adding a channel = defining its tokenization, not writing
another O(k^2) loop.

Assessment: this is the right method and the single best module in the project.
Two nuances to be aware of:
1. The coretweet/neardup tokenization changed the semantics from pairwise to
   bucketed. It is not bit-identical to the old pairwise (hence size=18 vs 19 on
   the naive world), but recovery is identical (F1=0.963, the same FP). A
   deliberate approximation, not a regression.
2. `project()` does `A = B @ B.T` densely in the result's memory if the graph is
   dense. On a real feed with a very popular token (despite IDF) this can still
   blow up. To consider: pruning tokens of extreme popularity BEFORE projection
   (not a cap, but a sanity threshold on k >> n).

### `detect.py` (202 lines) - scoring and weights (shared by both engines)

Holds `CHANNEL_WEIGHTS` (shared_source=4.0 calibrated by sweep, infra=2.5,
content=2.0, temporal=1.0), `MASS_KNEE`, and the pairwise `detect_clusters`
(fusion, Leiden, scoring). Formula: `score = density x corroboration x mass`, where
corroboration = max(breadth, peak) - one resistant channel can carry a cluster on
its own (a fix for the Sprint 3 defect where "don't trust a single channel"
punished the only channel that survived adaptation).

Assessment: the scoring is thought through and every term has a red-team
justification. Architectural reservation: `detect_bipartite` imports the scoring
constants (`CHANNEL_WEIGHTS`, `MASS_KNEE`) from `detect` AND duplicates the scoring
formula in its own body. The formula lives in two places - change the mass term in
one, and the other stays stale. See Debt-2.

### `detect_bipartite.py` (189 lines) - detection on the bipartite core

Fuses the sparse per-channel projections, Leiden on the fused graph, the same
scoring as detect. Returns `(clusters, graph, bips)` - a triple (extra: the
bipartites for recovering linking tokens). `Cluster` has an extra `top_tokens`
field: for each channel the concrete tokens linking the cluster (which domain,
which source) - the evidence for L2 attribution that pairwise did not have.

Assessment: good, but this is the site of Debt-2 (duplicated scoring formula) and
Debt-1 (two engines). `channel_stats` computes strength/coverage by slicing the
sparse matrix - correct, but for large clusters `R[members,:][:,members]`
materializes a submatrix; to be profiled at real scale.

### `roles.py` (163 lines) - L3: roles from the directed retweet-flow graph

Assigns roles (origin / amplifier / bridge / reach_out) from the DIRECTION of
retweets, which the undirected coordination graph lacks. origin = narrative sink
(high in, zero out). bridge = straddler (retweets inside the cluster AND is
retweeted from outside) - the laundering node, the most important object in the
system. reach_out vs bridge separated by a mass balance (in_external >=
4*out_cluster => target, not bridge).

Assessment: the analytically most interesting module, but the weakest empirically -
and this is honestly documented. On the naive world it hits all three roles; on the
adversarial one it degrades (the origin stops being a sink under jitter, the bridge
catches FPs). This is structural: L3 stands on the same retweet-flow the adversary
noises up. Reservation: the thresholds (origin_in_ratio=3.0, bridge multiplier 4x)
are set observationally on the fixture, not swept like the channel weights. Risk of
overfitting to the fixture - to be validated on a real set.

### `meta.py` (185 lines) - Sprint 4: meta-cluster of origins

A second bipartite projection, one level up: origin x narrative-bucket instead of
account x token. When the adversary distributes sources (killing shared_source),
the origins coordinate among themselves around a shared narrative - and the
narrative is the payload, which cannot be rotated. Token = SimHash content band
bucket + a soft overlapping time window (decoupled from content after the
window-boundary bug).

Assessment: proves the thesis (P=R=F1=1.0, zero noise leak on the multi-origin
world). The debugging history in the sprint is instructive: originally the token
coupled content and time, so sources in adjacent windows did not collide - the same
window-boundary bug as in Sprint 1. Reservation: `mass = internal/(internal+5.0)`
has a hardcoded knee=5.0 different from the main scoring's MASS_KNEE - another copy
of a constant.

### `evaluate.py` (54 lines) - cluster recovery vs ground truth

Best-matching cluster by Jaccard -> precision/recall/F1 on account membership.
Measures ONLY coordination, not attribution (deliberately separated). Assessment:
simple, correct. Reservation: it imports `Cluster` from `detect` (pairwise) but
also receives a bipartite Cluster - it works via duck typing (`.accounts`), but the
type hint lies.

### `cli.py` (220 lines) - orchestration

Three commands: fixture (+adversarial, +multi-origin), detect (+engine), meta.
After the bug fixes it wires in both engines and all worlds. Assessment: works
after the fix, but this is where both integration bugs lived - the least-tested
file relative to its weight. Needs a smoke test in the repo (see Recommendations).

---

## Architectural debts (ranked)

**Debt-1 (largest): two parallel detection engines.** `detect.py` (pairwise) and
`detect_bipartite.py` (bipartite) do the same thing two ways. Bipartite is the
default and better; pairwise survived as a regression oracle. This is OK as a
transitional state, but not as a target state - two paths mean double maintenance
and drift risk. A decision to make: either pairwise stays explicitly as a test
oracle only (move it to tests/, not the main package), or you remove it and trust
bipartite. Do not leave both in the package as peers.

**Debt-2: scoring formula and constants duplicated.** `density x corroboration x
mass` lives in `detect.py` AND `detect_bipartite.py`. `MASS_KNEE` is imported, but
knee=5.0 in `meta.py` is hardcoded separately. One scoring change requires edits in
2-3 places. Remediation: extract scoring into `scoring.py` (one
`score_cluster(strength, coverage, internal_edges)` function), both engines and
meta call it. A cheap change with a high return.

**Debt-3: `channels.py` in limbo.** Neither alive (the default engine does not use
it for detection) nor dead (`_simhash64`, `extract_all` for statistics, the
pairwise oracle). `_simhash64` should live in `bipartite` or a separate `text.py`,
since it is now the core. Closing Debt-1 resolves most of this.

---

## Recommendations (order)

1. **Smoke test in the repo** (`tests/test_smoke.py`): run all three commands
   through the CLI on all worlds, assert on recovery. Both caught bugs would fail
   this test immediately. Highest priority - this is a process gap, not a code gap.
2. **Extract scoring into `scoring.py`** (Debt-2). Cheap, high return.
3. **Resolve the two engines** (Debt-1): pairwise into tests/ as an oracle, or
   remove it. Then `_simhash64` to its proper home (Debt-3).
4. **Calibrate role thresholds by sweep** (roles.py) - as you did for the channel
   weights, instead of observational values from the fixture.
5. **A token-popularity sanity threshold before projection** (bipartite.py) -
   memory protection on a real feed, where IDF alone is not enough when k >> n.

## What is strong (not just criticism)

- Validation against explicit ground truth on three worlds of increasing
  difficulty - this is rarely done well and here it is.
- The adversarial fixture as a first-class citizen, not an afterthought - the
  system is tested against adaptation, not only against clean signal.
- Provenance measured/inference consistent across reports and docstrings.
- The separation of coordination (cheap, certain) from attribution (expensive,
  human-in-the-loop) kept with discipline - L2 is never automated.
- Bipartite as one mechanism for five channels + the meta-cluster is real
  architectural elegance, not just an optimization.
