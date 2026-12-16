#!/bin/bash
# Builder-only: remove shadow copies only when base bytes and metadata match.
set -Eeuo pipefail
base=$1
overlay=$2
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
unsquashfs -strict-errors -processors 2 -no-progress -d "$work/base" "$base" usr/lib/firmware >/dev/null
unsquashfs -strict-errors -processors 2 -no-progress -d "$work/overlay" "$overlay" >/dev/null
python3 - "$work/base" "$work/overlay" <<'PY'
import filecmp
import os
from pathlib import Path
import stat
import sys

base, overlay = map(Path, sys.argv[1:])
removed = count = 0
for entry in (overlay / "usr/lib/firmware").rglob("*"):
    existing = base / entry.relative_to(overlay)
    if entry.is_symlink():
        identical = existing.is_symlink() and os.readlink(entry) == os.readlink(existing)
    elif entry.is_file() and existing.is_file() and not existing.is_symlink():
        left, right = entry.stat(), existing.stat()
        identical = (
            (left.st_mode, left.st_uid, left.st_gid) == (right.st_mode, right.st_uid, right.st_gid)
            and stat.S_ISREG(left.st_mode) and filecmp.cmp(entry, existing, shallow=False)
        )
    else:
        identical = False
    if identical:
        keys = os.listxattr(entry, follow_symlinks=False)
        existing_keys = os.listxattr(existing, follow_symlinks=False)
        identical = sorted(keys) == sorted(existing_keys) and all(
            os.getxattr(entry, key, follow_symlinks=False) == os.getxattr(existing, key, follow_symlinks=False)
            for key in keys
        )
    if identical:
        count += entry.lstat().st_size
        entry.unlink()
        removed += 1
print(f"INSTALL_FIRMWARE_IDENTICAL_REMOVED={removed} raw_bytes={count}")
PY
mksquashfs "$work/overlay" "$work/optimized.squashfs" -noappend -processors 2 -mem 128M -comp xz -no-progress
before=$(stat -c %s "$overlay")
after=$(stat -c %s "$work/optimized.squashfs")
if (( after < before )); then
    cp "$work/optimized.squashfs" "$overlay"
fi
printf 'INSTALL_FIRMWARE_SQUASHFS before=%s after=%s\n' "$before" "$(stat -c %s "$overlay")"
