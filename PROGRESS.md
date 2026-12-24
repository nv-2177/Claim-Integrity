# Progress

## Current status (2026-12-23)

The sections below are the build log, written as the work went. Where they say real files were "not received" or a
check was "not run", this section replaces them.

- Tests: 499 pass, coverage 93% (`python -m coverage run -m pytest`, 90% gate). CI on GitHub Actions: 13 runs up to
  3aac075, 10 passed; the 3 failures were each fixed by the next commit. The run on 3574be1 failed two tests, both
  reproduced and fixed: typing in the rule form right after Edit was overwritten when the saved version arrived, and a
  memory clean-up over old objects stalled the process (169 ms measured here, limit 100). The proofs now set aside the
  objects they find, and so does the service when it starts, where the same clean-up took about 60 ms and now takes 2.
- Real data, 2027Q1: PTP practitioner (2,641,856 rows), PTP outpatient (1,871,935), MUE practitioner (15,275), outpatient (15,225),
  DME (3,154) loaded with 0 refused rows; PTP practitioner 2026Q4 (2,637,645) loaded too. Missing: MUE 2026Q4, PTP outpatient
  2026Q4 part f1, DE-SynPUF outpatient file.
- Real benchmark, 1,000,000 lines from DE-SynPUF carrier samples 1A and 1B on the 2027Q1 tables (`bench_real_results.json`):
  worst cold 1.62 s, worst warm 1.46 s, peak 1,542 MB, 0 disagreements with the reference on 5,584 lines checked. Natural lines
  19.02% denied; injected PTP scenarios 38.00%; injected MUE scenarios 97.82%. Reload proofs on real tables: paced, 20 reloads, 0 lost,
  longest pause 7.7 ms; full speed, 20 reloads in 7 passes, 0 lost, longest pause 5.3 ms.
- Made-up benchmark (`bench_results.json`): worst 4.09 s; 500 rules: warm 4.41 s, cold 4.58 s; paced reload 20 reloads, longest pause 8.8 ms;
  full speed 21 reloads, 9.4 ms.
- Cases: set A 337 and set C 53 (1,057 lines); set B 36 cases built from real rows (not hand checked). Teammate sample review:
  55 cases signed, 27 disputed, 947 lines with no reviewer.
- Decisions added since the log below: D-16, D-27 and D-29 additions, D-52 (modifiers on E/M-type codes), D-53 (release replay).
- `reference.py` was rewritten from DATA.md and schemas.py alone and agrees with the engine on 100,000 random lines.


## Phase 1: contracts and truth set (built; cases NOT approved)

326 synthetic (A) and 53 adversarial (C) cases at the time (now 337 and 53). Set B needs CMS files (built since: 36 cases).

## Phase 2: ingestion and version store (built, at gate)

`python ingest.py --sample --activate` loads 15 made-up releases, all counts reconcile.
A corrupt file is refused. A made-up 2.4M-row PTP table ingested in 1.5 s on the dev
laptop (ingestion only, not the claim benchmark).

Gate still open:
- [x] Loads **real** CMS files (loaded 2026-12-23; see Current status)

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

## Hostile-judge fixes (findings 1-15)

Each has a test in `test_fixes.py` (or `test_reload.py`): a refused folder registers nothing; big
same-day groups no longer use memory quadratic in group size (10,000 lines: 180 MB); only ASCII
modifiers and codes are valid; snapshot bodies are checked against their id and the audit chain can be
keyed (`PRECEPT_AUDIT_KEY`); re-activating the active snapshot adds nothing to the rollback stack;
upper-case extensions are read and stray files refuse the folder; bad DE-SynPUF dates pass through to
BAD_DATE; a job records input, batch count and snapshot in `job.json`; results say "no published MUE";
`check.py` fails unless `--draft`; "any Y code is E/M" only applies to a store marked SYNTHETIC; API
lines, results and ids live in `claims.db` and an `Idempotency-Key` header makes retries add nothing.

Re-run on this Mac (Apple arm, 10 cores): 1M-line benchmark worst 3.56 s; paced reload proof longest
pause 6.9 ms; full-speed reload proof (1M lines in 7.7 s, 6 reloads, one corrupt file) longest pause 8.9 ms.
Not changed: set B and DE-SynPUF still need real files; cases still need a reviewer.

