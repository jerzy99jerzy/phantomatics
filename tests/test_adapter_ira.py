"""Adapter tests - the synthetic->real schema gap, without a network dependency.

Real IRA data is 94MB on GitHub; CI cannot pull it. Instead we build a tiny CSV
in the EXACT IRA column format and assert the adapter handles the gaps that real
data exposed in Sprint 6: t.co shortening, retweets with no in-text marker,
absent perceptual hashes, hashtags as the surviving signal.
"""

import csv
from pathlib import Path

from phantomatics.adapters.ira import load_ira_csv

IRA_COLUMNS = [
    "external_author_id", "author", "content", "region", "language",
    "publish_date", "harvested_date", "following", "followers", "updates",
    "post_type", "account_type", "retweet", "account_category", "new_june_2018",
    "alt_external_id", "tweet_id", "article_url", "tco1_step1", "tco2_step1", "tco3_step1",
]


def _write_ira_csv(path: Path, rows: list[dict]):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=IRA_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in IRA_COLUMNS})


def _row(author, content, date, retweet="0", tweet_id="1", article_url="", lang="English"):
    return dict(author=author, content=content, publish_date=date, retweet=retweet,
                tweet_id=tweet_id, article_url=article_url, language=lang,
                account_category="RightTroll")


def test_adapter_maps_ira_format(tmp_path):
    csv_path = tmp_path / "ira.csv"
    _write_ira_csv(csv_path, [
        _row("ACCT_A", "Breaking news #MAGA https://t.co/abc123", "10/1/2017 19:58"),
        _row("ACCT_B", "Same news #MAGA https://t.co/abc123", "10/1/2017 20:01"),
        _row("ACCT_C", "RT @acct_a: Breaking news #MAGA", "10/1/2017 20:05", retweet="1"),
        _row("ACCT_D", "totally unrelated content", "10/1/2017 21:00"),
    ])
    rows, rep = load_ira_csv(str(csv_path))

    assert rep.rows_out == 4
    assert rep.accounts == 4

    by_author = {r["author_id"]: r for r in rows}

    # t.co link kept as a shared token (the Sprint 6 fix), not dropped as a domain
    assert any(t.startswith("tco:") for t in by_author["ACCT_A"]["domains"])
    assert by_author["ACCT_A"]["domains"] == by_author["ACCT_B"]["domains"], \
        "same t.co link must yield the same token so infra channel can bind"

    # perceptual hashes are absent in real data - must be empty, not faked
    assert all(r["media_phashes"] == [] for r in rows)

    # RT with in-text marker: target handle recovered
    assert by_author["ACCT_C"]["is_retweet"]
    assert by_author["ACCT_C"]["retweeted_author_id"] == "acct_a"
    assert rep.retweets_with_target == 1


def test_adapter_reports_channel_availability(tmp_path):
    """The load report must tell the operator which channels are alive on this
    source, so recovery numbers are read with dead channels in mind."""
    csv_path = tmp_path / "ira.csv"
    _write_ira_csv(csv_path, [_row("A", "hi #x https://t.co/z", "10/1/2017 19:58")])
    _, rep = load_ira_csv(str(csv_path))
    assert "ABSENT" in rep.channel_availability["content_phash"]
    assert "shared_source" in rep.channel_availability


def test_hashtag_channel_registered():
    """Sprint 6 added content_hashtag because it survives real-data export when
    retweet structure does not. It must be wired into all three registries."""
    from phantomatics import bipartite, channels, scoring
    assert "content_hashtag" in channels.CHANNELS
    assert "content_hashtag" in bipartite.TOKENIZERS
    assert "content_hashtag" in scoring.CHANNEL_WEIGHTS


def test_retweet_without_marker_is_flagged_not_faked(tmp_path):
    """89% of real IRA retweets have retweet=1 but NO in-text marker. The adapter
    must mark them as retweets but NOT invent a target - fabricating a source
    would poison shared_source with noise."""
    csv_path = tmp_path / "ira.csv"
    _write_ira_csv(csv_path, [
        _row("A", "a message with no RT marker at all", "10/1/2017 19:58", retweet="1"),
    ])
    rows, rep = load_ira_csv(str(csv_path))
    assert rows[0]["is_retweet"] is True
    assert rows[0]["retweeted_author_id"] is None, "must not fabricate a target"
    assert rep.retweets == 1
    assert rep.retweets_with_target == 0
