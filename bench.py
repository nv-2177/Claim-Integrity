"""Benchmark: 1,000,000 made-up claim lines against large made-up tables.

End-to-end = read file, partition, validate, group, PTP, MUE, build trace rows, write.
Cold = a new process, including loading and verifying two snapshots and building indexes.
The operating system's file cache is not flushed.
--rules N repeats the run with N custom rules that went through the real gates.

Usage: python bench.py [--lines N] [--runs N] [--out bench_results.json] [--work DIR]
       python bench.py --full-path      table load + CSV input + decisions + an explanation per edit
       python bench.py --api            the same lines through POST /claims/stream of a running service
       python bench.py --new-quarter    load a quarter nobody held while lines are streaming
"""
from __future__ import annotations

import argparse
import functools
import gc
import hashlib
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import numpy as np
import polars as pl
import psutil

import claims
import ingest
import reference
import rulebook
import stream
from engine import COLUMNS, Engine, explain
from schemas import ClaimLine
from store import Store

HERE = Path(__file__).resolve().parent
QUARTERS = ["2026Q4", "2027Q1"]
NEW_QUARTER = "2027Q2"  # held by nobody until the new-quarter proof loads it
CODES = [f"Z{i:04d}" for i in range(10_000)] + [f"Y{i:04d}" for i in range(2_000)]
PTP_ROWS, MUE_ROWS, BATCHES, SEED = 2_400_000, 9_000, 10, 20261222


def quarter_tables(quarter: str, q: int, ptp_rows: int):
    """(kind, table, columns) of one made-up quarter; `q` seeds it, so every quarter differs."""
    ids = np.array([ingest.encode(c) for c in CODES], np.int64)
    ids.sort()
    for t, table in enumerate(("PRA", "OPH", "DME")):
        rng = np.random.default_rng([SEED, q, t])
        if table != "DME":
            a, b = rng.integers(0, len(ids), (2, int(ptp_rows * 1.2)))
            low, high = np.minimum(a, b)[a != b], np.maximum(a, b)[a != b]
            key = np.unique(ids[low] * ingest.CODE_BASE + ids[high])
            key = np.sort(rng.choice(key, min(ptp_rows, len(key)), replace=False))
            yield "ptp", table, {
                "key": key, "effective": np.full(len(key), 20200101, np.int32),
                "deletion": np.where(rng.random(len(key)) < .05, 20261115, ingest.OPEN_END).astype(np.int32),
                "indicator": rng.choice(np.array([0, 1], np.int8), len(key), p=[.3, .7])}
        codes = np.sort(rng.choice(ids, MUE_ROWS, replace=False)).astype(np.int32)
        yield "mue", table, {"code": codes, "value": rng.integers(1, 9, MUE_ROWS).astype(np.int32),
                             "mai": rng.choice(np.array([1, 2, 3], np.int8), MUE_ROWS, p=[.2, .4, .4])}


def build_tables(store: Store, ptp_rows: int = PTP_ROWS) -> None:
    """Made-up tables in the compiled format, sized like a quarter of the large CMS files.
    Column one always sorts before column two, so the edits contain chains but no loops."""
    store.set_synthetic(True)  # made-up tables: D-12 treats Y codes as E/M
    for q, quarter in enumerate(QUARTERS):
        for kind, table, columns in quarter_tables(quarter, q, ptp_rows):
            store.register(ingest.Parsed(quarter, kind, table, columns, ()), "bench")


def decode(value: int) -> str:
    return np.base_repr(value, 36).zfill(5)


def make_stream(snapshot, lines: int, quarters: list[str] = QUARTERS) -> pl.DataFrame:
    """Made-up lines dated in `quarters`; the injected scenarios come from the last one's tables."""
    key = snapshot.tables[quarters[-1], "PRA", "ptp"]["columns"]["key"]
    mue = snapshot.tables[quarters[-1], "PRA", "mue"]["columns"]
    picks = np.random.default_rng(SEED).choice(len(key), 500, replace=False)
    pairs = [tuple(decode(v) for v in divmod(int(k), ingest.CODE_BASE)) for k in key[picks]]
    limits = [(decode(int(c)), int(v)) for c, v in zip(mue["code"][:500], mue["value"][:500])]
    order = list(np.random.default_rng(SEED).permutation(CODES))
    return claims.assign_sequence(claims.synthetic_stream(lines, quarters, order, pairs, limits))


def prepare(work: Path, lines: int) -> dict:
    """Create the tables, two snapshots and the dataset once; reuse them afterwards."""
    meta_path = work / f"bench-{lines}.json"
    if meta_path.exists():
        return json.loads(meta_path.read_text())
    store = Store(work / "store")
    build_tables(store)
    first = store.create_snapshot("bench")
    store.activate(first, "bench")
    # a replacement release of one table gives a second snapshot
    loaded = store.load(first)
    columns = dict(loaded.tables["2027Q1", "PRA", "mue"]["columns"])
    columns["value"] = columns["value"] + 1
    store.register(ingest.Parsed("2027Q1", "mue", "PRA", columns, ()), "bench")
    second = store.create_snapshot("bench")
    data = work / f"claims-{lines}.parquet"
    make_stream(loaded, lines).write_parquet(data)
    meta = {"data": str(data), "sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
            "snapshots": [first, second], "lines": lines}
    meta_path.write_text(json.dumps(meta))
    return meta


