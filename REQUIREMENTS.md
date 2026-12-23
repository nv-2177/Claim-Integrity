# Requirements

Source: the project brief. **PS3.txt has not been received**, so nothing here is checked
against the official statement. Status: done, part, todo.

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
| 1,000,000 lines under 60 s (target 20 s) | bench.py, bench_results.json | run `python bench.py` | part: 12.1 s worst on made-up data |
| Hot reload, 0 lost or duplicated, pause < 100 ms | stream.py, store.py, app.py | test_reload_proof_and_worker_restart | done on made-up data |
| Rule studio: draft, version, conflicts, simulate, approve | rules.py, assistant.py | test_rules.py | todo (P6) |
| API: claims, results, releases, activate, rollback, health | app.py | test_api | part: rule and evidence endpoints in P6-P7; no authentication |
| UI screens | index.html, app.js, style.css | | todo (P7) |
| Advisory insights (optional) | insights.py | | todo (P7) |
| Release checks, coverage 90%+, Docker, docs | check.py, Dockerfile, README.md, AI_USE.md | | todo (P8) |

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
