"""Ingestion, releases, snapshots, rollback and audit. Hot-reload proof arrives in Phase 5."""
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

import ingest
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
