"""HTTP API and the web page (ui/).

There are no uploads: POST /releases names a folder inside the server's incoming folder.
Sign-in and roles are in auth.py (D-49). There is no TLS here: put a TLS proxy in front.

Run: PRECEPT_STORE=<dir> PRECEPT_INCOMING=<dir> python -m uvicorn app:create_app --factory
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import polars as pl
import psutil
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import assistant
import auth
import ingest
import rules as R
import proof as proofs
import scorecard as scores
import stream
from rulebook import RuleBook, RuleBookError
from engine import COLUMNS, REASONS, explain
from stream import group_keys
from meter import WINDOW, Meter
from ledger import Ledger, body_hash, group_key
from store import Store, StoreError

MAX_LINES = 10_000
FOLDER = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class Line(BaseModel):
    claim_id: str = Field("", max_length=64)
    line_id: str = Field("", max_length=64)
    beneficiary: str = Field("", max_length=64)
    provider: str = Field("", max_length=64)
    dos: str = Field("", max_length=16)
    source: str = Field("", max_length=16)
    code: str = Field("", max_length=8)
    modifiers: str = Field("", max_length=32)
    units: str = Field("", max_length=12)


class Batch(BaseModel):
    lines: list[Line] = Field(min_length=1, max_length=MAX_LINES)


class Release(BaseModel):
    folder: str = Field(pattern=FOLDER.pattern)


class Draft(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    use_llm: bool = True


class NewRule(BaseModel):
    rule: dict
    drafted_from: str = Field("", max_length=1000)


as_json = json.JSONEncoder(separators=(",", ":")).encode
LEAD_NOTICE = "A finding is a lead for review, not an accusation and not a payment decision."


class Replay(BaseModel):
    sequence_id: int = Field(ge=1)
    snapshot_id: str = Field(max_length=32)


class ReleaseReplay(BaseModel):
    original: str = Field(max_length=32)
    replacement: str = Field(max_length=32)
    lines: list[Line] | None = Field(None, max_length=500)
    recent: int | None = Field(None, ge=1, le=500)


class Login(BaseModel):
    user: str = Field(max_length=64)
    password: str = Field(max_length=128)


class Simulate(BaseModel):
    lines: list[Line] = Field(min_length=1, max_length=MAX_LINES)


def create_app(store_dir: str | None = None, incoming: str | None = None) -> FastAPI:
    store = Store(Path(store_dir or os.environ["PRECEPT_STORE"]))
    inbox = Path(incoming or os.environ.get("PRECEPT_INCOMING", store.root / "incoming"))
    live = stream.Live(store)
    ledger = Ledger(store.root / "claims.db")
    processor = stream.DurableProcessor(ledger)
    lock = threading.Lock()
    meter = Meter()

    @asynccontextmanager
    async def running(_):
        """Memory and CPU of this process, once a second, while the service runs."""
        async def watch():
            process = psutil.Process()
            process.cpu_percent()
            while True:
                meter.sample(process.memory_info().rss / 2 ** 20, process.cpu_percent())
                await asyncio.sleep(1)
        task = asyncio.create_task(watch())
        yield
        task.cancel()

    app = FastAPI(title="PRECEPT", lifespan=running)

    proof = proofs.Proof(store, ledger, live)
    breaker = proofs.BreakIt(store.root.parent / (store.root.name + "-demo"), Path(__file__).parent)

    # sign-in and roles (auth.py). The name that goes into every rule record is the signed-in
    # name, never a name in the request, so "the author cannot approve" is enforced here.
    people = auth.Auth(store.root / "auth.db")

    def need(*roles: str):
        def check(authorization: str | None = Header(None)):
            token = authorization.split(None, 1)[1] if authorization and authorization.lower().startswith("bearer ") \
                and len(authorization.split(None, 1)) == 2 else None
            found = people.who(token)
            if not found:
                raise HTTPException(401, "sign in first", headers={"WWW-Authenticate": "Bearer"})
            if roles and not set(roles) & set(found[1]):
                raise HTTPException(403, f"this needs the role {' or '.join(roles)}")
            return found[0]
        return check

    ANY = ("author", "approver", "auditor")

    # the claim feed: an API key from PRECEPT_API_KEY (at least 16 characters), or a signed-in
    # user, because a browser cannot keep a key secret. No key set means the feed is closed.
    feed_key = os.environ.get("PRECEPT_API_KEY", "")
    app.state.root = store.root

    def feed(x_api_key: str | None = Header(None), authorization: str | None = Header(None)):
        token = authorization.split(None, 1)[1] if authorization and authorization.lower().startswith("bearer ") \
            and len(authorization.split(None, 1)) == 2 else None
        if people.who(token):
            return "session"
        if len(feed_key) < 16:
            raise HTTPException(503, "the claim feed is closed: set PRECEPT_API_KEY to a key of at least 16 characters")
        if not x_api_key or not hmac.compare_digest(x_api_key.encode(), feed_key.encode()):
            raise HTTPException(401, "send the API key in the X-API-Key header", headers={"WWW-Authenticate": "ApiKey"})
        return "key"


    @app.middleware("http")
    async def headers(request, call_next):
        start, status, path = time.perf_counter(), 500, request.url.path
        try:
            reply = await call_next(request)
            status = reply.status_code
        finally:
            if path not in ("/health", "/metrics", "/") and not path.startswith("/ui"):  # not traffic: checks, page files, the charts themselves
                route = getattr(request.scope.get("route"), "path", "unknown address")
                meter.record(request.method, route, status, time.perf_counter() - start)
        reply.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        reply.headers["X-Content-Type-Options"] = "nosniff"
        reply.headers["Cache-Control"] = "no-store"
        return reply

    app.mount("/ui", StaticFiles(directory=Path(__file__).parent / "ui", html=True), name="ui")

    @app.get("/limitations", include_in_schema=False)
    def limitations():
        return PlainTextResponse((Path(__file__).parent / "LIMITATIONS.md").read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/ui/")

    @app.exception_handler(RequestValidationError)
    def invalid(_, error: RequestValidationError):
        # never echo the input back: it may hold text that cannot be encoded
        return JSONResponse({"detail": [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]}
                                        for e in error.errors()]}, status_code=422)

    def guarded(action):
        try:
            return action()
        except (StoreError, stream.ReloadError) as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/health")
    def health():
        return {"status": "ok", "active_snapshot": live.engine.snapshot_id, "lines_received": ledger.last_sequence()}

    @app.get("/metrics")
    def metrics(seconds: int = Query(WINDOW, ge=1, le=WINDOW), _: str = Depends(need(*ANY))):
        """What this service measured about itself in the last minutes. No claim content."""
        return meter.report(seconds)

    @app.post("/claims/stream")
    def claims_stream(batch: Batch, idempotency_key: str | None = Header(None, min_length=1, max_length=128),
                      _: str = Depends(feed)):
        """Decide a batch. With an Idempotency-Key header a retry returns the stored answer
        and adds nothing; without one, identical lines are separate lines (D-25).

        Each record is turned into JSON once. The ledger, the answer and a retry all use that text."""
        raw = [{**line.__dict__} for line in batch.lines]  # nine text fields; model_dump gives the same, slower
        digest = body_hash(raw)
        with lock:
            if idempotency_key:
                seen = ledger.seen(idempotency_key)
                if seen:
                    if seen[0] != digest:
                        raise HTTPException(409, "this Idempotency-Key was used with different lines")
                    return Response(seen[1], media_type="application/json")
            first = ledger.last_sequence() + 1
            frame = pl.DataFrame(raw, schema={c: pl.String for c in COLUMNS}).with_columns(
                sequence_id=pl.int_range(first, first + len(raw), dtype=pl.Int64))
            results, edits = processor.submit(live.engine, frame)
            codes = {s: (c or "").strip().upper() for s, c in processor.codes.items()}
            fired: dict[int, list] = {}
            for edit in edits.iter_rows(named=True):
                fired.setdefault(edit["sequence_id"], []).append({**edit, "reason": explain(edit)})
            stored, answers, adjustments = [], [], []
            for result in results.iter_rows(named=True):
                seq = result["sequence_id"]
                no_mue = result.pop("no_mue")
                record = {**result, "reason_code": result["reason"], "edits": fired.get(seq, []),
                          "reason": REASONS.get(result["reason"]),
                          "notes": [f"no published MUE for {codes[seq]}"] if no_mue else []}
                text = as_json(record)
                (answers if seq >= first else adjustments).append(text)
                version, disposition, sig = processor.pending[seq]
                stored.append((seq, version, disposition, sig, text))
            keys = group_keys(frame)
            new_lines = [{"seq": s, "gkey": group_key(a_, b_, c_, d_), **{c: line[c] for c in COLUMNS}}
                         for s, a_, b_, c_, d_, line in zip(
                             frame["sequence_id"].to_list(), keys["k_source"].to_list(), keys["k_beneficiary"].to_list(),
                             keys["k_provider"].to_list(), keys["k_day"].to_list(), raw)]
            response = f'{{"notice":{as_json(LEAD_NOTICE)},"results":[{",".join(answers)}],"adjustments":[{",".join(adjustments)}]}}'
            ledger.commit(idempotency_key, digest, new_lines, stored, response)
            meter.lines(len(raw), sum(seq >= first and disposition == "DENY" for seq, _, disposition, *_ in stored))
        return Response(response, media_type="application/json")

    @app.get("/results/{sequence_id}")
    def result(sequence_id: int, _: str = Depends(feed)):
        versions = ledger.versions(sequence_id)
        if not versions:
            raise HTTPException(404, "no such line")
        return {"current": versions[-1], "superseded": versions[:-1]}

    @app.get("/lines")
    def recent_lines(limit: int = Query(50, ge=1, le=200), before: int | None = Query(None, ge=1),
                     user: str = Depends(need(*ANY))):
        return {"lines": ledger.recent(limit, before)}

    @app.get("/results/{sequence_id}/certificate")
    def certificate(sequence_id: int, user: str = Depends(need(*ANY))):
        try:
            return proof.certificate(sequence_id)
        except StoreError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/challenge")
    def challenge(batch: Batch, snapshot_id: str | None = None, user: str = Depends(need(*ANY))):
        if len(batch.lines) > 200:
            raise HTTPException(422, "challenge up to 200 lines at a time")
        lines = [{"seq": i, **l.model_dump()} for i, l in enumerate(batch.lines, 1)]
        return guarded(lambda: proof.challenge(lines, snapshot_id))

    @app.get("/snapshots")
    def snapshots(user: str = Depends(need(*ANY))):
        return {"active": store.active(), "snapshots": store.snapshots()}

    @app.post("/replay")
    def replay(body: Replay, user: str = Depends(need(*ANY))):
        return guarded(lambda: proof.replay(body.sequence_id, body.snapshot_id))

    @app.post("/replay/releases")
    def replay_releases(body: ReleaseReplay, user: str = Depends(need(*ANY))):
        if (body.lines is None) == (body.recent is None) or (body.lines is not None and not body.lines):
            raise HTTPException(422, "give either lines (up to 500) or recent (how many stored lines to use)")
        lines = None if body.lines is None else [{"seq": i, **l.model_dump()} for i, l in enumerate(body.lines, 1)]
        return guarded(lambda: proof.release_replay(body.original, body.replacement, lines, body.recent))

    @app.get("/radar")
    def radar(old: str, new: str, old_quarter: str | None = None, new_quarter: str | None = None,
              impact: bool = False, user: str = Depends(need(*ANY))):
        def run():
            out = proof.radar(old, new, old_quarter, new_quarter)
            if impact:
                out["impact_on_recent_lines"] = proof.radar_impact(old, new)
            return out
        return guarded(run)

    @app.get("/demo/attacks")
    def demo_attacks(user: str = Depends(need(*ANY))):
        return breaker.scenarios()

    @app.post("/demo/reset")
    def demo_reset(user: str = Depends(need(*ANY))):
        breaker.reset()
        return {"reset": True}

    @app.post("/demo/attacks/{attack}")
    def demo_attack(attack: str, user: str = Depends(need(*ANY))):
        try:
            return breaker.run(attack)
        except StoreError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/incoming")
    def incoming_folders(user: str = Depends(need(*ANY))):
        """Folders waiting in the incoming area and the quarters inside them. Names only."""
        names = sorted(p for p in inbox.iterdir() if p.is_dir() and FOLDER.match(p.name)) if inbox.is_dir() else []
        found = [{"folder": p.name, "quarters": sorted({q for q, *_ in ingest.release_folders(p)})} for p in names]
        return {"folders": [f for f in found if f["quarters"]]}

    @app.post("/releases")
    def releases(release: Release, user: str = Depends(need("approver"))):
        folder = inbox / release.folder
        if not folder.is_dir():
            raise HTTPException(404, "no such folder in the incoming area")
        return {"active_snapshot": guarded(lambda: live.reload(folder, user))}

    @app.post("/snapshots/rollback")
    def rollback(user: str = Depends(need("approver"))):
        bad = live.engine.snapshot_id
        restored = guarded(lambda: live.rollback(user))
        impact = proof.rollback_impact(bad, restored) if bad != restored else None
        return {"active_snapshot": restored, "rolled_back_from": bad, "impact": impact}

    @app.post("/snapshots/{snapshot_id}/activate")
    def activate(snapshot_id: str, user: str = Depends(need("approver"))):
        return {"active_snapshot": guarded(lambda: live.switch(snapshot_id, user))}

    @app.post("/auth/login")
    def login(body: Login):
        try:
            return {"token": people.login(body.user, body.password)}
        except auth.Locked as error:
            raise HTTPException(429, str(error)) from error
        except auth.AuthError as error:
            raise HTTPException(401, "wrong name or password") from error

    @app.post("/auth/logout")
    def logout(authorization: str | None = Header(None), user: str = Depends(need(*ANY))):
        people.logout(authorization.split(None, 1)[1])
        return {"signed_out": user}

    @app.get("/auth/me")
    def me(user: str = Depends(need(*ANY))):
        return {"user": user, "roles": [r for r in people.roles(user)]}

    @app.get("/audit")
    def audit(user: str = Depends(need("auditor", "approver"))):
        intact, bad, head = store.verify_audit()
        log = store.audit_log()
        return {"intact": intact, "first_bad_seq": bad, "head": head, "entries": log[-200:], "total": len(log)}

    @app.get("/releases")
    def release_list(user: str = Depends(need(*ANY))):
        active = store.active()
        snap = store.load(active) if active else None
        rows = lambda c: len(next(iter(c.values())))
        held = [{"quarter": q, "table_type": t, "kind": k, "release": e["release"], "rows": rows(e["columns"])}
                for (q, t, k), e in sorted(snap.tables.items())] if snap else []
        return {"active_snapshot": active, "synthetic": store.is_synthetic(), "releases": store.releases(), "held": held,
                "rules_in_snapshot": [{"rule_id": r.rule.rule_id, "version": r.rule.version, "mode": r.mode}
                                      for r in (snap.rules if snap else ())]}

    book = RuleBook(store, lambda: (live.engine, live.snapshot), live.switch)

    def ruled(action):
        try:
            with lock:
                return action()
        except (RuleBookError, R.RuleError, StoreError, stream.ReloadError) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/rules/draft")
    def rules_draft(body: Draft, user: str = Depends(need("author"))):
        """Plain words to a rule draft. Nothing is saved; the author reads it and POSTs /rules."""
        try:
            d = assistant.draft(body.text, use_llm=body.use_llm)
        except R.RuleError as error:
            raise HTTPException(422, str(error)) from error
        return {"rule": d.rule, "how": d.how, "unused": d.unused, "questions": d.questions, "problems": d.problems}

    @app.post("/rules/describe")
    def rules_describe(body: NewRule, user: str = Depends(need(*ANY))):
        """Say a rule back in words, or list what is wrong with it. Nothing is saved."""
        try:
            return {"says": R.describe(R.parse_rule(body.rule)), "problems": []}
        except R.RuleError as error:
            return {"says": None, "problems": error.problems}

    @app.get("/scorecard")
    def scorecard(user: str = Depends(need(*ANY))):
        return scores.build(Path(__file__).parent)

    @app.post("/rules", status_code=201)
    def rules_create(body: NewRule, user: str = Depends(need("author"))):
        rule_id, version = ruled(lambda: book.create(body.rule, user, body.drafted_from))
        return {"rule_id": rule_id, "version": version}

    @app.get("/rules")
    def rules_list(user: str = Depends(need(*ANY))):
        return book.list_rules()

    @app.get("/rules/{rule_id}")
    def rules_history(rule_id: str, user: str = Depends(need(*ANY))):
        return ruled(lambda: book.history(rule_id))

    @app.get("/rules/{rule_id}/diff")
    def rules_diff(rule_id: str, a: int, b: int, user: str = Depends(need(*ANY))):
        return ruled(lambda: book.diff(rule_id, a, b))

    @app.get("/command")
    def command(user: str = Depends(need(*ANY))):
        """Everything worth a glance, in one call."""
        intact, bad, head = store.verify_audit()
        log = store.audit_log()
        rules = book.list_rules()
        by_state: dict[str, int] = {}
        for r in rules:
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        active = store.active()
        held = sorted({r["quarter"] for r in store.releases()})
        return {"lines_received": ledger.last_sequence(), **ledger.summary(),
                "rules": {"by_state": by_state, "total": len(rules),
                          "waiting_for_approval": [{"rule_id": r["rule_id"], "version": r["version"], "author": r["author"]}
                                                   for r in rules if r["state"] == "tested" and not r["approver"]]},
                "audit": {"intact": intact, "first_bad_seq": bad, "head": head, "entries": len(log),
                          "recent": [{"at": e["at"], "actor": e["actor"], "action": e["action"]} for e in log[-6:]][::-1]},
                "snapshot": {"id": active, "synthetic": store.is_synthetic(), "quarters": held, "releases": len(store.releases()),
                             "snapshots": len(store.snapshots())}}

    @app.get("/rules/{rule_id}/versions/{version}/check")
    def rules_check(rule_id: str, version: int, user: str = Depends(need(*ANY))):
        return ruled(lambda: book.check(rule_id, version))

    @app.post("/rules/{rule_id}/versions/{version}/test")
    def rules_test(rule_id: str, version: int, user: str = Depends(need("author"))):
        return ruled(lambda: book.test(rule_id, version, user))

    @app.post("/rules/{rule_id}/versions/{version}/simulate")
    def rules_simulate(rule_id: str, version: int, body: Simulate, user: str = Depends(need("author"))):
        frame = pl.DataFrame([l.model_dump() for l in body.lines], schema={c: pl.String for c in COLUMNS}).with_columns(
            sequence_id=pl.int_range(1, len(body.lines) + 1, dtype=pl.Int64))
        return ruled(lambda: book.simulate(rule_id, version, frame, user))

    @app.post("/rules/{rule_id}/versions/{version}/approve")
    def rules_approve(rule_id: str, version: int, user: str = Depends(need("approver"))):
        ruled(lambda: book.approve(rule_id, version, user))
        return {"state": "approved"}

    @app.post("/rules/{rule_id}/versions/{version}/shadow")
    def rules_shadow(rule_id: str, version: int, user: str = Depends(need("approver"))):
        return {"active_snapshot": ruled(lambda: book.shadow(rule_id, version, user))}

    @app.post("/rules/{rule_id}/versions/{version}/activate")
    def rules_activate(rule_id: str, version: int, user: str = Depends(need("approver"))):
        return {"active_snapshot": ruled(lambda: book.activate(rule_id, version, user))}

    @app.post("/rules/{rule_id}/versions/{version}/retire")
    def rules_retire(rule_id: str, version: int, user: str = Depends(need("approver"))):
        return {"active_snapshot": ruled(lambda: book.retire(rule_id, version, user))}

    @app.post("/rules/{rule_id}/rollback")
    def rules_rollback(rule_id: str, user: str = Depends(need("approver"))):
        return {"active_snapshot": ruled(lambda: book.rollback(rule_id, user))}

    return app
