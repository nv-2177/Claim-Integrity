"""The container start script and the Render blueprint: the platform picks the port, a second
person can approve, and a new made-up quarter is waiting to be loaded."""
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).parent
KEY = "a-feed-key-of-enough-length"


def start(tmp_path, **extra):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "PORT": str(port), "PRECEPT_STORE": str(tmp_path / "store"),
           "PRECEPT_INCOMING": str(tmp_path / "incoming"), "PRECEPT_API_KEY": KEY, "PRECEPT_SAMPLE": "1",
           "PRECEPT_ADMIN_USER": "judge", "PRECEPT_PASSWORD": "a long enough password",
           "PRECEPT_APPROVER_USER": "second", "PRECEPT_APPROVER_PASSWORD": "another long password", **extra}
    proc = subprocess.Popen([shutil.which("sh"), "docker-entrypoint.sh"], cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60, trust_env=False)
    for _ in range(150):
        if proc.poll() is not None:
            pytest.fail(proc.stdout.read())
        try:
            client.get("/health")
            return proc, client
        except httpx.TransportError:
            time.sleep(.2)
    proc.kill()
    pytest.fail("did not start on $PORT")


def stop(proc):
    proc.send_signal(signal.SIGTERM)
    proc.wait(20)


def token(client, name, password):
    r = client.post("/auth/login", json={"user": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_the_start_script_uses_the_platform_port_and_survives_a_restart(tmp_path):
    proc, c = start(tmp_path)
    try:
        judge, second = token(c, "judge", "a long enough password"), token(c, "second", "another long password")
        assert c.get("/auth/me", headers=second).json()["roles"] == ["approver", "auditor"]
        # a rule needs two people: the judge writes it, the second user approves it
        rule = {"rule_id": "DEPLOY-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "p"}
        assert c.post("/rules", json={"rule": rule}, headers=judge).status_code == 201
        assert c.post("/rules/DEPLOY-1/versions/1/test", headers=judge).json()["passed"]
        assert c.post("/rules/DEPLOY-1/versions/1/approve", headers=judge).status_code == 409
        assert c.post("/rules/DEPLOY-1/versions/1/approve", headers=second).status_code == 200
        # the next three quarters wait in the incoming area and load through the API
        assert c.get("/incoming", headers=judge).json()["folders"] == [{"folder": q, "quarters": [q]} for q in ("2027Q2", "2027Q3", "2027Q4")]
        assert c.post("/releases", json={"folder": "2027Q2"}, headers=second).status_code == 200
        active = c.get("/health").json()["active_snapshot"]
    finally:
        stop(proc)
    proc, c = start(tmp_path)          # same disk: nothing is reset
    try:
        assert c.get("/health").json()["active_snapshot"] == active
        token(c, "judge", "a long enough password")
    finally:
        stop(proc)


@pytest.mark.parametrize("name", ["python3", "python"])
def test_the_start_script_needs_only_one_of_the_two_python_names(tmp_path, name):
    """macOS has python3 and no python; some images have it the other way round."""
    only = tmp_path / "bin"
    only.mkdir()
    (only / name).write_text(f'#!{shutil.which("sh")}\nexec "{sys.executable}" "$@"\n')
    (only / name).chmod(0o755)
    proc, c = start(tmp_path, PATH=str(only))
    try:
        assert c.get("/health").json()["status"] == "ok"
        token(c, "judge", "a long enough password")
    finally:
        stop(proc)


def test_the_start_script_refuses_a_short_key(tmp_path):
    done = subprocess.run(["sh", "docker-entrypoint.sh"], cwd=HERE, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "PRECEPT_API_KEY": "short", "PRECEPT_STORE": str(tmp_path / "s")})
    assert done.returncode == 1 and "at least 16" in done.stderr


def test_the_render_blueprint_holds_no_secret_and_matches_the_start_script():
    text = (HERE / "render.yaml").read_text()
    script = (HERE / "docker-entrypoint.sh").read_text()
    assert "runtime: docker" in text and "healthCheckPath: /health" in text
    for name in ("PRECEPT_API_KEY", "PRECEPT_AUDIT_KEY", "PRECEPT_PASSWORD", "PRECEPT_APPROVER_PASSWORD"):
        assert re.search(rf"- key: {name}\n\s+generateValue: true", text), name     # made by Render, never written here
    used = set(re.findall(r"key: (\w+)", text)) - {"PRECEPT_AUDIT_KEY", "PRECEPT_API_KEY"}
    assert used and all(k in script for k in used), used
    assert "${PORT:-8000}" in script and "PORT" in (HERE / "Dockerfile").read_text()


def test_the_image_carries_what_the_overview_reads():
    dockerfile = (HERE / "Dockerfile").read_text()
    assert "*.json" in dockerfile and ".coveragerc" in dockerfile and "LIMITATIONS.md" in dockerfile
