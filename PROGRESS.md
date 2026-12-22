# Progress

## Phase 1: contracts and truth set (built; cases NOT approved)

326 synthetic (A) and 53 adversarial (C) cases. Set B needs CMS files.

## Phase 2: ingestion and version store (built, at gate)

`python ingest.py --sample --activate` loads 15 made-up releases, all counts reconcile.
A corrupt file is refused. A made-up 2.4M-row PTP table ingested in 1.5 s on the dev
laptop (ingestion only, not the claim benchmark).

Gate still open:
- [ ] Loads **real** CMS files (none received yet)

Due before the Phase 3 gate:
- [ ] A teammate who will not write the engine reviews the cases (`reviewer` column)
- [ ] CMS files in NCCI_DATA_DIR, `python ingest.py`, `python build_real_cases.py`, hand check

Also open: PS3.txt; D-29 (loops) and the D-13 LT+RT reading are our assumptions.

## Phase 3: two engines (PARTIAL)

`python check.py`: precision and recall 1.0000 on set A (280 expected edits) and set C (55),
for every edit type and indicator. The engines agree on 120,000+ random lines. Four
deliberately broken rules are each caught. The reference engine exposed **three wrong
expectations in set A**, corrected against DATA.md.
Not passed: set B (needs CMS files) and teammate review of the cases.

## Phase 4: claim stream and speed (PARTIAL)

`python bench.py`, made-up data, 12-core laptop, 15.7 GB RAM (`bench_results.json`):
1,000,000 lines end to end, worst of 5 cold and 5 warm runs **12.1 s** (limit 60, target 20);
peak memory 1.8 GB; 0 disagreements with the reference engine on 12,049 lines of the output.
Tables: 2.4M made-up PTP rows per table and quarter. No custom rules yet.
Not passed: DE-SynPUF files not received; real CMS tables not used.

## Phase 5: hot reload (PASSED on made-up data)

`python bench.py --reload` (`reload_results.json`): 1,000,000 lines, 20 reloads of a 2.4M-row
table during the run plus a corrupt file. 0 lost, 0 duplicated, 0 unaccounted, no batch on
two snapshots, no edit from the wrong quarter. Longest processing pause 37 ms; longest
interpreter stall 55 ms; batch time median 125 ms, worst 326 ms. Lines arrive at a fixed
rate (200 batches, one per 0.75 s), because one reload takes up to 11 s.
Killing the worker after 25 of 100 batches and restarting: the other 75 are done, none twice.
Full-size test: `PRECEPT_FULL=1 python -m pytest test_reload.py -k proof`.

## Waiting on the team

- Real CMS files (2026 Q4, 2027 Q1), DE-SynPUF carrier and outpatient files, PS3.txt
- Teammate review of `gold_cases.csv`
- Confirm D-29 (loops) and the D-13 LT+RT reading

Stopped after Phase 5, as instructed. Next: Phase 6 (rule studio).
