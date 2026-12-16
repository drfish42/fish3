"""Immutable release generations on an already verified installer volume.

This layer does not discover, mount or format disks, and never opens state
or credential files. The caller must hold exclusive ownership of the target.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

PAYLOAD = ("vmlinuz", "initrd.img", "filesystem.squashfs", "zz-fishtank-demo.squashfs")
INSTALLED_OVERLAY = "zzz-fishtank-installed.squashfs"
DEPLOYMENT_INI = "settings.ini"
MANIFEST = "manifest.json"
STATE_ABI = "fishtank-ma3-wine10-v4"
SHA256 = re.compile(r"[0-9a-f]{64}")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def strict_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate release manifest key")
    return obj


def manifest(directory):
    fd = os.open(directory / MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("invalid release manifest file")
        data = file.read(8193)
    if len(data) > 8192:
        raise ValueError("oversized release manifest")
    obj = json.loads(data, object_pairs_hook=strict_object)
    if type(obj) is not dict or set(obj) != {"schema", "state_abi", "files"}:
        raise ValueError("unrecognized release manifest")
    if type(obj["schema"]) is not int or obj["schema"] != 1 or obj["state_abi"] != STATE_ABI:
        raise ValueError("incompatible release")
    files = obj["files"]
    if type(files) is not dict or set(files) not in (set(PAYLOAD), {*PAYLOAD, INSTALLED_OVERLAY},
                                                    {*PAYLOAD, INSTALLED_OVERLAY, DEPLOYMENT_INI}):
        raise ValueError("unexpected release payload")
    for item in files.values():
        if (type(item) is not dict or set(item) != {"size", "sha256"}
                or type(item["size"]) is not int or item["size"] <= 0
                or type(item["sha256"]) is not str or not SHA256.fullmatch(item["sha256"])):
            raise ValueError("invalid release file metadata")
    if DEPLOYMENT_INI in files and files[DEPLOYMENT_INI]["size"] > 4096:
        raise ValueError("oversized deployment settings")
    return hashlib.sha256(data).hexdigest(), files, data


def deployment_manifest(files, settings):
    if set(files) != {*PAYLOAD, INSTALLED_OVERLAY} or not 0 < len(settings) <= 4096:
        raise ValueError("invalid deployment inputs")
    record = {"size": len(settings), "sha256": hashlib.sha256(settings).hexdigest()}
    metadata = json.dumps({"schema": 1, "state_abi": STATE_ABI,
                           "files": {**files, DEPLOYMENT_INI: record}},
                          sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(metadata).hexdigest(), metadata


def checked_file(source, record, destination=None, progress=None):
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as input_file:
        info = os.fstat(input_file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != record["size"]:
            raise ValueError("unexpected release file")
        with destination.open("xb") if destination else open(os.devnull, "wb") as output:
            digest = hashlib.sha256()
            total = 0
            operation = "Writing and checking" if destination else "Verifying"
            if progress:
                progress(f"{operation}: {source.name}", 0, record["size"])
            while chunk := input_file.read(1024 * 1024):
                total += len(chunk)
                if total > record["size"]:
                    raise ValueError("unexpected release file size")
                digest.update(chunk)
                if destination:
                    output.write(chunk)
                if progress:
                    progress(f"{operation}: {source.name}", total, record["size"])
            if total != record["size"] or digest.hexdigest() != record["sha256"]:
                raise ValueError("release checksum mismatch")
            if destination:
                if progress:
                    progress(f"Flushing: {source.name}")
                output.flush()
                os.fsync(output.fileno())


def verify(directory, expected, progress=None):
    actual, files, _ = manifest(directory)
    if actual != expected:
        raise ValueError("release manifest checksum mismatch")
    for name, record in files.items():
        checked_file(directory / name, record, progress=progress)


def verify_boot_config(directory, config):
    fd = os.open(directory / "boot.cfg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        if (not stat.S_ISREG(os.fstat(file.fileno()).st_mode)
                or file.read(len(config) + 1) != config):
            raise ValueError("installed generation boot configuration mismatch")


def resolve(root, name, progress=None):
    value = os.readlink(root / name)
    directory, name_id = value.split("/")
    if directory != "releases" or not SHA256.fullmatch(name_id):
        raise ValueError("invalid installation release selector")
    if (root / "releases").is_symlink():
        raise ValueError("invalid installation release store")
    target = root / value
    if target.is_symlink() or not target.is_dir():
        raise ValueError("invalid installation release directory")
    verify(target, name_id, progress)
    return name_id


def select(root, name, release_id):
    if name not in ("active", "previous") or not SHA256.fullmatch(release_id):
        raise ValueError("invalid release selector")
    with tempfile.TemporaryDirectory(prefix=".selector-", dir=root) as temp:
        link = Path(temp) / name
        link.symlink_to(f"releases/{release_id}")
        os.replace(link, root / name)
        sync_directory(root)


def stage(root, incoming, expected, *, free_bytes=None, boot_config=None, progress=None, settings=None, reuse=None):
    """Copy a complete generation, publish it durably, then return its ID."""
    config = boot_config.encode("ascii") if boot_config is not None else b""
    release_id, files, metadata = manifest(incoming)
    if release_id != expected:
        raise ValueError("release manifest checksum mismatch")
    if settings is not None:
        release_id, metadata = deployment_manifest(files, settings)
    releases = root / "releases"
    if releases.is_symlink() or not releases.is_dir():
        raise ValueError("unrecognized release volume")
    target = releases / release_id
    if os.path.lexists(target):
        if target.is_symlink() or not target.is_dir():
            raise ValueError("invalid existing release directory")
        verify(target, release_id, progress)
        if config:
            verify_boot_config(target, config)
        return release_id
    available = shutil.disk_usage(releases).free if free_bytes is None else free_bytes
    copy_size = 0 if reuse else sum(record["size"] for record in files.values())
    if available < len(metadata) + len(config) + len(settings or b"") + copy_size:
        raise ValueError("insufficient release staging space")
    with tempfile.TemporaryDirectory(prefix=".incoming-", dir=releases) as temp:
        staged = Path(temp)
        for name, record in files.items():
            if reuse is None:
                checked_file(incoming / name, record, staged / name, progress)
            else:
                os.link(reuse / name, staged / name, follow_symlinks=False)
        for name, data in ((MANIFEST, metadata), ("boot.cfg", config), (DEPLOYMENT_INI, settings)):
            if data:
                with (staged / name).open("xb") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
        sync_directory(staged)
        os.rename(staged, target)
        sync_directory(releases)
    return release_id


def upgrade(root, incoming, expected, *, boot_config=None, progress=None, settings=None):
    current = resolve(root, "active", progress)
    # resolve() has just verified the active payload bytes. A configuration-only
    # update can share that immutable OS and keep separate settings/boot files.
    reuse = None
    if settings is not None:
        current_directory = root / "releases" / current
        _, active_files, _ = manifest(current_directory)
        _, incoming_files, _ = manifest(incoming)
        if {k: v for k, v in active_files.items() if k != DEPLOYMENT_INI} == incoming_files:
            reuse = current_directory
    candidate = stage(root, incoming, expected, boot_config=boot_config, progress=progress,
                      settings=settings, reuse=reuse)
    if current == candidate:
        return current
    if progress:
        progress("Flushing the recovery and active release selectors")
    select(root, "previous", current)
    select(root, "active", candidate)
    return candidate


def rollback(root):
    previous = resolve(root, "previous")
    # Recovery must work even when the active generation is unreadable.
    select(root, "active", previous)
    return previous
