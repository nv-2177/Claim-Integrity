# AI use

Only models that were actually used are listed. A model name that could not be confirmed is not listed.

| Tool | Where | How checked | Traces to |
|---|---|---|---|
| Claude Code, Claude Sonnet 5.5 (`claude-sonnet-5-5`, confirmed for the sessions that did the hostile-judge fixes, rule studio, benchmarks, authentication and UI) | test_fixes.py, ledger.py, rules.py, engine_rules.py, rulebook.py, assistant.py, app.py, bench.py and their tests, plus fixes to the files below | Automated tests (differential, property, mutation), commands run and their output kept in PROGRESS.md. **No human code review.** A teammate sample review of the test cases exists (below) | DATA.md, PS3.txt |
| Claude Code, earlier sessions (Phases 1-5: schemas, case generator, ingest.py, store.py, reference.py, engine.py, stream.py, claims.py, check.py). **Model name not recorded**; an earlier version of this file said "Sonnet 5.6", which could not be confirmed and was removed | | Differential and property tests on made-up data. **No human code review.** Both engines were written by the same AI from DATA.md, so their agreement does not rule out a shared misreading | DATA.md; CMS MLN901346 column order |
| Claude Code, Claude Sonnet 5.5 (`claude-sonnet-5-5`), session of 2026-12-23 | reference.py (rewritten from DATA.md and schemas.py without opening engine.py, engine_rules.py or the old reference.py), D-16, D-27, D-29 and D-52 changes in both engines, claims.py and bench.py real-data mode, check.py set B scoring, build_real_cases.py, release replay (proof.py, app.py, UI), documentation | Differential test (100,000 lines), tests written before the fixes, real-data runs whose counts and timings are in DATA.md; CMS text for D-52 came from a web-search extract and **the primary PDF has not been read by the team** | DATA.md, PS3.txt, human review/ |
| Claude Code, later session of 2026-12-23 (model named in the `Co-Authored-By` line of its commits) | New-quarter proof, whole-path and HTTP timing (bench.py), scorecard.py, the page (ui/), Render and start-script changes, and their tests, documentation | Tests written before the code, the full suite, a fresh clone and CI. **No human code review** | PS3.txt, the result files named in README.md |
| A Claude chat (claude.ai; model name not recorded) | An AI review of the repository, which found the D-52 bug (59/XE/XP/XS/XU on E/M-type codes), and writing the prompts given to Claude Code | The finding was turned into DENY tests and checked by running them; the CMS source it points to was not read by the team | DATA.md D-52 |
| Anthropic Messages API, model named by `PRECEPT_MODEL` (default `claude-sonnet-5-5`), only when `ANTHROPIC_API_KEY` is set | assistant.py: turns an author's sentence into a draft rule | A person reads the draft; the answer is validated and cannot pay. **Never run against the real service**: tests use a stand-in server | DATA.md D-45, D-46 |

Expected outcomes in `gold_cases.csv` were written by the AI from the decisions in DATA.md.
Two teammates, Dharani R V and Neveda V, each reviewed a sample (`human review/`): 55 cases (110 lines) where the
reviewer agreed with the key carry their name; 27 cases are disputed and unsigned; 947 of the 1,057 lines have no
human reviewer. The expected outcomes are not independent evidence beyond that sample.
No CMS table, claim data or code description was sent to any model by this repository's tools. The real CMS and DE-SynPUF files were
read by local scripts only, and only header rows and counts were looked at.
