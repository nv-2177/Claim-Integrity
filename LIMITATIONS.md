# Limitations

Read this before trusting any number or screen. Everything below is true of this build.

**Data**
- Every result, benchmark and screenshot is on **made-up data**. Real CMS PTP files for 2027Q1 and 2026Q4 PRA load and reconcile, but no real MUE file, no 2026Q4 OPH part f1 and no DE-SynPUF file was available, so nothing has run end to end on real data. (GAPS.md, TEAM.)
- The benchmark's tables are made up and sized like real ones. Real-table speed is not measured.
- DE-SynPUF column names follow the codebook and are unverified against real files (D-31).

**Correctness**
- Both engines were written from the same decision log (DATA.md) by the same AI, so their agreement shows consistency, not truth. Most decisions are labelled OUR-ASSUMPTION; a coding expert has not confirmed them.
- Of the 1057 expected-edit lines in `gold_cases.csv`, **947 have no human reviewer**. Two team members (Dharani R V and Neveda V) each reviewed a sample (`human review/`); 55 cases (110 lines) where the reviewer agreed with the key carry their name. The other 27 sampled cases are disputed, because Neveda V's answers differ from the key and, for 5 of them, from Dharani R V's, and they are left unsigned until someone settles them (listed in GAPS.md). Precision and recall of 1.0000 means the engines match those expectations, not that the expectations are right.
- Set B (real-row cases) has 20 PTP cases built from real rows and 0 MUE cases; none is checked by hand.
- A decision certificate shows the line, the edits, the table rows used and the snapshot hashes, and `verify.py` re-checks dates, units, both codes and the outcome rule. It does **not** re-run modifier logic and cannot prove the table rows are the real CMS rows: compare the snapshot's release hashes with your own files. Without `PRECEPT_AUDIT_KEY` the certificate is unsigned, so someone who edits it can recompute its id; with the key they cannot.
- The break-it panel attacks a separate demo store. It shows the checks work against those eight attacks, not that no attack exists.
- Rollback lists the results decided under the bad release and which would change. It does not rewrite them.

**Rules and drafting**
- Plain-language drafting is fixed templates plus an optional model. The model route has only been tested against a stand-in server, never the real service. Every draft needs a person's eyes.
- Custom rules only add scrutiny (DENY or REVIEW); they cannot pay or bypass a CMS edit (D-42).
- Overlap and shadow detection compare rule conditions, not clinical meaning.

**Operations and security**
- Sign-in is a first line: scrypt-hashed passwords, 8-hour sessions, lockout after six failures. No TLS (use a proxy), no MFA, no password reset, no per-IP limit. The claim feed needs `PRECEPT_API_KEY` or a signed-in user; the key is one shared secret with no rotation or per-client limits.
- The Docker image was built and run on one laptop (healthy, non-root). CI is written but has not run, because pushing was refused until this build.
- Not load-tested beyond one process on one laptop (Apple arm, 10 cores). Memory peaks at about 1.6 GB for 1,000,000 lines.
- The UI was driven in headless Chromium only, one scripted run; no other browser, no phone, no accessibility audit.

**Not a billing or coding tool.** PTP and MUE edits are payer edits, not clinical judgement. Nothing here says a claim was or should be paid. Findings about real payers or hospitals are leads for review, never accusations.
