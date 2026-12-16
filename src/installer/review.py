"""Interactive, read-only installer review. No device is opened for writing."""
from target_policy import confirm, eligible


def review(source, snapshot, minimum_bytes, write_line, read_line, *, short_confirmation=False):
    """Return a freshly verified Disk or None without making any disk changes.

    source() must resolve verified boot-medium identity. This layer neither
    discovers it by a label nor grants authority to open a target device.
    """
    if type(minimum_bytes) is not int or minimum_bytes <= 0:
        return None
    boot = source()
    if boot is None:
        return None
    choices = [disk for disk in eligible(boot.device_number, snapshot())
               if disk.capacity >= minimum_bytes]
    if not choices:
        write_line("No eligible internal disk meets the capacity requirement.")
        return None

    for index, disk in enumerate(choices, 1):
        write_line(f"{index}. {disk.model}  {disk.capacity:,} bytes  {disk.persistent_id}")
    write_line("Enter a target number, or press Enter to cancel.")
    try:
        answer = read_line()
        if answer not in {str(index) for index in range(1, len(choices) + 1)}:
            return None
        target = choices[int(answer) - 1]
        write_line(f"All data on {target.model} ({target.capacity:,} bytes) would be erased.")
        expected = f"ERASE {answer}" if short_confirmation else f"ERASE {target.persistent_id}"
        write_line(f"Type {expected} exactly to confirm.")
        phrase = read_line()
    except (EOFError, KeyboardInterrupt):
        return None
    current = source()
    if current is None or not confirm(target, phrase, boot, current, snapshot(), expected=expected):
        return None
    return target
