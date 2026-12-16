#!/bin/bash
# Installed appliance only. Require the actual mounted release and state
# devices to match their pinned partition identities and share a whole disk.
set -Eeuo pipefail
shopt -s inherit_errexit
umask 077
target=/run/fishtank-config
status=/run/fishtank-config-status
state=/home/aquarium/.local/share/fishtank-squared
stage=INSTALLED_IDENTITY
report() {
    printf '%s\n' "$1" > "$status"
    chmod 644 "$status"
    printf '%s\n' "$1" >&2
}
case ${1:-mount} in
    mount) trap 'report "CONFIG_FAILED_$stage"' ERR ;;
    --verify-mounted) ;;
    *) exit 64 ;;
esac
[[ $EUID == 0 ]]
release_id= state_id= config_id= release_path= deployment=
read -r -a arguments < /proc/cmdline
for arg in "${arguments[@]}"; do
    case "$arg" in
        live-media-path=*) [[ -z $release_path ]]; release_path=${arg#*=} ;;
        fishtank.deployment=*) [[ -z $deployment ]]; deployment=${arg#*=}; [[ $deployment =~ ^[a-f0-9]{64}$ ]] ;;
        fishtank.installed=*) [[ -z $release_id ]]; release_id=${arg#*=} ;;
        fishtank.state=*) [[ -z $state_id ]]; state_id=${arg#*=} ;;
        fishtank.config=*) [[ -z $config_id ]]; config_id=${arg#*=} ;;
    esac
done
for id in "$release_id" "$state_id" "$config_id"; do
    [[ $id =~ ^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$ ]]
done
[[ $release_id != "$state_id" && $release_id != "$config_id" && $state_id != "$config_id" ]]
[[ $release_path =~ ^/releases/[a-f0-9]{64}$ ]]
partition() {
    local number node fstype options
    IFS=" " read -r number fstype options < <(findmnt -rn -o MAJ:MIN,FSTYPE,OPTIONS --mountpoint "$1") || return 1
    [[ $number =~ ^[0-9]+:[0-9]+$ && $fstype == ext4 ]] || return 1
    if [[ $2 == 3 ]]; then [[ ,$options, == *,ro,* ]] || return 1; fi
    node=$(readlink -e "/sys/dev/block/$number") || return 1
    [[ -f "$node/partition" && $(cat "$node/partition") == "$2" ]] || return 1
    [[ $(blkid -p -s PART_ENTRY_UUID -o value "/dev/$(basename "$node")") == "$3" ]] || return 1
    printf '%s\n' "$node"
}
stage=INSTALLED_BOOT_MEDIUM
boot=
for medium in /run/live/medium /lib/live/mount/medium /run/live/mount/medium; do
    if mountpoint -q "$medium"; then
        candidate=$(partition "$medium" 3 "$release_id")
        [[ -z $boot || $boot == "$candidate" ]]
        [[ -f "$medium$release_path/filesystem.squashfs" ]]
        generation="$medium$release_path"
        boot=$candidate
    fi
done
[[ -n $boot ]]
stage=INSTALLED_STATE
state_node=$(partition "$state" 4 "$state_id")
disk=$(dirname "$boot")
[[ $(dirname "$state_node") == "$disk" && $(cat "$disk/removable") == 0 ]]
stage=INSTALLED_CONFIG
nodes=()
for node in "$disk"/*; do
    [[ -f "$node/partition" && $(cat "$node/partition") == 5 ]] || continue
    dev="/dev/$(basename "$node")"
    [[ -b $dev && $(blkid -p -s TYPE -o value "$dev") == vfat ]]
    [[ $(blkid -p -s PART_ENTRY_UUID -o value "$dev") == "$config_id" ]]
    nodes+=("$dev")
done
[[ ${#nodes[@]} == 1 ]]
if [[ ${1:-mount} == --verify-mounted ]]; then
    mounted=$(findmnt -rn -o MAJ:MIN --mountpoint "$target")
    [[ $mounted =~ ^[0-9]+:[0-9]+$ ]]
    [[ $(readlink -e "/sys/dev/block/$mounted") == "$(readlink -e "/sys/class/block/$(basename "${nodes[0]}")")" ]]
    exit 0
fi
mkdir -p -m 0755 "$target"
! mountpoint -q "$target"
mount -t vfat -o "ro,nosuid,nodev,noexec,uid=$(id -u aquarium),gid=$(id -g aquarium),fmask=0177,dmask=0077" "${nodes[0]}" "$target"
findmnt -n -o OPTIONS --mountpoint "$target" | grep -Eq '(^|,)ro(,|$)'
if [[ -n $deployment ]]; then
    stage=INSTALLED_DEPLOYMENT
    [[ $release_path == "/releases/$deployment" ]]
    python3 /usr/local/lib/fishtank-deployment/publish_deployment.py "$generation"
fi
report CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS
