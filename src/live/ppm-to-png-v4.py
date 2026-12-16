#!/usr/bin/env python3
"""Convert binary P6 PPM frames to PNG (stdlib only), optional integer downscale.

Usage: ppm-to-png-v4.py SCALE OUT_DIR FRAME.ppm [FRAME.ppm ...]
Used only for demo-only VM evidence frames (no registration dialogs).
"""
import struct
import sys
import zlib
from pathlib import Path


def read_ppm(path):
    data = Path(path).read_bytes()
    fields, pos = [], 0
    while len(fields) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    if fields[0] != b"P6" or int(fields[3]) != 255:
        raise SystemExit(f"unsupported PPM {path}")
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[pos + 1:pos + 1 + w * h * 3]


def write_png(path, w, h, rgb):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    scale, out = int(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for frame in sys.argv[3:]:
        w, h, rgb = read_ppm(frame)
        if scale > 1:
            nw, nh = w // scale, h // scale
            rgb = b"".join(rgb[(y * scale * w + x * scale) * 3:(y * scale * w + x * scale) * 3 + 3]
                           for y in range(nh) for x in range(nw))
            w, h = nw, nh
        target = out / (Path(frame).stem + ".png")
        write_png(target, w, h, rgb)
        print("PNG", target.name, w, h, target.stat().st_size)


if __name__ == "__main__":
    main()
