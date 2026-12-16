"""Stream authenticated partition images and publish GPT after readback.

The caller supplies explicitly confirmed hardware and releases built for these
role UUIDs. Incomplete writes do not publish an installed GPT.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import fcntl
import io
from pathlib import Path
import struct
import subprocess
import tempfile

from compact_payload import RELEASE_FILES, regular_file, source_state, verified_payload
from installation import valid_uuid
from layout import plan
from prepared_disk import copy_and_verify, digest, exclusive_target, target_name, verified_template

SECTOR_BYTES = 512
BLKSSZGET = 0x1268
PRIMARY_BYTES = 34 * SECTOR_BYTES
BACKUP_BYTES = 33 * SECTOR_BYTES


@dataclass(frozen=True)
class Payload:
    path: Path
    size: int
    sha256: str
    compact_role: str | None = None

    def verified(self, source=None, progress=None):
        if self.compact_role is None:
            return verified_template(self.path, self.size, self.sha256, progress)
        if self.compact_role == "releases":
            release = self.path.parent / "release"
            if release.is_symlink():
                raise ValueError("invalid compact release directory")
            inputs = [regular_file(release / name) for name in RELEASE_FILES]
        elif self.compact_role == "state":
            inputs = [source_state(source, self.size)]
        else:
            raise ValueError("unrecognized compact partition payload")
        return verified_payload(self.path, self.size, self.sha256, inputs, progress)


def tables(capacity, partitions, identity, partition_ids):
    if not valid_uuid(identity) or set(partition_ids) != {part.role for part in partitions}:
        raise ValueError("invalid GPT identity")
    if not all(map(valid_uuid, partition_ids.values())) or len(set(partition_ids.values())) != len(partitions):
        raise ValueError("invalid GPT partition identities")
    args = ["sgdisk", "--clear", f"--disk-guid={identity}"]
    for part in partitions:
        number = part.number
        args.extend((f"--new={number}:{part.first}:{part.last}",
                     f"--typecode={number}:{part.type_code}",
                     f"--change-name={number}:Fishtank {part.role}",
                     f"--partition-guid={number}:{partition_ids[part.role]}"))
    # Only a sparse regular file is passed to sgdisk. The target block device
    # is opened later and remains under the kernel's exclusive claim.
    with tempfile.NamedTemporaryFile() as scratch:
        scratch.truncate(capacity)
        subprocess.run([*args, scratch.name], check=True, stdout=subprocess.DEVNULL)
        primary = scratch.read(PRIMARY_BYTES)
        scratch.seek(capacity - BACKUP_BYTES)
        backup = scratch.read(BACKUP_BYTES)
    if (len(primary) != PRIMARY_BYTES or len(backup) != BACKUP_BYTES
            or primary[SECTOR_BYTES:SECTOR_BYTES + 8] != b"EFI PART"
            or backup[-SECTOR_BYTES:][:8] != b"EFI PART"):
        raise OSError("failed to construct GPT")
    return primary, backup


def write_region(target, offset, data):
    stream = io.BytesIO(data)
    checksum = digest(stream, len(data))
    stream.seek(0)
    target.seek(offset)
    copy_and_verify(stream, target, len(data), checksum)


def write_layout(target, capacity, primary, backup, parts, progress=None):
    if progress:
        progress("Clearing the old partition table")
    backup_offset = capacity - len(backup)
    write_region(target, 0, bytes(len(primary)))
    write_region(target, backup_offset, bytes(len(backup)))
    for offset, payload, stream in parts:
        target.seek(offset)
        report = None
        if progress:
            label = payload.path.name
            def report(stage, done=0, total=0):
                progress(f"{stage}: {label}", done, total)
        copy_and_verify(stream, target, payload.size, payload.sha256, report)
    if progress:
        progress("Publishing, flushing and verifying the partition table")
    write_region(target, backup_offset, backup)
    write_region(target, 0, primary)


@contextmanager
def prepare(capacity, payloads, release_bytes, identity, partition_ids, progress=None, *, source=None):
    if set(payloads) != {"efi", "releases", "state", "config"}:
        raise ValueError("incomplete appliance payload")
    if any(type(payload.size) is not int or payload.size <= 0 or payload.size % SECTOR_BYTES
           for payload in payloads.values()):
        raise ValueError("invalid appliance payload length")
    # Preserve the prepared filesystem sizes across supported target capacities.
    # The extra space in the release partition can be grown independently.
    partitions = plan(capacity, SECTOR_BYTES, release_bytes,
                      payloads["state"].size, payloads["config"].size,
                      release_image_bytes=payloads["releases"].size)
    jobs = []
    with ExitStack() as stack:
        for part in partitions:
            if part.role == "bios":
                continue
            payload = payloads[part.role]
            if payload.size > (part.last - part.first + 1) * SECTOR_BYTES:
                raise ValueError("appliance payload does not fit")
            report = None
            if progress:
                label = f"Checking source {part.role}"
                progress(label, 0, payload.size)
                def report(done, total):
                    progress(label, done, total)
            stream = stack.enter_context(payload.verified(source, report))
            jobs.append((part.first * SECTOR_BYTES, payload, stream))
        if progress:
            progress("Planning the partition table")
        primary, backup = tables(capacity, partitions, identity, partition_ids)
        yield partitions, primary, backup, jobs


def install(selected, source, payloads, release_bytes, identity, partition_ids, revalidate, progress=None):
    target_name(selected, source)
    with prepare(selected.capacity, payloads, release_bytes, identity, partition_ids, progress,
                 source=source) as prepared:
        _, primary, backup, jobs = prepared
        if progress:
            progress("Rechecking and locking the selected disk")
        with exclusive_target(selected, source, revalidate) as target:
            logical_size = struct.unpack("=I", fcntl.ioctl(target.fileno(), BLKSSZGET, bytes(4)))[0]
            if logical_size != SECTOR_BYTES:
                raise ValueError("this appliance payload requires 512-byte logical sectors")
            write_layout(target, selected.capacity, primary, backup, jobs, progress)
