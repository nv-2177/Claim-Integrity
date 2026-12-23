"""Custom rules as data: validation, one reference matcher, scope algebra, detection,
generated boundary tests and old-versus-new simulation.

A custom rule can only add scrutiny (action DENY or REVIEW). It is applied after the CMS
edits, never changes CMS eligibility (D-16), and never removes or weakens a CMS edit (D-42).
"""
from __future__ import annotations

import itertools
import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta

import numpy as np

from schemas import Rule

SOURCES = ("practitioner", "outpatient", "dme")
ACTIONS = {"REVIEW": 1, "DENY": 2}  # strength: a stronger action makes a weaker one moot
RULE_ID = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,39}$")
CODE = re.compile(r"^([0-9]{4}[0-9A-Z]|[A-Z][0-9]{4})$")
MODIFIER = re.compile(r"^[0-9A-Z]{2}$")
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
MAX_LIST = 2000
MAX_RULE_MODIFIERS = 62  # distinct modifiers across the live rules (one bit each in the engine)
OPEN_FROM, OPEN_TO = 0, 99999999


class RuleError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


# parsing and validation ------------------------------------------------------------

def day_number(text: str | None) -> int | None:
    """YYYY-MM-DD or YYYYMMDD to YYYYMMDD as an int, None when not a real date."""
    if text is None:
        return None
    m = re.fullmatch(r"([0-9]{4})-?([0-9]{2})-?([0-9]{2})", text.strip())
    if not m:
        return None
    try:
        date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return int(m[1]) * 10000 + int(m[2]) * 100 + int(m[3])


def day_text(number: int) -> str:
    return f"{number // 10000:04d}-{number // 100 % 100:02d}-{number % 100:02d}"


