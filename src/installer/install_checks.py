"""Pure pre-erase checks and wording for the Fish³ installer screens.

Nothing here opens a device or reads license.txt contents: the key file is
judged by its size alone, exactly as the session supervisor does.
"""
import importlib.util
from pathlib import Path
import re

MA3_SHA256 = "e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5"
CONFIRM_WORD = "ERASE"

_spec = importlib.util.spec_from_file_location(
    "deployment_preferences", Path(__file__).with_name("deployment_preferences.py"))
preferences = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preferences)

# Friendly text for the strict (whole-file) errors of parse_document.
PROBLEMS = {
    "CONFIG_SIZE": "settings.ini is larger than 4 KB.",
    "CONFIG_CONTROL": "settings.ini contains a control character.",
    "CONFIG_SECTION": "settings.ini has an unknown or repeated section (use [setup], [ma3] and [fish3]).",
    "CONFIG_LINE": "settings.ini has a line that is not name=value.",
    "CONFIG_SYNTAX": "settings.ini cannot be read (check for repeated names or odd characters).",
    "CONFIG_PROVISIONING": "[setup] has an unknown name.",
    "CONFIG_CONSENT": "accept_eula must be true or false.",
    "CONFIG_REGISTRATION_MODE": "registration must be auto, demo or commercial.",
    "CONFIG_REGISTRATION_GENERATION": "registration_attempt must be a number from 1 to 99.",
    "CONFIG_DEMO_GENERATION": "registration_attempt cannot be used with registration=demo.",
}

FIELD = re.compile(r"\s*([A-Za-z0-9_]+)\s*=")


def _lines_for(text, names):
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        match = FIELD.match(line)
        if match and match.group(1).lower() in names:
            found.append((number, line.strip()))
    return found


def check_settings(data):
    """Return (problem, warnings, summary) for settings.ini bytes or None.

    problem is a sentence that stops the installer before anything is
    erased; warnings list (line number, line) pairs that will be ignored.
    """
    if data is None:
        return None, (), "No settings.ini: default settings will be used"
    try:
        consent, mode, _, options = preferences.parse_document(data)
    except ValueError as error:
        return PROBLEMS.get(str(error), "settings.ini cannot be read."), (), ""
    ignored = set(preferences.parse_document.ignored)
    text = data.decode("utf-8-sig", errors="replace")
    warnings = ()
    if ignored:
        names = {name for name in ignored if name != "unknown"}
        if "unknown" in ignored:
            known = set(preferences.KNOWN)
            names |= {m.group(1).lower() for m in map(FIELD.match, text.splitlines())
                      if m and m.group(1).lower() not in known
                      and m.group(1).lower() not in ("accept_eula", "registration", "registration_attempt")}
        warnings = tuple(_lines_for(text, names))
    crystal = {"digital_clock": "Clock crystal", "shown": "Logo crystal", "hidden": "No crystal"}
    fish = {"random16": "16 random fish", "one_each": "One of each fish"}
    parts = [crystal.get(options.get("crystal"), ""), fish.get(options.get("fish"), "")]
    summary = " · ".join(part for part in parts if part) or "Aquarium defaults"
    if not consent:
        summary += " · licence asked on first start"
    return None, warnings, summary


def key_status(size):
    """size is license.txt's byte count, or None when absent. Never the bytes."""
    if size is not None and size >= 8:
        return "Key found in license.txt"
    return "No key: starts in demo mode (TESTFISH)"


def choices(disks, boot_device, minimum, eligible):
    usable, small = [], []
    for disk in eligible(boot_device, disks):
        (usable if disk.capacity >= minimum else small).append(disk)
    return usable, small


def size_text(capacity):
    gb = capacity / 1e9
    return f"{gb:,.0f} GB" if gb >= 10 else f"{gb:,.1f} GB"


def describe(disk):
    transport = {"sata": "Internal SATA", "nvme": "Internal NVMe", "mmc": "Built-in eMMC"}.get(
        disk.transport, "Internal disk")
    return f"{transport} · {size_text(disk.capacity)}"


SECURE_BOOT_VAR = Path("/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c")


def secure_boot(data):
    """efivarfs SecureBoot contents (4 attribute bytes + 1 value byte) -> bool."""
    return data is not None and len(data) >= 5 and data[4] == 1


def confirmed(phrase):
    """The typed word, normalised; the caller still runs target_policy.confirm."""
    return phrase.strip().upper() == CONFIRM_WORD
