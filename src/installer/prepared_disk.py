"""Install a verified, capacity-matched template through one retained block FD.

The caller owns UI, verified source ancestry and refreshed topology. Keep this
module unwired from owner media until independent boot and recovery qualify.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import struct

BLKGETSIZE64 = 0x80081272  # Linux x86 uapi ioctl.
BLOCK_NAME = re.compile(r"(?:sd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)")
CHUNK = 1024 * 1024


def digest(stream, length, progress=None):
    total = length
    value = hashlib.sha256()
    while length:
        data = stream.read(min(CHUNK, length))
        if not data:
            raise OSError("short disk read")
        value.update(data)
        length -= len(data)
        if progress:
            progress(total - length, total)
    return value.hexdigest()


@contextmanager
def verified_template(path, capacity, expected, progress=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != capacity:
            raise ValueError("template capacity mismatch")
        if digest(stream, capacity, progress) != expected:
            raise ValueError("template hash mismatch")
        stream.seek(0)
        yield stream


def copy_and_verify(source, target, capacity, checksum, progress=None):
    offset = target.tell()
    if progress:
        progress("Writing", 0, capacity)
    remaining = capacity
    while remaining:
        chunk = source.read(min(CHUNK, remaining))
        if not chunk or target.write(chunk) != len(chunk):
            raise OSError("short disk write")
        remaining -= len(chunk)
        if progress:
            progress("Writing", capacity - remaining, capacity)
    if progress:
        progress("Flushing")
    target.flush()
    os.fsync(target.fileno())
    target.seek(offset)
    readback = None
    if progress:
        progress("Verifying readback", 0, capacity)
        readback = lambda done, total: progress("Verifying readback", done, total)
    if digest(target, capacity, readback) != checksum:
        raise OSError("installed disk readback mismatch")


def target_name(selected, source_disk):
    name = Path(selected.sysfs_path).name
    if selected.device_number == source_disk.device_number or not BLOCK_NAME.fullmatch(name):
        raise ValueError("unsafe target identity")
    return name


@contextmanager
def exclusive_target(selected, source_disk, revalidate):
    name = target_name(selected, source_disk)
    if not revalidate(selected, source_disk):
        raise ValueError("target identity changed")
    fd = os.open("/dev/" + name, os.O_RDWR | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "r+b") as target:
        info = os.fstat(target.fileno())
        if not stat.S_ISBLK(info.st_mode) or (os.major(info.st_rdev), os.minor(info.st_rdev)) != selected.device_number:
            raise ValueError("opened node has unexpected identity")
        size = struct.unpack("=Q", fcntl.ioctl(target.fileno(), BLKGETSIZE64, bytes(8)))[0]
        if size != selected.capacity or not revalidate(selected, source_disk):
            raise ValueError("target capacity or topology changed")
        yield target


def install(selected, source_disk, template, checksum, revalidate):
    target_name(selected, source_disk)
    with verified_template(template, selected.capacity, checksum) as source:
        with exclusive_target(selected, source_disk, revalidate) as target:
            copy_and_verify(source, target, selected.capacity, checksum)
