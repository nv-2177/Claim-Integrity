"""Builds test set B (20 PTP + 20 MUE cases) from real CMS files, locally.

Reads  $NCCI_DATA_DIR/<quarter>/{ptp_pra,ptp_oph}/*.txt   (tab-delimited, as published)
       $NCCI_DATA_DIR/<quarter>/{mue_pra,mue_oph,mue_dme}/*.csv
Writes $NCCI_DATA_DIR/set_b_cases.csv with file and row number for hand verification.

Prints counts only: never codes or rows. Expected outcomes are derived from the single
source row by the statements below, without using either engine.
"""
from __future__ import annotations

import csv
import os
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from ingest import OPEN_END, read_mue_file, read_ptp_file

SEED = 20261222
SOURCES = {"PRA": "practitioner", "OPH": "outpatient", "DME": "dme"}
PTP_SECTION = "NCCI Policy Manual Ch. I, Section E (modifiers, indicators)"
MUE_SECTION = "NCCI Policy Manual Ch. I, Section V (MUEs)"
FIELDS = ["case_id", "set", "title", "decisions", "line_no", "claim_id", "line_id",
          "beneficiary", "provider", "dos", "source", "code", "modifiers", "units",
          "expected_disposition", "expected_edits", "expected_reason", "author",
          "reviewer", "source_file", "row_number", "manual_section"]


