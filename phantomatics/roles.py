"""L3 role assignment on the directed retweet-flow graph.

Coordination detection (L1) answers 'which accounts move together'. It cannot
answer 'who seeds vs who amplifies vs who launders the narrative into authentic
reach' - that requires DIRECTION, which the undirected coordination graph throws
away. This module rebuilds a directed graph (amplifier -> source) and assigns
roles from flow structure.

Roles (all outputs are INFERENCE, never fact - this is the L3 layer that feeds
human review, not an automated verdict):

  origin     - narrative source: high in-amplification from cluster, ~zero out.
               The seeder. In the coordination graph it looks like just another
               member; here it is the sink that everyone retweets.
  amplifier  - boosts the origin: retweets cluster sources, little original reach.
               The bulk of the botnet.
  bridge     - straddles the boundary: retweets INSIDE the cluster AND is
               retweeted by accounts OUTSIDE it. This is the laundering node -
               the single most important object in the system, because it is
               where botnet content crosses into authentic reach. Rarely a bot;
               often a semi-witting or opportunistic real account.
  reach_out  - authentic-looking account that picks up a bridge and carries it
               to organic audiences. Not part of the op; the op's TARGET.

Everything here is structural inference from retweet direction. Attribution of
intent (witting vs unwitting bridge) is explicitly OUT OF SCOPE and left to L2
human review. A bridge is a structural position, not an accusation.
"""

from dataclasses import dataclass, field

import duckdb
import igraph as ig


@dataclass
class RoleAssignment:
    account: str
    role: str                       # inference
    in_cluster: int                 # measured: retweets received from cluster
    in_external: int                # measured: retweets received from outside cluster
    out_cluster: int                # measured: this account retweeting cluster members
    out_external: int               # measured: this account retweeting outsiders
    bridge_score: float             # inference: boundary-straddling intensity
    notes: list[str] = field(default_factory=list)


def _flow_counts(con: duckdb.DuckDBPyConnection, cluster: set[str]):
    """Directed retweet edges (retweeter -> source), with per-account in/out
    split by whether the counterpart is inside the detected cluster."""
    rows = con.execute(
        """
        SELECT author_id AS src_rt, retweeted_author_id AS dst_src, count(*) AS w
        FROM posts
        WHERE is_retweet AND retweeted_author_id IS NOT NULL
          AND author_id <> retweeted_author_id
        GROUP BY 1, 2
        """
    ).fetchall()
    # src_rt retweets dst_src  => edge src_rt -> dst_src (amplifier -> source)
    return rows


