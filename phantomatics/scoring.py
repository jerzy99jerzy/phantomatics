"""Single home for cluster scoring - weights, constants, and the formula.

WHY THIS FILE EXISTS (Debt-2 from the code review): the formula
`density x corroboration x mass` was implemented TWICE (detect.py and
detect_bipartite.py) and MASS_KNEE existed in three versions - imported in one
place, hardcoded as 5.0 in meta.py against 20.0 in the main scorer. Changing the
scoring model meant editing 2-3 sites and hoping none was missed. Now both
engines and the meta layer call one function; drift is structurally impossible.

The three factors are not decoration - each blocks a distinct attack on the
ranking, and they multiply (not sum) so a cluster must hold up on ALL three:

  density       - raw coordination-signal intensity. Measures the attack surface
                  of the cluster itself.
  corroboration - how well-evidenced. Blocks single-channel adaptation: an
                  adversary who defeats four channels should not be able to hide
                  behind the fifth being "only one signal".
  mass          - saturating evidentiary mass. Blocks detector-poisoning (a dense
                  micro-cluster injected to outrank the real signal) at the low
                  end, and size-dominance (a huge organic community winning on
                  volume) at the high end.
"""

from dataclasses import dataclass

# Red-team weighting, ordered by resistance to adversary adaptation:
#   shared_source - last to fall; abandoning it means abandoning the operation
#   infra_domain  - strong when SHARED, but domain rotation is a cheap counter
#   content_*     - defeated by unique LLM text / per-asset perturbation
#   temporal      - falls first; jitter breaks the co-retweet window
#
# shared_source=4.0 is an EMPIRICAL inflection from a weight sweep, not intuition:
# below 4.0 the true cluster loses rank-0 to a diffuse noise cluster on the
# adversarial fixture; at >=4.0 it recovers rank-0 in both worlds. The sweep's
# absolute F1 figures predate the hashtag channel; on the current 6-channel
# engine (defaults, fixture seed 42) the measured recovery is F1 0.96 naive /
# 0.92 adversarial - see README. Higher than 4.0 adds nothing, so 4.0 avoids
# overfitting the channel.
CHANNEL_WEIGHTS: dict[str, float] = {
    "shared_source": 4.0,
    "infra_domain": 2.5,
    "content_phash": 2.0,
    "content_neardup": 2.0,
    "content_hashtag": 2.0,
    "temporal_coretweet": 1.0,
}

# Per-source weight profiles.
#
# Sprint 6 lesson: different sources expose different LIVE channels, so one weight
# set is wrong. On a full API feed, retweet structure and unwrapped URLs exist, so
# shared_source (the most adaptation-resistant channel) dominates. On a public dump
# (e.g. the IRA CSV), Twitter's export strips retweet structure and shortens URLs,
# so shared_source is dead and hashtags carry the load - BUT hashtags are also the
# channel most prone to organic false-clustering (lots of unrelated accounts share
# #news). So on a public dump we do NOT simply promote hashtag to fill the gap; we
# keep it moderate and lean on near-dup, and we RAISE the mass knee so that weak,
# hashtag-only clusters (organic) are damped harder relative to real ones.
#
# The profile does not invent signal that is not there - it re-weights what IS
# available, and tightens the guard on the one channel that is now doing the work.
WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "full_api": dict(CHANNEL_WEIGHTS),  # the default, retweet+URL structure intact
    "public_dump": {
        # Measured, not reasoned. The first version of this profile PENALIZED
        # hashtag (assuming it is organic noise) and RAISED the mass knee. On real
        # IRA data that was WRONG: it dropped a clean HashtagGamer sub-cluster that
        # was defined BY hashtags, and lowered overall cluster purity (0.82 -> 0.79).
        # Lesson (the same one this project keeps relearning): a weight set reasoned
        # from a threat model, not calibrated on data, repeats the mistake it was
        # meant to fix. So public_dump now only CORRECTS the provably-dead channel
        # (shared_source, whose retweet structure the export strips) and otherwise
        # tracks full_api. Hashtag is NOT penalized because on this source it is
        # often the defining signal, not noise.
        "shared_source": 1.0,     # export strips RT structure - do not over-trust scraps
        "infra_domain": 2.5,
        "content_phash": 2.0,
        "content_neardup": 2.0,
        "content_hashtag": 2.0,
        "temporal_coretweet": 1.0,
    },
}

