"""Regression tests for the hostile-judge findings (one test or group per finding)."""
import shutil
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

import app
import auth
import ingest
import stream
from engine import Engine
from store import Store, StoreError

HERE = Path(__file__).parent


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "data"
    ingest.export_sample(HERE, root)
    return root


@pytest.fixture
def store(tmp_path, sample):
    s = Store(tmp_path / "store")
    ingest.load(sample, s, "tester")
    s.activate(s.create_snapshot("tester"), "tester")
    return s


def signed_in(client, store, name="release-manager", roles=("approver",)):
    """Sign the client in; release and snapshot changes need the approver role."""
    auth.Auth(store.root / "auth.db").add_user(name, "correct horse battery", list(roles))
    token = client.post("/auth/login", json={"user": name, "password": "correct horse battery"}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token
    return client


def row(code="Z4001", units="5", ben="b", mods="", dos="2027-02-01", line_id="1", source="practitioner"):
    return dict(claim_id="c", line_id=line_id, beneficiary=ben, provider="p", dos=dos,
                source=source, code=code, modifiers=mods, units=units)


# 1. a refused folder must not leak its good half into a later snapshot
def test_refused_folder_registers_nothing_and_never_goes_live(tmp_path, sample, store):
    client = signed_in(TestClient(app.create_app(str(store.root), str(tmp_path / "incoming"))), store)
    bad = tmp_path / "incoming" / "bad"
    shutil.copytree(sample, bad)
    mue = bad / "2027Q1" / "mue_pra" / "sample.csv"
    mue.write_text(mue.read_text().replace("Z4001,2,1", "Z4001,99,1"))
    ptp = bad / "2027Q1" / "ptp_pra" / "sample.txt"
    ptp.write_text(ptp.read_text() + "garbage\n")
    before = len(store.releases())
    assert client.post("/releases", json={"folder": "bad"}).status_code == 409
    assert len(store.releases()) == before
    other = tmp_path / "incoming" / "other" / "2026Q3" / "mue_oph"
    other.mkdir(parents=True)
    (other.parents[1] / "SYNTHETIC").write_text("made-up\n")
    src = (sample / "2026Q3" / "mue_oph" / "sample.csv").read_text()
    (other / "x.csv").write_text(src.replace(",2,", ",3,", 1))
    assert client.post("/releases", json={"folder": "other"}).status_code == 200
    out = client.post("/claims/stream", json={"lines": [row()]}).json()["results"][0]
    assert out["disposition"] == "DENY"


# 2. memory must not grow with the square of one group's size
def _engine(store):
    return Engine(store.load(store.active()))


def _frame(rows):
    cols = ["claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "modifiers", "units"]
    return pl.DataFrame(rows, schema={c: pl.String for c in cols}).with_columns(
        sequence_id=pl.int_range(1, len(rows) + 1, dtype=pl.Int64))


def test_one_huge_group_stays_small_in_memory(store):
    import tracemalloc
    rows = [row(code=f"{10000 + i}", units="1", line_id=str(i)) for i in range(4000)]
    engine = _engine(store)
    tracemalloc.start()
    engine.run(_frame(rows))
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 300_000_000, f"peak {peak / 1e6:.0f} MB"


def test_wide_group_matches_reference(store):
    import reference
    from schemas import ClaimLine
    rows = [row(code="Z1003", ben="w", line_id="a"), row(code="Z1004", ben="w", line_id="b"),
            row(code="Z1001", ben="w", line_id="c"), row(code="Z1002", ben="w", line_id="d", mods="59")]
    rows += [row(code=f"{20000 + i}", ben="w", line_id=f"f{i}", units="1") for i in range(150)]
    got = _engine(store).run(_frame(rows))
    snap = store.load(store.active())
    want = reference.evaluate(snap, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"],
                                               r["source"], r["code"], tuple(r["modifiers"].split()), r["units"], i + 1)
                                     for i, r in enumerate(rows)])
    fired = {}
    for s, k, rid in got.edits.select("sequence_id", "kind", "rule_id").iter_rows():
        fired.setdefault(s, set()).add((k, rid))
    for r in want:
        assert fired.get(r.sequence_id, set()) == {(e.edit_type.value, e.rule_id) for e in r.edits}
    assert any(r.edits for r in want[:4])


