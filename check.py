"""Precision and recall of an engine on each test set, by edit type and indicator.

An expected edit matches only with the same line, edit type, rule ID, table version and
line disposition. Every miss is listed for sets A and C; set B prints case IDs only.

Usage: python check.py [--reference] [--draft] [--json FILE]
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import polars as pl

import ingest
import reference
from engine import COLUMNS, Engine
from schemas import ClaimLine
from store import Store

HERE = Path(__file__).resolve().parent


def sample_snapshot(folder: Path):
    ingest.export_sample(HERE, folder / "data")
    store = Store(folder / "store")
    ingest.load(folder / "data", store, "check")
    return store.load(store.create_snapshot("check"))


def as_frame(rows: list[dict]) -> pl.DataFrame:
    data = {c: [str(r.get(c, "")) for r in rows] for c in COLUMNS}
    data["sequence_id"] = list(range(1, len(rows) + 1))
    return pl.DataFrame(data, schema={**{c: pl.String for c in COLUMNS}, "sequence_id": pl.Int64})


UNDECIDED = ("QUARANTINED", "NOT_EVALUABLE")  # outcomes that carry a reason instead of edits


def as_lines(rows: list[dict]) -> list[ClaimLine]:
    return [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"],
                      r["source"], r["code"], tuple(r["modifiers"].split()), str(r["units"]), seq)
            for seq, r in enumerate(rows, 1)]


def run_engine(snapshot, rows):
    """{sequence_id: (disposition, quarantine, {(kind, rule_id, version)})}"""
    outcome = Engine(snapshot).run(as_frame(rows))
    edits = defaultdict(set)
    for e in outcome.edits.iter_rows(named=True):
        edits[e["sequence_id"]].add((e["kind"], e["rule_id"], f"{e['quarter']}.r{e['release']}"))
    return {r["sequence_id"]: (r["disposition"], r["reason"] or "", edits[r["sequence_id"]])
            for r in outcome.results.iter_rows(named=True)}


def run_reference(snapshot, rows):
    return {r.sequence_id: (r.disposition.value, r.reason.value if r.reason else "",
                            {(e.edit_type.value, e.rule_id, f"{e.quarter}.r{e.release}") for e in r.edits})
            for r in reference.evaluate(snapshot, as_lines(rows))}


def indicators(snapshot) -> dict[tuple[str, str], str]:
    """(rule_id, version) -> 'ind N' or 'MAI N'."""
    tables = reference.Tables(snapshot)
    out = {}
    for (quarter, table), (release, rows) in tables.mue.items():
        for code, (_, mai) in rows.items():
            out[f"MUE-{table}-{code}", f"{quarter}.r{release}"] = f"MAI {mai}"
    for (quarter, table), (release, rows) in tables.ptp.items():
        import numpy as np
        for key, periods in rows.items():
            a, b = (np.base_repr(v, 36).zfill(5) for v in divmod(key, 36 ** 5))
            out[f"PTP-{table}-{a}-{b}", f"{quarter}.r{release}"] = f"ind {periods[-1][2]}"
    return out


def score(snapshot, rows: list[dict], run) -> tuple[dict, list[str]]:
    """Counts [true positive, false positive, false negative] per bucket, and the misses."""
    kinds = indicators(snapshot)
    counts, misses = defaultdict(lambda: [0, 0, 0]), []
    cases = defaultdict(list)
    for r in rows:
        cases[r["case_id"]].append(r)
    for case_id, lines in cases.items():
        got = run(snapshot, lines)
        for seq, line in enumerate(lines, 1):
            disposition, quarantine, fired = got[seq]
            wanted = set()
            for text in filter(None, line["expected_edits"].split(";")):
                kind, ref = text.split(":")
                wanted.add((kind, *ref.split("@")))
            expect = (line["expected_disposition"], line["expected_reason"])
            actual = (disposition, quarantine)
            expected_items = {(e, expect[0]) for e in wanted}
            actual_items = {(e, actual[0]) for e in fired}
            if expect[0] in UNDECIDED:
                expected_items.add(((expect[0], expect[1], ""), expect[0]))
            if disposition in UNDECIDED:
                actual_items.add(((disposition, quarantine, ""), disposition))
            for slot, items in enumerate((expected_items & actual_items, actual_items - expected_items,
                                          expected_items - actual_items)):
                for (kind, rule, version), _ in items:
                    bucket = rule if kind in UNDECIDED else kinds.get((rule, version), "?")
                    counts[kind, bucket][slot] += 1
            if expected_items != actual_items or expect != actual:
                detail = "" if line["set"] == "B" else f" expected {expect[0]} {sorted(wanted)} got {disposition} {sorted(fired)}"
                misses.append(f"{case_id} line {seq}:{detail}")
    return counts, misses


def table(name: str, counts: dict) -> str:
    ratio = lambda a, b: f"{a / b:.4f}" if b else "n/a"
    lines = [f"set {name:<3}{'edit type':<14}{'indicator/reason':<18}{'expected':>9}{'precision':>11}{'recall':>9}"]
    total = [0, 0, 0]
    for (kind, bucket), (tp, fp, fn) in sorted(counts.items()):
        total = [total[0] + tp, total[1] + fp, total[2] + fn]
        lines.append(f"{'':<7}{kind:<14}{bucket:<18}{tp + fn:>9}{ratio(tp, tp + fp):>11}{ratio(tp, tp + fn):>9}")
    tp, fp, fn = total
    lines.append(f"{'':<7}{'all':<32}{tp + fn:>9}{ratio(tp, tp + fp):>11}{ratio(tp, tp + fn):>9}")
    return "\n".join(lines)


def load_cases() -> dict[str, list[dict]]:
    sets = defaultdict(list)
    with (HERE / "gold_cases.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sets[r["set"]].append(r)
    return sets


def input_hashes(root: Path) -> dict[str, str]:
    """What a saved accuracy file was made from; the overview calls it stale when these differ."""
    return {n: hashlib.sha256((Path(root) / n).read_bytes()).hexdigest() for n in ("gold_cases.csv", "engine.py", "engine_rules.py")}


def totals(rows: list[dict], counts: dict, misses: list[str]) -> dict:
    tp, fp, fn = (sum(c[i] for c in counts.values()) for i in range(3))
    return {"cases": len({r["case_id"] for r in rows}), "lines": len(rows), "expected": tp + fn, "missed_lines": len(misses),
            "precision": round(tp / (tp + fp), 4), "recall": round(tp / (tp + fn), 4)}


def main(argv: list[str]) -> int:
    run = run_reference if "--reference" in argv else run_engine
    failed, sets = 0, {}
    with tempfile.TemporaryDirectory() as folder:
        snapshot = sample_snapshot(Path(folder))
        for name, rows in sorted(load_cases().items()):
            counts, misses = score(snapshot, rows, run)
            sets[name] = totals(rows, counts, misses)
            print(table(name, counts))
            print(f"set {name}: {len({r['case_id'] for r in rows})} cases, {len(misses)} missed lines")
            for miss in misses:
                print("  MISS", miss)
            failed += len(misses)
    draft = "--draft" in argv
    root = os.environ.get("NCCI_DATA_DIR")
    set_b = Path(root) / "set_b_cases.csv" if root else None
    no_b = not set_b or not set_b.exists()
    cases = load_cases()
    if not no_b:
        with set_b.open(newline="", encoding="utf-8") as f:
            cases["B"] = list(csv.DictReader(f))
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "store")
            ingest.load(Path(root), store, "check")
            counts, misses = score(store.load(store.create_snapshot("check")), cases["B"], run)
        sets["B"] = totals(cases["B"], counts, misses)
        print(table("B", counts))
        print(f"set B: {len({r['case_id'] for r in cases['B']})} cases, {len(misses)} missed lines")
        for miss in misses:
            print("  MISS", miss)
        failed += len(misses)
    unreviewed = sum(1 for rows in cases.values() for r in rows if not r.get("reviewer", "").strip())
    if "--json" in argv:
        Path(argv[argv.index("--json") + 1]).write_text(json.dumps({
            "inputs": input_hashes(HERE), "engine": "reference" if "--reference" in argv else "fast", "sets": sets,
            "lines": sum(len(rows) for rows in cases.values()), "unreviewed_lines": unreviewed,
            "set_b": "not run" if no_b else "run"}, indent=1))
    if unreviewed:
        print(f"UNAPPROVED: {unreviewed} case lines have no reviewer sign-off")
    if no_b:
        print("set B: NOT RUN (needs real CMS files and set_b_cases.csv)")
    if (unreviewed or no_b) and draft:
        print("--draft: unreviewed cases and a missing set B are tolerated; this is not a release check")
    return 1 if failed or ((unreviewed or no_b) and not draft) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
