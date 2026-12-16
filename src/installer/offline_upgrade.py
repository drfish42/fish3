"""Activate an authenticated incoming release on the explicitly chosen install.

The caller owns confirmation, current kernel partition IDs and the exclusive
release-volume mount. State and config partitions remain unmounted.
"""
import os
import stat

import installation
import installed_grub
import releases


def read_settings(directory):
    fd = os.open(directory / releases.DEPLOYMENT_INI, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("upgrade settings must be a regular file")
        data = stream.read(4097)
    validate_settings(data)
    return data


def validate_settings(data):
    # The maintenance image ships an exact copy of the runtime parser.
    import deployment_preferences
    _, mode, _, preferences = deployment_preferences.parse_document(data)
    if (not mode and not preferences) or deployment_preferences.parse_document.ignored:
        raise ValueError("incomplete or unsupported upgrade settings")


def activate(root, selected, partition_ids, incoming, expected_release, settings, progress=None):
    validate_settings(settings)
    current = installation.recognize(selected.disk, root, partition_ids)
    if current != selected:
        raise ValueError("installed target changed after confirmation")

    release_id, files, _ = releases.manifest(incoming)
    if release_id != expected_release or releases.INSTALLED_OVERLAY not in files:
        raise ValueError("incoming bundle is not the authenticated installed release")

    partitions = {role: partition_ids[number] for role, number in installation.ROLES.items()}
    state_label = "ft-" + partitions["state"].split("-")[0]
    generation, _ = releases.deployment_manifest(files, settings)
    boot_config = installed_grub.generation(generation, partitions, state_label, deployment=True)
    return releases.upgrade(root, incoming, release_id, boot_config=boot_config, progress=progress, settings=settings)


def recover(root, selected, partition_ids):
    previous = installation.recognize(selected.disk, root, partition_ids, selector="previous")
    if previous != selected:
        raise ValueError("previous release changed after confirmation")
    return releases.rollback(root)