# 3. only ASCII modifiers and codes are valid; unicode case folding must not forge them
@pytest.mark.parametrize("field, value, reason", [
    ("mods", "xſ", "BAD_MODIFIER"), ("mods", "ß", "BAD_MODIFIER"), ("mods", "ﬁ", "BAD_MODIFIER"),
    ("mods", "Rı", "BAD_MODIFIER"), ("code", "1234ı", "BAD_CODE"), ("code", "Z1００1", "BAD_CODE"),
    ("mods", "xs", None), ("mods", "XS", None), ("code", "z4001", None)])
def test_non_ascii_lookalikes_are_quarantined(store, field, value, reason):
    import reference
    from schemas import ClaimLine
    r = row(code=value if field == "code" else "Z1004", units="1", mods=value if field == "mods" else "")
    out = _engine(store).run(_frame([r])).results
    assert out["reason"][0] == reason
    ref = reference.evaluate(store.load(store.active()), [ClaimLine(
        r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"], r["code"],
        tuple(r["modifiers"].split()), r["units"], 1)])[0]
    assert (ref.reason.value if ref.reason else None) == reason


def test_lookalike_modifier_cannot_bypass_an_edit(store):
    out = _engine(store).run(_frame([row("Z1003", "1"), row("Z1004", "1", mods="xſ", line_id="2")])).results
    assert out["reason"].to_list() == [None, "BAD_MODIFIER"]


# 4. a snapshot's body must match its id; the audit chain can be keyed
def test_tampered_snapshot_body_is_refused(store):
    import json, sqlite3
    sid = store.active()
    db = sqlite3.connect(store.path)
    body = json.loads(db.execute("SELECT body FROM snapshots").fetchone()[0])
    body["releases"][0][3] = 99
    db.execute("UPDATE snapshots SET body=?", (json.dumps(body, sort_keys=True),))
    db.commit()
    with pytest.raises(StoreError, match="does not match its id"):
        store.load(sid)


def test_keyed_audit_chain_cannot_be_recomputed_without_the_key(tmp_path, sample, monkeypatch):
    import sqlite3
    import store as S
    monkeypatch.setenv("PRECEPT_AUDIT_KEY", "k1")
    s = Store(tmp_path / "keyed")
    ingest.load(sample, s, "tester")
    assert s.verify_audit()[0]
    db, prev = sqlite3.connect(s.path), S.GENESIS
    for r in s.audit_log():  # an attacker without the key recomputes with plain sha256
        actor = "mallory" if r["seq"] == 2 else r["actor"]
        h = S._chain(prev, r["seq"], r["at"], actor, r["action"], r["detail"], key=b"")
        db.execute("UPDATE audit SET actor=?, previous=?, hash=? WHERE seq=?", (actor, prev, h, r["seq"]))
        prev = h
    db.commit()
    assert not s.verify_audit()[0]


# 5. activating the active snapshot adds nothing to the rollback stack
def test_activating_the_active_snapshot_twice_does_not_break_rollback(tmp_path, sample, store):
    first = store.active()
    target = sample / "2026Q4" / "mue_pra" / "sample.csv"
    target.write_text(target.read_text().replace("Z4001,2,1", "Z4001,3,1"))
    ingest.load(sample, store, "tester")
    second = store.create_snapshot("tester")
    store.activate(second, "tester")
    store.activate(second, "tester")
    assert store.rollback("tester").snapshot_id == first


