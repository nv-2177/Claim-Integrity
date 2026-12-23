"""PS3.txt, line by line. Each test names the PS3 sentence it checks. PS3.txt itself is not tracked,
so the sentences are quoted here."""
import csv
import re
import subprocess
from pathlib import Path

import pytest

from test_fixes import row, sample, store  # noqa: F401  (fixtures)
from test_proof import PASSWORD, api, send  # noqa: F401

HERE = Path(__file__).parent
FILES = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True, cwd=HERE).stdout.split("\0")[:-1]  # -z: a folder name may hold a space
TEXT = [f for f in FILES if f.endswith((".py", ".md", ".csv", ".js", ".html", ".css", ".yml", ".txt", ".json", ".sh", ".toml"))]


# "modifiers (such as 59, XE, XS, XP, XU or 25), depending on the edit's modifier indicator"
@pytest.mark.parametrize("mod", ["59", "XE", "XS", "XP", "XU"])
def test_each_ps3_modifier_bypasses_an_indicator_1_edit_and_not_an_indicator_0_edit(api, mod):
    one = send(api, row("Z1003", "1", ben="m1", line_id="1"), row("Z1004", "1", ben="m1", line_id="2", mods=mod))
    zero = send(api, row("Z1001", "1", ben="m0", line_id="1"), row("Z1002", "1", ben="m0", line_id="2", mods=mod))
    assert [r["disposition"] for r in one["results"]] == ["PAY", "PAY"]
    assert [r["disposition"] for r in zero["results"]] == ["PAY", "DENY"]


def test_modifier_25_bypasses_only_on_the_evaluation_and_management_line(api):
    on_em = send(api, row("Z1018", "1", ben="e1", line_id="1"), row("Y2001", "1", ben="e1", line_id="2", mods="25"))
    off_em = send(api, row("Z1018", "1", ben="e2", line_id="1", mods="25"), row("Y2001", "1", ben="e2", line_id="2"))
    assert [r["disposition"] for r in on_em["results"]] == ["PAY", "PAY"]
    assert "DENY" in [r["disposition"] for r in off_em["results"]]


# "returns the edits that fire on each line, with the rule ID and the table version used"
def test_every_edit_carries_a_rule_id_a_quarter_and_a_release(api):
    out = send(api, row("Z1001", "1", ben="r1", line_id="1"), row("Z1002", "1", ben="r1", line_id="2"), row("Z4001", "9", ben="r2"))
    edits = [e for r in out["results"] for e in r["edits"]]
    assert {e["kind"] for e in edits} >= {"PTP", "MUE"}
    assert all(e["rule_id"] and re.fullmatch(r"\d{4}Q[1-4]", e["quarter"]) and e["release"] >= 1 for e in edits)


# "the version that applies depends on the claim's date of service, not the date it's processed"
def test_the_quarter_comes_from_the_date_of_service(api):
    a = send(api, row("Z4001", "9", ben="q1", dos="2026-08-01"))["results"][0]["edits"][0]["quarter"]
    b = send(api, row("Z4001", "9", ben="q2", dos="2027-02-01"))["results"][0]["edits"][0]["quarter"]
    assert (a, b) == ("2026Q3", "2027Q1")


# "respect each MUE's adjudication indicator ... per claim line or per day of service"
def test_mue_indicator_1_judges_each_line_and_indicator_2_the_day(api):
    per_line = send(api, row("Z4001", "2", ben="u1", line_id="1"), row("Z4001", "2", ben="u1", line_id="2"))
    per_day = send(api, row("Z4002", "2", ben="u2", line_id="1"), row("Z4002", "2", ben="u2", line_id="2"))
    assert [r["disposition"] for r in per_line["results"]] == ["PAY", "PAY"]
    assert "DENY" in [r["disposition"] for r in per_day["results"]]


# "Teams ... must document both" (date mapping and synthetic fields)
def test_the_date_mapping_and_synthetic_fields_are_documented():
    data = (HERE / "DATA.md").read_text()
    assert "D-30" in data and "D-31" in data and "synthetic_fields" in data


# "AI use ... State which models or AI tools were used, and where"
def test_ai_use_is_disclosed():
    assert "claude" in (HERE / "AI_USE.md").read_text().lower()


# "Public data only ... No real patient data (PHI)": nothing that looks like an identifier is tracked
def test_no_tracked_file_holds_an_ssn_phone_number_or_email_address():
    bad = []
    for f in TEXT:
        text = (HERE / f).read_text(errors="ignore")
        for pattern in (r"\b\d{3}-\d{2}-\d{4}\b", r"\(?\b\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b", r"[\w.+-]+@[\w-]+\.[a-z]{2,}"):
            for m in re.finditer(pattern, text):
                if "@types/" not in m.group(0):
                    bad.append((f, m.group(0)))
    assert not bad, bad[:5]


# "no paid or licensed datasets" / "No CMS data": every code in the repo's data files is made up
def test_every_code_in_the_data_files_is_made_up():
    allowed = re.compile(r"^[YZ]\d{4}$")
    for name, columns in (("sample_ptp.csv", ("column_one", "column_two")), ("sample_mue.csv", ("code",)), ("gold_cases.csv", ("code",))):
        for r in csv.DictReader(open(HERE / name)):
            for c in columns:
                value = r[c].strip().upper()
                real_shape = re.fullmatch(r"\d{5}|[A-Z]\d{4}", value)
                assert not real_shape or allowed.match(value), (name, c, value)


def test_no_cms_or_spreadsheet_files_are_tracked():
    assert not [f for f in FILES if f.lower().endswith((".xlsx", ".xls", ".zip", ".dta", ".sas7bdat")) or f.startswith(("precept-data", ".local"))]


# "Anonymize real hospital names": no proper-named facility appears anywhere in tracked text
def test_no_hospital_or_facility_name_is_tracked():
    pattern = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)* (?:General |Memorial |Regional |Community |University )?"
                         r"(?:Hospital|Medical Center|Health System|Healthcare|Clinic)\b")
    hits = []
    for f in TEXT:
        if f == "test_ps3.py":
            continue
        for m in pattern.finditer((HERE / f).read_text(errors="ignore")):
            hits.append((f, m.group(0)))
    assert not hits, hits[:5]


# "No CPT descriptions": the repo holds codes, never descriptors of what a code means
def test_no_code_descriptor_text_is_tracked():
    descriptors = re.compile(r"\b(?:\d{5}|[A-Z]\d{4})\b[^\n]{0,30}\b(?:biopsy|excision|laceration|arthroscopy|anesthesia for|injection of|repair of|removal of|office visit)\b", re.I)
    hits = [(f, m.group(0)) for f in TEXT if f != "test_ps3.py" for m in descriptors.finditer((HERE / f).read_text(errors="ignore"))]
    assert not hits, hits[:5]


# "Findings about real payers or hospitals are leads for review, not accusations"
def test_results_certificates_and_the_page_say_a_finding_is_a_lead(api):
    out = send(api, row("Z4001", "9", ben="n1"))
    assert "lead for review, not an accusation" in out["notice"]
    assert "lead for review, not an accusation" in (HERE / "ui" / "index.html").read_text()
    assert "never accusations" in (HERE / "LIMITATIONS.md").read_text()