def ymd(value: int) -> date | None:
    return None if value == OPEN_END else date(value // 10000, value // 100 % 100, value % 100)


def read_ptp(path: Path):
    """Yield (row_number, column_one, column_two, effective, deletion, indicator)."""
    frame, _ = read_ptp_file(path)
    for row, c1, c2, effective, deletion, indicator in frame.iter_rows():
        yield row, c1, c2, ymd(effective), ymd(deletion), indicator


def distinct_ignored(code: str, dos: date) -> bool:
    """D-52 (Transmittal 12601): 59, XE, XP, XS, XU are ignored on 77427, 92012-92014 and 99201-99499 from 2024-06-04."""
    return dos >= date(2024, 6, 4) and (code == "77427" or (
        code.isdigit() and (92012 <= int(code) <= 92014 or 99201 <= int(code) <= 99499)))


def quarter_start(quarter: str) -> date:
    return date(int(quarter[:4]), 3 * int(quarter[5]) - 2, 1)


def quarter_end(quarter: str) -> date:
    start = quarter_start(quarter)
    return date(start.year + (start.month == 10), start.month % 12 + 3 if start.month < 10 else 1, 1) - timedelta(1)


def sample(rng: random.Random, items: list, n: int) -> list:
    return rng.sample(items, min(n, len(items)))


def build(root: Path) -> list[dict]:
    rng = random.Random(SEED)
    quarters = sorted(p.name for p in root.iterdir() if re.fullmatch(r"\d{4}Q[1-4]", p.name))
    if not quarters:
        raise SystemExit("no quarter folders such as 2027Q1 found in NCCI_DATA_DIR")
    zero_limit: set[tuple[str, str, str]] = set()
    mue_pool: dict[int, list] = {1: [], 2: [], 3: []}
    ptp_pool: dict[str, list] = {"ind0": [], "ind1": [], "ind9": [], "deleted": []}
    def held(q: str, table: str) -> bool:
        """The tables a source needs for this quarter are all there (D-20): PTP and MUE, or MUE only for DME."""
        has = lambda kind: any((root / q / f"{kind}_{table.lower()}").glob("*.csv" if kind == "mue" else "*.txt"))
        return has("mue") and (table == "DME" or has("ptp"))

    for q in quarters:
        for table in SOURCES:
            if not held(q, table):
                continue
            for path in sorted((root / q / f"mue_{table.lower()}").glob("*.csv")):
                for number, code, value, mai in read_mue_file(path)[0]:
                    if value == 0:
                        zero_limit.add((q, table, code))
                    mue_pool[mai].append((q, table, path, number, code, value, mai))
        for table in ("PRA", "OPH"):
            if not held(q, table):
                continue
            for path in sorted((root / q / f"ptp_{table.lower()}").glob("*.txt")):
                picks: dict[str, list] = {k: [] for k in ptp_pool}
                seen: dict[str, int] = {k: 0 for k in ptp_pool}
                for number, c1, c2, eff, dele, ind in read_ptp(path):
                    if ind == 9:
                        kind = "ind9"
                    elif dele is not None:
                        # the date must stay in this table's own quarter: a case is judged by one row
                        if not quarter_start(q) <= dele <= quarter_end(q) or dele <= eff:
                            continue
                        kind = "deleted"
                    elif eff <= quarter_start(q):
                        kind = f"ind{ind}"
                    else:
                        continue
                    # reservoir sample so huge files are never held in memory
                    seen[kind] += 1
                    item = (q, table, path, number, c1, c2, eff, dele, ind)
                    if len(picks[kind]) < 50:
                        picks[kind].append(item)
                    elif (slot := rng.randrange(seen[kind])) < 50:
                        picks[kind][slot] = item
                for kind, rows in picks.items():
                    ptp_pool[kind] += rows

    out: list[dict] = []
    count = 0

    def add(title, q, table, path, number, section, lines):
        nonlocal count
        count += 1
        cid = f"B{count:03d}"
        for n, (code, mods, units, dos, disposition, edits) in enumerate(lines, 1):
            out.append(dict(
                case_id=cid, set="B", title=title, decisions="", line_no=n, claim_id=f"{cid}-C1",
                line_id=n, beneficiary="B1", provider="P1", dos=dos.isoformat(),
                source=SOURCES[table], code=code, modifiers=mods, units=units,
                expected_disposition=disposition, expected_edits=edits, expected_reason="",
                author="script", reviewer="", source_file=f"{q}/{path.parent.name}/{path.name}",
                row_number=number, manual_section=section))

    for kind, wanted in (("ind0", 6), ("ind1", 8), ("deleted", 4), ("ind9", 2)):
        rows = [r for r in ptp_pool[kind]
                if not {(r[0], r[1], r[4]), (r[0], r[1], r[5])} & zero_limit]
        for i, (q, table, path, number, c1, c2, eff, dele, ind) in enumerate(sample(rng, rows, wanted)):
            rule = f"PTP-{table}-{c1}-{c2}@{q}.r1"
            mods, dos, result, edits = "", quarter_start(q), "DENY", f"PTP:{rule}"
            title = f"indicator {ind}, no modifier"
            if kind == "ind0" and i % 2:
                mods, title = "59", "indicator 0 with 59"
            elif kind == "ind1" and i % 2:
                mods, title, result, edits = "59", "indicator 1 with 59", "PAY", f"BYPASS:{rule}"
                if distinct_ignored(c2, dos):  # D-52: 59 means nothing on these codes
                    title, result, edits = "indicator 1 with 59 on a code where it is ignored", "DENY", f"PTP:{rule}"
            elif kind == "deleted":
                dos, title = dele, "on deletion date"
                if i % 2:
                    dos, title, result, edits = dele + timedelta(1), "day after deletion", "PAY", ""
                    if dos > quarter_end(q):  # the next quarter's table would decide it
                        dos, title, result, edits = dele, "on deletion date", "DENY", f"PTP:{rule}"
            elif kind == "ind9":
                title, result, edits = "indicator 9", "PAY", ""
            use_q = f"{dos.year}Q{(dos.month - 1) // 3 + 1}"
            if use_q != q:
                if use_q not in quarters:
                    continue
                edits = edits.replace(f"@{q}", f"@{use_q}")
            add(title, q, table, path, number, PTP_SECTION,
                [(c1, "", 1, dos, "PAY", ""), (c2, mods, 1, dos, result, edits)])

    for mai, wanted in ((1, 7), (2, 7), (3, 6)):
        rows = [r for r in mue_pool[mai] if r[5] < 99999]
        for i, (q, table, path, number, code, value, _) in enumerate(sample(rng, rows, wanted)):
            over = bool(i % 2) or value == 0
            units = value + 1 if over else value
            edits = f"MUE:MUE-{table}-{code}@{q}.r1" if over else ""
            result, dos = "DENY" if over else "PAY", quarter_start(q)
            parts = [units]
            if mai != 1 and units > 1:
                parts = [units - 1, 1]
            add(f"MAI {mai}, {'over' if over else 'at'} limit", q, table, path, number, MUE_SECTION,
                [(code, "", u, dos, result, edits) for u in parts])
    return out


def main() -> None:
    root = os.environ.get("NCCI_DATA_DIR")
    if not root or not Path(root).is_dir():
        raise SystemExit("set NCCI_DATA_DIR to the folder holding the CMS files")
    if Path(__file__).resolve().parent in Path(root).resolve().parents:
        raise SystemExit("NCCI_DATA_DIR must be outside the repository")
    rows = build(Path(root))
    target = Path(root) / "set_b_cases.csv"
    if target.exists():
        raise SystemExit("set_b_cases.csv exists and may hold your review; move it first")
    with target.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    ids = {r["case_id"]: r["manual_section"] for r in rows}
    ptp = sum(s == PTP_SECTION for s in ids.values())
    print(f"wrote {target}: {ptp} PTP cases, {len(ids) - ptp} MUE cases")
    if ptp < 20 or len(ids) - ptp < 20:
        sys.exit("fewer than 20 of each: check that all files are present")


if __name__ == "__main__":
    main()
