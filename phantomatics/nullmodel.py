"""Statistical null model - popularity is the null hypothesis, not a signal.

WHY THIS FILE EXISTS (Sprint 10). Every earlier channel measured co-occurrence:
accounts sharing a domain, a phash, a co-retweet bucket. But co-occurrence alone
does not separate coordination from organic virality - a popular topic makes many
independent accounts touch the same artifacts, which is exactly what a shared
domain or a same-window co-retweet looks like. Detecting "these accounts overlap"
is detecting a trend, not a conspiracy.

The fix is to state the null explicitly and score the SURPLUS over it:

  coordination  =  observed co-occurrence  -  what independence would already give

IDF (the existing rare-signal weighting) is one marginal of this null: it discounts
a shared token by the token's own popularity, so sharing a domain used by 3 accounts
outweighs sharing one used by 300. But IDF corrects only the TOKEN side. It does
nothing about the ACCOUNT side: a hyperactive organic account touches many tokens
and therefore co-occurs with everyone, accumulating edge mass from sheer volume.
Two prolific news-sharers look "coordinated" under IDF alone.

This module adds the second marginal - the account side - via the configuration
model, the same null that modularity/Leiden already use internally, so the two
steps of the pipeline now agree on what "expected by chance" means.

Two mechanisms, each closing a distinct organic-virality leak:

  surprise_project  - configuration-model correction on any channel projection.
                      Subtracts the co-occurrence expected from the two accounts'
                      activity and the token-popularity distribution. Closes the
                      "high-activity accounts" leak.
  coretweet_target_weights - per-target timing null on the co-retweet channel.
                      Organic virality is heavy-tailed (a burst then a long tail
                      spanning many windows); coordination is compressed. Discounts
                      co-retweet tokens of targets whose retweets spread far beyond
                      the window - the same-window overlap there is an accidental
                      slice of a long organic process. Closes the "viral burst in a
                      fixed window" leak.

Both are gated: gamma=0 / timing off recovers the pre-Sprint-10 engine exactly,
which is the regression safety net and the A/B lever for measuring their effect.
"""

import numpy as np
import scipy.sparse as sp


def surprise_project(B: sp.csr_matrix, gamma: float = 1.0) -> tuple[sp.csr_matrix, float]:
    """Configuration-model surprise projection of a bipartite incidence B.

    Returns (A*, ref) where

        A*_ij = max(0,  A_ij  -  gamma * s_i * s_j * kappa )

    with A = B Bᵀ the raw (IDF-weighted) co-occurrence, s_i the weighted degree
    of account i (row-sum of B), and kappa = (sum_t c_t²) / S² the token-mass
    concentration (c_t = column-sum of B, S = total mass). gamma*s_i*s_j*kappa is
    the co-occurrence expected under a null that preserves each account's activity
    and distributes it across tokens proportionally to token mass - the bipartite
    analogue of the Newman-Girvan modularity null.

    ref is the maximum of the UNCORRECTED projection A. The detector normalizes A*
    by this reference rather than by A*'s own max. This is load-bearing, not a
    detail: max-normalizing A* by itself would re-inflate whatever barely survives
    the subtraction back up to 1.0, undoing the null (measured on the viral world:
    it ADDED edges above the prune threshold instead of removing them). Dividing by
    the uncorrected max keeps the surplus on the SAME scale as the raw signal, so a
    pair whose co-occurrence is fully explained by chance stays near zero and a
    genuinely over-represented pair keeps a high fraction of its weight.

    Complexity: the correction touches only the nonzeros of A (pairs that actually
    co-occur), so this is O(nnz(A)) on top of the sparse matmul - the same order as
    the plain projection. No dense n×n expectation matrix is ever formed.

    gamma is a resolution/strictness knob:
      gamma = 0    -> no correction; A* == plain projection and ref == its max, so
                      A*/ref reproduces the pre-Sprint-10 max-normalization exactly.
      gamma = 1    -> the exact configuration-model expectation is removed.
      gamma > 1    -> stricter than chance; only strongly over-represented pairs survive.
    """
    A = (B @ B.T).tocsr()
    A.setdiag(0)
    A.eliminate_zeros()
    ref = float(A.data.max()) if A.nnz else 1.0
    if gamma <= 0.0 or A.nnz == 0 or B.shape[1] == 0:
        return A, ref

    s = np.asarray(B.sum(axis=1)).ravel()          # account weighted degree
    c = np.asarray(B.sum(axis=0)).ravel()           # token mass
    S = float(s.sum())
    if S <= 0.0:
        return A, ref
    kappa = float(c @ c) / (S * S)                   # token-mass concentration

    coo = A.tocoo()
    expected = gamma * s[coo.row] * s[coo.col] * kappa
    surplus = coo.data - expected
    keep = surplus > 0.0
    if not keep.any():
        # everything explained by chance - a legitimately empty channel on this world
        return sp.csr_matrix(A.shape, dtype=np.float64), ref
    A_star = sp.csr_matrix(
        (surplus[keep], (coo.row[keep], coo.col[keep])),
        shape=A.shape,
        dtype=np.float64,
    )
    return A_star, ref


def coretweet_target_weights(con, window_s: int) -> dict[str, float]:
    """Per-target timing-null multiplier for the co-retweet channel.

    Returns {target_post_id: factor in (0, 1]} where

        factor_T = min(1, window_s / span_T)

    and span_T is the wall-clock span of all retweets of target T. The intuition
    is the heavy-tailed-vs-compressed distinction the co-retweet channel could not
    make on its own:

      - A COMPRESSED target (all retweets within ~one window, span_T <= window_s)
        gets factor 1.0. This is the coordination-consistent shape - and, crucially,
        also what the genuine injected cluster looks like (amplifiers retweet within
        seconds), so the real signal is preserved, not damped.
      - A HEAVY-TAILED target (retweets spread across many windows, span_T >>
        window_s) gets factor window_s/span_T << 1. Organic virality lives here:
        a fast burst followed by a long trickle spanning minutes to hours. Two
        accounts landing in the same fixed window there is an accidental slice of a
        long organic diffusion, not synchronization, so its evidentiary weight is
        discounted proportionally to how spread out the target actually is.

    This is deliberately NOT a mean-rate factor. Rate alone would punish a tight
    coordinated burst exactly as hard as a tight viral burst (both are fast); the
    honest snapshot-level discriminator is spread, not speed. Two truly compressed
    bursts - one authentic flash, one coordinated - are indistinguishable by timing;
    that is a known limit of the channel, left to fusion and (future) cross-event
    persistence, not papered over here.

    Consistent with the existing threat model: the co-retweet channel is documented
    as the first to fall under adversary adaptation (timing jitter). Discounting
    spread-out targets does not weaken a defended posture - a jittered op already
    scores on shared_source and other channels, not on co-retweet.
    """
    rows = con.execute(
        """
        SELECT retweeted_post_id AS target,
               min(epoch(created_at)) AS t0,
               max(epoch(created_at)) AS t1,
               count(*) AS n
        FROM posts
        WHERE is_retweet AND retweeted_post_id IS NOT NULL
        GROUP BY retweeted_post_id
        """
    ).fetchall()
    w = float(window_s)
    out: dict[str, float] = {}
    for target, t0, t1, n in rows:
        if n is None or n < 2:
            out[str(target)] = 1.0
            continue
        span = float(t1) - float(t0)
        out[str(target)] = 1.0 if span <= w else max(1e-6, w / span)
    return out
