"""Produce a stable GRUB menu and per-generation, same-release boot commands."""
import re

from installation import valid_uuid
from releases import SHA256


def menu(release_fs_uuid):
    if not valid_uuid(release_fs_uuid):
        raise ValueError("invalid release filesystem UUID")
    return f"""set default=0
set timeout=4
insmod part_gpt
insmod ext2
insmod search_fs_uuid
if search --fs-uuid --set=root {release_fs_uuid}; then
    menuentry "FishCube" {{
        source /active/boot.cfg
    }}
    if [ -f /previous/boot.cfg ]; then
        menuentry "Start previous appliance release" {{
            source /previous/boot.cfg
        }}
    fi
else
    echo "FishCube: the installed system was not found on this disk."
fi
"""


def generation(release_id, partitions, state_label, *, deployment=False):
    for role in ("releases", "state", "config"):
        if not valid_uuid(partitions.get(role)):
            raise ValueError("invalid installed partition identity")
    if len({partitions[role] for role in ("releases", "state", "config")}) != 3:
        raise ValueError("ambiguous installed partition identity")
    if not SHA256.fullmatch(release_id) or not re.fullmatch(r"ft-[a-f0-9]{8,13}", state_label):
        raise ValueError("invalid generation or persistence label")
    folder = "/releases/" + release_id
    deployment_arg = f" fishtank.deployment={release_id}" if deployment else ""
    return (
        f"linux {folder}/vmlinuz boot=live components username=aquarium quiet noeject noprompt "
        f"live-media=/dev/disk/by-partuuid/{partitions['releases']} live-media-path={folder} "
        f"persistence persistence-label={state_label} fishtank.installed={partitions['releases']} "
        f"fishtank.state={partitions['state']} fishtank.config={partitions['config']}{deployment_arg}\n"
        f"initrd {folder}/initrd.img\nboot\n"
    )
