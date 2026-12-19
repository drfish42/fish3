# Build Live and Installer from source

You can assemble both USB images without a previous image, a Wine prefix, a registration key or Marine Aquarium 3. The build uses public Debian repositories, Docker Hub and upstream graphics releases. It needs network access during provisioning. Wine preparation runs in a guest without a network device.

**Keep outputs private until qualification and [redistribution review](sources/README.md) are complete.** The intermediate Debian ISO starts a maintenance session. Never distribute it or write it to a USB stick. Live and Installer are separate final products. Only Installer includes a disk writer.

## Start in a disposable VM

Use a fresh x86-64 Linux VM with Bash, Git, Python 3.11 or later, GNU coreutils, tar, util-linux, sudo and local rootful Docker. Run the commands as a regular user with Docker access and sudo privileges. The base recipe uses privileged mounts and a chroot inside this VM. Use a trusted checkout, no personal files, no host shares and no physical disks passed through. A container alone does not isolate privileged base creation.

Use a Linux filesystem that supports symlinks, hard links and extended attributes. Allow at least 110 GB free across the working area and Docker storage, with room for the base, both images, temporary copies and logs. The assembly wrapper requires more than 65 GB free on the output filesystem after base creation. Give Docker room for a 3 GiB container. QEMU uses software emulation.

```bash
set -euo pipefail
git clone https://github.com/drfish42/fish3.git
cd fish3
git rev-parse HEAD
test -z "$(git status --porcelain)"
test -L src/installer/deployment_preferences.py
python3 -I -B tools/test.py
rev=$(git rev-parse HEAD | cut -c1-12)
work=$(mktemp -d "$HOME/fish3-build.XXXXXXXX")
```

Use a new working directory for every attempt. Keep it outside the checkout. Avoid colons in paths because Docker interprets them as mount separators.

## Build the Debian base

```bash
bash tools/build-base.sh "$work/base"
(cd "$work/base/transfer" && sha256sum -c SHA256SUMS)
```

[The base helper](tools/build-base.sh) exports a clean Debian 13 container and runs [live-build](src/live/build.sh) inside a private mount and PID namespace. It verifies the generated ISO. If the build fails, read `$work/base/build.log` before disposing of the VM.

You may move the assembly step to a second clean VM with the same checkout. Transfer only `live-image-amd64.hybrid.iso` and `SHA256SUMS` from the transfer directory. Compare the destination ISO hash with the original recorded independently. A checksum file from an untrusted source cannot authenticate the ISO.

## Assemble the two products

In the same shell, run

```bash
bash tools/build-pair.sh "$work/base/transfer" "$work/images" "$rev" 2>&1 | tee "$work/assembly.log"
(cd "$work/images" && sha256sum -c SHA256SUMS)
```

[The pair helper](tools/build-pair.sh) first verifies the ISO. It stages [graphics](src/live/graphics-payload-v4.sh) using pinned upstream archive hashes, then provisions a fresh Debian guest with 32-bit and 64-bit Wine. Inside QEMU, [state preparation](tools/prepare-state.sh) starts as the unprivileged aquarium user on an empty tmpfs. The helper checks the 2 GiB ext4 filesystem before using it.

[Assembly](tools/assemble.sh) builds Live first. Strict filesystem extraction needs the MKNOD, SETFCAP and FSETID capabilities in that container. A second container receives the new, hashed Live IMG read-only and creates Installer. Keep the capability limits, integrity checks and separate empty outputs intact.

| Product | Output under `$work/images` | Purpose |
| --- | --- | --- |
| Live | `live/fish3-live-<revision>.img` and `.zip` | USB aquarium, no disk installer |
| Installer | `installer/fish3-installer-<revision>.img` and `.zip` | Dedicated installation that erases a selected disk |

Keep the Git revision, builder image ID, package versions and input hashes from the logs. Debian indexes and container tags change. The recipe uses Wine `10.0~repack-6` and Mesa `25.0.7-2+deb13u1` for the preparation guest. If a pin becomes unavailable, restore the matching package set or review and requalify a version change. Keep APT authentication enabled.

The [RC 1 inventory](sources/README.md) describes the original downloads. It is not a frozen build mirror. Package updates, timestamps, filesystem identifiers and new Wine state can change the output. Use the new checksums for a local build. The RC 1 checksums apply only to the original assets.

## Before releasing any build

Check the actual inputs against the [source inventory](sources/README.md). Rebuild with pinned package snapshots and toolchain, compare the resulting contents and document differences. Inspect the nested filesystems, registry, boot archives, firmware, notices and writable space. Include applicable licenses, attribution and corresponding source with distribution.

Use disposable virtual disks to test both firmware paths, missing and incorrect user inputs, cancellation, explicit consent, moving aquarium frames, retained settings, network isolation and shutdown. Check that Live leaves internal disks unchanged. Test Installer refusal, source exclusion, target identification, readback and two boots without the USB. Preserve recovery checks. Keep test fixtures separate from release bytes. Verify the original raw images and extract the standard ZIPs with two readers. An assembly marker alone never qualifies a release.
