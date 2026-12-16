#!/bin/bash
# Gut Tux size inventory (read-only): where the installed system's bytes go.
# Usage: size-inventory.sh INSTALLED_PACKAGE_DIR   (test-installed-appliance output)
# Prints SIZE_* lines; never fails the build.
set -uo pipefail
dir=$1
release=$(readlink -f "$dir/os/active")
mib() { awk -v b="$1" 'BEGIN { printf "%.1f", b / 1048576 }'; }
echo "SIZE_INVENTORY_BEGIN"
for file in "$release"/*; do
    printf 'SIZE_RELEASE_FILE %s %s MiB\n' "$(basename "$file")" "$(mib "$(stat -c %s "$file")")"
done
for file in "$dir"/*.ext4 "$dir"/*.fat "$dir"/*.img; do
    [[ -f $file ]] || continue
    printf 'SIZE_PAYLOAD %s allocated=%s MiB used=%s MiB\n' "$(basename "$file")" \
        "$(mib "$(stat -c %s "$file")")" "$(mib "$(( $(du -B1 "$file" | cut -f1) ))")"
done
if [[ -f $dir/state.ext4 ]]; then
    dumpe2fs -h "$dir/state.ext4" 2>/dev/null | awk -F: '/^Block count|^Free blocks|^Block size/ {gsub(/ /,"",$2); print "SIZE_STATE_" toupper(substr($1,1,5)) $1 "=" $2}' | tr ' ' '_'
fi
PYTHONPATH=/src/installer python3 - "$dir" <<'PY' || true
import sys
from pathlib import Path
import install_package
d = Path(sys.argv[1])
package = install_package.read(d, (d / "install-package.sha256").read_text().strip())
print(f"SIZE_MINIMUM_CAPACITY {package.minimum_capacity / 1e9:.2f} GB ({package.minimum_capacity / 2**30:.2f} GiB)")
for name, payload in package.payloads.items():
    print(f"SIZE_PACKAGE_PAYLOAD {name} {payload.size / 2**20:.1f} MiB")
print(f"SIZE_RELEASE_BYTES {package.release_bytes / 2**20:.1f} MiB")
PY
scratch=$(mktemp -d)
for squash in "$release"/filesystem.squashfs "$release"/zz-fishtank-demo.squashfs; do
    [[ -f $squash ]] || continue
    name=$(basename "$squash")
    unsquashfs -s "$squash" 2>/dev/null | awk -v n="$name" '/Filesystem size/ {print "SIZE_SQUASHFS " n " " $0}'
    if unsquashfs -d "$scratch/$name" "$squash" >/dev/null 2>&1; then
        printf 'SIZE_UNPACKED %s %s MiB\n' "$name" "$(mib "$(du -sb "$scratch/$name" | cut -f1)")"
        for top in usr/lib/x86_64-linux-gnu usr/lib/i386-linux-gnu usr/lib/firmware lib/firmware usr/lib/modules lib/modules \
                   usr/share usr/lib/wine opt usr/local usr/lib/python3 usr/share/locale usr/share/doc usr/share/fonts \
                   usr/share/icons var/cache var/lib/apt usr/lib/x86_64-linux-gnu/dri usr/lib/i386-linux-gnu/dri \
                   usr/lib/x86_64-linux-gnu/wine usr/lib/i386-linux-gnu/wine usr/bin; do
            [[ -d $scratch/$name/$top && ! -L $scratch/$name/$top ]] || continue
            printf 'SIZE_DIR %s /%s %s MiB\n' "$name" "$top" "$(mib "$(du -sb "$scratch/$name/$top" | cut -f1)")"
        done
        status=$scratch/$name/var/lib/dpkg/status
        if [[ -f $status ]]; then
            awk '/^Package:/ {p=$2} /^Architecture:/ {a=$2} /^Installed-Size:/ {print $2, p ":" a}' "$status" |
                sort -rn | head -45 | awk -v n="$name" '{printf "SIZE_PKG %s %s %.1f MiB\n", n, $2, $1/1024}'
            awk '/^Installed-Size:/ {s+=$2} END {printf "SIZE_PKG_TOTAL %.1f MiB\n", s/1024}' "$status"
        fi
        rm -rf "${scratch:?}/$name"
    fi
done
rm -rf "$scratch"
echo "SIZE_INVENTORY_END"
exit 0
