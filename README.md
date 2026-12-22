# PRECEPT

A high-throughput claim rules engine for CMS NCCI PTP and MUE edits.
No rule goes live untested, and every decision can be replayed and explained.

**Status: Phase 2 of 8.** Test cases, table ingestion and versioning exist. There is no
edit engine yet, so there are no accuracy or claim-throughput results.

```
python -m pip install -r requirements.txt
python -m pytest -q
python ingest.py --sample --activate
```

See [DATA.md](DATA.md) (sources and decisions), [REQUIREMENTS.md](REQUIREMENTS.md) and
[PROGRESS.md](PROGRESS.md). All codes in this repository are made up. No PHI.
