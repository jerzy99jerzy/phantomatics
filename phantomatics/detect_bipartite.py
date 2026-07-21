"""Detection on the bipartite core - the efficient path.

Fuses per-channel sparse projections A_c = B_c B_c^T with the red-team channel
weights, runs Leiden on the fused sparse graph, and scores clusters with the
SAME density x corroboration x mass formula as detect.py. Drop-in equivalent of
detect.detect_clusters, but O(nnz) instead of O(sum_t k_t^2).

Retains the per-channel bipartite matrices, so for any detected cluster we can
answer 'which tokens hold this cluster together' - the structure the flat
pairwise graph discarded.
"""

from dataclasses import dataclass, field

import igraph as ig
import leidenalg as la
import numpy as np
import scipy.sparse as sp

from .bipartite import Bipartite, build_bipartite
from .nullmodel import surprise_project
from .scoring import CHANNELS
# CHANNEL_WEIGHTS re-exported on purpose: the engine-equivalence test asserts
# both engines point at the SAME weight object in scoring.py (identity, not equality).
from .scoring import CHANNEL_WEIGHTS as CHANNEL_WEIGHTS  # noqa: F401
from .scoring import resolve_profile, score_cluster


@dataclass
class Cluster:
    cluster_id: int
    accounts: list[str]
    score: float
    density: float
    corroboration: float
    mass: float
    channel_strength: dict[str, float]
    channel_coverage: dict[str, float]
    n_internal_edges: int
    top_tokens: dict[str, list[str]] = field(default_factory=dict)  # channel -> linking tokens
    notes: list[str] = field(default_factory=list)


def _scale_by_ref(A: sp.csr_matrix, ref: float) -> sp.csr_matrix:
    """Scale nonzero entries by a FIXED reference (the uncorrected projection max),
    not by A's own max. Preserves the surprise magnitude across the null correction
    (see nullmodel.surprise_project). At gamma=0, A is the raw projection and ref is
    its own max, so this reduces to plain per-channel max-normalization to [0,1] -
    exactly the pre-Sprint-10 behaviour, so the legacy path is unchanged."""
    if A.nnz == 0 or ref <= 0:
        return A
    A = A.copy()
    A.data = A.data / ref
    return A


