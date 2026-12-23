"""Phase 1: the truth set and contracts are complete and self-consistent.
Phase 3: both engines against it and against each other."""
import csv
import json
import random
import re
import zlib
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest

import build_real_cases
import check
import engine
import ingest
import make_cases
from engine import Engine, explain
from store import Store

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
    """Truth-set coverage for CMS R10878CP."""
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
        if r["expected_disposition"] == "QUARANTINED" or r["expected_reason"] == "NO_QUARTER":
            assert r["expected_reason"] and not r["expected_edits"], r["case_id"]
        elif r["expected_reason"]:
            assert r["expected_reason"] == "EDIT_LOOP" and r["expected_disposition"] == "NOT_EVALUABLE", r["case_id"]
        else:
            expected = "DENY" if denying else "PAY"
            assert r["expected_disposition"] == expected, r["case_id"]


def test_every_decision_cited_by_a_case_is_documented():
    documented = set(re.findall(r"^\| (D-\d\d) ", (HERE / "DATA.md").read_text(encoding="utf-8"), re.M))
    cited = {d for r in GOLD for d in r["decisions"].split()}
    assert cited <= documented, cited - documented


def test_checked_in_files_match_generator(tmp_path):
    make_cases.write(tmp_path)
    for name in ("sample_ptp.csv", "sample_mue.csv"):
        assert (tmp_path / name).read_text() == (HERE / name).read_text()
    # a human-reviewed case carries its reviewer and a reviewed author label; nothing else may differ
    strip = lambda rows: [{k: ("ai-draft" if k == "author" and r["reviewer"] else v) for k, v in r.items() if k != "reviewer"}
                          for r in rows]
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
            r["expected_disposition"] = "NOT_EVALUABLE"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, make_cases.FIELDS)
        w.writeheader()
        w.writerows(rows)
    make_cases.write(tmp_path)
    with path.open(newline="", encoding="utf-8") as f:
        signed = {r["case_id"] for r in csv.DictReader(f) if r["reviewer"]}
    assert signed == {"A001"}


def test_reviewed_label_survives_with_the_reviewer_and_goes_when_the_case_changes(tmp_path):
    make_cases.write(tmp_path)
    path = tmp_path / "gold_cases.csv"
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if r["case_id"] in ("A001", "A002"):
            r["reviewer"], r["author"] = "R", "ai"
        if r["case_id"] == "A002":
            r["expected_disposition"] = "NOT_EVALUABLE"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, make_cases.FIELDS)
        w.writeheader()
        w.writerows(rows)
    make_cases.write(tmp_path)
    with path.open(newline="", encoding="utf-8") as f:
        out = {r["case_id"]: (r["reviewer"], r["author"]) for r in csv.DictReader(f) if r["case_id"] in ("A001", "A002")}
    assert out == {"A001": ("R", "ai"), "A002": ("", "ai-draft")}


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


# Phase 3: both engines against the truth set, and against each other ---------------

@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    return check.sample_snapshot(tmp_path_factory.mktemp("sample"))


@pytest.fixture(scope="module")
def dense_snapshot(tmp_path_factory):
    """Random made-up tables among few codes: many chains, loops, bypasses and limits."""
    rng = random.Random(7)
    root = tmp_path_factory.mktemp("dense")
    codes = [f"Z{i:04d}" for i in range(12)] + ["Y0001", "Y0002", "99213"]
    for quarter in ("2026Q4", "2027Q1"):
        for table in ("pra", "oph", "dme"):
            if table != "dme":
                folder = root / "data" / quarter / f"ptp_{table}"
                folder.mkdir(parents=True)
                lines = ["Column 1"]
                for a, b in rng.sample([(a, b) for a in codes for b in codes if a != b], 45):
                    start = rng.choice(["20200101", "20261101", "20270115"])
                    end = rng.choice(["*", "*", "*", "20261115", "20270131", start])
                    if end != "*" and end < start:
                        end = "*"
                    lines.append(f"{a}\t{b}\t\t{start}\t{end}\t{rng.choice('01119')}\tx")
                (folder / "a.txt").write_text("\n".join(lines) + "\n")
            folder = root / "data" / quarter / f"mue_{table}"
            folder.mkdir(parents=True)
            lines = ["Code,MUE Values,MUE Adjudication Indicator"]
            lines += [f"{c},{rng.randint(0, 6)},{rng.choice('123')}" for c in rng.sample(codes, 9)]
            (folder / "a.csv").write_text("\n".join(lines) + "\n")
    store = Store(root / "store")
    _, refused = ingest.load(root / "data", store, "test")
    assert not refused
    return store.load(store.create_snapshot("test"))


