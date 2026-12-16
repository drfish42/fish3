#!/bin/sh
# FishCube boot notice on the text console (owner, Dec 2026, T520: a dark couple
# of minutes after the boot menu when starting from USB). Plain ASCII: the
# console font has no superscript 3. Never fails the boot.
[ -w /dev/tty1 ] || exit 0
# Rotate only the active text console on a known portrait framebuffer.
# No change to firmware, graphics mode, or subsequent X rotation.
rotate=/sys/class/graphics/fbcon/rotate
size=/sys/class/graphics/fb0/virtual_size
if [ -w "$rotate" ] && [ -r "$size" ] && [ "$(cat "$rotate" 2>/dev/null)" = 0 ]; then
    if IFS=, read -r width height < "$size" && [ "$width" -gt 0 ] && [ "$height" -gt "$width" ]; then
        printf '1\n' > "$rotate" 2>/dev/null || :
    fi
fi
{
    printf '\033[2J\033[H\033[?25l\n\n\n'
    printf '      FishCube is starting.\n\n'
    printf '      From a USB stick the screen can stay like this for a minute or two.\n'
} > /dev/tty1 2>/dev/null
exit 0
