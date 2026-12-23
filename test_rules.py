"""Rule studio: rules as data, both engines, lifecycle, detection, generated tests, simulation."""
import random
from pathlib import Path

import polars as pl
import pytest

import ingest
import reference
import rules as R
import stream
from engine import COLUMNS, Engine
from rulebook import RuleBook, RuleBookError
from schemas import ClaimLine, LoadedRule
from store import Store, StoreError

HERE = Path(__file__).parent


@pytest.fixture
def world(tmp_path):
    root = tmp_path / "data"
    ingest.export_sample(HERE, root)
    store = Store(tmp_path / "store")
    ingest.load(root, store, "t")
    store.activate(store.create_snapshot("t"), "t")
    live = stream.Live(store)
    book = RuleBook(store, lambda: (live.engine, live.snapshot), lambda sid, actor: live.switch(sid, actor))
    return store, live, book


def spec(rule_id="R-UNITS", **kw):
    base = dict(rule_id=rule_id, codes=["Z9001"], min_units=3, action="DENY", citation="policy 1")
    base.update(kw)
    return base


def line(code="Z9001", units="3", ben="b", mods="", dos="2027-02-10", source="practitioner", provider="P1", n="1"):
    return dict(claim_id="c", line_id=n, beneficiary=ben, provider=provider, dos=dos, source=source,
                code=code, modifiers=mods, units=units)


def frame(rows):
    return pl.DataFrame(rows, schema={c: pl.String for c in COLUMNS}).with_columns(
        sequence_id=pl.int_range(1, len(rows) + 1, dtype=pl.Int64))


def fire(world, rule_id, version, **sim):
    """test, simulate and approve a version; the author is 'alice', the approver 'bob'."""
    store, live, book = world
    assert book.test(rule_id, version, "alice")["passed"]
    book.simulate(rule_id, version, frame([line(ben=str(i)) for i in range(5)]), "alice")
    book.approve(rule_id, version, "bob")


def go_live(world, data, shadow=False):
    store, live, book = world
    rule_id, version = book.create(data, "alice")
    fire(world, rule_id, version)
    if shadow:
        book.shadow(rule_id, version, "carol")
    book.activate(rule_id, version, "carol")
    return rule_id, version


# validation ----------------------------------------------------------------------------

@pytest.mark.parametrize("change, problem", [
    ({"rule_id": "x"}, "rule_id"), ({"codes": ["Z1"]}, "bad code"), ({"codes": ["Z1002-Z1001"]}, "backwards"),
    ({"codes": ["99202-Z1001"]}, "range"), ({"min_units": 5, "max_units": 2}, "never fire"),
    ({"min_units": 0}, "min_units"), ({"action": "PAY"}, "action"), ({"citation": ""}, "citation"),
    ({"modifiers_any": ["5"]}, "bad modifier"), ({"effective_from": "2027-02-30"}, "effective_from"),
    ({"effective_from": "2027-03-01", "effective_to": "2027-02-01"}, "never fire"),
    ({"sources": ["pharmacy"]}, "source"), ({"nonsense": 1}, "unknown field"), ({"priority": -1}, "priority")])
def test_bad_rules_are_refused_with_every_problem(change, problem):
    with pytest.raises(R.RuleError) as caught:
        R.parse_rule({**spec(), **change})
    assert any(problem in p for p in caught.value.problems)


def test_a_rule_cannot_allow_or_pay():
    for action in ("PAY", "ALLOW", "NOT_EVALUABLE", ""):
        with pytest.raises(R.RuleError):
            R.parse_rule(spec(action=action))


# both engines agree with the matcher and with each other ------------------------------

def random_rule(rng, n):
    codes = rng.sample(["Z1001", "Z1003", "Z1004", "Z9001", "Z9002", "Z9003", "Y2001", "99213", "99214", "G0463", "Z9000-Z9010", "99200-99250"], rng.choice([0, 1, 1, 2]))
    return dict(rule_id=f"FUZZ-{n}", codes=codes, sources=rng.sample(["practitioner", "outpatient", "dme"], rng.choice([0, 1, 2])),
                providers=rng.sample(["P1", "P2", "P3"], rng.choice([0, 0, 1])), min_units=rng.choice([None, 1, 2, 3]),
                max_units=rng.choice([None, None, 4, 9]), modifiers_any=rng.sample(["59", "25", "76", "XS"], rng.choice([0, 0, 1, 2])),
                modifiers_none=rng.sample(["LT", "RT", "50"], rng.choice([0, 0, 1])),
                effective_from=rng.choice([None, "2026-11-20", "2027-01-15"]), effective_to=rng.choice([None, None, "2027-02-10", "2027-03-31"]),
                action=rng.choice(["DENY", "REVIEW"]), citation="fuzz")


