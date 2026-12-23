"""Batch processing of the claim stream.

A batch never splits a same-day group when made by `partition`. Lines that arrive later
for an already decided group cause the whole group to be decided again; changed lines get
a new version that supersedes the old one. Nothing is overwritten.

Each batch is written as two Parquet files; the results file is renamed into place last
and is the commit marker, so a restarted job skips finished batches and redoes the rest.

Usage: python stream.py <input.parquet> <out_dir> --store DIR [--batches N] [--pause-ms N]
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import polars as pl

import ingest
import reference
from engine import COLUMNS, Engine
from schemas import ClaimLine
from store import LoadedSnapshot, Store, StoreError

KEY = ["k_source", "k_beneficiary", "k_provider", "k_day"]


def group_keys(frame: pl.DataFrame) -> pl.DataFrame:
    """The same-day group of each line, normalised the way the engine groups."""
    strip = lambda c: pl.col(c).fill_null("").str.strip_chars()
    return frame.with_columns(
        k_source=strip("source").str.to_lowercase(), k_beneficiary=strip("beneficiary"),
        k_provider=strip("provider"), k_day=strip("dos").str.replace_all("-", ""))


def partition(frame: pl.DataFrame, batches: int) -> list[pl.DataFrame]:
    """Split into about `batches` parts without splitting a group. Deterministic."""
    keyed = group_keys(frame).with_columns(
        part=(pl.struct(KEY).rank("dense") - 1) % max(batches, 1))
    return [p.drop(*KEY, "part") for p in keyed.partition_by("part", maintain_order=True)]


def _signature(results: pl.DataFrame, edits: pl.DataFrame) -> pl.DataFrame:
    fired = (edits.sort("kind", "rule_id", "quarter", "release", "rule_version")
             .group_by("sequence_id", maintain_order=True)
             .agg(edits=pl.concat_str(["kind", "rule_id", "quarter", "release", pl.col("rule_version").cast(pl.String).fill_null("")],
                                      separator="|").str.join(";")))
    return (results.join(fired, on="sequence_id", how="left")
            .select("sequence_id", "disposition", pl.col("edits").fill_null("")))


def decide(engine: Engine, lines: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
    outcome = engine.run(lines)
    results = (outcome.results.join(lines.select("sequence_id", "claim_id", "line_id"),
                                    on="sequence_id", how="left", maintain_order="left")
               .with_columns(snapshot_id=pl.lit(outcome.snapshot_id), version=pl.lit(1, pl.Int32),
                             supersedes=pl.lit(None, pl.Int32)))
    return results, outcome.edits.with_columns(version=pl.lit(1, pl.Int32))


class Processor:
    """Keeps enough history to adjust earlier decisions when late lines arrive.
    Subclasses may keep that history elsewhere by overriding the four hooks."""

    def __init__(self):
        self.history: pl.DataFrame | None = None
        self.latest: dict[int, tuple[int, str, str]] = {}  # sequence_id -> version, disposition, edits
        self.pending: dict[int, tuple[int, str, str]] = {}
        self.codes: dict[int, str] = {}

    def _late_lines(self, lines: pl.DataFrame) -> pl.DataFrame | None:
        if self.history is None:
            return None
        return self.history.join(lines.select(KEY).unique(), on=KEY, how="semi")

    def _latest_for(self, seqs: list[int]) -> dict:
        return {s: self.latest[s] for s in seqs if s in self.latest}

    def _record(self, seq: int, value: tuple) -> None:
        self.latest[seq] = value

    def _remember(self, lines: pl.DataFrame) -> None:
        self.history = lines if self.history is None else pl.concat([self.history, lines])

    def submit(self, engine: Engine, batch: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
        """Decide the batch; returns new results and adjustments of earlier ones."""
        lines = group_keys(batch.select("sequence_id", *COLUMNS))
        late = self._late_lines(lines)
        together = lines if late is None or not late.height else pl.concat([late, lines])
        results, edits = decide(engine, together.drop(KEY))
        self.codes = dict(zip(together["sequence_id"].to_list(), together["code"].to_list()))
        signature = {r[0]: (r[1], r[2]) for r in _signature(results, edits).iter_rows()}
        known = self._latest_for(list(signature))
        self.pending, versions = {}, {}
        for seq, (disposition, fired) in signature.items():
            old = known.get(seq)
            if old is None:
                versions[seq] = (1, None)
            elif (old[1], old[2]) != (disposition, fired):
                versions[seq] = (old[0] + 1, old[0])
            else:
                continue
            self._record(seq, (versions[seq][0], disposition, fired))
            self.pending[seq] = (versions[seq][0], disposition, fired)
        self._remember(lines)
        picked = pl.DataFrame(
            {"sequence_id": list(versions), "version": [v for v, _ in versions.values()],
             "supersedes": [s for _, s in versions.values()]},
            schema={"sequence_id": pl.Int64, "version": pl.Int32, "supersedes": pl.Int32})
        results = results.drop("version", "supersedes").join(picked, on="sequence_id")
        edits = edits.drop("version").join(picked.select("sequence_id", "version"), on="sequence_id")
        return results.sort("sequence_id"), edits.sort("sequence_id", "kind", "rule_id")


class DurableProcessor(Processor):
    """History and versions live in a Ledger, so nothing is held in memory or lost on restart."""

    def __init__(self, ledger):
        super().__init__()
        self.ledger = ledger

    def _late_lines(self, lines):
        keys = {"\x1f".join(r) for r in lines.select(KEY).unique().iter_rows()}
        rows = self.ledger.lines_in_groups(keys)
        if not rows:
            return None
        frame = pl.DataFrame(rows, schema={"seq": pl.Int64, **{c: pl.String for c in COLUMNS}, "gkey": pl.String}
                             ).rename({"seq": "sequence_id"}).drop("gkey")
        return group_keys(frame.select("sequence_id", *COLUMNS))

    def _latest_for(self, seqs):
        return self.ledger.latest(seqs)

    def _record(self, seq, value):
        pass  # the caller commits self.pending together with the batch

    def _remember(self, lines):
        pass


def write_batch(out: Path, number: int, results: pl.DataFrame, edits: pl.DataFrame) -> None:
    for name, frame in (("edits", edits), ("results", results)):
        temporary = out / f"{name}-{number:05d}.tmp"
        frame.write_parquet(temporary)
        os.replace(temporary, out / f"{name}-{number:05d}.parquet")


class JobError(Exception):
    pass


def _input_hash(frame: pl.DataFrame) -> str:
    buffer = io.BytesIO()
    frame.write_ipc(buffer)
    return hashlib.sha256(buffer.getvalue()).hexdigest()


def job_manifest(out: Path) -> dict | None:
    path = Path(out) / "job.json"
    return json.loads(path.read_text()) if path.exists() else None


def run_job(engine: Engine, frame: pl.DataFrame, out: Path, batches: int, pause: float = 0) -> dict:
    """Process a whole file of lines, skipping batches already committed. The first run
    records the input, batch count and snapshot in job.json; a restart keeps the recorded
    batch count and refuses a different input or snapshot."""
    out.mkdir(parents=True, exist_ok=True)
    digest = _input_hash(frame)
    recorded = job_manifest(out)
    if recorded is None:
        recorded = {"input_sha256": digest, "lines": frame.height, "batches": batches,
                    "snapshot_id": engine.snapshot_id}
        temporary = out / "job.json.tmp"
        temporary.write_text(json.dumps(recorded))
        os.replace(temporary, out / "job.json")
    elif recorded["input_sha256"] != digest:
        raise JobError("this output folder belongs to a different input; use a new folder")
    elif recorded["snapshot_id"] != engine.snapshot_id:
        raise JobError(f"this job runs on snapshot {recorded['snapshot_id']}, not {engine.snapshot_id}")
    batches = recorded["batches"]
    done = skipped = 0
    for number, batch in enumerate(partition(frame, batches)):
        if (out / f"results-{number:05d}.parquet").exists():
            skipped += 1
            continue
        write_batch(out, number, *decide(engine, batch))
        done += 1
        time.sleep(pause)
    return {"processed": done, "already_committed": skipped}


def read_output(out: Path, name: str = "results") -> pl.DataFrame:
    return pl.read_parquet(sorted(Path(out).glob(f"{name}-*.parquet")))


def reconcile(frame: pl.DataFrame, results: pl.DataFrame) -> dict:
    """Compare counts per ID (not sets): each input line has exactly one first decision."""
    first = results.filter(pl.col("version") == 1)
    counts = frame.select("sequence_id").join(
        first.group_by("sequence_id").len(), on="sequence_id", how="left").with_columns(pl.col("len").fill_null(0))
    source = ["claim_id", "line_id"]
    by_source = frame.group_by(source).len("in").join(
        first.group_by(source).len("out"), on=source, how="full", coalesce=True, nulls_equal=True)
    by_source = by_source.with_columns(pl.col("in").fill_null(0), pl.col("out").fill_null(0))
    return {
        "input_lines": frame.height,
        "lost": counts.filter(pl.col("len") == 0).height,
        "duplicated": counts.filter(pl.col("len") > 1).height,
        "unaccounted": first.join(frame, on="sequence_id", how="anti").height,
        "source_line_mismatches": by_source.filter(pl.col("in") != pl.col("out")).height,
        "duplicate_source_lines": frame.height - frame.select(source).n_unique(),
        "processed": first.filter(pl.col("disposition") != "QUARANTINED").height,
        "quarantined": first.filter(pl.col("disposition") == "QUARANTINED").height,
        "not_evaluable": first.filter(pl.col("disposition") == "NOT_EVALUABLE").height,
        "adjustments": results.height - first.height,
    }


# hot reload ------------------------------------------------------------------

class ReloadError(Exception):
    pass


def subset(snapshot, lines: pl.DataFrame) -> LoadedSnapshot:
    """The table rows involving the codes in these lines, so the reference engine can check them."""
    wanted = np.array(sorted({ingest.encode(c) for c in lines["code"].to_list()
                              if len(c) == 5 and c.isalnum()}), np.int64)
    tables = {}
    for key, entry in snapshot.tables.items():
        c = entry["columns"]
        keep = (np.isin(c["code"], wanted) if "code" in c else
                np.isin(c["key"] // ingest.CODE_BASE, wanted) & np.isin(c["key"] % ingest.CODE_BASE, wanted))
        tables[key] = {"release": entry["release"], "columns": {n: a[keep] for n, a in c.items()}}
    return LoadedSnapshot(snapshot.snapshot_id, tables, snapshot.synthetic, snapshot.rules)


def canary(snapshot, engine: Engine, rows: int = 20) -> int:
    """Sample cases built from the new tables: the fast and reference engines must agree."""
    lines = []
    sources = {"PRA": "practitioner", "OPH": "outpatient", "DME": "dme"}
    for (quarter, table, kind), entry in sorted(snapshot.tables.items()):
        c = entry["columns"]
        dos = f"{quarter[:4]}-{3 * int(quarter[5]) - 1:02d}-15"
        step = max(len(c["code" if kind == "mue" else "key"]) // rows, 1)
        groups = ([[int(v)] for v in c["code"][::step][:rows]] if kind == "mue" else
                  [list(divmod(int(k), ingest.CODE_BASE)) for k in c["key"][::step][:rows]])
        for n, codes in enumerate(groups):
            for i, code in enumerate(codes):
                lines.append((f"{quarter}{table}{kind}{n}", str(i), f"B{n}-{kind}", "P", dos, sources[table],
                              np.base_repr(code, 36).zfill(5), "", "3"))
    frame = pl.DataFrame(lines, schema={c: pl.String for c in COLUMNS}, orient="row").with_columns(
        sequence_id=pl.int_range(1, len(lines) + 1, dtype=pl.Int64))
    outcome = engine.run(frame)
    expected = reference.evaluate(subset(snapshot, frame), [
        ClaimLine(*line[:7], (), line[8], n) for n, line in enumerate(lines, 1)])
    got = dict(outcome.results.select("sequence_id", "disposition").iter_rows())
    fired: dict[int, set] = {}
    for seq, kind, rule in outcome.edits.select("sequence_id", "kind", "rule_id").iter_rows():
        fired.setdefault(seq, set()).add((kind, rule))
    for r in expected:
        if got[r.sequence_id] != r.disposition.value or fired.get(r.sequence_id, set()) != {
                (e.edit_type.value, e.rule_id) for e in r.edits}:
            raise ReloadError("sample cases disagree with the reference engine")
    return len(expected)


class Live:
    """The engine in service. A batch reads `engine` once and keeps it to the end, so a
    swap (one reference assignment) never changes tables under a running batch."""

    def __init__(self, store: Store):
        self.store = store
        self._cache: dict = {}
        self._writer = threading.Lock()
        active = store.active()
        if active is None:
            raise StoreError("no active snapshot")
        self.snapshot = store.load(active)
        self.engine = Engine(self.snapshot, self._cache)
        self._previous = self.engine
        # What exists now stays for good. Set it aside, or a full memory clean-up rescans all of it
        # (50 to 170 ms, everything stopped) in the middle of a stream. New objects are still collected.
        gc.collect()
        gc.freeze()

    def _build(self, snapshot) -> Engine:
        return Engine(snapshot, self._cache)

    def _swap(self, engine: Engine) -> None:
        self._previous, self.engine = self.engine, engine
        keep = {id(i) for e in (self.engine, self._previous) for i in e.ptp.values()}
        for mark in [m for m, index in self._cache.items() if id(index) not in keep]:
            del self._cache[mark]

    def switch(self, snapshot_id: str, actor: str) -> str:
        """Verify hashes and sample cases first; only then activate and swap."""
        with self._writer:
            snapshot = self.store.load(snapshot_id)
            engine = self._build(snapshot)
            canary(snapshot, engine)
            self.store.activate(snapshot_id, actor)
            self._swap(engine)
            self.snapshot = snapshot
        return snapshot_id

    def reload(self, folder: Path, actor: str = "reload") -> str:
        """Compile the folder's releases in a separate process, then switch to them."""
        command = [sys.executable, str(Path(__file__).with_name("ingest.py")), str(folder),
                   "--store", str(self.store.root)]
        done = subprocess.run(command, capture_output=True, text=True)
        if done.returncode:
            refused = [l for l in done.stdout.splitlines() if l.startswith("REFUSED")]
            raise ReloadError("; ".join(refused) or "ingestion failed")
        return self.switch(self.store.create_snapshot(actor), actor)

    def rollback(self, actor: str = "reload") -> str:
        with self._writer:
            previous = self.store.rollback(actor)
            engine = (self._previous if self._previous.snapshot_id == previous.snapshot_id
                      else self._build(previous))
            self._swap(engine)
            self.snapshot = previous
        return previous.snapshot_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input")
    parser.add_argument("out")
    parser.add_argument("--store", required=True)
    parser.add_argument("--batches", type=int, default=10)
    parser.add_argument("--pause-ms", type=int, default=0)
    args = parser.parse_args(argv)
    store = Store(Path(args.store))
    recorded = job_manifest(Path(args.out))
    snapshot = recorded["snapshot_id"] if recorded else store.active()
    if snapshot is None:
        parser.error("no active snapshot")
    frame = pl.read_parquet(args.input)
    try:
        print(run_job(Engine(store.load(snapshot)), frame, Path(args.out), args.batches, args.pause_ms / 1000))
    except JobError as error:
        print(f"REFUSED {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
