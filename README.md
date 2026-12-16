# Fish³

Turn an old PC and a spare screen into an offline aquarium. Fish³ boots straight into Marine Aquarium 3. If you’ve been using a Roku for an aquarium, this is a PC alternative that can run on an inexpensive used thin client from eBay.

**Hardware testing is underway.** The first USB images are still in testing. Once available, the two ZIPs and their SHA256SUMS file will appear under [Releases](https://github.com/drfish42/fish3/releases). GitHub’s Code button downloads the source files.

**Start with Live.** It runs from USB. The separate Installer erases a whole internal disk.

[Setup and troubleshooting](setup.md) · [Hardware and buying tips](hardware.md) · [Source and tests](SOURCE.md)

**Marine Aquarium 3 is separate software.** Bring your own Windows installer from [SereneScreen](https://www.serenescreen.com/). Fish³ includes neither the installer nor a registration key. You choose whether to accept the terms on first setup. This is an independent project.

## Which download?

| Choose | What happens |
| --- | --- |
| **Live** | Runs from the USB stick. Leaves internal disks alone. Start here. |
| **Installer** | Makes one internal disk a dedicated aquarium. **Erases the entire selected disk.** Requires UEFI. Fresh installs only. |

The two downloads are separate. You cannot install to an internal disk from the Live menu. Writing either download to a USB stick erases that stick.

## First aquarium

1. Get the **Live** ZIP and SHA256SUMS from the same release. Verify the ZIP, extract the IMG, and verify that too. In Windows PowerShell use `Get-FileHash .\filename.zip -Algorithm SHA256`, substituting the downloaded name. Repeat for the IMG. Stop on any mismatch.
2. Write the IMG as a disk image to a spare USB stick. Check its size and device name before writing. Reconnect the stick. If Windows offers to format another partition, cancel.
3. On the USB volume **FISHTANKCFG**, open **START HERE.txt**. Copy the supported Windows installer to the top level as **MarineAquarium3.exe**. Show file extensions to avoid a double .exe. Verify its SHA-256 against [Setup](setup.md).
4. Leave **license.txt** empty for demo mode. If registered, enter only your own key on one line. Keep this stick private. Eject it safely.
5. Boot the computer from the USB. Choose **Review in official installer** to read the terms. You can cancel. Allow time for the picture to restart several times as Fish³ compares graphics options.
6. Press **Space** for aquarium options, **S** for frame rate or **Ctrl+Alt+F** for Fish³ Settings. Shut down cleanly before removing the stick.

[Setup, dedicated installation and troubleshooting](setup.md) · [Hardware and buying tips](hardware.md)
