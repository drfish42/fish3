"""Zero only original ext4 free ranges on a disposable regular-file copy."""
import mmap
from pathlib import Path
import re
import sys


def layout(report, size):
    def field(name):
        values = re.findall(rf"^{name}:[ \t]+([0-9]+)[ \t]*$", report, re.M)
        if len(values) != 1:
            raise ValueError("missing or ambiguous " + name)
        return int(values[0])

    block = field("Block size")
    total = field("Block count")
    count = field("Free blocks")
    group = field("Blocks per group")
    groups = re.findall(r"^  Free blocks:([^\n]*)$", report, re.M)
    if (block != 4096 or total * block != size or field("First block") != 0
            or group <= 0 or len(groups) != (total + group - 1) // group
            or not 0 < count < total or "bigalloc" in report):
        raise ValueError("unsupported ext4 geometry or incomplete bitmap report")
    spans = []
    end = 1
    for i, row in enumerate(groups):
        if not row.strip():
            continue
        for item in row.split(","):
            match = re.fullmatch(r"(\d+)(?:-(\d+))?", item.strip())
            if not match:
                raise ValueError("invalid free block range")
            first = int(match[1])
            last = int(match[2] or match[1])
            if not max(end, i * group) <= first <= last < min(total, (i + 1) * group):
                raise ValueError("overlapping or out-of-group free blocks")
            end = last + 1
            spans.append((first * block, end * block))
    if sum(b - a for a, b in spans) != count * block:
        raise ValueError("free block count mismatch")
    return spans


def chunks(start, stop):
    for pos in range(start, stop, 1024 * 1024):
        yield slice(pos, min(pos + 1024 * 1024, stop))


def verify(source, result, spans):
    cursor = 0
    for a, b in spans + [(len(source), len(source))]:
        for part in chunks(cursor, a):
            if source[part] != result[part]:
                raise ValueError(f"allocated data changed within bytes {part.start}..{part.stop-1}")
        for part in chunks(a, b):
            if result[part] != bytes(part.stop - part.start):
                raise ValueError("free data remains")
        cursor = b


def clean(original, copy, report):
    if original.samefile(copy) or copy.is_symlink() or not (original.is_file() and copy.is_file()):
        raise ValueError("expected independent regular files")
    size = original.stat().st_size
    if copy.stat().st_size != size or copy.stat().st_nlink != 1:
        raise ValueError("unexpected copy size or hard link")
    spans = layout(report, size)
    with copy.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as target:
        for a, b in spans:
            for part in chunks(a, b):
                target[part] = bytes(part.stop - part.start)
        target.flush()
    with original.open("rb") as src, copy.open("rb") as dst, \
            mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as before, \
            mmap.mmap(dst.fileno(), 0, access=mmap.ACCESS_READ) as after:
        verify(before, after, spans)
    print("GUT_TUX_FREE_BYTES_VERIFIED", sum(b - a for a, b in spans))


if __name__ == "__main__":
    clean(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]).read_text())
