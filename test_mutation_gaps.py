"""Tests added because mutation testing (mutate.py) found changes to the code that nothing noticed."""
import hashlib
import json

import polars as pl
import pytest
from fastapi.testclient import TestClient

import app
import auth
import proof
import reference
import rules as R
import stream
import verify
from engine import Engine
from rulebook import RuleBook, RuleBookError
from schemas import LoadedRule
from store import Store
from test_fixes import row, sample, store  # noqa: F401  (fixtures)
from test_proof import PASSWORD, api, lines_for_every_kind, send  # noqa: F401

from test_proof import MADE_UP_FILE  # noqa: E402


def recompute(cert):
    cert["certificate_id"] = hashlib.sha256(proof.canon(cert["body"]).encode()).hexdigest()
    return cert


def failed_checks(cert):
    return [name for name, ok, _ in verify.verify(cert) if not ok]


# DME has no PTP table (D-03): a pair that is an edit for practitioners is not one for DME
def test_dme_lines_never_use_the_ptp_tables(api):
    out = send(api, row("Z1001", "1", ben="d", line_id="1", source="dme"), row("Z1002", "1", ben="d", line_id="2", source="dme"))
    assert [r["disposition"] for r in out["results"]] == ["PAY", "PAY"] and not any(r["edits"] for r in out["results"])


def _rule(n, modifiers):
    return LoadedRule(R.parse_rule({"rule_id": f"MOD-{n}", "codes": ["Z4001"], "modifiers_any": modifiers, "action": "DENY", "citation": "x"}, 1), "active")


def test_the_limit_of_62_distinct_rule_modifiers_is_exact(store):
    snapshot = store.load(store.active())
    names = [f"{a}{b}" for a in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" for b in "ABC"][:63]

    def rules(count):          # a rule may name at most 8 modifiers, so spread them over several rules
        chunks = [names[i:i + 8] for i in range(0, count, 8)]
        return [_rule(n, c[:count - 8 * n]) for n, c in enumerate(chunks)]
    Engine(snapshot, {}, rules=rules(62))           # 62 distinct modifiers are allowed
    with pytest.raises(R.RuleError):
        Engine(snapshot, {}, rules=rules(63))       # 63 are not


def test_a_rule_that_needs_one_modifier_does_not_cover_a_rule_that_needs_another():
    def scope(mods):
        return R.scope_of(R.parse_rule({"rule_id": "SCOPE-1", "codes": ["Z9001"], "modifiers_any": mods, "action": "DENY", "citation": "x"}, 1))
    assert not R.contains(scope(["59"]), scope(["XS"]))
    assert not R.contains(scope(["XS"]), scope(["59"]))
    assert R.contains(scope(["59", "XS"]), scope(["59"]))
    assert not R.contains(scope(["59"]), scope(["59", "XS"]))


def test_code_numbers_outside_their_shape_are_not_codes():
    assert R.code_from_key("N", 0) == "00000" and R.code_from_key("N", 99999) == "99999"
    assert R.code_from_key("N", -1) is None and R.code_from_key("N", 100000) is None
    assert R.code_from_key("Z", 0) == "Z0000" and R.code_from_key("Z", -1) is None and R.code_from_key("Z", 10000) is None


def test_a_duplicate_of_another_rule_blocks_approval(tmp_path, store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("ann", PASSWORD, ["author"]); people.add_user("bob", PASSWORD, ["approver"])
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    head = {n: {"Authorization": "Bearer " + c.post("/auth/login", json={"user": n, "password": PASSWORD}).json()["token"]} for n in ("ann", "bob")}
    base = {"codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}
    for rid in ("DUP-A", "DUP-B"):
        assert c.post("/rules", json={"rule": {**base, "rule_id": rid}}, headers=head["ann"]).status_code == 201
        assert c.post(f"/rules/{rid}/versions/1/test", headers=head["ann"]).json()["passed"]
    assert c.post("/rules/DUP-A/versions/1/approve", headers=head["bob"]).status_code in (200, 409)
    blocked = c.post("/rules/DUP-B/versions/1/approve", headers=head["bob"])
    findings = c.get("/rules/DUP-B/versions/1/check", headers=head["bob"]).json()
    assert any(f["kind"] == "DUPLICATE" and f["severity"] == "block" for f in findings)
    assert blocked.status_code == 409 and "same conditions" in blocked.text


# certificates ----------------------------------------------------------------------------------
def test_a_certificate_whose_rule_text_was_changed_is_rejected(store):
    book = RuleBook(store, lambda: (Engine(store.load(store.active()), {}), store.load(store.active())), lambda s, a: s)
    book.create({"rule_id": "MUT-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann")
    sid = store.derive_snapshot(store.active(), [("MUT-1", 1, "active")], "t")
    lines = [{"seq": 1, **row("Z4001", "5")}]
    cert = proof.Proof(store).certificate_for(lines, 1, sid)
    assert not failed_checks(cert) and cert["body"]["edits"] and any(e["kind"] == "CUSTOM" for e in cert["body"]["edits"])
    cert["body"]["rule_bodies"]["MUT-1:1"] += " "
    assert any("matches its bound hash" in n for n in failed_checks(recompute(cert)))


def test_a_line_with_no_table_for_its_quarter_gets_a_valid_certificate(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "5", dos="2030-01-01")}], 1, store.active())
    assert cert["body"]["decision"] == {"disposition": "NOT_EVALUABLE", "reason": "NO_QUARTER"} and not failed_checks(cert)
    cert["body"]["decision"]["disposition"] = "PAY"
    assert failed_checks(recompute(cert))


def test_an_mue_edit_at_exactly_the_limit_is_not_accepted(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "9")}], 1, store.active())
    assert not failed_checks(cert)
    cert["body"]["line"]["units"] = "2"
    cert["body"]["group"][0]["units"] = "2"              # the limit is 2: 2 units is not over it
    assert any("exceed the limit" in n for n in failed_checks(recompute(cert)))


