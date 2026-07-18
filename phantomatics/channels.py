"""Coordination channels - per-channel account-pair edge extraction.

Each channel emits edges: (u, v, weight, channel). Channels are computed
independently and fused later; never trust a single channel (design rule).

Channels and their epistemic status:
  infra_domain  [strongest]  shared low-popularity domains, IDF-weighted
  content_phash              reused media assets (perceptual hash), IDF-weighted
  content_neardup            near-duplicate original texts (SimHash, hamming<=6)
  temporal_coretweet [weakest under adversary adaptation]
                             co-retweet of same target within a tight window

Weights inside a channel are raw; normalization happens at fusion time.
"""

import hashlib
import math
import re
from collections import defaultdict
from dataclasses import dataclass

import duckdb


@dataclass(frozen=True)
class Edge:
    u: str
    v: str
    weight: float
    channel: str


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


# ---------------------------------------------------------------- temporal ---

def coretweet_edges(con: duckdb.DuckDBPyConnection, window_s: int = 60) -> list[Edge]:
    """Accounts retweeting the same target post within `window_s` of each other.

    Raw weight = number of co-retweet events. Organic virality also produces
    co-retweets, but at wide time spreads; the tight window is the signal.
    """
    q = f"""
        SELECT a.author_id AS u, b.author_id AS v, count(*) AS w
        FROM posts a
        JOIN posts b
          ON a.retweeted_post_id = b.retweeted_post_id
         AND a.author_id < b.author_id
         AND abs(epoch(a.created_at) - epoch(b.created_at)) <= {int(window_s)}
        WHERE a.is_retweet AND b.is_retweet
          AND a.retweeted_post_id IS NOT NULL
        GROUP BY 1, 2
    """
    return [Edge(u, v, float(w), "temporal_coretweet") for u, v, w in con.execute(q).fetchall()]


# ------------------------------------------------------------ shared-source ---

def shared_source_edges(
    con: duckdb.DuckDBPyConnection,
    max_popularity_frac: float = 0.25,
    popularity_cap_floor: int = 25,
) -> list[Edge]:
    """Accounts that amplify the SAME source author, regardless of timing or which
    specific post. IDF-weighted by how many accounts amplify that source.

    This is the adaptation-resistant channel. Rotating domains defeats infra;
    jitter defeats the co-retweet window; unique LLM text defeats near-dup.
    But an influence op is DEFINED by coordinated amplification of a narrative
    source - abandoning the shared source means abandoning the operation. The
    structural signal 'these accounts systematically boost the same origin' is
    the most expensive to fake, so under adversary adaptation it is the last to
    fall. (Revises the Sprint 2 assumption that infra holds longest: shared
    infra holds longest, but infra ROTATION is cheap; shared-source does not.)
    """
    n_authors = con.execute("SELECT count(DISTINCT author_id) FROM posts").fetchone()[0]
    q = """
        SELECT retweeted_author_id AS src, list(DISTINCT author_id) AS amps
        FROM posts
        WHERE is_retweet AND retweeted_author_id IS NOT NULL
        GROUP BY retweeted_author_id
    """
    weights: dict[tuple[str, str], float] = defaultdict(float)
    cap = max(popularity_cap_floor, int(max_popularity_frac * n_authors))
    for src, amps in con.execute(q).fetchall():
        # an amplifier of the source is not a peer-signal with the source itself
        amps = sorted(a for a in set(amps) if a != src)
        k = len(amps)
        if k < 2 or k > cap:
            continue
        idf = 1.0 / math.log2(1 + k)
        for i in range(k):
            for j in range(i + 1, k):
                weights[_pair(amps[i], amps[j])] += idf
    return [Edge(u, v, w, "shared_source") for (u, v), w in weights.items()]


# ------------------------------------------------------------------- infra ---

def shared_token_edges(
    con: duckdb.DuckDBPyConnection,
    list_column: str,
    channel: str,
    max_popularity_frac: float = 0.25,
    popularity_cap_floor: int = 25,
) -> list[Edge]:
    """Generic 'accounts sharing a token' channel (domains, phashes).

    IDF weighting: sharing a token used by 3 accounts >> sharing one used by 300.
    Hard drop only for genuinely mass tokens: cap = max(floor, frac * n_authors).
    Red-team note: a hard cap alone is adversarially exploitable - spread the
    domain across enough accounts and a naive filter whitelists it. Dampening
    of popular-but-not-mass tokens lives in the IDF, not the cap.
    """
    n_authors = con.execute("SELECT count(DISTINCT author_id) FROM posts").fetchone()[0]
    q = f"""
        SELECT tok, list(DISTINCT author_id) AS authors
        FROM (
            SELECT author_id, unnest({list_column}) AS tok
            FROM posts
            WHERE {list_column} IS NOT NULL AND len({list_column}) > 0
        )
        GROUP BY tok
    """
    weights: dict[tuple[str, str], float] = defaultdict(float)
    for tok, authors in con.execute(q).fetchall():
        k = len(authors)
        cap = max(popularity_cap_floor, int(max_popularity_frac * n_authors))
        if k < 2 or k > cap:
            continue
        idf = 1.0 / math.log2(1 + k)
        authors = sorted(authors)
        for i in range(len(authors)):
            for j in range(i + 1, len(authors)):
                weights[_pair(authors[i], authors[j])] += idf
    return [Edge(u, v, w, channel) for (u, v), w in weights.items()]


