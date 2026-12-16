"""Read-only local installer inventory for a dedicated installation session."""
import json
from pathlib import Path
import re
import subprocess

from target_policy import Disk


COLUMNS = "TYPE,MAJ:MIN,SIZE,RO,RM,TRAN,MODEL,SERIAL,WWN,MOUNTPOINTS"


def device_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}:[0-9]{1,8}", value):
        raise ValueError("unusable device number")
    return tuple(map(int, value.split(":")))


def device_path(sysroot, number):
    return (sysroot / "dev/block" / f"{number[0]}:{number[1]}").resolve(strict=True)


def mounted(node):
    points = node.get("mountpoints")
    if not isinstance(points, list) or not all(p is None or isinstance(p, str) for p in points):
        raise ValueError("incomplete mount observation")
    return any(p for p in points)


def disk_from_node(node, sysroot):
    number = device_number(node["maj:min"])
    path = device_path(sysroot, number)
    transport = node.get("tran")
    model = (node.get("model") or "").strip()
    identity = (node.get("wwn") or "").strip() or (node.get("serial") or "").strip()
    if path.name.startswith("mmcblk"):
        transport = ""
        if re.fullmatch(r"mmcblk[0-9]+", path.name):
            card_type = (path / "device/type").read_text(encoding="ascii").strip()
            if card_type == "MMC":
                # Generic lsblk model/serial can be empty on eMMC. The card
                # registers expose a stable CID and manufacturer model name.
                model = (path / "device/name").read_text(encoding="ascii").strip()
                cid = (path / "device/cid").read_text(encoding="ascii").strip().lower()
                if not re.fullmatch(r"[0-9a-f]{32}", cid) or cid == "0" * 32:
                    raise ValueError("invalid eMMC identity")
                transport, identity = "mmc", cid

    busy = mounted(node) or any((path / "holders").iterdir())
    children = node.get("children", [])
    for child in children:
        if child["type"] != "part" or child.get("children"):
            busy = True
            continue
        partition = device_path(sysroot, device_number(child["maj:min"]))
        if partition.parent != path:
            raise ValueError("partition ancestry mismatch")
        busy = mounted(child) or any((partition / "holders").iterdir()) or busy

    # lsblk might omit a partition during a concurrent topology change. Every
    # kernel partition must also appear in the parsed block tree.
    kernel_partitions = {
        entry for entry in path.iterdir() if (entry / "partition").is_file()
    }
    observed_partitions = {
        device_path(sysroot, device_number(child["maj:min"]))
        for child in children if child["type"] == "part"
    }
    if kernel_partitions != observed_partitions:
        raise ValueError("incomplete partition observation")
    if type(node["size"]) is not int or type(node["ro"]) is not bool or type(node["rm"]) is not bool:
        raise ValueError("invalid disk metadata")
    return Disk(number, str(path), model, identity, node["size"], transport or "",
                node["ro"], node["rm"], busy, True)


def inventory(data, sysroot=Path("/sys")):
    """Return no targets if any whole-drive observation is incomplete."""
    try:
        return tuple(
            disk_from_node(node, sysroot) for node in json.loads(data)["blockdevices"]
            if node["type"] == "disk"
        )
    except (KeyError, OSError, TypeError, ValueError, UnicodeError):
        return ()


def snapshot(sysroot=Path("/sys")):
    """Inspect only metadata. Source identity must come from boot verification."""
    try:
        data = subprocess.check_output(["lsblk", "--json", "--bytes", "--tree", "--output", COLUMNS],
                                       timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ()
    return inventory(data, sysroot)
