#!/usr/bin/env bash
# Run as dedicated unprivileged user inside an existing X session.
set -Eeuo pipefail
umask 077
[[ $EUID != 0 ]] || { echo "Refusing root"; exit 64; }
state="${FISHTANK_STATE:-${XDG_DATA_HOME:-$HOME/.local/share}/fishtank-squared}"
mkdir -p "$state"
export WINEPREFIX="$state/prefix"
exec 9>"$state/session.lock"
flock -n 9 || { echo "Already running"; exit 75; }
scr="$(find "$WINEPREFIX/drive_c" -iname MarineAquarium3.scr -type f -print -quit 2>/dev/null || true)"
[[ -n "$scr" && -s "$scr" ]] || { echo "Install MA3 first"; exit 66; }
mode="${1:-aquarium}"
case "$mode" in aquarium|configure) ;; *) exit 64;; esac
xset s off -dpms s noblank || true
# Configure uses the original interface; no automatic restart.
if [[ "$mode" == configure ]]; then
  exec wine "$scr" /R
fi
# Bounded retry: clean intentional exit stops, failures retry only.
# Actual Wine exit codes need qualification with MA3.
for attempt in 1 2 3 4 5; do
  start=$SECONDS
  if wine "$scr" /R; then
    echo "Clean exit; not restarting"
    exit 0
  else
    rc=$?
  fi
  if (( SECONDS - start >= 300 )); then
    echo "Long-running session failed; supervisor stopped for inspection"
    exit "$rc"
  fi
  echo "Launch failed ($rc), attempt $attempt"
  (( attempt == 5 )) || sleep "$((attempt*2))"
done
exit "$rc"
