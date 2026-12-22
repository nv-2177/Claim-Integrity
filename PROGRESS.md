# Progress

## Phase 1: contracts and truth set (built, at gate)

Done: schemas, three made-up quarters, sets A and C, set B builder, decisions D-01..D-28.
No engine code exists, so no accuracy, speed or reload figure exists yet.

Gate needs:
- [ ] Approval of the decisions in DATA.md
- [ ] A teammate who will not write the engine reviews cases (`reviewer` column)
- [ ] PS3.txt
- [ ] CMS files in NCCI_DATA_DIR, then `python build_real_cases.py` and hand check

Open questions: D-03 (DME and PTP), D-13 (one-sided anatomic modifier), D-16 (chains).

Next: Phase 2 (ingestion and version store).

Commands: `python make_cases.py`, `python -m pytest -q`
