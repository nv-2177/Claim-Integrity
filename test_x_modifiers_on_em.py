"""Transmittal 12601 (CR 13599, requirement 13599.2): for 77427, 92012-92014 and 99201-99499,
modifiers 59, XE, XP, XS and XU on that line are ignored from date of service 2024-06-04
(DATA.md D-12 addendum). The modifier on the other line still counts. Made-up tables only."""
import pytest

import check
import ingest
from store import Store

COVERED = ["77427", "92012", "92013", "92014", "99201", "99213", "99499"]
NOT_COVERED = ["92011", "99200", "99500", "77428", "92002"]
X = ["59", "XE", "XP", "XS", "XU"]


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    root = tmp_path_factory.mktemp("x") / "data"
    ingest.export_sample(check.HERE, root)                  # carries the SYNTHETIC marker
    codes = COVERED + NOT_COVERED + ["Y2001", "Y2002"]
    folder = root / "2024Q2" / "ptp_pra"
    folder.mkdir(parents=True)
    rows = ["Column 1"] + [f"Z1018\t{c}\t\t20200101\t*\t1\tx" for c in codes if c != "Y2002"]
    rows += ["Y2002\tZ1019\t\t20200101\t*\t1\tx"]
    (folder / "a.txt").write_text("\n".join(rows) + "\n")
    mue = root / "2024Q2" / "mue_pra"
    mue.mkdir()
    (mue / "a.csv").write_text("Code,MUE Values,MUE Adjudication Indicator\nZ9999,9,1\n")
    store = Store(root.parent / "store")
    ingest.load(root, store, "t")
    return store.load(store.create_snapshot("t"))


def lines(first, second, dos="2024-06-04"):
    """Column One line then Column Two line, same provider and day. Each is (code, modifiers)."""
    return [dict(claim_id="C", line_id=str(n), beneficiary="B1", provider="P1", dos=dos,
                 source="practitioner", code=code, modifiers=mods, units="1")
            for n, (code, mods) in enumerate((first, second), 1)]


RUNS = pytest.mark.parametrize("run", [check.run_engine, check.run_reference], ids=["engine", "reference"])


@RUNS
@pytest.mark.parametrize("code", COVERED)
@pytest.mark.parametrize("modifier", X)
def test_modifier_on_a_covered_column_two_line_is_ignored_and_the_pair_is_denied(snapshot, run, code, modifier):
    got = run(snapshot, lines(("Z1018", ""), (code, modifier)))
    assert got[2][0] == "DENY" and {k for k, _, _ in got[2][2]} == {"PTP"}


@RUNS
@pytest.mark.parametrize("code", NOT_COVERED)
def test_codes_outside_the_list_still_bypass(snapshot, run, code):
    got = run(snapshot, lines(("Z1018", ""), (code, "59")))
    assert got[2][0] == "PAY" and {k for k, _, _ in got[2][2]} == {"BYPASS"}


@RUNS
@pytest.mark.parametrize("modifier", X)
def test_modifier_on_a_covered_column_one_line_is_ignored(snapshot, run, modifier):
    got = run(snapshot, lines(("Y2002", modifier), ("Z1019", "")))   # sample Y codes follow the rule
    assert got[2][0] == "DENY"


@RUNS
def test_modifier_on_the_other_line_still_counts(snapshot, run):
    """Line-only reading (D-12 addendum): 59 on the non-E/M line bypasses even when the other line is E/M."""
    assert run(snapshot, lines(("Z1018", "59"), ("99213", "")))[2][0] == "PAY"
    assert run(snapshot, lines(("Y2002", ""), ("Z1019", "XS")))[2][0] == "PAY"
    assert run(snapshot, lines(("Z1018", "XE"), ("Y2001", "")))[2][0] == "PAY"


@RUNS
@pytest.mark.parametrize("code", ["99213", "Y2001"])
def test_other_modifiers_on_the_covered_line_are_unchanged(snapshot, run, code):
    assert run(snapshot, lines(("Z1018", ""), (code, "LT")))[2][0] == "PAY"     # anatomic
    assert run(snapshot, lines(("Z1018", ""), (code, "25")))[2][0] == "PAY"     # D-12 E/M modifier
    assert run(snapshot, lines(("Z1018", ""), (code, "59 25")))[2][0] == "PAY"  # 25 still bypasses; 59 ignored


@RUNS
def test_the_rule_starts_on_2024_06_04(snapshot, run):
    before = run(snapshot, lines(("Z1018", ""), ("99213", "59"), dos="2024-06-03"))
    on = run(snapshot, lines(("Z1018", ""), ("99213", "59"), dos="2024-06-04"))
    assert before[2][0] == "PAY" and {k for k, _, _ in before[2][2]} == {"BYPASS"}
    assert on[2][0] == "DENY"


def test_custom_rules_still_see_the_modifier_as_billed(snapshot):
    """D-40: rules judge the line as billed, so a modifier that D-52 ignores for PTP still matches."""
    import reference
    import rules as R
    from engine import Engine
    from schemas import LoadedRule
    rule = LoadedRule(R.parse_rule(dict(rule_id="X59", modifiers_any=["59"], action="DENY", citation="c"), version=1))
    rows = lines(("Z1018", ""), ("99213", "59"))
    ref = reference.evaluate(snapshot, check.as_lines(rows), [rule])
    out = Engine(snapshot).with_rules([rule]).run(check.as_frame(rows))
    assert any(e.rule_id == "RULE-X59" for e in ref[1].edits)
    assert "RULE-X59" in out.edits.filter(out.edits["sequence_id"] == 2)["rule_id"].to_list()


def test_set_b_builder_expects_a_denial_when_59_is_on_a_covered_code(tmp_path):
    """Set B is derived from one table row without either engine; it must apply D-52 as well."""
    import build_real_cases
    root = tmp_path / "ncci"
    (root / "2026Q4" / "ptp_pra").mkdir(parents=True)
    (root / "2026Q4" / "mue_pra").mkdir()
    rows = ["Column 1"] + [f"Z10{i:02d}\t99213\t\t20200101\t*\t1\tx" for i in range(8)]
    (root / "2026Q4" / "ptp_pra" / "a.txt").write_text("\n".join(rows) + "\n")
    (root / "2026Q4" / "mue_pra" / "a.csv").write_text("Code,MUE Values,MUE Adjudication Indicator\nZ9999,9,1\n")
    cases = [r for r in build_real_cases.build(root) if r["title"].startswith("indicator 1 with 59")]
    assert cases
    second = [r for r in cases if r["line_no"] == 2]
    assert all(r["expected_disposition"] == "DENY" and r["expected_edits"].startswith("PTP:") for r in second)