def assign_roles(
    con: duckdb.DuckDBPyConnection,
    cluster_accounts: list[str],
    origin_in_ratio: float = 3.0,
    bridge_min_external_out: int = 1,
    min_origin_amplification: int = 2,
) -> list[RoleAssignment]:
    """Assign roles to cluster members + immediately adjacent accounts.

    Scope: the cluster itself, plus one hop out (to catch bridges' external
    audience). We do NOT role every account in the corpus - only the cluster and
    its boundary, because roles are only meaningful relative to a detected op.
    """
    cluster = set(cluster_accounts)
    rows = _flow_counts(con, cluster)

    # per-account tallies
    in_cluster = {}   # retweets this account RECEIVED from cluster members
    in_external = {}
    out_cluster = {}  # retweets this account MADE of cluster members
    out_external = {}
    neighbors = set(cluster)

    for src_rt, dst_src, w in rows:
        # edge: src_rt amplifies dst_src
        if src_rt in cluster or dst_src in cluster:
            neighbors.add(src_rt)
            neighbors.add(dst_src)
        # tally destination's incoming
        if src_rt in cluster:
            in_cluster[dst_src] = in_cluster.get(dst_src, 0) + w
        else:
            in_external[dst_src] = in_external.get(dst_src, 0) + w
        # tally source's outgoing
        if dst_src in cluster:
            out_cluster[src_rt] = out_cluster.get(src_rt, 0) + w
        else:
            out_external[src_rt] = out_external.get(src_rt, 0) + w

    assignments: list[RoleAssignment] = []
    for acct in sorted(neighbors):
        ic = in_cluster.get(acct, 0)
        ie = in_external.get(acct, 0)
        oc = out_cluster.get(acct, 0)
        oe = out_external.get(acct, 0)
        total_in = ic + ie

        notes: list[str] = []

        # bridge vs influencer are both straddlers; they differ by which side
        # dominates. A bridge PULLS from the cluster (retweets the botnet) more
        # than it is independently amplified; an influencer is a large external
        # sink that merely touches the cluster once. Distinguish by mass balance:
        #   in_external >> out_cluster  => external sink (influencer/target), not bridge
        # A true bridge is a low-reach node whose whole function is the crossing.
        straddles = oc > 0 and ie >= bridge_min_external_out
        bridge_score = 0.0
        is_external_sink = ie >= 4 * max(1, oc)   # amplified far more than it amplifies the cluster
        if straddles and not is_external_sink:
            bridge_score = (oc * ie) / (1 + oe)  # inside-pull * outside-push, damped by pure-external noise

        # ORIGIN: a narrative SINK - amplified by the cluster far more than it
        # amplifies anyone.
        #
        # This used to read `... and oc == 0`, which had two faults a threshold
        # sweep exposed and eyeballing the fixture could not:
        #   1. origin_in_ratio was DEAD. With oc==0 forced, max(1,oc)==1, so the
        #      test collapsed to `total_in >= ratio` - and total_in was 49. Any
        #      ratio from 1.0 to 49 behaved identically. It looked like a tuned
        #      parameter; it was decoration. The real discriminator was oc==0.
        #   2. oc==0 was a knife edge. Injecting a SINGLE retweet by the origin
        #      inside its own cluster flipped it from `origin` to `amplifier` -
        #      losing the seeder entirely. Real narrative sources do retweet their
        #      own amplifiers (cross-promotion, engagement farming), so on a real
        #      feed this would fail constantly.
        #
        # Now the ratio actually governs: origin means "amplified >= ratio times
        # more than it amplifies", which degrades gracefully instead of snapping.
        is_origin = (
            acct in cluster
            and ic >= min_origin_amplification
            and total_in >= origin_in_ratio * oc
        )
        if is_origin:
            role = "origin"
            notes.append(
                f"narrative sink: amplified {total_in}x by others vs {oc}x amplifying "
                f"(ratio threshold {origin_in_ratio})"
            )
        elif straddles and is_external_sink:
            role = "reach_out"
            notes.append(
                "external sink amplified far more than it amplifies the cluster - "
                "authentic-reach TARGET of the op, not a bridge; touches the cluster "
                "but its mass is external"
            )
        elif straddles and bridge_score >= 1.0:
            role = "bridge"
            notes.append(
                "LAUNDERING NODE - carries cluster narrative into external reach; "
                "highest-priority human review; structural position, NOT an intent claim"
            )
        elif acct in cluster and oc > 0:
            role = "amplifier"
        elif acct not in cluster and oe > 0 and oc == 0 and ic == 0:
            # outside the cluster, only retweets external accounts (e.g. a bridge)
            role = "reach_out"
            notes.append("external audience reached via a bridge - the op's target, not a participant")
        elif acct in cluster:
            role = "amplifier"
        else:
            role = "peripheral"

        assignments.append(
            RoleAssignment(
                account=acct, role=role,
                in_cluster=ic, in_external=ie, out_cluster=oc, out_external=oe,
                bridge_score=round(bridge_score, 3), notes=notes,
            )
        )

    # rank: bridges first (most actionable), then origin, then amplifiers
    order = {"bridge": 0, "origin": 1, "amplifier": 2, "reach_out": 3, "peripheral": 4}
    assignments.sort(key=lambda a: (order.get(a.role, 9), -a.bridge_score, -a.in_cluster))
    return assignments
