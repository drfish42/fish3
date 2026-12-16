#!/bin/bash
# Only the disposable builder sees this merged root. Keep both input layers intact.
set -Eeuo pipefail
base=$1
overlay=$2
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$work/root
unsquashfs -processors 2 -no-progress -strict-errors -no-xattrs -d "$root" "$base" etc usr lib lib64 >/dev/null
for tree in etc usr; do
    test -d "$root/$tree" && test ! -L "$root/$tree"
    cp -a "$overlay/$tree/." "$root/$tree/"
done
# Use the guest's exact glibc and include both 32-bit and 64-bit libraries.
mkdir -p "$root/var/cache/ldconfig"
chroot "$root" /usr/sbin/ldconfig -i -X
chroot "$root" /usr/sbin/ldconfig -p >"$work/list"
grep -Eq '=> .*/i386-linux-gnu/' "$work/list"
grep -Eq '=> .*/x86_64-linux-gnu/' "$work/list"
install -m 644 "$root/etc/ld.so.cache" "$overlay/etc/ld.so.cache"
(cd "$root" && sha256sum etc/ld.so.cache) >"$overlay/etc/fish3-cache.sha256"
install -m 755 "$(dirname "$0")/library-cache.sh" "$overlay/usr/local/lib/fishtank-squared/library-cache.sh"
dir=$overlay/etc/systemd/system/ldconfig.service.d
mkdir -p "$dir"
cat >"$dir/90-fish3.conf" <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/local/lib/fishtank-squared/library-cache.sh
UNIT
echo "FISH3_LIBRARY_CACHE_BUILT $(head -1 "$work/list")"
