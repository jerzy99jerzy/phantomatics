# Phantomatics - Architecture

Data-flow reference for the `detect` pipeline. This document is the **component
view**: what each stage is, which file owns it, and what it takes in and hands
out. It is the anchor target for the pipeline diagram in the README - one section
per block.

It deliberately does **not** re-derive the math. Where a block rests on a
mechanism (the `B·Bᵀ` projection, IDF, the null model, scoring), the section
states the architectural role and links to [`MECHANISMS.md`](MECHANISMS.md), which
is the reasoning doc. Architecture answers *what flows where*; mechanisms answers
*why the math is that math*.

Provenance labels on empirical claims: [measured] / [inference] / [design].

Stage map:

| # | stage | file(s) | in -> out |
|---|---|---|---|
| S1 | Ingestion | `adapters/ira.py`, `fixture.py`, `schema.py` | raw source -> `events.parquet` |
| S2 | Load | `bipartite.py` (DuckDB) | Parquet path -> `posts` view |
| S3 | Channels | `bipartite.py` | `posts` -> six IDF-weighted `B` matrices |
| S4 | Null model | `nullmodel.py` | each `B` -> surprise-corrected projection |
| S5 | Fuse | `detect_bipartite.py`, `scoring.py` | projections -> one sparse graph |
| S6 | Prune | `detect_bipartite.py` | graph -> pruned graph |
| S7 | Leiden | `detect_bipartite.py` | graph -> communities |
| S8 | Score | `scoring.py` | communities -> ranked clusters |
| S9 | Roles / Meta / Report | `roles.py`, `meta.py`, `cli.py` | clusters -> `detection_report.json` |

---

## S1 - Ingestion: the vendor-agnostic Parquet contract

Everything above the data layer is blind to where the data came from. A source is
turned into one normalized record set (`EVENT_SCHEMA` in `schema.py`), written as
Parquet, and that file is the only thing the rest of the pipeline sees. A
synthetic fixture and a real export are interchangeable at this boundary: same
input shape, same code path.