def shift_day(number: int, days: int) -> int:
    d = date(number // 10000, number // 100 % 100, number % 100) + timedelta(days)
    return d.year * 10000 + d.month * 100 + d.day


def code_key(code: str) -> tuple[str, int]:
    """(shape, number): ranges only run between codes of one shape."""
    if code.isdigit():
        return "N", int(code)
    if code[0].isalpha() and code[1:].isdigit():
        return code[0], int(code[1:])
    return code, 0


def code_from_key(shape: str, number: int) -> str | None:
    if shape == "N":
        return f"{number:05d}" if 0 <= number <= 99999 else None
    if len(shape) == 1:
        return f"{shape}{number:04d}" if 0 <= number <= 9999 else None
    return shape if number == 0 else None


def code_spans(codes: tuple[str, ...]) -> list[tuple[str, int, int]]:
    """Each exact code or range as (shape, low, high)."""
    spans = []
    for item in codes:
        if "-" in item:
            lo, hi = item.split("-")
            (s1, n1), (s2, n2) = code_key(lo), code_key(hi)
            spans.append((s1, n1, n2))
        else:
            shape, number = code_key(item)
            spans.append((shape, number, number))
    return spans


def parse_rule(data: dict, version: int = 1) -> Rule:
    """Strictly build a Rule from loose input, or raise RuleError listing every problem."""
    problems: list[str] = []
    known = set(Rule.__dataclass_fields__)
    for extra in sorted(set(data) - known - {"version"}):
        problems.append(f"unknown field {extra!r}")

    def text(name, default=""):
        value = data.get(name, default)
        if value is None:
            return default
        if not isinstance(value, str):
            problems.append(f"{name} must be text")
            return default
        return value.strip()

    def items(name, fold):
        value = data.get(name) or ()
        if isinstance(value, str) or not isinstance(value, (list, tuple)):
            problems.append(f"{name} must be a list")
            return ()
        out = []
        for v in value:
            if not isinstance(v, str):
                problems.append(f"{name} must hold text only")
                continue
            out.append(fold(v.strip()))
        if len(out) > MAX_LIST:
            problems.append(f"{name} has more than {MAX_LIST} entries")
        return tuple(dict.fromkeys(out))

    def number(name, low, high):
        value = data.get(name)
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            problems.append(f"{name} must be a whole number from {low} to {high}")
            return None
        return value

    rule_id = text("rule_id").upper()
    if not RULE_ID.match(rule_id):
        problems.append("rule_id must be 3-40 characters: letters, digits, '_' or '-'")
    sources = items("sources", str.lower)
    for s in sources:
        if s not in SOURCES:
            problems.append(f"unknown source {s!r}")
    providers = items("providers", str)
    for p in providers:
        if not p or len(p) > 64:
            problems.append("a provider must be 1-64 characters")
    codes = items("codes", str.upper)
    for c in codes:
        if "-" in c:
            parts = c.split("-")
            if len(parts) != 2 or not all(CODE.match(p) for p in parts):
                problems.append(f"bad code range {c!r}")
                continue
            (s1, n1), (s2, n2) = code_key(parts[0]), code_key(parts[1])
            if s1 != s2 or len(s1) > 1 or s1 not in ("N",) and not s1.isalpha():
                problems.append(f"range {c!r} must join two all-digit codes or two codes with the same letter")
            elif n1 > n2:
                problems.append(f"range {c!r} runs backwards")
        elif not CODE.match(c):
            problems.append(f"bad code {c!r}")
    any_mods, no_mods = items("modifiers_any", str.upper), items("modifiers_none", str.upper)
    for m in any_mods + no_mods:
        if not MODIFIER.match(m):
            problems.append(f"bad modifier {m!r}")
    if len(set(any_mods + no_mods)) > 8:
        problems.append("a rule may name at most 8 different modifiers")
    low, high = number("min_units", 1, 99999), number("max_units", 1, 99999)
    if low is not None and high is not None and low > high:
        problems.append("min_units is above max_units: the rule can never fire")
    start, end = text("effective_from") or None, text("effective_to") or None
    for name, value in (("effective_from", start), ("effective_to", end)):
        if value is not None and (not DATE.match(value) or day_number(value) is None):
            problems.append(f"{name} must be a real date, YYYY-MM-DD")
    if start and end and day_number(start) and day_number(end) and day_number(start) > day_number(end):
        problems.append("effective_from is after effective_to: the rule can never fire")
    action = text("action").upper()
    if action not in ACTIONS:
        problems.append("action must be DENY or REVIEW (custom rules can only add scrutiny)")
    citation = text("citation")
    if not citation:
        problems.append("a citation (the reason or policy behind the rule) is required")
    priority = data.get("priority", 100)
    if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 1000:
        problems.append("priority must be a whole number from 0 to 1000")
        priority = 100
    if problems:
        raise RuleError(problems)
    return Rule(rule_id=rule_id, version=version, sources=sources, providers=providers, codes=codes,
                modifiers_any=any_mods, modifiers_none=no_mods, min_units=low, max_units=high,
                effective_from=start, effective_to=end, action=action, message=text("message"),
                citation=citation, priority=priority, drafted_from=text("drafted_from"))


def rule_json(rule: Rule) -> str:
    """Canonical text of a rule body; its SHA-256 identifies the version."""
    body = rule_to_dict(rule)
    body.pop("version")
    return json.dumps(body, sort_keys=True)


def rule_from_json(text: str, version: int) -> Rule:
    return parse_rule(json.loads(text), version)


def rule_to_dict(rule: Rule) -> dict:
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(rule).items()}


def describe(rule: Rule) -> str:
    """The rule in plain language (the assistant parses this form back)."""
    verb = "Deny" if rule.action == "DENY" else "Review"
    what = ", ".join(rule.codes) if rule.codes else "any code"
    parts = [f"{verb} {what}"]
    if rule.sources:
        parts.append("on " + " or ".join(rule.sources) + " claims")
    if rule.providers:
        parts.append("for provider " + ", ".join(rule.providers))
    if rule.min_units is not None and rule.max_units is not None:
        parts.append(f"with {rule.min_units} to {rule.max_units} units")
    elif rule.min_units is not None:
        parts.append(f"with at least {rule.min_units} units")
    elif rule.max_units is not None:
        parts.append(f"with at most {rule.max_units} units")
    if rule.modifiers_any:
        parts.append("with modifier " + " or ".join(rule.modifiers_any))
    if rule.modifiers_none:
        parts.append("without modifier " + " or ".join(rule.modifiers_none))
    if rule.effective_from and rule.effective_to:
        parts.append(f"for dates of service from {rule.effective_from} to {rule.effective_to}")
    elif rule.effective_from:
        parts.append(f"for dates of service from {rule.effective_from}")
    elif rule.effective_to:
        parts.append(f"for dates of service up to {rule.effective_to}")
    return " ".join(parts) + "."


# the matcher (also the definition the engines are tested against) ------------------

