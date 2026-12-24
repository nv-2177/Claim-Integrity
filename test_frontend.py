"""The page follows the problem statement: a scorecard for the five criteria, a quarter board, a live load
of a new quarter with claims running, and a rule form instead of raw JSON. Driven in a real browser."""
import csv
import json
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


def view(page, name):
    """The overview has four views, opened from the row of figures on top."""
    page.click(f'#views [data-view="{name}"]')
    page.wait_for_selector(f"#view-{name}:not([hidden])")


def test_the_overview_shows_the_five_criteria_with_what_is_not_proven(page):
    sign_in(page, page.url_base, "zed")
    view(page, "score")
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
    batches = page.locator("#liveOut .bars .bar").count()                        # one column per batch, one row per quarter
    rows = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('#liveOut .tray[data-q]')].map(t => [t.dataset.q,
        [...t.querySelectorAll('.slot')].map(s => [...s.children].map(x => x.dataset.d))]))""")
    assert list(rows) == ["2026Q3", "2026Q4", "2027Q1", "2027Q2"] and all(len(r) == batches for r in rows.values())
    fresh = page.eval_on_selector_all("#liveOut .bars .bar", "b => b.map(x => x.classList.contains('new'))")
    for q, row in rows.items():
        for is_new, says in zip(fresh, row):
            assert ("NOT_EVALUABLE" in says) == (q == "2027Q2" and not is_new) if says else True, (q, is_new, says)
    tab(page, "command")                                                        # the claim map has the new limit, the old ones stay
    view(page, "claim")
    page.fill("#dayCode", "Z4001")
    expect(page.locator("#dayQuarters [data-q='2027Q2']")).to_have_attribute("data-pays", "3")
    expect(page.locator("#dayQuarters [data-q='2027Q1']")).to_have_attribute("data-pays", "2")


def test_a_date_without_a_table_says_why_and_offers_only_what_can_be_loaded(page):
    """2027Q2 and 2027Q4 wait to be loaded and 2027Q3 does not: the page must not offer to load a table nobody has."""
    waiting = {"folders": [{"folder": "2027Q2", "quarters": ["2027Q2"]}, {"folder": "late", "quarters": ["2027Q4"]}, {"folder": "old", "quarters": ["2026Q4"]}]}
    held = ["2026Q3", "2026Q4", "2027Q1"]

    def releases(route):
        reply = route.fetch()
        body = reply.json()
        one = body["held"][0]
        body["held"] = [{**one, "quarter": q} for q in held]
        route.fulfill(response=reply, json=body)
    page.route("**/releases", releases)
    page.route("**/incoming", lambda route: route.fulfill(json=waiting))
    quarters = "#dayQuarters .quarter"
    drop = """n => { const r = document.getElementById('dayPick'); r.value = r.max - n; r.dispatchEvent(new Event('input', {bubbles: true})); }"""
    sign_in(page, page.url_base, "bob")
    view(page, "claim")
    page.fill("#dayCode", "Z4001")
    expect(page.locator(quarters)).to_have_count(4)
    expect(page.locator(quarters).last).to_contain_text("not loaded yet")
    tab(page, "releases")
    expect(page.locator("#incoming option")).to_have_text(["2027Q2", "late (2027Q4)"])   # 2026Q4 is in service already
    held.append("2027Q4")                                                        # loaded out of order: the gap is shown, and every date keeps its own column
    tab(page, "command")
    expect(page.locator(quarters)).to_have_count(7)
    assert page.eval_on_selector_all(quarters, "b => b.map(x => x.dataset.q)") == ["2026Q3", "2026Q4", "2027Q1", "2027Q2", "2027Q3", "2027Q4", "2028Q1"]
    expect(page.locator("[data-q='2027Q2'] > span")).to_have_text("not loaded yet")
    expect(page.locator("[data-q='2027Q3'] > span")).to_have_text("no table yet")
    page.evaluate(drop, 20)                                                      # 2028Q1: nobody has that table
    expect(page.locator("#dayResult .outcome")).to_have_text("NO TABLE")
    said = page.inner_text("#dayResult")
    assert "2028Q1" in said and "no other quarter is used instead" in said and page.locator("#dayResult button").count() == 0
    name = page.locator("#dayQuarters .quarter.on > b")
    ink, tab_colour = name.evaluate("b => [getComputedStyle(b).color, getComputedStyle(b).backgroundColor]")
    assert name.inner_text() == "2028Q1" and (ink, tab_colour) == ("rgb(255, 255, 255)", "rgb(27, 23, 22)")   # readable: white on black


def test_the_load_button_opens_the_quarter_of_the_claim(page):
    waiting = [{"folder": "a", "quarters": ["2030Q1"]}]
    page.route("**/incoming", lambda route: route.fulfill(json={"folders": waiting}))
    sign_in(page, page.url_base, "bob")
    view(page, "claim")
    next_one = page.locator("#dayQuarters .quarter").last.get_attribute("data-q")
    waiting.append({"folder": "b", "quarters": [next_one]})
    tab(page, "claims"); tab(page, "command")
    expect(page.locator("#dayQuarters .quarter").last).to_contain_text("not loaded yet")
    page.evaluate("() => { const r = document.getElementById('dayPick'); r.value = r.max; r.dispatchEvent(new Event('input', {bubbles: true})); }")
    page.click(f"#dayResult button:has-text('Load {next_one}')")
    expect(page.locator("#incoming")).to_have_value("b")


def test_the_date_of_service_picks_the_table_on_the_first_screen(page):
    sign_in(page, page.url_base, "ann")
    view(page, "claim")
    expect(page.locator("#dayQuarters .quarter").first).to_contain_text("2026Q3")
    page.fill("#dayCode", "Z4001")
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


def test_the_map_shows_the_limits_of_the_source_table_for_every_code(page):
    """Checked against sample_mue.csv itself: a code without a published limit has no denied square."""
    with (HERE / "sample_mue.csv").open() as f:
        limits = {(r["code"], r["quarter"]): int(r["value"]) for r in csv.DictReader(f) if r["table"] == "PRA"}
    codes = sorted({c for c, _ in limits if c.startswith("Z40")})
    assert len(codes) == 7
    sign_in(page, page.url_base, "ann")
    view(page, "claim")
    offered = page.eval_on_selector_all("#dayCodes option", "o => o.map(x => x.value)")
    assert offered == codes
    for code in codes:
        page.fill("#dayCode", code)
        for q in ("2026Q3", "2026Q4", "2027Q1"):
            block = page.locator(f"#dayQuarters [data-code='{code}'][data-q='{q}']")
            expect(block).to_have_attribute("data-pays", str(min(6, limits.get((code, q), 6))))
    page.fill("#dayCode", "Z4006"); page.fill("#dayUnits", "6")                  # nothing published for 2026Q3, 5 from 2026Q4
    page.evaluate("() => { const r = document.getElementById('dayPick'); r.value = 10; r.dispatchEvent(new Event('input', {bubbles: true})); }")
    expect(page.locator("#dayResult .outcome")).to_have_text("PAY")
    assert "within the limit" not in page.inner_text("#dayResult")               # there is no limit to be within


def test_with_real_tables_the_map_starts_from_a_code_that_was_really_sent(page):
    """The made-up codes are not in the CMS tables: they are neither offered nor picked there."""
    sign_in(page, page.url_base, "zed")
    view(page, "claim")
    tab(page, "claims")
    page.click("#asText summary")
    page.fill("#claimText", "r1,1,realmode,p,2027-02-01,practitioner,Z1003,,1")
    assert "Decided 1" in click(page, "#sendClaims")
    def real(route):
        answer = route.fetch()
        route.fulfill(response=answer, json={**answer.json(), "synthetic": False})
    page.route("**/releases", real)
    page.evaluate("history.replaceState(null, '', '/ui/')")
    page.reload()
    view(page, "claim")
    page.wait_for_selector("#day:not([hidden])")
    expect(page.locator("#dayCode")).to_have_value("Z1003")
    expect(page.locator("#dayQuarters [data-q='2027Q1']")).to_have_attribute("data-pays", "5")
    assert page.locator("#dayCodes option").count() == 0


def test_a_half_typed_code_asks_nothing(page):
    sign_in(page, page.url_base, "ann")
    view(page, "claim")
    page.locator("#dayResult .outcome").wait_for()
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/challenge" in r.url else None)
    page.fill("#dayCode", "Z40")
    page.wait_for_timeout(300)
    assert not asked and page.locator("#dayResult .outcome").count() == 0


def test_the_claim_on_the_sign_in_page_is_true(page):
    """The sample claim there shows two dates and two stamps: both are checked against the source table."""
    with (HERE / "sample_mue.csv").open() as f:
        limit = {r["quarter"]: int(r["value"]) for r in csv.DictReader(f) if (r["table"], r["code"]) == ("PRA", "Z4005")}
    page.goto(page.url_base + "/")
    shown = page.evaluate("ART")
    assert len(shown) == 2 and {a["stamp"] for a in shown} == {"PAY", "DENY"}
    for a in shown:
        month, _, year = a["date"].split("/")
        assert a["quarter"] == f"{year}Q{(int(month) + 2) // 3}" and a["limit"] == limit[a["quarter"]]
        assert a["stamp"] == ("DENY" if 3 > a["limit"] else "PAY")


def test_the_overview_says_which_real_tables_were_run_and_which_are_missing(page):
    sign_in(page, page.url_base, "ann")
    view(page, "speed")
    cells = page.locator("#dataTable td[data-table]")
    expect(cells).to_have_count(10)                                              # five tables, two quarters
    expect(page.locator("#dataTable td.gap")).to_have_count(4)
    expect(page.locator("#dataTable")).to_contain_text("2,641,856")
    expect(page.locator("#dataNote")).to_contain_text("made-up tables")          # what this server itself decides on


def test_dragging_the_date_never_shows_an_answer_for_another_date(page):
    sign_in(page, page.url_base, "ann")
    view(page, "claim")
    expect(page.locator("#dayResult .outcome")).to_have_count(1)
    stale = page.evaluate("""async () => { const r = document.getElementById('dayPick'), out = document.getElementById('dayResult'); let stale = 0;
        for (let i = 0; i < 40; i++) { r.value = i * 5; r.dispatchEvent(new Event('input', {bubbles: true}));
            for (let k = 0; k < 5; k++) { if (out.querySelector('.outcome')) { if (!out.dataset.key.startsWith(r.getAttribute('aria-valuetext') + ' ')) stale++; } await new Promise(f => setTimeout(f, 10)); } }
        return stale; }""")
    assert stale == 0
    expect(page.locator("#dayResult .outcome")).to_have_count(1)


def test_the_speed_chart_shows_every_run_against_the_limit(page):
    sign_in(page, page.url_base, "ann")
    view(page, "speed")
    expect(page.locator("#speed .run")).to_have_count(4)
    real = json.loads((HERE / "bench_real_results.json").read_text())
    assert float(page.get_attribute("#gauge", "data-s")) == max(real[k]["end_to_end_s"]["worst"] for k in ("cold", "warm"))   # the dial starts on the real tables
    api = json.loads((HERE / "bench_api_results.json").read_text())["total_s"]
    page.click("#speed .run >> nth=3")
    assert float(page.get_attribute("#gauge", "data-s")) == api
    assert ("over the 60 s limit" in page.inner_text("#gaugeText")) is (api > 60) and "about 1 times" not in page.inner_text("#gaugeText")
    expect(page.locator("#speed .run.over")).to_have_count(sum(float(r.get_attribute("data-s")) > 60 for r in page.locator("#speed .run").all()))


@pytest.mark.parametrize("seconds, says", [(75.94, "over the 60 s limit"), (47.3, "under the 60 s limit"), (20.0, "about 3 times faster than the 60 s limit")])
def test_a_run_is_called_over_or_under_the_limit_by_its_number(page, seconds, says):
    """The saved runs may all be under the limit, so the web API run is given a time here."""
    def changed(route):
        reply = route.fetch()
        card = reply.json()
        card["speed"]["runs"][3]["seconds"] = seconds
        route.fulfill(response=reply, json=card)
    page.route("**/scorecard", changed)
    sign_in(page, page.url_base, "ann")
    view(page, "speed")
    page.click("#speed .run >> nth=3")
    assert float(page.get_attribute("#gauge", "data-s")) == seconds and page.inner_text("#gaugeText").endswith(says)
    over = page.locator("#speed .run.over")
    expect(over).to_have_count(1 if seconds > 60 else 0)
    assert seconds <= 60 or "over the 60 s limit" in over.inner_text()


def test_claim_lines_are_edited_in_a_grid_and_the_text_follows(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.click("#asText summary")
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
    expect(page.locator("#rdActions button.primary")).to_have_text("Run generated tests")   # the next step stands out
    page.click("#rdActions button.primary")
    expect(page.locator("#rdSteps li.done")).to_have_count(1)
    expect(page.locator("#rdActions button.primary")).to_have_text("Simulate…")
    assert "Passed" in page.inner_text("#rdResult")                              # and its result stays on screen
    # editing starts from the saved version and makes a new one
    page.click("#editRule")
    assert page.input_value("#f_min_units") == "2"
    page.fill("#f_min_units", "5")
    assert "version 2" in click(page, "#saveDraft")


def test_a_slow_server_never_overwrites_what_was_typed_after_edit(page):
    """Typing starts right after Edit is pressed; a late answer must not put the old value back."""
    sign_in(page, page.url_base, "ann")
    tab(page, "rules")
    page.click("#blankRule")
    page.fill("#f_rule_id", "FORM-8"); page.fill("#f_codes", "Z4001"); page.fill("#f_min_units", "2")
    page.select_option("#f_action", "DENY"); page.fill("#f_citation", "policy 8")
    assert "Saved FORM-8 version 1" in click(page, "#saveDraft")
    expect(page.locator("#rdName")).to_have_text("FORM-8")
    expect(page.locator("#editRule")).to_be_enabled()
    held = []
    page.route("**/rules/FORM-8", held.append)                                   # the server is slow from here on
    page.click("#editRule")
    page.fill("#f_min_units", "5")
    page.wait_for_timeout(200)
    for route in held:
        route.continue_()
    page.unroute("**/rules/FORM-8")
    page.wait_for_timeout(300)
    assert page.input_value("#f_min_units") == "5" and '"min_units": 5' in page.input_value("#draftJson")
    assert "Saved FORM-8 version 2" in click(page, "#saveDraft")


def test_the_trace_names_the_rule_the_table_version_and_the_reason(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.click("#examples button >> nth=0")
    assert "Decided" in click(page, "#sendClaims")
    page.click("#lineTable tbody tr:has-text('MUE-PRA-Z4001')")
    edit = page.locator("#traceBody .edit").first
    expect(edit).to_contain_text("MUE-PRA-Z4001")
    assert re.search(r"2027Q1 release \d", edit.inner_text()) and "exceed the MUE limit" in edit.inner_text()


def test_the_claim_is_dragged_across_dates_and_units(page):
    """The map is drawn from the engines' own answers; dragging the claim changes its date and its units."""
    sign_in(page, page.url_base, "ann")
    view(page, "claim")
    page.fill("#dayCode", "Z4001")
    first = page.locator("#dayQuarters [data-q='2026Q3']")
    expect(first).to_have_attribute("data-pays", "2")                            # up to 2 units pay in the made-up table
    page.locator("#dayResult .outcome").wait_for()
    page.locator("#dayMap").scroll_into_view_if_needed()
    area, mark = page.locator("#dayMap").bounding_box(), page.locator("#dayClaim").bounding_box()
    rows = int(page.get_attribute("#dayMap", "data-rows"))
    page.mouse.move(mark["x"] + mark["width"] / 2, mark["y"] + mark["height"] / 2)
    page.mouse.down()
    def drop(share, units):
        page.mouse.move(area["x"] + area["width"] * share, area["y"] + area["height"] * (1 - (units - .5) / rows), steps=6)
    drop(.1, 1)
    expect(page.locator("#dayUnits")).to_have_value("1")
    expect(page.locator("#dayResult .outcome")).to_have_text("PAY")
    assert page.get_attribute("#dayPick", "aria-valuetext").startswith(("2026-07", "2026-08"))
    drop(.1, 5)
    expect(page.locator("#dayUnits")).to_have_value("5")
    expect(page.locator("#dayResult .outcome")).to_have_text("DENY")
    page.mouse.up()
    page.mouse.move(area["x"] + area["width"] * .5, area["y"] + 5)               # let go: moving on changes nothing
    expect(page.locator("#dayUnits")).to_have_value("5")
    page.focus("#dayPick"); page.keyboard.press("ArrowUp")                       # and it all works from the keyboard
    expect(page.locator("#dayUnits")).to_have_value("6")
    before = page.get_attribute("#dayPick", "aria-valuetext")
    page.keyboard.press("ArrowRight")
    assert page.get_attribute("#dayPick", "aria-valuetext") > before
    page.click("#unitsLess")
    expect(page.locator("#dayUnits")).to_have_value("5")


