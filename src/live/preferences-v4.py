#!/usr/bin/env python3
"""Pure v4 preference planning. No Wine access, key handling or mutation."""
import configparser
import json
import re
import sys

DEFAULTS = {
    "mouse_exit": False, "auto_pan": True, "windowed": False,
    "always_on_top": False, "vsync": True, "limit_frame_rate": False,
    "bubbles": True, "bubble_sound": False, "music": False,
    "fish": "random16", "crystal": "hidden",
}
DWORDS = {
    "mouse_exit": "MouseExit", "auto_pan": "AutoPan",
    "windowed": "StartWindowed", "always_on_top": "AlwaysOnTop",
    "vsync": "Vsync", "limit_frame_rate": "LimitFrameRate",
    "bubble_sound": "BubbleSound", "music": "Music",
}
ENUMS = {"fish": {"random16", "one_each"}, "crystal": {"hidden", "shown", "digital_clock"}}
# Session-environment options: no registry write, not in DEFAULTS (omitted means
# MA3 shows the hardware clock as-is). time_zone names an IANA zone and means
# "the hardware clock is UTC; show this zone". Case is preserved.
# rotation turns the X screen before MA3 starts (normal/left/right/inverted),
# for panels such as 1920x480 bar displays that report themselves as portrait.
# lock_resolution (default true) stops MA3 switching screen modes; false restores
# Wine's defaults so MA3 may pick its own mode (owner A/B on the bar panel).
# resolution: a mode the monitor lists (before rotation), e.g. 2560x1080.
ENV_OPTIONS = {"time_zone", "rotation", "lock_resolution", "resolution", "auto_resolution", "limit_60hz", "calibration_round",
               "performance_logging", "performance_warmup_seconds", "performance_sample_seconds", "performance_repeat", "renderer",
               "daily_restart", "daily_restart_time", "display_mask", "display_mask_size",
               "display_mask_x", "display_mask_y", "display_mask_artwork"}
RESOLUTION = re.compile(r"[1-9][0-9]{2,4}x[1-9][0-9]{2,4}")
# Friendly aliases (owner asked whether crystal=off works).
ALIASES = {"crystal": {"off": "hidden", "on": "shown"}}
KNOWN = set(DEFAULTS) | ENV_OPTIONS
# auto: turn a portrait-reporting screen (height > width, like the 1920x480 bar
# panel) clockwise ("right", owner-verified on the Rock Pi X); leave landscape
# screens (NUC, ordinary monitors) untouched.
ROTATIONS = ("normal", "left", "right", "inverted", "auto")
TIME_ZONE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{0,31}(/[A-Za-z0-9_+-]{1,31}){0,2}")

def _preference(name, value):
    if name == "daily_restart_time":
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value.strip()):
            raise ValueError("CONFIG_DAILY_TIME")
        return value.strip()
    if name == "display_mask":
        value = value.strip().lower()
        # Owner Dec 2026: the ellipse is gone; circle = round screen (mask + round layout).
        if value not in ("none", "circle"):
            raise ValueError("CONFIG_DISPLAY_MASK")
        return value
    if name in ("display_mask_size", "display_mask_x", "display_mask_y"):
        value = value.strip()
        minimum = 5 if name == "display_mask_size" else 0
        if not re.fullmatch(r"[0-9]{1,3}", value) or not minimum <= int(value) <= 100:
            raise ValueError("CONFIG_DISPLAY_MASK")
        return int(value)
    if name == "display_mask_artwork":
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}\.png", value, re.I):
            raise ValueError("CONFIG_DISPLAY_MASK")
        return value
    if name == "renderer":
        value = value.strip().lower()
        if value not in ("auto", "wined3d_gl", "gallium_nine", "dxvk", "dxvk2", "dxvk1"):
            raise ValueError("CONFIG_RENDERER")
        return value
    if name == "calibration_round":
        # Owner 2026-12-03: changing this number forces one fresh renderer and
        # resolution assessment on recognised hardware, without re-flashing.
        value = value.strip()
        if not re.fullmatch(r"[1-9][0-9]?", value):
            raise ValueError("CONFIG_CALIBRATION_ROUND")
        return int(value)
    if name in ("performance_logging", "performance_repeat", "daily_restart", "auto_resolution", "limit_60hz"):
        value = value.strip().lower()
        if value not in ("true", "false"):
            raise ValueError("CONFIG_BOOL")
        return value == "true"
    if name in ("performance_warmup_seconds", "performance_sample_seconds"):
        value = value.strip()
        if not re.fullmatch(r"[0-9]{1,3}", value) or not (10 <= int(value) <= 600):
            raise ValueError("CONFIG_PERFORMANCE_DURATION")
        return int(value)
    if name == "time_zone":
        value = value.strip()
        if not TIME_ZONE.fullmatch(value):
            raise ValueError("CONFIG_TIME_ZONE")
        return value
    if name == "lock_resolution":
        value = value.strip().lower()
        if value not in ("true", "false"):
            raise ValueError("CONFIG_BOOL")
        return value == "true"
    if name == "rotation":
        value = value.strip().lower()
        if value not in ROTATIONS:
            raise ValueError("CONFIG_ROTATION")
        return value
    if name == "resolution":
        value = value.strip().lower()
        if not RESOLUTION.fullmatch(value):
            raise ValueError("CONFIG_RESOLUTION")
        return value
    if name not in DEFAULTS:
        raise ValueError("CONFIG_OPTION")
    value = value.strip().lower()
    value = ALIASES.get(name, {}).get(value, value)
    if name in ENUMS:
        if value not in ENUMS[name]:
            raise ValueError("CONFIG_ENUM")
        return value
    if value not in ("true", "false"):
        raise ValueError("CONFIG_BOOL")
    return value == "true"

