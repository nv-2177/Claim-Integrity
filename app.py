"""HTTP API. Rule endpoints arrive with Phase 6 and the UI with Phase 7.

There are no uploads: POST /releases names a folder inside the server's incoming folder.
There is no authentication yet, so run it on localhost only.

Run: PRECEPT_STORE=<dir> PRECEPT_INCOMING=<dir> python -m uvicorn app:create_app --factory
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import polars as pl
from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import assistant
import rules as R
import stream
from rulebook import RuleBook, RuleBookError
from engine import COLUMNS, REASONS, explain
from stream import group_keys
from ledger import Ledger, body_hash, group_key
from store import Store, StoreError

MAX_LINES = 10_000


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
    folder: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class Draft(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    use_llm: bool = True


class NewRule(BaseModel):
    rule: dict
    author: str = Field(min_length=1, max_length=64)
    drafted_from: str = Field("", max_length=1000)


class Who(BaseModel):
    actor: str = Field(min_length=1, max_length=64)


class Simulate(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    lines: list[Line] = Field(min_length=1, max_length=MAX_LINES)


def create_app(store_dir: str | None = None, incoming: str | None = None) -> FastAPI:
    store = Store(Path(store_dir or os.environ["PRECEPT_STORE"]))
    inbox = Path(incoming or os.environ.get("PRECEPT_INCOMING", store.root / "incoming"))
    live = stream.Live(store)
    ledger = Ledger(store.root / "claims.db")
    processor = stream.DurableProcessor(ledger)
    lock = threading.Lock()
    app = FastAPI(title="PRECEPT")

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

    @app.post("/claims/stream")
    def claims_stream(batch: Batch, idempotency_key: str | None = Header(None, min_length=1, max_length=128)):
        """Decide a batch. With an Idempotency-Key header a retry returns the stored answer
        and adds nothing; without one, identical lines are separate lines (D-25)."""
        raw = [line.model_dump() for line in batch.lines]
        digest = body_hash(raw)
        with lock:
            if idempotency_key:
                seen = ledger.seen(idempotency_key)
                if seen:
                    if seen[0] != digest:
                        raise HTTPException(409, "this Idempotency-Key was used with different lines")
                    return seen[1]
            first = ledger.last_sequence() + 1
            frame = pl.DataFrame(raw, schema={c: pl.String for c in COLUMNS}).with_columns(
                sequence_id=pl.int_range(first, first + len(raw), dtype=pl.Int64))
            results, edits = processor.submit(live.engine, frame)
            codes = {s: (c or "").strip().upper() for s, c in processor.codes.items()}
            fired: dict[int, list] = {}
            for edit in edits.iter_rows(named=True):
                fired.setdefault(edit["sequence_id"], []).append({**edit, "reason": explain(edit)})
            rows, stored = [], []
            for result in results.iter_rows(named=True):
                seq = result["sequence_id"]
                no_mue = result.pop("no_mue")
                record = {**result, "reason_code": result["reason"], "edits": fired.get(seq, []),
                          "reason": REASONS.get(result["reason"]),
                          "notes": [f"no published MUE for {codes[seq]}"] if no_mue else []}
                rows.append(record)
                version, disposition, sig = processor.pending[seq]
                stored.append({"seq": seq, "version": version, "disposition": disposition, "sig": sig,
                               "record": record})
            keys = group_keys(frame)
            new_lines = [{"seq": s, "gkey": group_key(a_, b_, c_, d_), **{c: line[c] for c in COLUMNS}}
                         for s, a_, b_, c_, d_, line in zip(
                             frame["sequence_id"].to_list(), keys["k_source"].to_list(), keys["k_beneficiary"].to_list(),
                             keys["k_provider"].to_list(), keys["k_day"].to_list(), raw)]
            response = {"results": [r for r in rows if r["sequence_id"] >= first],
                        "adjustments": [r for r in rows if r["sequence_id"] < first]}
            ledger.commit(idempotency_key, digest, new_lines, stored, response)
        return response

    @app.get("/results/{sequence_id}")
    def result(sequence_id: int):
        versions = ledger.versions(sequence_id)
        if not versions:
            raise HTTPException(404, "no such line")
        return {"current": versions[-1], "superseded": versions[:-1]}

    @app.post("/releases")
    def releases(release: Release):
        folder = inbox / release.folder
        if not folder.is_dir():
            raise HTTPException(404, "no such folder in the incoming area")
        return {"active_snapshot": guarded(lambda: live.reload(folder, "api"))}

    @app.post("/snapshots/rollback")
    def rollback():
        return {"active_snapshot": guarded(lambda: live.rollback("api"))}

    @app.post("/snapshots/{snapshot_id}/activate")
    def activate(snapshot_id: str):
        return {"active_snapshot": guarded(lambda: live.switch(snapshot_id, "api"))}

    # rule studio. Names come from the request body: there is no authentication yet (D-43),
    # so "the author cannot approve" holds for honest callers only.
    book = RuleBook(store, lambda: (live.engine, live.snapshot), live.switch)

    def ruled(action):
        try:
            with lock:
                return action()
        except (RuleBookError, R.RuleError, StoreError, stream.ReloadError) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/rules/draft")
    def rules_draft(body: Draft):
        """Plain words to a rule draft. Nothing is saved; the author reads it and POSTs /rules."""
        try:
            d = assistant.draft(body.text, use_llm=body.use_llm)
        except R.RuleError as error:
            raise HTTPException(422, str(error)) from error
        return {"rule": d.rule, "how": d.how, "unused": d.unused, "questions": d.questions, "problems": d.problems}

    @app.post("/rules", status_code=201)
    def rules_create(body: NewRule):
        rule_id, version = ruled(lambda: book.create(body.rule, body.author, body.drafted_from))
        return {"rule_id": rule_id, "version": version}

    @app.get("/rules")
    def rules_list():
        return book.list_rules()

    @app.get("/rules/{rule_id}")
    def rules_history(rule_id: str):
        return ruled(lambda: book.history(rule_id))

    @app.get("/rules/{rule_id}/versions/{version}/check")
    def rules_check(rule_id: str, version: int):
        return ruled(lambda: book.check(rule_id, version))

    @app.post("/rules/{rule_id}/versions/{version}/test")
    def rules_test(rule_id: str, version: int, who: Who):
        return ruled(lambda: book.test(rule_id, version, who.actor))

    @app.post("/rules/{rule_id}/versions/{version}/simulate")
    def rules_simulate(rule_id: str, version: int, body: Simulate):
        frame = pl.DataFrame([l.model_dump() for l in body.lines], schema={c: pl.String for c in COLUMNS}).with_columns(
            sequence_id=pl.int_range(1, len(body.lines) + 1, dtype=pl.Int64))
        return ruled(lambda: book.simulate(rule_id, version, frame, body.actor))

    @app.post("/rules/{rule_id}/versions/{version}/approve")
    def rules_approve(rule_id: str, version: int, who: Who):
        ruled(lambda: book.approve(rule_id, version, who.actor))
        return {"state": "approved"}

    @app.post("/rules/{rule_id}/versions/{version}/shadow")
    def rules_shadow(rule_id: str, version: int, who: Who):
        return {"active_snapshot": ruled(lambda: book.shadow(rule_id, version, who.actor))}

    @app.post("/rules/{rule_id}/versions/{version}/activate")
    def rules_activate(rule_id: str, version: int, who: Who):
        return {"active_snapshot": ruled(lambda: book.activate(rule_id, version, who.actor))}

    @app.post("/rules/{rule_id}/versions/{version}/retire")
    def rules_retire(rule_id: str, version: int, who: Who):
        return {"active_snapshot": ruled(lambda: book.retire(rule_id, version, who.actor))}

    @app.post("/rules/{rule_id}/rollback")
    def rules_rollback(rule_id: str, who: Who):
        return {"active_snapshot": ruled(lambda: book.rollback(rule_id, who.actor))}

    return app
