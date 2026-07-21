"""Phantomatics CLI - Sprint 2.

  python -m phantomatics.cli fixture --out data/
  python -m phantomatics.cli detect --snapshot data/events.parquet \
      [--truth data/ground_truth.json] [--out reports/] \
      [--window 60] [--min-edge 0.15] [--min-size 3]

`detect` reads ANY Parquet snapshot conforming to EVENT_SCHEMA - synthetic
fixture and real vendor exports are interchangeable at this boundary.
"""

import argparse
import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from . import detect_bipartite, evaluate, fixture, meta, roles
from . import scoring
from .scoring import CHANNELS


def cmd_ingest(args):
    """Convert a real-world dataset (via an adapter) into an EVENT_SCHEMA Parquet
    snapshot, and print the channel-availability report so downstream recovery is
    read with dead channels in mind."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .schema import EVENT_SCHEMA

    if args.format == "ira":
        from .adapters.ira import load_ira_csv
        rows, rep = load_ira_csv(args.input, limit=args.limit)
    else:
        raise SystemExit(f"unknown format: {args.format}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "events.parquet"
    tmp = out_path.with_suffix(".parquet.tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=EVENT_SCHEMA), tmp)
    tmp.replace(out_path)

    print(f"ingested {rep.rows_out}/{rep.rows_in} rows, {rep.accounts} accounts")
    print(f"retweets: {rep.retweets} (target recovered: {rep.retweets_with_target})")
    print(f"URL tokens: {rep.domains_extracted}, t.co-only: {rep.tco_shortened}")
    print("channel availability on this source:")
    for ch, status in rep.channel_availability.items():
        print(f"  {ch}: {status}")
    for note in rep.notes:
        print(f"  note: {note}")
    print(f"snapshot: {out_path}")


def cmd_fixture(args):
    parquet, truth = fixture.write_fixture(args.out, seed=args.seed, adversarial=args.adversarial)
    print(f"fixture written: {parquet}  (adversarial={args.adversarial})")
    print(f"ground truth:    {truth}")
    if getattr(args, "multi_origin", False):
        mp, mt = fixture.write_multi_origin(args.out, seed=7)
        print(f"multi-origin:    {mp}")
        print(f"ground truth:    {mt}")
    if getattr(args, "multi_narrative", False):
        mp, mt = fixture.write_multi_narrative(args.out, seed=13)
        print(f"multi-narrative: {mp}")
        print(f"ground truth:    {mt}")
    if getattr(args, "doppelganger", False):
        dp, dt = fixture.write_doppelganger(args.out, seed=23)
        print(f"doppelganger:    {dp}")
        print(f"ground truth:    {dt}")
    if getattr(args, "viral", False):
        vp, vt = fixture.write_viral(args.out, seed=101)
        print(f"viral-organic:   {vp}")
        print(f"ground truth:    {vt}  (empty positive set: every cluster is a false positive)")


def cmd_meta(args):
    con = duckdb.connect()
    # Relation API, not an f-string into SQL: the snapshot path is user input,
    # and interpolating it into a query is an injection surface (and breaks on
    # paths containing quotes). read_parquet() takes the path as data.
    con.read_parquet(args.snapshot).create_view("posts")
    metas = meta.detect_meta_clusters(con, window_s=args.window)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": args.snapshot,
        "meta_clusters": [dataclasses.asdict(m) for m in metas],   # inference
        "provenance": {
            "meta_clusters": "inference - ORIGIN-level coordination (distinct sources, "
            "same narrative in-window); defeats source-distribution evasion; feeds human review",
        },
    }
    print(f"origin-level meta-clusters: {len(metas)}")
    for m in metas:
        print(f"  meta#{m.meta_id} score={m.score} origins={len(m.origins)} "
              f"shared_narrative_buckets={m.n_shared_buckets}")
        print(f"     origins: {', '.join(m.origins)}")

    if args.truth:
        truth = json.loads(Path(args.truth).read_text())
        coord = set(truth.get("meta_cluster_origins", []))
        noise = set(truth.get("noise_origins", []))
        if coord and metas:
            best = max(metas, key=lambda m: len(set(m.origins) & coord))
            s = set(best.origins)
            tp = len(s & coord)
            p = tp / len(s) if s else 0.0
            rr = tp / len(coord) if coord else 0.0
            f1 = 2 * p * rr / (p + rr) if (p + rr) else 0.0
            leak = len(s & noise)
            report["recovery_vs_ground_truth"] = {
                "precision": round(p, 3), "recall": round(rr, 3), "f1": round(f1, 3),
                "noise_leak": leak,
            }
            print(f"recovery vs truth: P={p:.2f} R={rr:.2f} F1={f1:.2f} noise_leak={leak}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "meta_report.json"
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    tmp.replace(out_path)
    print(f"report: {out_path}")


def cmd_detect(args):
    con = duckdb.connect()
    # Relation API, not an f-string into SQL: the snapshot path is user input,
    # and interpolating it into a query is an injection surface (and breaks on
    # paths containing quotes). read_parquet() takes the path as data.
    con.read_parquet(args.snapshot).create_view("posts")
    n_posts, n_authors = con.execute(
        "SELECT count(*), count(DISTINCT author_id) FROM posts"
    ).fetchone()

    clusters, graph, bips = detect_bipartite.detect_clusters_bipartite(
        con, coretweet_window_s=args.window,
        min_edge_weight=args.min_edge, min_cluster_size=args.min_size,
        profile=args.profile,
        null_gamma=args.null_gamma, timing_null=args.timing_null,
    )
    # channel signal counts straight from the bipartite matrices (no separate
    # pairwise pass): nnz of each channel's incidence is its raw signal volume.
    per_channel_counts = {c: int(bips[c].B.nnz) if c in bips else 0 for c in CHANNELS}

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": args.snapshot,
        "params": {
            "profile": args.profile,
            "engine": "bipartite",
            "coretweet_window_s": args.window,
            "min_edge_weight": args.min_edge,
            "min_cluster_size": args.min_size,
            "null_gamma": args.null_gamma,
            "timing_null": args.timing_null,
            "channel_weights": scoring.WEIGHT_PROFILES[args.profile],
        },
        "input": {"posts": n_posts, "authors": n_authors},           # measured
        "edges_per_channel": per_channel_counts,                     # measured
        "graph": {"vertices": graph.vcount(), "edges": graph.ecount()},
        "clusters": [dataclasses.asdict(c) for c in clusters],       # inference
        "provenance": {
            "edges_per_channel": "measured",
            "clusters": "inference - coordination suspicion, NOT proof of intent, NOT attribution",
        },
    }

    # L3 roles for the top-ranked cluster (origin / amplifier / bridge / reach_out)
    role_assignments = []
    if clusters:
        ra = roles.assign_roles(con, clusters[0].accounts)
        role_assignments = [dataclasses.asdict(a) for a in ra]
        report["top_cluster_roles"] = role_assignments      # inference
        report["provenance"]["top_cluster_roles"] = (
            "inference - structural role from retweet-flow; bridge = laundering "
            "POSITION, not an intent claim; feeds human review, not an automated verdict"
        )

    if args.truth:
        rec = evaluate.evaluate(clusters, args.truth)
        report["recovery_vs_ground_truth"] = dataclasses.asdict(rec)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "detection_report.json"
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    tmp.replace(out_path)

    # console summary
    print(f"posts={n_posts} authors={n_authors}")
    print("edges per channel: " + ", ".join(f"{c}={n}" for c, n in per_channel_counts.items()))
    print(f"fused graph: {graph.vcount()} vertices, {graph.ecount()} edges (post-pruning)")
    print(f"clusters (size>={args.min_size}): {len(clusters)}")
    for rank, c in enumerate(clusters[:5]):
        cov = c.channel_coverage
        # rank = ranking position (0 = highest score); cid = the raw Leiden
        # community index, which does NOT correspond to rank and differs between
        # engines. We used to print cid as "#", which misleadingly suggested the
        # engines produced different top clusters - in reality top-ranked is identical.
        print(
            f"  rank {rank} (leiden_cid={c.cluster_id}) score={c.score} "
            f"(dens={c.density} x corrob={c.corroboration} x mass={c.mass}) "
            f"size={len(c.accounts)}"
        )
        print(
            f"       coverage: shared_src={cov['shared_source']} infra={cov['infra_domain']} "
            f"phash={cov['content_phash']} neardup={cov['content_neardup']} "
            f"coretweet={cov['temporal_coretweet']}"
        )
        for n in c.notes:
            print(f"       note: {n}")

    if role_assignments:
        print("top-cluster roles (L3, inference - feeds human review):")
        for a in role_assignments:
            if a["role"] in ("origin", "bridge", "reach_out"):
                print(
                    f"  {a['role']:10} {a['account']:24} "
                    f"in_cl={a['in_cluster']} in_ext={a['in_external']} "
                    f"out_cl={a['out_cluster']} bscore={a['bridge_score']}"
                )
        n_amp = sum(1 for a in role_assignments if a["role"] == "amplifier")
        print(f"  amplifiers: {n_amp}")

    if args.truth:
        r = report["recovery_vs_ground_truth"]
        print(
            f"recovery vs truth: P={r['precision']} R={r['recall']} F1={r['f1']} "
            f"jaccard={r['jaccard']} FP={r['false_positives']} FN={r['false_negatives']}"
        )
    print(f"report: {out_path}")


def main():
    p = argparse.ArgumentParser(prog="phantomatics")
    sub = p.add_subparsers(required=True)

    ing = sub.add_parser("ingest", help="convert a real dataset into a Parquet snapshot via an adapter")
    ing.add_argument("--input", required=True, help="path to source file (e.g. IRA CSV)")
    ing.add_argument("--format", choices=["ira"], default="ira")
    ing.add_argument("--out", default="data")
    ing.add_argument("--limit", type=int, default=None, help="cap rows (for sampling large files)")
    ing.set_defaults(func=cmd_ingest)

    f = sub.add_parser("fixture", help="generate synthetic world + ground truth")
    f.add_argument("--out", default="data")
    f.add_argument("--seed", type=int, default=42)
    f.add_argument("--adversarial", action="store_true",
                   help="adaptation-hardened cluster: domain rotation + jitter + unique text")
    f.add_argument("--multi-origin", action="store_true",
                   help="source-distribution world: shared_source defeated, coordination at origin level")
    f.add_argument("--multi-narrative", action="store_true",
                   help="one actor, several parallel narratives (tests sub-cluster splitting)")
    f.add_argument("--doppelganger", action="store_true",
                   help="infra-centric operation, synthetic from documented Doppelganger TTPs")
    f.add_argument("--viral", action="store_true",
                   help="viral-organic world: NO coordination, only a trend (null-model false-positive test)")
    f.set_defaults(func=cmd_fixture)

    d = sub.add_parser("detect", help="run coordination detection on a Parquet snapshot")
    d.add_argument("--snapshot", required=True)
    d.add_argument("--truth", default=None)
    d.add_argument("--out", default="reports")
    d.add_argument("--window", type=int, default=60)
    d.add_argument("--min-edge", type=float, default=0.15)
    d.add_argument("--min-size", type=int, default=3)
    d.add_argument("--profile", choices=["full_api", "public_dump"], default="full_api",
                   help="source weight profile: full_api (RT+URLs intact) or public_dump (RT structure stripped)")
    d.add_argument("--null-gamma", type=float, default=0.25, dest="null_gamma",
                   help="configuration-model surprise strength (0 = legacy engine; 0.25 = calibrated default)")
    d.add_argument("--timing-null", action="store_true", dest="timing_null",
                   help="opt-in co-retweet timing null (measured net-negative on aggregate FP; off by default)")
    d.set_defaults(func=cmd_detect)

    mt = sub.add_parser("meta", help="origin-level meta-cluster detection (Sprint 4)")
    mt.add_argument("--snapshot", required=True)
    mt.add_argument("--truth", default=None)
    mt.add_argument("--out", default="reports")
    mt.add_argument("--window", type=int, default=3600)
    mt.set_defaults(func=cmd_meta)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
