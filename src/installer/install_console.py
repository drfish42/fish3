"""Confirmed installation console for an explicitly selected install boot."""
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

import install_package
from review import review
from source import source_disk
from target_policy import eligible
from topology import snapshot

MEDIUM = Path("/run/live/medium")
PACKAGE = MEDIUM / "fishtank-install"
PIN = Path(__file__).with_name("install-package.sha256")


class ConsoleProgress:
    def __init__(self, show=print):
        self.show = show
        self.start = monotonic()
        self.last_update = self.start
        self.stage = "Opening the maintenance console"

    def __call__(self, stage, done=0, total=0):
        now = monotonic()
        if stage != self.stage or (total and done == total) or now - self.last_update >= 5:
            elapsed = int(now - self.start)
            detail = f" — {done:,} / {total:,} bytes" if total else ""
            self.show(f"[{elapsed // 60}:{elapsed % 60:02}] {stage}{detail}")
            self.last_update = now
        self.stage = stage


def confirm_and_install(package, inventory, identify, show, ask, prepare=None, progress=None):
    def boot():
        return identify(inventory())

    original = boot()
    if original is None:
        return None
    selected = review(boot, inventory, package.minimum_capacity, show, ask, short_confirmation=True)
    if selected is None:
        return None

    def revalidate(target, source):
        disks = inventory()
        current = identify(disks)
        return current == source and target in eligible(source.device_number, disks)

    if progress:
        progress("Preparing approved configuration files")
    configuration = nullcontext(package) if prepare is None else prepare(package, original)
    with configuration as prepared:
        if progress is None:
            prepared.write(selected, original, revalidate)
        else:
            prepared.write(selected, original, revalidate, progress)
    return selected


def installation_medium(disks):
    current = source_disk(disks)
    if current is not None and current == source_disk(disks, media=(str(MEDIUM),)):
        return current
    return None


def main():
    arguments = Path("/proc/cmdline").read_text().split()
    actions = [item for item in arguments if item.partition("=")[0] == "fishtank.action"]
    if actions != ["fishtank.action=install"] or os.geteuid() != 0 or not sys.stdin.isatty():
        return 64
    progress = ConsoleProgress()
    try:
        progress("Checking the boot USB and installation package")
        from install_config import configured_package

        if installation_medium(snapshot()) is None:
            print("Installation requires the original Fishtank USB.")
            return 1
        package = install_package.read(PACKAGE, PIN.read_text().strip())
        target = confirm_and_install(package, snapshot, installation_medium, print, input, configured_package, progress)
    except (OSError, ValueError, subprocess.SubprocessError):
        print(f"Installation stopped during: {progress.stage}.")
        print("Check the installer USB and the selected disk. Leave the USB connected and retry from its Install entry.")
        return 1
    if target is None:
        print("Installation cancelled.")
        return 0
    progress("Installation complete")
    print("Installation verified. Shut down, remove the USB, then boot the installed disk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