def test_lines_are_decided_while_they_are_typed_and_nothing_is_stored(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    count = "fetch('/health').then(r => r.json()).then(r => r.lines_received)"
    before = page.evaluate(count)
    page.click("#examples button >> nth=0")
    row = page.locator("#claimGrid tbody tr").first
    expect(row.locator(".outcome")).to_have_text("DENY")
    row.locator("[data-f=units]").fill("1")
    expect(row.locator(".outcome")).to_have_text("PAY")
    row.locator("[data-f=dos]").evaluate("e => { e.value = ''; e.dispatchEvent(new Event('input', {bubbles: true})); }")
    expect(row.locator(".outcome")).to_have_text("QUARANTINED")                  # half-typed lines are no error
    assert page.evaluate(count) == before


def test_a_late_preview_never_lands_on_changed_lines(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.click("#examples button >> nth=0")
    row = page.locator("#claimGrid tbody tr").first
    expect(row.locator(".outcome")).to_have_text("DENY")
    held = []
    page.route("**/challenge", held.append)
    row.locator("[data-f=units]").fill("1")
    expect(row.locator(".outcome")).to_have_count(0)                             # the old answer goes at once
    page.wait_for_timeout(400)
    row.locator("[data-f=units]").fill("8")
    page.wait_for_timeout(400)
    assert len(held) == 2
    held[1].continue_(); expect(row.locator(".outcome")).to_have_text("DENY")
    held[0].continue_(); page.wait_for_timeout(300)
    expect(row.locator(".outcome")).to_have_text("DENY")
    page.unroute("**/challenge")


def test_the_recorded_runs_replay_at_their_real_speed(page):
    sign_in(page, page.url_base, "ann")
    view(page, "speed")
    expect(page.locator("#speed .run")).to_have_count(4)
    full = page.eval_on_selector_all("#speed .bar", "b => b.map(x => x.style.width)")
    page.click("#race")
    page.wait_for_timeout(2500)
    done = page.eval_on_selector_all("#speed .run", "r => r.map(x => x.classList.contains('going'))")
    assert done == [False, True, True, True]                                     # 1.62 s is over, 4.09 s and more are not
    assert "recorded" in page.inner_text("#raceNote")
    page.click("#race")                                                          # stop: the full bars are back
    assert page.eval_on_selector_all("#speed .bar", "b => b.map(x => x.style.width)") == full


def test_the_quick_menu_opens_screens_and_lines_from_the_keyboard(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims")
    page.click("#examples button >> nth=0")
    assert "Decided" in click(page, "#sendClaims")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#menu[open]")
    page.keyboard.type("proof"); page.keyboard.press("Enter")
    page.wait_for_selector("#proof:not([hidden])")
    expect(page.locator("#menu")).to_be_hidden()
    page.keyboard.press("Control+k"); page.keyboard.type("1"); page.keyboard.press("Enter")
    page.wait_for_selector("#claims:not([hidden]) #trace:not([hidden])")
    expect(page.locator("#traceSeq")).to_have_text("1")
    page.keyboard.press("Control+k"); page.keyboard.press("Escape")
    expect(page.locator("#menu")).to_be_hidden()


def test_back_and_reload_keep_the_screen(page):
    sign_in(page, page.url_base, "zed")
    tab(page, "claims"); tab(page, "proof")
    page.go_back()
    page.wait_for_selector("#claims:not([hidden])")
    page.reload()
    page.wait_for_selector("#claims:not([hidden])")
    assert page.is_hidden("#command")
    expect(page.locator("#claimGrid .outcome").first).to_be_visible()
    page.fill("#claimGrid [data-f=units]", "2")                                  # a preview is waiting when signing out
    sign_out(page)
    page.go_back()                                                               # signed out: no screen opens
    page.wait_for_timeout(200)
    assert page.is_visible("#login") and page.is_hidden("#claims") and page.is_hidden("#proof")


@pytest.mark.parametrize("width", [390, 1280])
def test_no_screen_scrolls_sideways(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    sign_in(page, page.url_base, "zed")
    for name in ("command", "claims", "rules", "sim", "releases", "evidence", "proof", "demo"):
        tab(page, name)
        page.wait_for_timeout(150)
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, name


def test_the_overview_opens_on_live_charts_with_the_numbers_the_service_measured(page):
    sign_in(page, page.url_base, "zed")
    expect(page.locator("#view-live")).to_be_visible()
    expect(page.locator("#view-live .chart svg")).to_have_count(4)
    expect(page.locator("#endpointTable tbody")).to_contain_text("Overview numbers")
    for name in ("claim", "speed", "score", "live"):
        view(page, name)
        assert page.locator(".view:visible").count() == 1 and page.get_attribute(f"#views [data-view={name}]", "aria-selected") == "true"
    page.locator("#chTime").scroll_into_view_if_needed()
    page.evaluate("clearTimeout(liveTimer)")                                     # hold the charts still while one point is read
    page.wait_for_timeout(300)
    seen = page.evaluate("""() => { const s = live.seconds.filter((x) => x.p50_ms !== null).pop();
        return { t: s.t, says: [ms(s.p50_ms), ms(s.p95_ms)], x: CHARTS[0].point.x(s.t) }; }""")
    box = page.locator("#chTime .plot").bounding_box()
    page.mouse.move(box["x"] + seen["x"], box["y"] + 60)
    expect(page.locator("#chTime .tip")).to_have_attribute("data-t", str(seen["t"]))
    assert "Z4005" in page.inner_text("[data-view=claim]")                       # the figure on top says which claim it is about
    assert all(text in page.inner_text("#chTime .tip") for text in seen["says"])   # the tip says what was measured, not a drawn value
    assert page.locator(".tip:visible").count() == 4                             # one second, read across all four charts
    page.mouse.move(5, 5)
    assert page.evaluate("live.window_s") == 60                                  # the last minute first, five minutes on request
    page.click("#range [data-s='300']")
    expect(page.locator("#chTime svg")).to_contain_text("5 min ago")
    assert page.get_attribute("#range [data-s='300']", "aria-pressed") == "true"
    page.click("#asNumbers summary")
    expect(page.locator("#secondTable tbody tr").first).to_be_visible()          # the same numbers without a mouse


def test_the_short_test_run_fills_the_charts_and_counts_every_answer(page):
    sign_in(page, page.url_base, "zed")
    lines = "fetch('/health').then(r => r.json()).then(r => r.lines_received)"
    before = page.evaluate(lines)
    page.click("#testLoad")
    expect(page.locator("#loadNote")).to_contain_text("decided and stored")
    page.wait_for_timeout(1500)
    page.click("#testLoad")                                                      # the same button stops it
    expect(page.locator("#loadNote")).to_contain_text("Test finished")
    sent, answered = page.evaluate("document.getElementById('loadNote').textContent.match(/[\\d,]+(?= made-up lines sent| answered)/g).map(x => Number(x.replaceAll(',', '')))")
    assert sent == answered == page.evaluate(lines) - before > 0
    assert page.evaluate("call('GET', '/metrics').then(r => r.totals.lines)") >= sent


@pytest.mark.parametrize("width", [390, 1280])
def test_no_text_is_oversized_or_too_small_to_read(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(page.url_base + "/")
    sizes = """() => { const found = {}; const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (walk.nextNode()) { const e = walk.currentNode.parentElement; if (walk.currentNode.textContent.trim() && e.getClientRects().length) found[parseFloat(getComputedStyle(e).fontSize)] = e.outerHTML.slice(0, 90); }
        return found; }"""
    def check(where):
        found = {float(k): v for k, v in page.evaluate(sizes).items()}
        assert max(found) <= 28 and min(found) >= 12, (where, found[max(found)], found[min(found)])
    check("sign in")
    sign_in(page, page.url_base, "zed")
    for name in ("live", "claim", "speed", "score"):
        view(page, name)
        page.wait_for_timeout(200)
        check(name)
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, name
    for name in ("claims", "rules", "sim", "releases", "evidence", "proof", "demo"):
        tab(page, name)
        page.wait_for_timeout(200)
        check(name)
