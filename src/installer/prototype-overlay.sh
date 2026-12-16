#!/bin/bash
# Add the dependency closure of the lightweight settings window to a fixture.
set -Eeuo pipefail
output=$1
lib="$output/usr/local/lib/fishtank-squared"
mkdir -p "$lib"
for name in appliance-settings-v4.py session-lifecycle-v4.py; do
    install -m 644 "/src/live/$name" "$lib/$name"
done
bash /src/installer/tk-closure.sh "$output"
