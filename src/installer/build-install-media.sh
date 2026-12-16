#!/bin/bash
# Replicate the qualified Live USB and append an explicitly selected installer.
set -Eeuo pipefail
source_image=$1
frozen=$2
output=$3
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
test ! -e "$output"
output=$(realpath -m "$output")

INSTALL_SIGNED_BOOT=${INSTALL_ONLY:-0} INSTALL_PACKAGE_ONLY=1 bash /src/installer/test-installed-appliance.sh "$source_image" "$work/installed" "$frozen"
if [[ ${INSTALL_ONLY:-0} == 1 ]]; then bash /src/installer/size-inventory.sh "$work/installed" || true; fi
cd "$work"
# Clone the source's original persistence and configuration filesystems.
# Compact Installer maps can reference partition 3. Partition 4 is editable.
xorriso -indev "$source_image" -report_system_area plain > live-usb-layout.txt
for number in 3 4; do
    read -r start count < <(awk -v part="$number" '/GPT start and size/ && $6==part {print $7,$8}' live-usb-layout.txt)
    [[ $start =~ ^[0-9]+$ && $count =~ ^[0-9]+$ ]]
    if [[ $number == 4 && ( ${INSTALL_DISTRIBUTION:-0} == 1 || ${GUT_TUX_INSTALLER:-0} == 1 ) ]]; then
        bash /src/installer/make-distribution-config.sh live-partition-4
        continue
    fi
    dd if="$source_image" of="live-partition-$number" bs=512 skip="$start" count="$count" conv=sparse status=none
