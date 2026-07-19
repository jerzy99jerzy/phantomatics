"""Text similarity primitives - SimHash and Hamming distance.

Extracted from channels.py (Debt-1 / Debt-3 in the code review). These are used
by the live bipartite core and the meta layer, so they should not live inside the
legacy pairwise module. channels.py now imports them from here, so removing the
pairwise engine later cannot break the primitives everything else depends on.
"""

import hashlib
import re

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def simhash64(text: str) -> int:
    """64-bit SimHash over word 3-grams. Two texts differing by a few words share
    most 3-grams, so their fingerprints differ by few bits (Hamming distance)."""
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


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()
