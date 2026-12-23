"""Reference engine: slow and readable, written from DATA.md only.

It shares no matching or validation logic with engine.py (only the types in schemas.py),
so that agreement between the two means something.
"""
from __future__ import annotations

import copy
import re
from collections import defaultdict
from datetime import date

import numpy as np

from rules import matches
from schemas import ClaimLine, Disposition, EditHit, EditType, NotEvaluable, Quarantine, Result, TableType

ANATOMIC = {"E1", "E2", "E3", "E4", "FA", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9",
            "TA", "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9",
            "LT", "RT", "LC", "LD", "RC", "LM", "RI"}
EM_ONLY = {"24", "25", "27", "57"}
OTHER = {"58", "78", "79", "91", "59", "XE", "XP", "XS", "XU"}
LISTED = ANATOMIC | EM_ONLY | OTHER
TABLE_OF = {"practitioner": "PRA", "outpatient": "OPH", "dme": "DME"}


def _is_em(code: str, synthetic: bool = False) -> bool:
    if synthetic and code.startswith("Y"):
        return True
    return code.isdigit() and (99202 <= int(code) <= 99499 or 92002 <= int(code) <= 92014)


def _date(text: str) -> date | None:
    match = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})|([0-9]{4})([0-9]{2})([0-9]{2})", text)
    if not match:
        return None
    y, m, d = (int(g) for g in match.groups() if g is not None)
    try:
        return date(y, m, d)
    except ValueError:
        return None


class Tables:
    """The snapshot's arrays turned back into plain dictionaries."""

    def __init__(self, snapshot, rules=None):
        self.ptp, self.mue = {}, {}
        self.synthetic = snapshot.synthetic
        self.rules = list(snapshot.rules if rules is None else rules)
        for (quarter, table, kind), entry in snapshot.tables.items():
            c, release = entry["columns"], entry["release"]
            if kind == "mue":
                rows = {np.base_repr(code, 36).zfill(5): (value, mai) for code, value, mai in
                        zip(c["code"].tolist(), c["value"].tolist(), c["mai"].tolist())}
                self.mue[quarter, table] = (release, rows)
            else:
                rows = defaultdict(list)
                for key, start, end, ind in zip(c["key"].tolist(), c["effective"].tolist(),
                                                c["deletion"].tolist(), c["indicator"].tolist()):
                    rows[key].append((start, end, ind))
                self.ptp[quarter, table] = (release, rows)

    def has(self, quarter: str, table: str) -> bool:
        return (quarter, table) in self.mue and (table == "DME" or (quarter, table) in self.ptp)


