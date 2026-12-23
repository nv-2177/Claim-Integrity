"""Writes sample_ptp.csv, sample_mue.csv and gold_cases.csv (test sets A and C).

All codes are made up (Z = procedure, Y = evaluation and management). Every expected
outcome is stated by hand in this file from DATA.md; nothing here matches claims.
A reviewer's name (and the author label that goes with the review) is kept on regeneration only while the case is unchanged.

Usage: python make_cases.py [output_dir]
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

QUARTERS = ("2026Q3", "2026Q4", "2027Q1")
DOS = {"2026Q3": "2026-08-20", "2026Q4": "2026-11-05", "2027Q1": "2027-02-10"}
D = DOS["2026Q4"]

ANATOMIC = ("E1", "E2", "E3", "E4", "FA", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8",
            "F9", "TA", "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9",
            "LT", "RT", "LC", "LD", "RC", "LM", "RI")
DISTINCT = ("59", "XE", "XP", "XS", "XU")
EM_ONLY = ("24", "25", "27", "57")
EITHER = ("58", "78", "79", "91")
LISTED = ANATOMIC + DISTINCT + EM_ONLY + EITHER
NEVER = ("22", "76", "77", "50", "26", "TC", "51", "GA")


def ptp_rows() -> list[dict]:
    rows = []

    def add(table, c1, c2, ind, eff="2020-01-01", dele="", quarters=QUARTERS):
        for q in quarters:
            rows.append(dict(quarter=q, release=1, table=table, column_one=c1, column_two=c2,
                             effective_date=eff, deletion_date=dele, modifier_indicator=ind))

    add("PRA", "Z1001", "Z1002", 0)
    add("PRA", "Z1003", "Z1004", 1)
    add("PRA", "Z1005", "Z1006", 9, "2020-01-01", "2020-01-01")
    add("PRA", "Z1007", "Z1008", 1, "2026-08-15")
    add("PRA", "Z1009", "Z1010", 1, quarters=("2026Q3",))
    add("PRA", "Z1009", "Z1010", 1, dele="2026-11-15", quarters=("2026Q4", "2027Q1"))
    add("PRA", "Z1011", "Z1012", 1, "2026-10-01", quarters=("2026Q4", "2027Q1"))
    add("PRA", "Z1013", "Z1014", 0, quarters=("2026Q3",))
    add("PRA", "Z1013", "Z1014", 1, quarters=("2026Q4", "2027Q1"))
    add("PRA", "Z1015", "Z1016", 1)
    add("PRA", "Z1016", "Z1017", 1)
    add("PRA", "Z1018", "Y2001", 1)
    add("PRA", "Y2002", "Z1019", 1)
    add("PRA", "Z1020", "Z1021", 1, "2026-07-01", "2026-09-30")
    add("PRA", "Z1022", "Z1023", 0, "2027-01-01", quarters=("2027Q1",))
    add("PRA", "Z1026", "Z1027", 1, "2026-08-01", "2026-08-01")
    add("PRA", "Z1017", "Z1028", 1)
    add("PRA", "Z1029", "Z1030", 1)
    add("PRA", "Z1031", "Z1032", 1)  # Z1031 -> Z1032 -> Z1033 -> Z1031 is a loop
    add("PRA", "Z1032", "Z1033", 1)
    add("PRA", "Z1033", "Z1031", 1)
    add("OPH", "Z1001", "Z1002", 1)
    add("OPH", "Z1003", "Z1004", 1)
    add("OPH", "Z3001", "Z3002", 0)
    add("OPH", "Z3003", "Y2003", 1)
    return rows


def mue_rows() -> list[dict]:
    rows = []

    def add(table, code, value, mai, quarters=QUARTERS):
        for q in quarters:
            rows.append(dict(quarter=q, release=1, table=table, code=code, value=value, mai=mai))

    add("PRA", "Z4001", 2, 1)
    add("PRA", "Z4002", 2, 2)
    add("PRA", "Z4003", 3, 3)
    add("PRA", "Z4004", 0, 3)
    add("PRA", "Z4005", 1, 1, ("2026Q3",))
    add("PRA", "Z4005", 4, 1, ("2026Q4", "2027Q1"))
    add("PRA", "Z4006", 5, 2, ("2026Q4", "2027Q1"))
    add("PRA", "Z4007", 100, 3)
    add("PRA", "Z1002", 1, 2)
    add("PRA", "Z1003", 5, 2)
    add("PRA", "Z1029", 2, 1)
    add("PRA", "Z1031", 2, 1)
    add("OPH", "Z1002", 1, 2)
    add("OPH", "Z4001", 4, 1)
    add("OPH", "Z4002", 6, 2)
    add("OPH", "Z4003", 1, 3)
    add("DME", "Z5001", 1, 1)
    add("DME", "Z5002", 3, 2)
    add("DME", "Z5003", 10, 3)
    return rows


FIELDS = ["case_id", "set", "title", "decisions", "line_no", "claim_id", "line_id",
          "beneficiary", "provider", "dos", "source", "code", "modifiers", "units",
          "expected_disposition", "expected_edits", "expected_reason", "author", "reviewer"]
cases: list[list[dict]] = []
_count = {"A": 0, "C": 0}


def quarter_of(dos: str) -> str:
    y, m = dos.replace("-", "")[:4], int(dos.replace("-", "")[4:6])
    return f"{y}Q{(m - 1) // 3 + 1}"


def L(code, mods="", units=1, exp="PAY", edits=(), q="", **kw) -> dict:
    """One line. edits are (kind, table, code[, column_two]); q is the expected quarantine."""
    return dict(code=code, modifiers=mods, units=units, exp=exp, edits=edits, q=q, **kw)


def deny(c1, c2, table="PRA"):
    return ("PTP", table, c1, c2)


def bypass(c1, c2, table="PRA"):
    return ("BYPASS", table, c1, c2)


def cycle(c1, c2, table="PRA"):
    return ("CYCLE", table, c1, c2)


def mue(code, table="PRA"):
    return ("MUE", table, code)


def case(test_set, title, decisions, *lines, dos=D, source="practitioner"):
    _count[test_set] += 1
    cid = f"{test_set}{_count[test_set]:03d}"
    rows = []
    for n, ln in enumerate(lines, 1):
        ldos = ln.get("dos", dos)
        edits = ";".join(f"{e[0]}:{'MUE' if e[0] == 'MUE' else 'PTP'}-{e[1]}-{'-'.join(e[2:])}"
                         f"@{quarter_of(ldos)}.r1" for e in ln["edits"])
        rows.append(dict(
            case_id=cid, set=test_set, title=title, decisions=decisions, line_no=n,
            claim_id=ln.get("claim", f"{cid}-C1"), line_id=ln.get("line", str(n)),
            beneficiary=ln.get("bene", "B1"), provider=ln.get("prov", "P1"), dos=ldos,
            source=ln.get("source", source), code=ln["code"], modifiers=ln["modifiers"],
            units=ln["units"], expected_disposition=ln["exp"], expected_edits=edits,
            expected_reason=ln["q"], author="ai-draft", reviewer=""))
    cases.append(rows)


def pair(title, decisions, c1, c2, outcome, m1="", m2="", table="PRA", test_set="A",
         dos=D, source="practitioner"):
    """Two lines; outcome is what happens to column two: deny, bypass or none."""
    second = {"deny": L(c2, m2, exp="DENY", edits=(deny(c1, c2, table),)),
              "bypass": L(c2, m2, edits=(bypass(c1, c2, table),)),
              "none": L(c2, m2)}[outcome]
    case(test_set, title, decisions, L(c1, m1), second, dos=dos, source=source)


def build_a() -> None:
    # Indicators and table types
    for q in QUARTERS:
        pair(f"indicator 0 denies, {q}", "D-05 D-06", "Z1001", "Z1002", "deny", dos=DOS[q])
        pair(f"indicator 1 denies without modifier, {q}", "D-07", "Z1003", "Z1004", "deny", dos=DOS[q])
        pair(f"indicator 9 never denies, {q}", "D-08", "Z1005", "Z1006", "none", dos=DOS[q])
        pair(f"indicator 9 with 59 is neither denial nor bypass, {q}", "D-08", "Z1005", "Z1006",
             "none", m2="59", dos=DOS[q])
    pair("same pair is indicator 1 in outpatient table", "D-02", "Z1001", "Z1002", "bypass",
         m2="59", table="OPH", source="outpatient")
    pair("outpatient pair denies", "D-02", "Z3001", "Z3002", "deny", table="OPH", source="outpatient")
    pair("outpatient-only pair ignored for practitioner", "D-02", "Z3001", "Z3002", "none")
    pair("practitioner-only pair ignored for outpatient", "D-02", "Z1013", "Z1014", "none",
         source="outpatient")
    pair("DME lines get no PTP edit", "D-03", "Z1001", "Z1002", "none", source="dme")

    # Every listed modifier, on each column, against indicator 1 and indicator 0
    for m in ANATOMIC + DISTINCT + EITHER:
        ref = "D-11" if m in DISTINCT else "D-13" if m in ANATOMIC else "D-14"
        pair(f"{m} on column two bypasses", ref, "Z1003", "Z1004", "bypass", m2=m)
        pair(f"{m} on column one bypasses", ref, "Z1003", "Z1004", "bypass", m1=m)
        pair(f"{m} cannot bypass indicator 0", "D-06", "Z1001", "Z1002", "deny", m2=m)
    for m in EM_ONLY:
        pair(f"{m} on E/M column two bypasses", "D-12", "Z1018", "Y2001", "bypass", m2=m)
        pair(f"{m} on E/M column one bypasses", "D-12", "Y2002", "Z1019", "bypass", m1=m)
        pair(f"{m} on non-E/M column one of E/M pair does not bypass", "D-12", "Z1018", "Y2001",
             "deny", m1=m)
        pair(f"{m} on non-E/M lines does not bypass", "D-12", "Z1003", "Z1004", "deny", m2=m)
        pair(f"{m} cannot bypass indicator 0", "D-06", "Z1001", "Z1002", "deny", m2=m)
    for m in NEVER:
        pair(f"{m} does not bypass", "D-10", "Z1003", "Z1004", "deny", m2=m)

    # Anatomic modifiers on both lines
    for a, b in (("LT", "RT"), ("F1", "F2"), ("E1", "E3"), ("T1", "TA"), ("LC", "RC"), ("FA", "F5")):
        pair(f"different sites {a}/{b} bypass", "D-13", "Z1003", "Z1004", "bypass", a, b)
    for a in ANATOMIC:
        pair(f"same site {a} on both lines denies", "D-13", "Z1003", "Z1004", "deny", a, a)
    for m in DISTINCT + EITHER:
        pair(f"same site plus {m} bypasses", "D-13", "Z1003", "Z1004", "bypass", "LT", f"LT {m}")
    pair("same site plus 76 still denies", "D-13", "Z1003", "Z1004", "deny", "LT", "LT 76")
    for m in EM_ONLY:
        pair(f"same site plus {m} on the E/M line bypasses", "D-13 D-12", "Z1018", "Y2001",
             "bypass", "LT", f"LT {m}")
        pair(f"same site plus {m} on a non-E/M line denies", "D-13 D-12", "Z1003", "Z1004",
             "deny", "LT", f"LT {m}")

    # Effective dates, deletion dates, quarter edges
    for dos, out, what in (("2026-08-14", "none", "day before effective"),
                           ("2026-08-15", "deny", "on effective date"),
                           ("2026-08-16", "deny", "day after effective")):
        pair(f"mid-quarter edit, {what}", "D-04", "Z1007", "Z1008", out, dos=dos)
    for dos, out, what in (("2026-11-14", "deny", "day before deletion"),
                           ("2026-11-15", "deny", "on deletion date"),
                           ("2026-11-16", "none", "day after deletion")):
        pair(f"deletion date, {what}", "D-09", "Z1009", "Z1010", out, dos=dos)
    for dos, out, what in (("2026-07-01", "deny", "first day"), ("2026-09-30", "deny", "deletion day"),
                           ("2026-10-01", "none", "day after deletion")):
        pair(f"deletion at quarter end, {what}", "D-09", "Z1020", "Z1021", out, dos=dos)
    for dos in ("2026-07-31", "2026-08-01", "2026-08-02"):
        pair(f"effective equals deletion is inactive on {dos}", "D-08", "Z1026", "Z1027", "none", dos=dos)
    for dos, out in (("2026-09-30", "none"), ("2026-10-01", "deny"), ("2027-01-01", "deny")):
        pair(f"pair added in Q4 file, {dos}", "D-01", "Z1011", "Z1012", out, dos=dos)
    for dos, out in (("2026-09-30", "none"), ("2026-12-31", "none"), ("2027-01-01", "deny")):
        pair(f"pair added in 2027Q1, {dos}", "D-01", "Z1022", "Z1023", out, dos=dos)
    pair("2026Q3 indicator 0 ignores 59", "D-01", "Z1013", "Z1014", "deny", m2="59", dos="2026-09-30")
    pair("2026Q4 indicator 1 honours 59", "D-01", "Z1013", "Z1014", "bypass", m2="59", dos="2026-10-01")
    for q in ("2026Q3", "2026Q4"):
        pair(f"deletion not yet published or past, {q}", "D-01", "Z1009", "Z1010", "deny",
             dos=DOS[q] if q == "2026Q3" else "2026-10-02")

    # Scope: who and when
    d2 = (deny("Z1001", "Z1002"),)
    for title, kw1, kw2 in (("across claims", {"claim": "X1"}, {"claim": "X2"}),
                            ("column two listed first claim", {"claim": "X9"}, {"claim": "X0"})):
        case("A", f"same day {title} denies", "D-15", L("Z1001", **kw1),
             L("Z1002", exp="DENY", edits=d2, **kw2))
    for title, kw in (("beneficiary", {"bene": "B2"}), ("provider", {"prov": "P2"}),
                      ("date", {"dos": "2026-11-06"}), ("source", {"source": "outpatient"})):
        case("A", f"different {title} does not pair", "D-15", L("Z1001"), L("Z1002", **kw))
    case("A", "column two alone pays", "D-05", L("Z1002"))
    case("A", "column one alone pays", "D-05", L("Z1001"))
    case("A", "column two listed before column one", "D-05",
         L("Z1002", exp="DENY", edits=d2), L("Z1001"))
    case("A", "chain: denied B cannot deny C", "D-16", L("Z1015"),
         L("Z1016", exp="DENY", edits=(deny("Z1015", "Z1016"),)), L("Z1017"))
    ab, cd = deny("Z1015", "Z1016"), deny("Z1017", "Z1028")
    case("A", "chain of four: C is payable so it denies D", "D-16", L("Z1015"),
         L("Z1016", exp="DENY", edits=(ab,)), L("Z1017"), L("Z1028", exp="DENY", edits=(cd,)))
    case("A", "chain of four listed in reverse", "D-16", L("Z1028", exp="DENY", edits=(cd,)),
         L("Z1017"), L("Z1016", exp="DENY", edits=(ab,)), L("Z1015"))
    case("A", "chain: 59 on B also bypasses B-C, where B is column one", "D-16 D-11", L("Z1015"),
         L("Z1016", "59", edits=(bypass("Z1015", "Z1016"),)),
         L("Z1017", edits=(bypass("Z1016", "Z1017"),)))

    # MUE: under, at and over each limit, every indicator and table
    tables = {"practitioner": ("PRA", (("Z4001", 2, 1), ("Z4002", 2, 2), ("Z4003", 3, 3), ("Z4007", 100, 3))),
              "outpatient": ("OPH", (("Z4001", 4, 1), ("Z4002", 6, 2), ("Z4003", 1, 3))),
              "dme": ("DME", (("Z5001", 1, 1), ("Z5002", 3, 2), ("Z5003", 10, 3)))}
    for source, (table, limits) in tables.items():
        for code, value, mai in limits:
            ref = "D-17" if mai == 1 else "D-18"
            over = (mue(code, table),)
            name = f"{table} MAI {mai} limit {value}"
            if value > 1:
                case("A", f"{name}: below", ref, L(code, units=value - 1), source=source)
            case("A", f"{name}: at", ref, L(code, units=value), source=source)
            case("A", f"{name}: one over", ref,
                 L(code, units=value + 1, exp="DENY", edits=over), source=source)
            if value > 1:
                split = (L(code, units=value, claim="S1"), L(code, "59", 1, claim="S2"))
                if mai == 1:
                    case("A", f"{name}: split lines each within limit pay", ref, *split, source=source)
                else:
                    case("A", f"{name}: split lines summed over", ref,
                         L(code, units=value, claim="S1", exp="DENY", edits=over),
                         L(code, "59", 1, claim="S2", exp="DENY", edits=over), source=source)
                    case("A", f"{name}: split lines summed at limit", ref,
                         L(code, units=value - 1), L(code, units=1), source=source)
        code, value, _ = limits[1]
        for title, kw in (("beneficiary", {"bene": "B2"}), ("provider", {"prov": "P2"}),
                          ("date", {"dos": "2026-11-06"})):
            case("A", f"{table} day sum not shared across {title}", "D-15",
                 L(code, units=value), L(code, units=value, **kw), source=source)
    case("A", "MAI 1: only the over-limit line is denied", "D-17", L("Z4001", units=1),
         L("Z4001", units=3, exp="DENY", edits=(mue("Z4001"),)))
    case("A", "limit zero denies one unit", "D-18", L("Z4004", exp="DENY", edits=(mue("Z4004"),)))
    for units in (1, 500, 99999):
        case("A", f"no published MUE, {units} units", "D-19", L("Z4999", units=units))
    case("A", "Q3 limit 1", "D-01", L("Z4005", units=2, exp="DENY", edits=(mue("Z4005"),)),
         dos="2026-09-30")
    case("A", "Q4 limit 4", "D-01", L("Z4005", units=2), dos="2026-10-01")
    case("A", "limit not yet published in Q3", "D-01 D-19", L("Z4006", units=9), dos="2026-09-30")
    case("A", "limit published from Q4", "D-01", L("Z4006", units=9, exp="DENY", edits=(mue("Z4006"),)),
         dos="2026-10-01")

    # PTP and MUE evaluated independently
    case("A", "one line fires both PTP and MUE", "D-16", L("Z1001"),
         L("Z1002", units=2, exp="DENY", edits=(deny("Z1001", "Z1002"), mue("Z1002"))))
    case("A", "bypassed PTP but MUE still denies", "D-16", L("Z1001"),
         L("Z1002", "59", 2, exp="DENY",
           edits=(bypass("Z1001", "Z1002", "OPH"), mue("Z1002", "OPH"))), source="outpatient")
    case("A", "column one denied by MUE still denies column two", "D-16",
         L("Z1003", units=6, exp="DENY", edits=(mue("Z1003"),)),
         L("Z1004"))
    build_eligibility()
    build_distinct()


def build_distinct() -> None:
    """D-12 addendum (Transmittal 12601): 59, XE, XP, XS, XU are ignored on an E/M line (sample Y
    codes count as E/M) from 2024-06-04; the modifier on the other line still counts."""
    for m in ("59", "XE", "XP", "XS", "XU"):
        pair(f"{m} on E/M column two is ignored", "D-12 D-11", "Z1018", "Y2001", "deny", m2=m)
    pair("59 on E/M column one is ignored", "D-12 D-11", "Y2002", "Z1019", "deny", m1="59")
    pair("XS on E/M column one is ignored", "D-12 D-11", "Y2002", "Z1019", "deny", m1="XS")
    pair("59 on non-E/M column one still bypasses", "D-12 D-11", "Z1018", "Y2001", "bypass", m1="59")
    pair("XE on non-E/M column two still bypasses", "D-12 D-11", "Y2002", "Z1019", "bypass", m2="XE")
    pair("25 with 59 on E/M column two: 25 bypasses, 59 is ignored", "D-12 D-13", "Z1018", "Y2001", "bypass", m2="25 59")
    pair("59 on E/M column two is ignored, outpatient", "D-12 D-11", "Z3003", "Y2003", "deny", m2="59",
         table="OPH", source="outpatient")


def build_eligibility() -> None:
    """D-16: which column-one lines are payable enough to deny anything."""
    day = (mue("Z1003"),)
    case("A", "day limit denies both column-one lines, column two pays", "D-16 D-18",
         L("Z1003", units=3, exp="DENY", edits=day), L("Z1003", units=3, exp="DENY", edits=day),
         L("Z1004"))
    over = (mue("Z1029"),)
    case("A", "one payable column-one line is enough to deny", "D-16 D-17 D-24",
         L("Z1029", units=3, exp="DENY", edits=over), L("Z1029", units=1),
         L("Z1030", exp="DENY", edits=(deny("Z1029", "Z1030"),)))
    case("A", "every column-one line over its line limit, column two pays", "D-16 D-17",
         L("Z1029", units=3, exp="DENY", edits=over), L("Z1029", units=4, exp="DENY", edits=over),
         L("Z1030"))
    case("A", "no bypass recorded when column one is not payable", "D-16",
         L("Z1029", units=3, exp="DENY", edits=over), L("Z1030", "59"))

    ab, bc, ca = ("Z1031", "Z1032"), ("Z1032", "Z1033"), ("Z1033", "Z1031")
    case("A", "three-code loop is flagged for review", "D-29",
         L("Z1031", exp="NOT_EVALUABLE", q="EDIT_LOOP", edits=(cycle(*ca),)), L("Z1032", exp="NOT_EVALUABLE", q="EDIT_LOOP", edits=(cycle(*ab),)),
         L("Z1033", exp="NOT_EVALUABLE", q="EDIT_LOOP", edits=(cycle(*bc),)))
    case("A", "loop broken by a bypass resolves", "D-29 D-16 D-11",
         L("Z1031", exp="DENY", edits=(deny(*ca),)),
         L("Z1032", "59"), L("Z1033", edits=(bypass(*bc),)))
    case("A", "loop broken by a line limit resolves", "D-29 D-16",
         L("Z1031", units=3, exp="DENY", edits=(mue("Z1031"),)), L("Z1032"),
         L("Z1033", exp="DENY", edits=(deny(*bc),)))
    case("A", "two codes of a loop are an ordinary pair", "D-29", L("Z1031"),
         L("Z1032", exp="DENY", edits=(deny(*ab),)))


def build_c() -> None:
    def bad(title, reason, decisions="D-20", **change):
        line = dict(code="Z1002", mods="", units=1)
        kw = {k: change.pop(k) for k in ("bene", "prov", "claim", "line", "dos", "source") if k in change}
        line.update(change)
        case("C", title, decisions, L("Z1001"),
             L(line["code"], line["mods"], line["units"], exp="NOT_EVALUABLE" if reason == "NO_QUARTER" else "QUARANTINED", q=reason, **kw))

    for units in ("0", "-1", "1.5", "", "abc", "1e3", "NaN", "100000"):
        bad(f"units {units!r}", "MISSING_FIELD" if units == "" else "BAD_UNITS", units=units)
    for dos in ("2026-13-01", "2026-02-30", "11/05/2026", "yesterday"):
        bad(f"date {dos!r}", "BAD_DATE", dos=dos)
    bad("empty date", "MISSING_FIELD", dos="")
    for dos in ("2026-06-30", "2027-04-01", "1999-01-01", "2099-01-01"):
        bad(f"no loaded quarter for {dos}", "NO_QUARTER", dos=dos)
    for code in ("Z10", "Z10022", "Z10-2", "ZZZZZ"):
        bad(f"code {code!r}", "BAD_CODE", code=code)
    bad("empty code", "MISSING_FIELD", code="")
    for mods in ("5", "599", "5!", "59 XE XS LT RT"):
        bad(f"modifiers {mods!r}", "BAD_MODIFIER", mods=mods)
    for key in ("bene", "prov", "claim", "line"):
        bad(f"missing {key}", "MISSING_FIELD", **{key: ""})
    bad("unknown source", "BAD_SOURCE", source="inpatient")
    bad("missing source", "MISSING_FIELD", source="")
    bad("two faults report the first in order", "BAD_CODE", code="Z1", units="0")

    case("C", "quarantined column one cannot deny", "D-21",
         L("Z1001", units="0", exp="QUARANTINED", q="BAD_UNITS"), L("Z1002"))
    case("C", "quarantined units not summed", "D-21",
         L("Z4002", units=2), L("Z4002", units="-5", exp="QUARANTINED", q="BAD_UNITS"))

    d2 = (deny("Z1001", "Z1002"),)
    case("C", "lower-case code and source are normalised", "D-22", L("z1001"),
         L("z1002", exp="DENY", edits=d2, source="PRACTITIONER"))
    case("C", "surrounding spaces are trimmed", "D-22", L(" Z1001 "),
         L("Z1002 ", exp="DENY", edits=d2))
    case("C", "lower-case modifier is normalised", "D-22", L("Z1003"),
         L("Z1004", "xs", edits=(bypass("Z1003", "Z1004"),)))
    case("C", "compact date form", "D-22", L("Z1001", dos="20261105"),
         L("Z1002", exp="DENY", edits=d2, dos="20261105"))
    case("C", "integer-valued decimal units accepted", "D-22", L("Z4002", units="2.0"))
    case("C", "unknown well-formed code pays", "D-23", L("Z8888", units=7))
    case("C", "unknown modifier is ignored", "D-10", L("Z1003"),
         L("Z1004", "QQ", exp="DENY", edits=(deny("Z1003", "Z1004"),)))
    case("C", "repeated modifier counts once", "D-22", L("Z1003"),
         L("Z1004", "59 59", edits=(bypass("Z1003", "Z1004"),)))
    case("C", "bypass and non-bypass modifiers together", "D-10", L("Z1003"),
         L("Z1004", "76 59", edits=(bypass("Z1003", "Z1004"),)))
    case("C", "contradictory LT and RT on one line", "D-13", L("Z1003", "LT"),
         L("Z1004", "LT RT", exp="DENY", edits=(deny("Z1003", "Z1004"),)))
    case("C", "one of two column-one sites matches", "D-24", L("Z1003", "RT"), L("Z1003", "LT"),
         L("Z1004", "LT", exp="DENY", edits=(deny("Z1003", "Z1004"),)))
    case("C", "59 on one column-one line does not cover the other", "D-24", L("Z1003", "59"),
         L("Z1003"), L("Z1004", exp="DENY", edits=(deny("Z1003", "Z1004"),)))
    case("C", "59 on one column-two line only", "D-24", L("Z1003"),
         L("Z1004", "59", edits=(bypass("Z1003", "Z1004"),)),
         L("Z1004", exp="DENY", edits=(deny("Z1003", "Z1004"),)))
    case("C", "duplicate column-one lines deny once", "D-25", L("Z1001", line="1"),
         L("Z1001", line="1"), L("Z1002", exp="DENY", edits=d2))
    both = d2 + (mue("Z1002"),)
    case("C", "duplicate column-two lines both denied by PTP and day limit", "D-25 D-16", L("Z1001"),
         L("Z1002", line="2", exp="DENY", edits=both), L("Z1002", line="2", exp="DENY", edits=both))
    case("C", "duplicate lines count toward day limit", "D-25",
         L("Z4002", units=2, line="1", exp="DENY", edits=(mue("Z4002"),)),
         L("Z4002", units=2, line="1", exp="DENY", edits=(mue("Z4002"),)))
    case("C", "duplicate lines within MAI 1 limit pay", "D-25",
         L("Z4001", units=2, line="1"), L("Z4001", units=2, line="1"))
    case("C", "large same-day group", "D-15", L("Z1001"),
         *[L("Z8888") for _ in range(300)], L("Z1002", exp="DENY", edits=d2))


def write(out: Path) -> None:
    cases.clear()
    _count.update(A=0, C=0)
    build_a()
    build_c()
    path = out / "gold_cases.csv"
    signed = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["reviewer"]:
                    signed.setdefault(r["case_id"], {"rows": [], "reviewer": r["reviewer"]})
                signed.get(r["case_id"], {"rows": []})["rows"].append(r)
    for rows in cases:
        old = signed.get(rows[0]["case_id"])
        strip = lambda rs: [{k: str(v) for k, v in r.items() if k not in ("reviewer", "author")} for r in rs]
        if old and strip(old["rows"]) == strip(rows):
            for r, kept in zip(rows, old["rows"]):
                r["reviewer"], r["author"] = old["reviewer"], kept["author"]
    for name, fields, data in (("gold_cases.csv", FIELDS, [r for c in cases for r in c]),
                               ("sample_ptp.csv", None, ptp_rows()),
                               ("sample_mue.csv", None, mue_rows())):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fields or list(data[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(data)
    print(f"set A: {_count['A']} cases, set C: {_count['C']} cases")


if __name__ == "__main__":
    write(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent)
