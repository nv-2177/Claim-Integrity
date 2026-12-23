# PRECEPT

A high-throughput claim rules engine for CMS NCCI PTP and MUE edits.
No rule goes live untested, and every decision can be replayed and explained.

**Status:** engine, stream, benchmark, hot reload, rule studio, sign-in with roles and a web UI work on
made-up data. Real CMS PTP files for 2027Q1 (and 2026Q4 practitioner) load and reconcile; MUE files and
DE-SynPUF claims were not available, so nothing has run end to end on real data. See GAPS.md. See [PROGRESS.md](PROGRESS.md) for measured results.

```
python -m pip install -r requirements.txt
python -m pytest -q
python ingest.py --sample --activate
python check.py --draft    # precision and recall (without --draft it fails until cases are reviewed and set B has run)
python bench.py            # 1,000,000-line benchmark, a few minutes
python bench.py --reload   # hot-reload proof, paced
python bench.py --reload --full-speed   # same, with no pacing, at least 20 reloads
python bench.py --rules 500             # 1M lines with 500 rules that passed the gates
python -m coverage run -m pytest -q && python -m coverage report   # 93% with bench.py included, fails under 90%
```

Run the service and the UI (made-up sample tables, one admin user):

```
export PRECEPT_STORE=$PWD/.local/store PRECEPT_INCOMING=$PWD/.local/incoming
python ingest.py --sample --store $PRECEPT_STORE --activate
PRECEPT_PASSWORD='a long password' python auth.py add alice author,approver,auditor --store $PRECEPT_STORE
python -m uvicorn app:create_app --factory      # then open http://127.0.0.1:8000/
```

Roles: author drafts, tests and simulates; approver approves, activates and loads releases; auditor reads the audit log.
Nobody can approve a rule they wrote. Use a TLS proxy in front; there is no TLS, MFA or password reset here.

Docker (written, **not built**: the Docker daemon was not running when this was prepared):
`docker build -t precept . && docker run -p 8000:8000 -v precept:/data -e PRECEPT_SAMPLE=1 -e PRECEPT_ADMIN_USER=alice -e PRECEPT_PASSWORD='a long password' precept`

Real CMS files (keep them outside the repository):

```
# <root>/<quarter>/ptp_pra, ptp_oph (*.txt, all parts of the quarter) and mue_pra, mue_oph, mue_dme (*.csv)
python ingest.py <root> --store <store> --activate
NCCI_DATA_DIR=<root> python build_real_cases.py     # set B, 20 PTP + 20 MUE cases, counts only
```
```

See [DATA.md](DATA.md) (sources and decisions), [REQUIREMENTS.md](REQUIREMENTS.md) and
[PROGRESS.md](PROGRESS.md). All codes in this repository are made up. No PHI.