def matches(rule: Rule, line: dict) -> bool:
    """line: source, provider, code, mods (set), units (int), day (YYYYMMDD int)."""
    if rule.sources and line["source"] not in rule.sources:
        return False
    if rule.providers and line["provider"] not in rule.providers:
        return False
    if rule.codes:
        shape, number = code_key(line["code"])
        if not any(shape == s and lo <= number <= hi for s, lo, hi in code_spans(rule.codes)):
            return False
    if rule.modifiers_any and not (line["mods"] & set(rule.modifiers_any)):
        return False
    if rule.modifiers_none and line["mods"] & set(rule.modifiers_none):
        return False
    if rule.min_units is not None and line["units"] < rule.min_units:
        return False
    if rule.max_units is not None and line["units"] > rule.max_units:
        return False
    if rule.effective_from and line["day"] < day_number(rule.effective_from):
        return False
    if rule.effective_to and line["day"] > day_number(rule.effective_to):
        return False
    return True


# scope algebra -----------------------------------------------------------------------

@dataclass(frozen=True)
class Scope:
    sources: frozenset
    providers: frozenset | None
    spans: tuple | None  # (shape, low, high) ... or None for any code
    mods: tuple          # ((any set, none set), ...) all must hold
    umin: int
    umax: int
    dfrom: int
    dto: int


def scope_of(rule: Rule) -> Scope:
    return Scope(
        frozenset(rule.sources or SOURCES), frozenset(rule.providers) if rule.providers else None,
        tuple(code_spans(rule.codes)) if rule.codes else None,
        ((frozenset(rule.modifiers_any), frozenset(rule.modifiers_none)),),
        rule.min_units or 1, rule.max_units or 99999,
        day_number(rule.effective_from) or OPEN_FROM, day_number(rule.effective_to) or OPEN_TO)


def _span_meet(a, b):
    out = []
    for s1, l1, h1 in a:
        for s2, l2, h2 in b:
            if s1 == s2 and max(l1, l2) <= min(h1, h2):
                out.append((s1, max(l1, l2), min(h1, h2)))
    return tuple(out)


def intersect(a: Scope, b: Scope) -> Scope | None:
    sources = a.sources & b.sources
    providers = a.providers if b.providers is None else b.providers if a.providers is None else a.providers & b.providers
    spans = a.spans if b.spans is None else b.spans if a.spans is None else _span_meet(a.spans, b.spans)
    out = Scope(sources, providers, spans, a.mods + b.mods, max(a.umin, b.umin), min(a.umax, b.umax),
                max(a.dfrom, b.dfrom), min(a.dto, b.dto))
    if (not sources or providers == frozenset() or spans == () or out.umin > out.umax or out.dfrom > out.dto
            or modifier_choice(out.mods) is None):
        return None
    return out


def modifier_choice(constraints) -> tuple | None:
    """A modifier set (at most 4) meeting every (any, none) constraint, or None."""
    forbidden = set().union(*[n for _, n in constraints]) if constraints else set()
    needs = [sorted(a - forbidden) for a, _ in constraints if a]
    if any(not n for n in needs):
        return None
    for combo in itertools.product(*needs) if needs else [()]:
        chosen = tuple(dict.fromkeys(combo))
        if len(chosen) <= 4:
            return chosen
    return None


def contains(a: Scope, b: Scope) -> bool:
    """True when every line in b is also in a (a safe, slightly conservative test)."""
    if not b.sources <= a.sources:
        return False
    if a.providers is not None and (b.providers is None or not b.providers <= a.providers):
        return False
    if a.spans is not None:
        if b.spans is None:
            return False
        if not all(any(s1 == s2 and l2 <= l1 and h1 <= h2 for s2, l2, h2 in a.spans) for s1, l1, h1 in b.spans):
            return False
    if not (a.umin <= b.umin and b.umax <= a.umax and a.dfrom <= b.dfrom and b.dto <= a.dto):
        return False
    for any_a, none_a in a.mods:
        if any_a and not any(any_b and any_b <= any_a for any_b, _ in b.mods):
            return False
        if not none_a <= set().union(*[n for _, n in b.mods]):
            return False
    return True


