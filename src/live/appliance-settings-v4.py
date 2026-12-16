#!/usr/bin/env python3
"""Fish³ Settings (Ctrl+Alt+F). Never opens the Wine prefix or registration files."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree

LIB = Path(__file__).resolve().parent
STATE = Path.home() / ".local/share/fishtank-squared"
FILENAME = "appliance-preferences-v4.json"
spec = importlib.util.spec_from_file_location("fishtank_ui_preferences", LIB / "preferences-v4.py")
preferences = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preferences)
BOOL = ("", "true", "false")
SECTIONS = {
    "Display": (
        ("rotation", "Rotation", ("", *preferences.ROTATIONS)),
        ("resolution", "Screen resolution", None),
        ("auto_resolution", "Automatic resolution", BOOL),
        ("limit_60hz", "Limit to 60 Hz", BOOL),
        ("lock_resolution", "Keep screen resolution", BOOL),
        ("display_mask", "Round screen", ("", "none", "circle")),
        ("display_mask_size", "Circle size", None),
        ("display_mask_x", "Circle left-right", None),
        ("display_mask_y", "Circle up-down", None),
    ),
    "Graphics": (("renderer", "Application renderer", ("", "auto", "wined3d_gl", "gallium_nine", "dxvk", "dxvk2", "dxvk1")),),
    "Appliance": (
        ("time_zone", "Time zone", None),
        ("daily_restart", "Daily restart", BOOL),
        ("daily_restart_time", "Restart time", None),
    ),
    "Maintenance": (),
    "Diagnostics": (),
}
ALLOWED = {key for fields in SECTIONS.values() for key, _, _ in fields}
LEGACY_AQUARIUM = {"bubbles", "music", "bubble_sound", "auto_pan", "crystal", "fish"}
LABELS = {
    "": "Use existing setting", "true": "On", "false": "Off", "auto": "Automatic",
    "wined3d_gl": "Compatibility (GL)", "gallium_nine": "Gallium Nine",
    "dxvk": "DXVK (Vulkan, best version)", "dxvk2": "DXVK 2.6.2 (Vulkan 1.3)",
    "dxvk1": "DXVK 1.10.3 (older Vulkan GPUs)", "hidden": "Hidden", "shown": "Shown",
    "digital_clock": "Digital clock", "random16": "Random group", "one_each": "One of each",
    "normal": "Normal", "left": "Left", "right": "Right", "inverted": "Upside down",
    "none": "None", "circle": "Circle",
}



def override_file(state):
    try:
        generation = Path("/run/fishtank-deployment/generation").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return state / FILENAME
    if not re.fullmatch(r"[0-9a-f]{64}", generation):
        raise ValueError("Invalid installed deployment")
    return state / f"appliance-preferences-{generation}.json"


def load(state):
    try:
        descriptor = os.open(override_file(state), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("Settings must be a regular file")
        data = file.read(4097)
    if len(data) > 4096:
        raise ValueError("Settings file is too large")
    values = json.loads(data)
    if type(values) is not dict or not values.keys() <= (ALLOWED | LEGACY_AQUARIUM):
        raise ValueError("Invalid appliance settings file")
    if any(type(value) is not str for value in values.values()):
        raise ValueError("Invalid appliance setting value")
    return {key: preferences._preference(key, value) for key, value in values.items() if key in ALLOWED}


def save(state, values):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=state, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(values, file)
            file.flush()
            os.fsync(file.fileno())
            os.replace(temporary, override_file(state))
            descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)


def config(source, output):
    namespace = "http://openbox.org/3.4/rc"
    ElementTree.register_namespace("", namespace)
    tree = ElementTree.parse(source)
    def tag(name):
        return f"{{{namespace}}}{name}"
    keyboard = tree.getroot().find(tag("keyboard"))
    if keyboard is None:
        keyboard = ElementTree.SubElement(tree.getroot(), tag("keyboard"))
    bind = ElementTree.SubElement(keyboard, tag("keybind"), key="C-A-f")
    action = ElementTree.SubElement(bind, tag("action"), name="Execute")
    ElementTree.SubElement(action, tag("command")).text = f"/usr/bin/python3 -I {LIB / Path(__file__).name}"
    tree.write(output, encoding="utf-8", xml_declaration=True)


def state_ready():
    try:
        fields = subprocess.check_output(
            ["findmnt", "-rn", "-o", "FSTYPE,OPTIONS", "--mountpoint", str(STATE)],
            text=True, timeout=5,
        ).split()
        return len(fields) == 2 and fields[0] == "ext4" and "rw" in fields[1].split(",")
    except (OSError, subprocess.SubprocessError):
        return False


def display_target(values):
    report = subprocess.check_output(["xrandr", "--query"], text=True, timeout=5)
    targets = []
    for line in report.splitlines():
        match = re.match(r"^([A-Za-z0-9-]+) connected (?:primary )?(\d+x\d+)\+\d+\+\d+ (?:(left|right|inverted) )?\(", line)
        if match:
            targets.append(match.groups())
    if len(targets) != 1:
        raise ValueError("Display preview requires one active display")
    output, mode, rotation = targets[0]
    rotation = rotation or "normal"
    if rotation in ("left", "right"):
        mode = "x".join(reversed(mode.split("x")))
    proposed = values.get("rotation", rotation)
    if proposed == "auto":
        width, height = map(int, values.get("resolution", mode).split("x"))
        proposed = "right" if height > width else "normal"
    return output, mode, rotation, values.get("resolution", mode), proposed


def verified_geometry(output, mode, rotation):
    # Tk may still report the screen size from before RandR's change.
    if display_target({})[:3] != (output, mode, rotation):
        raise ValueError("Display did not switch to the requested mode")
    width, height = map(int, mode.split("x"))
    return (height, width) if rotation in ("left", "right") else (width, height)


def restore_display(output, mode, rotation):
    subprocess.run(["xrandr", "--output", output, "--mode", mode, "--rotate", rotation],
                   check=True, timeout=6)


def preview_watchdog(output, mode, rotation):
    ready, _, _ = select.select([sys.stdin], [], [], 15)
    # The independent guard starts before RandR. Give the user a full
    # ten seconds after drawing, even on slower machines.
    reply = sys.stdin.readline() if ready else ""
    if reply == "preview-ready\n":
        ready, _, _ = select.select([sys.stdin], [], [], 15)
        reply = sys.stdin.readline() if ready else ""
    if reply != "restore-complete\n":
        restore_display(output, mode, rotation)


def settings_stage(stage):
    try:
        (STATE / "v4-settings-stage.txt").write_text(stage + "\n", encoding="ascii")
    except OSError:
        pass


DEPLOYMENT_INI = (Path("/run/fishtank-deployment/settings.ini"), Path("/run/fishtank-config/settings.ini"))
ZONES = ("America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles",
         "America/Anchorage", "Pacific/Honolulu", "America/Toronto", "America/Vancouver", "Europe/London",
         "Europe/Dublin", "Europe/Paris", "Europe/Berlin", "Europe/Madrid", "Europe/Rome", "Europe/Amsterdam",
         "Europe/Stockholm", "Australia/Sydney", "Australia/Melbourne", "Australia/Brisbane", "Australia/Perth",
         "Pacific/Auckland", "Asia/Tokyo", "Asia/Singapore")
ON_OFF = (("true", "On"), ("false", "Off"))
# The Fish³ pages (owner mockups, Dec 2026). MA3's own options (fish,
# crystal, sound, resolution) live in MA3's Space menu and are not repeated.
# Kinds: a tuple of (value, name) choices, "time", "zone", "step" or "clock".
PAGES = {
    "Aquarium": (
        ("daily_restart", "Nightly restart", "Restarts the aquarium once a day for fresh random fish", ON_OFF),
        ("daily_restart_time", "Restart time", "24-hour clock", "time"),
        ("time_zone", "Daylight saving",
         "Off keeps the clock exactly as set. Pick your region to change it automatically", "zone"),
        ("@clock", "Clock", "Date and time of this computer", "clock"),
    ),
    "Display": (
        ("rotation", "Rotation", "Automatic turns tall screens sideways",
         (("auto", "Automatic"), ("normal", "Normal"), ("left", "Left"), ("right", "Right"), ("inverted", "Upside down"))),
        ("auto_resolution", "Automatic resolution",
         "For manual control, turn this off, save, then press Space in MA3. Rotated or fixed panels may lock the mode", ON_OFF),
        ("limit_60hz", "Limit to 60 Hz", "Saves power on fast monitors; the aquarium is made for 60", ON_OFF),
        ("display_mask", "Round screen",
         "Round layout and a circle that hides the corners. Square screens always use the round layout",
         (("none", "Off"), ("circle", "On"))),
        ("display_mask_size", "Circle size", "Percent of the screen's shorter side", "step"),
        ("display_mask_x", "Circle left–right", "0 is the left edge, 100 the right", "step"),
        ("display_mask_y", "Circle up–down", "0 is the top edge, 100 the bottom", "step"),
    ),
    "Graphics": (
        ("renderer", "Graphics mode", "Automatic picks the fastest verified picture. Unsupported modes are skipped",
         (("auto", "Automatic"), ("dxvk2", "DXVK 2.6.2"), ("dxvk1", "DXVK 1.10.3"),
          ("gallium_nine", "Gallium Nine"), ("wined3d_gl", "WineD3D"))),
    ),
    "System": (),
}
CIRCLE_KEYS = ("display_mask_size", "display_mask_x", "display_mask_y")
# Kinds of change (fishtank.log stage SAVED_*): MA3 restarts when Settings closes either way.
LIVE_KEYS = {"display_mask", *CIRCLE_KEYS, "daily_restart", "daily_restart_time"}
RESTART_KEYS = {"rotation", "auto_resolution", "limit_60hz", "renderer", "time_zone"}
DEFAULTS = {"daily_restart": "false", "daily_restart_time": "00:00", "time_zone": "",
            "rotation": "auto", "auto_resolution": "true", "limit_60hz": "false",
            "display_mask": "none", "display_mask_size": "100", "display_mask_x": "50",
            "display_mask_y": "50", "renderer": "auto"}
NAVY, DEEP, LINE, RULE = "#0E1A2B", "#16263B", "#3A4A5F", "#22324A"
BRASS, BRASS_HI, CREAM, SOFT, MUTED, FAINT = "#C9A45C", "#E3C47E", "#EDE6D6", "#C7CFD9", "#A9B4C2", "#7F8B99"
ENGINE_NAMES = {"wined3d_gl": "WineD3D", "gallium_nine": "Gallium Nine", "dxvk2": "DXVK 2.6.2", "dxvk1": "DXVK 1.10.3"}


def deployment_options():
    """Values from the deployment settings.ini (never license.txt), else {}."""
    for path in DEPLOYMENT_INI:
        try:
            with path.open("rb") as file:
                data = file.read(4097)
            return preferences.parse_document(data)[3]
        except (OSError, ValueError):
            continue
    return {}


def text_value(value):
    return str(value).lower() if isinstance(value, bool) else str(value)


def effective(key, overrides, deployment):
    if key in overrides:
        return text_value(overrides[key])
    if key in deployment:
        return text_value(deployment[key])
    return DEFAULTS.get(key, "")


def merged_overrides(selected, overrides, deployment):
    """New override dict: a choice equal to the deployment value is no override."""
    result = {key: text_value(value) for key, value in overrides.items()}
    for key, value in selected.items():
        if key.startswith("@"):
            continue
        base = text_value(deployment[key]) if key in deployment else effective(key, {}, {})
        if value == base or (key == "time_zone" and value == ""):
            result.pop(key, None)
        else:
            preferences._preference(key, value)
            result[key] = value
    return result


def save_effect(before, after):
    """'restart' if a saved change needs MA3 restarted, 'live' if it applies at once."""
    changed = {key for key in after if after[key] != before.get(key)}
    if changed & RESTART_KEYS:
        return "restart"
    return "live" if changed & LIVE_KEYS else "none"


def layout_mode(width, height, round_on):
    """round (round switch or square screen), bar (1920x480), tall (portrait) or normal."""
    if round_on or width == height:
        return "round"
    if width >= 2.6 * height:
        return "bar"
    if height >= 1.6 * width:
        return "tall"
    return "normal"


def round_circle(width, height, round_on, size=100, x=50, y=50):
    """(left, top, diameter) of the round layout: the mask's circle (mask.c maths)
    with the round switch on, else the centred circle of a square screen."""
    if not round_on:
        diameter = min(width, height)
        return (width - diameter) // 2, (height - diameter) // 2, diameter
    diameter = min(width * int(size) // 100, height * int(size) // 100)
    return (width - diameter) * int(x) // 100, (height - diameter) * int(y) // 100, diameter


def round_values(state=STATE):
    """(round_on, size, x, y) from Settings overrides, then settings.ini (clock screens)."""
    try:
        overrides = {key: text_value(value) for key, value in load(state).items()}
    except (OSError, ValueError):
        overrides = {}
    deployment = deployment_options()
    values = [effective(key, overrides, deployment) for key in ("display_mask", *CIRCLE_KEYS)]
    return (values[0] == "circle", *[int(value) for value in values[1:]])


def step_values(key, current):
    """Choices for the ‹ › controls: circle percentages and 15-minute times."""
    if key == "daily_restart_time":
        values = [f"{m // 60:02}:{m % 60:02}" for m in range(0, 1440, 15)]
    elif key == "display_mask_size":
        values = [str(v) for v in range(20, 101, 5)]
    else:
        values = [str(v) for v in range(0, 101, 5)]
    if current and current not in values:
        values.append(current)
        values.sort(key=lambda v: (int(v.replace(":", "")) if v.replace(":", "").isdigit() else 0))
    names = {v: (v if key == "daily_restart_time" else f"{v} %") for v in values}
    return [(v, names[v]) for v in values]


def _greedy(heights, capacity, columns):
    screens, screen, column, used = [], [], 0, 0
    for index, height in enumerate(heights):
        if screen and used + height > capacity:
            column += 1
            used = 0
            if column >= columns:
                screens.append(screen)
                screen, column = [], 0
        screen.append((index, column))
        used += height
    if screen:
        screens.append(screen)
    return screens or [[]]


def chunk_rows(heights, capacity, columns=1):
    """Split rows (by height) into screens of up to `columns` columns that fit `capacity`.
    When a page fits on one screen of several columns, its rows are spread across them."""
    screens = _greedy(heights, capacity, columns)
    if columns > 1 and len(screens) == 1 and heights:
        target = max(max(heights), sum(heights) / columns)
        while target < capacity:
            balanced = _greedy(heights, target, columns)
            if len(balanced) == 1:
                return balanced
            target *= 1.08
    return screens


def layout_problems(window, circle=None):
    """Clipped, squeezed or overlapping text widgets, for the layout test."""
    problems, boxes = [], []
    width, height = window.winfo_width(), window.winfo_height()

    def walk(widget):
        for child in widget.winfo_children():
            if not child.winfo_ismapped():
                continue
            kind = child.winfo_class()
            if kind in ("Label", "Button", "Entry"):
                x, y = child.winfo_rootx(), child.winfo_rooty()
                w, h = child.winfo_width(), child.winfo_height()
                name = (child.cget("text") if kind != "Entry" else "entry") or child.winfo_name()
                if w + 1 < child.winfo_reqwidth() or h + 1 < child.winfo_reqheight():
                    problems.append(f"squeezed: {name!r} {w}x{h} < {child.winfo_reqwidth()}x{child.winfo_reqheight()}")
                if x < 0 or y < 0 or x + w > width or y + h > height:
                    problems.append(f"off screen: {name!r} at {x},{y} {w}x{h}")
                if circle is not None:
                    left, top, diameter = circle
                    r = diameter / 2
                    cx, cy = left + r, top + r
                    for px, py in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
                        if (px - cx) ** 2 + (py - cy) ** 2 > (r + 2) ** 2:
                            problems.append(f"outside circle: {name!r} at {x},{y} {w}x{h}")
                            break
                boxes.append((name, x, y, w, h))
            walk(child)
    walk(window)
    for i, (a, ax, ay, aw, ah) in enumerate(boxes):
        for b, bx, by, bw, bh in boxes[i + 1:]:
            overlap_w = min(ax + aw, bx + bw) - max(ax, bx)
            overlap_h = min(ay + ah, by + bh) - max(ay, by)
            if overlap_w > 2 and overlap_h > 2:
                problems.append(f"overlap: {a!r} and {b!r}")
    return problems


def request_power(action, directory=Path("/run/fish3-power"), run=subprocess.run):
    """The two path units have fixed commands, no arguments taken from Settings."""
    if action not in ("poweroff", "reboot"):
        raise ValueError("Invalid power action")
    run(["systemctl", "is-active", "--quiet", f"fish3-{action}.path"], check=True, timeout=4)
    (directory / action).write_bytes(b"")


def result_notes(state):
    """Keep probe failures distinct from rejected and unverified pictures."""
    try:
        text = (state / "v4-calibration-trials.txt").read_text(encoding="ascii")[:8192]
    except (OSError, UnicodeError):
        return []
    pictures = dict(re.findall(r"^V4_CALIBRATION_PICTURE=(\w+):(MATCH|MISMATCH|UNKNOWN):", text, re.M))
    notes = []
    for key, value in re.findall(r"^V4_CALIBRATION_ENGINE_FPS=(\w+):\d+x\d+:([^:]+):\d+$", text, re.M):
        if key not in ENGINE_NAMES:
            continue
        if value == "FAILED":
            reason = "Probe failed"
        elif pictures.get(key) == "MISMATCH":
            reason = "Rendering Artifacts Detected"
        elif key != "wined3d_gl" and pictures.get(key) != "MATCH":
            reason = "Picture unverified"
        elif value == "NA":
            reason = "FPS unavailable"
        else:
            continue
        notes.append(f"{ENGINE_NAMES[key]} — {reason}")
    if "V4_CALIBRATION_ENGINE_CHOICE=wined3d_gl" in text and not re.search(
            r"ENGINE_FPS=wined3d_gl:\d+x\d+:[0-9.]+:", text):
        notes.append("WineD3D — safe fallback")
    return notes


def oriented_mode(mode, rotation):
    if not mode:
        return mode
    w, h = map(int, mode.split("x"))
    if rotation in ("left", "right") or (rotation == "auto" and h > w):
        return f"{h}x{w}"
    return mode


def engine_results(state):
    """[(engine, fps, chosen)] from the last calibration, best effort."""
    try:
        text = (state / "v4-calibration-trials.txt").read_text(encoding="ascii")[:4096]
    except (OSError, UnicodeError):
        return [], None
    chosen = re.search(r"^V4_CALIBRATION_ENGINE_CHOICE=([a-z0-9_]+)$", text, re.M)
    rows = [(m[1], float(m[2])) for m in re.finditer(
        r"^V4_CALIBRATION_ENGINE_FPS=([a-z0-9_]+):\d+x\d+:([0-9.]+):\d+$", text, re.M)]
    mode = re.search(r"^V4_CALIBRATION_ENGINE_FPS=[a-z0-9_]+:(\d+x\d+):", text, re.M)
    rows.sort(key=lambda row: -row[1])
    return [(engine, fps, chosen is not None and engine == chosen[1]) for engine, fps in rows], \
        (mode[1] if mode else None)


def desktop(*, managed=False, test=None):
    """Fish³ Settings (Ctrl+Alt+F opens it at once over the aquarium; Dec 2026).

    MA3 closes underneath and starts again with the saved settings when Settings
    closes. test = {"out": dir, "state": dir} renders every screen, writes
    layout-report.json and PNGs."""
    runtime = Path("/run/user") / str(os.getuid())
    state = Path(test["state"]) if test else STATE
    if test is None:
        menu_lock = (runtime / "fishtank-settings.lock").open("a")
        try:
            fcntl.flock(menu_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            menu_lock.close()
            return
        if state_ready():
            settings_stage("REQUESTED")
        # MA3 stops drawing for good once another window takes the screen (Nov 30
        # runs: focus restored, aquarium still black). So Settings opens at once on
        # top and MA3 is closed underneath right away; the supervisor relaunches it
        # with the saved settings as soon as this window (and its lock) is gone.
        try:
            (runtime / "fishtank-settings-return").touch(mode=0o600)
        except OSError:
            pass
    import tkinter as tk
    import tkinter.font as tkfont

    window = tk.Tk()
    window.title("Fish³ Settings")
    window.attributes("-topmost", True)
    sw, sh = window.winfo_screenwidth(), window.winfo_screenheight()
    window.geometry(f"{sw}x{sh}+0+0")
    window.attributes("-fullscreen", True)
    window.configure(bg=NAVY)
    ui = {"page": "Display", "screen": 0, "screens": 1, "dirty": False, "unit": 1.0, "mode": "normal",
          "circle": None, "focus_key": None}
    rows_focus = []      # (key, widget) on the current screen, top to bottom
    saved = {"any": False}
    message = tk.StringVar()

    def font(px, bold=False):
        return ("DejaVu Sans", -max(12, int(px * ui["unit"])), "bold" if bold else "normal")

    def S(px):
        return int(px * ui["unit"])

    def fail(text):
        for child in window.winfo_children():
            child.destroy()
        frame = tk.Frame(window, bg=NAVY)
        frame.place(relx=0.5, rely=0.5, anchor="center")
        tk.Label(frame, text=text, font=font(22), fg=CREAM, bg=NAVY).pack(padx=S(30), pady=S(20))
        tk.Button(frame, text="Return to aquarium", command=window.destroy, font=font(18, True), fg=NAVY,
                  bg=BRASS, relief="flat").pack(pady=S(10))
        window.bind("<KeyRelease-Escape>", lambda _: window.destroy())
        window.mainloop()

    if test is None and not state_ready():
        fail("Persistent storage is unavailable.")
        return
    try:
        overrides = {key: text_value(value) for key, value in load(state).items()}
    except (OSError, ValueError):
        fail("The saved settings are invalid.")
        return
    deployment = deployment_options() if test is None else test.get("deployment", {})
    keys = [field[0] for fields in PAGES.values() for field in fields if not field[0].startswith("@")]
    original = {key: effective(key, overrides, deployment) for key in keys}
    chosen = dict(original)
    pages = tuple(PAGES)

    def mark_dirty():
        ui["dirty"] = chosen != original

    def round_on():
        return chosen["display_mask"] == "circle"

    def visible_fields(page):
        return [f for f in PAGES[page] if f[0] not in CIRCLE_KEYS or round_on()]

    # ---- controls -------------------------------------------------------
    def focus_ring(widget):
        widget.configure(highlightthickness=max(2, S(2)), highlightcolor=CREAM, highlightbackground=NAVY,
                         takefocus=1)

    def pick(key, value, rebuild=False):
        chosen[key] = value
        mark_dirty()
        if rebuild:
            ui["focus_key"] = key
            build()

    def cycler(parent, key, choices, px):
        """‹ value › : Left/Right or a click on either arrow changes it."""
        frame = tk.Frame(parent, bg=NAVY)
        names = dict(choices)
        values = [value for value, _ in choices]
        left = tk.Label(frame, text="‹", font=font(px + 6, True), fg=BRASS, bg=NAVY, padx=S(8))
        value_label = tk.Label(frame, text=names.get(chosen[key], chosen[key] or "Off"), font=font(px, True),
                               fg=CREAM, bg=NAVY, padx=S(6), pady=S(4))
        right = tk.Label(frame, text="›", font=font(px + 6, True), fg=BRASS, bg=NAVY, padx=S(8))
        for widget in (left, value_label, right):
            widget.pack(side="left")
        focus_ring(frame)
        rebuild = key == "display_mask" or key in CIRCLE_KEYS

        def turn(delta):
            index = values.index(chosen[key]) if chosen[key] in values else 0
            value = values[(index + delta) % len(values)]
            value_label.configure(text=names[value])
            pick(key, value, rebuild and ui["mode"] == "round" or key == "display_mask")
            return "break"
        frame.bind("<Left>", lambda _e: turn(-1))
        frame.bind("<Right>", lambda _e: turn(1))
        frame.bind("<Return>", lambda _e: turn(1))
        frame.bind("<space>", lambda _e: turn(1))
        left.bind("<Button-1>", lambda _e: (frame.focus_set(), turn(-1)))
        right.bind("<Button-1>", lambda _e: (frame.focus_set(), turn(1)))
        value_label.bind("<Button-1>", lambda _e: (frame.focus_set(), turn(1)))
        return frame, frame

    def segmented(parent, key, choices, width, px):
        """Buttons for each choice on their own line(s), wrapping inside `width`."""
        frame = tk.Frame(parent, bg=NAVY)
        buttons, measure = {}, tkfont.Font(font=font(px, True))
        column = line = used = 0
        for value, name in choices:
            need = measure.measure(name) + 2 * S(14) + 8
            if used and used + need > width:
                line, column, used = line + 1, 0, 0
            widget = tk.Button(frame, text=name, relief="flat", bd=0, padx=S(14), pady=S(8),
                               activebackground=BRASS_HI)
            focus_ring(widget)
            widget.grid(row=line, column=column, sticky="w", padx=(0, S(6)), pady=(0, S(6)))
            column += 1
            used += need + S(6)
            buttons[value] = widget
        values = [value for value, _ in choices]
        rebuild = key == "display_mask"

        def paint():
            for value, widget in buttons.items():
                on = chosen[key] == value
                widget.configure(bg=BRASS if on else NAVY, fg=NAVY if on else CREAM, font=font(px, on))

        def choose(value):
            pick(key, value, rebuild)
            if not rebuild:
                paint()
                buttons[value].focus_set()
            return "break"

        def turn(delta):
            index = values.index(chosen[key]) if chosen[key] in values else 0
            return choose(values[(index + delta) % len(values)])
        for value, widget in buttons.items():
            widget.configure(command=lambda v=value: choose(v))
            widget.bind("<Return>", lambda _e, v=value: choose(v))
            widget.bind("<space>", lambda _e, v=value: choose(v))
            widget.bind("<Left>", lambda _e: turn(-1))
            widget.bind("<Right>", lambda _e: turn(1))
        paint()
        return frame, buttons.get(chosen[key], next(iter(buttons.values())))

    def action_button(parent, text, command, px, primary=False):
        widget = tk.Button(parent, text=text, command=command, font=font(px, primary),
                           fg=NAVY if primary else CREAM, bg=BRASS if primary else NAVY,
                           activebackground=BRASS_HI if primary else DEEP,
                           activeforeground=NAVY if primary else CREAM, relief="flat", bd=0,
                           padx=S(18), pady=S(7))
        focus_ring(widget)
        widget.configure(highlightbackground=BRASS if primary else LINE)
        widget.bind("<Return>", lambda _e: command())
        return widget

    # ---- rows -----------------------------------------------------------
    def sizes():
        mode = ui["mode"]
        if mode == "round":       # owner: body type at least 4% of the diameter (720 units)
            return {"title": 29, "note": 0, "value": 30, "small": 29}
        if mode == "bar":
            return {"title": 24, "note": 0, "value": 24, "small": 20}
        return {"title": 20, "note": 14, "value": 16, "small": 15}

    def set_clock():
        clock = LIB / "clock-screen-v4.py"
        window.withdraw()
        try:
            args = [sys.executable, "-I", str(clock), "--setter"]
            if round_on():
                args += [chosen["display_mask_size"], chosen["display_mask_x"], chosen["display_mask_y"]]
            result = subprocess.run(args, timeout=300, check=False).returncode
            message.set({0: "Clock set.", 2: "Clock unchanged.",
                         3: "The clock service did not answer. The clock is unchanged."}.get(
                result, "The clock setter is not available here. Restart and press any key at the clock screen."))
        except (OSError, subprocess.SubprocessError):
            message.set("The clock setter is not available here. Restart and press any key at the clock screen.")
        window.deiconify()
        window.attributes("-fullscreen", True)
        window.lift()
        window.focus_force()

    def make_row(parent, field, width):
        key, title, note, kind = field
        sz, mode = sizes(), ui["mode"]
        row = tk.Frame(parent, bg=NAVY)
        centered = mode == "round"
        tk.Label(row, text=title, font=font(sz["title"]), fg=CREAM, bg=NAVY, justify="center" if centered else "left",
                 wraplength=width).pack(anchor="center" if centered else "w")
        if note and sz["note"]:
            tk.Label(row, text=note, font=font(sz["note"]), fg=MUTED, bg=NAVY, justify="left",
                     wraplength=width).pack(anchor="w")
        if kind == "clock":
            control = action_button(row, "Set the clock…", set_clock, sz["small"])
            focus = control
        elif isinstance(kind, tuple) and mode in ("normal", "tall"):
            control, focus = segmented(row, key, kind, width, sz["value"])
        else:
            if kind == "zone":
                values = [""] + list(ZONES)
                if chosen[key] and chosen[key] not in values:
                    values.append(chosen[key])
                choices = [(v, v.split("/")[-1].replace("_", " ") if mode in ("round", "bar") else v) for v in values]
                choices[0] = ("", "Off")
            elif kind in ("time", "step"):
                choices = step_values(key, chosen[key])
            else:
                choices = list(kind)
            control, focus = cycler(row, key, choices, sz["value"])
        control.pack(anchor="center" if centered else "w", pady=(S(6), 0))
        return row, [(key, focus)]

    def graphics_rows(parent, width):
        results, mode = engine_results(state)
        mode = oriented_mode(mode, chosen["rotation"])
        sz = sizes()
        row = tk.Frame(parent, bg=NAVY)
        if not results:
            tk.Label(row, text="No measured graphics speeds available.", font=font(sz["small"]), fg=MUTED,
                     bg=NAVY, wraplength=width, justify="left").pack(anchor="w")
            return row
        if ui["mode"] == "round":
            engine, fps, _ = next((r for r in results if r[2]), results[0])
            tk.Label(row, text=f"{ENGINE_NAMES.get(engine, engine)}\n{fps:.1f} FPS · {mode}", wraplength=width, font=font(sz["small"]),
                     fg=BRASS, bg=NAVY, justify="center").pack(anchor="center")
            return row
        tk.Label(row, text=f"Last test{' at ' + mode if mode else ''}, frame cap off (bars 0–60 FPS)",
                 font=font(sz["small"]), fg=SOFT, bg=NAVY, wraplength=width, justify="left").pack(anchor="w", pady=(0, S(6)))
        table = tk.Frame(row, bg=NAVY)
        table.pack(anchor="w")
        measure = tkfont.Font(font=font(sz["small"]))
        value_w = measure.measure("188.8 FPS  ◆ chosen")
        name_w = max(measure.measure(ENGINE_NAMES.get(e, e)) for e, _, _ in results[:4])
        track_w = max(S(60), min(S(420), width - name_w - value_w - S(40)))
        for line, (engine, fps, picked) in enumerate(results[:4]):
            tk.Label(table, text=ENGINE_NAMES.get(engine, engine), font=font(sz["small"]), fg=CREAM,
                     bg=NAVY).grid(row=line, column=0, sticky="w", pady=S(2))
            track = tk.Frame(table, bg=RULE, height=S(14), width=track_w)
            track.grid(row=line, column=1, padx=S(12))
            track.pack_propagate(False)
            tk.Frame(track, bg=BRASS if picked else "#8A9BB0", width=int(track_w * min(fps, 60) / 60)).pack(
                side="left", fill="y")
            tk.Label(table, text=f"{fps:.1f} FPS" + ("  ◆ chosen" if picked else ""), font=font(sz["small"]),
                     fg=BRASS if picked else MUTED, bg=NAVY).grid(row=line, column=2, sticky="w")
        return row

    def system_rows(parent, width):
        sz, rows = sizes(), []
        try:
            seconds = int(float(Path("/proc/uptime").read_text().split()[0]))
            uptime = f"{seconds // 3600} h {seconds // 60 % 60} min" if seconds >= 3600 else f"{seconds // 60} min"
        except (OSError, ValueError):
            uptime = "unknown"
        info = tk.Frame(parent, bg=NAVY)
        tk.Label(info, text=f"Running for {uptime}", font=font(sz["small"]), fg=SOFT, bg=NAVY).pack(
            anchor="center" if ui["mode"] == "round" else "w")
        rows.append((info, []))

        def retest():
            try:
                (state / "v4-calibration.txt").unlink(missing_ok=True)
                message.set("Graphics and resolution will be tested again when the aquarium restarts.")
            except OSError:
                message.set("Could not clear the saved measurement.")

        def power(action):
            try:
                if test is None:
                    request_power(action)
                message.set("Restart requested." if action == "reboot" else "Shut down requested.")
            except (OSError, subprocess.SubprocessError):
                message.set("Power control unavailable. Press the power button once.")
        for key, title, note, label, command in (
                ("@retest", "Re-test performance", "Measures graphics modes and resolution again on the next start",
                 "Re-test on next start", retest),
                ("@restart", "Restart", "Restarts the computer", "Restart", lambda: power("reboot")),
                ("@off", "Shut down", "Turns the computer off cleanly", "Shut down", lambda: power("poweroff"))):
            row = tk.Frame(parent, bg=NAVY)
            centered = ui["mode"] == "round"
            tk.Label(row, text=title, font=font(sz["title"]), fg=CREAM, bg=NAVY, wraplength=width).pack(
                anchor="center" if centered else "w")
            if sz["note"]:
                tk.Label(row, text=note, font=font(sz["note"]), fg=MUTED, bg=NAVY, wraplength=width,
                         justify="left").pack(anchor="w")
            widget = action_button(row, label, command, sz["small"])
            widget.pack(anchor="center" if centered else "w", pady=(S(6), 0))
            rows.append((row, [(key, widget)]))
        return rows

    # ---- chrome and screens ----------------------------------------------
    body = {"frame": None, "width": 0, "height": 0, "columns": 1}
    nav_buttons = {}
    page_label = {"widget": None}

    def build():
        for child in window.winfo_children():
            child.destroy()
        nav_buttons.clear()
        rows_focus.clear()
        mode = layout_mode(sw, sh, round_on())
        ui["mode"] = mode
        circle = round_circle(sw, sh, round_on(), *(chosen[k] for k in CIRCLE_KEYS)) if mode == "round" else None
        ui["circle"] = circle
        if mode == "round":
            ui["unit"] = circle[2] / 720
        elif mode == "bar":
            ui["unit"] = sh / 480
        elif mode == "tall":
            ui["unit"] = sw / 720
        else:
            ui["unit"] = max(0.62, min(sw / 1280, sh / 720))
        sz = sizes()
        if mode == "round":
            left, top, d = circle
            window.configure(bg="black")
            canvas = tk.Canvas(window, width=sw, height=sh, bg="black", highlightthickness=0)
            canvas.place(x=0, y=0)
            canvas.create_oval(left, top, left + d, top + d, fill=NAVY, outline=LINE, width=2)
            tk.Label(window, text="SETTINGS", font=font(34, True), fg=BRASS, bg=NAVY).place(
                x=left + d // 2, y=top + int(d * 0.085), anchor="center")
            page_label["widget"] = tk.Label(window, font=font(29), fg=MUTED, bg=NAVY)
            page_label["widget"].place(x=left + d // 2, y=top + int(d * 0.15), anchor="center")
            frame = tk.Frame(window, bg=NAVY, width=int(d * 0.70), height=int(d * 0.60))
            frame.place(x=left + int(d * 0.15), y=top + int(d * 0.19))
            frame.pack_propagate(False)
            frame.grid_propagate(False)
            foot = tk.Frame(window, bg=NAVY)
            foot.place(x=left + d // 2, y=top + int(d * 0.88), anchor="center")
            action_button(foot, "Cancel", on_escape, sz["small"]).pack(side="left", padx=S(6))
            action_button(foot, "Save", save_and_leave, sz["small"], primary=True).pack(side="left", padx=S(6))
            for x, delta, text in ((left + int(d * 0.075), -1, "‹"), (left + d - int(d * 0.075), 1, "›")):
                arrow = tk.Label(window, text=text, font=font(48, True), fg=BRASS, bg=NAVY)
                arrow.place(x=x, y=top + d // 2, anchor="center")
                arrow.bind("<Button-1>", lambda _e, dd=delta: move_screen(dd))
            body.update(frame=frame, width=int(d * 0.70), height=int(d * 0.60), columns=1)
        else:
            window.configure(bg=NAVY)
            pad = S(28) if mode == "bar" else S(40)
            if mode == "bar":
                left_col = tk.Frame(window, bg=NAVY, width=S(250))
                left_col.pack(side="left", fill="y", padx=(pad, 0), pady=S(16))
                left_col.pack_propagate(False)
                tk.Label(left_col, text="FISH³ SETTINGS", font=font(22, True), fg=CREAM, bg=NAVY).pack(anchor="w")
                tk.Frame(left_col, bg=BRASS, height=max(2, S(2))).pack(fill="x", pady=(S(6), S(8)))
                nav = left_col
                tk.Frame(window, bg=LINE, width=1).pack(side="left", fill="y", padx=S(16), pady=S(16))
                right_col = tk.Frame(window, bg=NAVY)
                right_col.pack(side="right", fill="y", padx=(0, pad), pady=S(16))
                tk.Label(right_col, text="Esc: back without saving", font=font(sz["small"] - 2), fg=MUTED,
                         bg=NAVY).pack(side="top", anchor="e")
                action_button(right_col, "Save and return to aquarium", save_and_leave, sz["small"],
                              primary=True).pack(side="bottom", fill="x")
                action_button(right_col, "Cancel", on_escape, sz["small"]).pack(side="bottom", fill="x",
                                                                                pady=(0, S(10)))
                page_label["widget"] = tk.Label(right_col, font=font(sz["small"] - 2), fg=MUTED, bg=NAVY)
                page_label["widget"].pack(side="top", anchor="e", pady=(S(8), 0))
                tk.Label(right_col, textvariable=message, font=font(sz["small"] - 2), fg=BRASS, bg=NAVY,
                         wraplength=S(300), justify="right").pack(side="top", anchor="e", pady=(S(8), 0))
                tk.Frame(window, bg=LINE, width=1).pack(side="right", fill="y", padx=S(16), pady=S(16))
                frame = tk.Frame(window, bg=NAVY)
                frame.pack(side="left", fill="both", expand=True, pady=S(16))
                columns = 3
            else:
                top_bar = tk.Frame(window, bg=NAVY)
                top_bar.pack(fill="x", padx=pad, pady=(S(18), 0))
                tk.Label(top_bar, text="FISH³ SETTINGS", font=font(24, True), fg=CREAM, bg=NAVY).pack(side="left")
                if mode == "normal":
                    tk.Label(top_bar, text="Esc returns to the aquarium", font=font(15), fg=MUTED, bg=NAVY).pack(
                        side="right")
                tk.Frame(window, bg=BRASS, height=max(2, S(2))).pack(fill="x", padx=pad, pady=(S(12), 0))
                foot = tk.Frame(window, bg=NAVY)
                foot.pack(fill="x", side="bottom", padx=pad, pady=S(14))
                tk.Frame(window, bg=LINE, height=1).pack(fill="x", side="bottom", padx=pad)
                action_button(foot, "Save and return to aquarium" if mode == "normal" else "Save", save_and_leave,
                              18 if mode == "normal" else sz["small"], primary=True).pack(side="right")
                action_button(foot, "Cancel", on_escape, 18 if mode == "normal" else sz["small"]).pack(
                    side="right", padx=S(12))
                if mode == "normal":
                    tk.Button(foot, text="Restore this page's defaults", command=restore_page, font=font(15),
                              fg=MUTED, bg=NAVY, activebackground=NAVY, activeforeground=CREAM, relief="flat", bd=0,
                              highlightthickness=0, cursor="hand2").pack(side="left")
                    # Only where it fits beside the buttons (wraps to two lines first).
                    window.update_idletasks()
                    free = sw - 2 * pad - sum(c.winfo_reqwidth() for c in foot.winfo_children()) - S(60)
                    if free >= S(170):
                        tk.Label(foot, text="The aquarium starts again when you leave Settings",
                                 font=font(14), fg=FAINT, bg=NAVY, wraplength=free, justify="left").pack(
                            side="left", padx=S(20))
                if mode == "normal":
                    middle = tk.Frame(window, bg=NAVY)
                    middle.pack(fill="both", expand=True)
                    nav = tk.Frame(middle, bg=NAVY, width=S(240))
                    nav.pack(side="left", fill="y", pady=S(20))
                    nav.pack_propagate(False)
                    tk.Frame(middle, bg=LINE, width=1).pack(side="left", fill="y")
                    frame = tk.Frame(middle, bg=NAVY)
                    frame.pack(side="left", fill="both", expand=True, padx=S(44), pady=(S(24), S(8)))
                else:
                    nav = tk.Frame(window, bg=NAVY)
                    nav.pack(fill="x", padx=pad, pady=(S(10), 0))
                    frame = tk.Frame(window, bg=NAVY)
                    frame.pack(fill="both", expand=True, padx=pad, pady=(S(14), S(8)))
                page_label["widget"] = tk.Label(frame, font=font(15), fg=MUTED, bg=NAVY)
                columns = 1
            for name in pages:
                widget = tk.Button(nav, text=name, command=lambda n=name: show(n), anchor="w", relief="flat", bd=0,
                                   padx=S(14 if mode != "normal" else 32), pady=S(8 if mode != "normal" else 12),
                                   highlightthickness=0, activebackground=DEEP, activeforeground=CREAM, takefocus=0)
                widget.pack(side="top" if mode != "tall" else "left", fill="x" if mode != "tall" else None)
                nav_buttons[name] = widget
            window.update_idletasks()
            body.update(frame=frame, width=frame.winfo_width(), height=frame.winfo_height(), columns=columns)
        show(ui["page"], ui["screen"])

    def page_rows(page, width):
        rows = []
        for field in visible_fields(page):
            rows.append(make_row(body["frame"], field, width))
        if page == "Graphics":
            rows.append((graphics_rows(body["frame"], width), []))
            notes = result_notes(state)
            if ui["mode"] == "round":
                measured, _ = engine_results(state)
                notes = [f"{ENGINE_NAMES.get(e, e)} · {fps:.1f} FPS" for e, fps, picked in measured
                         if not picked] + notes
            for note in notes:
                label = tk.Label(body["frame"], text=note, wraplength=width-S(8), bg=NAVY, fg=SOFT,
                                 font=font(sizes()["small"]), justify="center" if ui["mode"] == "round" else "left")
                rows.append((label, []))
        if page == "System":
            rows.extend(system_rows(body["frame"], width))
        if page == "Aquarium" and ui["mode"] in ("normal", "tall"):
            note = tk.Label(body["frame"], text="Fish, crystal, bubbles, sound, music and resolution: "
                            "Marine Aquarium 3's own settings (press Space).", font=font(15), fg=MUTED, bg=NAVY,
                            justify="left", wraplength=width)
            rows.append((note, []))
        return rows

    def show(page, screen=0, focus_last=False):
        ui["page"] = page
        frame = body["frame"]
        for child in frame.winfo_children():
            if child is not page_label["widget"]:
                child.destroy()
        rows_focus.clear()
        columns = body["columns"]
        gap = S(18)
        width = (body["width"] - gap * (columns - 1)) // columns
        rows = page_rows(page, width)
        msg = tk.Label(frame, textvariable=message, font=font(sizes()["small"]), fg=BRASS, bg=NAVY,
                       justify="center" if ui["mode"] == "round" else "left", wraplength=width) \
            if ui["mode"] != "bar" else None
        frame.update_idletasks()
        spacing = S(14)
        reserve = (msg.winfo_reqheight() if msg is not None and message.get() else 0) + S(36)
        heights = [row.winfo_reqheight() + spacing for row, _ in rows]
        screens = chunk_rows(heights, max(S(40), body["height"] - reserve), columns)
        ui["screens"] = len(screens)
        screen = max(0, min(screen, len(screens) - 1))
        ui["screen"] = screen
        # Each column is `width` for its content plus the gap to its right.
        for column in range(columns):
            frame.grid_columnconfigure(column, weight=0, minsize=width + (gap if column < columns - 1 else 0))
        placed = {}
        for index, column in screens[screen]:
            row, focus = rows[index]
            line = placed.get(column, 0)
            row.grid(row=line, column=column, sticky="n" if ui["mode"] == "round" else "nw",
                     padx=(0, gap if column < columns - 1 else 0), pady=(0, spacing))
            placed[column] = line + 1
            rows_focus.extend(focus)
        last = max(placed.values(), default=0)
        if msg is not None:
            msg.grid(row=last, column=0, sticky="nw")
        label = page_label["widget"]
        if ui["mode"] == "round":
            label.configure(text=f"{page.upper()} {screen + 1}/{len(screens)}" if len(screens) > 1 else page.upper())
        elif label is not None:
            hint = "Page Down for more" if screen + 1 < len(screens) else "Page Up to go back"
            label.configure(text=f"{page} {screen + 1} of {len(screens)} · {hint}"
                            if len(screens) > 1 else "")
            if ui["mode"] != "bar":
                if len(screens) > 1:
                    label.grid(row=last + 1, column=0, sticky="nw")
                else:
                    label.grid_forget()
        for name, widget in nav_buttons.items():
            on = name == page
            widget.configure(bg=DEEP if on else NAVY, fg=CREAM if on else SOFT,
                             font=font(19 if ui["mode"] == "normal" else sizes()["small"], on))
        target = None
        if ui["focus_key"]:
            target = next((w for k, w in rows_focus if k == ui["focus_key"]), None)
            ui["focus_key"] = None
        if target is None and rows_focus:
            target = rows_focus[-1][1] if focus_last else rows_focus[0][1]
        if target is not None:
            target.focus_set()

    def flat_screens():
        return [(page, screen) for page in pages for screen in range(screen_count(page))]

    counts = {}

    def screen_count(page):
        if page == ui["page"]:
            return ui["screens"]
        return counts.get(page, 1)

    def move_screen(delta, focus_last=False):
        counts[ui["page"]] = ui["screens"]
        if 0 <= ui["screen"] + delta < ui["screens"]:
            show(ui["page"], ui["screen"] + delta, focus_last)
        else:
            index = (pages.index(ui["page"]) + delta) % len(pages)
            page = pages[index]
            show(page, 0 if delta > 0 else counts.get(page, 1) - 1, focus_last)
        return "break"

    def move_focus(delta):
        widgets = [w for _, w in rows_focus]
        current = window.focus_get()
        index = next((i for i, w in enumerate(widgets) if w is current or str(current).startswith(str(w) + ".")),
                     None)
        if index is None and isinstance(current, tk.Button) and current.master in widgets:
            index = widgets.index(current.master)
        if index is None:
            index = next((i for i, w in enumerate(widgets) if current is not None and current.master is w.master), -1)
        target = index + delta
        if 0 <= target < len(widgets):
            widgets[target].focus_set()
        elif ui["mode"] != "normal" or ui["screens"] > 1:
            move_screen(1 if delta > 0 else -1, focus_last=delta < 0)
        return "break"

    # ---- save / leave --------------------------------------------------
    def save_all():
        try:
            updated = merged_overrides(chosen, overrides, deployment)
            if updated.keys() - ALLOWED:
                raise ValueError("Unexpected override")
            display_changed = chosen["rotation"] != original["rotation"]
            if display_changed and test is None and not confirm_display(updated):
                message.set("Display change reverted.")
                return False
            effect = save_effect(original, chosen)
            if test is None:
                if not display_changed:  # preview commits only after Keep
                    save(state, updated)
                saved["any"] = True
                if state_ready():
                    settings_stage("SAVED_" + effect.upper())
        except (OSError, ValueError, subprocess.SubprocessError):
            message.set("Settings could not be saved. Check the values on this page.")
            return False
        overrides.clear()
        overrides.update(updated)
        original.update(chosen)
        ui["dirty"] = False
        return True

    def leave():
        window.destroy()

    def save_and_leave():
        if save_all():
            leave()

    def restore_page():
        for key, *_ in PAGES[ui["page"]]:
            if not key.startswith("@"):
                chosen[key] = effective(key, {}, deployment)
        mark_dirty()
        message.set("This page now shows the values from settings.ini. Save to keep them.")
        build()

    def ask_unsaved():
        changed = [title for page in PAGES.values() for key, title, *_ in page
                   if not key.startswith("@") and chosen[key] != original[key]]
        top = tk.Toplevel(window, bg=DEEP, highlightthickness=2, highlightbackground=BRASS)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        if ui["mode"] == "round":
            left, top_y, d = ui["circle"]
            width, cx, cy = int(d * 0.66), left + d // 2, top_y + d // 2
        else:
            width, cx, cy = min(S(620), sw - S(40)), sw // 2, sh // 2
        tk.Label(top, text="Save your changes?", font=font(26, True), fg=CREAM, bg=DEEP, wraplength=width - S(40)).pack(
            anchor="w", padx=S(24), pady=(S(20), S(8)))
        tk.Label(top, text="You changed " + ", ".join(changed) + ".",
                 font=font(17), fg=SOFT, bg=DEEP, justify="left", wraplength=width - S(48)).pack(anchor="w", padx=S(24))
        row = tk.Frame(top, bg=DEEP)
        row.pack(fill="x", padx=S(24), pady=S(18))

        def close(action):
            top.destroy()
            if action == "save":
                save_and_leave()
            elif action == "discard":
                leave()
        save_button = action_button(row, "Save", lambda: close("save"), 16, primary=True)
        save_button.pack(side="right")
        action_button(row, "Discard", lambda: close("discard"), 16).pack(side="right", padx=S(8))
        action_button(row, "Keep editing", lambda: close("keep"), 16).pack(side="right")
        top.update_idletasks()
        height = top.winfo_reqheight()
        width = max(width, top.winfo_reqwidth())
        top.geometry(f"{width}x{height}+{cx - width // 2}+{cy - height // 2}")
        top.bind("<KeyRelease-Escape>", lambda _e: close("keep"))
        top.grab_set()
        save_button.focus_force()

    def on_escape(_event=None):
        if window.grab_current() not in (None, window):
            return
        if ui["dirty"]:
            ask_unsaved()
        else:
            leave()

    def reflow_display(output, mode, rotation):
        nonlocal sw, sh
        restore_display(output, mode, rotation)
        sw, sh = verified_geometry(output, mode, rotation)
        window.geometry(f"{sw}x{sh}+0+0")
        # Let the window manager deliver the resize before measuring rows.
        window.update_idletasks()
        if (window.winfo_width(), window.winfo_height()) != (sw, sh):
            resized = tk.BooleanVar(value=False)
            def configured(event):
                if event.widget is window and (event.width, event.height) == (sw, sh):
                    resized.set(True)
            binding = window.bind("<Configure>", configured, add="+")
            timeout = window.after(2000, lambda: resized.set(False))
            try:
                window.wait_variable(resized)
            finally:
                window.after_cancel(timeout)
                window.unbind("<Configure>", binding)
            if (window.winfo_width(), window.winfo_height()) != (sw, sh):
                raise ValueError("Settings window did not resize")
        counts.clear()
        ui["focus_key"] = "rotation"
        build()
        window.update_idletasks()

    def ask_display(watchdog):
        prompt = tk.Toplevel(window, bg=DEEP, highlightthickness=2, highlightbackground=BRASS)
        prompt.withdraw()
        prompt.overrideredirect(True)
        prompt.attributes("-topmost", True)
        cx, cy = sw // 2, sh // 2
        if ui["circle"]:
            left, top, diameter = ui["circle"]
            cx, cy = left + diameter // 2, top + diameter // 2
        accepted = False
        timer = None
        def accept():
            nonlocal accepted
            accepted = True
            prompt.destroy()
        try:
            tk.Label(prompt, text="Keep this display?", font=font(24, True), fg=CREAM, bg=DEEP).pack(
                padx=S(22), pady=(S(18), S(6)))
            countdown = tk.Label(prompt, text="Reverting in 10 seconds", font=font(16), fg=SOFT, bg=DEEP)
            countdown.pack(padx=S(16))
            row = tk.Frame(prompt, bg=DEEP)
            row.pack(pady=S(16))
            keep = action_button(row, "Keep", accept, 16, primary=True)
            keep.pack(side="right", padx=S(6))
            action_button(row, "Go back", prompt.destroy, 16).pack(side="right", padx=S(6))
            prompt.bind("<KeyRelease-Escape>", lambda _: prompt.destroy())
            prompt.bind("<Up>", lambda _: "break")
            prompt.bind("<Down>", lambda _: "break")
            prompt.update_idletasks()
            w, h = prompt.winfo_reqwidth(), prompt.winfo_reqheight()
            if w > sw or h > sh or (ui["circle"] and w*w + h*h > diameter*diameter):
                raise ValueError("Display prompt cannot fit safely")
            prompt.geometry(f"+{cx - w // 2}+{cy - h // 2}")
            prompt.deiconify()
            prompt.update_idletasks()
            prompt.grab_set()
            keep.focus_force()
            watchdog.stdin.write("preview-ready\n")
            watchdog.stdin.flush()
            deadline = time.monotonic() + 10

            def tick():
                nonlocal timer
                remaining = deadline - time.monotonic()
                if remaining <= 0 or watchdog.poll() is not None:
                    prompt.destroy()
                    return
                countdown.configure(text=f"Reverting in {int(remaining + .999)} seconds")
                timer = window.after(100, tick)
            tick()
            if prompt.winfo_exists():
                window.wait_window(prompt)
            return accepted and time.monotonic() < deadline and watchdog.poll() is None
        finally:
            if timer is not None:
                window.after_cancel(timer)
            if prompt.winfo_exists():
                prompt.destroy()

    def confirm_display(updated):
        # merged_overrides drops choices equal to the deployment default.
        # Preview the effective rotation, including a return to Automatic.
        output, old_mode, old_rotation, mode, rotation = display_target(
            dict(updated, rotation=chosen["rotation"]))
        watchdog = subprocess.Popen(
            [sys.executable, "-I", __file__, "--display-watchdog", output, old_mode, old_rotation],
            stdin=subprocess.PIPE, text=True, start_new_session=True,
        )
        old_page, old_screen = ui["page"], ui["screen"]
        committed = False
        try:
            try:
                reflow_display(output, mode, rotation)
                if not ask_display(watchdog):
                    return False
                verified_geometry(output, mode, rotation)
                save(state, updated)
                committed = True
                return True
            finally:
                if not committed:
                    chosen["rotation"] = original["rotation"]
                    ui["page"], ui["screen"] = old_page, old_screen
                    mark_dirty()
                    reflow_display(output, old_mode, old_rotation)
                watchdog.communicate("restore-complete\n", timeout=8)
        finally:
            if not watchdog.stdin.closed:
                watchdog.stdin.close()

    # Keep Escape pressed and released inside settings. MA3 also binds Escape.
    window.bind("<KeyRelease-Escape>", on_escape)
    window.bind("<Control-s>", lambda _e: save_and_leave())
    window.bind("<Prior>", lambda _e: move_screen(-1))
    window.bind("<Next>", lambda _e: move_screen(1))
    window.bind("<Control-Tab>", lambda _e: move_screen(1))
    window.bind_all("<Up>", lambda _e: move_focus(-1))
    window.bind_all("<Down>", lambda _e: move_focus(1))
    build()
    if test is not None:
        if "preview_check" in test:
            test["preview_check"](window, ui, chosen, confirm_display)
            return
        run_layout_test(window, ui, build, show, pages, chosen, layout_problems, Path(test["out"]))
        return
    window.wait_visibility()
    # Over the running aquarium: win any focus race with the Wine window.
    def claim_focus():
        window.lift()
        window.focus_force()
        # The first control takes the keyboard once the window really has focus
        # (VM run 47468351662: focus set before mapping was lost), unless the
        # person has already moved to another control.
        current = window.focus_get()
        if rows_focus and (current is None or current is window):
            rows_focus[0][1].focus_set()
    for delay in (0, 250, 800, 1600):
        window.after(delay, claim_focus)
    settings_stage("VISIBLE")
    window.mainloop()
    settings_stage("CLOSED_SAVED" if saved["any"] else "CLOSED")
    if saved["any"]:
        # Normally the relaunch is still waiting for this window's lock and
        # consumes this request once; if MA3 already came back underneath, it
        # restarts once more with the saved settings.
        try:
            (runtime / "fishtank-settings-return").touch(mode=0o600)
        except OSError:
            pass


def run_layout_test(window, ui, build, show, pages, chosen, problems_of, out):
    """Every screen of every page: geometry problems and a PNG (layout CI job)."""
    out.mkdir(parents=True, exist_ok=True)
    report = {"mode": ui["mode"], "screens": [], "problems": []}
    window.update()
    for page in pages:
        show(page, 0)
        screen = 0
        while True:
            show(page, screen)
            window.update()
            time.sleep(0.05)
            window.update()
            name = f"{ui['mode']}-{page.lower()}-{screen + 1}"
            found = problems_of(window, ui["circle"])
            report["screens"].append({"name": name, "problems": found})
            report["problems"] += [f"{name}: {p}" for p in found]
            subprocess.run(["import", "-window", "root", str(out / f"{name}.png")], check=False, timeout=20)
            screen += 1
            if screen >= ui["screens"]:
                break
    (out / "layout-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    window.destroy()


def installer_consent():
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("Marine Aquarium 3 license")
    result = 1
    def choose(value):
        nonlocal result
        result = value
        window.destroy()

    ttk.Label(window, wraplength=370, text="Review the terms in the official installer, or confirm that you have already read and accept them.").pack(padx=16, pady=12)
    review = ttk.Button(window, text="Review in official installer", command=lambda: choose(10))
    review.pack(fill="x", padx=16)
    ttk.Button(window, text="I have read and accept the license", command=lambda: choose(0)).pack(fill="x", padx=16, pady=6)
    ttk.Button(window, text="Cancel", command=lambda: choose(1)).pack(pady=(0, 12))
    window.bind("<Escape>", lambda _: choose(1))
    window.update_idletasks()
    x = (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2
    y = (window.winfo_screenheight() - window.winfo_reqheight()) // 2
    window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    window.wait_visibility()
    review.focus_force()
    window.mainloop()
    return result


def setup_progress():
    started = time.monotonic()
    stages = {
        "INSTALL_WINE32_VERIFY_STARTED": "Checking compatibility",
        "INSTALL_WINE32_VERIFY_PASS": "Compatibility check complete",
        "INSTALL_ORIGINAL_INSTALLER_STARTED": "Installing Marine Aquarium 3",
        "INSTALL_WINE_SHUTDOWN_STARTED": "Flushing the new installation",
        "INSTALL_COMPLETE": "Setup complete",
    }
    while True:
        try:
            with (STATE / "install-status.txt").open(encoding="ascii") as file:
                status = file.read(128).strip()
        except (OSError, UnicodeError):
            status = ""
        elapsed = int(time.monotonic() - started)
        print("\033[H\033[2JFishtank² setup\n")
        print(stages.get(status, "Preparing the verified installer"))
        print(f"Elapsed {elapsed // 60}:{elapsed % 60:02}. Keep the appliance powered on.", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--openbox-config":
        config(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "--display-watchdog":
        preview_watchdog(*sys.argv[2:])
    elif sys.argv[1:] == ["--managed-menu"]:
        desktop(managed=True)
    elif len(sys.argv) == 4 and sys.argv[1] == "--layout-test":
        desktop(test={"state": sys.argv[2], "out": sys.argv[3]})
    elif sys.argv[1:] == ["--installer-consent"]:
        sys.exit(installer_consent())
    elif sys.argv[1:] == ["--setup-progress"]:
        setup_progress()
    else:
        desktop()
