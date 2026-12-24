# Requirements

Source: PS3.txt (the authority) and the project brief. Status: done, part, todo.
The line-by-line check of PS3.txt is at the end of this file.

| Requirement | File | Test | Status |
|---|---|---|---|
| Typed schemas | schemas.py | test_engine.py | done |
| Decision log with sources | DATA.md | test_every_decision_cited_by_a_case_is_documented | part: D-03, 13, 16, 18, 28 decided; rest proposed |
| Set A, 200+ synthetic cases | make_cases.py, gold_cases.csv | test_set_sizes | part: 337 cases; sample reviewed by two teammates (55 cases signed, 27 disputed, the rest unreviewed) |
| Set B, 40+ real-row cases | build_real_cases.py | test_set_b_builder_on_made_up_files | part: 36 cases built from real 2027Q1 rows, not hand checked |
| Set C, 50+ adversarial cases | make_cases.py, gold_cases.csv | test_set_sizes | part: 53 cases; sample partly reviewed (see Set A) |
| Strict ingestion, whole-file refusal | ingest.py | test_reload.py | done: real 2027Q1 PTP and MUE and 2026Q4 PTP practitioner load with 0 refused rows; 2026Q4 outpatient f1 and MUE missing |
| Version store, releases, hash-chained audit | store.py | test_reload.py | done |
| Reference engine | reference.py | test_engine.py | done |
| Vectorised PTP and MUE engine | engine.py | test_engine.py | done |
| Precision and recall by set, type, indicator | check.py | test_gold_precision_and_recall | part: set B scores 1.0 on 31 expected edits but is not hand checked; sets A and C partly reviewed |
| Claim stream from DE-SynPUF | claims.py | test_reload.py | part: carrier samples 1A and 1B run; the outpatient file is missing |
| Late lines produce versioned adjustments | stream.py | test_late_line_emits_a_superseding_adjustment | done: history and versions are kept in claims.db (ledger.py) |
| 1,000,000 lines under 60 s (target 20 s) | bench.py, bench_results.json | run `python bench.py` | done: real 2027Q1 tables worst 1.62 s cold, 1.46 s warm; made-up tables 4.09 s worst (Apple arm, 10 cores, 16 GB) |
| 1,000,000 lines with 500 gated custom rules | bench.py --rules 500, rules_bench_results.json | test_benchmark_rules_are_valid_distinct_and_pass_the_duplicate_gate | done on made-up data: 4.58 s worst (cold), 0 disagreements |
| Hot reload, 0 lost or duplicated, pause < 100 ms | stream.py, store.py, app.py | test_reload_proof_and_worker_restart | done on made-up data and on real 2027Q1 tables (20 reloads, 0 lost) |
| Rule studio: rules as data, versions, history, rollback, lifecycle gates | rules.py, rulebook.py, store.py | test_rules.py | done (D-39 to D-48) |
| Rule studio: plain-language drafting, LLM plus offline templates | assistant.py | test_offline_templates_*, test_drafts_round_trip_*, test_llm_* | part: LLM route tested with a stand-in server only |
| Rule studio: duplicate, overlap, contradiction, shadowed, CMS-covered findings with an example | rules.py | test_rules.py (detection tests) | done |
| Rule studio: generated boundary tests, old-vs-new simulation | rules.py, rulebook.py | test_rules.py (5 planted-bug mutations, simulation) | done |
| Custom rules in both engines | engine_rules.py, reference.py | engine-vs-reference fuzz in test_rules.py | done |
| API: claims, results, releases, activate, rollback, health, rules, audit | app.py | test_fixes.py, test_rules_api.py, test_auth.py | done; sign-in and roles (D-49); the claim feed needs PRECEPT_API_KEY or a signed-in user |
| UI screens, laid out by PS3's five criteria | ui/, scorecard.py | test_ui.py, test_browser.py, test_frontend.py, test_scorecard.py | done: driven in headless Chromium; the claim map is checked against sample_mue.csv |
| Load a quarter nobody held while claims run | bench.py --new-quarter, app.py, ui/ | test_new_quarter.py, test_frontend.py | done on made-up data |
| Whole-path and HTTP timing | bench.py --full-path, --api | test_bench_extra.py | done: 5.99 s; HTTP 47.9 s worst of 3 |
| Deployment | Dockerfile, docker-entrypoint.sh, render.yaml | test_deploy.py, CI docker job | done: a copy runs on Render on made-up data |
| Proof: decision certificate and separate verifier | proof.py, verify.py | test_proof.py (one-byte-change and forgery tests) | done (D-50) |
| Proof: judge challenge, replay, quarter radar, rollback impact, break-it | proof.py, app.py, ui/ | test_proof.py, test_browser.py | done (D-51) |
| Guided demo with reset, demo script, limitations page | ui/app.js, DEMO.md, LIMITATIONS.md | test_browser.py, test_ui.py | done |
| Advisory insights (optional) | insights.py | | todo (P7) |
| Release checks, coverage 90%+, Docker, docs | check.py, Dockerfile, README.md, AI_USE.md, .coveragerc | `coverage report` | done: 93% coverage; Docker image built and run; CI runs on GitHub; check.py fails until cases are reviewed and set B runs |

