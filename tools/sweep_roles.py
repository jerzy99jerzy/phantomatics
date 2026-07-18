"""Sweep the L3 role thresholds against ground truth.

WHY: channel weights were calibrated by an empirical sweep (shared_source=4.0 is
an inflection point, not a hunch). The role thresholds were NOT - they were set
by eyeballing the fixture, which is exactly the overfitting risk flagged in the
code review. This closes that methodological inconsistency.

The question is not "do the current values work" (they do, on the fixture) but
"are they on a stable plateau or a knife edge". A threshold that only works at
exactly 3.0 and breaks at 2.5 and 3.5 is overfit to synthetic data and will not
survive a real feed.

Usage: python -m tools.sweep_roles
"""

import itertools
import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phantomatics import channels, detect, roles  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def evaluate_roles(con, cluster_accounts, truth_roles, **kw):
    """Returns (origin_ok, bridge_ok, reach_ok, n_false_bridges)."""
    ra = roles.assign_roles(con, cluster_accounts, **kw)
    by_role = {}
    for a in ra:
        by_role.setdefault(a.role, []).append(a.account)

    origin_ok = truth_roles["origin"] in by_role.get("origin", [])
    bridge_ok = truth_roles["bridge"] in by_role.get("bridge", [])
    reach_ok = truth_roles["influencer"] in by_role.get("reach_out", [])
    # false bridges: anything labelled bridge that is not the true bridge
    false_bridges = [b for b in by_role.get("bridge", []) if b != truth_roles["bridge"]]
    return origin_ok, bridge_ok, reach_ok, len(false_bridges)


def main():
    snap = REPO / "data" / "events.parquet"
    truth = json.loads((REPO / "data" / "ground_truth.json").read_text())
    tr = truth["roles"]

    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")
    edges = channels.extract_all(con)
    clusters, _ = detect.detect_clusters(edges)
    top = clusters[0].accounts

    print("Sweep: origin_in_ratio x bridge_min_external_out")
    print("(current values: origin_in_ratio=3.0, bridge_min_external_out=1)")
    print()
    print(f"{'in_ratio':>9} {'min_ext':>8} | {'origin':>6} {'bridge':>6} {'reach':>6} {'false_br':>8}")
    print("-" * 56)

    grid_ratio = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 8.0]
    grid_minext = [1, 2, 3]

    results = {}
    for ratio, minext in itertools.product(grid_ratio, grid_minext):
        o, b, rch, fb = evaluate_roles(
            con, top, tr, origin_in_ratio=ratio, bridge_min_external_out=minext
        )
        results[(ratio, minext)] = (o, b, rch, fb)
        mark = lambda x: "OK" if x else "--"  # noqa: E731
        print(f"{ratio:>9} {minext:>8} | {mark(o):>6} {mark(b):>6} {mark(rch):>6} {fb:>8}")

    # plateau analysis: how wide is the region where all three roles are correct
    print()
    perfect = [k for k, v in results.items() if v[0] and v[1] and v[2] and v[3] == 0]
    if perfect:
        ratios = sorted({k[0] for k in perfect})
        minexts = sorted({k[1] for k in perfect})
        print(f"All-correct region: origin_in_ratio in {ratios}, bridge_min_external_out in {minexts}")
        print(f"  -> plateau width (ratio): {len(ratios)}/{len(grid_ratio)} of swept values")
        if len(ratios) == 1:
            print("  -> WARNING: knife edge on origin_in_ratio - overfit risk, single working value")
        else:
            print(f"  -> stable plateau: any value in [{min(ratios)}, {max(ratios)}] works identically")
    else:
        print("No parameter combination recovers all three roles cleanly.")

    con.close()


if __name__ == "__main__":
    main()
