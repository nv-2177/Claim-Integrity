"""Drives every control of the UI in a real headless browser against a live server.
Skipped when playwright or its browser is not installed (pip install playwright; playwright install chromium).
PRECEPT_CHROMIUM names another Chromium to use."""
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

import auth  # noqa: E402
import ingest  # noqa: E402
from store import Store  # noqa: E402

HERE = Path(__file__).parent
PASSWORD = "correct horse battery"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    base = tmp_path_factory.mktemp("browser")
    ingest.export_sample(HERE, base / "data")
    store = Store(base / "store")
    ingest.load(base / "data", store, "tester")
    store.activate(store.create_snapshot("tester"), "tester")
    people = auth.Auth(store.root / "auth.db")
    people.add_user("ann", PASSWORD, ["author"])
    people.add_user("bob", PASSWORD, ["approver", "auditor"])
    people.add_user("zed", PASSWORD, ["author", "approver", "auditor"])
    (base / "incoming").mkdir()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {"PRECEPT_STORE": str(store.root), "PRECEPT_INCOMING": str(base / "incoming"), "PATH": "/usr/bin:/bin"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:create_app", "--factory", "--port", str(port), "--log-level", "warning"],
                            cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            break
        except OSError:
            time.sleep(.5)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield url, base
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=os.environ.get("PRECEPT_CHROMIUM") or None)
        except Exception as error:  # browser not installed
            pytest.skip(f"no browser: {str(error)[:80]}")
        yield b
        b.close()


def sign_in(page, url, name):
    page.goto(url + "/")
    page.fill("#loginForm [name=user]", name)
    page.fill("#loginForm [name=password]", PASSWORD)
    page.click("#loginForm button")
    page.wait_for_selector("#tabs:not([hidden])")


def sign_out(page):
    page.click("#who button")
    page.wait_for_selector("#login:not([hidden])")


def status(page):
    page.locator("#status:not(:empty)").wait_for()
    return page.inner_text("#status")


def click(page, selector, **kw):
    """Clear the status line, click, and return what the page says afterwards."""
    page.evaluate("() => { document.getElementById('status').textContent = ''; }")
    page.click(selector, **kw)
    return status(page)


def tab(page, name):
    page.click(f'#tabs button[data-tab="{name}"]')
    page.wait_for_selector(f"#{name}:not([hidden])")


