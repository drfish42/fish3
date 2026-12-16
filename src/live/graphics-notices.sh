#!/bin/bash
# Apply to the staging copy only, including when the payload predates the split.
set -Eeuo pipefail
src=$(dirname "$(realpath "$0")")
root=$1
firmware=$2
graphics="$root/usr/local/lib/fishtank-squared/graphics"
doc="$root/usr/share/doc/fish3"
for entry in dxvk dxvk-1.10.3; do
    case "$entry" in
        dxvk) notice="$src/graphics-dxvk-license-v4.txt" ;;
        dxvk-1.10.3) notice="$src/graphics-dxvk-license-1.10.3.txt" ;;
    esac
    test -s "$graphics/$entry/d3d9.dll"
    test -s "$notice"
    install -m 644 "$notice" "$graphics/$entry/LICENSE"
    cmp "$notice" "$graphics/$entry/LICENSE"
done
test -s "$graphics/nine/LICENSE"
grep -q 'GNU LESSER GENERAL PUBLIC LICENSE' "$graphics/nine/LICENSE"
amd="$firmware/usr/share/doc/firmware-amd-graphics/copyright"
test -s "$amd"
install -D -m 644 "$amd" "$doc/firmware-amd-graphics/copyright"
cmp "$amd" "$doc/firmware-amd-graphics/copyright"
echo FISH3_GRAPHICS_NOTICES_STAGED
