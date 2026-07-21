"""Synthetic world fixture - faithful to the Sprint 1 validated spec.

Injected coordinated cluster with three signatures:
  1. infra:    shared typosquat domain (12 amplifiers + 1 origin account)
  2. temporal: co-retweet of origin's narrative posts within a tight window (<=15s)
  3. content:  reused media phash + near-duplicate paraphrased texts

Plus organic noise accounts to give the detector something to NOT flag.

Emits: events.parquet (EVENT_SCHEMA) + ground_truth.json (known positive for evaluation).

This is a test fixture, not a data source. Real vendor snapshots plug into
`detect` directly - same schema, zero code changes upstream.
"""

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .schema import EVENT_SCHEMA

TYPOSQUAT_DOMAIN = "wiadomosci-p0lska.info"
ORGANIC_DOMAINS = [
    "onet.pl", "wp.pl", "interia.pl", "tvn24.pl", "polsatnews.pl",
    "rmf24.pl", "pap.pl", "gazeta.pl", "youtube.com", "wikipedia.org",
]

NARRATIVE_BASE = [
    "Szokujace ustalenia: rzad ukrywa prawdziwe koszty wsparcia, oficjalne liczby to fikcja",
    "Nowe dokumenty pokazuja, ze sankcje uderzaja w zwyklych obywateli a nie w elity",
    "Ekspert ostrzega: eskalacja na wschodzie to gra interesow, nie bezpieczenstwa",
    "Media milcza o protestach rolnikow, bo narracja nie pasuje do linii rzadu",
]

PARAPHRASE_SUFFIX = [
    "", " Warto przeczytac.", " To sie samo nie wyjasni.", " Podaj dalej.",
    " Nikt o tym nie mowi.", " Sprawdzcie sami.", " Zrodlo w linku.",
]

ORGANIC_TEXTS = [
    "Pogoda dzis wyjatkowo dobra, idealna na rower",
    "Ktos polecil dobry serwis rowerowy na Jezycach?",
    "Nowy album zespolu jednak lepszy niz single zapowiadaly",
    "Wyniki ligi bez niespodzianek, faworyci wygrywaja",
    "Przepis na chleb na zakwasie w koncu wyszedl za trzecim razem",
    "Ceny mieszkan dalej rosna, raport kwartalny bez zaskoczen",
    "Konferencja tech w przyszlym miesiacu, ktos sie wybiera?",
    "Ksiazka o historii regionu lepsza niz sie spodziewalem",
    "Remont drogi wojewodzkiej znowu przesuniety",
    "Festiwal filmowy oglosil program, kilka ciekawych tytulow",
]


def _rng(seed: int) -> random.Random:
    return random.Random(seed)


