"""Durable record of API lines, versioned results, sequence ids and idempotency keys.

One SQLite file next to the store. A batch is committed in one transaction, so a crash
leaves either the whole batch or none of it, and a retry with the same key returns the
stored answer without adding lines.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS lines(
  seq INTEGER PRIMARY KEY, gkey TEXT NOT NULL, claim_id TEXT, line_id TEXT, beneficiary TEXT,
  provider TEXT, dos TEXT, source TEXT, code TEXT, modifiers TEXT, units TEXT);
CREATE INDEX IF NOT EXISTS lines_group ON lines(gkey);
CREATE TABLE IF NOT EXISTS results(
  seq INTEGER, version INTEGER, disposition TEXT, sig TEXT, record TEXT, PRIMARY KEY(seq, version));
CREATE TABLE IF NOT EXISTS batches(
  key TEXT PRIMARY KEY, body_hash TEXT, response TEXT);
"""
LINE_COLUMNS = ("claim_id", "line_id", "beneficiary", "provider", "dos", "source", "code", "modifiers", "units")


def group_key(source: str, beneficiary: str, provider: str, day: str) -> str:
    return "\x1f".join((source, beneficiary, provider, day))


def body_hash(lines: list[dict]) -> str:
    return hashlib.sha256(json.dumps(lines, sort_keys=True).encode()).hexdigest()


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db
        finally:
            db.close()

    def last_sequence(self) -> int:
        with self._db() as db:
            return db.execute("SELECT COALESCE(MAX(seq), 0) FROM lines").fetchone()[0]

    def seen(self, key: str) -> tuple[str, str] | None:
        """The hash of the lines sent with this key and the answer as it was sent, as JSON text."""
        with self._db() as db:
            row = db.execute("SELECT body_hash, response FROM batches WHERE key=?", (key,)).fetchone()
        return (row["body_hash"], row["response"]) if row else None

    def lines_in_groups(self, keys: set[str]) -> list[dict]:
        """Every earlier line that belongs to one of these same-day groups, in sequence order. One index lookup
        per group: a join against a temporary table made SQLite read every stored line for every batch."""
        with self._db() as db:
            db.execute("BEGIN")  # one view of the ledger for all the lookups
            rows = [r for key in sorted(keys) for r in db.execute("SELECT * FROM lines WHERE gkey=?", (key,))]
            db.execute("COMMIT")
        return [dict(r) for r in sorted(rows, key=lambda r: r["seq"])]

    def latest(self, seqs: list[int]) -> dict[int, tuple[int, str, str]]:
        found: dict[int, tuple[int, str, str]] = {}
        with self._db() as db:
            for i in range(0, len(seqs), 500):
                chunk = seqs[i:i + 500]
                rows = db.execute(
                    f"SELECT seq, version, disposition, sig FROM results WHERE seq IN ({','.join('?' * len(chunk))})",
                    chunk).fetchall()
                for r in rows:
                    if r["seq"] not in found or r["version"] > found[r["seq"]][0]:
                        found[r["seq"]] = (r["version"], r["disposition"], r["sig"])
        return found

    def commit(self, key: str | None, digest: str, lines: list[dict], results: list[tuple], response: str) -> None:
        """Write lines, result versions and the batch answer in one transaction.
        results holds (seq, version, disposition, signature, record as JSON text); response is JSON text."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.executemany(
                    f"INSERT INTO lines(seq, gkey, {', '.join(LINE_COLUMNS)}) VALUES(?, ?, {', '.join('?' * 9)})",
                    [(l["seq"], l["gkey"], *[l[c] for c in LINE_COLUMNS]) for l in lines])
                db.executemany("INSERT INTO results VALUES(?,?,?,?,?)", results)
                if key:
                    db.execute("INSERT INTO batches VALUES(?,?,?)", (key, digest, response))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def summary(self, top: int = 10) -> dict:
        """Outcome counts and the rules that denied or held the most lines, over current decisions."""
        latest = "JOIN (SELECT seq, MAX(version) v FROM results GROUP BY seq) m ON r.seq=m.seq AND r.version=m.v"
        with self._db() as db:
            outcomes = {r[0]: r[1] for r in db.execute(f"SELECT r.disposition, COUNT(*) FROM results r {latest} GROUP BY 1")}
            edits = db.execute(
                f"SELECT json_extract(e.value,'$.rule_id') rid, json_extract(e.value,'$.kind') kind, COUNT(DISTINCT r.seq) n "
                f"FROM results r {latest}, json_each(r.record,'$.edits') e "
                f"WHERE json_extract(e.value,'$.kind') IN ('PTP','MUE','CUSTOM','CUSTOM_REVIEW') "
                f"GROUP BY rid, kind ORDER BY n DESC, rid LIMIT ?", (top,)).fetchall()
        return {"outcomes": outcomes, "top_edits": [{"rule_id": r["rid"], "kind": r["kind"], "lines": r["n"]} for r in edits]}

    def line(self, seq: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM lines WHERE seq=?", (seq,)).fetchone()
        return dict(row) if row else None

    def affected_by(self, snapshot_id: str, limit: int) -> list[int]:
        """Lines whose current decision was made under this snapshot."""
        with self._db() as db:
            rows = db.execute(
                "SELECT r.seq FROM results r JOIN (SELECT seq, MAX(version) v FROM results GROUP BY seq) m "
                "ON r.seq=m.seq AND r.version=m.v WHERE json_extract(r.record, '$.snapshot_id') = ? "
                "ORDER BY r.seq LIMIT ?", (snapshot_id, limit)).fetchall()
        return [r["seq"] for r in rows]

    def recent(self, limit: int, before: int | None = None) -> list[dict]:
        """Newest lines first, each with its current result."""
        with self._db() as db:
            rows = db.execute("SELECT * FROM lines WHERE seq < ? ORDER BY seq DESC LIMIT ?",
                              (before if before else 2 ** 62, limit)).fetchall()
            out = []
            for r in rows:
                last = db.execute("SELECT record, version FROM results WHERE seq=? ORDER BY version DESC LIMIT 1", (r["seq"],)).fetchone()
                out.append({"seq": r["seq"], **{c: r[c] for c in LINE_COLUMNS},
                            "current": json.loads(last["record"]) if last else None, "version": last["version"] if last else None})
        return out

    def versions(self, seq: int) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT record FROM results WHERE seq=? ORDER BY version", (seq,)).fetchall()
        return [json.loads(r["record"]) for r in rows]