def example_line(scope: Scope, held: dict | None = None) -> dict | None:
    """A claim line inside the scope, in the raw-text form the engines take. `held` maps
    source to [(first day, last day)] of quarters with tables; the date is chosen inside one."""
    source = sorted(scope.sources)[0]
    windows = (held or {}).get(source)
    day = None
    if windows is None:
        day = scope.dfrom if scope.dfrom > OPEN_FROM else (20270210 if scope.dto >= 20270210 else scope.dto)
    else:
        for first, last in windows:
            low, high = max(first, scope.dfrom), min(last, scope.dto)
            if low <= high:
                day = low
                break
        if day is None:
            return None
    if scope.spans is None:
        code = "Z9990"
    else:
        shape, low, _ = scope.spans[0]
        code = code_from_key(shape, low)
        if code is None:
            return None
    mods = modifier_choice(scope.mods)
    return {"claim_id": "EX", "line_id": "1", "beneficiary": "EXAMPLE", "dos": day_text(day),
            "provider": sorted(scope.providers)[0] if scope.providers else "P1",
            "source": source, "code": code, "modifiers": " ".join(mods or ()), "units": str(max(scope.umin, 1))}


# findings --------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    kind: str         # DUPLICATE OVERLAP CONTRADICTION SHADOWED SHADOWS CMS_COVERED CMS_PARTIAL UNSATISFIABLE
    severity: str     # "block", "warn" or "info"
    message: str
    other: tuple | None = None   # (rule_id, version) of the other rule
    example: dict | None = None  # a raw claim line that triggers it

    def as_dict(self) -> dict:
        return {"kind": self.kind, "severity": self.severity, "message": self.message,
                "other": list(self.other) if self.other else None, "example": self.example}


def held_windows(engine) -> dict:
    """source -> [(first day, last day)] for each quarter whose tables the engine holds."""
    out: dict[str, list] = {}
    names = ("practitioner", "outpatient", "dme")
    for key in engine.available:
        qid, table = divmod(key, 10)
        year, quarter = divmod(qid, 10)
        first = year * 10000 + (3 * quarter - 2) * 100 + 1
        end_month = 3 * quarter
        last = year * 10000 + end_month * 100 + (31 if end_month in (3, 12) else 30)
        out.setdefault(names[table], []).append((first, last))
    return {k: sorted(v) for k, v in out.items()}


def analyze(candidate: Rule, others: list[Rule], engine=None) -> list[Finding]:
    """Compare a rule with the others and with the CMS tables. Every finding that can have
    an example carries one, built to satisfy the rules involved and checked with `matches`."""
    held = held_windows(engine) if engine is not None else None
    mine = scope_of(candidate)
    findings: list[Finding] = []
    if intersect(mine, mine) is None:
        return [Finding("UNSATISFIABLE", "block", "no claim line can satisfy this rule (its conditions exclude each other)")]
    for other in others:
        if other.rule_id == candidate.rule_id:
            continue
        theirs = scope_of(other)
        both = intersect(mine, theirs)
        if both is None:
            continue
        example = example_line(both, held) or example_line(both)
        ref = (other.rule_id, other.version)
        same = contains(mine, theirs) and contains(theirs, mine)
        if same and candidate.action == other.action:
            findings.append(Finding("DUPLICATE", "block", f"same conditions and action as {other.rule_id} v{other.version}", ref, example))
        elif candidate.action != other.action:
            strong = candidate if ACTIONS[candidate.action] > ACTIONS[other.action] else other
            findings.append(Finding(
                "CONTRADICTION", "warn", f"{candidate.rule_id} ({candidate.action}) and {other.rule_id} v{other.version} "
                f"({other.action}) both apply to the lines below; {strong.action} wins (the stronger action)", ref, example))
        elif contains(theirs, mine):
            findings.append(Finding("SHADOWED", "warn", f"every line this rule catches is already caught by {other.rule_id} v{other.version} "
                                    "with the same action, so it never changes an outcome", ref, example))
        elif contains(mine, theirs):
            findings.append(Finding("SHADOWS", "info", f"this rule covers everything {other.rule_id} v{other.version} catches, "
                                    "making that rule redundant", ref, example))
        else:
            findings.append(Finding("OVERLAP", "info", f"partly overlaps {other.rule_id} v{other.version}", ref, example))
        if candidate.action != other.action and contains(theirs, mine) and ACTIONS[other.action] > ACTIONS[candidate.action]:
            findings.append(Finding("SHADOWED", "warn", f"{other.rule_id} v{other.version} ({other.action}) already catches every "
                                    "line this rule would, with a stronger action", ref, example))
    if engine is not None:
        findings += cms_findings(candidate, engine, held)
    return findings


