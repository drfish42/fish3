# Third-party source inventory

The build logs for Live `eedf9eaa36e6` and Installer `4f5b772c54ea` contain [1,467 distinct package records](packages.tsv). Their 451 source package and version pairs match this inventory. Recheck it for any new build.

[Debian files](debian-files.tsv) lists source package, source version, filename, byte count and SHA-256 in tab-separated columns without a header. It includes build tools. The same file may be referenced by more than one source record. The 451 versions correspond to 1,447 distinct files. The two numbered Debian tar files are independent archives. Extract both into the same new directory and run `python3 -I -B tools/check_sources.py DIRECTORY` from the checkout. This checks content against the inventory, without running package code.

## Supplemental files for RC 1

The Debian signing package refers to a separate kernel build. `fish3-kernel-sources.tar` supplies the Linux 6.12.118-1 source for that build, including the original tarball, Debian changes and source control file. Keep it separate from the numbered archives. `fish3-boot-notices.tar` contains additional notices for boot components.

[RC 1 checksums](rc1.sha256) cover all 12 uploaded files, including the original checksum list and both supplemental checksum files. To check the entire set, run `sha256sum -c /path/to/fish3/sources/rc1.sha256` from the download directory. The original `SHA256SUMS` predates the supplemental files.

## Graphics and licensing

[Graphics revisions](graphics-revisions.txt) lists directory, upstream GitHub repository and exact revision for Gallium Nine standalone v0.10, DXVK 1.10.3 and DXVK 2.6.2 including four submodules. Binary archive hashes and extraction paths are in [the graphics recipe](../src/live/graphics-payload-v4.sh). The Nine library uses its upstream LGPL terms. DXVK notices are kept separately for [1.10.3](../src/live/graphics-dxvk-license-1.10.3.txt) and [2.6.2](../src/live/graphics-dxvk-license-v4.txt).

Linux, Wine, Mesa, boot software, firmware, fonts, library dependencies and other third-party works keep their own terms. A matching source checksum establishes file identity only. Some binary firmware has additional redistribution conditions. Marine Aquarium 3 is obtained independently from its publisher.

## Where to find notices

Keep the source archives, `fish3-boot-notices.tar`, `FISH3-NOTICE.txt`, checksums and source inventory available alongside both image downloads. Preserve the individual terms and disclaimers when copying or modifying a component. Project noncommercial terms apply only to original Fish³ material.

| Component | Notice or source location |
| --- | --- |
| Debian packages, including Wine, Mesa, fonts, firmware and CPU microcode | In the Linux filesystem under `/usr/share/doc/<package>/copyright`. Follow any references to `/usr/share/common-licenses/` or to another package. The matching Debian source archives include packaging and patches. |
| Firmware in the boot archives | See the originating Debian package notices, including the shared `firmware-nonfree` text under `/usr/share/doc/firmware-amd-graphics/copyright`. Some boot files remain after package trimming. See also `intel-microcode` and `amd64-microcode`. |
| Graphics and display overlay | `/usr/local/lib/fishtank-squared/graphics/{nine,dxvk,dxvk-1.10.3}/LICENSE` and `/usr/share/doc/fish3/` in the image. See `fish3-graphics-sources.tar` for the upstream revisions. |
| GRUB, shim, ISOLINUX, Syslinux and DejaVu | `fish3-boot-notices.tar` includes `usr/share/doc/` and `common-licenses/`. The numbered Debian archives include the relevant source packages. |
| Fish³ | [Project license](../LICENSE.md) and [required attribution](../tools/FISH3-NOTICE.txt). Pass along the attribution and license URL with copies. |

The Linux paths are inside the appliance filesystems. They are separate from the writable **FISHTANKCFG** partition. To inspect them without booting, extract the relevant SquashFS files under `/live/` with xorriso, then list them with `unsquashfs -l` in a disposable Linux VM.

### GNU Unifont in GRUB

The boot theme copies `unicode.pf2` from Debian's `grub-common`. The font can be regenerated with `grub-mkfont` from the decompressed `unifont.pcf.gz` in Debian `xfonts-unifont` 1:15.1.01-1. The resulting PF2 matches the GRUB package file (SHA-256 `662eb86fc1ea89635e4bba8413590b79eb714ade5a2b5a5aa3dc5cf5f53a4463`).

Copyright (C) 1998-2023 Roman Czyborra, Paul Hardy, Qianqian Fang, Andrew Miller, Johnnie Weaver, David Corbett, Nils Moskopp, Rebecca Bettencourt, Minseo Lee, Ho-Seok Ee, et al.

Fish³ uses the SIL Open Font License 1.1 option for this font. Include this credit and the full text in `common-licenses/OFL-1.1` from `fish3-boot-notices.tar` with copies. The [Unifont 15.1.01 source](https://deb.debian.org/debian/pool/main/u/unifont/unifont_15.1.01.orig.tar.gz) contains the upstream licensing options in `COPYING`. Its SHA-256 is `e15f4209a2f7937951681f4522b21a4deb9fb36220c82f8b8cb66e2b1466cdb7`. This build dependency is separate from the two numbered archives.

### Firmware and proprietary software

**Redistribution review for RC 1.** Keep these images and the associated Debian archives private pending clarification of the [Broadcom firmware terms](https://sources.debian.org/src/bluez-firmware/1.2-13/debian/copyright/) and the Octasic agreement in `dahdi-firmware`. Both images include `BCM2033-FW.bin`, `BCM2033-MD.hex` and `/usr/share/doc/bluez-firmware/BCM-LEGAL.txt`. The permission refers to distribution with the BlueZ tools. RC 1 includes firmware alone and does not provide a Bluetooth pairing utility. The Octasic file is `/usr/share/dahdi/OCT6104E-256D.ima`. Debian describes verbatim redistribution as permitted, but the underlying agreement in `/usr/share/doc/dahdi-firmware-nonfree/copyright` names Xorcom. Both sets of firmware also occur in the source downloads. Availability from a Debian mirror does not establish permission for every downstream bundle. Other vendor firmware may be restricted to use with the corresponding hardware. Keep binaries intact and include their terms. Do not imply vendor endorsement.

Marine Aquarium 3 is a separate user download. Never redistribute the installer, installed program, personalized state or registration files with Fish³. The default is `accept_eula=false`. See [first-run review and consent](../setup.md) before changing it.

[Project licenses](../LICENSE.md) · [Build and review](../BUILD.md)
