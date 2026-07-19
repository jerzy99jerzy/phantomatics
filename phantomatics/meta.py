"""Sprint 4 - meta-cluster of origins (source-level coordination).

The Sprint 3 shared_source channel has a known evasion: distribute the narrative
across MANY origins so no single source is co-amplified. shared_source then
degrades like every other channel.

But distributing the narrative does not remove the coordination - it moves it UP
a level. If ten origins all seed the SAME narrative in the SAME window, the
origins themselves are coordinated, even though no two amplifiers share a single
source. Detecting this is the same bipartite projection one level up:

  amplifier-level:  accounts x tokens        -> account coordination (Sprints 2/3)
  origin-level:     origins   x narrative-buckets -> ORIGIN coordination (Sprint 4)

A "narrative bucket" is a (content-cluster, time-window) token: origins that
publish near-duplicate narrative content in the same window share the bucket.
This is adaptation-resistant for the same reason shared_source was: abandoning
the shared narrative means abandoning the operation, and narrative is the ONE
thing the operators cannot rotate - it is the payload, not the delivery.

Origins are identified structurally (role='origin' from L3, or high out-reach /
low in-amplification nodes). We then build origins x narrative-buckets and
project to find origin communities.
"""

import math
from dataclasses import dataclass, field

import duckdb
import igraph as ig
import leidenalg as la
import numpy as np
import scipy.sparse as sp

from .bipartite import _incidence
from .scoring import META_MASS_KNEE
from .text import simhash64 as _simhash64


@dataclass
class MetaCluster:
    meta_id: int
    origins: list[str]
    score: float                      # inference
    shared_narratives: list[str]      # measured - narrative buckets linking origins
    n_shared_buckets: int
    notes: list[str] = field(default_factory=list)


def _candidate_origins(con: duckdb.DuckDBPyConnection, min_amplification: int = 2) -> list[str]:
    """Structural origin candidates: accounts amplified by others more than they
    amplify (net narrative sources). Cheap pre-filter before narrative bucketing.
    """
    q = """
        WITH in_amp AS (
            SELECT retweeted_author_id AS acct, count(*) AS n_in
            FROM posts WHERE is_retweet AND retweeted_author_id IS NOT NULL
            GROUP BY 1
        ),
        out_amp AS (
            SELECT author_id AS acct, count(*) AS n_out
            FROM posts WHERE is_retweet AND retweeted_author_id IS NOT NULL
            GROUP BY 1
        )
        SELECT i.acct
        FROM in_amp i LEFT JOIN out_amp o ON i.acct = o.acct
        WHERE i.n_in >= ? AND COALESCE(o.n_out, 0) <= i.n_in
    """
    return [r[0] for r in con.execute(q, [min_amplification]).fetchall()]


def _origin_narrative_tokens(
    con: duckdb.DuckDBPyConnection,
    origins: list[str],
    window_s: int = 3600,
    bands: int = 4,
) -> dict[str, list[str]]:
    """For each origin, tokens = narrative-band-buckets of its ORIGINAL posts,
    with time as a SOFT overlapping window, not a hard part of the token.

    Sprint 4 bugfix: coupling content and time into one token (narr:band:bucket:tbucket)
    was wrong - two origins seeding the SAME narrative in ADJACENT hour-buckets got
    DIFFERENT tokens and looked uncoordinated. Same window-boundary error caught in
    Sprint 1. Fix: emit the narrative token for EACH overlapping time window the post
    falls into (windows step by window_s/2), so posts near a boundary still collide.
    Content identity drives the token; time only gates via overlapping membership.
    """
    if not origins:
        return {}
    origin_set = set(origins)
    rows = con.execute(
        "SELECT author_id, text, epoch(created_at) AS ts FROM posts WHERE NOT is_retweet AND text IS NOT NULL"
    ).fetchall()
    band_bits = 64 // bands
    step = window_s / 2  # 50% overlap: each post lands in 2 adjacent windows
    out: dict[str, list[str]] = {}
    for acct, text, ts in rows:
        if acct not in origin_set:
            continue
        sh = _simhash64(text)
        # two overlapping window ids covering ts
        w0 = int(ts // step)
        for w in (w0, w0 - 1):  # current and previous half-step window
            for b in range(bands):
                bucket = (sh >> (b * band_bits)) & ((1 << band_bits) - 1)
                out.setdefault(acct, []).append(f"narr:{b}:{bucket}:w{w}")
    return out


def detect_meta_clusters(
    con: duckdb.DuckDBPyConnection,
    window_s: int = 3600,
    min_shared: float = 0.15,
    min_meta_size: int = 2,
    seed: int = 1,
) -> list[MetaCluster]:
    origins = _candidate_origins(con)
    account_tokens = _origin_narrative_tokens(con, origins, window_s=window_s)
    if len(account_tokens) < min_meta_size:
        return []

    accounts, tokens, B, acct_index = _incidence(account_tokens)
    if B.shape[1] == 0:
        return []

    A = (B @ B.T).tocsr()
    A.setdiag(0)
    A.eliminate_zeros()
    # normalize
    if A.nnz:
        A.data = A.data / A.data.max()

    upper = sp.triu(A, k=1).tocoo()
    mask = upper.data >= min_shared
    edges = list(zip(upper.row[mask].tolist(), upper.col[mask].tolist()))
    weights = upper.data[mask].tolist()
    if not edges:
        return []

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

    metas: list[MetaCluster] = []
    for mid, members in enumerate(part):
        if len(members) < min_meta_size:
            continue
        names = sorted(g.vs[m]["name"] for m in members)
        rows = [acct_index[a] for a in names]
        sub = B[rows, :]
        col_counts = np.asarray((sub > 0).sum(axis=0)).ravel()
        shared_cols = np.where(col_counts >= 2)[0]
        shared = [tokens[j] for j in shared_cols]

        m = len(names)
        n_pairs = m * (m - 1) / 2
        internal = sum(
            1 for e in g.es
            if g.vs[e.source]["name"] in set(names) and g.vs[e.target]["name"] in set(names)
        )
        # Meta-scoring is deliberately simpler than the account-level scorer:
        # there is only ONE channel here (shared narrative), so corroboration -
        # which exists to blend multi-channel breadth with single-channel peak -
        # is degenerate and omitted rather than faked at a constant 1.0.
        # The knee is smaller than MASS_KNEE because coordinated origin SETS are
        # inherently small (5-10 sources); a knee of 20 would damp every
        # legitimate meta-cluster to near-zero. Named in scoring.py, not a magic
        # number buried here.
        density = internal / n_pairs if n_pairs else 0.0
        mass = internal / (internal + META_MASS_KNEE)
        score = density * mass

        notes = [
            "ORIGIN-LEVEL coordination: distinct sources seeding the same narrative "
            "in-window. Defeats the shared-source evasion (narrative is the payload, "
            "not rotatable). Inference - feeds human review, not attribution."
        ]
        metas.append(
            MetaCluster(
                meta_id=mid, origins=names, score=round(score, 4),
                shared_narratives=shared[:10], n_shared_buckets=len(shared), notes=notes,
            )
        )

    metas.sort(key=lambda m: m.score, reverse=True)
    return metas
