"""Bipartite account-token core - the efficient replacement for the O(k^2)
pairwise edge materialization in channels.py.

Motivation (from the Sprint 2/3 audit):
  - pairwise materialization is O(sum_t k_t^2) in token popularity: one token in
    500 accounts = 125k edges. An adversary who knows the pipeline injects a
    popular token to blow up memory before anything is detected (DoS on the
    detector itself).
  - the hard popularity cap that mitigated this ALSO silently drops legitimate
    mid-size coordination (a 40-account campaign exceeds cap=25 and vanishes).
  - flat pairwise fusion loses WHICH token connects WHICH accounts - the exact
    thing L2 attribution and cluster-splitting need.

Method:
  Represent each channel as a sparse bipartite incidence matrix B (accounts x
  tokens), entries IDF-weighted per token. The coordination graph is the
  weighted projection A = B @ B.T (accounts x accounts), computed as a sparse
  matmul - no per-pair Python loop. IDF lives IN the matrix, so popular tokens
  are down-weighted continuously instead of hard-capped. B is retained, so the
  token that links a cluster is recoverable (structure preserved).

A "token" is channel-specific:
  infra_domain    -> domain string
  content_phash   -> perceptual hash
  content_neardup -> SimHash LSH band bucket (near-dup accounts share a bucket)
  shared_source   -> the amplified source author_id
  temporal_coretweet -> (target_post, time_bucket) - accounts co-retweeting the
                        same post in the same short bucket share a token

This unifies all five channels under ONE mechanism. Adding a channel = defining
its tokenization, not writing another O(k^2) loop.
"""

import math
from dataclasses import dataclass

import duckdb
import numpy as np
import scipy.sparse as sp

# reuse the SimHash from channels for the neardup tokenization
from .text import simhash64 as _simhash64


@dataclass
class Bipartite:
    channel: str
    accounts: list[str]                 # row index -> account_id
    tokens: list[str]                   # col index -> token
    B: sp.csr_matrix                    # accounts x tokens, IDF-weighted
    acct_index: dict[str, int]

    def project(self) -> sp.csr_matrix:
        """Weighted account-account coordination graph A = B @ B.T, diagonal zeroed.
        Sparse matmul: cost scales with nnz, not with sum_t k_t^2 materialized."""
        A = (self.B @ self.B.T).tocsr()
        A.setdiag(0)
        A.eliminate_zeros()
        return A


def _incidence(
    account_tokens: dict[str, list[str]],
    idf_floor_k: int = 1,
    token_weight: dict[str, float] | None = None,
) -> tuple[list[str], list[str], sp.csr_matrix, dict[str, int]]:
    """Build IDF-weighted incidence from {account: [tokens]}.

    IDF weight for a token shared by k accounts = 1/log2(1+k). No hard cap: a
    token in many accounts gets a small-but-nonzero weight, so mid-size
    coordination survives (unlike the old cap=25 which erased it). Tokens in a
    single account carry no coordination signal and are dropped.

    token_weight (optional) is a per-token multiplier applied on top of the IDF,
    defaulting to 1.0 for any token not present. It is the hook the Sprint 10
    co-retweet timing null uses to discount tokens of heavy-tailed (organic-viral)
    targets without touching any other channel - a token absent from the map keeps
    its plain IDF, so passing None reproduces the pre-Sprint-10 incidence exactly.
    """
    # token -> distinct account count (popularity)
    pop: dict[str, int] = {}
    for acct, toks in account_tokens.items():
        for t in set(toks):
            pop[t] = pop.get(t, 0) + 1
    keep_tokens = [t for t, k in pop.items() if k >= 2]
    tok_index = {t: j for j, t in enumerate(keep_tokens)}

    accounts = sorted(account_tokens)
    acct_index = {a: i for i, a in enumerate(accounts)}

    rows, cols, data = [], [], []
    for acct, toks in account_tokens.items():
        i = acct_index[acct]
        for t in set(toks):
            j = tok_index.get(t)
            if j is None:
                continue
            idf = 1.0 / math.log2(1 + pop[t])
            if token_weight is not None:
                idf *= token_weight.get(t, 1.0)
            rows.append(i)
            cols.append(j)
            data.append(idf)

    B = sp.csr_matrix(
        (data, (rows, cols)),
        shape=(len(accounts), len(keep_tokens)),
        dtype=np.float64,
    )
    return accounts, keep_tokens, B, acct_index


# ---------------------------------------------------------- tokenizers per channel ---

def _tok_shared_token(con, list_column: str) -> dict[str, list[str]]:
    q = f"""
        SELECT author_id, unnest({list_column}) AS tok
        FROM posts
        WHERE {list_column} IS NOT NULL AND len({list_column}) > 0
    """
    out: dict[str, list[str]] = {}
    for acct, tok in con.execute(q).fetchall():
        out.setdefault(acct, []).append(str(tok))
    return out


def _tok_shared_source(con) -> dict[str, list[str]]:
    q = """
        SELECT author_id, retweeted_author_id
        FROM posts
        WHERE is_retweet AND retweeted_author_id IS NOT NULL
          AND author_id <> retweeted_author_id
    """
    out: dict[str, list[str]] = {}
    for acct, src in con.execute(q).fetchall():
        out.setdefault(acct, []).append("src:" + str(src))
    return out