def prepare_real(work: Path, store: Store, carriers: list[Path], lines: int, quarters: list[str]) -> dict:
    """Real tables (the store's active snapshot) and a stream of DE-SynPUF carrier lines
    (D-30, D-31), plus 2% copied DME lines (D-32) and labelled injected scenarios (D-33).
    A second snapshot (MUE practitioner values + 1) gives the cold runs something to load,
    as in the made-up benchmark. Nothing here is written inside the repository."""
    work.mkdir(parents=True, exist_ok=True)
    first = store.active()
    held = store.load(first)
    base = lines * 100 // 102
    while base + int(base * 0.02) < lines:
        base += 1
    while base + int(base * 0.02) > lines:
        base -= 1
    real = pl.concat([claims.load_synpuf(path, "practitioner", quarters) for path in carriers])
    real = claims.sample_beneficiaries(real, base)
    key = held.tables[quarters[-1], "PRA", "ptp"]["columns"]["key"]
    mue = held.tables[quarters[-1], "PRA", "mue"]["columns"]
    picks = np.random.default_rng(SEED).choice(len(key), min(500, len(key)), replace=False)
    pairs = [tuple(decode(v) for v in divmod(int(k), ingest.CODE_BASE)) for k in key[picks]]
    limits = [(decode(int(c)), int(v)) for c, v in zip(mue["code"][:500], mue["value"][:500]) if int(v) > 0]
    stream_frame = claims.add_dme(claims.inject_scenarios(real, pairs, limits))
    columns = dict(held.tables[quarters[-1], "PRA", "mue"]["columns"])
    columns["value"] = columns["value"] + 1
    store.register(ingest.Parsed(quarters[-1], "mue", "PRA", columns, ()), "bench")
    second = store.create_snapshot("bench")
    data = work / f"claims-{lines}.parquet"
    claims.assign_sequence(stream_frame).write_parquet(data)
    meta = {"data": str(data), "sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
            "snapshots": [first, second], "lines": stream_frame.height}
    (work / f"bench-{lines}.json").write_text(json.dumps(meta))
    return meta


def load_engines(work: Path, snapshots: list[str], store_name: str = "store"):
    store, cache = Store(work / store_name), {}
    loaded = [store.load(s) for s in snapshots]
    return loaded, [Engine(s, cache) for s in loaded]


def one_run(engine: Engine, data: str, out: Path) -> dict:
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    start = time.perf_counter()
    batches = stream.partition(pl.read_parquet(data), BATCHES)
    ready = time.perf_counter()
    matching = 0.0
    for number, batch in enumerate(batches):
        before = time.perf_counter()
        results, edits = stream.decide(engine, batch)
        matching += time.perf_counter() - before
        stream.write_batch(out, number, results, edits)
    end = time.perf_counter()
    return {"read_partition_s": ready - start, "matching_s": matching, "end_to_end_s": end - start}


def peak_memory_mb() -> float:
    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None)
    if peak is None:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
    return peak / 2 ** 20


def verify(snapshot, data: str | pl.DataFrame, out: Path, groups: int = 3000) -> dict:
    """Compare the benchmark's own output files with the reference engine."""
    keyed = stream.group_keys(data if isinstance(data, pl.DataFrame) else pl.read_parquet(data))
    names = keyed.select(stream.KEY).unique(maintain_order=True)
    sample = keyed.join(names.sample(min(groups, names.height), seed=1),
                        on=stream.KEY, how="semi").sort("sequence_id")
    lines = [ClaimLine(*(r[c] for c in COLUMNS[:7]), tuple(r["modifiers"].split()), r["units"], r["sequence_id"])
             for r in sample.iter_rows(named=True)]
    expected = reference.evaluate(stream.subset(snapshot, sample), lines)
    ids = sample.select("sequence_id")
    results = dict(stream.read_output(out).join(ids, on="sequence_id").select("sequence_id", "disposition").iter_rows())
    fired: dict[int, set] = {}
    for seq, kind, rule in stream.read_output(out, "edits").join(ids, on="sequence_id").select(
            "sequence_id", "kind", "rule_id").iter_rows():
        fired.setdefault(seq, set()).add((kind, rule))
    wrong = sum(results[r.sequence_id] != r.disposition.value
                or fired.get(r.sequence_id, set()) != {(e.edit_type.value, e.rule_id) for e in r.edits}
                for r in expected)
    return {"lines_checked": len(expected), "disagreements": wrong}


def edit_rates(data: str, out: Path) -> dict:
    joined = stream.read_output(out).join(pl.read_parquet(data, columns=["sequence_id", "scenario"]), on="sequence_id")
    by = joined.group_by("scenario").agg(lines=pl.len(), denied=(pl.col("disposition") == "DENY").sum())
    return {r["scenario"]: {"lines": r["lines"], "denied": r["denied"],
                            "denial_rate": round(r["denied"] / r["lines"], 4)}
            for r in by.sort("scenario").iter_rows(named=True)}


