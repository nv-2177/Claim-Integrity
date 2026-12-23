# PRECEPT gap checklist

Source of truth: the official problem statement (PS3). Mark DONE only with a test or a
command that proves it. Status on 2026-12-23 comes from the builder's own summary.
Status: DONE, TODO, TEAM (needs a person or files).

## Edit accuracy (30%)
- [ ] TEAM  Real CMS PTP (PRA, OPH) and MUE (PRA, OPH, DME) files load
- [ ] TEAM  40+ real-row cases, checked by hand
- [ ] TEAM  All cases reviewed by someone who did not write the engine
- [ ] TEAM  Assumed rules confirmed by a coding expert or the organisers
- [ ] TODO  Precision and recall by set, edit type, modifier indicator and MUE indicator
- [ ] TODO  PAY / DENY / NOT_EVALUABLE / QUARANTINED outcomes
- [ ] TODO  reference.py rewritten in a fresh session without seeing engine.py

## Throughput (25%)
- [x] DONE  1M lines under 60 s on made-up data (3.56 s worst)
- [ ] TODO  Same with 500 active custom rules
- [ ] TEAM  Same on full real tables, 5 cold and 5 warm, laptop specs stated
- [ ] TEAM  DE-SynPUF used as the claim stream; date mapping and synthetic fields documented

## Hot reload and temporal correctness (20%)
- [x] DONE  Quarter chosen by date of service; versions side by side
- [x] DONE  Paced reload proof, restart and persistence fixes
- [ ] TODO  Full-speed proof with at least 20 reloads
- [ ] TODO  Rollback lists the results affected by the bad release
- [ ] TEAM  Replay original against replacement (R1) table and list changed decisions

## Code quality and tests (15%)
- [x] DONE  Judge failures 1-15 fixed, 117 tests pass
- [ ] TODO  Coverage 90%+ for engine, rules, stream; CI; mutation tests
- [ ] TODO  check.py, Dockerfile, health check, fresh clone passes using only README
- [ ] TEAM  Push the local commits (repo access for dhakshikaks)

## Rule editor (10%)
- [ ] TODO  Plain-language authoring, with offline templates
- [ ] TODO  Versions, history, diff, rollback
- [ ] TODO  Duplicate, overlap, contradiction, shadowed, covered-by-CMS, each with a
            triggering claim
- [ ] TODO  Impact simulation before go-live
- [ ] TODO  Tests generated per rule; second-person approval; shadow mode
- [ ] TEAM  A new user creates, tests and activates a rule within 3 minutes

## Common guidelines
- [ ] TODO  Data sourcing, cleaning and validation documented
- [ ] TODO  AI_USE.md: every model and tool, where used, how output was checked
- [ ] TODO  Every finding traceable to its source; shown as a lead, not an accusation
- [ ] TODO  No real hospital names; no PHI; no CPT descriptions

## Stand out (after the items above)
- [ ] TODO  Decision certificate checked by a separate verify.py
- [ ] TODO  Judge challenge: both engines side by side on a typed claim
- [ ] TODO  Break-it panel: corrupt file, worker kill, mid-run reload, reconciliation
- [ ] TODO  Time-travel replay and quarter change radar
- [ ] TODO  UI: claim trace, rule studio, simulator, releases, evidence, command center
- [ ] TODO  Five-minute demo script and limitations page
- [ ] TODO  Say what already exists elsewhere; never claim to be first
- [ ] Optional  ML provider ranking, only if it beats a z-score baseline