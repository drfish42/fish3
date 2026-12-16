#!/bin/bash
# Fish³ installer front end: the graphical installer as the only X client,
# falling back to the verified text console when X or Tk cannot start.
set -u
lib=/usr/local/lib/fishtank-installer
status=/run/fish3-installer-gui
rm -f "$status"
if command -v xinit >/dev/null 2>&1; then
    xinit /usr/bin/python3 "$lib/install_gui.py" -- :0 vt1 -nolisten tcp -keeptty -quiet \
        >/run/fish3-installer-xinit.log 2>&1
fi
if [[ -s $status ]]; then
    exit 0
fi
printf '\nThe graphical installer could not start; using the text installer.\n\n'
exec /usr/bin/python3 "$lib/install_console.py"
