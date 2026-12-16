#!/bin/bash
# Guest-only, independent of aquarium startup. No arbitrary log copying.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 ]]
target=/run/fishtank-config
status=/run/fishtank-export-status
report() { printf '%s\n' "$1" > "$status"; chmod 644 "$status"; }
mode=${1:-shutdown}
[[ $mode == immediate || $mode == shutdown ]]
state=/home/aquarium/.local/share/fishtank-squared
# A fixed, unprivileged status record; no root writes into user-controlled paths.
persist_result() {
    local token=$1
    mountpoint -q "$state" || return 0
    timeout 3 runuser -u aquarium -- bash -c 'umask 077; printf "%s\n" "$1" > "$2"' _ "$token" "$state/export-$mode.txt" || true
}
stage=LOCK
# Readable (never writable) by the appliance user: the session supervisor takes a
# shared lock on it while reading configuration, so it never reads during the
# unmount/writable/restore window below (run 47082580770). /run is root-owned
# tmpfs; the lock file carries no data.
exec 9>>/run/fishtank-export.lock
chmod 0644 /run/fishtank-export.lock
flock -w 5 9
report EXPORT_START
persist_result EXPORT_START
tmp=
mounted=0
restore=0
cleanup() {
    local rc=$?
    trap - EXIT
    set +e
    if [[ $mounted == 1 ]]; then
        [[ -z $tmp ]] || rm -f -- "$tmp"
        sync -f "$target"
        umount "$target"
        if mountpoint -q "$target"; then
            rc=75
            stage=CLEANUP_UNMOUNT
        fi
    fi
    if [[ $restore == 1 && $mode == immediate ]]; then
        if mountpoint -q "$target" || ! /usr/local/lib/fishtank-squared/mount-config.sh; then
            rc=76
            stage=RESTORE_READONLY
        fi
    fi
    if (( rc == 0 )); then
        report EXPORT_PASS
        persist_result EXPORT_PASS
    else
        report "EXPORT_FAILED_${stage}_RC_$rc"
        persist_result "EXPORT_FAILED_${stage}_RC_$rc"
    fi
    exit "$rc"
}
trap cleanup EXIT
stage=CONFIG_STATUS
# Only the root-owned successful mount service can establish this identity.

stage=CONFIG_DEVNUM
devnum=$(findmnt -rn -o MAJ:MIN --mountpoint "$target")
[[ $devnum =~ ^[0-9]+:[0-9]+$ ]]
stage=CONFIG_PARTITION
part=$(readlink -f "/sys/dev/block/$devnum")
case $(cat /run/fishtank-config-status) in
CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS)
    /usr/local/lib/fishtank-squared/mount-config.sh --verify-mounted
    config_identity="same installed disk verified"
    ;;
