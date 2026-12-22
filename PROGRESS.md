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
for every edit type and indicator. Reference and fast engine agree on 120,000+ random lines.
Four deliberately broken rules are each caught.

While building, the reference engine showed **three wrong expectations in set A** (bypass
and eligibility cases). They were corrected against DATA.md.

Not passed: set B (needs CMS files) and teammate review of the cases.

Commands: `python make_cases.py`, `python -m pytest -q`, `python ingest.py --sample --activate`
