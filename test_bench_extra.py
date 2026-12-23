"""Benchmark honesty: CSV input, table loading, process start and the HTTP route are measured, not left out."""
import gc
import json
import time
from pathlib import Path

import polars as pl

import bench
from engine import COLUMNS

HERE = Path(__file__).parent


def small(monkeypatch):
    monkeypatch.setattr(bench, "PTP_ROWS", 20_000)
    monkeypatch.setattr(bench, "MUE_ROWS", 2_000)
    monkeypatch.setattr(bench.build_tables, "__defaults__", (20_000,))


def test_csv_input_and_table_load_are_inside_the_total(tmp_path, monkeypatch):
    small(monkeypatch)
    out = tmp_path / "full.json"
    assert bench.main(["--full-path", "--lines", "20000", "--runs", "2", "--work", str(tmp_path / "w"), "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["lines"] == 20_000 and r["machine"] and len(r["runs"]) == 2
    for run in r["runs"]:
        parts = run["load_tables_s"] + run["read_csv_s"] + run["decide_and_write_s"]
        assert run["load_tables_s"] > 0 and run["read_csv_s"] > 0
        assert abs(run["total_s"] - parts) < 0.05
        assert run["process_wall_s"] > run["total_s"]          # interpreter start and imports are on top, and reported
        assert run["explanations_written"] == run["edits"] > 0
    assert r["same_results_as_parquet_input"] is True


def test_the_http_route_is_measured_end_to_end(tmp_path, monkeypatch):
    small(monkeypatch)
    out = tmp_path / "api.json"
    assert bench.main(["--api", "--lines", "6000", "--api-batch", "1000", "--work", str(tmp_path / "w"), "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert (r["lines"], r["requests"], r["batch_lines"]) == (6_000, 6, 1_000)
    assert r["http_errors"] == r["lost"] == r["duplicated"] == 0 and r["lines_received_by_the_service"] == 6_000
    assert r["total_s"] > 0 and r["lines_per_second"] > 0 and r["request_ms"]["worst"] >= r["request_ms"]["median"]
    assert r["under_60_s"] is (r["total_s"] < 60)              # reported as measured, never assumed
    assert r["differences_from_direct_run"] == 0
    assert r["machine"]


def test_the_csv_the_benchmark_reads_holds_text_only(tmp_path):
    frame = pl.DataFrame({"sequence_id": [1], **{c: ["007"] for c in COLUMNS}})
    bench.write_csv(frame, tmp_path / "x.csv")
    back = bench.read_csv(tmp_path / "x.csv")
    assert back.select(COLUMNS).row(0) == ("007",) * 9 and back["sequence_id"].to_list() == [1]


def test_saved_results_are_from_a_full_run():
    api, full = (json.loads((HERE / f).read_text()) for f in ("bench_api_results.json", "bench_full_path_results.json"))
    assert api["lines"] == full["lines"] == 1_000_000
    assert api["http_errors"] == api["lost"] == api["duplicated"] == 0
    assert api["under_60_s"] is (api["total_s"] < 60) and full["same_results_as_parquet_input"] is True


def test_a_proof_is_timed_without_the_heap_it_found_but_with_its_own(tmp_path, monkeypatch):
    seen = {}

    @bench.on_its_own_heap
    def proof():
        seen["frozen"] = gc.get_freeze_count()
        mine = [[] for _ in range(1000)]
        seen["own_counted"] = any(x is mine[0] for x in gc.get_objects())
        raise RuntimeError("the heap must be given back even then")

    try:
        proof()
    except RuntimeError:
        pass
    assert seen["frozen"] > 0 and seen["own_counted"] and gc.get_freeze_count() == 0
    # a real pause inside the stream is still caught
    small(monkeypatch)
    write = bench.stream.write_batch
    calls = []

    def slow(out, number, *rest):
        write(out, number, *rest)
        calls.append(number)

    real = time.sleep
    monkeypatch.setattr(bench.stream, "write_batch", slow)
    monkeypatch.setattr(bench.time, "sleep", lambda s: real(0.15 if len(calls) == 3 and s == 0 else s))
    report = bench.reload_proof(tmp_path, lines=20_000, reloads=2, ptp_rows=20_000, batch_lines=2_000, full_speed=True)
    assert report["longest_processing_pause_ms"] >= 100 and not bench.reload_passed(report, 2, at_least=True)
