"""The overview's scorecard: every number is read from a saved result file, never typed into the page."""
import json
import re
import shutil
from pathlib import Path

import check
import scorecard
from test_fixes import row, sample, store  # noqa: F401  (fixtures)
from test_proof import api  # noqa: F401

HERE = Path(__file__).parent


def by_key(card):
    return {c["key"]: c for c in card["criteria"]}


def test_the_five_ps3_criteria_and_their_weights():
    card = scorecard.build(HERE)
    assert [(c["key"], c["weight"]) for c in card["criteria"]] == [
        ("accuracy", 30), ("throughput", 25), ("reload", 20), ("quality", 15), ("rules", 10)]
    for c in card["criteria"]:
        assert c["headline"] and c["evidence"] and c["not_proven"], c["key"]
        assert all((HERE / f).exists() for f in c["files"]), c["files"]


def test_numbers_follow_the_result_files(tmp_path):
    for f in list(HERE.glob("*results.json")) + [HERE / n for n in ("gold_cases.csv", "engine.py", "engine_rules.py", ".coveragerc")] + list(HERE.glob("test_*.py")):
        shutil.copy(f, tmp_path)
    real = json.loads((tmp_path / "bench_real_results.json").read_text())
    real["cold"]["end_to_end_s"]["worst"] = 41.5
    (tmp_path / "bench_real_results.json").write_text(json.dumps(real))
    assert "41.5" in by_key(scorecard.build(tmp_path))["throughput"]["headline"]
    (tmp_path / "bench_real_results.json").unlink()
    missing = by_key(scorecard.build(tmp_path))["throughput"]
    assert missing["headline"] == "not measured" and missing["state"] == "missing"


def test_cases_a_reviewer_disputes_are_counted_and_shown(tmp_path):
    """Counted from the review files: another outcome than the key on any line disputes the case. GAPS.md lists the same cases."""
    listed = next(l for l in (HERE / "GAPS.md").read_text().splitlines() if "27 disputed" in l)
    assert scorecard.disputed(HERE) == set(re.findall(r"\b[AC]\d{3}\b", listed)) and len(scorecard.disputed(HERE)) == 27
    assert "27 cases are disputed" in by_key(scorecard.build(HERE))["accuracy"]["not_proven"]
    assert scorecard.disputed(tmp_path) == set()                                 # no review files, nothing claimed


def test_the_worst_run_is_the_worst_of_cold_and_warm():
    made = json.loads((HERE / "bench_results.json").read_text())
    worst = max(made["cold"]["end_to_end_s"]["worst"], made["warm"]["end_to_end_s"]["worst"])
    assert any(f"{worst:.2f} s" in e for e in by_key(scorecard.build(HERE))["throughput"]["evidence"] if e.startswith("Made-up"))


def test_the_speed_runs_carry_the_measured_seconds_and_the_limit():
    speed = scorecard.build(HERE)["speed"]
    read = lambda f: json.loads((HERE / f).read_text())
    assert speed["limit_s"] == 60 and len(speed["runs"]) == 4
    assert [r["seconds"] for r in speed["runs"]][2:] == [read("bench_full_path_results.json")["process_wall_s"]["worst"], read("bench_api_results.json")["total_s"]]
    assert all(r["name"] and r["machine"] for r in speed["runs"])


def test_an_accuracy_file_from_other_cases_is_called_stale(tmp_path):
    for f in list(HERE.glob("*results.json")) + [HERE / n for n in ("gold_cases.csv", "engine.py", "engine_rules.py", ".coveragerc")]:
        shutil.copy(f, tmp_path)
    assert by_key(scorecard.build(tmp_path))["accuracy"]["state"] == "measured"
    with (tmp_path / "gold_cases.csv").open("a") as f:
        f.write("\n")
    assert by_key(scorecard.build(tmp_path))["accuracy"]["state"] == "stale"


def test_the_saved_accuracy_file_belongs_to_the_current_engine_and_cases(tmp_path):
    saved = json.loads((HERE / "accuracy_results.json").read_text())
    assert saved["inputs"] == check.input_hashes(HERE), "run: python check.py --draft --json accuracy_results.json"
    assert saved["sets"]["A"]["cases"] == 337 and saved["sets"]["C"]["cases"] == 53
    assert saved["unreviewed_lines"] > 0 and saved["set_b"] == "not run"


def test_the_scorecard_needs_a_sign_in(api):
    assert [c["key"] for c in api.get("/scorecard").json()["criteria"]] == ["accuracy", "throughput", "reload", "quality", "rules"]
    api.headers.pop("Authorization")
    assert api.get("/scorecard").status_code == 401


# the rule form asks the server to say the rule back in words -----------------------------------
def test_describe_says_a_rule_in_words_or_lists_its_problems(api):
    good = api.post("/rules/describe", json={"rule": {"rule_id": "FORM-1", "codes": ["Z4001"], "min_units": 4, "action": "DENY", "citation": "p"}})
    assert good.json() == {"says": "Deny Z4001 with at least 4 units.", "problems": []}
    bad = api.post("/rules/describe", json={"rule": {"rule_id": "FORM-1", "codes": ["??"], "action": "PAY"}}).json()
    assert bad["says"] is None and any("bad code" in p for p in bad["problems"]) and any("DENY or REVIEW" in p for p in bad["problems"])
    assert api.get("/rules").json() == []        # nothing was saved


def test_the_real_tables_shown_are_the_ones_data_md_records(tmp_path):
    """Counts come from DATA.md, a gap is a table no count exists for, and the benchmark file must agree with DATA.md."""
    data = scorecard.build(HERE)["data"]
    held = {(r["quarter"], r["table"], r["source"]): r for r in data["tables"]}
    ran = json.loads((HERE / "bench_real_results.json").read_text())["tables"]
    for key, rows in ran.items():
        quarter, source, table = key.split()
        assert held[quarter, table.upper(), source]["rows"] == rows and held[quarter, table.upper(), source]["benchmarked"], key
    assert {k for k, r in held.items() if r["rows"] and not r["benchmarked"]} == {("2026Q4", "PTP", "PRA")}
    assert {k for k, r in held.items() if r["rows"] is None} == {("2026Q4", "PTP", "OPH"), ("2026Q4", "MUE", "PRA"), ("2026Q4", "MUE", "OPH"), ("2026Q4", "MUE", "DME")}
    assert data["rows"] == sum(r["rows"] or 0 for r in data["tables"]) and data["refused"] == 0
    assert scorecard.build(tmp_path)["data"]["tables"] == []                     # nothing recorded, nothing claimed
    assert "DATA.md" in (HERE / "Dockerfile").read_text()                        # the deployed page needs the record too
