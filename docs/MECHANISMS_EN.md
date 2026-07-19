# Phantomatics — Mechanisms

Engineering description of the mechanisms actually implemented in the code (not
from memory — each verified against the source). It runs from the raw event to the
meta-cluster, with the math where it is load-bearing, and provenance labels
[measured] / [inference] / [design] on empirical claims.

Constants (confirmed in code): channel weights
`shared_source=4.0, infra_domain=2.5, content_phash=2.0, content_neardup=2.0,
content_hashtag=2.0, temporal_coretweet=1.0`; `MASS_KNEE=20.0`; Leiden
`ModularityVertexPartition, n_iterations=-1`.

> This is the English version of `MECHANISMS.md` (Polish). The Polish file is the
> primary design note; this one tracks it and folds in the channels and notes
> added after it was written (the `content_hashtag` channel from the real-data
> sprint, the char-n-gram result). Where they differ, prefer the code.

---

## 1. Data model: why one flat event schema

The whole system rests on a single normalized record (`EVENT_SCHEMA`): post_id,
author, created_at, text, is_retweet, retweeted_post_id, retweeted_author_id,
domains[], media_phashes[], lang, source. This is not convenience — it is an
architectural boundary. The acquisition layer (a data vendor, a scraper, a
research partner) changes every few months independently of everything else; if
detection depended on the shape of a particular API, every vendor change would
rewrite the core. An adapter translates any source into this schema, and
everything above it is blind to where the data came from. A synthetic fixture and
a real export are INTERCHANGEABLE at this boundary — same input, same code.

Two fields do work that is not obvious at a glance. `retweeted_author_id` (not
just `retweeted_post_id`) carries DIRECTION — who amplifies whose source — which
is the foundation of the role layer (§7). `media_phashes[]` and `domains[]` are
lists because one post can carry many artifacts; that turns a post into a set of
tokens, which is the input to the entire bipartite machinery (§4).

---

## 2. Four constructs, not one — decomposing the problem

Before any mechanism: the system deliberately separates four tasks of differing
difficulty and epistemic status, because conflating them is the most common
failure of this class of tool.

- **Coordination** (which set of accounts acts as one organism) — tractable,
  cheap, confident.
- **Attribution** (who that organism belongs to) — epistemically weakest, most
  costly when wrong. Never fully automated.
- **Narrative extraction** (what frame the cluster pushes) — tractable, but fuzzy
  by definition.
- **Early warning** (what comes next) — not forecasting, only nowcasting a
  trajectory.

The code materializes this separation: coordination detection produces "a
coordinated cluster of strength X", NOT "an enemy botnet". The leap to a named
actor is always labeled as speculation and handed to a human. This is not
cosmetic caution — a false-positive attribution of a real person as a "foreign
agent" is real harm and, in the EU, real legal liability.

---

## 3. Coordination channels — why many, and how they degrade

Coordination is measured by several independent channels, because a single signal
lies and each one can be faked in isolation. Crucially: the channels are NOT
equal — they differ in resistance to adversary adaptation, and that drives the
weights.

| channel | what links accounts | resistance to adaptation |
|---|---|---|
| `shared_source` | amplifying the same source | **highest** — abandoning it = abandoning the operation |
| `infra_domain` | shared domains | high when SHARED, but domain rotation is cheap |
| `content_phash` | reused images/media (perceptual hash) | medium — perturbing the asset breaks it |
| `content_neardup` | near-identical texts | medium — unique LLM text breaks it |
| `content_hashtag` | shared hashtags | source-dependent — survives data export when RT structure does not |
| `temporal_coretweet` | boosting the same post in a window | **lowest** — time jitter breaks it |

[measured] On the adversarial fixture (domain rotation + jitter + unique text +
phash perturbation) four of five original channels are killed; `shared_source`
survives and recovers the cluster at rank 0 on its own. This empirically reversed
the initial assumption that "infra holds longest": *shared* infra holds, but
domain rotation is a cheap countermeasure. Narrative cannot be rotated — it is the
payload, not the delivery channel. Hence weight `shared_source` (4.0) > `infra`
(2.5).

