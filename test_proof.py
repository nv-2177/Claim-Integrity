"""Proof features: certificates checked by verify.py, the two-engine challenge, replay,
the quarter change radar, rollback impact and the break-it demo."""
import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app
import auth
import ingest
import proof
from store import Store
from test_fixes import row, sample, store  # noqa: F401  (fixtures)

HERE = Path(__file__).parent
MADE_UP_FILE = (ingest.FileCounts("made_up_mue.csv", "0" * 64, 2, 1, 0, 1),)
PASSWORD = "correct horse battery"


@pytest.fixture
def api(tmp_path, store):
    people = auth.Auth(store.root / "auth.db")
    people.add_user("eve", PASSWORD, ["author", "approver", "auditor"])
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    c.headers["Authorization"] = "Bearer " + c.post("/auth/login", json={"user": "eve", "password": PASSWORD}).json()["token"]
    return c


def send(api, *rows):
    return api.post("/claims/stream", json={"lines": list(rows)}).json()


def verify_file(path, *extra):
    return subprocess.run([sys.executable, "-I", str(HERE / "verify.py"), str(path), *extra], capture_output=True, text=True, cwd=path.parent)


def cert_of(api, seq, tmp_path, name="cert.json"):
    r = api.get(f"/results/{seq}/certificate")
    assert r.status_code == 200, r.text
    path = tmp_path / name
    path.write_text(json.dumps(r.json()))
    return path


# 1. decision certificate ------------------------------------------------------------------
def lines_for_every_kind(api):
    send(api, row("Z4001", "9", ben="m", line_id="1"),                                   # MUE deny
         row("Z1001", "1", ben="p", line_id="1"), row("Z1002", "1", ben="p", line_id="2"),   # PTP deny, indicator 0
         row("Z1003", "1", ben="y", line_id="1"), row("Z1004", "1", ben="y", line_id="2", mods="59"),  # bypass
         row("Z4001", "1", ben="ok", line_id="1"))                                       # pay


def test_certificates_verify_for_every_kind_of_edit(api, tmp_path):
    lines_for_every_kind(api)
    seen = set()
    for seq in range(1, 7):
        cert = api.get(f"/results/{seq}/certificate").json()
        seen |= {e["kind"] for e in cert["body"]["edits"]} | {cert["body"]["decision"]["disposition"]}
        done = verify_file(cert_of(api, seq, tmp_path))
        assert done.returncode == 0 and "CERTIFICATE VALID" in done.stdout, done.stdout
    assert {"MUE", "PTP", "BYPASS", "PAY", "DENY"} <= seen


def test_changing_any_one_byte_of_a_certificate_fails(api, tmp_path):
    lines_for_every_kind(api)
    path = cert_of(api, 3, tmp_path)
    original = path.read_bytes()
    assert verify_file(path).returncode == 0
    rng = random.Random(7)
    spots = sorted(rng.sample(range(len(original)), 60)) + [0, len(original) - 2]
    for at in spots:
        data = bytearray(original)
        data[at] = data[at] ^ 0x01 if 32 < data[at] < 126 else ord("x")
        if bytes(data) == original:
            continue
        path.write_bytes(bytes(data))
        done = verify_file(path)
        assert done.returncode == 1, f"byte {at} changed and the certificate still passed"
    path.write_bytes(original)
    assert verify_file(path).returncode == 0


def test_a_certificate_forged_by_recomputing_its_id_is_caught_by_the_checks(api, tmp_path):
    lines_for_every_kind(api)
    cert = api.get("/results/1/certificate").json()
    cert["body"]["decision"]["disposition"] = "PAY"            # claim the MUE-denied line was paid
    cert["certificate_id"] = __import__("hashlib").sha256(proof.canon(cert["body"]).encode()).hexdigest()
    path = tmp_path / "forged.json"
    path.write_text(json.dumps(cert))
    done = verify_file(path)
    assert done.returncode == 1 and "outcome follows from the edits" in done.stdout


