# Data, sources and decisions

## Sources (checked 2026-12-22)

- **[PM]** [Medicare NCCI Policy Manual, revision 1/1/2027](https://www.cms.gov/files/document/medicare-ncci-2027-full-policy-manual.pdf)
- **[TOOLS]** [MLN901346, How to Use the Medicare NCCI Tools, Nov 2022](https://www.cms.gov/outreach-and-education/medicare-learning-network-mln/mlnproducts/downloads/how-to-use-ncci-tools.pdf)
- **[MLN59]** [MLN1783722, Proper Use of Modifiers 59, XE, XP, XS, XU, Apr 2026](https://www.cms.gov/files/document/mln1783722-proper-use-modifiers-59-xe-xp-xs-xu.pdf)
- **[FAQ]** [Medicare NCCI FAQ Library](https://www.cms.gov/medicare/coding-billing/national-correct-coding-initiative-ncci-edits/medicare-ncci-faq-library)
- **[MTG]** [Medicaid NCCI Technical Guidance Manual, effective 02/28/2026](https://www.cms.gov/files/document/2026-medicaid-ncci-technical-guidance-manual-02282026.pdf)

`CMS-DOCUMENTED` means a Medicare source says it. `OUR-ASSUMPTION` covers our choices,
including anything borrowed from the **Medicaid** guidance [MTG] because we found no
Medicare text for it. **Status of every row: proposed, awaiting approval.**

## Decisions

| ID | Decision | Label | Source |
|----|----------|-------|--------|
| D-01 | Calendar quarter of the date of service picks the table release. Never the processing date. | OUR-ASSUMPTION | Project brief. Note: real contractors can apply retroactive changes from later files |
| D-02 | Practitioner claims use PRA tables, outpatient hospital claims OPH, DME claims the DME MUE table. | CMS-DOCUMENTED | TOOLS (2 PTP and 3 MUE provider types); PM Intro |
| D-03 | DME lines get **no PTP edit**: Medicare publishes no DME PTP table and PM does not list DME claims among PTP users. | OUR-ASSUMPTION | TOOLS, PM Intro |
| D-04 | A PTP edit is active from its effective date inclusive. | OUR-ASSUMPTION | MTG App. B |
| D-05 | Column One stays payable; Column Two is denied unless validly bypassed. | CMS-DOCUMENTED | PM Intro |
| D-06 | Modifier indicator 0: no modifier bypasses. | CMS-DOCUMENTED | PM Ch. I E |
| D-07 | Indicator 1: an NCCI PTP-associated modifier may bypass. | CMS-DOCUMENTED | PM Ch. I E |
| D-08 | Indicator 9, or deletion date equal to effective date: the edit is inactive (no denial, no bypass record). | CMS-DOCUMENTED (PM: 9 marks deletion = effective; TOOLS: 9 = no active edit) | PM Ch. I E; TOOLS p.11 |
| D-09 | The deletion date is the **last active day**: an edit applies on it and not after. | OUR-ASSUMPTION | MTG ("the last date that an edit is active") |
| D-10 | Listed modifiers: E1-E4, FA, F1-F9, TA, T1-T9, LT, RT, LC, LD, RC, LM, RI, 24, 25, 57, 58, 78, 79, 27, 59, 91, XE, XS, XP, XU. 22, 76, 77 and all others never bypass. | CMS-DOCUMENTED | PM Ch. I E |
| D-11 | 59, XE, XP, XS, XU may be on either line. | CMS-DOCUMENTED | MLN59 p.4 |
| D-12 | 24, 25, 27, 57 count only on an evaluation and management (E/M) line, in either column. E/M = 99202-99499, 92002-92014; in made-up sample data, any Y code. | OUR-ASSUMPTION | MTG states this for 25; 24, 27, 57 by analogy |
| D-13 | An anatomic modifier on either line bypasses, **except** when both lines share an anatomic modifier and neither has 58, 59, 78, 79, XE, XP, XS or XU. A shared site on a line carrying both LT and RT counts as shared. | OUR-ASSUMPTION | MTG App. B; PM Ch. I E on contralateral sites |
| D-14 | 58, 78, 79 and 91 count on either line. | OUR-ASSUMPTION | MTG ("appended to an appropriate code"); 91 is not restricted to lab codes by us |
| D-15 | PTP and day-level MUE group by claim source, beneficiary, provider and date of service, across claims. "Provider" is the provider ID as supplied. | CMS-DOCUMENTED for beneficiary, provider, date; OUR-ASSUMPTION for separating sources | PM Intro, Ch. I |
| D-16 | PTP and MUE are evaluated independently on billed lines. A line denied by one edit still acts as Column One (A denies B, B denies C: both denied). Every fired edit is reported; final disposition is DENY if any denying edit fired. | OUR-ASSUMPTION. **MTG says the opposite for Medicaid** (apply only if Column One is payable) | Project brief |
| D-17 | MAI 1: each line is tested alone; over the limit denies all units on that line. | CMS-DOCUMENTED | PM Ch. I V |
| D-18 | MAI 2 and 3: units of a code are summed per group (D-15); over the limit denies all units on all those lines. MAI 3 is marked reviewable on appeal; MAI 2 is absolute. | CMS-DOCUMENTED. FAQ says "on the current claim"; we follow PM ("for that date of service") | PM Ch. I V; FAQ |
| D-19 | A code absent from the MUE table has "no published MUE" (CMS keeps some confidential), which the trace states. | CMS-DOCUMENTED | TOOLS p.15; FAQ |
| D-20 | Invalid lines are quarantined with one reason, first match of: missing field, bad source, bad code, bad modifier, bad units, bad date, no loaded quarter. Valid: code `dddd[0-9A-Z]` or `Adddd`; at most 4 two-character modifiers; units a whole number 1-99999; date `YYYY-MM-DD` or `YYYYMMDD`. "No loaded quarter" includes a missing PTP or MUE table needed for that source. | OUR-ASSUMPTION | |
| D-21 | A quarantined line takes no part in any edit. | OUR-ASSUMPTION | |
| D-22 | Codes, modifiers and source are trimmed and case-folded; repeated modifiers count once; `2.0` units are accepted as 2. | OUR-ASSUMPTION | |
| D-23 | A well-formed code found in no table is processed and paid. | OUR-ASSUMPTION | |
| D-24 | Bypass is judged per pair of lines. A Column Two line is denied if **any** Column One line in its group pairs with it unbypassed. | OUR-ASSUMPTION | Keeps results independent of line order |
| D-25 | Duplicate input lines are separate lines with their own sequence IDs: they are edited, summed and reported, not dropped. | OUR-ASSUMPTION | |
| D-26 | Every bypass is recorded for audit. A bypass is not evidence of clinical justification. | CMS-DOCUMENTED | PM Ch. I E |
| D-27 | Rule IDs: `PTP-{PRA,OPH}-{col1}-{col2}`, `MUE-{PRA,OPH,DME}-{code}`; table version `{quarter}.r{release}`. | OUR-ASSUMPTION | |
| D-28 | MAI 1 denials are also appealable per PM; only MAI 3 is marked "reviewable" (brief). | OUR-ASSUMPTION | PM Intro says MAI 1 or 3 may be paid on appeal |

## Data handling

- Real CMS tables and set B live in `NCCI_DATA_DIR`, outside this repository.
- No CPT descriptions are stored or shown. CMS tables are never sent to an LLM.
- The repository's tables and cases use made-up codes only (`Z` procedure, `Y` E/M).
- Downloading CMS PTP/MUE files requires accepting the AMA licence. The team does this.

## Not yet verified

- The official problem statement (PS3.txt) has not been seen.
- Real CMS file layouts: `build_real_cases.py` follows the column order in TOOLS and MUE
  header names, and has only been run on made-up files.
- DE-SynPUF cleaning, date mapping and synthetic fields: documented when built (Phase 4).

## Table and case formats

- `sample_ptp.csv`, `sample_mue.csv`: three made-up quarters (2026Q3, 2026Q4, 2027Q1).
- `gold_cases.csv`: one row per claim line. `expected_edits` is `KIND:rule_id@version`,
  separated by `;`, where KIND is `PTP`, `MUE` or `BYPASS`. Reviewers put their name in
  `reviewer`; `make_cases.py` keeps it only while the case is unchanged.
