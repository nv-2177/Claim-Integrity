# AI use

| Tool | Where | How checked | Traces to |
|---|---|---|---|
| Claude Code (Claude Sonnet 5.6) | Phase 2: ingest.py, store.py, their tests | Automated tests on made-up files. **No human review yet** | DATA.md; CMS MLN901346 column order |
| Claude Code (Claude Sonnet 5.6) | Phase 1: schemas, case generator, set B builder, tests, documents, CMS source lookup | Automated consistency tests. **No human review yet** | Sources listed in DATA.md; project brief |

Expected outcomes in `gold_cases.csv` were written by the AI from the decisions in
DATA.md. They are not independent evidence until a teammate reviews them.
No CMS table or claim data was sent to any model.