def random_line(rng, i):
    return line(code=rng.choice(["Z1001", "Z1002", "Z1003", "Z1004", "Z9001", "Z9005", "Z9011", "99213", "99230", "99260", "Y2001", "G0463"]),
                units=str(rng.choice([1, 2, 3, 4, 5, 9, 10])), ben=f"b{i % 7}", provider=rng.choice(["P1", "P2", "P3"]),
                mods=rng.choice(["", "", "59", "25", "76 LT", "XS RT", "50", "59 25"]), n=str(i),
                dos=rng.choice(["2026-08-20", "2026-11-05", "2026-11-25", "2027-01-20", "2027-02-10", "2027-02-11", "2027-03-31", "2027-04-01"]),
                source=rng.choice(["practitioner", "practitioner", "outpatient", "dme"]))


def test_fast_and_reference_engines_agree_with_rules(world):
    store, live, book = world
    rng = random.Random(5)
    snapshot = live.snapshot
    checked = 0
    for trial in range(40):
        loaded = []
        for n in range(rng.randint(1, 6)):
            rule = R.parse_rule(random_rule(rng, n), version=1)
            loaded.append(LoadedRule(rule, rng.choice(["active", "active", "shadow"])))
        rows = [random_line(rng, i) for i in range(60)]
        out = live.engine.with_rules(loaded).run(frame(rows))
        want = reference.evaluate(snapshot, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"],
                                                       r["code"], tuple(r["modifiers"].split()), r["units"], i)
                                             for i, r in enumerate(rows, 1)], loaded)
        got_edits = {}
        for s, k, rid, v in out.edits.select("sequence_id", "kind", "rule_id", "rule_version").iter_rows():
            got_edits.setdefault(s, set()).add((k, rid, v))
        disp = dict(out.results.select("sequence_id", "disposition").iter_rows())
        reasons = dict(out.results.select("sequence_id", "reason").iter_rows())
        for r in want:
            checked += 1
            assert disp[r.sequence_id] == r.disposition.value, (trial, r.sequence_id)
            assert reasons[r.sequence_id] == (r.reason.value if r.reason else None), (trial, r.sequence_id)
            assert got_edits.get(r.sequence_id, set()) == {(e.edit_type.value, e.rule_id, e.rule_version) for e in r.edits}
    assert checked == 2400


def test_matcher_agrees_with_the_engine_line_by_line(world):
    store, live, book = world
    rng = random.Random(9)
    for n in range(60):
        rule = R.parse_rule(random_rule(rng, n), 1)
        rows = [random_line(rng, i) for i in range(30)]
        out = live.engine.with_rules([LoadedRule(rule)]).run(frame(rows))
        hit = {s for s, k in out.edits.select("sequence_id", "kind").iter_rows() if k in ("CUSTOM", "CUSTOM_REVIEW")}
        for i, r in enumerate(rows, 1):
            valid = out.results.row(i - 1, named=True)["disposition"] not in ("QUARANTINED",) and \
                out.results.row(i - 1, named=True)["reason"] != "NO_QUARTER"
            view = dict(source=r["source"], provider=r["provider"], code=r["code"], mods=set(r["modifiers"].split()),
                        units=int(r["units"]), day=R.day_number(r["dos"]))
            assert (i in hit) == (valid and R.matches(rule, view)), (rule, r)


# custom rules only add scrutiny -----------------------------------------------------------

def test_custom_rules_never_weaken_a_cms_edit_or_change_eligibility(world):
    store, live, book = world
    rng = random.Random(21)
    for trial in range(30):
        loaded = [LoadedRule(R.parse_rule(random_rule(rng, n), 1), "active") for n in range(rng.randint(1, 8))]
        rows = [random_line(rng, i) for i in range(80)]
        plain = live.engine.with_rules([]).run(frame(rows))
        with_rules = live.engine.with_rules(loaded).run(frame(rows))
        rank = {"PAY": 0, "NOT_EVALUABLE": 1, "DENY": 2, "QUARANTINED": 0}
        for (s, a), (_, b) in zip(plain.results.select("sequence_id", "disposition").iter_rows(),
                                   with_rules.results.select("sequence_id", "disposition").iter_rows()):
            assert rank[b] >= rank[a], (s, a, b)
            if a in ("QUARANTINED",) or a == "DENY":
                assert b == a
        custom = ("CUSTOM", "CUSTOM_REVIEW", "SHADOW_DENY", "SHADOW_REVIEW")
        keep = lambda o: o.edits.filter(~pl.col("kind").is_in(custom)).select("sequence_id", "kind", "rule_id", "quarter", "release")
        assert keep(plain).sort(pl.all()).equals(keep(with_rules).sort(pl.all()))


