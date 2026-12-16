"""Reject unexpected public FAT files and verify defaults with both runtime parsers."""
from pathlib import Path
import runpy
import sys

SRC = Path(__file__).resolve().parents[1]


def check(folder):
    expected = {"settings.ini", "license.txt", "START HERE.txt"}
    if {p.name for p in folder.iterdir()} != expected or any(
            p.is_symlink() or not p.is_file() for p in folder.iterdir()):
        raise ValueError("unexpected configuration contents")
    if (folder / "license.txt").stat().st_size:
        raise ValueError("registration must be empty")
    raw = (folder / "settings.ini").read_bytes()
    if raw != (SRC / "live/settings.ini").read_bytes():
        raise ValueError("non-stock settings")
    for parser in ("live/preferences-v4.py", "installer/deployment_preferences.py"):
        parse = runpy.run_path(str(SRC / parser))["parse_document"]
        if parse(raw)[:2] != (False, "auto") or parse.ignored:
            raise ValueError("unsafe defaults")
    if (folder / "START HERE.txt").read_bytes() not in [
            (SRC / kind / "start-here.txt").read_bytes() for kind in ("installer", "live")]:
        raise ValueError("unexpected instructions")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
