"""Read prepared partition bytes from immutable Installer media."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile

from prepared_disk import CHUNK, digest
from releases import INSTALLED_OVERLAY, PAYLOAD
from topology import device_number

BLOCK = 4096
RECORD = struct.Struct("<BII")
ZERO, LITERAL = 254, 255
RELEASE_FILES = (*PAYLOAD, INSTALLED_OVERLAY)
_ZEROS = bytes(CHUNK)


@contextmanager
def regular_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("invalid compact payload file")
        yield stream, info.st_size


@contextmanager
def source_state(source, expected):
    # This partition is on the verified boot USB. Neither the target nor the
    # editable source configuration partition can be selected by a block map.
    if source is None:
        raise ValueError("original USB is required for the compact state payload")
    disk = Path(source.sysfs_path)
    if device_number((disk / "dev").read_text().strip()) != source.device_number:
        raise ValueError("original USB changed")
    parts = [node for node in disk.iterdir()
             if (node / "partition").is_file() and (node / "partition").read_text().strip() == "3"]
    if len(parts) != 1:
        raise ValueError("original USB state partition unavailable")
    part, = parts
    number = device_number((part / "dev").read_text().strip())
    fd = os.open(Path("/dev") / part.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb"):
        info = os.fstat(fd)
        if not stat.S_ISBLK(info.st_mode) or (os.major(info.st_rdev), os.minor(info.st_rdev)) != number:
            raise ValueError("original USB state partition changed")
        mount = tempfile.mkdtemp(prefix="fishtank-source-state-", dir="/run")
        try:
            subprocess.run(
                ["mount", "--no-canonicalize", "-t", "squashfs", "-o", "ro,nosuid,nodev,noexec", "--",
                 f"/proc/self/fd/{fd}", mount],
                check=True, timeout=30, pass_fds=(fd,), stderr=subprocess.DEVNULL,
            )
            try:
                fields = subprocess.check_output(
                    ["findmnt", "-rn", "-o", "MAJ:MIN,FSTYPE,OPTIONS", "--mountpoint", mount],
                    text=True, timeout=5,
                ).split()
                if (len(fields) != 3 or fields[:2] != [f"{number[0]}:{number[1]}", "squashfs"]
                        or "ro" not in fields[2].split(",")):
                    raise ValueError("original USB state mount changed")
                with regular_file(Path(mount) / "state.ext4") as donor:
                    if donor[1] != expected:
                        raise ValueError("original USB state capacity changed")
                    yield donor
            finally:
                subprocess.run(["umount", "--", mount], check=True, timeout=30)
        finally:
            os.rmdir(mount)


class PartitionStream:
    """A restartable partition stream with bounded reads and no staging disk."""

    def __init__(self, size, records, sources, literals):
        self.size = size
        self.records = records
        self.sources = sources
        self.literals = literals
        self.seek(0)

    def seek(self, position):
        if position != 0:
            raise ValueError("compact payload can only be rewound")
        self.records.seek(0)
        self.remaining = self.size
        self.literal_bytes = 0
        self.run = 0

    def _next_run(self):
        record = self.records.read(RECORD.size)
        if len(record) != RECORD.size:
            raise ValueError("truncated compact payload map")
        kind, block, count = RECORD.unpack(record)
        self.run = count * BLOCK
        offset = block * BLOCK
        if not 0 < self.run <= self.remaining:
            raise ValueError("invalid compact payload run length")
        if kind == ZERO and offset == 0:
            self.stream = None
            return
        if kind == LITERAL and offset == self.literal_bytes:
            self.stream, size = self.literals
            self.literal_bytes += self.run
        elif kind < len(self.sources):
            self.stream, size = self.sources[kind]
        else:
            raise ValueError("invalid compact payload source")
        if offset + self.run > size:
            raise ValueError("compact payload run exceeds source size")
        self.stream.seek(offset)

    def read(self, length):
        if not 0 <= length <= CHUNK:
            raise ValueError("invalid compact payload read length")
        result = bytearray()
        while length and self.remaining:
            if not self.run:
                self._next_run()
            count = min(length, self.run)
            data = _ZEROS[:count] if self.stream is None else self.stream.read(count)
            if len(data) != count:
                raise OSError("short compact payload source read")
            result.extend(data)
            length -= count
            self.run -= count
            self.remaining -= count
        if self.remaining == 0 and (self.records.read(1) or self.literal_bytes != self.literals[1]):
            raise ValueError("unexpected trailing compact payload data")
        return result


@contextmanager
def verified_payload(path, size, sha256, sources, progress=None):
    if size <= 0 or size % BLOCK:
        raise ValueError("invalid compact payload size")
    with ExitStack() as stack:
        inputs = [stack.enter_context(source) for source in sources]
        records, map_size = stack.enter_context(regular_file(path.with_suffix(".map")))
        literals = stack.enter_context(regular_file(path.with_suffix(".literal")))
        if not 0 < map_size <= size // BLOCK * RECORD.size or map_size % RECORD.size:
            raise ValueError("invalid compact payload map size")
        stream = PartitionStream(size, records, inputs, literals)
        if digest(stream, size, progress) != sha256:
            raise ValueError("compact payload hash mismatch")
        stream.seek(0)
        yield stream