def make_rules(count: int) -> list[dict]:
    """`count` made-up rules: mostly one exact code, some code lists and ranges, some matching any code."""
    rng = np.random.default_rng(SEED + 1)
    zs = [c for c in CODES if c.startswith("Z")]
    picks = [zs[i] for i in rng.permutation(len(zs))[:count]]
    out = []
    for n in range(count):
        base = {"rule_id": f"BENCH-{n:04d}", "action": "DENY" if n % 3 else "REVIEW", "citation": "benchmark",
                "message": "made-up benchmark rule"}
        kind = n % 25
        if kind == 0:      # a range of 20 codes
            low = (n // 25) * 20 + 9000
            base["codes"] = [f"Z{low:04d}-Z{low + 19:04d}"]
        elif kind == 1:    # a short list
            base["codes"] = sorted({picks[n], picks[(n + 7) % count]})
        elif kind == 2:    # any code, narrow by provider and modifier
            base["providers"] = [f"PROV{n:04d}"]
            base["modifiers_any"] = ["59"]
        else:
            base["codes"] = [picks[n]]
        if kind != 2:
            base["min_units"] = int(rng.integers(1, 4))
        if n % 5 == 0:
            base["sources"] = ["practitioner", "outpatient"]
        if n % 7 == 0:
            base["modifiers_none"] = ["25"]
        out.append(base)
    return out


def rules_run(work: Path, lines: int, count: int, runs: int, out_file: str) -> int:
    """Put `count` rules through create, generated tests, approval (a second person) and
    simulation, then run the stream with all of them on, in one fresh copy of the store."""
    meta = prepare(work, lines)
    copy = work / f"store-rules-{count}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(work / "store", copy)
    store = Store(copy)
    active = store.active()
    base = store.load(active)
    engine = Engine(base, {})
    book = rulebook.RuleBook(store, lambda: (engine, base), lambda snapshot, actor: snapshot)
    frame = pl.read_parquet(meta["data"]).head(20_000)
    started = time.perf_counter()
    refs, failed = [], []
    timings = {"create": 0.0, "test": 0.0, "approve": 0.0, "simulate": 0.0}
    for data in make_rules(count):
        t = time.perf_counter()
        rule_id, version = book.create(data, "bench-author")
        timings["create"] += time.perf_counter() - t
        t = time.perf_counter()
        report = book.test(rule_id, version, "bench-author")
        timings["test"] += time.perf_counter() - t
        if not report["passed"]:
            failed.append((rule_id, report["failures"][:2]))
            continue
        t = time.perf_counter()
        book.approve(rule_id, version, "bench-approver")
        timings["approve"] += time.perf_counter() - t
        t = time.perf_counter()
        book.simulate(rule_id, version, frame.select(*COLUMNS, "sequence_id"), "bench-author")
        timings["simulate"] += time.perf_counter() - t
        refs.append((rule_id, version))
    gates_s = time.perf_counter() - started
    # one switch for all of them (500 separate switches would measure the switch, not the rules);
    # the gates above ran for each rule, and only rules that passed them are bound
    with store._transaction() as db:
        db.executemany("UPDATE rule_versions SET state='active', was_active=1 WHERE rule_id=? AND version=?", refs)
    snapshot_id = store.derive_snapshot(active, [(r, v, "active") for r, v in refs], "bench")
    loaded = store.load(snapshot_id)
    cache: dict = {}
    t = time.perf_counter()
    ruled = Engine(loaded, cache)
    build_s = time.perf_counter() - t
    ruled.run(pl.read_parquet(meta["data"]).head(1000))  # warm-up
    runs_out = [one_run(ruled, meta["data"], work / "out-rules") for _ in range(runs)]
    edits = stream.read_output(work / "out-rules", "edits")
    hits = edits.filter(pl.col("kind").is_in(["CUSTOM", "CUSTOM_REVIEW"])).select("rule_id").n_unique()
    by_kind = dict(edits.group_by("kind").len().iter_rows())
    check = verify(loaded, meta["data"], work / "out-rules")
    plain = one_run(Engine(base, {}), meta["data"], work / "out-plain")
    cold = []
    for _ in range(min(runs, 3)):  # a new process: open the store, load and verify the snapshot with its rules, build, run
        child = subprocess.run([sys.executable, __file__, "--cold-child", "--lines", str(lines), "--work", str(work),
                                "--cold-store", copy.name, "--cold-snapshot", snapshot_id],
                               capture_output=True, text=True, check=True)
        cold.append(json.loads(child.stdout.splitlines()[-1]))
    report = {"lines": lines, "rules_requested": count, "rules_active": len(refs), "rules_that_failed_their_tests": failed,
              "rules_that_fired_at_least_once": hits, "edits_by_kind": by_kind, "snapshot": snapshot_id,
              "gates_seconds": round(gates_s, 1), "gate_seconds_by_step": {k: round(v, 1) for k, v in timings.items()},
              "engine_build_s": round(build_s, 2),
              "with_rules": summary([r["end_to_end_s"] for r in runs_out]) | {"matching_median_s": round(statistics.median(r["matching_s"] for r in runs_out), 3)},
              "without_rules_end_to_end_s": round(plain["end_to_end_s"], 3),
              "accuracy_on_benchmarked_path": check, "peak_memory_mb": round(peak_memory_mb()),
              "cold_with_rules": {k: summary([c[k] for c in cold]) for k in ("load_s", "matching_s", "end_to_end_s")}}
    Path(out_file).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    ok = (max(report["with_rules"]["worst"], report["cold_with_rules"]["end_to_end_s"]["worst"]) < 60 and check["disagreements"] == 0 and not failed and len(refs) == count)
    print(f"{count} rules: worst warm {report['with_rules']['worst']:.2f}s, worst cold {report['cold_with_rules']['end_to_end_s']['worst']:.2f}s: {'PASS' if ok else 'FAIL'} (limit 60 s)")
    return 0 if ok else 1


def summary(values: list[float]) -> dict:
    return {"median": round(statistics.median(values), 3), "worst": round(max(values), 3)}


def cold_child(work: Path, snapshots: list[str], data: str, store_name: str = "store") -> None:
    start = time.perf_counter()
    _, engines = load_engines(work, snapshots, store_name)
    loaded = time.perf_counter() - start
    timing = one_run(engines[0], data, work / "out-cold")
    timing["load_s"] = loaded
    timing["end_to_end_s"] += loaded
    timing["peak_mb"] = peak_memory_mb()
    print(json.dumps(timing))


# the whole path, nothing left out ----------------------------------------------

def write_csv(frame: pl.DataFrame, path: Path) -> None:
    frame.select("sequence_id", *COLUMNS).write_csv(path)


def read_csv(path: Path) -> pl.DataFrame:
    """Claim lines as text: codes and units keep their leading zeros."""
    return pl.read_csv(path, schema={"sequence_id": pl.Int64, **{c: pl.String for c in COLUMNS}}, empty_string_is_null=False)


def machine() -> dict:
    return {"platform": platform.platform(), "processor": platform.processor(),
            "physical_cores": psutil.cpu_count(logical=False), "logical_cores": psutil.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 2 ** 30, 1),
            "python": platform.python_version(), "polars": pl.__version__, "numpy": np.__version__}


def full_child(work: Path, snapshot: str, data: Path) -> None:
    """One new process: load and verify the tables, read the CSV, decide, write results and one
    plain-language explanation per edit."""
    start = time.perf_counter()
    _, engines = load_engines(work, [snapshot])
    loaded = time.perf_counter()
    frame = read_csv(data)
    ready = time.perf_counter()
    out = work / "out-full"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    count = explained = 0
    explaining = 0.0
    for number, batch in enumerate(stream.partition(frame, BATCHES)):
        results, edits = stream.decide(engines[0], batch)
        before = time.perf_counter()
        text = pl.Series("reason", [explain(e) for e in edits.iter_rows(named=True)], dtype=pl.String)
        explaining += time.perf_counter() - before
        stream.write_batch(out, number, results, edits.with_columns(text))
        count += edits.height
        explained += int((text.str.len_chars() > 0).sum())
    end = time.perf_counter()
    print(json.dumps({"load_tables_s": loaded - start, "read_csv_s": ready - loaded, "decide_and_write_s": end - ready,
                      "of_which_explanations_s": explaining, "total_s": end - start, "edits": count,
                      "explanations_written": explained, "peak_mb": round(peak_memory_mb())}))


