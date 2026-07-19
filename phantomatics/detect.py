"""Fusion + community detection + cluster ranking.

Pipeline:
  1. per-channel edges (channels.py)
  2. per-channel normalization to [0,1] (max-scaling) - channels have incomparable raw units
  3. weighted fusion into one multi-signal graph; channel weights encode the
     red-team decision: infra > content > temporal (temporal degrades first
     under adversary adaptation, infra is the most expensive to fake)
  4. edge pruning below threshold, drop isolates
  5. Leiden community detection (over Louvain - stability)
  6. cluster ranking: composite coordination score + per-channel breakdown

Output carries provenance labels:
  measured  - raw per-channel signal counts/weights (facts from data)
  inference - cluster membership and score (model output, not fact)
No attribution here. L2 attribution is a separate, human-in-the-loop stage.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, field

import igraph as ig
import leidenalg as la

from .channels import Edge
from .scoring import CHANNELS
from .scoring import CHANNEL_WEIGHTS, MASS_KNEE, score_cluster

# CHANNEL_WEIGHTS / MASS_KNEE now live in scoring.py (single source of truth).
# Re-exported above for backwards compatibility with existing imports.

# Evidentiary-mass soft knee: at this many internal edges, mass factor ~= 0.5.
# Tuned to personal scale (dozens-hundreds of accounts); raise for larger feeds.


@dataclass
class Cluster:
    cluster_id: int
    accounts: list[str]
    score: float                       # inference, [0,1]
    density: float                     # inference - raw signal intensity
    corroboration: float               # measured - frac of channel-weight active
    mass: float                        # measured - saturating evidentiary mass
    channel_strength: dict[str, float] # measured (mean normalized edge weight per channel)
    channel_coverage: dict[str, float] # measured (frac of internal pairs connected per channel)
    n_internal_edges: int
    notes: list[str] = field(default_factory=list)


def _normalize(edges: list[Edge]) -> dict[str, dict[tuple[str, str], float]]:
    """Per-channel max-scaling to [0,1]."""
    per_channel: dict[str, dict[tuple[str, str], float]] = {c: {} for c in CHANNELS}
    for e in edges:
        per_channel[e.channel][(e.u, e.v)] = e.weight
    for c, d in per_channel.items():
        if not d:
            continue
        mx = max(d.values())
        if mx > 0:
            for k in d:
                d[k] /= mx
    return per_channel


def fuse(edges: list[Edge]) -> tuple[ig.Graph, dict[str, dict[tuple[str, str], float]]]:
    per_channel = _normalize(edges)
    fused: dict[tuple[str, str], float] = defaultdict(float)
    for c, d in per_channel.items():
        w_c = CHANNEL_WEIGHTS[c]
        for pair, w in d.items():
            fused[pair] += w_c * w

    vertices = sorted({a for pair in fused for a in pair})
    v_idx = {v: i for i, v in enumerate(vertices)}
    g = ig.Graph(
        n=len(vertices),
        edges=[(v_idx[u], v_idx[v]) for (u, v) in fused],
        edge_attrs={"weight": list(fused.values())},
        vertex_attrs={"name": vertices},
    )
    return g, per_channel


def detect_clusters(
    edges: list[Edge],
    min_edge_weight: float = 0.15,
    min_cluster_size: int = 3,
    seed: int = 1,
) -> tuple[list[Cluster], ig.Graph]:
    g, per_channel = fuse(edges)

    # prune weak fused edges, drop isolates
    keep = [i for i, w in enumerate(g.es["weight"]) if w >= min_edge_weight]
    g = g.subgraph_edges(keep, delete_vertices=True)
    if g.vcount() == 0:
        return [], g

    part = la.find_partition(
        g,
        la.ModularityVertexPartition,
        weights="weight",
        n_iterations=-1,          # iterate to convergence - reproducibility
        seed=seed,
    )

    clusters: list[Cluster] = []
    for cid, members in enumerate(part):
        if len(members) < min_cluster_size:
            continue
        names = sorted(g.vs[m]["name"] for m in members)
        member_set = set(names)
        n_pairs = len(names) * (len(names) - 1) / 2

        strength: dict[str, float] = {}
        coverage: dict[str, float] = {}
        for c, d in per_channel.items():
            internal = [w for (u, v), w in d.items() if u in member_set and v in member_set]
            strength[c] = sum(internal) / len(internal) if internal else 0.0
            coverage[c] = len(internal) / n_pairs if n_pairs else 0.0

        internal_edges = sum(
            1 for e in g.es
            if g.vs[e.source]["name"] in member_set and g.vs[e.target]["name"] in member_set
        )

        # Scoring lives in scoring.py - one home, both engines. See that module
        # for why the formula is density x corroboration x mass and what attack
        # each factor blocks.
        sc = score_cluster(strength, coverage, internal_edges, channels=CHANNELS)
        score, density, corroboration, mass = sc.score, sc.density, sc.corroboration, sc.mass

        notes = []
        if coverage["infra_domain"] > 0.5:
            notes.append(
                "high infra coverage - strongest channel; verify whether any member is an "
                "origin/seeder rather than amplifier (human review, not automated)"
            )
        if strength["temporal_coretweet"] > 0 and coverage["infra_domain"] == 0:
            notes.append(
                "temporal-only signal - weakest channel alone; organic virality can look like this"
            )

        clusters.append(
            Cluster(
                cluster_id=cid, accounts=names, score=round(score, 4),
                density=round(density, 4), corroboration=round(corroboration, 4),
                mass=round(mass, 4),
                channel_strength={c: round(v, 4) for c, v in strength.items()},
                channel_coverage={c: round(v, 4) for c, v in coverage.items()},
                n_internal_edges=internal_edges, notes=notes,
            )
        )

    clusters.sort(key=lambda c: c.score, reverse=True)
    return clusters, g