MODS = ["", "", "", "59", "XS", "LT", "RT", "LT RT", "LT 91", "F1", "25", "LT 25", "58", "76", "22",
        "xe", "QQ", "59 59", "1", "LT RT F1 F2 F3"]
CODES = [f"Z{i:04d}" for i in range(13)] + ["Y0001", "Y0002", "99213", "z0001", " Z0002 "]
BAD = dict(units=["0", "-1", "1.5", "", "abc", "100000", "2.0", "003", "1e2"],
           dos=["2026-02-30", "bad", "", "2026-06-30", "20261105", "2026-1-05"],
           code=["", "Z1", "ZZZZZ", "Z00012"], source=["inpatient", "", "DME"],
           beneficiary=["", "  "], provider=[""], claim_id=[""], line_id=[""])


def random_lines(n, seed, codes=CODES, bad_rate=0.03):
    rng = random.Random(seed)
    lines = []
    for i in range(n):
        line = dict(claim_id=f"C{i // 3}", line_id=str(i % 3), beneficiary=f"B{rng.randrange(n // 40 + 1)}",
                    provider=rng.choice(["P1", "P1", "P2"]),
                    dos=rng.choice(["2026-10-01", "2026-11-15", "2026-11-16", "2027-01-20", "2027-02-10"]),
                    source=rng.choice(["practitioner"] * 6 + ["outpatient"] * 2 + ["dme"]),
                    code=rng.choice(codes), modifiers=rng.choice(MODS),
                    units=str(rng.choice([1, 1, 1, 2, 3, 7])))
        if rng.random() < bad_rate:
            field = rng.choice(list(BAD))
            line[field] = rng.choice(BAD[field])
        lines.append(line)
        if rng.random() < 0.02:
            lines.append(dict(line))  # exact duplicate
    return lines


def differences(snapshot, lines):
    """Disagreements between the engines, each saved as a reproducible record."""
    fast, slow = check.run_engine(snapshot, lines), check.run_reference(snapshot, lines)
    bad = [seq for seq in slow if fast[seq] != slow[seq]]
    if bad:
        folder = HERE / ".local" / "disagreements"
        folder.mkdir(parents=True, exist_ok=True)
        group = lambda r: (r["source"], r["beneficiary"], r["provider"], r["dos"])
        for seq in bad[:20]:
            (folder / f"{snapshot.snapshot_id}-{seq}.json").write_text(json.dumps({
                "snapshot": snapshot.snapshot_id, "line": seq,
                "engine": str(fast[seq]), "reference": str(slow[seq]),
                "group": [r for r in lines if group(r) == group(lines[seq - 1])]}, indent=1))
    return bad


@pytest.mark.parametrize("name", ["A", "C"])
@pytest.mark.parametrize("run", [check.run_engine, check.run_reference], ids=["engine", "reference"])
def test_gold_precision_and_recall(snapshot, name, run):
    counts, misses = check.score(snapshot, check.load_cases()[name], run)
    assert not misses, misses[:10]
    assert all(fp == fn == 0 for _, fp, fn in counts.values())


def test_differential_on_dense_tables(dense_snapshot):
    lines = random_lines(100_000, seed=1)
    assert len(lines) >= 100_000
    bad = differences(dense_snapshot, lines)
    assert not bad, f"{len(bad)} disagreements saved under .local/disagreements"
    kinds = {kind for _, _, edits in check.run_engine(dense_snapshot, lines).values() for kind, _, _ in edits}
    assert kinds == {"PTP", "MUE", "BYPASS", "CYCLE"}  # the data really exercises every path


def test_differential_on_sample_tables(snapshot):
    codes = sorted({r["column_one"] for r in PTP} | {r["column_two"] for r in PTP} | {r["code"] for r in MUE})
    lines = random_lines(20_000, seed=2, codes=codes)
    assert not differences(snapshot, lines)


def test_line_order_never_changes_results(dense_snapshot):
    lines = random_lines(5_000, seed=3)
    order = list(range(len(lines)))
    random.Random(4).shuffle(order)
    straight = check.run_engine(dense_snapshot, lines)
    shuffled = check.run_engine(dense_snapshot, [lines[i] for i in order])
    assert all(shuffled[new] == straight[old + 1] for new, old in enumerate(order, 1))


