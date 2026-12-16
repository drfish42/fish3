"""Offline release activation selected explicitly on an installation USB."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

import install_package
from install_console import PACKAGE, PIN, ConsoleProgress, installation_medium
from installation import ROLES, recognize, unique
from offline_upgrade import activate, read_settings
from install_config import verified_source_config
from releases import resolve, verify
from target_policy import eligible
from topology import device_number, snapshot


def observed_roles(disk):
    devices = {}
    ids = {}
    for node in Path(disk.sysfs_path).iterdir():
        marker = node / "partition"
        if not marker.is_file():
            continue
        number = int(marker.read_text())
        if number not in ROLES.values():
            continue
        device = Path("/dev") / node.name
        info = device.lstat()
        number_pair = device_number((node / "dev").read_text().strip())
        if not stat.S_ISBLK(info.st_mode) or number_pair != (os.major(info.st_rdev), os.minor(info.st_rdev)):
            raise ValueError("unexpected installed partition")
        ids[number] = subprocess.check_output(
            ["blkid", "-p", "-s", "PART_ENTRY_UUID", "-o", "value", str(device)], text=True,
            timeout=5, stderr=subprocess.DEVNULL,
        ).strip()
        devices[number] = (device, number_pair)
    if set(devices) != set(ROLES.values()):
        raise ValueError("incomplete installed layout")
    return devices[ROLES["releases"]], ids


@contextmanager
def release_mount(device, options, number_pair=None):
    temporary = tempfile.mkdtemp(prefix="fishtank-release-", dir="/run")
    mounted = False
    try:
        command = ["mount", "--no-canonicalize", "-t", "ext4", "-o", options, "--"]
        if number_pair is None:
            subprocess.run([*command, str(device), temporary], check=True, timeout=30,
                           stderr=subprocess.DEVNULL)
        else:
            descriptor = os.open(device, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISBLK(info.st_mode) or number_pair != (os.major(info.st_rdev), os.minor(info.st_rdev)):
                    raise ValueError("release partition changed")
                subprocess.run([*command, f"/proc/self/fd/{descriptor}", temporary],
                               check=True, timeout=30, pass_fds=(descriptor,), stderr=subprocess.DEVNULL)
            finally:
                os.close(descriptor)
        mounted = True
        yield Path(temporary)
    finally:
        if mounted:
            subprocess.run(["umount", "--", temporary], check=True, timeout=30)
        os.rmdir(temporary)


def verify_mount(path, number_pair):
    output = subprocess.check_output(
        ["findmnt", "-rn", "-o", "MAJ:MIN,FSTYPE", "--mountpoint", str(path)],
        text=True, timeout=5,
    ).split()
    if output != [f"{number_pair[0]}:{number_pair[1]}", "ext4"]:
        raise ValueError("mounted release volume changed")


@contextmanager
def incoming_release(package, progress):
    payload = package.payloads["releases"]
    if progress:
        progress("Verifying the incoming release")
    if package.release_id is not None:
        incoming = payload.path.parent / "release"
        if incoming.is_symlink() or not incoming.is_dir():
            raise ValueError("invalid compact release directory")
        verify(incoming, package.release_id, progress)
        yield incoming, package.release_id
    else:
        with release_mount(payload.path, "loop,ro,noload,nosuid,nodev,noexec") as bundle:
            expected = resolve(bundle, "active", progress)
            yield bundle / "releases" / expected, expected


def installed_choices(boot):
    disks = snapshot()
    if installation_medium(disks) != boot:
        return ()
    choices = []
    for disk in eligible(boot.device_number, disks):
        try:
            (device, number_pair), ids = observed_roles(disk)
            with release_mount(device, "ro,noload,nosuid,nodev,noexec", number_pair) as root:
                verify_mount(root, number_pair)
                choices.append(recognize(disk, root, ids))
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return unique(choices)


def confirm(choices):
    if not choices:
        print("No verified Fishtank installation is available to upgrade.")
        return None
    for index, item in enumerate(choices, 1):
        disk = item.disk
        print(f"{index}. {disk.model}  {disk.capacity:,} bytes  {disk.persistent_id}")
    print("Enter an installation number, or press Enter to cancel.")
    try:
        answer = input()
        if answer not in {str(index) for index in range(1, len(choices) + 1)}:
            return None
        selected = choices[int(answer) - 1]
        phrase = f"UPGRADE {answer}"
        print(f"Type {phrase} exactly to install the release and apply its USB settings. Native aquarium and registration state are preserved.")
        return selected if input() == phrase else None
    except (EOFError, KeyboardInterrupt):
        return None


def upgrade(boot, selected, package, progress=None):
    if progress:
        progress("Validating settings.ini on the original USB")
    with verified_source_config(boot) as config:
        settings = read_settings(config)
    payload = package.payloads["releases"]
    report = None
    if progress:
        progress("Checking the upgrade image", 0, payload.size)
        def report(done, total):
            progress("Checking the upgrade image", done, total)
    with payload.verified(boot, report):
        with incoming_release(package, progress) as (incoming, expected):
            if progress:
                progress("Rechecking the selected installation")
            if selected not in installed_choices(boot):
                raise ValueError("confirmed installed target changed")
            (device, number_pair), ids = observed_roles(selected.disk)
            with release_mount(device, "rw,nosuid,nodev,noexec", number_pair) as target:
                verify_mount(target, number_pair)
                if progress:
                    progress("Staging, verifying and flushing the release")
                return activate(target, selected, ids, incoming, expected, settings, progress)


def main():
    arguments = Path("/proc/cmdline").read_text().split()
    actions = [item for item in arguments if item.partition("=")[0] == "fishtank.action"]
    if actions != ["fishtank.action=upgrade"] or os.geteuid() != 0 or not sys.stdin.isatty():
        return 64
    progress = ConsoleProgress()
    try:
        progress("Checking the boot USB and existing installations")
        descriptor = os.open("/run/fishtank-upgrade.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            boot = installation_medium(snapshot())
            if boot is None:
                print("Upgrade requires the original Fishtank USB.")
                return 1
            package = install_package.read(PACKAGE, PIN.read_text().strip())
            selected = confirm(installed_choices(boot))
            if selected is None:
                print("Upgrade cancelled.")
                return 0
            upgrade(boot, selected, package, progress)
    except (OSError, ValueError, subprocess.SubprocessError):
        print(f"Upgrade stopped during: {progress.stage}.")
        print("Check the release USB. To boot the previous installed release, remove the USB and use the installed boot menu.")
        return 1
    progress("Upgrade complete and flushed")
    print("\nUPGRADE COMPLETE\n")
    print("Shut down and remove the USB before booting the installed release.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
