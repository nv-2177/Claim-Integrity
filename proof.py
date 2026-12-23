"""Proof features: decision certificates, the two-engine challenge, replay under any held
release, the quarter change radar, rollback impact, and the break-it demo.

Everything here reads the store and ledger; none of it changes a decision. Certificates are
checked by verify.py, which imports nothing from this project.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

import numpy as np
import polars as pl

import ingest
import reference
import stream
from engine import COLUMNS, REASONS, Engine, explain
from schemas import ClaimLine
from store import Store, StoreError

TABLE_OF = {"practitioner": "PRA", "outpatient": "OPH", "dme": "DME"}
SAMPLES = 5


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def frame_of(lines: list[dict]) -> pl.DataFrame:
    """Lines (each with seq and the nine fields) as an engine input frame."""
    return pl.DataFrame([{c: str(l.get(c, "")) for c in COLUMNS} | {"sequence_id": int(l["seq"])} for l in lines],
                        schema={**{c: pl.String for c in COLUMNS}, "sequence_id": pl.Int64})


def claim_lines(frame: pl.DataFrame) -> list[ClaimLine]:
    return [ClaimLine(*(r[c] for c in COLUMNS[:7]), tuple(r["modifiers"].split()), r["units"], r["sequence_id"])
            for r in frame.iter_rows(named=True)]


class Proof:
    def __init__(self, store: Store, ledger=None, live=None):
        self.store, self.ledger, self.live = store, ledger, live
        self._snapshots: dict[str, object] = {}
        self._engines: dict[str, Engine] = {}
        self._reference: dict[str, reference.Tables] = {}
        self._cache: dict = {}

    # snapshots and engines -------------------------------------------------------

    def snapshot(self, sid: str):
        if self.live is not None and self.live.snapshot.snapshot_id == sid:
            return self.live.snapshot
        if sid not in self._snapshots:
            if len(self._snapshots) >= 3:
                self._snapshots.clear(); self._engines.clear(); self._reference.clear(); self._cache.clear()
            self._snapshots[sid] = self.store.load(sid)
        return self._snapshots[sid]

    def engine(self, sid: str) -> Engine:
        if self.live is not None and self.live.engine.snapshot_id == sid:
            return self.live.engine
        snapshot = self.snapshot(sid)
        if sid not in self._engines:
            self._engines[sid] = Engine(snapshot, self._cache)
        return self._engines[sid]

    def reference_tables(self, sid: str):
        if sid not in self._reference:
            self._reference[sid] = reference.Tables(self.snapshot(sid))
        return self._reference[sid]

    # running both engines ---------------------------------------------------------

    def run_fast(self, sid: str, frame: pl.DataFrame) -> tuple[list[dict], dict]:
        engine = self.engine(sid)
        results, edits = stream.decide(engine, frame)
        fired: dict[int, list] = {}
        for e in edits.iter_rows(named=True):
            fired.setdefault(e["sequence_id"], []).append({**e, "reason": explain(e, engine.rule_text)})
        out = [{"sequence_id": r["sequence_id"], "disposition": r["disposition"], "reason_code": r["reason"],
                "reason": REASONS.get(r["reason"]), "edits": fired.get(r["sequence_id"], [])}
               for r in results.iter_rows(named=True)]
        return out, {r["sequence_id"]: r for r in out}

    def run_reference(self, sid: str, frame: pl.DataFrame) -> dict[int, dict]:
        snapshot = self.snapshot(sid)
        found = reference.evaluate(snapshot, claim_lines(frame), tables=self.reference_tables(sid))
        return {r.sequence_id: {"sequence_id": r.sequence_id, "disposition": r.disposition.value,
                                "reason_code": r.reason.value if r.reason else None,
                                "edits": sorted(({"kind": e.edit_type.value, "rule_id": e.rule_id, "quarter": e.quarter,
                                                  "release": e.release, "rule_version": e.rule_version,
                                                  "other_sequence_id": e.other_sequence_id, "reviewable": e.reviewable}
                                                 for e in r.edits), key=lambda e: (e["kind"], e["rule_id"]))}
                for r in found}

    @staticmethod
    def signature(result: dict) -> list:
        return sorted((e["kind"], e["rule_id"], e["quarter"], e["release"], e.get("rule_version") or 0, bool(e.get("reviewable")))
                      for e in result["edits"])

    def challenge(self, lines: list[dict], sid: str | None = None) -> dict:
        """The same lines through both engines, side by side."""
        sid = sid or self.live.engine.snapshot_id
        frame = frame_of(lines)
        fast_list, fast = self.run_fast(sid, frame)
        ref = self.run_reference(sid, frame)
        rows, differ = [], 0
        for l in lines:
            seq = int(l["seq"])
            a, b = fast[seq], ref[seq]
            same = a["disposition"] == b["disposition"] and a["reason_code"] == b["reason_code"] and self.signature(a) == self.signature(b)
            differ += not same
            rows.append({"seq": seq, "line": {c: l[c] for c in COLUMNS}, "agree": same,
                         "fast": {k: a[k] for k in ("disposition", "reason_code", "edits")},
                         "reference": {k: b[k] for k in ("disposition", "reason_code", "edits")}})
        return {"snapshot_id": sid, "lines": len(rows), "disagreements": differ, "rows": rows,
                "note": "Two separate implementations written from the same decision log (DATA.md): "
                        "agreement shows they were built the same way from it, not that DATA.md is right."}

    # lines in the ledger -------------------------------------------------------------

    def group_of(self, seq: int) -> list[dict]:
        line = self.ledger.line(seq)
        if line is None:
            raise StoreError(f"no line {seq}")
        return self.ledger.lines_in_groups({line["gkey"]})

    def replay(self, seq: int, sid: str) -> dict:
        """Decide a stored line again under any held snapshot and compare with what was recorded."""
        group = self.group_of(seq)
        _, fast = self.run_fast(sid, frame_of(group))
        recorded = self.ledger.versions(seq)[-1]
        now = fast[seq]
        return {"seq": seq, "snapshot_id": sid, "recorded": {"snapshot_id": recorded["snapshot_id"],
                                                             "disposition": recorded["disposition"]},
                "replayed": {"disposition": now["disposition"], "reason": now["reason"], "edits": now["edits"]},
                "changed": now["disposition"] != recorded["disposition"], "group_size": len(group)}

    # certificate ----------------------------------------------------------------------

    def _evidence(self, snapshot, edit: dict) -> dict | None:
        tables = snapshot.tables
        kind, parts = edit["kind"], edit["rule_id"].split("-")
        if kind == "MUE":
            entry = tables.get((edit["quarter"], parts[1], "mue"))
            code = edit["rule_id"].split("-", 2)[2]
            c = entry["columns"]
            i = int(np.searchsorted(c["code"], ingest.encode(code)))
            if i < len(c["code"]) and int(c["code"][i]) == ingest.encode(code):
                return {"code": code, "value": int(c["value"][i]), "mai": int(c["mai"][i]), "release": entry["release"]}
        elif kind in ("PTP", "BYPASS", "CYCLE"):
            entry = tables.get((edit["quarter"], parts[1], "ptp"))
            c, key = entry["columns"], ingest.encode(parts[2]) * ingest.CODE_BASE + ingest.encode(parts[3])
            lo, hi = int(np.searchsorted(c["key"], key, "left")), int(np.searchsorted(c["key"], key, "right"))
            return {"release": entry["release"], "rows": [
                {"effective": int(c["effective"][j]), "deletion": int(c["deletion"][j]), "indicator": int(c["indicator"][j])}
                for j in range(lo, hi)]}
        return None

    def certificate_for(self, lines: list[dict], seq: int, sid: str) -> dict:
        frame = frame_of(lines)
        _, fast = self.run_fast(sid, frame)
        snapshot, now = self.snapshot(sid), fast[seq]
        body_text = self.store.snapshot_body(sid)
        edits = []
        for e in now["edits"]:
            keep = {k: e[k] for k in ("kind", "rule_id", "quarter", "release", "rule_version", "other_sequence_id", "reviewable", "reason")}
            ev = self._evidence(snapshot, e)
            if ev is not None:
                keep["evidence"] = ev
            edits.append(keep)
        used = {(e["quarter"], e["rule_id"].split("-")[1], "mue" if e["kind"] == "MUE" else "ptp", e["release"])
                for e in edits if e["kind"] in ("MUE", "PTP", "BYPASS", "CYCLE")}
        sources = [{"quarter": r["quarter"], "table": r["table_type"], "kind": r["kind"], "release": r["release"],
                    "content_hash": r["content_hash"],
                    "files": [{"file": f["file"], "sha256": f["sha256"]} for f in json.loads(r["files"] or "[]")]}
                   for r in self.store.releases() if (r["quarter"], r["table_type"], r["kind"], r["release"]) in used]
        rule_bodies = {f"{r}:{v}": self.store.rule_body(r, v) for r, v, *_ in json.loads(body_text).get("rules", [])}
        mine = next(l for l in lines if int(l["seq"]) == seq)
        body = {"format": 1, "line": {"seq": seq, **{c: str(mine[c]) for c in COLUMNS}},
                "group": [{"seq": int(l["seq"]), **{c: str(l[c]) for c in COLUMNS}} for l in lines],
                "decision": {"disposition": now["disposition"], "reason": now["reason_code"]},
                "edits": edits, "sources": sources, "snapshot": {"id": sid, "body": body_text}, "rule_bodies": rule_bodies,
                "audit_head": self.store.verify_audit()[2],
                "note": "Check with: python verify.py certificate.json. A finding is a lead for review, not an accusation and not a payment decision."}
        text = canon(body)
        cert = {"certificate_id": hashlib.sha256(text.encode()).hexdigest(), "body": body, "signature": None}
        key = os.environ.get("PRECEPT_AUDIT_KEY")
        if key:
            cert["signature"] = hmac.new(key.encode(), text.encode(), "sha256").hexdigest()
        return cert

    def certificate(self, seq: int) -> dict:
        recorded = self.ledger.versions(seq)
        if not recorded:
            raise StoreError(f"no line {seq}")
        return self.certificate_for(self.group_of(seq), seq, recorded[-1]["snapshot_id"])

    # radar ----------------------------------------------------------------------------

    def radar(self, old: str, new: str, old_quarter: str | None = None, new_quarter: str | None = None) -> dict:
        """What changed between two releases: rows added, removed and changed, by table."""
        a, b = self.snapshot(old), self.snapshot(new)
        pairs = []
        for (q, t, k) in sorted(b.tables):
            if new_quarter and q != new_quarter:
                continue
            oq = old_quarter or q
            if (oq, t, k) in a.tables:
                pairs.append(((oq, t, k), (q, t, k)))
        out = []
        for ok, nk in pairs:
            x, y = a.tables[ok], b.tables[nk]
            item = {"quarter": nk[0], "compared_with": ok[0], "table": nk[1], "kind": nk[2],
                    "old_release": x["release"], "new_release": y["release"], "identical": x["hash"] == y["hash"]}
            if not item["identical"]:
                item.update(self._table_diff(nk[2], x["columns"], y["columns"]))
            out.append(item)
        return {"old": old, "new": new, "tables": out,
                "changed_tables": sum(not t["identical"] for t in out)}

    @staticmethod
    def _table_diff(kind: str, old: dict, new: dict) -> dict:
        names = (("key", ("effective", "deletion", "indicator")) if kind == "ptp" else ("code", ("value", "mai")))
        key, rest = names
        o = pl.DataFrame({k: old[k] for k in (key, *rest)})
        n = pl.DataFrame({k: new[k] for k in (key, *rest)})
        added = n.join(o.select(key), on=key, how="anti")
        removed = o.join(n.select(key), on=key, how="anti")
        both = o.join(n, on=key, suffix="_new")
        changed = both.filter(pl.any_horizontal([pl.col(c) != pl.col(c + "_new") for c in rest]))

        def show(frame, cols):
            rows = []
            for r in frame.head(SAMPLES).iter_rows(named=True):
                if kind == "ptp":
                    c1, c2 = divmod(int(r["key"]), ingest.CODE_BASE)
                    label = f"{np.base_repr(c1, 36).zfill(5)} / {np.base_repr(c2, 36).zfill(5)}"
                else:
                    label = np.base_repr(int(r["code"]), 36).zfill(5)
                rows.append({"item": label, **{c: r[c] for c in cols if c in r}})
            return rows

        detail = {"added": added.height, "removed": removed.height, "changed": changed.height,
                  "examples": {"added": show(added, rest), "removed": show(removed, rest),
                               "changed": show(changed, [c for c in changed.columns if c != key])}}
        if kind == "mue":
            detail["limit_raised"] = both.filter(pl.col("value_new") > pl.col("value")).height
            detail["limit_lowered"] = both.filter(pl.col("value_new") < pl.col("value")).height
        else:
            detail["indicator_changed"] = both.filter(pl.col("indicator") != pl.col("indicator_new")).height
            detail["ended_early"] = both.filter(pl.col("deletion_new") < pl.col("deletion")).height
        return detail

    def radar_impact(self, old: str, new: str, limit: int = 2000) -> dict:
        """Of the lines already decided, how many would be decided differently."""
        seqs = [l["seq"] for l in self.ledger.recent(limit)]
        return self.compare_lines(seqs, old, new)

    def compare_lines(self, seqs: list[int], old: str, new: str) -> dict:
        keys, lines = set(), {}
        for seq in seqs:
            keys.add(self.ledger.line(seq)["gkey"])
        everything = self.ledger.lines_in_groups(keys)
        frame = frame_of(everything)
        _, a = self.run_fast(old, frame)
        _, b = self.run_fast(new, frame)
        changed = [{"seq": s, "before": a[s]["disposition"], "after": b[s]["disposition"]}
                   for s in sorted(seqs) if a[s]["disposition"] != b[s]["disposition"]]
        return {"lines_checked": len(seqs), "would_change": len(changed), "changed": changed[:100]}

    @staticmethod
    def _decision(result: dict) -> tuple:
        """What was decided: outcome, reason and which rules fired. The table version is not part of it."""
        return (result["disposition"], result["reason_code"], tuple(sorted({(e["kind"], e["rule_id"]) for e in result["edits"]})))

    def release_replay(self, original: str, replacement: str, lines: list[dict] | None = None,
                       recent: int | None = None, show: int = 200) -> dict:
        """The same claim lines decided under an original and a replacement release, through both engines.
        Lists every line whose decision changed. Nothing is stored or rewritten."""
        for sid in (original, replacement):
            self.snapshot(sid)                                   # unknown id: StoreError before any work
        if lines is None:
            seqs = [l["seq"] for l in self.ledger.recent(recent or 0)]
            keys = {self.ledger.line(s)["gkey"] for s in seqs}
            lines, source = self.ledger.lines_in_groups(keys), "stored lines"
        else:
            source = "supplied lines"
        frame = frame_of(lines)
        shown = {l["seq"]: l for l in lines}
        runs = {}
        for name, sid in (("original", original), ("replacement", replacement)):
            _, fast = self.run_fast(sid, frame)
            runs[name] = (fast, self.run_reference(sid, frame))

        def agree(fast, ref):
            return (fast["disposition"] == ref["disposition"] and fast["reason_code"] == ref["reason_code"]
                    and self.signature(fast) == self.signature(ref))

        changed, version_only, unchanged, disagreements = [], 0, 0, 0
        for seq in sorted(shown):
            (fo, ro), (fn, rn) = runs["original"], runs["replacement"]
            agrees = agree(fo[seq], ro[seq]) and agree(fn[seq], rn[seq])
            disagreements += not agrees
            if self._decision(fo[seq]) != self._decision(fn[seq]) or self._decision(ro[seq]) != self._decision(rn[seq]):
                changed.append({"seq": seq, "line": {c: shown[seq].get(c, "") for c in COLUMNS}, "engines_agree": agrees,
                                "before": {k: fo[seq][k] for k in ("disposition", "reason_code", "edits")},
                                "after": {k: fn[seq][k] for k in ("disposition", "reason_code", "edits")}})
            elif self.signature(fo[seq]) != self.signature(fn[seq]):
                version_only += 1
            else:
                unchanged += 1
        a, b = self.snapshot(original), self.snapshot(replacement)
        tables = [{"quarter": q, "table": t, "kind": k, "original_release": a.tables[q, t, k]["release"] if (q, t, k) in a.tables else None,
                   "replacement_release": b.tables[q, t, k]["release"] if (q, t, k) in b.tables else None}
                  for (q, t, k) in sorted(set(a.tables) | set(b.tables))
                  if (q, t, k) not in a.tables or (q, t, k) not in b.tables or a.tables[q, t, k]["hash"] != b.tables[q, t, k]["hash"]]
        return {"original": original, "replacement": replacement, "source": source, "lines": len(shown),
                "changed_decisions": len(changed), "same_decision_new_version": version_only, "unchanged": unchanged,
                "engine_disagreements": disagreements, "tables": tables, "changed": changed[:show],
                "truncated": len(changed) > show,
                "note": "Nothing was stored or rewritten. A line is listed when its outcome, reason or the rules that fired differ; "
                        "a line that is decided the same way but now cites a newer table release is only counted."}

    def rollback_impact(self, bad: str, restored: str, limit: int = 5000) -> dict:
        """Results decided under a release that has just been rolled back, and what they would be now."""
        seqs = self.ledger.affected_by(bad, limit)
        report = self.compare_lines(seqs, bad, restored) if seqs else {"lines_checked": 0, "would_change": 0, "changed": []}
        return {"rolled_back_from": bad, "restored": restored, "results_decided_under_it": len(seqs),
                "would_change": report["would_change"], "changed": report["changed"],
                "truncated": len(seqs) >= limit,
                "note": "Listed only: results are not rewritten. Send the lines again, or a late line, to record new versions."}


# break-it demo -----------------------------------------------------------------------------

DEMO_LINES = [
    {"seq": 1, "claim_id": "d1", "line_id": "1", "beneficiary": "demo", "provider": "p", "dos": "2027-02-01",
     "source": "practitioner", "code": "Z4001", "modifiers": "", "units": "9"},
]


class BreakIt:
    """Attacks on a throw-away copy of a separate demo store. The real store is never opened for writing."""

    def __init__(self, home: Path, sample_dir: Path):
        self.home, self.sample_dir = Path(home), Path(sample_dir)
        self.base = self.home / "demo-base"
        self._lock = threading.Lock()  # a reset must not delete the base while an attack is copying it

    def reset(self) -> None:
        with self._lock:
            self._reset()

    def _reset(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)
        with tempfile.TemporaryDirectory() as scratch:
            ingest.export_sample(self.sample_dir, Path(scratch) / "data")
            store = Store(self.base)
            ingest.load(Path(scratch) / "data", store, "demo")
            store.activate(store.create_snapshot("demo"), "demo")

    def _copy(self):
        if not (self.base / "precept.db").exists():
            self._reset()
        scratch = Path(tempfile.mkdtemp(prefix="precept-break-"))
        shutil.copytree(self.base, scratch / "store")
        return scratch, Store(scratch / "store")

    def scenarios(self) -> list[dict]:
        return [{"id": k, "title": t} for k, (t, _) in self._table().items()]

    def _table(self):
        return {
            "flip-table-byte": ("Flip one byte inside a compiled table file", self._flip_table),
            "edit-audit": ("Change one entry in the audit log", self._edit_audit),
            "delete-audit": ("Delete an entry from the middle of the audit log", self._delete_audit),
            "edit-snapshot": ("Change the text of a snapshot", self._edit_snapshot),
            "bad-row": ("Load a table file with one bad row", self._bad_row),
            "untested-rule": ("Activate a rule that was never tested", self._untested),
            "self-approve": ("Approve your own rule", self._self_approve),
            "edit-certificate": ("Change one byte of a decision certificate", self._edit_certificate),
        }

    def run(self, scenario: str) -> dict:
        title, action = self._table().get(scenario, (None, None))
        if action is None:
            raise StoreError("no such attack")
        with self._lock:
            scratch, store = self._copy()
            try:
                before = self.store_head(self.base)
                caught, how = action(scratch, store)
                return {"id": scenario, "title": title, "caught": bool(caught), "how": how,
                        "real_store_untouched": self.store_head(self.base) == before}
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

    @staticmethod
    def store_head(root: Path) -> str:
        return Store(root).verify_audit()[2]

    # attacks: each returns (was it caught, what the system said)

    def _flip_table(self, scratch, store):
        target = next((scratch / "store" / "compiled").glob("*/key.npy"), None) or next((scratch / "store" / "compiled").glob("*/code.npy"))
        data = bytearray(target.read_bytes())
        data[-1] ^= 0x01
        target.write_bytes(bytes(data))
        try:
            store.load(store.active())
        except StoreError as error:
            return True, f"refused to load: {error}"
        return False, "the damaged table loaded"

    def _edit_audit(self, scratch, store):
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE audit SET actor='someone-else' WHERE seq=2")
        ok, bad, _ = store.verify_audit()
        return not ok, f"audit chain broken at entry {bad}" if not ok else "chain still verified"

    def _delete_audit(self, scratch, store):
        with sqlite3.connect(store.path) as db:
            db.execute("DELETE FROM audit WHERE seq=2")
        ok, bad, _ = store.verify_audit()
        return not ok, f"audit chain broken at entry {bad}" if not ok else "chain still verified"

    def _edit_snapshot(self, scratch, store):
        sid = store.active()
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE snapshots SET body = body || ' ' WHERE snapshot_id=?", (sid,))
        try:
            store.load(sid)
        except StoreError as error:
            return True, f"refused to load: {error}"
        return False, "the changed snapshot loaded"

    def _bad_row(self, scratch, store):
        root = scratch / "incoming"
        ingest.export_sample(self.sample_dir, root)
        target = next(root.glob("*/mue_pra/sample.csv"))
        target.write_text(target.read_text() + "Z9999,not-a-number,1\n")
        before = len(store.releases())
        loaded, refused = ingest.load(root, store, "demo-attacker")
        return bool(refused) and len(store.releases()) == before, \
            f"refused: {refused[0][:120]}; releases before {before}, after {len(store.releases())}" if refused else "the bad row was accepted"

    def _book(self, store):
        import rulebook
        snapshot = store.load(store.active())
        engine = Engine(snapshot, {})
        return rulebook.RuleBook(store, lambda: (engine, snapshot), lambda s, a: s)

    RULE = {"rule_id": "DEMO-1", "codes": ["Z4001"], "min_units": 2, "action": "DENY", "citation": "demo"}

    def _untested(self, scratch, store):
        import rulebook
        book = self._book(store)
        book.create(self.RULE, "ann")
        try:
            book.activate("DEMO-1", 1, "bob")
        except rulebook.RuleBookError as error:
            return True, f"refused: {error}"
        return False, "an untested rule went live"

    def _self_approve(self, scratch, store):
        import rulebook
        book = self._book(store)
        book.create(self.RULE, "ann")
        book.test("DEMO-1", 1, "ann")
        try:
            book.approve("DEMO-1", 1, "ann")
        except rulebook.RuleBookError as error:
            return True, f"refused: {error}"
        return False, "the author approved their own rule"

    def _edit_certificate(self, scratch, store):
        import verify
        proof = Proof(store)
        sid = store.active()
        cert = proof.certificate_for(DEMO_LINES, 1, sid)
        assert all(ok for _, ok, _ in verify.verify(cert)), "the untouched certificate must verify"
        text = json.dumps(cert)
        at = text.index('"units": "9"') + len('"units": "')
        broken = json.loads(text[:at] + "1" + text[at + 1:])
        failed = [n for n, ok, _ in verify.verify(broken) if not ok]
        return bool(failed), f"verify.py rejected it: {failed[0]}" if failed else "the changed certificate passed"
