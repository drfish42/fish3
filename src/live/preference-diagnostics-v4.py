#!/usr/bin/env python3
"""Allowlisted diagnostic rendering. No registration reads or raw registry dump.
Caller owns prepared-prefix and stopped MA3/session lock checks.
Output is independently filtered by the FAT exporter; never emit arbitrary
strings, unknown binary bytes, paths, exceptions or credential-derived data.
"""
FIELDS = ("MouseExit", "AutoPan", "StartWindowed", "AlwaysOnTop", "Vsync",
          "LimitFrameRate", "BubbleSound", "Music", "ShowCrystal", "EtchedDigiClock",
          "BubbleColumn", "CurrentFishSet", "NumFishSets")
PHASES = ("before_apply", "after_apply", "after_clean_exit", "before_launch")
CLOCK = b"DIGITALCLOCK, 10\r\n"

def render(backend, phase):
    if phase not in PHASES:
        raise ValueError("PREF_DIAGNOSTIC_PHASE")
    lines = ["PREF_DIAG_PHASE=" + phase, "RegCode=REDACTED"]
    for name in FIELDS:
        try:
            value = backend.read(name)
            if value is None:
                result = "ABSENT"
            elif name == "BubbleColumn":
                result = ("BINARY_LE32:" + str(int.from_bytes(value[1], "little"))
                          if value[0] == "binary" and type(value[1]) is bytes
                          and len(value[1]) == 4 and int.from_bytes(value[1], "little") in (0, 1) else "UNSUPPORTED")
            elif value[0] == "dword" and type(value[1]) is int and 0 <= value[1] <= (100 if name in ("CurrentFishSet", "NumFishSets") else 1):
                result = "DWORD:" + str(value[1])
            else:
                result = "UNSUPPORTED"
        except Exception:
            result = "READ_FAILED"
        lines.append("PREF_" + name + "=" + result)
    try:
        value = backend.read("FishSetList")
        if value is None:
            lines.append("PREF_FISH=ABSENT")
        elif value[0] == "binary" and type(value[1]) is bytes and len(value[1]) == 260:
            raw = value[1]
            counts = [int.from_bytes(raw[i:i+4], "little") for i in range(52, 164, 4)]
            total = int.from_bytes(raw[252:256], "little")
            random = int.from_bytes(raw[256:260], "little")
            # Only semantically plausible bounded counts; never report unknown bytes.
            if max(counts + [total, random]) <= 100 and sum(counts) + random == total:
                lines.append("PREF_FISH_COUNTS=" + ",".join(map(str, counts)))
                lines.append("PREF_FISH_TOTAL=" + str(total))
                lines.append("PREF_FISH_RANDOM=" + str(random))
                lines.append("PREF_FISH=DECODED_COUNTS")
            else:
                lines.append("PREF_FISH=UNSUPPORTED")
        else:
            lines.append("PREF_FISH=UNSUPPORTED")
    except Exception:
        lines.append("PREF_FISH=READ_FAILED")
    try:
        value = backend.read("MA3Logolist.lst")
        if value is None:
            result = "ABSENT"
        elif value == ("file", CLOCK):
            result = "DIGITAL_CLOCK"
        elif value[0] == "file" and type(value[1]) is bytes:
            result = "OTHER"
        else:
            result = "UNSUPPORTED"
    except Exception:
        result = "READ_FAILED"
    lines.append("PREF_PLAYLIST=" + result)
    lines.append("PREF_DIAG_COMPLETE")
    return "\n".join(lines) + "\n"