def test_a_custom_denial_does_not_make_column_one_ineligible(world):
    """D-16: eligibility is decided by CMS edits only, so Z1002 is still denied by Z1001."""
    store, live, book = world
    deny = LoadedRule(R.parse_rule(spec("DENY-Z1001", codes=["Z1001"], min_units=1), 1))
    out = live.engine.with_rules([deny]).run(frame([line("Z1001", "1"), line("Z1002", "1")]))
    assert out.results["disposition"].to_list() == ["DENY", "DENY"]
    kinds = out.edits.sort("sequence_id", "kind")["kind"].to_list()
    assert kinds == ["CUSTOM", "PTP"]


def test_review_denial_shadow_and_precedence(world):
    store, live, book = world
    review = LoadedRule(R.parse_rule(spec("REV", codes=["Z9001"], action="REVIEW", min_units=1), 1))
    deny = LoadedRule(R.parse_rule(spec("DEN", codes=["Z9002"], min_units=1), 1))
    shadow = LoadedRule(R.parse_rule(spec("SHA", codes=["Z9003"], min_units=1), 1), "shadow")
    both = LoadedRule(R.parse_rule(spec("BOTH", codes=["Z9002"], action="REVIEW", min_units=1), 1))
    out = live.engine.with_rules([review, deny, shadow, both]).run(frame(
        [line("Z9001", ben="a"), line("Z9002", ben="b"), line("Z9003", ben="c")]))
    assert out.results["disposition"].to_list() == ["NOT_EVALUABLE", "DENY", "PAY"]
    assert out.results["reason"].to_list() == ["CUSTOM_REVIEW", None, None]
    assert sorted(out.edits["kind"].to_list()) == ["CUSTOM", "CUSTOM_REVIEW", "CUSTOM_REVIEW", "SHADOW_DENY"]


def test_rules_do_not_touch_quarantined_or_unevaluable_lines(world):
    store, live, book = world
    everything = LoadedRule(R.parse_rule(spec("ALL", codes=[], min_units=None), 1))
    out = live.engine.with_rules([everything]).run(frame([line(units="0"), line(dos="2026-06-30", ben="x"), line(ben="y")]))
    assert out.results["disposition"].to_list() == ["QUARANTINED", "NOT_EVALUABLE", "DENY"]
    assert out.results["reason"].to_list() == ["BAD_UNITS", "NO_QUARTER", None]


# lifecycle ---------------------------------------------------------------------------------

def test_full_lifecycle_binds_versions_to_snapshots(world):
    store, live, book = world
    before = live.engine.snapshot_id
    rule_id, v1 = go_live(world, spec())
    after = live.engine.snapshot_id
    assert after != before and [(l.rule.rule_id, l.rule.version, l.mode) for l in live.snapshot.rules] == [("R-UNITS", 1, "active")]
    out = live.engine.run(frame([line(units="3")]))
    assert out.results["disposition"].to_list() == ["DENY"]
    assert out.edits["rule_id"].to_list() == ["RULE-R-UNITS"] and out.edits["rule_version"].to_list() == [1]
    old = Engine(store.load(before))  # replay with the snapshot that was live before: no rule
    assert old.run(frame([line(units="3")])).results["disposition"].to_list() == ["PAY"]
    ok, bad_at, _ = store.verify_audit()
    assert ok and any(e["action"] == "rule_activated" for e in store.audit_log())


def test_gates_untested_unsimulated_unapproved_cannot_go_live(world):
    store, live, book = world
    rule_id, v = book.create(spec(), "alice")
    for attempt in (book.activate, book.shadow):
        with pytest.raises(RuleBookError, match="tests"):
            attempt(rule_id, v, "carol")
    with pytest.raises(RuleBookError, match="tests passed"):
        book.approve(rule_id, v, "bob")
    assert book.test(rule_id, v, "alice")["passed"]
    with pytest.raises(RuleBookError, match="approved"):
        book.activate(rule_id, v, "carol")
    book.approve(rule_id, v, "bob")
    with pytest.raises(RuleBookError, match="simulate"):
        book.activate(rule_id, v, "carol")
    assert live.snapshot.rules == ()
    book.simulate(rule_id, v, frame([line()]), "alice")
    book.activate(rule_id, v, "carol")
    assert len(live.snapshot.rules) == 1


