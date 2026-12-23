# AI use

Only models that were actually used are listed. A model name that could not be confirmed is not listed.

| Tool | Where | How checked | Traces to |
|---|---|---|---|
| Claude Code, Claude Sonnet 5.5 (`claude-sonnet-5-5`, confirmed for the sessions that did the hostile-judge fixes, rule studio, benchmarks, authentication and UI) | test_fixes.py, ledger.py, rules.py, engine_rules.py, rulebook.py, assistant.py, app.py, bench.py and their tests, plus fixes to the files below | Automated tests (differential, property, mutation), commands run and their output kept in PROGRESS.md. **No human review yet** | DATA.md, PS3.txt |
| Claude Code, earlier sessions (Phases 1-5: schemas, case generator, ingest.py, store.py, reference.py, engine.py, stream.py, claims.py, check.py). **Model name not recorded**; an earlier version of this file said "Sonnet 5.6", which could not be confirmed and was removed | | Differential and property tests on made-up data. **No human review yet.** Both engines were written by the same AI from DATA.md, so their agreement does not rule out a shared misreading | DATA.md; CMS MLN901346 column order |
| Anthropic Messages API, model named by `PRECEPT_MODEL` (default `claude-sonnet-5-5`), only when `ANTHROPIC_API_KEY` is set | assistant.py: turns an author's sentence into a draft rule | A person reads the draft; the answer is validated and cannot pay. **Never run against the real service**: tests use a stand-in server | DATA.md D-45, D-46 |

Expected outcomes in `gold_cases.csv` were written by the AI from the decisions in DATA.md.
They are not independent evidence until a teammate reviews them (planned; not done).
No CMS table, claim data or code description was sent to any model. The real CMS files were
read by local scripts only, and only header rows and counts were looked at.
