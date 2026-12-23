# PRECEPT gap checklist

Source of truth: the official problem statement (PS3). Mark DONE only with a test or a
command that proves it. Status on 2026-12-23 comes from the builder's own summary.
Status: DONE, TODO, TEAM (needs a person or files).

## Edit accuracy (30%)
- [ ] TEAM  Real CMS PTP (PRA, OPH) and MUE (PRA, OPH, DME) files load: PTP 2027Q1 PRA+OPH and 2026Q4 PRA load and reconcile; **MUE files for every quarter and 2026Q4 OPH part f1 are missing**
- [ ] TEAM  40+ real-row cases, checked by hand (20 PTP cases built from real rows, 0 MUE cases; hand check not done)
- [ ] TEAM  All cases reviewed by someone who did not write the engine
- [ ] TEAM  Assumed rules confirmed by a coding expert or the organisers
- [ ] TODO  Precision and recall by set, edit type, modifier indicator and MUE indicator
- [x] DONE  PAY / DENY / NOT_EVALUABLE / QUARANTINED outcomes (D-38)
- [ ] TODO  reference.py rewritten in a fresh session without seeing engine.py

## Throughput (25%)
- [x] DONE  1M lines under 60 s on made-up data (3.56 s worst)
- [x] DONE  Same with 500 active custom rules on made-up data (warm 3.67 s, cold 4.01 s)
- [ ] TEAM  Same on full real tables, 5 cold and 5 warm, laptop specs stated
- [ ] TEAM  DE-SynPUF used as the claim stream; date mapping and synthetic fields documented

## Hot reload and temporal correctness (20%)
- [x] DONE  Quarter chosen by date of service; versions side by side
- [x] DONE  Paced reload proof, restart and persistence fixes
- [x] DONE  Full-speed proof with at least 20 reloads (made-up data)
- [ ] TODO  Rollback lists the results affected by the bad release
- [ ] TEAM  Replay original against replacement (R1) table and list changed decisions

## Code quality and tests (15%)
- [x] DONE  Judge failures 1-15 fixed; 207 tests pass
- [x] DONE  Coverage 93% overall, 90% gate in .coveragerc. [ ] TODO  CI; mutation tests beyond the five planted rule bugs
- [x] DONE  Fresh clone passes (207 tests, service starts, sign-in works). [ ] TODO  Docker image never built (daemon not running); check.py exits 1 until cases are reviewed and set B runs
- [ ] TEAM  Push the local commits: collaborator access granted, but `git push` still returns 403 for the saved credential `dhakshikaks`

## Rule editor (10%)
- [x] DONE  Plain-language authoring, with offline templates (LLM route only tested with a stand-in server)
- [x] DONE  Versions, history, rollback. [ ] TODO  a side-by-side diff of two versions in the UI
- [x] DONE  Duplicate, overlap, contradiction, shadowed, covered-by-CMS, each with a triggering claim
- [x] DONE  Impact simulation before go-live
- [x] DONE  Tests generated per rule; second-person approval (enforced by sign-in); shadow mode
- [ ] TEAM  A new user creates, tests and activates a rule within 3 minutes

## Common guidelines
- [ ] TODO  Data sourcing, cleaning and validation documented
- [x] DONE  AI_USE.md: confirmed models only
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
## Open after this round
- TEAM  MUE CSVs (PRA, OPH, DME) for 2026Q4 and 2027Q1; 2026Q4 OPH PTP part f1; DE-SynPUF carrier/outpatient files (the folder is empty)
- TEAM  Real-data benchmark, both reload proofs and precision/recall (blocked by the MUE files)
- TEAM  Reviewer for gold_cases.csv (a teammate, later); push access
- DONE  UI driven in headless Chromium (test_browser.py); Docker image built and run. TODO  CI has not run on GitHub; other browsers; no TLS/MFA in the service

## Added this round
- [x] DONE  Decision certificate + verify.py; judge challenge; replay under any held release; quarter radar; rollback lists affected results; break-it panel (separate demo store); guided demo with reset; DEMO.md; LIMITATIONS.md
- [x] DONE  Docker image built and run; CI workflow written
- [ ] TEAM  Real data stays TEAM as instructed (MUE files, 2026Q4 OPH f1, DE-SynPUF); every result is on made-up data