@pytest.mark.parametrize("parts", [2, 7, 50])
def test_batch_size_never_changes_results(dense_snapshot, parts):
    lines = random_lines(3_000, seed=5)
    whole = check.run_engine(dense_snapshot, lines)
    group = lambda r: f"{r['source'].strip().lower()}|{r['beneficiary'].strip()}|{r['provider'].strip()}|{r['dos'].replace('-', '')}"
    for part in range(parts):
        picked = [i for i, r in enumerate(lines) if zlib.crc32(group(r).encode()) % parts == part]
        got = check.run_engine(dense_snapshot, [lines[i] for i in picked]) if picked else {}
        assert all(got[n] == whole[i + 1] for n, i in enumerate(picked, 1))


def test_large_group_of_distinct_codes(snapshot):
    lines = [dict(claim_id="C", line_id=str(i), beneficiary="B", provider="P", dos="2026-11-05",
                  source="practitioner", code=f"Q{i:04d}", modifiers="", units="1") for i in range(600)]
    lines += [dict(lines[0], code="Z1001"), dict(lines[0], code="Z1002")]
    got = check.run_engine(snapshot, lines)
    assert got[602][0] == "DENY" and sum(v[0] != "PAY" for v in got.values()) == 1


def test_empty_and_all_invalid_batches(snapshot):
    assert Engine(snapshot).run(check.as_frame([])).results.height == 0
    out = Engine(snapshot).run(check.as_frame([{}, {}]))
    assert out.results["disposition"].to_list() == ["QUARANTINED"] * 2 and out.edits.height == 0


def test_every_edit_renders_a_sentence(dense_snapshot):
    out = Engine(dense_snapshot).run(check.as_frame(random_lines(3_000, seed=6)))
    for edit in out.edits.iter_rows(named=True):
        assert edit["quarter"] in explain(edit)


@pytest.mark.parametrize("break_it", [
    lambda m: m.setattr(engine, "ANATOMIC_MASK", 0),          # forgets the same-site rule
    lambda m: m.setattr(engine, "EM_MASK", 0),                # lets 25 bypass on any line
    lambda m: m.setattr(engine._Pairs, "find", _exclusive_deletion(engine._Pairs.find)),
    lambda m: m.setattr(engine.Engine, "_solve", staticmethod(   # forgets D-16
        lambda n, k, l, over: np.ones(n, np.int8))),
], ids=["same-site", "em-only", "deletion-date", "chains"])
def test_a_broken_rule_is_caught_by_the_truth_set(snapshot, monkeypatch, break_it):
    break_it(monkeypatch)
    _, misses = check.score(snapshot, check.load_cases()["A"], check.run_engine)
    assert misses


def _exclusive_deletion(find):
    def broken(self, key, day):
        return find(self, key, day + 1)  # treats the deletion date as already inactive
    return broken


# DATA.md D-16 and D-29 addenda (decided 2026-12-23) ---------------------------------------

def _dense_rows(*lines):
    return [dict(claim_id=f"C{i}", line_id="1", beneficiary="B1", provider="P1", dos="2027-01-20",
                 source="practitioner", code=code, modifiers=mods, units=units)
            for i, (code, mods, units) in enumerate(lines)]


@pytest.mark.parametrize("run", [check.run_engine, check.run_reference], ids=["engine", "reference"])
def test_bypass_is_recorded_against_a_column_one_stuck_in_a_loop(dense_snapshot, run):
    """D-16: only an *ineligible* Column One hides a bypass. A looped line is undecided, not
    ineligible, so the bypass is still recorded (D-26)."""
    got = run(dense_snapshot, _dense_rows(("Z0001", "RT", 1), ("Z0001", "", 1), ("Z0010", "QQ", 2)))
    assert got[3] == ("NOT_EVALUABLE", "EDIT_LOOP", {("CYCLE", "PTP-PRA-Z0001-Z0010", "2027Q1.r1"),
                                                     ("BYPASS", "PTP-PRA-Z0001-Z0010", "2027Q1.r1")})


@pytest.mark.parametrize("run", [check.run_engine, check.run_reference], ids=["engine", "reference"])
def test_no_loop_edit_on_a_line_that_mue_already_denied(dense_snapshot, run):
    """D-29: a CYCLE edit marks a line left undecided. A line MUE denies is decided."""
    got = run(dense_snapshot, _dense_rows(("Z0009", "76", 3), ("Y0001", "", 1), ("Z0002", "76", 1)))
    assert got[1] == ("DENY", "", {("MUE", "MUE-PRA-Z0009", "2027Q1.r1")})
