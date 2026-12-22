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
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import stream
from engine import COLUMNS, REASONS, explain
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
    processor = stream.Processor()
    decided: dict[int, list[dict]] = {}
    lock = threading.Lock()
    next_id = [1]
    app = FastAPI(title="PRECEPT")

    def guarded(action):
        try:
            return action()
        except (StoreError, stream.ReloadError) as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/health")
    def health():
        return {"status": "ok", "active_snapshot": live.engine.snapshot_id, "lines_received": next_id[0] - 1}

    @app.post("/claims/stream")
    def claims_stream(batch: Batch):
        with lock:
            first = next_id[0]
            next_id[0] += len(batch.lines)
            frame = pl.DataFrame([line.model_dump() for line in batch.lines],
                                 schema={c: pl.String for c in COLUMNS}).with_columns(
                sequence_id=pl.int_range(first, next_id[0], dtype=pl.Int64))
            results, edits = processor.submit(live.engine, frame)
            fired: dict[int, list] = {}
            for edit in edits.iter_rows(named=True):
                fired.setdefault(edit["sequence_id"], []).append({**edit, "reason": explain(edit)})
            rows = []
            for result in results.iter_rows(named=True):
                record = {**result, "edits": fired.get(result["sequence_id"], []),
                          "reason": REASONS.get(result["quarantine"])}
                decided.setdefault(result["sequence_id"], []).append(record)
                rows.append(record)
        new = [r for r in rows if r["sequence_id"] >= first]
        return {"results": new, "adjustments": [r for r in rows if r["sequence_id"] < first]}

    @app.get("/results/{sequence_id}")
    def result(sequence_id: int):
        if sequence_id not in decided:
            raise HTTPException(404, "no such line")
        versions = decided[sequence_id]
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