def test_author_cannot_approve_and_names_are_required(world):
    store, live, book = world
    rule_id, v = book.create(spec(), "Alice")
    book.test(rule_id, v, "alice")
    for who in ("alice", "  ALICE ", ""):
        with pytest.raises(RuleBookError):
            book.approve(rule_id, v, who)
    with pytest.raises(RuleBookError):
        book.create(spec("OTHER-1"), "  ")


def test_editing_makes_a_new_draft_that_must_pass_everything_again(world):
    store, live, book = world
    rule_id, v1 = go_live(world, spec())
    _, v2 = book.create(spec(min_units=5), "alice")
    assert v2 == 2 and [r["state"] for r in book.history(rule_id)["versions"]] == ["active", "draft"]
    with pytest.raises(RuleBookError, match="tests"):
        book.activate(rule_id, v2, "carol")
    with pytest.raises(RuleBookError, match="identical"):
        book.create(spec(min_units=5), "alice")
    fire(world, rule_id, v2)
    book.activate(rule_id, v2, "carol")
    states = [r["state"] for r in book.history(rule_id)["versions"]]
    assert states == ["retired", "active"] and [(l.rule.version) for l in live.snapshot.rules] == [2]
    assert live.engine.run(frame([line(units="3")])).results["disposition"].to_list() == ["PAY"]


def test_rollback_restores_the_previous_active_version(world):
    store, live, book = world
    rule_id, v1 = go_live(world, spec())
    _, v2 = book.create(spec(min_units=5), "alice")
    fire(world, rule_id, v2)
    book.activate(rule_id, v2, "carol")
    with pytest.raises(RuleBookError, match="no active"):
        book.rollback("NOPE-1", "carol")
    book.rollback(rule_id, "carol")
    assert [(l.rule.version) for l in live.snapshot.rules] == [1]
    assert live.engine.run(frame([line(units="3")])).results["disposition"].to_list() == ["DENY"]
    history = book.history(rule_id)
    assert [e["event"] for e in history["events"]][-1] == "rolled_back" and history["versions"][1]["state"] == "retired"
    with pytest.raises(RuleBookError, match="earlier"):
        book.rollback(rule_id, "carol")


def test_shadow_mode_reports_without_changing_outcomes_then_goes_live(world):
    store, live, book = world
    rule_id, v = book.create(spec(), "alice")
    fire(world, rule_id, v)
    book.shadow(rule_id, v, "carol")
    out = live.engine.run(frame([line()]))
    assert out.results["disposition"].to_list() == ["PAY"] and out.edits["kind"].to_list() == ["SHADOW_DENY"]
    book.activate(rule_id, v, "carol")
    assert live.engine.run(frame([line()])).results["disposition"].to_list() == ["DENY"]


def test_retire_removes_the_rule_and_a_failed_switch_changes_nothing(world, monkeypatch):
    store, live, book = world
    rule_id, v = go_live(world, spec())
    monkeypatch.setattr(live, "switch", lambda *a: (_ for _ in ()).throw(stream.ReloadError("disagree")))
    book.switch = live.switch
    with pytest.raises(stream.ReloadError):
        book.retire(rule_id, v, "carol")
    assert book.history(rule_id)["versions"][0]["state"] == "active"
    monkeypatch.undo()
    book.switch = lambda sid, actor: live.switch(sid, actor)
    book.retire(rule_id, v, "carol")
    assert live.snapshot.rules == () and live.engine.run(frame([line()])).results["disposition"].to_list() == ["PAY"]


def test_cms_reload_keeps_the_live_rules(world, tmp_path):
    store, live, book = world
    go_live(world, spec())
    folder = tmp_path / "again"
    ingest.export_sample(HERE, folder)
    target = folder / "2026Q4" / "mue_pra" / "sample.csv"
    target.write_text(target.read_text().replace("Z4001,2,1", "Z4001,3,1"))
    live.reload(folder)
    assert [l.rule.rule_id for l in live.snapshot.rules] == ["R-UNITS"]
    assert live.engine.run(frame([line()])).results["disposition"].to_list() == ["DENY"]


