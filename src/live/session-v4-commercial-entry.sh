#!/usr/bin/env bash
# V4 commercial-capable entry for a separately qualified combined image.
set -uo pipefail
export FISHTANK_STATE="$HOME/.local/share/fishtank-squared"
lib=/usr/local/lib/fishtank-squared
state=$FISHTANK_STATE
if [[ -r "$lib/appliance-settings-v4.py" && -r /etc/xdg/openbox/rc.xml ]]; then
  runtime_config=$(mktemp)
  if python3 -I "$lib/appliance-settings-v4.py" --openbox-config /etc/xdg/openbox/rc.xml "$runtime_config"; then
    openbox --config-file "$runtime_config" &
  else
    openbox &
  fi
else
  openbox &
fi
xsetroot -solid black
xset s off -dpms s noblank || true
if ! mountpoint -q "$state"; then
  exec xterm -e bash -c 'echo "Persistent USB state unavailable. No install performed."; read -r'
fi
bash "$lib/log-session.sh" &
# Boot stage timing for fishtank.log (owner, Dec 2026: long dark wait from USB).
if [[ -r "$lib/boot-timing-v4.py" ]]; then
  python3 -I "$lib/boot-timing-v4.py" "$state" >/dev/null 2>&1 &
fi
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
# Graphics evidence for fishtank.log (owner AMD t520 test, 2026-11-28): kernel DRM driver
# (i915, radeon, amdgpu, simple-framebuffer ...) and the Mesa renderer string (llvmpipe means
# software rendering). Fixed fields, sanitized characters, bounded length.
{
  drv=""
  for c in /sys/class/drm/card[0-9]; do
    if [[ -L "$c/device/driver" ]]; then drv=$(basename "$(readlink -f "$c/device/driver")"); break; fi
  done
  ren=$(timeout 10 glxinfo -B 2>/dev/null | sed -n "s/^OpenGL renderer string: //p" | head -n 1 | tr -cd "A-Za-z0-9 ().,/_+-" | cut -c1-96)
  boot=STANDARD
  if grep -qw "radeon.cik_support=0" /proc/cmdline && grep -qw "amdgpu.cik_support=1" /proc/cmdline; then boot=AMDGPU_CIK; fi
  printf "V4_GPU_BOOT=%s\n" "$boot"
  printf 'V4_GPU_DRIVER=%s\nV4_GPU_RENDERER=%s\n' "$(printf '%s' "${drv:-NONE}" | tr -cd 'A-Za-z0-9_.-' | cut -c1-32)" "${ren:-UNKNOWN}"
} > "$state/v4-gpu.txt" 2>/dev/null || true
# Write fishtank.log to the FAT partition while running, not only at a clean
# shutdown: the appliance is normally just unplugged (owner, Rock Pi X 2026-11-27).
# The existing fishtank-export-now.path runs the exporter in immediate mode.
# First at ~7 min (after first-boot install, registration and the one-time MA3
# relaunch, so the export's disk work never overlaps that window; run 46082969980),
# then ~12 min, then every 30 minutes. One fixed-size file, replaced each time.
(
  n=0
  for wait in 420 300; do
    sleep "$wait"; n=$((n+1)); printf 'REQUEST %s\n' "$n" > "$state/export-request.txt"
  done
  while sleep 1800; do n=$((n+1)); printf 'REQUEST %s\n' "$n" > "$state/export-request.txt"; done
) &
# Optional clock check (owner 2026-11-27): shown for 10 s every boot before MA3;
# any key opens a date/time prompt. Bounded so the aquarium always starts.
# On a turned screen (bar panel) show it upright with the last boot's turn, then turn
# back to normal so the session's display step is unchanged (owner, 2026-11-28).
turn=$(python3 -I "$lib/clock-wizard-v4.py" --screen-turn 2>/dev/null || true)
clock_screen=NOT_TURNED
if [[ "$turn" =~ ^([A-Za-z0-9-]{1,24})\ (left|right|inverted)$ ]]; then
  clock_output=${BASH_REMATCH[1]} clock_turn=${BASH_REMATCH[2]}
  if timeout 15 xrandr --output "$clock_output" --rotate "$clock_turn"; then
    clock_screen="TURNED $clock_turn"
  else
    clock_screen=TURN_FAILED
  fi
fi
# Fish³ clock screens (Tk, Dec 2026); exit 70 = no Tk, use the xterm wizard.
clock_status=0
timeout 150 python3 -I "$lib/clock-screen-v4.py" || clock_status=$?
if [[ $clock_status == 70 || ! -f $lib/clock-screen-v4.py ]]; then
  timeout 150 xterm -fa Monospace -fs 16 -geometry 64x12+40+40 -e python3 -I "$lib/clock-wizard-v4.py" || true
fi
if [[ "$clock_screen" == TURNED* ]]; then
  timeout 15 xrandr --output "$clock_output" --rotate normal || clock_screen="$clock_screen RESTORE_FAILED"
fi
printf 'V4_CLOCK_SCREEN=%s\n' "$clock_screen" > "$state/v4-clock-screen.txt" 2>/dev/null || true
exec python3 -I "$lib/session-commercial-v4.py"