CONFIG_SAME_USB_READONLY_MOUNT_PASS)
    config_identity="same boot USB verified"
    [[ $(cat "$part/partition") == 4 ]]
    disk=$(dirname "$part")
    stage=BOOT_MEDIUM
    # Match the same live-medium aliases and payload checks as mount-config.sh.
    bootnum=
    for medium in /run/live/medium /lib/live/mount/medium /run/live/mount/medium; do
        mountpoint -q "$medium" || continue
        [[ $(findmnt -rn -o FSTYPE --mountpoint "$medium") == iso9660 ]] || continue
        [[ -f "$medium/live/zz-fishtank-demo.squashfs" ]] || continue
        candidate=$(findmnt -rn -o MAJ:MIN --mountpoint "$medium")
        [[ $candidate =~ ^[0-9]+:[0-9]+$ ]]
        [[ -z $bootnum || $bootnum == "$candidate" ]]
        bootnum=$candidate
    done
    [[ -n $bootnum ]]
    boot=$(readlink -f "/sys/dev/block/$bootnum")
    [[ ! -f "$boot/partition" ]] || boot=$(dirname "$boot")
    [[ $disk == "$boot" ]]
    stage=USB_ANCESTRY
    node=$disk
    usb=0
    while [[ "$node" == /sys/devices/* ]]; do
        if [[ -L "$node/subsystem" && $(basename "$(readlink -f "$node/subsystem")") == usb ]]; then usb=1; break; fi
        node=$(dirname "$node")
    done
    [[ $usb == 1 ]]
    ;;
*) exit 1 ;;
esac
stage=FILESYSTEM_ID
dev=/dev/$(basename "$part")
[[ -b "$dev" && $(blkid -p -s TYPE -o value "$dev") == vfat && $(blkid -p -s LABEL -o value "$dev") == FISHTANKCFG ]]
# A full FAT cannot store our bounded summary. Check while still read-only,
# before disrupting the verified configuration mount or creating a temp file.
# This is a conservative capacity gate, not a guarantee against later I/O errors.
stage=FAT_CAPACITY
read -r available blocksize < <(stat -f -c '%a %S' "$target")
[[ $available =~ ^[0-9]+$ && $blocksize =~ ^[0-9]+$ ]]
(( available * blocksize >= 20480 ))
# Provisioning has finished before this service is triggered; refuse busy mounts.
stage=UNMOUNT_READONLY
umount "$target"
restore=1
stage=MOUNT_WRITABLE
mount -t vfat -o rw,nosuid,nodev,noexec,uid=0,gid=0,fmask=0177,dmask=0077 "$dev" "$target"
mounted=1
stage=VERIFY_WRITABLE
[[ $(findmnt -rn -o MAJ:MIN --mountpoint "$target") == "$devnum" ]]
# Only fixed-schema diagnostic records. Read as the unprivileged appliance user,
# with a time and byte limit; never copy raw Wine output, registry or configuration.
safe_lines() {
    local name=$1 pattern=$2
    timeout 2 runuser -u aquarium -- bash -c '[[ -f "$1" && ! -L "$1" ]] && head -c 4096 -- "$1"' _ "$state/$name" 2>/dev/null |
        LC_ALL=C grep -aEx "$pattern" | LC_ALL=C sort -u || true
}
emit_record() {
    local label=$1 name=$2 pattern=$3 matched
    printf '%s:\r\n' "$label"
    matched=$(safe_lines "$name" "$pattern")
    if [[ -z "$matched" ]]; then
        printf 'Unavailable\r\n'
    else
        while IFS= read -r line; do printf '%s\r\n' "$line"; done <<< "$matched"
    fi
}
# Owner report 2026-11-27: the wireless keyboard stopped responding after a while.
# Counts only, from the kernel ring buffer (no device names, serials or raw lines),
# so a USB receiver drop or reset can be told apart from a focus problem.
usb_summary() {
    local out
    out=$( { timeout 2 dmesg 2>/dev/null || true; } | head -c 4194304 | LC_ALL=C awk '
        NR == 1 { wrapped = ($0 ~ /Linux version/) ? "COMPLETE" : "WRAPPED" }
        /usb [0-9.-]+: new .*USB device number/ { c++ }
        /usb [0-9.-]+: USB disconnect/ { d++; if (match($0, /^\[ *[0-9]+/)) { t = substr($0, RSTART, RLENGTH); gsub(/[^0-9]/, "", t); last = t } }
        /usb [0-9.-]+: reset .*USB device number/ { r++ }
        END {
            if (NR == 0) exit 1
            printf "USB_KERNEL_LOG=%s\nUSB_CONNECT=%d\nUSB_DISCONNECT=%d\nUSB_RESET=%d\nUSB_LAST_DISCONNECT_S=%s\n", wrapped, c, d, r, (last == "" ? "NONE" : last)
        }') || out=
    printf 'USB since boot:\r\n'
    if [[ -n $out ]]; then
        while IFS= read -r line; do printf '%s\r\n' "$line"; done <<< "$out"
    else
        printf 'USB_KERNEL_LOG=UNAVAILABLE\r\n'
    fi
    printf 'KEYBOARDS_NOW=%s\r\n' "$( { grep -c '^B: EV=120013$' /proc/bus/input/devices 2>/dev/null || true; } | head -c 8)"
    printf 'UPTIME_S=%s\r\n' "$(awk '{print int($1)}' /proc/uptime 2>/dev/null || true)"
}

stage=CREATE_TEMP
tmp=$(mktemp "$target/FTLOG.XXXXXXXX")
stage=WRITE_SUMMARY
{
    printf 'Fishtank2 diagnostic summary\r\n'
    printf 'UTC: %s\r\n' "$(date -u +%FT%TZ)"
    printf 'Configuration: %s\r\n' "$config_identity"
    printf 'Export trigger: %s\r\n' "$mode"
    printf 'Provisioning mount: read-only\r\n'
    printf 'Kernel: %s\r\n' "$(uname -r)"
    printf 'Architecture: %s\r\n' "$(uname -m)"
    printf 'Memory MiB: %s\r\n' "$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo)"
    usb_summary
    if mountpoint -q "$state"; then
        free=$(df -Pk "$state" | awk 'END {print $4}')
        if [[ $free =~ ^[0-9]{1,12}$ ]]; then printf 'Free persistence KiB: %s\r\n' "$free"; fi
        emit_record 'V4 preview preference result' v4-preference.txt 'V4_PREF_STATUS=(PREF_APPLIED|PREF_NO_WRITES|PREF_UNCHANGED)|V4_PREF_COMPLEX=(DEFERRED|NOT_REQUESTED)|V4_PREF_BUBBLES=(0|1|UNAVAILABLE)|V4_PREF_CRYSTAL=(HIDDEN|SHOWN|DIGITAL_CLOCK|DEFERRED_NO_MA3_FOLDER|MISMATCH)|V4_PREF_FISH=(RANDOM16|ONE_EACH|DEFERRED_NO_NATIVE_LIST|DEFERRED_UNSUPPORTED_LAYOUT|DEFERRED_UNREADABLE|MISMATCH)'
        emit_record 'V4 native fish list' v4-native-list.txt 'V4_NATIVE_LIST=BOOTSTRAP_(STARTED|EXITED_INPUT|EXITED_CLOSE|FORCED|SKIPPED_DIALOG|NO_WINDOW|FAILED)'
        emit_record 'V4 fish list structure (post-transaction when supported)' v4-fish-structure.txt 'V4_FISH_(STRUCTURE=(ABSENT|UNREADABLE)|LIST_BYTES=[0-9]{1,6}|SETS=([0-9]{1,10}|UNKNOWN)|CURRENT=([0-9]{1,10}|UNKNOWN)|COUNTS=-?[0-9]{1,11}(,-?[0-9]{1,11}){27}|TOTAL=-?[0-9]{1,11}|RANDOM=-?[0-9]{1,11})'
        emit_record 'V4 clock time zone' v4-time-zone.txt 'V4_TIME_ZONE=(HARDWARE_CLOCK|UNAVAILABLE|[A-Za-z][A-Za-z0-9_+-]{0,31}(/[A-Za-z0-9_+-]{1,31}){0,2})'
        emit_record 'V4 display' v4-display.txt 'V4_DISPLAY_ROTATION=(NOT_REQUESTED|normal|left|right|inverted|auto)|V4_DISPLAY_MODE_REQUESTED=[0-9]{3,5}x[0-9]{3,5}|V4_DISPLAY_MODE=(APPLIED|UNAVAILABLE|FAILED)|V4_DISPLAY_AUTO=(right|none)|V4_DISPLAY_RESULT=(APPLIED|FAILED|NOT_REQUESTED|AUTO_LANDSCAPE|NO_OUTPUT|UNAVAILABLE)|V4_DISPLAY_OUTPUT=(NONE|[A-Za-z0-9-]{1,24})|V4_DISPLAY_REFRESH=(UNKNOWN|UNCHANGED|NO_60HZ_RATE|LIMITED_60|FAILED)|V4_DISPLAY_SIZE=(UNKNOWN|[0-9]{1,5}x[0-9]{1,5})|V4_DISPLAY_MODESWITCH=(LOCKED|LOCK_FAILED|ALLOWED|UNLOCK_FAILED)'
        emit_record 'V4 performance (Wine present samples)' v4-performance.txt 'V4_PERF_STATUS=(DISABLED|WAITING|COMPLETE|ERROR)|V4_PERF_WINDOW=[0-9]{1,8}|V4_PERF_SAMPLES=[0-9]{1,4}|V4_PERF_MODE=(NA|[0-9]{3,5}x[0-9]{3,5})|V4_PERF_REFRESH=(NA|[0-9]{1,4}(\.[0-9]{1,3})?)|V4_PERF_MODES=(NA|[0-9]{3,5}x[0-9]{3,5}(,[0-9]{3,5}x[0-9]{3,5}){0,31})|V4_PERF_FPS_(COUNT|MIN|MEDIAN|MEAN|MAX)=(NA|[0-9]{1,6}(\.[0-9]{1,3})?)'
        emit_record 'V4 settings' v4-settings.txt 'V4_SETTINGS_IGNORED=(NONE|[a-z_]{1,32}(,[a-z_]{1,32}){0,15})'
        emit_record 'V4 renderer' v4-renderer.txt 'V4_RENDERER_REQUESTED=(auto|wined3d_gl|gallium_nine|dxvk|dxvk2|dxvk1)|V4_RENDERER_EFFECTIVE=(wined3d_gl|gallium_nine|dxvk2|dxvk1)|V4_RENDERER_STATUS=(DEFAULT|NEEDS_AMDGPU|ICD_MISSING|NEEDS_HARDWARE_GL|ADAPTER_MISSING|PAYLOAD_MISSING|PROBE_FAILED|STAGING_FAILED|APP_START_FAILED|PROBE_PASS|POLICY_ERROR|POLICY_WINED3D|SOFTWARE_GL|NO_VULKAN_DRIVER|TEXTURE_FAILED|SPEED_CHOICE)|V4_RENDERER_ORIGIN=SPEED_CHOICE|V4_RENDERER_FPS_SOURCE=(WINE_PRESENT|NATIVE_COUNTER|MESA_VK_OVERLAY|GALLIUM_HUD_DUMP|UNAVAILABLE|NONE)|V4_RENDERER_PROBE=(PASS|WINDOW|D3D9|ADAPTER|MODE|DEVICE|CLEAR|TARGET|READBACK|PRESENT|TIMEOUT|OUTPUT_LIMIT|NO_RESULT|EXEC_ERROR|DLL_IDENTITY|TEXTURE_[A-Z0-9_]{1,24})|V4_RENDERER_POLICY=[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{1,3}|V4_RENDERER_RULE=[a-z0-9-]{1,40}|V4_RENDERER_REASON=[A-Z0-9_]{1,40}|V4_RENDERER_CONFIDENCE=(physical_ma3_verified|capability_inferred|unknown|observed_defect)|V4_RENDERER_FINGERPRINT=[0-9a-f]{16}|V4_RENDERER_GPU=[A-Z0-9_]{1,16}|V4_RENDERER_DRIVER=[a-z0-9_]{1,16}|V4_RENDERER_PCI=[0-9a-f]{4}:[0-9a-f]{4}|V4_RENDERER_TRIAL=(gallium_nine|dxvk2|dxvk1):(ACCEPTED_TEXTURE_[A-Z0-9_]{1,24}|NO_VULKAN_DRIVER|ICD_MISSING|NEEDS_HARDWARE_GL|ADAPTER_MISSING|PAYLOAD_MISSING|STAGING_FAILED|PASS|WINDOW|D3D9|ADAPTER|MODE|DEVICE|CLEAR|TARGET|READBACK|PRESENT|TIMEOUT|OUTPUT_LIMIT|NO_RESULT|EXEC_ERROR|DLL_IDENTITY|TEXTURE_[A-Z0-9_]{1,24})'
        emit_record 'V4 calibration' v4-calibration-status.txt 'V4_CALIBRATION=(TRIAL|REFERENCE|COMPARE|REUSED|OFF|MANUAL_RESOLUTION|SOFTWARE_GL|ERROR|TARGET_MET|FLOOR_MET|BELOW_FLOOR|CALIBRATION_UNAVAILABLE|NO_MODES|SINGLE_MODE)|V4_CALIBRATION_MODE=(NATIVE|[1-9][0-9]{2,4}x[1-9][0-9]{2,4})|V4_CALIBRATION_FORCED_ENGINE=(NONE|wined3d_gl|gallium_nine|dxvk2|dxvk1)'
        emit_record 'V4 calibration result' v4-calibration.txt 'V4_CALIBRATION_FINGERPRINT=[0-9a-f]{16}|V4_CALIBRATION_RENDERER=(wined3d_gl|gallium_nine|dxvk2|dxvk1)|V4_CALIBRATION_MODE=(NONE|[1-9][0-9]{2,4}x[1-9][0-9]{2,4})|V4_CALIBRATION_FPS=(NA|[0-9]{1,4}\.[0-9]{2})|V4_CALIBRATION_STATUS=(TARGET_MET|FLOOR_MET|BELOW_FLOOR|CALIBRATION_UNAVAILABLE|NO_MODES|SINGLE_MODE|MANUAL_RESOLUTION)|V4_CALIBRATION_ENGINE=(wined3d_gl|gallium_nine|dxvk2|dxvk1)'
        emit_record 'V4 calibration trials' v4-calibration-trials.txt 'V4_CALIBRATION_TRIAL=[1-9][0-9]{2,4}x[1-9][0-9]{2,4}:(UNSUPPORTED|NA|[0-9]{1,4}\.[0-9]{2}):[0-9]{1,4}:(NA|[1-9][0-9]{2,4}x[1-9][0-9]{2,4})|V4_CALIBRATION_TARGET=[0-9]{1,3}\.[0-9]{2}|V4_CALIBRATION_REFRESH=[0-9]{1,3}\.[0-9]{2}|V4_CALIBRATION_NATIVE=(NONE|[1-9][0-9]{2,4}x[1-9][0-9]{2,4})|V4_CALIBRATION_LADDER=(NONE|[1-9][0-9]{2,4}x[1-9][0-9]{2,4}(,[1-9][0-9]{2,4}x[1-9][0-9]{2,4}){0,11})|V4_CALIBRATION_(FRAME|REFERENCE)=[1-9][0-9]{2,4}x[1-9][0-9]{2,4}:(UNAVAILABLE|[0-9]{1,3}\.[0-9]:[0-9]{1,4}:[0-9]{1,3}\.[0-9]:[0-9]{1,3}\.[0-9])|V4_CALIBRATION_ENGINE_FPS=(wined3d_gl|gallium_nine|dxvk2|dxvk1):[1-9][0-9]{2,4}x[1-9][0-9]{2,4}:(FAILED|NA|[0-9]{1,4}\.[0-9]{2}):[0-9]{1,4}|V4_CALIBRATION_ENGINE_CHOICE=(wined3d_gl|gallium_nine|dxvk2|dxvk1)|V4_CALIBRATION_PICTURE=([1-9][0-9]{2,4}x[1-9][0-9]{2,4}|wined3d_gl|gallium_nine|dxvk2|dxvk1):(MATCH|MISMATCH|UNKNOWN):(NA|[0-9]{1,3}\.[0-9]{2}):(NA|[0-9]{1,3}\.[0-9]{2})'
        emit_record 'V4 graphics' v4-gpu.txt 'V4_GPU_BOOT=(STANDARD|AMDGPU_CIK)|V4_GPU_DRIVER=[A-Za-z0-9_.-]{1,32}|V4_GPU_RENDERER=[A-Za-z0-9 ().,/_+-]{1,96}'
        emit_record 'V4 native session' v4-launch.txt 'V4_(NATIVE_LAUNCH_STARTED|SESSION_FAILED)|V4_FAILURE_STEP=(START|PREPARE|INSTALL|REGISTRY|PREFERENCES|LAUNCH)|V4_FAILURE_CODE=[A-Za-z][A-Za-z0-9_]{0,63}'
        if [[ -f "$state/v4-refresh.txt" ]]; then
            emit_record 'V4 daily refresh' v4-refresh.txt 'V4_REFRESH_GRACEFUL_EXIT'
        fi
        emit_record 'V4 automatic relaunch' v4-relaunch.txt 'V4_RELAUNCH_COUNT=[0-9]{1,6}|V4_RELAUNCH_LAST_EXIT=(CLEAN|NONZERO)|V4_RELAUNCH_LIMIT'
        # Installer retry (067c5e2): present only if the first fresh install failed and was retried.
        emit_record 'Installer retry' install-retry.txt 'INSTALL_RETRY_(FRESH|PASS)|INSTALL_RETRY_REMOVED=[0-9]{1,4}|INSTALL_RETRY_(FIRST_STATUS|FAILED)=(INSTALL_[A-Z0-9_]{1,64})?'
        # Boot clock wizard (d778dcd): what the 10 s prompt did, and what the root helper set.
        emit_record 'V4 boot clock wizard' v4-clock-wizard.txt 'V4_CLOCK_(WIZARD|SETTINGS)=(FIRST_BOOT_SKIPPED|TIMEOUT|PROMPT_TIMEOUT|CANCELLED|NO_RESULT|REQUESTED|INVALID|ERROR)'
        emit_record 'V4 settings saved' v4-settings-return.txt 'MA3_(CLOSE_REQUESTED|CLOSE_REJECTED|CLOSE_FAILED|EXITED_FOR_SETTINGS)|SETTINGS_APPLIED_LIVE|SETTINGS_LIVE_APPLY_FAILED|V4_MASK=(CIRCLE|NONE)'
        emit_record 'V4 boot timing (seconds)' v4-boot-timing.txt 'V4_BOOT_(FIRMWARE|LOADER|KERNEL|INITRD|USERSPACE|TOTAL|SESSION)=[0-9]{1,5}(\.[0-9]{1,3})?|V4_BOOT_SLOW=[A-Za-z0-9@._-]{1,64}:[0-9]{1,5}(\.[0-9]{1,3})?'
        emit_record 'V4 clock screen' v4-clock-screen.txt 'V4_CLOCK_SCREEN=(NOT_TURNED|TURN_FAILED|TURNED (left|right|inverted)( RESTORE_FAILED)?)'
        emit_record 'V4 clock set' v4-clock.txt 'V4_CLOCK_SET=(FAILED|REJECTED|[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z)|V4_RTC_WRITE=(PASS|FAILED|UNAVAILABLE)'
        printf 'V4 commercial registration:\r\n'
        # Run closed-grammar report as the appliance user; no raw registry/config.
        reg=$(timeout 3 runuser -u aquarium -- python3 -I /usr/local/lib/fishtank-squared/registration-report-v4.py 2>/dev/null) || reg=
        if [[ -n $reg && ${#reg} -le 512 ]]; then
            while IFS= read -r line; do printf '%s\r\n' "$line"; done <<< "$reg"
        else
            printf 'Unavailable\r\n'
        fi
        emit_record 'Installation status' install-status.txt 'INSTALL_(COMPLETE|EXISTING_PRESERVED|PARTIAL_PREFIX_PRESERVED|PREPARED_WINE_MISSING|EULA_NOT_ACCEPTED|WINEBOOT_STARTED|WINE_SHUTDOWN_STARTED|WINE32_VERIFY_(STARTED|PASS)|ORIGINAL_INSTALLER_STARTED|FAILED_(CONFIG_STATUS|CONFIG_MOUNT|CONFIG_OPTIONS|INSTALLER_READABLE|INSTALLER_HASH|STAGING|LOCK|PREFIX_ABSENT|PREPARED_PACKAGES|PREPARED_CORE|INSTALL_TRANSACTION|WINE_PACKAGES|WINEBOOT|WINE32_FILES|WINE32_EXEC|ORIGINAL_INSTALLER|SCR_VERIFY|WINE_SHUTDOWN)_RC_[0-9]{1,3})'
        emit_record 'Prior immediate export' export-immediate.txt 'EXPORT_(START|PASS|FAILED_[A-Z_]+_RC_[0-9]{1,3})'
        emit_record 'Wine package inventory' wine-packages.txt '(wine|wine64|wine32:i386|libwine:(amd64|i386)|libgl1-mesa-dri:(amd64|i386)) [0-9][0-9A-Za-z.+:~\-]{0,63}'
        emit_record 'Wine shutdown result' wine-shutdown.txt 'WINE_(KILL|WAIT)_EXIT=[0-9]{1,3}'
        for record_stage in wineboot wine32 installer; do
            emit_record "Last $record_stage events" "$record_stage-events.txt" 'WINE_(STAGE_STARTED|STREAM_ENDED|EVENT_(STORAGE_FULL|STORAGE_IO|ACCESS_DENIED|WINE32_MISSING|KERNEL32_LOAD|DLL_LOAD|ILLEGAL_INSTRUCTION|EXCEPTION|MEMORY|DISPLAY|OLE_RPC|SETUPAPI|OTHER_ERROR))'
            emit_record "Last $record_stage result" "$record_stage-result.txt" 'WINE_(EXIT|FILTER_EXIT)=[0-9]{1,3}|WINE_ELAPSED_SECONDS=[0-9]{1,5}'
        done
    else
        printf 'Persistence diagnostic records unavailable\r\n'
    fi
    printf 'FISHTANK_EXPORT_COMPLETE\r\n'
} > "$tmp"
# The summary was capped at 4096 bytes and the whole export discarded when it
# grew past that: a T430 with full calibration records exported nothing at all
# (owner 2026-12-03). Allow 16 KiB, and if that is ever exceeded, publish a
# truncated summary with an explicit marker instead of nothing. Every line is
# already a fixed-grammar record, so a prefix cannot leak anything new.
stage=SIZE_LIMIT
if (( $(stat -c %s "$tmp") > 16384 )); then
    trunc=$(mktemp "$target/FTTRN.XXXXXXXX")
    { head -c 16300 -- "$tmp"; printf '\r\nFISHTANK_EXPORT_TRUNCATED\r\n'; } > "$trunc"
    mv -fT -- "$trunc" "$tmp"
fi
stage=SYNC_TEMP
sync -f "$tmp"
stage=PUBLISH
mv -fT -- "$tmp" "$target/fishtank.log"
tmp=
# Separate bounded CSV. Validation runs as aquarium; no arbitrary log copy.
stage=PERFORMANCE_EXPORT
perf_tmp=$(mktemp "$target/FTPERF.XXXXXXXX")
if timeout 4 runuser -u aquarium -- python3 -I /usr/local/lib/fishtank-squared/performance-v4.py --export > "$perf_tmp" && [[ -s "$perf_tmp" ]] && [[ $(stat -c %s "$perf_tmp") -le 524288 ]]; then
    if sync -f "$perf_tmp"; then mv -fT -- "$perf_tmp" "$target/performance.csv"; else rm -f -- "$perf_tmp"; fi
else
    rm -f -- "$perf_tmp"
    rm -f -- "$target/performance.csv"
fi
# Only the verified Live USB receives comparison thumbnails. Never read
# user-owned files as root or let optional pictures displace the log/CSV.
if [[ $config_identity == "same boot USB verified" ]]; then
    for name in baseline-wined3d gallium_nine dxvk1 dxvk2; do
        dest="$target/fish3-$name.png"
        read -r free unit < <(stat -f -c '%a %S' "$target") || break
        (( free * unit >= 1048576 )) || break
        tmp=$(mktemp "$target/FTIMG.XXXXXXXX") || break
        if timeout 2 runuser -u aquarium -- python3 -I /usr/local/lib/fishtank-squared/performance-v4.py --picture "$name" > "$tmp"; then
            if [[ -s $tmp ]]; then
                mv -fT -- "$tmp" "$dest" || true
            else
                rm -f -- "$dest" || true
            fi
        fi
        rm -f -- "$tmp" || true
        tmp=
    done
fi
stage=SYNC_FAT
sync -f "$target"
stage=UNMOUNT_WRITABLE
umount "$target"
mounted=0
