# How Fish³ chooses a picture

[The calibration module](src/live/calibration-v4.py) makes two decisions from measurements supplied by the aquarium session.

1. **Which renderer?** WineD3D provides the reference picture. Other renderers need a matching picture before their frame rate counts. The highest eligible median wins. A small lead counts, and exact ties follow the configured order.
2. **Which resolution?** Fish³ tries advertised modes that fit the display and the configured limit. It aims for 95% of the refresh rate up to 60 Hz. On a 60 Hz display, 57 FPS qualifies. That tolerance applies to resolution selection. It does not give a slower renderer preference.

For example, if a renderer measures 85 FPS with missing textures and fails the picture comparison, a matching renderer at 59 FPS can still win. If the counter supplies too few valid samples, Fish³ keeps the starting resolution.

## Browse the source

- [Graphics policy](src/live/graphics-policy-v4.py) and [hardware rules](src/live/graphics-policy-v4.json) identify renderer candidates. [Performance reporting](src/live/performance-v4.py) records the results.
- [Settings](src/live/appliance-settings-v4.py), [clock setup](src/live/clock-wizard-v4.py) and [configuration defaults](src/live/settings.ini) show how the appliance is configured.
- [Disk selection](src/installer/target_policy.py), [source detection](src/installer/source.py) and [review](src/installer/review.py) cover installation safeguards. [Initial configuration](src/installer/initial_config.py) limits which user files carry over.

## Run the portable tests

Use a Linux checkout with symbolic links enabled and Python 3.11 or newer. From the repository root run

```sh
python3 -I -B tools/test.py
```

The installer reads the same preference rules as Live through the `src/installer/deployment_preferences.py` symlink. The tests use fixtures and temporary files. No installation media, registration key, GPU or administrator privileges are needed. The tests do not qualify a bootable image. Avoid running individual appliance services on your workstation.

## Session and installation

[Session lifecycle](src/live/session-lifecycle-v4.py) coordinates first setup, display calibration and aquarium restarts. [The supervisor](src/live/session-supervisor-v4.py) manages launch state. [The Installer](src/installer/installation.py) and [disk layout code](src/installer/partitioned_disk.py) implement the dedicated installation. These modules are appliance components. Do not run them against your own disks.

See [build inputs and assembly](BUILD.md) and [third-party sources](sources/README.md). Build in a fresh disposable Linux VM. Assembly and USB qualification are separate steps. The build requires neither an existing Wine prefix nor Marine Aquarium 3.

[Licenses and attribution](LICENSE.md)
