"""Users, hashed passwords, sessions and roles for the rule API.

Passwords are stored as scrypt hashes with a random salt each. A session token is random,
shown once, and stored only as a SHA-256 hash. Roles are author, approver and auditor; the
server checks them on every call. Six failures in five minutes lock a name for five minutes.
This is a first line, not a full identity system: no password reset, no MFA, no TLS here
(run it behind a TLS proxy) and no per-IP limit.

Add a user:  python auth.py add --store DIR NAME author,approver   (password from PRECEPT_PASSWORD or a prompt)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

ROLES = ("author", "approver", "auditor")
SESSION_SECONDS = 8 * 3600
FAILURES, WINDOW = 6, 300
SCRYPT = dict(n=2 ** 14, r=8, p=1, maxmem=64 * 2 ** 20, dklen=32)
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY COLLATE NOCASE, salt BLOB, hash BLOB, roles TEXT, created REAL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, name TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS failures(name TEXT, at REAL);
"""


class AuthError(Exception):
    pass


class Locked(AuthError):
    pass


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


class Auth:
    def __init__(self, path: Path):
        self.path = Path(path)
        with self._db() as db:
            db.executescript(SCHEMA)
        self._decoy = (os.urandom(16), _hash("decoy", b"0" * 16))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def add_user(self, name: str, password: str, roles: list[str]) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", name or ""):
            raise AuthError("a name is 2 to 32 letters, digits, dots, dashes or underscores")
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise AuthError("a password is 10 to 128 characters")
        if not roles or any(r not in ROLES for r in roles):
            raise AuthError(f"roles are chosen from {', '.join(ROLES)}")
        salt = os.urandom(16)
        try:
            with self._db() as db:
                db.execute("INSERT INTO users VALUES(?,?,?,?,?)",
                           (name, salt, _hash(password, salt), ",".join(sorted(set(roles))), time.time()))
        except sqlite3.IntegrityError as error:
            raise AuthError("that name is taken") from error

    def login(self, name: str, password: str) -> str:
        now = time.time()
        name = (name or "")[:64]
        with self._db() as db:
            recent = db.execute("SELECT COUNT(*) FROM failures WHERE name=? AND at>?", (name.lower(), now - WINDOW)).fetchone()[0]
            if recent >= FAILURES:
                raise Locked("too many failed logins; wait a few minutes")
            user = db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
            salt, stored = (user["salt"], user["hash"]) if user else self._decoy  # same work either way
            ok = hmac.compare_digest(_hash(password or "", salt), stored) and user is not None
            if not ok:
                db.execute("INSERT INTO failures VALUES(?,?)", (name.lower(), now))
                raise AuthError("wrong name or password")
            db.execute("DELETE FROM failures WHERE name=?", (name.lower(),))
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), user["name"], now + SESSION_SECONDS))
            return token

    def who(self, token: str | None) -> tuple[str, list[str]] | None:
        if not token:
            return None
        with self._db() as db:
            row = db.execute("SELECT s.name, s.expires, u.roles FROM sessions s JOIN users u ON u.name=s.name WHERE s.token_hash=?",
                             (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if row is None or row["expires"] < time.time():
            return None
        return row["name"], row["roles"].split(",")

    def roles(self, name: str) -> list[str]:
        with self._db() as db:
            row = db.execute("SELECT roles FROM users WHERE name=?", (name,)).fetchone()
        return row["roles"].split(",") if row else []

    def logout(self, token: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["add"])
    parser.add_argument("name")
    parser.add_argument("roles", help="comma separated: author, approver, auditor")
    parser.add_argument("--store", default=os.environ.get("PRECEPT_STORE"))
    args = parser.parse_args(argv)
    if not args.store:
        parser.error("give --store or set PRECEPT_STORE")
    password = os.environ.get("PRECEPT_PASSWORD") or getpass.getpass("password: ")
    try:
        Auth(Path(args.store) / "auth.db").add_user(args.name, password, args.roles.split(","))
    except AuthError as error:
        print("refused:", error)
        return 1
    print("added", args.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
