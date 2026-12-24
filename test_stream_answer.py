"""The answer of POST /claims/stream: written as JSON once, and the same text in the ledger, the answer and a retry."""
import json
import sqlite3
from contextlib import contextmanager

import fastapi.routing
import pytest

import app
from test_fixes import row, sample, store  # noqa: F401  (fixtures)
from test_proof import api  # noqa: F401

ODD = 'q"é\\\u2028 \U0001f600'
LINES = [row("Z4001", "9", ben="a", line_id="1"), row("Z4001", "1", ben="b", line_id="2"), row("Z9999", "0", ben="c", line_id="3"),
         {**row("Z4001", "1", ben="d", line_id="4", dos="2031-01-01"), "claim_id": ODD},
         row("Z1003", "1", ben="e", line_id="5"), row("Z1004", "1", ben="e", mods="59", line_id="6"), row("Z1008", "1", ben="w", line_id="7")]


def test_the_answer_the_ledger_and_a_retry_say_the_same(api, store):
    key = {"Idempotency-Key": "k1"}
    first = api.post("/claims/stream", json={"lines": LINES}, headers=key)
    assert first.status_code == 200 and first.headers["content-type"] == "application/json"
    answer = first.json()
    assert list(answer) == ["notice", "results", "adjustments"] and answer["notice"] == app.LEAD_NOTICE
    assert [r["sequence_id"] for r in answer["results"]] == list(range(1, 8)) and answer["adjustments"] == []
    assert {r["disposition"] for r in answer["results"]} == {"DENY", "PAY", "QUARANTINED", "NOT_EVALUABLE"}
    assert answer["results"][3]["claim_id"] == ODD and answer["results"][0]["edits"][0]["reason"].startswith("Units for Z4001")
    for r in answer["results"]:
        assert api.get(f"/results/{r['sequence_id']}").json() == {"current": r, "superseded": []}
    retry = api.post("/claims/stream", json={"lines": LINES}, headers=key)
    assert retry.content == first.content and retry.headers["content-type"] == "application/json"
    assert api.get("/health").json()["lines_received"] == len(LINES)             # the retry added nothing


def test_a_late_line_answers_with_the_adjustment_the_ledger_holds(api):
    before = api.post("/claims/stream", json={"lines": LINES}).json()["results"][6]
    late = api.post("/claims/stream", json={"lines": [row("Z1007", "1", ben="w", line_id="8")]}).json()
    assert [r["sequence_id"] for r in late["results"]] == [8]
    changed, = late["adjustments"]
    assert (changed["sequence_id"], changed["version"], changed["supersedes"]) == (7, 2, 1)
    assert api.get("/results/7").json() == {"current": changed, "superseded": [before]}


def test_an_answer_stored_by_the_earlier_version_is_still_replayed(api, store):
    """Earlier versions stored the answer with spaces after the separators: same content, returned as stored."""
    key = {"Idempotency-Key": "k1"}
    first = api.post("/claims/stream", json={"lines": LINES}, headers=key).json()
    with sqlite3.connect(store.root / "claims.db") as db:
        db.execute("UPDATE batches SET response=?", (json.dumps(first),))
    db.close()
    assert api.post("/claims/stream", json={"lines": LINES}, headers=key).json() == first
    assert api.post("/claims/stream", json={"lines": LINES[:2]}, headers=key).status_code == 409


def test_nothing_is_answered_when_the_ledger_cannot_store_it(api, store, monkeypatch):
    """The answer is built before the commit but only sent after it."""
    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(app.Ledger, "commit", full)
    with pytest.raises(sqlite3.OperationalError):
        api.post("/claims/stream", json={"lines": LINES})
    monkeypatch.undo()
    assert api.get("/health").json()["lines_received"] == 0


def test_the_framework_does_not_walk_the_finished_answer_again(api, monkeypatch):
    """That walk took 23% of the time of the API benchmark and changed nothing."""
    walked = []
    real = fastapi.routing.serialize_response

    async def spy(**given):
        walked.append(given)
        return await real(**given)
    monkeypatch.setattr(fastapi.routing, "serialize_response", spy)
    api.get("/health")
    assert len(walked) == 1                                                      # the spy works
    assert api.post("/claims/stream", json={"lines": LINES}, headers={"Idempotency-Key": "k"}).status_code == 200
    assert api.post("/claims/stream", json={"lines": LINES}, headers={"Idempotency-Key": "k"}).status_code == 200
    assert len(walked) == 1


def test_finding_earlier_lines_of_a_group_does_not_read_the_whole_ledger(tmp_path):
    """Counted in database steps, not seconds: ten times the stored lines must not mean more work for the same groups."""
    steps = {}
    for size in (2_000, 20_000):
        ledger = app.Ledger(tmp_path / f"{size}.db")
        ledger.commit(None, "", [{"seq": n, "gkey": f"g{n // 2}", **dict.fromkeys(app.COLUMNS, "x")} for n in range(1, size + 1)], [], "")
        count, connect = [0], ledger._db

        @contextmanager
        def counted():
            with connect() as db:
                db.set_progress_handler(lambda: count.__setitem__(0, count[0] + 1), 100)
                yield db
        ledger._db = counted
        found = ledger.lines_in_groups({"g700", "g5", "g9", "none", "g\x00"})
        assert [r["seq"] for r in found] == [10, 11, 18, 19, 1400, 1401] and found[0]["code"] == "x"
        steps[size] = count[0]
    assert steps[20_000] <= steps[2_000] + 5, steps
