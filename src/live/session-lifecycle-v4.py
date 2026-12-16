#!/usr/bin/env python3
"""Guest-runnable V4 demo preview, using the native session and scalar prefs.

Fish applies only to a recognised native list (see native_list_bootstrap). Never read license.txt; the demo helper gets only TESTFISH.
All installer, stopped-app preferences and live MA3 use one Session lock.
"""
from datetime import datetime
import hashlib
import fcntl
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import time
import importlib.util
import re
import pwd
import shutil

LIB = Path(__file__).resolve().parent
def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, LIB / filename)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m

supervisor = module("fishtank_supervisor_v4", "session-supervisor-v4.py")
tx = module("fishtank_tx_v4", "preference-transaction-v4.py")
registry = module("fishtank_registry_v4", "preference-wine-v4.py")
performance = module("fishtank_performance_v4", "performance-v4.py")
extras = module("fishtank_extras_v4", "appliance-extras-v4.py")
STATE = supervisor.STATE
SCALARS = set(supervisor.preferences.DWORDS) | {"bubbles"}
# crystal=hidden (ShowCrystal=0) uses the existing qualified adapter and is a
# visible control: the default scene shows the MA3 logo crystal.
# crystal=digital_clock is applied only when MA3's own %APPDATA% folder already
# exists. Pre-creating that folder froze MA3 at its startup splash (run
# 45901779455); writing the playlist only into the existing folder rendered a
# live clock on both boots (bisect C, run 45919827838). Never create it here:
# if absent, the clock is deferred and retried on the next boot.
# fish=random16|one_each (2026-11-27, Rock Pi X candidate): MA3 writes its native
# fish list only on a clean exit (run #79); ordinary shutdown never creates it.
# The transaction adapter only rewrites a recognised existing list (fish_preset),
# never synthesises one. So when fish is requested and the list is absent, the
# launcher asks MA3 for ONE clean exit (once per state, durable marker), then this
# session re-applies preferences and relaunches MA3 under the same lock. The demo
# list layout is unsupported, so fish only takes effect on a registered install.
def appdata(state):
    """Exact %APPDATA%/Marine Aquarium 3 of this prefix user; never from config."""
    return (state / "prefix" / "drive_c" / "users" / pwd.getpwuid(os.getuid()).pw_name
            / "AppData" / "Roaming" / "Marine Aquarium 3")

ZONEINFO = Path("/usr/share/zoneinfo")