Rationale for one flat schema: [`MECHANISMS.md` §1](MECHANISMS.md#1-data-model-why-one-flat-event-schema).

### Real dataset and IRA adapter

**File:** `phantomatics/adapters/ira.py` - **CLI:** `phantomatics ingest --format ira`

Translates the public IRA / FiveThirtyEight CSV into `EVENT_SCHEMA`. An adapter is
a schema translation and nothing above it changes. `ingest` prints a
**channel-availability report**: real dumps are lossy (no perceptual hashes,
retweet structure stripped, URLs shortened), so several channels go dark and
recovery must be read with that caveat. [measured] Confronting this dataset is what
added the `content_hashtag` channel - hashtags survive export when retweet
structure does not. See [`SPRINT6_REAL_DATA.md`](SPRINT6_REAL_DATA.md).

### Synthetic worlds

**File:** `phantomatics/fixture.py` - **CLI:** `phantomatics fixture`

Generates the synthetic worlds and their ground truth: naive, adversarial,
multi-origin, multi-narrative, doppelganger, viral-organic. All handles, domains,
and narratives are fabricated - no real indicators of compromise. Output is
written with an **atomic write** (temp file + rename) so a partial run never leaves
a corrupt snapshot. This is the default input: nothing runs against real data
unless you point it there. See
[`SPRINT7_WORLDS_AND_PROFILES.md`](SPRINT7_WORLDS_AND_PROFILES.md).

### Event snapshot (events.parquet)

**File written by:** S1 - **Schema:** `phantomatics/schema.py` (`EVENT_SCHEMA`)

The materialized snapshot: `post_id, author, created_at, text, is_retweet,
retweeted_post_id, retweeted_author_id, domains[], media_phashes[], lang, source`.
Two fields do non-obvious work: `retweeted_author_id` carries **direction** (the
foundation of the role layer, S9), and `domains[]` / `media_phashes[]` are lists,
so one post becomes a set of tokens - the input to the whole bipartite machinery.

---

## S2 - Load: the posts view (DuckDB relation API)

**File:** `phantomatics/bipartite.py`

The Parquet path is handed to DuckDB through the **relation API**, not an
interpolated SQL string. The path travels as data, not as text spliced into a
query - so a hostile filename cannot become SQL. DuckDB exposes the snapshot as a
`posts` view that every channel builder queries. This is the single read boundary:
channels never touch the file directly.

[design] Path-as-data is a deliberate injection-surface choice, consistent with
the "the detector is itself a target" stance in
[`MECHANISMS.md` §10](MECHANISMS.md#10-red-team-as-a-cross-cutting-layer-not-an-add-on).

---

## S3 - Evidence channels: account x token incidence B

**File:** `phantomatics/bipartite.py`

Each channel is expressed as a sparse **account x token** incidence matrix `B`,
IDF-weighted so a rare shared token counts more than a popular one (weight for a
token shared by `k` accounts = `1/log2(1+k)`, no hard popularity cap). IDF lives
inside the matrix, so popular tokens are damped rather than materialized as an
edge explosion. The six channels are not equal - they differ in resistance to
adversary adaptation, and that difference sets their fusion weights (S5).

| channel | token = | weight | resistance |
|---|---|---|---|
| `shared_source` | same amplified source | 4.0 | highest - abandoning it = abandoning the op |
| `infra_domain` | shared domain | 2.5 | high when shared, but domain rotation is cheap |
| `content_phash` | reused media (perceptual hash) | 2.0 | medium - perturbing the asset breaks it |
| `content_neardup` | near-identical text | 2.0 | medium - unique LLM text breaks it |
| `content_hashtag` | shared hashtag | 2.0 | source-dependent - survives export when RT structure does not |
| `temporal_coretweet` | boosting one post in a window | 1.0 | lowest - time jitter breaks it |

Why several channels and how each degrades:
[`MECHANISMS.md` §3](MECHANISMS.md#3-coordination-channels---why-many-and-how-they-degrade).
The `B` matrix and the `B·Bᵀ` projection:
[`MECHANISMS.md` §4](MECHANISMS.md#4-the-core-accounttoken-bipartite-and-the-bbᵀ-projection).
IDF weighting:
[`MECHANISMS.md` §5](MECHANISMS.md#5-idf-weighting---why-sharing-a-rare-token-means-more).
`content_neardup` internals (SimHash + LSH):
[`MECHANISMS.md` §6](MECHANISMS.md#6-near-duplicate-detection-simhash-lsh-banding).

---

## S4 - Surprise-corrected projection (null model)

**File:** `phantomatics/nullmodel.py` (`surprise_project`) - **CLI:** `--null-gamma`

The projection `A = B·Bᵀ` counts shared tokens, but volume alone manufactures edge
mass: a hyperactive organic account co-occurs with everyone by chance.
`surprise_project` subtracts the co-occurrence expected from account activity and
token popularity, a configuration-model (bipartite Newman-Girvan) correction:

```
A*_ij = max(0, A_ij - gamma · s_i · s_j · k)
```

Popularity is the null hypothesis, not a signal. [design] IDF corrects the *token*
marginal; the null model adds the *account* marginal - the two are complementary.
[measured] Ceiling at `null_gamma = 0.25` (Doppelganger recall breaks at 0.30). A
per-target timing null (`coretweet_target_weights`, `--timing-null`) exists but is
opt-in after a measured net-negative aggregate effect. Full derivation:
[`SPRINT10_NULL_MODEL.md`](SPRINT10_NULL_MODEL.md).

---

## S5 - Channel fusion

**Files:** `phantomatics/detect_bipartite.py`, `phantomatics/scoring.py` - **CLI:** `--profile`

Each channel projection is max-scaled to [0,1] independently (the channels have
incomparable raw units), then summed with weights into one sparse account graph:

```
A_fused = Σ_c weight_c · normalize(A_c)
```

The weights are the red-team decision about resistance (S3), stored in
`scoring.WEIGHT_PROFILES`. A `--profile` (`full_api` / `public_dump`) re-weights
per source: a public dump strips retweet structure a full feed keeps, so the
profile shifts weight to channels that survive export. [design] The profile does
not invent signal - it re-weights what is there. Fusion detail:
[`MECHANISMS.md` §7](MECHANISMS.md#7-fusion-leiden-and-scoring---from-edges-to-a-cluster-ranking).

> Note: `_scale_by_ref` normalizes by the **uncorrected** projection maximum. This
> is the Sprint 10 fix - the earlier normalizer re-inflated null-model survivors
> to 1.0 and silently undid the correction from S4.

---

## S6 - Edge pruning

**File:** `phantomatics/detect_bipartite.py`

Edges below `min_edge_weight` (0.15) are dropped and isolated nodes removed. This
turns the dense fused matrix into a sparse graph Leiden can partition, and it is
the last point where a weak coincidental co-occurrence can leave the pipeline
before it becomes a community.

---

## S7 - Leiden community detection

**File:** `phantomatics/detect_bipartite.py` (`detect_clusters_bipartite`) - **deps:** `igraph`, `leidenalg`

Leiden (`ModularityVertexPartition`, `n_iterations=-1`) partitions the pruned graph
into communities that maximize modularity. Leiden over Louvain is deliberate:
Louvain can emit internally disconnected communities; Leiden guarantees
connectivity and is more stable. [measured] `n_iterations=-1` iterates to
convergence - top score is deterministic across three runs at a fixed seed. A
community is a **suspicion** of coordination, not proof of intent. Why Leiden:
[`MECHANISMS.md` §7](MECHANISMS.md#7-fusion-leiden-and-scoring---from-edges-to-a-cluster-ranking).

---

## S8 - Cluster scoring

**File:** `phantomatics/scoring.py`

Each community is scored by a product of three factors with disjoint jobs:

```
score = density · corroboration · mass
```

- **density** - intensity of the coordination signal (weighted strength x coverage).
- **corroboration** - `max(breadth, peak)`, so a single resistant high-coverage
  channel can carry a cluster instead of being penalized for standing alone.
- **mass** - `internal_edges / (internal_edges + MASS_KNEE)`, `MASS_KNEE = 20`; a
  saturation knee that blocks micro-cluster poisoning and stops a huge organic
  community winning on size.

[inference] Each factor defends a different attack on the ranking: single-channel
adaptation, detector poisoning, size dominance. A product, not a sum - weakness in
one factor zeroes the cluster. Formula detail:
[`MECHANISMS.md` §7](MECHANISMS.md#7-fusion-leiden-and-scoring---from-edges-to-a-cluster-ranking).

---

## S9 - Ranked clusters, roles, meta, report

### Ranked candidate clusters

The scored communities, ordered. This is the output of the account-level pipeline
and the input to the three downstream stages below. Everything past this point is
enrichment or serialization - the coordination decision is already made.

### Role layer (L3)

**File:** `phantomatics/roles.py`

The coordination graph is undirected. Roles rebuild direction from retweet flow
(amplifier -> source) and assign **structural positions**, not intent: `origin`
(the sink everyone retweets), `amplifier` (botnet core), `bridge` (the laundering
node where botnet content crosses into authentic reach), `reach_out` (the external
target). [measured] Roles degrade under adaptation the same way coordination does,
and must be reported as low confidence when adaptation is detected, not faked.
Detail: [`MECHANISMS.md` §8](MECHANISMS.md#8-role-layer-l3-direction-from-the-retweet-flow-graph).

### Meta layer (origin x narrative)

**File:** `phantomatics/meta.py` - **CLI:** `phantomatics meta`

Handles the distributed-source evasion: spread one narrative across many sources so
no two amplifiers share a source. Account-level coordination fragments, but the
sources are still coordinated - so the same bipartite projection runs one level up
(`sources x narrative-buckets`). [measured] On the multi-origin fixture it recovers
all coordinated sources at P=R=F1=1.0. Detail:
[`MECHANISMS.md` §9](MECHANISMS.md#9-meta-cluster-sprint-4-coordination-one-level-up).

### Detection report

**File written by:** `phantomatics/cli.py` -> `detection_report.json` (meta: `meta_report.json`)

The serialized output: ranked clusters, per-cluster evidence, roles, the profile
and channel weights used, and provenance labels. Written atomically. By
construction it never emits an attribution claim - enforced by
`test_report_never_claims_attribution`.

### Analyst hypotheses / human review

The report is a set of **analyst hypotheses**, not verdicts. Attribution - the leap
from "a coordinated cluster of strength X" to "actor Y" - is never automated: it
requires platform-internal telemetry or HUMINT, which is an intelligence problem,
not a signals problem. The last leap is always handed to a human.
Why this is architectural, not a disclaimer:
[`MECHANISMS.md` §2](MECHANISMS.md#2-four-constructs-not-one---decomposing-the-problem)
and [§10](MECHANISMS.md#10-red-team-as-a-cross-cutting-layer-not-an-add-on).