# passwords and lock-out ---------------------------------------------------------------------------
def test_password_length_limits_are_exact(store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("p10", "x" * 10, ["author"]); people.add_user("p128", "y" * 128, ["author"])
    for bad in ("z" * 9, "z" * 129):
        with pytest.raises(auth.AuthError):
            people.add_user("pbad", bad, ["author"])


def test_lockout_starts_on_the_sixth_failure_not_the_fifth(store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("lock", PASSWORD, ["author"])
    for _ in range(5):
        with pytest.raises(auth.AuthError):
            people.login("lock", "wrong password here")
    assert people.login("lock", PASSWORD)                     # five failures: still allowed in
    for _ in range(6):
        with pytest.raises(auth.AuthError):
            people.login("lock", "wrong password here")
    with pytest.raises(auth.Locked):
        people.login("lock", PASSWORD)


# the reload canary, subset and rollback ----------------------------------------------------------------
def test_the_canary_really_exercises_edits_in_every_held_quarter(store, monkeypatch):
    seen = []
    real = reference.evaluate
    monkeypatch.setattr(stream.reference, "evaluate", lambda *a, **k: seen.extend(real(*a, **k)) or seen[-0:] or real(*a, **k))
    snapshot = store.load(store.active())
    stream.canary(snapshot, Engine(snapshot, {}))
    results = real(stream.subset(snapshot, pl.DataFrame({"code": ["Z4001"]})), [])
    assert any(r.disposition.value == "DENY" for r in seen), "canary lines were all quarantined or unevaluable"
    assert not any(r.disposition.value in ("QUARANTINED", "NOT_EVALUABLE") for r in seen)


def test_subset_ignores_text_that_is_not_a_code(store):
    snapshot = store.load(store.active())
    got = stream.subset(snapshot, pl.DataFrame({"code": ["AB-12", "A B C", "Z4001", "toolongcode"]}))
    assert got.tables


def test_two_rollbacks_in_a_row_land_on_the_right_engine(store):
    live = stream.Live(store)
    a = store.active()
    columns = dict(store.load(a).tables["2027Q1", "PRA", "mue"]["columns"])
    ids = [a]
    import ingest
    for bump in (1, 2):
        columns = {**columns, "value": columns["value"] + 1}
        store.register(ingest.Parsed("2027Q1", "mue", "PRA", columns, MADE_UP_FILE), "t")
        ids.append(store.create_snapshot("t"))
    live.switch(ids[1], "t"); live.switch(ids[2], "t")
    assert live.rollback("t") == ids[1] and live.engine.snapshot_id == ids[1]
    assert live.rollback("t") == ids[0] and live.engine.snapshot_id == ids[0] == live.snapshot.snapshot_id


def test_reconcile_counts_each_outcome():
    frame = pl.DataFrame({"sequence_id": [1, 2, 3], "claim_id": ["a", "b", "c"], "line_id": ["1", "1", "1"]})
    results = pl.DataFrame({"sequence_id": [1, 2, 3], "version": [1, 1, 1], "claim_id": ["a", "b", "c"], "line_id": ["1", "1", "1"],
                            "disposition": ["PAY", "NOT_EVALUABLE", "QUARANTINED"]})
    r = stream.reconcile(frame, results)
    assert (r["processed"], r["quarantined"], r["not_evaluable"], r["lost"]) == (2, 1, 1, 0)


# ----- second round -----------------------------------------------------------------------------
import ingest  # noqa: E402
from schemas import ClaimLine  # noqa: E402
from test_fixes import _engine, _frame  # noqa: E402


def _two_quarter_store(tmp_path):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "tq"
    for quarter, pair in (("2026Q4", "11111\t11112"), ("2027Q1", "11113\t11114")):
        (root / quarter / "ptp_pra").mkdir(parents=True); (root / quarter / "mue_pra").mkdir(parents=True)
        (root / quarter / "ptp_pra" / "a.txt").write_text(head + f"{pair}\t\t20200101\t*\t0\tx\n")
        (root / quarter / "mue_pra" / "a.csv").write_text("HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    s = Store(tmp_path / "tqs")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    return s


@pytest.mark.parametrize("dos, expected", [("2026-11-01", "DENY"), ("2027-02-01", "PAY")])
def test_a_pair_belongs_only_to_the_quarter_of_its_date_of_service(tmp_path, dos, expected):
    s = _two_quarter_store(tmp_path)
    rows = [row("11111", "1", dos=dos, line_id="1"), row("11112", "1", dos=dos, line_id="2")]
    fast = _engine(s).run(_frame(rows)).results["disposition"].to_list()[1]
    snap = s.load(s.active())
    ref = reference.evaluate(snap, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"],
                                              r["code"], (), r["units"], i + 1) for i, r in enumerate(rows)])[1].disposition.value
    assert fast == ref == expected


@pytest.mark.parametrize("code, reviewable", [("Z4001", True), ("Z4002", False), ("Z4003", True)])
def test_mue_denials_are_reviewable_on_appeal_only_for_mai_1_and_3(api, code, reviewable):
    out = api.post("/challenge", json={"lines": [row(code, "9", ben="m")]}).json()["rows"][0]
    assert out["fast"]["edits"][0]["reviewable"] is reviewable and out["reference"]["edits"][0]["reviewable"] is reviewable
    assert out["agree"]


def test_the_challenge_compares_reviewable_too(api, monkeypatch):
    real = proof.Proof.run_reference

    def flipped(self, sid, frame):
        out = real(self, sid, frame)
        for e in out[1]["edits"]:
            e["reviewable"] = not e["reviewable"]
        return out
    monkeypatch.setattr(proof.Proof, "run_reference", flipped)
    assert api.post("/challenge", json={"lines": [row("Z4001", "9")]}).json()["disagreements"] == 1


def test_range_rules_may_name_one_code_but_not_run_backwards():
    base = {"rule_id": "RNG-1", "action": "DENY", "citation": "x"}
    assert R.parse_rule({**base, "codes": ["Z9001-Z9001"]}).codes == ("Z9001-Z9001",)
    with pytest.raises(R.RuleError):
        R.parse_rule({**base, "codes": ["Z9002-Z9001"]})
    assert R.code_from_key("ABC", 0) == "ABC" and R.code_from_key("ABC", 1) is None


def test_a_rules_own_tests_ignore_cms_edits_that_fire_on_the_same_lines(tmp_path, store):
    snapshot = store.load(store.active())
    book = RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)
    # Z4001's CMS limit is 2. The rule's "just outside" line has 3 units: the MUE denies it, the rule must not be credited with that.
    book.create({"rule_id": "OWN-1", "codes": ["Z4001"], "max_units": 2, "action": "DENY", "citation": "x"}, "ann")
    report = book.test("OWN-1", 1, "ann")
    assert report["passed"], report["failures"]


