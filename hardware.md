# Hardware and buying tips

Start with a spare 64-bit x86 computer. Live can [start without a mouse or keyboard](setup.md#choose-how-to-accept-the-license-before-booting) if USB boot is automatic. Keep a keyboard handy for firmware setup and disk installation. Try Live with the screen and cable you plan to keep. Graphics performance depends on the machine, chosen mode and number of fish.

| System | Role | Hardware checks |
| --- | --- | --- |
| HP t430 thin client | Small aquarium | Live, fresh install and second USB-free boot passed |
| HP t520 thin client | Second graphics platform and standard monitor | Live, fresh install and second USB-free boot passed |
| Other x86-64 PCs | Reuse a spare desktop, laptop or mini PC | Try Live first |
| ARM-only devices and Roku players | Outside the PC image target | Unsupported |

The t520 ran Live `eedf9eaa36e6` and Installer `4f5b772c54ea`. The t430 ran Live `c341fd2f3b36` and Installer `b9dff85c25b4`, before the boot menu spacing adjustment. On the t430, the installed aquarium selected 1680×1050 after retesting with 14 fish. Your results may vary.

## Looking on eBay

Search for “HP t430 thin client” or “HP t520 thin client”. Check the label in the photograph. A ThinkPad T430 is a different computer.

- Compare total cost including shipping, a matching power supply, a USB stick and display cables or adapters.
- Ask whether it boots, whether USB boot is enabled and whether firmware settings are password locked. Avoid parts-only listings unless you intend to repair them.
- Verify installed RAM and internal storage. Some listings are missing components. A permanent installation needs a usable internal disk and UEFI boot.
- Match the actual video output to the monitor input. Verify the display's native resolution and orientation. A compatible connector alone does not guarantee a particular frame rate.
- Prefer a return option until you have seen the aquarium on your display. Inspect the fish, background textures and motion before deciding based on FPS.