## Outcomes, G0463, full-speed proof, rule studio (this round)

- Outcomes are PAY, DENY, NOT_EVALUABLE, QUARANTINED (D-38). `test_fixes.py` and the gold cases cover them.
- G0463 counts as E/M for modifiers 25 and 27 on hospital outpatient lines only (D-12 addendum, OUR-ASSUMPTION).
- Full-speed reload proof repeats the stream until 20 reloads finish: 3 passes, 20 reloads in the run, 0 lost,
  0 duplicated, longest processing pause 8.4 ms.
- Rule studio (D-39 to D-48): `rules.py`, `engine_rules.py`, `rulebook.py`, `assistant.py`, endpoints in `app.py`.
  191 tests pass in total (`test_rules.py` 62, `test_rules_api.py` 4).
- `python bench.py --rules 500`: 500 made-up rules each went through create, generated tests, approval by a second
  name and simulation (gates took 144 s). One switch then bound all 500. 1,000,000 lines: worst 4.01 s of 3 runs
  (3.27 s without rules); 474 of 500 rules fired at least once; 0 disagreements with the reference engine on 12,049
  lines. Cold start with rules was not timed.
- Still open: UI, real CMS and DE-SynPUF files, case review, coverage, Dockerfile, API authentication.

## Real data, sign-in, UI, release basics (this round)

**Real CMS files** (`~/precept-data`, copied and arranged under `~/precept-work`, originals untouched; only header
rows and counts were looked at): PTP files for 2027Q1 PRA (4 parts) and OPH (4 parts) and 2026Q4 PRA (4 parts) loaded with
0 refused rows and every count reconciled (data rows + 6 preamble lines per part = lines). 2027Q1 PRA 2,641,856 rows,
2027Q1 OPH 1,871,935, 2026Q4 PRA 2,637,645. Not loaded: **2026Q4 OPH part f1 is missing** (3 of 4 parts, so the table would be
silently short); a second copy of 2026Q4 PRA f1 was byte-identical and ignored. **No MUE file exists for any quarter or table.**
`desynpuf/sample-1` is empty. `build_real_cases.py` wrote 20 PTP cases and 0 MUE cases. So the 1M benchmark, both reload proofs and
precision/recall on real data were **not run**: the engine needs MUE tables to evaluate a quarter, and mixing made-up MUE with
real PTP would break D-36.

Cold start with 500 rules (new process, store open, snapshot load and verify, engine build, 1M lines): worst 4.01 s end to end,
load 0.29 s (made-up data).

Sign-in (D-49): `auth.py`, 12 tests. UI (`ui/`): claim explorer with trace, rule studio, simulator, releases, evidence; `test_ui.py`.
**The UI was not driven in a browser at that time** (it is now: `test_browser.py`): only served, parsed and cross-checked against the API tests.
Coverage 93% (bench.py included, 90% gate in `.coveragerc`). Fresh clone: 207 tests pass, service starts through
`docker-entrypoint.sh`, sign-in and the page work. Docker image not built at that time (built and run since).

## Proof features, browser, Docker, CI (this round, all made-up data)

- Push: 22 commits were scanned (no keys, no CMS data, no CPT descriptions, a test-only password in tests, `.coverage` untracked);
  `git push origin main` was refused with **403 for account `dhakshikaks`** even though collaborator access was granted. Nothing was force pushed.
- Proof (D-50, D-51): certificates checked by `verify.py` (60 random one-byte changes and a forged id all rejected), judge
  challenge, replay, radar, rollback impact, eight break-it attacks on a separate demo store. `test_proof.py` (15 tests).
- `test_browser.py` drives every control in headless Chromium: it found two real bugs (a 500 when a demo reset raced
  running attacks; the guided demo failing for a user without the author role). Both fixed.
- Docker: image built, container healthy, runs as a non-root user, certificate from inside it verifies. CI (`.github/workflows/ci.yml`) was
  written but had **not run** at that time (it runs on every push now).