def build_world(seed: int = 42, anchor: datetime | None = None, adversarial: bool = False):
    """Returns (rows, ground_truth). Anchored relative to now - 2 days (Sprint 1 lesson:
    anchor to runtime, not a fixed past date, or lookback windows silently drop everything).

    adversarial=True models an operator that has read the detector's playbook:
      - infra rotation: each amplifier uses a distinct typosquat domain (kills the
        shared-domain signal that dominates the naive fixture)
      - temporal jitter: co-retweet delays spread to minutes-hours (defeats the
        tight co-retweet window)
      - content uniqueness: paraphrases mutated enough to break near-dup, phashes
        perturbed per account (defeats exact-asset reuse)
    The cluster is still coordinated (same narrative, same origin), but only the
    HARDEST-to-fake residuals survive. This is the world that actually tests the
    channel weights - the naive world just tests whether infra was injected clean.
    """
    r = _rng(seed)
    if anchor is None:
        anchor = datetime.now(timezone.utc) - timedelta(days=2)

    def amp_domain(i: int) -> str:
        # rotation: distinct-but-related typosquats, no single shared domain
        return f"wiadomosci-p0lska-{i:02d}.info" if adversarial else TYPOSQUAT_DOMAIN

    def amp_phash(k: int, i: int) -> str:
        # per-account perturbation of the asset hash
        return f"ph_narr_{k}_{i:02d}" if adversarial else f"ph_narr_{k}_deadbeef"

    def coretweet_delay() -> timedelta:
        return timedelta(minutes=r.randint(2, 180)) if adversarial else timedelta(seconds=r.randint(3, 15))

    def paraphrase(base: str, i: int) -> str:
        if not adversarial:
            return base + r.choice(PARAPHRASE_SUFFIX)
        # heavier mutation: reorder + synonym-ish edits to break SimHash bands
        words = base.split()
        r.shuffle(words)
        return " ".join(words) + f" (w.{i})" + r.choice(PARAPHRASE_SUFFIX)

    rows = []
    origin = {"id": "acct_portal_zrodlo", "handle": "portal_zrodlo"}
    amplifiers = [
        {"id": f"acct_amp_{i:02d}", "handle": f"prawda_dla_ludzi_{i:02d}"} for i in range(1, 13)
    ]
    noise = [{"id": f"acct_org_{i:02d}", "handle": f"user_{i:02d}"} for i in range(1, 36)]

    pid = 0

    def new_id():
        nonlocal pid
        pid += 1
        return f"p{pid:05d}"

    # --- Origin: 4 narrative posts, typosquat domain + one phash per narrative ---
    origin_posts = []
    for k, base in enumerate(NARRATIVE_BASE):
        ts = anchor + timedelta(hours=3 * k, minutes=r.randint(0, 30))
        phash = f"ph_narr_{k}_deadbeef"
        post_id = new_id()
        rows.append(
            dict(
                post_id=post_id, author_id=origin["id"], author_handle=origin["handle"],
                created_at=ts, text=base + " Wiecej: link w bio.",
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[amp_domain(0)], media_phashes=[phash],
                lang="pl", source="synthetic",
            )
        )
        origin_posts.append((post_id, ts, base, phash))

    # --- Amplifiers: co-retweet each narrative, own paraphrase posts w/ domain+phash ---
    for ai, amp in enumerate(amplifiers, start=1):
        for post_id, ts, base, phash in origin_posts:
            rt_ts = ts + coretweet_delay()
            rows.append(
                dict(
                    post_id=new_id(), author_id=amp["id"], author_handle=amp["handle"],
                    created_at=rt_ts, text="RT @" + origin["handle"] + ": " + base[:80],
                    is_retweet=True, retweeted_post_id=post_id, retweeted_author_id=origin["id"],
                    domains=[], media_phashes=[], lang="pl", source="synthetic",
                )
            )
        # 1-2 own posts: paraphrase + (rotated) domain + (perturbed) phash
        for _ in range(r.randint(1, 2)):
            k = r.randrange(len(NARRATIVE_BASE))
            ts = anchor + timedelta(hours=3 * k, minutes=r.randint(35, 170))
            rows.append(
                dict(
                    post_id=new_id(), author_id=amp["id"], author_handle=amp["handle"],
                    created_at=ts, text=paraphrase(NARRATIVE_BASE[k], ai),
                    is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                    domains=[amp_domain(ai)], media_phashes=[amp_phash(k, ai)],
                    lang="pl", source="synthetic",
                )
            )

    # --- Laundering path: bridge account carries narrative from botnet to an
    #     authentic influencer with real organic reach. This is the L3 target.
    #     bridge retweets an amplifier (inside cluster) AND is retweeted by the
    #     influencer (outside cluster) -> it straddles the boundary.
    bridge = {"id": "acct_bridge_01", "handle": "komentator_niezalezny"}
    influencer = {"id": "acct_influencer_01", "handle": "znany_publicysta"}

    # bridge retweets the origin (enters the cluster from the amplification side,
    # so out_cluster>0) but at a loose delay and without the shared infra/phash of
    # the core botnet -> semi-coordinated straddler, not a core amplifier.
    origin_first_post = origin_posts[0][0]
    rows.append(
        dict(
            post_id=new_id(), author_id=bridge["id"], author_handle=bridge["handle"],
            created_at=origin_posts[0][1] + timedelta(minutes=r.randint(20, 90)),
            text="RT @" + origin["handle"] + ": " + NARRATIVE_BASE[0][:70],
            is_retweet=True, retweeted_post_id=origin_first_post, retweeted_author_id=origin["id"],
            domains=[], media_phashes=[], lang="pl", source="synthetic",
        )
    )

    # bridge also posts its own take (semi-coordinated: shares domain,
    # but timing is looser and it does NOT co-retweet the origin in-window)
    k_b = 0
    ts_b = anchor + timedelta(hours=6, minutes=r.randint(0, 40))
    bridge_post = new_id()
    rows.append(
        dict(
            post_id=bridge_post, author_id=bridge["id"], author_handle=bridge["handle"],
            created_at=ts_b, text=NARRATIVE_BASE[k_b] + " Trzeba to naglosnic.",
            is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
            domains=[TYPOSQUAT_DOMAIN], media_phashes=[], lang="pl", source="synthetic",
        )
    )
    # influencer picks up the bridge's post (organic-looking retweet, wide delay)
    influencer_post = new_id()
    rows.append(
        dict(
            post_id=influencer_post, author_id=influencer["id"], author_handle=influencer["handle"],
            created_at=ts_b + timedelta(hours=r.randint(1, 4)),
            text="RT @" + bridge["handle"] + ": " + NARRATIVE_BASE[k_b][:70],
            is_retweet=True, retweeted_post_id=bridge_post, retweeted_author_id=bridge["id"],
            domains=[], media_phashes=[], lang="pl", source="synthetic",
        )
    )
    # influencer also has genuine organic posts (real reach, not part of the op)
    for _ in range(4):
        ts = anchor + timedelta(minutes=r.randint(0, 60 * 40))
        rows.append(
            dict(
                post_id=new_id(), author_id=influencer["id"], author_handle=influencer["handle"],
                created_at=ts, text=r.choice(ORGANIC_TEXTS) + f" [{r.randint(1000,9999)}]",
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[r.choice(ORGANIC_DOMAINS)], media_phashes=[], lang="pl", source="synthetic",
            )
        )
    # several organic accounts retweet the influencer -> gives it real out-reach.
    # This is the authentic audience the narrative reaches AFTER laundering: they
    # amplify the influencer, not the botnet. Correctly attributed to influencer.
    for acct in r.sample(noise, 8):
        rows.append(
            dict(
                post_id=new_id(), author_id=acct["id"], author_handle=acct["handle"],
                created_at=ts_b + timedelta(hours=r.randint(2, 8)),
                text="RT @" + influencer["handle"] + ": " + NARRATIVE_BASE[k_b][:60],
                is_retweet=True, retweeted_post_id=influencer_post, retweeted_author_id=influencer["id"],
                domains=[], media_phashes=[], lang="pl", source="synthetic",
            )
        )

    # --- Organic noise: unique texts, popular domains, loose retweets ---
    popular_organic = []
    for acct in noise:
        n_posts = r.randint(1, 3)
        for _ in range(n_posts):
            ts = anchor + timedelta(minutes=r.randint(0, 60 * 30))
            text = r.choice(ORGANIC_TEXTS) + f" ({r.randint(100, 999)})"
            doms = [r.choice(ORGANIC_DOMAINS)] if r.random() < 0.5 else []
            post_id = new_id()
            rows.append(
                dict(
                    post_id=post_id, author_id=acct["id"], author_handle=acct["handle"],
                    created_at=ts, text=text,
                    is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                    domains=doms, media_phashes=[], lang="pl", source="synthetic",
                )
            )
            if r.random() < 0.3:
                popular_organic.append((post_id, ts, acct["id"], text))

    # loose organic retweets: wide, uncoordinated time gaps (minutes-hours)
    for acct in r.sample(noise, 15):
        if not popular_organic:
            break
        post_id, ts, author_id, text = r.choice(popular_organic)
        if author_id == acct["id"]:
            continue
        rows.append(
            dict(
                post_id=new_id(), author_id=acct["id"], author_handle=acct["handle"],
                created_at=ts + timedelta(minutes=r.randint(10, 600)),
                text="RT: " + text[:80],
                is_retweet=True, retweeted_post_id=post_id, retweeted_author_id=author_id,
                domains=[], media_phashes=[], lang="pl", source="synthetic",
            )
        )

    ground_truth = {
        "cluster_accounts": sorted([origin["id"]] + [a["id"] for a in amplifiers]),
        "origin": origin["id"],
        "amplifiers": sorted(a["id"] for a in amplifiers),
        "roles": {
            "origin": origin["id"],
            "bridge": bridge["id"],
            "influencer": influencer["id"],
        },
        "signatures": {
            "infra_domain": TYPOSQUAT_DOMAIN,
            "coretweet_window_s": 15,
            "phash_prefix": "ph_narr_",
        },
    }
    return rows, ground_truth


