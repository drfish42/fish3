#!/bin/bash
# Check the pristine image after normal ZIP extraction. Never mount it or run
# shipped programs. Keep component manifests private beside the VM evidence.
set -Eeuo pipefail
export LC_ALL=C
image=$1
build=$2
src=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
out="$build/evidence/layers"
mkdir -p "$out"
for pair in filesystem:gut-tux-base zz-fishtank-demo:guest; do
    layer=${pair%:*}
    squash="$work/$layer.squashfs"
    xorriso -osirrox on -indev "$image" -extract "/live/$layer.squashfs" "$squash"
    cmp "$squash" "$build/${pair#*:}.squashfs"
    unsquashfs -l "$squash" >"$work/files"
    if grep -Eiq '/(BCM2033-FW[.]bin|BCM2033-MD[.]hex|OCT6104E-256D[.]ima)([.](xz|zst|gz))?$' "$work/files"; then
        echo "FISH3_EXCLUDED_FIRMWARE_IN_LAYER=$layer" >&2
        exit 1
    fi
    if grep -Eiq '/(MarineAquarium[^/]*|ma3[.]exe|ma3[^/]*[.]scr|fishtank[^/]*[.]log|performance[^/]*[.]csv|install-transaction[.]txt|native-installer-completed[.]txt)$' "$work/files"; then
        echo "FISH3_REVIEW_FLAGGED_LAYER=$layer" >&2
        exit 1
    fi
    root="$work/$layer"
    unsquashfs -strict-errors -no-progress -no-xattrs -processors 2 -d "$root" "$squash" usr etc >/dev/null
    (
        cd "$root"
        find usr etc -type f -print0 | sort -z | xargs -0 -r sha256sum >"$out/$layer.sha256"
        test -s "$out/$layer.sha256"
        echo "FISH3_LAYER=$layer files=$(wc -l <"$out/$layer.sha256")"
        sha256sum "$out/$layer.sha256"
    )
    if [[ $layer == zz-fishtank-demo ]]; then
        graphics="$root/usr/local/lib/fishtank-squared/graphics"
        cmp "$src/graphics-dxvk-license-v4.txt" "$graphics/dxvk/LICENSE"
        cmp "$src/graphics-dxvk-license-1.10.3.txt" "$graphics/dxvk-1.10.3/LICENSE"
        grep -q 'GNU LESSER GENERAL PUBLIC LICENSE' "$graphics/nine/LICENSE"
        for component in dxvk dxvk-1.10.3; do
            test -s "$graphics/$component/d3d9.dll"
            (cd "$graphics" && sha256sum "$component/d3d9.dll" "$component/LICENSE")
        done
        for notice in firmware-amd-graphics fonts-dejavu-core; do
            test -s "$root/usr/share/doc/fish3/$notice/copyright"
        done
    fi
    rm -rf "$root" "$squash"
done
echo FISH3_LIVE_LAYER_BYTES_AND_NOTICES_PASS
