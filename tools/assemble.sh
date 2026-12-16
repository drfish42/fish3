#!/bin/bash
# Assembly only in an isolated disposable builder. Never label outputs as qualified.
set -Eeuo pipefail
[[ $# == 2 && $1 =~ ^(live|installer)$ && $2 =~ ^[a-f0-9]{12}$ ]] || exit 64
[[ -f /.dockerenv && $EUID == 0 && -d /src && -d /output ]] || exit 65
[[ -z $(find /output -mindepth 1 -print -quit) ]] || exit 66
SHORT=$2
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
check_input() {
    [[ $1 =~ ^[a-f0-9]{64}$ && -f $2 && ! -L $2 ]]
    printf '%s  %s\n' "$1" "$2" | sha256sum -c -
}
check_input "${ISO_SHA256:?}" /release/live-image-amd64.hybrid.iso
check_input "${GRAPHICS_SHA256:?}" /graphics/SHA256SUMS
(cd /graphics && sha256sum -c SHA256SUMS)
# Only the output of graphics-payload-v4.sh belongs here.
if [[ -n $(find /graphics -type l -print -quit) ]]; then exit 67; fi
if find /graphics -type f \( -iname '*.scr' -o -iname 'ma3*' -o -iname 'MarineAquarium*' -o -iname 'license.txt' ! -path '*/payload/*' \) -print -quit | grep -q .; then exit 67; fi
if [[ $1 == installer ]]; then
    check_input "${LIVE_SHA256:?}" /input/live.img
    export INSTALL_SOURCE_SHA=$LIVE_SHA256 INSTALL_ONLY=1 GUT_TUX_INSTALLER=1 INSTALL_DISTRIBUTION=0
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends gdisk e2fsprogs dosfstools mtools grub-common grub2-common grub-efi-amd64-bin grub-efi-ia32-bin xorriso squashfs-tools python3 initramfs-tools-core cpio gzip zstd ovmf ovmf-ia32 qemu-system-x86 tesseract-ocr xz-utils imagemagick python3.13-tk fonts-dejavu-core syslinux-common shim-signed grub-efi-amd64-signed zip unzip time
    bash /src/installer/build-install-media.sh /input/live.img /release/live-image-amd64.hybrid.iso "/output/fish3-installer-$SHORT.img"
    bash /src/live/gut-tux-standard-zip.sh "/output/fish3-installer-$SHORT.img" "/output/fish3-installer-$SHORT.zip" /output/roundtrip.img
    echo INSTALLER_ASSEMBLY_ONLY
    exit 0
fi
blank=/input/wine-prepared.ext4
check_input "${STATE_SHA256:?}" "$blank"
apt-get update -qq
apt-get install -y -qq --no-install-recommends qemu-system-x86 ovmf python3 e2fsprogs xorriso gcc-mingw-w64-i686 squashfs-tools dosfstools mtools grub-common grub2-common grub-efi-ia32-bin ovmf-ia32 initramfs-tools-core cpio gzip zstd gcc libc6-dev libx11-dev libxext-dev libpng-dev fonts-dejavu-core syslinux-common python3.13-tk
python3 /src/live/gut-tux-base.py /release/live-image-amd64.hybrid.iso /output/gut-tux-base.squashfs
i686-w64-mingw32-gcc -Wall -Wextra -Werror -O2 /src/live/registration-key-v4.c -o /output/reg-key-v4.exe -luser32
i686-w64-mingw32-gcc -Wall -Wextra -Werror -O2 /src/live/registration-file-demo.c -o /output/demo.exe
i686-w64-mingw32-gcc -Wall -Wextra -Werror -O2 /src/live/preference-registry-v4.c -o /output/preference-registry-v4.exe -ladvapi32
cp --sparse=always "$blank" /output/state.ext4
state=/home/aquarium/.local/share/fishtank-squared
debugfs -R "cat $state/wine-prepared.txt" /output/state.ext4 > /output/prepared-marker.txt
grep -qx FISHTANK_WINE_PREPARED_V1 /output/prepared-marker.txt
for file in ma3.exe install-transaction.txt native-installer-completed.txt license.txt prefix/drive_c/windows/{system32,syswow64}/MarineAquarium3.scr; do
    debugfs -R "stat $state/$file" /output/state.ext4 2>&1 | grep -F 'File not found'
done
candidate=/output/pending-unqualified-v4-$SHORT.img
apt-get install -y -qq --no-install-recommends zerofree
bash /src/live/gut-tux-clean-state.sh "$blank" /output/state.ext4
# Live overlay module; the separately verified base is mapped at assembly.
lib=/output/overlay/usr/local/lib/fishtank-squared
mkdir -p "$lib"
install -m 755 /output/reg-key-v4.exe "$lib/reg-key-v4.exe"
install -m 755 /output/demo.exe "$lib/demo.exe"
gcc -Wall -Wextra -Werror -O2 /src/overlay/mask.c -o "$lib/display-mask" -lX11 -lXext -lpng
touch "$lib/distribution-setup"
# V4 LIFECYCLE HOOK: native session, mode selected by persistent intent.
install -m 755 /src/live/session-v4-commercial-entry.sh "$lib/session.sh"
install -m 755 /src/live/provision-v4-preview.sh "$lib/provision-v4-preview.sh"
install -m 755 /output/preference-registry-v4.exe "$lib/preference-registry-v4.exe"
for f in session-supervisor-v4.py session-lifecycle-v4.py preferences-v4.py registration-intent-v4.py preference-wine-v4.py preference-transaction-v4.py session-commercial-v4.py registration-transport-v4.py registration-attempt-v4.py registration-report-v4.py clock-wizard-v4.py clock-screen-v4.py clock-apply-v4.py performance-v4.py graphics-v4.py graphics-policy-v4.py calibration-v4.py appliance-extras-v4.py appliance-settings-v4.py boot-timing-v4.py; do
  install -m 644 "/src/live/$f" "$lib/$f"
done
install -m 644 /src/live/graphics-policy-v4.json "$lib/graphics-policy-v4.json"
# The V3.2 base package list has no explicit python3. Use the base copy if present;
# otherwise add Debian trixie python3 minimal + stdlib packages to the overlay.
xorriso -osirrox on -indev /release/live-image-amd64.hybrid.iso -extract /live/filesystem.squashfs /output/base.squashfs
unsquashfs -l /output/base.squashfs > /output/base-files.txt
rm -f /output/base.squashfs
for so in usr/bin/python3 usr/lib/x86_64-linux-gnu/libexpat.so.1 usr/lib/x86_64-linux-gnu/libz.so.1; do
  if grep -qx "squashfs-root/$so" /output/base-files.txt; then echo "BASE_HAS $so"; else echo "BASE_LACKS $so"; fi
done | tee /output/base-python.txt
if grep -qx "BASE_LACKS usr/bin/python3" /output/base-python.txt; then
  mkdir -p /output/debs && chmod 777 /output/debs
  (cd /output/debs && apt-get download -qq python3-minimal python3.13-minimal libpython3.13-minimal libpython3.13-stdlib)
  bash /src/live/release-packages.sh overlay /output/debs/*.deb
  for deb in /output/debs/*.deb; do dpkg-deb -x "$deb" /output/overlay; echo "OVERLAY_ADDED $(basename "$deb")"; done | tee -a /output/base-python.txt
  test -e /output/overlay/usr/bin/python3
  rm -rf /output/debs
fi
# time_zone needs zoneinfo in the guest; add Debian tzdata files to the overlay if the base lacks them.
if grep -qx "squashfs-root/usr/share/zoneinfo/America/New_York" /output/base-files.txt; then echo BASE_HAS_ZONEINFO; else
  mkdir -p /output/debs && chmod 777 /output/debs
  (cd /output/debs && apt-get download -qq tzdata)
  bash /src/live/release-packages.sh overlay /output/debs/*.deb
  dpkg-deb -x /output/debs/tzdata_*.deb /output/overlay
  test -f /output/overlay/usr/share/zoneinfo/America/New_York
  rm -rf /output/debs
  echo OVERLAY_ADDED_ZONEINFO
fi
# Boot clock wizard (owner 2026-11-27): hwclock is in util-linux-extra on trixie; overlay it if the base lacks it.
if grep -Eqx "squashfs-root/(usr/)?sbin/hwclock" /output/base-files.txt; then echo BASE_HAS_HWCLOCK; else
  mkdir -p /output/debs && chmod 777 /output/debs
  if (cd /output/debs && apt-get download -qq util-linux-extra); then
    bash /src/live/release-packages.sh overlay /output/debs/*.deb
    dpkg-deb -x /output/debs/util-linux-extra_*.deb /output/hwclock-x
    install -D -m 755 /output/hwclock-x/usr/sbin/hwclock /output/overlay/usr/sbin/hwclock
    rm -rf /output/hwclock-x
    echo OVERLAY_ADDED_HWCLOCK
  else echo HWCLOCK_UNAVAILABLE_RTC_NOT_WRITTEN; fi
  rm -rf /output/debs
fi
# Graphics Lab: verified immutable staged payload and guest dependency closure.
GUT_TUX_VERIFY_ORIGINAL_INITRD=1 bash /src/live/graphics-overlay-v4.sh /graphics /output/overlay /release /output
test ! -e /output/overlay/lib
install -m 755 /src/live/provision-demo.sh "$lib/provision-demo.sh"
install -m 755 /src/live/mount-config.sh "$lib/mount-config.sh"
install -m 755 /src/live/export-config-log-v4-commercial.sh "$lib/export-config-log.sh"
bash /src/live/gut-tux-offline.sh /output/overlay
units=/output/overlay/etc/systemd/system
mkdir -p "$units/getty@tty1.service.d" "$units/multi-user.target.wants"
printf "[Unit]\nAfter=local-fs.target\nRequiresMountsFor=/home/aquarium/.local/share/fishtank-squared\nBefore=getty@tty1.service\n[Service]\nType=oneshot\nExecStart=/usr/local/lib/fishtank-squared/mount-config.sh\nTimeoutStartSec=40\nRemainAfterExit=yes\nExecStop=/usr/local/lib/fishtank-squared/export-config-log.sh\nTimeoutStopSec=30\n" > "$units/fishtank-config.service"
printf "[Unit]\nWants=fishtank-config.service\nAfter=fishtank-config.service\n" > "$units/getty@tty1.service.d/90-fishtank-config.conf"
# No After=fishtank-config.service on the .path unit: a path unit is implicitly
# Before=paths.target (< basic.target < fishtank-config.service), so that line made an
# ordering cycle that systemd breaks by deleting a random job, sometimes
# fishtank-config.service itself (run 45892123686 attempt 1: CONFIG_SERVICE_STATUS_ABSENT).
# The triggered fishtank-export-now.service keeps After=fishtank-config.service.
printf "[Unit]\nRequiresMountsFor=/home/aquarium/.local/share/fishtank-squared\n[Path]\nPathChanged=/home/aquarium/.local/share/fishtank-squared/export-request.txt\nUnit=fishtank-export-now.service\n" > "$units/fishtank-export-now.path"
printf "[Unit]\nAfter=fishtank-config.service\nRequiresMountsFor=/home/aquarium/.local/share/fishtank-squared\n[Service]\nType=oneshot\nExecStart=/usr/local/lib/fishtank-squared/export-config-log.sh immediate\nTimeoutStartSec=30\n" > "$units/fishtank-export-now.service"
printf "[Unit]\nWants=fishtank-export-now.path\nAfter=fishtank-export-now.path\n" > "$units/getty@tty1.service.d/91-fishtank-export.conf"
ln -s ../fishtank-config.service "$units/multi-user.target.wants/fishtank-config.service"
# FishCube boot notice on the text console, as early as the console exists (owner, Dec 2026).
install -m 755 /src/live/boot-notice.sh "$lib/boot-notice.sh"
mkdir -p "$units/sysinit.target.wants"
printf "[Unit]\nDescription=FishCube boot notice\nDefaultDependencies=no\nAfter=systemd-vconsole-setup.service\nBefore=sysinit.target\n[Service]\nType=oneshot\nExecStart=/bin/sh /usr/local/lib/fishtank-squared/boot-notice.sh\n" > "$units/fish3-boot-notice.service"
ln -s ../fish3-boot-notice.service "$units/sysinit.target.wants/fish3-boot-notice.service"
ln -s ../fishtank-export-now.path "$units/multi-user.target.wants/fishtank-export-now.path"
# Volatile request directory. Only aquarium can signal these two fixed actions.
# live-config creates aquarium after early tmpfiles processing.
# Only these two watchers start late. The implicit Before=paths.target
# cycles through basic.target and fish3-power.service. Keep sysinit
# and shutdown dependencies explicit, and wait for the private directory.
printf "[Unit]\nAfter=live-config.service\n[Service]\nType=oneshot\nUser=aquarium\nRuntimeDirectory=fish3-power\nRuntimeDirectoryMode=0700\nRemainAfterExit=yes\nExecStart=/usr/bin/true\n" > "$units/fish3-power.service"
for action in poweroff reboot; do
  printf "[Unit]\nDefaultDependencies=no\nRequires=sysinit.target fish3-power.service\nAfter=sysinit.target fish3-power.service\nBefore=shutdown.target\nConflicts=shutdown.target\n[Path]\nPathChanged=/run/fish3-power/$action\n" > "$units/fish3-$action.path"
  printf "[Service]\nType=oneshot\nExecStart=/usr/bin/systemctl --no-block $action\n" > "$units/fish3-$action.service"
  ln -s "../fish3-$action.path" "$units/multi-user.target.wants/fish3-$action.path"
done
# Clock wizard root side: one fixed-format request file, fixed commands (clock-apply-v4.py).
printf "[Unit]\nRequiresMountsFor=/home/aquarium/.local/share/fishtank-squared\n[Path]\nPathChanged=/home/aquarium/.local/share/fishtank-squared/clock-request.txt\nUnit=fishtank-clock.service\n" > "$units/fishtank-clock.path"
printf "[Unit]\nRequiresMountsFor=/home/aquarium/.local/share/fishtank-squared\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 -I /usr/local/lib/fishtank-squared/clock-apply-v4.py\nTimeoutStartSec=40\n" > "$units/fishtank-clock.service"
printf "[Unit]\nWants=fishtank-clock.path\nAfter=fishtank-clock.path\n" > "$units/getty@tty1.service.d/92-fishtank-clock.conf"
ln -s ../fishtank-clock.path "$units/multi-user.target.wants/fishtank-clock.path"
test ! -e "$lib/license.txt"
install -D -m 644 /tools/FISH3-NOTICE.txt /output/overlay/usr/share/doc/fish3/FISH3-NOTICE.txt
# Tk for the Fish³ clock screens and Settings (owner, Dec 2026: Settings on Live too).
bash /src/live/release-packages.sh live-builder
bash /src/installer/tk-closure.sh /output/overlay
bash /src/live/build-library-cache.sh /output/gut-tux-base.squashfs /output/overlay
mksquashfs /output/overlay /output/guest.squashfs -noappend -all-root -processors 2 -mem 128M -comp xz
bash /src/installer/reuse-base-firmware.sh /output/gut-tux-base.squashfs /output/guest.squashfs

bash /src/installer/make-distribution-config.sh /output/config.fat live
xorriso -osirrox on -indev /release/live-image-amd64.hybrid.iso -extract /boot/grub/grub.cfg /output/grub.original.cfg
# Fish³ Live boot menu (Dec 2026): Start / Safe mode / Power off, themed, same on BIOS.
mapfile -t fish3_fonts < <(bash /src/installer/fish3-grub-theme.sh /output/fish3-theme /src/installer/fish3-theme/title-live.png)
python3 /src/live/graphics-grub-v4.py /output/grub.original.cfg /output/grub.cfg /output/fish3-theme/theme.txt /output/isolinux.cfg "${fish3_fonts[@]}"
grub-script-check /output/grub.cfg
echo GRAPHICS_GRUB_SYNTAX_PASS
live_menu_map=(-map /output/fish3-theme /boot/grub/fish3)
if xorriso -indev /release/live-image-amd64.hybrid.iso -find /isolinux -name isolinux.cfg 2>/dev/null | grep -c isolinux.cfg >/dev/null; then
  # Evidence for the BIOS menu: the stock isolinux args from the ISO next to ours, and the
  # Verify the BIOS menu modules.
  xorriso -osirrox on -indev /release/live-image-amd64.hybrid.iso -extract /isolinux /output/isolinux.original 2>/dev/null || true
  grep -ih "^[[:space:]]*append" /output/isolinux.original/*.cfg 2>/dev/null | sed "s/^/ISOLINUX_ORIGINAL /" || true
  grep -i "^[[:space:]]*append" /output/isolinux.cfg | sed "s/^/ISOLINUX_FISH3 /"
  for module in vesamenu.c32 libcom32.c32 libutil.c32 ldlinux.c32; do
    test -f "/output/isolinux.original/$module" || { echo "FISH3_BIOS_MENU_MODULE_MISSING $module"; exit 1; }
  done
  if grep -qF "\$" /output/isolinux.cfg; then echo FISH3_BIOS_MENU_GRUB_TOKEN; exit 1; fi
  live_menu_map+=(-map /output/isolinux.cfg /isolinux/isolinux.cfg)
  test -f /usr/lib/syslinux/modules/bios/poweroff.c32 && live_menu_map+=(-map /usr/lib/syslinux/modules/bios/poweroff.c32 /isolinux/poweroff.c32)
  echo FISH3_LIVE_BIOS_MENU_MAPPED
fi
bash /src/live/dual-efi-esp-v4.sh /release/live-image-amd64.hybrid.iso /output "$SHORT"
xorriso -abort_on FAILURE -indev /release/live-image-amd64.hybrid.iso -outdev "$candidate" -boot_image any replay -map /output/gut-tux-base.squashfs /live/filesystem.squashfs -map /output/dual.esp /boot/grub/efi.img -map "/output/FTISO-$SHORT.TAG" "/FTISO-$SHORT.TAG" -map /output/grub.cfg /boot/grub/grub.cfg "${live_menu_map[@]}" -map /output/guest.squashfs /live/zz-fishtank-demo.squashfs -append_partition 3 0x83 /output/state.ext4 -append_partition 4 0x0c /output/config.fat -commit -end
  apt-get install -y -qq --no-install-recommends zip unzip time
  original="/output/fish3-live-$SHORT.img"
  mv "$candidate" "$original"
  bash /src/live/gut-tux-standard-zip.sh "$original" "/output/fish3-live-$SHORT.zip" "$candidate"
  bash /src/live/release-layer-audit.sh "$candidate" /output
# Preserve both original initrd names. The normal and safe menus
# use the original versioned initrd on EFI and BIOS; installed
# media adds its early AMD firmware when packaging its release.
xorriso -osirrox on -indev "$candidate" -extract /live/initrd.img /output/boot-initrd.verified
cmp /output/graphics-initrd.original /output/boot-initrd.verified
mapfile -t initrd_paths < <(awk "/^[[:space:]]*initrd(efi)?[[:space:]]/ {print \$2}" /output/grub.cfg | sort -u)
test "${#initrd_paths[@]}" -eq 1
[[ ${initrd_paths[0]} == /live/initrd.img-* ]]
xorriso -osirrox on -indev "$candidate" -extract "${initrd_paths[0]}" /output/versioned-initrd.verified
cmp /output/boot-initrd.verified /output/versioned-initrd.verified
rm /output/{boot-initrd,versioned-initrd}.verified
echo GUT_TUX_LIVE_ORIGINAL_INITRD_PASS
xorriso -osirrox on -indev "$candidate" -extract /boot/grub/grub.cfg /output/grub.verified.cfg
cmp /output/grub.cfg /output/grub.verified.cfg
xorriso -indev "$candidate" -find / -name "fishtank-install" -exec lsdl -- \
  -find /live -name "*installer*.squashfs" -exec lsdl -- > /output/live-installer-paths.txt
test ! -s /output/live-installer-paths.txt
if grep -Eq "fishtank[.]action=(install|upgrade)" /output/grub.verified.cfg /output/isolinux.cfg; then
  echo GUT_TUX_LIVE_INSTALLATION_ENTRY_UNEXPECTED
  exit 1
fi
echo GUT_TUX_LIVE_APPLIANCE_INSTALLER_ABSENT
xorriso -indev "$candidate" -report_system_area plain 2>&1 | tee /output/layout.txt
read -r start count < <(awk "/GPT start and size/ && \$6==3 {print \$7,\$8}" /output/layout.txt)
test "$count" = 4194304
read -r espstart espcount < <(awk "/GPT start and size/ && \$6==2 {print \$7,\$8}" /output/layout.txt)
test "$espcount" = 131072
dd if="$candidate" of=/output/esp.verified.fat bs=512 skip="$espstart" count="$espcount" status=none
cmp /output/dual.esp /output/esp.verified.fat
echo V4_DUAL_EFI_ASSEMBLED_PASS
read -r fatstart fatcount < <(awk "/GPT start and size/ && \$6==4 {print \$7,\$8}" /output/layout.txt)
test "$fatcount" = 262144
test "$fatstart" -ge "$((start+count))"
dd if="$candidate" of=/output/config.before.fat bs=512 skip="$fatstart" count="$fatcount" status=none
cmp /output/config.fat /output/config.before.fat
echo CANDIDATE_LAYOUT_PASS
(cd /output && sha256sum "$(basename "$candidate")" > candidate.sha256)
echo LIVE_ASSEMBLY_ONLY