[measured, added after real data] The `content_hashtag` channel was added when
real IRA data broke the others: on a public dump, retweet structure is stripped
and URLs are shortened, so shared_source / temporal / infra go near-dead, but
hashtags survive the export and become the primary live signal. Which channel is
alive is a property of the SOURCE, not the system (see the real-data sprint note).

### Perceptual hashing (phash) — why not a plain hash

A cryptographic hash (SHA) changes completely when a single pixel changes —
useless for detecting a reused meme after recompression or rescaling. A perceptual
hash encodes the STRUCTURE of the image (low-frequency brightness distribution), so
two versions of the same meme have close phashes despite different bytes. This
makes `content_phash` robust to trivial asset variants, but still breakable under
deliberate perturbation (the adversary generates a unique image per account).

---

## 4. The core: account↔token bipartite and the B·Bᵀ projection

This is the central mechanism and the project's largest efficiency change.

### The problem it solves

The naive method (the old `channels.py` engine): for every token shared by k
accounts, build all pairs. A token in k accounts = k(k-1)/2 edges. A token in 500
accounts = 125,000 edges from ONE token. Total cost O(Σ_t k_t²) — quadratic in
token popularity. This is a DoS vector against your own detector: an adversary who
knows the pipeline injects one popular domain into a thousand accounts and blows up
memory before anything is detected. A hard popularity cap (the old cap=25)
suppressed this, but at the cost of cutting legitimate mid-size coordination (a
40-account campaign exceeded the cap and VANISHED).

### The method

Instead of materializing pairs, represent each channel as a sparse incidence
matrix **B** of shape (accounts × tokens). Entry B[i,j] > 0 means "account i used
token j", weighted by the token's IDF (§5). The coordination graph is the WEIGHTED
PROJECTION of the bipartite onto the account axis:

```
A = B · Bᵀ            (accounts × accounts)
A[u,v] = Σ_j B[u,j] · B[v,j]
```

Interpretation of A[u,v]: the sum over all tokens that accounts u and v share, each
weighted by its IDF². Two accounts sharing one rare token get a high weight; two
sharing one popular token get a low one; two sharing nothing get zero (sparsity
preserved). The diagonal is zeroed (an account does not coordinate with itself).

### Why it is faster

`B · Bᵀ` is a sparse matmul: cost scales with the number of non-zero entries
(nnz), not with Σ_t k_t² materialized pairs. A popular token still contributes
cost, but IDF damps its weight BEFORE the projection, and the sparse
representation does not physically create 125k edges in intermediate memory.
[measured] On the fixture, recovery is identical to the pairwise engine (F1=0.963,
same FP), at lower cost.

### A bonus the flat graph did not have: preserved structure

The matrix B remains available after the projection. For any detected cluster you
can ask "which specific tokens link these accounts" (`top_tokens` in the result) —
which domain, which source, which text bucket. This is evidence for the
attribution layer and for red-teaming (telling one large cluster from two
overlapping ones). The flat pairwise graph lost this information in the summation
of weights.

### One mechanism for every channel

Each channel is just a different token definition (`TOKENIZERS`):
domain→token, phash→token, source→`src:{id}`, co-retweet→`ct:{post}:{window}`,
near-dup→`nd:{band}:{bucket}`, hashtag→`ht:{tag}`. Adding a channel = defining a
tokenization, not writing another O(k²) loop. The meta-cluster (§8) is the same
projection one level up.

---

## 5. IDF weighting — why sharing a rare token means more

The weight of a token shared by k accounts is `1 / log₂(1 + k)`. This is a variant
of IDF (inverse document frequency) from information retrieval, ported to
coordination.

Intuition: sharing a domain used by 3 accounts is a strong signal (few use it, the
coincidence is suspicious); sharing a domain used by 300 accounts (e.g.
youtube.com) is almost no signal (everyone uses it). IDF encodes this continuously:

