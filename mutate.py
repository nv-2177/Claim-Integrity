"""Mutation testing: change one operator or constant in the decision code, run the tests, and
see whether they notice. A mutant the tests do not kill is either an equivalent change or a gap.

    python mutate.py [--per-file N] [--seed S] [--jobs J] [--files engine.py reference.py ...]

Mutations (one per copy): comparison operators (< <= > >= == !=), and/or, + and -, small integer
constants in comparisons, and `not`. Each mutant runs in a throw-away copy of the project, so
the real files are never touched. The five planted-bug checks in test_rules.py are separate
and test only rule generation; this checks the engines, the rule matcher and the verifier.
"""
from __future__ import annotations

import argparse
import ast
import json
import random
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGETS = {
    "engine.py": ["test_engine.py", "test_fixes.py", "test_rules.py", "test_proof.py", "test_mutation_gaps.py"],
    "engine_rules.py": ["test_rules.py", "test_mutation_gaps.py"],
    "reference.py": ["test_engine.py", "test_fixes.py", "test_rules.py", "test_proof.py", "test_mutation_gaps.py"],
    "rules.py": ["test_rules.py", "test_proof.py", "test_mutation_gaps.py"],
    "rulebook.py": ["test_rules.py", "test_rules_api.py", "test_auth.py", "test_mutation_gaps.py"],
    "verify.py": ["test_proof.py", "test_mutation_gaps.py"],
    "auth.py": ["test_auth.py", "test_mutation_gaps.py"],
    "stream.py": ["test_reload.py", "test_fixes.py", "test_proof.py", "test_mutation_gaps.py"],
}
# Changes that cannot alter behaviour, with the reason. They are reported, not counted as survivors.
EQUIVALENT = {
    ("stream.py", 48, "+ <-> -"): "batch numbers are labels: shifting them groups the same lines together",
    ("engine.py", 218, "2 -> 3"): "DME lines would enter the pair search but are filtered out per table afterwards: only slower",
    ("verify.py", 89, "+ <-> -"): "only the number in an error message",
    ("verify.py", 62, "NotEq -> Eq"): "only the wording of an error message; the check itself is unchanged",
    ("rulebook.py", 249, "and <-> or"): "a version in state draft always has no matching tested hash, and bodies never change, so the two halves of the test are never apart",
    ("verify.py", 116, "and <-> or"): "when the pair has no rows an earlier check has already failed; a PTP edit cannot have an unreadable date",
    ("engine.py", 143, "+ <-> -"): "group numbers are labels used only to tell groups apart",
    ("engine.py", 226, "Gt -> GtE"): "a group of exactly 64 codes may take either search path, and both paths must find the same pairs (tested at 65+)",
    ("rules.py", 151, "1 -> 2"): "no code shape is two characters long, so a length of 1 or 2 is the same test",
    ("rulebook.py", 251, "and <-> or"): "an unapproved version is always still in state tested, so both halves of the test agree",
    ("auth.py", 104, "Lt -> LtE"): "differs only when a session expires at the exact same clock reading",
}
SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
SKIP_LINES = ("assert", "raise", "print", "__main__")


class Sites(ast.NodeVisitor):
    def __init__(self):
        self.sites: list[tuple[str, int, int, str]] = []   # (kind, lineno, col, description)

    def visit_Compare(self, node):
        for i, op in enumerate(node.ops):
            if type(op) in SWAP_CMP:
                self.sites.append(("cmp", node.lineno, node.col_offset * 100 + i, f"{type(op).__name__} -> {SWAP_CMP[type(op)].__name__}"))
        for c in node.comparators + [node.left]:
            if isinstance(c, ast.Constant) and type(c.value) is int and abs(c.value) < 1000:
                self.sites.append(("const", c.lineno, c.col_offset, f"{c.value} -> {c.value + 1}"))
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        self.sites.append(("bool", node.lineno, node.col_offset, "and <-> or"))
        self.generic_visit(node)

    def visit_BinOp(self, node):
        if isinstance(node.op, (ast.Add, ast.Sub)):
            self.sites.append(("arith", node.lineno, node.col_offset, "+ <-> -"))
        self.generic_visit(node)

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            self.sites.append(("not", node.lineno, node.col_offset, "drop not"))
        self.generic_visit(node)


