#!/bin/bash
# Run as aquarium in a disposable offline guest with a new empty tmpfs.
set -Eeuo pipefail
umask 077
[[ $# == 1 && $(id -u) == 1000 && $(id -g) == 1000 ]] || exit 64
out=$1
[[ ! -e "$out" && ! -L "$out" && -d "$(dirname "$out")" ]] || exit 65
state=/home/aquarium/.local/share/fishtank-squared
[[ $HOME == /home/aquarium && -n ${DISPLAY:-} ]]
mountpoint -q "$state"
[[ $(findmnt -n -o FSTYPE --target "$state") == tmpfs ]]
[[ -z $(find "$state" -mindepth 1 -print -quit) ]]
src=$(cd "$(dirname "$0")/../src/live" && pwd)
FISHTANK_STATE="$state" bash "$src/prepare-wine-prefix.sh"
grep -qx FISHTANK_WINE_PREPARED_V1 "$state/wine-prepared.txt"
(cd "$state/prefix/drive_c/windows" && sha256sum -c "$state/wine-core.sha256")
work=$(mktemp -d "$(dirname "$out")/.fish3-state.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
root=$work/tree
mkdir -p "$root$(dirname "$state")"
cp -a "$state" "$root$state"
printf '%s\n' "$state" > "$root/persistence.conf"
chmod 644 "$root/persistence.conf"
truncate -s 2147483648 "$work/disk"
export PATH=/usr/sbin:/sbin:$PATH
mkfs.ext4 -q -b 4096 -L persistence -m 0 -E root_owner=0:0,nodiscard -d "$root" "$work/disk"
e2fsck -fn "$work/disk"
debugfs -R "cat /persistence.conf" "$work/disk" | cmp - "$root/persistence.conf"
debugfs -R "cat $state/wine-prepared.txt" "$work/disk" | cmp - "$state/wine-prepared.txt"
ln "$work/disk" "$out"
sha256sum "$out"
