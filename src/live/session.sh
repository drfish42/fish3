#!/usr/bin/env bash
set -u
export FISHTANK_STATE="$HOME/.local/share/fishtank-squared"
openbox &
xsetroot -solid black
xset s off -dpms s noblank || true
# Require an actual persistent bind mount; never fall back to RAM.
if ! mountpoint -q "$FISHTANK_STATE"; then
  exec xterm -fa Monospace -fs 14 -e bash -c 'echo "Persistent USB state not mounted. No install performed."; echo "Press Enter to exit."; read -r'
fi
# Prototype manual maintenance console; no network, no internal disk operations.
cd /usr/local/lib/fishtank-squared
bash log-session.sh &
if [[ -d "$FISHTANK_STATE/prefix/drive_c" ]]; then
  bash appliance-run.sh aquarium || true
fi
exec xterm -fa Monospace -fs 14 -e bash -c 'printf "%s\n" "Fishtank² offline setup / maintenance" "Place your official installer in the persistent state directory before boot." "Read its license before using:" "bash install-ma3.sh --accept-eula \"\$FISHTANK_STATE/MarineAquarium3.exe\"" "Then: bash appliance-run.sh configure" "Or: bash appliance-run.sh aquarium"; exec bash'
