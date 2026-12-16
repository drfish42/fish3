#!/usr/bin/env python3
"""Inventory network exposure in an isolated disposable appliance VM."""
import argparse
import ipaddress
from pathlib import Path
import re
import selectors
import shlex
import subprocess
import time


TERMINAL_ESCAPE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")

def read_until(guest, marker, *, timeout, command=None):
    output = bytearray()
    deadline = time.monotonic() + timeout
    next_send = 0
    with selectors.DefaultSelector() as poller:
        poller.register(guest.stdout, selectors.EVENT_READ)
        while deadline > time.monotonic():
            if command is not None and time.monotonic() >= next_send:
                guest.stdin.write(command)
                next_send = time.monotonic() + 2
            if not poller.select(min(2, max(0, deadline - time.monotonic()))):
                continue
            data = guest.stdout.read(65536)
            if not data:
                break
            output.extend(data)
            normalized = TERMINAL_ESCAPE.sub(b"", output).replace(b"\r", b"")
            if marker in normalized.splitlines():
                return normalized.decode(errors="replace")
    raise RuntimeError(f"Guest report did not reach {marker.decode()}: {output[-4000:]!r}")


def audit(disk, kernel, initrd, boot_config, installed, check_cache=False):
    # Use the product's kernel arguments. Only the disposable VM gets a serial
    # diagnostic console, a private NIC with no forwarding, and a write overlay.
    line = next(line for line in boot_config.read_text().splitlines()
                if line.lstrip().startswith(("linux ", "linux\t", "linuxefi ")))
    args = [token for token in shlex.split(line)[2:] if not token.startswith("findiso=")]
    if "boot=live" not in args:
        raise ValueError("expected an appliance boot command")
    args.append("systemd.debug_shell=ttyS0")
    devices = ["-device", "nvme,drive=appliance,serial=FISH3NETWORKAUDIT"] if installed else [
        "-device", "qemu-xhci", "-device", "usb-storage,drive=appliance,removable=on",
    ]
    qemu = [
        "qemu-system-x86_64", "-accel", "tcg", "-machine", "q35", "-smp", "2", "-m", "2048",
        "-display", "none", "-serial", "stdio", "-monitor", "none", "-no-reboot",
        "-kernel", str(kernel), "-initrd", str(initrd), "-append", " ".join(args),
        "-drive", f"if=none,id=appliance,format=raw,snapshot=on,file={disk}",
        *devices, "-netdev", "user,id=isolated,restrict=on", "-device", "e1000,netdev=isolated",
    ]
    readiness = b"systemctl is-active --quiet multi-user.target"
    if "fishtank.action=install" in args:
        # The foreground oneshot stays in ExecStart while it presents the
        # installer. Its target reaches active only after the installer exits.
        readiness = b'test "$(systemctl show -p SubState --value fishtank-install.service)" = start'
    readiness += b" && echo FISH3_NETWORK_READY\n"
    with subprocess.Popen(qemu, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as guest:
        try:
            read_until(guest, b"FISH3_NETWORK_READY", timeout=300, command=readiness)
            guest.stdin.write(
                b"sleep 60; echo FISH3_NETWORK_LINK; ip -br link; echo FISH3_ADDRESS; ip -br address; "
                b"echo FISH3_ROUTES; ip route && ip -6 route && echo FISH3_ROUTES_END; "
                b"echo FISH3_COUNTERS; for d in /sys/class/net/*; do [ \"$d\" = /sys/class/net/lo ] || "
                b"cat $d/statistics/tx_packets; done; echo FISH3_FILTER; "
                b"systemctl is-active --quiet nftables && nft list table inet fish3 && echo FISH3_FILTER_END; "
                b"echo FISH3_NETWORK_UNITS; systemctl list-sockets --no-legend --no-pager; "
                b"echo FISH3_NETWORK_SOCKETS; ss -H -lntup; result=$?; "
                b"echo FISH3_NETWORK_SOCKETS_END; echo FISH3_NETWORK_RESULT=$result\n"
            )
            report = read_until(guest, b"FISH3_NETWORK_RESULT=0", timeout=120)
            if "fishtank.action=install" not in args:
                # Observe only. The firmware boots still have to perform both
                # real power actions from Settings on disposable VM copies.
                guest.stdin.write(
                    b"echo; echo FISH3_POWER_BEGIN; "
                    b"for u in fish3-power.service fish3-reboot.path fish3-poweroff.path; do "
                    b"systemctl show --no-pager $u -p Id -p ActiveState -p SubState; done; "
                    b"stat -c 'owner=%U mode=%a' /run/fish3-power; "
                    b"echo FISH3_POWER_END\n"
                )
                power = read_until(guest, b"FISH3_POWER_END", timeout=30)
                check_power(power)
                if check_cache:
                    # Rebuild only into /run on the disposable guest. Compare
                    # the ordered sonames, ABIs and paths, excluding cache title.
                    guest.stdin.write(
                        b"echo; (set -e; export LC_ALL=C; "
                        b"test -f /run/fish3-library-cache-ok; "
                        b"/sbin/ldconfig -i -X -C /run/fish3-fresh.cache; "
                        b"/sbin/ldconfig -p >/run/prebuilt.list; "
                        b"/sbin/ldconfig -p -C /run/fish3-fresh.cache >/run/fresh.list; "
                        b"sed -i 1d /run/prebuilt.list /run/fresh.list; "
                        b"test -s /run/prebuilt.list; cmp /run/prebuilt.list /run/fresh.list); "
                        b"echo FISH3_CACHE_RESULT=$?; echo FISH3_CACHE_END\n"
                    )
                    cache = read_until(guest, b"FISH3_CACHE_END", timeout=150)
                    if "FISH3_CACHE_RESULT=0" not in cache.splitlines():
                        raise RuntimeError("Prebuilt cache unused or inconsistent: " + cache[-800:])
                    print("FISH3_PREBUILT_LIBRARY_CACHE_MATCH")
        finally:
            guest.terminate()
            try:
                guest.wait(timeout=20)
            except subprocess.TimeoutExpired:
                guest.kill()
                guest.wait()
    check_report(report)


def check_power(report):
    lines = report.splitlines()
    data = lines[lines.index("FISH3_POWER_BEGIN") + 1:lines.index("FISH3_POWER_END")]
    print("FISH3_POWER_STATE", " ".join(data), flush=True)
    if (sorted(x for x in data if x.startswith("Id=")) !=
            ["Id=fish3-power.service", "Id=fish3-poweroff.path", "Id=fish3-reboot.path"]
            or data.count("ActiveState=active") != 3
            or data.count("SubState=waiting") != 2
            or "owner=aquarium mode=700" not in data):
        raise RuntimeError("Power request service, watchers or private directory unavailable")
    print("FISH3_POWER_WATCHERS_READY")


def check_report(report):
    lines = report.splitlines()
    begin = lines.index("FISH3_NETWORK_LINK")
    units = lines.index("FISH3_NETWORK_UNITS")
    sockets = lines.index("FISH3_NETWORK_SOCKETS")
    end = lines.index("FISH3_NETWORK_SOCKETS_END")
    print("\n".join(lines[begin:end + 1]))
    if not any("52:54:00:" in line for line in lines[begin:units]):
        raise RuntimeError("The VM NIC was not enumerated")
    if not any(line.startswith("lo ") and "127.0.0.1/8" in line for line in lines[begin:units]):
        raise RuntimeError("The VM IPv4 loopback address was missing")
    addresses = lines.index("FISH3_ADDRESS")
    routes = lines.index("FISH3_ROUTES")
    counters = lines.index("FISH3_COUNTERS")
    firewall = lines.index("FISH3_FILTER")
    if lines.index("FISH3_ROUTES_END") != routes + 1:
        raise RuntimeError("Non-loopback route present")
    links = [row.split() for row in lines[begin+1:addresses] if row.strip()]
    external = {row[0] for row in links if row[0] != "lo"}
    if not external or any(row[1] != "DOWN" for row in links if row[0] in external):
        raise RuntimeError("External link is up or test device absent")
    addr = [row.split() for row in lines[addresses+1:routes] if row.strip()]
    outside = [row for row in addr if row[0] != "lo"]
    if {row[0] for row in outside} != external or any(len(row) != 2 for row in outside):
        raise RuntimeError("External address present or incomplete address report")
    if lines[counters+1:firewall] != ["0"] * len(external):
        raise RuntimeError("External packet transmitted or missing packet counters")
    rules = " ".join(" ".join(lines[firewall+1:lines.index("FISH3_FILTER_END")]).split())
    expected = ('table inet fish3 { chain input { type filter hook input priority filter; policy drop; '
                'iifname "lo" accept } chain forward { type filter hook forward priority filter; policy drop; } '
                'chain output { type filter hook output priority filter; policy drop; oifname "lo" accept } }')
    if rules != expected:
        raise RuntimeError("Unexpected or inactive offline firewall")
    print("GUT_TUX_VM_OFFLINE_FILTER_NO_EXTERNAL_ADDRESS_ROUTE_OR_TX")
    for socket in lines[sockets + 1:end]:
        endpoint = socket.split()[4]
        host = endpoint.rsplit(":", 1)[0].strip("[]").split("%", 1)[0]
        if host == "*":
            raise RuntimeError("Wildcard TCP or UDP socket: " + socket)
        address = ipaddress.ip_address(host)
        mapped = getattr(address, "ipv4_mapped", None)
        if not (mapped or address).is_loopback:
            raise RuntimeError("Non-loopback TCP or UDP socket: " + socket)
    print("GUT_TUX_VM_NO_EXTERNAL_TCP_UDP_LISTENERS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("disk", type=Path)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("initrd", type=Path)
    parser.add_argument("boot_config", type=Path)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--check-cache", action="store_true")
    options = parser.parse_args()
    audit(options.disk, options.kernel, options.initrd, options.boot_config, options.installed, options.check_cache)