def previous_time_zone(state):
    """Zone recorded by the last boot, used when settings.ini is missing (the
    same rule as other preferences: a missing config preserves settings)."""
    try:
        line = (state / "v4-time-zone.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return {}
    zone = line.removeprefix("V4_TIME_ZONE=")
    if zone == line or zone in ("HARDWARE_CLOCK", "UNAVAILABLE"):
        return {}
    return {"time_zone": zone}

def time_zone(options, zoneinfo=ZONEINFO):
    """Return (TZ value or None, status line) for the optional time_zone option.

    Omitted: MA3 shows the hardware clock as-is (right for a hardware clock kept
    in local time). Set: the hardware clock is UTC and Wine/MA3 shows this zone.
    A name the image cannot resolve never fails the session; it falls back to the
    hardware clock and says so.
    """
    zone = (options or {}).get("time_zone")
    if zone is None:
        return None, "V4_TIME_ZONE=HARDWARE_CLOCK"
    if not supervisor.preferences.TIME_ZONE.fullmatch(zone):
        return None, "V4_TIME_ZONE=UNAVAILABLE"
    path = zoneinfo / zone
    try:
        ok = path.is_file() and path.resolve().is_relative_to(zoneinfo.resolve())
    except OSError:
        ok = False
    return (zone, "V4_TIME_ZONE=" + zone) if ok else (None, "V4_TIME_ZONE=UNAVAILABLE")

DISPLAY_FILE = "v4-display.txt"
OUTPUT_NAME = re.compile(r"[A-Za-z0-9-]{1,24}")

def previous_rotation(state):
    """Rotation (and requested mode) recorded by the last boot, used when settings.ini is missing."""
    try:
        lines = (state / DISPLAY_FILE).read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        return {}
    found = {}
    for line in lines:
        value = line.removeprefix("V4_DISPLAY_ROTATION=")
        if value != line and value in supervisor.preferences.ROTATIONS:
            found["rotation"] = value
        value = line.removeprefix("V4_DISPLAY_MODE_REQUESTED=")
        if value != line and supervisor.preferences.RESOLUTION.fullmatch(value):
            found["resolution"] = value
    return found

def _xrandr(run, *args):
    return run(["xrandr", *args], stdin=subprocess.DEVNULL, capture_output=True,
               text=True, timeout=15)

def _size(text):
    size = re.search(r"current (\d{1,5}) x (\d{1,5})", text)
    return (int(size.group(1)), int(size.group(2))) if size else None

def _modes(text, output):
    """Mode names listed under one output in `xrandr --query` (e.g. 1920x1080)."""
    names, inside = set(), False
    for line in text.splitlines():
        if not line[:1].isspace():
            inside = line.split()[:1] == [output]
            continue
        if inside and line.split():
            names.add(line.split()[0])
    return names

def _current_rates(text, output):
    """(current mode name, its listed rate tokens, current rate) for one output."""
    inside = False
    for line in text.splitlines():
        if not line[:1].isspace():
            inside = line.split()[:1] == [output]
            continue
        parts = line.split()
        if not inside or not parts or "*" not in line:
            continue
        if not re.fullmatch(r"[1-9][0-9]{2,4}x[1-9][0-9]{2,4}", parts[0]):
            return None, [], None
        tokens = [t.rstrip("*+") for t in parts[1:] if re.fullmatch(r"[0-9]{2,3}(?:\.[0-9]{1,3})?[*+]{0,2}", t)]
        current = next((t.rstrip("*+") for t in parts[1:] if "*" in t), None)
        try:
            return parts[0], tokens, float(current) if current else None
        except ValueError:
            return parts[0], tokens, None
    return None, [], None

def limit_refresh(output, run=subprocess.run):
    """Default 60 FPS cap (owner 2026-12-03, saves power): if the screen runs
    faster than ~60 Hz and its current mode also offers 50..61 Hz, switch to
    the rate nearest 60. MA3's vsync then caps every renderer at 60."""
    mode, tokens, current = _current_rates(_xrandr(run, "--query").stdout, output)
    if mode is None or current is None:
        return "V4_DISPLAY_REFRESH=UNKNOWN"
    if current <= 61:
        return "V4_DISPLAY_REFRESH=UNCHANGED"
    near = [t for t in tokens if 50 <= float(t) <= 61]
    if not near:
        return "V4_DISPLAY_REFRESH=NO_60HZ_RATE"
    pick = min(near, key=lambda t: abs(float(t) - 60))
    done = _xrandr(run, "--output", output, "--mode", mode, "--rate", pick)
    return "V4_DISPLAY_REFRESH=" + ("LIMITED_60" if done.returncode == 0 else "FAILED")

def _current_rotation(text, output):
    """Rotation xrandr reports for a connected output, e.g. 'right', or None."""
    for line in text.splitlines():
        parts = line.split()
        if parts[:2] == [output, "connected"]:
            for token in parts[2:]:
                if token.startswith("("):
                    return "normal"
                if token in ("left", "right", "inverted", "normal"):
                    return token
    return None

def display(options, run=subprocess.run):
    """Apply the optional mode (resolution=) and rotation to the first connected
    output before MA3 starts. The mode is a name the monitor lists (before
    rotation); an unlisted mode keeps the native one. rotation=auto turns a
    portrait screen right and leaves landscape screens alone.
    Never fails the session: any problem is recorded and MA3 still launches.
    Returns fixed-token lines (output names are connector names like HDMI-1).
    """
    rotation = (options or {}).get("rotation")
    mode = (options or {}).get("resolution")
    lines = ["V4_DISPLAY_ROTATION=" + (rotation or "NOT_REQUESTED")]
    if mode:
        lines.append("V4_DISPLAY_MODE_REQUESTED=" + mode)
    try:
        query = _xrandr(run, "--query")
        outputs = [line.split()[0] for line in query.stdout.splitlines()
                   if len(line.split()) > 1 and line.split()[1] == "connected"]
        output = outputs[0] if outputs and OUTPUT_NAME.fullmatch(outputs[0]) else None
        if mode:
            if output is None or mode not in _modes(query.stdout, output):
                lines.append("V4_DISPLAY_MODE=UNAVAILABLE")
            else:
                done = _xrandr(run, "--output", output, "--mode", mode)
                lines.append("V4_DISPLAY_MODE=" + ("APPLIED" if done.returncode == 0 else "FAILED"))
                query = _xrandr(run, "--query")
        if output is not None and (options or {}).get("limit_60hz", True):
            lines.append(limit_refresh(output, run))
            query = _xrandr(run, "--query")
        turn = rotation
        if rotation == "auto":
            size = _size(query.stdout)
            turn = "right" if size and size[1] > size[0] else None
            # Rock Pi X log 2026-12-03: after a relaunch in the same boot the
            # panel is already turned, so it looks landscape. Keep that turn
            # (and therefore the mode lock) instead of reporting "nothing to do".
            current = _current_rotation(query.stdout, output) if output else None
            if turn is None and current in ("left", "right", "inverted"):
                turn = current
            lines.append("V4_DISPLAY_AUTO=" + (turn or "none"))
        if output is None:
            result = "NO_OUTPUT"
        elif rotation is None:
            result = "NOT_REQUESTED"
        elif turn is None:
            result = "AUTO_LANDSCAPE"
        else:
            done = _xrandr(run, "--output", output, "--rotate", turn)
            result = "APPLIED" if done.returncode == 0 else "FAILED"
        lines += ["V4_DISPLAY_RESULT=" + result, "V4_DISPLAY_OUTPUT=" + (output or "NONE")]
        size = _size(_xrandr(run, "--query").stdout)
        lines.append("V4_DISPLAY_SIZE=" + ("%dx%d" % size if size else "UNKNOWN"))
    except (OSError, subprocess.SubprocessError, UnicodeError):
        lines = lines[:1] + ["V4_DISPLAY_RESULT=UNAVAILABLE"]
    return lines

def _landscape(display_lines):
    for line in display_lines:
        value = line.removeprefix("V4_DISPLAY_SIZE=")
        if value != line and "x" in value:
            w, h = value.split("x", 1)
            return w.isdigit() and h.isdigit() and int(w) > int(h)
    return False

def lock_wanted(options, state, display_lines=()):
    """lock_resolution from settings. Omitted: lock only when the screen was turned
    or set to a chosen mode AND the final screen is landscape. A locked portrait
    screen makes MA3 fail ("no compatible Direct3D devices": VM run 46068586432,
    owner NUC projector 2026-11-28), while unlocked portrait works. Ordinary
    monitors keep MA3's own mode choice (peer review, PR #100).
    With settings missing, keep the last boot's choice (read before rewriting)."""
    if options is not None:
        if "lock_resolution" in options:
            return options["lock_resolution"]
        rotation = options.get("rotation")
        changed = ("V4_DISPLAY_MODE=APPLIED" in display_lines or
                   (rotation not in (None, "auto")) or
                   (rotation == "auto" and "V4_DISPLAY_RESULT=APPLIED" in display_lines))
        return changed and _landscape(display_lines)
    try:
        return "V4_DISPLAY_MODESWITCH=LOCKED" in (state / DISPLAY_FILE).read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return False

def lock_display_mode(env, run=subprocess.run, lock=True):
    """Stop MA3 from switching the screen mode: Wine then offers only the
    current (possibly rotated) size. A mode switch can blank fixed-mode panels.
    XVidMode is switched off too: with only UseXRandR=N, a Wine build that still
    has XVidMode support would fall back to it and switch modes anyway. An
    unknown value is ignored by Wine, so setting both is safe either way.
    lock=False deletes both values (Wine defaults: MA3 may switch modes)."""
    ok = True
    for value in ("UseXRandR", "UseXVidMode"):
        args = (["/v", value, "/t", "REG_SZ", "/d", "N", "/f"] if lock else ["/v", value, "/f"])
        try:
            done = run(["wine", "reg", "add" if lock else "delete",
                        "HKCU\\Software\\Wine\\X11 Driver", *args], env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=90)
            # Deleting an absent value fails harmlessly; only a lock must succeed.
            ok = ok and (done.returncode == 0 or not lock)
        except (OSError, subprocess.SubprocessError):
            ok = False
    if not lock:
        return "V4_DISPLAY_MODESWITCH=" + ("ALLOWED" if ok else "UNLOCK_FAILED")
    return "V4_DISPLAY_MODESWITCH=" + ("LOCKED" if ok else "LOCK_FAILED")

def applied(key, value, clock_ready=False, fish_ready=False):
    if key in supervisor.preferences.ENV_OPTIONS:
        return False
    return key in SCALARS or (key == "crystal" and (
        value in ("hidden", "shown") or (value == "digital_clock" and clock_ready))) or (
        key == "fish" and fish_ready and value in ("random16", "one_each"))

NATIVE_LIST = "v4-native-list.txt"
# Set by apply_scalars when fish is requested but MA3 has not written its list.
NEED_NATIVE_LIST = False

def fish_status(backend):
    """RANDOM16 / ONE_EACH / CUSTOM (a recognised, consistent native list), ABSENT,
    UNSUPPORTED or UNREADABLE. CUSTOM is any other selection the adapter accepts
    (for example the registered default, 14 species x1), so it can be changed.
    Uses the transaction adapter's own validation; never inspects other bytes."""
    try:
        before = backend.read("FishSetList")
        if before is None:
            return "ABSENT"
        current, count = backend.read("CurrentFishSet"), backend.read("NumFishSets")
    except Exception:
        return "UNREADABLE"
    try:
        tx.fish_preset(before, current, count, "random16")
    except tx.TransactionError:
        return "UNSUPPORTED"
    raw = before[1]
    counts = tuple(int.from_bytes(raw[i:i+4], "little") for i in range(52, 164, 4))
    tail = (int.from_bytes(raw[252:256], "little"), int.from_bytes(raw[256:260], "little"))
    if counts == (0,) * 28 and tail == (16, 16):
        return "RANDOM16"
    if counts == (1,) * 28 and tail == (28, 0):
        return "ONE_EACH"
    return "CUSTOM"

FISH_STRUCTURE = "v4-fish-structure.txt"

def fish_structure(backend):
    """Fixed-field description of MA3's native fish list for fishtank.log, so an
    unrecognised layout (t520 2026-11-28: DEFERRED_UNSUPPORTED_LAYOUT on a registered
    install) can be added from one owner log. Only the set count, active set, the 28
    per-species counts (offsets 52..163) and total/random (252, 256): never the name
    bytes (0..51) or the unknown fields (164..251), and no other registry data."""
    def dword(value):
        return str(value[1]) if (isinstance(value, tuple) and len(value) == 2 and value[0] == "dword"
                                 and type(value[1]) is int) else "UNKNOWN"
    try:
        before = backend.read("FishSetList")
        if before is None:
            return ["V4_FISH_STRUCTURE=ABSENT"]
        current, count = backend.read("CurrentFishSet"), backend.read("NumFishSets")
    except Exception:
        return ["V4_FISH_STRUCTURE=UNREADABLE"]
    raw = before[1] if (isinstance(before, tuple) and len(before) == 2 and before[0] == "binary"
                        and type(before[1]) is bytes) else b""
    lines = ["V4_FISH_LIST_BYTES=%d" % len(raw), "V4_FISH_SETS=" + dword(count),
             "V4_FISH_CURRENT=" + dword(current)]
    if len(raw) == 260:
        i32 = lambda o: int.from_bytes(raw[o:o + 4], "little", signed=True)
        lines += ["V4_FISH_COUNTS=" + ",".join(str(i32(o)) for o in range(52, 164, 4)),
                  "V4_FISH_TOTAL=%d" % i32(252), "V4_FISH_RANDOM=%d" % i32(256)]
    return lines

def crystal_readback(backend, mode):
    if mode == "digital_clock":
        ok = (backend.read("ShowCrystal") == ("dword", 1)
              and backend.read("EtchedDigiClock") == ("dword", 1)
              and backend.read(registry.PLAYLIST) == ("file", tx.CLOCK_PLAYLIST))
    else:
        ok = backend.read("ShowCrystal") == ("dword", int(mode == "shown"))
    return mode.upper() if ok else "MISMATCH"

def record(state, name, *lines):
    path = state / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="ascii")
    os.replace(tmp, path)

