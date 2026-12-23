"""Claim streams: DE-SynPUF reshaping with date mapping, and a seeded made-up stream.

Every generated or altered field is named in `synthetic_fields` (DATA.md D-30 to D-33).
The DE-SynPUF column names follow the CMS codebook and have NOT been checked against
real files.

Usage: python claims.py <carrier.csv> <outpatient.csv> <out.parquet> --quarters 2026Q4 2027Q1
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from engine import COLUMNS

SEED = 20261222
MODIFIER_CHOICES = np.array(["", "59", "XS", "LT", "RT", "25", "76", "91"])
MODIFIER_WEIGHTS = np.array([.80, .06, .03, .03, .03, .02, .02, .01])
UNIT_CHOICES = np.array([1, 2, 3, 4, 8])
UNIT_WEIGHTS = np.array([.82, .10, .04, .02, .02])
SYNPUF = {"practitioner": ("PRF_PHYSN_NPI_{i}", 13), "outpatient": (None, 45)}


def quarter_bounds(quarter: str) -> tuple[date, date]:
    year, q = int(quarter[:4]), int(quarter[5])
    start = date(year, 3 * q - 2, 1)
    end = date(year + (q == 4), 1 if q == 4 else 3 * q + 1, 1) - timedelta(1)
    return start, end


def shift_date(text: str, quarters: list[str]) -> str:
    """D-30: the quarter rotates through the loaded ones; the day within it is kept."""
    if not text or len(text) != 8 or not (text.isascii() and text.isdigit()):
        return text  # left for the engine to quarantine
    try:
        old = date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return text  # not a real date: the engine quarantines it as BAD_DATE
    old_quarter = (old.month - 1) // 3
    offset = (old - date(old.year, 3 * old_quarter + 1, 1)).days
    start, end = quarter_bounds(quarters[((old.year - 2008) * 4 + old_quarter) % len(quarters)])
    return min(start + timedelta(offset), end).strftime("%Y%m%d")


def _synthetic_units(n: int, rng: np.random.Generator):
    return (rng.choice(MODIFIER_CHOICES, n, p=MODIFIER_WEIGHTS),
            rng.choice(UNIT_CHOICES, n, p=UNIT_WEIGHTS).astype(str))


def load_synpuf(path: Path, source: str, quarters: list[str], seed: int = SEED) -> pl.DataFrame:
    """Reshape wide HCPCS columns to one row per line."""
    provider, width = SYNPUF[source]
    raw = pl.read_csv(path, infer_schema=False)
    parts = []
    for i in range(1, width + 1):
        if f"HCPCS_CD_{i}" not in raw.columns:
            continue
        who = provider.format(i=i) if provider else "PRVDR_NUM"
        parts.append(raw.select(
            claim_id="CLM_ID", line_id=pl.lit(str(i)), beneficiary="DESYNPUF_ID",
            provider=pl.col(who), dos="CLM_FROM_DT", code=pl.col(f"HCPCS_CD_{i}"))
            .filter(pl.col("code").fill_null("") != ""))
    if not parts:
        raise ValueError(f"{Path(path).name}: no HCPCS_CD_n columns")
    lines = pl.concat(parts).sort("claim_id", "line_id")
    mods, units = _synthetic_units(lines.height, np.random.default_rng(seed))
    dates = lines["dos"].fill_null("")
    mapping = {d: shift_date(d, quarters) for d in dates.unique().to_list()}
    return lines.with_columns(
        source=pl.lit(source), dos=dates.replace_strict(mapping, default=""),
        modifiers=pl.Series(mods, dtype=pl.String), units=pl.Series(units, dtype=pl.String),
        synthetic_fields=pl.lit("dos,modifiers,units"), scenario=pl.lit("natural"))


def add_dme(frame: pl.DataFrame, share: float = 0.02, seed: int = SEED) -> pl.DataFrame:
    """D-32: DE-SynPUF has no DME claims here, so copy a seeded sample of lines as DME lines."""
    copies = frame.sample(int(frame.height * share), seed=seed).with_columns(
        source=pl.lit("dme"), claim_id=pl.lit("DME-") + pl.col("claim_id"),
        synthetic_fields=pl.lit("all"))
    return pl.concat([frame, copies])


def sample_beneficiaries(frame: pl.DataFrame, lines: int, seed: int = SEED) -> pl.DataFrame:
    """About `lines` lines made of whole beneficiaries (so same-day groups stay intact), picked
    in a seeded random order; only the last one picked is cut to reach exactly `lines`."""
    if frame.height <= lines:
        return frame
    size = frame.group_by("beneficiary", maintain_order=True).len()
    order = size.sample(fraction=1.0, shuffle=True, seed=seed).with_columns(taken=pl.col("len").cum_sum())
    keep = order.filter(pl.col("taken") - pl.col("len") < lines)["beneficiary"]
    picked = frame.filter(pl.col("beneficiary").is_in(keep.implode()))
    return picked.head(lines) if picked.height > lines else picked


def inject_scenarios(frame: pl.DataFrame, pairs: list[tuple[str, str]], limits: list[tuple[str, int]],
                     share: float = 0.02, seed: int = SEED) -> pl.DataFrame:
    """D-33 for a real-claim stream: `share` of same-day groups get a labelled scenario built
    from table rows (two lines of a PTP pair, or one line one unit over an MUE). Everything else
    is untouched and stays `natural`; changed fields are added to `synthetic_fields`."""
    group = ["source", "beneficiary", "provider", "dos"]
    numbered = frame.with_columns(_g=pl.struct(group).rank("dense"), _n=pl.int_range(pl.len()).over(group),
                                  _size=pl.len().over(group))
    rng = np.random.default_rng(seed)
    groups = numbered.select("_g", "_size").unique("_g").sort("_g")
    chosen = rng.choice(groups.height, int(groups.height * share), replace=False)
    picked = groups[chosen.tolist()] if len(chosen) else groups.head(0)
    plan = {}
    for g, size in picked.iter_rows():
        if size >= 2 and g % 2 and pairs:
            plan[g] = ("injected_ptp", pairs[int(rng.integers(len(pairs)))])
        elif limits:
            plan[g] = ("injected_mue", limits[int(rng.integers(len(limits)))])
    kind = {g: p[0] for g, p in plan.items()}
    rows = numbered.with_columns(_kind=pl.col("_g").replace_strict(kind, default=None, return_dtype=pl.String))
    is_ptp = (pl.col("_kind") == "injected_ptp") & (pl.col("_n") < 2)
    is_mue = (pl.col("_kind") == "injected_mue") & (pl.col("_n") == 0)
    ptp_codes = {g: p[1] for g, p in plan.items() if p[0] == "injected_ptp"}
    mue_codes = {g: p[1] for g, p in plan.items() if p[0] == "injected_mue"}
    pick = lambda table, i: pl.col("_g").replace_strict({g: v[i] for g, v in table.items()}, default=None, return_dtype=pl.String)
    new_code = (pl.when(is_ptp).then(pl.when(pl.col("_n") == 0).then(pick(ptp_codes, 0)).otherwise(pick(ptp_codes, 1)))
                .when(is_mue).then(pick(mue_codes, 0)).otherwise(pl.col("code")))
    limit = pl.col("_g").replace_strict({g: v[1] for g, v in mue_codes.items()}, default=None, return_dtype=pl.Int64)
    out = rows.with_columns(
        code=new_code,
        units=pl.when(is_ptp).then(pl.lit("1")).when(is_mue).then((limit + 1).cast(pl.String)).otherwise(pl.col("units")),
        modifiers=pl.when(is_ptp).then(pl.lit("")).otherwise(pl.col("modifiers")),
        scenario=pl.when(is_ptp | is_mue).then(pl.col("_kind")).otherwise(pl.col("scenario")),
        synthetic_fields=pl.when(is_ptp | is_mue).then(pl.col("synthetic_fields") + pl.lit(",code,units"))
        .otherwise(pl.col("synthetic_fields")))
    return out.drop("_g", "_n", "_size", "_kind")


def synthetic_stream(n: int, quarters: list[str], codes: list[str], pairs: list[tuple[str, str]],
                     limits: list[tuple[str, int]], seed: int = SEED,
                     injected: float = 0.02) -> pl.DataFrame:
    """A made-up stream of n lines. `pairs` and `limits` come from the tables and are used
    only for the labelled injected scenarios (a fraction `injected` of same-day groups)."""
    rng = np.random.default_rng(seed)
    sizes = rng.integers(1, 8, n)  # lines per same-day group
    sizes = sizes[:np.searchsorted(np.cumsum(sizes), n) + 1]
    sizes[-1] -= sizes.sum() - n
    group = np.repeat(np.arange(len(sizes)), sizes)
    days = []
    for quarter in quarters:
        start, end = quarter_bounds(quarter)
        days += [(start + timedelta(i)).strftime("%Y%m%d") for i in range((end - start).days + 1)]
    sources = rng.choice(np.array(["practitioner", "outpatient", "dme"]), len(sizes), p=[.70, .25, .05])
    weights = 1.0 / np.arange(1, len(codes) + 1) ** 0.6
    code = np.array(codes)[rng.choice(len(codes), n, p=weights / weights.sum())]
    mods, units = _synthetic_units(n, rng)
    scenario = np.full(n, "natural", dtype="<U12")
    starts = np.cumsum(sizes) - sizes
    for g in rng.choice(len(sizes), int(len(sizes) * injected), replace=False):
        first, size = starts[g], sizes[g]
        if size >= 2 and pairs and g % 2:
            code[first], code[first + 1] = pairs[rng.integers(len(pairs))]
            mods[first] = mods[first + 1] = ""
            units[first] = units[first + 1] = "1"
            scenario[first:first + 2] = "injected_ptp"
        elif limits:
            code[first], value = limits[rng.integers(len(limits))]
            units[first] = str(value + 1)
            scenario[first] = "injected_mue"
    serial = lambda prefix, values: pl.Series([prefix]).new_from_index(0, n) + pl.Series(values).cast(pl.String)
    return pl.DataFrame({
        "claim_id": serial("C", group), "line_id": pl.Series(np.arange(n) - starts[group]).cast(pl.String),
        "beneficiary": serial("B", group // 3), "provider": serial("P", rng.integers(0, 2000, len(sizes))[group]),
        "dos": np.array(days)[rng.integers(0, len(days), len(sizes))[group]],
        "source": sources[group], "code": code, "modifiers": mods, "units": units,
        "synthetic_fields": pl.Series(["all"]).new_from_index(0, n), "scenario": scenario,
    })


def assign_sequence(frame: pl.DataFrame, start: int = 1) -> pl.DataFrame:
    """Unique sequence ID at ingest, in arrival order."""
    ids = pl.int_range(start, start + frame.height, dtype=pl.Int64).alias("sequence_id")
    return frame.with_columns(ids).select("sequence_id", *COLUMNS,
                                          *[c for c in ("synthetic_fields", "scenario") if c in frame.columns])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("carrier")
    parser.add_argument("outpatient")
    parser.add_argument("out")
    parser.add_argument("--quarters", nargs="+", required=True)
    args = parser.parse_args()
    frame = pl.concat([load_synpuf(args.carrier, "practitioner", args.quarters),
                       load_synpuf(args.outpatient, "outpatient", args.quarters)])
    frame = add_dme(frame)
    assign_sequence(frame).write_parquet(args.out)
    print(f"wrote {frame.height} lines")


if __name__ == "__main__":
    main()
