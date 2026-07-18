"""End-to-end smoke tests through the CLI.

WHY SUBPROCESS AND NOT IMPORTS: every bug this project has shipped was an
INTEGRATION bug that unit-level calls could not see:
  BUG-1: cmd_meta called an unimported module -> NameError on first CLI run,
         while meta.detect_meta_clusters() tested fine directly.
  BUG-2: --engine was parsed but ignored; cmd_detect hardcoded the pairwise
         engine, while both engines tested fine when called directly.
  BUG-3: CLI printed leiden cluster_id as the rank label, so "#0" meant
         different clusters in different engines - a reporting lie invisible
         to any test that inspected returned objects.
All three would have failed these tests immediately. The rule: if a user can
run it, a test must run it the same way.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


def cli(*args, cwd=REPO):
    """Run the CLI exactly as a user would. Returns CompletedProcess."""
    return subprocess.run(
        [sys.executable, "-m", "phantomatics.cli", *args],
        cwd=cwd, capture_output=True, text=True,
    )


# --------------------------------------------------------------- fixtures ---

@pytest.fixture(scope="session")
def worlds(tmp_path_factory):
    """Generate all three worlds fresh. Also asserts the fixture command works."""
    out = tmp_path_factory.mktemp("data")
    r = cli("fixture", "--out", str(out))
    assert r.returncode == 0, f"fixture failed:\n{r.stderr}"
    r = cli("fixture", "--out", str(out), "--adversarial")
    assert r.returncode == 0, f"adversarial fixture failed:\n{r.stderr}"
    r = cli("fixture", "--out", str(out), "--multi-origin")
    assert r.returncode == 0, f"multi-origin fixture failed:\n{r.stderr}"

    paths = {
        "naive": (out / "events.parquet", out / "ground_truth.json"),
        "adv": (out / "events_adv.parquet", out / "ground_truth_adv.json"),
        "multi": (out / "events_multi.parquet", out / "ground_truth_multi.json"),
    }
    for name, (snap, truth) in paths.items():
        assert snap.exists(), f"{name}: missing {snap}"
        assert truth.exists(), f"{name}: missing {truth}"
    return paths


def _report(out_dir: Path, name="detection_report.json"):
    p = out_dir / name
    assert p.exists(), f"report not written: {p}"
    return json.loads(p.read_text())


# ------------------------------------------------- every command must RUN ---

@pytest.mark.parametrize("engine", ["bipartite", "pairwise"])
def test_detect_runs_both_engines(worlds, tmp_path, engine):
    """Both engines must be reachable and produce a well-formed report."""
    snap, truth = worlds["naive"]
    out = tmp_path / f"r_{engine}"
    r = cli("detect", "--snapshot", str(snap), "--truth", str(truth),
            "--out", str(out), "--engine", engine)
    assert r.returncode == 0, f"detect --engine {engine} failed:\n{r.stderr}"
    rep = _report(out)
    assert rep["params"]["engine"] == engine
    assert rep["clusters"], "no clusters produced"


def test_engine_flag_actually_routes(worlds, tmp_path):
    """BUG-2 regression, done properly.

    The first version of this test asserted params.engine == requested engine -
    but that field is echoed from argparse regardless of which code path ran.
    Mutation testing proved it: disabling the engine branch entirely left the
    suite green. A test that checks an argument echo tests nothing.

    Real invariant: the flag must CHANGE BEHAVIOUR. The two engines legitimately
    differ in internals (bipartite's near-dup is a bucket approximation, so
    density differs) while agreeing on decisions. So: identical output across
    engines proves the flag is dead."""
    snap, truth = worlds["naive"]
    internals = {}
    for engine in ("bipartite", "pairwise"):
        out = tmp_path / f"route_{engine}"
        r = cli("detect", "--snapshot", str(snap), "--truth", str(truth),
                "--out", str(out), "--engine", engine)
        assert r.returncode == 0, r.stderr
        top = _report(out)["clusters"][0]
        internals[engine] = (top["density"], top["score"])

    assert internals["bipartite"] != internals["pairwise"], (
        "both engines produced identical internals - the --engine flag is not "
        f"routing to different code paths: {internals}"
    )


def test_meta_command_runs(worlds, tmp_path):
    """BUG-1 regression: cmd_meta must not NameError on a missing import."""
    snap, truth = worlds["multi"]
    out = tmp_path / "rm"
    r = cli("meta", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, f"meta failed:\n{r.stderr}"
    assert "NameError" not in r.stderr
    rep = _report(out, "meta_report.json")
    assert "meta_clusters" in rep


# ------------------------------------------------------ recovery contracts ---
# Thresholds are floors, not targets: they encode "the system still finds the
# known positive", and are set BELOW measured values so honest small changes
# don't fail the build, but a real regression does.

def test_naive_recovery(worlds, tmp_path):
    snap, truth = worlds["naive"]
    out = tmp_path / "rn"
    r = cli("detect", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, r.stderr
    rec = _report(out)["recovery_vs_ground_truth"]
    assert rec["recall"] == 1.0, "naive world must recover the full injected cluster"
    assert rec["f1"] >= 0.95
    # The single expected FP is the bridge: it IS semi-coordinated (shares the
    # origin with amplifiers) and L3 labels it as a bridge. Documented tradeoff,
    # not a defect - we accept F1<1.0 rather than hide the laundering node.
    assert rec["false_positives"] in ([], ["acct_bridge_01"])


def test_adversarial_degrades_but_survives(worlds, tmp_path):
    """Under rotation+jitter+unique text the cluster must still be found.
    This is the test that actually validates the channel weights; the naive
    world only validates that infra was injected cleanly."""
    snap, truth = worlds["adv"]
    out = tmp_path / "ra"
    r = cli("detect", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, r.stderr
    rec = _report(out)["recovery_vs_ground_truth"]
    assert rec["f1"] >= 0.85, f"adversarial recovery collapsed: {rec}"


def test_meta_recovers_distributed_origins(worlds, tmp_path):
    """Source-distribution evasion: account-level fragments, origin-level must hold."""
    snap, truth = worlds["multi"]
    out = tmp_path / "rm2"
    r = cli("meta", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, r.stderr
    rec = _report(out, "meta_report.json")["recovery_vs_ground_truth"]
    assert rec["recall"] >= 0.8, f"meta-cluster lost coordinated origins: {rec}"
    assert rec["noise_leak"] == 0, "organic origins must not leak into the meta-cluster"


# ------------------------------------------------------ engine equivalence ---

def test_engines_agree_on_top_ranked_cluster(worlds, tmp_path):
    """BUG-3 regression: the DECISION-RELEVANT output (top-ranked cluster) must
    be engine-independent. Bit-identity of noise clusters is explicitly NOT
    required - the bipartite near-dup channel is a bucket approximation and
    diverges on weak-signal periphery. What must hold: same top cluster, same
    recovery."""
    snap, truth = worlds["naive"]
    recs, tops = {}, {}
    for engine in ("bipartite", "pairwise"):
        out = tmp_path / f"eq_{engine}"
        r = cli("detect", "--snapshot", str(snap), "--truth", str(truth),
                "--out", str(out), "--engine", engine)
        assert r.returncode == 0, r.stderr
        rep = _report(out)
        recs[engine] = rep["recovery_vs_ground_truth"]
        tops[engine] = set(rep["clusters"][0]["accounts"])  # clusters are score-sorted

    assert tops["bipartite"] == tops["pairwise"], (
        "top-ranked cluster diverged between engines - decisions would depend on "
        f"engine choice. bipartite-only={tops['bipartite']-tops['pairwise']}, "
        f"pairwise-only={tops['pairwise']-tops['bipartite']}"
    )
    for k in ("precision", "recall", "f1"):
        assert recs["bipartite"][k] == recs["pairwise"][k], f"{k} diverged: {recs}"


def test_cluster_output_is_score_sorted(worlds, tmp_path):
    """BUG-3 root cause: consumers must be able to trust list order as ranking.
    leiden cluster_id is an arbitrary community label and must never be read
    as a rank."""
    snap, truth = worlds["naive"]
    out = tmp_path / "sorted"
    r = cli("detect", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, r.stderr
    scores = [c["score"] for c in _report(out)["clusters"]]
    assert scores == sorted(scores, reverse=True), f"clusters not score-sorted: {scores}"


# ------------------------------------------------------------ determinism ---

def test_detection_is_deterministic(worlds, tmp_path):
    """Same input + same seed must give the same answer, or nothing downstream
    (triage thresholds, human review queues) is reproducible."""
    snap, truth = worlds["naive"]
    signatures = []
    for i in range(3):
        out = tmp_path / f"det_{i}"
        r = cli("detect", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
        assert r.returncode == 0, r.stderr
        rep = _report(out)
        signatures.append((rep["clusters"][0]["score"], tuple(rep["clusters"][0]["accounts"])))
    assert len(set(signatures)) == 1, f"non-deterministic across runs: {signatures}"


# ------------------------------------------------------- provenance guards ---

def test_report_never_claims_attribution(worlds, tmp_path):
    """The system produces coordination SUSPICION, never attribution. This is a
    design invariant with legal weight (a false 'foreign agent' label is real
    harm), so it is enforced by test, not by discipline."""
    snap, truth = worlds["naive"]
    out = tmp_path / "prov"
    r = cli("detect", "--snapshot", str(snap), "--truth", str(truth), "--out", str(out))
    assert r.returncode == 0, r.stderr
    rep = _report(out)
    prov = rep["provenance"]
    assert "inference" in prov["clusters"].lower()
    assert "not attribution" in prov["clusters"].lower()
    if "top_cluster_roles" in rep:
        assert "not an intent claim" in prov["top_cluster_roles"].lower()


def test_channels_and_weights_stay_in_sync():
    """A channel without a weight (or vice versa) silently drops from fusion."""
    from phantomatics import bipartite, channels, detect
    assert set(detect.CHANNEL_WEIGHTS) == set(channels.CHANNELS), \
        "CHANNEL_WEIGHTS and CHANNELS diverged"
    assert set(bipartite.TOKENIZERS) == set(channels.CHANNELS), \
        "bipartite TOKENIZERS and CHANNELS diverged"


def test_scoring_has_exactly_one_home():
    """Debt-2 guard: the formula was once implemented twice and MASS_KNEE existed
    in three versions (20.0 in the scorer, a hardcoded 5.0 in meta). Changing the
    model then meant editing 2-3 sites and hoping none was missed. This test makes
    re-duplication fail the build instead of silently drifting."""
    src = (REPO / "phantomatics").glob("*.py")
    offenders = []
    for f in src:
        if f.name == "scoring.py":
            continue
        text = f.read_text()
        if "corroboration = max(" in text:
            offenders.append(f"{f.name}: reimplements corroboration")
        if "internal_edges + MASS_KNEE" in text:
            offenders.append(f"{f.name}: reimplements mass")
    assert not offenders, "scoring logic escaped scoring.py: " + "; ".join(offenders)


def test_origin_survives_self_promotion(worlds, tmp_path):
    """Regression for a knife-edge found by threshold sweep, not by eyeballing.

    Origin detection once required out_cluster == 0 exactly. A SINGLE retweet by
    the origin inside its own cluster flipped it to 'amplifier' and the seeder was
    lost. Real narrative sources routinely boost their own amplifiers
    (cross-promotion), so that condition would fail constantly on a real feed.
    Origin is now a RATIO test and must degrade gracefully."""
    import duckdb
    from phantomatics import channels, detect, roles

    snap, truth_path = worlds["naive"]
    tr = json.loads(Path(truth_path).read_text())["roles"]
    origin = tr["origin"]

    for n_self_rt in (0, 1, 3):
        con = duckdb.connect()
        extra = ""
        if n_self_rt:
            rows = " UNION ALL ".join(
                f"SELECT 'selfrt{i}','{origin}','o',now()::timestamptz,'RT',true,"
                f"(SELECT post_id FROM read_parquet('{snap}') WHERE author_id LIKE 'acct_amp%' LIMIT 1 OFFSET {i}),"
                f"(SELECT author_id FROM read_parquet('{snap}') WHERE author_id LIKE 'acct_amp%' LIMIT 1 OFFSET {i}),"
                f"[]::VARCHAR[],[]::VARCHAR[],'pl','synthetic'"
                for i in range(n_self_rt)
            )
            extra = " UNION ALL " + rows
        con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}'){extra}")
        clusters, _ = detect.detect_clusters(channels.extract_all(con))
        ra = roles.assign_roles(con, clusters[0].accounts)
        got = [a.role for a in ra if a.account == origin]
        assert got == ["origin"], (
            f"origin lost its role after {n_self_rt} self-retweets (got {got}) - "
            "the ratio test has regressed to a knife edge"
        )
        con.close()


def test_origin_ratio_is_a_live_parameter():
    """The sweep found origin_in_ratio was DEAD: forced oc==0 made it inert for
    any value in [1, 49]. A parameter that looks calibrated but changes nothing is
    worse than no parameter - it fakes rigour. It must now actually bite."""
    import duckdb
    from phantomatics import roles

    con = duckdb.connect()
    # origin amplified 4x, itself amplifying 2x -> ratio 2.0 passes, 5.0 must not
    con.execute("""
        CREATE TABLE posts AS
        SELECT * FROM (VALUES
          ('p1','amp1','a',now()::timestamptz,'x',true,'o_post','origin',[]::VARCHAR[],[]::VARCHAR[],'pl','s'),
          ('p2','amp2','a',now()::timestamptz,'x',true,'o_post','origin',[]::VARCHAR[],[]::VARCHAR[],'pl','s'),
          ('p3','amp3','a',now()::timestamptz,'x',true,'o_post','origin',[]::VARCHAR[],[]::VARCHAR[],'pl','s'),
          ('p4','amp4','a',now()::timestamptz,'x',true,'o_post','origin',[]::VARCHAR[],[]::VARCHAR[],'pl','s'),
          ('p5','origin','o',now()::timestamptz,'x',true,'a1','amp1',[]::VARCHAR[],[]::VARCHAR[],'pl','s'),
          ('p6','origin','o',now()::timestamptz,'x',true,'a2','amp2',[]::VARCHAR[],[]::VARCHAR[],'pl','s')
        ) AS t(post_id,author_id,author_handle,created_at,text,is_retweet,
               retweeted_post_id,retweeted_author_id,domains,media_phashes,lang,source)
    """)
    cluster = ["origin", "amp1", "amp2", "amp3", "amp4"]

    lenient = roles.assign_roles(con, cluster, origin_in_ratio=2.0)
    strict = roles.assign_roles(con, cluster, origin_in_ratio=5.0)
    r_lenient = [a.role for a in lenient if a.account == "origin"]
    r_strict = [a.role for a in strict if a.account == "origin"]

    assert r_lenient == ["origin"], f"ratio 2.0 should accept 4-in/2-out origin, got {r_lenient}"
    assert r_strict != ["origin"], (
        "ratio 5.0 should reject a 4-in/2-out origin but did not - origin_in_ratio "
        "is inert again"
    )
    con.close()


def test_both_engines_use_the_shared_scorer():
    """Engine equivalence must be structural, not a coincidence maintained by
    hand in two files."""
    from phantomatics import detect, detect_bipartite, scoring
    assert detect.CHANNEL_WEIGHTS is scoring.CHANNEL_WEIGHTS
    assert detect_bipartite.CHANNEL_WEIGHTS is scoring.CHANNEL_WEIGHTS
