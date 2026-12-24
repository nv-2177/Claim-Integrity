# Limitations

Read this before trusting any number or screen. Everything below is true of this build.

**Data**
- **Real data has been run, for 2027Q1 only.** Real CMS tables for 2027Q1 (PTP practitioner and outpatient, MUE practitioner, outpatient and DME) and PTP practitioner 2026Q4 load and reconcile with 0 refused rows. The 1,000,000-line benchmark (5 cold, 5 warm) and both reload proofs ran on the 2027Q1 tables with claim lines from DE-SynPUF carrier samples 1A and 1B (numbers in DATA.md, `bench_real_results.json`, `reload_real_results.json`, `reload_real_full_speed_results.json`).
- **Still synthetic in that run:** claim dates are mapped onto 2027Q1 (D-30); modifiers and units are generated (D-31); 2% of lines are copied as DME lines (D-32); 2% of same-day groups carry a labelled injected scenario (D-33). The natural denial rate (19.02%) comes from those synthetic fields and says nothing about real billing.
- **Still missing:** MUE for 2026Q4, PTP outpatient 2026Q4 part f1 (so 2026Q4 lines cannot be decided) and the DE-SynPUF outpatient file (so the stream has no outpatient claims). A real run across two quarters, and the load of a new real quarter, have not been done; the new-quarter proof (`new_quarter_results.json`, and one run on the M3 Pro laptop: 4,827,000 rows in 2.22 s, 0 lost, longest pause 5.1 ms) uses made-up tables.
- **Everything else is on made-up data:** the test suite, the 337 + 53 gold cases, the demo, the UI screens and the other benchmarks (`bench_results.json` and the rest) use made-up tables and codes.
- **Speed on real tables, measured:** 1,000,000 lines, worst cold 1.62 s and worst warm 1.46 s end to end, peak memory 1,542 MB, on one Apple arm laptop (10 cores, 16 GB). The made-up tables take longer (worst 4.09 s, peak 1,640 MB) because they are denser. Both include loading the tables, read Parquet and write no explanation text.
- **Speed of the whole path:** with CSV input, table loading, one explanation per edit and process start inside the clock, 5.99 s worst of 3 on made-up tables (4-core Linux server, `bench_full_path_results.json`). Through the web API, 1,000,000 lines took 47.9 s, worst of 3, with one client on that server (`bench_api_results.json`), and 20.63 s, worst of 3, on an Apple M3 Pro laptop (11 cores, 18 GB; not the laptop of the line above). On the server that leaves about 12 s to spare: a slower machine, more edits per line or a remote client can go over 60 s.
- DE-SynPUF carrier column names were checked against the header row of sample 1A (2026-12-23). The outpatient columns (`PRVDR_NUM`) are unverified.

**Correctness**
- Both engines were written from the same decision log (DATA.md) by the same AI, so their agreement shows consistency, not truth. Most decisions are labelled OUR-ASSUMPTION; a coding expert has not confirmed them.
- Of the 1057 expected-edit lines in `gold_cases.csv`, **947 have no human reviewer**. Two team members (Dharani R V and Neveda V) each reviewed a sample (`human review/`); 55 cases (110 lines) where the reviewer agreed with the key carry their name. The other 27 sampled cases are disputed, because Neveda V's answers differ from the key and, for 5 of them, from Dharani R V's, and they are left unsigned until someone settles them (side by side in `human review/DISPUTED.md`). Precision and recall of 1.0000 means the engines match those expectations, not that the expectations are right.
- Set B (real-row cases) has 36 cases (16 PTP, 20 MUE, 68 lines) built by script from real 2027Q1 rows; both engines score 1.0, but none is checked by hand. The deletion-date pool was too small for 20 PTP cases.
- D-52 (59/XE/XP/XS/XU ignored on 77427, 92012-92014 and 99201-99499 from 2024-06-04) comes from a web-search extract of CMS Transmittal 12601; **the primary PDF has not been read by the team**.
- A decision certificate shows the line, the edits, the table rows used and the snapshot hashes, and `verify.py` re-checks dates, units, both codes and the outcome rule. It does **not** re-run modifier logic and cannot prove the table rows are the real CMS rows: compare the snapshot's release hashes with your own files. Without `PRECEPT_AUDIT_KEY` the certificate is unsigned, so someone who edits it can recompute its id; with the key they cannot.
- The break-it panel attacks a separate demo store. It shows the checks work against those eight attacks, not that no attack exists.
- Rollback lists the results decided under the bad release and which would change. It does not rewrite them.

**Rules and drafting**
- Plain-language drafting is fixed templates plus an optional model. The model route has only been tested against a stand-in server, never the real service. Every draft needs a person's eyes.
- Custom rules only add scrutiny (DENY or REVIEW); they cannot pay or bypass a CMS edit (D-42).
- Overlap and shadow detection compare rule conditions, not clinical meaning.

**Operations and security**
- Sign-in is a first line: scrypt-hashed passwords, 8-hour sessions, lockout after six failures. No TLS (use a proxy), no MFA, no password reset, no per-IP limit. The claim feed needs `PRECEPT_API_KEY` or a signed-in user; the key is one shared secret with no rotation or per-client limits.
- CI runs on GitHub Actions: the tests with a 90% coverage gate, and a Docker build that is started and checked.
- `render.yaml` describes a deployment on Render; a copy runs there on made-up data, and only its health check, page files and refusals without sign-in were checked from outside. On the free plan nothing is kept across restarts, the service sleeps when idle, and anyone with the link can lock a sign-in name for five minutes with six wrong passwords.
- Not load-tested beyond one process, one client and one machine at a time. Memory peaks at 1,640 MB for 1,000,000 lines on the made-up tables and 1,542 MB on the real 2027Q1 tables.
- The UI was driven in headless Chromium only, at desktop and phone width; no other browser, no real phone, no accessibility audit.

**Not a billing or coding tool.** PTP and MUE edits are payer edits, not clinical judgement. Nothing here says a claim was or should be paid. Findings about real payers or hospitals are leads for review, never accusations.
