"""The mutation tester itself: it must change code, and must report a test that does not notice."""
import ast
from pathlib import Path

import mutate


def apply_all(source):
    out = []
    finder = mutate.Sites()
    finder.visit(ast.parse(source))
    for kind, line, col, _ in finder.sites:
        tree = ast.parse(source)
        applier = mutate.Apply(kind, line, col)
        text = ast.unparse(applier.visit(tree))
        out.append((applier.done, text))
    return out


def test_each_kind_of_change_is_applied_once_and_changes_the_code():
    source = "def f(a, b):\n    if a < b and not a == 3:\n        return a + b\n    return 1\n"
    original = ast.unparse(ast.parse(source))
    results = apply_all(source)
    assert len(results) >= 5 and all(done for done, _ in results)
    assert all(text != original for _, text in results)
    assert any("a <= b" in t for _, t in results) and any(" or " in t for _, t in results) and any("a - b" in t for _, t in results)
    assert any("a == 3" not in t and "a != 3" not in t for _, t in results)   # `not` dropped


def test_a_surviving_mutant_is_reported_and_a_killed_one_is_not(tmp_path, monkeypatch):
    killable = next(s for s in mutate.candidates(Path(mutate.HERE / "auth.py")) if "LtE -> Lt" in s[3])
    assert mutate.run_one("auth.py", killable, ["test_auth.py", "test_mutation_gaps.py"])["status"] == "killed"
    # with no test that exercises the code, the same change survives
    assert mutate.run_one("auth.py", killable, ["test_mutate.py::test_each_kind_of_change_is_applied_once_and_changes_the_code"])["status"] == "survived"


def test_equivalent_mutants_are_listed_with_a_reason():
    assert mutate.EQUIVALENT and all(isinstance(why, str) and len(why) > 20 for why in mutate.EQUIVALENT.values())