def detect_clusters_bipartite(
    con,
    coretweet_window_s: int = 60,
    min_edge_weight: float = 0.15,
    min_cluster_size: int = 3,
    seed: int = 1,
    profile: str = "full_api",
    null_gamma: float = 0.25,
    timing_null: bool = False,
) -> tuple[list[Cluster], ig.Graph, dict[str, Bipartite]]:
    """Detect coordination clusters on the bipartite core.

    Sprint 10 null model (popularity is the null hypothesis, not a signal):
      null_gamma   - configuration-model surprise strength on every channel
                     projection (see nullmodel.surprise_project). 0.0 recovers the
                     pre-Sprint-10 engine bit-for-bit; 1.0 removes the exact chance
                     expectation. Default 0.25 is the CALIBRATED ceiling: it is the
                     largest value that leaves naive/adversarial F1 and Doppelganger
                     recall unchanged (Doppelganger recall breaks at gamma>=0.30 on
                     the fixture) while measurably cutting the viral-world false-
                     positive score. This is what stops a viral topic's high-activity
                     accounts from forming a spurious dense cluster.
      timing_null  - per-target co-retweet timing discount (heavy-tailed organic
                     virality vs compressed coordination), temporal_coretweet only.
                     Default OFF: measured a net-negative effect on the aggregate
                     viral false-positive score (it helps its target heavy-tail
                     sub-cluster in isolation but, by perturbing the co-retweet
                     channel, shifts the Leiden partition so the top spurious score
                     rises). Kept opt-in, like the Sprint 9 char-n-gram result - a
                     measured mechanism that did not earn a default, not deleted so
                     the measurement stays reproducible.

    Legacy engine (pre-Sprint-10, bit-for-bit): null_gamma=0.0, timing_null=False.
    """
    channel_weights, mass_knee = resolve_profile(profile)
    # 1. per-channel bipartite + surprise-corrected, normalized projection
    bips: dict[str, Bipartite] = {}
    projections: dict[str, sp.csr_matrix] = {}
    all_accounts: set[str] = set()
    for ch in CHANNELS:
        bp = build_bipartite(con, ch, window_s=coretweet_window_s, timing_null=timing_null)
        bips[ch] = bp
        # surprise_project subtracts the co-occurrence expected under independence and
        # returns the UNCORRECTED max as the normalization reference. Normalizing by
        # that ref (not by the corrected matrix's own max) is what keeps the surplus on
        # the raw scale; self-max-normalization would re-inflate the survivors and undo
        # the null. gamma=0 -> A*==raw and ref==raw.max, reproducing the old max-norm.
        A_star, ref = surprise_project(bp.B, gamma=null_gamma)
        projections[ch] = _scale_by_ref(A_star, ref)
        all_accounts.update(bp.accounts)

    accounts = sorted(all_accounts)
    idx = {a: i for i, a in enumerate(accounts)}
    n = len(accounts)

    # 2. fuse into one weighted sparse graph on the shared account index
    fused = sp.csr_matrix((n, n), dtype=np.float64)
    reindexed: dict[str, sp.csr_matrix] = {}
    for ch, A in projections.items():
        bp = bips[ch]
        if A.nnz == 0:
            reindexed[ch] = sp.csr_matrix((n, n))
            continue
        # remap channel-local indices to global account index
        remap = np.array([idx[a] for a in bp.accounts])
        A = A.tocoo()
        R = sp.csr_matrix(
            (A.data, (remap[A.row], remap[A.col])), shape=(n, n)
        )
        reindexed[ch] = R
        fused = fused + channel_weights[ch] * R

    fused = sp.triu(fused, k=1).tocsr()  # undirected, upper triangle
    if fused.nnz == 0:
        return [], ig.Graph(), bips

    # 3. prune weak edges, build igraph
    coo = fused.tocoo()
    mask = coo.data >= min_edge_weight
    edges = list(zip(coo.row[mask].tolist(), coo.col[mask].tolist()))
    weights = coo.data[mask].tolist()
    if not edges:
        return [], ig.Graph(), bips

    used = sorted({v for e in edges for v in e})
    local = {v: i for i, v in enumerate(used)}
    g = ig.Graph(
        n=len(used),
        edges=[(local[a], local[b]) for a, b in edges],
        edge_attrs={"weight": weights},
        vertex_attrs={"name": [accounts[v] for v in used]},
    )

    part = la.find_partition(
        g, la.ModularityVertexPartition, weights="weight", n_iterations=-1, seed=seed
    )

    # helper: per-channel strength/coverage on the reindexed sparse matrices
    def channel_stats(member_global: list[int]):
        strength, coverage = {}, {}
        m = len(member_global)
        n_pairs = m * (m - 1) / 2
        for ch, R in reindexed.items():
            sub = R[member_global, :][:, member_global].tocoo()
            vals = [v for r, c, v in zip(sub.row, sub.col, sub.data) if r < c]
            strength[ch] = (sum(vals) / len(vals)) if vals else 0.0
            coverage[ch] = (len(vals) / n_pairs) if n_pairs else 0.0
        return strength, coverage

    # one pass over edges for ALL clusters: the old per-cluster scan rebuilt
    # set(names) for every edge, making this O(clusters x edges x cluster_size).
    membership = part.membership
    internal_edge_count: dict[int, int] = {}
    for e in g.es:
        a, b = membership[e.source], membership[e.target]
        if a == b:
            internal_edge_count[a] = internal_edge_count.get(a, 0) + 1

    clusters: list[Cluster] = []
    for cid, members in enumerate(part):
        if len(members) < min_cluster_size:
            continue
        names = sorted(g.vs[m]["name"] for m in members)
        member_global = [idx[nm] for nm in names]
        strength, coverage = channel_stats(member_global)

        internal_edges = internal_edge_count.get(cid, 0)

        # Same scorer as the pairwise engine - see scoring.py. Sharing it is what
        # makes engine equivalence a property of the code rather than a coincidence
        # maintained by hand in two places.
        sc = score_cluster(strength, coverage, internal_edges, channels=CHANNELS,
                           weights=channel_weights, knee=mass_knee)
        score, density, corroboration, mass = sc.score, sc.density, sc.corroboration, sc.mass

        # which tokens hold this cluster together (structure the flat graph lost)
        top_tokens = _linking_tokens(bips, names, top_k=3)

        notes = []
        if coverage["infra_domain"] > 0.5:
            notes.append("high infra coverage - verify origin vs amplifier (human review)")
        if coverage["shared_source"] > 0.5 and coverage["infra_domain"] < 0.2:
            notes.append("shared-source dominant, infra weak - consistent with domain rotation (adaptation)")

        clusters.append(
            Cluster(
                cluster_id=cid, accounts=names, score=round(score, 4),
                density=round(density, 4), corroboration=round(corroboration, 4),
                mass=round(mass, 4),
                channel_strength={c: round(v, 4) for c, v in strength.items()},
                channel_coverage={c: round(v, 4) for c, v in coverage.items()},
                n_internal_edges=internal_edges, top_tokens=top_tokens, notes=notes,
            )
        )

    clusters.sort(key=lambda c: c.score, reverse=True)
    return clusters, g, bips


def _linking_tokens(bips: dict[str, Bipartite], member_names: list[str], top_k: int = 3):
    """For each channel, the tokens most shared within the cluster - the concrete
    evidence (which domain, which source, which text bucket) linking members.
    This is what L2 attribution consumes and what the flat pairwise graph erased."""
    out: dict[str, list[str]] = {}
    for ch, bp in bips.items():
        rows = [bp.acct_index[a] for a in member_names if a in bp.acct_index]
        if not rows or bp.B.shape[1] == 0:
            continue
        sub = bp.B[rows, :]
        col_counts = np.asarray((sub > 0).sum(axis=0)).ravel()
        top = np.argsort(-col_counts)[:top_k]
        toks = [bp.tokens[j] for j in top if col_counts[j] >= 2]
        if toks:
            out[ch] = toks
    return out