# Per-profile mass knee. Kept EQUAL to full_api: raising it on public_dump was the
# other half of the mistake above (it damped real clusters harder than noise).
MASS_KNEE_PROFILES: dict[str, float] = {
    "full_api": 20.0,
    "public_dump": 20.0,
}

# Soft knee for evidentiary mass: at MASS_KNEE internal edges mass ~= 0.5,
# asymptotic to 1. Chosen so a 3-account micro-cluster is heavily damped while a
# real multi-account cluster saturates.
MASS_KNEE: float = 20.0

# The canonical channel list IS the set of weighted channels - deriving it from
# CHANNEL_WEIGHTS makes "a channel without a weight" structurally impossible
# rather than something a test has to catch after the fact.
CHANNELS: tuple[str, ...] = tuple(CHANNEL_WEIGHTS)

# Meta-layer (origin-level) uses a smaller knee: coordinated origin SETS are
# inherently small (5-10 sources), so a knee of 20 would damp every legitimate
# meta-cluster to near-zero. Explicit and named, rather than a magic 5.0 buried
# in meta.py - the divergence is intentional and now visible in one place.
META_MASS_KNEE: float = 5.0


@dataclass(frozen=True)
class Score:
    """Scoring breakdown. Kept as a value object so reports can show WHY a
    cluster ranked where it did, not just the final number - a bare score is
    not reviewable by a human, and every output of this system is meant to be."""
    score: float
    density: float
    corroboration: float
    mass: float
    breadth: float
    peak: float


def resolve_profile(profile: str = "full_api") -> tuple[dict[str, float], float]:
    """Return (weights, mass_knee) for a named source profile.

    Raises on an unknown profile rather than silently falling back - a wrong
    profile silently mis-weights every cluster, so it must fail loud."""
    if profile not in WEIGHT_PROFILES:
        raise ValueError(
            f"unknown weight profile {profile!r}; known: {sorted(WEIGHT_PROFILES)}"
        )
    return WEIGHT_PROFILES[profile], MASS_KNEE_PROFILES[profile]


def score_cluster(
    strength: dict[str, float],
    coverage: dict[str, float],
    internal_edges: int,
    channels: tuple[str, ...] | None = None,
    weights: dict[str, float] | None = None,
    knee: float = MASS_KNEE,
) -> Score:
    """Score one cluster from its per-channel stats.

    strength[c] - mean normalized edge weight of channel c inside the cluster
    coverage[c] - fraction of internal pairs connected in channel c
    internal_edges - count of fused edges inside the cluster

    coverage carries most of the information: one strong pair is not a cluster,
    consistent coverage is.
    """
    weights = weights or CHANNEL_WEIGHTS
    channels = channels or tuple(weights)
    total_w = sum(weights.values())

    density = sum(weights[c] * strength.get(c, 0.0) * coverage.get(c, 0.0) for c in channels)
    density /= total_w

    # breadth: weighted fraction of channels showing any signal (multi-channel
    # agreement - the "never trust a single channel" rule made numeric)
    active_w = sum(weights[c] for c in channels if coverage.get(c, 0.0) > 0)
    breadth = active_w / total_w

    # peak: strongest single channel's (strength * coverage).
    #
    # WHY max(breadth, peak) AND NOT breadth ALONE: pure breadth was a logical
    # defect. Under adversary adaptation the true cluster may survive on ONE
    # resistant channel (shared_source at full coverage) while noise clusters
    # show many weak accidental channels. Breadth alone then rewards the noise -
    # the rule "don't trust a single channel" turned against the only channel
    # that survived. peak lets one highly-corroborated channel carry a cluster.
    peak = max((strength.get(c, 0.0) * coverage.get(c, 0.0)) for c in channels) if channels else 0.0

    corroboration = max(breadth, peak)
    mass = internal_edges / (internal_edges + knee) if (internal_edges + knee) else 0.0
    score = density * corroboration * mass

    return Score(
        score=round(score, 4),
        density=round(density, 4),
        corroboration=round(corroboration, 4),
        mass=round(mass, 4),
        breadth=round(breadth, 4),
        peak=round(peak, 4),
    )
