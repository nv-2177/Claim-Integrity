# PRECEPT

A high-throughput claim rules engine for CMS NCCI PTP and MUE edits.
No rule goes live untested, and every decision can be replayed and explained.

**Status: Phase 1 of 8.** The data contracts, decision log and test cases exist. There is
no engine yet, so there are no accuracy or performance results.

```
python -m pip install -r requirements.txt
python -m pytest -q
```

See [DATA.md](DATA.md) (sources and decisions), [REQUIREMENTS.md](REQUIREMENTS.md) and
[PROGRESS.md](PROGRESS.md). All codes in this repository are made up. No PHI.
