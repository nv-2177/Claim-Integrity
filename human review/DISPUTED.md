# The 27 disputed cases

The reviewer gave some line another outcome than the key. In all 27 the key follows DATA.md as written, and both engines give the
key's answer. That does not make the key right: where the decision is "our assumption", the team may decide otherwise.
Settle each one by reading the decision, then sign the case or change the key and DATA.md together.

| Case | Line | Tests | Code, units | Key | Reviewer | Reviewer's comment | Decision |
|---|---|---|---|---|---|---|---|
| A016 | 2 | practitioner-only pair ignored for outpatient | Z1014, 1 | PAY | DENY | Outpatient edit applies. | D-02 (CMS) |
| A017 | 2 | DME lines get no PTP edit | Z1002, 1 | PAY | DENY | DME edit applies to the second line. | D-03 (our assumption) |
| A113 | 2 | 59 cannot bypass indicator 0 | Z1002 59, 1 | DENY | PAY | Modifier 59 supports bypass. | D-06 (CMS) |
| A140 | 2 | 24 on non-E/M column one of E/M pair does not bypass | Y2001, 1 | DENY | PAY | Companion line remains payable under assumed bypass. | D-12 (our assumption) |
| A145 | 2 | 25 on non-E/M column one of E/M pair does not bypass | Y2001, 1 | DENY | PAY | Companion line remains payable under assumed bypass. | D-12 (our assumption) |
| A150 | 2 | 27 on non-E/M column one of E/M pair does not bypass | Y2001, 1 | DENY | PAY | Companion line remains payable under assumed bypass. | D-12 (our assumption) |
| A155 | 2 | 57 on non-E/M column one of E/M pair does not bypass | Y2001, 1 | DENY | PAY | Companion line remains payable under assumed bypass. | D-12 (our assumption) |
| A167 | 2 | different sites F1/F2 bypass | Z1004 F2, 1 | PAY | DENY | Distinct modifiers F1/F2 do not establish bypass. | D-13 (CMS) |
| A213 | 2 | same site plus 24 on the E/M line bypasses | Y2001 LT 24, 1 | PAY | DENY | Same-side modifier does not independently establish bypass. | D-13 (CMS); D-12 (our assumption) |
| A221 | 2 | mid-quarter edit, day before effective | Z1008, 1 | PAY | DENY | Effective-date edit applies. | D-04 (our assumption) |
| A229 | 2 | deletion at quarter end, day after deletion | Z1021, 1 | PAY | DENY | Date boundary edit applies. | D-09 (our assumption) |
| A231 | 2 | effective equals deletion is inactive on 2026-08-01 | Z1027, 1 | PAY | DENY | Edit applies to companion procedure. | D-08 (CMS) |
| A233 | 2 | pair added in Q4 file, 2026-09-30 | Z1012, 1 | PAY | DENY | Edit applies to companion procedure. | D-01 (our assumption) |
| A239 | 2 | 2026Q3 indicator 0 ignores 59 | Z1014 59, 1 | DENY | PAY | Modifier 59 supports bypass. | D-01 (our assumption) |
| A245 | 2 | different beneficiary does not pair | Z1002, 1 | PAY | DENY | Different beneficiary prevents same-claim matching. | D-15 (CMS) |
| A251 | 1 | column two listed before column one | Z1002, 1 | DENY | PAY | First procedure is payable. | D-05 (CMS) |
| A251 | 2 | column two listed before column one | Z1001, 1 | PAY | DENY | Procedure ordering triggers edit. | D-05 (CMS) |
| A252 | 3 | chain: denied B cannot deny C | Z1017, 1 | PAY | DENY | Downstream line affected by the denial chain. | D-16 (our assumption) |
| A253 | 3 | chain of four: C is payable so it denies D | Z1017, 1 | PAY | DENY | Downstream line affected by the chain. | D-16 (our assumption) |
| A263 | 1 | PRA MAI 2 limit 2: split lines summed over | Z4002, 2 | DENY | PAY | First service line is payable. | D-18 (CMS) |
| A263 | 2 | PRA MAI 2 limit 2: split lines summed over | Z4002 59, 1 | DENY | PAY | Modifier 59 supports bypass. | D-18 (CMS) |
| A285 | 1 | OPH MAI 2 limit 6: split lines summed over | Z4002, 6 | DENY | PAY | First outpatient service is payable. | D-18 (CMS) |
| A285 | 2 | OPH MAI 2 limit 6: split lines summed over | Z4002 59, 1 | DENY | PAY | Modifier 59 supports bypass. | D-18 (CMS) |
| A297 | 1 | DME MAI 2 limit 3: split lines summed over | Z5002, 3 | DENY | PAY | First DME service is payable. | D-18 (CMS) |
| A297 | 2 | DME MAI 2 limit 3: split lines summed over | Z5002 59, 1 | DENY | PAY | Modifier 59 supports bypass. | D-18 (CMS) |
| A313 | 1 | Q4 limit 4 | Z4005, 2 | PAY | DENY | Date boundary triggers edit. | D-01 (our assumption) |
| A324 | 1 | loop broken by a bypass resolves | Z1031, 1 | DENY | PAY | First procedure is payable. | D-29 (our assumption); D-16 (our assumption); D-11 (CMS) |
| A324 | 3 | loop broken by a bypass resolves | Z1033, 1 | PAY | DENY | Remaining line triggers edit. | D-29 (our assumption); D-16 (our assumption); D-11 (CMS) |
| C010 | 2 | date '2026-02-30' | Z1002, 1 | QUARANTINED | NOT_EVALUABLE | Invalid calendar date. | D-20 (our assumption) |
| C022 | 2 | empty code | (empty), 1 | QUARANTINED | NOT_EVALUABLE | Missing procedure code. | D-20 (our assumption) |
| C026 | 2 | modifiers '59 XE XS LT RT' | Z1002 59 XE XS LT RT, 1 | QUARANTINED | PAY | Modifier combination may support bypass; confirm CMS rule. | D-20 (our assumption) |
| C034 | 1 | quarantined column one cannot deny | Z1001, 0 | QUARANTINED | NOT_EVALUABLE | Zero units are invalid. | D-21 (our assumption) |
