#!/bin/bash
# Operate on the unmounted, disposable Wine state before USB assembly.
set -Eeuo pipefail
original=$1
copy=$2
[[ -f $original && -f $copy && ! -L $copy && ! $original -ef $copy ]]
test "$(stat -c %s "$copy")" = 2147483648
cmp "$original" "$copy"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
e2fsck -fn "$copy"
# Avoid writable ext4 library opens that update superblock timestamps.
# Read the source bitmap only. Verify every allocated byte before fsck.
export LC_ALL=C
python3 -I "$(dirname "$0")/test-gut-tux-free-blocks.py"
e2image -ra "$original" "$work/allocated.ext4"
dumpe2fs "$original" > "$work/layout"
python3 -I "$(dirname "$0")/gut-tux-free-blocks.py" "$original" "$copy" "$work/layout"
e2fsck -fn "$copy"
e2image -ra "$copy" "$work/checked.ext4"
cmp "$work/allocated.ext4" "$work/checked.ext4"
zerofree -n -v "$copy" > "$work/recheck.log" 2>&1
tr "\r" "\n" < "$work/recheck.log" | grep -Ex "0/[0-9]+/[0-9]+"
echo GUT_TUX_ZERO_FREE_ALLOCATED_STATE_VERIFIED
