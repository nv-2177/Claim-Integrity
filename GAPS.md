# PRECEPT gap checklist

Source of truth: the official problem statement (PS3). Mark DONE only with a test or a
command that proves it. Status on 2026-12-23 comes from the builder's own summary.
Status: DONE, TODO, TEAM (needs a person or files).

## Edit accuracy (30%)
- [ ] TEAM  Real CMS files: loaded and reconciled with 0 refused rows: PTP 2027Q1 PRA and OPH, PTP 2026Q4 PRA, MUE 2027Q1 PRA, OPH and DME (DATA.md). **Missing: MUE for 2026Q4 and 2026Q4 OPH PTP part f1**, so 2026Q4 lines are NOT_EVALUABLE (NO_QUARTER)
- [ ] TEAM  Set B built from real rows for 2027Q1: 36 cases (16 PTP, 20 MUE; 20 PTP wanted, the deletion-date pool was too small), 68 lines; both engines 0 missed lines (python check.py with NCCI_DATA_DIR). Built by script, **not hand checked**
- [ ] TEAM  All cases reviewed by someone who did not write the engine: sample done by Dharani R V (37 cases) and Neveda V (50 cases); 55 cases signed, 335 not. **27 disputed, to be settled by the team (the reviewer's answer differs from the key, so either the key or the answer is wrong): A016 A017 A113 A140 A145 A150 A155 A167 A213 A221 A229 A231 A233 A239 A245 A251 A252 A253 A263 A285 A297 A313 A324 C010 C022 C026 C034**
- [ ] TEAM  Assumed rules confirmed by a coding expert or the organisers
- [x] DONE  Precision and recall by set, edit type, modifier indicator and MUE indicator (python check.py; 1.0 on 337 made-up cases of set A and 53 of set C, author-written and not yet reviewed; set B needs real files)
- [x] DONE  D-52: 59/XE/XP/XS/XU ignored on 77427, 92012-92014, 99201-99499 from 2024-06-04 (both engines, 98 tests in test_x_modifiers_on_em.py, 11 gold cases). **The CMS primary PDF has not been read by the team**
- [x] DONE  PAY / DENY / NOT_EVALUABLE / QUARANTINED outcomes (D-38)
- [x] DONE  reference.py rewritten from DATA.md and schemas.py (test_engine.py differential: 100,000 random lines, 0 disagreements; three disputed points decided and written into D-16, D-27, D-29)

## Throughput (25%)
- [x] DONE  1M lines under 60 s on made-up data (4.09 s worst, rerun 2026-12-23, bench_results.json)
- [x] DONE  Same with 500 active custom rules on made-up data (warm 4.41 s, cold 4.58 s, rules_bench_results.json)
- [x] DONE  Real 2027Q1 tables (PTP PRA 2,641,856 rows, PTP OPH 1,871,935, MUE 15,275 / 15,225 / 3,154) and 1,000,000 lines from DE-SynPUF carrier files: 5 cold worst 1.62 s, 5 warm worst 1.46 s, peak 1,542 MB, 10-core 16 GB arm64 laptop (bench_real_results.json). 5,584 lines checked against the reference, 0 disagreements
- [ ] TEAM  DE-SynPUF carrier 1A and 1B are the claim stream (dates, modifiers and units synthetic, D-30, D-31). **The outpatient file is missing**, so the stream has no outpatient claims; DME lines are 2% copies (D-32)

- [x] DONE  Whole path timed: CSV in, table load, explanations, process start: 5.99 s worst of 3, made-up data, 4-core Linux server (bench_full_path_results.json)
- [x] DONE  Through POST /claims/stream, one client: 47.9 s worst of 3 (46.0, 47.3, 47.9) on the same server; it was 67.1 s the same day before the fix, 75.9 s when first recorded (bench_api_results.json; 0 lost, 0 duplicated, 0 differences from a direct run)
- [x] DONE  The same API run on a laptop (Apple M3 Pro, 11 cores, 18 GB, on battery, other programs open): 20.63 s worst of 3 (20.06, 20.19, 20.63), 0 HTTP errors, 0 lost, 0 duplicated, 0 differences from a direct run
- [x] DONE  `python bench.py --new-quarter` on that laptop, one run, made-up data: 4,827,000 rows loaded in 2.22 s while 1,000,000 lines ran (29.91 s, paced), 0 lost, 0 duplicated, 0 wrong-quarter edits, 0 of 147,621 earlier lines changed, longest pause 5.1 ms

## Hot reload and temporal correctness (20%)
- [x] DONE  Quarter chosen by date of service; versions side by side
- [x] DONE  Paced reload proof, restart and persistence fixes (made-up data: 20 reloads, 0 lost, longest pause 8.8 ms; real 2027Q1 tables and carrier claims: 20 reloads, 0 lost, longest pause 7.7 ms)
- [x] DONE  Full-speed proof with at least 20 reloads (made-up data: 21 reloads, 0 lost, longest pause 9.4 ms; real: 20 reloads in 7 passes, 0 lost, longest pause 5.3 ms)
- [x] DONE  Rollback lists the results affected by the bad release
- [x] DONE  Replay claims under an original and a replacement (R1) release and list the changed decisions: `POST /replay/releases`, both engines, Proof tab, made-up data (test_proof.py `test_release_replay_*`, test_browser.py; D-53)

- [x] DONE  **A new quarter**, held by nobody at the start, loads while lines run (made-up 2027Q2: 1,000,000 lines, 0 lost, 0 duplicated, 0 wrong-quarter edits, 0 of 225,534 earlier results changed; new_quarter_results.json, test_new_quarter.py). The two proofs above only swap releases of 2027Q1
- [ ] TEAM  The same with two real quarters (needs 2026Q4 MUE and OPH PTP f1, or a later quarter)

## Code quality and tests (15%)
- [x] DONE  Judge failures 1-15 fixed; 499 tests pass, coverage 93% (2026-12-24)
- [x] DONE  Coverage 92% overall, 90% gate in .coveragerc. CI green on the last three runs (gh run list). Mutation tests beyond the five planted bugs: mutate.py, test_mutation_gaps.py, test_mutate.py; seed 7: 123/123 killed after fixes, 5 justified equivalents listed; seed 99 before fixes: 88.8% (sampled, not exhaustive)
- [x] DONE  Fresh clone passes on Linux with Python 3.14, following the README (454 tests, 0 skipped, service, new-quarter load, certificate). Docker is built and started by CI, not on this machine; check.py exits 1 until cases are reviewed and set B runs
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
- TEAM  MUE CSVs (PRA, OPH, DME) for 2026Q4; 2026Q4 OPH PTP part f1; the DE-SynPUF outpatient file (carrier 1A and 1B are held)
- DONE  Real-data benchmark and both reload proofs ran on 2027Q1 real tables and carrier claims (reload_real_results.json: 20 reloads, 0 lost, longest pause 7.7 ms; reload_real_full_speed_results.json: 20 reloads during 7 passes, 0 lost, longest pause 5.3 ms). Set B precision and recall are 1.0 on 31 expected edits
- TEAM  Reviewer for gold_cases.csv (a teammate, later); push access
- DONE  UI driven in headless Chromium (test_browser.py); Docker image built and run. TODO  other browsers (Chromium only); no TLS/MFA in the service

## Added this round
- [x] DONE  Decision certificate + verify.py; judge challenge; replay under any held release; quarter radar; rollback lists affected results; break-it panel (separate demo store); guided demo with reset; DEMO.md; LIMITATIONS.md
- [x] DONE  Docker image built and run; CI workflow passes on GitHub; claim feed needs PRECEPT_API_KEY (test_auth.py test_claim_feed_*)
- [ ] TEAM  Deploy: render.yaml is ready (test_deploy.py, CI runs the image on PORT=10000); someone with a Render account must create the Blueprint
- [ ] TEAM  Real data covers 2027Q1 only; 2026Q4 is missing MUE and OPH, and there is no outpatient claim file

## PS3.txt check (2026-12-23)
Each PS3 sentence has a test in test_ps3.py (modifiers 59/XE/XS/XP/XU/25, rule ID and table version, date-of-service quarter, MUE indicators, data-fit documentation, AI disclosure, public/synthetic data, anonymity, leads not accusations). Still not met: outpatient DE-SynPUF claims, a second complete real quarter, 40+ real-row cases (36 exist, not hand checked) (TEAM).