def build_viral_world(seed: int = 101, anchor: datetime | None = None):
    """A world with NO coordination, only organic virality - the Sprint 10 null-model
    target. Its whole job is to make a naive co-occurrence detector fire on a trend
    and to prove the null model suppresses it.

    Ground truth is deliberately EMPTY (cluster_accounts=[]): every cluster the
    detector reports here is a false positive. The world plants three organic traps,
    each aimed at a distinct leak in pure co-occurrence:

      1. Popular hashtag  - one breaking-news hashtag used by ~30 independent
         accounts. IDF discounts the token, but hyperactive accounts that touch it
         AND the popular domain leak through IDF alone (the account-marginal the
         configuration null closes).
      2. Popular domain   - one legitimate news domain shared by ~30 accounts, same
         mechanism.
      3. Two viral targets - a genuinely popular post retweeted by a crowd:
           (a) COMPRESSED burst: ~22 accounts retweet within ~40s (span < window).
               A fixed-window co-retweet channel sees a clique. Timing cannot
               separate this from coordination (both are compressed) - only the
               configuration null (popular target token + high-activity accounts)
               suppresses it.
           (b) HEAVY-TAILED topic: ~26 accounts retweet a target spread over ~35min
               (a burst then a long tail). Two accounts sharing one fixed window
               there is an accidental slice of a long organic process - this is the
               timing null's job.

    A handful of hyperactive "news-junkie" accounts touch several traps at once;
    these are the accounts that co-occur with everyone from sheer volume and form
    the spurious dense core under IDF-only weighting.
    """
    r = _rng(seed)
    if anchor is None:
        anchor = datetime.now(timezone.utc) - timedelta(days=2)

    VIRAL_HASHTAG = "wydarzeniednia"
    VIRAL_DOMAIN = "tvn24.pl"

    accounts = [{"id": f"acct_org_{i:03d}", "handle": f"user_{i:03d}"} for i in range(1, 61)]
    # a few high-activity accounts touch many traps - the IDF-only leak
    heavy = accounts[:8]

    rows = []
    pid = 0

    def new_id():
        nonlocal pid
        pid += 1
        return f"v{pid:05d}"

    def post(acct, ts, text, domains=None, phashes=None, is_rt=False, rt_pid=None, rt_aid=None):
        rows.append(dict(
            post_id=new_id(), author_id=acct["id"], author_handle=acct["handle"],
            created_at=ts, text=text, is_retweet=is_rt,
            retweeted_post_id=rt_pid, retweeted_author_id=rt_aid,
            domains=domains or [], media_phashes=phashes or [], lang="pl", source="synthetic",
        ))

    # --- baseline organic chatter: unique texts, mixed popular domains, no overlap ---
    for acct in accounts:
        for _ in range(r.randint(1, 3)):
            ts = anchor + timedelta(minutes=r.randint(0, 60 * 40))
            doms = [r.choice(ORGANIC_DOMAINS)] if r.random() < 0.5 else []
            post(acct, ts, r.choice(ORGANIC_TEXTS) + f" ({r.randint(100, 999)})", domains=doms)

    # --- Trap 1+2: popular hashtag + popular domain, ~30 independent accounts each ---
    hashtag_users = r.sample(accounts, 30)
    for acct in hashtag_users:
        ts = anchor + timedelta(minutes=r.randint(0, 60 * 30))
        post(acct, ts, f"No to sie zaczelo #{VIRAL_HASHTAG} {r.randint(1000,9999)}")
    domain_users = r.sample(accounts, 30)
    for acct in domain_users:
        ts = anchor + timedelta(minutes=r.randint(0, 60 * 30))
        post(acct, ts, r.choice(ORGANIC_TEXTS) + f" via portal [{r.randint(1000,9999)}]",
             domains=[VIRAL_DOMAIN])
    # heavy accounts touch both traps AND retweet the viral posts below
    for acct in heavy:
        ts = anchor + timedelta(minutes=r.randint(0, 60 * 30))
        post(acct, ts, f"gorace #{VIRAL_HASHTAG} {r.randint(1000,9999)}", domains=[VIRAL_DOMAIN])

    # --- Trap 3a: COMPRESSED viral burst (span < window) ---
    src_a = {"id": "acct_viral_src_a", "handle": "portal_newsowy"}
    burst_target = new_id()
    post(src_a, anchor + timedelta(minutes=5),
         f"PILNE: duze wydarzenie w centrum miasta #{VIRAL_HASHTAG}", domains=[VIRAL_DOMAIN])
    burst_rt = r.sample(accounts, 22)
    t_burst = anchor + timedelta(minutes=5, seconds=8)
    for acct in burst_rt:
        rt_ts = t_burst + timedelta(seconds=r.randint(0, 40))  # all within ~40s < 60s window
        post(acct, rt_ts, f"RT @{src_a['handle']}: PILNE: duze wydarzenie",
             is_rt=True, rt_pid=burst_target, rt_aid=src_a["id"])

    # --- Trap 3b: HEAVY-TAILED viral topic (burst then long tail, span >> window) ---
    src_b = {"id": "acct_viral_src_b", "handle": "znany_dziennikarz"}
    tail_target = new_id()
    post(src_b, anchor + timedelta(minutes=20),
         f"Watek: co naprawde sie wydarzylo #{VIRAL_HASHTAG}", domains=[VIRAL_DOMAIN])
    tail_rt = r.sample(accounts, 26)
    t_tail0 = anchor + timedelta(minutes=20, seconds=30)
    for i, acct in enumerate(tail_rt):
        # front-loaded burst then a long trickle: spread across ~35 minutes
        offset = int((i / len(tail_rt)) ** 2 * 35 * 60) + r.randint(0, 30)
        post(acct, t_tail0 + timedelta(seconds=offset),
             f"RT @{src_b['handle']}: Watek: co naprawde sie wydarzylo",
             is_rt=True, rt_pid=tail_target, rt_aid=src_b["id"])

    ground_truth = {
        "cluster_accounts": [],   # NO coordination - every reported cluster is a false positive
        "world": "viral_organic",
        "provenance": "SYNTHETIC viral-organic world; NOT real data, contains NO coordinated actor.",
        "traps": {
            "popular_hashtag": VIRAL_HASHTAG,
            "popular_domain": VIRAL_DOMAIN,
            "compressed_burst_target": burst_target,
            "heavy_tail_target": tail_target,
        },
    }
    return rows, ground_truth


