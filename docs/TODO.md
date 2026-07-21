# Phantomatics - roadmap & TODO
Version: 1.2 / 2026-07-21. Single source of truth for direction.
Sprint detail lives in docs/SPRINT*.md; ledger in docs/STATUS.md.

## Done (sprints 1-10 + review, v0.10.0 on main, CI green)
- S1-S2: normalized event schema (Parquet contract), synthetic fixture, detection core
- S3-S4: shared_source channel, empirical weight sweep (4.0 inflection)
- S5: engine consolidation - bipartite only, pairwise kept as oracle
- S6: real-data confrontation (IRA/FiveThirtyEight) - 4 of 5 channels dead on
  public dumps; shared_source structurally unavailable (89% of RTs unmarked)
- S7-S8: hashtag channel; 6-channel F1 0.96 naive / 0.92 adversarial (seed 42)
- S9: char-n-gram SimHash - negative result, opt-in mode='char', word default
- S10: statistical null model - configuration-model surprise (account marginal,
  generalizes IDF) on every channel; co-retweet timing null measured net-negative,
  kept opt-in. Default gamma 0.25 (calibrated ceiling): no recovery regression,
  viral false-positive score cut ~20%, hashtag-trend channel zeroed, IRA recovery
  preserved. New viral-organic fixture world (empty positive set).
- Review (merged 2026-07-20): DuckDB relation API replaces SQL f-string in cli,
  handle-leak fixes, O(n) internal edge counting, ruff 0 + CI lint step, docs EN,
  single-author history, repo metadata configured
- Security: git-history secrets scan clean; fixture confirmed fully synthetic

## Sprint 11 (next): cross-event cluster persistence
Strongest known discriminator, and where the Sprint 10 timing limit lands: two
compressed bursts (one authentic flash, one coordinated) are indistinguishable in a
single snapshot; persistence across snapshots is what separates them. Scope:
1. Snapshot-versioning layer (append-only, content-addressed by event window)
2. Community matching across snapshots (stable-cluster tracking, births/merges/splits)
3. Persistence as a scored feature: a cluster recurring across unrelated events is
   coordination; a one-event cluster is a candidate at best
Non-goal: real-time streaming (L4 early warning is a later design layer).

## Backlog (priority order)
1. Security follow-ups still open: Parquet/JSON deserialization from untrusted
   sources, path traversal in output paths, dependency CVE scan (pip-audit in CI)
2. Docs site (unlocks GitHub About "Website" field)
3. Account-level corroborating features (age, follower ratios) - explicitly
   secondary, to avoid building a "new account detector"
4. Profile weight calibration and real Doppelganger data - both blocked on data
   access, not on work

## Maintenance rules
- Bump this file at every sprint close; STATUS.md stays the detailed ledger
- Every number cited in docs traces to a measured run (seed + config noted)
