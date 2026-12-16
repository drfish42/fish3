"""Pure target selection for a future local installer.

Callers must obtain source identity from verified boot topology and collect
disk/partition state from the kernel. This module does not access devices.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Disk:
    device_number: tuple[int, int]
    sysfs_path: str
    model: str
    persistent_id: str
    capacity: int
    transport: str
    readonly: bool
    removable: bool
    busy: bool
    topology_complete: bool


def eligible(source, disks):
    """Return whole-drive targets from a complete, unambiguous inventory.

    busy includes mounted partitions, swap, holders, and any storage stack
    sharing the target. Unknown observations require topology_complete=False.
    """
    disks = tuple(disks)
    if (
        len({disk.device_number for disk in disks}) != len(disks)
        or len({disk.sysfs_path for disk in disks}) != len(disks)
        or sum(disk.device_number == source for disk in disks) != 1
    ):
        return ()
    source_disk = next(disk for disk in disks if disk.device_number == source)
    if not source_disk.topology_complete:
        return ()
    return tuple(
        disk for disk in disks
        if disk.device_number != source
        and disk.transport in {"sata", "nvme", "mmc"}
        and disk.topology_complete
        and not (disk.readonly or disk.removable or disk.busy)
        and bool(disk.model.strip())
        and disk.model.isprintable()
        and bool(disk.persistent_id.strip())
        and disk.persistent_id.isprintable()
        and sum(peer.persistent_id == disk.persistent_id for peer in disks) == 1
        and disk.capacity > 0
    )


def confirm(selected, response, original_source, current_source, disks, *, expected=None):
    """Confirm the displayed disk against a fresh topology snapshot."""
    disks = tuple(disks)
    if original_source != current_source or current_source not in disks:
        return False
    return selected in eligible(current_source.device_number, disks) and response == (expected if expected is not None else f"ERASE {selected.persistent_id}")
