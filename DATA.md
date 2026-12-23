# Data, sources and decisions

## Sources (checked 2026-12-22)

- **[PM]** [Medicare NCCI Policy Manual, revision 1/1/2027](https://www.cms.gov/files/document/medicare-ncci-2027-full-policy-manual.pdf)
- **[TOOLS]** [MLN901346, How to Use the Medicare NCCI Tools, Nov 2022](https://www.cms.gov/outreach-and-education/medicare-learning-network-mln/mlnproducts/downloads/how-to-use-ncci-tools.pdf)
- **[MLN59]** [MLN1783722, Proper Use of Modifiers 59, XE, XP, XS, XU, Apr 2026](https://www.cms.gov/files/document/mln1783722-proper-use-modifiers-59-xe-xp-xs-xu.pdf)
- **[R10878CP]** [CMS Transmittal 10878, Claims Processing Manual Ch. 23 s.20.9, effective 08/16/2021](https://www.cms.gov/files/document/r10878cp.pdf)
- **[FAQ]** [Medicare NCCI FAQ Library](https://www.cms.gov/medicare/coding-billing/national-correct-coding-initiative-ncci-edits/medicare-ncci-faq-library)
- **[MTG]** [Medicaid NCCI Technical Guidance Manual, effective 02/28/2026](https://www.cms.gov/files/document/2026-medicaid-ncci-technical-guidance-manual-02282026.pdf)

`CMS-DOCUMENTED` means a Medicare source says it. `OUR-ASSUMPTION` covers our choices,
including anything borrowed from the **Medicaid** guidance [MTG] because we found no
Medicare text for it. Status: D-03, D-13, D-16, D-18 and D-28 were decided by the team on 2026-12-22. The
D-16, D-27 and D-29 additions and D-52 were decided on 2026-12-23. The other rows are proposed.
**The test cases are only partly reviewed**: two teammates reviewed a sample (`human review/`), 55 cases are signed,
27 are disputed and the rest have no reviewer.

## Decisions

| ID | Decision | Label | Source |
|----|----------|-------|--------|
| D-01 | Calendar quarter of the date of service picks the table release. Never the processing date. | OUR-ASSUMPTION | Project brief. Note: real contractors can apply retroactive changes from later files |
| D-02 | Practitioner claims use PRA tables, outpatient hospital claims OPH, DME claims the DME MUE table. | CMS-DOCUMENTED | TOOLS (2 PTP and 3 MUE provider types); PM Intro |
| D-03 | DME lines get **no PTP edit**: Medicare publishes no DME PTP table and PM does not list DME claims among PTP users. | OUR-ASSUMPTION | TOOLS, PM Intro |
| D-04 | A PTP edit is active from its effective date inclusive. | OUR-ASSUMPTION | MTG App. B |
| D-05 | Column One stays payable; Column Two is denied unless validly bypassed, subject to D-16. | CMS-DOCUMENTED | PM Intro |
| D-06 | Modifier indicator 0: no modifier bypasses. | CMS-DOCUMENTED | PM Ch. I E |
| D-07 | Indicator 1: an NCCI PTP-associated modifier may bypass. | CMS-DOCUMENTED | PM Ch. I E |
| D-08 | Indicator 9, or deletion date equal to effective date: the edit is inactive (no denial, no bypass record). | CMS-DOCUMENTED (PM: 9 marks deletion = effective; TOOLS: 9 = no active edit) | PM Ch. I E; TOOLS p.11 |
| D-09 | The deletion date is the **last active day**: an edit applies on it and not after. | OUR-ASSUMPTION | MTG ("the last date that an edit is active") |
| D-10 | Listed modifiers: E1-E4, FA, F1-F9, TA, T1-T9, LT, RT, LC, LD, RC, LM, RI, 24, 25, 57, 58, 78, 79, 27, 59, 91, XE, XS, XP, XU. 22, 76, 77 and all others never bypass. | CMS-DOCUMENTED | PM Ch. I E |
| D-11 | 59, XE, XP, XS, XU may be on either line (except where D-52 ignores them on an E/M-type line). | CMS-DOCUMENTED | MLN59 p.4 |
| D-12 | 24, 25, 27, 57 count only on an evaluation and management (E/M) line, in either column. E/M = 99202-99499, 92002-92014; in made-up sample data, any Y code. Addendum: code G0463 counts as E/M for modifiers 25 and 27 only, and only on hospital outpatient lines (not 24 or 57, not practitioner lines). | OUR-ASSUMPTION | MTG states this for 25; 24, 27, 57 by analogy |
| D-13 | An anatomic modifier on either line bypasses, **except** when both lines carry the same anatomic modifier. Then only an additional PTP-associated modifier on one of the lines bypasses: 58, 59, 78, 79, 91, XE, XP, XS, XU, or 24/25/27/57 on an E/M line. | CMS-DOCUMENTED | R10878CP (s.20.9.1) |
| D-14 | 58, 78, 79 and 91 count on either line. | OUR-ASSUMPTION | R10878CP: "appropriately appended to one of the codes"; we do not test appropriateness |
| D-15 | PTP and day-level MUE group by claim source, beneficiary, provider and date of service, across claims. "Provider" is the provider ID as supplied. | CMS-DOCUMENTED for beneficiary, provider, date; OUR-ASSUMPTION for separating sources | PM Intro, Ch. I |
| D-16 | **A PTP edit applies only if the Column One line is eligible for payment**, meaning no MUE and no PTP edit denies it. So a denied B cannot deny C. A line denied by MUE cannot deny anything: for MAI 1 only the over-limit lines, for MAI 2/3 every line of that code and day. MUE still counts all billed units, including PTP-denied lines, and a PTP edit is still reported on a line MUE also denies. No bypass is recorded against an ineligible Column One; a Column One left undecided by a loop (D-29) is not ineligible, so a bypass against it is recorded (decided 2026-12-23). Quarantine (D-21) excludes a line; custom rules never change CMS eligibility. The result does not depend on line order: MUE is decided first, then eligibility is solved to a fixed point. | OUR-ASSUMPTION | MTG App. B (Medicaid technical guidance) |
| D-17 | MAI 1: each line is tested alone; over the limit denies all units on that line. | CMS-DOCUMENTED | PM Ch. I V |
| D-18 | MAI 2 and 3: units of a code are summed per group (D-15); over the limit denies all units on all those lines. MAI 2 is absolute. | CMS-DOCUMENTED. FAQ says "on the current claim"; we follow PM ("for that date of service") | PM Ch. I V; FAQ |
| D-19 | A code absent from the MUE table has "no published MUE" (CMS keeps some confidential), which the trace states. | CMS-DOCUMENTED | TOOLS p.15; FAQ |
| D-20 | Invalid lines are quarantined with one reason, first match of: missing field, bad source, bad code, bad modifier, bad units, bad date; these give QUARANTINED. A valid line with no loaded quarter is NOT_EVALUABLE (reason NO_QUARTER). Valid: code `dddd[0-9A-Z]` or `Adddd`; at most 4 different two-character modifiers; units a whole number 1-99999; date `YYYY-MM-DD` or `YYYYMMDD`. "No loaded quarter" includes a missing PTP or MUE table needed for that source. | OUR-ASSUMPTION | |
| D-21 | A quarantined line takes no part in any edit. | OUR-ASSUMPTION | |
| D-22 | Codes, modifiers and source are trimmed and case-folded; repeated modifiers count once; `2.0` units are accepted as 2. | OUR-ASSUMPTION | |
| D-23 | A well-formed code found in no table is processed and paid. | OUR-ASSUMPTION | |
| D-24 | Bypass is judged per pair of lines. A Column Two line is denied if **any eligible** Column One line in its group pairs with it unbypassed. | OUR-ASSUMPTION | Keeps results independent of line order |
| D-25 | Duplicate input lines are separate lines with their own sequence IDs: they are edited, summed and reported, not dropped. | OUR-ASSUMPTION | |
| D-26 | Every bypass is recorded for audit, unless another line pairing denies the same line under the same rule. A bypass is not evidence of clinical justification. | CMS-DOCUMENTED | PM Ch. I E |
| D-27 | Rule IDs: `PTP-{PRA,OPH}-{col1}-{col2}`, `MUE-{PRA,OPH,DME}-{code}`; table version `{quarter}.r{release}`. Custom-rule edits: `RULE-{rule_id}`, the rule's own version, the line's date-of-service quarter and release 0, meaning no CMS table row justifies the edit (decided 2026-12-23). | OUR-ASSUMPTION | |
| D-28 | MUE denials with MAI 1 and MAI 3 are marked reviewable on appeal; MAI 2 is not. | CMS-DOCUMENTED | PM Intro (MAI 1 or 3 may be paid on appeal) |
| D-29 | If edits form a loop among lines present (A denies B denies C denies A) and nothing else settles it, D-16 has no answer. Those lines are neither denied nor silently paid: they are NOT_EVALUABLE with reason EDIT_LOOP, for manual review. | OUR-ASSUMPTION | No CMS source. Ingestion counts loops in each table. A line that MUE or PTP already denies is decided, so it gets no loop (CYCLE) edit (decided 2026-12-23) |

## Ingestion and versions (Phase 2)

- A release is every file of one quarter, kind and table. Any bad row refuses the whole
  release; the report gives file, row number and reason, never the contents.
- PTP rows need two different valid codes, a real effective date, a deletion date that is
  empty, `*`, or a real date not before the effective date, and indicator 0, 1 or 9. One
  pair may not have two overlapping active periods. MUE rows need a valid code, a whole
  number, an MAI starting 1, 2 or 3, and a code appears once. (OUR-ASSUMPTION: if real
  files break one of these, we check the rule rather than skip rows.)
- Reconciliation: lines read = preamble + blank + data rows, and data rows = rows stored.
- A file cut off exactly at a line break, or a missing part of a split table, can only be
  caught with `manifest.json` expected counts.
- Loading identical content again adds nothing. Different content for the same quarter is a
  new release; earlier releases and snapshots remain loadable.
- The audit log is hash-chained. Removing entries from the end is only detectable by
  keeping a copy of the head hash elsewhere.

## Claim stream and reload (Phases 4 and 5, all OUR-ASSUMPTION)

| ID | Decision |
|----|----------|
| D-30 | DE-SynPUF dates: the quarter rotates through the loaded quarters (by quarters since 2008 Q1); the day within the quarter is kept, capped at its end. |
| D-31 | DE-SynPUF modifiers and units are generated with seed 20261222 and listed in `synthetic_fields` with the date. Provider is `PRF_PHYSN_NPI_n` (carrier, per line) or `PRVDR_NUM` (outpatient). **Column names follow the codebook; the header row of carrier sample 1A was read on 2026-12-23 and has `DESYNPUF_ID`, `CLM_ID`, `CLM_FROM_DT`, `PRF_PHYSN_NPI_1` to `13` and `HCPCS_CD_1` to `13`. The outpatient columns (`PRVDR_NUM`) are still unverified.** |
| D-32 | 2% of DE-SynPUF lines are copied as synthetic DME lines. |
| D-33 | The benchmark stream is entirely made up. 2% of same-day groups get a labelled injected PTP or MUE scenario taken from the 2027 Q1 practitioner tables; not all fire, because the group may be another quarter or source. Natural and injected rates are reported separately. |
| D-34 | A late line makes its whole same-day group be decided again with the snapshot then in service. Lines whose outcome changes get a new version superseding the old. |
| D-35 | Reload: compile in a separate process, verify array hashes, require both engines to agree on sample cases from the new tables, then swap one reference. A batch keeps the engine it started with. A refused file changes nothing. |
| D-36 | A store holds either made-up sample data or real data, never both. Sample folders carry a `SYNTHETIC` marker file; loading a folder of the other kind into the store is refused. |
| D-37 | A folder is loaded whole or not at all: if any release in it is refused (or a file in a table folder is not readable by the loader), every refusal is audited and nothing from that folder is registered, so it can never reach a later snapshot. |
| D-38 | Outcomes are PAY, DENY, NOT_EVALUABLE and QUARANTINED. QUARANTINED is invalid input only (reasons in D-20). NOT_EVALUABLE is a valid line the engine cannot decide, always with a reason: NO_QUARTER (no table held for the date and source) or EDIT_LOOP (D-29). A DENY from MUE or PTP takes precedence over EDIT_LOOP. |
| D-39 | A custom rule is data: id, version, sources, providers, codes (exact, list or a range between codes of the same shape), modifiers present (any) and absent, unit bounds, date window, action DENY or REVIEW, message, citation. A saved version never changes; an edit is a new version. Every condition left out means "any". | OUR-ASSUMPTION | Project brief (rule editor) |
| D-40 | Rules judge the line as billed: modifiers are read before the D-12 E/M filter, and units and dates are the line's own. A rule sees a line only if the line is valid (D-20) and a table is held for its date (D-38). | OUR-ASSUMPTION | |
| D-41 | A snapshot binds the CMS releases and the exact rule versions (id, version, mode, body hash). Replaying a snapshot id replays the same rules. A CMS reload keeps the live rules. | OUR-ASSUMPTION | Project brief (table version in every edit) |
| D-42 | Custom rules only add scrutiny. DENY adds a CUSTOM edit and denies; REVIEW adds CUSTOM_REVIEW and makes the line NOT_EVALUABLE (reason CUSTOM_REVIEW) unless a CMS edit already denies it. A rule cannot pay, bypass, or change a CMS edit or its eligibility (D-16). Order: DENY (PTP, MUE, CUSTOM) over NOT_EVALUABLE over PAY. Ties between rules are all reported, none is dropped. | OUR-ASSUMPTION | PM Intro (CMS edits are the floor) |
| D-43 | Lifecycle: draft, tested, approved, shadow (optional), active, retired. Tested needs the generated boundary tests to pass on both engines. Approved needs a person who is not the author and no blocking finding. Active needs tested, approved and a simulation of this exact body. Every change is in the audit log and rebinds the snapshot; a failed switch undoes the change. Rollback puts the latest earlier version that was active back. Names come from the signed-in user (D-49). | OUR-ASSUMPTION | Project brief |
| D-44 | A REVIEW rule is a NOT_EVALUABLE outcome with reason CUSTOM_REVIEW. Shadow rules write SHADOW_DENY and SHADOW_REVIEW edits for comparison and never change an outcome. | OUR-ASSUMPTION | |
| D-45 | Plain-language drafting produces a draft for a person to read; it saves nothing. Words that were not understood are listed, a missing action defaults to REVIEW and is asked about, and the model cannot return an action that pays. | OUR-ASSUMPTION | |
| D-46 | Only the author's own sentence and the rule field list go to a model, and only when ANTHROPIC_API_KEY is set. No CMS data, code descriptions or claims are sent. Any failure or invalid answer falls back to the offline templates. The route was tested with a stand-in server; it has not been run against the real service. | OUR-ASSUMPTION | CLAUDE.md |
| D-47 | Findings, each shown with a line that triggers it: DUPLICATE (same conditions and action), OVERLAP (some line matches both), CONTRADICTION (overlap with different actions, blocks approval), SHADOWED (another rule already covers all of it), CMS_COVERED / CMS_PARTIAL (CMS edits already deny those lines in held quarters), UNSATISFIABLE. Code ranges compare only between codes of the same shape. | OUR-ASSUMPTION | |
| D-48 | Generated tests: for each condition, a line just inside and just outside each bound (units, dates, modifier, source, provider, code range ends), built for a quarter that is held; conditions the tables make impossible are reported as notes, not skipped silently. Simulation replays given lines under the live rules and the proposed set, reports changed lines, rule hit counts and checks the CMS edits are identical and no outcome is weaker than CMS alone. | OUR-ASSUMPTION | |
| D-49 | Rule, release and snapshot changes need a signed-in user with the right role: author (draft, create, test, simulate), approver (approve, shadow, activate, retire, rollback, release and snapshot changes), auditor (read, audit log). A person may hold several roles but still cannot approve a rule they wrote. Passwords are scrypt-hashed with a salt, tokens are stored hashed and last 8 hours, six failed logins lock a name for five minutes. `POST /claims/stream` and `GET /results/{id}` need the shared API key in `X-API-Key` (environment variable `PRECEPT_API_KEY`, 16+ characters, closed with 503 when unset) or a signed-in user. No MFA, no TLS, no per-IP limit: run behind a TLS proxy. | OUR-ASSUMPTION | |
| D-50 | A decision certificate holds the line, its same-day group, the outcome, every edit with the table row that justified it, the snapshot text and the bound rule bodies, and is identified by the SHA-256 of that content (HMAC-signed when PRECEPT_AUDIT_KEY is set). It is made by re-deciding the line under the snapshot recorded with its result. `verify.py` checks it with no project code. It proves the record is unchanged and self-consistent, not that the table rows are the CMS's. | OUR-ASSUMPTION | |
| D-51 | Rolling back a release lists the results whose current decision was made under it, and which of them would be decided differently under the restored release. It does not rewrite them. Replay and the radar read any held snapshot and never change a decision. The break-it demo runs on a separate store and a throw-away copy of it. | OUR-ASSUMPTION | |
| D-52 | **Distinct-procedure modifiers ignored on E/M-type codes.** From date of service 2024-06-04, modifiers 59, XE, XP, XS and XU on a line whose code is 77427, 92012-92014 or 99201-99499 are ignored: the contractor processes the line as if they were not there, so they cannot bypass a PTP edit. The Claims Processing Manual ch. 23 s.20.9.1.1 says they "shall not be used with" 77427 and E&M services; Transmittal 12601 (CR 13599, 2 May 2024, implemented 4 June 2024), requirement 13599.2, names these codes. The list is its own: D-12's E/M range (99202-99499, 92002-92014) is not changed, and the other D-12 modifiers (24, 25, 27, 57) are not touched. **CMS-DOCUMENTED, primary PDF not yet checked by the team** (the text was taken from a web-search extract; the PDF returned an access error when we tried it). **OUR-ASSUMPTION:** only the line that carries the modifier is affected, so 59 on the other line of the pair still bypasses (reading of "with", not stated by CMS), and in made-up sample data any Y code counts as one of these codes (as in D-12). Dates before 2024-06-04 are unchanged. A modifier ignored here is still on the line as billed for custom rules (D-40). | CMS-DOCUMENTED (primary PDF not yet checked by the team); line-only reading and Y codes OUR-ASSUMPTION | CMS Transmittal 12601 (r12601cp.pdf); Claims Processing Manual ch. 23 (clm104c23.pdf) s.20.9.1.1 |
| D-53 | **Release replay.** The same claim lines are decided under an original and a replacement snapshot by both engines; a line is listed as changed when its outcome, reason or set of rules that fired differs. A line decided the same way but citing a newer table release is counted separately, not listed. Nothing is stored or rewritten. The lines are supplied (up to 500) or taken from the stored lines (up to 500 recent, with their whole same-day groups). Tables whose release or content differs are listed with both release numbers. | OUR-ASSUMPTION | Project brief (replay against a replacement table) |

## Data handling

- Real CMS tables and set B live in `NCCI_DATA_DIR`, outside this repository.
- No CPT descriptions are stored or shown. CMS tables are never sent to an LLM.
- The repository's tables and cases use made-up codes only (`Z` procedure, `Y` E/M).
- Downloading CMS PTP/MUE files requires accepting the AMA licence. The team does this.

## Not yet verified

- PS3.txt is in the repository and was read on 2026-12-23. `test_ps3.py` tests its sentences; the decisions above have not been reviewed against it line by line by a person.
- Real CMS file layouts: the three real MUE files and the PTP files loaded with no refused row (2026-12-23). Outpatient DE-SynPUF columns are unverified: no outpatient file was provided.
- 2026Q4 has no MUE and no OPH PTP, so no claim dated in 2026Q4 can be decided; the real benchmark maps claim dates onto 2027Q1 alone.

## Real-data run, 2026-12-23 (measured, then rerun after D-52; the data stays outside the repository)

Tables: 2027Q1 PTP PRA, PTP OPH, MUE PRA, OPH, DME (the counts above). Stream: DE-SynPUF carrier samples 1A and 1B reshaped by `claims.py`, then 1,000,000 lines taken by whole beneficiary (seeded) so same-day groups stay intact, plus 2% copied DME lines (D-32) and 2% of same-day groups with a labelled injected scenario built from 2027Q1 practitioner rows (D-33). Dates are mapped onto 2027Q1 only, because no other quarter is complete. Modifiers and units are synthetic (D-31). Stream: 980,393 practitioner and 19,607 DME lines; 2,260 lines have no provider and are quarantined as MISSING_FIELD; 3 have a code that fails the shape check.

| Measure | Result |
|---|---|
| Throughput, 1,000,000 lines, 5 cold | median 1.60 s, worst 1.62 s end to end (load 0.15 s) |
| Throughput, 5 warm | median 1.45 s, worst 1.46 s |
| Peak memory | 1,542 MB |
| Machine | arm64, 10 cores, 16 GB RAM |
| Reference engine on 5,584 lines of 3,000 sampled groups | 0 disagreements |
| Edit rates, apart: natural lines | 187,807 of 987,195 denied (19.02%) |
| injected PTP scenarios | 1,657 of 4,361 lines denied (38.00%) |
| injected MUE scenarios | 8,260 of 8,444 lines denied (97.82%) |
| Paced reload proof, 1,000,000 lines | 20 reloads, 0 lost, 0 duplicated, 0 mixed batches, 0 edits from a wrong quarter, longest pause 7.7 ms, longest stall 13.9 ms, corrupt file refused, 3 lines NOT_EVALUABLE (EDIT_LOOP) |
| Full-speed reload proof | 20 reloads in 7 passes (6,984,173 lines), 0 lost, 0 duplicated, longest pause 5.3 ms |
| Kill and restart, 200,000 lines | 0 lost, 0 duplicated |

The natural rate is high because the units and modifiers are synthetic and 2008 to 2010 codes meet 2027 tables; it says nothing about real billing. An injected PTP scenario only fires when its pair is active, not deleted and not indicator 9 for that date, so 38% is not an error. Set B (`build_real_cases.py`, 36 cases, 68 lines: 16 PTP and 20 MUE, built from single source rows, **not hand checked**): both engines have 0 missed lines and precision and recall 1.0 on 31 expected edits.

What real data broke, each fixed with a test first: `bench.py` swapped indicators with `1 - indicator`, which turned a real indicator 9 into -8 and made the reload file refuse; `check.py` never scored set B even when it existed; `build_real_cases.py` built cases for quarters with no MUE or no OPH table and dated "deletion date" cases in another quarter than the row's own.

## Table and case formats

- `sample_ptp.csv`, `sample_mue.csv`: three made-up quarters (2026Q3, 2026Q4, 2027Q1).
- `gold_cases.csv`: one row per claim line. `expected_edits` is `KIND:rule_id@version`,
  separated by `;`, where KIND is `PTP`, `MUE`, `BYPASS` or `CYCLE`. Reviewers put their name in
  `reviewer`; `make_cases.py` keeps it only while the case is unchanged.

## Data sourcing, cleaning and validation

PS3 asks that sourcing, cleaning and validation be documented. This is what was done, what was not, and where the numbers come from. No CMS file, row or description is stored in this repository; the files stay outside it.

### Sourcing

| Data | Where it came from | Status |
|---|---|---|
| NCCI PTP, practitioner and hospital outpatient, quarterly | Public CMS NCCI files, downloaded by the team into a folder outside the repository (`~/precept-data/ncci/<quarter>/`). Each table arrives as four parts (`f1` to `f4`) in both `.txt` and `.xlsx` | Loaded for 2027Q1 PRA and OPH and 2026Q4 PRA. **2026Q4 OPH part f1 was not provided** (parts f2 to f4 were, and were left out), so that table was not loaded |
| NCCI MUE, practitioner, outpatient and DME | Public CMS MUE files | Provided and loaded for **2027Q1 only** (PRA, OPH, DME, one CSV each, effective 01-01-2027). **Not provided for 2026Q4** |
| DE-SynPUF claims | CMS public synthetic Medicare claims | Carrier claims samples 1A and 1B provided and used (D-30 to D-32). **The outpatient file was not provided.** The folder also held the prescription drug events file and an OMOP version of the data, which this project does not read |
| Sample tables, benchmark tables and claim stream, test cases | Made up by `ingest.py --sample`, `bench.py`, `make_cases.py`. All codes are in the made-up ranges `Z0000-Z9999` and `Y0000-Y1999` | Everything measured in this repository uses these |

Rules and interpretations come from the sources listed at the top of this file. Where a Medicare source was silent the decision is labelled OUR-ASSUMPTION.

### Cleaning (what is changed before a row is used)

- The `.xlsx` twins are not read; only the `.txt` files are. A second copy of one file (`ccipra-v323r0-f1 2`) was compared byte for byte with the original and set aside, because loading both would duplicate the rows.
- Files are decoded as UTF-8, a byte-order mark is dropped, and a file containing a NUL byte is refused as binary.
- The preamble (copyright and column-title lines, 6 per PTP part) is skipped. Data starts at the first row that looks like data in any way, so a damaged first row is validated and refused instead of being mistaken for a header. Blank lines are counted and skipped.
- An empty deletion date or `*` means the edit has no end (stored as 99991231). Codes are kept as published and compared case-folded and trimmed (D-22). Nothing else is altered: no row is dropped, repaired or guessed.
- The four parts of a table are joined into one release. They are not de-duplicated, because an overlap between parts would be a data problem to report, not hide.

### Validation (what makes a file refuse)

One bad row refuses the whole release, and a refused folder registers nothing (D-37). Refusal reasons, with the file and row number but never the row text: FIELD_COUNT, BAD_CODE, SAME_CODE, BAD_EFFECTIVE_DATE, BAD_DELETION_DATE, DELETION_BEFORE_EFFECTIVE, BAD_INDICATOR (PTP); BAD_CODE, BAD_VALUE, BAD_MAI, NO_HEADER_ROW (MUE); BINARY_FILE, NO_DATA_ROWS, UNRECOGNISED_FILE. Every release is checked to reconcile: lines = preamble + blank + data rows = rows stored. Stored arrays are content-hashed and the hash is checked on every load (the break-it demo flips one byte to show it). An optional `manifest.json` can pin the expected row count of each release. The number of codes on possible edit loops is counted at ingestion (D-29).

### What the real PTP files showed (counts only)

| Release | Parts | Lines | Preamble | Data rows stored | Refused rows | Codes on possible loops |
|---|---|---|---|---|---|---|
| 2027Q1 PTP PRA | 4 | 2,641,880 | 24 | 2,641,856 | 0 | 7,540 |
| 2027Q1 PTP OPH | 4 | 1,871,959 | 24 | 1,871,935 | 0 | 7,066 |
| 2026Q4 PTP PRA | 4 | 2,637,669 | 24 | 2,637,645 | 0 | 7,534 |
| 2027Q1 MUE PRA | 1 | 15,277 | 2 | 15,275 | 0 | n/a |
| 2027Q1 MUE OPH | 1 | 15,227 | 2 | 15,225 | 0 | n/a |
| 2027Q1 MUE DME | 1 | 3,156 | 2 | 3,154 | 0 | n/a |

All six reconcile. An independent line count of the data-like rows in the 2027Q1 PRA parts gave 2,641,856, and an independent CSV count of the three MUE files gave 15,275, 15,225 and 3,154 distinct codes, each with 4 columns and an MAI starting 1, 2 or 3. The real MUE files start with a copyright text in one quoted cell that runs over several physical lines and ends in the column title; the loader counts it as 2 preamble records.

### Validating the engine itself

Two engines written separately from this file are compared on 120,000+ random lines and on every generated rule test. Expected-edit sets A (337 cases) and C (53) are written by the team's AI from these decisions; a sample was reviewed by two teammates (55 cases signed, 27 disputed, 947 of 1,057 lines with no reviewer); set B (real-row cases) has 16 PTP cases and 20 MUE cases built from the real 2027Q1 rows, none checked by hand. See LIMITATIONS.md.

## Code interfaces

What `reference.py` and the fast engine share, so either can be rewritten from this file and `schemas.py`.

- **Snapshot** (`store.LoadedSnapshot`): `snapshot_id`; `synthetic` (true for made-up sample data, which is when D-12 treats any Y code as E/M); `rules`, a tuple of `LoadedRule` (D-41); and `tables`, a dict keyed `(quarter, table, kind)` with `quarter` like `2027Q1`, `table` PRA, OPH or DME, `kind` `ptp` or `mue`. Each value is `{"release": int, "hash": str, "columns": {name: read-only numpy array}}`. One release per key.
- **PTP columns** (one row per period): `key` int64 = base-36 value of Column One times 36^5 plus the base-36 value of Column Two; `effective` and `deletion` int32 as YYYYMMDD (open end 99991231); `indicator` int8. **MUE columns**: `code` int32 (base-36 value), `value` int32, `mai` int8. Rows are sorted. Only PRA and OPH have PTP tables (D-03).
- **`reference.Tables(snapshot)`**: `ptp[(quarter, table)] = (release, {key: [(effective, deletion, indicator), ...]})` and `mue[(quarter, table)] = (release, {code: (value, mai)})`, codes as 5-character text.
- **`reference.evaluate(snapshot, lines, rules=None, tables=None) -> list[Result]`**: `lines` are `ClaimLine` with a unique `sequence_id`; the result list is in input order, one `Result` per line. `rules`, when given, replaces the snapshot's rules. `tables` is a prebuilt `Tables` for the same snapshot.
- **Edits on a result**: `quarter` and `release` name the table row version used. Custom-rule edits are the exception: ID `RULE-{rule_id}`, the rule's `rule_version`, release 0 (D-27).