def test_diff_flags_exactly_the_fields_that_differ(store):
    snapshot = store.load(store.active())
    book = RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)
    base = {"rule_id": "DIF-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}
    book.create(base, "ann"); book.create({**base, "min_units": 3}, "ann")
    d = book.diff("DIF-1", 1, 2)
    assert d["changed_fields"] == ["version", "min_units"] or set(d["changed_fields"]) == {"version", "min_units"}
    assert not any(f["changed"] for f in book.diff("DIF-1", 2, 2)["fields"])


# certificate checks that must reject a forged or inconsistent record
@pytest.mark.parametrize("dos, code_pair", [("2026-08-15", ("Z1007", "Z1008")), ("2026-11-15", ("Z1009", "Z1010"))])
def test_certificates_accept_the_first_and_last_active_day_of_an_edit(store, dos, code_pair):
    lines = [{"seq": 1, **row(code_pair[0], "1", dos=dos, line_id="1")}, {"seq": 2, **row(code_pair[1], "1", dos=dos, line_id="2")}]
    cert = proof.Proof(store).certificate_for(lines, 2, store.active())
    assert cert["body"]["decision"]["disposition"] == "DENY" and not failed_checks(cert)


def _deny_cert(store):
    lines = [{"seq": 1, **row("Z1001", "1", line_id="1")}, {"seq": 2, **row("Z1002", "1", line_id="2")}]
    cert = proof.Proof(store).certificate_for(lines, 2, store.active())
    assert not failed_checks(cert)
    return cert


def test_a_ptp_certificate_must_point_at_the_column_one_line(store):
    cert = _deny_cert(store)
    cert["body"]["edits"][0]["other_sequence_id"] = 2          # itself, whose code is column two
    assert any("column one line is in the group" in n for n in failed_checks(recompute(cert)))


def test_a_ptp_certificate_needs_a_row_active_on_the_date_of_service(store):
    cert = _deny_cert(store)
    cert["body"]["edits"][0]["evidence"]["rows"][0]["effective"] = 20300101
    assert any("active on the date" in n for n in failed_checks(recompute(cert)))


def test_an_mue_certificate_counts_only_units_of_the_same_code(store):
    lines = [{"seq": 1, **row("Z4002", "3", line_id="1")}]       # MAI 2, limit 2
    cert = proof.Proof(store).certificate_for(lines, 1, store.active())
    assert not failed_checks(cert)
    cert["body"]["line"]["units"] = "1"
    cert["body"]["group"] = [{**cert["body"]["group"][0], "units": "1"},
                             {**cert["body"]["group"][0], "seq": 2, "line_id": "2", "code": "Z9999", "units": "9"}]
    assert any("exceed the limit" in n for n in failed_checks(recompute(cert)))


def test_an_mue_certificate_must_carry_the_mue_row_of_its_release(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "9")}], 1, store.active())
    cert["body"]["edits"][0]["evidence"]["release"] = 99
    assert any("evidence is the MUE row" in n for n in failed_checks(recompute(cert)))