def test_tampered_rule_body_is_refused_by_the_snapshot(world):
    import sqlite3
    store, live, book = world
    go_live(world, spec())
    db = sqlite3.connect(store.path)
    db.execute("UPDATE rule_versions SET body=replace(body, '\"DENY\"', '\"REVIEW\"')")
    db.commit()
    with pytest.raises(StoreError, match="changed"):
        store.load(store.active())


def test_rules_survive_a_restart(world):
    store, live, book = world
    go_live(world, spec())
    again = stream.Live(store)
    assert [l.rule.rule_id for l in again.snapshot.rules] == ["R-UNITS"]
    assert again.engine.run(frame([line()])).results["disposition"].to_list() == ["DENY"]


# detection: each finding comes with an example that really triggers it ----------------------

def parsed(**kw):
    return R.parse_rule(spec(**kw), 1)


def kinds(findings):
    return sorted(f.kind for f in findings)


def example_fires(world, example, *rules_):
    """The example line fires every named rule, in both engines and in the plain matcher."""
    store, live, book = world
    loaded = [LoadedRule(r) for r in rules_]
    raw = {c: example[c] for c in COLUMNS}
    out = live.engine.with_rules(loaded).run(frame([raw]))
    ref = reference.evaluate(live.snapshot, [ClaimLine(raw["claim_id"], raw["line_id"], raw["beneficiary"], raw["provider"], raw["dos"],
                                                       raw["source"], raw["code"], tuple(raw["modifiers"].split()), raw["units"], 1)], loaded)[0]
    got = {r for r in out.edits["rule_id"].to_list() if r.startswith("RULE-")}
    assert got == {f"RULE-{r.rule_id}" for r in rules_} == {e.rule_id for e in ref.edits if e.rule_id.startswith("RULE-")}


def test_duplicate_overlap_contradiction_and_shadow_findings(world):
    store, live, book = world
    engine = live.engine
    base = parsed(rule_id="BASE", codes=["Z9001", "Z9002"], min_units=3)
    same = parsed(rule_id="SAME", codes=["Z9002", "Z9001"], min_units=3)
    narrower = parsed(rule_id="NARROW", codes=["Z9001"], min_units=5)
    wider = parsed(rule_id="WIDE", codes=[], min_units=1)
    review = parsed(rule_id="REVIEW", codes=["Z9001"], min_units=3, action="REVIEW")
    partial = parsed(rule_id="PART", codes=["Z9002", "Z9003"], min_units=2, sources=["practitioner"])
    cases = [(same, "DUPLICATE", base), (narrower, "SHADOWED", base), (base, "SHADOWS", narrower), (review, "CONTRADICTION", base),
             (partial, "OVERLAP", base), (wider, "SHADOWS", base)]
    for candidate, kind, other in cases:
        found = [f for f in R.analyze(candidate, [other], engine) if f.kind == kind]
        assert found, (candidate.rule_id, kind, kinds(R.analyze(candidate, [other], engine)))
        assert found[0].example is not None and found[0].other == (other.rule_id, 1)
        example_fires(world, found[0].example, candidate, other)
    assert not [f for f in R.analyze(base, [parsed(rule_id="APART", codes=["Z9500"], min_units=3)], engine)]


def test_review_is_shadowed_by_a_stronger_rule_and_dates_separate_rules(world):
    store, live, book = world
    deny = parsed(rule_id="STRONG", codes=["Z9001"], min_units=1)
    weak = parsed(rule_id="WEAK", codes=["Z9001"], min_units=3, action="REVIEW")
    found = {f.kind for f in R.analyze(weak, [deny], live.engine)}
    assert {"SHADOWED", "CONTRADICTION"} <= found
    early = parsed(rule_id="EARLY", effective_to="2026-12-31")
    late = parsed(rule_id="LATE", effective_from="2027-01-01")
    assert R.analyze(early, [late], live.engine) == []


def test_unsatisfiable_rule_is_blocked(world):
    store, live, book = world
    impossible = parsed(rule_id="NEVER", modifiers_any=["59"], modifiers_none=["59"])
    assert [f.kind for f in R.analyze(impossible, [], live.engine)] == ["UNSATISFIABLE"]
    rule_id, v = book.create(spec("NEVER", modifiers_any=["59"], modifiers_none=["59"]), "alice")
    assert [f["kind"] for f in book.check(rule_id, v)] == ["UNSATISFIABLE"]
    assert not book.test(rule_id, v, "alice")["passed"]


