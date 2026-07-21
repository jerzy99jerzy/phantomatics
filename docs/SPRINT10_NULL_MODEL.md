# Sprint 10: statistical null model

Popularity is the null hypothesis, not a signal.

## The problem this closes

Every channel up to Sprint 9 measured co-occurrence: accounts sharing a domain, a
phash, a co-retweet bucket, a hashtag. Co-occurrence alone cannot separate
coordination from organic virality. A popular topic makes many independent accounts
touch the same artifacts, which is exactly what a shared domain or a same-window
co-retweet looks like. Detecting "these accounts overlap" detects a trend, not a
conspiracy.

IDF (the rare-signal weighting present since Sprint 2) is one marginal of the fix:
it discounts a shared token by the token's own popularity. But IDF corrects only the
token side. It does nothing about the account side: a hyperactive account touches
many tokens and co-occurs with everyone from sheer volume. Two prolific news-sharers
look coordinated under IDF alone.

## Mechanism

Score the surplus over independence, not the raw overlap:

    coordination  =  observed co-occurrence  -  what independence already predicts

Two mechanisms, each closing a distinct organic-virality leak. Both are gated so
`null_gamma=0.0, timing_null=False` reproduces the pre-Sprint-10 engine bit-for-bit
(the regression safety net and the A/B lever).

### 1. Configuration-model surprise (`nullmodel.surprise_project`)

On any channel projection A = B Bᵀ, subtract the co-occurrence expected under a null
that preserves each account's activity and the token-popularity distribution:

    A*_ij = max(0,  A_ij  -  gamma * s_i * s_j * kappa )

where s_i is the account's weighted degree (row-sum of B), c_t the token mass
(column-sum), S the total mass, and kappa = (sum_t c_t^2) / S^2. This is the
bipartite analogue of the Newman-Girvan modularity null, the same null Leiden already
uses internally, so the graph-construction and community-detection steps now agree on
what "expected by chance" means. IDF corrects the token marginal; this corrects the
account marginal. Together they are the two marginals of the same null, which is the
precise sense in which the null model generalizes the existing rare-signal weighting.

Computed only on the nonzeros of A, so it stays O(nnz) - no dense n x n expectation
matrix is formed.

Normalization is load-bearing. A* is scaled by the maximum of the UNCORRECTED
projection, not by its own max. Self-max-normalization re-inflates whatever barely
survives the subtraction back to 1.0 and undoes the null; measured on the viral world,
that version ADDED edges above the prune threshold instead of removing them. Dividing
by the uncorrected max keeps the surplus on the raw scale.

### 2. Co-retweet timing null (`nullmodel.coretweet_target_weights`) - opt-in

Organic virality is heavy-tailed (a fast burst then a long tail spanning many
windows); coordination is compressed. Per target T, the co-retweet tokens are scaled
by `min(1, window_s / span_T)`: a compressed target (span <= window, which is also
what the genuine injected cluster looks like) keeps factor 1.0; a heavy-tailed target
is discounted. This is deliberately a spread measure, not a rate measure - rate would
punish a tight coordinated burst exactly as hard as a tight viral burst, and two
truly compressed bursts are indistinguishable by timing (a known channel limit, left
to fusion and future cross-event persistence).

## Calibration (measured, fixture seeds fixed)

gamma sweep, timing off, on naive/adversarial/Doppelganger recovery and the viral
false-positive top score:

| gamma | naive F1 | adv F1 | Doppelganger recall | viral FP top |
|------:|---------:|-------:|--------------------:|-------------:|
| 0.00  | 0.963    | 0.923  | 1.000               | 0.1805       |
| 0.25  | 0.963    | 0.923  | 1.000               | 0.1447       |
| 0.30  | 0.963    | 0.923  | 0.667               | 0.1373       |
| 0.50  | 0.963    | 0.923  | 0.667               | 0.1080       |

gamma=0.25 is the calibrated ceiling: the largest value that leaves all recovery
metrics at their legacy values while cutting the viral false-positive score. Recovery
is flat because real coordination concentrates on rare shared tokens (over-represented
versus chance, so surplus survives); the viral cluster's overlap is explained by
account activity and token popularity, so its surplus is subtracted away.
Doppelganger recall breaks at gamma >= 0.30, which fixes the ceiling.

### Acceptance

- No F1 regression on naive (0.963) or adversarial (0.923); Doppelganger recall 1.0.
- Measured viral false-positive reduction: top spurious score 0.1805 -> 0.1447
  (about 20%) at the default. The hashtag channel, a single trending tag shared by a
  crowd, is zeroed entirely by the configuration null (observed ≈ expected).
- Real IRA recovery preserved. On a 32-account slice of the FiveThirtyEight IRA dump
  under the public_dump profile, the null model keeps both recovered clusters; the
  12-account near-dup cluster stays intact (coverage 1.00 -> 0.98) and the
  hashtag-defined cluster loses one boundary account (6 -> 5). Suppressing IRA would
  be a false negative, the opposite failure from the viral world, so this is the
  guard that the null does not over-correct on genuine coordination.

## Timing null: a measured negative result, kept opt-in

The timing null helps its target heavy-tail sub-cluster in isolation (score
0.111 -> 0.102, about 8%) but is net-negative on the aggregate viral false-positive
score: by perturbing the co-retweet channel it shifts the Leiden partition so the top
spurious score rises (0.145 -> 0.183 at gamma=0.25). The configuration null already
subsumes the heavy-tail case, so the timing null does not earn a default. It is kept
opt-in (`--timing-null`) rather than deleted, following the Sprint 9 char-n-gram
precedent: a measured mechanism that did not clear the bar stays in the tree so the
measurement is reproducible.

## Interfaces

- `detect_clusters_bipartite(..., null_gamma=0.25, timing_null=False)`
- CLI: `detect --null-gamma 0.25 [--timing-null]`, `fixture --viral`
- New world: `fixture.build_viral_world` / `write_viral` (ground truth has an empty
  positive set: every reported cluster is a false positive).

## Non-goals

Cross-event cluster persistence (the strongest known discriminator) is still the next
target and still needs a snapshot-versioning layer. The two truly compressed bursts,
authentic and coordinated, that timing cannot separate are exactly where persistence
would adjudicate.
