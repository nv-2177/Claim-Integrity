"""The live charts: what the service measured about itself, and nothing else."""
import time

import pytest
from fastapi.testclient import TestClient

import app
import auth
from meter import WINDOW, Meter
from test_fixes import row, sample, store  # noqa: F401  (fixtures)
from test_proof import PASSWORD, api  # noqa: F401


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


def test_percentiles_counts_and_rates_are_worked_out_from_the_requests():
    clock = Clock()
    m = Meter(clock)
    for ms in range(1, 101):
        m.record("POST", "/claims/stream", 200, ms / 1000)
    m.lines(250, 40)
    clock.now += 1
    m.record("GET", "/lines", 500, .3)
    m.record("GET", "/lines", 404, .1)
    m.sample(123.4, 56.7)
    r = m.report()
    claims = next(e for e in r["endpoints"] if e["route"] == "/claims/stream")
    assert (claims["p50_ms"], claims["p95_ms"], claims["p99_ms"], claims["count"], claims["errors"]) == (50, 95, 99, 100, 0)
    lines = next(e for e in r["endpoints"] if e["route"] == "/lines")
    assert (lines["count"], lines["errors"], lines["refused"]) == (2, 1, 1)
    first, second = r["seconds"]
    assert (first["t"], first["requests"], first["p95_ms"], first["lines"], first["denied"], first["memory_mb"]) == (1_000_000, 100, 95, 250, 40, None)
    assert (second["requests"], second["errors"], second["lines"], second["memory_mb"], second["cpu"]) == (2, 1, 0, 123.4, 56.7)
    assert r["totals"] == {"requests": 102, "errors": 1, "lines": 250, "denied": 40, "p50_ms": 51, "p95_ms": 97}


def test_a_shorter_window_counts_only_its_own_seconds():
    clock = Clock()
    m = Meter(clock)
    m.record("GET", "/lines", 200, .5); m.lines(10, 1)
    clock.now += 100
    m.record("GET", "/lines", 200, .1); m.lines(3, 2)
    short, full = m.report(60), m.report()
    assert (short["window_s"], short["totals"]["requests"], short["totals"]["lines"], short["totals"]["p95_ms"]) == (60, 1, 3, 100)
    assert (full["window_s"], full["totals"]["requests"], full["totals"]["lines"]) == (300, 2, 13)


def test_old_seconds_are_dropped_and_a_quiet_second_has_no_answer_time():
    clock = Clock()
    m = Meter(clock)
    m.record("GET", "/lines", 200, .1)
    clock.now += WINDOW + 5
    m.sample(100, 1)
    r = m.report()
    assert [s["t"] for s in r["seconds"]] == [int(clock.now)] and r["seconds"][0]["p95_ms"] is None
    assert len(m._seconds) == 1                                                  # memory does not grow with time


def test_the_service_reports_its_own_requests(api):
    assert api.post("/claims/stream", json={"lines": [row("Z4001", "9", ben="a"), row("Z4001", "1", ben="b")]}).status_code == 200
    api.get("/lines"); api.get("/results/1"); api.get("/results/2")
    for path in ("/health", "/ui/", "/metrics", "/made/up/1", "/made/up/2"):
        api.get(path)
    assert [api.get(f"/metrics?seconds={n}").status_code for n in (60, 300, 0, 301)] == [200, 200, 422, 422]
    r = api.get("/metrics").json()
    seen = {(e["method"], e["route"]): e for e in r["endpoints"]}
    assert seen["POST", "/claims/stream"]["count"] == 1 and seen["POST", "/claims/stream"]["p50_ms"] > 0
    assert seen["GET", "/results/{sequence_id}"]["count"] == 2                   # one row per kind of address, not per line number
    assert not {"/health", "/metrics", "/ui"} & {route for _, route in seen}     # its own checks and page files are not traffic
    assert seen["GET", "unknown address"]["count"] == 2                          # made-up addresses cannot fill the table
    assert (r["totals"]["lines"], r["totals"]["denied"]) == (2, 1)


def test_a_retry_is_a_request_but_not_new_lines(api):
    for _ in range(2):
        api.post("/claims/stream", json={"lines": [row()]}, headers={"Idempotency-Key": "k"})
    r = api.get("/metrics").json()
    assert r["totals"]["lines"] == 1 and next(e for e in r["endpoints"] if e["route"] == "/claims/stream")["count"] == 2


def test_memory_and_cpu_are_sampled_while_the_service_runs_and_only_shown_after_sign_in(tmp_path, store):
    auth.Auth(store.root / "auth.db").add_user("eve", PASSWORD, ["auditor"])
    with TestClient(app.create_app(str(store.root), str(tmp_path / "in"))) as c:
        assert c.get("/metrics").status_code == 401
        c.headers["Authorization"] = "Bearer " + c.post("/auth/login", json={"user": "eve", "password": PASSWORD}).json()["token"]
        time.sleep(1.3)
        found = [s for s in c.get("/metrics").json()["seconds"] if s["memory_mb"] is not None]
        assert len(found) >= 2 and all(s["memory_mb"] > 20 and s["cpu"] >= 0 for s in found)