def cms_findings(rule: Rule, engine, held: dict) -> list[Finding]:
    """CMS_COVERED when every line the rule could catch is already denied by an MUE;
    CMS_PARTIAL when some code, source or quarter is. Only exact-code rules with min_units
    can be judged (the rule fires only above a CMS limit)."""
    if not rule.codes or any("-" in c for c in rule.codes) or not rule.min_units:
        return []
    from engine import TABLE_NAMES  # local import: engine imports this module
    lo, hi = day_number(rule.effective_from) or OPEN_FROM, day_number(rule.effective_to) or OPEN_TO
    covered, open_ = [], []
    for source in rule.sources or SOURCES:
        table = SOURCES.index(source)
        for first, last in held.get(source, []):
            if max(first, lo) > min(last, hi):
                continue
            qid = (first // 10000) * 10 + ((first // 100 % 100) + 2) // 3
            if (qid, table) not in engine.mue:
                continue
            codes, values, _ = engine.mue[qid, table]
            for code in rule.codes:
                import numpy as np
                at = int(np.searchsorted(codes, int(code, 36)))
                found = at < len(codes) and int(codes[at]) == int(code, 36)
                limit = int(values[at]) if found else None
                (covered if found and rule.min_units > limit else open_).append((source, qid, code, limit, max(first, lo)))
    if not covered:
        return []
    source, qid, code, limit, day = covered[0]
    mine = scope_of(rule)
    example = example_line(replace(mine, sources=frozenset({source}), spans=((code_key(code)[0], code_key(code)[1], code_key(code)[1]),),
                                   dfrom=day, dto=day), held)
    if example is None:
        return []
    example["units"] = str(rule.min_units)
    kind = "CMS_PARTIAL" if open_ else "CMS_COVERED"
    text = (f"{code} units from {rule.min_units} are above the CMS MUE limit of {limit} ({source}, "
            f"{qid // 10}Q{qid % 10}), so CMS already denies them")
    return [Finding(kind, "warn", text + ("; other codes, sources or quarters are not covered" if open_ else ""), None, example)]


# generated boundary tests -----------------------------------------------------------

@dataclass(frozen=True)
class RuleTest:
    label: str
    line: dict
    expect_fire: bool


def generate_tests(rule: Rule, held: dict) -> tuple[list[RuleTest], list[str]]:
    """Boundary tests built by changing one condition of a line that satisfies the rule.
    Expectations come from how each line was built, not from running anything.
    Returns (tests, notes); a rule with no held quarter in its dates cannot be tested."""
    notes: list[str] = []
    scope = scope_of(rule)
    base = example_line(scope, held)
    if base is None:
        raise RuleError(["no loaded quarter falls inside this rule's dates and sources, so it cannot be tested"])
    tests: list[RuleTest] = []
    counter = itertools.count(1)

    def add(label, expect, **change):
        line = dict(base)
        line.update(change)
        n = next(counter)
        line.update(claim_id=f"T{n}", beneficiary=f"TB{n}", line_id="1")
        tests.append(RuleTest(label, line, expect))

    def quarter_held(source, day):
        return any(first <= day <= last for first, last in held.get(source, []))

    source = base["source"]
    day = day_number(base["dos"])
    add("a line satisfying every condition fires", True)
    if rule.effective_from:
        before = shift_day(day_number(rule.effective_from), -1)
        if quarter_held(source, before):
            add("day before effective_from does not fire", False, dos=day_text(before))
        else:
            notes.append("the day before effective_from is outside the loaded quarters: not tested")
        if quarter_held(source, day_number(rule.effective_from)):
            add("effective_from itself fires", True, dos=rule.effective_from)
    if rule.effective_to:
        after = shift_day(day_number(rule.effective_to), 1)
        if quarter_held(source, day_number(rule.effective_to)):
            add("effective_to itself fires", True, dos=rule.effective_to)
        if quarter_held(source, after):
            add("day after effective_to does not fire", False, dos=day_text(after))
        else:
            notes.append("the day after effective_to is outside the loaded quarters: not tested")
    if rule.min_units:
        if rule.min_units > 1:
            add("one unit below min_units does not fire", False, units=str(rule.min_units - 1))
        add("exactly min_units fires", True, units=str(rule.min_units))
    if rule.max_units:
        add("exactly max_units fires", True, units=str(rule.max_units))
        if rule.max_units < 99999:
            add("one unit above max_units does not fire", False, units=str(rule.max_units + 1))
    for code in rule.codes[:20]:
        if "-" in code:
            lo, hi = code.split("-")
            shape, n1 = code_key(lo)
            _, n2 = code_key(hi)
            for label, number, fire in (("range start", n1, True), ("range end", n2, True),
                                        ("just before the range", n1 - 1, False), ("just after the range", n2 + 1, False)):
                text = code_from_key(shape, number)
                if text and CODE.match(text) and (fire or not any(s == code_key(text)[0] and a <= code_key(text)[1] <= b for s, a, b in code_spans(rule.codes))):
                    add(f"{label} ({text})", fire, code=text)
        else:
            add(f"listed code {code} fires", True, code=code)
            shape, number = code_key(code)
            for step in (1, -1):
                text = code_from_key(shape, number + step)
                if text and CODE.match(text) and not any(
                        s == code_key(text)[0] and lo <= code_key(text)[1] <= hi for s, lo, hi in code_spans(rule.codes)):
                    add(f"neighbouring code {text} does not fire", False, code=text)
                    break
    listed = rule.sources or ()
    for s in listed:
        if s != source and quarter_held(s, day):
            add(f"source {s} fires", True, source=s)
    for s in SOURCES:
        if listed and s not in listed and quarter_held(s, day):
            add(f"source {s} is not listed and does not fire", False, source=s)
    for p in rule.providers[:10]:
        add(f"provider {p} fires", True, provider=p)
    if rule.providers:
        add("an unlisted provider does not fire", False, provider="NOT-LISTED-PROVIDER")
    for m in rule.modifiers_any:
        add(f"modifier {m} alone fires", True, modifiers=m)
    if rule.modifiers_any:
        add("no modifier does not fire", False, modifiers="")
    for m in rule.modifiers_none:
        needed = (rule.modifiers_any[0],) if rule.modifiers_any else ()
        add(f"forbidden modifier {m} stops the rule", False, modifiers=" ".join(dict.fromkeys(needed + (m,))))
    return tests, notes


# simulation -------------------------------------------------------------------------

SEVERITY = {"PAY": 0, "NOT_EVALUABLE": 1, "DENY": 2, "QUARANTINED": 0}


def simulate(engine, current: list, proposed: list, frame, rule_id: str | None = None, examples: int = 10) -> dict:
    """Run `frame` (raw lines with sequence_id) through the engine with the current rules and
    with the proposed rules. Also checks the invariants: CMS edits are identical and no
    outcome gets weaker."""
    import polars as pl
    before_engine, after_engine = engine.with_rules(current), engine.with_rules(proposed)
    before, after = before_engine.run(frame), after_engine.run(frame)
    joined = before.results.select("sequence_id", before=pl.col("disposition")).join(
        after.results.select("sequence_id", after=pl.col("disposition")), on="sequence_id")
    changed = joined.filter(pl.col("before") != pl.col("after"))
    transitions = {f"{b} -> {a}": n for b, a, n in changed.group_by("before", "after").len().iter_rows()}
    custom = ("CUSTOM", "CUSTOM_REVIEW", "SHADOW_DENY", "SHADOW_REVIEW")
    plain = engine.with_rules([]).run(frame)  # CMS edits alone: the floor no custom rule may go below
    cms = lambda e: e.filter(~pl.col("kind").is_in(custom)).select("sequence_id", "kind", "rule_id", "quarter", "release").sort(
        "sequence_id", "kind", "rule_id")
    hits = after.edits.filter(pl.col("kind").is_in(custom))
    per_rule = {f"{rid} v{ver}": n for rid, ver, n in hits.group_by("rule_id", "rule_version").len().iter_rows()}
    floor = plain.results.select("sequence_id", floor=pl.col("disposition")).join(
        after.results.select("sequence_id", after=pl.col("disposition")), on="sequence_id")
    weakened = sum(SEVERITY[a] < SEVERITY[f] for f, a in floor.select("floor", "after").iter_rows())
    lines = frame.height
    picked = changed.head(examples)["sequence_id"].to_list()
    rows = {r["sequence_id"]: r for r in frame.filter(pl.col("sequence_id").is_in(picked)).iter_rows(named=True)}
    return {
        "lines": lines, "changed_lines": changed.height, "transitions": transitions, "hits_by_rule": per_rule,
        "share_changed": round(changed.height / lines, 6) if lines else 0.0,
        "cms_edits_identical": cms(plain.edits).equals(cms(after.edits)),
        "outcomes_weaker_than_cms": weakened,
        "examples": [{"line": {k: v for k, v in rows[s].items() if k != "sequence_id"}, "sequence_id": s,
                      "before": b, "after": a} for s, b, a in changed.head(examples).select(
                          "sequence_id", "before", "after").iter_rows()],
    }
