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

Next: Phase 3 (reference engine, then fast engine).

Commands: `python make_cases.py`, `python -m pytest -q`, `python ingest.py --sample --activate`
