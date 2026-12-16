"""Recognize an installed disk from its release volume and observed GPT roles.

This metadata complements source/target topology checks. It does not mount or
write a device, and deliberately never reads the state or config partitions.
"""
from dataclasses import dataclass
import json
import os
import stat
import uuid

from releases import STATE_ABI, resolve

ROLES = {"efi": 2, "releases": 3, "state": 4, "config": 5}


def read_layout(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            raise ValueError("invalid installed layout file")
        return json.load(file)


def valid_uuid(value):
    try:
        return type(value) is str and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


@dataclass(frozen=True)
class Installation:
    disk: object
    identity: str
    active: str


def recognize(disk, mounted_release, partition_ids, *, selector="active"):
    """Verify pinned role identities observed on the selected whole disk.

    The caller verifies that mounted_release is the read-only mount of role 3
    and that partition_ids came from this disk's actual kernel partition tree.
    """
    if selector not in ("active", "previous"):
        raise ValueError("invalid installation selector")
    try:
        meta = read_layout(mounted_release / "fishtank-install.json")
        if type(meta) is not dict or set(meta) != {"schema", "state_abi", "identity", "partitions"}:
            return None
        if type(meta["schema"]) is not int or meta["schema"] != 1 or meta["state_abi"] != STATE_ABI:
            return None
        roles = meta["partitions"]
        if type(roles) is not dict or set(roles) != set(ROLES):
            return None
        ids = list(roles.values())
        if not valid_uuid(meta["identity"]) or not all(map(valid_uuid, ids)) or len(set(ids)) != len(ids):
            return None
        if any(partition_ids.get(number) != roles[role] for role, number in ROLES.items()):
            return None
        return Installation(disk, meta["identity"], resolve(mounted_release, selector))
    except (OSError, TypeError, ValueError):
        return None


def unique(installations):
    """Suppress cloned or ambiguous install identities from the upgrade list."""
    choices = tuple(i for i in installations if i is not None)
    return tuple(i for i in choices if sum(other.identity == i.identity for other in choices) == 1
                 and sum(other.disk.device_number == i.disk.device_number for other in choices) == 1)
