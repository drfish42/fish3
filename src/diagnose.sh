#!/usr/bin/env bash
# Read-only target inventory; run as normal user in the X session.
# Output may contain hardware identifiers; review before sharing.
set -u
run() {
  printf '\n--- %s ---\n' "$*"
  if command -v "$1" >/dev/null 2>&1; then
    "$@" 2>&1 || printf 'Command failed: %s\n' "$?"
  else
    printf 'Unavailable: %s\n' "$1"
  fi
}
run uname -srmo
run cat /etc/os-release
run lscpu
run lspci -nnk
run lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS
run glxinfo -B
run xrandr --verbose
run wine --version
run sensors
printf '\n--- DRM connector state / EDID hashes ---\n'
for connector in /sys/class/drm/card*-*; do
  [[ -r "$connector/status" ]] || continue
  printf '%s: ' "${connector##*/}"
  cat "$connector/status"
  if [[ -s "$connector/edid" ]]; then
    sha256sum "$connector/edid"
  fi
  [[ ! -r "$connector/modes" ]] || cat "$connector/modes"
done
printf '\n--- EFI platform size ---\n'
if [[ -r /sys/firmware/efi/fw_platform_size ]]; then
  cat /sys/firmware/efi/fw_platform_size
else
  printf 'EFI platform size unavailable\n'
fi
