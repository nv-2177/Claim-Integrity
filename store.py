"""Versioned table releases, snapshots, activation history and a hash-chained audit log.

Nothing is ever overwritten: a replacement file becomes a new release of its quarter,
compiled arrays are stored under their content hash, and old snapshots stay loadable.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

GENESIS = "0" * 64
SCHEMA = """
CREATE TABLE IF NOT EXISTS releases(
  quarter TEXT, table_type TEXT, kind TEXT, release INTEGER, content_hash TEXT,
  rows INTEGER, files TEXT, loaded_at TEXT,
  PRIMARY KEY(quarter, table_type, kind, release));
CREATE TABLE IF NOT EXISTS snapshots(snapshot_id TEXT PRIMARY KEY, body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS active_stack(position INTEGER PRIMARY KEY, snapshot_id TEXT);
CREATE TABLE IF NOT EXISTS rule_versions(
  rule_id TEXT, version INTEGER, body TEXT, body_hash TEXT, state TEXT, author TEXT, approver TEXT,
  created_at TEXT, tested_hash TEXT, simulated_hash TEXT, was_active INTEGER DEFAULT 0,
  PRIMARY KEY(rule_id, version));
CREATE TABLE IF NOT EXISTS rule_events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, rule_id TEXT, version INTEGER, at TEXT, actor TEXT,
  event TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit(
  seq INTEGER PRIMARY KEY, at TEXT, actor TEXT, action TEXT, detail TEXT,
  previous TEXT, hash TEXT);
"""


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class LoadedSnapshot:
    snapshot_id: str
    # (quarter, table, kind) -> {"release": int, "columns": {name: read-only array}}
    tables: dict[tuple[str, str, str], dict]
    synthetic: bool = False  # made-up sample tables: D-12 treats any Y code as E/M only then
    rules: tuple = ()        # LoadedRule entries: custom rules bound to this snapshot


def content_hash(quarter: str, table: str, kind: str, columns: dict[str, np.ndarray]) -> str:
    digest = hashlib.sha256(f"{quarter}|{table}|{kind}".encode())
    for name in sorted(columns):
        array = columns[name]
        digest.update(f"|{name}|{array.dtype.str}|{len(array)}|".encode())
        digest.update(array.tobytes())
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _chain(previous: str, seq: int, at: str, actor: str, action: str, detail: str,
           key: bytes | None = None) -> str:
    """Plain SHA-256, or HMAC-SHA256 when PRECEPT_AUDIT_KEY is set, so that someone who can
    edit the database but does not hold the key cannot recompute a forged chain."""
    data = json.dumps([previous, seq, at, actor, action, detail]).encode()
    key = os.environ.get("PRECEPT_AUDIT_KEY", "").encode() if key is None else key
    return hmac.new(key, data, "sha256").hexdigest() if key else hashlib.sha256(data).hexdigest()


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.compiled = self.root / "compiled"
        self.compiled.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "precept.db"
        db = sqlite3.connect(self.path)
        try:
            db.executescript(SCHEMA)
        finally:
            db.close()

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def is_synthetic(self) -> bool | None:
        """True for made-up sample data, False for real data, None while empty."""
        with self._transaction() as db:
            row = db.execute("SELECT value FROM settings WHERE name='synthetic'").fetchone()
        return None if row is None else row["value"] == "1"

    def set_synthetic(self, flag: bool) -> None:
        """Fix the kind of data this store holds; sample and real data never mix."""
        current = self.is_synthetic()
        if current is not None and current != flag:
            raise StoreError("this store holds " + ("SYNTHETIC sample" if current else "real") + " data; "
                             "do not mix it with " + ("real" if current else "SYNTHETIC sample") + " data")
        if current is None:
            with self._transaction() as db:
                db.execute("INSERT OR IGNORE INTO settings VALUES('synthetic', ?)", ("1" if flag else "0",))

    # audit ---------------------------------------------------------------

    def _audit(self, db, actor: str, action: str, detail: dict) -> None:
        last = db.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, previous = (last["seq"] + 1, last["hash"]) if last else (1, GENESIS)
        at, text = _now(), json.dumps(detail, sort_keys=True)
        db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?)",
                   (seq, at, actor, action, text, previous,
                    _chain(previous, seq, at, actor, action, text)))

    def audit_log(self) -> list[dict]:
        with self._transaction() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY seq")]

    def verify_audit(self) -> tuple[bool, int | None, str]:
        """(intact, first bad sequence number, head hash). Cutting entries off the end is
        only detectable by comparing the head hash with a copy kept elsewhere."""
        previous = GENESIS
        for expected, r in enumerate(self.audit_log(), 1):
            if (r["seq"] != expected or r["previous"] != previous or r["hash"] != _chain(
                    previous, r["seq"], r["at"], r["actor"], r["action"], r["detail"])):
                return False, expected, previous
            previous = r["hash"]
        return True, None, previous

    def record_rejection(self, actor: str, name: str, error) -> None:
        with self._transaction() as db:
            self._audit(db, actor, "release_rejected", {
                "release": name, "bad_rows": error.total,
                "errors": [[e.file, e.row, e.reason] for e in error.errors]})

    # releases ------------------------------------------------------------

    def _write_arrays(self, digest: str, meta: dict, columns: dict[str, np.ndarray]) -> None:
        final = self.compiled / digest
        if final.exists():
            try:
                self._read_arrays(digest, *self._meta(final))
                return
            except (StoreError, OSError, ValueError, KeyError):
                shutil.rmtree(final)  # damaged copy of the same content: rewrite it
        staging = Path(tempfile.mkdtemp(dir=self.compiled))
        for name, array in columns.items():
            np.save(staging / f"{name}.npy", array, allow_pickle=False)
        (staging / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        os.replace(staging, final)

    def register(self, parsed, actor: str) -> dict:
        """Add a release. Loading content identical to the latest release is a no-op."""
        digest = content_hash(parsed.quarter, parsed.table, parsed.kind, parsed.columns)
        files = [{"file": f.file, "sha256": f.sha256, "data_rows": f.data} for f in parsed.files]
        meta = {"quarter": parsed.quarter, "table": parsed.table, "kind": parsed.kind,
                "names": sorted(parsed.columns)}
        self._write_arrays(digest, meta, parsed.columns)
        key = (parsed.quarter, parsed.table, parsed.kind)
        with self._transaction() as db:
            last = db.execute("SELECT * FROM releases WHERE quarter=? AND table_type=? AND kind=?"
                              " ORDER BY release DESC LIMIT 1", key).fetchone()
            if last and last["content_hash"] == digest:
                return dict(last)
            record = dict(quarter=key[0], table_type=key[1], kind=key[2],
                          release=last["release"] + 1 if last else 1, content_hash=digest,
                          rows=parsed.rows, files=json.dumps(files), loaded_at=_now())
            db.execute(f"INSERT INTO releases VALUES({','.join('?' * len(record))})",
                       tuple(record.values()))
            self._audit(db, actor, "release_registered", {
                k: record[k] for k in ("quarter", "table_type", "kind", "release", "content_hash", "rows")})
        return record

    def releases(self) -> list[dict]:
        with self._transaction() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM releases ORDER BY quarter, table_type, kind, release")]

    # snapshots -----------------------------------------------------------

    def create_snapshot(self, actor: str, pins: dict[tuple[str, str, str], int] | None = None,
                        rules: list[tuple] | None = None) -> str:
        """Freeze one release per (quarter, table, kind): the latest, unless pinned. Custom
        rules are (rule_id, version[, mode]); None keeps the rules of the active snapshot."""
        available = {(r["quarter"], r["table_type"], r["kind"], r["release"]): r["content_hash"]
                     for r in self.releases()}
        chosen: dict[tuple, int] = {}
        for quarter, table, kind, release in available:
            key = (quarter, table, kind)
            chosen[key] = max(release, chosen.get(key, 0))
        for key, release in (pins or {}).items():
            if (*key, release) not in available:
                raise StoreError(f"no release {release} for {key}")
            chosen[key] = release
        if not chosen:
            raise StoreError("no releases loaded")
        return self._freeze(actor, [[*k, r, available[(*k, r)]] for k, r in sorted(chosen.items())],
                            self.active_rule_refs() if rules is None else rules)

    def derive_snapshot(self, base: str, rules: list[tuple], actor: str) -> str:
        """The same CMS releases as `base` with a different set of custom rules."""
        with self._transaction() as db:
            found = db.execute("SELECT body FROM snapshots WHERE snapshot_id=?", (base,)).fetchone()
        if not found:
            raise StoreError(f"unknown snapshot {base}")
        return self._freeze(actor, json.loads(found["body"])["releases"], rules)

    def active_rule_refs(self) -> list[tuple]:
        """(rule_id, version, mode) of the rules bound to the active snapshot."""
        active = self.active()
        if active is None:
            return []
        with self._transaction() as db:
            body = db.execute("SELECT body FROM snapshots WHERE snapshot_id=?", (active,)).fetchone()
        return [(r[0], r[1], r[2]) for r in json.loads(body["body"]).get("rules", [])]

    def _freeze(self, actor: str, releases: list, rules: list[tuple]) -> str:
        entries = []
        with self._transaction() as db:
            for item in rules:
                rule_id, version, mode = (*item, "active")[:3]
                row = db.execute("SELECT body_hash FROM rule_versions WHERE rule_id=? AND version=?",
                                 (rule_id, version)).fetchone()
                if row is None:
                    raise StoreError(f"no rule {rule_id} version {version}")
                if mode not in ("active", "shadow"):
                    raise StoreError(f"bad rule mode {mode!r}")
                entries.append([rule_id, version, mode, row["body_hash"]])
        body = json.dumps({"releases": releases, "rules": sorted(entries)}, sort_keys=True)
        snapshot_id = "S-" + hashlib.sha256(body.encode()).hexdigest()[:12]
        with self._transaction() as db:
            if db.execute("INSERT OR IGNORE INTO snapshots VALUES(?,?,?)",
                          (snapshot_id, body, _now())).rowcount:
                self._audit(db, actor, "snapshot_created", {"snapshot": snapshot_id})
        return snapshot_id

    @staticmethod
    def _meta(folder: Path) -> tuple[str, str, str, list[str]]:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        return meta["quarter"], meta["table"], meta["kind"], meta["names"]

    def _read_arrays(self, digest: str, quarter: str, table: str, kind: str, names: list[str]) -> dict:
        columns = {n: np.load(self.compiled / digest / f"{n}.npy", allow_pickle=False) for n in names}
        if content_hash(quarter, table, kind, columns) != digest:
            raise StoreError(f"compiled table {quarter} {table} {kind} does not match its hash")
        for array in columns.values():
            array.setflags(write=False)
        return columns

    def snapshot_body(self, snapshot_id: str) -> str:
        """The exact stored text whose hash is the snapshot id."""
        with self._transaction() as db:
            found = db.execute("SELECT body FROM snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        if not found:
            raise StoreError(f"unknown snapshot {snapshot_id}")
        return found["body"]

    def snapshots(self) -> list[dict]:
        with self._transaction() as db:
            return [dict(r) for r in db.execute("SELECT snapshot_id, created_at FROM snapshots ORDER BY created_at, rowid")]

    def rule_body(self, rule_id: str, version: int) -> str:
        with self._transaction() as db:
            row = db.execute("SELECT body FROM rule_versions WHERE rule_id=? AND version=?", (rule_id, version)).fetchone()
        if not row:
            raise StoreError(f"no rule {rule_id} version {version}")
        return row["body"]

    def load(self, snapshot_id: str) -> LoadedSnapshot:
        """Read every table of a snapshot and verify its hash. Raises rather than half-load."""
        with self._transaction() as db:
            found = db.execute("SELECT body FROM snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        if not found:
            raise StoreError(f"unknown snapshot {snapshot_id}")
        if "S-" + hashlib.sha256(found["body"].encode()).hexdigest()[:12] != snapshot_id:
            raise StoreError(f"snapshot {snapshot_id} does not match its id (body was changed)")
        tables = {}
        parsed = json.loads(found["body"])
        loaded_rules = self._load_rules(parsed.get("rules", []))
        for quarter, table, kind, release, digest in parsed["releases"]:
            try:
                names = self._meta(self.compiled / digest)[3]
                columns = self._read_arrays(digest, quarter, table, kind, names)
            except (OSError, ValueError, KeyError) as error:
                raise StoreError(f"compiled table {quarter} {table} {kind} is unreadable") from error
            tables[(quarter, table, kind)] = {"release": release, "hash": digest, "columns": columns}
        return LoadedSnapshot(snapshot_id, tables, bool(self.is_synthetic()), loaded_rules)

    def _load_rules(self, entries: list) -> tuple:
        from rules import rule_from_json
        from schemas import LoadedRule
        out = []
        with self._transaction() as db:
            for rule_id, version, mode, digest in entries:
                row = db.execute("SELECT body, body_hash FROM rule_versions WHERE rule_id=? AND version=?",
                                 (rule_id, version)).fetchone()
                if row is None or row["body_hash"] != digest or hashlib.sha256(row["body"].encode()).hexdigest() != digest:
                    raise StoreError(f"rule {rule_id} version {version} is missing or was changed")
                out.append(LoadedRule(rule_from_json(row["body"], version), mode))
        return tuple(out)

    # activation ----------------------------------------------------------

    def active(self) -> str | None:
        with self._transaction() as db:
            top = db.execute("SELECT snapshot_id FROM active_stack ORDER BY position DESC LIMIT 1").fetchone()
        return top["snapshot_id"] if top else None

    def activate(self, snapshot_id: str, actor: str) -> LoadedSnapshot:
        """Verify first, then switch: a snapshot that cannot load leaves the active one."""
        loaded = self.load(snapshot_id)
        if self.active() == snapshot_id:
            return loaded  # already in service: nothing to push, so rollback stays meaningful
        with self._transaction() as db:
            db.execute("INSERT INTO active_stack(snapshot_id) VALUES(?)", (snapshot_id,))
            self._audit(db, actor, "snapshot_activated", {"snapshot": snapshot_id})
        return loaded

    def rollback(self, actor: str) -> LoadedSnapshot:
        """Return to the snapshot that was active before the current one."""
        with self._transaction() as db:
            top = db.execute("SELECT * FROM active_stack ORDER BY position DESC LIMIT 2").fetchall()
        if len(top) < 2:
            raise StoreError("nothing to roll back to")
        current, previous = top
        loaded = self.load(previous["snapshot_id"])
        with self._transaction() as db:
            db.execute("DELETE FROM active_stack WHERE position=?", (current["position"],))
            self._audit(db, actor, "snapshot_rolled_back",
                        {"from": current["snapshot_id"], "to": previous["snapshot_id"]})
        return loaded
