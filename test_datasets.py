"""DATASETS.md: the manifest script hashes files without ever showing their rows, and the page
is linked, honest about what is missing, and backed by DATA.md for every row count."""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import datasets_manifest as dm

HERE = Path(__file__).parent
SECRET = "ROWTEXT-Q9Z9Z9-must-never-be-printed"


def make(root: Path, rel: str, body: str = SECRET) -> bytes:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (body + "\n").encode()
    path.write_bytes(data)
    return data


def test_hash_size_and_kind_of_each_known_file_and_nothing_else(tmp_path):
    ptp = make(tmp_path, "a/2027-Q1/ccipra-v330r0-f1_0/ccipra-v330r0-f1.TXT", "ptp " + SECRET)
    mue = make(tmp_path, "m/MCR_MUE_PractitionerServices_Eff_01-01-2027_R1.csv", "mue " + SECRET)
    car = make(tmp_path, "DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv", "car " + SECRET)
    make(tmp_path, "a/2027-Q1/ccipra-v330r0-f1_0/ccipra-v330r0-f1.xlsx")   # twin, never read
    make(tmp_path, "DE1_0_2008_to_2010_Prescription_Drug_Events_Sample_1.csv")  # not used
    rows = dm.scan(tmp_path)
    assert {r.name for r in rows} == {"ccipra-v330r0-f1.TXT", "MCR_MUE_PractitionerServices_Eff_01-01-2027_R1.csv", "DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv"}
    by = {r.name: r for r in rows}
    assert by["ccipra-v330r0-f1.TXT"].sha256 == hashlib.sha256(ptp).hexdigest()
    assert by["ccipra-v330r0-f1.TXT"].size == len(ptp)
    assert by["ccipra-v330r0-f1.TXT"].where == "2027Q1 PTP PRA part 1"
    assert by["MCR_MUE_PractitionerServices_Eff_01-01-2027_R1.csv"].where == "2027Q1 MUE PRA"
    assert by["MCR_MUE_PractitionerServices_Eff_01-01-2027_R1.csv"].sha256 == hashlib.sha256(mue).hexdigest()
    assert by["DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv"].where == "DE-SynPUF carrier sample 1A"
    assert by["DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv"].sha256 == hashlib.sha256(car).hexdigest()


def test_identical_copies_are_listed_once_with_their_count(tmp_path):
    make(tmp_path, "2026-Q4/ccipra-v323r0-f1/ccipra-v323r0-f1.TXT")
    make(tmp_path, "2026-Q4/ccipra-v323r0-f1 2/ccipra-v323r0-f1.TXT")
    make(tmp_path, "staged/2026Q4/ptp_pra/ccipra-v323r0-f1.txt")
    make(tmp_path, "2026-Q4/ccipra-v323r0-f2/ccipra-v323r0-f2.TXT", "other content")
    rows = dm.scan(tmp_path)
    assert [(r.where, r.copies) for r in rows] == [("2026Q4 PTP PRA part 1", 2), ("2026Q4 PTP PRA part 2", 0)]
    assert rows[0].folder == "2026-Q4/ccipra-v323r0-f1"
    assert "2 identical copies not listed" in dm.table(rows)


def test_output_holds_no_row_text(tmp_path):
    make(tmp_path, "2027-Q1/ccioph-v330r0-f2/ccioph-v330r0-f2.txt")
    out = tmp_path / "out.md"
    done = subprocess.run([sys.executable, "-I", str(HERE / "datasets_manifest.py"), str(tmp_path), "--write", str(out)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert SECRET not in done.stdout + done.stderr + out.read_text()
    assert "2027Q1 PTP OPH part 2" in out.read_text()


def test_write_replaces_only_the_marked_block(tmp_path):
    make(tmp_path, "2027-Q1/ccioph-v330r0-f2/ccioph-v330r0-f2.txt")
    page = tmp_path / "page.md"
    page.write_text("before\n<!-- manifest:start -->\nold\n<!-- manifest:end -->\nafter\n")
    dm.write(dm.scan(tmp_path), page)
    text = page.read_text()
    assert text.startswith("before\n") and text.endswith("after\n") and "old" not in text and "ccioph-v330r0-f2.txt" in text


def test_missing_folder_is_an_error_not_an_empty_table(tmp_path):
    done = subprocess.run([sys.executable, "-I", str(HERE / "datasets_manifest.py"), str(tmp_path / "nope")], capture_output=True, text=True)
    assert done.returncode != 0


# the page itself
PAGE = (HERE / "DATASETS.md").read_text() if (HERE / "DATASETS.md").exists() else ""


def test_page_exists_and_is_linked_from_readme():
    assert PAGE, "DATASETS.md is missing"
    assert "(DATASETS.md)" in (HERE / "README.md").read_text()


def test_page_has_download_pages_commands_and_missing_files():
    for needle in ["national-correct-coding-initiative-ncci-edits", "cms-2008-2010-data-entrepreneurs-synthetic-public-use-file-de-synpuf",
                   "python ingest.py", "NCCI_DATA_DIR", "python datasets_manifest.py", "python check.py", "python bench.py",
                   "Missing", "2026Q4", "outpatient"]:
        assert needle in PAGE, needle


def test_every_release_row_count_on_the_page_is_in_data_md():
    data = (HERE / "DATA.md").read_text()
    counts = re.findall(r"\b\d{1,3}(?:,\d{3})+\b|\b\d{4,}\b", PAGE.split("## Row counts")[1].split("##")[0])
    assert len(counts) >= 6
    for c in counts:
        assert c in data, c


def test_every_hash_row_on_the_page_has_a_64_hex_digest():
    block = PAGE.split("<!-- manifest:start -->")[1].split("<!-- manifest:end -->")[0]
    rows = [l for l in block.splitlines() if l.startswith("| ") and "---" not in l and "SHA-256" not in l]
    assert len(rows) >= 20
    assert all(re.search(r"\b[0-9a-f]{64}\b", l) for l in rows)


def test_no_cms_file_is_tracked():
    files = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True, cwd=HERE).stdout.split("\0")[:-1]
    bad = [f for f in files if re.search(r"(ccipra|ccioph|MCR_MUE|DE1_0_2008)", f, re.I)]
    assert bad == []
