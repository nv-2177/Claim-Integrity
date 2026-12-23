"""Rule lifecycle: versions with history, tests, approval, shadow mode, activation, rollback.

draft -> tested -> approved -> shadow -> active -> retired. A saved version never changes;
editing makes a new draft version. Gates (D-43): only generated tests that pass move a
version to tested; the approver must be someone other than the author; activation needs the
tested and the simulated body to be exactly the one being activated. Every change is written
to the hash-chained audit log and rebinds the active snapshot, so any past decision can be
replayed with the rules that were live.
"""
from __future__ import annotations

import hashlib
import json
from typing import Callable

import polars as pl

import rules as R
from reference import Tables, evaluate as reference_evaluate
from schemas import ClaimLine, LoadedRule
from store import Store, StoreError

STATES = ("draft", "tested", "approved", "shadow", "active", "retired")


class RuleBookError(Exception):
    pass


class RuleBook:
    def __init__(self, store: Store, context: Callable, switch: Callable):
        """context() -> (Engine, LoadedSnapshot) in service; switch(snapshot_id, actor)
        makes a new snapshot live (it runs the engine-agreement check first)."""
        self.store, self.context, self.switch = store, context, switch
        self._tables: tuple[str, object] | None = None

    def _reference_tables(self, snapshot):
        """Plain-dictionary tables for the reference engine, built once per snapshot."""
        if self._tables is None or self._tables[0] != snapshot.snapshot_id:
            self._tables = (snapshot.snapshot_id, Tables(snapshot))
        return self._tables[1]

    # reading ---------------------------------------------------------------------

    def _rows(self, db, rule_id=None):
        if rule_id is None:
            return db.execute("SELECT * FROM rule_versions ORDER BY rule_id, version").fetchall()
        return db.execute("SELECT * FROM rule_versions WHERE rule_id=? ORDER BY version", (rule_id,)).fetchall()

    def _one(self, db, rule_id: str, version: int):
        row = db.execute("SELECT * FROM rule_versions WHERE rule_id=? AND version=?", (rule_id, version)).fetchone()
        if row is None:
            raise RuleBookError(f"no rule {rule_id} version {version}")
        return row

    @staticmethod
    def _summary(row) -> dict:
        body = json.loads(row["body"])
        return {"rule_id": row["rule_id"], "version": row["version"], "state": row["state"], "author": row["author"],
                "approver": row["approver"], "created_at": row["created_at"], "body_hash": row["body_hash"][:12],
                "tested": row["tested_hash"] == row["body_hash"], "simulated": row["simulated_hash"] == row["body_hash"],
                "description": R.describe(R.parse_rule(body, row["version"])), **{k: body[k] for k in ("action", "citation")}}

    def list_rules(self) -> list[dict]:
        with self.store._transaction() as db:
            latest: dict[str, dict] = {}
            for row in self._rows(db):
                latest[row["rule_id"]] = self._summary(row)
        return list(latest.values())

    def history(self, rule_id: str) -> dict:
        with self.store._transaction() as db:
            rows = self._rows(db, rule_id)
            if not rows:
                raise RuleBookError(f"no rule {rule_id}")
            events = db.execute("SELECT version, at, actor, event, detail FROM rule_events WHERE rule_id=? ORDER BY seq",
                                (rule_id,)).fetchall()
        return {"rule_id": rule_id, "versions": [{**self._summary(r), "body": json.loads(r["body"])} for r in rows],
                "events": [{**dict(e), "detail": json.loads(e["detail"])} for e in events]}

    def diff(self, rule_id: str, a: int, b: int) -> dict:
        """Two versions of one rule, field by field, with the plain-language sentence for each."""
        ra, rb = self.rule(rule_id, a), self.rule(rule_id, b)
        da, db_ = R.rule_to_dict(ra), R.rule_to_dict(rb)
        fields = [{"field": k, "a": da[k], "b": db_[k], "changed": da[k] != db_[k]} for k in da if k not in ("drafted_from",)]
        return {"rule_id": rule_id, "a": {"version": a, "says": R.describe(ra)}, "b": {"version": b, "says": R.describe(rb)},
                "fields": fields, "changed_fields": [f["field"] for f in fields if f["changed"]]}

    def rule(self, rule_id: str, version: int) -> R.Rule:
        with self.store._transaction() as db:
            row = self._one(db, rule_id, version)
        return R.rule_from_json(row["body"], version)

    def live(self) -> list[LoadedRule]:
        """Rules bound to the snapshot in service."""
        return list(self.context()[1].rules)

    # writing ---------------------------------------------------------------------

    def _event(self, db, rule_id, version, actor, event, detail=None):
        detail = detail or {}
        db.execute("INSERT INTO rule_events(rule_id, version, at, actor, event, detail) VALUES(?,?,?,?,?,?)",
                   (rule_id, version, _now(), actor, event, json.dumps(detail, sort_keys=True)))
        self.store._audit(db, actor, f"rule_{event}", {"rule_id": rule_id, "version": version, **detail})

    @staticmethod
    def _person(name: str, what: str) -> str:
        if not isinstance(name, str) or not name.strip():
            raise RuleBookError(f"{what} must be named")
        return name.strip()

    def create(self, data: dict, author: str, drafted_from: str = "") -> tuple[str, int]:
        """Save a new draft: version 1, or the next version of an existing rule."""
        author = self._person(author, "the author")
        probe = dict(data, drafted_from=drafted_from or data.get("drafted_from", ""))
        rule_id = R.parse_rule(probe).rule_id
        with self.store._transaction() as db:
            rows = self._rows(db, rule_id)
            version = rows[-1]["version"] + 1 if rows else 1
            rule = R.parse_rule(probe, version)
            body = R.rule_json(rule)
            digest = hashlib.sha256(body.encode()).hexdigest()
            if rows and rows[-1]["body_hash"] == digest:
                raise RuleBookError("this is identical to the latest version: nothing to save")
            db.execute("INSERT INTO rule_versions(rule_id, version, body, body_hash, state, author, created_at) "
                       "VALUES(?,?,?,?,?,?,?)", (rule_id, version, body, digest, "draft", author, _now()))
            self._event(db, rule_id, version, author, "created", {"body_hash": digest})
        return rule_id, version

    def _others(self, rule_id: str) -> list[R.Rule]:
        """The rules a candidate is compared with: live ones plus the latest unretired draft/tested/approved."""
        found: dict[str, R.Rule] = {}
        with self.store._transaction() as db:
            for row in self._rows(db):
                if row["rule_id"] != rule_id and row["state"] != "retired":
                    found[row["rule_id"]] = R.rule_from_json(row["body"], row["version"])
        return list(found.values())

    def check(self, rule_id: str, version: int) -> list[dict]:
        """Duplicate, overlap, contradiction, shadowed and CMS-covered findings, each with an example."""
        rule = self.rule(rule_id, version)
        return [f.as_dict() for f in R.analyze(rule, self._others(rule_id), self.context()[0])]

    def _with(self, rule: R.Rule) -> list[LoadedRule]:
        """The live rules with this one added in active mode (replacing its own older version)."""
        return [l for l in self.live() if l.rule.rule_id != rule.rule_id] + [LoadedRule(rule, "active")]

    def test(self, rule_id: str, version: int, actor: str) -> dict:
        """Generate boundary tests, run both engines, and move the version to tested if all pass."""
        actor = self._person(actor, "the person running tests")
        rule = self.rule(rule_id, version)
        engine, snapshot = self.context()
        with self.store._transaction() as db:
            row = self._one(db, rule_id, version)
            if row["state"] not in ("draft", "tested"):
                raise RuleBookError(f"only draft or tested versions can be tested, this one is {row['state']}")
        try:
            tests, notes = R.generate_tests(rule, R.held_windows(engine))
        except R.RuleError as error:
            return self._test_report(rule_id, version, actor, False, 0, [str(error)], [], row["body_hash"])
        loaded = self._with(rule)
        lines = [t.line for t in tests]
        frame = pl.DataFrame(lines, schema={c: pl.String for c in _COLUMNS}).with_columns(
            sequence_id=pl.int_range(1, len(lines) + 1, dtype=pl.Int64))
        outcome = engine.with_rules(loaded).run(frame)
        fired = {s for s, k, r, v in outcome.edits.select("sequence_id", "kind", "rule_id", "rule_version").iter_rows()
                 if r == f"RULE-{rule_id}" and v == version and k in ("CUSTOM", "CUSTOM_REVIEW")}
        expected = reference_evaluate(snapshot, [
            ClaimLine(t.line["claim_id"], t.line["line_id"], t.line["beneficiary"], t.line["provider"], t.line["dos"],
                      t.line["source"], t.line["code"], tuple(t.line["modifiers"].split()), t.line["units"], i)
            for i, t in enumerate(tests, 1)], loaded, self._reference_tables(snapshot))
        ref_fired = {r.sequence_id for r in expected for e in r.edits
                     if e.rule_id == f"RULE-{rule_id}" and e.rule_version == version
                     and e.edit_type.value in ("CUSTOM", "CUSTOM_REVIEW")}
        failures = []
        for i, t in enumerate(tests, 1):
            if (i in fired) != t.expect_fire:
                failures.append(f"fast engine: {t.label}: expected {'fire' if t.expect_fire else 'no fire'}")
            if (i in ref_fired) != t.expect_fire:
                failures.append(f"reference engine: {t.label}: expected {'fire' if t.expect_fire else 'no fire'}")
        return self._test_report(rule_id, version, actor, not failures, len(tests), failures, notes, row["body_hash"],
                                 [{"label": t.label, "expect_fire": t.expect_fire, "line": t.line} for t in tests])

    def _test_report(self, rule_id, version, actor, passed, count, failures, notes, body_hash, cases=()):
        with self.store._transaction() as db:
            if passed:
                db.execute("UPDATE rule_versions SET state='tested', tested_hash=? WHERE rule_id=? AND version=?",
                           (body_hash, rule_id, version))
            self._event(db, rule_id, version, actor, "tests_passed" if passed else "tests_failed",
                        {"tests": count, "failures": failures[:10], "notes": notes})
        return {"passed": passed, "tests": count, "failures": failures, "notes": notes, "cases": list(cases)}

    def simulate(self, rule_id: str, version: int, frame: pl.DataFrame, actor: str) -> dict:
        """Old versus new on `frame`: what changes if this version goes live."""
        actor = self._person(actor, "the person simulating")
        rule = self.rule(rule_id, version)
        engine, _ = self.context()
        report = R.simulate(engine, self.live(), self._with(rule), frame)
        report["rule"] = f"{rule_id} v{version}"
        with self.store._transaction() as db:
            row = self._one(db, rule_id, version)
            db.execute("UPDATE rule_versions SET simulated_hash=? WHERE rule_id=? AND version=?",
                       (row["body_hash"], rule_id, version))
            self._event(db, rule_id, version, actor, "simulated", {
                "lines": report["lines"], "changed": report["changed_lines"], "weaker_than_cms": report["outcomes_weaker_than_cms"]})
        return report

    def approve(self, rule_id: str, version: int, approver: str) -> None:
        approver = self._person(approver, "the approver")
        blocking = [f for f in self.check(rule_id, version) if f["severity"] == "block"]
        with self.store._transaction() as db:
            row = self._one(db, rule_id, version)
            if row["state"] != "tested" or row["tested_hash"] != row["body_hash"]:
                raise RuleBookError("only a version whose generated tests passed can be approved")
            if approver.casefold() == row["author"].casefold():
                raise RuleBookError("the author cannot approve their own rule")
            if blocking:
                raise RuleBookError("blocked by: " + "; ".join(f["message"] for f in blocking))
            db.execute("UPDATE rule_versions SET state='approved', approver=? WHERE rule_id=? AND version=?",
                       (approver, rule_id, version))
            self._event(db, rule_id, version, approver, "approved", {"author": row["author"]})

    # going live ------------------------------------------------------------------

    def _live_refs(self, db) -> list[tuple]:
        return [(r["rule_id"], r["version"], "shadow" if r["state"] == "shadow" else "active")
                for r in self._rows(db) if r["state"] in ("active", "shadow")]

    def _change(self, actor: str, rule_id: str, version: int, event: str, mutate: Callable) -> str:
        """Apply `mutate(db)` and rebind the snapshot; undo the state change if the switch fails."""
        with self.store._transaction() as db:
            before = [dict(r) for r in self._rows(db, rule_id)]
            mutate(db)
            self._event(db, rule_id, version, actor, event)
            refs = self._live_refs(db)
        try:
            snapshot = self.store.derive_snapshot(self.store.active(), refs, actor)
            return self.switch(snapshot, actor)
        except Exception:
            with self.store._transaction() as db:
                for row in before:
                    db.execute("UPDATE rule_versions SET state=?, approver=?, was_active=? WHERE rule_id=? AND version=?",
                               (row["state"], row["approver"], row["was_active"], rule_id, row["version"]))
                self._event(db, rule_id, version, actor, f"{event}_undone")
            raise

    def _ready(self, db, rule_id, version, allowed) -> dict:
        row = self._one(db, rule_id, version)
        if row["state"] == "draft" or row["tested_hash"] != row["body_hash"]:
            raise RuleBookError("this version has not passed its generated tests")
        if not row["approver"] or row["state"] == "tested":
            raise RuleBookError("this version has not been approved")
        if row["state"] not in allowed:
            raise RuleBookError(f"a {row['state']} version cannot do this (needs {' or '.join(allowed)})")
        return row

    def shadow(self, rule_id: str, version: int, actor: str) -> str:
        actor = self._person(actor, "the person acting")
        with self.store._transaction() as db:
            self._ready(db, rule_id, version, ("approved",))
        return self._change(actor, rule_id, version, "shadow", lambda db: db.execute(
            "UPDATE rule_versions SET state='shadow' WHERE rule_id=? AND version=?", (rule_id, version)))

    def activate(self, rule_id: str, version: int, actor: str) -> str:
        actor = self._person(actor, "the person acting")
        with self.store._transaction() as db:
            row = self._ready(db, rule_id, version, ("approved", "shadow"))
            if row["simulated_hash"] != row["body_hash"]:
                raise RuleBookError("simulate this version before it goes live")

        def mutate(db):
            db.execute("UPDATE rule_versions SET state='retired' WHERE rule_id=? AND state IN ('active','shadow') AND version<>?",
                       (rule_id, version))
            db.execute("UPDATE rule_versions SET state='active', was_active=1 WHERE rule_id=? AND version=?", (rule_id, version))
        return self._change(actor, rule_id, version, "activated", mutate)

    def retire(self, rule_id: str, version: int, actor: str) -> str | None:
        actor = self._person(actor, "the person acting")
        with self.store._transaction() as db:
            row = self._one(db, rule_id, version)
            if row["state"] == "retired":
                raise RuleBookError("already retired")
            went_live = row["state"] in ("active", "shadow")
        mutate = lambda db: db.execute("UPDATE rule_versions SET state='retired' WHERE rule_id=? AND version=?", (rule_id, version))
        if went_live:
            return self._change(actor, rule_id, version, "retired", mutate)
        with self.store._transaction() as db:
            mutate(db)
            self._event(db, rule_id, version, actor, "retired")

    def rollback(self, rule_id: str, actor: str) -> str:
        """Put the most recent earlier version that had been active back in service."""
        actor = self._person(actor, "the person acting")
        with self.store._transaction() as db:
            rows = self._rows(db, rule_id)
            current = [r for r in rows if r["state"] == "active"]
            if not current:
                raise RuleBookError("no active version to roll back from")
            older = [r for r in rows if r["version"] < current[0]["version"] and r["was_active"]]
            if not older:
                raise RuleBookError("no earlier version was ever active")
            target = older[-1]["version"]

        def mutate(db):
            db.execute("UPDATE rule_versions SET state='retired' WHERE rule_id=? AND version=?", (rule_id, current[0]["version"]))
            db.execute("UPDATE rule_versions SET state='active' WHERE rule_id=? AND version=?", (rule_id, target))
        return self._change(actor, rule_id, target, "rolled_back", mutate)


_COLUMNS = ("claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "modifiers", "units")


def _now() -> str:
    from store import _now as now
    return now()