def test_a_signed_certificate_cannot_be_forged_without_the_key(api, tmp_path, monkeypatch):
    monkeypatch.setenv("PRECEPT_AUDIT_KEY", "k" * 20)
    lines_for_every_kind(api)
    path = cert_of(api, 3, tmp_path)
    assert verify_file(path, "--key", "k" * 20).returncode == 0
    assert verify_file(path, "--key", "wrong key wrong key").returncode == 1
    cert = json.loads(path.read_text())
    cert["body"]["edits"][0]["quarter"] = "2026Q4"
    cert["certificate_id"] = __import__("hashlib").sha256(proof.canon(cert["body"]).encode()).hexdigest()
    path.write_text(json.dumps(cert))
    assert verify_file(path, "--key", "k" * 20).returncode == 1


def test_verify_imports_nothing_from_the_project():
    source = (HERE / "verify.py").read_text()
    imports = set(__import__("re").findall(r"^(?:import|from)\s+(\w+)", source, __import__("re").M))
    assert imports <= {"hashlib", "hmac", "json", "re", "sys", "datetime"}, imports


def test_certificate_needs_a_login_and_an_existing_line(api, tmp_path):
    assert api.get("/results/999/certificate").status_code == 404
    api.headers.pop("Authorization")
    assert api.get("/results/1/certificate").status_code == 401


# 2. judge challenge ------------------------------------------------------------------------
def test_challenge_runs_both_engines_side_by_side_and_they_agree(api):
    body = {"lines": [row("Z4001", "9", ben="m"), row("Z1001", "1", ben="p", line_id="1"), row("Z1002", "1", ben="p", line_id="2"),
                      row("Z1003", "1", ben="y", line_id="1"), row("Z1004", "1", ben="y", line_id="2", mods="59"),
                      row("bad", "1", ben="q")]}
    out = api.post("/challenge", json=body).json()
    assert out["lines"] == 6 and out["disagreements"] == 0
    assert [r["fast"]["disposition"] for r in out["rows"]] == [r["reference"]["disposition"] for r in out["rows"]]
    assert {"DENY", "PAY", "QUARANTINED"} <= {r["fast"]["disposition"] for r in out["rows"]}
    assert api.post("/challenge", json={"lines": [row()] * 201}).status_code == 422


def test_challenge_shows_a_disagreement_when_an_engine_is_wrong(api, monkeypatch):
    real = proof.Proof.run_reference

    def wrong(self, sid, frame):
        out = real(self, sid, frame)
        out[1] = {**out[1], "disposition": "PAY"}
        return out
    monkeypatch.setattr(proof.Proof, "run_reference", wrong)
    out = api.post("/challenge", json={"lines": [row("Z4001", "9")]}).json()
    assert out["disagreements"] == 1 and out["rows"][0]["agree"] is False


# 3. replay under any held release -----------------------------------------------------------
def second_release(store, mue_add=1):
    """Release 2 of the 2027Q1 practitioner MUE table with every limit changed, as a new snapshot."""
    first = store.active()
    loaded = store.load(first)
    columns = dict(loaded.tables["2027Q1", "PRA", "mue"]["columns"])
    columns["value"] = columns["value"] + mue_add
    store.register(ingest.Parsed("2027Q1", "mue", "PRA", columns, MADE_UP_FILE), "test")
    return first, store.create_snapshot("test")


def test_replay_decides_a_stored_line_under_another_release(api, store):
    send(api, row("Z4001", "3", ben="r"))            # limit 2: denied
    first, second = second_release(store)            # limit 3: paid
    assert api.post("/replay", json={"sequence_id": 1, "snapshot_id": first}).json()["changed"] is False
    again = api.post("/replay", json={"sequence_id": 1, "snapshot_id": second}).json()
    assert again["changed"] and again["replayed"]["disposition"] == "PAY" and again["recorded"]["disposition"] == "DENY"
    assert api.post("/replay", json={"sequence_id": 1, "snapshot_id": "S-nope"}).status_code == 409
    assert api.post("/replay", json={"sequence_id": 99, "snapshot_id": first}).status_code == 409
    ids = [s["snapshot_id"] for s in api.get("/snapshots").json()["snapshots"]]
    assert first in ids and second in ids