# 6. file extensions: upper-case ones count, strays refuse the folder instead of vanishing
def _tiny_root(tmp_path, ptp_names, extra=()):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "r"
    for kind, name, text in (("ptp_pra", ptp_names[0], head + "10001\t10002\t\t20200101\t*\t1\tx\n"),
                             ("ptp_pra", ptp_names[1], head + "10003\t10004\t\t20200101\t*\t0\tx\n"),
                             ("mue_pra", "m.CSV", "HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n10001,2,1 Line\n")):
        (root / "2027Q1" / kind).mkdir(parents=True, exist_ok=True)
        (root / "2027Q1" / kind / name).write_text(text)
    for rel in extra:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x")
    return root


def test_uppercase_extensions_are_read(tmp_path):
    root = _tiny_root(tmp_path, ("a.txt", "b.TXT"))
    loaded, refused = ingest.load(root, Store(tmp_path / "s"), "t")
    assert not refused
    assert {r["name"]: r["data"] for r in loaded} == {"2027Q1 PTP PRA": 2, "2027Q1 MUE PRA": 1}


def test_stray_file_refuses_the_folder(tmp_path):
    root = _tiny_root(tmp_path, ("a.txt", "b.txt"), extra=["2027Q1/ptp_pra/c.dat"])
    store = Store(tmp_path / "s")
    loaded, refused = ingest.load(root, store, "t")
    assert not loaded and "UNRECOGNISED_FILE" in refused[0] and store.releases() == []


# 7. one bad DE-SynPUF date must not stop the load; the engine quarantines it
def test_bad_synpuf_dates_pass_through(tmp_path):
    import claims
    q = ["2026Q4", "2027Q1"]
    for bad in ("20100230", "20101301", "20100000", "１２３４５６７８"):
        assert claims.shift_date(bad, q) == bad
    path = tmp_path / "c.csv"
    path.write_text("DESYNPUF_ID,CLM_ID,CLM_FROM_DT,PRF_PHYSN_NPI_1,HCPCS_CD_1\nB1,C1,20100105,N1,99213\nB2,C2,20100230,N1,99213\n")
    got = claims.load_synpuf(path, "practitioner", q)
    assert got["dos"].to_list()[1] == "20100230" and got["dos"].to_list()[0] != "20100105"


# 8. a restarted job keeps its batch count and snapshot and refuses changed input
def _job_frame(n=40, code="Z9999"):
    return _frame([row(code=code, ben=f"b{i}", line_id=str(i), units="1") for i in range(n)])


def test_restarted_job_refuses_changed_input_and_keeps_batch_count(tmp_path, store):
    engine, out = _engine(store), tmp_path / "out"
    stream.run_job(engine, _job_frame(), out, batches=4)
    with pytest.raises(stream.JobError, match="input"):
        stream.run_job(engine, _job_frame(code="Z9998"), out, batches=4)
    again = stream.run_job(engine, _job_frame(), out, batches=7)  # asks for 7: the job keeps 4
    assert again == {"processed": 0, "already_committed": 4}
    assert len(list(out.glob("results-*.parquet"))) == 4


def test_restarted_job_refuses_a_different_snapshot(tmp_path, sample, store):
    out = tmp_path / "out"
    stream.run_job(_engine(store), _job_frame(), out, batches=4, pause=0)
    target = sample / "2026Q4" / "mue_pra" / "sample.csv"
    target.write_text(target.read_text().replace("Z4001,2,1", "Z4001,3,1"))
    ingest.load(sample, store, "t")
    other = Engine(store.load(store.create_snapshot("t")))
    with pytest.raises(stream.JobError, match="snapshot"):
        stream.run_job(other, _job_frame(), out, batches=4)


# 9. D-19: a line whose code has no published MUE says so
def test_no_published_mue_is_stated(tmp_path, store):
    client = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    rows = client.post("/claims/stream", json={"lines": [
        row("Z9999", "1", ben="a"), row("Z4001", "1", ben="b"), row("bad", "1", ben="c")]}).json()["results"]
    assert "no published MUE" in " ".join(rows[0]["notes"]) and "Z9999" in " ".join(rows[0]["notes"])
    assert rows[1]["notes"] == [] and rows[2]["notes"] == []