def test_cms_covered_and_partial_with_verified_examples(world):
    """Z4001 has an MUE of 2 in the sample tables (practitioner and outpatient 4)."""
    store, live, book = world
    covered = parsed(rule_id="COVER", codes=["Z4001"], min_units=5, sources=["practitioner"])
    found = [f for f in R.analyze(covered, [], live.engine) if f.kind.startswith("CMS")]
    assert [f.kind for f in found] == ["CMS_COVERED"]
    out = live.engine.run(frame([{c: found[0].example[c] for c in COLUMNS}]))
    assert out.results["disposition"].to_list() == ["DENY"] and out.edits["kind"].to_list() == ["MUE"]
    partial = parsed(rule_id="PARTIAL", codes=["Z4001"], min_units=3)  # all sources: the DME limit is 5? practitioner 2, outpatient 4
    kinds_ = [f.kind for f in R.analyze(partial, [], live.engine) if f.kind.startswith("CMS")]
    assert kinds_ == ["CMS_PARTIAL"]
    not_covered = parsed(rule_id="BELOW", codes=["Z4001"], min_units=2, sources=["practitioner"])
    assert not [f for f in R.analyze(not_covered, [], live.engine) if f.kind.startswith("CMS")]
    ranged = parsed(rule_id="RANGE", codes=["Z4000-Z4999"], min_units=5)
    assert not [f for f in R.analyze(ranged, [], live.engine) if f.kind.startswith("CMS")]


# generated boundary tests -----------------------------------------------------------------

BOUNDARY_RULES = [
    spec("B-UNITS", codes=["Z9001"], min_units=3, max_units=6),
    spec("B-DATES", codes=["Z9001"], effective_from="2027-01-15", effective_to="2027-02-20"),
    spec("B-RANGE", codes=["Z9100-Z9120"], sources=["practitioner", "outpatient"]),
    spec("B-NUMERIC", codes=["99202-99499"], min_units=1),
    spec("B-MODS", codes=["Z9001"], modifiers_any=["59", "XS"], modifiers_none=["LT"], action="REVIEW"),
    spec("B-PROV", codes=["Z9001"], providers=["P7", "P8"], min_units=None),
]


@pytest.mark.parametrize("data", BOUNDARY_RULES, ids=lambda d: d["rule_id"])
def test_generated_boundary_tests_pass_on_both_engines(world, data):
    store, live, book = world
    rule_id, v = book.create(data, "alice")
    report = book.test(rule_id, v, "alice")
    assert report["passed"], report["failures"]
    labels = " | ".join(c["label"] for c in report["cases"])
    if data.get("min_units", 0) and data["min_units"] > 1:
        assert "one unit below min_units" in labels and "exactly min_units" in labels
    if data.get("max_units"):
        assert "one unit above max_units" in labels
    if data.get("effective_from"):
        assert "day before effective_from" in labels and "day after effective_to" in labels
    if "-" in data["codes"][0]:
        assert "just before the range" in labels and "just after the range" in labels
    if data.get("modifiers_none"):
        assert "forbidden modifier" in labels
    assert report["tests"] >= 4


@pytest.mark.parametrize("breakage", ["min_units", "max_units", "dates", "range", "modifier_none"])
def test_generated_tests_catch_a_wrong_engine(world, monkeypatch, breakage):
    """Plant a boundary bug in the vectorised engine: the generated tests must notice."""
    import engine_rules
    store, live, book = world
    data = {"min_units": spec("XRULE", min_units=3, max_units=6), "max_units": spec("XRULE", min_units=3, max_units=6),
            "dates": spec("XRULE", effective_from="2027-01-15", effective_to="2027-02-20"),
            "range": spec("XRULE", codes=["Z9100-Z9120"], min_units=None),
            "modifier_none": spec("XRULE", modifiers_any=["59"], modifiers_none=["LT"], min_units=None)}[breakage]
    original = engine_rules.CompiledRules.__init__

    def broken(self, loaded):
        original(self, loaded)
        if breakage == "min_units":
            self.umin = self.umin + 1
        elif breakage == "max_units":
            self.umax = self.umax + 1
        elif breakage == "dates":
            self.dto = self.dto + 1 if self.dto[0] < 99999999 else self.dto
        elif breakage == "range":
            self.wide = [(i, [(s, lo, hi + 1) for s, lo, hi in spans] if spans else spans) for i, spans in self.wide]
        else:
            self.none_mask = self.none_mask * 0
    monkeypatch.setattr(engine_rules.CompiledRules, "__init__", broken)
    rule_id, v = book.create(data, "alice")
    report = book.test(rule_id, v, "alice")
    assert not report["passed"] and any("fast engine" in f for f in report["failures"])
    assert book.history(rule_id)["versions"][0]["state"] == "draft"