# 3b. replay claims under an original and a replacement (R1) release --------------------------------------
def replacement_release(store):
    """Release 2 of two 2027Q1 practitioner tables: every MUE limit one higher, every PTP indicator 1 set to 0."""
    first = store.active()
    loaded = store.load(first)
    mue = dict(loaded.tables["2027Q1", "PRA", "mue"]["columns"])
    mue["value"] = mue["value"] + 1
    ptp = dict(loaded.tables["2027Q1", "PRA", "ptp"]["columns"])
    ptp["indicator"] = np.where(ptp["indicator"] == 1, 0, ptp["indicator"]).astype(ptp["indicator"].dtype)
    store.register(ingest.Parsed("2027Q1", "mue", "PRA", mue, MADE_UP_FILE), "test")
    store.register(ingest.Parsed("2027Q1", "ptp", "PRA", ptp, MADE_UP_FILE), "test")
    return first, store.create_snapshot("test")


REPLAY_LINES = [row("Z4001", "3", ben="m", line_id="1"),                                   # limit 2 -> 3: DENY becomes PAY
                row("Z1003", "1", ben="y", line_id="1"), row("Z1004", "1", ben="y", line_id="2", mods="59"),  # bypass -> DENY
                row("Z1001", "1", ben="p", line_id="1"), row("Z1002", "1", ben="p", line_id="2"),  # indicator 0: DENY both times
                row("Z4001", "1", ben="ok", line_id="1")]                                  # PAY both times


def test_release_replay_lists_every_changed_decision_and_both_engines_agree(api, store):
    first, second = replacement_release(store)
    out = api.post("/replay/releases", json={"original": first, "replacement": second,
                                              "lines": REPLAY_LINES}).json()
    assert out["lines"] == 6 and out["changed_decisions"] == 2 and out["engine_disagreements"] == 0
    got = {c["seq"]: (c["before"]["disposition"], c["after"]["disposition"]) for c in out["changed"]}
    assert got == {1: ("DENY", "PAY"), 3: ("PAY", "DENY")}
    assert all(c["engines_agree"] for c in out["changed"]) and out["changed"][0]["line"]["code"] == "Z4001"
    assert out["same_decision_new_version"] == 1          # the indicator-0 pair is still denied, now citing release 2
    assert out["unchanged"] == 3                          # the three lines with no edit either time
    tables = {(t["quarter"], t["table"], t["kind"]): (t["original_release"], t["replacement_release"]) for t in out["tables"]}
    assert tables == {("2027Q1", "PRA", "mue"): (1, 2), ("2027Q1", "PRA", "ptp"): (1, 2)}


def test_release_replay_of_a_release_with_itself_changes_nothing(api, store):
    first, _ = replacement_release(store)
    out = api.post("/replay/releases", json={"original": first, "replacement": first, "lines": REPLAY_LINES}).json()
    assert out["changed_decisions"] == 0 and out["same_decision_new_version"] == 0 and out["tables"] == []


def test_release_replay_can_use_the_stored_lines(api, store):
    send(api, *REPLAY_LINES)
    first, second = replacement_release(store)
    out = api.post("/replay/releases", json={"original": first, "replacement": second, "recent": 100}).json()
    assert out["changed_decisions"] == 2 and out["source"] == "stored lines"
    assert api.post("/replay/releases", json={"original": first, "replacement": second}).status_code == 422


def test_release_replay_refuses_unknown_releases_and_too_many_lines(api, store):
    first, second = replacement_release(store)
    assert api.post("/replay/releases", json={"original": first, "replacement": "S-nope", "lines": REPLAY_LINES}).status_code == 409
    assert api.post("/replay/releases", json={"original": first, "replacement": second, "lines": REPLAY_LINES * 300}).status_code == 422


