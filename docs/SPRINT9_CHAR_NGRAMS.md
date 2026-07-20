# Sprint 9 - char-n-gram SimHash: a negative result, but a valuable one

A backlog sprint (STATUS.md, an unblocked item). Goal: char-n-grams for the
near-dup channel, to catch word-level paraphrase and short texts that word-3-grams
miss. **Result: char-grams are mechanically correct, but do NOT improve recovery on
measured data. They stay as an option, they do not become the default.**

This is the fifth time measurement refuted an expectation in this project, and the
cleanest example of the discipline: a feature that looked like an obvious
improvement and was mechanically correct turned out to be worthless (and marginally
harmful) on data I do not control.

## What was measured - the weakness is real

[measured] Word-3-grams miss ALL word paraphrases. Changing one word gives 12-25
bits of Hamming difference (threshold ~6). On the LSH band mechanism (what bipartite
actually uses): word-grams share a band on 0/5 paraphrase pairs, char-grams on 2/5,
with 0 false links on the control. Char is strictly safer here (zero FP) and
strictly more sensitive to paraphrase.

[measured] On the adversarial world char gives 2× more shared near-dup buckets
(53 vs 27) - because the adversarial world deliberately uses unique text, exactly
what char catches.

[measured] But short texts are few: only 2% of IRA tweets have <3 words (zero
word-grams). 61% have 11+ words. The "short text" weakness is real but marginal. The
real weakness is paraphrase, not length.

## What was measured - the gain does NOT materialize on recovery

[measured] Adversarial world, full detection: word F1=0.923, char F1=0.923.
**Identical.** Char gives 2× the buckets, but recovery does not change - the extra
links land on accounts already caught by other channels (infra, shared_source).

[measured] Real IRA (public_dump, where near-dup is key because infra/shared are
dead): word 22 accounts / purity 0.818, char 21 accounts / purity 0.810. **Char
slightly WORSE.**

[inference] The multi-channel architecture is resilient: one channel's weakness is
masked by the others. Near-dup is not the bottleneck on either the adversarial world
(infra/shared hold) or on IRA (hashtags hold). Char-grams fix a channel that was not
deciding the outcome. And on IRA the real coordination signal is hashtags and
specific links, not subtle paraphrases, which are few in the set.

## Decision

Char-grams **stay in the code as an option** (`mode='char'` in `_tok_neardup` and
`simhash64`), because they are correct and may help on a set with real paraphrases
(e.g. Doppelganger, where text is recycled across fake outlets). They **do NOT
become the default** - the default stays word, so existing behaviour, the oracle and
the fixtures are untouched.

This is scaffolding, not calibration: the threshold separating paraphrases from
unrelated (~21 bits on char) was picked on an 11-item hand-built example set that I
wrote myself. The margin is thin (21 vs 22, one bit). I am not calibrating this on
data I do not control - and that is precisely why I do not make it the default.

## Why a negative result is valuable

Had I shipped char as the default based on unit tests (where it catches paraphrases
and has zero FP), I would have worsened the system on real data. Measurement on the
full set prevented a bad change. This is the whole value of the "check on data you
do not control" discipline - sometimes the answer is "do not make this the default",
and that is as valuable as a feature that works.

## State

- 29 tests green (5 added). The char/word difference test is mutation-verified.
- The tests assert MECHANICAL properties (char catches paraphrases, does not link
  unrelated texts, handles short text, the default is word) - they do NOT assert a
  recovery gain, which measurement did not show. A test must not lie about the
  result.

## Meta-lesson

Five refutations of an expectation by measurement: the adversarial fixture, test
mutation, real data (hierarchy + metric), the public_dump profile, now char-grams.
The pattern is undeniable: **a feature's mechanical correctness does not imply its
value - only measurement on uncontrolled data settles that, and sometimes it settles
on "no".**
