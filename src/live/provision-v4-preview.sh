#!/bin/bash
# V4 pinned installer: only called by the V4 supervisor under its existing lock.
set -Eeuo pipefail
umask 077
state=${FISHTANK_STATE:?}
[[ $EUID != 0 ]]
mountpoint -q "$state"
status="$state/install-status.txt"
report() { printf '%s\n' "$1" > "$status"; }
stage=CONFIG_STATUS
trap 'rc=$?; report "INSTALL_FAILED_${stage}_RC_$rc"' ERR
config=/run/fishtank-config
[[ $(cat /run/fishtank-config-status) == CONFIG_SAME_USB_READONLY_MOUNT_PASS ]]
stage=CONFIG_MOUNT
mountpoint -q "$config"
stage=CONFIG_OPTIONS
findmnt -rn -o OPTIONS --mountpoint "$config" | grep -Eq '(^|,)ro(,|$)'
# Prepared Wine is delivered with the OS; never initialize on target.
if [[ ! -d "$state/prefix/drive_c" || ! -f "$state/wine-prepared.txt" || $(cat "$state/wine-prepared.txt") != FISHTANK_WINE_PREPARED_V1 ]]; then
    report INSTALL_PREPARED_WINE_MISSING
    exit 73
fi
if [[ -e "$state/install-transaction.txt" ]]; then
    scr=$(find "$state/prefix/drive_c" -iname MarineAquarium3.scr -type f -print -quit 2>/dev/null || true)
    if [[ $(cat "$state/install-transaction.txt") == COMPLETE && -n "$scr" && -s "$scr" ]]; then report INSTALL_EXISTING_PRESERVED; exit 0; fi
    report INSTALL_PARTIAL_PREFIX_PRESERVED
    exit 73
fi
if [[ -n $(find "$state/prefix/drive_c" -iname MarineAquarium3.scr -type f -print -quit) ]]; then
    report INSTALL_PARTIAL_PREFIX_PRESERVED
    exit 73
