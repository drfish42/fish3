#!/usr/bin/env bash
# Local installer only. No serial argument or logging of private settings.
set -Eeuo pipefail
umask 077
[[ $EUID != 0 ]] || { echo "Refusing root"; exit 64; }
[[ $# == 2 && $1 == --accept-eula ]] || { echo "Usage: bash install-ma3.sh --accept-eula /path/to/official-installer.exe (only after reading and accepting its license)"; exit 64; }
installer="$(realpath "$2")"
[[ -f "$installer" ]] || exit 66
state="${FISHTANK_STATE:-${XDG_DATA_HOME:-$HOME/.local/share}/fishtank-squared}"
mkdir -p "$state"
exec 9>"$state/session.lock"
flock -n 9 || exit 75
export WINEPREFIX="$state/prefix"
# Do not replace an existing prefix or silently upgrade licensed installations.
[[ ! -e "$WINEPREFIX" ]] || { echo "Existing prefix preserved; explicit maintenance required"; exit 73; }
sha256sum "$installer"
export WINEDLLOVERRIDES="mscoree,mshtml="
timeout --kill-after=15 360 wineboot -u
timeout --kill-after=15 360 wine "$installer" /SP- /VERYSILENT /NORESTART
scr="$(find "$WINEPREFIX/drive_c" -iname MarineAquarium3.scr -type f -print -quit)"
[[ -n "$scr" && -s "$scr" ]] || exit 2
wineserver -k
timeout 30 wineserver -w
echo "Installed; use appliance-run.sh configure for original registration/settings UI"