SECTIONS = ("provisioning", "setup", "preferences", "ma3", "fish3")
SECTION_HEADERS = tuple(f"[{name}]" for name in SECTIONS)


def parse_document(data):
    """Return consent, explicit mode/generation (None means omitted), preferences.
    Skipped preference names are left in parse_document.ignored."""
    parse_document.ignored = ()
    if len(data) > 4096:
        raise ValueError("CONFIG_SIZE")
    parser = configparser.ConfigParser(interpolation=None, strict=True,
                                      inline_comment_prefixes=("#", ";"))
    try:
        decoded = data.decode("utf-8-sig")
        for line in decoded.split("\n"):
            line = line.removesuffix("\r")
            if any(ord(ch) < 32 and ch != "\t" or ord(ch) == 127 for ch in line):
                raise ValueError("CONFIG_CONTROL")
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            if stripped.startswith("["):
                if stripped.lower() not in SECTION_HEADERS:
                    raise ValueError("CONFIG_SECTION")
            elif "=" not in stripped or line[0].isspace():
                raise ValueError("CONFIG_LINE")
        parser.read_string(decoded)
    except (UnicodeError, configparser.Error):
        raise ValueError("CONFIG_SYNTAX") from None
    sections = {name.lower(): name for name in parser.sections()}
    if parser.defaults() or set(sections) - set(SECTIONS) or len(sections) != len(parser.sections()):
        raise ValueError("CONFIG_SECTION")
    # [setup] is the Fish³ name for [provisioning]; [ma3] (MA3's own options)
    # and [fish3] (this appliance's) together are the old [preferences].
    setup = [parser[sections[n]] for n in ("provisioning", "setup") if n in sections]
    if len(setup) > 1:
        raise ValueError("CONFIG_SECTION")
    provisioning = setup[0] if setup else {}
    if set(provisioning) - {"accept_eula", "registration", "registration_attempt"}:
        raise ValueError("CONFIG_PROVISIONING")
    consent = provisioning.get("accept_eula", "").lower()
    if "accept_eula" in provisioning and consent not in ("true", "false"):
        raise ValueError("CONFIG_CONSENT")
    mode = provisioning.get("registration")
    # auto (2026-12-03, owner): commercial when license.txt holds a key, else
    # demo. Resolved by the supervisor from the file size only.
    if mode is not None and mode not in ("demo", "commercial", "auto"):
        raise ValueError("CONFIG_REGISTRATION_MODE")
    generation = provisioning.get("registration_attempt")
    if generation is not None:
        if not re.fullmatch(r"[1-9][0-9]?", generation):
            raise ValueError("CONFIG_REGISTRATION_GENERATION")
        generation = int(generation)
        if mode == "demo":
            raise ValueError("CONFIG_DEMO_GENERATION")
    options = {}
    for section in ("preferences", "ma3", "fish3"):
        if section in sections:
            for name, value in parser[sections[section]].items():
                if name in options:
                    raise ValueError("CONFIG_SYNTAX")
                options[name] = value
    result, ignored = {}, []
    # One bad preference line is skipped and reported, never the whole file
    # (owner 2026-11-28). Provisioning above stays strict.
    for name, value in options.items():
        try:
            result[name] = _preference(name, value)
        except ValueError:
            ignored.append(name if name in KNOWN else "unknown")
    parse_document.ignored = tuple(dict.fromkeys(ignored))
    return consent == "true", mode, generation, result

def parse(data):
    """Compatibility API for preference-only clients; do not use for registration."""
    consent, _, _, options = parse_document(data)
    return consent, options

def plan(options, previous=None, *, reset=False):
    """previous=None only for a genuinely new install, not an upgrade."""
    if options is None:
        if reset or previous is None:
            raise ValueError("CONFIG_MISSING")
        return {}, previous.copy()
    if previous is None or reset:
        requested = DEFAULTS | options
        return requested, options.copy()
    # Removed fields cease being managed. Record absence so re-adding is explicit.
    changed = {k: v for k, v in options.items()
               if k not in previous or previous[k] != v}
    return changed, options.copy()

def operations(changed):
    """Describe scoped writes; fish/clock require verified application adapters."""
    result = []
    for name, value in sorted(changed.items()):
        if name in DWORDS:
            result.append(("dword", DWORDS[name], int(value)))
        elif name == "bubbles":
            result.append(("binary_le32", "BubbleColumn", int(value)))
        elif name == "fish":
            result.append(("fish_profile", "FishSetList", value))
        elif name == "crystal":
            result.append(("crystal_profile", "ShowCrystal", value))
        elif name in ENV_OPTIONS:
            continue  # applied to the session environment, never the registry
        else:
            raise ValueError("PLAN_OPTION")
    return result

if __name__ == "__main__":
    # Test-only CLI, never accepts a license or reads live registry.
    try:
        consent, values = parse(sys.stdin.buffer.read(4097))
        changes, snapshot = plan(values)
        print(json.dumps({"consent": consent, "operations": operations(changes),
                          "snapshot": snapshot}, sort_keys=True))
    except ValueError:
        print("PREFERENCE_CONFIG_REJECTED", file=sys.stderr)
        sys.exit(64)
