"""The problem statement's five criteria next to what was measured, read from the saved result files.

No number is written here: a missing file says "not measured", and an accuracy file made from
other cases or another engine says "stale". The sentences under `not_proven` are the open points
from LIMITATIONS.md.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import check


def _read(root: Path, name: str) -> dict | None:
    path = root / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _where(machine: dict | None) -> str:
    if not machine:
        return "machine not recorded"
    system = "Apple arm laptop" if "macOS" in machine["platform"] else "Linux server" if "Linux" in machine["platform"] else machine["platform"]
    return f"{system}, {machine['physical_cores'] or machine['logical_cores']} cores, {machine['ram_gb']:.0f} GB"


def disputed(root: Path) -> set[str]:
    """Cases where a reviewer gave some line another outcome than the key, counted from the review files."""
    reviews = sorted((root / "human review").glob("review_*.csv"))
    if not reviews:
        return set()
    rows = lambda path: csv.DictReader(path.open(encoding="utf-8", newline=""))
    key = {(r["case_id"], r["line_no"]): r["expected_disposition"] for r in rows(root / "gold_cases.csv")}
    return {r["case_id"] for path in reviews for r in rows(path) if r["my_disposition"] != key[r["case_id"], r["line_no"]]}


def _accuracy(root: Path) -> dict:
    saved = _read(root, "accuracy_results.json")
    if not saved:
        return {"headline": "not measured", "state": "missing", "evidence": ["Run python check.py --draft --json accuracy_results.json"],
                "not_proven": "Nothing is measured yet."}
    sets = saved["sets"]
    open_cases = len(disputed(root))
    return {"headline": f"precision {min(s['precision'] for s in sets.values()):.4f}, recall {min(s['recall'] for s in sets.values()):.4f}",
            "state": "measured" if saved["inputs"] == check.input_hashes(root) else "stale",
            "evidence": [f"Set {k}: {s['cases']} cases, {s['expected']} expected edits and outcomes, {s['missed_lines']} missed lines" for k, s in sets.items()]
            + ["Modifier exceptions and MUE indicators are scored separately (python check.py)"],
            "not_proven": f"The cases are made up, and {saved['unreviewed_lines']} of {saved['lines']:,} case lines have no human reviewer. "
                          + (f"{open_cases} cases are disputed: a reviewer's answer differs from the key. " if open_cases else "") +
                          "Set B (real rows) runs only where the CMS files are."}


def _worst(r: dict) -> float:
    return max(r[k]["end_to_end_s"]["worst"] for k in ("cold", "warm"))


def _throughput(root: Path) -> dict:
    real, made, full, api = (_read(root, f) for f in ("bench_real_results.json", "bench_results.json",
                                                      "bench_full_path_results.json", "bench_api_results.json"))
    evidence = []
    if made:
        evidence.append(f"Made-up tables, tables loaded, Parquet in, results written: {_worst(made):.2f} s ({_where(made['machine'])})")
    if full:
        evidence.append(f"CSV in, one explanation per edit, process start included: {full['process_wall_s']['worst']:.2f} s ({_where(full['machine'])})")
    if api:
        evidence.append(f"Through POST /claims/stream, one client: {api['total_s']:.1f} s, {'under' if api['under_60_s'] else 'over'} 60 s ({_where(api['machine'])})")
    if not real:
        return {"headline": "not measured", "state": "missing", "evidence": evidence or ["Run python bench.py"], "not_proven": "Nothing is measured on real tables."}
    return {"headline": f"{real['lines']:,} lines in {_worst(real):.2f} s", "state": "measured",
            "evidence": [f"Real 2027Q1 CMS tables, table load included, worst of 10 runs ({_where(real['machine'])})", *evidence],
            "not_proven": "The headline run reads Parquet and writes no explanation text. Units and modifiers in it are synthetic."}


def _reload(root: Path) -> dict:
    new, swap = _read(root, "new_quarter_results.json"), _read(root, "reload_real_results.json")
    evidence = []
    if swap:
        r = swap["reload"]
        evidence.append(f"Replacement releases on real tables: {r['reloads_completed']} reloads, {r['lost']} lost, longest pause {r['longest_processing_pause_ms']} ms")
    if not new:
        return {"headline": "not measured", "state": "missing", "evidence": evidence or ["Run python bench.py --new-quarter"], "not_proven": "No new quarter was loaded under load."}
    again = new["earlier_quarters_decided_again"]
    return {"headline": f"{new['lost']} lost, {new['duplicated']} duplicated while {new['new_quarter']} loaded", "state": "measured",
            "evidence": [f"{new['input_lines']:,} lines; {new['batches_finished_while_loading']} batches finished during the load; longest pause {new['longest_processing_pause_ms']} ms",
                         f"{new['edits_from_wrong_quarter']} edits from a wrong quarter; {again['changed']} of {again['lines']:,} earlier results changed", *evidence],
            "not_proven": "The new-quarter load used made-up tables. No second complete quarter of real CMS files is held."}


def _quality(root: Path) -> dict:
    files = sorted(root.glob("test_*.py"))
    count = sum(len(re.findall(r"^def test_", f.read_text(encoding="utf-8"), re.M)) for f in files)
    gate = re.search(r"fail_under\s*=\s*(\d+)", (root / ".coveragerc").read_text()) if (root / ".coveragerc").exists() else None
    mutants = _read(root, "mutation_results.json")
    return {"headline": f"{count} test functions in {len(files)} files" if files else "not measured", "state": "measured" if files else "missing",
            "evidence": ([f"CI fails under {gate[1]}% coverage"] if gate else []) + (["Mutation testing: results in mutation_results.json"] if mutants else [])
            + ["Two engines written separately are compared on random lines"],
            "not_proven": "No person has reviewed the code. Both engines came from the same decision log."}


def _rules(root: Path) -> dict:
    r = _read(root, "rules_bench_results.json")
    return {"headline": "plain words, versions, conflicts, simulation", "state": "measured" if r else "missing",
            "evidence": ["Every rule passes generated tests, a second person and a simulation before it goes live"]
            + ([f"{r['rules_active']} rules live at once: {r['lines']:,} lines in {r['with_rules']['worst']:.2f} s, {r['accuracy_on_benchmarked_path']['disagreements']} disagreements"] if r else []),
            "not_proven": "Drafting by a language model has never run against the real service. No new user has been timed."}


CRITERIA = (
    ("accuracy", "Edit accuracy", 30, "claims", _accuracy, ("accuracy_results.json", "gold_cases.csv")),
    ("throughput", "Throughput", 25, "command", _throughput, ("bench_real_results.json", "bench_results.json", "bench_full_path_results.json", "bench_api_results.json")),
    ("reload", "Hot reload and temporal correctness", 20, "releases", _reload, ("new_quarter_results.json", "reload_real_results.json")),
    ("quality", "Code quality and test coverage", 15, "proof", _quality, (".coveragerc",)),
    ("rules", "Rule editor", 10, "rules", _rules, ("rules_bench_results.json",)),
)


def _speed(root: Path) -> dict:
    """The worst run of each benchmark, for the chart against the 60-second limit."""
    runs = []
    for name, file, seconds in (("Real 2027Q1 tables, Parquet in", "bench_real_results.json", _worst),
                                ("Made-up tables, Parquet in", "bench_results.json", _worst),
                                ("Made-up tables, CSV in, explanations written", "bench_full_path_results.json", lambda r: r["process_wall_s"]["worst"]),
                                ("Made-up tables, through the web API, one client", "bench_api_results.json", lambda r: r["total_s"])):
        saved = _read(root, file)
        if saved:
            runs.append({"name": name, "file": file, "seconds": seconds(saved), "machine": _where(saved["machine"])})
    return {"limit_s": 60, "runs": runs}


def _data(root: Path) -> dict:
    """The real CMS tables, from the counts DATA.md records. A table of a recorded quarter without a count is a gap."""
    file = root / "DATA.md"
    text = file.read_text(encoding="utf-8") if file.exists() else ""
    counted = {(q, table, source): (int(rows.replace(",", "")), int(refused.replace(",", ""))) for q, table, source, rows, refused in
               re.findall(r"^\| (\d{4}Q\d) (PTP|MUE) (\w+) \| \d+ \| [\d,]+ \| \d+ \| ([\d,]+) \| ([\d,]+) \|", text, re.M)}
    bench = _read(root, "bench_real_results.json") or {"tables": {}, "lines": 0}
    kinds = (("PTP", "PRA"), ("PTP", "OPH"), ("MUE", "PRA"), ("MUE", "OPH"), ("MUE", "DME"))
    tables = [{"quarter": q, "table": table, "source": source, "rows": counted.get((q, table, source), (None,))[0],
               "benchmarked": f"{q} {source} {table.lower()}" in bench["tables"]}
              for q in sorted({k[0] for k in counted}) for table, source in kinds]
    return {"tables": tables, "rows": sum(n for n, _ in counted.values()), "refused": sum(n for _, n in counted.values()), "claim_lines": bench["lines"]}


def build(root: Path) -> dict:
    root = Path(root)
    return {"data": _data(root), "speed": _speed(root), "criteria": [{"key": key, "name": name, "weight": weight, "tab": tab, "files": list(files), **make(root)}
                         for key, name, weight, tab, make, files in CRITERIA]}