def test_a_custom_edit_must_name_a_rule_that_the_snapshot_binds(store):
    book = RuleBook(store, lambda: (Engine(store.load(store.active()), {}), store.load(store.active())), lambda s, a: s)
    book.create({"rule_id": "MUT-2", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann")
    sid = store.derive_snapshot(store.active(), [("MUT-2", 1, "active")], "t")
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "5")}], 1, sid)
    assert not failed_checks(cert)
    cert["body"]["rule_bodies"]["MUT-2:2"] = "{}"
    next(e for e in cert["body"]["edits"] if e["kind"] == "CUSTOM")["rule_version"] = 2
    assert any("names a rule bound to the snapshot" in n for n in failed_checks(recompute(cert)))


def test_a_quarantined_line_has_a_valid_certificate_and_a_changed_reason_is_rejected(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("bad", "1")}], 1, store.active())
    assert cert["body"]["decision"]["disposition"] == "QUARANTINED" and not failed_checks(cert)
    cert["body"]["decision"]["reason"] = "NO_QUARTER"
    assert any("reason belongs to the outcome" in n for n in failed_checks(recompute(cert)))


# the reload canary must notice a wrong disposition or wrong edits, each on its own
@pytest.mark.parametrize("break_what", ["rule_id", "disposition"])
def test_the_canary_notices_either_kind_of_disagreement(store, break_what):
    snapshot = store.load(store.active())
    engine = Engine(snapshot, {})
    real = engine.run

    def wrong(frame):
        out = real(frame)
        if break_what == "rule_id":
            out.edits = out.edits.with_columns(pl.col("rule_id") + "-X")
        else:
            out.results = out.results.with_columns(
                pl.when(pl.col("sequence_id") == 1).then(pl.lit("QUARANTINED")).otherwise(pl.col("disposition")).alias("disposition"))
        return out
    engine.run = wrong
    with pytest.raises(Exception):
        stream.canary(snapshot, engine)


