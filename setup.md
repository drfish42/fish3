# Set up Fish³

Choose **Live** to run from USB without changing internal disks. Choose **Installer** only for a fresh installation that **erases an entire internal disk**. The Live USB has no disk installer.

## Prepare either USB

1. Download `fish3-live.zip` or `fish3-installer.zip` and `SHA256SUMS` from the same [release](https://github.com/drfish42/fish3/releases). GitHub’s **Code** menu downloads source files.
2. In PowerShell, run `Get-FileHash .\fish3-live.zip -Algorithm SHA256` in the download folder. Substitute the Installer filename if needed. Compare the full hash with the matching line in `SHA256SUMS`. Extract the ZIP, run the same command with the exact `.img` filename and compare that hash with the [IMG checksums](sources/rc2-images.sha256). Stop on any mismatch.
3. On Windows, open [Rufus](https://rufus.ie/). Under **Device**, choose your spare USB stick. Click **SELECT** and open the extracted `.img` file. **This erases the entire USB stick.** Double-check the device, then click **START**. If Rufus offers a choice, select **Write in DD Image mode**. Rufus may write the image directly without asking. Copying the file to the stick won’t make it bootable.
4. Reconnect the stick. Cancel any Windows prompt to format a partition. Open **FISHTANKCFG** and look for **START HERE.txt**.

## Add Marine Aquarium 3

Fish³ is an independent project. You supply the Windows installer from [SereneScreen](https://www.serenescreen.com/) and, optionally, your registration key. Copy the installer to the top level of **FISHTANKCFG** as `MarineAquarium3.exe`. Show file extensions to avoid a double `.exe`. The supported SHA-256 is

```text
e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5
```

Run `Get-FileHash .\MarineAquarium3.exe -Algorithm SHA256` in its folder. If the official download has changed, stop and check for an updated Fish³ release. Renaming a different version cannot make it compatible. Do not obtain old binaries from strangers.

Leave `registration=auto` in `settings.ini`. Leave `license.txt` empty for demo mode or put your own key on one line. A registration key does not accept the license.

## Choose how to accept the license before booting

On **FISHTANKCFG**, open `settings.ini` in a text editor. Under `[setup]`, edit the existing line.

- **Review on first start** — Leave `accept_eula=false` (the default). Choose **Review in official installer** when prompted. You can cancel. For Installer, this happens on the first start from the internal disk.
- **Start without a mouse or keyboard** — Only if you’ve already read and agree to the Marine Aquarium 3 license, change the line to `accept_eula=true`. Save before booting either USB. Installer copies this choice to the internal disk. You still need a keyboard to confirm disk erasure.

Eject the stick safely. The computer may need a keyboard once to select a boot device or change its firmware settings.

## Run Live

Boot from the Live USB and leave it connected. With automatic USB boot and the license accepted in advance, Live can start with neither a keyboard nor a mouse attached. Allow several screen restarts while Fish³ tests graphics. Shut down before removing the stick.

## Install on an internal disk

1. Try Live first. Back up the target disk and disconnect unnecessary drives. Connect a keyboard and boot the separate Installer stick in UEFI mode.
2. Check the disk model, capacity and identifier. Cancel if unsure. Type `ERASE` and confirm only when ready to **erase the whole disk**.
3. Keep power and USB connected until installation finishes. Remove the stick when prompted and restart from the internal disk.
4. Complete license review if prompted. Allow time for the graphics tests. Check that the aquarium starts again with the USB removed. With advance acceptance and automatic internal boot, the aquarium can start without a mouse or keyboard.

There is no supported in-place upgrade. Reinstalling erases the disk again. Keep your installer and registration information safe elsewhere.

## Offline operation

The appliance does not need an internet connection. Download the installer on another computer. Keep the USB private, especially after first use. It can contain a registration key, settings, logs and small comparison pictures.

## Everyday controls

Press **Ctrl+Alt+F** for Fish³ Settings, **Space** for aquarium options or **S** for the frame rate.

- Start with automatic graphics and resolution. Fish³ compares pictures and speed. A fast renderer may be rejected for visual defects. The highest measured frame rate among eligible renderers wins. Use Ctrl+Alt+F → System to request another test on next start.
- In Display, preview a rotation or resolution and check that Settings fits before keeping it. Wait for rollback if unreadable. For manual MA3 modes turn off automatic resolution, save, then press Space. A fixed resolution, rotation or renderer may limit the list. Try WineD3D on an ordinary monitor.
- The USB settings file includes commented examples. Keep the defaults unless you need a specific override. Native aquarium preferences can be adjusted with Space. Use a short power-button press or Settings to shut down.

## If something goes wrong

| Symptom | Check |
| --- | --- |
| Setup cannot find MA3 | Check the volume, filename, hidden extensions and hash. Correct the USB before installing. |
| No aquarium after cancelling | Setup stops without consent. Restart to review the terms when ready. |
| No eligible disk | Check UEFI mode and internal storage. Never override the disk checks. Return to Live if uncertain. |
| Wrong picture or sluggish motion | Restore automatic graphics, request a retest and inspect the image. Use S to compare frame rates. |
| Need help | Record the release, computer model, screen mode and symptom. Review fishtank.log privately. Never post a license, raw USB image, unredacted diagnostics or aquarium comparison pictures. |