class Apply(ast.NodeTransformer):
    def __init__(self, kind, lineno, col):
        self.kind, self.lineno, self.col, self.done = kind, lineno, col, False

    def visit_Compare(self, node):
        self.generic_visit(node)
        if self.kind == "cmp" and node.lineno == self.lineno and not self.done:
            i = self.col - node.col_offset * 100
            if 0 <= i < len(node.ops) and type(node.ops[i]) in SWAP_CMP:
                node.ops[i] = SWAP_CMP[type(node.ops[i])]()
                self.done = True
        return node

    def visit_Constant(self, node):
        if self.kind == "const" and (node.lineno, node.col_offset) == (self.lineno, self.col) and not self.done:
            self.done = True
            return ast.copy_location(ast.Constant(node.value + 1), node)
        return node

    def visit_BoolOp(self, node):
        self.generic_visit(node)
        if self.kind == "bool" and (node.lineno, node.col_offset) == (self.lineno, self.col) and not self.done:
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            self.done = True
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if self.kind == "arith" and (node.lineno, node.col_offset) == (self.lineno, self.col) and not self.done:
            node.op = ast.Sub() if isinstance(node.op, ast.Add) else ast.Add()
            self.done = True
        return node

    def visit_UnaryOp(self, node):
        self.generic_visit(node)
        if self.kind == "not" and (node.lineno, node.col_offset) == (self.lineno, self.col) and not self.done:
            self.done = True
            return node.operand
        return node


def candidates(path: Path) -> list[tuple[str, int, int, str]]:
    source = path.read_text()
    lines = source.splitlines()
    finder = Sites()
    finder.visit(ast.parse(source))
    return [s for s in finder.sites if not any(w in lines[s[1] - 1] for w in SKIP_LINES)]


def run_one(file: str, site: tuple, tests: list[str], timeout: int = 600) -> dict:
    kind, lineno, col, what = site
    tree = ast.parse((HERE / file).read_text())
    applier = Apply(kind, lineno, col)
    mutated = applier.visit(tree)
    ast.fix_missing_locations(mutated)
    if not applier.done:
        return {"file": file, "line": lineno, "change": what, "status": "not applied"}
    with tempfile.TemporaryDirectory(prefix="mutant-") as scratch:
        root = Path(scratch)
        for item in HERE.iterdir():
            if item.suffix in (".py", ".csv", ".md", ".sh") or item.name in ("ui", "Dockerfile"):
                (shutil.copytree if item.is_dir() else shutil.copy)(item, root / item.name)
        (root / file).write_text(ast.unparse(mutated))
        try:
            done = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *tests],
                                  cwd=root, capture_output=True, text=True, timeout=timeout)
            status = "survived" if done.returncode == 0 else "killed"
        except subprocess.TimeoutExpired:
            status = "killed"   # an infinite loop is noticed by the timeout
    return {"file": file, "line": lineno, "change": what, "status": status}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--per-file", type=int, default=12)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--files", nargs="*", default=list(TARGETS))
    parser.add_argument("--out", default="mutation_results.json")
    args = parser.parse_args(argv)
    rng = random.Random(args.seed)
    jobs = []
    for file in args.files:
        sites = candidates(HERE / file)
        for site in rng.sample(sites, min(args.per_file, len(sites))):
            jobs.append((file, site, TARGETS[file]))
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda j: run_one(*j), jobs))
    for r in results:
        if r["status"] == "survived" and (r["file"], r["line"], r["change"]) in EQUIVALENT:
            r["status"], r["why"] = "equivalent", EQUIVALENT[(r["file"], r["line"], r["change"])]
    killed = sum(r["status"] == "killed" for r in results)
    scored = [r for r in results if r["status"] in ("killed", "survived")]
    report = {"seed": args.seed, "mutants": len(scored), "killed": killed, "survived": len(scored) - killed,
              "score": round(killed / max(len(scored), 1), 3), "equivalent": [r for r in results if r["status"] == "equivalent"],
              "survivors": [r for r in results if r["status"] == "survived"]}
    Path(args.out).write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "survivors"}))
    for r in report["survivors"]:
        print("SURVIVED", r["file"], r["line"], r["change"])
    return 0 if not report["survivors"] else 1


if __name__ == "__main__":
    sys.exit(main())
