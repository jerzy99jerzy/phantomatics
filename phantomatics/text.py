"""Text similarity primitives - SimHash and Hamming distance.

Extracted from channels.py (Debt-1 / Debt-3 in the code review). These are used
by the live bipartite core and the meta layer, so they should not live inside the
legacy pairwise module. channels.py now imports them from here, so removing the
pairwise engine later cannot break the primitives everything else depends on.
"""

import hashlib
import re

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _word_grams(text: str, n: int = 3) -> list[str]:
    tokens = _WORD_RE.findall(text.lower())
    if not tokens:
        return []
    return [" ".join(tokens[i : i + n]) for i in range(max(1, len(tokens) - n + 1))]


def _char_grams(text: str, n: int = 5) -> list[str]:
    """Character n-grams over normalized text. Robust to word-level paraphrase
    (changing one word shifts only a few char-grams, not all of them) and works on
    texts too short for word-3-grams. Whitespace collapsed so spacing noise does
    not fragment the grams."""
    s = re.sub(r"\s+", " ", text.lower()).strip()
    if len(s) < n:
        return [s] if s else []
    return [s[i : i + n] for i in range(len(s) - n + 1)]


def simhash64(text: str, mode: str = "word", n: int | None = None) -> int:
    """64-bit SimHash. mode='word' (default) uses word 3-grams; mode='char' uses
    character 5-grams. Two texts sharing most grams differ by few bits.

    mode='word' is the original, kept as default so existing behaviour and the
    pairwise oracle are unchanged. mode='char' is opt-in for the near-dup channel,
    where word-level paraphrase evasion and short texts are the failure modes
    (measured on real IRA data)."""
    if mode == "char":
        grams = _char_grams(text, n or 5)
    else:
        grams = _word_grams(text, n or 3)
    if not grams:
        return 0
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


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()
