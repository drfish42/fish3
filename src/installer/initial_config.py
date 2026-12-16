"""Opaque, allowlisted transfer for a newly formatted configuration volume."""
import os
import stat


def copy(source, destination):
    """Copy initial preferences and credential bytes without parsing either.

    The caller verifies mounted partition identities and ensures the new
    target is offline. Upgrades never invoke this function.
    """
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    src = os.open(source, directory_flags)
    try:
        dst = os.open(destination, directory_flags)
        try:
            # Refuse existing configuration in a previously installed system.
            if os.listdir(dst):
                raise ValueError("initial configuration destination is not empty")
            for name, limit in (("settings.ini", 16384), ("license.txt", 1024),
                                ("MarineAquarium3.exe", 64 * 1024 * 1024)):
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src)
                except FileNotFoundError:
                    continue
                with os.fdopen(fd, "rb") as incoming:
                    info = os.fstat(incoming.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                        raise ValueError("invalid initial configuration file")
                    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                  0o600, dir_fd=dst)
                    with os.fdopen(out, "wb") as staged:
                        remaining = limit
                        while chunk := incoming.read(min(4096, remaining + 1)):
                            remaining -= len(chunk)
                            if remaining < 0:
                                raise ValueError("initial configuration file too large")
                            staged.write(chunk)
                        staged.flush()
                        os.fsync(staged.fileno())
            os.fsync(dst)
        finally:
            os.close(dst)
    finally:
        os.close(src)