def _tok_coretweet(con, window_s: int) -> dict[str, list[str]]:
    """Token = (target_post, time_bucket). Two accounts retweeting the same post
    in the same window-sized bucket share a token. Bucketing replaces the O(n^2)
    self-join with a groupby - same tight-window semantics, linear cost."""
    q = f"""
        SELECT author_id,
               retweeted_post_id || ':' ||
               CAST(floor(epoch(created_at) / {int(window_s)}) AS BIGINT) AS tok
        FROM posts
        WHERE is_retweet AND retweeted_post_id IS NOT NULL
    """
    out: dict[str, list[str]] = {}
    for acct, tok in con.execute(q).fetchall():
        out.setdefault(acct, []).append("ct:" + str(tok))
    return out


def _tok_neardup(con, bands: int = 4, mode: str = "word") -> dict[str, list[str]]:
    """Token = LSH band bucket of the text SimHash. Accounts whose original texts
    fall in the same band bucket are near-dup candidates. Replaces the pairwise
    hamming verification with bucket co-membership (a good approximation at the
    graph level; exact hamming can refine edges later if needed).

    mode='word' (default) uses word 3-grams - the original behaviour. mode='char'
    uses character 5-grams, which catch WORD-LEVEL PARAPHRASE evasion that word
    grams miss entirely. Measured on the LSH band mechanism (what this engine
    actually uses): word grams share a band on 0/5 hand-built paraphrase pairs,
    char grams on 2/5, with 0 false band-shares on unrelated controls. So char is
    strictly safer here (no FP) and strictly more sensitive to paraphrase - but the
    2/5 figure is from a tiny hand-built set, so the gain is directional, not
    calibrated. Kept opt-in with word as default until validated on data we don't
    control."""
    rows = con.execute(
        "SELECT author_id, text FROM posts WHERE NOT is_retweet AND text IS NOT NULL"
    ).fetchall()
    band_bits = 64 // bands
    out: dict[str, list[str]] = {}
    for acct, text in rows:
        sh = _simhash64(text, mode=mode)
        prefix = "nd" if mode == "word" else "ndc"
        for b in range(bands):
            bucket = (sh >> (b * band_bits)) & ((1 << band_bits) - 1)
            out.setdefault(acct, []).append(f"{prefix}:{b}:{bucket}")
    return out


def _tok_hashtag(con) -> dict[str, list[str]]:
    """Token = hashtag. Accounts pushing the same hashtags are a classic
    coordination signal - and, critically, one that SURVIVES real-world data
    export when retweet structure and unwrapped URLs do not. Added after IRA data
    showed four of five original channels going dark; hashtags were a strong,
    unused signal sitting in the text.

    DuckDB regex to pull #tags from text; lowercased for matching.
    """
    q = r"""
        SELECT author_id, lower(unnest(regexp_extract_all(text, '#(\w+)', 1))) AS tok
        FROM posts
        WHERE text IS NOT NULL AND text LIKE '%#%'
    """
    out: dict[str, list[str]] = {}
    for acct, tok in con.execute(q).fetchall():
        if tok:
            out.setdefault(acct, []).append("ht:" + str(tok))
    return out


TOKENIZERS = {
    "infra_domain": lambda con, **kw: _tok_shared_token(con, "domains"),
    "content_phash": lambda con, **kw: _tok_shared_token(con, "media_phashes"),
    "shared_source": lambda con, **kw: _tok_shared_source(con),
    "temporal_coretweet": lambda con, window_s=60, **kw: _tok_coretweet(con, window_s),
    "content_neardup": lambda con, **kw: _tok_neardup(con),
    "content_hashtag": lambda con, **kw: _tok_hashtag(con),
}


def build_bipartite(
    con: duckdb.DuckDBPyConnection,
    channel: str,
    timing_null: bool = False,
    **kw,
) -> Bipartite:
    """Build the IDF-weighted account×token incidence for one channel.

    timing_null (Sprint 10) applies only to temporal_coretweet: it discounts the
    tokens of heavy-tailed (organic-viral) targets via nullmodel.coretweet_target_weights.
    Every other channel ignores the flag, so the change is localized to the one
    channel whose fixed window is fooled by viral bursts.
    """
    account_tokens = TOKENIZERS[channel](con, **kw)

    token_weight = None
    if timing_null and channel == "temporal_coretweet":
        from .nullmodel import coretweet_target_weights
        window_s = kw.get("window_s", 60)
        target_factor = coretweet_target_weights(con, window_s)
        # tokens are "ct:{target}:{bucket}" -> map each to its target's factor
        token_weight = {}
        for toks in account_tokens.values():
            for t in toks:
                if t in token_weight:
                    continue
                target = t[3:].rsplit(":", 1)[0]  # strip "ct:" prefix and ":bucket" suffix
                token_weight[t] = target_factor.get(target, 1.0)

    accounts, tokens, B, acct_index = _incidence(account_tokens, token_weight=token_weight)
    return Bipartite(channel=channel, accounts=accounts, tokens=tokens, B=B, acct_index=acct_index)