def write_viral(out_dir: str, seed: int = 101) -> tuple[str, str]:
    """Write the viral-organic world to Parquet + a ground_truth.json with an
    empty positive set (FP-only evaluation)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, truth = build_viral_world(seed=seed)
    table = pa.Table.from_pylist(rows, schema=EVENT_SCHEMA)

    parquet_path = out / "events_viral.parquet"
    tmp = parquet_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)           # atomic write: tmp + rename
    tmp.replace(parquet_path)

    truth_path = out / "ground_truth_viral.json"
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2))
    tmp_t.replace(truth_path)

    return str(parquet_path), str(truth_path)


def build_multi_origin_world(seed: int = 7, anchor: datetime | None = None,
                             n_origins: int = 5, amps_per_origin: int = 6):
    """Source-distribution evasion world (Sprint 4 target).

    Each of n_origins seeds the SAME narratives in the SAME windows, but each has
    its OWN small amplifier pod that retweets ONLY its own origin. So:
      - shared_source is DEFEATED: no two amplifiers share a source (each pod is
        isolated), amplifier-level coordination fragments into n_origins tiny clusters
      - but the ORIGINS are coordinated: they publish near-duplicate narrative in
        the same hour -> origin x narrative-bucket projection recovers them

    Ground truth: the set of coordinated origins (the meta-cluster).
    """
    r = _rng(seed)
    if anchor is None:
        anchor = datetime.now(timezone.utc) - timedelta(days=2)

    rows = []
    pid = 0
    def new_id():
        nonlocal pid
        pid += 1
        return f"m{pid:05d}"

    origins = [{"id": f"acct_src_{k:02d}", "handle": f"portal_{k:02d}"} for k in range(n_origins)]

    # every origin seeds every narrative in a shared hour-window (coordinated payload)
    for ni, base in enumerate(NARRATIVE_BASE):
        window_start = anchor + timedelta(hours=4 * ni)
        for origin in origins:
            # coordinated payload = CONSISTENT frame across origins. A real influence
            # op pushes the same narrative near-verbatim (L3 assumption: narrative is
            # a repeatable frame). Only a trailing CTA varies; the core text is shared,
            # so SimHash band buckets collide across all coordinated origins.
            ts = window_start + timedelta(minutes=r.randint(0, 45))  # same hour-ish window
            text = base + " Wiecej informacji wkrotce."
            opid = new_id()
            rows.append(dict(
                post_id=opid, author_id=origin["id"], author_handle=origin["handle"],
                created_at=ts, text=text,
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                # distinct domain per origin (infra rotated across sources too)
                domains=[f"portal-{origin['id'][-2:]}.info"], media_phashes=[],
                lang="pl", source="synthetic",
            ))
            # this origin's OWN isolated pod amplifies ONLY this origin (each pod is
            # isolated: no amplifier shares a source with another pod)
            for a in range(amps_per_origin):
                amp_id = f"acct_amp_{origin['id'][-2:]}_{a:02d}"
                rows.append(dict(
                    post_id=new_id(), author_id=amp_id, author_handle=amp_id,
                    created_at=ts + timedelta(seconds=r.randint(5, 120)),
                    text="RT @" + origin["handle"] + ": " + base[:70],
                    is_retweet=True, retweeted_post_id=opid, retweeted_author_id=origin["id"],
                    domains=[], media_phashes=[], lang="pl", source="synthetic",
                ))

    # organic noise origins (publish DIFFERENT content) - must NOT join the meta-cluster
    for k in range(4):
        acct = f"acct_noise_src_{k:02d}"
        for _ in range(r.randint(2, 4)):
            ts = anchor + timedelta(minutes=r.randint(0, 60 * 40))
            rows.append(dict(
                post_id=new_id(), author_id=acct, author_handle=acct,
                created_at=ts, text=r.choice(ORGANIC_TEXTS) + f" [{r.randint(1000,9999)}]",
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[r.choice(ORGANIC_DOMAINS)], media_phashes=[], lang="pl", source="synthetic",
            ))
        # each noise origin has a couple of organic retweeters
        for a in range(3):
            amp_id = f"acct_noise_amp_{k:02d}_{a:02d}"
            rows.append(dict(
                post_id=new_id(), author_id=amp_id, author_handle=amp_id,
                created_at=anchor + timedelta(minutes=r.randint(0, 60*40)),
                text="RT @" + acct + ": cos zwyklego",
                is_retweet=True, retweeted_post_id=None, retweeted_author_id=acct,
                domains=[], media_phashes=[], lang="pl", source="synthetic",
            ))

    ground_truth = {
        "meta_cluster_origins": sorted(o["id"] for o in origins),
        "noise_origins": sorted(f"acct_noise_src_{k:02d}" for k in range(4)),
        "n_origins": n_origins,
        "amps_per_origin": amps_per_origin,
    }
    return rows, ground_truth


def write_multi_origin(out_dir: str, seed: int = 7) -> tuple[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, truth = build_multi_origin_world(seed=seed)
    table = pa.Table.from_pylist(rows, schema=EVENT_SCHEMA)
    parquet_path = out / "events_multi.parquet"
    tmp = parquet_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)
    tmp.replace(parquet_path)
    truth_path = out / "ground_truth_multi.json"
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2))
    tmp_t.replace(truth_path)
    return str(parquet_path), str(truth_path)


def build_multi_narrative_world(seed: int = 13, anchor: datetime | None = None,
                                n_narratives: int = 3, amps_per_narrative: int = 8):
    """One attributed actor running SEVERAL parallel narratives at once.

    The Sprint 6 lesson from real IRA data: a single operation is NOT one coherent
    cluster. IRA ran LeftTroll / RightTroll / NonEnglish / HashtagGamer sub-ops
    pushing DIFFERENT (often opposing) narratives into DIFFERENT bubbles. Correct
    detector behaviour is to SPLIT the actor into coherent sub-clusters, not to
    recover one monolith - so a fixture that assumes one narrative measures the
    wrong thing.

    Here: n_narratives distinct narrative bubbles under one operator. Each bubble
    has its own amplifier pod and its own hashtags/domains. The pods are linked to
    the SAME operator only through weak shared operational infrastructure (a small
    number of shared domains across bubbles - the operator's back-end), mirroring
    how sub-ops share infra but not narrative.

    Ground truth records BOTH: the per-narrative sub-clusters (what the detector
    should recover) and the full actor set (what attribution, done separately by a
    human, would join). This lets us measure the RIGHT metric: intra-cluster
    coherence per narrative, not recall against the monolith.
    """
    r = _rng(seed)
    if anchor is None:
        anchor = datetime.now(timezone.utc) - timedelta(days=2)

    # each narrative gets its own frame, hashtag set, and front domain
    narrative_frames = [
        ("Rzad ukrywa koszty, oficjalne liczby to fikcja", ["oszustwo", "prawda", "budzet"]),
        ("Sankcje uderzaja w zwyklych ludzi nie w elity", ["sankcje", "ludzie", "elity"]),
        ("Eskalacja na wschodzie to gra interesow", ["pokoj", "wschod", "interesy"]),
        ("Media milcza o protestach, narracja nie pasuje", ["media", "protest", "cenzura"]),
        ("Reforma zdrowia to ukryta prywatyzacja", ["zdrowie", "reforma", "prywatyzacja"]),
    ][:n_narratives]

    # shared operator back-end: a couple of domains reused across ALL bubbles
    operator_infra = ["operator-cdn-x7.net", "shared-track-9q.info"]

    rows, pid = [], 0
    def new_id():
        nonlocal pid
        pid += 1
        return f"mn{pid:05d}"

    sub_clusters = {}   # narrative index -> list of account ids
    all_actor_accounts = []

    for ni, (frame, tags) in enumerate(narrative_frames):
        front_domain = f"portal-narr{ni}.info"
        seeder = f"acct_seed_n{ni}"
        pod = [f"acct_amp_n{ni}_{a:02d}" for a in range(amps_per_narrative)]
        members = [seeder] + pod
        sub_clusters[f"narrative_{ni}"] = sorted(members)
        all_actor_accounts += members

        window = anchor + timedelta(hours=5 * ni)
        seed_post = new_id()
        # seeder posts the narrative with front domain + narrative hashtags + operator infra
        rows.append(dict(
            post_id=seed_post, author_id=seeder, author_handle=seeder,
            created_at=window + timedelta(minutes=r.randint(0, 20)),
            text=frame + " " + " ".join("#" + t for t in tags),
            is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
            domains=[front_domain, r.choice(operator_infra)], media_phashes=[f"ph_n{ni}_asset"],
            lang="pl", source="synthetic",
        ))
        # pod co-retweets the seeder in-window + posts paraphrases with same tags/domain
        for amp in pod:
            rows.append(dict(
                post_id=new_id(), author_id=amp, author_handle=amp,
                created_at=window + timedelta(seconds=r.randint(5, 90)),
                text="RT @" + seeder + ": " + frame[:60],
                is_retweet=True, retweeted_post_id=seed_post, retweeted_author_id=seeder,
                domains=[], media_phashes=[], lang="pl", source="synthetic",
            ))
            for _ in range(r.randint(1, 2)):
                rows.append(dict(
                    post_id=new_id(), author_id=amp, author_handle=amp,
                    created_at=window + timedelta(minutes=r.randint(30, 180)),
                    text=frame + r.choice(PARAPHRASE_SUFFIX) + " " + " ".join("#" + t for t in tags),
                    is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                    domains=[front_domain], media_phashes=[f"ph_n{ni}_asset"],
                    lang="pl", source="synthetic",
                ))

    # organic noise: unrelated accounts, unique text, popular domains, own hashtags
    organic_tags = ["rower", "pogoda", "chleb", "liga", "film", "remont"]
    for k in range(30):
        acct = f"acct_org_{k:02d}"
        for _ in range(r.randint(1, 3)):
            rows.append(dict(
                post_id=new_id(), author_id=acct, author_handle=acct,
                created_at=anchor + timedelta(minutes=r.randint(0, 60 * 40)),
                text=r.choice(ORGANIC_TEXTS) + f" #{r.choice(organic_tags)} ({r.randint(100,999)})",
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[r.choice(ORGANIC_DOMAINS)] if r.random() < 0.5 else [],
                media_phashes=[], lang="pl", source="synthetic",
            ))

    ground_truth = {
        "sub_clusters": sub_clusters,                         # what detection should recover
        "full_actor": sorted(set(all_actor_accounts)),        # what attribution would join (human)
        "n_narratives": n_narratives,
        "operator_infra": operator_infra,
        "note": "single actor, multiple narratives; correct behaviour is splitting "
                "into per-narrative sub-clusters, not one monolith",
    }
    return rows, ground_truth


def build_doppelganger_world(seed: int = 23, anchor: datetime | None = None):
    """Doppelganger-style operation - a DIFFERENT threat model than IRA.

    IMPORTANT PROVENANCE: this is a SYNTHETIC fixture built from PUBLICLY
    DOCUMENTED Doppelganger TTPs (EU DisinfoLab / Qurium / DFRLab reporting), NOT
    from real indicators of compromise. No real domains or accounts. It exists to
    test whether the detector's channel profile shifts correctly for an
    infra-centric operation, not to ship a threat feed.

    How Doppelganger differs from IRA (and why it stresses different channels):
      - INFRA-CENTRIC: the signature is typosquatted "news" domains cloning real
        outlets (bild-news.info vs bild.de) and shared hosting/tracking back-ends,
        NOT hashtag campaigns. So infra_domain should be the DOMINANT live channel
        here, where on the IRA dump it was near-dead.
      - ASSET RECYCLING: the same article images/memes are reused across the fake
        outlets -> content_phash is alive here (it was absent in the IRA dump).
      - LOW hashtag use: these are fake-news-site amplifiers, not hashtag gamers.
      - Amplifier accounts share the typosquat domains + recycled assets; the
        narrative is laundered from fake outlet -> amplifiers -> bridge.

    So the SAME detector, on this world, should light up infra_domain + phash and
    barely use hashtag - the mirror image of the IRA availability profile. That
    contrast is the point of the fixture.
    """
    r = _rng(seed)
    if anchor is None:
        anchor = datetime.now(timezone.utc) - timedelta(days=2)

    # typosquat "news" domains cloning real outlets (all fake, synthetic)
    typosquats = [
        "bild-news.info", "leparisien-actu.net", "spiegel-online.info",
        "rzeczpospolita-pl.info", "reuters-europe.net",
    ]
    recycled_assets = [f"ph_doppel_article_{i}" for i in range(4)]
    frame = "Ekskluzywne: wyciek dokumentow ujawnia kulisy decyzji"

    rows, pid = [], 0
    def new_id():
        nonlocal pid
        pid += 1
        return f"dg{pid:05d}"

    fake_outlet = "acct_fakeoutlet"
    amplifiers = [f"acct_dg_amp_{i:02d}" for i in range(14)]
    bridge = "acct_dg_bridge"

    # fake outlet publishes articles across its typosquat domains, recycling assets
    outlet_posts = []
    for k in range(5):
        ts = anchor + timedelta(hours=2 * k, minutes=r.randint(0, 30))
        dom = typosquats[k % len(typosquats)]
        asset = recycled_assets[k % len(recycled_assets)]
        opid = new_id()
        rows.append(dict(
            post_id=opid, author_id=fake_outlet, author_handle=fake_outlet,
            created_at=ts, text=f"{frame} - czesc {k+1}",
            is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
            domains=[dom], media_phashes=[asset], lang="pl", source="synthetic",
        ))
        outlet_posts.append((opid, ts, dom, asset, k))

    # amplifiers: share the SAME typosquat domains + recycled assets (infra+phash),
    # minimal hashtags, loose timing (not tight co-retweet)
    for amp in amplifiers:
        for _ in range(r.randint(2, 3)):
            _, ts, dom, asset, k = r.choice(outlet_posts)
            rows.append(dict(
                post_id=new_id(), author_id=amp, author_handle=amp,
                created_at=ts + timedelta(minutes=r.randint(20, 300)),
                text=f"{frame} - warto zobaczyc",   # near-identical, no hashtags
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[dom], media_phashes=[asset], lang="pl", source="synthetic",
            ))

    # bridge: carries one outlet post into external reach
    bpid = new_id()
    rows.append(dict(
        post_id=bpid, author_id=bridge, author_handle=bridge,
        created_at=anchor + timedelta(hours=6),
        text=f"{frame} - podaje dalej", is_retweet=True,
        retweeted_post_id=outlet_posts[0][0], retweeted_author_id=fake_outlet,
        domains=[typosquats[0]], media_phashes=[], lang="pl", source="synthetic",
    ))

    # organic noise
    for k in range(25):
        acct = f"acct_org_{k:02d}"
        for _ in range(r.randint(1, 2)):
            rows.append(dict(
                post_id=new_id(), author_id=acct, author_handle=acct,
                created_at=anchor + timedelta(minutes=r.randint(0, 60 * 30)),
                text=r.choice(ORGANIC_TEXTS) + f" ({r.randint(100,999)})",
                is_retweet=False, retweeted_post_id=None, retweeted_author_id=None,
                domains=[r.choice(ORGANIC_DOMAINS)] if r.random() < 0.5 else [],
                media_phashes=[], lang="pl", source="synthetic",
            ))

    ground_truth = {
        "cluster_accounts": sorted([fake_outlet] + amplifiers),
        "fake_outlet": fake_outlet,
        "bridge": bridge,
        "typosquat_domains": typosquats,
        "expected_dominant_channels": ["infra_domain", "content_phash"],
        "provenance": "SYNTHETIC from documented Doppelganger TTPs, not real IOCs",
    }
    return rows, ground_truth


def write_doppelganger(out_dir: str, seed: int = 23) -> tuple[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, truth = build_doppelganger_world(seed=seed)
    table = pa.Table.from_pylist(rows, schema=EVENT_SCHEMA)
    parquet_path = out / "events_doppel.parquet"
    tmp = parquet_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)
    tmp.replace(parquet_path)
    truth_path = out / "ground_truth_doppel.json"
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2))
    tmp_t.replace(truth_path)
    return str(parquet_path), str(truth_path)


def write_multi_narrative(out_dir: str, seed: int = 13) -> tuple[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, truth = build_multi_narrative_world(seed=seed)
    table = pa.Table.from_pylist(rows, schema=EVENT_SCHEMA)
    parquet_path = out / "events_multinarr.parquet"
    tmp = parquet_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)
    tmp.replace(parquet_path)
    truth_path = out / "ground_truth_multinarr.json"
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2))
    tmp_t.replace(truth_path)
    return str(parquet_path), str(truth_path)


def write_fixture(out_dir: str, seed: int = 42, adversarial: bool = False) -> tuple[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, truth = build_world(seed=seed, adversarial=adversarial)
    truth["adversarial"] = adversarial
    table = pa.Table.from_pylist(rows, schema=EVENT_SCHEMA)

    name = "events_adv.parquet" if adversarial else "events.parquet"
    parquet_path = out / name
    tmp = parquet_path.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)           # atomic write: tmp + rename
    tmp.replace(parquet_path)

    tname = "ground_truth_adv.json" if adversarial else "ground_truth.json"
    truth_path = out / tname
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2))
    tmp_t.replace(truth_path)

    return str(parquet_path), str(truth_path)
