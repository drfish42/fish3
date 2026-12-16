#!/bin/bash
# Root guest service only. Never search arbitrary disks by label.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 ]]
target=/run/fishtank-config
status=/run/fishtank-config-status
stage=START
report() { printf '%s\n' "$1" > "$status"; chmod 644 "$status"; }
trap 'report "CONFIG_FAILED_$stage"' ERR
report CONFIG_START
stage=LIVE_MEDIUM
# Record only ISO9660 mount topology, never arbitrary files or device serials.
findmnt -rn -t iso9660 -o TARGET,MAJ:MIN,FSTYPE > /run/fishtank-config-topology
chmod 644 /run/fishtank-config-topology
# Debian live-boot can mount ISO9660 from the entire USB disk, not a partition.
# Debian live-boot commonly moves the original medium under /run/live/medium
# or /lib/live/mount/medium. Require the actual mounted ISO and live payload.
candidates=()
for medium in /run/live/medium /lib/live/mount/medium /run/live/mount/medium; do
    mountpoint -q "$medium" || continue
    # Raw fields avoid util-linux's padded MAJ:MIN display.
    fs=$(findmnt -rn -o FSTYPE --mountpoint "$medium")
    devnum=$(findmnt -rn -o MAJ:MIN --mountpoint "$medium")
    printf 'medium=%s fs=%s devnum=%q\n' "$medium" "$fs" "$devnum" >> /run/fishtank-config-topology
    [[ $fs == iso9660 ]] || continue
    if [[ ! -f "$medium/live/zz-fishtank-demo.squashfs" ]]; then
        printf 'payload_missing_at=%s\n' "$medium" >> /run/fishtank-config-topology
        continue
    fi
    printf 'payload_present_at=%s\n' "$medium" >> /run/fishtank-config-topology
    candidates+=("$devnum")
done
stage=LIVE_CANDIDATE
[[ ${#candidates[@]} -ge 1 ]]
boot=${candidates[0]}
for candidate in "${candidates[@]}"; do [[ "$candidate" == "$boot" ]]; done
stage=LIVE_DEVNUM
[[ $boot =~ ^[0-9]+:[0-9]+$ ]]
stage=LIVE_SYSFS
boot_sys=$(readlink -f "/sys/dev/block/$boot")
[[ -d "$boot_sys" ]]
stage=BOOT_PARENT
if [[ -f "$boot_sys/partition" ]]; then disk=$(dirname "$boot_sys"); else disk=$boot_sys; fi
[[ -f "$disk/dev" && -f "$disk/removable" ]]
stage=USB_ANCESTRY
# Physical USB ancestry is the requirement; USB SSDs can report removable=0.
# Walk sysfs parents to establish actual USB bus membership.
node=$disk
usb=0
while [[ "$node" == /sys/devices/* ]]; do
    if [[ -L "$node/subsystem" && $(basename "$(readlink -f "$node/subsystem")") == usb ]]; then usb=1; break; fi
    node=$(dirname "$node")
done
[[ $usb == 1 ]]
stage=CONFIG_PARTITION
matches=()
for part in "$disk"/*; do
    [[ -f "$part/partition" ]] || continue
    [[ $(cat "$part/partition") == 4 ]] || continue
    dev="/dev/$(basename "$part")"
    [[ -b "$dev" ]] || continue
    [[ $(blkid -p -s TYPE -o value "$dev") == vfat ]] || continue
    [[ $(blkid -p -s LABEL -o value "$dev") == FISHTANKCFG ]] || continue
    matches+=("$dev")
done
[[ ${#matches[@]} == 1 ]]
stage=MOUNT
mkdir -p -m 0755 "$target"
! mountpoint -q "$target"
uid=$(id -u aquarium)
gid=$(id -g aquarium)
mount -t vfat -o "ro,nosuid,nodev,noexec,uid=$uid,gid=$gid,fmask=0177,dmask=0077" "${matches[0]}" "$target"
stage=VERIFY_MOUNT
mountpoint -q "$target"
findmnt -n -o OPTIONS --mountpoint "$target" | grep -Eq '(^|,)ro(,|$)'
report CONFIG_SAME_USB_READONLY_MOUNT_PASS
