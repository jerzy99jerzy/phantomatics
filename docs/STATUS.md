# Project status

A map of where things stand, not a forecast. "How many sprints are left" is a
question from aspiration, not measurement - this project has no defined end,
because it is an open-ended research tool. Below is what is closed and what is
genuinely open, extracted from the sprint documents.

## Closed (10 sprints, version 0.10.0)

| area | state |
|---|---|
| Coordination detection | 6 channels, bipartite core (sparse account×token, A = B·Bᵀ) |
| Statistical null model | configuration-model surprise on every channel (account marginal, generalizes IDF); co-retweet timing null opt-in. Default gamma 0.25 (calibrated ceiling): no recovery regression, viral false-positive score cut ~20%, IRA recovery preserved |
| L3 roles | origin / amplifier / bridge / reach_out from retweet flow |
| Meta-cluster | source-level coordination (defeats source-distribution evasion) |
| Real IRA data | FiveThirtyEight adapter, recovery validation |
| Test worlds | naive, adversarial, multi-origin, multi-narrative, Doppelganger, viral-organic (negative control, empty positive set) |
| Weight profiles | full_api / public_dump (scaffolding, not calibration) |
| Engine consolidation | bipartite is the engine, pairwise as oracle (Debt-1/2/3 closed) |
| Char-n-gram SimHash | investigated (sprint 9): negative result on LSH bands, kept opt-in `mode='char'`, word remains the default |
| Publication | public on GitHub, Apache-2.0, CI on 3.11/3.12 |

## Open - substantive, not architectural

| item | status | blocker |
|---|---|---|
| Profile weight calibration | [scaffolding] | a dataset with a live shared_source |
| Real Doppelganger data | [design/synthetic] | access to a domain list (Qurium/EU DisinfoLab) |
| ~~Token popularity threshold~~ | [closed, Sprint 10] | replaced by a continuous null model: popularity is subtracted as an expectation, not gated by a hard threshold |

The first two are blocked on **data access**, not on work. The rest are
improvements with no forced end.

## Out of current scope (design layers, deliberately not built)

- **L2 attribution** - deliberately human-in-the-loop, never automated. This is
  not debt, it is a design decision (the coordination≠attribution boundary).
- **L4 early warning** - nowcasting of narrative trajectory. A design layer, not
  built; it requires a temporal stream, not a snapshot.

## Why there is no sprint count

The MVP is reached (the tool detects coordination, validates on real data, and is
published). Research-grade refinement has no natural closure - "readiness" depends
on where you draw the line. The backlog is not a queue to be drained: two items
wait on data outside reach, the rest are optional improvements. The next sprint is
chosen from what is unblocked and measurable, not from a top-down plan.