- Re-run: 223 tests pass; coverage 92% (verify.py runs in a subprocess so its lines are not counted); 1M lines worst 3.54 s;
  500 rules worst warm 3.54 s, cold 4.24 s; paced reload proof 20 reloads, 0 lost, longest pause 7.9 ms; full-speed proof 20 reloads
  in 3 passes, 0 lost, longest pause 8.4 ms.

## New quarter under load, whole-path timing, page, Render (this round, made-up data, 4-core Linux server)

- `bench.py --new-quarter`: 2027Q2 (4,827,000 rows) loaded from its files in 5.5 s while 1,000,000 lines ran. 36 batches finished during
  the load; 0 lost, 0 duplicated; 6,115 lines dated in 2027Q2 before the load were NOT_EVALUABLE and 253,885 after it were decided;
  0 wrong-quarter edits; 225,534 earlier lines decided again, 0 changed; reference engine on 23,868 lines, 0 disagreements; longest pause 3.3 ms.
- `bench.py --full-path`: 5.99 s worst of 3, including process start. `bench.py --api`: 75.9 s, 13,169 lines a second, 0 lost, 0 differences from a direct run. **Over 60 s.**
- Found while following the README: a folder in `.local/` could not be loaded, because every path inside the clone was refused. Made-up folders
  in `.local/` are now allowed; everything else inside the clone is still refused.
- The container start script now uses the platform's `PORT`, adds a second user who can approve, and leaves 2027Q2 waiting to be loaded.
- Service memory with the sample tables, child processes included, during a load and the attacks: 291 MB peak.

## Claim-form frontend (2026-12-24, made-up data)

- The screens look like a claim form: printed red boxes, typed entries, a stamp for the decision. Drag a claim across dates and units; each quarter is a sheet.
- The live load shows a row per quarter and a column per batch, split by what the engine answered. The overview lists the real tables held and missing, read from DATA.md.
- Fixed: refreshing the page signed the user out. A preview could be sent after sign-out.
- The 27 cases where a reviewer and the key differ are listed side by side in `human review/DISPUTED.md`. No key and no answer was changed.

## POST /claims/stream under 60 s (2026-12-24, made-up tables, 4-core Linux server)

- Before: 67.1 s for 1,000,000 lines (75.9 s when first recorded). Timed inside the service, 400,000 lines: deciding 25%, the framework
  walking the finished answer a second time 23%, ledger commit 15%, client 12%, reading and checking the request and hashing it 8%, explanations 0.1%.
- Changed: each record becomes JSON once, and the ledger, the answer and a retry use that text. Earlier lines of a group are found by index:
  the old query read the whole ledger for every batch, so it got slower as lines were stored.
- After: 46.0, 47.3 and 47.9 s; 0 lost, 0 duplicated, 0 differences from a direct run. `bench.py` was not changed.
- Same results: 63,120 lines sent through the old and the new code (late lines, invalid lines, odd text, retries) gave the same answers and the same ledger content.
- `bench.py --new-quarter` run again on this server: PASS. Neither has been run on the laptop.
- The start script and `test_deploy.py` work where only `python3` exists.

## A date without a table (2026-12-24)

- The page says NO TABLE and why, and offers a load only when that quarter is waiting. Its name was white on pale; fixed. A gap between held quarters is shown as a gap.
- The start script leaves three made-up quarters to load (2027Q2, 2027Q3, 2027Q4), each with a visible limit change. All three were loaded one after another in a browser: 0 lost, 0 duplicated.

## Dashboard frontend (2026-12-24, made-up data)

- Replaces the claim-form look: one plain font, 14 px text, nothing above 28 px or below 12 px (tested on desktop and phone), white panels. Red means denied or over a limit, green means paid.
- The overview has four views. The first shows live charts from `GET /metrics` (`meter.py`): numbers the service measured about itself, kept in memory for five minutes, no claim content, sign-in needed.
- "Run a 15-second test" sends made-up lines through `POST /claims/stream`; it is hidden when real tables are loaded.
- 1,000,000 lines through the API with the measuring in place, one run on a 4-core server: 38.2 s, 0 lost, 0 duplicated, 0 differences. The published figure stays the slower 47.9 s.
