#!/bin/bash
# Image preparation VM only. Never invoke from the deployed appliance session.
set -Eeuo pipefail
umask 077
[[ $EUID != 0 ]]
state=${FISHTANK_STATE:?}
mountpoint -q "$state"
[[ ! -e "$state/prefix" ]]
[[ ! -e "$state/wine-prepared.txt" ]]
exec 9>"$state/session.lock"
flock -n 9
export WINEPREFIX="$state/prefix" WINEDLLOVERRIDES="mscoree,mshtml="
unset WINEDEBUG
status="$state/wine-preparation-status.txt"
stage=PACKAGE_INVENTORY
trap 'rc=$?; printf "PREP_FAILED_%s_RC_%s\n" "$stage" "$rc" > "$status"' ERR
dpkg-query -W -f='${binary:Package} ${Version}\n' wine wine64 wine32:i386 libwine:amd64 libwine:i386 libgl1-mesa-dri:amd64 libgl1-mesa-dri:i386 > "$state/wine-packages.txt"
stage=WINEBOOT
printf 'PREP_WINEBOOT_STARTED\n' > "$status"
start=$SECONDS
timeout --kill-after=15 600 wineboot -u
printf 'PREP_WINEBOOT_SECONDS=%s\n' "$((SECONDS-start))" > "$state/wine-preparation-timing.txt"
stage=CORE_FILES
for d in system32 syswow64; do
    for f in kernel32.dll ntdll.dll cmd.exe; do
        [[ -s "$WINEPREFIX/drive_c/windows/$d/$f" ]]
    done
done
stage=EXEC64
timeout --kill-after=10 90 wine "$WINEPREFIX/drive_c/windows/system32/cmd.exe" /c exit 0
stage=EXEC32
timeout --kill-after=10 90 wine "$WINEPREFIX/drive_c/windows/syswow64/cmd.exe" /c exit 0
stage=SHUTDOWN
kill_rc=0
timeout --kill-after=5 15 wineserver -k || kill_rc=$?
[[ "$kill_rc" == 0 || "$kill_rc" == 1 ]]
timeout --kill-after=5 30 wineserver -w
stage=APP_ABSENT
[[ -z $(find "$WINEPREFIX/drive_c" -iname '*MarineAquarium*' -o -iname '*SereneScreen*') ]]
stage=FINGERPRINT
(cd "$WINEPREFIX/drive_c/windows"; sha256sum system32/{kernel32,ntdll}.dll syswow64/{kernel32,ntdll}.dll) > "$state/wine-core.sha256"
printf 'FISHTANK_WINE_PREPARED_V1\n' > "$state/wine-prepared.txt"
printf 'PREP_WINE_READY\n' > "$status"
sync -f "$state"