def full_path_run(work: Path, lines: int, runs: int, out_file: str) -> int:
    meta = prepare(work, lines)
    data = work / f"claims-{lines}.csv"
    write_csv(pl.read_parquet(meta["data"]), data)
    done = []
    for _ in range(runs):
        start = time.perf_counter()
        child = subprocess.run([sys.executable, __file__, "--full-child", "--work", str(work), "--cold-snapshot", meta["snapshots"][0],
                                "--csv", str(data)], capture_output=True, text=True, check=True)
        wall = time.perf_counter() - start
        done.append({k: round(v, 3) for k, v in json.loads(child.stdout.splitlines()[-1]).items()} | {"process_wall_s": round(wall, 3)})
    _, engines = load_engines(work, meta["snapshots"][:1])
    one_run(engines[0], meta["data"], work / "out-parquet")
    ordered = lambda folder: stream._signature(stream.read_output(folder), stream.read_output(folder, "edits")).sort("sequence_id")
    report = {"lines": lines, "data": "made-up tables and lines", "csv_mb": round(data.stat().st_size / 1e6, 1), "machine": machine(),
              "includes": "new process, table load and hash check, CSV read, decisions, one explanation per edit, results written",
              "total_s": summary([r["total_s"] for r in done]), "process_wall_s": summary([r["process_wall_s"] for r in done]),
              "peak_memory_mb": max(r["peak_mb"] for r in done), "runs": done,
              "same_results_as_parquet_input": ordered(work / "out-full").equals(ordered(work / "out-parquet"))}
    Path(out_file).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    ok = report["process_wall_s"]["worst"] < 60 and report["same_results_as_parquet_input"]
    print(f"full path, worst {report['process_wall_s']['worst']:.2f}s: {'PASS' if ok else 'FAIL'} (limit 60 s)")
    return 0 if ok else 1