def test_release_replay_shows_it_when_the_two_engines_disagree(api, store, monkeypatch):
    first, second = replacement_release(store)
    real = proof.Proof.run_reference

    def wrong(self, sid, frame):
        out = real(self, sid, frame)
        out[1] = {**out[1], "disposition": "PAY" if out[1]["disposition"] == "DENY" else "DENY"}
        return out
    monkeypatch.setattr(proof.Proof, "run_reference", wrong)
    out = api.post("/replay/releases", json={"original": first, "replacement": second, "lines": REPLAY_LINES}).json()
    assert out["engine_disagreements"] >= 1
    assert [c["engines_agree"] for c in out["changed"] if c["seq"] == 1] == [False]


# 4. quarter change radar ---------------------------------------------------------------------
def test_radar_counts_what_changed_between_releases(api, store):
    first = store.active()
    loaded = store.load(first)
    mue = {k: v.copy() for k, v in loaded.tables["2027Q1", "PRA", "mue"]["columns"].items()}
    n = len(mue["code"])
    mue["value"][0] += 5                  # one limit raised
    mue["value"][1] = max(1, mue["value"][1] - 1) if mue["value"][1] > 1 else mue["value"][1] + 1   # one changed
    keep = np.ones(n, bool); keep[2] = False            # one code removed
    mue = {k: v[keep] for k, v in mue.items()}
    store.register(ingest.Parsed("2027Q1", "mue", "PRA", mue, MADE_UP_FILE), "test")
    second = store.create_snapshot("test")
    out = api.get("/radar", params={"old": first, "new": second}).json()
    changed = [t for t in out["tables"] if not t["identical"]]
    assert out["changed_tables"] == 1 and len(changed) == 1
    t = changed[0]
    assert (t["quarter"], t["table"], t["kind"]) == ("2027Q1", "PRA", "mue")
    assert t["removed"] == 1 and t["added"] == 0 and t["changed"] == 2 and t["limit_raised"] >= 1
    assert api.get("/radar", params={"old": first, "new": first}).json()["changed_tables"] == 0
    assert api.get("/radar", params={"old": first, "new": "S-nope"}).status_code == 409


def test_radar_can_compare_two_quarters_and_estimate_impact_on_recent_lines(api, store):
    send(api, row("Z4001", "3", ben="r"))
    first, second = second_release(store)
    out = api.get("/radar", params={"old": first, "new": second, "impact": "true"}).json()
    assert out["impact_on_recent_lines"]["would_change"] == 1
    cross = api.get("/radar", params={"old": first, "new": first, "old_quarter": "2026Q4", "new_quarter": "2027Q1"}).json()
    assert cross["tables"] and all(t["compared_with"] == "2026Q4" and t["quarter"] == "2027Q1" for t in cross["tables"])


# rollback impact --------------------------------------------------------------------------------
def test_rollback_lists_the_results_decided_under_the_bad_release(api, store):
    first, second = second_release(store)             # second raises every limit by one
    assert api.post("/snapshots/" + second + "/activate").status_code == 200
    send(api, row("Z4001", "3", ben="a", line_id="1"), row("Z4001", "1", ben="b", line_id="1"))
    out = api.post("/snapshots/rollback").json()
    assert out["active_snapshot"] == first and out["rolled_back_from"] == second
    impact = out["impact"]
    assert impact["results_decided_under_it"] == 2 and impact["would_change"] == 1
    assert impact["changed"] == [{"seq": 1, "before": "PAY", "after": "DENY"}]


# 5. break-it demo ----------------------------------------------------------------------------------
def test_every_break_it_attack_is_caught_and_the_real_store_is_untouched(api, store, tmp_path):
    head = store.verify_audit()[2]
    names = [a["id"] for a in api.get("/demo/attacks").json()]
    assert len(names) >= 8
    for name in names:
        out = api.post(f"/demo/attacks/{name}").json()
        assert out["caught"] is True, out
        assert out["real_store_untouched"] is True
    assert store.verify_audit()[2] == head
    assert api.post("/demo/attacks/none").status_code == 404
    assert api.post("/demo/reset").json() == {"reset": True}
    demo = store.root.parent / (store.root.name + "-demo")
    assert demo.exists() and demo != store.root


