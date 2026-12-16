#!/bin/bash
# Builder-only, verified payload. Never touch the frozen release or owner prefix.
set -Eeuo pipefail
payload=$1
overlay=$2
release=$3
out=$4
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
(cd "$payload" && sha256sum -c SHA256SUMS)
# Only new graphics packages; no Wine/Mesa core upgrade. Inspect all dependencies
# in a merged disposable root, not against the builder's unrelated libraries.
dpkg --add-architecture i386
apt-get update -qq
mkdir -p "$work/debs" "$work/graphics"
(cd "$work/debs" && apt-get download libxcb-dri2-0:i386)
for deb in "$payload"/debs/libd3dadapter9-mesa_*.deb "$payload"/debs/mesa-vulkan-drivers_*.deb \
           "$payload"/debs/libvulkan1_*.deb "$work"/debs/*.deb; do
    dpkg-deb -x "$deb" "$work/graphics"
    dpkg-deb -f "$deb" Package Architecture Version
done
bash "$(dirname "$0")/release-packages.sh" overlay "$payload"/debs/*.deb "$work"/debs/*.deb
dpkg-deb -x "$payload"/debs/firmware-amd-graphics_*.deb "$work/firmware"
fw="$work/firmware/usr/lib/firmware"
test -d "$fw/amdgpu"
test -d "$fw/radeon"
mkdir -p "$work/graphics/usr/lib/firmware"
cp -a "$fw/amdgpu" "$fw/radeon" "$work/graphics/usr/lib/firmware/"
lib="$work/graphics/usr/local/lib/fishtank-squared/graphics"
mkdir -p "$lib"
cp -a "$payload/payload/." "$lib/"
bash "$(dirname "$0")/graphics-notices.sh" "$work/graphics" "$work/firmware"
# Avoid overlaying a real /lib directory over Debian's merged-/usr symlink.
test ! -e "$work/graphics/lib"
xorriso -osirrox on -indev "$release/live-image-amd64.hybrid.iso" -extract /live/filesystem.squashfs "$work/base.squashfs"
# Select the guest libraries, utilities and loader configuration explicitly.
# Keep the merged-/usr symlinks used by executable interpreters and the loader.
dpkg-query -W squashfs-tools
unsquashfs -no-progress -no-xattrs -processors 2 -d "$work/root" "$work/base.squashfs" \
    usr etc bin lib lib64 sbin > "$out/graphics-base-extract.txt"
test ! -e "$work/root/dev"
echo GRAPHICS_BASE_EXTRACTION_PASS
# Existing files shared by these additional packages must be byte-identical,
# not silently replace a version from the qualified base. Firmware is a new
# payload and can overlap existing names only if identical.
python3 - "$work/graphics" "$work/root" <<'PY'
from pathlib import Path
import sys, filecmp, os
new, base = map(Path,sys.argv[1:])
for f in new.rglob("*"):
    if f.is_dir() and not f.is_symlink(): continue
    dst=base/f.relative_to(new)
    if not os.path.lexists(dst): continue
    if f.is_symlink() and dst.is_symlink() and os.readlink(f)==os.readlink(dst): continue
    if f.is_file() and not f.is_symlink() and dst.is_file() and not dst.is_symlink() and filecmp.cmp(f,dst,shallow=False): continue
    raise SystemExit("GRAPHICS_BASE_COLLISION "+str(f.relative_to(new)))
print("GRAPHICS_BASE_COLLISIONS_PASS")
PY
cp -a "$work/graphics/." "$work/root/"
# Use the real guest's own 32-bit loader to verify closure, not ldd in the
# builder. No device access, no prefix, no execution of MA3.
for f in /usr/lib/i386-linux-gnu/d3d/d3dadapter9.so.1 /usr/lib/i386-linux-gnu/libvulkan_radeon.so \
         /usr/lib/i386-linux-gnu/libvulkan_intel.so /usr/lib/i386-linux-gnu/libvulkan_intel_hasvk.so \
         /usr/lib/i386-linux-gnu/libvulkan.so.1 \
         /usr/local/lib/fishtank-squared/graphics/nine/d3d9-nine.dll.so; do
    test -e "$work/root$f"
    chroot "$work/root" /usr/bin/ldd "$f" >> "$out/graphics-guest-dependencies.txt"
done
if grep -F "not found" "$out/graphics-guest-dependencies.txt"; then
    echo GRAPHICS_GUEST_DEPENDENCY_MISSING
    exit 1
fi
if [[ -x "$overlay/usr/local/lib/fishtank-squared/display-mask" ]]; then
    cp "$overlay/usr/local/lib/fishtank-squared/display-mask" "$work/root/display-mask"
    chroot "$work/root" /usr/bin/ldd /display-mask > "$out/display-mask-dependencies.txt"
    if grep -F "not found" "$out/display-mask-dependencies.txt"; then
        exit 1
    fi
    echo MASK_GUEST_DEPENDENCIES_PASS
fi
# Trixie ships shared manifests whose basename resolves through the
# process architecture's library search path. Verify each hardware ICD the
# renderer policy can select (RADV, ANV, HASVK). Lavapipe is never selected.
python3 - "$work/root/usr/share/vulkan/icd.d" <<'PY_ICD'
import json
import sys
from pathlib import Path

expected = {"radeon_icd.json": "libvulkan_radeon.so",
            "intel_icd.json": "libvulkan_intel.so",
            "intel_hasvk_icd.json": "libvulkan_intel_hasvk.so"}
for name, lib in expected.items():
    with open(Path(sys.argv[1]) / name) as manifest:
        if json.load(manifest)["ICD"]["library_path"] != lib:
            raise SystemExit("GRAPHICS_ICD_MANIFEST_UNEXPECTED " + name)
print("GRAPHICS_ICD_MANIFESTS_PASS")
PY_ICD
# Native DXVK FPS counter (Mesa overlay layer). Recorded, not required: without
# it the renderer reports FPS_SOURCE=UNAVAILABLE and calibration does not run.
if [[ -f "$work/root/usr/share/vulkan/explicit_layer.d/VkLayer_MESA_overlay.json" ]] &&
   [[ -e "$work/root/usr/lib/i386-linux-gnu/libVkLayer_MESA_overlay.so" ]]; then
    echo GRAPHICS_VK_OVERLAY_LAYER=PRESENT_I386 | tee "$out/graphics-vk-overlay.txt"
else
    echo GRAPHICS_VK_OVERLAY_LAYER=ABSENT | tee "$out/graphics-vk-overlay.txt"
fi
# Recorded only: GPU firmware already in the frozen base (NVIDIA Turing needs
# signed firmware for nouveau acceleration; GSP firmware for reclocking).
for fw in nvidia/tu102 nvidia/tu104 nvidia/tu116 nvidia/ga102 i915/glk_dmc_ver1_04.bin; do
    if compgen -G "$work/root/usr/lib/firmware/$fw*" > /dev/null; then echo "GRAPHICS_BASE_FIRMWARE_$fw=PRESENT"; else echo "GRAPHICS_BASE_FIRMWARE_$fw=ABSENT"; fi
done | tee "$out/graphics-base-firmware.txt"
dpkg-query --admindir="$work/root/var/lib/dpkg" -W -f='GRAPHICS_BASE_PACKAGE ${Package} ${Version}\n' 'firmware-*' 2>/dev/null | tee -a "$out/graphics-base-firmware.txt" || true
# Recorded only: X tools a render-size or frame check could use in the guest.
for tool in xwininfo xwd xdotool xprop import scrot python3; do
    if [[ -x "$work/root/usr/bin/$tool" ]]; then echo "GRAPHICS_GUEST_TOOL_$tool=PRESENT"; else echo "GRAPHICS_GUEST_TOOL_$tool=ABSENT"; fi
done | tee "$out/graphics-guest-tools.txt"
cp -a "$work/graphics/." "$overlay/"
echo GRAPHICS_GUEST_DEPENDENCIES_PASS
# Kernel may load AMDGPU before the live overlay is mounted. Append a separate
# gzip-compressed newc firmware archive to the unchanged original initramfs
# (Linux supports concatenated initramfs members). Include complete AMDGPU
# firmware so all declared Kabini firmware dependencies are present.
xorriso -osirrox on -indev "$release/live-image-amd64.hybrid.iso" -extract /live/initrd.img "$work/initrd.original"
# Verify actual path and contents; lsinitramfs supports original Debian initrd.
lsinitramfs "$work/initrd.original" > "$out/graphics-initrd-original.txt"
# Keep the original initramfs intact; include /usr/lib/firmware for merged usr.
mkdir -p "$work/early/usr/lib/firmware"
cp -a "$fw/amdgpu" "$work/early/usr/lib/firmware/"
(cd "$work/early" && find usr -print0 | cpio --null -o --format=newc --quiet | gzip -1) > "$work/firmware.cpio.gz"
cat "$work/initrd.original" "$work/firmware.cpio.gz" > "$out/graphics-initrd.img"
if [[ ${GUT_TUX_VERIFY_ORIGINAL_INITRD:-0} == 1 ]]; then
    cp "$work/initrd.original" "$out/graphics-initrd.original"
fi
test "$(stat -c %s "$out/graphics-initrd.img")" -gt "$(stat -c %s "$work/initrd.original")"
echo GRAPHICS_INITRD_FIRMWARE_APPENDED