```
k=2   -> weight 0.63     (rare, strong signal)
k=10  -> weight 0.29
k=100 -> weight 0.15
k=500 -> weight 0.11     (popular, weak, but NON-ZERO)
```

The critical difference from the old hard cap: IDF does not ZERO popular tokens, it
damps them. A 40-account campaign sharing a source does not vanish — it gets a
lower weight per token, but still contributes signal, and if it shares MANY tokens
they sum in the projection. A token in a single account (k=1) is dropped — it
carries no information about coordination (there is no one to coordinate with).

[design] Red-team note in the code: IDF alone does not fully defend against an
adversary who spreads a token across enough accounts to dilute it. That is why the
damping lives in IDF (continuous) rather than in a cap (stepwise) — but on a real
feed with k >> n it is worth adding a sanity threshold on extreme popularity BEFORE
the projection (memory protection). (Still open; see STATUS.)

---

## 6. Near-duplicate detection: SimHash + LSH banding

The `content_neardup` channel must detect "near-identical" texts (paraphrases,
minor variants), not just exact copies. The mechanism is two-stage.

### SimHash — a fingerprint robust to small changes

A plain text hash changes completely on one word. SimHash produces a 64-bit
fingerprint that changes PROPORTIONALLY to the change in content:

1. text → word 3-grams (sliding windows of 3 words)
2. each 3-gram → 64-bit hash (blake2b)
3. for each of the 64 bit positions: sum +1 if the bit is set, -1 if not, over all
   3-grams
4. result bit = 1 if the sum is positive, else 0

Effect: two texts differing by one word share most 3-grams, so their fingerprints
differ by few bits. Text similarity = fingerprint closeness in Hamming distance
(the number of differing bits).

[measured, char-n-gram note] Word 3-grams miss WORD-LEVEL paraphrase entirely
(changing one word shifts every 3-gram → high Hamming distance). Character 5-grams
are more paraphrase-robust and fingerprint texts too short for word-3-grams (~2% of
real IRA tweets). But — measured on the LSH band mechanism this engine actually
uses — char-grams did NOT improve recovery (adversarial F1 unchanged; real IRA
slightly worse), because the multi-channel architecture is resilient and near-dup
was never the bottleneck. So char mode is available (`mode='char'`) but word stays
default. A mechanically-correct feature that measurement showed to be worthless on
data we do not control.

### LSH banding — finding close fingerprints without comparing all pairs

Comparing every pair of fingerprints is O(n²) again. LSH (locality-sensitive
hashing) banding avoids it: split the 64 bits into 4 bands of 16 bits. Two accounts
are CANDIDATES for a near-dup pair if they share a full 16-bit band (an identical
slice). The logic: if fingerprints are close in Hamming distance, they very likely
agree on some whole band; if far, they almost certainly do not.

### Two implementations — and here is where the engines differed

- **The pairwise engine** used bands only to find candidates, then VERIFIED the
  Hamming distance (≤6) on the full 64 bits. An edge = proven closeness.
- **The bipartite engine** treats a band bucket as a TOKEN (`nd:band:bucket`).
  Sharing a bucket = an edge, WITHOUT Hamming verification. An approximation:
  faster, but admits pairs that are falsely close within a band.

[measured] This difference shows up ONLY on accounts for which near-dup is the sole
linking signal (organic noise, accounts with no retweets and no shared sources),
never in a multi-channel coordination cluster. The top-ranked cluster is
bit-identical in both engines. (As of the engine-consolidation sprint, the pairwise
engine is retained only as a correctness oracle in tests, not as a user-facing
choice — see the engine-consolidation note.)

---

## 7. Fusion, Leiden, and scoring — from edges to a cluster ranking

### Channel fusion

Each channel projection is normalized separately to [0,1] (max-scaling, because the
channels have incomparable raw units), then summed with weights:

```
A_fused = Σ_c weight_c · normalize(A_c)
```

The weights encode the red-team decision about resistance (§3). Edges below the
threshold (`min_edge_weight=0.15`) are pruned, isolates dropped.