def test_the_demo_store_is_separate_and_attacks_never_change_it(tmp_path, sample):
    breaker = proof.BreakIt(tmp_path / "home", HERE)
    breaker.reset()
    before = Store(breaker.base).verify_audit()[2]
    for attack in breaker._table():
        assert breaker.run(attack)["caught"]
    assert Store(breaker.base).verify_audit()[2] == before


def test_a_reset_while_attacks_run_does_not_break_either(tmp_path, sample):
    import threading
    breaker = proof.BreakIt(tmp_path / "home", HERE)
    breaker.reset()
    errors = []

    def attacks():
        try:
            for name in list(breaker._table())[:4]:
                assert breaker.run(name)["caught"]
        except Exception as error:  # noqa: BLE001
            errors.append(error)
    worker = threading.Thread(target=attacks)
    worker.start()
    for _ in range(3):
        breaker.reset()
    worker.join()
    assert not errors


# command center and rule version diff -----------------------------------------------------------
def test_command_center_numbers_match_what_was_done(api, store):
    api.post("/rules", json={"rule": {"rule_id": "CC-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}})
    send(api, row("Z4001", "9", ben="a", line_id="1"), row("Z4001", "1", ben="b", line_id="1"),
         row("Z1001", "1", ben="c", line_id="1"), row("Z1002", "1", ben="c", line_id="2"), row("bad", "1", ben="d", line_id="1"))
    cc = api.get("/command").json()
    assert cc["lines_received"] == 5
    assert cc["outcomes"] == {"DENY": 2, "PAY": 2, "QUARANTINED": 1}
    assert cc["top_edits"][0]["rule_id"] in ("MUE-PRA-Z4001", "PTP-PRA-Z1001-Z1002") and sum(t["lines"] for t in cc["top_edits"]) == 2
    assert cc["rules"]["by_state"] == {"draft": 1} and cc["rules"]["waiting_for_approval"] == []
    assert cc["audit"]["intact"] is True and cc["audit"]["entries"] > 0
    assert cc["snapshot"]["id"] == store.active() and cc["snapshot"]["synthetic"] is True
    assert {"2026Q4", "2027Q1"} <= set(cc["snapshot"]["quarters"])
    api.headers.pop("Authorization")
    assert api.get("/command").status_code == 401


def test_command_center_lists_rules_waiting_for_a_second_person(api):
    api.post("/rules", json={"rule": {"rule_id": "CC-2", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}})
    assert api.post("/rules/CC-2/versions/1/test").json()["passed"]
    cc = api.get("/command").json()
    assert cc["rules"]["waiting_for_approval"] == [{"rule_id": "CC-2", "version": 1, "author": "eve"}]


def test_rule_diff_shows_every_changed_field_side_by_side(api):
    base = {"rule_id": "DF-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "x"}
    api.post("/rules", json={"rule": base})
    api.post("/rules", json={"rule": {**base, "min_units": 3, "providers": ["P9"], "action": "REVIEW"}})
    d = api.get("/rules/DF-1/diff", params={"a": 1, "b": 2}).json()
    changed = {f["field"]: (f["a"], f["b"]) for f in d["fields"] if f["changed"]}
    assert changed == {"min_units": (2, 3), "providers": ([], ["P9"]), "action": ("DENY", "REVIEW"), "version": (1, 2)}
    assert d["a"]["says"].startswith("Deny") and d["b"]["says"].startswith("Review")
    unchanged = [f["field"] for f in d["fields"] if not f["changed"]]
    assert "codes" in unchanged and "citation" in unchanged
    same = api.get("/rules/DF-1/diff", params={"a": 2, "b": 2}).json()
    assert not any(f["changed"] for f in same["fields"])
    assert api.get("/rules/DF-1/diff", params={"a": 1, "b": 9}).status_code == 409
    assert api.get("/rules/NOPE/diff", params={"a": 1, "b": 2}).status_code == 409
