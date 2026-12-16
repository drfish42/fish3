#!/bin/bash
# Assemble the Fish³ GRUB theme assets in OUTDIR (logo, title image, fonts).
# Usage: fish3-grub-theme.sh OUTDIR TITLE_PNG
# Prints one "role=file:font name" argument per line for the menu generators.
set -Eeuo pipefail
out=$1
title=$2
assets=/src/installer/fish3-theme
mkdir -p "$out"
cp "$assets/logo.png" "$assets/sel_c.png" "$out/"
cp "$title" "$out/title.png"
cp /usr/share/grub/unicode.pf2 "$out/unicode.pf2"
ttf=/usr/share/fonts/truetype/dejavu
if command -v grub-mkfont >/dev/null && [[ -f $ttf/DejaVuSans.ttf ]]; then
    # Explicit ranges: ASCII, Latin-1 and the arrows. Menu text avoids ³
    # anyway: the name is part of title.png.
    range=0x20-0x7E,0xA0-0xFF,0x2190-0x2193,0x25B6-0x25B6
    grub-mkfont -r "$range" -s 26 -o "$out/item.pf2" "$ttf/DejaVuSans.ttf" >&2
    grub-mkfont -r "$range" -s 18 -o "$out/small.pf2" "$ttf/DejaVuSans.ttf" >&2
    for role in item small; do
        printf '%s=%s.pf2:%s\n' "$role" "$role" "$(python3 /src/installer/pf2_glyphs.py --name "$out/$role.pf2")"
    done
else
    echo FISH3_GRUB_FONTS_FALLBACK_UNIFONT >&2
    printf 'item=unicode.pf2:Unifont Regular 16\nsmall=unicode.pf2:Unifont Regular 16\n'
fi
