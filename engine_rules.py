"""Custom rules inside the vectorised engine (DATA.md D-39 to D-46).

Rules are compiled once per snapshot into arrays. Rules naming exact codes are found with
one sorted search per line; rules with ranges or no code are checked one rule at a time
over the whole batch. All conditions are then tested on (line, rule) pairs at once.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from rules import OPEN_FROM, OPEN_TO, RuleError, MAX_RULE_MODIFIERS, code_spans, day_number
from schemas import LoadedRule

KINDS = {("active", "DENY"): "CUSTOM", ("active", "REVIEW"): "CUSTOM_REVIEW",
         ("shadow", "DENY"): "SHADOW_DENY", ("shadow", "REVIEW"): "SHADOW_REVIEW"}
SOURCE_BIT = {"practitioner": 1, "outpatient": 2, "dme": 4}
BIG = 1 << 40


class CompiledRules:
    def __init__(self, loaded: list[LoadedRule]):
        self.rules = sorted(loaded, key=lambda r: (r.rule.rule_id, r.rule.version))
        n = len(self.rules)
        vocab = sorted({m for r in self.rules for m in r.rule.modifiers_any + r.rule.modifiers_none})
        if len(vocab) > MAX_RULE_MODIFIERS:
            raise RuleError([f"the live rules name {len(vocab)} different modifiers; at most {MAX_RULE_MODIFIERS} are supported"])
        self.vocab = {m: 1 << i for i, m in enumerate(vocab)}
        self.n = n
        self.kind = np.array([KINDS[r.mode, r.rule.action] for r in self.rules] or [""], dtype=object)
        self.name = np.array([f"RULE-{r.rule.rule_id}" for r in self.rules] or [""], dtype=object)
        self.version = np.array([r.rule.version for r in self.rules] or [0], np.int32)
        self.sources = np.array([sum(SOURCE_BIT[s] for s in r.rule.sources) or 7 for r in self.rules] or [7], np.int64)
        self.any_mask = np.array([sum(self.vocab[m] for m in r.rule.modifiers_any) for r in self.rules] or [0], np.int64)
        self.none_mask = np.array([sum(self.vocab[m] for m in r.rule.modifiers_none) for r in self.rules] or [0], np.int64)
        self.umin = np.array([r.rule.min_units or 1 for r in self.rules] or [1], np.int64)
        self.umax = np.array([r.rule.max_units or 99999 for r in self.rules] or [99999], np.int64)
        self.dfrom = np.array([day_number(r.rule.effective_from) or OPEN_FROM for r in self.rules] or [0], np.int64)
        self.dto = np.array([day_number(r.rule.effective_to) or OPEN_TO for r in self.rules] or [OPEN_TO], np.int64)
        self.providers = [set(r.rule.providers) for r in self.rules]
        pairs = []   # (cid, rule) for exact codes
        self.wide = []  # (rule, [(shape id, low, high)] or None for any code)
        for i, r in enumerate(self.rules):
            if not r.rule.codes:
                self.wide.append((i, None))
                continue
            exact = [c for c in r.rule.codes if "-" not in c]
            ranges = [c for c in r.rule.codes if "-" in c]
            pairs += [(int(c, 36), i) for c in exact]
            if ranges:
                self.wide.append((i, [((0 if s == "N" else int(s, 36)), lo, hi) for s, lo, hi in code_spans(tuple(ranges))]))
        pairs.sort()
        self.pair_cid = np.array([p[0] for p in pairs], np.int64)
        self.pair_rule = np.array([p[1] for p in pairs], np.int64)
        self.any_provider = any(self.providers)
        self.any_range = any(spans is not None and spans for _, spans in self.wide)

    def rows(self, good: pl.DataFrame, a: dict) -> pl.DataFrame:
        """Edit rows for every rule hit; `a` holds the arrays built from `good`."""
        empty = _empty()
        if not self.n or not len(a["cid"]):
            return empty
        units, day, table, cid = a["units"], a["day"], a["table"], a["cid"]
        rmask = np.zeros(len(cid), np.int64)
        if self.vocab:
            held = (good.select("mods").with_row_index("i").explode("mods")
                    .with_columns(bit=pl.col("mods").replace_strict(self.vocab, default=0, return_dtype=pl.Int64))
                    .drop_nulls("mods"))
            np.add.at(rmask, held["i"].to_numpy(), held["bit"].to_numpy())
        provider_id = None
        if self.any_provider:
            names = good["provider"].unique().to_list()
            ids = {p: i for i, p in enumerate(names)}
            provider_id = good["provider"].replace_strict(ids, return_dtype=pl.Int64).to_numpy()
            allowed = np.array(sorted(i * BIG + ids[p] for i, ps in enumerate(self.providers) for p in ps if p in ids), np.int64)
        code = None
        if self.any_range:
            c = good["code"]
            number = pl.when(c.str.contains(r"^[0-9]{5}$")).then(c.cast(pl.Int32, strict=False)).when(
                c.str.contains(r"^[A-Z][0-9]{4}$")).then(c.str.slice(1).cast(pl.Int32, strict=False))
            shape = pl.when(c.str.contains(r"^[0-9]{5}$")).then(pl.lit(0)).when(
                c.str.contains(r"^[A-Z][0-9]{4}$")).then(c.str.slice(0, 1).str.to_integer(base=36)).otherwise(pl.lit(-1))
            code = good.select(shape=shape.cast(pl.Int32), number=number.fill_null(-1)).to_numpy()

        def test(L, R):
            ok = ((self.sources[R] >> table[L].astype(np.int64)) & 1) == 1
            ok &= (units[L] >= self.umin[R]) & (units[L] <= self.umax[R])
            ok &= (day[L] >= self.dfrom[R]) & (day[L] <= self.dto[R])
            ok &= (self.any_mask[R] == 0) | ((rmask[L] & self.any_mask[R]) != 0)
            ok &= (rmask[L] & self.none_mask[R]) == 0
            if provider_id is not None:
                has = np.array([bool(p) for p in self.providers])[R]
                ok &= ~has | np.isin(R * BIG + provider_id[L], allowed)
            return ok

        lines, rules = [], []
        if len(self.pair_cid):
            low = np.searchsorted(self.pair_cid, cid, "left")
            high = np.searchsorted(self.pair_cid, cid, "right")
            count = high - low
            L = np.repeat(np.arange(len(cid)), count)
            at = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(low, count)
            R = self.pair_rule[at]
            keep = test(L, R)
            lines.append(L[keep])
            rules.append(R[keep])
        for i, spans in self.wide:
            if spans is None:
                L = np.arange(len(cid))
            else:
                hit = np.zeros(len(cid), bool)
                for shape, lo, hi in spans:
                    hit |= (code[:, 0] == shape) & (code[:, 1] >= lo) & (code[:, 1] <= hi)
                L = np.flatnonzero(hit)
            R = np.full(len(L), i, np.int64)
            keep = test(L, R)
            lines.append(L[keep])
            rules.append(R[keep])
        L, R = np.concatenate(lines or [np.zeros(0, np.int64)]), np.concatenate(rules or [np.zeros(0, np.int64)])
        if not len(L):
            return empty
        unique = np.unique(L * (self.n + 1) + R)  # a line caught twice by one rule counts once
        L, R = unique // (self.n + 1), unique % (self.n + 1)
        qid = a["qid"][L]
        return pl.DataFrame({
            "sequence_id": a["sequence_id"][L], "kind": self.kind[R].astype(str), "rule_id": self.name[R].astype(str),
            "quarter": [f"{q // 10}Q{q % 10}" for q in qid.tolist()], "release": np.zeros(len(L), np.int32),
            "other_sequence_id": pl.Series([None] * len(L), dtype=pl.Int64),
            "reviewable": np.zeros(len(L), bool), "rule_version": self.version[R]},
            schema={"sequence_id": pl.Int64, "kind": pl.String, "rule_id": pl.String, "quarter": pl.String,
                    "release": pl.Int32, "other_sequence_id": pl.Int64, "reviewable": pl.Boolean,
                    "rule_version": pl.Int32})


def _empty() -> pl.DataFrame:
    return pl.DataFrame(schema={"sequence_id": pl.Int64, "kind": pl.String, "rule_id": pl.String,
                                "quarter": pl.String, "release": pl.Int32, "other_sequence_id": pl.Int64,
                                "reviewable": pl.Boolean, "rule_version": pl.Int32})
