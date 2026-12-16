#!/usr/bin/env bash
# Bounded, local-only diagnostics. Never read Wine registry or capture screen/input.
set -u
umask 077
state="${FISHTANK_STATE:?}"
mountpoint -q "$state" || exit 1
dir="$state/diagnostics"
[[ ! -L "$dir" ]] || exit 1
mkdir -p -m 700 "$dir" || exit 1
[[ -d "$dir" && -O "$dir" ]] || exit 1
# Retain four fixed-size slots, each at most 4 MiB; no continuous disk writes.
for n in 3 2 1; do
  prev=$((n-1))
  [[ ! -L "$dir/session.$prev.log" && ! -L "$dir/session.$n.log" ]] || exit 1
  [[ ! -f "$dir/session.$prev.log" ]] || mv -f "$dir/session.$prev.log" "$dir/session.$n.log"
done
log="$dir/session.0.log"
[[ ! -L "$log" ]] || exit 1
# head drains only the bounded prefix; diagnostics run in an independent subshell.
{
  printf 'FISHTANK_SESSION_START %s\n' "$(date -Is)"
  printf 'Uptime: '; cat /proc/uptime
  printf '\n--- Memory ---\n'; free -m
  timeout 45 bash /usr/local/lib/fishtank-squared/diagnose.sh
  printf '\n--- Thermal zones (millidegrees C) ---\n'
  for zone in /sys/class/thermal/thermal_zone*; do
    [[ -r "$zone/temp" ]] || continue
    printf '%s ' "${zone##*/}"; cat "$zone/type" "$zone/temp"
  done
  printf '\n--- Xorg log ---\n'
  for f in "$HOME/.local/share/xorg/Xorg.0.log" /var/log/Xorg.0.log; do
    [[ ! -r "$f" ]] || tail -c 262144 "$f"
  done
  printf '\n--- Kernel journal (if accessible) ---\n'
  timeout 10 journalctl -b -k --no-pager -n 300 2>&1
  printf '\nFISHTANK_DIAGNOSTICS_COMPLETE\n'
} 2>&1 | head -c 4194304 > "$log"
