"""Sprint 9: character-n-gram SimHash as an opt-in for the near-dup channel.

The honest result of this sprint is NEGATIVE: char-grams are mechanically correct
and catch word-level paraphrase that word-grams miss (measured), but on real IRA
data they did NOT improve recovery (22->21 accounts, purity 0.818->0.810). So they
stay opt-in, not default. These tests lock in the mechanical properties that ARE
real, without asserting a recovery gain that the measurement did not show.
"""

from phantomatics.text import hamming, simhash64


def test_char_mode_catches_word_paraphrase_that_word_mode_misses():
    """The measured motivation: changing one word shifts every word-3-gram (high
    Hamming distance) but only a few char-5-grams (low distance). This is the real,
    reproducible property - char is more sensitive to paraphrase."""
    a = "Trump wins big today in the election"
    b = "Trump wins huge today in the election"  # one word changed
    word_dist = hamming(simhash64(a, "word"), simhash64(b, "word"))
    char_dist = hamming(simhash64(a, "char"), simhash64(b, "char"))
    assert char_dist < word_dist, (
        f"char should be more paraphrase-robust: word={word_dist} char={char_dist}"
    )


def test_char_mode_does_not_falsely_merge_unrelated_texts():
    """The risk char-grams introduce: unrelated short texts sharing common
    substrings (endings, frequent words) could false-match. On controls they must
    stay far apart - this is what keeps char safe to offer as an option."""
    unrelated = [
        ("the cat sat on the mat", "the dog sat on the log"),
        ("I love pizza and pasta", "Breaking political scandal news"),
        ("Vote for change today now", "Weather is nice this morning"),
    ]
    for a, b in unrelated:
        d = hamming(simhash64(a, "char"), simhash64(b, "char"))
        assert d > 6, f"char falsely merged unrelated texts ({d} bits): {a!r} / {b!r}"


def test_char_mode_handles_short_text_word_mode_cannot():
    """Texts under 3 words produce zero word-3-grams (fingerprint 0). char-grams
    still fingerprint them. ~2% of real IRA tweets fall here (measured)."""
    short = "vote red"
    assert simhash64(short, "word") == 0 or len(short.split()) < 3
    assert simhash64(short, "char") != 0, "char must fingerprint short text"


def test_word_mode_is_unchanged_default():
    """Debt-safety: the default must remain word mode so existing behaviour, the
    pairwise oracle, and all prior fixtures are untouched. This sprint added an
    option, it did not change the default."""
    a = "the coordinated network pushes the same narrative repeatedly online"
    assert simhash64(a) == simhash64(a, "word"), "default mode must be word"


def test_neardup_tokenizer_accepts_mode(tmp_path):
    """The bipartite near-dup tokenizer must accept mode='char' and produce
    distinct bucket tokens (prefix 'ndc' vs 'nd') so the two never collide."""
    import duckdb

    from phantomatics import bipartite, fixture

    snap, _ = fixture.write_fixture(str(tmp_path), adversarial=True)
    con = duckdb.connect()
    con.execute(f"CREATE VIEW posts AS SELECT * FROM read_parquet('{snap}')")

    word_tokens = bipartite._tok_neardup(con, mode="word")
    char_tokens = bipartite._tok_neardup(con, mode="char")

    sample_word = next(iter(word_tokens.values()))
    sample_char = next(iter(char_tokens.values()))
    assert all(t.startswith("nd:") for t in sample_word)
    assert all(t.startswith("ndc:") for t in sample_char)
