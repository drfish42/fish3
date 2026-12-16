#!/usr/bin/env python3
"""Optional clock check shown for 10 s at every boot, before MA3 (owner, 2026-11-27).

Runs as the session user inside an xterm. It shows the current time; if no key
is pressed within 10 s it exits and MA3 starts as before. A key opens one
prompt for local date and time (YYYY-MM-DD HH:MM in the recorded time zone).
A valid entry becomes one fixed-format request line, SET <utc epoch>, which the
root path unit (clock-apply-v4.py) validates again before setting the system
clock and writing the hardware clock. No network time; nothing here runs as root.
The prompt gives up after PROMPT_SECONDS of no input so startup is never blocked.
Until the first install has finished (install-status.txt from an earlier boot is
INSTALL_COMPLETE or INSTALL_EXISTING_PRESERVED) the screen only shows the time and
offers no change: a clock change typed on the very first boot was followed once by an
installer Error dialog (run 46123599583), so changes wait for the next boot.
"""
import datetime
import os
from pathlib import Path
import re
import select
import sys
import time

STATE = Path(os.environ.get("FISHTANK_STATE", Path.home() / ".local/share/fishtank-squared"))
ZONEINFO = Path("/usr/share/zoneinfo")
WAIT_SECONDS = 10
PROMPT_SECONDS = 90
RESULT_SECONDS = 20
ENTRY = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{1,2}):(\d{2})")
ZONE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{0,31}(/[A-Za-z0-9_+-]{1,31}){0,2}")
# Same bounds as clock-apply-v4.py: 2024-01-01 .. 2099-12-31 UTC.
MIN_EPOCH = 1704067200
MAX_EPOCH = 4102358400

INSTALLED = ("INSTALL_COMPLETE", "INSTALL_EXISTING_PRESERVED")
FIRST_BOOT_SHOW_SECONDS = 5

def install_done(state=STATE):
    """True once an earlier boot finished the MA3 install (first line of install-status.txt)."""
    try:
        with open(state / "install-status.txt", encoding="ascii") as f:
            line = f.read(128).splitlines()[0].strip()
    except (OSError, UnicodeError, IndexError):
        return False
    return line in INSTALLED

TURNS = ("left", "right", "inverted")
OUTPUT = re.compile(r"[A-Za-z0-9-]{1,24}")

def screen_turn(state=STATE):
    """(output, turn) to show this screen upright, else None (owner bar panel, 2026-11-28).

    The clock screen runs before the session turns the display, so on the bar panel
    (480x1920 reported, mounted sideways) its text was sideways. Only once the
    prompt is offered (install finished) and only when the last boot actually
    turned the screen (v4-display.txt: V4_DISPLAY_RESULT=APPLIED), use the same
    turn; the entry script turns the screen back to normal before the session, so
    the session's own display step sees exactly what it saw before.
    """
    if not install_done(state):
        return None
    try:
        lines = (state / "v4-display.txt").read_text(encoding="ascii").splitlines()[:16]
    except (OSError, UnicodeError):
        return None
    rec = dict(line.split("=", 1) for line in lines if "=" in line)
    if rec.get("V4_DISPLAY_RESULT") != "APPLIED":
        return None
    turn = rec.get("V4_DISPLAY_ROTATION")
    if turn == "auto":
        turn = rec.get("V4_DISPLAY_AUTO")
    output = rec.get("V4_DISPLAY_OUTPUT", "")
    if turn not in TURNS or not OUTPUT.fullmatch(output) or output == "NONE":
        return None
    return output, turn

