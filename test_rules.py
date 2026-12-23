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
