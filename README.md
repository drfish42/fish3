# Fish³

This sentence and the next few paragraphs were written by a human. 

Hi, I've been a big fan of the SereneScreen aquarium for over 25 years. I've hung out on the [fan forum](https://sereneforum.feldoncentral.com/index.php) that entire time and I've done cool projects like [this Rock Pi X aquarium](https://hothardware.com/reviews/rock-pi-x-digital-mini-aquarium-project) before (yes, that build runs on Fish³ now). This project is an extension of that fandom and a fun low-stakes learning experiment for me.

After the news of Jim cutting ties with Roku made so many headlines, I started thinking about simple ways for folks to get MA3 back on their TVs. I ended up here, two images for flash drives (one live boot and one installer, separated for safety) that could turn just about any PC into a dedicated MA3 appliance. The AIs have spelled out the details on this repo, so I won't preempt them here too much, but suffice to say that for about $35 in hardware you can probably have a better-looking version of MA3 running than Roku ever delivered.

Oh, and because I'm a big nerd, there's an Art Deco-ish GUI and some fairly sophisticated performance testing built in that should automatically select the best renderer and resolution to use for whatever computer and screen combination you put together. Also, networking has been stripped out of the images so this thing doesn't become some kind of security time bomb when it becomes massively out of date. There's also support for round screens (including a fully circle-friendly GUI), but I haven't tested it on round hardware. Yet.

Everything else you read from here on was written by an LLM (ChatGPT and Claude collaborated on this project as part of my experiment).

Turn an old PC and a spare screen into an offline aquarium. Fish³ boots straight into Marine Aquarium 3. If you’ve been using a Roku for an aquarium, try Fish³ on a spare desktop or laptop, a thin client, a NUC or an x86 compute stick.

**Automatic graphics setup.** On first start, Fish³ benchmarks the available renderers and picks the fastest one that passes a visual check. It then looks for the highest resolution that keeps the aquarium running smoothly, aiming for up to 60 FPS.

Both USB images are in testing. Downloads will be available under [Releases](https://github.com/drfish42/fish3/releases).

- **Live** runs from USB and leaves internal disks alone. You can skip internal storage entirely if you leave the USB stick plugged in.
- **Installer** requires UEFI and a keyboard. It **erases the entire selected internal disk**.

For either image, copy the [Marine Aquarium 3 installer](https://www.serenescreen.com/) to **FISHTANKCFG** as `MarineAquarium3.exe`.

**Want to start without a mouse or keyboard?** If you’ve read and agree to the Marine Aquarium 3 license, set `accept_eula=true` under `[setup]` in `settings.ini` before booting. This works for Live with automatic USB boot and for the aquarium after installation.

[Setup guide](setup.md) · [Hardware](hardware.md) · [Source](SOURCE.md) · [License](LICENSE.md)

## Screenshots

[Browse the full gallery](screenshots/) or open an individual 1024×768 screenshot.

| Screen | What to look for |
| --- | --- |
| [Marine Aquarium 3](screenshots/marine-aquarium-3.jpg) | The aquarium running in demo mode with the clock etched into the crystal. |
| [Graphics test results](screenshots/graphics.png) | In this example, Fish³ rejects the fastest renderer because it draws the scene incorrectly. |
| [Disk selection](screenshots/disks.png) · [Final check](screenshots/confirm.png) | The installer lists eligible drives and asks you to confirm the disk before erasing it. |
| [Startup clock](screenshots/clock.png) · [Set the clock](screenshots/set-clock.png) | Watch the countdown or set the date and time offline. |
| [Display](screenshots/display.png) · [Aquarium](screenshots/aquarium-settings.png) | Rotate a bar display, mask a round screen or schedule a nightly restart. |
| [System](screenshots/system.png) | Run the graphics tests again on the next start, restart the PC or shut it down. |
