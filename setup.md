# Setup and troubleshooting

## Verify the two files

Download one ZIP and SHA256SUMS from the same release. Choose Live unless you intend to erase a disk. Open PowerShell in the download folder. For Live, run

```powershell
Get-FileHash .\fish3-live.zip -Algorithm SHA256
```

Compare the entire result with the **fish3-live.zip** line in SHA256SUMS. Extract the ZIP into an empty folder, then run Get-FileHash on the single IMG in that folder. Compare with the matching versioned **fish3-live-….img** line. For Installer use the two **fish3-installer** entries instead. Stop if the filenames or hashes disagree. Write the extracted IMG to USB with a disk imaging tool. Copying the file onto a formatted stick will not make it bootable.

## Before booting either USB

Use the Windows Marine Aquarium 3 installer from [SereneScreen](https://www.serenescreen.com/). The supported file has SHA-256

```text
e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5
```

Run `Get-FileHash .\MarineAquarium3.exe -Algorithm SHA256` in its folder. If the official download has changed, stop and check for an updated Fish³ release. Renaming a different version cannot make it compatible. Do not obtain old binaries from strangers.

The USB should now have START HERE.txt, settings.ini, license.txt and your MarineAquarium3.exe on FISHTANKCFG. Leave `accept_eula=false` and `registration=auto`. The first lets you review the license. The second uses the presence of your key to choose registered or demo setup. A key is separate from consent.

## Make a dedicated aquarium

Test Live first. Back up everything on the target disk and disconnect any unnecessary drives. Prepare the separate Installer USB exactly as above **before** starting the installation. Choose the UEFI USB entry. Compare the target model, capacity and identifier with your intended disk. Cancel if anything is ambiguous. Typing ERASE and confirming authorizes replacement of the whole disk. Keep power and USB connected until completion. Remove the stick when prompted and restart from the internal disk. Review MA3's license there. Boot a second time with the USB still removed.

There is no supported in-place upgrade. Reinstalling erases the disk again. Keep your installer and registration information safe elsewhere.

## Offline operation

The appliance does not need an internet connection. Download the installer on another computer. Keep the USB private, especially after first use. It can contain a registration key, settings, logs and small comparison pictures.

## Everyday controls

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
