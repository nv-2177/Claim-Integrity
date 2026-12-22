"""Phase 1: the truth set and contracts are complete and self-consistent.
No engine exists yet, so nothing here measures accuracy."""
import csv
import re
from collections import defaultdict
from pathlib import Path

import build_real_cases
import make_cases

HERE = Path(__file__).parent


def read(name):
    with (HERE / name).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


GOLD = read("gold_cases.csv")
PTP = read("sample_ptp.csv")
MUE = read("sample_mue.csv")


def cases(test_set):
    grouped = defaultdict(list)
    for r in GOLD:
        if r["set"] == test_set:
            grouped[r["case_id"]].append(r)
    return grouped


def test_set_sizes():
    assert len(cases("A")) >= 200
    assert len(cases("C")) >= 50


def test_three_quarters_and_every_indicator():
    assert {r["quarter"] for r in PTP} == {r["quarter"] for r in MUE} == set(make_cases.QUARTERS)
    assert {r["modifier_indicator"] for r in PTP} == {"0", "1", "9"}
    assert {r["mai"] for r in MUE} == {"1", "2", "3"}
    assert {r["table"] for r in MUE} == {"PRA", "OPH", "DME"}
    assert {r["table"] for r in PTP} == {"PRA", "OPH"}


def test_only_made_up_codes():
    codes = [r["column_one"] for r in PTP] + [r["column_two"] for r in PTP] + [r["code"] for r in MUE]
    assert all(re.fullmatch(r"[YZ]\d{4}", c) for c in codes)


def test_no_duplicate_table_rows():
    ptp = [(r["quarter"], r["table"], r["column_one"], r["column_two"]) for r in PTP]
    mue = [(r["quarter"], r["table"], r["code"]) for r in MUE]
    assert len(ptp) == len(set(ptp)) and len(mue) == len(set(mue))


def test_every_listed_modifier_is_exercised_in_a_bypass():
    bypassed = set()
    for rows in cases("A").values():
        if any("BYPASS" in r["expected_edits"] for r in rows):
            bypassed.update(m for r in rows for m in r["modifiers"].split())
    assert set(make_cases.LISTED) <= bypassed


def test_same_anatomic_modifier_on_both_lines_is_expected_to_deny():
    """Truth-set coverage for CMS R10878CP; the engines are held to it from Phase 3."""
    covered = set()
    for rows in cases("A").values():
        first, second = rows[0], rows[-1]
        if (len(rows) == 2 and first["modifiers"] == second["modifiers"] in make_cases.ANATOMIC
                and second["expected_disposition"] == "DENY" and second["code"] == "Z1004"):
            covered.add(second["modifiers"])
    assert covered == set(make_cases.ANATOMIC)


def test_expected_edits_point_at_real_rows():
    ptp = {f"PTP-{r['table']}-{r['column_one']}-{r['column_two']}@{r['quarter']}.r{r['release']}" for r in PTP}
    mue = {f"MUE-{r['table']}-{r['code']}@{r['quarter']}.r{r['release']}" for r in MUE}
    for r in GOLD:
        for edit in filter(None, r["expected_edits"].split(";")):
            kind, ref = edit.split(":")
            assert ref in (mue if kind == "MUE" else ptp), (r["case_id"], edit)
            code = r["code"].strip().upper()
            assert code in ref.split("@")[0].split("-")[2:], (r["case_id"], edit)


def test_disposition_matches_edits():
    for r in GOLD:
        denying = [e for e in r["expected_edits"].split(";") if e.startswith(("PTP:", "MUE:"))]
        if r["expected_disposition"] == "QUARANTINE":
            assert r["expected_quarantine"] and not r["expected_edits"], r["case_id"]
        else:
            assert not r["expected_quarantine"], r["case_id"]
            expected = "DENY" if denying else "FLAG" if "CYCLE:" in r["expected_edits"] else "PAY"
            assert r["expected_disposition"] == expected, r["case_id"]


def test_every_decision_cited_by_a_case_is_documented():
    documented = set(re.findall(r"^\| (D-\d\d) ", (HERE / "DATA.md").read_text(encoding="utf-8"), re.M))
    cited = {d for r in GOLD for d in r["decisions"].split()}
    assert cited <= documented, cited - documented


def test_checked_in_files_match_generator(tmp_path):
    make_cases.write(tmp_path)
    for name in ("sample_ptp.csv", "sample_mue.csv"):
        assert (tmp_path / name).read_text() == (HERE / name).read_text()
    strip = lambda rows: [{k: v for k, v in r.items() if k != "reviewer"} for r in rows]
    with (tmp_path / "gold_cases.csv").open(newline="", encoding="utf-8") as f:
        assert strip(csv.DictReader(f)) == strip(GOLD)


def test_reviewer_signoff_survives_only_unchanged_cases(tmp_path):
    make_cases.write(tmp_path)
    path = tmp_path / "gold_cases.csv"
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if r["case_id"] in ("A001", "A002"):
            r["reviewer"] = "R"
        if r["case_id"] == "A002":
            r["expected_disposition"] = "FLAG"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, make_cases.FIELDS)
        w.writeheader()
        w.writerows(rows)
    make_cases.write(tmp_path)
    with path.open(newline="", encoding="utf-8") as f:
        signed = {r["case_id"] for r in csv.DictReader(f) if r["reviewer"]}
    assert signed == {"A001"}


def test_set_b_builder_on_made_up_files(tmp_path):
    """Checks the script against the documented layout, not against real CMS files."""
    for quarter in ("2026Q4", "2027Q1"):
        for folder in ("ptp_pra", "ptp_oph", "mue_pra", "mue_oph", "mue_dme"):
            (tmp_path / quarter / folder).mkdir(parents=True)
        for table in ("pra", "oph"):
            lines = ["Column 1/Column 2 Edits", "Column 1\tColumn 2\t*\tEffective\tDeletion\tModifier\tRationale"]
            for i in range(10):
                lines += [f"Z{1000 + i}\tZ{2000 + i}\t\t20200101\t*\t0\tx",
                          f"Z{3000 + i}\tZ{4000 + i}\t\t20200101\t*\t1\tx",
                          f"Z{5000 + i}\tZ{6000 + i}\t\t20200101\t20261115\t1\tx",
                          f"Z{7000 + i}\tZ{8000 + i}\t\t20200101\t20200101\t9\tx"]
            (tmp_path / quarter / f"ptp_{table}" / "a.txt").write_text("\n".join(lines))
        for table in ("pra", "oph", "dme"):
            lines = ["Made-up preamble", "HCPCS/CPT Code,Practitioner Services MUE Values,MUE Adjudication Indicator,MUE Rationale"]
            lines += [f"Y{i:04d},{1 + i % 4},{1 + i % 3} Edit,x" for i in range(30)]
            (tmp_path / quarter / f"mue_{table}" / "a.csv").write_text("\n".join(lines))
    rows = build_real_cases.build(tmp_path)
    ids = {r["case_id"]: r["manual_section"] for r in rows}
    assert sum(s == build_real_cases.PTP_SECTION for s in ids.values()) == 20
    assert sum(s == build_real_cases.MUE_SECTION for s in ids.values()) == 20
    assert all(r["source_file"] and r["row_number"] and r["reviewer"] == "" for r in rows)
