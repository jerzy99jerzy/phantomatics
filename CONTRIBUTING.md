# Contributing

## Development setup

```bash
pip install -e ".[dev]"
pytest
```

## Testing philosophy (non-negotiable)

Every bug this project has shipped was an **integration** bug that unit-level
tests could not see. So the rule is: **if a user can run it, a test must run it
the same way.** The smoke tests drive the CLI in a subprocess, not by importing
functions.

Two habits, learned the hard way:

- **A green test that catches nothing is worse than no test.** Before trusting a
  new test, verify it by mutation: reintroduce the bug it claims to guard against
  and confirm the test fails. A test that asserts an argument echo (rather than a
  behaviour change) will pass even when the feature is dead.
- **If a parameter was not swept, assume you do not know what it does.** Thresholds
  that look calibrated may be inert (dominated by another condition) or knife
  edges (correct only at one value). Use `tools/sweep_roles.py` as the pattern:
  sweep against ground truth and look for a stable plateau, not a single passing
  value.

## Adding a coordination channel

A channel is a tokenization, not a new code path. Add a tokenizer to
`bipartite.TOKENIZERS`, a weight to `scoring.CHANNEL_WEIGHTS`, and the name to
`channels.CHANNELS`. `test_channels_and_weights_stay_in_sync` will fail if these
drift.

## Scoring

The scoring formula has exactly one home: `scoring.py`. Do not reimplement it in
an engine. `test_scoring_has_exactly_one_home` enforces this.

## Style

Keep provenance labels (`measured` / `inference`) accurate in reports and
docstrings. Never let code or output imply attribution.
