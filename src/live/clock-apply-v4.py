#!/usr/bin/env python3
"""Root side of the boot clock wizard: one fixed-format request, fixed commands.

Started by fishtank-clock.path when the session user writes clock-request.txt.
Accepts exactly 'SET <10-digit UTC epoch>' within 2024..2099, then runs
`date -u -s @<epoch>` and `hwclock -w` with fixed arguments (the RTC keeps the
image's existing /etc/adjtime convention). Never follows symlinks in the user's
directory, never evaluates the file, writes one result file for the wizard.
"""
import datetime
import os
from pathlib import Path
import re
import subprocess
import sys

STATE = Path("/home/aquarium/.local/share/fishtank-squared")
REQUEST = re.compile(rb"SET ([0-9]{10})\n?")
MIN_EPOCH = 1704067200   # 2024-01-01 UTC
MAX_EPOCH = 4102358400   # 2099-12-31 UTC
DATE = "/usr/bin/date"
HWCLOCK = "/usr/sbin/hwclock"

def read_request(state):
    path = state / "clock-request.txt"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "ABSENT"
    except OSError:
        return None
    try:
        data = os.read(fd, 32)
    finally:
        os.close(fd)
    try:
        path.unlink()
    except OSError:
        pass
    m = REQUEST.fullmatch(data)
    if not m:
        return None
    epoch = int(m.group(1))
    return epoch if MIN_EPOCH <= epoch <= MAX_EPOCH else None

def write_result(state, lines, name="clock-result.txt"):
    path = state / name
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write("".join(line + "\n" for line in lines))

def apply(epoch, run=subprocess.run, hwclock=HWCLOCK):
    lines = []
    ok = run([DATE, "-u", "-s", "@%d" % epoch], stdin=subprocess.DEVNULL,
             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    if not ok:
        return ["V4_CLOCK_SET=FAILED"]
    lines.append("V4_CLOCK_SET=" + datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"))
    if not os.path.exists(hwclock):
        lines.append("V4_RTC_WRITE=UNAVAILABLE")
        return lines
    try:
        rc = run([hwclock, "-w"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, timeout=20).returncode
    except subprocess.TimeoutExpired:
        rc = 1
    lines.append("V4_RTC_WRITE=" + ("PASS" if rc == 0 else "FAILED"))
    return lines

def main(state=STATE, run=subprocess.run):
    if os.geteuid() != 0:
        return 64
    epoch = read_request(state)
    if epoch == "ABSENT":
        # Re-trigger after our own unlink, or a spurious start: leave the result alone.
        return 0
    lines = ["V4_CLOCK_SET=REJECTED"] if epoch is None else apply(epoch, run)
    write_result(state, lines)                 # read by the wizard
    try:
        write_result(state, lines, "v4-clock.txt")  # kept for fishtank.log
    except OSError:
        pass
    return 0

if __name__ == "__main__":
    sys.exit(main())
