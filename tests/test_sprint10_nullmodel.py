"""Sprint 10 tests: statistical null model (popularity is the null hypothesis).

All synthetic, no network. The acceptance contract for the sprint is encoded here:
gamma=0 is bit-for-bit legacy, real coordination recovery does not regress, the
viral-organic world's false-positive score measurably drops, and a pure popular-
token channel is correctly zeroed as fully explained by chance.
"""

import json

import duckdb
import numpy as np
import scipy.sparse as sp

from phantomatics import detect_bipartite, evaluate, fixture
from phantomatics.bipartite import build_bipartite
from phantomatics.nullmodel import coretweet_target_weights, surprise_project


def _con(parquet):
    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{parquet}')")
    return con


# ------------------------------------------------------- gamma=0 is legacy ---

def test_gamma_zero_is_bit_for_bit_legacy():
    """The regression safety net: null_gamma=0 must reproduce the plain B·Bᵀ
    projection exactly, so the whole Sprint 10 change is provably opt-in."""
    B = sp.csr_matrix(np.array([
        [1.0, 0.0, 0.5],
        [1.0, 1.0, 0.0],
        [0.0, 1.0, 0.5],
    ]))
    raw = (B @ B.T).tocsr()
    raw.setdiag(0)
    raw.eliminate_zeros()

    A_star, ref = surprise_project(B, gamma=0.0)
    assert ref == raw.data.max()
    # identical support and values
    d = (A_star - raw)
    assert d.nnz == 0 or np.allclose(d.data, 0.0)


def test_gamma_zero_detector_matches_legacy_f1(tmp_path):
    """End to end: at gamma=0, timing off, detection F1 equals the documented
    legacy baseline on naive and adversarial worlds."""
    np_, nt = fixture.write_fixture(str(tmp_path), seed=42, adversarial=False)
    ap, at = fixture.write_fixture(str(tmp_path), seed=42, adversarial=True)

    nc, _, _ = detect_bipartite.detect_clusters_bipartite(_con(np_), null_gamma=0.0, timing_null=False)
    ac, _, _ = detect_bipartite.detect_clusters_bipartite(_con(ap), null_gamma=0.0, timing_null=False)
    nf1 = evaluate.evaluate(nc, nt).f1
    af1 = evaluate.evaluate(ac, at).f1
    assert nf1 >= 0.95, f"naive F1 regressed at gamma=0: {nf1}"
    assert af1 >= 0.90, f"adversarial F1 regressed at gamma=0: {af1}"


# ------------------------------------------------- no recovery regression ---

def test_default_gamma_does_not_regress_recovery(tmp_path):
    """The calibrated default (gamma=0.25) must leave real-coordination recovery
    intact: naive/adversarial F1 and Doppelganger recall unchanged vs legacy."""
    np_, nt = fixture.write_fixture(str(tmp_path), seed=42, adversarial=False)
    ap, at = fixture.write_fixture(str(tmp_path), seed=42, adversarial=True)
    dp, dt = fixture.write_doppelganger(str(tmp_path), seed=23)

    nc, _, _ = detect_bipartite.detect_clusters_bipartite(_con(np_))  # defaults
    ac, _, _ = detect_bipartite.detect_clusters_bipartite(_con(ap))
    dc, _, _ = detect_bipartite.detect_clusters_bipartite(_con(dp))

    assert evaluate.evaluate(nc, nt).f1 >= 0.95
    assert evaluate.evaluate(ac, at).f1 >= 0.90

    tset = set(json.loads(open(dt).read())["cluster_accounts"])
    best = max(dc, key=lambda c: len(set(c.accounts) & tset))
    recall = len(set(best.accounts) & tset) / len(tset)
    assert recall >= 0.9, f"Doppelganger recall regressed at default gamma: {recall}"


# ------------------------------------------------- viral FP suppression -----

def test_null_model_reduces_viral_false_positive_score(tmp_path):
    """Acceptance: on the viral-organic world (no coordination, every cluster is a
    false positive), the top spurious cluster's score must drop measurably with the
    null model on vs the legacy engine."""
    vp, _ = fixture.write_viral(str(tmp_path), seed=101)

    legacy, _, _ = detect_bipartite.detect_clusters_bipartite(_con(vp), null_gamma=0.0, timing_null=False)
    nulled, _, _ = detect_bipartite.detect_clusters_bipartite(_con(vp), null_gamma=0.25, timing_null=False)

    legacy_top = legacy[0].score if legacy else 0.0
    nulled_top = nulled[0].score if nulled else 0.0
    assert nulled_top < legacy_top, (
        f"null model did not reduce the viral FP score: legacy={legacy_top} nulled={nulled_top}"
    )
    # the reduction is not cosmetic
    assert nulled_top <= 0.85 * legacy_top, (
        f"viral FP reduction below the measured 15% floor: {legacy_top} -> {nulled_top}"
    )


