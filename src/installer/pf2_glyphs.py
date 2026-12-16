"""Check that GRUB .pf2 fonts contain given code points (CHIX section)."""
import struct
import sys
from pathlib import Path


def sections(data):
    offset = 0
    while offset + 8 <= len(data):
        name, length = data[offset:offset + 4], struct.unpack(">I", data[offset + 4:offset + 8])[0]
        yield name, offset + 8, length
        if name == b"DATA":
            return
        offset += 8 + length


def font_name(data):
    """The exact NAME a GRUB theme must use to select this font."""
    for name, start, length in sections(data):
        if name == b"NAME":
            return data[start:start + length].rstrip(b"\0").decode("ascii")
    raise ValueError("no NAME section")


def codepoints(data):
    offset = 0
    while offset + 8 <= len(data):
        name, length = data[offset:offset + 4], struct.unpack(">I", data[offset + 4:offset + 8])[0]
        offset += 8
        if name == b"CHIX":
            return {struct.unpack(">I", data[offset + i:offset + i + 4])[0] for i in range(0, length, 9)}
        if name == b"DATA":
            break
        offset += length
    raise ValueError("no CHIX section")


if __name__ == "__main__":
    if sys.argv[1] == "--name":
        print(font_name(Path(sys.argv[2]).read_bytes()))
        sys.exit(0)
    wanted = {int(value, 16) for value in sys.argv[1].split(",")}
    missing = [path for path in sys.argv[2:] if not wanted <= codepoints(Path(path).read_bytes())]
    for path in missing:
        print("PF2_MISSING_GLYPHS", path)
    sys.exit(1 if missing else 0)