### Leiden — community detection

The Leiden algorithm (`ModularityVertexPartition`) is run on the fused weighted
graph. Leiden partitions the graph into communities that maximize modularity — a
measure of "more edges inside a group than chance would give". Choosing Leiden over
Louvain is deliberate: Louvain can produce internally disconnected communities
(disjoint pieces under one label); Leiden guarantees community connectivity and is
more stable. `n_iterations=-1` = iterate to convergence, for reproducibility (same
result at the same seed — [measured] top score deterministic across 3 runs).

A cluster = a SUSPICION of coordination, not proof of intent. Timed link-sharing
also catches media groups, activists, ad networks — the coordination /
inauthenticity boundary is analytically fuzzy.

### Scoring: density × corroboration × mass

Each cluster gets a score built from three factors with disjoint roles. Formula
(confirmed in code):

**density** — intensity of the coordination signal:
```
density = (Σ_c weight_c · strength_c · coverage_c) / Σ_c weight_c
```
where strength_c = the mean edge weight of channel c inside the cluster,
coverage_c = the fraction of internal pairs connected in channel c. Coverage
carries most of the information: one strong pair is not a cluster, consistent
coverage is.

**corroboration** — how well-proven the cluster is:
```
corroboration = max(breadth, peak)
breadth = (Σ weight_c for channels with coverage_c > 0) / Σ weight_c
peak    = max_c (strength_c · coverage_c)
```
This fixes a logic defect. Originally corroboration = breadth alone (the fraction
of active channels), which PENALIZED the one channel that survived adaptation: a
cluster with one strong resistant signal (shared_source at full coverage) lost to a
cluster of four weak coincidental ones. The rule "do not trust one channel" turned
against itself. `max(breadth, peak)` lets a single resistant, high-coverage signal
carry a cluster on its own.

**mass** — saturated evidentiary mass, blocks poisoning:
```
mass = internal_edges / (internal_edges + MASS_KNEE)     # MASS_KNEE = 20
```
A saturation curve (soft knee): at 20 internal edges mass≈0.5, tending to 1
asymptotically. Two goals at once: (a) a micro-cluster (3 accounts, 1 domain,
coverage=1.0) has negligible mass and will not leapfrog a large multi-channel
cluster on density alone — this blocks the detector-poisoning vector (an adversary
injects a dense micro-cluster to push the real signal down the ranking); (b)
saturation means a huge organic community does not win on size alone.

```
score = density · corroboration · mass
```

[inference] Each of the three factors addresses a different attack vector on the
ranking: density measures signal, corroboration defends against single-channel
adaptation, mass defends against micro-cluster poisoning and size dominance. A
product, not a sum — a cluster must do well on ALL three; weakness in one zeroes it.

---

## 8. Role layer (L3): direction from the retweet-flow graph

The coordination graph is UNDIRECTED — it says "these accounts act together", not
"who steers whom". Roles need direction, rebuilt from retweets (who amplifies
whom: amplifier → source).

For each account in the cluster and its neighborhood, four quantities are computed
[measured from data]: in_cluster (times amplified by the cluster), in_external (by
someone outside), out_cluster (times it amplifies the cluster), out_external. The
roles follow from the balance of these four [inference]:

- **origin** — the narrative sink: high in_cluster, zero out. The source. In the
  coordination graph it looks like an ordinary member; here it is the sink everyone
  retweets.
- **amplifier** — the botnet core: amplifies the source, little reach of its own.
- **bridge** — the boundary straddler: retweets INSIDE the cluster AND is
  retweeted FROM OUTSIDE. This is the laundering node — the point where botnet
  content crosses into authentic reach. The most important object in the system.
  `bridge_score = (out_cluster · in_external) / (1 + out_external)`: the product of
  pull-from-cluster and push-to-outside, damped by purely external noise.
- **reach_out** — the authentic target: massively amplified from outside, touches
  the cluster but the mass is external. The target of the operation, not a
  participant. Distinguished from a bridge by balance: `in_external ≥ 4·out_cluster`
  → external sink, not bridge.

