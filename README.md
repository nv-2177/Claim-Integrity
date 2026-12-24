# PRECEPT

A high-throughput claim rules engine for CMS NCCI PTP and MUE edits, with a rule studio, sign-in,
a web UI, and proof tools: every decision can be replayed, explained, and checked by a separate verifier.

**Status.** Real CMS tables for 2027Q1 (PTP practitioner and outpatient, MUE practitioner, outpatient and DME) and
PTP practitioner 2026Q4 load and reconcile, and the engines have run on 2027Q1 tables with DE-SynPUF carrier claims
(measured in [DATA.md](DATA.md)). MUE for 2026Q4, OPH PTP 2026Q4 part f1 and the DE-SynPUF outpatient file were not
available, and all other tests and demos use **made-up data**, including the load of a new quarter while lines run. Read [LIMITATIONS.md](LIMITATIONS.md) before trusting any number. Measured results:
[PROGRESS.md](PROGRESS.md). Open items: [GAPS.md](GAPS.md). Five-minute walkthrough: [DEMO.md](DEMO.md).

## What already exists elsewhere

This is not a claim to be first or better. CMS publishes the NCCI PTP and MUE files and a policy manual, and its
own claim systems apply them. Commercial claim-editing products and general business-rule engines (Drools is one
open-source example) already let payers write, version and test rules. I did not survey them, and nothing here is
a comparison. What this project tries to add, and you can check against its tests, is narrower: a date-of-service
table version in every edit, rules that can only add scrutiny to CMS edits, approval and generated tests as gates, and
decisions that carry a certificate a separate script can check. Whether that is useful is for you to judge.

## Run the tests (Python 3.14)

```
git clone https://github.com/nv-2177/claim-integrity.git && cd claim-integrity
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m playwright install chromium          # only for the browser tests; without it they skip (or set PRECEPT_CHROMIUM=<path to a Chromium>)
python -m coverage run -m pytest -q -p no:cacheprovider && python -m coverage report   # fails under 90%
python check.py --draft     # precision/recall; without --draft it exits 1 until the cases are reviewed and set B has run
```

## Benchmarks (made-up tables unless marked, a few minutes each)

```
python bench.py                          # 1,000,000 lines, 5 cold and 5 warm runs, must finish under 60 s
python bench.py --rules 500              # same with 500 custom rules that went through the gates
python bench.py --new-quarter            # loads 2027Q2, held by nobody, while lines of two other quarters run
python bench.py --full-path --runs 3     # CSV input, table load and explanations inside the clock
python bench.py --api                    # the same 1,000,000 lines through POST /claims/stream
python bench.py --reload                 # replacement releases of a held quarter, paced, 20 reloads
python bench.py --reload --full-speed    # no pacing, at least 20 reloads
# real tables and DE-SynPUF carrier claims (paths outside the repository; results in DATA.md):
python bench.py --work <dir> --out bench_real_results.json --real-carrier <carrier1.csv> --real-carrier <carrier2.csv>
python bench.py --reload [--full-speed] --real-store <store> --real-claims <dir>/claims-1000000.parquet --out reload_real_results.json
```

What the clock covers, worst run of each (1,000,000 lines):

| Run | Inside the clock | Time | Machine |
|---|---|---|---|
| Real 2027Q1 tables | table load, Parquet in, decisions, results written | 1.62 s | Apple arm laptop, 10 cores |
| Made-up tables | the same | 4.09 s | the same laptop |
| `--full-path`, made-up | process start, table load, CSV in, decisions, one explanation per edit, results | 5.99 s | 4-core Linux server |
| `--api`, made-up | JSON both ways, HTTP, validation, decisions, durable ledger, explanations; one client | 47.9 s, worst of 3 | 4-core Linux server |
| `--api`, made-up | the same | 20.63 s, worst of 3 | Apple M3 Pro laptop, 11 cores |

The 60-second target is met on files and, on both of these machines, by one client over HTTP.

`--new-quarter` on the M3 Pro laptop (one run, made-up tables): 4,827,000 rows loaded in 2.22 s while 1,000,000 lines ran; 0 lost, longest pause 5.1 ms.

## Run the service and the UI

