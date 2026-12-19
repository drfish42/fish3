# Third-party source inventory

The build logs for Live `eedf9eaa36e6` and Installer `4f5b772c54ea` contain [1,467 distinct package records](packages.tsv). Their 451 source package and version pairs match this inventory. Recheck it for any new build.

[Debian files](debian-files.tsv) lists source package, source version, filename, byte count and SHA-256 in tab-separated columns without a header. It includes build tools. The same file may be referenced by more than one source record. The 451 versions correspond to 1,447 distinct files. The two numbered Debian tar files are independent archives. Extract both into the same new directory and run `python3 -I -B tools/check_sources.py DIRECTORY` from the checkout. This checks content against the inventory, without running package code.

## Supplemental files for RC 1

The Debian signing package refers to a separate kernel build. `fish3-kernel-sources.tar` supplies the Linux 6.12.118-1 source for that build, including the original tarball, Debian changes and source control file. Keep it separate from the numbered archives. `fish3-boot-notices.tar` contains additional notices for boot components.

[RC 1 checksums](rc1.sha256) cover all 12 uploaded files, including the original checksum list and both supplemental checksum files. To check the entire set, run `sha256sum -c /path/to/fish3/sources/rc1.sha256` from the download directory. The original `SHA256SUMS` predates the supplemental files.

## Graphics and licensing

[Graphics revisions](graphics-revisions.txt) lists directory, upstream GitHub repository and exact revision for Gallium Nine standalone v0.10, DXVK 1.10.3 and DXVK 2.6.2 including four submodules. Binary archive hashes and extraction paths are in [the graphics recipe](../src/live/graphics-payload-v4.sh). The Nine library uses its upstream LGPL terms. DXVK notices are kept separately for [1.10.3](../src/live/graphics-dxvk-license-1.10.3.txt) and [2.6.2](../src/live/graphics-dxvk-license-v4.txt).

Linux, Wine, Mesa, boot software, firmware, fonts, library dependencies and other third-party works keep their own terms. A matching source checksum establishes file identity only. Some binary firmware has additional redistribution conditions. Marine Aquarium 3 is obtained independently from its publisher.

[Project licenses](../LICENSE.md) · [Build and review](../BUILD.md)