def api_run(work: Path, lines: int, batch_lines: int, out_file: str) -> int:
    """Every line through POST /claims/stream of a real uvicorn process, one client, one request at a
    time. The clock covers building the JSON, HTTP, validation, decisions, the durable ledger,
    explanations and reading the JSON answer. The result is reported, not judged."""
    meta = prepare(work, lines)
    root = work / "store-api"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(work / "store", root)  # the service writes its ledger next to the store
    Store(root).activate(meta["snapshots"][0], "bench")
    frame = pl.read_parquet(meta["data"]).sort("sequence_id")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    key = "bench-feed-key-0123456789"
    service = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:create_app", "--factory", "--port", str(port), "--log-level", "warning"],
                               cwd=HERE, env={**os.environ, "PRECEPT_STORE": str(root), "PRECEPT_API_KEY": key},
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url, latest, seen, errors, times, adjustments = f"http://127.0.0.1:{port}", {}, 0, 0, [], 0
    try:
        with httpx.Client(base_url=url, timeout=300, headers={"X-API-Key": key}, trust_env=False) as client:
            for _ in range(300):
                try:
                    client.get("/health")
                    break
                except httpx.TransportError:
                    time.sleep(.2)
            start = time.perf_counter()
            for offset in range(0, lines, batch_lines):
                body = {"lines": frame[offset:offset + batch_lines].select(COLUMNS).to_dicts()}
                before = time.perf_counter()
                reply = client.post("/claims/stream", json=body)
                times.append(time.perf_counter() - before)
                if reply.status_code != 200:
                    errors += 1
                    continue
                answer = reply.json()
                seen += len(answer["results"])
                adjustments += len(answer["adjustments"])
                for r in answer["results"] + answer["adjustments"]:
                    latest[r["sequence_id"]] = (r["disposition"], tuple(sorted((e["kind"], e["rule_id"], e["quarter"]) for e in r["edits"])))
            total = time.perf_counter() - start
            received = client.get("/health").json()["lines_received"]
            peak = psutil.Process(service.pid).memory_info().rss / 2 ** 20
    finally:
        service.terminate()
        service.wait(30)
    # the final answers must equal one direct pass of the engine over the same lines
    results, edits = stream.decide(load_engines(work, meta["snapshots"][:1])[1][0], frame)
    fired: dict[int, list] = {}
    for seq, *edit in edits.select("sequence_id", "kind", "rule_id", "quarter").iter_rows():
        fired.setdefault(seq, []).append(tuple(edit))
    different = sum(latest.get(seq) != (disposition, tuple(sorted(fired.get(seq, []))))
                    for seq, disposition in results.select("sequence_id", "disposition").iter_rows())
    report = {"lines": lines, "data": "made-up tables and lines", "requests": len(times), "batch_lines": batch_lines, "machine": machine(),
              "includes": "JSON both ways, HTTP on localhost, validation, decisions, durable ledger, explanations; one client, one request at a time",
              "total_s": round(total, 2), "lines_per_second": round(lines / total), "under_60_s": round(total, 2) < 60,
              "request_ms": {"median": round(statistics.median(times) * 1000, 1), "worst": round(max(times) * 1000, 1)},
              "http_errors": errors, "lines_received_by_the_service": received, "lost": lines - len(latest), "duplicated": seen - len(latest),
              "adjustments": adjustments, "differences_from_direct_run": different, "service_memory_mb": round(peak)}
    Path(out_file).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    ok = errors == report["lost"] == report["duplicated"] == different == 0
    print(f"API route {total:.1f}s for {lines} lines ({'under' if report['under_60_s'] else 'OVER'} 60 s); correctness {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


# reload proof ------------------------------------------------------------------

def write_ptp(columns: dict, path: Path) -> None:
    """One compiled PTP table as CMS-style tab text."""
    key = pl.Series(columns["key"])
    base = pl.DataFrame({"a": key // ingest.CODE_BASE, "b": key % ingest.CODE_BASE,
                         "eff": pl.Series(columns["effective"]), "del": pl.Series(columns["deletion"]),
                         "ind": pl.Series(columns["indicator"])})
    names = {int(v): decode(int(v)) for v in np.unique(np.concatenate([base["a"].to_numpy(), base["b"].to_numpy()]))}
    text = lambda col: pl.col(col).replace_strict(names, return_dtype=pl.String)
    path.parent.mkdir(parents=True)
    base.select(pl.concat_str(
        [text("a"), text("b"), pl.lit(""), pl.col("eff").cast(pl.String),
         pl.when(pl.col("del") == ingest.OPEN_END).then(pl.lit("*")).otherwise(pl.col("del").cast(pl.String)),
         pl.col("ind").cast(pl.String)], separator="\t").alias("line")).write_csv(path, include_header=False, quote_style="never")


def reload_folders(store: Store, root: Path) -> list[Path]:
    """Two replacement files for one large PTP table (original and changed), plus a corrupt one."""
    c = store.load(store.active()).tables["2027Q1", "PRA", "ptp"]["columns"]
    folders = []
    for variant in ("changed", "original", "corrupt"):
        # 0 and 1 swap; 9 (no active edit) stays, as real tables hold it
        flipped = np.where(c["indicator"] == 9, 9, 1 - c["indicator"]) if variant == "changed" else c["indicator"]
        path = root / variant / "2027Q1" / "ptp_pra" / "part.txt"
        write_ptp({**c, "indicator": flipped}, path)
        if store.is_synthetic():
            (root / variant / "SYNTHETIC").write_text("made-up\n")
        if variant == "corrupt":
            with path.open("a") as f:
                f.write("damaged\trow\n")
        folders.append(root / variant)
    return folders


def new_quarter_folder(root: Path, ptp_rows: int = PTP_ROWS) -> Path:
    """The files of a whole made-up quarter that no store holds yet, in the CMS layout."""
    root.mkdir(parents=True)
    (root / "SYNTHETIC").write_text("made-up\n")
    for kind, table, c in quarter_tables(NEW_QUARTER, len(QUARTERS), ptp_rows):
        folder = root / NEW_QUARTER / f"{kind}_{table.lower()}"
        if kind == "ptp":
            write_ptp(c, folder / "part.txt")
            continue
        folder.mkdir(parents=True)
        rows = [f"{decode(int(code))},{value},{mai},made-up" for code, value, mai in zip(c["code"], c["value"], c["mai"])]
        (folder / "part.csv").write_text("\n".join(["Made-up", "HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator,MUE Rationale", *rows]) + "\n")
    return root


def quarter_of_dos() -> pl.Expr:
    day = pl.col("dos").str.replace_all("-", "")
    return day.str.slice(0, 4) + "Q" + ((day.str.slice(4, 2).cast(pl.Int32) + 2) // 3).cast(pl.String)


def wrong_quarter_edits(frame: pl.DataFrame, edits: pl.DataFrame) -> int:
    """Edits whose table quarter is not the quarter of the line's own date of service."""
    dos = frame.select("sequence_id", quarter_of_dos=quarter_of_dos())
    return edits.join(dos, on="sequence_id").filter(pl.col("quarter") != pl.col("quarter_of_dos")).height


def on_its_own_heap(proof):
    """A full garbage collection stops every thread for as long as the heap is large. Objects that were there
    before the proof (hundreds of earlier tests, for one) are not the service's, so they are set aside while it
    runs. Everything the proof itself creates, reloads included, is still collected and still counts."""
    @functools.wraps(proof)
    def run(*args, **kwargs):
        gc.collect()
        gc.freeze()
        try:
            return proof(*args, **kwargs)
        finally:
            gc.unfreeze()
    return run


@on_its_own_heap
def new_quarter_proof(work: Path, lines: int = 1_000_000, ptp_rows: int = PTP_ROWS, batch_lines: int = 5_000,
                      interval: float = 0.15) -> dict:
    """Start with two quarters held. Stream lines dated in them (and a few dated in a third quarter,
    which must stay undecided). Load the third quarter from its files while the stream runs, then
    stream lines dated in all three. Check every line against the quarter of its own date, and
    decide the lines of the first part again under the new snapshot: nothing may change."""
    store = Store(work / "store")
    build_tables(store, ptp_rows)
    first = store.create_snapshot("proof")
    store.activate(first, "proof")
    held_before = sorted({q for q, _, _ in store.load(first).tables})
    folder = new_quarter_folder(work / "incoming" / NEW_QUARTER, ptp_rows)
    live = stream.Live(store)
    # the new quarter's own codes and limits make its scenarios; the engine does not see this copy
    preview = type("Preview", (), {"tables": {(NEW_QUARTER, table, kind): {"columns": c} for kind, table, c
                                              in quarter_tables(NEW_QUARTER, len(QUARTERS), ptp_rows)}})
    early, late_new = lines // 100, lines // 4
    old = make_stream(live.snapshot, lines - early - late_new)
    new = make_stream(preview, early + late_new, [NEW_QUARTER])
    # each part gets its own patients, so no same-day group is ever split between two parts
    own = lambda f, mark: f.with_columns(claim_id=pl.lit(mark) + pl.col("claim_id"), beneficiary=pl.lit(mark) + pl.col("beneficiary"))
    bare = lambda f, mark: own(f.drop("sequence_id"), mark)
    half = old.height // 2
    before = stream.partition(claims.assign_sequence(pl.concat([bare(new[:early], "E"), bare(old[:half], "A")])), max(lines // 2 // batch_lines, 4))
    after = stream.partition(claims.assign_sequence(pl.concat([bare(old[half:], "B"), bare(new[early:], "N")]), half + early + 1),
                             max(lines // 2 // batch_lines, 4))
    out = work / "out-new-quarter"
    out.mkdir()
    load: dict = {}
    begin = time.perf_counter()

    def loader():
        load["started"] = time.perf_counter() - begin
        try:
            load["snapshot"] = live.reload(folder)
        except Exception as error:  # reported by the caller; the stream must not hang on it
            load["error"] = str(error)
        load["finished"] = time.perf_counter() - begin

    thread = threading.Thread(target=loader)
    sent, pauses, durations, spans, ended, number = [], [], [], [], begin, 0

    def process(batch):
        nonlocal ended, number
        due = begin + number * interval
        time.sleep(max(0, due - time.perf_counter()))
        started = time.perf_counter()
        pauses.append(started - max(due, ended))
        engine = live.engine  # pinned for the whole batch
        stream.write_batch(out, number, *stream.decide(engine, batch))
        ended = time.perf_counter()
        durations.append(ended - started)
        spans.append((started - begin, ended - begin))
        sent.append(batch.with_columns(used=pl.lit(engine.snapshot_id)))
        number += 1

    for i, batch in enumerate(before):
        if i == len(before) // 4:
            thread.start()
        process(batch)
    repeats = 0
    while thread.is_alive():  # the load is still running: keep the stream going, with new sequence ids
        shift = lines + repeats * batch_lines * 10
        batch = before[repeats % len(before)]
        ids = pl.int_range(shift + 1, shift + 1 + batch.height, dtype=pl.Int64)
        process(own(batch, f"R{repeats}-").with_columns(sequence_id=ids))
        repeats += 1
    thread.join()
    if "error" in load:
        raise RuntimeError("the new quarter did not load: " + load["error"])
    for batch in after:
        process(batch)
    finished = ended - begin

    frame = pl.concat(sent)
    results, edits = stream.read_output(out), stream.read_output(out, "edits")
    new_snapshot = store.load(store.active())
    dated = frame.select("sequence_id", "used", quarter=quarter_of_dos()).join(
        results.select("sequence_id", "disposition", "reason"), on="sequence_id")
    fresh = dated.filter(pl.col("quarter") == NEW_QUARTER)
    on_first, on_new = fresh.filter(pl.col("used") == first), fresh.filter(pl.col("used") == load["snapshot"])
    no_quarter = lambda f: f.filter(pl.col("reason") == "NO_QUARTER").height
    later = edits.join(dated.filter(pl.col("used") == load["snapshot"]).select("sequence_id"), on="sequence_id")

    # decide every old-quarter line of the first snapshot again, now that the third quarter is held
    earlier = frame.filter((pl.col("used") == first) & (quarter_of_dos() != NEW_QUARTER))
    again = [stream.decide(live.engine, b.drop("used")) for b in stream.partition(earlier, max(earlier.height // 100_000, 1))]
    ids = earlier.select("sequence_id")
    recorded = stream._signature(results.join(ids, on="sequence_id"), edits.join(ids, on="sequence_id"))
    replayed = stream._signature(pl.concat([r for r, _ in again]), pl.concat([e for _, e in again]))
    same = recorded.join(replayed, on=recorded.columns, how="inner", nulls_equal=True).height
    checks = [verify(live.store.load(s), frame.filter(pl.col("used") == s).drop("used"), out) for s in (first, load["snapshot"])]
    mixed = sum(pl.read_parquet(p, columns=["snapshot_id"])["snapshot_id"].n_unique() > 1 for p in out.glob("results-*.parquet"))
    return {
        **stream.reconcile(frame, results), "data": "made-up tables and lines", "new_quarter": NEW_QUARTER,
        "quarters_before": held_before, "quarters_after": sorted({q for q, _, _ in new_snapshot.tables}),
        "rows_loaded": sum(r["rows"] for r in store.releases() if r["quarter"] == NEW_QUARTER),
        "batches": number, "run_s": round(finished, 2), "offered_batch_interval_s": interval,
        "load_s": round(load["finished"] - load["started"], 2),
        "batches_finished_while_loading": sum(load["started"] < e < load["finished"] for _, e in spans),
        "lines_by_quarter": dict(dated.group_by("quarter").len().sort("quarter").iter_rows()),
        "new_quarter_lines_before_load": on_first.height, "new_quarter_lines_before_load_no_quarter": no_quarter(on_first),
        "new_quarter_lines_after_load": on_new.height, "new_quarter_lines_after_load_no_quarter": no_quarter(on_new),
        "edits_by_quarter_after_load": dict(later.group_by("quarter").len().sort("quarter").iter_rows()),
        "edits_from_wrong_quarter": wrong_quarter_edits(frame, edits),
        "batches_with_mixed_snapshots": mixed,
        "earlier_quarters_decided_again": {"lines": earlier.height, "changed": earlier.height - same},
        "reference_check": {k: sum(c[k] for c in checks) for k in ("lines_checked", "disagreements")},
        "longest_processing_pause_ms": round(max(pauses) * 1000, 1),
        "batch_ms_median": round(statistics.median(durations) * 1000, 1), "batch_ms_worst": round(max(durations) * 1000, 1),
    }


def new_quarter_passed(r: dict) -> bool:
    return (r["lost"] == r["duplicated"] == r["unaccounted"] == r["source_line_mismatches"] == 0
            and r["new_quarter"] not in r["quarters_before"] and r["new_quarter"] in r["quarters_after"]
            and r["batches_finished_while_loading"] > 0 and r["batches_with_mixed_snapshots"] == 0
            and r["edits_from_wrong_quarter"] == 0
            and 0 < r["new_quarter_lines_before_load"] == r["new_quarter_lines_before_load_no_quarter"]
            and r["new_quarter_lines_after_load"] > 0 and r["new_quarter_lines_after_load_no_quarter"] == 0
            and r["earlier_quarters_decided_again"]["lines"] > 0 and r["earlier_quarters_decided_again"]["changed"] == 0
            and r["reference_check"]["lines_checked"] > 0 and r["reference_check"]["disagreements"] == 0
            and r["longest_processing_pause_ms"] < 100)


@on_its_own_heap
def reload_proof(work: Path, lines: int = 1_000_000, reloads: int = 20, ptp_rows: int = PTP_ROWS,
                 batch_lines: int = 5_000, interval: float = 0.75, full_speed: bool = False,
                 real_claims: Path | None = None) -> dict:
    """Stream `lines` at a fixed offered rate while reloading `reloads` times and offering one
    corrupt file. `work` must be outside the repository (ingestion refuses otherwise).
    With `real_claims` (a parquet of claim lines) the tables already in work/store are used as
    they are, and the stream is the first `lines` lines of that file."""
    store = Store(work / "store")
    if real_claims is None:
        build_tables(store, ptp_rows)
        store.activate(store.create_snapshot("proof"), "proof")
        frame = make_stream(store.load(store.active()), lines - lines // 1000)
    else:
        frame = pl.read_parquet(real_claims).head(lines - lines // 1000)
    repeats = frame.sample(lines // 1000, seed=1).drop("sequence_id")  # duplicate source lines
    frame = claims.assign_sequence(pl.concat([frame.drop("sequence_id"), repeats]))
    changed, original, corrupt = reload_folders(store, work / "incoming")
    live = stream.Live(store)
    batches = stream.partition(frame, max(lines // batch_lines, 1))
    out = work / "out"
    out.mkdir()
    swaps, refused, stop = [], [], threading.Event()
    interval = 0 if full_speed else interval
    span = interval * len(batches)
    begin = time.perf_counter()
    done = threading.Event()

    def reloader():
        if full_speed:  # back to back for as long as the stream runs; the corrupt file goes second
            count = 0
            while not done.is_set():
                if count == 1:
                    before = live.engine.snapshot_id
                    try:
                        live.reload(corrupt)
                    except stream.ReloadError as error:
                        refused.append((str(error), live.engine.snapshot_id == before == store.active()))
                else:
                    started = time.perf_counter()
                    snapshot = live.reload(changed if len(swaps) % 2 == 0 else original)
                    swaps.append({"snapshot": snapshot, "seconds": time.perf_counter() - started,
                                  "done_at": time.perf_counter() - begin})
                count += 1
            return
        for i in range(reloads + 1):
            time.sleep(max(0, begin + span * i / (reloads + 3) - time.perf_counter()))
            if i == reloads // 2:
                before = live.engine.snapshot_id
                try:
                    live.reload(corrupt)
                except stream.ReloadError as error:
                    refused.append((str(error), live.engine.snapshot_id == before == store.active()))
                continue
            started = time.perf_counter()
            snapshot = live.reload(changed if len(swaps) % 2 == 0 else original)
            swaps.append({"snapshot": snapshot, "seconds": time.perf_counter() - started,
                          "done_at": time.perf_counter() - begin})

    stalls = [0.0]

    def heartbeat():
        last = time.perf_counter()
        while not stop.is_set():
            time.sleep(0.005)
            now = time.perf_counter()
            stalls[0], last = max(stalls[0], now - last - 0.005), now

    threads = [threading.Thread(target=reloader), threading.Thread(target=heartbeat)]
    for t in threads:
        t.start()
    pauses, durations, used, ended = [], [], [], begin
    passes, number = 0, 0
    try:
        while True:  # full speed repeats the stream (new sequence ids) until enough reloads happened
            shift = passes * lines
            for batch in batches:
                batch = batch.with_columns(sequence_id=pl.col("sequence_id") + shift) if shift else batch
                due = begin + number * interval
                time.sleep(max(0, due - time.perf_counter()))
                started = time.perf_counter()
                pauses.append(started - max(due, ended))
                engine = live.engine  # pinned for the whole batch
                stream.write_batch(out, number, *stream.decide(engine, batch))
                ended = time.perf_counter()
                durations.append(ended - started)
                used.append(engine.snapshot_id)
                number += 1
            passes += 1
            if not full_speed or len(swaps) >= reloads:
                break
        finished = ended - begin
    finally:
        done.set()
        threads[0].join()
        stop.set()
        threads[1].join()
    if passes > 1:
        frame = pl.concat([frame.with_columns(sequence_id=pl.col("sequence_id") + p * lines) for p in range(passes)])
    results, edits = stream.read_output(out), stream.read_output(out, "edits")
    wrong_quarter = wrong_quarter_edits(frame, edits)
    mixed = sum(pl.read_parquet(p, columns=["snapshot_id"])["snapshot_id"].n_unique() > 1
                for p in out.glob("results-*.parquet"))
    return {
        **stream.reconcile(frame, results),
        "batches": number, "passes": passes, "run_s": round(finished, 2), "offered_batch_interval_s": interval,
        "reloads_completed": len(swaps), "reloads_during_run": sum(s["done_at"] <= finished for s in swaps),
        "corrupt_refused_and_active_unchanged": len(refused) == 1 and refused[0][1],
        "snapshots_used_by_batches": len(set(used)), "batches_with_mixed_snapshots": mixed,
        "edits_from_wrong_quarter": wrong_quarter,
        "longest_processing_pause_ms": round(max(pauses) * 1000, 1),
        "longest_interpreter_stall_ms": round(stalls[0] * 1000, 1),
        "batch_ms_median": round(statistics.median(durations) * 1000, 1),
        "batch_ms_worst": round(max(durations) * 1000, 1),
        "reload_s_worst": round(max(s["seconds"] for s in swaps), 2),
    }


def kill_and_restart(work: Path, lines: int = 200_000, batches: int = 100, real_claims: Path | None = None) -> dict:
    """Kill the worker process mid-run, start it again, and reconcile what is on disk."""
    store = Store(work / "store")
    frame = make_stream(store.load(store.active()), lines) if real_claims is None \
        else pl.read_parquet(real_claims).head(lines)
    frame.write_parquet(work / "input.parquet")
    out = work / "killed"
    command = [sys.executable, str(HERE / "stream.py"), str(work / "input.parquet"), str(out),
               "--store", str(store.root), "--batches", str(batches)]
    worker = subprocess.Popen(command + ["--pause-ms", "50"], stdout=subprocess.DEVNULL)
    while worker.poll() is None and len(list(out.glob("results-*.parquet"))) < batches // 4:
        time.sleep(0.02)
    worker.kill()
    worker.wait()
    committed = len(list(out.glob("results-*.parquet")))
    lines_committed = stream.read_output(out).height
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    return {"committed_before_kill": committed, "lines_committed_before_kill": lines_committed,
            "batches_redone_after_restart": len(list(out.glob("results-*.parquet"))) - committed,
            **stream.reconcile(frame, stream.read_output(out))}


def reload_passed(report: dict, reloads: int, at_least: bool = False) -> bool:
    during = report["reloads_during_run"]
    return (report["lost"] == report["duplicated"] == report["unaccounted"] == 0
            and report["source_line_mismatches"] == 0 and (during >= reloads if at_least else during == reloads)
            and report["corrupt_refused_and_active_unchanged"] and report["batches_with_mixed_snapshots"] == 0
            and report["edits_from_wrong_quarter"] == 0 and report["longest_processing_pause_ms"] < 100
            and report["longest_interpreter_stall_ms"] < 100)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lines", type=int, default=1_000_000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--out", default="bench_results.json")
    parser.add_argument("--work", default=str(HERE / ".local" / "bench"))
    parser.add_argument("--rules", type=int, default=0, help="run with this many custom rules that went through the gates")
    parser.add_argument("--reload", action="store_true", help="run the hot-reload proof instead")
    parser.add_argument("--new-quarter", action="store_true", help="load a new quarter while lines are streaming")
    parser.add_argument("--full-path", action="store_true", help="time table load, CSV input, decisions and explanations together")
    parser.add_argument("--api", action="store_true", help="time the lines through POST /claims/stream")
    parser.add_argument("--api-batch", type=int, default=10_000, help="lines per request with --api")
    parser.add_argument("--full-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--csv", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--full-speed", action="store_true", help="with --reload: no pacing, reloads run continuously")
    parser.add_argument("--real-carrier", action="append", type=Path, metavar="CSV",
                        help="DE-SynPUF carrier file (repeat); builds the stream from real claims and the store in --work")
    parser.add_argument("--real-quarters", nargs="+", default=["2027Q1"], help="quarters the claim dates are mapped onto")
    parser.add_argument("--real-store", type=Path, help="with --reload: copy this store of real tables and use it")
    parser.add_argument("--real-claims", type=Path, help="with --reload --real-store: parquet of real claim lines")
    parser.add_argument("--cold-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cold-store", default="store", help=argparse.SUPPRESS)
    parser.add_argument("--cold-snapshot", action="append", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    chosen = lambda default: default if args.out == "bench_results.json" else args.out
    if args.new_quarter:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            report = {**new_quarter_proof(Path(folder), args.lines), "machine": machine()}
        Path(chosen("new_quarter_results.json")).write_text(json.dumps(report, indent=1))
        print(json.dumps(report, indent=1))
        ok = new_quarter_passed(report)
        print("new-quarter proof:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if args.reload:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            if args.real_store:
                shutil.copytree(args.real_store, Path(folder) / "store")  # the proof adds releases: never touch the original
            report = {"reload": reload_proof(Path(folder), args.lines, full_speed=args.full_speed, real_claims=args.real_claims),
                      "kill_restart": kill_and_restart(Path(folder), real_claims=args.real_claims)}
        default = "reload_full_speed_results.json" if args.full_speed else "reload_results.json"
        out = default if args.out == "bench_results.json" else args.out
        Path(out).write_text(json.dumps(report, indent=1))
        print(json.dumps(report, indent=1))
        restarted = report["kill_restart"]
        ok = (reload_passed(report["reload"], 20, at_least=True) if args.full_speed
              else reload_passed(report["reload"], 20)) and restarted["lost"] == restarted["duplicated"] == 0
        print("reload proof:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    if args.full_child:
        full_child(work, args.cold_snapshot[0], args.csv)
        return 0
    if args.full_path:
        return full_path_run(work, args.lines, args.runs, chosen("bench_full_path_results.json"))
    if args.api:
        return api_run(work, args.lines, args.api_batch, chosen("bench_api_results.json"))
    if args.cold_child and args.cold_snapshot:
        cold_child(work, args.cold_snapshot, str(work / f"claims-{args.lines}.parquet"), args.cold_store)
        return 0
    if args.rules:
        return rules_run(work, args.lines, args.rules, args.runs, "rules_bench_results.json" if args.out == "bench_results.json" else args.out)
    if args.real_carrier and not (work / f"bench-{args.lines}.json").exists():
        prepare_real(work, Store(work / "store"), args.real_carrier, args.lines, args.real_quarters)
    meta = prepare(work, args.lines)
    if args.cold_child:
        cold_child(work, meta["snapshots"], meta["data"])
        return 0
    if hashlib.sha256(Path(meta["data"]).read_bytes()).hexdigest() != meta["sha256"]:
        raise SystemExit("dataset changed since it was generated")
    cold = []
    for _ in range(args.runs):
        child = subprocess.run([sys.executable, __file__, "--cold-child", "--lines", str(args.lines),
                                "--work", str(work)], capture_output=True, text=True, check=True)
        cold.append(json.loads(child.stdout.splitlines()[-1]))
    loaded, engines = load_engines(work, meta["snapshots"])
    one_run(engines[0], meta["data"], work / "out-warm")  # warm-up, not counted
    warm = [one_run(engines[0], meta["data"], work / "out-warm") for _ in range(args.runs)]
    peak = max(peak_memory_mb(), *(c["peak_mb"] for c in cold))
    report = {
        "lines": args.lines, "dataset_sha256": meta["sha256"], "batches": BATCHES,
        "snapshots_loaded": meta["snapshots"],
        "tables": {" ".join(k): len(next(iter(v["columns"].values()))) for k, v in loaded[0].tables.items()},
        "machine": machine(),
        "cold": {k: summary([c[k] for c in cold]) for k in ("load_s", "matching_s", "end_to_end_s")},
        "warm": {k: summary([w[k] for w in warm]) for k in ("matching_s", "end_to_end_s")},
        "peak_memory_mb": round(peak),
        "edit_rates": edit_rates(meta["data"], work / "out-warm"),
        "accuracy_on_benchmarked_path": verify(loaded[0], meta["data"], work / "out-warm"),
        "custom_rules": "see bench.py --rules 500 (rules_bench_results.json)",
    }
    Path(args.out).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    worst = max(report["cold"]["end_to_end_s"]["worst"], report["warm"]["end_to_end_s"]["worst"])
    ok = worst < 60 and report["accuracy_on_benchmarked_path"]["disagreements"] == 0
    print(f"worst end-to-end {worst:.2f}s: {'PASS' if ok else 'FAIL'} (limit 60 s, target 20 s)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