def test_a_pair_in_the_practitioner_table_is_not_an_edit_for_outpatient_lines(tmp_path):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "tt"
    for table, pair in (("pra", "11111\t11112"), ("oph", "11113\t11114")):
        (root / "2027Q1" / f"ptp_{table}").mkdir(parents=True); (root / "2027Q1" / f"mue_{table}").mkdir(parents=True)
        (root / "2027Q1" / f"ptp_{table}" / "a.txt").write_text(head + f"{pair}\t\t20200101\t*\t0\tx\n")
        (root / "2027Q1" / f"mue_{table}" / "a.csv").write_text("HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    s = Store(tmp_path / "tts")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    for source, pair, expected in (("practitioner", ("11111", "11112"), "DENY"), ("outpatient", ("11111", "11112"), "PAY"),
                                   ("outpatient", ("11113", "11114"), "DENY"), ("practitioner", ("11113", "11114"), "PAY")):
        rows = [row(pair[0], "1", source=source, line_id="1"), row(pair[1], "1", source=source, line_id="2")]
        assert _engine(s).run(_frame(rows)).results["disposition"].to_list()[1] == expected, (source, pair)


def test_a_rules_tests_are_not_credited_with_another_live_rules_edits(store):
    first = store.load(store.active())
    RuleBook(store, lambda: (Engine(first, {}), first), lambda s, a: s).create(
        {"rule_id": "LIVE-1", "codes": ["Z4001"], "min_units": 1, "action": "DENY", "citation": "x"}, "ann")
    snapshot = store.load(store.derive_snapshot(store.active(), [("LIVE-1", 1, "active")], "t"))   # LIVE-1 is in service
    assert snapshot.rules
    book = RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)
    book.create({"rule_id": "OWN-2", "codes": ["Z4001"], "max_units": 2, "action": "DENY", "citation": "x"}, "ann")
    report = book.test("OWN-2", 1, "ann")
    assert report["passed"], report["failures"]


def test_a_quarantined_line_in_a_quarter_with_no_table_still_has_a_valid_certificate(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("bad", "1", dos="2030-01-01")}], 1, store.active())
    assert cert["body"]["decision"]["disposition"] == "QUARANTINED" and not failed_checks(cert)


