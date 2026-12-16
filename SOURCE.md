# How Fish³ chooses a picture

[The calibration module](src/live/calibration-v4.py) makes two decisions from measurements supplied by the aquarium session.

1. **Which renderer?** WineD3D provides the reference picture. Other renderers need a matching picture before their frame rate counts. The highest eligible median wins. A small lead counts, and exact ties follow the configured order.
2. **Which resolution?** Fish³ tries advertised modes that fit the display and the configured limit. It aims for 95% of the refresh rate up to 60 Hz. On a 60 Hz display, 57 FPS qualifies. That tolerance applies to resolution selection. It does not give a slower renderer preference.

For example, if a renderer measures 85 FPS with missing textures and fails the picture comparison, a matching renderer at 59 FPS can still win. If the counter supplies too few valid samples, Fish³ keeps the starting resolution.

## Run the tests

From the repository root with Python 3.11 or newer, run

```sh
python3 -I -B src/live/test-calibration-v4.py
```

[The tests](src/live/test-calibration-v4.py) use synthetic inputs and the Python standard library. They need no graphics hardware, disk access beyond loading the code, or Marine Aquarium installation.

## Source status

This first snapshot covers calibration. The session that supplies measurements, image comparison, installer, build instructions and dependency sources are still being prepared. This checkout cannot build a USB image yet. Marine Aquarium 3 is supplied separately by the user.