# ----------------------------------------------------------------- content ---

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _simhash64(text: str) -> int:
    tokens = _WORD_RE.findall(text.lower())
    if not tokens:
        return 0
    grams = [" ".join(tokens[i : i + 3]) for i in range(max(1, len(tokens) - 2))]
    acc = [0] * 64
    for g in grams:
        h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big")
        for bit in range(64):
            acc[bit] += 1 if (h >> bit) & 1 else -1
    out = 0
    for bit in range(64):
        if acc[bit] > 0:
            out |= 1 << bit
    return out


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def neardup_edges(
    con: duckdb.DuckDBPyConnection,
    max_hamming: int = 6,
    bands: int = 4,
) -> list[Edge]:
    """Near-duplicate original texts across different authors (SimHash + LSH banding).

    Candidate pairs share at least one 16-bit band; verified by hamming distance.
    Retweets excluded - RT text identity is mechanical, not a content signal.
    """
    rows = con.execute(
        "SELECT post_id, author_id, text FROM posts WHERE NOT is_retweet AND text IS NOT NULL"
    ).fetchall()
    sigs = [(pid, aid, _simhash64(t)) for pid, aid, t in rows]

    band_bits = 64 // bands
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (_, _, sh) in enumerate(sigs):
        for b in range(bands):
            key = (b, (sh >> (b * band_bits)) & ((1 << band_bits) - 1))
            buckets[key].append(idx)

    seen_pairs: set[tuple[int, int]] = set()
    weights: dict[tuple[str, str], float] = defaultdict(float)
    for idxs in buckets.values():
        if len(idxs) < 2:
            continue
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                a, b = idxs[i], idxs[j]
                if (a, b) in seen_pairs:
                    continue
                seen_pairs.add((a, b))
                _, au, sa = sigs[a]
                _, bu, sb = sigs[b]
                if au == bu:
                    continue
                if _hamming(sa, sb) <= max_hamming:
                    weights[_pair(au, bu)] += 1.0
    return [Edge(u, v, w, "content_neardup") for (u, v), w in weights.items()]


# ------------------------------------------------------------------ runner ---

CHANNELS = (
    "infra_domain",
    "content_phash",
    "content_neardup",
    "content_hashtag",
    "temporal_coretweet",
    "shared_source",
)


def _token_map_to_edges(acct_tokens: dict, channel: str) -> list["Edge"]:
    """IDF-weighted account-account edges from {account: set(tokens)}.
    Shared home for the token->pairs pattern used by newer channels."""
    from collections import defaultdict
    token_accts: dict = defaultdict(set)
    for acct, toks in acct_tokens.items():
        for t in toks:
            token_accts[t].add(acct)
    weights: dict = defaultdict(float)
    for t, accts in token_accts.items():
        k = len(accts)
        if k < 2:
            continue
        idf = 1.0 / math.log2(1 + k)
        accts = sorted(accts)
        for i in range(len(accts)):
            for j in range(i + 1, len(accts)):
                weights[_pair(accts[i], accts[j])] += idf
    return [Edge(u, v, w, channel) for (u, v), w in weights.items()]


def hashtag_edges(con: duckdb.DuckDBPyConnection) -> list[Edge]:
    """Pairwise counterpart of the bipartite hashtag channel. Accounts sharing
    hashtags, IDF-weighted. Kept so the pairwise oracle covers all channels."""
    q = r"""
        SELECT author_id, lower(unnest(regexp_extract_all(text, '#(\w+)', 1))) AS tok
        FROM posts WHERE text IS NOT NULL AND text LIKE '%#%'
    """
    acct_tokens: dict[str, set] = {}
    for acct, tok in con.execute(q).fetchall():
        if tok:
            acct_tokens.setdefault(acct, set()).add(tok)
    return _token_map_to_edges(acct_tokens, "content_hashtag")


def extract_all(con: duckdb.DuckDBPyConnection, coretweet_window_s: int = 60) -> list[Edge]:
    edges: list[Edge] = []
    edges += shared_token_edges(con, "domains", "infra_domain")
    edges += shared_token_edges(con, "media_phashes", "content_phash")
    edges += neardup_edges(con)
    edges += hashtag_edges(con)
    edges += coretweet_edges(con, window_s=coretweet_window_s)
    edges += shared_source_edges(con)
    return edges