def test_very_large_same_day_groups_also_use_only_their_own_quarter_and_table(tmp_path):
    """Groups bigger than WIDE_GROUP take a different search path; it must still pick the table by quarter and claim source."""
    from engine import WIDE_GROUP
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "wide"
    layout = {("2026Q4", "pra"): "11111\t11112", ("2027Q1", "pra"): "11113\t11114",
              ("2026Q4", "oph"): "11115\t11116", ("2027Q1", "oph"): "11117\t11118"}
    for (quarter, table), pair in layout.items():
        (root / quarter / f"ptp_{table}").mkdir(parents=True); (root / quarter / f"mue_{table}").mkdir(parents=True)
        (root / quarter / f"ptp_{table}" / "a.txt").write_text(head + f"{pair}\t\t20200101\t*\t0\tx\n")
        (root / quarter / f"mue_{table}" / "a.csv").write_text("HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    s = Store(tmp_path / "wides")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    filler = [f"2{n:04d}" for n in range(WIDE_GROUP + 5)]
    rows, expect = [], {}
    for source, dos, ben, pair, denied in (
            ("practitioner", "2026-11-01", "a", ("11111", "11112"), True),     # its own quarter and table
            ("practitioner", "2027-02-01", "b", ("11111", "11112"), False),    # Q4's pair is not an edit in Q1
            ("outpatient", "2026-11-01", "c", ("11111", "11112"), False),      # practitioner's pair is not an edit for outpatient
            ("outpatient", "2027-02-01", "d", ("11117", "11118"), True)):
        for i, code in enumerate(filler + list(pair)):
            rows.append(row(code, "1", ben=ben, dos=dos, source=source, line_id=str(i)))
        expect[ben] = denied
    out = _engine(s).run(_frame(rows)).results
    by_group = {}
    for r, d in zip(rows, out["disposition"].to_list()):
        if r["code"] in ("11112", "11114", "11116", "11118"):
            by_group[r["beneficiary"]] = d
    assert by_group == {"a": "DENY", "b": "PAY", "c": "PAY", "d": "DENY"}


def test_a_retired_rule_does_not_block_a_new_identical_rule(store):
    snapshot = store.load(store.active())
    book = RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)
    base = {"codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}
    book.create({**base, "rule_id": "OLD-1"}, "ann")
    assert any(f["kind"] == "DUPLICATE" for f in (book.create({**base, "rule_id": "NEW-1"}, "ann") and book.check("NEW-1", 1)))
    with store._transaction() as db:
        db.execute("UPDATE rule_versions SET state='retired' WHERE rule_id='OLD-1'")
    assert not any(f["kind"] == "DUPLICATE" for f in book.check("NEW-1", 1))


def test_the_rule_list_says_what_has_been_tested_and_simulated(store):
    snapshot = store.load(store.active())
    book = RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)
    book.create({"rule_id": "LST-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann")
    first = next(r for r in book.list_rules() if r["rule_id"] == "LST-1")
    assert (first["tested"], first["simulated"], first["state"]) == (False, False, "draft")
    assert book.test("LST-1", 1, "ann")["passed"]
    now = next(r for r in book.list_rules() if r["rule_id"] == "LST-1")
    assert (now["tested"], now["simulated"], now["state"]) == (True, False, "tested")
    book.simulate("LST-1", 1, _frame([row("Z4001", "5")]), "ann")
    assert next(r for r in book.list_rules() if r["rule_id"] == "LST-1")["simulated"] is True


def test_a_certificate_cannot_claim_a_release_the_snapshot_does_not_hold(store):
    cert = _deny_cert(store)
    cert["body"]["edits"][0]["release"] = 2
    cert["body"]["edits"][0]["evidence"]["release"] = 2
    assert any("which the snapshot holds" in n for n in failed_checks(recompute(cert)))


def test_a_ptp_row_with_indicator_9_is_never_an_active_edit(store):
    cert = _deny_cert(store)
    cert["body"]["edits"][0]["evidence"]["rows"][0]["indicator"] = 9
    assert any("active on the date" in n for n in failed_checks(recompute(cert)))


def test_a_dme_line_has_a_valid_certificate_without_any_ptp_table(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "1", source="dme")}], 1, store.active())
    assert cert["body"]["decision"]["disposition"] == "PAY" and not failed_checks(cert)


def test_a_quarter_with_mue_but_no_ptp_table_is_not_evaluable_and_certified_so(tmp_path):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "half"
    for quarter in ("2027Q1", "2027Q2"):
        (root / quarter / "mue_pra").mkdir(parents=True)
        (root / quarter / "mue_pra" / "a.csv").write_text("HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    (root / "2027Q1" / "ptp_pra").mkdir(parents=True)
    (root / "2027Q1" / "ptp_pra" / "a.txt").write_text(head + "11111\t11112\t\t20200101\t*\t0\tx\n")
    s = Store(tmp_path / "halfs")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    cert = proof.Proof(s).certificate_for([{"seq": 1, **row("11111", "1", dos="2027-05-01")}], 1, s.active())
    assert cert["body"]["decision"] == {"disposition": "NOT_EVALUABLE", "reason": "NO_QUARTER"} and not failed_checks(cert)


# ----- third round: a fresh sample of mutants (seed 99) -------------------------------------------
def _book(store):
    snapshot = store.load(store.active())
    return RuleBook(store, lambda: (Engine(snapshot, {}), snapshot), lambda s, a: s)


@pytest.mark.parametrize("mods, expected", [("25 57 59 XS", "PAY"), ("25 57 59 XS LT", "QUARANTINED")])
def test_four_different_modifiers_are_valid_and_five_are_not(store, mods, expected):
    snapshot = store.load(store.active())
    r = row("Z9999", "1", mods=mods)
    fast = Engine(snapshot, {}).run(_frame([r])).results["disposition"].to_list()[0]
    ref = reference.evaluate(snapshot, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"],
                                                  r["code"], tuple(mods.split()), r["units"], 1)])[0].disposition.value
    assert fast == ref == expected


