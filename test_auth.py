"""Authentication and roles on the rule API: enforced on the server, not in the page."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

import app
import auth
from test_fixes import row, sample, store  # noqa: F401  (fixtures)

RULE = {"rule_id": "AUTH-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "policy 7"}
PASSWORD = "correct horse battery"


@pytest.fixture
def api(tmp_path, store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("ann", PASSWORD, ["author"])
    people.add_user("bob", PASSWORD, ["approver"])
    people.add_user("eve", PASSWORD, ["auditor"])
    people.add_user("both", PASSWORD, ["author", "approver"])
    return TestClient(app.create_app(str(store.root), str(tmp_path / "in")))


def login(api, name, password=PASSWORD):
    r = api.post("/auth/login", json={"user": name, "password": password})
    return {"Authorization": "Bearer " + r.json()["token"]} if r.status_code == 200 else None


def test_passwords_are_stored_hashed_and_salted(tmp_path, store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("ann", PASSWORD, ["author"])
    people.add_user("ann2", PASSWORD, ["author"])
    dump = b"".join(f.read_bytes() for f in store.root.glob("auth.db*"))
    assert PASSWORD.encode() not in dump
    with sqlite3.connect(store.root / "auth.db") as db:
        hashes = [r[0] for r in db.execute("SELECT hash FROM users")]
    assert len(set(hashes)) == 2 and all(len(h) >= 32 for h in hashes)


def test_weak_passwords_and_unknown_roles_are_refused(store):
    people = auth.Auth(store.root / "auth.db")
    for bad in ("short", "", "x" * 300):
        with pytest.raises(auth.AuthError):
            people.add_user("u1", bad, ["author"])
    with pytest.raises(auth.AuthError):
        people.add_user("u2", PASSWORD, ["admin"])
    with pytest.raises(auth.AuthError):
        people.add_user("u2", PASSWORD, [])
    people.add_user("u3", PASSWORD, ["author"])
    with pytest.raises(auth.AuthError):
        people.add_user("U3", PASSWORD, ["author"])  # same name


def test_every_rule_endpoint_needs_a_login(api):
    calls = [("get", "/rules"), ("get", "/rules/X"), ("post", "/rules/draft"), ("post", "/rules"),
             ("get", "/rules/X/versions/1/check"), ("post", "/rules/X/versions/1/test"),
             ("post", "/rules/X/versions/1/simulate"), ("post", "/rules/X/versions/1/approve"),
             ("post", "/rules/X/versions/1/shadow"), ("post", "/rules/X/versions/1/activate"),
             ("post", "/rules/X/versions/1/retire"), ("post", "/rules/X/rollback"), ("get", "/audit"),
             ("get", "/releases"), ("post", "/releases"), ("post", "/snapshots/rollback"),
             ("post", "/snapshots/S-x/activate")]
    for method, path in calls:
        assert getattr(api, method)(path).status_code == 401, path
        assert getattr(api, method)(path, headers={"Authorization": "Bearer nope"}).status_code == 401, path


def test_wrong_password_and_unknown_user_look_the_same_and_are_throttled(api):
    a = api.post("/auth/login", json={"user": "ann", "password": "wrong wrong wrong"})
    b = api.post("/auth/login", json={"user": "nobody", "password": "wrong wrong wrong"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    for _ in range(6):
        api.post("/auth/login", json={"user": "ann", "password": "wrong wrong wrong"})
    assert api.post("/auth/login", json={"user": "ann", "password": PASSWORD}).status_code == 429


def test_roles_are_enforced_by_the_server(api):
    ann, bob, eve = login(api, "ann"), login(api, "bob"), login(api, "eve")
    assert api.post("/rules", json={"rule": RULE}, headers=bob).status_code == 403   # approver cannot author
    assert api.post("/rules", json={"rule": RULE}, headers=eve).status_code == 403   # auditor is read-only
    assert api.post("/rules", json={"rule": RULE}, headers=ann).status_code == 201
    v = "/rules/AUTH-1/versions/1"
    assert api.post(f"{v}/test", json={}, headers=ann).json()["passed"]
    assert api.post(f"{v}/approve", json={}, headers=ann).status_code == 403          # author is not an approver
    assert api.post(f"{v}/approve", json={}, headers=eve).status_code == 403
    assert api.post(f"{v}/approve", json={}, headers=bob).status_code == 200
    body = {"lines": [row("Z4001", "2", ben="s")]}
    assert api.post(f"{v}/simulate", json=body, headers=bob).status_code == 403
    assert api.post(f"{v}/simulate", json=body, headers=ann).status_code == 200
    assert api.post(f"{v}/activate", json={}, headers=ann).status_code == 403
    assert api.post(f"{v}/activate", json={}, headers=eve).status_code == 403
    assert api.post(f"{v}/activate", json={}, headers=bob).status_code == 200
    # everyone signed in can read; only the auditor and approver read the audit log
    for h in (ann, bob, eve):
        assert api.get("/rules", headers=h).status_code == 200
    assert api.get("/audit", headers=ann).status_code == 403
    assert api.get("/audit", headers=eve).json()["intact"] is True


def test_the_name_comes_from_the_login_not_from_the_request(api):
    ann = login(api, "ann")
    r = api.post("/rules", json={"rule": RULE, "author": "someone else"}, headers=ann)
    assert r.status_code == 201
    history = api.get("/rules/AUTH-1", headers=ann).json()
    assert history["versions"][0]["author"] == "ann"


def test_a_person_with_both_roles_still_cannot_approve_their_own_rule(api):
    both = login(api, "both")
    assert api.post("/rules", json={"rule": RULE}, headers=both).status_code == 201
    v = "/rules/AUTH-1/versions/1"
    assert api.post(f"{v}/test", json={}, headers=both).json()["passed"]
    r = api.post(f"{v}/approve", json={}, headers=both)
    assert r.status_code == 409 and "author" in r.text


def test_logout_and_expiry_end_a_session(api, store):
    ann = login(api, "ann")
    assert api.get("/rules", headers=ann).status_code == 200
    assert api.post("/auth/logout", headers=ann).status_code == 200
    assert api.get("/rules", headers=ann).status_code == 401
    again = login(api, "ann")
    with sqlite3.connect(store.root / "auth.db") as db:
        db.execute("UPDATE sessions SET expires = 1")
    assert api.get("/rules", headers=again).status_code == 401


def test_who_am_i_and_the_token_is_not_stored_in_clear(api, store):
    ann = login(api, "ann")
    assert api.get("/auth/me", headers=ann).json() == {"user": "ann", "roles": ["author"]}
    token = ann["Authorization"].split()[1]
    dump = b"".join(f.read_bytes() for f in store.root.glob("auth.db*"))
    assert token.encode() not in dump


def test_no_users_means_no_access_and_claims_still_flow(tmp_path, store):
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    assert c.get("/rules").status_code == 401
    assert c.post("/claims/stream", json={"lines": [row()]}).status_code == 200


def test_command_line_adds_a_user_and_refuses_a_weak_password(store, monkeypatch, capsys):
    monkeypatch.setenv("PRECEPT_PASSWORD", PASSWORD)
    assert auth.main(["add", "carl", "author,auditor", "--store", str(store.root)]) == 0
    token = auth.Auth(store.root / "auth.db").login("carl", PASSWORD)
    assert auth.Auth(store.root / "auth.db").who(token) == ("carl", ["auditor", "author"])
    monkeypatch.setenv("PRECEPT_PASSWORD", "short")
    assert auth.main(["add", "dan", "author", "--store", str(store.root)]) == 1
    assert "refused" in capsys.readouterr().out


def test_signed_in_users_can_list_recent_lines_with_their_current_decision(api):
    assert api.get("/lines").status_code == 401
    api.post("/claims/stream", json={"lines": [row("Z4001", "2", ben="a", line_id="1"), row("Z4001", "9", ben="b", line_id="2")]})
    eve = login(api, "eve")
    out = api.get("/lines?limit=1", headers=eve).json()
    assert [l["seq"] for l in out["lines"]] == [2] and out["lines"][0]["current"]["disposition"] == "DENY"
    older = api.get("/lines?before=2&limit=10", headers=eve).json()
    assert [l["seq"] for l in older["lines"]] == [1] and older["lines"][0]["code"] == "Z4001"
    assert api.get("/lines?limit=0", headers=eve).status_code == 422
