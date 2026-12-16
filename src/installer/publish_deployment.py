"""Expose only the selected generation's verified INI to this installed boot."""
import os
from pathlib import Path
import sys
import tempfile

import releases


def publish(generation, destination):
    release_id, files, _ = releases.manifest(generation)
    if release_id != generation.name or releases.DEPLOYMENT_INI not in files:
        raise ValueError("invalid installed deployment")
    if destination.exists():
        # Immediate FAT export unmounts and restores config during this boot.
        # Reuse only the same root-published, verified deployment.
        if (destination / "generation").read_text(encoding="ascii") != release_id + "\n":
            raise ValueError("different deployment already published")
        releases.checked_file(destination / releases.DEPLOYMENT_INI, files[releases.DEPLOYMENT_INI])
        return
    with tempfile.TemporaryDirectory(prefix=".deployment-", dir=destination.parent) as temp:
        staging = Path(temp)
        name = releases.DEPLOYMENT_INI
        releases.checked_file(generation / name, files[name], staging / name)
        (staging / "generation").write_text(release_id + "\n", encoding="ascii")
        for file in staging.iterdir():
            file.chmod(0o644)
        staging.chmod(0o755)
        os.rename(staging, destination)


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path("/run/fishtank-deployment"))
