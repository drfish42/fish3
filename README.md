# Fish³

Turn an old PC and a spare screen into an offline aquarium. Fish³ boots straight into Marine Aquarium 3. If you’ve been using a Roku for an aquarium, this is a PC alternative that can run on an inexpensive used thin client from eBay.

**Automatic graphics setup.** On first start, Fish³ benchmarks the available renderers and picks the fastest one that passes a visual check. It then looks for the highest resolution that keeps the aquarium running smoothly, aiming for up to 60 FPS.

Both USB images are in testing. Downloads will be available under [Releases](https://github.com/drfish42/fish3/releases).

- **Live** runs from USB and leaves internal disks alone. Try this first.
- **Installer** requires UEFI and a keyboard. It **erases the entire selected internal disk**.

For either image, copy the [Marine Aquarium 3 installer](https://www.serenescreen.com/) to **FISHTANKCFG** as `MarineAquarium3.exe`.

**Want to start without a mouse or keyboard?** If you’ve read and agree to the Marine Aquarium 3 license, set `accept_eula=true` under `[setup]` in `settings.ini` before booting. This works for Live with automatic USB boot and for the aquarium after installation.

[Setup guide](setup.md) · [Hardware](hardware.md) · [Source](SOURCE.md) · [License](LICENSE.md)
