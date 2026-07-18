"""FiveThirtyEight / Clemson IRA dataset adapter.

Source: github.com/fivethirtyeight/russian-troll-tweets - ~3M tweets from
accounts attributed by Twitter to the Internet Research Agency (Russia). Public,
historical, dead accounts, published explicitly for research. This is the closest
public "gold" ground truth: the whole set is ONE attributed actor, so it validates
coordination RECOVERY (can we re-cluster a known operation) - never attribution,
which is already given.

WHAT THIS ADAPTER CONFRONTS - the synthetic->real schema gap:

  retweeted_post_id / retweeted_author_id: NOT in the data. Retweets are a flag
      column plus "RT @handle: ..." in the text. We recover the retweeted HANDLE
      from the text (best-effort) and synthesize a stable pseudo post-id per
      (handle, text) so the shared_source and co-retweet channels have something
      to work with. This is lossy: we know WHO was retweeted, not WHICH post.

  media_phashes: ABSENT. Real dumps carry no perceptual hashes. The content_phash
      channel is simply empty on this data - honestly, not faked. A whole channel
      goes dark, which is exactly the kind of degradation the synthetic world
      never showed.

  domains: must be extracted from URLs in the text. Worse, IRA links are t.co
      shortened, so the real destination is hidden - the infra_domain channel sees
      "t.co" for almost everything, which is a near-useless popularity sink. We
      extract the article_url column where present (it holds an unwrapped URL) as a
      better source than the t.co links in content.

  timestamps: US-format M/D/YYYY H:MM strings, parsed to UTC.

Every gap is documented in the returned load report so the downstream recovery
numbers are read with the missing channels in mind, not as if the data were clean.
"""

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

RT_RE = re.compile(r"^RT @([A-Za-z0-9_]{1,15})\b[:\s]", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s]+")
TCO_RE = re.compile(r"https://t\.co/\w+")
HASHTAG_RE = re.compile(r"#(\w+)")


@dataclass
class LoadReport:
    rows_in: int = 0
    rows_out: int = 0
    accounts: int = 0
    retweets: int = 0
    retweets_with_target: int = 0   # RT whose target handle we recovered
    domains_extracted: int = 0
    tco_shortened: int = 0          # links we could NOT unwrap (t.co)
    channel_availability: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)


def _parse_ts(s: str) -> datetime | None:
    for fmt in ("%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S"):
        try:
            return datetime.strptime(s.strip(), fmt).replace(tzinfo=timezone.utc)
        except (ValueError, AttributeError):
            continue
    return None


def _extract_domain(content: str, article_url: str) -> tuple[list[str], bool]:
    """Prefer the unwrapped article_url column; fall back to in-text URLs.

    KEY FIX from confronting real data: a t.co domain is useless (everything is
    t.co), but a SPECIFIC t.co LINK shared across accounts is the same target URL -
    the strongest infrastructure signal the data actually has. We keep the full
    t.co link as a token (not the bare domain), and separately keep real unwrapped
    domains where present. Dropping shared t.co links was throwing away the one
    infra signal that survives Twitter's export.
    """
    tokens = []
    if article_url and article_url.strip():
        host = (urlparse(article_url).netloc or "").lower().removeprefix("www.")
        if host and host not in ("t.co", "twitter.com", "bit.ly"):
            tokens.append(host)

    had_real, had_tco = bool(tokens), False
    for url in URL_RE.findall(content or ""):
        host = (urlparse(url).netloc or "").lower().removeprefix("www.")
        if host in ("t.co",):
            m = TCO_RE.search(url)
            if m:
                tokens.append("tco:" + m.group(0))  # full shortlink = shared target
                had_tco = True
        elif host and host not in ("twitter.com", "bit.ly"):
            tokens.append(host)
            had_real = True

    return sorted(set(tokens)), (had_tco and not had_real)


def load_ira_csv(path: str, limit: int | None = None) -> tuple[list[dict], LoadReport]:
    """Map an IRA CSV into EVENT_SCHEMA rows. Returns (rows, report)."""
    rep = LoadReport()
    rows = []
    seen_authors = set()

    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rep.rows_in += 1
            if limit and rep.rows_in > limit:
                rep.rows_in -= 1
                break

            author = (row.get("author") or "").strip()
            content = row.get("content") or ""
            ts = _parse_ts(row.get("publish_date") or "")
            if not author or ts is None:
                continue
            seen_authors.add(author)

            is_rt = (row.get("retweet") or "0").strip() == "1" or content.upper().startswith("RT @")
            retweeted_author = None
            retweeted_post = None
            if is_rt:
                rep.retweets += 1
                m = RT_RE.match(content)
                if m:
                    retweeted_author = m.group(1).lower()
                    rep.retweets_with_target += 1
                    # synthesize a stable pseudo post-id: we know the source handle
                    # and the retweeted text, not the original post id. Same source +
                    # same text => same pseudo-id, so co-retweet/shared-source can bind.
                    body = content[m.end():].strip()[:120]
                    retweeted_post = f"rtq:{retweeted_author}:{hash(body) & 0xFFFFFFFF:08x}"

            domains, only_tco = _extract_domain(content, row.get("article_url") or "")
            if domains:
                rep.domains_extracted += 1
            if only_tco:
                rep.tco_shortened += 1

            rows.append(dict(
                post_id=str(row.get("tweet_id") or f"row{rep.rows_in}"),
                author_id=author,          # handle is the stable id here
                author_handle=author,
                created_at=ts,
                text=content,
                is_retweet=is_rt,
                retweeted_post_id=retweeted_post,
                retweeted_author_id=retweeted_author,
                domains=domains,
                media_phashes=[],          # ABSENT in real data - channel goes dark
                lang=(row.get("language") or "").strip() or None,
                source="ira_fivethirtyeight",
            ))
            rep.rows_out += 1

    rep.accounts = len(seen_authors)
    rep.channel_availability = {
        "shared_source": "partial - recovered from RT-text handle where present (rare)",
        "infra_domain": "partial - t.co domain useless, but shared t.co LINKS kept as tokens",
        "content_phash": "ABSENT - no perceptual hashes in dataset",
        "content_neardup": "available - text present",
        "content_hashtag": "STRONG - hashtags survive export; the primary signal here",
        "temporal_coretweet": "weak - pseudo post-id only where RT marker present",
    }
    rep.notes = [
        "Whole dataset is ONE attributed actor (IRA); use for coordination RECOVERY, "
        "not attribution (already given).",
        "content_phash channel is empty - a full signal absent vs synthetic world.",
        f"{rep.tco_shortened} posts had only t.co links (real domain hidden).",
    ]
    return rows, rep
