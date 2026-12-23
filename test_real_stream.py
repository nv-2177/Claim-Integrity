"""Claim stream built from DE-SynPUF carrier files and a held snapshot (made-up files only)."""
import csv
from pathlib import Path

import polars as pl
import pytest

import bench
import claims
import ingest
from store import Store

HERE = Path(__file__).parent


def made_up_lines(beneficiaries=50, per=20):
    rows = []
    for b in range(beneficiaries):
        for i in range(per):
            rows.append(dict(claim_id=f"C{b:03d}{i // 2:02d}", line_id=str(i % 2 + 1), beneficiary=f"B{b:03d}",
                             provider="P1", dos="20270115", code="Z0001", source="practitioner",
                             modifiers="", units="1", synthetic_fields="dos,modifiers,units", scenario="natural"))
    return pl.DataFrame(rows)


def test_sample_hits_the_exact_count_and_keeps_beneficiaries_whole():
    frame = made_up_lines()
    out = claims.sample_beneficiaries(frame, 300)
    assert out.height == 300
    counts = out.group_by("beneficiary").len()["len"].to_list()
    assert sorted(counts)[:-1] == [20] * (len(counts) - 1) and 0 < min(counts) <= 20  # at most one is cut
    assert out.equals(claims.sample_beneficiaries(frame, 300))                       # seeded
    assert claims.sample_beneficiaries(frame, 5000).height == frame.height            # fewer lines than asked


def test_inject_changes_only_labelled_groups():
    frame = made_up_lines(beneficiaries=40, per=4).with_columns(dos=pl.col("claim_id").str.slice(1, 3))
    pairs, limits = [("Z0100", "Z0101")], [("Z0200", 3)]
    out = claims.inject_scenarios(frame, pairs, limits, share=0.5)
    key = ["claim_id", "line_id"]
    changed = out.join(frame, on=key, suffix="_old").filter(
        (pl.col("code") != pl.col("code_old")) | (pl.col("units") != pl.col("units_old")))
    labelled = out.filter(pl.col("scenario") != "natural")
    assert changed.height == labelled.height > 0                 # nothing changes without a label
    assert set(labelled["scenario"]) == {"injected_ptp", "injected_mue"}
    ptp = labelled.filter(pl.col("scenario") == "injected_ptp")
    assert set(ptp["code"]) == {"Z0100", "Z0101"} and set(ptp["units"]) == {"1"} and set(ptp["modifiers"]) == {""}
    mue = labelled.filter(pl.col("scenario") == "injected_mue")
    assert set(mue["code"]) == {"Z0200"} and set(mue["units"]) == {"4"}
    assert all("code" in s for s in labelled["synthetic_fields"])
    assert out.filter(pl.col("scenario") == "natural")["synthetic_fields"].unique().to_list() == ["dos,modifiers,units"]


def test_prepare_real_builds_a_stream_from_carrier_files_and_a_store(tmp_path):
    root = tmp_path / "data"
    ingest.export_sample(HERE, root)
    store = Store(tmp_path / "store")
    ingest.load(root, store, "t")
    store.activate(store.create_snapshot("t"), "t")
    carrier = tmp_path / "carrier.csv"
    with carrier.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["DESYNPUF_ID", "CLM_ID", "CLM_FROM_DT", "PRF_PHYSN_NPI_1", "PRF_PHYSN_NPI_2", "HCPCS_CD_1", "HCPCS_CD_2"])
        for b in range(30):
            for c in range(10):
                w.writerow([f"B{b}", f"C{b}-{c}", "20090115", "N1", "N1", "Z1001", "Z1002"])
    meta = bench.prepare_real(tmp_path / "work", store, [carrier], lines=400, quarters=["2027Q1"])
    data = pl.read_parquet(meta["data"])
    assert data.height == 400 and data["sequence_id"].to_list() == list(range(1, 401))
    assert set(data["scenario"]) <= {"natural", "injected_ptp", "injected_mue"}
    assert set(data["dos"].str.slice(0, 6)) <= {"202701", "202702", "202703"}
    assert "dme" in set(data["source"])


def real_flagged_store(tmp_path):
    """Made-up files without the SYNTHETIC marker: the store treats them as real data (D-36)."""
    root = tmp_path / "data"
    ingest.export_sample(HERE, root)
    (root / "SYNTHETIC").unlink()
    store = Store(tmp_path / "work" / "store")
    ingest.load(root, store, "t")
    store.activate(store.create_snapshot("t"), "t")
    return store


def test_reload_proof_and_restart_run_on_a_real_flagged_store_and_a_given_stream(tmp_path):
    store = real_flagged_store(tmp_path)
    assert store.is_synthetic() is False
    loaded = store.load(store.active())
    key = loaded.tables["2027Q1", "PRA", "ptp"]["columns"]["key"]
    pairs = [tuple(bench.decode(v) for v in divmod(int(k), ingest.CODE_BASE)) for k in key[:20]]
    frame = claims.assign_sequence(claims.inject_scenarios(made_up_lines(40, 50), pairs, [("Z0200", 3)], share=0.3))
    frame = frame.with_columns(dos=pl.lit("20270210"), provider=pl.lit("P1"))
    data = tmp_path / "claims.parquet"
    frame.write_parquet(data)
    report = bench.reload_proof(tmp_path / "work", lines=4_000, reloads=4, batch_lines=200, interval=0.15, real_claims=data)
    assert bench.reload_passed(report, 4)
    assert store.is_synthetic() is False                       # the proof never turned it into a made-up store
    restarted = bench.kill_and_restart(tmp_path / "work", lines=1_000, batches=20, real_claims=data)
    assert restarted["lost"] == restarted["duplicated"] == 0


def test_check_scores_set_b_when_it_exists(tmp_path, monkeypatch, capsys):
    """Set B used to be skipped even when set_b_cases.csv was present; now it is scored."""
    import check
    root = tmp_path / "ncci"
    ingest.export_sample(HERE, root)
    (root / "SYNTHETIC").unlink()
    gold = [r for r in check.load_cases()["A"] if r["case_id"] in ("A001", "A002", "A258")]
    for r in gold:
        r["set"] = "B"
    with (root / "set_b_cases.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(gold[0]))
        w.writeheader()
        w.writerows(gold)
    monkeypatch.setenv("NCCI_DATA_DIR", str(root))
    check.main(["--draft"])
    out = capsys.readouterr().out
    assert "set B: NOT RUN" not in out
    assert "set B: 3 cases, 0 missed lines" in out


def test_set_b_only_covers_quarters_whose_tables_are_all_held(tmp_path):
    """A case is built from one table row, so its date must fall in that row's own quarter, and
    that quarter must hold the PTP and MUE tables its source needs (D-20, D-38)."""
    import shutil
    import build_real_cases
    root = tmp_path / "ncci"
    ingest.export_sample(HERE, root)
    shutil.rmtree(root / "2026Q3" / "mue_pra")                      # 2026Q3 practitioner has no MUE
    rows = build_real_cases.build(root)
    assert rows
    quarter = lambda dos: f"{dos[:4]}Q{(int(dos[5:7]) - 1) // 3 + 1}"
    assert all(quarter(r["dos"]) == r["source_file"].split("/")[0] for r in rows)
    assert not [r for r in rows if r["source"] == "practitioner" and quarter(r["dos"]) == "2026Q3"]
