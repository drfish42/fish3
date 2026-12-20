# Hardware and buying tips

Try a spare **64-bit x86 PC** first. An old desktop or laptop works well for a test. For something smaller, consider a thin client, an Intel NUC, another mini PC or an x86 compute stick. ARM-only devices and Roku players can't run these images.

For a rough minimum, think of a thin client with an older **Intel Atom** or **AMD Kabini** processor. Check that the particular model supports 64-bit x86 and can boot from USB. How smoothly the aquarium runs depends on the graphics hardware, screen resolution and number of fish.

## Do you need internal storage?

- **Live** runs from the USB stick. You can buy a computer with no internal drive if you're happy to leave the stick plugged in. Shut down before removing it.
- **Installer** needs a usable internal drive, UEFI boot and a keyboard. It **erases the entire selected drive**. After installation, the aquarium can start without the USB stick.

## Before you buy

Check local listings, computer recyclers, refurbishers or eBay. A barebones PC can cost more than a complete one once you add the missing parts.

- **Power supply** — Confirm that the seller includes a compatible power supply and its cord.
- **RAM** — Confirm that memory is installed. A listing that says “supports 8 GB” may include none.
- **Boot options** — Check that the computer starts, can boot from USB and has no firmware password blocking setup.
- **Display** — Match the video output to your screen and include any cables or adapters in the price. On a compute stick, check that you have enough USB ports for the boot drive and a keyboard.

Try [Live](setup.md#run-live) with the screen and cable you plan to use. Look at the fish, coral and motion as well as the frame rate. Once USB boot is automatic, you can [start without a mouse or keyboard](setup.md#choose-how-to-accept-the-license-before-booting).

<details>
<summary>Hardware we tested</summary>

Both the HP t430 and HP t520 thin clients passed Live, a fresh install and a second boot with the USB stick removed.

The t520 ran Live `eedf9eaa36e6` and Installer `4f5b772c54ea`. The t430 ran Live `c341fd2f3b36` and Installer `b9dff85c25b4`, before the boot menu spacing adjustment. On the t430, the installed aquarium selected 1680×1050 after retesting with 14 fish. Your results may vary.

</details>