def test_a_rule_with_no_loaded_quarter_cannot_be_tested(world):
    store, live, book = world
    rule_id, v = book.create(spec("FUTURE", effective_from="2030-01-01"), "alice")
    report = book.test(rule_id, v, "alice")
    assert not report["passed"] and "cannot be tested" in report["failures"][0]


# simulation -------------------------------------------------------------------------------

def test_simulation_reports_what_changes_and_checks_the_invariants(world):
    store, live, book = world
    rule_id, v = book.create(spec(codes=["Z9001"], min_units=3), "alice")
    rows = [line(units=str(u), ben=f"b{i}") for i, u in enumerate([1, 2, 3, 4, 5, 3])] + [line("Z4001", "9", ben="m")]
    report = book.simulate(rule_id, v, frame(rows), "alice")
    assert report["lines"] == 7 and report["changed_lines"] == 4
    assert report["transitions"] == {"PAY -> DENY": 4} and report["hits_by_rule"] == {"RULE-R-UNITS v1": 4}
    assert report["cms_edits_identical"] and report["outcomes_weaker_than_cms"] == 0 and len(report["examples"]) == 4
    assert report["examples"][0]["before"] == "PAY" and report["examples"][0]["after"] == "DENY"
    assert book.history(rule_id)["versions"][0]["simulated"]


def test_simulating_a_new_version_compares_it_with_the_live_one(world):
    store, live, book = world
    rule_id, v1 = go_live(world, spec(min_units=3))
    _, v2 = book.create(spec(min_units=5), "alice")
    rows = [line(units=str(u), ben=f"b{u}") for u in (2, 3, 4, 5, 6)]
    report = book.simulate(rule_id, v2, frame(rows), "alice")
    assert report["transitions"] == {"DENY -> PAY": 2}  # units 3 and 4 are no longer caught
    assert report["outcomes_weaker_than_cms"] == 0 and report["cms_edits_identical"]


# plain-language drafting ------------------------------------------------------------------

import assistant  # noqa: E402
import httpx  # noqa: E402

SENTENCES = [
    ("Deny code Z9001 when units exceed 8",
     dict(action="DENY", codes=["Z9001"], min_units=9)),
    ("Flag claims for provider P123 with modifier 59",
     dict(action="REVIEW", providers=["P123"], modifiers_any=["59"])),
    ("Deny 99213 on outpatient claims unless modifier 25 is present",
     dict(action="DENY", codes=["99213"], sources=["outpatient"], modifiers_none=["25"])),
    ("Review codes 99202-99215 for practitioner claims after 2027-01-01",
     dict(action="REVIEW", codes=["99202-99215"], sources=["practitioner"], effective_from="2027-01-02")),
    ("Reject Z9002 with at least 3 units between 2026-10-01 and 2026-12-31",
     dict(action="DENY", codes=["Z9002"], min_units=3, effective_from="2026-10-01", effective_to="2026-12-31")),
    ("Block DME claims for Z9003 with no more than 2 units before 2027-02-01",
     dict(action="DENY", codes=["Z9003"], sources=["dme"], max_units=2, effective_to="2027-01-31")),
    ("Hold Z9004 or Z9005 in 2027Q1 with modifier XS or 59",
     dict(action="REVIEW", codes=["Z9004", "Z9005"], modifiers_any=["XS", "59"], effective_from="2027-01-01", effective_to="2027-03-31")),
]


@pytest.mark.parametrize("text, want", SENTENCES, ids=[s[0][:30] for s in SENTENCES])
def test_offline_templates_understand_common_sentences(text, want):
    d = assistant.draft_offline(text)
    assert d.how == "template" and not d.problems
    for key, value in want.items():
        assert d.rule[key] == value, (key, d.rule)
    assert R.parse_rule(d.rule).action == want["action"]


def test_unused_words_and_missing_pieces_are_reported_not_ignored():
    d = assistant.draft_offline("Deny things on Tuesdays")
    assert "no code" in " ".join(d.questions).lower() or "every code" in " ".join(d.questions).lower()
    assert "tuesdays" in [w.lower() for w in d.unused] and "things" in [w.lower() for w in d.unused]
    only_code = assistant.draft_offline("Review Z9001")
    assert any("only a code" in q for q in only_code.questions)
    no_action = assistant.draft_offline("Z9001 over 4 units")
    assert no_action.rule["action"] == "REVIEW" and any("No action" in q for q in no_action.questions)


