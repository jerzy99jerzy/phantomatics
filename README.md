# Phantomatics

Coordinated inauthentic behaviour (CIB) detection for social-media data. Finds
**which accounts act as one organism**, keeps that strictly separate from **who
is behind them**, and tests itself against an adversary that adapts.

> Name after Stanisław Lem's *Summa Technologiae* - *fantomatyka*: engineered
> realities indistinguishable from the real thing.

[![CI](https://github.com/jerzy99jerzy/phantomatics/actions/workflows/ci.yml/badge.svg)](https://github.com/jerzy99jerzy/phantomatics/actions/workflows/ci.yml)

---

## What it does, and what it deliberately does not

Phantomatics answers one question well: *given a snapshot of posts, which accounts
are coordinating?* It does this by fusing six independent signals (shared
sources, shared infrastructure, reused media, near-duplicate text, shared
hashtags, tight co-retweet timing) into a weighted graph and detecting dense
communities.

It **does not** tell you who runs those accounts. That step - attribution to a
named actor - is the epistemically weakest and most consequential part of this
problem: a false "advanced organized operator" label attached to a real person is real harm and,
in the EU, real liability. So attribution is **never automated** here. The system
produces *coordination suspicion* with an explicit confidence and evidence trail,
and hands the final leap to a human.

This separation is not a disclaimer bolted on top; it is enforced by the
architecture and by tests (`test_report_never_claims_attribution`).

## Responsible use

This is **defensive** CTI tooling, in the lineage of open academic work on
coordination detection (Pacheco & Menczer / OSoMe, Luceri & Ferrara) and public
investigative work (DFRLab, EU DisinfoLab, Graphika). It is meant for research,
threat intelligence, and platform-integrity work.

- It detects *coordination*, which is not the same as *inauthenticity* or *malice*
  - legitimate newsrooms, activist networks, and ad campaigns also coordinate.
  A detected cluster is a lead, not a verdict.
- Do not use its output to publicly accuse, deplatform, or target individuals
  without human review and corroborating evidence.
- If you point it at real data, you are responsible for the legal basis (in the
  EU, GDPR applies to personal data even when public; a narrow research/legitimate-
  interest basis is required).
- The bundled data is **fully synthetic**. Handles, domains (e.g. the fake
  typosquat `wiadomosci-p0lska.info`), and narratives are generated - none are real
  indicators of compromise.

## Install

```bash
git clone https://github.com/jerzy99jerzy/phantomatics
cd phantomatics
pip install -e ".[dev]"
```

Python 3.11+. Core deps: DuckDB, PyArrow, python-igraph, leidenalg, SciPy.

## Quickstart

```bash
# 1. generate the synthetic worlds (nothing runs against real data by default)
phantomatics fixture --out data                 # naive world
phantomatics fixture --out data --adversarial   # adaptation-hardened world
phantomatics fixture --out data --multi-origin  # source-distribution world

# 2. detect coordination
phantomatics detect --snapshot data/events.parquet \
    --truth data/ground_truth.json --out reports

# 3. origin-level meta-clustering (catches distributed-source evasion)
phantomatics meta --snapshot data/events_multi.parquet \
    --truth data/ground_truth_multi.json --out reports
```

To run against your own data, point `--snapshot` at any Parquet file matching
`EVENT_SCHEMA` (see `phantomatics/schema.py`). A vendor adapter is a schema
translation and nothing above it changes.

### Real data

An adapter for the public IRA / FiveThirtyEight dataset is included:

```bash
phantomatics ingest --input IRAhandle_tweets_1.csv --format ira --out data --limit 40000
phantomatics detect --snapshot data/events.parquet --out reports
```

`ingest` prints a **channel-availability report**: real dumps are lossy (no
perceptual hashes, retweet structure stripped, URLs shortened), so several
channels go dark and recovery must be read with that in mind. Confronting this
dataset is what added the `content_hashtag` channel - hashtags survive export when
retweet structure does not - and taught the project that a single attributed actor
is *multi-narrative*, so clean recovery means splitting it into sub-operations, not
recovering one monolith. See [`docs/SPRINT6_REAL_DATA.md`](docs/SPRINT6_REAL_DATA.md).

## How it works (one paragraph)

Every channel is expressed as a sparse **account × token** incidence matrix `B`
(token = a shared domain, source, media hash, text bucket, or co-retweet window),
IDF-weighted so rare shared tokens count more than popular ones. The coordination
graph is the sparse projection `A = B·Bᵀ` - no O(k²) pairwise materialization,
which also removes a denial-of-service vector against the detector itself. Leiden
finds communities; each is scored by `density × corroboration × mass`, where the
three factors block three distinct attacks (single-channel adaptation, detector
poisoning, size dominance). Directed retweet flow then assigns roles: **origin**
(seeder), **amplifier**, **bridge** (the laundering node where botnet content
crosses into authentic reach), **reach_out** (the authentic-looking account that
picks the bridge up and carries it outward). When an adversary distributes the
narrative across many sources to defeat the shared-source signal, the same
projection one level up (**origin × narrative**) recovers the coordination, because
the narrative is the payload and cannot be rotated.

**Pipeline (`detect`):**

```mermaid
flowchart TD
    subgraph IN["Input: vendor-agnostic Parquet (EVENT_SCHEMA)"]
        RAW["Real dataset<br/>e.g. IRA CSV"] -->|"adapter (ira.py)"| SNAP["events.parquet<br/>author / post / domains / media_phashes / ..."]
        FIX["Synthetic worlds<br/>(fixture.py)"] --> SNAP
    end

    SNAP -->|"DuckDB relation API (path as data, not SQL string)"| POSTS[("posts view")]

    subgraph CH["6 evidence channels: account x token incidence B, IDF-weighted"]
        POSTS --> C1["shared_source  w=4.0"]
        POSTS --> C2["infra_domain  w=2.5"]
        POSTS --> C3["content_phash  w=2.0"]
        POSTS --> C4["content_neardup  w=2.0"]
        POSTS --> C5["content_hashtag  w=2.0"]
        POSTS --> C6["temporal_coretweet  w=1.0"]
    end

    C1 & C2 & C3 & C4 & C5 & C6 --> PROJ["Surprise-corrected projection (nullmodel.py)<br/>A* = (B·Bᵀ) minus chance expectation gamma·s_i·s_j·k<br/>popularity is the null hypothesis, not a signal"]
    PROJ --> FUSE["Fuse channels: weighted sum on a shared<br/>account index into one sparse graph (per --profile)"]
    FUSE --> PRUNE["Prune edges below min_edge_weight"]
    PRUNE --> LEIDEN["Leiden community detection<br/>igraph + leidenalg"]
    LEIDEN --> SCORE["Score each community<br/>density x corroboration x mass"]
    SCORE --> RANK["Ranked candidate clusters"]

    RANK --> ROLES["L3 roles from directed retweet flow (roles.py)<br/>origin / amplifier / bridge / reach_out"]
    RANK -.->|"distributed-source evasion"| META["Meta layer (meta.py)<br/>origin x narrative projection one level up"]
    RANK --> REPORT["detection_report.json<br/>atomic write, provenance-labelled"]
    ROLES --> REPORT

    REPORT --> HUMAN["Analyst hypotheses into human review<br/>attribution is NEVER automated"]
```

**Diagram index.** Each block above maps to a section in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (the component / data-flow view).
The deep math for a block lives in [`docs/MECHANISMS.md`](docs/MECHANISMS.md),
linked from each section.

| block | what it is |
|---|---|
| Real dataset + `adapter (ira.py)` | [Real dataset and IRA adapter](docs/ARCHITECTURE.md#real-dataset-and-ira-adapter) - translate the public IRA CSV into `EVENT_SCHEMA`; print channel-availability |
| Synthetic worlds (`fixture.py`) | [Synthetic worlds](docs/ARCHITECTURE.md#synthetic-worlds) - generate the six fully synthetic worlds + ground truth (default input) |
| `events.parquet` | [Event snapshot](docs/ARCHITECTURE.md#event-snapshot-eventsparquet) - the normalized snapshot; the vendor-agnostic boundary the rest is blind to |
| `posts view` (DuckDB relation API) | [Load](docs/ARCHITECTURE.md#s2---load-the-posts-view-duckdb-relation-api) - path travels as data, not SQL text; single read boundary |
| `shared_source w=4.0` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - same amplified source; highest adaptation resistance |
| `infra_domain w=2.5` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - shared domain; high but domain rotation is cheap |
| `content_phash w=2.0` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - reused media by perceptual hash |
| `content_neardup w=2.0` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - near-identical text (SimHash + LSH) |
| `content_hashtag w=2.0` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - shared hashtag; survives export when RT structure does not |
| `temporal_coretweet w=1.0` | [Evidence channels](docs/ARCHITECTURE.md#s3---evidence-channels-account-x-token-incidence-b) - co-retweet window; lowest resistance, jitter breaks it |
| Surprise-corrected projection (`nullmodel.py`) | [Null model](docs/ARCHITECTURE.md#s4---surprise-corrected-projection-null-model) - subtract chance co-occurrence; popularity is the null hypothesis |
| Fuse channels (per `--profile`) | [Channel fusion](docs/ARCHITECTURE.md#s5---channel-fusion) - weighted sum on a shared account index into one sparse graph |
| Prune edges | [Edge pruning](docs/ARCHITECTURE.md#s6---edge-pruning) - drop edges below `min_edge_weight`, drop isolates |
| Leiden community detection | [Leiden](docs/ARCHITECTURE.md#s7---leiden-community-detection) - modularity partition with guaranteed connectivity |
| Score each community | [Cluster scoring](docs/ARCHITECTURE.md#s8---cluster-scoring) - `density · corroboration · mass`; each factor blocks one attack |
| Ranked candidate clusters | [Ranked clusters](docs/ARCHITECTURE.md#ranked-candidate-clusters) - the account-level output; coordination decision is made here |
| L3 roles (`roles.py`) | [Role layer](docs/ARCHITECTURE.md#role-layer-l3) - direction from retweet flow: origin / amplifier / bridge / reach_out |
| Meta layer (`meta.py`) | [Meta layer](docs/ARCHITECTURE.md#meta-layer-origin-x-narrative) - `origin x narrative` projection one level up; distributed-source evasion |
| `detection_report.json` | [Detection report](docs/ARCHITECTURE.md#detection-report) - atomic, provenance-labelled; never emits an attribution claim |
| Analyst hypotheses / human review | [Human review](docs/ARCHITECTURE.md#analyst-hypotheses-human-review) - attribution is NEVER automated; last leap handed to a human |

Component view: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Mechanisms and math: [`docs/MECHANISMS.md`](docs/MECHANISMS.md).

## Adversary-adaptation testing

The system is validated against six synthetic worlds of increasing difficulty,
each with explicit ground truth:

| world | what it tests | recovery |
|---|---|---|
| naive | clean signal, all channels present | F1 = 0.96 |
| adversarial | domain rotation + jitter + unique LLM text | F1 = 0.92 |
| multi-origin | distributed sources (shared-source defeated) | meta F1 = 1.00 |
| multi-narrative | one actor, several parallel narratives | clean sub-cluster split |
| doppelganger* | infra-centric op (typosquat domains + recycled assets) | F1 = 0.97 |
| viral-organic | a trend, NOT coordination (every cluster is a false positive) | FP score cut ~20% by the null model, no recovery regression |

\* Doppelganger world is synthetic, built from documented TTPs - not real IOCs. It
mirrors the IRA channel profile: infra + phash dominate, hashtags near-zero,
proving the channel architecture generalizes across threat models. A `--profile`
flag (`full_api` / `public_dump`) re-weights channels per source, since a public
dump strips retweet structure that a full API feed keeps.

The viral-organic world is the null-model target (Sprint 10): popularity is the
null hypothesis, not a signal. A configuration-model correction subtracts the
co-occurrence expected from account activity and token popularity, so a trending
hashtag shared by a crowd stops manufacturing a spurious cluster. It generalizes
the existing IDF rare-signal weighting (IDF corrects the token marginal, the null
adds the account marginal) and leaves real coordination recovery untouched. See
[`docs/SPRINT10_NULL_MODEL.md`](docs/SPRINT10_NULL_MODEL.md).

The adversarial world is a first-class citizen, not an afterthought: it is what
actually validated the channel weights. On the naive world alone, "infra holds
longest" looked true; under adaptation it was false - *shared* infra holds, but
domain rotation is cheap. That reversal is why `shared_source` is weighted highest.

## Project layout

```
phantomatics/        the package
  schema.py          normalized event schema (the adapter boundary)
  adapters/          real-data adapters (IRA / FiveThirtyEight)
  fixture.py         six synthetic worlds + ground truth
  channels.py        pairwise channels (test oracle only, not user-facing)
  text.py            SimHash / Hamming primitives
  bipartite.py       sparse account×token core (the efficient engine)
  detect.py          pairwise detection (correctness oracle for the bipartite engine)
  detect_bipartite.py  bipartite detection (the engine)
  nullmodel.py       configuration-model surprise correction (Sprint 10)
  scoring.py         single home for weights + the scoring formula
  roles.py           L3 role assignment from directed retweet flow
  meta.py            origin-level meta-clustering (Sprint 4)
  evaluate.py        recovery vs ground truth
  cli.py             ingest / fixture / detect / meta commands
tests/               end-to-end smoke tests (run through the CLI)
tools/               sweep_roles.py, sprint10_sweep.py (parameter calibration)
docs/                design notes and analysis
  ARCHITECTURE.md    per-block data-flow reference (the pipeline diagram legend)
  MECHANISMS.md      why the math is that math
```

## Status and limitations

Alpha. All validation is on synthetic fixtures. The honest expectation for a real
feed: **lower recall** (public ground-truth is a survivorship-biased sample of
operators who already got caught) and **lower precision** (richer organic noise).
Wiring real datasets (Twitter/X IO archives, Doppelganger domain lists) for
offline validation is the next step and will likely break something - that is the
point of doing it.

Design notes, code review, and the engine-equivalence analysis are in
[`docs/`](docs/).

## License

See [LICENSE](LICENSE).