done
mkdir bundle
shared_release=()
state_partition=live-partition-3
if [[ ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    test "${INSTALL_ONLY:-0}" = 1
    test "${INSTALL_DISTRIBUTION:-0}" = 0
    python3 /src/installer/build-compact-payload.py installed bundle live-partition-3
    mkdir state-source
    ln live-partition-3 state-source/state.ext4
    state_partition=live-state.squashfs
    mksquashfs state-source "$state_partition" -noappend -all-root -processors 2 \
        -mem 512M -comp xz -b 524288 -no-progress
    for name in vmlinuz filesystem.squashfs zz-fishtank-demo.squashfs; do
        shared_release+=(-clone "/live/$name" "/fishtank-install/release/$name")
    done
else
    for name in install-package.json esp.fat os.ext4 state.ext4 config.fat; do
        ln "installed/$name" "bundle/$name"
    done
fi
mkdir -p overlay/usr/local/lib/fishtank-installer overlay/etc/systemd/system     overlay/usr/lib/systemd/system-generators
console=overlay/usr/local/lib/fishtank-installer
for module in compact_payload initial_config install_config install_console install_package installation installed_grub layout offline_upgrade partitioned_disk prepared_disk releases review source target_policy topology upgrade_console; do
    install -m 644 "/src/installer/$module.py" "$console/"
done
install -m 644 /src/live/preferences-v4.py "$console/deployment_preferences.py"
install -m 644 installed/install-package.sha256 "$console/"
install -m 755 /src/installer/fishtank-install-generator overlay/usr/lib/systemd/system-generators/
install -m 644 /src/installer/fishtank-install.service overlay/etc/systemd/system/
install -m 644 /src/installer/fishtank-upgrade.service overlay/etc/systemd/system/
# The ordinary config service exports logs on shutdown by remounting the
# source FAT read-write. Maintenance modes must never start that service.
mkdir -p overlay/etc/systemd/system/fishtank-config.service.d
cat > overlay/etc/systemd/system/fishtank-config.service.d/90-maintenance.conf <<'UNIT'
[Unit]
ConditionKernelCommandLine=!fishtank.action=install
ConditionKernelCommandLine=!fishtank.action=upgrade
UNIT
install -D -m 755 /usr/sbin/sgdisk overlay/usr/sbin/sgdisk
install -D -m 755 /usr/bin/mcopy overlay/usr/bin/mcopy
unsquashfs -l installed/os/active/filesystem.squashfs > frozen-files.txt
while read -r dependency; do
    [[ $dependency == /lib/* || $dependency == /usr/lib/* ]] || continue
    path=${dependency#/usr}
    if ! grep -Fxq "squashfs-root/usr$path" frozen-files.txt; then
        install -D -m 644 "$dependency" "overlay/usr$path"
    fi
done < <(ldd /usr/sbin/sgdisk /usr/bin/mcopy | awk '{print ($2=="=>" ? $3 : $1)}' | sort -u)
if [[ ${INSTALL_ONLY:-0} == 1 ]]; then
    # Fish³ graphical installer: Tk front end over the same verified engine,
    # launched by a drop-in; the text console stays as the fallback.
    for module in install_gui install_checks; do
        install -m 644 "/src/installer/$module.py" "$console/"
    done
    install -m 755 /src/installer/install-gui-launch.sh "$console/"
    install -m 644 /src/installer/fish3-theme/fish3-logo.png "$console/"
    mkdir -p overlay/etc/systemd/system/fishtank-install.service.d
    printf '[Service]\nExecStart=\nExecStart=/usr/local/lib/fishtank-installer/install-gui-launch.sh\n' \
        > overlay/etc/systemd/system/fishtank-install.service.d/90-fish3-gui.conf
    bash /src/installer/prototype-overlay.sh overlay
    for file in /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf; do
        test -f "$file" && install -D -m 644 "$file" "overlay$file"
    done
    bash /src/live/release-packages.sh installer-builder
    echo INSTALL_ONLY_GUI_OVERLAY_READY
fi
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 ]]; then
    bash /src/installer/prototype-overlay.sh overlay
    lib=overlay/usr/local/lib/fishtank-squared
    # Owner-supplied MA3 setup screens (license window, progress, setup notices).
    touch "$lib/distribution-setup"
    install -m 755 /src/live/session-v4-commercial-entry.sh "$lib/session.sh"
    install -m 755 /src/live/provision-v4-preview.sh "$lib/"
    install -m 644 /src/live/session-supervisor-v4.py "$lib/"
fi
mksquashfs overlay live-install.squashfs -noappend -all-root -processors 2 -comp xz -no-progress

xorriso -osirrox on -indev "$source_image" -extract /boot/grub/grub.cfg original.cfg
theme_map=()
if [[ ${INSTALL_ONLY:-0} == 1 ]]; then
    mapfile -t fonts < <(bash /src/installer/fish3-grub-theme.sh fish3-theme /src/installer/fish3-theme/title-installer.png)
    printf 'INSTALL_ONLY_GRUB_FONT %s\n' "${fonts[@]}"
    python3 /src/installer/live_install_grub.py --installer-only original.cfg install.cfg fish3-theme/theme.txt "${fonts[@]}"
    theme_map=(-map fish3-theme /boot/grub/fish3)
    ls -l fish3-theme | sed 's/^/INSTALL_ONLY_THEME_FILE /'
    sed -n '1,16p' install.cfg | sed 's/^/INSTALL_ONLY_GRUB_CFG /'
    # BIOS boots never install (the installed layout is UEFI only): replace the
    # Live isolinux menu with a short notice and power off / restart.
    listing=$(xorriso -indev "$source_image" -find /isolinux -name isolinux.cfg 2>/dev/null || true)
    if [[ $listing == *isolinux.cfg* ]]; then
        mods=/usr/lib/syslinux/modules/bios
        cat > isolinux.cfg <<'BIOS'
# Fish³ installer: the installed aquarium needs a UEFI computer.
UI vesamenu.c32
PROMPT 0
TIMEOUT 0
MENU TITLE Fish3 Installer
MENU COLOR screen 37;40 #ffede6d6 #ff0e1a2b std
MENU COLOR border 30;40 #ff3a4a5f #ff0e1a2b std
MENU COLOR title 1;37;40 #ffc9a45c #ff0e1a2b std
MENU COLOR sel 7;37;40 #ff0e1a2b #ffc9a45c all
MENU COLOR unsel 37;40 #ffede6d6 #ff0e1a2b std
MENU COLOR help 37;40 #ffa9b4c2 #ff0e1a2b std
LABEL uefi
  MENU LABEL Restart (choose the UEFI entry for this USB)
  TEXT HELP
  This computer started the USB in legacy BIOS mode. Fish3 installs only
  on UEFI computers. Restart, open the boot menu and pick "UEFI: <USB>".
  ENDTEXT
  COM32 reboot.c32
LABEL off
  MENU LABEL Power off
  COM32 poweroff.c32
BIOS
        theme_map+=(-map isolinux.cfg /isolinux/isolinux.cfg)
        for module in reboot.c32 poweroff.c32; do
            if [[ -f $mods/$module ]]; then theme_map+=(-map "$mods/$module" "/isolinux/$module"); fi
        done
        echo INSTALL_ONLY_BIOS_NOTICE_MAPPED
    fi
else
    python3 /src/installer/live_install_grub.py original.cfg install.cfg
fi
grub-script-check install.cfg
if [[ ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    grep -Eq '^[[:space:]]*linux(efi)?[[:space:]].*[[:space:]]nopersistence[[:space:]]+fishtank[.]action=install([[:space:]]|$)' install.cfg
fi
# Installer only. Both boot names and the installation payload can use
# the same verified archive, including its early AMD firmware member.
if [[ ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    mapfile -t names < <(awk '/^[[:space:]]*initrd(efi)?[[:space:]]/ {print $2}' install.cfg | sort -u)
    [[ ${#names[@]} == 1 && ${names[0]} =~ ^/live/initrd[.]img-[a-zA-Z0-9.+_-]+$ ]]
    boot_names=(/live/initrd.img "${names[0]}")
    xorriso -osirrox on -indev "$source_image" -extract /live/initrd.img boot-prefix
    test -s boot-prefix
    prefix_bytes=$(stat -c %s boot-prefix)
    test "$(stat -c %s bundle/release/initrd.img)" -gt "$prefix_bytes"
    cmp -n "$prefix_bytes" boot-prefix bundle/release/initrd.img
    tail -c "+$((prefix_bytes+1))" bundle/release/initrd.img | gzip -t
    shared_release+=(-rm "${boot_names[@]}" --)
    for path in "${boot_names[@]}"; do
        shared_release+=(-clone /fishtank-install/release/initrd.img "$path")
    done
fi
graphics_overlay=()
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 ]]; then
    graphics_overlay=(-map installed/os/active/zz-fishtank-demo.squashfs /live/zz-fishtank-demo.squashfs)
fi
xorriso -abort_on FAILURE -indev "$source_image" -outdev "$output" -boot_image any replay \
    -compliance iso_9660_level=3 "${graphics_overlay[@]}" "${theme_map[@]}" \
    -map install.cfg /boot/grub/grub.cfg -map live-install.squashfs /live/zzzz-fishtank-live-installer.squashfs \
    -map bundle /fishtank-install "${shared_release[@]}" \
    -append_partition 3 0x83 "$state_partition" -append_partition 4 0x0c live-partition-4 -commit -end
sha256sum "$output"

if [[ ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    xorriso -indev "$output" -find / -type f -exec report_lba -- > file-extents.txt
    for name in vmlinuz filesystem.squashfs zz-fishtank-demo.squashfs; do
        live=$(awk -F, -v path="'/live/$name'" '$5 == " " path {print $1,$2,$3,$4}' file-extents.txt)
        release=$(awk -F, -v path="'/fishtank-install/release/$name'" '$5 == " " path {print $1,$2,$3,$4}' file-extents.txt)
        [[ -n $live && $live == "$release" ]]
        echo "INSTALL_ISO_EXTENTS_SHARED=$name"
    done
    # Reopen the finished ISO. Require one matching extent and identical
    # bytes at every name, even if cloning appeared to succeed.
    initrd_extent=
    for path in /fishtank-install/release/initrd.img "${boot_names[@]}"; do
        extent=$(awk -F, -v path="'$path'" '$5 == " " path {print $1,$2,$3,$4}' file-extents.txt)
        [[ -n $extent && $extent != *$'\n'* ]]
        [[ -z $initrd_extent || $initrd_extent == "$extent" ]]
        initrd_extent=$extent
        xorriso -osirrox on -indev "$output" -extract "$path" verified-initrd
        cmp bundle/release/initrd.img verified-initrd
        rm verified-initrd
    done
    echo "INSTALL_INITRD_EXTENTS_AND_FIRMWARE_PASS prefix_bytes=$prefix_bytes"
    stat --printf='INSTALL_COMPACT_COMPONENT %n bytes=%s\n' bundle/*.{map,literal,fat} \
        bundle/release/initrd.img "$state_partition"
fi

# Verify the original EFI, editable FAT and underlying state filesystem bytes.
xorriso -indev "$output" -report_system_area plain > install-usb-layout.txt
for number in 2 3 4; do
    read -r original_start original_count < <(awk -v part="$number" '/GPT start and size/ && $6==part {print $7,$8}' live-usb-layout.txt)
    read -r installed_start installed_count < <(awk -v part="$number" '/GPT start and size/ && $6==part {print $7,$8}' install-usb-layout.txt)
    [[ $original_start =~ ^[0-9]+$ && $installed_start =~ ^[0-9]+$ ]]
    [[ $original_count =~ ^[0-9]+$ && $installed_count =~ ^[0-9]+$ ]]
    if [[ $number == 3 && ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
        test "$installed_count" -lt "$original_count"
        dd if="$output" of=verified-state.squashfs bs=512 skip="$installed_start" count="$installed_count" status=none
        original_hash=$(dd if="$source_image" bs=512 skip="$original_start" count="$original_count" status=none | sha256sum)
        installed_hash=$(unsquashfs -processors 2 -cat verified-state.squashfs state.ext4 | sha256sum)
        [[ $original_hash == "$installed_hash" ]]
        echo "INSTALL_USB_PACKED_STATE_ROUNDTRIP_PASS=${installed_hash%% *}"
        continue
    fi
    [[ $original_count == "$installed_count" ]]
    if [[ $number == 4 && ( ${INSTALL_DISTRIBUTION:-0} == 1 || ${GUT_TUX_INSTALLER:-0} == 1 ) ]]; then
        dd if="$output" of=output-config.fat bs=512 skip="$installed_start" count="$installed_count" status=none
        cmp live-partition-4 output-config.fat
        ! mdir -i output-config.fat ::MarineAquarium3.exe >/dev/null 2>&1 || exit 1
        echo INSTALL_DISTRIBUTION_FAT_VERIFIED
        continue
    fi
    original_hash=$(dd if="$source_image" bs=512 skip="$original_start" count="$original_count" status=none | sha256sum)
    installed_hash=$(dd if="$output" bs=512 skip="$installed_start" count="$installed_count" status=none | sha256sum)
    [[ $original_hash == "$installed_hash" ]]
    echo "INSTALL_USB_ORIGINAL_PARTITION_UNCHANGED=$number"
done
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 ]]; then
    stat --printf="IMAGE_COMPONENT %n bytes=%s\n" bundle/* live-partition-* live-install.squashfs
    xorriso -indev "$output" -find /live -type f -exec lsdl --
fi
echo INSTALL_USB_PACKAGE_ASSEMBLED