def stop(child):
    if child is None or child.poll() is not None:
        return
    try:
        os.killpg(child.pid, signal.SIGTERM)
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
    except ProcessLookupError:
        child.wait()

def setup_notice(message, *, hold=False):
    script = 'printf "%s\\n" "$1"; if [ "$2" = yes ]; then exec sleep infinity; fi; exec sleep 540'
    return subprocess.Popen(
        ["xterm", "-T", "Fishtank² setup", "-geometry", "58x8", "-e",
         "sh", "-c", script, "fishtank", message, "yes" if hold else "no"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


# Distribution media only (owner copies MarineAquarium3.exe to the settings
# partition): installer hash check, license window, setup progress and setup
# failure notices. The Settings app ships on Live and installs too (Dec 2026),
# so its presence no longer implies this.
DISTRIBUTION_SETUP = LIB / "distribution-setup"


def provision(session, env):
    notice = None
    if DISTRIBUTION_SETUP.is_file():
        installer = supervisor.CONFIG / "MarineAquarium3.exe"
        if installer.is_file():
            digest = None
            if installer.stat().st_size <= 64 * 1024 * 1024:
                with installer.open("rb") as file:
                    digest = hashlib.file_digest(file, "sha256").hexdigest()
            if digest != "e5c3ce07ec40a8a5d946cf2353d607780afb0065276d9ce9f1e45aabb73d0fd5":
                record(session.state, "install-status.txt", "INSTALL_FAILED_INSTALLER_HASH")
                raise ValueError("V4_INSTALL_FAILED")
            if env.get("FISHTANK_NATIVE_SETUP") == "1":
                choice = subprocess.run([sys.executable, "-I", str(LIB / "appliance-settings-v4.py"),
                                         "--installer-consent"], check=False).returncode
                if choice == 0:
                    env["FISHTANK_NATIVE_SETUP"] = "confirmed"
                elif choice != 10:
                    record(session.state, "install-status.txt", "INSTALL_CANCELLED_BEFORE_COPY")
                    raise ValueError("V4_SETUP_DECLINED")
        try:
            notice = subprocess.Popen(
                ["xterm", "-T", "Fishtank² setup", "-geometry", "58x8", "-e",
                 sys.executable, "-I", str(LIB / "appliance-settings-v4.py"), "--setup-progress"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass
    child = subprocess.Popen(["bash", str(LIB / "provision-v4-preview.sh"), str(session.lock_fd)],
        env=env, pass_fds=(session.lock_fd,), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        timeout = None if env.get("FISHTANK_NATIVE_SETUP") == "1" else 510
        if child.wait(timeout=timeout) != 0:
            raise ValueError("V4_INSTALL_FAILED")
    except subprocess.TimeoutExpired:
        raise ValueError("V4_INSTALL_FAILED") from None
    finally:
        stop(child)
        if notice is not None:
            stop(notice)

# Installer retry (2026-11-27). Run 46097358536 attempt 1: the original Inno
# installer intermittently showed an Error dialog and waited until killed. The
# .scr was already copied, so every later boot was INSTALL_PARTIAL_PREFIX_PRESERVED
# and only a reflash recovered. Only for a FRESH install that failed in the
# installer stage of THIS boot: remove the installer's own outputs and retry once.
RETRYABLE_INSTALL = re.compile(
    r"INSTALL_FAILED_(ORIGINAL_INSTALLER|SCR_VERIFY|WINE_SHUTDOWN)_RC_[0-9]+"
    r"|INSTALL_ORIGINAL_INSTALLER_STARTED|INSTALL_WINE_SHUTDOWN_STARTED")
RETRY_FILE = "install-retry.txt"

def install_status(state):
    try:
        return (state / "install-status.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""

def clear_failed_install(state, env, run=subprocess.run):
    """Remove only what the pinned installer writes inside this state's prefix."""
    wine_env = dict(env, WINEPREFIX=str(state / "prefix"))
    for args, limit in ((["wineserver", "-k"], 15), (["wineserver", "-w"], 30)):
        try:
            run(args, env=wine_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=limit, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    drive = (state / "prefix" / "drive_c").resolve()
    removed = 0
    for p in list(drive.rglob("*")):
        if p.name.lower() == "marineaquarium3.scr" and p.is_file() and not p.is_symlink():
            p.unlink()
            removed += 1
    for parent in drive.iterdir():
        if parent.is_dir() and not parent.is_symlink() and parent.name.lower().startswith("program files"):
            for child in parent.iterdir():
                if child.name.lower() == "serenescreen" and child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                    removed += 1
    (state / "install-transaction.txt").unlink(missing_ok=True)
    return removed

def install(session, env, *, run_provision=provision, clear=clear_failed_install):
    try:
        run_provision(session, env)
    except ValueError:
        first = install_status(session.state)
        if not RETRYABLE_INSTALL.fullmatch(first):
            raise
        removed = clear(session.state, env)
        record(session.state, RETRY_FILE, "INSTALL_RETRY_FRESH",
               "INSTALL_RETRY_FIRST_STATUS=" + first, "INSTALL_RETRY_REMOVED=%d" % removed)
        try:
            run_provision(session, env)
        except ValueError:
            record(session.state, RETRY_FILE, "INSTALL_RETRY_FRESH",
                   "INSTALL_RETRY_FIRST_STATUS=" + first, "INSTALL_RETRY_REMOVED=%d" % removed,
                   "INSTALL_RETRY_FAILED=" + install_status(session.state))
            raise
        record(session.state, RETRY_FILE, "INSTALL_RETRY_FRESH",
               "INSTALL_RETRY_FIRST_STATUS=" + first, "INSTALL_RETRY_REMOVED=%d" % removed,
               "INSTALL_RETRY_PASS")
    stage, scr = supervisor.installation(session.state)
    if stage != "INSTALLED" or scr is None:
        raise ValueError("V4_INSTALL_INCOMPLETE")
    return scr

def apply_scalars(session, prepared, backend):
    """Only explicit scalar settings; existing native defaults stay native.

    Fish stays deferred; the digital clock waits for MA3's own folder. A missing
    config preserves previous settings; an unchanged INI does not rewrite.
    """
    global NEED_NATIVE_LIST
    clock_ready = backend.playlist_dir is not None and backend.playlist_dir.is_dir()
    wanted_fish = None if prepared.options is None else prepared.options.get("fish")
    fish_before = fish_status(backend) if wanted_fish is not None else None
    if fish_before not in (None, "ABSENT"):
        record(session.state, FISH_STRUCTURE, *fish_structure(backend))
    fish_ready = fish_before in ("RANDOM16", "ONE_EACH", "CUSTOM")
    NEED_NATIVE_LIST = wanted_fish is not None and fish_before == "ABSENT"
    options = None if prepared.options is None else {
        k: v for k, v in prepared.options.items() if applied(k, v, clock_ready, fish_ready)}
    managed = None if prepared.options is None else [
        k for k in prepared.options if k not in supervisor.preferences.ENV_OPTIONS]
    deferred = prepared.options is not None and len(options) != len(managed)
    with tx.StateStore(session.state, {}) as store:
        store.recover(backend, backend.flush)
        changes, snapshot = supervisor.preferences.plan(options, store.snapshot)
        if changes or snapshot != store.snapshot:
            result = tx.apply(backend, supervisor.preferences.operations(changes), snapshot,
                              store.commit, journal=store, flush=backend.flush)
        else:
            result = "PREF_UNCHANGED"
        lines = ["V4_PREF_STATUS=" + result,
                 "V4_PREF_COMPLEX=" + ("DEFERRED" if deferred else "NOT_REQUESTED")]
        # Actual typed readback, not a claim about rendered behavior.
        if options is not None and "bubbles" in options:
            value = backend.read("BubbleColumn")
            lines.append("V4_PREF_BUBBLES=" + (
                str(int.from_bytes(value[1], "little")) if value in
                (("binary", b"\0\0\0\0"), ("binary", b"\1\0\0\0")) else "UNAVAILABLE"))
            backend.flush()
        if options is not None and "crystal" in options:
            lines.append("V4_PREF_CRYSTAL=" + crystal_readback(backend, options["crystal"]))
            backend.flush()
        elif prepared.options is not None and prepared.options.get("crystal") == "digital_clock":
            # Not recorded in the snapshot, so the next boot retries it.
            lines.append("V4_PREF_CRYSTAL=DEFERRED_NO_MA3_FOLDER")
        if wanted_fish is not None:
            if fish_ready:
                after = fish_status(backend)
                lines.append("V4_PREF_FISH=" + (after if after == wanted_fish.upper() else "MISMATCH"))
                backend.flush()
            else:
                # Not in the snapshot either, so a later boot applies it once ready.
                lines.append("V4_PREF_FISH=" + {"ABSENT": "DEFERRED_NO_NATIVE_LIST",
                    "UNSUPPORTED": "DEFERRED_UNSUPPORTED_LAYOUT"}.get(fish_before, "DEFERRED_UNREADABLE"))
        if fish_ready:
            record(session.state, FISH_STRUCTURE, *fish_structure(backend))
        record(session.state, "v4-preference.txt", *lines)
    return result

BOOTSTRAP_TRIES = 3
# One attempt per boot: no relaunch (native-list or automatic) attempts again,
# so a stray key or crash after the exit can never cause a second exit this boot.
BOOTSTRAP_ATTEMPTED = False

def bootstrap_allowed(marker):
    """A clean exit is final. A forced stop, a missing window, a refusal because a
    dialog was up, or a crash mid-attempt (STARTED only) may be retried on later
    boots, at most BOOTSTRAP_TRIES attempts in all (run 46084627750: MA3 still
    loading ignored both requests; one forced stop must not defer fish forever)."""
    try:
        lines = marker.read_text(encoding="ascii").splitlines()
    except FileNotFoundError:
        return True
    except (OSError, UnicodeError):
        return False
    if any(l.startswith("V4_NATIVE_LIST=BOOTSTRAP_EXITED_") for l in lines):
        return False
    return sum(l == "V4_NATIVE_LIST=BOOTSTRAP_STARTED" for l in lines) < BOOTSTRAP_TRIES

def _note(state, *lines):
    """Append to the marker so earlier attempts are kept for bootstrap_allowed."""
    path = state / NATIVE_LIST
    try:
        old = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        old = []
    record(state, NATIVE_LIST, *(old + list(lines))[-12:])

def native_list_bootstrap(session, app, env, settle=90):
    """Ask the running MA3 for ONE clean exit so it writes its native settings.

    Only when apply_scalars found fish requested and the list absent, at most
    BOOTSTRAP_TRIES attempts per persistent state, one per boot (each attempt is
    noted before any input is sent, so a crash can never cause a loop), and only after the caller checked no registration prompt
    is showing. The helper refuses if any MA3 dialog is visible. Returns True when
    MA3 has exited (cleanly, or forced after an ineffective request); the caller
    then re-applies preferences and relaunches in the same session.
    """
    global BOOTSTRAP_ATTEMPTED
    marker = session.state / NATIVE_LIST
    if (RELAUNCHING or BOOTSTRAP_ATTEMPTED or not NEED_NATIVE_LIST
            or not bootstrap_allowed(marker) or app.poll() is not None):
        return False
    deadline = time.monotonic() + settle
    while app.poll() is None and time.monotonic() < deadline:
        time.sleep(0.25)
    if app.poll() is not None:
        return False
    BOOTSTRAP_ATTEMPTED = True
    _note(session.state, "V4_NATIVE_LIST=BOOTSTRAP_STARTED")
    for mode, token in (([], "INPUT"), (["close"], "CLOSE")):
        try:
            out = subprocess.run(["wine", str(LIB / "reg-key-v4.exe"), "--clean-exit", *mode],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=60).stdout.replace(b"\r", b"").strip()
        except (OSError, subprocess.TimeoutExpired):
            out = b""
        if out not in (b"CLEAN_EXIT_INPUT_SENT", b"CLEAN_EXIT_CLOSE_SENT"):
            reason = {b"CLEAN_EXIT_DIALOG_PRESENT": "SKIPPED_DIALOG",
                      b"CLEAN_EXIT_NO_WINDOW": "NO_WINDOW"}.get(out, "FAILED")
            _note(session.state, "V4_NATIVE_LIST=BOOTSTRAP_" + reason)
            return False
        deadline = time.monotonic() + 45
        while app.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
        if app.poll() is not None:
            _note(session.state, "V4_NATIVE_LIST=BOOTSTRAP_EXITED_" + token)
            return True
    # Neither request ended MA3; stop it so the relaunch is not left headless.
    stop(app)
    _note(session.state, "V4_NATIVE_LIST=BOOTSTRAP_FORCED")
    return True

def renderer_startup_ready(app, scr, env):
    # Staged files live under /tmp and Wine exposes them through Z:. The
    # observation helper matches the exact process image before reading UI state.
    image = "Z:" + str(scr).replace("/", "\\")
    helper = None
    try:
        helper = subprocess.Popen(["wine", str(LIB / "reg-key-v4.exe"), "--renderer-ready", image],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + 55
        while app.poll() is None and helper.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
        return app.poll() is None and helper.poll() == 0
    except OSError:
        return False
    finally:
        stop(helper)

def speed_choice_report(state, engine, report_exists):
    """Renderer provenance when the speed comparison chose the renderer: keep
    GPU, driver, PCI and rule lines even though selection was not re-run
    (Rock Pi X log 2026-12-03 lost them)."""
    try:
        graphics = module("fishtank_graphics_v4_life", "graphics-v4.py")
        if report_exists:
            with (state / "v4-renderer.txt").open("a", encoding="ascii") as report:
                report.write("V4_RENDERER_ORIGIN=SPEED_CHOICE\n")
            return
        policy_mod = graphics.load_policy()
        facts = policy_mod.facts(graphics.hardware(), graphics.gl_info())
        plan = policy_mod.plan(facts, policy_mod.load(), "auto")
        lines = ["V4_RENDERER_REQUESTED=auto", "V4_RENDERER_EFFECTIVE=" + engine,
                 "V4_RENDERER_STATUS=SPEED_CHOICE", "V4_RENDERER_ORIGIN=SPEED_CHOICE",
                 "V4_RENDERER_FPS_SOURCE=WINE_PRESENT", "V4_RENDERER_POLICY=" + str(plan["policy_version"]),
                 "V4_RENDERER_RULE=" + plan["rule"],
                 "V4_RENDERER_GPU=" + ("SOFTWARE" if facts["software_gl"] else (facts["codename"] or "UNKNOWN"))]
        lines += ["V4_RENDERER_DRIVER=" + d for d in facts["drivers"]]
        lines += ["V4_RENDERER_PCI=" + i for i in graphics.pci_ids()]
        record(state, "v4-renderer.txt", *lines)
    except (OSError, ValueError, ImportError, SyntaxError, KeyError, AttributeError,
            subprocess.SubprocessError, UnicodeError):
        pass

def start_rendered_app(session, monitor, scr, env):
    monitor.calibrating = CAL_TRIAL is not None
    if FORCE_ENGINE:
        monitor.requested_renderer = FORCE_ENGINE
    app = monitor.start_app(scr, env, startup_check=renderer_startup_ready, stop_app=stop,
                            previous_fallback=getattr(session, "renderer_fallback", None))
    if FORCE_ENGINE and CAL_TRIAL is None:
        speed_choice_report(session.state, FORCE_ENGINE, monitor.selection is not None)
    if monitor.selection is not None and monitor.selection.reason == "APP_START_FAILED":
        session.renderer_fallback = monitor.selection.reason
    return app

# Resolution calibration (P3, 2026-12-03). Each trial is one graceful MA3
# relaunch through the same path as a settings return, so registration is
# never resubmitted. Counters run only during trials. Only the current result
# for this hardware/requested renderer/policy is kept (calibration-v4.py).
CALIBRATION_RETURN = "CALIBRATION_RETURN"
CAL_FILE = "v4-calibration.txt"
CAL_STATUS_FILE = "v4-calibration-status.txt"
CAL_TRIALS_FILE = "v4-calibration-trials.txt"
CAL_WARMUP = 15
CAL_SAMPLE = 25
CAL = None        # calibration in progress in this supervisor process
CAL_TRIAL = None  # mode under trial for the current launch
CAL_REFERENCE = False  # this launch is the WineD3D reference for the picture check
CAL_COMPARE = None     # engine whose speed this launch measures (comparison step)
FORCE_ENGINE = None    # renderer this launch must use (comparison or chosen result)

def calibration_override(options, state, run=subprocess.run):
    """Mode to apply before MA3 starts (None = monitor's own mode) and a status
    token. Sets CAL_TRIAL when this launch is a trial. Never raises."""
    global CAL, CAL_TRIAL, CAL_REFERENCE, CAL_COMPARE, FORCE_ENGINE
    CAL_TRIAL = None
    CAL_REFERENCE = False
    CAL_COMPARE = None
    FORCE_ENGINE = None
    if options is None or options.get("resolution") or options.get("auto_resolution", True) is False:
        CAL = None
        return None, ("MANUAL_RESOLUTION" if options and options.get("resolution") else "OFF")
    try:
        cal = module("fishtank_calibration_v4", "calibration-v4.py")
        graphics = module("fishtank_graphics_v4_life", "graphics-v4.py")
        policy_mod = graphics.load_policy()
        requested = options.get("renderer", "auto")
        facts = policy_mod.facts(graphics.hardware(), graphics.gl_info())
        if facts["software_gl"]:
            CAL = None
            return None, "SOFTWARE_GL"
        plan = policy_mod.plan(facts, policy_mod.load(), requested)
        # The retest round is part of the key: changing it re-measures once.
        report = _xrandr(run, "--query", "--prop")
        if report.returncode:
            report = _xrandr(run, "--query")
        listed, preferred, refresh = cal.xrandr_facts(report.stdout)
        display_id = cal.display_key(report.stdout, preferred, listed)
        fingerprint = cal.key(plan["fingerprint"] + ":picture2:" + display_id,
                              "%s:%d" % (requested, options.get("calibration_round", 1)))
        try:
            text = (state / CAL_FILE).read_text(encoding="ascii")
        except (OSError, UnicodeError):
            text = ""
        done = cal.reusable(text, fingerprint)
        if done:
            CAL = None
            # A speed comparison's choice applies only to automatic renderer mode.
            if requested == "auto" and done.get("engine"):
                FORCE_ENGINE = done["engine"]
            return (None if done["mode"] == "NONE" else done["mode"]), "REUSED"
        if CAL is None or CAL.key != fingerprint:
            CAL = cal.Calibration(listed, preferred, plan["start_max"], refresh)
            CAL.key = fingerprint
            for name in performance.PICTURES:
                try:
                    (state / ("fish3-" + name + ".png")).unlink(missing_ok=True)
                except OSError:
                    pass
            # What the monitor offered and what calibration will consider.
            with (state / CAL_TRIALS_FILE).open("w", encoding="ascii") as trials:
                trials.write("V4_CALIBRATION_NATIVE=%s\n" % (preferred or "NONE"))
                trials.write("V4_CALIBRATION_LADDER=%s\n" % (",".join(CAL.modes[:12]) or "NONE"))
                trials.write("V4_CALIBRATION_TARGET=%.2f\n" % CAL.target)
                trials.write("V4_CALIBRATION_REFRESH=%.2f\n" % CAL.refresh)
            CAL.effective = plan["order"][0]
            CAL.summarize = cal.summarize
            # Speed comparison (owner: correct first, then fastest): in automatic
            # renderer mode, WineD3D (the reference launch) and every other
            # candidate run once at the first mode; the fastest correct one wins.
            CAL.order = list(plan["order"])
            engines = [e for e in plan["order"] if e != "wined3d_gl"]
            CAL.compare = engines if requested == "auto" and engines and CAL.modes else []
            CAL.compared = bool(CAL.compare)
            CAL.engine_fps, CAL.engine_samples, CAL.chosen = {}, {}, None
            # Automatic ranking requires a match against the same WineD3D reference launch.
            CAL.reference = None
            CAL.reference_tried = not (CAL.modes and (CAL.compared or
                                       (plan["order"][0] != "wined3d_gl" and len(CAL.modes) > 1)))
        first = CAL.modes[0] if CAL.modes else None
        if not CAL.reference_tried:
            CAL_TRIAL, CAL_REFERENCE, FORCE_ENGINE = first, True, "wined3d_gl"
            return first, "REFERENCE"
        if CAL.compare:
            CAL_TRIAL, CAL_COMPARE, FORCE_ENGINE = first, CAL.compare[0], CAL.compare[0]
            return first, "COMPARE"
        if CAL.compared and CAL.chosen is None:
            CAL.chosen = cal.choose_engine(CAL.order, CAL.engine_fps, CAL.verdicts)
            CAL.effective = CAL.chosen
            with (state / CAL_TRIALS_FILE).open("a", encoding="ascii") as trials:
                trials.write("V4_CALIBRATION_ENGINE_CHOICE=%s\n" % CAL.chosen)
            # The comparison already measured the winner at the first mode.
            samples = CAL.engine_samples.get(CAL.chosen)
            if samples and CAL.next_mode() == first:
                CAL.record(first, samples)
        FORCE_ENGINE = CAL.chosen
        mode = CAL.next_mode()
        if mode is not None:
            CAL_TRIAL = mode
            return mode, "TRIAL"
        best, fps, status = CAL.outcome()
        record(state, CAL_FILE, *cal.result_text(fingerprint, CAL.effective, best, fps, status,
                                                 engine=CAL.chosen).splitlines())
        CAL = None
        return best, status
    except (OSError, ValueError, ImportError, SyntaxError, KeyError, AttributeError,
            subprocess.SubprocessError, UnicodeError):
        CAL = CAL_TRIAL = None
        return None, "ERROR"

def calibration_trial_line(state, mode, samples, applied, rendered=None):
    """X mode : median FPS : samples : actual render size (DXVK log) or NA."""
    if rendered is None or not re.fullmatch(r"[1-9][0-9]{2,4}x[1-9][0-9]{2,4}", rendered):
        rendered = "NA"
    with (state / CAL_TRIALS_FILE).open("a", encoding="ascii") as trials:
        if not applied:
            trials.write("V4_CALIBRATION_TRIAL=%s:UNSUPPORTED:0:NA\n" % mode)
            return
        # Same median the decision uses (calibration-v4.summarize), so the log
        # shows the number that was compared with the target (2080 Ti log
        # 2026-12-03: logged 57.18, decided below 57.0 with the true median).
        values = [v for v in samples if isinstance(v, (int, float)) and 0 < v <= 2000]
        median = ("%.2f" % statistics.median(values)) if values else "NA"
        trials.write("V4_CALIBRATION_TRIAL=%s:%s:%d:%s\n" % (mode, median, len(values), rendered))

def note_picture(state, subject, verdict, colors, detail):
    """V4_CALIBRATION_PICTURE=<trial mode or compared engine>:verdict:colour ratio:detail ratio."""
    try:
        with (state / CAL_TRIALS_FILE).open("a", encoding="ascii") as trials:
            trials.write("V4_CALIBRATION_PICTURE=%s:%s:%s:%s\n" % (
                subject, verdict, "NA" if colors is None else "%.2f" % colors,
                "NA" if detail is None else "%.2f" % detail))
    except OSError:
        pass

def note_engine(state, cal, engine, mode, samples, ran):
    """Speed comparison record: engine:mode:median FPS (or FAILED when its
    probe failed and WineD3D ran instead):sample count."""
    fps = cal.summarize(samples) if ran else None
    cal.engine_fps[engine] = fps
    if fps is not None:
        cal.engine_samples[engine] = list(samples)
    try:
        with (state / CAL_TRIALS_FILE).open("a", encoding="ascii") as trials:
            trials.write("V4_CALIBRATION_ENGINE_FPS=%s:%s:%s:%d\n" % (
                engine, mode, "FAILED" if not ran else ("NA" if fps is None else "%.2f" % fps), len(samples)))
    except OSError:
        pass

def measure_frames(env, picture=None):
    try:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="fishtank-frame-") as frames:
            return performance.frame_measure(frames, env, picture=picture)
    except OSError:
        return None

def note_frames(state, kind, mode, stats):
    """V4_CALIBRATION_FRAME|REFERENCE=mode:lit:colours:changed:detail or UNAVAILABLE."""
    text = "UNAVAILABLE" if stats is None else "%.1f:%d:%.1f:%.1f" % stats
    try:
        with (state / CAL_TRIALS_FILE).open("a", encoding="ascii") as trials:
            trials.write("V4_CALIBRATION_%s=%s:%s\n" % (kind, mode, text))
    except OSError:
        pass

def request_close(image, env):
    """Graceful close of the exact MA3 image (same helper as settings)."""
    try:
        win_path = subprocess.check_output(["winepath", "-w", str(image)], env=env,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).decode("ascii").strip()
        if not re.fullmatch(r"[A-Za-z]:[^\r\n]{1,1000}", win_path):
            return False
        return subprocess.run(["wine", str(LIB / "reg-key-v4.exe"), "--scheduled-close", win_path],
            env=env, timeout=8, check=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return False

def wait_aquarium(session, app, monitor, scr, options, env, config_valid):
    options = options or {}
    use_mask = options.get("display_mask") == "circle"
    daily = None
    if options.get("daily_restart"):
        daily = getattr(session, "daily_refresh", None)
        if daily is None:
            daily = session.daily_refresh = extras.DailyRefresh(
                session.state, options.get("daily_restart_time", "00:00"))
    settings_return = None
    menu_request = None
    next_close = 0
    if (LIB / "appliance-settings-v4.py").is_file():
        runtime = Path("/run/user") / str(os.getuid())
        settings_return = runtime / "fishtank-settings-return"
        menu_request = runtime / "fishtank-settings-open"
        (runtime / "fishtank-settings-managed").touch(mode=0o600)
    if not use_mask and daily is None and settings_return is None and CAL_TRIAL is None:
        return app.wait()
    trial_start = time.monotonic()
    trial_done = calibration_restart = False
    mask = None
    requested = None
    settings_restart = False
    retry_after = 0
    image = monitor.selection.scr if monitor.selection else scr
    try:
        while app.poll() is None:
            if use_mask and (mask is None or mask.poll() is not None):
                mask = extras.start_mask(LIB, options, supervisor.CONFIG if config_valid else Path("/nonexistent"))
            open_requested = menu_request is not None and menu_request.exists()
            if (settings_return is not None and (settings_return.exists() or open_requested)
                    and time.monotonic() >= next_close and not settings_restart):
                next_close = time.monotonic() + 3
                try:
                    win_path = subprocess.check_output(["winepath", "-w", str(image)], env=env,
                        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).decode("ascii").strip()
                    if re.fullmatch(r"[A-Za-z]:[^\r\n]{1,1000}", win_path):
                        # Settings is the front window by design: --settings-close keeps the
                        # dialog check but not the foreground rule of --scheduled-close
                        # (VM run 47472519392: MA3_CLOSE_REJECTED, aquarium kept old settings).
                        result = subprocess.run(
                            ["wine", str(LIB / "reg-key-v4.exe"), "--settings-close", win_path],
                            env=env, timeout=8, check=False, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        settings_restart = result.returncode == 0
                        record(session.state, "v4-settings-return.txt",
                               "MA3_CLOSE_REQUESTED" if settings_restart else "MA3_CLOSE_REJECTED")
                        if settings_restart:
                            settings_return.unlink(missing_ok=True)   # a refused request is retried
                except (OSError, UnicodeError, subprocess.SubprocessError):
                    record(session.state, "v4-settings-return.txt", "MA3_CLOSE_FAILED")
            if (CAL_TRIAL is not None and CAL is not None and not trial_done
                    and time.monotonic() - trial_start >= CAL_WARMUP + CAL_SAMPLE):
                trial_done = True
                cutoff = trial_start + CAL_WARMUP
                samples = [v for stamp, v in monitor.fps.copy() if stamp >= cutoff]
                if CAL_REFERENCE:
                    CAL.reference_tried = True
                    CAL.reference = measure_frames(env, (session.state, "baseline-wined3d"))
                    note_frames(session.state, "REFERENCE", CAL_TRIAL, CAL.reference)
                    if getattr(CAL, "compared", False):
                        note_engine(session.state, CAL, "wined3d_gl", CAL_TRIAL, samples, True)
                    calibration_restart = request_close(image, env)
                    continue
                if CAL_COMPARE is not None:
                    used = monitor.selection.effective if monitor.selection is not None else "wined3d_gl"
                    CAL.compare = [e for e in CAL.compare if e != CAL_COMPARE]
                    note_engine(session.state, CAL, CAL_COMPARE, CAL_TRIAL, samples, used == CAL_COMPARE)
                    stats = measure_frames(env, (session.state, CAL_COMPARE) if used == CAL_COMPARE else None)
                    note_frames(session.state, "FRAME", CAL_TRIAL, stats)
                    if used == CAL_COMPARE:
                        verdict, colors, detail = performance.picture_verdict(CAL.reference, stats)
                        CAL.verdicts[CAL_COMPARE] = verdict
                        note_picture(session.state, CAL_COMPARE, verdict, colors, detail)
                    calibration_restart = request_close(image, env)
                    continue
                if monitor.selection is not None:
                    CAL.effective = monitor.selection.effective
                try:
                    CAL.record(CAL_TRIAL, samples)
                    rendered = None
                    if monitor.selection is not None and hasattr(monitor.selection, "render_size"):
                        rendered = monitor.selection.render_size()
                    calibration_trial_line(session.state, CAL_TRIAL, samples, True, rendered)
                except (ValueError, OSError):
                    pass
                # Record-only picture evidence and verdict against the WineD3D
                # reference (not yet a fallback trigger).
                stats = measure_frames(env)
                note_frames(session.state, "FRAME", CAL_TRIAL, stats)
                if CAL.reference is not None:
                    verdict, colors, detail = performance.picture_verdict(CAL.reference, stats)
                    note_picture(session.state, CAL_TRIAL, verdict, colors, detail)
                calibration_restart = request_close(image, env)
            if daily and daily.observe(datetime.now()) and time.monotonic() >= retry_after:
                retry_after = time.monotonic() + 60
                try:
                    # Wine may use C: for a system-directory SCR and Z: for a staged SCR.
                    win_path = subprocess.check_output(["winepath", "-w", str(image)], env=env,
                        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).decode("ascii").strip()
                    if re.fullmatch(r"[A-Za-z]:[^\r\n]{1,1000}", win_path):
                        command = ["wine", str(LIB / "reg-key-v4.exe"), "--scheduled-close", win_path]
                        if daily.request(app, command, env):
                            requested = time.monotonic()
                except (OSError, UnicodeError, subprocess.SubprocessError):
                    pass
            try:
                app.wait(timeout=1 if settings_return is not None else 15)
            except subprocess.TimeoutExpired:
                pass
        result = app.wait()
        if settings_restart:
            record(session.state, "v4-settings-return.txt", "MA3_EXITED_FOR_SETTINGS")
            return SETTINGS_RETURN
        if calibration_restart:
            return CALIBRATION_RETURN
        if result == 0 and requested is not None and time.monotonic() - requested <= 45:
            record(session.state, "v4-refresh.txt", "V4_REFRESH_GRACEFUL_EXIT")
            return SCHEDULED_RELAUNCH
        return result
    finally:
        stop(mask)

def launch(session, scr, prepared, env):
    """Native MA3 child, bounded demo helper, cleanup before unlocking."""
    app = helper = None
    monitor = performance.Monitor(session.state, prepared.options)
    try:
        app = start_rendered_app(session, monitor, scr, env)
        record(session.state, "v4-launch.txt", "V4_NATIVE_LAUNCH_STARTED")
        if prepared.decision.action == "DEMO_ALLOWED":
            # Preserve the proven demo settling delay, but don't leave a helper
            # running against a later application launch.
            deadline = time.monotonic() + 20
            while app.poll() is None and time.monotonic() < deadline:
                time.sleep(0.25)
            if app.poll() is None:
                helper = subprocess.Popen(["wine", str(LIB / "demo.exe")], env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    start_new_session=True)
                helper.stdin.write(b"TESTFISH\n")
                helper.stdin.close()
                helper.stdin = None
                deadline = time.monotonic() + 210
                while app.poll() is None and helper.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.25)
                if helper.poll() is None:
                    stop(helper)
                output = helper.communicate(timeout=5)[0].replace(b"\r", b"").splitlines()
                token = ("DEMO_SUBMISSION_SENT_ONCE" if helper.returncode == 0 and
                    output == [b"DEMO_SUBMISSION_SENT_ONCE"] else "DEMO_SUBMISSION_NOT_CONFIRMED")
                record(session.state, "demo-submission.txt", token,
                       "DEMO_SUBMISSION_EXIT=" + str(helper.returncode if helper.returncode >= 0 else 1))
        else:
            record(session.state, "demo-submission.txt", "DEMO_SUBMISSION_SKIPPED")
        # Demo: only after the demo prompt was answered (no dialog left open).
        if (prepared.decision.action == "DEMO_ALLOWED" and helper is not None
                and helper.returncode == 0 and native_list_bootstrap(session, app, env)):
            return RELAUNCH
        if helper is not None and helper.returncode == 0:
            monitor.begin()
            return wait_aquarium(session, app, monitor, scr, prepared.options, env,
                                 getattr(prepared, "config_status", None) == "CONFIG_VALID")
        return app.wait()
    finally:
        stop(helper)
        stop(app)
        monitor.close()
        # Scoped to the appliance prefix, after the app and helper have stopped.
        try:
            subprocess.run(["wineserver", "-k"], env=env, timeout=15,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["wineserver", "-w"], env=env, timeout=30,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass

STEP = "START"
RELAUNCH = "RELAUNCH"
SCHEDULED_RELAUNCH = "SCHEDULED_RELAUNCH"
SETTINGS_RETURN = "SETTINGS_RETURN"

# Automatic relaunch after MA3 exits (owner request 2026-11-27): MA3 /R quits on a
# stray key press, and the appliance should come back without a reboot. Only after
# MA3 and the prefix's wineserver have fully stopped (so no MA3 or registration
# dialog can be on screen), under the same Session lock. Automatic relaunches never
# submit registration and never repeat the once-only native fish-list exit
# (RELAUNCHING tells the launchers). At most RELAUNCH_LIMIT relaunches in any
# RELAUNCH_WINDOW seconds; then stop and record V4_RELAUNCH_LIMIT. A shutdown signal
# raises SystemExit in main, so it never relaunches.
RELAUNCH_FILE = "v4-relaunch.txt"
RELAUNCH_LIMIT = 5
RELAUNCH_WINDOW = 600
RELAUNCH_DELAY = 3
RELAUNCHING = False

def exit_token(result):
    return "CLEAN" if result in (0, RELAUNCH) else "NONZERO"

def keep_running(state, launch_again, result, clock=time.monotonic, sleep=time.sleep):
    """Relaunch MA3 each time it exits, within the crash backoff. Returns the last
    exit status when the limit stops it."""
    global RELAUNCHING
    history, count = [], 0
    while True:
        if (LIB / "appliance-settings-v4.py").is_file():
            runtime = Path("/run/user") / str(os.getuid())
            try:
                with (runtime / "fishtank-settings.lock").open("r") as menu_lock:
                    fcntl.flock(menu_lock, fcntl.LOCK_SH)
            except FileNotFoundError:
                pass
            open_menu = runtime / "fishtank-settings-open"
            if open_menu.exists():
                # The exact running MA3 process has exited and Wine cleanup has
                # completed. Keep the supervisor here until explicit dismissal.
                menu = subprocess.run([sys.executable, "-I", str(LIB / "appliance-settings-v4.py"),
                                       "--managed-menu"], check=False)
                open_menu.unlink(missing_ok=True)
                if menu.returncode == 0:
                    result = SETTINGS_RETURN
                    record(state, "v4-settings-return.txt", "MA3_EXITED_FOR_SETTINGS")
            request = runtime / "fishtank-settings-return"
            if request.exists():
                request.unlink(missing_ok=True)
                result = SETTINGS_RETURN
        if result in (SETTINGS_RETURN, CALIBRATION_RETURN):
            RELAUNCHING = True
            return result
        if result == SCHEDULED_RELAUNCH:
            sleep(RELAUNCH_DELAY)
            RELAUNCHING = True
            result = launch_again()
            continue
        now = clock()
        history = [t for t in history if now - t < RELAUNCH_WINDOW]
        if len(history) >= RELAUNCH_LIMIT:
            record(state, RELAUNCH_FILE, "V4_RELAUNCH_COUNT=%d" % count,
                   "V4_RELAUNCH_LAST_EXIT=" + exit_token(result), "V4_RELAUNCH_LIMIT")
            return 0 if result == RELAUNCH else result
        sleep(RELAUNCH_DELAY)
        history.append(clock())
        count += 1
        record(state, RELAUNCH_FILE, "V4_RELAUNCH_COUNT=%d" % count,
               "V4_RELAUNCH_LAST_EXIT=" + exit_token(result))
        RELAUNCHING = True
        result = launch_again()

def failure_code(error):
    """Fixed-token diagnostic only: an internal code or the exception class name.
    Never paths, registry contents, raw messages or configuration values."""
    arg = error.args[0] if error.args else None
    if isinstance(arg, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", arg):
        return arg
    return type(error).__name__

def interrupted(signum, frame):
    raise SystemExit(128 + signum)

def main(*, commercial_launch=None):
    runtime = Path("/run/user") / str(os.getuid())
    managed = runtime / "fishtank-settings-managed"
    try:
        initial_zone = os.environ.get("TZ")
        returning = False
        while True:
            result = run_session(commercial_launch=commercial_launch, returning=returning)
            if result not in (SETTINGS_RETURN, CALIBRATION_RETURN):
                return result
            returning = True
            if initial_zone is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = initial_zone
            time.tzset()

    finally:
        managed.unlink(missing_ok=True)
        (runtime / "fishtank-settings-open").unlink(missing_ok=True)


def run_session(*, commercial_launch=None, returning=False):
    if os.geteuid() == 0:
        return 64
    os.umask(0o077)
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, interrupted)
    env = dict(os.environ, FISHTANK_STATE=str(STATE), WINEPREFIX=str(STATE / "prefix"),
               WINEDEBUG="-all", WINEDLLOVERRIDES="mscoree,mshtml=")
    global STEP
    try:
        with supervisor.Session() as session:
            try:
                STEP = "PREPARE"
                prepared = session.prepare(native_setup=True)
                if prepared.stage == "FRESH" and not prepared.consent:
                    env["FISHTANK_NATIVE_SETUP"] = "1"
                # New boot: never report previous performance data as current.
                if not returning:
                    for name in ("performance.csv", "v4-performance.txt"):
                        (STATE / name).unlink(missing_ok=True)
                record(STATE, "v4-performance.txt", "V4_PERF_STATUS=" + ("WAITING" if (prepared.options or {}).get("performance_logging") else "DISABLED"))
                requested=(prepared.options or {}).get("renderer","auto")
                record(STATE, "v4-renderer.txt", "V4_RENDERER_REQUESTED="+requested,
                       "V4_RENDERER_EFFECTIVE=wined3d_gl", "V4_RENDERER_STATUS=DEFAULT",
                       "V4_RENDERER_FPS_SOURCE=WINE_PRESENT")
                record(STATE, "v4-prepare.txt", "V4_PREPARE_PASS",
                       "V4_STAGE=" + prepared.stage,
                       "V4_CONFIG_STATUS=" + prepared.config_status,
                       "V4_ACTION=" + prepared.decision.action)
                # Session time zone before any Wine process starts, so the
                # installer, registry helper and MA3 all inherit the same TZ.
                zone, zone_line = time_zone(prepared.options if prepared.options is not None
                                            else previous_time_zone(STATE))
                if zone is not None:
                    env["TZ"] = os.environ["TZ"] = zone
                    time.tzset()
                record(STATE, "v4-time-zone.txt", zone_line)
                if prepared.options is not None:
                    record(STATE, "v4-settings.txt", "V4_SETTINGS_IGNORED=" +
                           (",".join(getattr(prepared, "ignored", ())) or "NONE"))
                # Explicitly refuse every commercial action in this demo-only
                # image, including existing commercial intent. No fallback.
                if prepared.decision.intent.mode != "demo" and commercial_launch is None:
                    raise ValueError("V4_PREVIEW_COMMERCIAL_UNSUPPORTED")
                STEP = "INSTALL"
                if prepared.stage == "FRESH":
                    scr = install(session, env)
                    if env.pop("FISHTANK_NATIVE_SETUP", None):
                        prepared = session.prepare(native_setup=True)
                else:
                    scr = prepared.scr
                    if not returning:
                        record(STATE, "install-status.txt", "INSTALL_EXISTING_PRESERVED")
                # Rotation after the installer and before MA3 starts, so MA3 sees the
                # final size. Run 46066083465 rotated before the installer and the
                # install never completed (INSTALL_ORIGINAL_INSTALLER_STARTED only);
                # the installer keeps the proven unrotated path.
                previous_lock = lock_wanted(None, STATE)  # before the file is rewritten
                # Automatic resolution: a trial or chosen mode acts like resolution=.
                # A mode the monitor refuses is recorded and the next one tried.
                cal_mode, cal_status = calibration_override(prepared.options, STATE)
                for _ in range(16):
                    view = (prepared.options if prepared.options is not None
                            else previous_rotation(STATE))
                    if cal_mode:
                        view = dict(view, resolution=cal_mode)
                    display_lines = display(view)
                    if CAL_TRIAL is None or "V4_DISPLAY_MODE=APPLIED" in display_lines:
                        break
                    if CAL_REFERENCE or CAL_COMPARE is not None:
                        # No comparison if the first mode is refused.
                        if CAL.compared:
                            CAL.chosen = CAL.effective = "wined3d_gl"
                        CAL.reference_tried, CAL.compare, CAL.compared = True, [], False
                        cal_mode, cal_status = calibration_override(prepared.options, STATE)
                        continue
                    try:
                        CAL.record(CAL_TRIAL, [], applied=False)
                        calibration_trial_line(STATE, CAL_TRIAL, [], False)
                    except (ValueError, OSError, AttributeError):
                        pass
                    cal_mode, cal_status = calibration_override(prepared.options, STATE)
                record(STATE, CAL_STATUS_FILE, "V4_CALIBRATION=" + cal_status,
                       "V4_CALIBRATION_MODE=" + (cal_mode or "NATIVE"),
                       "V4_CALIBRATION_FORCED_ENGINE=" + (FORCE_ENGINE or "NONE"))
                lock = (previous_lock if prepared.options is None
                        else lock_wanted(view, STATE, display_lines))
                record(STATE, DISPLAY_FILE, *display_lines)
                record(STATE, DISPLAY_FILE, *display_lines, lock_display_mode(env, lock=lock))
                # One notice per calibration, closed before any frame sampling.
                if CAL_TRIAL and CAL is not None and not getattr(CAL, "announced", False):
                    CAL.announced = True
                    try:
                        subprocess.run([sys.executable, "-I", str(LIB / "clock-screen-v4.py"), "--measuring"],
                                       env=env, timeout=6, check=False)
                    except (OSError, subprocess.SubprocessError):
                        pass
                STEP = "REGISTRY"
                ma3_dir = appdata(STATE)
                backend = registry.WineRegistry(
                    STATE / "prefix", LIB / "preference-registry-v4.exe",
                    playlist_dir=ma3_dir if ma3_dir.is_dir() else None)
                STEP = "PREFERENCES"
                apply_scalars(session, prepared, backend)
                STEP = "LAUNCH"
                launcher = commercial_launch if prepared.decision.intent.mode == "commercial" else launch
                result = launcher(session, scr, prepared, env)
                if result != RELAUNCH:
                    return keep_running(STATE, lambda: launcher(session, scr, prepared, env), result)
                # MA3 exited once to write its native list: keep the first-pass
                # readback, re-apply (fish now possible on a registered install)
                # and relaunch under the same lock. The marker prevents a second exit.
                STEP = "PREFERENCES"
                try:
                    (STATE / "v4-preference-first.txt").write_bytes(
                        (STATE / "v4-preference.txt").read_bytes())
                except OSError:
                    pass
                backend = registry.WineRegistry(
                    STATE / "prefix", LIB / "preference-registry-v4.exe",
                    playlist_dir=ma3_dir if ma3_dir.is_dir() else None)
                apply_scalars(session, prepared, backend)
                STEP = "LAUNCH"
                result = launcher(session, scr, prepared, env)
                return keep_running(STATE, lambda: launcher(session, scr, prepared, env), result)
            except (ValueError, tx.TransactionError, registry.RegistryError,
                    OSError, subprocess.SubprocessError) as error:
                # No raw exception or registry contents in output.
                record(STATE, "v4-launch.txt", "V4_SESSION_FAILED",
                       "V4_FAILURE_STEP=" + STEP, "V4_FAILURE_CODE=" + failure_code(error))
                if DISTRIBUTION_SETUP.is_file() and STEP in ("PREPARE", "INSTALL"):
                    state = install_status(STATE)
                    if not (Path("/run/fishtank-config") / "MarineAquarium3.exe").is_file():
                        message = "Copy the official MarineAquarium3.exe to the FAT32 settings partition. See START HERE.txt."
                    elif state == "INSTALL_CANCELLED_BEFORE_COPY":
                        message = "Setup cancelled. Restart the appliance to review the license again."
                    elif state.startswith("INSTALL_FAILED_INSTALLER_HASH"):
                        message = "The installer does not match the supported official version. See START HERE.txt."
                    elif failure_code(error) == "SESSION_INSTALL_CONSENT_REQUIRED":
                        message = "Read the vendor license, then set accept_eula=true in settings.ini if you accept it."
                    else:
                        message = "Setup stopped. See fishtank.log for the failure stage."
                    try:
                        setup_notice(message + "\n\nPress Ctrl+Alt+F for settings.", hold=True).wait()
                    except OSError:
                        pass
                return 1
    except ValueError:
        return 1

if __name__ == "__main__":
    sys.exit(main())
