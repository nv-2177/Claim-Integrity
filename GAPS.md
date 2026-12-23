# PRECEPT gap checklist

Source of truth: the official problem statement (PS3). Mark DONE only with a test or a
command that proves it. Status on 2026-12-23 comes from the builder's own summary.
Status: DONE, TODO, TEAM (needs a person or files).

## Edit accuracy (30%)
- [ ] TEAM  Real CMS PTP (PRA, OPH) and MUE (PRA, OPH, DME) files load: PTP 2027Q1 PRA+OPH and 2026Q4 PRA load and reconcile; **MUE files for every quarter and 2026Q4 OPH part f1 are missing**
- [ ] TEAM  40+ real-row cases, checked by hand (20 PTP cases built from real rows, 0 MUE cases; hand check not done)
- [ ] TEAM  All cases reviewed by someone who did not write the engine
- [ ] TEAM  Assumed rules confirmed by a coding expert or the organisers
- [x] DONE  Precision and recall by set, edit type, modifier indicator and MUE indicator (python check.py; 1.0 on 55 made-up cases of set A, author-written and not yet reviewed; set B needs real files)
- [x] DONE  PAY / DENY / NOT_EVALUABLE / QUARANTINED outcomes (D-38)
- [ ] TODO  reference.py rewritten in a fresh session without seeing engine.py

## Throughput (25%)
- [x] DONE  1M lines under 60 s on made-up data (3.87 s worst, rerun 2026-12-23, bench_results.json)
- [x] DONE  Same with 500 active custom rules on made-up data (warm 4.16 s, cold 4.29 s, rules_bench_results.json)
- [ ] TEAM  Same on full real tables, 5 cold and 5 warm, laptop specs stated
- [ ] TEAM  DE-SynPUF used as the claim stream; date mapping and synthetic fields documented

## Hot reload and temporal correctness (20%)
- [x] DONE  Quarter chosen by date of service; versions side by side
- [x] DONE  Paced reload proof, restart and persistence fixes (20 reloads, 0 lost, longest pause 10.4 ms)
- [x] DONE  Full-speed proof with at least 20 reloads (made-up data; 21 reloads, 0 lost, longest pause 9.0 ms)
- [x] DONE  Rollback lists the results affected by the bad release
- [ ] TEAM  Replay original against replacement (R1) table and list changed decisions

## Code quality and tests (15%)
- [x] DONE  Judge failures 1-15 fixed; 287 tests pass
- [x] DONE  Coverage 92% overall, 90% gate in .coveragerc. CI green on the last three runs (gh run list). Mutation tests beyond the five planted bugs: mutate.py, test_mutation_gaps.py, test_mutate.py; seed 7: 123/123 killed after fixes, 5 justified equivalents listed; seed 99 before fixes: 88.8% (sampled, not exhaustive)
- [x] DONE  Fresh clone passes (earlier round; not rerun after this round's changes). Docker image built and run with the API key; check.py exits 1 until cases are reviewed and set B runs
- [x] DONE  Pushed to origin/main; .coverage no longer tracked (git ls-files .coverage is empty)

## Rule editor (10%)
- [x] DONE  Plain-language authoring, with offline templates (LLM route only tested with a stand-in server)
- [x] DONE  Versions, history, rollback. side-by-side diff of two versions in the UI (test_proof.py diff tests; test_browser.py)
- [x] DONE  Duplicate, overlap, contradiction, shadowed, covered-by-CMS, each with a triggering claim
- [x] DONE  Impact simulation before go-live
- [x] DONE  Tests generated per rule; second-person approval (enforced by sign-in); shadow mode
- [ ] TEAM  A new user creates, tests and activates a rule within 3 minutes

## Common guidelines
- [x] DONE  Data sourcing, cleaning and validation documented (DATA.md)
- [x] DONE  AI_USE.md: confirmed models only
- [x] DONE  Every finding traceable to its source (certificate `sources`: table release, file name, sha256; verify.py checks them: test_a_certificate_names_the_source_file_of_every_table_release_it_used, test_a_certificate_with_a_missing_or_altered_source_is_rejected); shown as a lead, not an accusation (test_results_certificates_and_the_page_say_a_finding_is_a_lead). verify.py checks the hash is well formed, not that it matches the original CMS file
- [x] DONE  No real hospital names; no PHI; no CPT descriptions in tracked files (test_ps3.py: test_no_hospital_or_facility_name_is_tracked, test_no_tracked_file_holds_an_ssn_phone_number_or_email_address, test_no_code_descriptor_text_is_tracked, test_every_code_in_the_data_files_is_made_up, test_no_cms_or_spreadsheet_files_are_tracked). Pattern checks, not proof; git history was not scanned by this test

## Stand out (after the items above)
- [x] DONE  Decision certificate checked by a separate verify.py
- [x] DONE  Judge challenge: both engines side by side on a typed claim
- [x] DONE  Break-it panel: corrupt file, worker kill, mid-run reload, reconciliation
- [x] DONE  Time-travel replay and quarter change radar
- [x] DONE  UI: claim trace, rule studio, simulator, releases, evidence, command center
- [x] DONE  Five-minute demo script and limitations page
- [x] DONE  Say what already exists elsewhere; never claim to be first
- [ ] Optional  ML provider ranking, only if it beats a z-score baseline
## Open after this round
- TEAM  MUE CSVs (PRA, OPH, DME) for 2026Q4 and 2027Q1; 2026Q4 OPH PTP part f1; DE-SynPUF carrier/outpatient files (the folder is empty)
- TEAM  Real-data benchmark, both reload proofs and precision/recall (blocked by the MUE files)
- TEAM  Reviewer for gold_cases.csv (a teammate, later); push access
- DONE  UI driven in headless Chromium (test_browser.py); Docker image built and run. TODO  other browsers (Chromium only); no TLS/MFA in the service

## Added this round
- [x] DONE  Decision certificate + verify.py; judge challenge; replay under any held release; quarter radar; rollback lists affected results; break-it panel (separate demo store); guided demo with reset; DEMO.md; LIMITATIONS.md
- [x] DONE  Docker image built and run; CI workflow passes on GitHub; claim feed needs PRECEPT_API_KEY (test_auth.py test_claim_feed_*)
- [ ] TEAM  Real data stays TEAM as instructed (MUE files, 2026Q4 OPH f1, DE-SynPUF); every result is on made-up data

## PS3.txt check (2026-12-23)
Each PS3 sentence has a test in test_ps3.py (modifiers 59/XE/XS/XP/XU/25, rule ID and table version, date-of-service quarter, MUE indicators, data-fit documentation, AI disclosure, public/synthetic data, anonymity, leads not accusations). Still not met: DE-SynPUF as the real claim stream, real MUE tables, 40+ real-row cases (TEAM).
