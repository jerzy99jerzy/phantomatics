# Pairwise vs bipartite: the mechanism of the difference, step by step

This document takes the reservation from the previous review ("18 vs 19 accounts,
different periphery") and traces it to the end. The conclusion changed during the
analysis, so I start by correcting my own earlier diagnosis.

---

## 0. Correction: what actually differs (and what I did NOT get right)

In the previous review I wrote that the engines "produce slightly different
clusters (size 18 vs 19 on the naive world)" and that "switching the engine changes
peripheral cluster membership". That was only superficially true and **misdiagnosed**.
Tracing the mechanism revealed three things I did not see then:

1. **The top-ranked cluster is bit-identical in both engines** - 14 accounts, zero
   difference. The cluster that actually matters (highest score, real coordination
   signal) is exactly the same in both paths.

2. **The "18 vs 19" numbers came from a reporting bug, not from detection.** The
   CLI printed `cluster_id` (the raw Leiden community index) as the "#" label, and
   `cluster_id` does NOT correspond to rank position and differs between engines.
   So `grep "#0"` was catching **different clusters** in each engine - both happening
   to have the label cluster_id=0, both at the BOTTOM of the ranking (lowest score),
   not the top. I was comparing an apple to a pear, thinking they were two apples.

3. **The real difference is at rank-1 (a noise cluster), not rank-0.** The 18 vs 19
   accounts concern a cluster of score ~0.03 (twenty times lower than the top),
   which is a clump of organic noise, not a coordination signal.

The reporting bug is fixed (the CLI now prints `rank N (leiden_cid=M)`). Below is
the true mechanism of the difference, which remains real but in a completely
different place than I thought.

---

## 1. Where the difference comes from - two tokenizations of the same signal

Both engines compute five coordination channels. Four of them (infra_domain,
content_phash, shared_source, temporal_coretweet at core) are **equivalent**
between engines, because they rest on exact token sharing (the same domain, the
same hash, the same source). The difference sits in ONE channel:
**content_neardup** - and a derivative in temporal_coretweet.

### Pairwise (channels.py): pairwise verification

The old engine does near-dup like this:
1. compute the SimHash of each text (a 64-bit fingerprint)
2. group into LSH buckets (banding) to find CANDIDATE pairs
3. for each candidate pair, **verify the Hamming distance** (`<=6 bits`)
4. an edge forms ONLY if the pair passes Hamming verification

This is exact: two texts are linked if and only if their fingerprints differ by
<=6 bits. The LSH bucket is only an acceleration (reducing pairs to check), not the
final criterion.

### Bipartite (bipartite.py): bucket co-membership

The new engine does near-dup like this:
1. compute the SimHash of each text
2. for each of 4 bands, take a 16-bit slice as a TOKEN (`nd:band:bucket`)
3. account -> list of bucket tokens; the B·Bᵀ projection links accounts sharing a
   token

Here there is **no Hamming verification**. Two accounts are linked if they landed
in the same 16-bit bucket in any band. This is an APPROXIMATION of the exact
near-dup relation: bucket co-membership implies Hamming closeness probably, but not
deterministically.

### The crux of the difference

- **Pairwise**: a near-dup edge = proven closeness (Hamming <=6).
- **Bipartite**: a near-dup edge = a shared LSH bucket (closeness probable,
  unverified).

Bipartite is a touch more GENEROUS in the near-dup channel: it admits pairs that
share a bucket but have a Hamming distance of, say, 8-10 (falsely close within the
16-bit band). Pairwise rejects such pairs at the verification step.

---

## 2. Why the difference touches ONLY noise, not signal

This is the most important part and exactly what makes the approximation acceptable.

The real coordinated cluster (top-ranked, 14 accounts) is bound by **multiple
channels at once**: a shared domain (infra), reused phashes, a shared source
(shared_source), tight co-retweet. These channels are IDENTICAL in both engines
because they rest on exact tokens. A coordination cluster does not need the near-dup
channel to hold - it holds on infra and shared_source, which are bit-identical.
That is why rank-0 is the same down to the account.

The noise cluster (rank-1) is another matter. I traced the accounts that differ:

```
pairwise only:  acct_org_17, acct_org_33   (posts=2-3, retweets=0, sources=0)
bipartite only: acct_org_02                (posts=1,   retweets=0, sources=0)
```

These are organic accounts with NO retweets and NO shared sources. They have no
strong channel - they attach to the noise cluster SOLELY through a weak content
signal (an accidental SimHash collision on short text). This is exactly the region
where the bucket approximation vs Hamming verification produces different edges: at
a weak, borderline near-dup signal, one account is in and the other out, depending
on whether the engine verifies Hamming or trusts the bucket.

The mechanism in one sentence: **the engine difference appears only where near-dup
is the ONLY linking signal - i.e. in organic noise, never in a multi-channel
coordination cluster.**

---

## 3. Why SimHash on short texts amplifies the effect

An extra factor that sharpens this (flagged earlier as a separate TODO). I compute
SimHash on WORD 3-grams. A short organic tweet (e.g. "Weather today is fine (347)")
has 3-4 words, i.e. 1-2 trigrams. With so few features:

- the SimHash fingerprint is dominated by single trigrams
- two unrelated short texts can accidentally land in the same 16-bit band bucket
  (low entropy -> more collisions)
- Hamming verification (pairwise) partly rescues this by checking the full 64 bits;
  bucket co-membership (bipartite) has no such safety net

So it is precisely organic accounts with 1-2 posts that are most prone to diverge
between engines. If the texts were longer (like botnet narratives, 15-20 words), the
fingerprints would be richer and bucket collisions rarer - the difference would
vanish.

---

## 4. Consequences and the design decision

### What it means in practice

- **Recovery is identical** (F1=0.963 both engines, the same FP `acct_bridge_01`),
  because the metric measures the top-ranked cluster against ground truth, and that
  one is bit-identical.
- The difference lives in a noise cluster that is filtered out by score anyway
  (rank-1 has a score 20x lower) and in real use would not reach human review.
- Bipartite is a touch more recall-generous in near-dup (it admits unverified
  bucket pairs), pairwise a touch more precise. Both in a region that does not
  affect decisions.

### Three options

**A. Leave it as is (recommendation).** The difference is in noise below the
significance threshold, top-ranked identical, recovery identical. The cost of
bit-identity buys nothing that changes an operator's decisions. Document the
approximation in the near-dup docstring (done) and close the topic.

**B. Add Hamming verification to bipartite.** After the B·Bᵀ projection, for
near-dup edges, add a Hamming filter on candidate pairs. Restores bit-identity but
reintroduces a per-pair loop for near-dup - partly undoing the performance gain in
that one channel. Sensible ONLY if near-dup ever becomes the only available signal
(e.g. the adversary kills all other channels), which does not happen today.

**C. Improve the near-dup tokenization (char-n-grams).** Instead of word 3-grams,
compute SimHash on char-n-grams (e.g. 4-char). A richer fingerprint on short texts
-> fewer bucket collisions -> the engine difference shrinks on its own, without the
cost of Hamming verification. This addresses the CAUSE (poor entropy of short
texts), not the symptom. The best option if touching the topic at all - but still
optional, because the problem is in noise.

### Recommendation

**A now, C the next time near-dup is touched.** Bit-identity between engines is not
a goal in itself - the goal is for DECISIONS (which cluster reaches review, what
attribution) to be engine-independent. That condition already holds: top-ranked and
recovery are identical. The difference in noise is not a debt to pay off, it is a
property of the approximation that must be known and documented - which this hereby
does.

---

## 5. Meta-lesson (process, not code)

The original reservation was a correct instinct ("the engines produce different
numbers") with a wrong diagnosis ("different top clusters via tokenization"). The
real cause of the numbers was prosaic - a reporting bug confusing cluster_id with
rank - and the real engine difference lies elsewhere and is milder than I suggested.
Lesson: **when two paths produce different numbers, first check whether you are
comparing the same objects, BEFORE you explain the difference with a mechanism.** I
started from the mechanism (tokenization) and was right that it exists, but assigned
it an effect that actually came from a labeling bug. Tracing down to the specific
account (`acct_org_02` vs `acct_org_17/33`) settled what theory alone could not.
