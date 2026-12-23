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

import stream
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

    return app
