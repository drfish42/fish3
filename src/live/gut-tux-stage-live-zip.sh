#!/bin/bash
# Inspect the protected Live release and hand an extracted raw IMG to the gates.
set -Eeuo pipefail
short=$1
candidate=$2
expected_sha=$3
source=/retained-live
name="fish3-live-$short"
scratch=$(mktemp -d /output/live-archive-XXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
printf '%s  %s\n' "$expected_sha" "$source" | sha256sum -c -

xorriso -osirrox on -indev "$source" \
    -extract /boot/grub/grub.cfg /output/grub.cfg \
    -extract /boot/grub/efi.img /output/dual.esp \
    -extract /isolinux/isolinux.cfg /output/isolinux.cfg
grub-script-check /output/grub.cfg
echo GRAPHICS_GRUB_SYNTAX_PASS
xorriso -osirrox on -indev /release/live-image-amd64.hybrid.iso \
    -extract /live/initrd.img /output/graphics-initrd.original
xorriso -indev "$source" -find /live -type f -exec report_lba -- > /output/live-extents.txt
cat /output/live-extents.txt
xorriso -indev "$source" -report_system_area plain > "$scratch/layout.txt"
# Read the original layout from the protected input for the extraction checks.
read -r start count < <(awk '/GPT start and size/ && $6==4 {print $7,$8}' "$scratch/layout.txt")
[[ $start =~ ^[0-9]+$ && $count == 262144 ]]
dd if="$source" of=/output/config.fat bs=512 skip="$start" count="$count" status=none
read -r start count < <(awk '/GPT start and size/ && $6==3 {print $7,$8}' "$scratch/layout.txt")
[[ $start =~ ^[0-9]+$ && $count == 4194304 ]]
dd if="$source" of="$scratch/state.ext4" bs=512 skip="$start" count="$count" conv=sparse status=none
cmp /output/state.ext4 "$scratch/state.ext4"
dumpe2fs -h "$scratch/state.ext4" | grep -E '^(Filesystem volume name|Block count|Free blocks|Block size):'
if ! resize2fs -P "$scratch/state.ext4"; then
    echo LIVE_STATE_MINIMUM_ESTIMATE_UNAVAILABLE
fi
if zerofree -n -v "$scratch/state.ext4" > "$scratch/state-free.txt" 2>&1; then
    audit=$(tr '\r' '\n' < "$scratch/state-free.txt" | awk '/^[0-9]+\/[0-9]+\/[0-9]+$/ {print}')
    echo "LIVE_STATE_NONZERO_FREE_BLOCK_AUDIT=$audit"
else
    echo LIVE_STATE_NONZERO_FREE_BLOCK_AUDIT_UNAVAILABLE
fi
rm "$scratch/state.ext4"
xorriso -osirrox on -indev "$source" \
    -extract /live/filesystem.squashfs "$scratch/base.squashfs" \
    -extract /live/zz-fishtank-demo.squashfs "$scratch/overlay.squashfs"
for image in "$scratch/base.squashfs" "$scratch/overlay.squashfs"; do
    stat -c 'LIVE_SQUASHFS_BYTES=%n %s' "$image"
    unsquashfs -s "$image"
done
rm "$scratch/"*.squashfs

cp --sparse=always "$source" "$scratch/$name.img"
bash /src/live/gut-tux-standard-zip.sh "$scratch/$name.img" "/output/$name.zip" "$candidate"
printf '%s  %s\n' "$expected_sha" "$candidate" | sha256sum -c -
