#!/usr/bin/env python3
"""Independent, closed grammar for FAT diagnostics. No free-form pass-through."""
import re
import sys

FIELDS = ("MouseExit", "AutoPan", "StartWindowed", "AlwaysOnTop", "Vsync",
          "LimitFrameRate", "BubbleSound", "Music", "ShowCrystal", "EtchedDigiClock",
          "BubbleColumn", "CurrentFishSet", "NumFishSets")
PHASES = ("before_apply", "after_apply", "after_clean_exit", "before_launch")
COUNT = r"(?:0|[1-9][0-9]?|100)"
STATUS = r"(?:ABSENT|UNSUPPORTED|READ_FAILED)"

def sanitize(data, phase):
    if phase not in PHASES or len(data) > 1024:
        raise ValueError()
    lines = data.decode("ascii").split("\n")
    if lines[:2] != ["PREF_DIAG_PHASE=" + phase, "RegCode=REDACTED"] or lines[-2:] != ["PREF_DIAG_COMPLETE", ""]:
        raise ValueError()
    pos = 2
    for name in FIELDS:
        typed = (r"BINARY_LE32:[01]" if name == "BubbleColumn" else
                 "DWORD:" + COUNT if name in ("CurrentFishSet", "NumFishSets") else r"DWORD:[01]")
        if not re.fullmatch("PREF_" + name + "=(?:" + typed + "|" + STATUS + ")", lines[pos]):
            raise ValueError()
        pos += 1
    if lines[pos].startswith("PREF_FISH_COUNTS="):
        if not re.fullmatch("PREF_FISH_COUNTS=" + COUNT + "(?:," + COUNT + "){27}", lines[pos]):
            raise ValueError()
        if not re.fullmatch("PREF_FISH_TOTAL=" + COUNT, lines[pos+1]) or not re.fullmatch("PREF_FISH_RANDOM=" + COUNT, lines[pos+2]):
            raise ValueError()
        counts = list(map(int, lines[pos].split("=")[1].split(",")))
        total, random = (int(lines[pos+i].split("=")[1]) for i in (1, 2))
        if sum(counts) + random != total or lines[pos+3] != "PREF_FISH=DECODED_COUNTS":
            raise ValueError()
        pos += 4
    else:
        if not re.fullmatch("PREF_FISH=" + STATUS, lines[pos]):
            raise ValueError()
        pos += 1
    if not re.fullmatch("PREF_PLAYLIST=(?:DIGITAL_CLOCK|OTHER|" + STATUS + ")", lines[pos]):
        raise ValueError()
    if pos + 3 != len(lines):
        raise ValueError()
    return "\n".join(lines)

if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError()
        print(sanitize(sys.stdin.buffer.read(1025), sys.argv[1]), end="")
    except (ValueError, IndexError, UnicodeError):
        print("PREF_DIAGNOSTIC_REJECTED")
        sys.exit(1)
