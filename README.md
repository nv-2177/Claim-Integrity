# PRECEPT

A high-throughput claim rules engine for CMS NCCI PTP and MUE edits.
No rule goes live untested, and every decision can be replayed and explained.

**Status: Phases 1 to 6 of 8 built.** Engine, stream, benchmark, hot reload and the rule
studio (API, no UI) work on made-up data. Real CMS tables and DE-SynPUF claims have not been used yet. See [PROGRESS.md](PROGRESS.md) for measured results.

```
python -m pip install -r requirements.txt
python -m pytest -q
python ingest.py --sample --activate
python check.py --draft    # precision and recall (without --draft it fails until cases are reviewed and set B has run)
python bench.py            # 1,000,000-line benchmark, a few minutes
python bench.py --reload   # hot-reload proof, paced
python bench.py --reload --full-speed   # same, with no pacing, at least 20 reloads
python bench.py --rules 500             # 1M lines with 500 rules that passed the gates
PRECEPT_STORE=<dir> python -m uvicorn app:create_app --factory   # API, localhost only (no authentication)
```

See [DATA.md](DATA.md) (sources and decisions), [REQUIREMENTS.md](REQUIREMENTS.md) and
[PROGRESS.md](PROGRESS.md). All codes in this repository are made up. No PHI.
