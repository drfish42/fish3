# Building and reviewing Fish³

The two USB products share a Debian base, a prepared Wine prefix and a graphics overlay. Live has no disk installer in its boot menu. Installer adds a separate boot environment and a disk writer. The user supplies Marine Aquarium 3 after imaging the USB. A build does not need the application or a registration key.

## Check a checkout first

Use a Linux filesystem with symlinks and Python 3.11 or newer. Run `python3 -I -B tools/test.py`. These tests use temporary fixtures. They cannot establish bootability, graphics quality or disk safety on hardware.

## Inputs to the assembly recipe

[tools/assemble.sh](tools/assemble.sh) documents the image-producing steps separately from qualification. It is an engineering recipe under review. A fresh end-to-end build from this repository has yet to pass qualification. The current package indexes, filesystem timestamps, identifiers and Wine state can change the output. Treat every new output as unqualified.

Use a disposable x86-64 Debian 13 build environment. Never attach a physical target disk. Keep the source read-only. The scripts use fixed paths for disposable filesystems. Run them only in the isolated environments described here.

1. **Base.** [build.sh](src/live/build.sh) is the historical base recipe. It needs live-build, root and mount support in a disposable VM. It enables i386 for Wine, configures automatic login and produces a hybrid ISO. The base alone includes a maintenance session and is unsuitable for distribution. Preserve the ISO as `/release/live-image-amd64.hybrid.iso` with a relative `SHA256SUMS` alongside it. Check the boot layout and package versions before reuse.
2. **Wine.** In a clean guest matching that base, mount a fresh 2 GiB ext4 persistence volume with the appliance state directory as a mount point. In an unprivileged graphical session set `FISHTANK_STATE` to that directory and run [prepare-wine-prefix.sh](src/live/prepare-wine-prefix.sh). It exercises both architectures. Shut down cleanly. The partition image must have the expected persistence layout and marker below `/home/aquarium/.local/share/fishtank-squared`. A directory archive or a previously used USB partition is unsuitable. Inspect the state, including its registry and free space. Producing that initial persistence layout automatically remains an outstanding build step.
3. **Graphics.** [graphics-payload-v4.sh](src/live/graphics-payload-v4.sh) takes a fresh output path, the Live source directory and the base release directory. Use a fresh Debian 13 builder with curl, CA certificates, binutils, i686 MinGW, xorriso and squashfs-tools. Check the upstream archive pins, packaged notices and Debian dependency versions. Supply only this output under `/graphics`. Reject additional files, tester executables, symlinks or credential material before trusting its checksum list.
4. **Live.** In a new Debian 13 Docker container mount this checkout's `src` at `/src` and `tools` at `/tools`. Mount the release, graphics and input directories read-only at `/release`, `/graphics` and `/input`. Use an empty writable `/output`. Provide independently verified lowercase SHA-256 values in `ISO_SHA256`, `GRAPHICS_SHA256` (for the graphics SHA256SUMS file) and `STATE_SHA256` (for `/input/wine-prepared.ext4`). Run `bash /tools/assemble.sh live "$SHORT"` with a twelve-character lowercase hexadecimal source revision. This step uses APT, chroot and disposable unpacked filesystems. It needs no host devices.
5. **Installer.** Use a separate container and empty output. Supply a verified, pristine, never-booted Live IMG as `/input/live.img` and its `LIVE_SHA256` instead of the Wine state. Retain the base ISO and graphics pins. Run `bash /tools/assemble.sh installer "$SHORT"`. The packaging path calls the installed appliance script with package-only mode. Its other branches are private VM test entry points with separate dependencies.

## Before releasing any build

Check the actual inputs against the [source inventory](sources/README.md). Rebuild with pinned package snapshots and toolchain, compare the resulting contents, and document differences. Inspect the nested filesystems, registry, boot archives, firmware, notices and writable space. Include applicable licenses, attribution and corresponding source with distribution.

Use disposable virtual disks to test both firmware paths, missing and incorrect user inputs, cancellation, explicit consent, moving aquarium frames, retained settings, network isolation and shutdown. Check that Live leaves internal disks unchanged. Test Installer refusal, source exclusion, target identification, readback and two boots without the USB. Preserve recovery checks. Keep test fixtures separate from release bytes. Verify the original raw images and extract the standard ZIPs with two readers. An assembly marker alone never qualifies a release.
