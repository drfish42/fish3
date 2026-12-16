"""Read a pinned installer package and keep its payload identities together."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat

from installation import valid_uuid
from layout import MIB, minimum_capacity
from partitioned_disk import Payload, SECTOR_BYTES, install
from releases import SHA256, strict_object

MANIFEST = "install-package.json"
FILES = {
    "efi": "esp.fat",
    "releases": "os.ext4",
    "state": "state.ext4",
    "config": "config.fat",
}


@dataclass(frozen=True)
class Package:
    identity: str
    partition_ids: dict[str, str]
    payloads: dict[str, Payload]
    release_bytes: int
    release_id: str | None = None

    @property
    def minimum_capacity(self):
        return minimum_capacity(self.release_bytes, self.payloads["state"].size,
                                self.payloads["config"].size, self.payloads["releases"].size)

    def write(self, target, source, revalidate, progress=None):
        install(target, source, self.payloads, self.release_bytes,
                self.identity, self.partition_ids, revalidate, progress)


def build(directory, identity, partition_ids, release_bytes):
    """Build from trusted staging files and return the manifest pin."""
    files = {}
    for role, name in FILES.items():
        path = directory / name
        with path.open("rb") as payload:
            files[role] = {"size": path.stat().st_size, "sha256": hashlib.file_digest(payload, "sha256").hexdigest()}
    data = json.dumps({"schema": 1, "identity": identity, "partition_ids": partition_ids,
                       "release_bytes": release_bytes, "files": files}, sort_keys=True).encode()
    (directory / MANIFEST).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def read(directory, expected):
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("invalid appliance package directory")
    fd = os.open(directory / MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("invalid appliance package manifest")
        data = file.read(8193)
    if len(data) > 8192 or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("appliance package manifest checksum mismatch")
    manifest = json.loads(data, object_pairs_hook=strict_object)
    fields = {"schema", "identity", "partition_ids", "release_bytes", "files"}
    if type(manifest) is not dict or type(manifest.get("schema")) is not int:
        raise ValueError("unrecognized appliance package")
    release_id = None
    if manifest["schema"] == 2 and set(manifest) == fields | {"release"}:
        release_id = manifest["release"]
        if type(release_id) is not str or not SHA256.fullmatch(release_id):
            raise ValueError("invalid compact release identity")
    elif manifest["schema"] != 1 or set(manifest) != fields:
        raise ValueError("unrecognized appliance package")
    identity, partitions = manifest["identity"], manifest["partition_ids"]
    if (not valid_uuid(identity) or type(partitions) is not dict
            or set(partitions) != {*FILES, "bios"}
            or not all(map(valid_uuid, partitions.values()))
            or len(set(partitions.values())) != len(partitions)):
        raise ValueError("invalid appliance partition identities")
    release_bytes, files = manifest["release_bytes"], manifest["files"]
    if type(release_bytes) is not int or release_bytes <= 0 or type(files) is not dict or set(files) != set(FILES):
        raise ValueError("invalid appliance package file list")
    payloads = {}
    for role, filename in FILES.items():
        item = files[role]
        if (type(item) is not dict or set(item) != {"size", "sha256"}
                or type(item["size"]) is not int or item["size"] <= 0 or item["size"] % SECTOR_BYTES
                or type(item["sha256"]) is not str or not SHA256.fullmatch(item["sha256"])):
            raise ValueError("invalid appliance package file metadata")
        compact_role = role if release_id and role in ("releases", "state") else None
        payloads[role] = Payload(directory / filename, item["size"], item["sha256"], compact_role)
    if payloads["efi"].size > 64 * MIB:
        raise ValueError("EFI payload exceeds the supported partition size")
    return Package(identity, partitions, payloads, release_bytes, release_id)
