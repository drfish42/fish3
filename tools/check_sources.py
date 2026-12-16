"""Check an extracted Debian archive set without running or modifying it."""
from hashlib import file_digest
from pathlib import Path
import sys


def check(root, inventory):
    expected = {}
    for row in inventory.read_text().splitlines():
        _, _, name, size, digest = row.split("\t")
        if Path(name).name != name or name in (".", "..", ""):
            raise ValueError("invalid member")
        record = int(size), digest
        if expected.setdefault(name, record) != record:
            raise ValueError("conflicting member " + name)
    if not expected or root.is_symlink() or {p.name for p in root.iterdir()} != set(expected):
        raise ValueError("expected only the complete extracted source file set")
    for name, (size, digest) in sorted(expected.items()):
        path = root / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
            raise ValueError(name)
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(name)
    return len(expected)


if __name__ == "__main__":
    inventory = Path(__file__).resolve().parents[1] / "sources/debian-files.tsv"
    if len(sys.argv) != 2:
        raise SystemExit("Expected a directory of extracted Debian sources")
    print("Verified", check(Path(sys.argv[1]), inventory), "files")