## Gaps and contradictions found in the brief

1. PS3.txt was missing from the folder at the start; it is in the repository now and read (see the table below).
2. The brief's chain example (A denies B, B denies C) is now decided the other way: a
   denied B cannot deny C (D-16). That can leave loops undecided, so D-29 flags them.
3. The CMS FAQ denies day-level MUE units "on the current claim"; we follow the policy
   manual (D-18).
4. The brief marks only MAI 3 as appealable; we mark MAI 1 and 3, per the manual (D-28).
5. The brief's modifier list does not say that 24, 25, 27 and 57 belong on E/M lines (D-12).
6. The file list has no home for schemas or case builders, so `schemas.py`,
   `make_cases.py`, `build_real_cases.py` and `stream.py` were added.

## PS3.txt, line by line

Lines are numbered as in PS3.txt. Met means built and run; where real data was run, the row says so.

| Lines | Requirement | Status | Where |
|---|---|---|---|
| 15-17 | Smart rule editor: plain language, versioning, conflict and duplicate detection, impact simulation | Met in the API, library and UI (UI driven in headless Chromium; replay under two releases added). Form, JSON and words are one draft. LLM route never run against the real service | assistant.py, rules.py, rulebook.py, app.py |
| 18-19 | Engine loads PTP and MUE, returns edits with rule ID and table version | Met | engine.py, test_engine.py |
| 20-21 | Several table versions side by side, picked by date of service | Met on made-up data (2, 3 and 4 quarters). Real data: 2027Q1 only | store.py, engine.py, test_new_quarter.py |
| 22, 35-36 | Load a **new quarter** while claims run, no downtime, no dropped claims | Met on made-up data: 2027Q2 (4,827,000 rows) loaded in 5.5 s while 1,000,000 lines ran; 36 batches finished during the load, 0 lost, 0 duplicated, 0 edits from a wrong quarter, 0 of 225,534 earlier results changed, longest pause 3.3 ms. Not done with two real quarters | bench.py --new-quarter, new_quarter_results.json |
| 22, 35-36 | Replacement releases of a held quarter | Met on made-up data (20 reloads, longest pause 8.8 ms paced; 21 reloads, 9.4 ms full speed) and on real 2027Q1 tables (20 reloads, 0 lost, 7.7 ms paced, 5.3 ms full speed) | bench.py --reload |
| 23-24 | Team-built test set, precision and recall | Part: sets A and C score 1.0000; **set B (36 real-row cases) scores 1.0 but is not hand checked; a sample of the cases is reviewed (55 signed, 27 disputed)** | check.py, gold_cases.csv |
| 26-29 | Read CMS PTP and MUE files | **Part**: real PTP (2027Q1 PRA and OPH, 2026Q4 PRA) and MUE (2027Q1 PRA, OPH, DME) load. **MUE 2026Q4 and 2026Q4 OPH part f1 are missing** | ingest.py |
| 30 | DE-SynPUF as the claim stream | **Part**: carrier samples 1A and 1B are the stream (1,000,000 lines run); **the outpatient file is missing** | claims.py |
| 32 | 1M lines under 60 s | Met: real tables 1.62 s worst; made-up tables 4.09 s, 4.58 s with 500 rules (table load included, Parquet in). CSV in with explanations: 5.99 s on a 4-core server. Through the web API: 47.9 s worst of 3 on that server | bench.py |
| 33-34 | Q1 claim uses Q1 tables after Q3 is loaded | Met | test_engine.py, test_new_quarter.py, both reload proofs (0 wrong-quarter edits) |
| 37-38 | Modifier bypass by indicator | Met on made-up and sample data; real E/M and modifier lists not checked against real files | engine.py, D-06 to D-13 |
| 39-41 | Map DE-SynPUF dates to quarters, add synthetic fields, document both | **Part**: mapping and fields (claims.py, DATA.md) run on the real carrier samples; outpatient not run | claims.py, DATA.md |
| 42-43 | MUE adjudication indicator | Met | D-18, D-28 |
| 46-58 | Evaluation criteria | Accuracy: part (above). Throughput: met. Reload: met. Code quality: 496 tests pass, coverage 93%. Rule editor: met | |
| 61-62 | Public or synthetic data only, no PHI | Met: every code in the repo is made up | |
| 63-65 | Document sourcing and validation | Part: DATA.md documents sourcing, cleaning and validation and the real-data run; two quarters of MUE and the outpatient claim file are missing | DATA.md |
| 66-67 | Reproducible README | Fresh clone passes on Linux with Python 3.14, following the README (454 tests, 0 skipped, service, new-quarter load, certificate). Docker is built and started by CI, not on this machine | README.md |
| 68-69 | Disclose AI use | Met: AI_USE.md lists confirmed models only; earlier-session model not recorded | AI_USE.md |
| 70-71 | Responsible presentation | Nothing to show: the real tables and claims are public CMS files and synthetic claims; no payer or hospital is named | |
