"""Regression tests for the hostile-judge findings (one test or group per finding)."""
import shutil
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

import app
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


def row(code="Z4001", units="5", ben="b", mods="", dos="2027-02-01", line_id="1", source="practitioner"):
    return dict(claim_id="c", line_id=line_id, beneficiary=ben, provider="p", dos=dos,
                source=source, code=code, modifiers=mods, units=units)


# 1. a refused folder must not leak its good half into a later snapshot
def test_refused_folder_registers_nothing_and_never_goes_live(tmp_path, sample, store):
    client = TestClient(app.create_app(str(store.root), str(tmp_path / "incoming")))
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
    assert out["quarantine"][0] == reason
    ref = reference.evaluate(store.load(store.active()), [ClaimLine(
        r["claim_id"], r["line_id"], r["beneficiary"], r["provider"], r["dos"], r["source"], r["code"],
        tuple(r["modifiers"].split()), r["units"], 1)])[0]
    assert (ref.quarantine_reason.value if ref.quarantine_reason else None) == reason


def test_lookalike_modifier_cannot_bypass_an_edit(store):
    out = _engine(store).run(_frame([row("Z1003", "1"), row("Z1004", "1", mods="xſ", line_id="2")])).results
    assert out["quarantine"].to_list() == [None, "BAD_MODIFIER"]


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
