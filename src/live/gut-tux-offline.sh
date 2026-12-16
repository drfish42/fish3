#!/bin/bash
# Keep local IPC and loopback. Default-deny all other IPv4/IPv6 traffic.
set -Eeuo pipefail
overlay=$1
units="$overlay/etc/systemd/system"
mkdir -p "$units/sysinit.target.wants"
cat > "$overlay/etc/nftables.conf" <<'RULES'
table inet fish3 {
    chain input {
        type filter hook input priority filter; policy drop;
        iifname "lo" accept
    }
    chain forward {
        type filter hook forward priority filter; policy drop;
    }
    chain output {
        type filter hook output priority filter; policy drop;
        oifname "lo" accept
    }
}
RULES
ln -s /usr/lib/systemd/system/nftables.service "$units/sysinit.target.wants/nftables.service"
