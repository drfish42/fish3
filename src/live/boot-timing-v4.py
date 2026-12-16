#!/usr/bin/env python3
"""Boot stage timing for fishtank.log (owner, Dec 2026: a dark couple of minutes
when booting from USB). Records the uptime when the aquarium session starts,
then systemd's own stage split and the three slowest units once boot has
finished. Fixed fields only; never fails the session."""
import re
import subprocess
import sys
import time
from pathlib import Path

STAGES = ("firmware", "loader", "kernel", "initrd", "userspace")


def seconds(text):
    """'1min 2.345s', '345ms', '2.1s', '1h 2min 3s' -> float seconds, or None."""
    total, found = 0.0, False
    for value, unit in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(h|min|ms|us|s)\b", text):
        total += float(value) * {"h": 3600, "min": 60, "s": 1, "ms": 0.001, "us": 0.000001}[unit]
        found = True
    return round(total, 3) if found else None


def stages(summary):
    """'Startup finished in 3.2s (firmware) + ... = 42.3s' -> {stage: seconds, total: seconds}."""
    result = {}
    for part, stage in re.findall(r"((?:[0-9.]+\s*(?:h|min|ms|us|s)\s*)+)\(([a-z]+)\)", summary):
        if stage in STAGES:
            result[stage] = seconds(part)
    total = re.search(r"=\s*((?:[0-9.]+\s*(?:h|min|ms|us|s)\s*)+)", summary)
    if total:
        result["total"] = seconds(total[1])
    return result


def slowest(blame, count=3):
    rows = []
    for line in blame.splitlines():
        match = re.match(r"\s*((?:[0-9.]+\s*(?:h|min|ms|us|s)\s*)+)\s+([A-Za-z0-9@._-]{1,64})$", line)
        if match:
            rows.append((match[2], seconds(match[1])))
    return rows[:count]


def lines(session_uptime, summary, blame):
    out = [f"V4_BOOT_SESSION={session_uptime:.1f}"]
    for stage, value in stages(summary).items():
        out.append(f"V4_BOOT_{stage.upper()}={value:g}")
    out += [f"V4_BOOT_SLOW={unit}:{value:g}" for unit, value in slowest(blame)]
    return out


def main(state):
    path = Path(state) / "v4-boot-timing.txt"
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0
    summary = blame = ""
    for _ in range(18):   # boot may still be finishing when the session starts
        try:
            done = subprocess.run(["systemd-analyze"], capture_output=True, text=True, timeout=20)
            if done.returncode == 0 and "Startup finished" in done.stdout:
                summary = done.stdout
                blame = subprocess.run(["systemd-analyze", "blame", "--no-pager"], capture_output=True,
                                       text=True, timeout=20).stdout
                break
        except (OSError, subprocess.SubprocessError):
            break
        time.sleep(10)
    try:
        path.write_text("\n".join(lines(uptime, summary, blame)) + "\n", encoding="ascii")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]) if len(sys.argv) == 2 else 64)