fi
ini="$config/settings.ini"
if [[ -d /run/fishtank-deployment ]]; then ini=/run/fishtank-deployment/settings.ini; fi
installer="$config/MarineAquarium3.exe"
# The supervising Python Session parsed the bounded settings and checked consent.
# Recheck the same mounted file is present; do not interpret it in shell.
[[ -f "$ini" && $(stat -c %s "$ini") -le 4096 ]]
stage=INSTALLER_READABLE
[[ -f "$installer" && -r "$installer" ]]
# Pinned public demo installer only; no arbitrary executable from USB.
stage=INSTALLER_HASH
[[ $(sha256sum "$installer" | cut -d " " -f1) == e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5 ]]
stage=STAGING
tmp=$(mktemp -d /tmp/fishtank-install.XXXXXXXX)
trap 'rm -f -- "$tmp/MarineAquarium3.exe"; rmdir -- "$tmp"' EXIT
install -m 600 "$installer" "$tmp/MarineAquarium3.exe"
[[ $(sha256sum "$tmp/MarineAquarium3.exe" | cut -d " " -f1) == e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5 ]]
stage=LOCK
# Reuse the inherited open file description; never acquire a second lock.
[[ $# == 1 && $1 =~ ^[0-9]+$ && /proc/$$/fd/$1 -ef "$state/session.lock" ]]
flock -n "$1"
export WINEPREFIX="$state/prefix" WINEDLLOVERRIDES="mscoree,mshtml=" WINEDEBUG=-all
# Pre-registration diagnostic categories only; never persist arbitrary Wine output.
# The stream is consumed continuously, and each known category is written once.
run_wine_stage() {
    local name=$1 start=$SECONDS rc
    shift
    local -a codes
    printf 'WINE_STAGE_STARTED\n' > "$state/$name-events.txt"
    if env -u WINEDEBUG "$@" 2>&1 | LC_ALL=C awk '
        function emit(t) { if (!seen[t]++) { print "WINE_EVENT_" t; fflush() } }
        {
            l=tolower($0)
            if (l ~ /no space left|disk full/) emit("STORAGE_FULL")
            else if (l ~ /input.output error|i\/o error/) emit("STORAGE_IO")
            else if (l ~ /permission denied|access denied/) emit("ACCESS_DENIED")
            else if (l ~ /wine32.*missing|wine32.*not installed|32-bit.*not installed/) emit("WINE32_MISSING")
            else if (l ~ /could not load kernel32|failed to load kernel32/) emit("KERNEL32_LOAD")
            else if (l ~ /c0000135|import_dll|failed to load.*dll/) emit("DLL_LOAD")
            else if (l ~ /illegal instruction|c000001d/) emit("ILLEGAL_INSTRUCTION")
            else if (l ~ /page fault|c0000005|segmentation fault|unhandled exception/) emit("EXCEPTION")
            else if (l ~ /out of memory|cannot allocate memory/) emit("MEMORY")
            else if (l ~ /nodrv_createwindow|no driver could be loaded|cannot open display/) emit("DISPLAY")
            else if (l ~ /err:ole:|rpcss/) emit("OLE_RPC")
            else if (l ~ /err:setupapi:/) emit("SETUPAPI")
            else if (l ~ /err:|wine:.*(failed|error|cannot|could not)/) emit("OTHER_ERROR")
        }
        END { print "WINE_STREAM_ENDED"; fflush() }
    ' >> "$state/$name-events.txt"; then
        codes=("${PIPESTATUS[@]}")
    else
        codes=("${PIPESTATUS[@]}")
    fi
    rc=${codes[0]}
    printf 'WINE_EXIT=%s\nWINE_ELAPSED_SECONDS=%s\nWINE_FILTER_EXIT=%s\n' "$rc" "$((SECONDS-start))" "${codes[1]}" > "$state/$name-result.txt"
    if (( codes[1] != 0 )); then return 74; fi
    return "$rc"
}
stage=PREPARED_PACKAGES
cmp "$state/wine-packages.txt" <(dpkg-query -W -f='${binary:Package} ${Version}\n' wine wine64 wine32:i386 libwine:amd64 libwine:i386 libgl1-mesa-dri:amd64 libgl1-mesa-dri:i386)
stage=PREPARED_CORE
(cd "$WINEPREFIX/drive_c/windows"; sha256sum -c "$state/wine-core.sha256")
stage=INSTALL_TRANSACTION
printf 'STARTED\n' > "$state/install-transaction.txt"
sync -f "$state/install-transaction.txt"
stage=WINE32_FILES
report INSTALL_WINE32_VERIFY_STARTED
[[ -s "$WINEPREFIX/drive_c/windows/system32/kernel32.dll" && -s "$WINEPREFIX/drive_c/windows/syswow64/kernel32.dll" && -s "$WINEPREFIX/drive_c/windows/syswow64/cmd.exe" ]]
stage=WINE32_EXEC
run_wine_stage wine32 timeout --kill-after=10 90 wine "$WINEPREFIX/drive_c/windows/syswow64/cmd.exe" /c exit 0
report INSTALL_WINE32_VERIFY_PASS
stage=ORIGINAL_INSTALLER
report INSTALL_ORIGINAL_INSTALLER_STARTED
# The offline appliance never uses desktop launchers. Keep Wine's menu
# builder from inspecting shortcuts while Inno writes www.SereneScreen.com.url.
# /NOICONS only requests no Start menu group when the installer supports it.
# Keep error dialogs and installer return codes intact in both consent paths.
setup_args=( "$tmp/MarineAquarium3.exe" /SP- /NOICONS /NORESTART )
export WINEDLLOVERRIDES="mscoree,mshtml=;winemenubuilder.exe="
if [[ ${FISHTANK_NATIVE_SETUP:-0} == 1 ]]; then
    if run_wine_stage installer wine "${setup_args[@]}"; then
        :
    else
        installer_rc=$?
        if [[ $installer_rc == 2 && -z $(find "$WINEPREFIX/drive_c" -iname MarineAquarium3.scr -type f -print -quit) ]]; then
            rm -- "$state/install-transaction.txt"
            report INSTALL_CANCELLED_BEFORE_COPY
        fi
        exit "$installer_rc"
    fi
else
    run_wine_stage installer timeout --kill-after=15 360 wine "${setup_args[@]}" /VERYSILENT
fi
export WINEDLLOVERRIDES="mscoree,mshtml="
stage=SCR_VERIFY
scr=$(find "$WINEPREFIX/drive_c" -iname MarineAquarium3.scr -type f -print -quit)
[[ -n "$scr" && -s "$scr" ]]
stage=WINE_SHUTDOWN
# The diagnostic pipe may drain after the last Wine process exits; -k can
# return 1 when no server remains. Still require a successful bounded wait.
report INSTALL_WINE_SHUTDOWN_STARTED
kill_rc=0
timeout --kill-after=5 15 wineserver -k >/dev/null 2>&1 || kill_rc=$?
printf 'WINE_KILL_EXIT=%s\n' "$kill_rc" > "$state/wine-shutdown.txt"
wait_rc=0
timeout --kill-after=5 30 wineserver -w >/dev/null 2>&1 || wait_rc=$?
printf 'WINE_WAIT_EXIT=%s\n' "$wait_rc" >> "$state/wine-shutdown.txt"
[[ "$kill_rc" == 0 || "$kill_rc" == 1 ]]
[[ "$wait_rc" == 0 ]]
printf 'COMPLETE\n' > "$state/install-transaction.txt"
sync -f "$state/install-transaction.txt"
if [[ ${FISHTANK_NATIVE_SETUP:-0} != 0 ]]; then
    printf 'COMPLETED\n' > "$state/native-installer-completed.txt"
    sync -f "$state/native-installer-completed.txt"
fi
report INSTALL_COMPLETE
