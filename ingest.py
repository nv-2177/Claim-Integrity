"""Strict parsing of CMS PTP (tab text) and MUE (CSV) files into typed columns.

A release is every file of one (quarter, kind, table). One bad row refuses the whole
release. Errors carry file, row number and reason only, never file contents.

Folder layout: <root>/<quarter>/{ptp_pra,ptp_oph}/*.txt and {mue_pra,mue_oph,mue_dme}/*.csv
An optional <root>/manifest.json maps "2027Q1/ptp_pra" to its expected data-row count.

Usage: python ingest.py <root> [--store DIR] [--activate]
       python ingest.py --sample [--store DIR] [--activate]
       python ingest.py --next-quarter DIR     (write a made-up quarter to load later: 2027Q2, or 2027Q3 or 2027Q4 if DIR has that name)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

CODE = r"^(\d{4}[0-9A-Z]|[A-Z]\d{4})$"
QUARTER = re.compile(r"^\d{4}Q[1-4]$")
CODE_BASE = 36 ** 5  # a code is its base-36 value, stable across releases
OPEN_END = 99991231
TABLES = (("ptp", "PRA"), ("ptp", "OPH"), ("mue", "PRA"), ("mue", "OPH"), ("mue", "DME"))
MAX_REPORTED = 20


@dataclass(frozen=True)
class RowError:
    file: str
    row: int
    reason: str


class Rejected(Exception):
    def __init__(self, errors: list[RowError], total: int):
        self.errors, self.total = errors[:MAX_REPORTED], total
        first = errors[0]
        super().__init__(f"{total} bad row(s); first: {first.file} row {first.row} {first.reason}")


@dataclass(frozen=True)
class FileCounts:
    file: str
    sha256: str
    lines: int
    preamble: int
    blank: int
    data: int


@dataclass(frozen=True)
class Parsed:
    quarter: str
    kind: str  # "ptp" or "mue"
    table: str  # PRA, OPH or DME
    columns: dict[str, np.ndarray]
    files: tuple[FileCounts, ...]
    codes_in_loops: int = 0

    @property
    def rows(self) -> int:
        return len(next(iter(self.columns.values())))


def encode(code: str) -> int:
    return int(code, 36)


def _read(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    text = data.decode("utf-8-sig", errors="replace")
    if "\x00" in text:
        raise Rejected([RowError(path.name, 0, "BINARY_FILE")], 1)
    return text, hashlib.sha256(data).hexdigest()


def _ymd(column: str) -> pl.Expr:
    """yyyymmdd text to a date; null when not a real calendar date."""
    return (pl.when(pl.col(column).str.contains(r"^\d{8}$"))
            .then(pl.col(column)).str.to_date("%Y%m%d", strict=False))


def read_ptp_file(path: Path) -> tuple[pl.DataFrame, FileCounts]:
    """Columns per MLN901346: column one, column two, pre-1996 flag, effective date,
    deletion date ('*' or empty = none), modifier indicator, rationale."""
    text, digest = _read(path)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    frame = pl.DataFrame({"line": lines}, schema={"line": pl.String}).with_row_index("row", 1)
    frame = frame.with_columns(parts=pl.col("line").str.strip_chars_end("\r").str.split("\t"))
    frame = frame.with_columns(
        n=pl.col("parts").list.len(),
        **{name: pl.col("parts").list.get(i, null_on_oob=True).fill_null("").str.strip_chars()
           for name, i in (("c1", 0), ("c2", 1), ("eff", 3), ("del", 4), ("ind", 5))})
    # Data starts at the first row that looks like data in any way, so that a damaged
    # first row is validated and refused instead of being mistaken for a header.
    looks = (pl.col("c1").str.contains(CODE) | pl.col("eff").str.contains(r"^\d{8}$")
             | ((pl.col("n") >= 6) & pl.col("ind").is_in(["0", "1", "9"])))
    first = frame.filter(looks)["row"].min()
    if first is None:
        raise Rejected([RowError(path.name, 0, "NO_DATA_ROWS")], 1)
    blank = pl.col("line").str.strip_chars() == ""
    body = frame.filter((pl.col("row") >= first) & ~blank)
    no_deletion = pl.col("del").is_in(["", "*"])
    body = body.with_columns(effective=_ymd("eff"), deletion=_ymd("del")).with_columns(
        reason=pl.when(pl.col("n") < 6).then(pl.lit("FIELD_COUNT"))
        .when(~(pl.col("c1").str.contains(CODE) & pl.col("c2").str.contains(CODE))).then(pl.lit("BAD_CODE"))
        .when(pl.col("c1") == pl.col("c2")).then(pl.lit("SAME_CODE"))
        .when(pl.col("effective").is_null()).then(pl.lit("BAD_EFFECTIVE_DATE"))
        .when(~no_deletion & pl.col("deletion").is_null()).then(pl.lit("BAD_DELETION_DATE"))
        .when(pl.col("deletion") < pl.col("effective")).then(pl.lit("DELETION_BEFORE_EFFECTIVE"))
        .when(~pl.col("ind").is_in(["0", "1", "9"])).then(pl.lit("BAD_INDICATOR")))
    bad = body.filter(pl.col("reason").is_not_null())
    if bad.height:
        raise Rejected([RowError(path.name, r["row"], r["reason"])
                        for r in bad.head(MAX_REPORTED).iter_rows(named=True)], bad.height)
    n_blank = frame.filter((pl.col("row") >= first) & blank).height
    counts = FileCounts(path.name, digest, len(lines), first - 1, n_blank, body.height)
    as_int = lambda c: (c.dt.year() * 10000 + c.dt.month().cast(pl.Int32) * 100
                        + c.dt.day().cast(pl.Int32)).cast(pl.Int32)
    out = body.select(
        "row", column_one="c1", column_two="c2",
        effective=as_int(pl.col("effective")),
        deletion=as_int(pl.col("deletion")).fill_null(OPEN_END),
        indicator=pl.col("ind").cast(pl.Int8))
    return out, counts


def read_mue_file(path: Path) -> tuple[list[tuple[int, str, int, int]], FileCounts]:
    """Rows of (record number, code, value, MAI). Columns are located by header name."""
    text, digest = _read(path)
    header = None
    rows, errors = [], []
    total = preamble = blank = 0
    for number, record in enumerate(csv.reader(io.StringIO(text, newline="")), 1):
        total = number
        cells = [" ".join(c.split()) for c in record]
        if header is None:
            preamble += 1
            lowered = [c.lower() for c in cells]
            value = [i for i, c in enumerate(lowered) if "mue value" in c]
            mai = [i for i, c in enumerate(lowered) if "adjudication indicator" in c]
            if value and mai:
                header = (value[0], mai[0])
            continue
        if not any(cells):
            blank += 1
            continue
        code = cells[0]
        value = cells[header[0]] if len(cells) > header[0] else ""
        mai = cells[header[1]] if len(cells) > header[1] else ""
        if not re.match(CODE, code):
            errors.append(RowError(path.name, number, "BAD_CODE"))
        elif not re.fullmatch(r"\d{1,9}", value):
            errors.append(RowError(path.name, number, "BAD_VALUE"))
        elif not re.match(r"[123](\s|$)", mai):
            errors.append(RowError(path.name, number, "BAD_MAI"))
        else:
            rows.append((number, code, int(value), int(mai[0])))
    if header is None:
        raise Rejected([RowError(path.name, 0, "NO_HEADER_ROW")], 1)
    if errors:
        raise Rejected(errors, len(errors))
    if not rows:
        raise Rejected([RowError(path.name, 0, "NO_DATA_ROWS")], 1)
    return rows, FileCounts(path.name, digest, total, preamble, blank, len(rows))


def loop_codes(column_one: np.ndarray, column_two: np.ndarray) -> int:
    """Codes left after removing, edge by edge, those that cannot be on a loop (DATA.md D-29).
    Includes codes on paths between loops, so it is an upper bound."""
    codes, index = np.unique(np.concatenate([column_one, column_two]), return_inverse=True)
    n = len(codes)
    one, two = index[:len(column_one)], index[len(column_one):]
    alive = np.ones(n, bool)
    for source, target in ((one, two), (two, one)):
        keep = alive[source] & alive[target]
        order = np.argsort(source[keep], kind="stable")
        source, target = source[keep][order], target[keep][order]
        start = np.concatenate([[0], np.cumsum(np.bincount(source, minlength=n))])
        incoming = np.bincount(target, minlength=n)
        free = np.flatnonzero(alive & (incoming == 0)).tolist()
        while free:
            node = free.pop()
            alive[node] = False
            after = target[start[node]:start[node + 1]]
            np.subtract.at(incoming, after, 1)
            free.extend(np.unique(after[incoming[after] == 0]).tolist())
    return int(alive.sum())


def parse_ptp(quarter: str, table: str, paths: list[Path]) -> Parsed:
    read = [read_ptp_file(p) for p in paths]
    frame = pl.concat([f.with_columns(file=pl.lit(p.name)) for p, (f, _) in zip(paths, read)])
    frame = frame.with_columns(
        key=pl.col("column_one").str.to_integer(base=36) * CODE_BASE
        + pl.col("column_two").str.to_integer(base=36)
    ).sort("key", "effective", "deletion", "indicator")
    # Two active periods of one pair must not overlap (rows never active are ignored).
    live = frame.filter((pl.col("indicator") != 9) & (pl.col("effective") != pl.col("deletion")))
    overlap = live.filter((pl.col("key") == pl.col("key").shift(1))
                          & (pl.col("effective") <= pl.col("deletion").shift(1)))
    if overlap.height:
        raise Rejected([RowError(r["file"], r["row"], "OVERLAPPING_PAIR")
                        for r in overlap.head(MAX_REPORTED).iter_rows(named=True)], overlap.height)
    columns = {"key": frame["key"].to_numpy().astype(np.int64),
               "effective": frame["effective"].to_numpy().astype(np.int32),
               "deletion": frame["deletion"].to_numpy().astype(np.int32),
               "indicator": frame["indicator"].to_numpy().astype(np.int8)}
    current = live.filter(pl.col("deletion") == OPEN_END)["key"].to_numpy()
    loops = loop_codes(current // CODE_BASE, current % CODE_BASE)
    return Parsed(quarter, "ptp", table, columns, tuple(c for _, c in read), loops)


def parse_mue(quarter: str, table: str, paths: list[Path]) -> Parsed:
    rows, files, seen = [], [], set()
    for path in paths:
        part, counts = read_mue_file(path)
        files.append(counts)
        for number, code, value, mai in part:
            if code in seen:
                raise Rejected([RowError(path.name, number, "DUPLICATE_CODE")], 1)
            seen.add(code)
            rows.append((encode(code), value, mai))
    rows.sort()
    codes, values, mais = zip(*rows)
    columns = {"code": np.array(codes, np.int32), "value": np.array(values, np.int32),
               "mai": np.array(mais, np.int8)}
    return Parsed(quarter, "mue", table, columns, tuple(files))


def release_folders(root: Path):
    """Yield (quarter, kind, table, files) for every table folder that holds files."""
    for quarter in sorted(p for p in root.iterdir() if QUARTER.match(p.name)):
        for kind, table in TABLES:
            folder = quarter / f"{kind}_{table.lower()}"
            ext = ".txt" if kind == "ptp" else ".csv"
            paths = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ext
                           ) if folder.is_dir() else []
            if paths:
                yield quarter.name, kind, table, paths


def stray_files(root: Path) -> list[str]:
    """Files or folders under a quarter that no release would read (silently ignoring them
    could drop part of a split table)."""
    known = {f"{kind}_{table.lower()}": ".txt" if kind == "ptp" else ".csv" for kind, table in TABLES}
    out = []
    for quarter in sorted(p for p in root.iterdir() if QUARTER.match(p.name) and p.is_dir()):
        for item in sorted(quarter.iterdir()):
            if item.name not in known or not item.is_dir():
                out.append(f"{quarter.name}/{item.name}")
                continue
            out += [f"{quarter.name}/{item.name}/{p.name}" for p in sorted(item.iterdir())
                    if p.name[:1] != "." and not (p.is_file() and p.suffix.lower() == known[item.name])]
    return out


def parse_release(root: Path, quarter: str, kind: str, table: str, paths: list[Path]) -> Parsed:
    parsed = (parse_ptp if kind == "ptp" else parse_mue)(quarter, table, paths)
    manifest = root / "manifest.json"
    if manifest.exists():
        name = f"{quarter}/{kind}_{table.lower()}"
        expected = json.loads(manifest.read_text(encoding="utf-8")).get(name)
        if expected is not None and expected != parsed.rows:
            raise Rejected([RowError(name, 0, "ROW_COUNT_MISMATCH")], 1)
    return parsed


def _sample_rows(source: Path, name: str) -> list[dict]:
    with (source / name).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_sample(ptp_rows: list[dict], mue_rows: list[dict], root: Path) -> None:
    ptp: dict[tuple, list[str]] = {}
    for r in ptp_rows:
        ptp.setdefault((r["quarter"], r["table"]), []).append("\t".join((
            r["column_one"], r["column_two"], "", r["effective_date"].replace("-", ""),
            r["deletion_date"].replace("-", "") or "*", r["modifier_indicator"], "sample")))
    mue: dict[tuple, list[str]] = {}
    for r in mue_rows:
        mue.setdefault((r["quarter"], r["table"]), []).append(f"{r['code']},{r['value']},{r['mai']},sample")
    header = {"ptp": "Column 1\tColumn 2\t*\tEffective\tDeletion\tModifier\tRationale",
              "mue": "HCPCS/CPT Code,MUE Values,MUE Adjudication Indicator,MUE Rationale"}
    root.mkdir(parents=True, exist_ok=True)
    (root / "SYNTHETIC").write_text("made-up sample data\n", encoding="utf-8")
    for kind, groups, suffix in (("ptp", ptp, "txt"), ("mue", mue, "csv")):
        for (quarter, table), lines in groups.items():
            folder = root / quarter / f"{kind}_{table.lower()}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"sample.{suffix}").write_text(
                "\n".join(["Made-up sample data", header[kind], *lines]) + "\n", encoding="utf-8")


def export_sample(source: Path, root: Path) -> None:
    """Write the made-up sample CSVs in the CMS folder layout, so they take the real path."""
    _write_sample(_sample_rows(source, "sample_ptp.csv"), _sample_rows(source, "sample_mue.csv"), root)


NEXT_QUARTERS = {"2027Q2": {"Z4001": "3"}, "2027Q3": {"Z4001": "3", "Z4005": "2"}, "2027Q4": {"Z4001": "3", "Z4005": "5"}}


def export_next_quarter(source: Path, root: Path, quarter: str = "2027Q2") -> None:
    """A made-up later quarter in the CMS folder layout: the 2027Q1 sample with visible changes, so a
    load shows which table a line used. NEXT_QUARTERS gives the changed practitioner limits (Z4001 was 2,
    Z4005 was 4). Practitioner pair Z1003/Z1004: a modifier may bypass it (indicator 1) becomes never (0)."""
    def moved(name):
        return [{**r, "quarter": quarter} for r in _sample_rows(source, name) if r["quarter"] == "2027Q1"]
    ptp, mue = moved("sample_ptp.csv"), moved("sample_mue.csv")
    for r in mue:
        if r["table"] == "PRA":
            r["value"] = NEXT_QUARTERS[quarter].get(r["code"], r["value"])
    for r in ptp:
        if (r["table"], r["column_one"], r["column_two"]) == ("PRA", "Z1003", "Z1004"):
            r["modifier_indicator"] = "0"
    _write_sample(ptp, mue, root)


def load(root: Path, store, actor: str) -> tuple[list[dict], list[str]]:
    """Register every release under root, all or nothing. If any release is refused, each
    refusal is audited and nothing from this folder is registered (D-35: a refused file
    changes nothing, including what a later snapshot picks up)."""
    parsed_all, refused = [], []
    try:
        store.set_synthetic((root / "SYNTHETIC").exists())
    except Exception as error:
        return [], [str(error)]
    strays = stray_files(root)
    if strays:
        error = Rejected([RowError(name, 0, "UNRECOGNISED_FILE") for name in strays], len(strays))
        store.record_rejection(actor, "unrecognised files", error)
        refused.append(f"unrecognised files: {error}")
    for quarter, kind, table, paths in release_folders(root):
        name = f"{quarter} {kind.upper()} {table}"
        try:
            parsed_all.append((name, parse_release(root, quarter, kind, table, paths)))
        except Rejected as error:
            store.record_rejection(actor, name, error)
            refused.append(f"{name}: {error}")
    if refused:
        return [], refused
    loaded = []
    for name, parsed in parsed_all:
        record = store.register(parsed, actor)
        total = lambda attr: sum(getattr(f, attr) for f in parsed.files)
        loaded.append(dict(
            name=name, files=len(parsed.files), lines=total("lines"), preamble=total("preamble"),
            blank=total("blank"), data=total("data"), stored=record["rows"],
            release=record["release"], hash=record["content_hash"][:12],
            loops=parsed.codes_in_loops))
    return loaded, refused


def report(loaded: list[dict]) -> str:
    out = [f"{'release':<18}{'files':>6}{'lines':>10}{'preamble':>9}{'blank':>6}{'data':>10}"
           f"{'stored':>10}{'rel':>4}{'loops':>6}  hash          reconciled"]
    for r in loaded:
        ok = r["lines"] == r["preamble"] + r["blank"] + r["data"] and r["data"] == r["stored"]
        out.append(f"{r['name']:<18}{r['files']:>6}{r['lines']:>10}{r['preamble']:>9}{r['blank']:>6}"
                   f"{r['data']:>10}{r['stored']:>10}{r['release']:>4}{r['loops']:>6}  {r['hash']}  "
                   f"{'yes' if ok else 'NO'}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    from store import Store

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", nargs="?", help="folder of CMS files (default: $NCCI_DATA_DIR)")
    parser.add_argument("--sample", action="store_true", help="load the made-up sample tables")
    parser.add_argument("--next-quarter", type=Path, metavar="DIR", help="only write a made-up quarter here: 2027Q2, or 2027Q3 or 2027Q4 if the folder has that name")
    parser.add_argument("--store", help="compiled tables and database (default: <root>/store or .local)")
    parser.add_argument("--activate", action="store_true", help="snapshot the latest releases and activate")
    args = parser.parse_args(argv)
    if args.next_quarter:
        quarter = args.next_quarter.name if args.next_quarter.name in NEXT_QUARTERS else "2027Q2"
        export_next_quarter(Path(__file__).resolve().parent, args.next_quarter, quarter)
        print(f"wrote a made-up {quarter} to {args.next_quarter}")
        return 0
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as scratch:
        if args.sample:
            root = Path(scratch)
            export_sample(here, root)
            target = Path(args.store or here / ".local")
        else:
            named = args.root or os.environ.get("NCCI_DATA_DIR")
            if not named or not Path(named).is_dir():
                parser.error("give a data folder or set NCCI_DATA_DIR")
            root = Path(named).resolve()
            target = Path(args.store or root / "store").resolve()
            # the README keeps made-up data in .local (never tracked); everything else stays outside
            made_up, scratchpad = (root / "SYNTHETIC").exists(), here / ".local"
            if any((here == p or here in p.parents) and not (made_up and scratchpad in p.parents) for p in (root, target)):
                parser.error("real CMS data and compiled tables must stay outside the repository")
        store = Store(target)
        loaded, refused = load(root, store, actor="ingest-cli")
    print(report(loaded))
    for line in refused:
        print("REFUSED", line)
    if not loaded and not refused:
        print("no release folders found")
        return 1
    if args.activate and not refused:
        snapshot = store.create_snapshot("ingest-cli")
        store.activate(snapshot, "ingest-cli")
        print(f"active snapshot {snapshot}")
    ok, _, head = store.verify_audit()
    print(f"audit chain {'intact' if ok else 'BROKEN'}, head {head[:12]}")
    return 1 if refused or not ok else 0


if __name__ == "__main__":
    sys.exit(main())
