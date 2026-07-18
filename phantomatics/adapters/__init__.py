"""Real-data adapters: map external dataset schemas onto EVENT_SCHEMA.

An adapter is a schema translation and nothing above it changes - the whole point
of the normalized event schema. Adapters live here so the reality gaps of each
source (missing fields, retweet structure buried in text, shortened URLs) are
handled at the boundary, not smeared through the detector.
"""