def validate(line: ClaimLine, tables: Tables):
    """Return (reason, None) or (None, cleaned line) per D-20 and D-22."""
    text = {k: (getattr(line, k) or "").strip() for k in
            ("claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "units")}
    if not all(text.values()):
        return Quarantine.MISSING_FIELD, None
    source, code = text["source"].lower(), text["code"].upper()
    if source not in TABLE_OF:
        return Quarantine.BAD_SOURCE, None
    if not re.fullmatch(r"[0-9]{4}[0-9A-Za-z]|[A-Za-z][0-9]{4}", text["code"]):
        return Quarantine.BAD_CODE, None
    modifiers = {m.strip().upper() for m in line.modifiers if m.strip()}
    raw = [m.strip() for m in line.modifiers if m.strip()]
    if (len(modifiers) > 4 or not all(re.fullmatch(r"[0-9A-Z]{2}", m) for m in modifiers)
            or not all(re.fullmatch(r"[0-9A-Za-z]{2}", m) for m in raw)):
        return Quarantine.BAD_MODIFIER, None
    if not re.fullmatch(r"[0-9]+(\.0+)?", text["units"]) or not 1 <= float(text["units"]) <= 99999:
        return Quarantine.BAD_UNITS, None
    day = _date(text["dos"])
    if day is None:
        return Quarantine.BAD_DATE, None
    quarter = f"{day.year}Q{(day.month - 1) // 3 + 1}"
    if not tables.has(quarter, TABLE_OF[source]):
        return NotEvaluable.NO_QUARTER, None
    everything = set(modifiers)  # custom rules see every valid modifier
    modifiers &= LISTED
    if not _is_em(code, tables.synthetic):
        keep = {"25", "27"} if code == "G0463" and TABLE_OF[source] == "OPH" else set()  # D-12 addendum
        modifiers -= EM_ONLY - keep  # D-12
    return None, dict(seq=line.sequence_id, source=source, table=TABLE_OF[source], code=code,
                      provider=text["provider"], all_mods=everything, mods=modifiers, units=int(float(text["units"])), quarter=quarter,
                      day=day.year * 10000 + day.month * 100 + day.day,
                      group=(source, text["beneficiary"], text["provider"], day))


def bypassed(first: dict, second: dict, indicator: int) -> bool:
    """D-06, D-07, D-13."""
    if indicator != 1:
        return False
    both = first["mods"] | second["mods"]
    if first["mods"] & second["mods"] & ANATOMIC:
        return bool(both - ANATOMIC)
    return bool(both)


def judge_group(lines: list[dict], tables: Tables) -> dict[int, tuple]:
    """Return {sequence_id: (disposition, set of edits)} for one same-day group."""
    quarter, table = lines[0]["quarter"], lines[0]["table"]
    edits = defaultdict(set)

    release, limits = tables.mue[quarter, table]
    totals = defaultdict(int)
    for line in lines:
        totals[line["code"]] += line["units"]
    over_limit = set()
    for line in lines:
        if line["code"] not in limits:
            continue
        value, mai = limits[line["code"]]
        counted = line["units"] if mai == 1 else totals[line["code"]]
        if counted > value:
            over_limit.add(line["seq"])
            edits[line["seq"]].add(EditHit(EditType.MUE, f"MUE-{table}-{line['code']}",
                                           quarter, release, reviewable=mai != 2))

    pairs = []  # (column-one line, column-two line, rule id, bypassed)
    if table != "DME":
        release, rows = tables.ptp[quarter, table]
        for first in lines:
            for second in lines:
                key = int(first["code"], 36) * 36 ** 5 + int(second["code"], 36)
                for start, end, indicator in rows.get(key, ()):
                    if indicator != 9 and start != end and start <= second["day"] <= end:
                        pairs.append((first, second, f"PTP-{table}-{first['code']}-{second['code']}",
                                      bypassed(first, second, indicator)))

    # D-16: a line is payable when nothing that is payable denies it.
    denies = defaultdict(set)  # column-two line -> column-one lines that could deny it
    for first, second, _, skip in pairs:
        if not skip:
            denies[second["seq"]].add(first["seq"])
    payable = {seq: False for seq in over_limit}
    changed = True
    while changed:
        changed = False
        for line in lines:
            seq = line["seq"]
            if seq in payable:
                continue
            if any(payable.get(k) is True for k in denies[seq]):
                payable[seq], changed = False, True
            elif all(payable.get(k) is False for k in denies[seq]):
                payable[seq], changed = True, True

    hit = {seq for seq, firsts in denies.items() if any(payable.get(k) is True for k in firsts)}
    for first, second, rule, skip in pairs:
        if not skip and payable.get(first["seq"]) is True:
            edits[second["seq"]].add(EditHit(EditType.PTP, rule, quarter, release))
    for first, second, rule, skip in pairs:
        seq, state = second["seq"], payable.get(first["seq"])
        if skip and state is not False:
            if EditHit(EditType.PTP, rule, quarter, release) not in edits[seq]:
                edits[seq].add(EditHit(EditType.PTP_BYPASS, rule, quarter, release))
        if not skip and state is None and seq not in hit:  # D-29
            edits[seq].add(EditHit(EditType.PTP_CYCLE, rule, quarter, release))

    # custom rules come last: they add edits, never change the CMS ones or CMS eligibility (D-42)
    for line in lines:
        view = dict(source=line["source"], provider=line["provider"], code=line["code"],
                    mods=line["all_mods"], units=line["units"], day=line["day"])
        for loaded in tables.rules:
            if matches(loaded.rule, view):
                kind = {("active", "DENY"): EditType.CUSTOM, ("active", "REVIEW"): EditType.CUSTOM_REVIEW,
                        ("shadow", "DENY"): EditType.SHADOW_DENY, ("shadow", "REVIEW"): EditType.SHADOW_REVIEW
                        }[loaded.mode, loaded.rule.action]
                edits[line["seq"]].add(EditHit(kind, f"RULE-{loaded.rule.rule_id}", quarter, 0,
                                               rule_version=loaded.rule.version))
    out = {}
    for line in lines:
        kinds = {e.edit_type for e in edits[line["seq"]]}
        disposition = (Disposition.DENY if kinds & {EditType.PTP, EditType.MUE, EditType.CUSTOM}
                       else Disposition.NOT_EVALUABLE if kinds & {EditType.PTP_CYCLE, EditType.CUSTOM_REVIEW}
                       else Disposition.PAY)
        out[line["seq"]] = (disposition, edits[line["seq"]])
    return out


def evaluate(snapshot, lines: list[ClaimLine], rules=None, tables: "Tables | None" = None) -> list[Result]:
    """`tables` may be a Tables built earlier for this snapshot (building one is the slow part)."""
    if tables is None:
        tables = Tables(snapshot, rules)
    else:
        tables = copy.copy(tables)
        tables.rules = list(snapshot.rules if rules is None else rules)
    results, groups = {}, defaultdict(list)
    for line in lines:
        reason, clean = validate(line, tables)
        if reason:
            results[line.sequence_id] = Result(line.sequence_id, Disposition.NOT_EVALUABLE
                                               if isinstance(reason, NotEvaluable) else Disposition.QUARANTINED, (),
                                               snapshot.snapshot_id, reason)
        else:
            groups[clean["group"]].append(clean)
    for group in groups.values():
        for seq, (disposition, edits) in judge_group(group, tables).items():
            ordered = tuple(sorted(edits, key=lambda e: (e.edit_type.value, e.rule_id)))
            reason = None
            if disposition == Disposition.NOT_EVALUABLE:
                looped = any(e.edit_type == EditType.PTP_CYCLE for e in ordered)
                reason = NotEvaluable.EDIT_LOOP if looped else NotEvaluable.CUSTOM_REVIEW
            results[seq] = Result(seq, disposition, ordered, snapshot.snapshot_id, reason)
    return [results[line.sequence_id] for line in lines]
