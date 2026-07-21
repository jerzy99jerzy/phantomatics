"""Sprint 10 calibration sweep: null_gamma x timing_null across all worlds.

Not a test - a measurement harness. Prints recovery (naive/adversarial F1,
multi-origin/doppelganger recall) and viral-world false-positive metrics so the
default gamma is chosen from data, not intuition. Deterministic (fixed seeds).
"""
import tempfile

import duckdb

from phantomatics import detect_bipartite as db
from phantomatics import evaluate, fixture


def _con(parquet):
    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{parquet}')")
    return con


def recovery(parquet, truth_path, profile, gamma, timing):
    con = _con(parquet)
    cl, _, _ = db.detect_clusters_bipartite(
        con, profile=profile, min_cluster_size=3, null_gamma=gamma, timing_null=timing
    )
    rec = evaluate.evaluate(cl, truth_path)
    return rec.f1, rec.recall, rec.precision


def viral_fp(parquet, gamma, timing, profile="full_api"):
    con = _con(parquet)
    cl, _, _ = db.detect_clusters_bipartite(
        con, profile=profile, min_cluster_size=3, null_gamma=gamma, timing_null=timing
    )
    n = len(cl)
    biggest = max((len(c.accounts) for c in cl), default=0)
    top = cl[0].score if cl else 0.0
    flagged = sum(len(c.accounts) for c in cl)
    return n, biggest, top, flagged


def main():
    d = tempfile.mkdtemp()
    naive_p, naive_t = fixture.write_fixture(d, seed=42, adversarial=False)
    adv_p, adv_t = fixture.write_fixture(d, seed=42, adversarial=True)
    dop_p, dop_t = fixture.write_doppelganger(d, seed=23)
    vir_p, _ = fixture.write_viral(d, seed=101)

    print(f"{'gamma':>5} {'tmg':>4} | {'naiveF1':>7} {'advF1':>6} {'dopRec':>6} "
          f"| {'vN':>3} {'vBig':>4} {'vTop':>7} {'vFlag':>5}")
    print("-" * 70)
    for gamma in (0.0, 0.25, 0.5, 0.75, 1.0):
        for timing in (False,):
            nf1, _, _ = recovery(naive_p, naive_t, "full_api", gamma, timing)
            af1, _, _ = recovery(adv_p, adv_t, "full_api", gamma, timing)
            _, dopr, _ = recovery(dop_p, dop_t, "full_api", gamma, timing)
            vn, vbig, vtop, vflag = viral_fp(vir_p, gamma, timing)
            print(f"{gamma:>5.2f} {str(timing):>4} | {nf1:>7.3f} {af1:>6.3f} "
                  f"{dopr:>6.3f} | {vn:>3} {vbig:>4} {vtop:>7.4f} {vflag:>5}")

    print("\n-- timing_null on/off at gamma=0.5 (isolates the co-retweet timing effect) --")
    for timing in (False, True):
        vn, vbig, vtop, vflag = viral_fp(vir_p, 0.5, timing)
        nf1, _, _ = recovery(naive_p, naive_t, "full_api", 0.5, timing)
        print(f"timing={str(timing):>5}: naiveF1={nf1:.3f} | viral n={vn} big={vbig} top={vtop:.4f} flagged={vflag}")


if __name__ == "__main__":
    main()