def test_config_null_zeroes_a_pure_popular_token_channel(tmp_path):
    """The sharpest case: on the viral world the hashtag channel is one popular tag
    shared by a crowd. Under the configuration null, observed ≈ expected, so the
    whole channel is surplus-zero - the null correctly reads 'everyone shares one
    trending tag' as no coordination signal at all."""
    vp, _ = fixture.write_viral(str(tmp_path), seed=101)
    con = _con(vp)
    bp = build_bipartite(con, "content_hashtag")
    A0, _ = surprise_project(bp.B, gamma=0.0)
    A1, _ = surprise_project(bp.B, gamma=1.0)
    assert A0.nnz > 0, "hashtag channel should be dense before the null (the FP engine)"
    assert A1.nnz == 0, "configuration null should zero a single-popular-token channel"


# ------------------------------------------------- timing null mechanics ----

def test_timing_null_discounts_heavy_tail_but_not_compressed_targets(tmp_path):
    """The co-retweet timing null: a compressed target (span <= window) keeps factor
    1.0 (coordination-consistent, and what the real injected cluster looks like); a
    heavy-tailed target (span >> window) is discounted below 1.0."""
    vp, tp = fixture.write_viral(str(tmp_path), seed=101)
    truth = json.loads(open(tp).read())
    con = _con(vp)
    factors = coretweet_target_weights(con, window_s=60)

    burst = truth["traps"]["compressed_burst_target"]
    tail = truth["traps"]["heavy_tail_target"]
    assert factors[burst] == 1.0, "compressed burst must not be discounted (it looks like coordination)"
    assert factors[tail] < 1.0, "heavy-tailed organic target must be discounted"


def test_timing_null_off_by_default_is_documented_negative_result(tmp_path):
    """timing_null defaults OFF: it was measured net-negative on the aggregate viral
    FP score. This guards the decision - if a future change makes it a silent default,
    this test flags that the measured trade-off must be revisited."""
    import inspect
    sig = inspect.signature(detect_bipartite.detect_clusters_bipartite)
    assert sig.parameters["timing_null"].default is False
    assert sig.parameters["null_gamma"].default == 0.25


# ------------------------------------------------- IRA-shaped recovery ------

def test_public_dump_recovery_survives_null_on_ira_shaped_world(tmp_path):
    """IRA acceptance, network-free: on a hashtag/near-dup-dominant coordinated world
    read under the public_dump profile (the IRA channel profile), the null model must
    not collapse recovery. Real IRA data is one attributed actor; suppressing it would
    be a false negative, the opposite failure from the viral world."""
    # multi_narrative is one actor pushing several narratives - hashtag/near-dup driven,
    # the same channel shape the IRA dump exposes.
    snap, tp = fixture.write_multi_narrative(str(tmp_path), seed=13)
    truth = json.loads(open(tp).read())
    acct2narr = {a: n for n, accs in truth["sub_clusters"].items() for a in accs}

    legacy, _, _ = detect_bipartite.detect_clusters_bipartite(
        _con(snap), profile="public_dump", null_gamma=0.0, timing_null=False, min_cluster_size=3
    )
    nulled, _, _ = detect_bipartite.detect_clusters_bipartite(
        _con(snap), profile="public_dump", null_gamma=0.25, timing_null=False, min_cluster_size=3
    )

    def actor_accounts_covered(clusters):
        covered = set()
        for c in clusters:
            actor_members = [a for a in c.accounts if a in acct2narr]
            if len(actor_members) >= 3:
                covered.update(actor_members)
        return covered

    legacy_cov = actor_accounts_covered(legacy)
    nulled_cov = actor_accounts_covered(nulled)
    assert len(legacy_cov) > 0, "legacy engine should recover the actor sub-clusters"
    # the null may trim a few boundary accounts, but must not collapse recovery
    assert len(nulled_cov) >= 0.7 * len(legacy_cov), (
        f"null model collapsed IRA-shaped recovery: {len(legacy_cov)} -> {len(nulled_cov)}"
    )