# 14. odd strings never give a 500
def test_lone_surrogate_is_a_client_error_not_a_500(tmp_path, store):
    client = TestClient(app.create_app(str(store.root), str(tmp_path / "in")), raise_server_exceptions=False)
    body = ('{"lines":[{"claim_id":"c","line_id":"1","beneficiary":"b","provider":"\\ud800","dos":"2027-02-01",'
            '"source":"practitioner","code":"Z1001","modifiers":"","units":"1"}]}')
    r = client.post("/claims/stream", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert client.get("/health").json()["lines_received"] == 0


# 15. year 0000 is a bad date in both engines
def test_year_zero_is_bad_date(store):
    out = _engine(store).run(_frame([row(dos="0000-01-01")])).results
    assert out["reason"][0] == "BAD_DATE"


def test_adjustment_of_an_earlier_line_keeps_its_notes(tmp_path, store):
    client = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    client.post("/claims/stream", json={"lines": [row("Z1008", "1", ben="w", line_id="1")]})
    late = client.post("/claims/stream", json={"lines": [row("Z1007", "1", ben="w", line_id="2")]}).json()
    assert late["adjustments"] and late["adjustments"][0]["disposition"] == "DENY"
    assert "Z1008" in late["adjustments"][0]["notes"][0]


# 13. lines, results and sequence ids survive a restart; a retry adds nothing
def _client(tmp_path, store):
    return TestClient(app.create_app(str(store.root), str(tmp_path / "in")))


def test_state_survives_a_restart(tmp_path, store):
    first = _client(tmp_path, store)
    r1 = first.post("/claims/stream", json={"lines": [row("Z1008", "1", ben="w", line_id="1")]}).json()
    assert r1["results"][0]["sequence_id"] == 1
    again = _client(tmp_path, store)  # a new process on the same store
    assert again.get("/health").json()["lines_received"] == 1
    assert again.get("/results/1").json()["current"]["disposition"] == "PAY"
    late = again.post("/claims/stream", json={"lines": [row("Z1007", "1", ben="w", line_id="2")]}).json()
    assert late["results"][0]["sequence_id"] == 2          # ids continue, none reused
    assert late["adjustments"][0]["sequence_id"] == 1      # the earlier line is still adjustable
    shown = _client(tmp_path, store).get("/results/1").json()
    assert shown["current"]["disposition"] == "DENY" and shown["superseded"][0]["disposition"] == "PAY"


def test_a_retry_with_the_same_key_adds_nothing(tmp_path, store):
    client = _client(tmp_path, store)
    body, key = {"lines": [row("Z1008", "1", ben="r", line_id="1"), row("Z1008", "1", ben="r2", line_id="2")]}, {"Idempotency-Key": "batch-1"}
    first = client.post("/claims/stream", json=body, headers=key)
    retry = _client(tmp_path, store).post("/claims/stream", json=body, headers=key)  # even after a restart
    assert retry.status_code == 200 and retry.json() == first.json()
    assert client.get("/health").json()["lines_received"] == 2
    changed = {"lines": [row("Z1008", "9", ben="r", line_id="1")]}
    assert client.post("/claims/stream", json=changed, headers=key).status_code == 409
    assert client.post("/claims/stream", json=body, headers={"Idempotency-Key": "x" * 200}).status_code == 422


def test_without_a_key_identical_lines_are_separate_lines(tmp_path, store):  # D-25
    client = _client(tmp_path, store)
    body = {"lines": [row("Z1008", "1", ben="d", line_id="1")]}
    client.post("/claims/stream", json=body)
    client.post("/claims/stream", json=body)
    assert client.get("/health").json()["lines_received"] == 2


# 10. the check is not green while cases are unreviewed or set B did not run
def test_check_fails_without_review_and_set_b_unless_draft(monkeypatch, capsys):
    import check
    monkeypatch.delenv("NCCI_DATA_DIR", raising=False)
    assert check.main([]) == 1
    out = capsys.readouterr().out
    assert "UNAPPROVED" in out and "NOT RUN" in out
    assert check.main(["--draft"]) == 0


# 11. real E/M ranges; "any Y code" only for sample data; MAI reviewability (D-28)
def _real_store(tmp_path, codes):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "real"
    (root / "2027Q1" / "ptp_pra").mkdir(parents=True)
    (root / "2027Q1" / "mue_pra").mkdir(parents=True)
    (root / "2027Q1" / "ptp_pra" / "a.txt").write_text(head + "".join(f"11111\t{c}\t\t20200101\t*\t1\tx\n" for c in codes))
    (root / "2027Q1" / "mue_pra" / "a.csv").write_text(
        "HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n11112,1,1 Line\n11113,1,2 Edit\n11114,1,3 Edit\n")
    s = Store(tmp_path / "rs")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    return s


EM_CASES = {"99201": False, "99202": True, "99499": True, "99500": False, "92001": False, "92002": True,
            "92014": True, "92015": False, "99211": True, "G0463": False, "Y1001": False, "1234Y": False}


@pytest.mark.parametrize("modifier", ["25", "57", "24", "27"])
def test_real_em_ranges_decide_whether_25_57_24_27_count(tmp_path, modifier):
    import reference
    from schemas import ClaimLine
    s = _real_store(tmp_path, list(EM_CASES))
    rows = []
    for code in EM_CASES:
        rows += [row("11111", "1", ben=code, line_id="1"), row(code, "1", ben=code, mods=modifier, line_id="2")]
    got = dict(_engine(s).run(_frame(rows)).results.select("sequence_id", "disposition").iter_rows())
    snap = s.load(s.active())
    want = reference.evaluate(snap, [ClaimLine(r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"],
                                               r["source"], r["code"], tuple(r["modifiers"].split()), r["units"], i + 1)
                                     for i, r in enumerate(rows)])
    for i, code in enumerate(EM_CASES):
        expected = "PAY" if EM_CASES[code] else "DENY"
        assert got[2 * i + 2] == expected == want[2 * i + 1].disposition.value, code


def test_y_codes_are_em_only_in_sample_data(tmp_path, store):
    assert store.load(store.active()).synthetic
    out = _engine(store).run(_frame([row("Z1013", "1", line_id="1"), row("Y1001", "1", line_id="2", mods="25")]))
    assert out.results["reason"].to_list() == [None, None]
    real = _real_store(tmp_path, ["Y1001"])
    assert not real.load(real.active()).synthetic


def test_mixing_sample_and_real_data_in_one_store_is_refused(tmp_path, sample, store):
    real = tmp_path / "real2"
    (real / "2027Q1" / "mue_pra").mkdir(parents=True)
    (real / "2027Q1" / "mue_pra" / "a.csv").write_text("HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    loaded, refused = ingest.load(real, store, "t")
    assert not loaded and "SYNTHETIC" in refused[0]


@pytest.mark.parametrize("code, mai, reviewable", [("Z4001", 1, True), ("Z4002", 2, False), ("Z4003", 3, True)])
def test_mue_reviewable_on_appeal_follows_mai(store, code, mai, reviewable):
    import csv
    limit = next(r for r in csv.DictReader(open(HERE / "sample_mue.csv"))
                 if r["code"] == code and r["quarter"] == "2027Q1" and r["table"] == "PRA")
    assert int(limit["mai"]) == mai
    edits = _engine(store).run(_frame([row(code, str(int(limit["value"]) + 1))])).edits
    assert edits["kind"].to_list() == ["MUE"] and edits["reviewable"].to_list() == [reviewable]


# 12. the benchmark's memory figure is in real MB on every platform
def test_peak_memory_is_in_megabytes():
    import bench
    block = np.ones(25_000_000)  # about 200 MB, touched
    assert block.sum() > 0
    assert 150 < bench.peak_memory_mb() < 6000


# D-12 addendum: G0463 counts as E/M for modifiers 25 and 27, on hospital outpatient lines only
def _real_two_tables(tmp_path):
    head = "Pre\nC1\tC2\t*\tEff\tDel\tMod\tR\n"
    root = tmp_path / "g"
    for table in ("pra", "oph"):
        (root / "2027Q1" / f"ptp_{table}").mkdir(parents=True)
        (root / "2027Q1" / f"mue_{table}").mkdir(parents=True)
        (root / "2027Q1" / f"ptp_{table}" / "a.txt").write_text(head + "11111\tG0463\t\t20200101\t*\t1\tx\n")
        (root / "2027Q1" / f"mue_{table}" / "a.csv").write_text(
            "HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator\n11111,9,1 Line\n")
    s = Store(tmp_path / "gs")
    assert not ingest.load(root, s, "t")[1]
    s.activate(s.create_snapshot("t"), "t")
    return s


@pytest.mark.parametrize("source, modifier, expected", [
    ("outpatient", "25", "PAY"), ("outpatient", "27", "PAY"), ("outpatient", "24", "DENY"),
    ("outpatient", "57", "DENY"), ("practitioner", "25", "DENY"), ("practitioner", "27", "DENY")])
def test_g0463_is_em_for_25_and_27_on_outpatient_lines_only(tmp_path, source, modifier, expected):
    import reference
    from schemas import ClaimLine
    s = _real_two_tables(tmp_path)
    rows = [row("11111", "1", source=source, line_id="1"), row("G0463", "1", source=source, mods=modifier, line_id="2")]
    got = _engine(s).run(_frame(rows)).results["disposition"].to_list()[1]
    want = reference.evaluate(s.load(s.active()), [ClaimLine(
        r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"], r["code"],
        tuple(r["modifiers"].split()), r["units"], i + 1) for i, r in enumerate(rows)])[1].disposition.value
    assert got == want == expected


# 3. outcomes: PAY, DENY, NOT_EVALUABLE, QUARANTINED
def test_four_outcomes_and_their_reasons(tmp_path, store):
    client = _client(tmp_path, store)
    loop = [row(c, "1", ben="loop", line_id=str(i)) for i, c in enumerate(("Z1031", "Z1032", "Z1033"))]
    rows = (loop + [row("Z9999", "1", ben="ok"), row("Z4001", "9", ben="den"),
                    row("Z1001", "1", ben="old", dos="2026-06-30"), row("Z1001", "0", ben="bad")])
    got = client.post("/claims/stream", json={"lines": rows}).json()["results"]
    seen = [(r["disposition"], r["reason_code"]) for r in got]
    assert seen == [("NOT_EVALUABLE", "EDIT_LOOP")] * 3 + [("PAY", None), ("DENY", None),
                                                           ("NOT_EVALUABLE", "NO_QUARTER"), ("QUARANTINED", "BAD_UNITS")]
    assert "loop" in got[0]["reason"] and "held" in got[5]["reason"]


def test_quarantined_is_only_invalid_input(store):
    import random
    pool = dict(code=["Z1001", "Z1031", "bad", "Z4001", ""], dos=["2027-02-01", "2026-06-30", "x"],
                units=["1", "0", "9"], source=["practitioner", "nope"])
    random.seed(3)
    rows = [row(**{k: random.choice(v) for k, v in pool.items()}, ben=str(i % 4), line_id=str(i)) for i in range(300)]
    out = _engine(store).run(_frame(rows)).results
    invalid = {"MISSING_FIELD", "BAD_SOURCE", "BAD_CODE", "BAD_MODIFIER", "BAD_UNITS", "BAD_DATE"}
    for d, r in out.select("disposition", "reason").iter_rows():
        assert d in {"PAY", "DENY", "NOT_EVALUABLE", "QUARANTINED"}
        assert (d == "QUARANTINED") == (r in invalid)
        assert (d == "NOT_EVALUABLE") == (r in {"NO_QUARTER", "EDIT_LOOP"})
