"""List the CMS files the project reads: name, quarter or sample, size and SHA-256.

    python datasets_manifest.py <folder> [--write DATASETS.md]

Files are read in blocks to hash them. No row is parsed, printed or kept, and nothing is copied.
Only file names that match a known CMS layout are listed; everything else in the folder is ignored.
Byte-identical copies (a folder ending in " 2", a staged copy elsewhere in the folder) are listed once,
with the number of extra copies."""
import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

START, END = "<!-- manifest:start -->", "<!-- manifest:end -->"
TABLE = {"pra": "PRA", "oph": "OPH"}
MUE = {"Practitioner": "PRA", "OutpatientHospital": "OPH", "DMESupplier": "DME"}
PTP_FILE = re.compile(r"^cci(pra|oph)-v\d+r\d+-f(\d)\.txt$", re.I)
MUE_FILE = re.compile(r"^MCR_MUE_(Practitioner|OutpatientHospital|DMESupplier)Services_Eff_(\d\d)-(\d\d)-(\d{4})(?:_R\d+)?\.csv$", re.I)
CARRIER_FILE = re.compile(r"^DE1_0_2008_to_2010_Carrier_Claims_Sample_(1A|1B)\.csv$")
QUARTER_DIR = re.compile(r"^(\d{4})-?Q([1-4])$", re.I)


@dataclass(frozen=True)
class Entry:
    name: str
    where: str
    size: int
    sha256: str
    copies: int
    folder: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def describe(path: Path) -> str | None:
    name = path.name
    if (m := PTP_FILE.match(name)):
        quarter = next((f"{q.group(1)}Q{q.group(2)}" for part in path.parts if (q := QUARTER_DIR.match(part))), "unknown quarter")
        return f"{quarter} PTP {TABLE[m.group(1).lower()]} part {m.group(2)}"
    if (m := MUE_FILE.match(name)):
        month = int(m.group(2))
        return f"{m.group(4)}Q{(month - 1) // 3 + 1} MUE {MUE[m.group(1)]}"
    if (m := CARRIER_FILE.match(name)):
        return f"DE-SynPUF carrier sample {m.group(1)}"
    return None


def scan(root: Path) -> list[Entry]:
    found = []
    for path in sorted(p for p in Path(root).rglob("*") if p.is_file()):
        where = describe(path)
        if where is None:
            continue
        folder = str(path.parent.relative_to(root))
        found.append(Entry(path.name, where, path.stat().st_size, sha256_file(path), 0, folder))
    # one row per distinct content; the copy kept is the one not in a " 2" folder, then the first by path
    found.sort(key=lambda e: (e.folder.split("/")[-1].endswith(" 2"), e.folder))
    kept: dict[str, Entry] = {}
    for e in found:
        old = kept.get(e.sha256)
        kept[e.sha256] = e if old is None else Entry(old.name, old.where, old.size, old.sha256, old.copies + 1, old.folder)
    return sorted(kept.values(), key=lambda e: (e.where, e.name))


def table(entries: list[Entry]) -> str:
    lines = ["| File | Quarter or sample | Bytes | SHA-256 | Use |", "|---|---|---:|---|---|"]
    for e in entries:
        lines.append(f"| {e.name} | {e.where} | {e.size:,} | {e.sha256} | {'read' + (f'; {e.copies} identical cop' + ('y' if e.copies == 1 else 'ies') + ' not listed' if e.copies else '')} |")
    return "\n".join(lines)


def write(entries: list[Entry], page: Path) -> None:
    text = Path(page).read_text()
    head, rest = text.split(START, 1)
    tail = rest.split(END, 1)[1]
    Path(page).write_text(f"{head}{START}\n{table(entries)}\n{END}{tail}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder")
    ap.add_argument("--write", help="a page holding the manifest:start and manifest:end markers, or any path to create")
    args = ap.parse_args(argv)
    root = Path(args.folder)
    if not root.is_dir():
        print(f"not a folder: {root}", file=sys.stderr)
        return 2
    entries = scan(root)
    if not entries:
        print("no known CMS file names found", file=sys.stderr)
        return 1
    if args.write:
        page = Path(args.write)
        if not page.exists():
            page.write_text(f"{START}\n{END}\n")
        write(entries, page)
    else:
        print(table(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
