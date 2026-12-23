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
