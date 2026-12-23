"""Ingestion, releases, snapshots, stream processing and hot reload.

Set PRECEPT_FULL=1 to run the reload proof at full size (1,000,000 lines, large tables)."""
import gc
import json
import os
import sqlite3
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

import app
import bench
import check
import claims
import ingest
import stream
from engine import Engine
from store import Store, StoreError

HERE = Path(__file__).parent
HEADER = "Made-up\nColumn 1\tColumn 2\t*\tEffective\tDeletion\tModifier\tRationale\n"
GOOD = "Z1001\tZ1002\t\t20200101\t*\t1\tx"
MUE_HEADER = "Made-up\nCode,MUE Values,MUE Adjudication Indicator,MUE Rationale\n"


def ptp_file(folder, *rows, name="a.txt"):
    path = folder / name
    path.write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def mue_file(folder, *rows):
    path = folder / "a.csv"
    path.write_text(MUE_HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "data"
    ingest.export_sample(HERE, root)
    return root


@pytest.fixture
def loaded(tmp_path, sample):
    store = Store(tmp_path / "store")
    rows, refused = ingest.load(sample, store, "tester")
    assert not refused
    return store, rows


def reason(call):
    with pytest.raises(ingest.Rejected) as caught:
        call()
    return caught.value.errors[0].reason


@pytest.mark.parametrize("row, expected", [
    ("Z1001\tZ1002\t\t20200101\t*", "FIELD_COUNT"),
    ("Z10\tZ1002\t\t20200101\t*\t1", "BAD_CODE"),
    ("Z1001\tZ1001\t\t20200101\t*\t1", "SAME_CODE"),
    ("Z1001\tZ1002\t\t20200230\t*\t1", "BAD_EFFECTIVE_DATE"),
    ("Z1001\tZ1002\t\t2020011\t*\t1", "BAD_EFFECTIVE_DATE"),
    ("Z1001\tZ1002\t\t20200101\tnever\t1", "BAD_DELETION_DATE"),
    ("Z1001\tZ1002\t\t20200101\t20190101\t1", "DELETION_BEFORE_EFFECTIVE"),
    ("Z1001\tZ1002\t\t20200101\t*\t2", "BAD_INDICATOR"),
])
def test_each_bad_ptp_row_refuses_the_file(tmp_path, row, expected):
    assert reason(lambda: ingest.read_ptp_file(ptp_file(tmp_path, GOOD, row))) == expected


def test_damaged_first_row_is_not_taken_for_a_header(tmp_path):
    path = ptp_file(tmp_path, "Z1?01\tZ1002\t\t20200101\t*\t1", GOOD.replace("Z1001", "Z1003"))
    assert reason(lambda: ingest.read_ptp_file(path)) == "BAD_CODE"


def test_errors_name_the_row_but_never_its_contents(tmp_path):
    with pytest.raises(ingest.Rejected) as caught:
        ingest.read_ptp_file(ptp_file(tmp_path, GOOD, "Z1001\tQ?\t\t20200101\t*\t1"))
    error = caught.value.errors[0]
    assert (error.file, error.row, caught.value.total) == ("a.txt", 4, 1)
    assert "Z1001" not in str(caught.value) and "Q?" not in str(caught.value)


def test_counts_reconcile_with_blank_lines_and_crlf(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes((HEADER + GOOD + "\n\n" + GOOD.replace("Z1001", "Z1003") + "\n").replace("\n", "\r\n").encode())
    _, counts = ingest.read_ptp_file(path)
    assert (counts.lines, counts.preamble, counts.blank, counts.data) == (5, 2, 1, 2)


@pytest.mark.parametrize("content, expected", [
    (b"PK\x03\x04\x00\x00", "BINARY_FILE"), (b"", "NO_DATA_ROWS"), (HEADER.encode(), "NO_DATA_ROWS")])
def test_files_without_usable_data(tmp_path, content, expected):
    path = tmp_path / "a.txt"
    path.write_bytes(content)
    assert reason(lambda: ingest.read_ptp_file(path)) == expected


def test_overlapping_periods_refused_across_parts_but_reinstatement_allowed(tmp_path):
    old = ptp_file(tmp_path, "Z1001\tZ1002\t\t20200101\t20201231\t1", name="a.txt")
    new = ptp_file(tmp_path, "Z1001\tZ1002\t\t20220101\t*\t1", name="b.txt")
    assert ingest.parse_ptp("2026Q4", "PRA", [old, new]).rows == 2
    clash = ptp_file(tmp_path, "Z1001\tZ1002\t\t20201231\t*\t0", name="c.txt")
    assert reason(lambda: ingest.parse_ptp("2026Q4", "PRA", [old, clash])) == "OVERLAPPING_PAIR"


def test_never_active_rows_do_not_count_as_overlap(tmp_path):
    path = ptp_file(tmp_path, "Z1001\tZ1002\t\t20200101\t20200101\t9", GOOD)
    assert ingest.parse_ptp("2026Q4", "PRA", [path]).rows == 2


def test_loops_are_counted(tmp_path):
    edge = lambda a, b: f"{a}\t{b}\t\t20200101\t*\t1"
    chain = ptp_file(tmp_path, edge("Z1001", "Z1002"), edge("Z1002", "Z1003"))
    assert ingest.parse_ptp("2026Q4", "PRA", [chain]).codes_in_loops == 0
    loop = ptp_file(tmp_path, edge("Z1001", "Z1002"), edge("Z1002", "Z1001"), edge("Z1002", "Z1003"))
    assert ingest.parse_ptp("2026Q4", "PRA", [loop]).codes_in_loops == 2


@pytest.mark.parametrize("row, expected", [
    ("Z1,1,1 x", "BAD_CODE"), ("Z4001,-1,1", "BAD_VALUE"), ("Z4001,1.5,1", "BAD_VALUE"),
    ("Z4001,1,4", "BAD_MAI"), ("Z4001,1,12", "BAD_MAI"), ("Z4001", "BAD_VALUE")])
def test_each_bad_mue_row_refuses_the_file(tmp_path, row, expected):
    assert reason(lambda: ingest.read_mue_file(mue_file(tmp_path, "Z4009,1,1", row))) == expected


def test_mue_needs_a_header_and_unique_codes(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("Z4001,1,1\n", encoding="utf-8")
    assert reason(lambda: ingest.read_mue_file(path)) == "NO_HEADER_ROW"
    assert reason(lambda: ingest.read_mue_file(mue_file(tmp_path))) == "NO_DATA_ROWS"
    twice = mue_file(tmp_path, "Z4001,1,1", "Z4001,2,1")
    assert reason(lambda: ingest.parse_mue("2026Q4", "PRA", [twice])) == "DUPLICATE_CODE"


def test_manifest_row_count_catches_a_truncated_file(tmp_path, sample):
    (sample / "manifest.json").write_text(json.dumps({"2026Q3/mue_dme": 99}))
    _, refused = ingest.load(sample, Store(tmp_path / "s"), "tester")
    assert len(refused) == 1 and "ROW_COUNT_MISMATCH" in refused[0]


def test_every_sample_release_loads_and_reconciles(loaded):
    store, rows = loaded
    assert len(rows) == 15 and len(store.releases()) == 15
    for r in rows:
        assert r["lines"] == r["preamble"] + r["blank"] + r["data"] and r["data"] == r["stored"]
    with (HERE / "sample_ptp.csv").open() as ptp, (HERE / "sample_mue.csv").open() as mue:
        assert sum(r["stored"] for r in rows) == len(ptp.readlines()) + len(mue.readlines()) - 2


def test_arrays_are_read_only_and_sorted(loaded):
    store, _ = loaded
    tables = store.load(store.create_snapshot("tester")).tables
    key = tables[("2026Q4", "PRA", "ptp")]["columns"]["key"]
    assert np.all(np.diff(key) >= 0)
    with pytest.raises(ValueError):
        key[0] = 1


def test_corrupt_replacement_changes_nothing(tmp_path, sample, loaded):
    store, _ = loaded
    before = store.create_snapshot("tester")
    store.activate(before, "tester")
    target = sample / "2027Q1" / "ptp_pra" / "sample.txt"
    target.write_text(target.read_text() + "broken\trow\n")
    _, refused = ingest.load(sample, store, "tester")
    assert len(refused) == 1 and len(store.releases()) == 15
    assert store.active() == before and store.create_snapshot("tester") == before
    assert any(e["action"] == "release_rejected" for e in store.audit_log())


def test_replacement_file_is_a_new_release_and_old_snapshot_still_loads(sample, loaded):
    store, _ = loaded
    old = store.create_snapshot("tester")
    ingest.load(sample, store, "tester")  # identical content: no new release
    assert len(store.releases()) == 15
    target = sample / "2027Q1" / "mue_pra" / "sample.csv"
    target.write_text(target.read_text().replace("Z4001,2,1", "Z4001,3,1"))
    ingest.load(sample, store, "tester")
    new = store.create_snapshot("tester")
    key, code = ("2027Q1", "PRA", "mue"), ingest.encode("Z4001")

    def limit(snapshot):
        table = store.load(snapshot).tables[key]
        columns = table["columns"]
        return table["release"], int(columns["value"][columns["code"] == code][0])

    assert new != old and limit(old) == (1, 2) and limit(new) == (2, 3)
    assert store.create_snapshot("tester", pins={key: 1}) == old
    with pytest.raises(StoreError):
        store.create_snapshot("tester", pins={key: 9})


def test_activate_and_rollback(sample, loaded):
    store, _ = loaded
    first = store.create_snapshot("tester")
    with pytest.raises(StoreError):
        store.rollback("tester")
    store.activate(first, "tester")
    target = sample / "2027Q1" / "mue_dme" / "sample.csv"
    target.write_text(target.read_text() + "Z5009,4,2,sample\n")
    ingest.load(sample, store, "tester")
    second = store.create_snapshot("tester")
    store.activate(second, "tester")
    assert store.active() == second
    assert store.rollback("tester").snapshot_id == first and store.active() == first


def test_tampered_compiled_table_cannot_be_activated(loaded):
    store, _ = loaded
    good = store.create_snapshot("tester")
    store.activate(good, "tester")
    release = next(r for r in store.releases() if r["kind"] == "mue")
    key = (release["quarter"], release["table_type"], "mue")
    path = store.compiled / release["content_hash"] / "value.npy"
    array = np.load(path)
    array[0] += 1
    np.save(path, array)
    for damaged in (lambda: store.activate(good, "tester"), lambda: store.load(good)):
        with pytest.raises(StoreError, match="does not match"):
            damaged()
    path.write_bytes(b"junk")
    with pytest.raises(StoreError, match="unreadable"):
        store.load(good)
    assert store.active() == good and key in {(r["quarter"], r["table_type"], r["kind"]) for r in store.releases()}


def test_reloading_repairs_a_damaged_compiled_table(sample, loaded):
    store, _ = loaded
    snapshot = store.create_snapshot("tester")
    next(store.compiled.glob("*/*.npy")).write_bytes(b"junk")
    ingest.load(sample, store, "tester")
    assert store.load(snapshot).tables


def test_unknown_snapshot_and_empty_store(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(StoreError):
        store.load("S-nothing")
    with pytest.raises(StoreError):
        store.create_snapshot("tester")


@pytest.mark.parametrize("statement", [
    "UPDATE audit SET detail='{}' WHERE seq=2", "DELETE FROM audit WHERE seq=2",
    "UPDATE audit SET actor='someone' WHERE seq=1"])
def test_audit_chain_detects_tampering(loaded, statement):
    store, _ = loaded
    assert store.verify_audit()[0]
    db = sqlite3.connect(store.path)
    db.execute(statement)
    db.commit()
    db.close()
    assert store.verify_audit()[0] is False


def test_command_line(tmp_path, sample, capsys):
    assert ingest.main(["--sample", "--store", str(tmp_path / "a"), "--activate"]) == 0
    out = capsys.readouterr().out
    assert "active snapshot S-" in out and "audit chain intact" in out and " NO" not in out
    (sample / "2026Q3" / "ptp_pra" / "sample.txt").write_text("nothing here\n")
    assert ingest.main([str(sample), "--store", str(tmp_path / "b"), "--activate"]) == 1
    out = capsys.readouterr().out
    assert "REFUSED 2026Q3 PTP PRA" in out and "active snapshot" not in out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ingest.main([str(empty), "--store", str(tmp_path / "c")]) == 1
    with pytest.raises(SystemExit):
        ingest.main([str(sample), "--store", str(HERE / "inside")])


# Phases 4 and 5: the stream -----------------------------------------------------

def line(code, beneficiary="B1", units="1", claim="C1", line_id="1", dos="2026-11-05", mods=""):
    return dict(claim_id=claim, line_id=line_id, beneficiary=beneficiary, provider="P1", dos=dos,
                source="practitioner", code=code, modifiers=mods, units=units)


def frame(rows, start=1):
    return check.as_frame(rows).with_columns(sequence_id=pl.col("sequence_id") + start - 1)


@pytest.fixture
def engine_and_store(loaded):
    store, _ = loaded
    store.activate(store.create_snapshot("tester"), "tester")
    return Engine(store.load(store.active())), store


def test_late_line_emits_a_superseding_adjustment(engine_and_store):
    engine, _ = engine_and_store
    processor = stream.Processor()
    first, _ = processor.submit(engine, frame([line("Z1002"), line("Z1002", "B2")]))
    assert first["disposition"].to_list() == ["PAY", "PAY"]
    results, edits = processor.submit(engine, frame([line("Z1001")], start=3))
    assert results.select("sequence_id", "disposition", "version", "supersedes").rows() == [
        (1, "DENY", 2, 1), (3, "PAY", 1, None)]
    assert edits.select("sequence_id", "kind", "version").rows() == [(1, "PTP", 2)]
    again, _ = processor.submit(engine, frame([line("Z8888")], start=4))
    assert again["sequence_id"].to_list() == [4]  # an unchanged earlier line is not re-issued


def test_partition_keeps_groups_whole_and_matches_one_pass(engine_and_store):
    engine, _ = engine_and_store
    rows = [line(c, f"B{n}", line_id=str(n)) for n in range(200) for c in ("Z1001", "Z1002")]
    rows += [line("Z8888", "BIG", line_id=str(n)) for n in range(400)] + [line(" z1002", "BIG", dos="20261105")]
    lines = frame(rows)
    parts = stream.partition(lines, 9)
    seen = [set(stream.group_keys(p).select(stream.KEY).rows()) for p in parts]
    assert len(parts) == 9 and sum(map(len, seen)) == len(set().union(*seen))
    together = stream.decide(engine, lines)[0].sort("sequence_id")["disposition"]
    apart = pl.concat([stream.decide(engine, p)[0] for p in parts]).sort("sequence_id")["disposition"]
    assert together.equals(apart)


def test_job_resumes_without_repeating_committed_batches(tmp_path, engine_and_store):
    engine, store = engine_and_store
    lines = frame([line("Z1002", f"B{n}", line_id=str(n)) for n in range(50)])
    out = tmp_path / "out"
    assert stream.run_job(engine, lines, out, 5) == {"processed": 5, "already_committed": 0}
    (out / "results-00002.parquet").unlink()  # as if killed before the commit marker
    assert stream.run_job(engine, lines, out, 5) == {"processed": 1, "already_committed": 4}
    report = stream.reconcile(lines, stream.read_output(out))
    assert (report["lost"], report["duplicated"], report["processed"]) == (0, 0, 50)
    lines.write_parquet(tmp_path / "in.parquet")
    args = [str(tmp_path / "in.parquet"), str(tmp_path / "out2"), "--store", str(store.root), "--batches", "3"]
    assert stream.main(args) == 0 and stream.read_output(tmp_path / "out2").height == 50


def test_reconcile_counts_per_id_not_sets():
    lines = frame([line("Z1002"), line("Z1002")])  # two identical source lines
    results = pl.DataFrame({"sequence_id": [1, 1], "claim_id": ["C1", "C1"], "line_id": ["1", "1"],
                            "disposition": ["PAY", "PAY"], "version": [1, 1]})
    report = stream.reconcile(lines, results)
    assert (report["lost"], report["duplicated"], report["duplicate_source_lines"]) == (1, 1, 1)


def test_reload_rollback_and_refused_reload(tmp_path, sample, engine_and_store):
    _, store = engine_and_store
    live = stream.Live(store)
    before = live.engine
    target = sample / "2026Q4" / "mue_pra" / "sample.csv"
    original = target.read_text()
    target.write_text(original.replace("Z4001,2,1", "Z4001,9,1"))
    claim = frame([line("Z4001", units="3")])
    new = live.reload(sample)
    assert new != before.snapshot_id == stream.decide(before, claim)[0]["snapshot_id"][0]
    assert stream.decide(before, claim)[0]["disposition"][0] == "DENY"  # pinned engine unchanged
    assert stream.decide(live.engine, claim)[0]["disposition"][0] == "PAY"
    target.write_text("damaged")
    with pytest.raises(stream.ReloadError, match="REFUSED"):
        live.reload(sample)
    assert live.engine.snapshot_id == new == store.active()
    assert live.rollback() == before.snapshot_id == live.engine.snapshot_id
    assert stream.decide(live.engine, claim)[0]["disposition"][0] == "DENY"


def test_disagreeing_sample_cases_block_the_swap(tmp_path, engine_and_store, monkeypatch):
    _, store = engine_and_store
    live = stream.Live(store)
    before = live.engine.snapshot_id
    import rulebook  # the snapshot needs a real saved rule version to refer to
    rulebook.RuleBook(store, None, None).create(
        {"rule_id": "R-TEST", "codes": ["Z9001"], "action": "REVIEW", "citation": "test"}, "tester")
    other = store.create_snapshot("tester", pins={("2026Q4", "PRA", "mue"): 1}, rules=[("R-TEST", 1)])
    monkeypatch.setattr(Engine, "_solve", staticmethod(lambda n, k, l, over: np.zeros(n, np.int8)))
    with pytest.raises(stream.ReloadError, match="disagree"):
        live.switch(other, "tester")
    assert live.engine.snapshot_id == before == store.active()


def test_api(tmp_path, sample, engine_and_store):
    _, store = engine_and_store
    from test_fixes import signed_in
    client = signed_in(TestClient(app.create_app(str(store.root), str(tmp_path / "incoming"))), store)
    assert client.get("/health").json()["status"] == "ok"
    sent = client.post("/claims/stream", json={"lines": [line("Z1002"), line("bad")]}).json()["results"]
    assert [r["disposition"] for r in sent] == ["PAY", "QUARANTINED"] and sent[1]["reason"]
    late = client.post("/claims/stream", json={"lines": [line("Z1001")]}).json()
    assert late["adjustments"][0]["sequence_id"] == 1
    shown = client.get("/results/1").json()
    assert shown["current"]["disposition"] == "DENY" and "Z1001" in shown["current"]["edits"][0]["reason"]
    assert shown["superseded"][0]["disposition"] == "PAY"
    assert client.get("/results/99").status_code == 404
    assert client.post("/claims/stream", json={"lines": []}).status_code == 422
    assert client.post("/releases", json={"folder": "../x"}).status_code == 422
    assert client.post("/releases", json={"folder": "missing"}).status_code == 404
    folder = tmp_path / "incoming" / "q"
    ingest.export_sample(HERE, folder)
    (folder / "2026Q4" / "mue_pra" / "sample.csv").write_text("damaged")
    assert client.post("/releases", json={"folder": "q"}).status_code == 409
    ingest.export_sample(HERE, folder)
    start = store.active()
    assert client.post("/releases", json={"folder": "q"}).status_code == 200
    assert client.post(f"/snapshots/{start}/activate").json() == {"active_snapshot": start}
    # re-activating the active snapshot adds no stack entry (finding 5), so there is nothing to roll back to
    assert client.post("/snapshots/rollback").status_code == 409
    assert client.post("/snapshots/S-none/activate").status_code == 409


def test_synpuf_reshape_and_date_mapping(tmp_path):
    """Made-up file with the codebook's column names; real files have not been seen."""
    path = tmp_path / "carrier.csv"
    path.write_text("DESYNPUF_ID,CLM_ID,CLM_FROM_DT,PRF_PHYSN_NPI_1,PRF_PHYSN_NPI_2,HCPCS_CD_1,HCPCS_CD_2\n"
                    "B1,C1,20080101,N1,N2,Z1001,Z1002\nB2,C2,20080501,N3,,Z1003,\nB3,C3,,N4,,Z1004,\n")
    out = claims.load_synpuf(path, "practitioner", ["2026Q4", "2027Q1"])
    assert out.height == 4 and out["provider"].to_list() == ["N1", "N2", "N3", "N4"]
    assert out["dos"].to_list() == ["20261001", "20261001", "20270131", ""]
    assert set(out["synthetic_fields"]) == {"dos,modifiers,units"}
    assert out.equals(claims.load_synpuf(path, "practitioner", ["2026Q4", "2027Q1"]))  # seeded
    assert claims.shift_date("20100101", ["2026Q4"]) == "20261001" and claims.shift_date("x", ["2026Q4"]) == "x"
    path.write_text("A\n1\n")
    with pytest.raises(ValueError):
        claims.load_synpuf(path, "outpatient", ["2026Q4"])


def test_synpuf_command_line(tmp_path, monkeypatch):
    path = tmp_path / "c.csv"
    path.write_text("DESYNPUF_ID,CLM_ID,CLM_FROM_DT,PRVDR_NUM,PRF_PHYSN_NPI_1,HCPCS_CD_1\nB,C,20090101,H,N,Z1001\n")
    monkeypatch.setattr("sys.argv", ["claims", str(path), str(path), str(tmp_path / "o.parquet"), "--quarters", "2027Q1"])
    claims.main()
    assert pl.read_parquet(tmp_path / "o.parquet")["sequence_id"].to_list() == [1, 2]
    base = claims.load_synpuf(path, "outpatient", ["2027Q1"])
    with_dme = claims.add_dme(pl.concat([base] * 100))
    dme = with_dme.filter(pl.col("source") == "dme")
    assert dme.height == 2 and set(dme["synthetic_fields"]) == {"all"}


def test_synthetic_stream_is_seeded_and_labelled():
    args = (5_000, ["2026Q4"], ["Z0001", "Z0002", "Z0003"], [("Z0001", "Z0002")], [("Z0003", 2)])
    a = claims.synthetic_stream(*args)
    assert a.height == 5_000 and a.equals(claims.synthetic_stream(*args))
    assert set(a["scenario"]) == {"natural", "injected_ptp", "injected_mue"}


def test_reload_proof_and_worker_restart(tmp_path):
    """20 reloads during one run, a corrupt file, then a killed and restarted worker."""
    full = os.environ.get("PRECEPT_FULL") == "1"
    size = {} if full else dict(lines=20_000, ptp_rows=20_000, batch_lines=200, interval=0.4)
    report = bench.reload_proof(tmp_path, **size)
    assert bench.reload_passed(report, 20), report
    assert report["duplicate_source_lines"] >= 20 and report["snapshots_used_by_batches"] > 10
    restarted = bench.kill_and_restart(tmp_path, lines=200_000 if full else 4_000, batches=40)
    assert restarted["lost"] == restarted["duplicated"] == restarted["unaccounted"] == 0
    assert restarted["committed_before_kill"] and restarted["batches_redone_after_restart"]


def test_memory_cleanup_does_not_rescan_what_was_there_when_the_engine_started(tmp_path):
    """Seen in CI: one clean-up over old objects froze the process for 173 ms in the middle of a stream."""
    store = Store(tmp_path / "store")
    bench.build_tables(store, 2_000)
    store.activate(store.create_snapshot("t"), "t")
    old = [[i] for i in range(200_000)]
    live = stream.Live(store)
    assert len(gc.get_objects()) < 100_000 and len(old) == 200_000 and live.engine
    assert gc.isenabled()                                                         # new garbage is still collected


def test_full_speed_reload_proof(tmp_path):
    """No pacing: batches go back to back while reloads run continuously."""
    report = bench.reload_proof(tmp_path, lines=100_000, reloads=4, ptp_rows=20_000, batch_lines=2_000, full_speed=True)
    assert report["offered_batch_interval_s"] == 0 and report["reloads_during_run"] >= 4
    assert report["input_lines"] % 100_000 == 0 and report["passes"] >= 1
    assert bench.reload_passed(report, 4, at_least=True), json.dumps(report)       # whole, so a CI log says which limit
