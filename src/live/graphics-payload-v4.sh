#!/bin/bash
# Run only in bounded Debian 13 container. No Wine execution, no host changes.
set -Eeuo pipefail
umask 022
out=$1; src=$2; release=$3
mkdir -p "$out/payload/nine" "$out/payload/dxvk" "$out/payload/dxvk-1.10.3" "$out/debs"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fLsS --retry 2 --max-time 120 https://github.com/iXit/wine-nine-standalone/releases/download/v0.10/gallium-nine-standalone-v0.10.tar.gz -o "$work/nine.tar.gz"
curl -fLsS --retry 2 --max-time 120 https://github.com/doitsujin/dxvk/releases/download/v2.6.2/dxvk-2.6.2.tar.gz -o "$work/dxvk.tar.gz"
# Legacy DXVK for Vulkan 1.1 hardware (Cherry Trail HASVK). Winetricks pin.
curl -fLsS --retry 2 --max-time 120 https://github.com/doitsujin/dxvk/releases/download/v1.10.3/dxvk-1.10.3.tar.gz -o "$work/dxvk1.tar.gz"
# Independent Winetricks pin for Nine, upstream release API digest for DXVK.
echo "42126d753b1e0f139a98b096982a864b29e4b63be25903036255d0493bdc8f8d  $work/nine.tar.gz" | sha256sum -c -
echo "17761876556afd55736cb895d184f5a1c55d43350f1b1e3b129f8d28706d7992  $work/dxvk.tar.gz" | sha256sum -c -
echo "8d1a3c912761b450c879f98478ae64f6f6639e40ce6848170a0f6b8596fd53c6  $work/dxvk1.tar.gz" | sha256sum -c -
tar -xOzf "$work/nine.tar.gz" gallium-nine-standalone/lib32/d3d9-nine.dll.so > "$out/payload/nine/d3d9-nine.dll.so"
tar -xOzf "$work/nine.tar.gz" gallium-nine-standalone/LICENSE > "$out/payload/nine/LICENSE"
tar -xOzf "$work/dxvk.tar.gz" dxvk-2.6.2/x32/d3d9.dll > "$out/payload/dxvk/d3d9.dll"
tar -xOzf "$work/dxvk1.tar.gz" dxvk-1.10.3/x32/d3d9.dll > "$out/payload/dxvk-1.10.3/d3d9.dll"
# Source-tag license, not included in upstream binary tarball.
install -m 644 "$src/graphics-dxvk-license-v4.txt" "$out/payload/dxvk/LICENSE"
install -m 644 "$src/graphics-dxvk-license-1.10.3.txt" "$out/payload/dxvk-1.10.3/LICENSE"
readelf -h "$out/payload/nine/d3d9-nine.dll.so" | grep -E "Class:.*ELF32"
i686-w64-mingw32-objdump -f "$out/payload/dxvk/d3d9.dll" | grep -F "file format pei-i386"
i686-w64-mingw32-objdump -p "$out/payload/dxvk/d3d9.dll" > "$out/dxvk-imports-exports.txt"
grep -F Direct3DCreate9 "$out/dxvk-imports-exports.txt"
i686-w64-mingw32-objdump -f "$out/payload/dxvk-1.10.3/d3d9.dll" | grep -F "file format pei-i386"
i686-w64-mingw32-objdump -p "$out/payload/dxvk-1.10.3/d3d9.dll" > "$out/dxvk1-imports-exports.txt"
grep -F Direct3DCreate9 "$out/dxvk1-imports-exports.txt"
i686-w64-mingw32-gcc -Wall -Wextra -Werror -O2 "$src/graphics-probe-v4.c" -o "$out/payload/graphics-probe.exe" -ld3d9 -luser32
i686-w64-mingw32-objdump -p "$out/payload/graphics-probe.exe" > "$out/probe-imports.txt"
grep -iF "DLL Name: d3d9.dll" "$out/probe-imports.txt"
echo GRAPHICS_PROBE_COMPILED
dpkg --add-architecture i386
sed -i "s/^Components: main$/Components: main non-free-firmware/" /etc/apt/sources.list.d/debian.sources
apt-get update -qq
(
  cd "$out/debs"
  apt-get download "libd3dadapter9-mesa:i386=25.0.7-2+deb13u1" \
    "mesa-vulkan-drivers:i386=25.0.7-2+deb13u1" \
    "mesa-vulkan-drivers:amd64=25.0.7-2+deb13u1" \
    libvulkan1:i386 libvulkan1:amd64 firmware-amd-graphics
)
for f in "$out"/debs/*.deb; do
  printf "PACKAGE "
  dpkg-deb -f "$f" Package Architecture Version
done
(cd "$release" && sha256sum -c SHA256SUMS)
xorriso -osirrox on -indev "$release/live-image-amd64.hybrid.iso" -extract /live/filesystem.squashfs "$work/base.squashfs"
unsquashfs -l "$work/base.squashfs" > "$work/base-files.txt"
grep -E '/(amdgpu|radeon)\.ko(\.[a-z0-9]+)?$' "$work/base-files.txt" | tee "$out/kernel-modules.txt"
grep -Eq '/amdgpu\.ko(\.[a-z0-9]+)?$' "$out/kernel-modules.txt"
xorriso -osirrox on -indev "$release/live-image-amd64.hybrid.iso" -extract /boot/grub/grub.cfg "$out/grub.original.cfg"
dpkg-deb -c "$out"/debs/firmware-amd-graphics_*.deb > "$work/firmware-list.txt"
grep -E '/amdgpu/(kabini|mullins)_' "$work/firmware-list.txt" > "$out/amdgpu-firmware.txt"
test -s "$out/amdgpu-firmware.txt"
for f in "$out"/debs/*.deb; do
  printf "%s " "$(basename "$f")"
  dpkg-deb -f "$f" Depends || true
done > "$out/package-dependencies.txt"
readelf -d "$out/payload/nine/d3d9-nine.dll.so" > "$out/nine-needed.txt"
(cd "$out" && find payload debs -type f -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
echo GRAPHICS_PAYLOAD_STATIC_PASS
