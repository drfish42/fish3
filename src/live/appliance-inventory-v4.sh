#!/bin/bash
# Read-only inventory of the exact frozen image used for candidate assembly.
set -Eeuo pipefail
iso=$1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
xorriso -osirrox on -indev "$iso" \
    -extract /boot/grub/efi.img "$work/efi.img" \
    -extract /live/filesystem.squashfs "$work/guest.squashfs" \
    -extract /live/initrd.img "$work/initrd.img"
for file in efi.img guest.squashfs initrd.img; do
    printf 'BASE_BYTES %s %s\n' "$file" "$(stat -c %s "$work/$file")"
done
for app in bootx64.efi bootia32.efi; do
    if mdir -i "$work/efi.img" "::/EFI/BOOT/$app" >/dev/null 2>&1; then
        echo "BASE_EFI_PRESENT $app"
    else
        echo "BASE_EFI_ABSENT $app"
    fi
done
unsquashfs -l "$work/guest.squashfs" > "$work/files"
for driver in crocus iris radeonsi nouveau; do
    for arch in x86_64-linux-gnu i386-linux-gnu; do
        if grep -Fqx "squashfs-root/usr/lib/$arch/dri/${driver}_dri.so" "$work/files"; then
            echo "BASE_MESA_PRESENT $arch $driver"
        else
            echo "BASE_MESA_ABSENT $arch $driver"
        fi
    done
done
for driver in i915 radeon amdgpu nouveau; do
    if grep -Eq "/$driver\.ko(\.[a-z0-9]+)?$" "$work/files"; then
        echo "BASE_MODULE_PRESENT $driver"
    else
        echo "BASE_MODULE_ABSENT $driver"
    fi
done
for vendor in intel i915 amdgpu radeon nvidia nouveau; do
    count=$(awk -v prefix="squashfs-root/usr/lib/firmware/$vendor/" 'index($0,prefix)==1 {n++} END{print n+0}' "$work/files")
    echo "BASE_FIRMWARE_ENTRIES $vendor $count"
done
