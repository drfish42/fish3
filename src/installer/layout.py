"""Plan dedicated GPT partitions with space for old and incoming releases."""
from dataclasses import dataclass

MIB = 1024 * 1024
GIB = 1024 * MIB
GPT_TAIL_BYTES = MIB


@dataclass(frozen=True)
class Partition:
    number: int
    role: str
    first: int
    last: int
    type_code: str


def align(value):
    return ((value + MIB - 1) // MIB) * MIB


def _sizes(release_bytes, state_bytes, config_bytes, release_image_bytes):
    numbers = (release_bytes, state_bytes, config_bytes, release_image_bytes)
    if any(type(value) is not int or value <= 0 for value in numbers):
        raise ValueError("invalid storage capacity")
    return (
        ("bios", MIB, "ef02"),
        ("efi", 64 * MIB, "ef00"),
        # The release store includes ext4 metadata and staging headroom.
        ("releases", align(max(2 * release_bytes + 256 * MIB, release_image_bytes)), "8300"),
        ("state", align(max(2 * GIB, state_bytes)), "8300"),
        ("config", align(config_bytes), "0700"),
    )


def minimum_capacity(release_bytes, state_bytes, config_bytes, release_image_bytes):
    sizes = _sizes(release_bytes, state_bytes, config_bytes, release_image_bytes)
    return MIB + sum(size for _, size, _ in sizes) + GPT_TAIL_BYTES


def plan(capacity, sector_size, release_bytes, state_bytes, config_bytes=128 * MIB, *, release_image_bytes=1):
    """Return the fixed-schema plan, or reject before any device mutation."""
    if sector_size not in (512, 4096):
        raise ValueError("unsupported logical sector size")
    if type(capacity) is not int or capacity <= 0 or capacity % sector_size:
        raise ValueError("invalid storage capacity")
    sizes = _sizes(release_bytes, state_bytes, config_bytes, release_image_bytes)
    minimum = MIB + sum(size for _, size, _ in sizes) + GPT_TAIL_BYTES
    if capacity < minimum:
        raise ValueError("disk is too small for persistent state and two releases")
    offset = MIB
    partitions = []
    for number, (role, size, type_code) in enumerate(sizes, 1):
        if role == "releases":
            # Remaining storage is useful for future larger releases, while
            # the original state size stays comparable to qualified Live USB.
            size += ((capacity - minimum) // MIB) * MIB
        partitions.append(Partition(number, role, offset // sector_size,
                                    (offset + size) // sector_size - 1, type_code))
        offset += size
    return tuple(partitions)
