"""Normalized event schema - the contract between adapters (Sprint 1) and detection (Sprint 2).

Any Parquet snapshot with these columns is a valid input to `detect`,
regardless of which adapter produced it (synthetic, twitterapi.io, other vendor).
"""

import pyarrow as pa

EVENT_SCHEMA = pa.schema(
    [
        ("post_id", pa.string()),           # PK, dedup key
        ("author_id", pa.string()),
        ("author_handle", pa.string()),
        ("created_at", pa.timestamp("us", tz="UTC")),
        ("text", pa.string()),
        ("is_retweet", pa.bool_()),
        ("retweeted_post_id", pa.string()),   # null if not a retweet
        ("retweeted_author_id", pa.string()), # null if not a retweet
        ("domains", pa.list_(pa.string())),   # domains extracted from URLs
        ("media_phashes", pa.list_(pa.string())),  # perceptual hashes of media
        ("lang", pa.string()),
        ("source", pa.string()),              # adapter name, provenance
    ]
)

COLUMNS = [f.name for f in EVENT_SCHEMA]