All roles are STRUCTURAL POSITIONS, not charges of intent. "Bridge" does not mean
"witting agent" — it means "an account in a position to carry the narrative
across". Witting vs unwitting is a human judgment (L2), out of scope.

[measured] Roles degrade under adaptation the same way coordination does: on the
adversarial world, origin stops being detectable as a sink (jitter damps
co-retweet → in_cluster falls), and bridge picks up false positives. This is
structural — L3 stands on the same retweet-flow the adversary noises up. A real
system must report this as low role confidence under detected adaptation, not fake
confidence.

---

## 9. Meta-cluster (Sprint 4): coordination one level up

`shared_source` has a known evasion: spread the narrative across many sources so no
one source is co-amplified. Then account-level coordination fragments into many
small clusters (each source with its own isolated sub-botnet).

But distributing sources does not REMOVE coordination — it moves it up. If ten
sources seed the SAME narrative in the SAME window, the sources themselves are
coordinated, even though no two amplifiers share a source. Detecting this is the
same bipartite projection one level up:

```
account level:  accounts × tokens             → account coordination (§4)
source level:   sources  × narrative-buckets  → SOURCE coordination
```

A narrative token = a SimHash content band bucket + a soft overlapping time window.
"Soft overlapping" fixes a window-boundary bug: originally the token coupled
content and time into one (`narr:band:bucket:window`), so two sources seeding the
same narrative in ADJACENT windows got different tokens and looked uncoordinated —
the same window-boundary bug as in Sprint 1. The fix: each post emits a token for
TWO overlapping windows (step = half a window), so a post on the boundary collides
with its neighbor anyway.

[measured] On the multi-origin fixture (5 sources, isolated sub-botnets),
account-level coordination fragments into 11 clusters (largest 6 accounts), and the
meta-cluster recovers all 5 coordinated sources: P=R=F1=1.0, zero organic-noise
leak. Condition: the narrative must be CONSISTENT across sources (a real operation
pushes a consistent frame — this is the assumption from the definition of
narrative). Text that is too noisy breaks the SimHash buckets and the meta-cluster
splits.

---

## 10. Red-team as a cross-cutting layer, not an add-on

Three attack vectors against the DETECTOR ITSELF are built into the design, not
bolted on:

**Adversary adaptation** — an actor aware of detection introduces jitter, unique
LLM text, domain rotation. Temporal and content signals fall first, infrastructure
holds longer, shared source/narrative holds longest. The channel weights and the
adversarial fixture are the answer to this vector.

**Detector poisoning** — the adversary injects artificial coordination around real
accounts to generate false hits and discredit a target or noise up the system. The
`mass` term (saturation + micro-cluster block) and the human-in-the-loop
requirement before attribution are the answer.

**DoS on the detector** — a popular token injected into thousands of accounts blows
up memory in the naive pair materialization. The bipartite (sparse projection
instead of pairs) and IDF (damping instead of explosion) are the answer.

[inference] The common denominator: a detector of influence operations is itself a
target of influence operations. Every mechanism that produces an accusation (a
cluster, a role, an attribution) is designed on the assumption that the adversary
will try to coax that mechanism into a false accusation — hence the consistent
handing of the last leap (intent, actor identity) to a human, never to an
automaton.

---

## Provenance of claims in this document

- Constants (weights, MASS_KNEE, Leiden variant), scoring formulas, tokenization
  shape: read from the source, not from memory.
- [measured] results: recovery F1, degradation under adaptation, multi-origin
  fragmentation — from runs on fixtures against explicit ground truth, and the
  real-data runs described in the sprint notes.
- [inference] / [design] labels: interpretations and design decisions, subject to
  revision as the threat model changes or real data arrives.
- Synthetic-fixture validation is complemented by real IRA data (see the real-data
  sprint note): expect lower recall (survivorship bias in public ground truth) and
  lower precision (richer noise) on any real feed, with an unknown margin.
