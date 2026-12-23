"""The page is served with safe headers and matches its script. test_browser.py and test_frontend.py drive it."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
from test_fixes import sample, store  # noqa: F401  (fixtures)

UI = Path(__file__).parent / "ui"


def test_page_is_served_with_a_content_security_policy(tmp_path, store):
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    page = c.get("/ui/")
    assert page.status_code == 200 and "PRECEPT" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert c.get("/", follow_redirects=False).headers["location"] == "/ui/"
    assert c.get("/ui/app.js").status_code == 200 and c.get("/ui/style.css").status_code == 200
    assert c.get("/ui/../auth.py").status_code in (404, 400)
    assert "inline" not in page.text.lower() and "<script>" not in page.text


def test_every_element_the_script_uses_exists_in_the_page():
    html, js = (UI / "index.html").read_text(), (UI / "app.js").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert not used - ids, used - ids


def test_script_never_writes_server_text_as_html():
    js = (UI / "app.js").read_text()
    assert not re.search(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write|eval\(", js)


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_script_parses():
    assert subprocess.run(["node", "--check", str(UI / "app.js")], capture_output=True).returncode == 0


def test_limitations_page_is_served_and_linked(tmp_path, store):
    c = TestClient(app.create_app(str(store.root), str(tmp_path / "in")))
    page = c.get("/limitations")
    assert page.status_code == 200 and "made-up data" in page.text and "no human reviewer" in page.text
    assert 'href="/limitations"' in (UI / "index.html").read_text()
