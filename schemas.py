"""Typed contracts shared by every module. Types only: no validation or matching logic,
so reference.py and engine.py can both import this and stay independent."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class Source(str, Enum):
    """Claim source; selects the table type (DATA.md D-02)."""
    PRACTITIONER = "practitioner"
    OUTPATIENT = "outpatient"
    DME = "dme"


class TableType(str, Enum):
    PRA = "PRA"
    OPH = "OPH"
    DME = "DME"


class Disposition(str, Enum):
    PAY = "PAY"
    DENY = "DENY"
    NOT_EVALUABLE = "NOT_EVALUABLE"  # a valid line the engine cannot decide: see its reason
    QUARANTINED = "QUARANTINED"      # invalid input only


class EditType(str, Enum):
    PTP = "PTP"
    PTP_BYPASS = "BYPASS"
    PTP_CYCLE = "CYCLE"
    MUE = "MUE"
    CUSTOM = "CUSTOM"                  # a custom rule with action DENY fired
    CUSTOM_REVIEW = "CUSTOM_REVIEW"    # a custom rule with action REVIEW fired
    SHADOW_DENY = "SHADOW_DENY"        # shadow mode: reported, never changes the outcome
    SHADOW_REVIEW = "SHADOW_REVIEW"


class Quarantine(str, Enum):
    """Reasons, listed in the order they are checked (DATA.md D-20)."""
    MISSING_FIELD = "MISSING_FIELD"
    BAD_SOURCE = "BAD_SOURCE"
    BAD_CODE = "BAD_CODE"
    BAD_MODIFIER = "BAD_MODIFIER"
    BAD_UNITS = "BAD_UNITS"
    BAD_DATE = "BAD_DATE"


class NotEvaluable(str, Enum):
    """Why a valid line cannot be decided or needs a person (DATA.md D-20, D-29, D-44)."""
    NO_QUARTER = "NO_QUARTER"
    EDIT_LOOP = "EDIT_LOOP"
    CUSTOM_REVIEW = "CUSTOM_REVIEW"


class RuleState(str, Enum):
    DRAFT = "draft"
    TESTED = "tested"
    APPROVED = "approved"
    SHADOW = "shadow"
    ACTIVE = "active"
    RETIRED = "retired"


@dataclass(frozen=True)
class ClaimLine:
    """A claim line as received. Fields are raw text until validated."""
    claim_id: str
    line_id: str
    beneficiary: str
    provider: str
    dos: str
    source: str
    code: str
    modifiers: tuple[str, ...]
    units: str
    sequence_id: int = 0
    synthetic_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class PTPRow:
    quarter: str
    release: int
    table: TableType
    column_one: str
    column_two: str
    effective_date: date
    deletion_date: date | None
    modifier_indicator: int


@dataclass(frozen=True)
class MUERow:
    quarter: str
    release: int
    table: TableType
    code: str
    value: int
    mai: int


@dataclass(frozen=True)
class EditHit:
    edit_type: EditType
    rule_id: str
    quarter: str
    release: int
    rule_version: int | None = None
    other_sequence_id: int | None = None
    reviewable: bool = False


@dataclass(frozen=True)
class Result:
    sequence_id: int
    disposition: Disposition
    edits: tuple[EditHit, ...]
    snapshot_id: str
    reason: Quarantine | NotEvaluable | None = None
    pairs_checked: tuple[tuple[str, str], ...] = ()
    version: int = 1
    supersedes: int | None = None


@dataclass(frozen=True)
class Rule:
    """A custom rule's body: data only, never executable code, never edited once saved.
    Lifecycle (state, author, approver) lives beside it, not in it. `codes` hold exact
    codes or ranges like "99202-99499"; empty tuples mean "any"."""
    rule_id: str
    version: int
    sources: tuple[str, ...] = ()
    providers: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()
    modifiers_any: tuple[str, ...] = ()   # fires only if the line has at least one of these
    modifiers_none: tuple[str, ...] = ()  # fires only if the line has none of these
    min_units: int | None = None
    max_units: int | None = None
    effective_from: str | None = None     # date of service, YYYY-MM-DD, inclusive
    effective_to: str | None = None
    action: str = "REVIEW"                # DENY or REVIEW: custom rules can only add scrutiny
    message: str = ""
    citation: str = ""
    priority: int = 100
    drafted_from: str = ""


@dataclass(frozen=True)
class LoadedRule:
    """A rule as it sits in a snapshot: mode is "active" or "shadow" (reported, no effect)."""
    rule: Rule
    mode: str = "active"


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    releases: tuple[tuple[str, TableType, str, int], ...]  # quarter, table, "PTP"|"MUE", release
    rules: tuple[tuple[str, int], ...]  # rule_id, version
    content_hash: str