def test_drafts_round_trip_through_plain_language():
    rng = random.Random(4)
    for n in range(60):
        data = random_rule(rng, n)
        data["rule_id"] = f"RT-{n}"
        rule = R.parse_rule(data, 1)
        again = assistant.draft_offline(R.describe(rule))
        back = R.parse_rule({**again.rule, "rule_id": rule.rule_id, "citation": "x"}, 1)
        for field in ("action", "codes", "sources", "providers", "modifiers_any", "modifiers_none", "min_units", "max_units",
                      "effective_from", "effective_to"):
            assert sorted(getattr(back, field) or ()) == sorted(getattr(rule, field) or ()) if isinstance(getattr(rule, field), tuple) \
                else getattr(back, field) == getattr(rule, field), (field, R.describe(rule), again.rule)
        assert not again.unused, (R.describe(rule), again.unused)


def llm(handler):
    return httpx.MockTransport(handler)


def reply(rule: dict):
    return lambda request: httpx.Response(200, json={"content": [{"type": "text", "text": "Here: " + json.dumps(rule)}]})


import json  # noqa: E402


def test_llm_route_validates_the_answer_and_sends_only_the_sentence(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["key"] = request.headers["x-api-key"]
        return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps(
            {"rule_id": "LLM-1", "codes": ["Z9001"], "min_units": 4, "action": "DENY"})}]})
    d = assistant.draft_with_llm("Deny Z9001 over 3 units", llm(handler), key="test-key")
    assert d.how == "llm" and d.rule["min_units"] == 4 and d.rule["action"] == "DENY" and not d.problems
    assert seen["key"] == "test-key"
    sent = json.dumps(seen["body"])
    assert "Deny Z9001 over 3 units" in sent and "sample" not in sent.lower() and "PTP" not in sent
    assert seen["body"]["messages"][0]["content"].startswith("Turn this sentence into a rule:")


def test_llm_cannot_make_a_rule_that_pays_and_bad_answers_fall_back(monkeypatch):
    d = assistant.draft_with_llm("x", llm(reply({"rule_id": "LLM-2", "codes": ["Z9001"], "action": "PAY"})), key="k")
    assert d.rule["action"] == "REVIEW"
    for bad in (httpx.Response(500), httpx.Response(200, json={"content": [{"type": "text", "text": "no json"}]}),
                httpx.Response(200, json={"content": [{"type": "text", "text": '{"codes": ["bad"], "rule_id": "LLM-3"}'}]}),
                httpx.Response(200, json={"oops": 1})):
        assert assistant.draft_with_llm("x", llm(lambda r, b=bad: b), key="k") is None
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert assistant.draft_with_llm("Deny Z9001") is None
    d = assistant.draft("Deny Z9001 over 3 units", transport=llm(lambda r: httpx.Response(500)))
    assert d.how == "template" and d.rule["min_units"] == 4


def test_draft_input_limits():
    for bad in ("", "   ", "x" * 1001, None):
        with pytest.raises(R.RuleError):
            assistant.draft(bad)


def test_benchmark_rules_are_valid_distinct_and_pass_the_duplicate_gate():
    import bench
    made = bench.make_rules(500)
    parsed = [R.parse_rule(m, 1) for m in made]
    assert len({r.rule_id for r in parsed}) == 500
    shapes = {(r.codes, r.providers, r.modifiers_any, r.modifiers_none, r.min_units, r.sources, r.action) for r in parsed}
    assert len(shapes) == 500, "two benchmark rules would be duplicates and the approval gate would stop them"


def test_custom_rule_edits_carry_release_zero_on_both_engines(world):
    """D-27 addendum: a custom rule is not a CMS table row, so its edit says release 0; the
    quarter is still the line's date-of-service quarter."""
    store, live, book = world
    rule = LoadedRule(R.parse_rule(spec(), 1))
    rows = [line(units="3")]
    out = live.engine.with_rules([rule]).run(frame(rows))
    assert out.edits.select("quarter", "release").rows() == [("2027Q1", 0)]
    ref = reference.evaluate(live.snapshot, [ClaimLine("c", "1", "b", "P1", "2027-02-10", "practitioner", "Z9001", (), "3", 1)], [rule])
    assert [(e.quarter, e.release) for e in ref[0].edits] == [("2027Q1", 0)]
