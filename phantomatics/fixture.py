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
        nonlocal pid; pid += 1; return f"m{pid:05d}"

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
            # this origin's OWN isolated pod amplifies ONLY this origin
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
    pq.write_table(table, tmp); tmp.replace(parquet_path)
    truth_path = out / "ground_truth_multi.json"
    tmp_t = truth_path.with_suffix(".json.tmp")
    tmp_t.write_text(json.dumps(truth, indent=2)); tmp_t.replace(truth_path)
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
