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
other rows are proposed. **The test cases are not approved**: a teammate reviews them
before the Phase 3 gate.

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
| D-11 | 59, XE, XP, XS, XU may be on either line. | CMS-DOCUMENTED | MLN59 p.4 |
| D-12 | 24, 25, 27, 57 count only on an evaluation and management (E/M) line, in either column. E/M = 99202-99499, 92002-92014; in made-up sample data, any Y code. Addendum: code G0463 counts as E/M for modifiers 25 and 27 only, and only on hospital outpatient lines (not 24 or 57, not practitioner lines). | OUR-ASSUMPTION | MTG states this for 25; 24, 27, 57 by analogy |
| D-13 | An anatomic modifier on either line bypasses, **except** when both lines carry the same anatomic modifier. Then only an additional PTP-associated modifier on one of the lines bypasses: 58, 59, 78, 79, 91, XE, XP, XS, XU, or 24/25/27/57 on an E/M line. | CMS-DOCUMENTED | R10878CP (s.20.9.1) |
| D-14 | 58, 78, 79 and 91 count on either line. | OUR-ASSUMPTION | R10878CP: "appropriately appended to one of the codes"; we do not test appropriateness |
| D-15 | PTP and day-level MUE group by claim source, beneficiary, provider and date of service, across claims. "Provider" is the provider ID as supplied. | CMS-DOCUMENTED for beneficiary, provider, date; OUR-ASSUMPTION for separating sources | PM Intro, Ch. I |
| D-16 | **A PTP edit applies only if the Column One line is eligible for payment**, meaning no MUE and no PTP edit denies it. So a denied B cannot deny C. A line denied by MUE cannot deny anything: for MAI 1 only the over-limit lines, for MAI 2/3 every line of that code and day. MUE still counts all billed units, including PTP-denied lines, and a PTP edit is still reported on a line MUE also denies. No bypass is recorded against an ineligible Column One. Quarantine (D-21) excludes a line; custom rules never change CMS eligibility. The result does not depend on line order: MUE is decided first, then eligibility is solved to a fixed point. | OUR-ASSUMPTION | MTG App. B (Medicaid technical guidance) |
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
| D-27 | Rule IDs: `PTP-{PRA,OPH}-{col1}-{col2}`, `MUE-{PRA,OPH,DME}-{code}`; table version `{quarter}.r{release}`. | OUR-ASSUMPTION | |
| D-28 | MUE denials with MAI 1 and MAI 3 are marked reviewable on appeal; MAI 2 is not. | CMS-DOCUMENTED | PM Intro (MAI 1 or 3 may be paid on appeal) |
| D-29 | If edits form a loop among lines present (A denies B denies C denies A) and nothing else settles it, D-16 has no answer. Those lines are neither denied nor silently paid: they are NOT_EVALUABLE with reason EDIT_LOOP, for manual review. | OUR-ASSUMPTION | No CMS source. Ingestion counts loops in each table |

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
| D-31 | DE-SynPUF modifiers and units are generated with seed 20261222 and listed in `synthetic_fields` with the date. Provider is `PRF_PHYSN_NPI_n` (carrier, per line) or `PRVDR_NUM` (outpatient). **Column names follow the codebook and are unverified against real files.** |
| D-32 | 2% of DE-SynPUF lines are copied as synthetic DME lines. |
| D-33 | The benchmark stream is entirely made up. 2% of same-day groups get a labelled injected PTP or MUE scenario taken from the 2027 Q1 practitioner tables; not all fire, because the group may be another quarter or source. Natural and injected rates are reported separately. |
| D-34 | A late line makes its whole same-day group be decided again with the snapshot then in service. Lines whose outcome changes get a new version superseding the old. |
| D-35 | Reload: compile in a separate process, verify array hashes, require both engines to agree on sample cases from the new tables, then swap one reference. A batch keeps the engine it started with. A refused file changes nothing. |
| D-36 | A store holds either made-up sample data or real data, never both. Sample folders carry a `SYNTHETIC` marker file; loading a folder of the other kind into the store is refused. |
| D-37 | A folder is loaded whole or not at all: if any release in it is refused (or a file in a table folder is not readable by the loader), every refusal is audited and nothing from that folder is registered, so it can never reach a later snapshot. |
| D-38 | Outcomes are PAY, DENY, NOT_EVALUABLE and QUARANTINED. QUARANTINED is invalid input only (reasons in D-20). NOT_EVALUABLE is a valid line the engine cannot decide, always with a reason: NO_QUARTER (no table held for the date and source) or EDIT_LOOP (D-29). A DENY from MUE or PTP takes precedence over EDIT_LOOP. |

## Data handling

- Real CMS tables and set B live in `NCCI_DATA_DIR`, outside this repository.
- No CPT descriptions are stored or shown. CMS tables are never sent to an LLM.
- The repository's tables and cases use made-up codes only (`Z` procedure, `Y` E/M).
- Downloading CMS PTP/MUE files requires accepting the AMA licence. The team does this.

## Not yet verified

- The official problem statement (PS3.txt) has not been seen.
- Real CMS file layouts: `build_real_cases.py` follows the column order in TOOLS and MUE
  header names, and has only been run on made-up files.
- DE-SynPUF loading has only run on made-up files; no edit scenarios are injected into it yet.

## Table and case formats

- `sample_ptp.csv`, `sample_mue.csv`: three made-up quarters (2026Q3, 2026Q4, 2027Q1).
- `gold_cases.csv`: one row per claim line. `expected_edits` is `KIND:rule_id@version`,
  separated by `;`, where KIND is `PTP`, `MUE`, `BYPASS` or `CYCLE`. Reviewers put their name in
  `reviewer`; `make_cases.py` keeps it only while the case is unchanged.
