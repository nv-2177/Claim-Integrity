"""Slow, plain reference engine, written from DATA.md and schemas.py only.

One line at a time, dictionaries and loops, no cleverness. It exists to be compared with
the fast engine: where they differ, one of them (or DATA.md) is wrong.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

import numpy as np

from schemas import (ClaimLine, Disposition, EditHit, EditType, NotEvaluable, Quarantine,
                     Result, Rule, Source, TableType)

CODE_BASE = 36 ** 5
OPEN_END = 99991231
TABLE_OF = {Source.PRACTITIONER.value: "PRA", Source.OUTPATIENT.value: "OPH", Source.DME.value: "DME"}

ANATOMIC = {"E1", "E2", "E3", "E4", "FA", "TA", "LT", "RT", "LC", "LD", "RC", "LM", "RI",
            *(f"F{i}" for i in range(1, 10)), *(f"T{i}" for i in range(1, 10))}
ANY_LINE = {"58", "78", "79", "91", "59", "XE", "XS", "XP", "XU"}
EM_ONLY = {"24", "25", "27", "57"}

CODE_RE = re.compile(r"(\d{4}[0-9A-Z]|[A-Z]\d{4})", re.ASCII)
MOD_RE = re.compile(r"[0-9A-Z]{2}", re.ASCII)
UNITS_RE = re.compile(r"\d+(\.0+)?", re.ASCII)
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})|(\d{4})(\d{2})(\d{2})", re.ASCII)


def decode(value: int) -> str:
    return np.base_repr(int(value), 36).zfill(5)


class Tables:
    """ptp[(quarter, table)] = (release, {key: [(effective, deletion, indicator), ...]})
    mue[(quarter, table)] = (release, {code: (value, mai)}); dates are YYYYMMDD integers."""

    def __init__(self, snapshot):
        self.ptp, self.mue = {}, {}
        for (quarter, table, kind), held in snapshot.tables.items():
            cols = held["columns"]
            if kind == "ptp":
                rows = defaultdict(list)
                for k, e, d, i in zip(cols["key"], cols["effective"], cols["deletion"], cols["indicator"]):
                    rows[int(k)].append((int(e), int(d), int(i)))
                for periods in rows.values():
                    periods.sort()
                self.ptp[quarter, table] = (held["release"], dict(rows))
            elif kind == "mue":
                self.mue[quarter, table] = (held["release"], {
                    decode(c): (int(v), int(m)) for c, v, m in zip(cols["code"], cols["value"], cols["mai"])})


class Line:
    """A line after trimming and validation."""

    def __init__(self, raw: ClaimLine):
        self.raw = raw
        self.seq = raw.sequence_id
        self.reason: Quarantine | None = None
        # Folding case first would turn look-alikes into ASCII ("\u017f".upper() == "S"),
        # so text that is not ASCII is kept as it came and fails its pattern.
        fold = lambda text, f: f(text) if text.isascii() else text
        self.source = fold((raw.source or "").strip(), str.casefold)
        self.code = fold((raw.code or "").strip(), str.upper)
        self.mods = frozenset(fold(m.strip(), str.upper) for m in raw.modifiers if m.strip())
        self.units = 0
        self.dos = ""        # YYYY-MM-DD
        self.dos_int = 0
        self.quarter = ""
        self.table = ""
        self._validate()

    def _validate(self):
        r = self.raw
        required = (r.claim_id, r.line_id, r.beneficiary, r.provider, r.dos, r.source, r.code, r.units)
        if any(v is None or not str(v).strip() for v in required):
            self.reason = Quarantine.MISSING_FIELD
        elif self.source not in TABLE_OF:
            self.reason = Quarantine.BAD_SOURCE
        elif not CODE_RE.fullmatch(self.code):
            self.reason = Quarantine.BAD_CODE
        elif len(self.mods) > 4 or not all(MOD_RE.fullmatch(m) for m in self.mods):
            self.reason = Quarantine.BAD_MODIFIER
        elif not self._units(str(r.units).strip()):
            self.reason = Quarantine.BAD_UNITS
        elif not self._date(str(r.dos).strip()):
            self.reason = Quarantine.BAD_DATE
        if self.reason is None:
            self.table = TABLE_OF[self.source]

    def _units(self, text: str) -> bool:
        if not UNITS_RE.fullmatch(text):
            return False
        self.units = int(text.split(".")[0])
        return 1 <= self.units <= 99999

    def _date(self, text: str) -> bool:
        m = DATE_RE.fullmatch(text)
        if not m:
            return False
        y, mo, d = (int(x) for x in (m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)))
        try:
            date(y, mo, d)
        except ValueError:
            return False
        self.dos = f"{y:04d}-{mo:02d}-{d:02d}"
        self.dos_int = y * 10000 + mo * 100 + d
        self.quarter = f"{y}Q{(mo - 1) // 3 + 1}"
        return True

    @property
    def group(self):
        return (self.source, self.raw.beneficiary, self.raw.provider, self.dos)


def _is_em(code: str, synthetic: bool) -> bool:
    if code.isdigit():
        return 99202 <= int(code) <= 99499 or 92002 <= int(code) <= 92014
    return synthetic and code.startswith("Y")


DISTINCT = {"59", "XE", "XP", "XS", "XU"}


def _distinct_ignored(line: Line, synthetic: bool) -> bool:
    """D-12 addendum (Transmittal 12601): 59, XE, XP, XS, XU mean nothing on these codes from 2024-06-04."""
    if line.dos_int < 20240604:
        return False
    if line.code == "77427" or (synthetic and line.code.startswith("Y")):
        return True
    return line.code.isdigit() and (92012 <= int(line.code) <= 92014 or 99201 <= int(line.code) <= 99499)


def effective_modifiers(line: Line, synthetic: bool) -> set[str]:
    out = set()
    for m in line.mods:
        if m in DISTINCT and _distinct_ignored(line, synthetic):
            continue
        if m in ANATOMIC or m in ANY_LINE:
            out.add(m)
        elif m in EM_ONLY:
            if _is_em(line.code, synthetic):
                out.add(m)
            elif line.code == "G0463" and line.source == "outpatient" and m in ("25", "27"):
                out.add(m)
    return out


def bypasses(a: Line, b: Line, indicator: int, synthetic: bool) -> bool:
    if indicator != 1:
        return False
    ea, eb = effective_modifiers(a, synthetic), effective_modifiers(b, synthetic)
    anat_a, anat_b = ea & ANATOMIC, eb & ANATOMIC
    other = (ea | eb) - ANATOMIC
    if anat_a & anat_b:
        return bool(other)
    return bool(anat_a or anat_b or other)


def _active_indicator(periods, dos: int):
    for eff, dele, ind in periods:
        if ind == 9 or eff == dele:
            continue
        if eff <= dos <= dele:
            return ind
    return None


def _in_range(code: str, spec: str) -> bool:
    if "-" not in spec:
        return code == spec.strip().upper()
    lo, hi = (s.strip().upper() for s in spec.split("-", 1))
    shape = lambda c: re.sub(r"\d", "9", re.sub(r"[A-Z]", "A", c))
    if shape(lo) != shape(hi) or shape(code) != shape(lo):
        return False
    return lo <= code <= hi


def rule_matches(rule: Rule, line: Line) -> bool:
    if rule.sources and line.source not in {s.strip().casefold() for s in rule.sources}:
        return False
    if rule.providers and line.raw.provider not in rule.providers:
        return False
    if rule.codes and not any(_in_range(line.code, c) for c in rule.codes):
        return False
    if rule.modifiers_any and not (line.mods & {m.upper() for m in rule.modifiers_any}):
        return False
    if rule.modifiers_none and (line.mods & {m.upper() for m in rule.modifiers_none}):
        return False
    if rule.min_units is not None and line.units < rule.min_units:
        return False
    if rule.max_units is not None and line.units > rule.max_units:
        return False
    if rule.effective_from and line.dos < rule.effective_from:
        return False
    if rule.effective_to and line.dos > rule.effective_to:
        return False
    return True


def evaluate(snapshot, lines, rules=None, tables: Tables | None = None) -> list[Result]:
    """`rules`, when given, replaces the snapshot's custom rules (a list of LoadedRule)."""
    tables = tables or Tables(snapshot)
    rules = tuple(snapshot.rules if rules is None else rules)
    synthetic = bool(getattr(snapshot, "synthetic", False))
    sid = snapshot.snapshot_id
    parsed = [Line(l) for l in lines]
    outcome: dict[int, Result] = {}

    live = []
    for line in parsed:
        if line.reason is not None:
            outcome[line.seq] = Result(line.seq, Disposition.QUARANTINED, (), sid, line.reason)
            continue
        have = (line.quarter, line.table) in tables.mue and (
            line.table == "DME" or (line.quarter, line.table) in tables.ptp)
        if not have:
            outcome[line.seq] = Result(line.seq, Disposition.NOT_EVALUABLE, (), sid, NotEvaluable.NO_QUARTER)
        else:
            live.append(line)

    # MUE, decided first
    mue_hit: dict[int, EditHit] = {}
    day_units = defaultdict(int)
    for line in live:
        day_units[line.group + (line.code,)] += line.units
    for line in live:
        release, rows = tables.mue[line.quarter, line.table]
        if line.code not in rows:
            continue
        value, mai = rows[line.code]
        total = line.units if mai == 1 else day_units[line.group + (line.code,)]
        if total > value:
            mue_hit[line.seq] = EditHit(EditType.MUE, f"MUE-{line.table}-{line.code}", line.quarter, release,
                                        reviewable=mai in (1, 3))

    # PTP edges per group: (col1 line, col2 line, indicator, bypassed)
    groups = defaultdict(list)
    for line in live:
        if line.table != "DME":
            groups[line.group].append(line)
    edges = []
    for members in groups.values():
        for a in members:
            for b in members:
                if a is b or a.code == b.code:
                    continue
                release, rows = tables.ptp[a.quarter, a.table]
                periods = rows.get(int(a.code, 36) * CODE_BASE + int(b.code, 36))
                if not periods:
                    continue
                ind = _active_indicator(periods, a.dos_int)
                if ind is None:
                    continue
                edges.append((a, b, release, bypasses(a, b, ind, synthetic)))

    # D-16: who is eligible. Three-valued fixed point; what stays open is a loop (D-29).
    incoming = defaultdict(list)
    for a, b, release, bypassed in edges:
        if not bypassed:
            incoming[b.seq].append(a.seq)
    denied = set(mue_hit)
    eligible = set()
    changed = True
    while changed:
        changed = False
        for line in live:
            if line.seq in denied or line.seq in eligible:
                continue
            sources = incoming[line.seq]
            if any(s in eligible for s in sources):
                denied.add(line.seq); changed = True
            elif all(s in denied for s in sources):
                eligible.add(line.seq); changed = True
    undecided = {l.seq for l in live} - denied - eligible

    ptp_hits = defaultdict(set)      # seq -> {(rule_id, quarter, release)}
    bypass_hits = defaultdict(set)
    cycle_hits = defaultdict(set)
    for a, b, release, bypassed in edges:
        rule_id = f"PTP-{a.table}-{a.code}-{b.code}"
        key = (rule_id, a.quarter, release)
        if a.seq in eligible and not bypassed:
            ptp_hits[b.seq].add(key)
        elif bypassed and a.seq not in denied:
            bypass_hits[b.seq].add(key)      # Column One eligible or undecided, never ineligible
        elif a.seq in undecided and b.seq in undecided and not bypassed:
            cycle_hits[b.seq].add(key)

    active = [r for r in rules if r.mode == "active"]
    shadow = [r for r in rules if r.mode != "active"]

    for line in live:
        edits = []
        if line.seq in mue_hit:
            edits.append(mue_hit[line.seq])
        for rule_id, quarter, release in sorted(ptp_hits[line.seq]):
            edits.append(EditHit(EditType.PTP, rule_id, quarter, release))
        denying_rules = {k[0] for k in ptp_hits[line.seq]}
        for rule_id, quarter, release in sorted(bypass_hits[line.seq]):
            if rule_id not in denying_rules:
                edits.append(EditHit(EditType.PTP_BYPASS, rule_id, quarter, release))
        for rule_id, quarter, release in sorted(cycle_hits[line.seq]):
            edits.append(EditHit(EditType.PTP_CYCLE, rule_id, quarter, release))

        custom_deny = review = False
        for loaded in active:
            if rule_matches(loaded.rule, line):
                kind = EditType.CUSTOM if loaded.rule.action == "DENY" else EditType.CUSTOM_REVIEW
                custom_deny |= kind is EditType.CUSTOM
                review |= kind is EditType.CUSTOM_REVIEW
                edits.append(EditHit(kind, f"RULE-{loaded.rule.rule_id}", line.quarter, 0, loaded.rule.version))
        for loaded in shadow:
            if rule_matches(loaded.rule, line):
                kind = EditType.SHADOW_DENY if loaded.rule.action == "DENY" else EditType.SHADOW_REVIEW
                edits.append(EditHit(kind, f"RULE-{loaded.rule.rule_id}", line.quarter, 0, loaded.rule.version))

        reason = None
        if line.seq in denied or custom_deny:
            disposition = Disposition.DENY
        elif line.seq in undecided:
            disposition, reason = Disposition.NOT_EVALUABLE, NotEvaluable.EDIT_LOOP
        elif review:
            disposition, reason = Disposition.NOT_EVALUABLE, NotEvaluable.CUSTOM_REVIEW
        else:
            disposition = Disposition.PAY
        outcome[line.seq] = Result(line.seq, disposition, tuple(edits), sid, reason)

    return [outcome[l.seq] for l in parsed]
