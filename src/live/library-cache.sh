#!/bin/sh
# The installer has an extra library overlay. Safe mode also uses stock behavior.
set -eu
cd /
if [ ! -e /etc/systemd/system/fishtank-install.service ] &&
   ! grep -qw nomodeset /proc/cmdline &&
   sha256sum --check --status /etc/fish3-cache.sha256; then
    touch /run/fish3-library-cache-ok
    exit 0
fi
exec /sbin/ldconfig -X