```
export PRECEPT_STORE=$PWD/.local/store PRECEPT_INCOMING=$PWD/.local/incoming
export PRECEPT_API_KEY=$(python -c 'import secrets;print(secrets.token_urlsafe(24))')   # the claim feed is closed without it
python ingest.py --sample --store $PRECEPT_STORE --activate
python ingest.py --next-quarter $PRECEPT_INCOMING/2027Q2      # a made-up quarter to load from the page; also 2027Q3, 2027Q4
PRECEPT_PASSWORD='a long password' python auth.py add alice author,approver,auditor --store $PRECEPT_STORE
PRECEPT_PASSWORD='another long password' python auth.py add bob approver --store $PRECEPT_STORE   # alice cannot approve her own rules
python -m uvicorn app:create_app --factory      # open http://127.0.0.1:8000/
```

Roles: **author** drafts, tests and simulates rules; **approver** approves, activates, loads releases and rolls back;
**auditor** reads the audit log. Nobody can approve a rule they wrote. No TLS, MFA or password reset: put a TLS proxy in front.
Set `PRECEPT_AUDIT_KEY` to sign the audit chain and certificates.
The claim feed (`POST /claims/stream`, `GET /results/{id}`) needs the key in an `X-API-Key` header, or a signed-in user (the web page uses that, because a browser cannot keep a key secret). With no `PRECEPT_API_KEY` of at least 16 characters the feed answers 503:
`curl -H "X-API-Key: $PRECEPT_API_KEY" -H 'content-type: application/json' -d '{"lines":[...]}' localhost:8000/claims/stream`

**Docker** (built and started by CI on every push; non-root):

```
docker build -t precept .
docker run -p 8000:8000 -v precept:/data -e PRECEPT_API_KEY='a key of 16+ characters' -e PRECEPT_SAMPLE=1 -e PRECEPT_ADMIN_USER=alice -e PRECEPT_PASSWORD='a long password' -e PRECEPT_APPROVER_USER=bob -e PRECEPT_APPROVER_PASSWORD='another long password' precept
```

**Render**: `render.yaml` is a Blueprint. In the Render dashboard choose New, Blueprint, and this repository. Render makes the
passwords and keys; read them on the service's Environment page and sign in as `judge` (all roles) or `second` (approver).
The free plan has no disk: every restart rebuilds the made-up sample, and the service sleeps after 15 idle minutes, so open it
a minute before showing it. Six wrong passwords lock a name for five minutes, and anyone with the link can cause that.

## What is on the screens

Overview, in four views: **Live service** (answer time, claim lines per second, memory and processor, measured by the service about itself; a 15-second test sends made-up claims so the charts move) ·
**Try a claim** (drag a claim across dates and units: each quarter is its own column, green is paid, red is what both engines deny) · **Speed test** (the recorded benchmark times against the 60-second limit, replayed at real speed; which real CMS tables were loaded and which are missing) · **Judged criteria** (each with its measured value, source file and what is not proven) ·
Claims (change a line and see the answer at once, send lines, trace every edit, download a **decision certificate**) · Quarters (every quarter side by side,
**load a new quarter while claims run**, roll back and see **which results the bad release affected**) · Rules (plain-language
draft or form, said back in words, conflict check, generated tests, approval, shadow, activate, rollback) · Simulator · Audit log (chain, stored decisions) · Proof (**judge challenge**: both
engines side by side; **replay** under any held release; **replay claims under two releases** (an original and a replacement, listing every changed decision); **quarter change radar**; **break-it** on a separate demo store) ·
Demo (guided, with reset). Ctrl K or Cmd K opens any screen or stored line.

Check a certificate anywhere: `python verify.py certificate-1.json` (standard library only; one changed byte fails).

## Real CMS files (keep them outside the repository)

[DATASETS.md](DATASETS.md) lists the files used (name, size, SHA-256, row counts), the download pages, the folder layout, what is missing and every command to rerun.

```
# <root>/<quarter>/ptp_pra, ptp_oph (*.txt, every part of the quarter) and mue_pra, mue_oph, mue_dme (*.csv)
python ingest.py <root> --store <store> --activate
NCCI_DATA_DIR=<root> python build_real_cases.py     # set B, counts only
```

See [DATA.md](DATA.md) (sources and decisions), [REQUIREMENTS.md](REQUIREMENTS.md), [AI_USE.md](AI_USE.md).
All codes in this repository are made up. No PHI. No CMS data or code descriptions are stored here.
