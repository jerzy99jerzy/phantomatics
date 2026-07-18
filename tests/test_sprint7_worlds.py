"""Sprint 7 tests: multi-narrative splitting, per-source weight profiles,
Doppelganger threat model. All synthetic, no network.
"""

import json

import duckdb
import pytest

from phantomatics import detect_bipartite, fixture, scoring


# --------------------------------------------------- multi-narrative world ---

def test_multi_narrative_splits_into_coherent_subclusters(tmp_path):
    """Sprint 6 lesson made a fixture: one actor, several narratives. Correct
    behaviour is SPLITTING into per-narrative sub-clusters, not one monolith.
    Metric is intra-cluster purity, not recall against the full actor."""
    snap, truth_path = fixture.write_multi_narrative(str(tmp_path))
    truth = json.loads(open(truth_path).read())
    acct2narr = {a: n for n, accs in truth["sub_clusters"].items() for a in accs}

    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")
    clusters, _, _ = detect_bipartite.detect_clusters_bipartite(con, min_cluster_size=3)

    # every cluster that contains actor accounts must be narrative-pure
    from collections import Counter
    checked = 0
    for c in clusters:
        actor_members = [a for a in c.accounts if a in acct2narr]
        if len(actor_members) < 3:
            continue  # organic-dominated cluster, skip
        narrs = Counter(acct2narr[a] for a in actor_members)
        purity = narrs.most_common(1)[0][1] / len(actor_members)
        assert purity == 1.0, (
            f"cluster mixes narratives ({dict(narrs)}) - detector failed to split "
            "the actor into coherent sub-operations"
        )
        checked += 1
    assert checked >= truth["n_narratives"] - 1, "did not recover the sub-clusters"


# --------------------------------------------------- weight profiles ---------

def test_profiles_resolve_and_unknown_fails_loud():
    w_full, k_full = scoring.resolve_profile("full_api")
    w_dump, k_dump = scoring.resolve_profile("public_dump")
    assert set(w_full) == set(w_dump) == set(scoring.CHANNEL_WEIGHTS)
    # public_dump must differ from full_api on the provably-dead channel only
    assert w_dump["shared_source"] < w_full["shared_source"]
    with pytest.raises(ValueError):
        scoring.resolve_profile("nonexistent")


def test_public_dump_profile_does_not_penalize_hashtag():
    """Regression for a mistake caught by measurement: the first public_dump
    profile penalized hashtag and raised the knee, which dropped a real
    hashtag-defined cluster and LOWERED purity on real IRA data. hashtag must NOT
    be weighted below content on public_dump - on some sources it is the defining
    signal, not noise."""
    w_dump, _ = scoring.resolve_profile("public_dump")
    assert w_dump["content_hashtag"] >= w_dump["content_neardup"] * 0.9, (
        "public_dump penalizes hashtag again - the mistake this test guards against"
    )
    assert scoring.MASS_KNEE_PROFILES["public_dump"] == scoring.MASS_KNEE_PROFILES["full_api"], (
        "public_dump knee raised again - the other half of the same mistake"
    )


def test_profile_changes_fusion_weights(tmp_path):
    """The profile must actually reach the detector (not be an inert flag).
    full_api and public_dump differ on shared_source weight, so on a world WITH
    shared_source signal they must produce different top-cluster scores."""
    snap, _ = fixture.write_multi_origin(str(tmp_path))  # has retweet/shared-source signal
    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")
    full, _, _ = detect_bipartite.detect_clusters_bipartite(con, profile="full_api")
    con2 = duckdb.connect()
    con2.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")
    dump, _, _ = detect_bipartite.detect_clusters_bipartite(con2, profile="public_dump")
    if full and dump:
        assert full[0].score != dump[0].score, (
            "profile did not change scoring - flag is inert on a shared-source world"
        )


# --------------------------------------------------- Doppelganger world ------

def test_doppelganger_is_infra_and_phash_dominant(tmp_path):
    """Different threat model -> mirror-image channel profile. On IRA the live
    channels were hashtag/near-dup; Doppelganger is infra + recycled assets, so
    infra_domain and content_phash must dominate and hashtag must be near-zero.
    This proves the channel architecture generalizes across threat models."""
    snap, truth_path = fixture.write_doppelganger(str(tmp_path))
    truth = json.loads(open(truth_path).read())
    tset = set(truth["cluster_accounts"])

    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")
    clusters, _, _ = detect_bipartite.detect_clusters_bipartite(con, min_cluster_size=3)

    best = max(clusters, key=lambda c: len(set(c.accounts) & tset))
    cov = best.channel_coverage
    assert cov["infra_domain"] > 0.5, "infra should dominate an infra-centric op"
    assert cov["content_phash"] > 0.5, "recycled assets should light up phash"
    assert cov["content_hashtag"] < 0.1, "Doppelganger is not a hashtag campaign"

    s = set(best.accounts)
    recall = len(s & tset) / len(tset)
    assert recall >= 0.9, f"failed to recover the infra-linked cluster: recall={recall}"


def test_doppelganger_provenance_is_flagged():
    """The fixture must self-identify as synthetic, so no one mistakes its
    typosquat domains for real IOCs."""
    _, truth = fixture.build_doppelganger_world()
    assert "SYNTHETIC" in truth["provenance"]
    assert "not real" in truth["provenance"].lower()