@pytest.mark.parametrize("dos, expected", [("0000-05-05", "QUARANTINED"), ("0001-05-05", "NOT_EVALUABLE")])
def test_year_zero_is_not_a_date_and_year_one_is(store, dos, expected):
    snapshot = store.load(store.active())
    r = row("Z9999", "1", dos=dos)
    fast = Engine(snapshot, {}).run(_frame([r])).results["disposition"].to_list()[0]
    ref = reference.evaluate(snapshot, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"],
                                                  r["code"], (), r["units"], 1)])[0].disposition.value
    assert fast == ref == expected


def test_a_rule_naming_a_code_and_a_range_next_to_it_passes_its_own_tests(store):
    book = _book(store)
    book.create({"rule_id": "NBR-1", "codes": ["Z4001", "Z4002-Z4004"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann")
    report = book.test("NBR-1", 1, "ann")
    assert report["passed"], report["failures"]


def test_reference_tables_are_rebuilt_for_a_different_snapshot_and_reused_for_the_same_one(store):
    book = _book(store)
    a = store.load(store.active())
    columns = dict(a.tables["2027Q1", "PRA", "mue"]["columns"])
    store.register(ingest.Parsed("2027Q1", "mue", "PRA", {**columns, "value": columns["value"] + 1}, MADE_UP_FILE), "t")
    b = store.load(store.create_snapshot("t"))
    assert book._reference_tables(a) is book._reference_tables(a)
    assert book._reference_tables(b) is not book._reference_tables(a)
    assert book._reference_tables(b).mue["2027Q1", "PRA"][0] == 2


def test_the_text_a_rule_was_drafted_from_is_kept(store):
    book = _book(store)
    book.create({"rule_id": "DRF-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann", "deny it please")
    assert book.history("DRF-1")["versions"][0]["body"]["drafted_from"] == "deny it please"


def test_a_version_cannot_be_approved_twice(store):
    book = _book(store)
    book.create({"rule_id": "TWI-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}, "ann")
    assert book.test("TWI-1", 1, "ann")["passed"]
    book.approve("TWI-1", 1, "bob")
    with pytest.raises(RuleBookError):
        book.approve("TWI-1", 1, "carl")                  # would replace bob as the recorded approver
    assert book.history("TWI-1")["versions"][0]["approver"] == "bob"


def test_an_mai_1_certificate_judges_the_line_alone_not_the_sum_of_the_code(store):
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "9")}], 1, store.active())
    cert["body"]["line"]["units"] = "1"
    cert["body"]["group"] = [{**cert["body"]["group"][0], "units": "1"}, {**cert["body"]["group"][0], "seq": 2, "line_id": "2", "units": "9"}]
    assert any("exceed the limit" in n for n in failed_checks(recompute(cert)))


def test_a_certificate_checks_the_mue_release_not_the_ptp_one(store):
    from test_proof import second_release
    _, second = second_release(store)                        # MUE release 2, PTP still release 1
    cert = proof.Proof(store).certificate_for([{"seq": 1, **row("Z4001", "9")}], 1, second)
    assert cert["body"]["edits"][0]["release"] == 2 and not failed_checks(cert)


# ----- PS3: "Generated output must be checked and traceable to its source" ------------------------
def _cert(store, code="Z4001", units="9"):
    return proof.Proof(store).certificate_for([{"seq": 1, **row(code, units)}], 1, store.active())


def test_a_certificate_names_the_source_file_of_every_table_release_it_used(store):
    cert = _cert(store)
    used = {(e["quarter"], e["rule_id"].split("-")[1], "mue" if e["kind"] == "MUE" else "ptp", e["release"]) for e in cert["body"]["edits"]}
    assert used
    listed = {(s["quarter"], s["table"], s["kind"], s["release"]) for s in cert["body"]["sources"]}
    assert used <= listed
    for s in cert["body"]["sources"]:
        assert s["files"] and all(len(f["sha256"]) == 64 and f["file"] for f in s["files"])
    assert not failed_checks(cert)


def test_a_certificate_with_a_missing_or_altered_source_is_rejected(store):
    gone = _cert(store)
    gone["body"]["sources"] = []
    assert any("source" in n for n in failed_checks(recompute(gone)))
    bad = _cert(store)
    bad["body"]["sources"][0]["files"][0]["sha256"] = "zz"
    assert any("source" in n for n in failed_checks(recompute(bad)))
