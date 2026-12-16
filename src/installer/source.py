"""Resolve the verified, read-only live medium to its whole USB disk."""
from pathlib import Path
import subprocess

from topology import device_number, device_path

MEDIA = ("/run/live/medium", "/lib/live/mount/medium", "/run/live/mount/medium")


def source_disk(disks, media=MEDIA, sysroot=Path("/sys"), run=subprocess.run):
    found = set()
    try:
        for path in media:
            result = run(["findmnt", "-rn", "-o", "MAJ:MIN,FSTYPE,OPTIONS",
                          "--mountpoint", path], text=True, capture_output=True, timeout=3)
            if result.returncode == 1 and not result.stdout:
                continue
            if result.returncode != 0:
                return None
            number, kind, options = result.stdout.split()
            if kind != "iso9660" or "ro" not in options.split(","):
                return None
            if not (Path(path) / "live/zz-fishtank-demo.squashfs").is_file():
                return None
            node = device_path(sysroot, device_number(number))
            disk = node.parent if (node / "partition").is_file() else node
            if not any((part / "subsystem").is_symlink()
                       and (part / "subsystem").resolve().name == "usb"
                       for part in (disk, *disk.parents) if part.is_relative_to(sysroot / "devices")):
                return None
            found.add((device_number((disk / "dev").read_text().strip()), str(disk)))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if len(found) != 1:
        return None
    number, path = found.pop()
    matches = [disk for disk in disks if disk.device_number == number and disk.sysfs_path == path]
    return matches[0] if len(matches) == 1 and matches[0].topology_complete else None
