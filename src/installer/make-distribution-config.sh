#!/bin/bash
# Always start with new clusters. Never scrub an owner or VM volume for release.
set -Eeuo pipefail
image=$1
src=$(cd "$(dirname "$0")/.." && pwd)
case ${2:-installer} in
    live) guide=$src/live/start-here.txt ;;
    installer) guide=$src/installer/start-here.txt ;;
    *) exit 64 ;;
esac
test ! -e "$image" && test ! -L "$image" || exit 1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$guide" "$work/START HERE.txt"
cp "$src/live/settings.ini" "$work/settings.ini"
: > "$work/license.txt"
python3 -I "$src/installer/check-distribution.py" "$work"
(set -C; : > "$image")
truncate -s 128M "$image"
mkfs.fat -F 32 -n FISHTANKCFG "$image"
mcopy -i "$image" "$work/START HERE.txt" "$work/settings.ini" "$work/license.txt" ::
mkdir "$work/readback"
mcopy -s -i "$image" '::*' "$work/readback/"
python3 -I "$src/installer/check-distribution.py" "$work/readback"
cmp "$guide" "$work/readback/START HERE.txt"
echo FISH3_PUBLIC_CONFIG_VERIFIED
