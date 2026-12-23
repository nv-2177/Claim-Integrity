"""The page follows the problem statement: a scorecard for the five criteria, a quarter board, a live load
of a new quarter with claims running, and a rule form instead of raw JSON. Driven in a real browser."""
import re

import pytest

playwright = pytest.importorskip("playwright.sync_api")

import ingest  # noqa: E402
from test_browser import HERE, browser, click, server, sign_in, sign_out, tab  # noqa: E402,F401  (fixtures)

expect = playwright.expect


@pytest.fixture
def page(server, browser):  # noqa: F811
    url, base = server
    if not (base / "incoming" / "2027Q2").exists():
        ingest.export_next_quarter(HERE, base / "incoming" / "2027Q2")
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    page = ctx.new_page()
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(str(e)))
    page.on("console", lambda m: page.problems.append(m.text) if m.type == "error" and "409" not in m.text else None)
    page.on("response", lambda r: page.problems.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    page.url_base = url
    yield page
    assert not page.problems, page.problems
    ctx.close()


def test_the_overview_shows_the_five_criteria_with_what_is_not_proven(page):
    sign_in(page, page.url_base, "zed")
    expect(page.locator("#scCards .criterion")).to_have_count(5)
    text = page.inner_text("#scCards")
    assert all(f"{w}%" in text for w in (30, 25, 20, 15, 10)) and text.lower().count("not proven") == 5
    page.click("#scCards .criterion[data-key=reload] button")
    page.wait_for_selector("#releases:not([hidden])")


def test_a_new_quarter_loads_while_claims_run_and_the_old_claim_keeps_its_table(page):
    sign_in(page, page.url_base, "bob")
    tab(page, "releases")
    expect(page.locator("#quarterBoard thead th")).to_have_count(4)              # three quarters held, plus the row name
    expect(page.locator("#incoming option")).to_have_count(1)
    page.click("#liveRun")
    expect(page.locator("#liveOut")).to_contain_text("Finished", timeout=60000)
    out = page.inner_text("#liveOut")
    numbers = {k: int(page.get_attribute(f"#liveOut [data-n={k}]", "data-v")) for k in ("sent", "answered", "lost", "duplicated", "during")}
    assert numbers["sent"] == numbers["answered"] > 0 and numbers["lost"] == numbers["duplicated"] == 0 and numbers["during"] > 0, out
    assert page.locator("#liveOut .bar.old").count() > 0 and page.locator("#liveOut .bar.new").count() > 0
    before, after = page.locator("#liveOut .story-old .step"), page.locator("#liveOut .story-new .step")
    assert before.count() == 2 and all("DENY" in t and "2027Q1" in t for t in before.all_inner_texts())      # same claim, same table
    assert "NOT_EVALUABLE" in after.nth(0).inner_text() and "PAY" in after.nth(1).inner_text()
    expect(page.locator("#quarterBoard thead th")).to_have_count(5)
    assert "2027Q2" in page.inner_text("#quarterBoard thead")


def test_the_date_of_service_picks_the_table_on_the_first_screen(page):
    sign_in(page, page.url_base, "ann")
    expect(page.locator("#dayQuarters .quarter").first).to_contain_text("2026Q3")
    def pick(day, units):
        page.fill("#dayUnits", units)
        page.evaluate("""d => { const r = document.getElementById('dayPick');
            r.value = Math.round((Date.parse(d) - Date.parse(r.dataset.start)) / 864e5); r.dispatchEvent(new Event('input', {bubbles: true})); }""", day)
        expect(page.locator("#dayResult")).to_have_attribute("data-key", f"{day} {units}")
        return page.inner_text("#dayResult")
    denied = pick("2026-08-01", "3")
    assert "DENY" in denied and "MUE-PRA-Z4001" in denied and "2026Q3 release 1" in denied and "Both engines agree" in denied
    assert "2027Q1 release 1" in pick("2027-03-31", "3")
    assert "PAY" in pick("2027-03-31", "2")
    before = page.evaluate("fetch('/health').then(r => r.json()).then(r => r.lines_received)")
    pick("2026-10-01", "3")
    assert page.evaluate("fetch('/health').then(r => r.json()).then(r => r.lines_received)") == before   # trying a date stores nothing


def test_dragging_the_date_never_shows_an_answer_for_another_date(page):
    sign_in(page, page.url_base, "ann")
    expect(page.locator("#dayResult .outcome")).to_have_count(1)
    stale = page.evaluate("""async () => { const r = document.getElementById('dayPick'), out = document.getElementById('dayResult'); let stale = 0;
        for (let i = 0; i < 40; i++) { r.value = i * 5; r.dispatchEvent(new Event('input', {bubbles: true}));
            for (let k = 0; k < 5; k++) { if (out.querySelector('.outcome')) { if (!out.dataset.key.startsWith(r.getAttribute('aria-valuetext') + ' ')) stale++; } await new Promise(f => setTimeout(f, 10)); } }
        return stale; }""")
    assert stale == 0
    expect(page.locator("#dayResult .outcome")).to_have_count(1)


def test_the_speed_chart_shows_every_run_against_the_limit(page):
    sign_in(page, page.url_base, "ann")
    expect(page.locator("#speed .run")).to_have_count(4)
    over = page.locator("#speed .run.over")
    expect(over).to_have_count(1)
    assert "over the 60 s limit" in over.inner_text()


def test_claim_lines_are_edited_in_a_grid_and_the_text_follows(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.fill("#claimText", "g1,1,gridpat,p,2027-02-01,practitioner,Z1003,,1")
    page.click("#addLine")
    expect(page.locator("#claimGrid tbody tr")).to_have_count(2)
    page.fill("#claimGrid tbody tr:nth-child(2) [data-f=code]", "Z1004")
    page.fill("#claimGrid tbody tr:nth-child(2) [data-f=modifiers]", "59")
    assert page.input_value("#claimText").splitlines()[1] == "g1,2,gridpat,p,2027-02-01,practitioner,Z1004,59,1"
    assert "Decided 2 line(s)" in click(page, "#sendClaims")
    expect(page.locator("#decided .decision")).to_have_count(2)
    page.click("#claimGrid tbody tr:nth-child(2) button")
    expect(page.locator("#claimGrid tbody tr")).to_have_count(1)


def test_a_rule_is_written_in_a_form_and_the_words_follow(page):
    sign_in(page, page.url_base, "ann")
    tab(page, "rules")
    page.click("#blankRule")
    page.fill("#f_rule_id", "FORM-7"); page.fill("#f_codes", "Z4001, Z4002"); page.fill("#f_min_units", "3")
    page.select_option("#f_action", "DENY"); page.check("#f_src_practitioner"); page.fill("#f_citation", "policy 7")
    expect(page.locator("#ruleSays")).to_have_text("Deny Z4001, Z4002 on practitioner claims with at least 3 units.")
    assert '"min_units": 3' in page.input_value("#draftJson")                    # the form and the JSON are one draft
    page.fill("#f_min_units", "0")
    expect(page.locator("#ruleProblems")).to_contain_text("min_units")
    page.fill("#f_min_units", "2")
    expect(page.locator("#ruleProblems")).to_be_empty()
    assert "Saved FORM-7 version 1" in click(page, "#saveDraft")
    expect(page.locator("#rdSteps li")).to_have_count(4)
    # editing starts from the saved version and makes a new one
    page.click("#editRule")
    assert page.input_value("#f_min_units") == "2"
    page.fill("#f_min_units", "5")
    assert "version 2" in click(page, "#saveDraft")


def test_typing_right_after_edit_is_not_overwritten_by_the_saved_version(page):
    """Seen in CI: on a slow connection the saved version arrived after the typing and replaced it."""
    sign_in(page, page.url_base, "ann")
    tab(page, "rules")
    page.click("#blankRule")
    page.fill("#f_rule_id", "SLOW-1"); page.fill("#f_codes", "Z4001"); page.fill("#f_min_units", "2")
    page.select_option("#f_action", "DENY"); page.fill("#f_citation", "policy 8")
    assert "Saved SLOW-1 version 1" in click(page, "#saveDraft")
    expect(page.locator("#rdName")).to_have_text("SLOW-1")
    held = []
    page.route("**/rules/SLOW-1", held.append)                                    # the reply waits until it is let go
    page.click("#editRule")
    page.wait_for_timeout(200)
    assert held
    try:
        page.fill("#f_min_units", "5", timeout=500)
        typed = True
    except playwright.TimeoutError:                                               # the page took no typing while it loaded
        typed = False
    held[0].continue_()
    page.unroute("**/rules/SLOW-1")
    expect(page.locator("#draftHow")).to_contain_text("Editing SLOW-1")
    assert page.input_value("#f_min_units") == ("5" if typed else "2")            # nothing typed is lost without a word
    page.fill("#f_min_units", "5")
    assert "version 2" in click(page, "#saveDraft")


def test_the_trace_names_the_rule_the_table_version_and_the_reason(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.click("#examples button >> nth=0")
    assert "Decided" in click(page, "#sendClaims")
    page.click("#lineTable tbody tr:has-text('MUE-PRA-Z4001')")
    edit = page.locator("#traceBody .edit").first
    expect(edit).to_contain_text("MUE-PRA-Z4001")
    assert re.search(r"2027Q1 release \d", edit.inner_text()) and "exceed the MUE limit" in edit.inner_text()


@pytest.mark.parametrize("width", [390, 1280])
def test_no_screen_scrolls_sideways(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    sign_in(page, page.url_base, "zed")
    for name in ("command", "claims", "rules", "sim", "releases", "evidence", "proof", "demo"):
        tab(page, name)
        page.wait_for_timeout(150)
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, name
