"""Plain-language rule drafting: offline templates first, an LLM when one is configured.

Both routes produce the same thing: a draft rule dictionary that `rules.parse_rule` must
accept, plus the parts of the sentence it could not use and questions for the author.
A draft is never saved or activated by this module; a person reviews it first (D-45).

Data handling (D-46): the only text sent to a model is the author's own sentence and the
fixed rule schema. No CMS table, claim line or code description is ever sent. The LLM route
runs only when ANTHROPIC_API_KEY is set; otherwise, or on any failure or invalid answer,
the offline template route is used.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

import httpx

import rules as R

MODEL = "claude-sonnet-5-5"
API = "https://api.anthropic.com/v1/messages"
SCHEMA_TEXT = """Reply with one JSON object only, using these keys (omit what the sentence does not say):
rule_id (UPPER-CASE short id), codes (list of 5-character codes or ranges like "99202-99499"),
sources (list from practitioner, outpatient, dme), providers (list), modifiers_any (list of 2-character
modifiers, rule fires if any is present), modifiers_none (rule does not fire if any is present),
min_units (integer, inclusive), max_units (integer, inclusive), effective_from and effective_to
(YYYY-MM-DD, inclusive dates of service), action ("DENY" or "REVIEW"), message (one sentence), citation.
A rule can only deny or send a line for review; never write a rule that pays or allows."""

SOURCE_WORDS = {"practitioner": "practitioner", "physician": "practitioner", "professional": "practitioner",
                "outpatient": "outpatient", "hospital outpatient": "outpatient", "opps": "outpatient", "dme": "dme"}
DENY_WORDS = r"deny|denies|reject|block|refuse|disallow|stop"
REVIEW_WORDS = r"review|flag|hold|check|audit|escalate|query"
CODE = r"(?:[0-9]{4}[0-9A-Za-z]|[A-Za-z][0-9]{4})"


@dataclass
class Draft:
    rule: dict
    how: str                       # "template" or "llm"
    unused: list[str] = field(default_factory=list)      # parts of the sentence nothing was taken from
    questions: list[str] = field(default_factory=list)   # things the author should confirm
    problems: list[str] = field(default_factory=list)    # why the draft would not validate, if so

    def as_dict(self) -> dict:
        return {"rule": self.rule, "how": self.how, "unused": self.unused, "questions": self.questions,
                "problems": self.problems, "plain": self.plain()}

    def plain(self) -> str | None:
        try:
            return R.describe(R.parse_rule(dict(self.rule, citation=self.rule.get("citation") or "draft")))
        except R.RuleError:
            return None


def _date(text: str) -> str | None:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})|(\d{4})(\d{2})(\d{2})", text.strip())
    if not m:
        return None
    parts = [g for g in m.groups() if g]
    value = R.day_number("-".join(parts))
    return R.day_text(value) if value else None


def _quarter(text: str) -> tuple[str, str] | None:
    m = re.search(r"\b(20\d{2})\s*-?\s*Q([1-4])\b", text, re.I)
    if not m:
        return None
    year, q = int(m[1]), int(m[2])
    last = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
    return f"{year}-{3 * q - 2:02d}-01", f"{year}-{last}"


def draft_offline(text: str) -> Draft:
    """Parse the common phrasings with fixed patterns. Everything taken from the sentence is
    removed from `rest`, so what is left over is reported rather than silently ignored."""
    rest = f" {text.strip()} "
    rule: dict = {}
    questions: list[str] = []

    def take(pattern, flags=re.I):
        nonlocal rest
        match = re.search(pattern, rest, flags)
        if match:
            rest = rest[:match.start()] + " " + rest[match.end():]
        return match

    # action
    if take(rf"\b(?:{DENY_WORDS})\b"):
        rule["action"] = "DENY"
    elif take(rf"\b(?:{REVIEW_WORDS})\b"):
        rule["action"] = "REVIEW"
    else:
        rule["action"] = "REVIEW"
        questions.append("No action word (deny or review) found: assumed REVIEW, the safer choice.")
    # dates
    span = take(r"\bbetween\s+(\S+)\s+and\s+(\S+)") or take(r"\bfrom\s+(\d{4}-?\d{2}-?\d{2})\s+(?:to|through|until)\s+(\d{4}-?\d{2}-?\d{2})")
    if span and _date(span[1]) and _date(span[2]):
        rule["effective_from"], rule["effective_to"] = _date(span[1]), _date(span[2])
    q = _quarter(rest)
    if q and take(r"\b(?:in|during|for)?\s*20\d{2}\s*-?\s*Q[1-4]\b"):
        rule["effective_from"], rule["effective_to"] = q
    for pattern, key, shift in ((r"\b(?:from|starting|since|on or after|beginning)\s+(\d{4}-?\d{2}-?\d{2})", "effective_from", 0),
                                (r"\bafter\s+(\d{4}-?\d{2}-?\d{2})", "effective_from", 1),
                                (r"\b(?:until|through|thru|up to|ending|on or before)\s+(\d{4}-?\d{2}-?\d{2})", "effective_to", 0),
                                (r"\bbefore\s+(\d{4}-?\d{2}-?\d{2})", "effective_to", -1)):
        m = take(pattern)
        if m and _date(m[1]):
            day = R.day_number(_date(m[1]))
            rule[key] = R.day_text(R.shift_day(day, shift))
    # units
    both = take(r"\b(\d+)\s*(?:to|-|and)\s*(\d+)\s+units?\b")
    if both:
        rule["min_units"], rule["max_units"] = int(both[1]), int(both[2])
    for pattern, key, shift in ((r"\b(?:at most|no more than|up to|maximum of|not more than)\s+(\d+)\s+units?", "max_units", 0),
                                (r"\b(?:more than|over|above|exceed(?:s|ing)?|greater than)\s+(\d+)(?:\s+units?)?", "min_units", 1),
                                (r"\b(?:at least|minimum of|no fewer than)\s+(\d+)(?:\s+units?)?", "min_units", 0),
                                (r"\b(\d+)\s+(?:or more|or above|\+)\s*(?:units?)?", "min_units", 0),
                                (r"\b(?:fewer than|less than|under|below)\s+(\d+)(?:\s+units?)?", "max_units", -1),
                                (r"\b(\d+)\s+(?:or fewer|or less|or below)\s*(?:units?)?", "max_units", 0)):
        m = take(pattern)
        if m:
            rule[key] = int(m[1]) + shift
    # modifiers
    for pattern, key in ((r"\b(?:without|unless|lacking|missing|no)\s+modifiers?\s+((?:[0-9A-Za-z]{2}(?:\s*(?:,|or|and|/)\s*)?)+)", "modifiers_none"),
                         (r"\b(?:with|carrying|having|bearing|using)\s+modifiers?\s+((?:[0-9A-Za-z]{2}(?:\s*(?:,|or|and|/)\s*)?)+)", "modifiers_any"),
                         (r"\bmodifiers?\s+((?:[0-9A-Za-z]{2}(?:\s*(?:,|or|and|/)\s*)?)+)\s+(?:is|are)\s+present", "modifiers_any")):
        m = take(pattern)
        if m:
            rule[key] = [x.upper() for x in re.findall(r"[0-9A-Za-z]{2}", re.sub(r"\b(?:or|and)\b", " ", m[1], flags=re.I))]
    # sources
    sources = []
    for word, name in sorted(SOURCE_WORDS.items(), key=lambda kv: -len(kv[0])):
        if take(rf"\b{re.escape(word)}\b(?:\s+claims?)?"):
            sources.append(name)
    if sources:
        rule["sources"] = list(dict.fromkeys(sources))
    # providers
    m = take(r"\b(?:for|from|by)?\s*providers?\s+((?:[A-Za-z0-9_.-]+(?:\s*(?:,|or|and)\s*)?)+)")
    if m:
        rule["providers"] = [p for p in re.split(r"\s*(?:,|\bor\b|\band\b)\s*", m[1].strip()) if p]
    # codes (ranges first)
    codes = []
    for m in list(re.finditer(rf"\b({CODE})\s*(?:-|to|through)\s*({CODE})\b", rest, re.I)):
        codes.append(f"{m[1].upper()}-{m[2].upper()}")
    rest = re.sub(rf"\b{CODE}\s*(?:-|to|through)\s*{CODE}\b", " ", rest, flags=re.I)
    for m in list(re.finditer(rf"\b({CODE})\b", rest)):
        codes.append(m[1].upper())
    rest = re.sub(rf"\b{CODE}\b", " ", rest)
    if codes:
        rule["codes"] = list(dict.fromkeys(codes))
    else:
        questions.append("No code found: this rule would apply to every code. Confirm that is intended.")
    leftovers = [w for w in re.split(r"\s+", re.sub(r"\b(?:a|an|the|any|all|claims?|lines?|code|codes|procedure|when|if|that|which|is|are|with|on|of|to|and|or|for|in|per|billed|billing|units?|date|dates|of|service|please|rule|make|add|new|every|each)\b|[.,;:]", " ", rest, flags=re.I).strip()) if w]
    rule["message"] = text.strip()[:300]
    rule["citation"] = "drafted from: " + text.strip()[:200]
    rule["rule_id"] = _suggest_id(rule)
    rule["drafted_from"] = text.strip()[:500]
    if "min_units" not in rule and "max_units" not in rule and not rule.get("modifiers_any") and not rule.get("modifiers_none") \
            and not rule.get("providers") and not rule.get("effective_from") and not rule.get("effective_to") and not rule.get("sources") and codes:
        questions.append("The rule has only a code: it will act on every line with that code. Confirm that is intended.")
    return _check(Draft(rule, "template", leftovers, questions))


def _suggest_id(rule: dict) -> str:
    head = (rule.get("codes") or ["ANY"])[0].replace("-", "TO")
    tail = ("U" + str(rule["min_units"])) if rule.get("min_units") else ("M" + rule["modifiers_any"][0]) if rule.get("modifiers_any") else "R"
    return f"{rule.get('action', 'REVIEW')[0]}-{head}-{tail}"[:40]


def _check(draft: Draft) -> Draft:
    try:
        R.parse_rule(draft.rule)
    except R.RuleError as error:
        draft.problems = error.problems
    return draft


# LLM route -----------------------------------------------------------------------------

def draft_with_llm(text: str, transport: httpx.BaseTransport | None = None, key: str | None = None) -> Draft | None:
    """Ask the model for a rule dictionary. Returns None when no key is set or on any failure,
    so the caller falls back to the templates. `transport` is for tests."""
    key = key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    body = {"model": os.environ.get("PRECEPT_MODEL", MODEL), "max_tokens": 800, "system": SCHEMA_TEXT,
            "messages": [{"role": "user", "content": f"Turn this sentence into a rule: {text.strip()[:600]}"}]}
    try:
        with httpx.Client(transport=transport, timeout=30) as client:
            reply = client.post(API, json=body, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        reply.raise_for_status()
        raw = "".join(part.get("text", "") for part in reply.json()["content"])
        data = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        if not isinstance(data, dict):
            return None
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return None
    data = {k: v for k, v in data.items() if k in R.Rule.__dataclass_fields__ and k not in ("version", "priority")}
    data.setdefault("citation", "drafted from: " + text.strip()[:200])
    data["drafted_from"] = text.strip()[:500]
    if data.get("action") not in R.ACTIONS:
        data["action"] = "REVIEW"  # a model can never talk a rule into paying: only DENY or REVIEW exist
    draft = Draft(data, "llm", [], ["Written by a language model: read every field before saving."])
    _check(draft)
    return None if draft.problems else draft


def draft(text: str, transport: httpx.BaseTransport | None = None, use_llm: bool = True) -> Draft:
    """LLM when configured and valid, otherwise the offline templates."""
    if not isinstance(text, str) or not text.strip():
        raise R.RuleError(["write the rule in a sentence"])
    if len(text) > 1000:
        raise R.RuleError(["keep the sentence under 1000 characters"])
    return (use_llm and draft_with_llm(text, transport)) or draft_offline(text)
