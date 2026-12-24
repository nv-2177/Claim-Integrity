"""A quarter nobody held at the start is loaded while lines are streaming (PS3: "loads a new quarter's
tables while claims are processing"; "a claim dated Q1 must use the Q1 tables, even after the Q3 tables are loaded")."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
import auth
import bench
import ingest
from store import Store

HERE = Path(__file__).parent
PASSWORD = "correct horse battery"


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    return bench.new_quarter_proof(tmp_path_factory.mktemp("nq"), lines=40_000, ptp_rows=20_000, batch_lines=500, interval=0.02)


def test_the_new_quarter_was_not_held_before_and_is_held_after(report):
    assert report["quarters_before"] == ["2026Q4", "2027Q1"]
    assert report["quarters_after"] == ["2026Q4", "2027Q1", "2027Q2"]
    assert report["new_quarter"] == "2027Q2"


def test_streaming_went_on_during_the_load_and_nothing_was_lost(report):
    assert report["batches_finished_while_loading"] > 0
    assert report["lost"] == report["duplicated"] == report["unaccounted"] == report["source_line_mismatches"] == 0
    assert report["batches_with_mixed_snapshots"] == 0
    assert report["input_lines"] >= 40_000


def test_every_line_used_the_quarter_of_its_own_date(report):
    assert report["edits_from_wrong_quarter"] == 0
    # lines dated in the new quarter: undecidable before the load, decided after it
    assert report["new_quarter_lines_before_load"] > 0
    assert report["new_quarter_lines_before_load"] == report["new_quarter_lines_before_load_no_quarter"]
    assert report["new_quarter_lines_after_load"] > 0 and report["new_quarter_lines_after_load_no_quarter"] == 0
    assert all(report["edits_by_quarter_after_load"][q] > 0 for q in report["quarters_after"])
    assert report["reference_check"]["lines_checked"] > 0 and report["reference_check"]["disagreements"] == 0


def test_results_of_the_earlier_quarters_did_not_change(report):
    again = report["earlier_quarters_decided_again"]
    assert again["lines"] > 0 and again["changed"] == 0


def test_the_pass_check_reads_every_measure(report):
    assert bench.new_quarter_passed(report), report
    for name, bad in (("lost", 1), ("duplicated", 1), ("edits_from_wrong_quarter", 1), ("batches_finished_while_loading", 0),
                      ("new_quarter_lines_after_load_no_quarter", 1), ("batches_with_mixed_snapshots", 1),
                      ("earlier_quarters_decided_again", {"lines": 5, "changed": 1}),
                      ("reference_check", {"lines_checked": 5, "disagreements": 1}), ("quarters_before", report["quarters_after"])):
        assert not bench.new_quarter_passed({**report, name: bad}), name


# the same thing through the service and the made-up sample tables -------------------------------

def line(ben, dos, units="3"):
    return {"claim_id": "n", "line_id": ben, "beneficiary": ben, "provider": "p", "dos": dos, "source": "practitioner",
            "code": "Z4001", "modifiers": "", "units": units}


def test_a_new_quarter_loads_through_the_api_and_an_older_claim_keeps_its_table(tmp_path):
    ingest.export_sample(HERE, tmp_path / "data")
    store = Store(tmp_path / "store")
    ingest.load(tmp_path / "data", store, "t")
    store.activate(store.create_snapshot("t"), "t")
    ingest.export_next_quarter(HERE, tmp_path / "in" / "2027Q2")
    auth.Auth(store.root / "auth.db").add_user("bob", PASSWORD, ["approver"])
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    head = {"Authorization": "Bearer " + c.post("/auth/login", json={"user": "bob", "password": PASSWORD}).json()["token"]}
    send = lambda *lines: c.post("/claims/stream", json={"lines": list(lines)}).json()["results"]

    old, early = send(line("a", "2027-02-01"), line("b", "2027-05-01"))
    assert old["disposition"] == "DENY" and old["edits"][0]["quarter"] == "2027Q1"
    assert (early["disposition"], early["reason_code"]) == ("NOT_EVALUABLE", "NO_QUARTER")

    assert c.get("/incoming", headers=head).json() == {"folders": [{"folder": "2027Q2", "quarters": ["2027Q2"]}]}
    assert c.post("/releases", json={"folder": "2027Q2"}, headers=head).status_code == 200

    new_ok, new_deny, old_again = send(line("c", "2027-05-01"), line("d", "2027-05-01", "4"), line("e", "2027-02-01"))
    assert new_ok["disposition"] == "PAY"                       # the 2027Q2 limit is 3
    assert new_deny["edits"][0]["quarter"] == "2027Q2"
    assert old_again["disposition"] == "DENY" and old_again["edits"][0]["quarter"] == "2027Q1"  # still 2
    replay = c.post("/replay", json={"sequence_id": old["sequence_id"], "snapshot_id": new_ok["snapshot_id"]}, headers=head).json()
    assert replay["changed"] is False and replay["replayed"]["edits"][0]["quarter"] == "2027Q1"


def test_the_incoming_list_needs_a_sign_in_and_shows_folder_names_only(tmp_path):
    ingest.export_sample(HERE, tmp_path / "data")
    store = Store(tmp_path / "store")
    ingest.load(tmp_path / "data", store, "t")
    store.activate(store.create_snapshot("t"), "t")
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "missing")))
    assert c.get("/incoming").status_code == 401
    auth.Auth(store.root / "auth.db").add_user("ann", PASSWORD, ["author"])
    head = {"Authorization": "Bearer " + c.post("/auth/login", json={"user": "ann", "password": PASSWORD}).json()["token"]}
    assert c.get("/incoming", headers=head).json() == {"folders": []}


def test_the_next_quarter_command_writes_a_loadable_made_up_folder(tmp_path):
    assert ingest.main(["--next-quarter", str(tmp_path / "2027Q2")]) == 0
    assert (tmp_path / "2027Q2" / "SYNTHETIC").exists()
    parsed = {(q, k, t) for q, k, t, _ in ingest.release_folders(tmp_path / "2027Q2")}
    assert {q for q, _, _ in parsed} == {"2027Q2"} and len(parsed) == 5   # PTP PRA, OPH and MUE PRA, OPH, DME


def test_the_saved_new_quarter_result_passes_its_own_check():
    saved = json.loads((HERE / "new_quarter_results.json").read_text())
    assert bench.new_quarter_passed(saved) and saved["input_lines"] >= 1_000_000 and saved["machine"]


# the README keeps its made-up store and incoming folder in .local, inside the clone
def test_only_made_up_folders_in_dot_local_may_be_inside_the_clone(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ingest, "__file__", str(tmp_path / "ingest.py"))     # tmp_path plays the clone
    local, elsewhere = tmp_path / ".local" / "in" / "2027Q2", tmp_path / "in" / "2027Q2"
    for folder in (local, elsewhere):
        ingest.export_next_quarter(HERE, folder)
    assert ingest.main([str(local), "--store", str(tmp_path / ".local" / "store")]) == 0
    (tmp_path / ".local" / "real").mkdir()
    (local / "2027Q2").rename(tmp_path / ".local" / "real" / "2027Q2")       # the same files without the made-up marker
    for folder, target in ((elsewhere, ".local/store"), (tmp_path / ".local" / "real", ".local/store2"), (local, "store")):
        with pytest.raises(SystemExit):
            ingest.main([str(folder), "--store", str(tmp_path / target)])
        assert "outside the repository" in capsys.readouterr().err


def test_each_made_up_quarter_brings_a_visible_change(tmp_path):
    """Three quarters can be loaded one after another, each with another practitioner limit to see."""
    limits = {}
    for quarter in ("2027Q2", "2027Q3", "2027Q4"):
        ingest.export_next_quarter(HERE, tmp_path / quarter, quarter)
        assert {q for q, *_ in ingest.release_folders(tmp_path / quarter)} == {quarter} and (tmp_path / quarter / "SYNTHETIC").exists()
        rows = (tmp_path / quarter / quarter / "mue_pra" / "sample.csv").read_text().splitlines()
        limits[quarter] = {r.split(",")[0]: r.split(",")[1] for r in rows if r.startswith("Z400")}
    assert [limits[q]["Z4001"] for q in limits] == ["3", "3", "3"] and [limits[q]["Z4005"] for q in limits] == ["4", "2", "5"]
