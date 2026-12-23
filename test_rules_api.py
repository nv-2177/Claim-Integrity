"""The rule studio over HTTP: the whole lifecycle, the gates, and a restart."""
import pytest
from fastapi.testclient import TestClient

import app
import auth
from test_fixes import row, sample, store  # noqa: F401  (fixtures)


PASSWORD = "correct horse battery"


class Session:
    """A test client that signs in as `ann` (author) or `bob` (approver) for each call."""

    def __init__(self, client):
        self.client = client
        self.headers = {}
        for name in ("ann", "bob"):
            r = client.post("/auth/login", json={"user": name, "password": PASSWORD})
            self.headers[name] = {"Authorization": "Bearer " + r.json()["token"]}

    def _who(self, json, default):
        json = dict(json or {})
        return json.pop("actor", default), json

    def post(self, url, json=None, **kw):
        # "actor" picks the person: ann authors, bob approves
        default = "bob" if url.rsplit("/", 1)[-1] in ("approve", "shadow", "activate", "retire", "rollback") else "ann"
        who, body = self._who(json, default)
        return self.client.post(url, json=body, headers=self.headers[who if who in self.headers else default])

    def get(self, url):
        return self.client.get(url, headers=self.headers["ann"])


def client_for(tmp_path, store):
    people = auth.Auth(store.root / "auth.db")
    for name, roles in (("ann", ["author"]), ("bob", ["approver"])):
        try:
            people.add_user(name, PASSWORD, roles)
        except auth.AuthError:
            pass
    return Session(TestClient(app.create_app(str(store.root), str(tmp_path / "in"))))


RULE = {"rule_id": "API-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "policy 7",
        "message": "too many units"}


def walk(c, author="ann", approver="bob"):
    assert c.post("/rules", json={"rule": RULE, "author": author}).status_code == 201
    base = "/rules/API-1/versions/1"
    return base


def test_draft_endpoint_returns_a_reviewable_rule_and_saves_nothing(tmp_path, store, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = client_for(tmp_path, store)
    out = c.post("/rules/draft", json={"text": "Deny Z4001 over 1 units"}).json()
    assert out["how"] == "template" and out["rule"]["min_units"] == 2
    assert c.get("/rules").json() == []
    assert c.post("/rules/draft", json={"text": "  "}).status_code in (409, 422)


def test_full_lifecycle_changes_decisions_and_rollback_restores_them(tmp_path, store):
    c = client_for(tmp_path, store)
    line = row("Z4001", "2", ben="a")
    assert c.post("/claims/stream", json={"lines": [line]}).json()["results"][0]["disposition"] == "PAY"
    base = walk(c)
    # gates, in order
    assert c.post(f"{base}/activate", json={"actor": "bob"}).status_code == 409
    assert c.post(f"{base}/approve", json={"actor": "bob"}).status_code == 409     # not tested
    t = c.post(f"{base}/test", json={"actor": "ann"}).json()
    assert t["passed"] and t["tests"] > 3
    assert c.post(f"{base}/approve", json={"actor": "ann"}).status_code == 403     # an author is not an approver
    assert c.post(f"{base}/approve", json={"actor": "bob"}).status_code == 200
    assert c.post(f"{base}/activate", json={"actor": "bob"}).status_code == 409    # not simulated
    sim = c.post(f"{base}/simulate", json={"actor": "ann", "lines": [row("Z4001", "2", ben="s")]}).json()
    assert sim["changed_lines"] == 1 and sim["outcomes_weaker_than_cms"] == 0
    assert c.post(f"{base}/activate", json={"actor": "bob"}).status_code == 200
    out = c.post("/claims/stream", json={"lines": [row("Z4001", "2", ben="b")]}).json()["results"][0]
    assert out["disposition"] == "DENY" and out["edits"][0]["rule_id"] == "RULE-API-1" and out["edits"][0]["rule_version"] == 1
    # version 2 is a new draft; going back to 1 works through rollback
    v2 = c.post("/rules", json={"rule": {**RULE, "min_units": 3}, "author": "ann"}).json()
    assert v2["version"] == 2
    b2 = "/rules/API-1/versions/2"
    c.post(f"{b2}/test", json={"actor": "ann"}); c.post(f"{b2}/approve", json={"actor": "bob"})
    c.post(f"{b2}/simulate", json={"actor": "ann", "lines": [row("Z4001", "2", ben="s")]})
    assert c.post(f"{b2}/activate", json={"actor": "bob"}).status_code == 200
    assert c.post("/claims/stream", json={"lines": [row("Z4001", "2", ben="c")]}).json()["results"][0]["disposition"] == "PAY"
    assert c.post("/rules/API-1/rollback", json={"actor": "bob"}).status_code == 200
    assert c.post("/claims/stream", json={"lines": [row("Z4001", "2", ben="d")]}).json()["results"][0]["disposition"] == "DENY"
    history = c.get("/rules/API-1").json()
    assert [v["version"] for v in history["versions"]] == [1, 2]
    assert {"created", "tests_passed", "approved", "simulated", "activated", "rolled_back"} <= {e["event"] for e in history["events"]}


def test_rules_survive_a_restart(tmp_path, store):
    c = client_for(tmp_path, store)
    base = walk(c)
    c.post(f"{base}/test", json={"actor": "ann"}); c.post(f"{base}/approve", json={"actor": "bob"})
    c.post(f"{base}/simulate", json={"actor": "ann", "lines": [row("Z4001", "2", ben="s")]})
    c.post(f"{base}/activate", json={"actor": "bob"})
    again = client_for(tmp_path, store)
    assert again.post("/claims/stream", json={"lines": [row("Z4001", "2")]}).json()["results"][0]["disposition"] == "DENY"
    assert again.get("/rules").json()[0]["state"] == "active"


def test_bad_rules_and_unknown_versions_are_refused_with_reasons(tmp_path, store):
    c = client_for(tmp_path, store)
    r = c.post("/rules", json={"rule": {"rule_id": "BAD-1", "codes": ["??"], "action": "PAY"}, "author": "ann"})
    assert r.status_code == 409 and "action" in r.text
    assert c.get("/rules/NOPE").status_code == 409
    assert c.post("/rules/NOPE/versions/1/test", json={"actor": "ann"}).status_code == 409
    assert c.post("/rules", json={}).status_code == 422
