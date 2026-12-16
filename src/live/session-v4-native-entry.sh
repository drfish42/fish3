#!/usr/bin/env bash
# Native V4 demo preview entry point. No V3.2 session fallback.
set -uo pipefail
export FISHTANK_STATE="$HOME/.local/share/fishtank-squared"
lib=/usr/local/lib/fishtank-squared
state=$FISHTANK_STATE
openbox &
xsetroot -solid black
xset s off -dpms s noblank || true
if ! mountpoint -q "$state"; then
  exec xterm -e bash -c 'echo "Persistent USB state unavailable. No install performed."; read -r'
fi
bash "$lib/log-session.sh" &
for ((i=0;i<45;i++)); do
  current=$(cat /run/fishtank-config-status 2>/dev/null || true)
  case "$current" in CONFIG_SAME_USB_READONLY_MOUNT_PASS|CONFIG_FAILED_*) break ;; esac
  sleep 1
done
if [[ -r /run/fishtank-config-status ]]; then
  cat /run/fishtank-config-status > "$state/config-mount-stage.txt"
else
  printf 'CONFIG_SERVICE_STATUS_ABSENT\n' > "$state/config-mount-stage.txt"
fi
if [[ -r /run/fishtank-config-topology ]]; then
  cat /run/fishtank-config-topology > "$state/config-topology.txt"
fi
exec python3 -I "$lib/session-lifecycle-v4.py"
