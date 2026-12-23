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
