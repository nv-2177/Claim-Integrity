"""Vectorised PTP and MUE engine: integer codes and sorted arrays, no per-line Python loops.

Input is a Polars frame of raw text columns (see COLUMNS) plus sequence_id. Output is one
result row per input line and one row per fired edit. Sentences are rendered on demand.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import polars as pl

from engine_rules import CompiledRules

COLUMNS = ("claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code",
           "modifiers", "units")
SOURCES = ("practitioner", "outpatient", "dme")
TABLE_NAMES = ("PRA", "OPH", "DME")
CODE_BASE = 36 ** 5
WIDE_GROUP = 64  # distinct codes in a same-day group above which pairs are found from the table side
DAY = 100_000_000

ANATOMIC = ("E1 E2 E3 E4 FA F1 F2 F3 F4 F5 F6 F7 F8 F9 TA T1 T2 T3 T4 T5 T6 T7 T8 T9 "
            "LT RT LC LD RC LM RI").split()
EM_ONLY = "24 25 27 57".split()
OTHER = "58 78 79 91 59 XE XP XS XU".split()
LISTED = ANATOMIC + EM_ONLY + OTHER
BIT = {m: 1 << i for i, m in enumerate(LISTED)}
ANATOMIC_MASK = sum(BIT[m] for m in ANATOMIC)
EM_MASK = sum(BIT[m] for m in EM_ONLY)
G0463_MASK = BIT["25"] | BIT["27"]  # D-12 addendum: G0463 on hospital outpatient lines
DISTINCT_MASK = sum(BIT[m] for m in "59 XE XP XS XU".split())
DISTINCT_FROM = 20240604  # D-12 addendum (Transmittal 12601): these are ignored on the codes below from this date of service


@dataclass
class Outcome:
    results: pl.DataFrame  # sequence_id, disposition, reason, no_mue
    edits: pl.DataFrame    # sequence_id, kind, rule_id, quarter, release, other_sequence_id, reviewable
    snapshot_id: str


class _Pairs:
    """Active PTP rows of one table, searchable by (pair, date)."""

    def __init__(self, columns: dict[str, np.ndarray]):
        live = (columns["indicator"] != 9) & (columns["effective"] != columns["deletion"])
        key = columns["key"][live]  # already sorted by (key, effective)
        self.unique, dense = np.unique(key, return_inverse=True)
        self.start = dense.astype(np.int64) * DAY + columns["effective"][live]
        self.end = columns["deletion"][live]
        self.indicator = columns["indicator"][live]

    def find(self, key: np.ndarray, day: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(found mask, indicator) of the row active for each pair on each day."""
        if not len(self.unique):
            return np.zeros(len(key), bool), np.zeros(len(key), np.int8)
        u = np.minimum(np.searchsorted(self.unique, key), len(self.unique) - 1)
        row = np.searchsorted(self.start, u * DAY + day, side="right") - 1
        found = ((self.unique[u] == key) & (row >= 0) & (self.start[row] // DAY == u)
                 & (self.end[row] >= day))
        return found, self.indicator[row]


class Engine:
    def __init__(self, snapshot, cache: dict | None = None, rules: list | None = None):
        """cache, keyed by the arrays' identity, lets a reload reuse unchanged indexes.
        rules (LoadedRule items) replaces the snapshot's custom rules, for tests and simulation."""
        self.snapshot_id = snapshot.snapshot_id
        self.synthetic = snapshot.synthetic
        self.ptp, self.mue, releases = {}, {}, []
        cache = {} if cache is None else cache
        for (quarter, table, kind), entry in snapshot.tables.items():
            qid = int(quarter[:4]) * 10 + int(quarter[5])
            t = TABLE_NAMES.index(table)
            columns = entry["columns"]
            releases.append((qid, t, kind, entry["release"], quarter))
            if kind == "mue":
                self.mue[qid, t] = (columns["code"], columns["value"], columns["mai"])
            else:
                mark = (quarter, table, entry.get("hash", id(columns["key"])))
                if mark not in cache:
                    cache[mark] = _Pairs(columns)
                self.ptp[qid, t] = cache[mark]
        self.release = {(q, t, kind): (r, name) for q, t, kind, r, name in releases}
        self.available = [q * 10 + t for (q, t) in self.mue if t == 2 or (q, t) in self.ptp]
        self._set_rules(list(snapshot.rules) if rules is None else list(rules))

    def _set_rules(self, rules: list) -> None:
        self.rules = rules
        self.compiled = CompiledRules(rules)
        self.rule_text = {(f"RULE-{r.rule.rule_id}", r.rule.version): r.rule for r in rules}

    def with_rules(self, rules: list) -> "Engine":
        """The same tables with a different set of custom rules (shares every table array)."""
        import copy
        other = copy.copy(self)
        other._set_rules(list(rules))
        return other

    # validation ----------------------------------------------------------

    def prepare(self, frame: pl.DataFrame) -> pl.DataFrame:
        """Normalise and validate (D-20, D-22). Adds typed columns and `quarantine`."""
        text = {c: pl.col(c).fill_null("").str.strip_chars() for c in COLUMNS if c != "modifiers"}
        f = frame.with_columns(**text).with_columns(
            source=pl.col("source").str.to_lowercase(), code=pl.col("code").str.to_uppercase(),
            raw_code=pl.col("code"),
            mods=pl.col("modifiers").fill_null("").str.to_uppercase().str.extract_all(r"\S+").list.unique(),
            raw_bad=pl.col("modifiers").fill_null("").str.extract_all(r"\S+").list.eval(
                ~pl.element().str.contains(r"^[0-9A-Za-z]{2}$")).list.any())
        compact = pl.col("dos").str.replace(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$", "${1}${2}${3}")
        f = f.with_columns(
            date=pl.when(compact.str.contains(r"^[0-9]{8}$")).then(compact).str.to_date("%Y%m%d", strict=False),
            qty=pl.when(pl.col("units").str.contains(r"^[0-9]+(\.0+)?$"))
            .then(pl.col("units")).cast(pl.Float64, strict=False),
            table=pl.col("source").replace_strict({s: i for i, s in enumerate(SOURCES)}, default=None,
                                                  return_dtype=pl.Int8),
            bad_mods=(pl.col("mods").list.len() > 4) | pl.col("raw_bad") | pl.col("mods").list.eval(
                ~pl.element().str.contains(r"^[0-9A-Z]{2}$")).list.any())
        f = f.with_columns(
            qid=pl.col("date").dt.year() * 10 + pl.col("date").dt.quarter(),
            day=(pl.col("date").dt.year() * 10000 + pl.col("date").dt.month().cast(pl.Int32) * 100
                 + pl.col("date").dt.day().cast(pl.Int32)))
        missing = pl.any_horizontal(*[pl.col(c) == "" for c in COLUMNS if c != "modifiers"])
        return f.with_columns(quarantine=(
            pl.when(missing).then(pl.lit("MISSING_FIELD"))
            .when(pl.col("table").is_null()).then(pl.lit("BAD_SOURCE"))
            .when(~pl.col("code").str.contains(r"^([0-9]{4}[0-9A-Z]|[A-Z][0-9]{4})$")
                  | ~pl.col("raw_code").str.contains(r"^([0-9]{4}[0-9A-Za-z]|[A-Za-z][0-9]{4})$")).then(pl.lit("BAD_CODE"))
            .when(pl.col("bad_mods")).then(pl.lit("BAD_MODIFIER"))
            .when(~pl.col("qty").is_between(1, 99999).fill_null(False)).then(pl.lit("BAD_UNITS"))
            .when(pl.col("date").is_null() | (pl.col("date").dt.year() < 1)).then(pl.lit("BAD_DATE"))
            .when(~(pl.col("qid") * 10 + pl.col("table")).is_in(self.available).fill_null(False))
            .then(pl.lit("NO_QUARTER"))))

    def _columns(self, good: pl.DataFrame) -> dict[str, np.ndarray]:
        numeric = pl.col("code").str.contains(r"^[0-9]{5}$")
        number = pl.when(numeric).then(pl.col("code")).cast(pl.Int32, strict=False)
        good = good.with_columns(
            cid=pl.col("code").str.to_integer(base=36),
            em=((pl.col("code").str.starts_with("Y") if self.synthetic else pl.lit(False))
                | number.is_between(99202, 99499)
                | number.is_between(92002, 92014)).fill_null(False),
            gid=pl.struct("table", "beneficiary", "provider", "day").rank("dense").cast(pl.Int64) - 1)
        mask = np.zeros(good.height, np.int64)
        held = (good.select("mods").with_row_index("i").explode("mods")
                .with_columns(bit=pl.col("mods").replace_strict(BIT, default=0, return_dtype=pl.Int64))
                .drop_nulls("mods"))
        np.add.at(mask, held["i"].to_numpy(), held["bit"].to_numpy())
        a = {name: good[name].to_numpy() for name in ("sequence_id", "cid", "gid", "day", "qid", "table", "code")}
        a["units"] = good["qty"].to_numpy().astype(np.int64)
        clinic = (good["code"] == "G0463").to_numpy() & (a["table"] == TABLE_NAMES.index("OPH"))
        a["mods"] = np.where(good["em"].to_numpy(), mask,
                             np.where(clinic, mask & ~EM_MASK | (mask & G0463_MASK), mask & ~EM_MASK))  # D-12
        a["cid"] = a["cid"].astype(np.int64)
        ignored = ((pl.col("code") == "77427") | (pl.col("code").str.starts_with("Y") if self.synthetic else pl.lit(False))
                   | number.is_between(92012, 92014) | number.is_between(99201, 99499))
        ignored = good.select(ignored.fill_null(False).alias("x"))["x"].to_numpy() & (a["day"] >= DISTINCT_FROM)
        a["mods"] = np.where(ignored, a["mods"] & ~DISTINCT_MASK, a["mods"])  # only the line that carries them
        return a

    # edits ----------------------------------------------------------------

    def _mue(self, a: dict) -> tuple[np.ndarray, np.ndarray]:
        """(over-limit mask, MAI) per line."""
        n = len(a["cid"])
        over, mai = np.zeros(n, bool), np.zeros(n, np.int8)
        _, group = np.unique(a["gid"] * CODE_BASE + a["cid"], return_inverse=True)
        total = np.bincount(group, weights=a["units"]).astype(np.int64)[group]
        for (qid, table), (codes, values, mais) in self.mue.items():
            rows = np.flatnonzero((a["qid"] == qid) & (a["table"] == table))
            if not len(rows):
                continue
            at = np.minimum(np.searchsorted(codes, a["cid"][rows]), len(codes) - 1)
            found = codes[at] == a["cid"][rows]
            rows, at = rows[found], at[found]
            counted = np.where(mais[at] == 1, a["units"][rows], total[rows])
            over[rows] = counted > values[at]
            mai[rows] = mais[at]
        return over, mai

    @staticmethod
    def _dense(a: dict, rep: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """All ordered pairs of entries within each (small) group."""
        if not len(rep):
            return rep, rep
        _, start, size = np.unique(a["gid"][rep], return_index=True, return_counts=True)
        per = np.repeat(size, size)
        one = np.repeat(np.arange(len(rep)), per)
        offset = np.arange(per.sum()) - np.repeat(np.cumsum(per) - per, per)
        two = np.repeat(np.repeat(start, size), per) + offset
        return rep[one], rep[two]

    def _wide(self, a: dict, rep: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Candidate pairs for big groups, found from the table side so memory follows the
        table's fan-out, not the square of the group size."""
        none = np.zeros(0, np.int64)
        if not len(rep):
            return none, none
        keys = a["gid"][rep] * CODE_BASE + a["cid"][rep]  # sorted
        ks, ls = [none], [none]
        for (qid, table), index in self.ptp.items():
            pick = np.flatnonzero((a["qid"][rep] == qid) & (a["table"][rep] == table))
            if not len(pick) or not len(index.unique):
                continue
            first = a["cid"][rep][pick] * CODE_BASE
            low = np.searchsorted(index.unique, first)
            high = np.searchsorted(index.unique, first + CODE_BASE)
            count = high - low
            owner = np.repeat(pick, count)
            at = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(low, count)
            second = index.unique[at] % CODE_BASE
            want = a["gid"][rep][owner] * CODE_BASE + second
            where = np.minimum(np.searchsorted(keys, want), len(keys) - 1)
            hit = keys[where] == want
            ks.append(rep[owner[hit]])
            ls.append(rep[where[hit]])
        return np.concatenate(ks), np.concatenate(ls)

    def _pairs(self, a: dict) -> pl.DataFrame:
        """Every (column-one line, column-two line) with an active edit, and whether bypassed."""
        empty = pl.DataFrame(schema={"k": pl.Int64, "l": pl.Int64, "indicator": pl.Int8})
        rows = np.flatnonzero(a["table"] != 2)
        if not len(rows):
            return empty.with_columns(bypass=pl.lit(False))
        # one entry per (group, code): duplicated lines do not multiply the search
        key = a["gid"][rows] * CODE_BASE + a["cid"][rows]
        _, first = np.unique(key, return_index=True)
        rep = rows[first]  # sorted by group, then code
        _, _, size = np.unique(a["gid"][rep], return_index=True, return_counts=True)
        wide = np.repeat(size > WIDE_GROUP, size)
        dense_k, dense_l = self._dense(a, rep[~wide])
        wide_k, wide_l = self._wide(a, rep[wide])
        k, l = np.concatenate([dense_k, wide_k]), np.concatenate([dense_l, wide_l])
        pair = a["cid"][k] * CODE_BASE + a["cid"][l]
        hits = []
        for (qid, table), index in self.ptp.items():
            pick = np.flatnonzero((a["qid"][k] == qid) & (a["table"][k] == table))
            if not len(pick):
                continue
            found, indicator = index.find(pair[pick], a["day"][k][pick])
            pick = pick[found]
            hits.append(pl.DataFrame({"gid": a["gid"][k[pick]], "c1": a["cid"][k[pick]],
                                      "c2": a["cid"][l[pick]], "indicator": indicator[found]}))
        if not hits:
            return empty.with_columns(bypass=pl.lit(False))
        lines = pl.DataFrame({"row": rows, "gid": a["gid"][rows], "cid": a["cid"][rows]})
        out = (pl.concat(hits)
               .join(lines.rename({"row": "k", "cid": "c1"}), on=["gid", "c1"])
               .join(lines.rename({"row": "l", "cid": "c2"}), on=["gid", "c2"])
               .select("k", "l", "indicator"))
        mk, ml = a["mods"][out["k"].to_numpy()], a["mods"][out["l"].to_numpy()]
        both = mk | ml
        shared = (mk & ml & ANATOMIC_MASK) != 0
        allowed = np.where(shared, (both & ~ANATOMIC_MASK) != 0, both != 0)  # D-13
        return out.with_columns(bypass=pl.Series((out["indicator"].to_numpy() == 1) & allowed))

    @staticmethod
    def _solve(n: int, k: np.ndarray, l: np.ndarray, over: np.ndarray) -> np.ndarray:
        """D-16 fixed point over unbypassed pairs: 1 payable, 0 not payable, -1 undecided."""
        state = np.where(over, 0, -1).astype(np.int8)
        incoming = np.bincount(l, minlength=n)
        while True:
            from_payable = np.bincount(l, weights=state[k] == 1, minlength=n) > 0
            from_dead = np.bincount(l, weights=state[k] == 0, minlength=n)
            open_ = state == -1
            lose, win = open_ & from_payable, open_ & (from_dead == incoming)
            if not (lose.any() or win.any()):
                return state
            state[lose], state[win] = 0, 1

    def run(self, frame: pl.DataFrame) -> Outcome:
        prepared = self.prepare(frame)
        good = prepared.filter(pl.col("quarantine").is_null())
        edits = [_EMPTY]
        no_mue = pl.DataFrame(schema={"sequence_id": pl.Int64, "no_mue": pl.Boolean})
        if good.height:
            a = self._columns(good)
            n = good.height
            over, mai = self._mue(a)
            no_mue = pl.DataFrame({"sequence_id": a["sequence_id"], "no_mue": mai == 0},
                                  schema={"sequence_id": pl.Int64, "no_mue": pl.Boolean})
            pairs = self._pairs(a)
            k, l = pairs["k"].to_numpy(), pairs["l"].to_numpy()
            skip = pairs["bypass"].to_numpy()
            state = self._solve(n, k[~skip], l[~skip], over)
            hit = np.zeros(n, bool)
            hit[l[~skip & (state[k] == 1)]] = True
            edits += [self._mue_rows(a, np.flatnonzero(over), mai),
                      self._ptp_rows(a, k, l, skip, state, hit), self.compiled.rows(good, a)]
        fired = pl.concat([e for e in edits if e.height] or [_EMPTY]).sort("sequence_id", "kind", "rule_id")
        flags = fired.group_by("sequence_id").agg(
            deny=pl.col("kind").is_in(["PTP", "MUE", "CUSTOM"]).any(), loop=(pl.col("kind") == "CYCLE").any(),
            review=(pl.col("kind") == "CUSTOM_REVIEW").any())
        no_quarter = pl.col("quarantine") == "NO_QUARTER"
        results = (prepared.select("sequence_id", "quarantine")
                   .join(flags, on="sequence_id", how="left", maintain_order="left")
                   .join(no_mue, on="sequence_id", how="left", maintain_order="left")
                   .select("sequence_id", pl.col("no_mue").fill_null(False),
                           reason=pl.when(pl.col("quarantine").is_not_null()).then(pl.col("quarantine"))
                           .when(~pl.col("deny").fill_null(False) & pl.col("loop").fill_null(False))
                           .then(pl.lit("EDIT_LOOP"))
                           .when(~pl.col("deny").fill_null(False) & pl.col("review").fill_null(False))
                           .then(pl.lit("CUSTOM_REVIEW")),
                           disposition=(
                       pl.when(no_quarter).then(pl.lit("NOT_EVALUABLE"))
                       .when(pl.col("quarantine").is_not_null()).then(pl.lit("QUARANTINED"))
                       .when(pl.col("deny")).then(pl.lit("DENY"))
                       .when(pl.col("loop") | pl.col("review")).then(pl.lit("NOT_EVALUABLE")).otherwise(pl.lit("PAY")))))
        return Outcome(results, fired, self.snapshot_id)

    def _meta(self, a: dict, rows: np.ndarray, kind: str) -> pl.DataFrame:
        qid, table = a["qid"][rows], a["table"][rows]
        items = [(q, t, r, name) for (q, t, k), (r, name) in self.release.items() if k == kind]
        lookup = pl.DataFrame(items, schema={"qid": pl.Int32, "table": pl.Int8, "release": pl.Int32,
                                             "quarter": pl.String}, orient="row")
        return (pl.DataFrame({"qid": qid, "table": table},
                             schema={"qid": pl.Int32, "table": pl.Int8})
                .join(lookup, on=["qid", "table"], how="left", maintain_order="left"))

    def _mue_rows(self, a: dict, rows: np.ndarray, mai: np.ndarray) -> pl.DataFrame:
        meta = self._meta(a, rows, "mue")
        name = pl.col("table").replace_strict(dict(enumerate(TABLE_NAMES)), return_dtype=pl.String)
        return meta.with_columns(
            sequence_id=pl.Series(a["sequence_id"][rows], dtype=pl.Int64),
            code=pl.Series(a["code"][rows], dtype=pl.String),
            reviewable=pl.Series(mai[rows] != 2, dtype=pl.Boolean),
        ).select("sequence_id", kind=pl.lit("MUE"), rule_id=pl.concat_str([pl.lit("MUE"), name, "code"], separator="-"),
                 quarter="quarter", release="release", other_sequence_id=pl.lit(None, pl.Int64),
                 reviewable="reviewable", rule_version=pl.lit(None, pl.Int32))

    def _ptp_rows(self, a, k, l, skip, state, hit) -> pl.DataFrame:
        deny = ~skip & (state[k] == 1)
        bypass = skip & (state[k] != 0)
        loop = ~skip & (state[k] == -1) & (state[l] == -1) & ~hit[l]  # only a line left undecided
        parts = []
        for kind, mask in (("PTP", deny), ("BYPASS", bypass), ("CYCLE", loop)):
            first, second = k[mask], l[mask]
            meta = self._meta(a, second, "ptp")
            parts.append(meta.with_columns(
                l=pl.Series(second, dtype=pl.Int64), c1=pl.Series(a["code"][first], dtype=pl.String),
                c2=pl.Series(a["code"][second], dtype=pl.String),
                sequence_id=pl.Series(a["sequence_id"][second], dtype=pl.Int64),
                other=pl.Series(a["sequence_id"][first], dtype=pl.Int64), kind=pl.lit(kind)))
        name = pl.col("table").replace_strict(dict(enumerate(TABLE_NAMES)), return_dtype=pl.String)
        rows = pl.concat(parts).with_columns(
            rule_id=pl.concat_str([pl.lit("PTP"), name, "c1", "c2"], separator="-"))
        rows = rows.group_by("sequence_id", "kind", "rule_id", "quarter", "release").agg(
            other_sequence_id=pl.col("other").min())
        # a rule that denies a line is not also reported as bypassed for it
        denied = rows.filter(pl.col("kind") == "PTP").select("sequence_id", "rule_id", kind=pl.lit("BYPASS"))
        rows = rows.join(denied, on=["sequence_id", "rule_id", "kind"], how="anti")
        return rows.select("sequence_id", "kind", "rule_id", "quarter", "release", "other_sequence_id",
                           reviewable=pl.lit(False), rule_version=pl.lit(None, pl.Int32))


_EMPTY = pl.DataFrame(schema={
    "sequence_id": pl.Int64, "kind": pl.String, "rule_id": pl.String, "quarter": pl.String,
    "release": pl.Int32, "other_sequence_id": pl.Int64, "reviewable": pl.Boolean, "rule_version": pl.Int32})

REASONS = {
    "MISSING_FIELD": "a required field is empty", "BAD_SOURCE": "the claim source is not recognised",
    "BAD_CODE": "the procedure code is not a valid code", "BAD_MODIFIER": "the modifiers are not valid",
    "BAD_UNITS": "units are not a whole number from 1 to 99999",
    "BAD_DATE": "the date of service is not a real date",
    "NO_QUARTER": "no table is held for this date of service and claim source, so the line cannot be evaluated",
    "CUSTOM_REVIEW": "a custom rule asks for this line to be reviewed by a person",
    "EDIT_LOOP": "the edits among these lines form a loop (D-29), so the line cannot be evaluated; review by hand",
}


def explain(edit: dict, rules: dict | None = None) -> str:
    """Plain-language sentence for one edit row. `rules` maps (rule_id, version) to the Rule."""
    if edit["kind"] in ("CUSTOM", "CUSTOM_REVIEW", "SHADOW_DENY", "SHADOW_REVIEW"):
        rule = (rules or {}).get((edit["rule_id"], edit["rule_version"]))
        what = {"CUSTOM": "denies this line", "CUSTOM_REVIEW": "sends this line for review",
                "SHADOW_DENY": "would deny this line (shadow mode: no effect)",
                "SHADOW_REVIEW": "would send this line for review (shadow mode: no effect)"}[edit["kind"]]
        text = f"Custom rule {edit['rule_id'][5:]} version {edit['rule_version']} {what}"
        return text + (f": {rule.message or rule.citation}" if rule else ".")
    version = f"{edit['quarter']} release {edit['release']}"
    parts = edit["rule_id"].split("-")
    if edit["kind"] == "MUE":
        appeal = "; reviewable on appeal" if edit["reviewable"] else "; not appealable"
        return f"Units for {parts[2]} exceed the MUE limit ({version}){appeal}."
    first, second = parts[2], parts[3]
    if edit["kind"] == "PTP":
        return f"{second} is not payable with {first} on the same day ({version})."
    if edit["kind"] == "BYPASS":
        return (f"The edit pairing {second} with {first} was bypassed by a modifier ({version}). "
                "Marked for audit: a modifier does not prove the service was justified.")
    return f"The edits around {first} and {second} form a loop ({version}); review by hand."
