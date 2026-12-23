# Requirements

Source: PS3.txt (the authority) and the project brief. Status: done, part, todo.
The line-by-line check of PS3.txt is at the end of this file.

| Requirement | File | Test | Status |
|---|---|---|---|
| Typed schemas | schemas.py | test_engine.py | done |
| Decision log with sources | DATA.md | test_every_decision_cited_by_a_case_is_documented | part: D-03, 13, 16, 18, 28 decided; rest proposed |
| Set A, 200+ synthetic cases | make_cases.py, gold_cases.csv | test_set_sizes | part: **not approved**, teammate review due before Phase 3 gate |
| Set B, 40+ real-row cases | build_real_cases.py | test_set_b_builder_on_made_up_files | part: needs CMS files |
| Set C, 50+ adversarial cases | make_cases.py, gold_cases.csv | test_set_sizes | part: awaiting human review |
| Strict ingestion, whole-file refusal | ingest.py | test_reload.py | part: made-up files only, real files needed |
| Version store, releases, hash-chained audit | store.py | test_reload.py | done |
| Reference engine | reference.py | test_engine.py | done |
| Vectorised PTP and MUE engine | engine.py | test_engine.py | done |
| Precision and recall by set, type, indicator | check.py | test_gold_precision_and_recall | part: set B not run, cases unapproved |
| Claim stream from DE-SynPUF | claims.py | test_reload.py | part: files not received |
| Late lines produce versioned adjustments | stream.py | test_late_line_emits_a_superseding_adjustment | done: history and versions are kept in claims.db (ledger.py) |
| 1,000,000 lines under 60 s (target 20 s) | bench.py, bench_results.json | run `python bench.py` | part: 3.70 s worst on made-up data (Apple arm, 10 cores) |
| 1,000,000 lines with 500 gated custom rules | bench.py --rules 500, rules_bench_results.json | test_benchmark_rules_are_valid_distinct_and_pass_the_duplicate_gate | done on made-up data: 4.01 s worst, 0 disagreements |
| Hot reload, 0 lost or duplicated, pause < 100 ms | stream.py, store.py, app.py | test_reload_proof_and_worker_restart | done on made-up data |
| Rule studio: rules as data, versions, history, rollback, lifecycle gates | rules.py, rulebook.py, store.py | test_rules.py | done (D-39 to D-48) |
| Rule studio: plain-language drafting, LLM plus offline templates | assistant.py | test_offline_templates_*, test_drafts_round_trip_*, test_llm_* | part: LLM route tested with a stand-in server only |
| Rule studio: duplicate, overlap, contradiction, shadowed, CMS-covered findings with an example | rules.py | test_rules.py (detection tests) | done |
| Rule studio: generated boundary tests, old-vs-new simulation | rules.py, rulebook.py | test_rules.py (5 planted-bug mutations, simulation) | done |
| Custom rules in both engines | engine_rules.py, reference.py | engine-vs-reference fuzz in test_rules.py | done |
| API: claims, results, releases, activate, rollback, health, rules, audit | app.py | test_fixes.py, test_rules_api.py, test_auth.py | done; sign-in and roles (D-49); the claim feed itself is open |
| UI screens | ui/ | test_ui.py, test_browser.py | done: every control driven in headless Chromium |
| Proof: decision certificate and separate verifier | proof.py, verify.py | test_proof.py (one-byte-change and forgery tests) | done (D-50) |
| Proof: judge challenge, replay, quarter radar, rollback impact, break-it | proof.py, app.py, ui/ | test_proof.py, test_browser.py | done (D-51) |
| Guided demo with reset, demo script, limitations page | ui/app.js, DEMO.md, LIMITATIONS.md | test_browser.py, test_ui.py | done |
| Advisory insights (optional) | insights.py | | todo (P7) |
| Release checks, coverage 90%+, Docker, docs | check.py, Dockerfile, README.md, AI_USE.md, .coveragerc | `coverage report` | done: 92% coverage; Docker image built and run; CI written, not yet run on GitHub; check.py fails until cases are reviewed and set B runs |

## Gaps and contradictions found in the brief

1. PS3.txt is not in the folder.
2. The brief's chain example (A denies B, B denies C) is now decided the other way: a
   denied B cannot deny C (D-16). That can leave loops undecided, so D-29 flags them.
3. The CMS FAQ denies day-level MUE units "on the current claim"; we follow the policy
   manual (D-18).
4. The brief marks only MAI 3 as appealable; we mark MAI 1 and 3, per the manual (D-28).
5. The brief's modifier list does not say that 24, 25, 27 and 57 belong on E/M lines (D-12).
6. The file list has no home for schemas or case builders, so `schemas.py`,
   `make_cases.py`, `build_real_cases.py` and `stream.py` were added.

## PS3.txt, line by line

Lines are numbered as in PS3.txt. Met means built and run on made-up data only.

| Lines | Requirement | Status | Where |
|---|---|---|---|
| 15-17 | Smart rule editor: plain language, versioning, conflict and duplicate detection, impact simulation | Met in the API, library and UI (UI not driven in a browser). LLM route never run against the real service | assistant.py, rules.py, rulebook.py, app.py |
| 18-19 | Engine loads PTP and MUE, returns edits with rule ID and table version | Met | engine.py, test_engine.py |
| 20-21 | Several table versions side by side, picked by date of service | Met | store.py, engine.py |
| 22, 35-36 | Hot reload with no downtime or dropped claims | Met on made-up data: 20 reloads, 0 lost, longest pause 9.4 ms paced, 8.4 ms full speed | bench.py --reload |
| 23-24 | Team-built test set, precision and recall | Part: sets A and C score 1.0000; **set B needs real CMS files; cases have no reviewer** | check.py, gold_cases.csv |
| 26-29 | Read CMS PTP and MUE files | **Part**: real PTP loads (2027Q1 PRA and OPH, 2026Q4 PRA). **No MUE files received; 2026Q4 OPH part f1 missing** | ingest.py |
| 30 | DE-SynPUF as the claim stream | **Not met**: no DE-SynPUF files received; the reader exists and is tested on made-up rows | claims.py |
| 32 | 1M lines under 60 s | Met: 3.70 s worst; 4.01 s with 500 rules | bench.py |
| 33-34 | Q1 claim uses Q1 tables after Q3 is loaded | Met | test_engine.py, reload proof (0 wrong-quarter edits) |
| 37-38 | Modifier bypass by indicator | Met on made-up and sample data; real E/M and modifier lists not checked against real files | engine.py, D-06 to D-13 |
| 39-41 | Map DE-SynPUF dates to quarters, add synthetic fields, document both | **Part**: mapping and fields are in claims.py and DATA.md, but never run on real DE-SynPUF | claims.py, DATA.md |
| 42-43 | MUE adjudication indicator | Met | D-18, D-28 |
| 46-58 | Evaluation criteria | Accuracy: part (above). Throughput: met. Reload: met. Code quality: 191 tests pass, **coverage not measured**. Rule editor: met except UI | |
| 61-62 | Public or synthetic data only, no PHI | Met: every code in the repo is made up | |
| 63-65 | Document sourcing and validation | Part: DATA.md; real sourcing not done | DATA.md |
| 66-67 | Reproducible README | Met on a fresh clone (207 tests pass, service and sign-in run). Dockerfile written, **not built** | README.md |
| 68-69 | Disclose AI use | Met: AI_USE.md lists confirmed models only; earlier-session model not recorded | AI_USE.md |
| 70-71 | Responsible presentation | Nothing to show: no real payer or hospital data | |
