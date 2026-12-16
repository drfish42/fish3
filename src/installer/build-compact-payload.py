"""Build and verify the exact internal partition representation."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

from compact_payload import BLOCK, LITERAL, RECORD, RELEASE_FILES, ZERO, regular_file, verified_payload
from install_package import FILES, MANIFEST, read


def blocks(stream):
    while data := stream.read(BLOCK):
        yield data


def indexed_matches(stream, sources):
    index = {}
    empty = bytes(BLOCK)
    for kind, source in enumerate(sources):
        with source.open("rb") as donor:
            for block, data in enumerate(blocks(donor)):
                if len(data) == BLOCK and data != empty:
                    index.setdefault(hashlib.sha256(data).digest(), (kind, block))
    for data in blocks(stream):
        yield data, None if data == empty else index.get(hashlib.sha256(data).digest())


def aligned_matches(stream, source):
    # The state template only changes ext4 metadata. Retain sequential donor
    # reads even where identical blocks also appear at other offsets.
    with source.open("rb") as donor:
        for block, data in enumerate(blocks(stream)):
            yield data, (0, block) if data == donor.read(BLOCK) else None


def encode(original, output, sources, role):
    with (original.open("rb") as stream, output.with_suffix(".map").open("xb") as records,
          output.with_suffix(".literal").open("xb") as literals):
        run = None
        matches = aligned_matches(stream, sources[0]) if role == "state" else indexed_matches(stream, sources)
        empty = bytes(BLOCK)
        for data, ref in matches:
            if len(data) != BLOCK:
                raise ValueError("partition image is not block aligned")
            if data == empty:
                kind, block = ZERO, 0
            elif ref is None:
                kind, block = LITERAL, literals.tell() // BLOCK
                literals.write(data)
            else:
                kind, block = ref
            if run and run[0] == kind and (kind == ZERO or run[1] + run[2] == block):
                run = (kind, run[1], run[2] + 1)
            else:
                if run:
                    records.write(RECORD.pack(*run))
                run = (kind, block, 1)
        if run:
            records.write(RECORD.pack(*run))


def main(installed, bundle, state):
    manifest = json.loads((installed / MANIFEST).read_bytes())
    active = (installed / "os/active").resolve(strict=True)
    release_id = active.name
    manifest.update(schema=2, release=release_id)
    release = bundle / "release"
    release.mkdir()
    for name in ("initrd.img", RELEASE_FILES[-1], "manifest.json"):
        shutil.copyfile(active / name, release / name)
    for role, sources in (("releases", [active / name for name in RELEASE_FILES]), ("state", [state])):
        name = FILES[role]
        output = bundle / name
        encode(installed / name, output, sources, role)
        item = manifest["files"][role]
        with verified_payload(output, item["size"], item["sha256"], map(regular_file, sources)):
            print(f"INSTALL_COMPACT_PAYLOAD_VERIFIED={name} {item['size']} {item['sha256']}", flush=True)
    for role in ("efi", "config"):
        name = FILES[role]
        (bundle / name).hardlink_to(installed / name)
    data = json.dumps(manifest, sort_keys=True).encode()
    (bundle / MANIFEST).write_bytes(data)
    pin = hashlib.sha256(data).hexdigest()
    (installed / "install-package.sha256").write_text(pin + "\n")
    print(f"INSTALL_TARGET_MINIMUM_BYTES={read(bundle, pin).minimum_capacity}", flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