def zone_name(state=STATE, zoneinfo=ZONEINFO):
    """Zone the last boot applied (v4-time-zone.txt), else UTC."""
    try:
        line = (state / "v4-time-zone.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "UTC"
    zone = line.removeprefix("V4_TIME_ZONE=")
    if zone == line or not ZONE.fullmatch(zone):
        return "UTC"
    path = zoneinfo / zone
    try:
        ok = path.is_file() and path.resolve().is_relative_to(zoneinfo.resolve())
    except OSError:
        ok = False
    return zone if ok else "UTC"

def tzinfo(zone):
    if zone == "UTC":
        return datetime.timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(zone)
    except Exception:
        return datetime.timezone.utc

def parse(text, tz):
    """Return a UTC epoch for 'YYYY-MM-DD HH:MM' in tz, or None."""
    m = ENTRY.fullmatch(text.strip())
    if not m:
        return None
    try:
        local = datetime.datetime(*(int(g) for g in m.groups()), tzinfo=tz)
    except ValueError:
        return None
    epoch = int(local.timestamp())
    return epoch if MIN_EPOCH <= epoch <= MAX_EPOCH else None

def write_request(state, epoch):
    try:
        (state / "clock-result.txt").unlink()
    except FileNotFoundError:
        pass
    # Plain write and close, like export-request.txt: PathChanged fires on close.
    with open(state / "clock-request.txt", "w", encoding="ascii") as f:
        f.write("SET %d\n" % epoch)

def wait_result(state, seconds=RESULT_SECONDS):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            text = (state / "clock-result.txt").read_text(encoding="ascii")
            if text.endswith("\n"):
                return text
        except (OSError, UnicodeError):
            pass
        time.sleep(0.5)
    return None

def record(state, line):
    try:
        (state / "v4-clock-wizard.txt").write_text(line + "\n", encoding="ascii")
    except OSError:
        pass

def key_within(seconds, stream=sys.stdin):
    """True if a key arrives within seconds. Cbreak so one key is enough."""
    try:
        import termios, tty
        fd = stream.fileno()
        old = termios.tcgetattr(fd)
    except Exception:
        return False
    try:
        tty.setcbreak(fd)
        ready, _, _ = select.select([fd], [], [], seconds)
        if ready:
            os.read(fd, 64)
            termios.tcflush(fd, termios.TCIFLUSH)
            return True
        return False
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

def read_line(seconds, stream=sys.stdin):
    ready, _, _ = select.select([stream], [], [], seconds)
    return stream.readline()[:64] if ready else None

def main(state=STATE):
    zone = zone_name(state)
    tz = tzinfo(zone)
    now = datetime.datetime.now(tz)
    print("\n  Fishtank clock: %s (%s)\n" % (now.strftime("%A %Y-%m-%d %H:%M"), zone))
    if not install_done(state):
        print("  First start: the aquarium is being set up.")
        print("  The clock can be set at the next start.\n", flush=True)
        time.sleep(FIRST_BOOT_SHOW_SECONDS)
        record(state, "V4_CLOCK_WIZARD=FIRST_BOOT_SKIPPED")
        return 0
    print("  Press any key within %d seconds to set the clock." % WAIT_SECONDS)
    print("  Otherwise the aquarium starts.\n", flush=True)
    if not key_within(WAIT_SECONDS):
        record(state, "V4_CLOCK_WIZARD=TIMEOUT")
        return 0
    for _ in range(3):
        print("  Type the local date and time as YYYY-MM-DD HH:MM (24-hour), then Enter.")
        print("  Example: %s" % now.strftime("%Y-%m-%d %H:%M"), flush=True)
        text = read_line(PROMPT_SECONDS)
        if text is None:
            record(state, "V4_CLOCK_WIZARD=PROMPT_TIMEOUT")
            return 0
        if not text.strip():
            record(state, "V4_CLOCK_WIZARD=CANCELLED")
            return 0
        epoch = parse(text, tz)
        if epoch is None:
            print("  Not understood. Try again (empty line = keep the clock).\n", flush=True)
            continue
        write_request(state, epoch)
        result = wait_result(state)
        if result is None:
            print("  The clock service did not answer; the clock is unchanged.", flush=True)
            record(state, "V4_CLOCK_WIZARD=NO_RESULT")
        else:
            print("  " + result.replace("\n", "\n  "), flush=True)
            record(state, "V4_CLOCK_WIZARD=REQUESTED")
        time.sleep(3)
        return 0
    record(state, "V4_CLOCK_WIZARD=INVALID")
    return 0

if __name__ == "__main__":
    if sys.argv[1:] == ["--screen-turn"]:
        # Prints "OUTPUT TURN" (fixed tokens) or nothing; never fails the session.
        try:
            found = screen_turn()
        except Exception:
            found = None
        if found:
            print("%s %s" % found)
        sys.exit(0)
    try:
        sys.exit(main())
    except Exception:
        # Never block the aquarium on a wizard failure.
        record(STATE, "V4_CLOCK_WIZARD=ERROR")
        sys.exit(0)
