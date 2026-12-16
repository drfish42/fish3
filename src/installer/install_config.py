"""Transfer only approved initial files from the verified USB to a fresh FAT image."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from initial_config import copy
from install_console import installation_medium
from partitioned_disk import Payload
from prepared_disk import verified_template
from topology import device_number, snapshot


def source_config(source):
    for node in Path(source.sysfs_path).iterdir():
        marker = node / "partition"
        if not marker.is_file() or marker.read_text().strip() != "4":
            continue
        device = Path("/dev") / node.name
        info = device.lstat()
        number = device_number((node / "dev").read_text().strip())
        if not stat.S_ISBLK(info.st_mode) or number != (os.major(info.st_rdev), os.minor(info.st_rdev)):
            raise ValueError("unexpected USB configuration partition")
        kind = subprocess.check_output(["blkid", "-p", "-s", "TYPE", "-o", "value", str(device)],
                                       text=True, timeout=5).strip()
        label = subprocess.check_output(["blkid", "-p", "-s", "LABEL", "-o", "value", str(device)],
                                        text=True, timeout=5).strip()
        if (kind, label) == ("vfat", "FISHTANKCFG"):
            return device, number
    raise ValueError("original USB configuration unavailable")


@contextmanager
def verified_source_config(source):
    if installation_medium(snapshot()) != source:
        raise ValueError("original USB changed")
    device, number = source_config(source)
    mount = tempfile.mkdtemp(prefix="fishtank-source-config-", dir="/run")
    try:
        subprocess.run(["mount", "-t", "vfat", "-o", "ro,nosuid,nodev,noexec", "--", str(device), mount],
                       check=True, timeout=15)
        try:
            fields = subprocess.check_output(
                ["findmnt", "-rn", "-o", "MAJ:MIN,FSTYPE,OPTIONS", "--mountpoint", mount],
                text=True, timeout=5,
            ).split()
            if (len(fields) != 3 or fields[:2] != [f"{number[0]}:{number[1]}", "vfat"]
                    or "ro" not in fields[2].split(",")):
                raise ValueError("USB configuration mount changed")
            yield Path(mount)
        finally:
            subprocess.run(["umount", "--", mount], check=True, timeout=15)
    finally:
        os.rmdir(mount)


def copy_configuration(source, destination):
    with verified_source_config(source) as mount:
        copy(mount, destination)


@contextmanager
def configured_package(package, source):
    config = package.payloads["config"]
    with tempfile.TemporaryDirectory(prefix="fishtank-install-config-", dir="/run") as staging:
        path = Path(staging)
        approved = path / "approved"
        approved.mkdir(mode=0o700)
        copy_configuration(source, approved)
        fresh = path / "config.fat"
        with verified_template(config.path, config.size, config.sha256) as pristine:
            with fresh.open("xb") as output:
                shutil.copyfileobj(pristine, output)
        installer = approved / "MarineAquarium3.exe"
        if installer.is_file():
            with installer.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
            if digest != "e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5":
                raise ValueError("The supplied MA3 installer does not match the supported official version")
        for name in ("settings.ini", "license.txt", "MarineAquarium3.exe"):
            entry = approved / name
            if entry.is_file():
                subprocess.run(["mcopy", "-o", "-i", str(fresh), str(entry), f"::{name}"],
                               check=True, timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with fresh.open("rb") as finished:
            digest = hashlib.file_digest(finished, "sha256").hexdigest()
        yield replace(package, payloads={**package.payloads, "config": Payload(fresh, config.size, digest)})