def test_every_control_works_in_a_real_browser(server, browser, tmp_path):
    url, base = server
    ctx = browser.new_context(accept_downloads=True)
    page = ctx.new_page()
    problems = []
    page.on("response", lambda r: problems.append(f"HTTP {r.status} {r.request.method} {r.url}") if r.status >= 500 else None)
    page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
    page.on("console", lambda m: problems.append(f"console {m.type}: {m.text}") if m.type == "error" and "401" not in m.text and "409" not in m.text and "404" not in m.text and "422" not in m.text and "403" not in m.text else None)

    # sign-in: a wrong password is refused, a right one gets in
    page.goto(url + "/")
    page.fill("#loginForm [name=user]", "ann"); page.fill("#loginForm [name=password]", "not the password")
    assert "wrong name or password" in click(page, "#loginForm button")
    sign_in(page, url, "ann")
    assert "ann (author)" in page.inner_text("#who")

    # Command center is the landing page
    page.locator("#ccCards .card").first.wait_for()
    assert "Lines received" in page.inner_text("#ccCards") and "Audit chain" in page.inner_text("#ccCards")
    page.click("#ccRefresh")

    # Claims: send lines, see the table, open a trace, download a certificate
    tab(page, "claims")
    page.click("#asText summary")
    page.fill("#claimText", "c1,1,b1,p,2027-02-01,practitioner,Z4001,,9\nc1,2,b2,p,2027-02-01,practitioner,Z1001,,1\nc1,3,b2,p,2027-02-01,practitioner,Z1002,,1\nc1,4,b3,p,2027-02-01,practitioner,Z1003,,1\nc1,5,b3,p,2027-02-01,practitioner,Z1004,59,1")
    assert "Decided 5 line(s)" in click(page, "#sendClaims")
    page.click("#loadLines")
    page.locator("#lineTable tbody tr").nth(4).wait_for()
    page.click("#lineTable tbody tr:has-text('DENY')")
    page.wait_for_selector("#trace:not([hidden])")
    assert "MUE" in page.inner_text("#traceBody") or "PTP" in page.inner_text("#traceBody")
    with page.expect_download() as d:
        page.click("#getCert")
    cert = tmp_path / "cert.json"
    d.value.save_as(cert)
    done = subprocess.run([sys.executable, "-I", str(HERE / "verify.py"), str(cert)], capture_output=True, text=True)
    assert done.returncode == 0 and "CERTIFICATE VALID" in done.stdout, done.stdout

    # Rule studio as the author: draft, save, check, test, simulate (jumps to the simulator)
    tab(page, "rules")
    page.fill("#sentence", "Deny Z4001 over 1 units on practitioner claims")
    page.click("#draftBtn")
    page.wait_for_selector("#draftOut:not([hidden])")
    assert "Z4001" in page.input_value("#draftJson")
    assert "Saved" in click(page, "#saveDraft")
    page.wait_for_selector("#ruleDetail:not([hidden])")
    # a second version of the same rule (limit 1 becomes 4), then the side-by-side diff
    edited = page.input_value("#draftJson")
    assert '"min_units": 2' in edited
    page.click("#asJson summary")
    page.fill("#draftJson", edited.replace('"min_units": 2', '"min_units": 4'))
    assert "version 2" in click(page, "#saveDraft")
    page.wait_for_selector("#diffA option >> nth=1", state="attached")
    page.select_option("#diffA", "1"); page.select_option("#diffB", "2")
    page.click("#diffGo")
    page.locator("#diffOut tr.changed").first.wait_for()
    assert "min_units" in page.inner_text("#diffOut tr.changed >> nth=0") or "min_units" in page.inner_text("#diffOut")
    assert page.locator("#diffOut tr.changed").count() == 2      # min_units and version
    page.click("#loadRules")
    page.wait_for_selector("#ruleTable tbody tr")
    page.click("#ruleTable tbody tr")
    page.click("text=Check for conflicts")
    page.wait_for_selector("#rdResult h3")
    page.click("text=Run generated tests")
    page.wait_for_selector("text=Passed:")
    page.click("text=Simulate…")
    page.wait_for_selector("#sim:not([hidden])")
    assert page.input_value("#simVer") == "2" and page.input_value("#simRule")
    page.click("#simRecent")
    playwright.expect(page.locator("#simText")).not_to_have_value("")
    page.click("#simRun")
    page.wait_for_selector("#simOut .card")
    assert "changed_lines" in page.inner_text("#simOut")
    # an author cannot approve: the button is disabled for the role
    tab(page, "rules")
    page.click("#ruleTable tbody tr")
    assert page.is_disabled("button:has-text('Approve')") and page.is_disabled("button:has-text('Activate')")
    sign_out(page)

    # the approver approves, shadows, activates, retires; rollback needs an earlier version
    sign_in(page, url, "bob")
    tab(page, "rules")
    page.click("#ruleTable tbody tr")
    assert "Approved" in click(page, "button:has-text('Approve')")
    page.click("#ruleTable tbody tr")
    assert "shadow" in click(page, "button:has-text('Shadow')")
    page.click("#ruleTable tbody tr")
    assert "simulate" in click(page, "button:has-text('Activate')").lower() or "Activated" in status(page)   # simulated by ann: allowed
    page.click("#ruleTable tbody tr")
    page.click("button:has-text('Roll back')")
    assert status(page)
    page.click("#ruleTable tbody tr")
    page.click("button:has-text('Retire')")
    assert status(page)

    # Releases
    tab(page, "releases")
    page.click("#loadReleases")
    page.wait_for_selector("#relTable tbody tr")
    assert page.inner_text("#activeSnap").startswith("S-")
    page.fill("#folder", "missing")
    assert "no such folder" in click(page, "#loadFolder")
    # a second release (every 2027Q1 practitioner limit one higher), loaded through the page
    second = base / "incoming" / "second"
    ingest.export_sample(HERE, second)
    mue = second / "2027Q1" / "mue_pra" / "sample.csv"
    mue.write_text(mue.read_text().replace("Z4001,2,1", "Z4001,3,1"))
    page.fill("#folder", "second")
    assert "Switched to" in click(page, "#loadFolder")
    tab(page, "claims")
    page.click("#asText summary")
    page.fill("#claimText", "c9,1,late,p,2027-02-01,practitioner,Z4001,,3")
    assert "Decided 1" in click(page, "#sendClaims")
    tab(page, "releases")
    assert "Rolled back" in click(page, "#rollbackSnap")
    page.locator("#rollOut .card").first.wait_for()
    assert "1 would be decided differently" in page.inner_text("#rollOut") and "PAY" in page.inner_text("#rollOut")
    page.fill("#snapId", "S-nope")
    assert "unknown snapshot" in click(page, "#activateSnap")

    # Evidence
    tab(page, "evidence")
    page.click("#loadAudit")
    page.wait_for_selector("#auditTable tbody tr")
    assert "Chain intact" in page.inner_text("#auditState")
    page.fill("#evSeq", "1"); page.click("#evGo")
    page.wait_for_selector("#evOut .card")

    # Proof
    tab(page, "proof")
    page.click("#chRun")
    page.wait_for_selector("#chTable tbody tr")
    assert "Both engines agree" in page.inner_text("#chSummary")
    page.fill("#rpSeq", "1"); page.click("#rpRun")
    page.wait_for_selector("#rpOut .card")
    page.check("#rdImpact"); page.click("#rdRun")
    page.wait_for_selector("#rdOut p")
    page.click("#rrRun")
    page.wait_for_selector("#rrOut p")
    assert "Both engines agree on every line" in page.inner_text("#rrOut") and "4 lines (supplied lines)" in page.inner_text("#rrOut")
    assert "rebuilt" in click(page, "#brReset")
    page.click("#brAll")
    page.locator("#brOut .card").nth(7).wait_for(timeout=120000)
    out = page.inner_text("#brOut")
    assert "NOT CAUGHT" not in out and out.count("CAUGHT") >= 8 and "WARNING" not in out

    # Guided demo as a user with every role: start, run every step
    sign_out(page)
    sign_in(page, url, "zed")
    tab(page, "demo")
    page.click("#dmStart")
    page.wait_for_selector("#dmSteps li")
    steps = page.query_selector_all("#dmSteps li button")
    assert len(steps) == 8
    for i in range(len(steps)):
        tab(page, "demo")
        page.query_selector_all("#dmSteps li button")[i].click()
        playwright.expect(page.locator("#dmSteps li .note").nth(i)).not_to_have_text(re.compile(r"^(…)?$"), timeout=120000)
    notes = page.eval_on_selector_all("#dmSteps li .note", "n => n.map(x => x.textContent)")
    assert all(notes) and not any(n.startswith(("failed", "Skipped")) for n in notes), notes
    assert any(n.startswith("Refused, as designed") for n in notes)

    sign_out(page)
    assert not problems, problems
    ctx.close()
