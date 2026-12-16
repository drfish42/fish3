#!/usr/bin/env python3
"""Fishtank² V4 commercial registration parent transport (Claude, 2026-11-26).

Bridges the native helper (registration-key-v4.c) and the durable attempt guard
(registration-attempt-v4.py). Revised after ChatGPT's PR101 review.

Privacy contract
* The credential file is NEVER opened before (1) the helper printed the exact
  readiness token for a unique original MA3 dialog with no other MA3 dialog
  beside it, (2) the durable attempt claim is fsynced, and (3) lock ownership,
  app liveness and config-mount provenance were re-verified. Earlier checks use
  lstat metadata only, so a missing/oversized file cannot burn a claim.
* Credential bytes travel only parent -> helper stdin pipe; never argv, env,
  stdout, logs, status files, exceptions or return values. Content is not parsed
  here; the helper and ultimately original MA3 do that.
* Helper stderr -> /dev/null. As inexpensive best-effort defaults only, RLIMIT_CORE
  is 0/0 for parent and helper and the parent asks to be non-dumpable before
  opening the credential. Per the owner-approved proportionate threat model
  (projects/fishtank-squared/decisions/0001-registration-threat-model.md,
  2026-11-26) these are NOT gates: core-handler, swap and dumpability state never
  block a submission. The goal is preventing accidental external disclosure
  (logs, exports, argv/env), not defending against local/forensic extraction.
* Helper stdout is a closed protocol: one bounded line, exact tokens only.
* Every outcome is a fixed token. SUBMITTED means "sent once", never accepted.

Lifecycle contract (supervisor owned by ChatGPT; see PR101)
* The supervisor holds session.lock for the whole stopped-app/launch/register/
  probe/cleanup sequence and passes that open descriptor (--lock-fd). The
  transport verifies it is the canonical lock and that THIS description holds the
  exclusive flock; it never unlocks, reopens-and-unlocks or closes it.
* The supervisor passes the Linux PID of its current MA3 child (--app-pid). The
  transport watches it via pidfd; if MA3 exits, the attempt is abandoned (before
  the claim: no claim; after: no credential bytes). The supervisor must cancel and
  join the transport before relaunching MA3 or releasing the lock.
* Cancellation: send SIGTERM (or SIGINT/SIGHUP) to the transport PID and wait for
  it. The helper runs in its own session, so signalling the supervisor's process
  group does NOT reach it; the transport itself SIGKILLs the helper's group BEFORE
  closing the helper's stdin (EOF after bytes would let it submit), reaps it,
  records REGISTRATION_CANCELLED (no claim) or REGISTRATION_INTERRUPTED_AFTER_CLAIM,
  and exits 1. If the supervisor dies, PR_SET_PDEATHSIG delivers the same SIGTERM.
* Production uses fixed paths and real kernel provenance; no bypass flags exist on
  the CLI. Synthetic tests inject a provenance object through the Python API only.
"""
import argparse
import ctypes
import fcntl
import importlib.util
import os
from pathlib import Path
import re
import resource
import select
import signal
import stat
import subprocess
import sys
import time

_spec = importlib.util.spec_from_file_location(
    "fishtank_registration_attempt_v4", Path(__file__).with_name("registration-attempt-v4.py"))
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

STATE = "/home/aquarium/.local/share/fishtank-squared"
CONFIG_ROOT = "/run/fishtank-config"
CREDENTIAL = CONFIG_ROOT + "/license.txt"
HELPER = ["wine", "/usr/local/lib/fishtank-squared/reg-key-v4.exe"]
CONFIG_STATUS = "/run/fishtank-config-status"
CONFIG_STATUS_PASS = "CONFIG_SAME_USB_READONLY_MOUNT_PASS"
INSTALLED_STATUS_PASS = "CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS"
BOOT_MEDIA = ("/run/live/medium", "/lib/live/mount/medium", "/run/live/mount/medium")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
MAX_CREDENTIAL = 130          # helper accepts <=128 printable ASCII + CRLF
# The image ships an empty license.txt (owner request 2026-11-28). An editor can save
# a "blank" file as a BOM or a lone CRLF (2-3 bytes); treat anything shorter than any
# real key as missing, before the claim, so no registration attempt is spent on it.
MIN_CREDENTIAL = 8
MAX_LINE = 64
STATUS_NAME = "registration-status-v4.txt"     # last submission attempt (persists)
PROBE_NAME = "registration-probe-v4.txt"       # last probe (boot-stamped)
TRANSPORT_LOCK = "registration-transport.lock"
SESSION_LOCK = "session.lock"

READY = "READY"
FIRST_TOKENS = {
    b"REGISTRATION_DIALOG_READY": READY,
    b"REGISTRATION_DIALOG_NOT_FOUND": "ABSENT",
    b"REGISTRATION_AMBIGUOUS_DIALOG": "AMBIGUOUS",
    b"REGISTRATION_OTHER_DIALOG_PRESENT": "BLOCKED_BY_OTHER",
    b"REGISTRATION_APP_NOT_RUNNING": "APP_NOT_RUNNING",
}
FINAL_TOKENS = {
    b"REGISTRATION_SUBMISSION_SENT_ONCE": "SUBMITTED",
    b"REGISTRATION_CLICK_OUTCOME_UNCERTAIN": "SUBMITTED_UNCERTAIN",
    b"REGISTRATION_INPUT_REJECTED": "REJECTED",
    b"REGISTRATION_DIALOG_CHANGED": "CHANGED",
    b"REGISTRATION_EDIT_FAILED": "FAILED",
    b"REGISTRATION_CLICK_FAILED": "FAILED",
}
PROBE_TOKENS = {
    b"REGISTRATION_PROBE_DIALOG_PRESENT": "PROMPT_PRESENT",
    b"REGISTRATION_PROBE_DIALOG_ABSENT": "PROMPT_ABSENT",
    b"REGISTRATION_PROBE_AMBIGUOUS": "PROMPT_AMBIGUOUS",
    b"REGISTRATION_PROBE_OTHER_MA3_DIALOG": "OTHER_MA3_DIALOG",
    b"REGISTRATION_PROBE_APP_NOT_RUNNING": "PROBE_APP_NOT_RUNNING",
}
GATE_TOKENS = (
    "REGISTRATION_STATE_NOT_PERSISTENT", "REGISTRATION_CONFIG_PROVENANCE_REJECTED",
    "REGISTRATION_BOOT_MEDIUM_UNVERIFIED", "REGISTRATION_STATE_FAILED",
    "REGISTRATION_SESSION_LOCK_NOT_OWNED", "REGISTRATION_BUSY",
    "REGISTRATION_APP_EXITED", "REGISTRATION_GENERATION_INVALID",
)
OUTCOMES = GATE_TOKENS + (
    "REGISTRATION_SUBMITTED", "REGISTRATION_SUBMITTED_UNCERTAIN", "REGISTRATION_REJECTED",
    "REGISTRATION_CHANGED", "REGISTRATION_FAILED", "REGISTRATION_PREVIOUS_ATTEMPT",
    "REGISTRATION_DIALOG_ABSENT", "REGISTRATION_DIALOG_AMBIGUOUS",
    "REGISTRATION_DIALOG_FAILED", "REGISTRATION_DIALOG_BLOCKED_BY_OTHER",
    "REGISTRATION_DIALOG_APP_NOT_RUNNING", "REGISTRATION_DIALOG_APP_EXITED",
    "REGISTRATION_APP_EXITED_AFTER_CLAIM", "REGISTRATION_CREDENTIAL_MISSING",
    "REGISTRATION_CREDENTIAL_SOURCE_REJECTED", "REGISTRATION_CREDENTIAL_CHANGED",
    "REGISTRATION_CREDENTIAL_OVERSIZE", "REGISTRATION_INTERRUPTED_AFTER_CLAIM",
    "REGISTRATION_CANCELLED",
)
PROBE_OUTCOMES = GATE_TOKENS + tuple("REGISTRATION_" + v for v in PROBE_TOKENS.values()) + (
    "REGISTRATION_PROBE_FAILED", "REGISTRATION_PROBE_APP_EXITED", "REGISTRATION_PROBE_CANCELLED")
_TOKEN = "(?:" + "|".join(sorted(set(OUTCOMES + PROBE_OUTCOMES))) + ")"
_GEN = "(?:[1-9]|[1-9][0-9])"
# Persisted status lines (boot id stays local, never exported).
STATUS_LINE = re.compile("(?:" + _TOKEN + "|REGISTRATION_GENERATION=" + _GEN +
                         "|REGISTRATION_CLAIM_(?:PRESENT|ABSENT)"
                         "|REGISTRATION_BOOT_ID=[0-9a-f]{32})")
# Closed grammar for `report` output, proposed for export-config-log-v4.sh.
EXPORT_PATTERN = ("REGISTRATION_LAST_ATTEMPT=(?:" + _TOKEN + "|NONE|UNREADABLE)"
                  "|REGISTRATION_LAST_ATTEMPT_BOOT=(?:CURRENT|PREVIOUS|NONE)"
                  "|REGISTRATION_PROBE=(?:" + _TOKEN + "|NOT_RUN_THIS_BOOT|UNREADABLE)"
                  "|REGISTRATION_GENERATION=" + _GEN +
                  "|REGISTRATION_CLAIM_(?:PRESENT|ABSENT|UNREADABLE)")

class ProtocolError(Exception):
    """Fixed, data-free failure. Never carries helper or credential bytes."""

class Cancelled(BaseException):
    """Raised once by the termination-signal handler; BaseException so that no
    generic ``except Exception`` can swallow a cancellation."""

CANCEL_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

def arm_parent_death(expected_parent):
    """SIGTERM this process if its parent (the supervisor) dies. False if the
    parent already changed before arming (race-free check after prctl)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(1, int(signal.SIGTERM), 0, 0, 0) != 0:   # PR_SET_PDEATHSIG
            return False
    except (OSError, AttributeError):
        return False
    return os.getppid() == expected_parent

def no_core_dumps():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

def non_dumpable():
    """Best-effort PR_SET_DUMPABLE=0 (resets on execve). Returns whether it took
    effect; callers must NOT gate on the result (decision 0001)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_DUMPABLE(4)=0, then confirm with PR_GET_DUMPABLE(3).
        return libc.prctl(4, 0, 0, 0, 0) == 0 and libc.prctl(3, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False

def boot_id(path=BOOT_ID):
    try:
        with open(path, "rb") as f:
            value = f.read(64).strip().decode("ascii").replace("-", "")
    except (OSError, UnicodeError):
        return None
    return value if re.fullmatch("[0-9a-f]{32}", value) else None

def helper_env(prefix):
    """Minimal allowlisted environment; never anything credential related."""
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
           "WINEDEBUG": "-all", "WINEPREFIX": str(prefix)}
    for name in ("HOME", "USER", "LOGNAME", "DISPLAY", "XAUTHORITY",
                 "XDG_RUNTIME_DIR", "WINEARCH", "WINEDLLOVERRIDES"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env

def read_line(fd, deadline, buffer, watch=None):
    """One bounded LF-terminated line (optional CR) or ProtocolError.

    ``watch`` is an optional pidfd; if it becomes readable (app exited) the read
    is abandoned with ProtocolError("APP_EXITED")."""
    data = bytearray(buffer)
    while b"\n" not in data:
        if len(data) > MAX_LINE:
            raise ProtocolError("OVERSIZE")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProtocolError("TIMEOUT")
        fds = [fd] + ([watch] if watch is not None else [])
        ready, _, _ = select.select(fds, [], [], remaining)
        if not ready:
            raise ProtocolError("TIMEOUT")
        if watch is not None and watch in ready:
            raise ProtocolError("APP_EXITED")
        try:
            chunk = os.read(fd, MAX_LINE + 2)
        except InterruptedError:
            continue
        if not chunk:
            raise ProtocolError("EOF")
        data += chunk
    line, _, rest = bytes(data).partition(b"\n")
    if len(line) > MAX_LINE:
        raise ProtocolError("OVERSIZE")
    if line.endswith(b"\r"):
        line = line[:-1]
    return line, rest

def atomic_status(state, name, lines):
    """Persist exact-grammar fixed tokens only: temp + full write + fsync + rename."""
    for line in lines:
        if not STATUS_LINE.fullmatch(line):
            raise ValueError("unexpected status token")
    data = ("\n".join(lines) + "\n").encode("ascii")
    directory = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temp = "." + name + ".tmp"
    try:
        try:
            os.unlink(temp, dir_fd=directory)
        except FileNotFoundError:
            pass
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("short write")
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.rename(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)

def _read_status(state, name):
    try:
        fd = os.open(Path(state) / name, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        data = os.read(fd, 1024)
    finally:
        os.close(fd)
    lines = data.decode("ascii").splitlines()
    if not lines or not all(STATUS_LINE.fullmatch(l) for l in lines):
        raise ValueError("status grammar")
    return lines

def report(state, current_boot=None):
    """Fixed export lines distinguishing current-boot from stale records."""
    current = current_boot if current_boot is not None else boot_id()
    out = []
    try:
        attempt = _read_status(state, STATUS_NAME)
        if attempt is None:
            out += ["REGISTRATION_LAST_ATTEMPT=NONE", "REGISTRATION_LAST_ATTEMPT_BOOT=NONE"]
        else:
            token = attempt[0]
            boots = [l.split("=", 1)[1] for l in attempt if l.startswith("REGISTRATION_BOOT_ID=")]
            out.append("REGISTRATION_LAST_ATTEMPT=" + token)
            out.append("REGISTRATION_LAST_ATTEMPT_BOOT=" +
                       ("CURRENT" if current and boots == [current] else "PREVIOUS"))
            out += [l for l in attempt if l.startswith("REGISTRATION_GENERATION=")][:1]
    except (OSError, ValueError, UnicodeError):
        out.append("REGISTRATION_LAST_ATTEMPT=UNREADABLE")
    try:
        probe = _read_status(state, PROBE_NAME)
        boots = [l.split("=", 1)[1] for l in probe or [] if l.startswith("REGISTRATION_BOOT_ID=")]
        if probe is None or not current or boots != [current]:
            out.append("REGISTRATION_PROBE=NOT_RUN_THIS_BOOT")
        else:
            out.append("REGISTRATION_PROBE=" + probe[0])
    except (OSError, ValueError, UnicodeError):
        out.append("REGISTRATION_PROBE=UNREADABLE")
    try:
        names = [n for n in os.listdir(state) if n.startswith(guard.NAME)]
        out.append("REGISTRATION_CLAIM_PRESENT" if names else "REGISTRATION_CLAIM_ABSENT")
    except OSError:
        out.append("REGISTRATION_CLAIM_UNREADABLE")
    return out

# --- kernel mount provenance ----------------------------------------------------
def _unescape(field):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)

def parse_mountinfo(text):
    entries = []
    for line in text.splitlines():
        parts = line.split()
        if "-" not in parts:
            continue
        sep = parts.index("-")
        if sep < 6 or len(parts) < sep + 4:
            continue
        entries.append({"majmin": parts[2], "root": _unescape(parts[3]),
                        "target": _unescape(parts[4]), "options": parts[5].split(","),
                        "fstype": parts[sep + 1], "super": parts[sep + 3].split(",")})
    return entries

class Provenance:
    """Reads /proc/self/mountinfo, /sys and the root-owned config status only.
    No mounting, searching of disks or privileges. Tests inject paths/owner."""

    status_pass = CONFIG_STATUS_PASS

    def __init__(self, mountinfo="/proc/self/mountinfo", sysfs="/sys",
                 config_status=CONFIG_STATUS, status_owner=0, boot_media=BOOT_MEDIA,
                 state_partition=3, config_partition=4):
        self.mountinfo = mountinfo
        self.sysfs = Path(sysfs)
        self.config_status = config_status
        self.status_owner = status_owner
        self.boot_media = boot_media
        self.state_partition = state_partition
        self.config_partition = config_partition

    def _entries(self):
        with open(self.mountinfo, "r", encoding="utf-8", errors="strict") as f:
            return parse_mountinfo(f.read(1 << 20))

    @staticmethod
    def _exact(entries, target):
        matches = [e for e in entries if e["target"] == os.path.normpath(str(target))]
        return matches[-1] if matches else None    # topmost mount wins

    def _block(self, majmin):
        """(disk sysfs path, partition number or None)."""
        if not re.fullmatch(r"[0-9]+:[0-9]+", majmin):
            raise ValueError("majmin")
        node = Path(os.path.realpath(self.sysfs / "dev" / "block" / majmin))
        part_file = node / "partition"
        if part_file.is_file():
            return str(node.parent), int(part_file.read_text().strip())
        return str(node), None

    def _boot_disks(self, entries):
        disks = set()
        for medium in self.boot_media:
            entry = self._exact(entries, medium)
            if entry and entry["fstype"] == "iso9660":
                disks.add(self._block(entry["majmin"])[0])
        return disks

    def _partition_matches(self, label, entry):
        return True

    def facts(self, state, config_root):
        """Allowlisted facts only (also the `census` output)."""
        f = {}
        entries = self._entries()
        boot_disks = self._boot_disks(entries)
        f["BOOT_MEDIUM_DISKS"] = len(boot_disks)
        boot = next(iter(boot_disks)) if len(boot_disks) == 1 else None
        for label, target in (("STATE", state), ("CONFIG", config_root)):
            e = self._exact(entries, target)
            f[label + "_EXACT_MOUNT"] = int(e is not None)
            if e is None:
                continue
            disk, part = self._block(e["majmin"])
            f[label + "_FSTYPE"] = e["fstype"] if re.fullmatch("[a-z0-9]{1,16}", e["fstype"]) else "OTHER"
            f[label + "_RO"] = int("ro" in e["options"])
            f[label + "_PARTITION"] = part if part is not None else 0
            f[label + "_SAME_DISK_AS_BOOT"] = int(boot is not None and disk == boot and self._partition_matches(label, e))
        return f

    def _status_pass(self):
        try:
            info = os.lstat(self.config_status)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != self.status_owner:
                return False
            with open(self.config_status, "rb") as f:
                return f.read(128).strip() == self.status_pass.encode()
        except OSError:
            return False

    def check_state(self, state):
        try:
            f = self.facts(state, CONFIG_ROOT)
        except (OSError, ValueError, UnicodeError):
            return "REGISTRATION_BOOT_MEDIUM_UNVERIFIED"
        if f["BOOT_MEDIUM_DISKS"] != 1:
            return "REGISTRATION_BOOT_MEDIUM_UNVERIFIED"
        if not (f["STATE_EXACT_MOUNT"] and f.get("STATE_FSTYPE") == "ext4" and
                f.get("STATE_RO") == 0 and f.get("STATE_PARTITION") == self.state_partition and
                f.get("STATE_SAME_DISK_AS_BOOT") == 1):
            return "REGISTRATION_STATE_NOT_PERSISTENT"
        return None

    def check_config(self, state, config_root):
        try:
            f = self.facts(state, config_root)
        except (OSError, ValueError, UnicodeError):
            return "REGISTRATION_CONFIG_PROVENANCE_REJECTED"
        if not (self._status_pass() and f["BOOT_MEDIUM_DISKS"] == 1 and
                f["CONFIG_EXACT_MOUNT"] and f.get("CONFIG_FSTYPE") == "vfat" and
                f.get("CONFIG_RO") == 1 and f.get("CONFIG_PARTITION") == self.config_partition and
                f.get("CONFIG_SAME_DISK_AS_BOOT") == 1):
            return "REGISTRATION_CONFIG_PROVENANCE_REJECTED"
        return None

class InstalledProvenance(Provenance):
    """Verify installed partition UUIDs against mounted kernel device numbers."""

    status_pass = INSTALLED_STATUS_PASS

    def __init__(self, arguments, **kwargs):
        super().__init__(state_partition=4, config_partition=5, **kwargs)
        self.ids = {}
        names = {"fishtank.installed": "RELEASE", "fishtank.state": "STATE", "fishtank.config": "CONFIG"}
        for argument in arguments:
            name, _, value = argument.partition("=")
            if name not in names:
                continue
            role = names[name]
            if (role in self.ids or not re.fullmatch(
                    r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", value)):
                self.ids.clear()
                break
            self.ids[role] = value
        if len(set(self.ids.values())) != len(names):
            self.ids.clear()

    def _partition_matches(self, label, entry):
        if label not in self.ids:
            return False
        try:
            info = os.stat(Path("/dev/disk/by-partuuid") / self.ids[label])
        except OSError:
            return False
        return stat.S_ISBLK(info.st_mode) and entry["majmin"] == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"

    def _boot_disks(self, entries):
        disks = set()
        for medium in self.boot_media:
            entry = self._exact(entries, medium)
            if entry is None:
                continue
            disk, partition = self._block(entry["majmin"])
            if (partition != 3 or entry["fstype"] != "ext4" or "ro" not in entry["options"]
                    or not self._partition_matches("RELEASE", entry)
                    or (Path(disk) / "removable").read_text().strip() != "0"):
                return set()
            disks.add(disk)
        return disks


def boot_provenance():
    arguments = Path("/proc/cmdline").read_text().split()
    if any(arg.partition("=")[0] == "fishtank.installed" for arg in arguments):
        return InstalledProvenance(arguments)
    return Provenance()


class Transport:
    """One bounded commercial submission or probe. Construct, then run()/probe()."""

    def __init__(self, state, credential, helper_command, *, lock_fd, app_pid,
                 generation=1, expected_image=None, prefix=None, config_root=CONFIG_ROOT,
                 provenance=None, dumpable_guard=non_dumpable,
                 current_boot=None,
                 ready_timeout=240.0, result_timeout=30.0):
        self.state = Path(state)
        self.credential = Path(credential)
        self.helper_command = list(helper_command)
        self.lock_fd = lock_fd
        self.app_pid = app_pid
        self.generation = generation
        self.expected_image = expected_image
        self.prefix = prefix if prefix is not None else self.state / "prefix"
        self.config_root = Path(config_root)
        self.provenance = provenance if provenance is not None else boot_provenance()
        self.dumpable_guard = dumpable_guard
        self.current_boot = current_boot if current_boot is not None else boot_id()
        self.ready_timeout = ready_timeout
        self.result_timeout = result_timeout
        self.process = None
        self.pidfd = None
        self.remainder = b""
        self.credential_identity = None
        self.claimed = False
        self.claim_at_start = None
        self.outcome_override = None
        self.cancelled = False
        self.state_trusted = False
        self._armed = False

    # --- lifecycle gates ----------------------------------------------------------
    def _lock_owned(self):
        """The inherited descriptor is the canonical session.lock and holds its flock."""
        if type(self.lock_fd) is not int or self.lock_fd < 0:
            return False
        try:
            held = os.fstat(self.lock_fd)
            canonical = os.lstat(self.state / SESSION_LOCK)
        except OSError:
            return False
        if (not stat.S_ISREG(canonical.st_mode) or not stat.S_ISREG(held.st_mode) or
                (held.st_dev, held.st_ino) != (canonical.st_dev, canonical.st_ino) or
                canonical.st_uid != os.getuid()):
            return False
        try:
            probe = os.open(self.state / SESSION_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return False
        try:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False            # nobody held it (our close releases)
            except BlockingIOError:
                pass
        finally:
            os.close(probe)
        try:
            # Succeeds only if this very open file description is the holder.
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _app_alive(self):
        if self.pidfd is None:
            return False
        ready, _, _ = select.select([self.pidfd], [], [], 0)
        return not ready

    def _open_app(self):
        if type(self.app_pid) is not int or self.app_pid <= 1:
            return False
        try:
            self.pidfd = os.pidfd_open(self.app_pid)
        except OSError:
            return False
        return self._app_alive()

    def _gates(self):
        try:
            guard.claim_name(self.generation)
        except guard.AttemptError:
            return "REGISTRATION_GENERATION_INVALID"
        if not self.state.is_dir() or self.state.is_symlink():
            return "REGISTRATION_STATE_FAILED"
        token = self.provenance.check_state(self.state)
        if token:
            return token
        self.state_trusted = True
        if not self._lock_owned():
            return "REGISTRATION_SESSION_LOCK_NOT_OWNED"
        if not self._open_app():
            return "REGISTRATION_APP_EXITED"
        return None

    def _precheck_credential(self):
        """Metadata only. Opening is deferred until after the claim."""
        token = self.provenance.check_config(self.state, self.config_root)
        if token:
            return token
        try:
            info = os.lstat(self.credential)
        except FileNotFoundError:
            return "REGISTRATION_CREDENTIAL_MISSING"
        except OSError:
            return "REGISTRATION_CREDENTIAL_SOURCE_REJECTED"
        if (not stat.S_ISREG(info.st_mode) or
                os.path.normpath(str(self.credential.parent)) != os.path.normpath(str(self.config_root))):
            return "REGISTRATION_CREDENTIAL_SOURCE_REJECTED"
        if info.st_size < MIN_CREDENTIAL:
            return "REGISTRATION_CREDENTIAL_MISSING"
        if info.st_size > MAX_CREDENTIAL:
            return "REGISTRATION_CREDENTIAL_OVERSIZE"
        self.credential_identity = (info.st_dev, info.st_ino)
        return None

    # --- helper process -------------------------------------------------------------
    def _start_helper(self, mode_args, stdin):
        args = list(mode_args) + ([self.expected_image] if self.expected_image else [])
        self.process = subprocess.Popen(
            self.helper_command + args, stdin=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=helper_env(self.prefix), close_fds=True,
            start_new_session=True, preexec_fn=no_core_dumps, cwd="/")

    def _stop_helper(self):
        process = self.process
        if process is not None and self.cancelled:
            # Kill before closing stdin: EOF after credential bytes = submission.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if process is not None:
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(process.pid, sig)
                    except ProcessLookupError:
                        break
                    try:
                        process.wait(timeout=5)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            self.process = None
        if self.pidfd is not None:
            os.close(self.pidfd)
            self.pidfd = None

    def _confirm_dialog(self):
        try:
            self._start_helper(["--commercial-handshake"], subprocess.PIPE)
        except OSError:
            return "FAILED"
        try:
            line, self.remainder = read_line(self.process.stdout.fileno(),
                                             time.monotonic() + self.ready_timeout, b"",
                                             watch=self.pidfd)
        except ProtocolError as error:
            return "APP_EXITED" if error.args == ("APP_EXITED",) else "FAILED"
        category = FIRST_TOKENS.get(line, "FAILED")
        if category == READY and self.remainder:
            return "FAILED"
        return category

    def _open_credential(self):
        """Called only by _release_input, i.e. only after the durable claim."""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC
        return os.open(self.credential, flags)

    def _release_input(self):
        """Guard callback after the durable claim: re-verify, stream bounded bytes, EOF."""
        self.claimed = True
        if not self._app_alive():
            return "APP_EXITED"
        if not self._lock_owned():
            self.outcome_override = "REGISTRATION_SESSION_LOCK_NOT_OWNED"
            return "FAILED"
        token = self.provenance.check_config(self.state, self.config_root)
        if token:
            self.outcome_override = token
            return "FAILED"
        try:
            self.dumpable_guard()       # best-effort default; never a gate (decision 0001)
        except Exception:
            pass
        buffer = bytearray(MAX_CREDENTIAL + 1)
        view = memoryview(buffer)
        length = 0
        send = False
        fd = None
        try:
            try:
                fd = self._open_credential()
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or
                        (info.st_dev, info.st_ino) != self.credential_identity):
                    self.outcome_override = "REGISTRATION_CREDENTIAL_CHANGED"
                else:
                    while length <= MAX_CREDENTIAL:
                        n = os.readv(fd, [view[length:]])
                        if n == 0:
                            break
                        length += n
                    if length > MAX_CREDENTIAL:
                        self.outcome_override = "REGISTRATION_CREDENTIAL_OVERSIZE"
                    else:
                        send = True
            except OSError:
                self.outcome_override = "REGISTRATION_CREDENTIAL_SOURCE_REJECTED"
            finally:
                if fd is not None:
                    os.close(fd)
            if send and not self._app_alive():
                send = False
                self.outcome_override = "REGISTRATION_APP_EXITED_AFTER_CLAIM"
            stdin = self.process.stdin.fileno()
            if send:
                offset = 0
                try:
                    while offset < length:
                        offset += os.write(stdin, view[offset:length])
                except OSError:
                    return "FAILED"
            self.process.stdin.close()      # EOF; without data the helper never submits
        finally:
            for i in range(len(buffer)):
                buffer[i] = 0
            view.release()
        try:
            line, _ = read_line(self.process.stdout.fileno(),
                                time.monotonic() + self.result_timeout, self.remainder)
        except ProtocolError:
            return "FAILED"
        return FINAL_TOKENS.get(line, "FAILED")

    def _with_transport_lock(self, body):
        try:
            lock = os.open(self.state / TRANSPORT_LOCK,
                           os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError:
            self._stop_helper()
            return "REGISTRATION_STATE_FAILED"
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "REGISTRATION_BUSY"
            return body()
        finally:
            self._stop_helper()
            os.close(lock)

    # --- entry points -------------------------------------------------------------------
    # --- cancellation -------------------------------------------------------------
    def _on_signal(self, signum, frame):
        if self._armed and not self.cancelled:
            self.cancelled = True
            raise Cancelled()

    def _cancellable(self, body, on_cancel):
        """Run body() with termination signals turned into one Cancelled."""
        import threading
        installed = {}
        if threading.current_thread() is threading.main_thread():
            for sig in CANCEL_SIGNALS:
                installed[sig] = signal.signal(sig, self._on_signal)
        self._armed = True
        try:
            try:
                return body()
            except Cancelled:
                self._stop_helper()          # idempotent; kills first (cancelled)
                return on_cancel()
        finally:
            self._armed = False
            for sig, previous in installed.items():
                signal.signal(sig, previous)

    def _claimed_by_us(self):
        if self.claimed:
            return True
        if self.claim_at_start is not False:
            return False                     # unknown or pre-existing claim
        try:
            return guard.blocked(self.state, self.generation)
        except guard.AttemptError:
            return True

    def _submission_cancelled(self):
        token = ("REGISTRATION_INTERRUPTED_AFTER_CLAIM" if self._claimed_by_us()
                 else "REGISTRATION_CANCELLED")
        return self._finish(token) if self.state_trusted else token

    def _probe_cancelled(self):
        if self.state_trusted:
            self._record_probe("REGISTRATION_PROBE_CANCELLED")
        return "REGISTRATION_PROBE_CANCELLED"

    def run(self):
        """Return one fixed outcome token and persist it (best effort)."""
        no_core_dumps()
        return self._cancellable(self._run, self._submission_cancelled)

    def _run(self):
        token = self._gates()
        if token in ("REGISTRATION_GENERATION_INVALID", "REGISTRATION_STATE_FAILED",
                     "REGISTRATION_STATE_NOT_PERSISTENT", "REGISTRATION_BOOT_MEDIUM_UNVERIFIED"):
            self._stop_helper()
            return token                    # cannot trust the state directory for status
        if token:
            self._stop_helper()
            return self._finish(token)
        return self._with_transport_lock(self._submit)

    def _submit(self):
        try:
            self.claim_at_start = guard.blocked(self.state, self.generation)
            if self.claim_at_start:
                return self._finish("REGISTRATION_PREVIOUS_ATTEMPT")
        except guard.AttemptError:
            return self._finish("REGISTRATION_STATE_FAILED")
        rejected = self._precheck_credential()
        if rejected:
            return self._finish(rejected)
        try:
            outcome = guard.attempt(self.state, confirm_dialog=self._confirm_dialog,
                                    release_input=self._release_input,
                                    generation=self.generation)
        except Exception:   # never surface exception text
            outcome = ("REGISTRATION_INTERRUPTED_AFTER_CLAIM" if self.claimed
                       else "REGISTRATION_STATE_FAILED")
        if outcome == "REGISTRATION_APP_EXITED":
            outcome = "REGISTRATION_APP_EXITED_AFTER_CLAIM"
        if self.outcome_override and outcome in ("REGISTRATION_REJECTED", "REGISTRATION_FAILED"):
            outcome = self.outcome_override
        return self._finish(outcome)

    def _finish(self, outcome):
        try:
            claim = guard.blocked(self.state, self.generation)
        except guard.AttemptError:
            claim = True
        lines = [outcome, "REGISTRATION_GENERATION=%d" % self.generation,
                 "REGISTRATION_CLAIM_PRESENT" if claim else "REGISTRATION_CLAIM_ABSENT"]
        if self.current_boot:
            lines.append("REGISTRATION_BOOT_ID=" + self.current_boot)
        try:
            atomic_status(self.state, STATUS_NAME, lines)
        except (OSError, ValueError):
            pass   # outcome still returned; the claim itself is the safety gate
        return outcome

    def probe(self, seconds):
        """Observe the original prompt; never reads input or window text.

        PROMPT_ABSENT while the supervised MA3 child is alive is CONSISTENT with
        acceptance, never proof. App exit or no MA3 process is inconclusive."""
        no_core_dumps()
        if type(seconds) is not int or not 1 <= seconds <= 300:
            raise ValueError("probe seconds")
        return self._cancellable(lambda: self._probe(seconds), self._probe_cancelled)

    def _probe(self, seconds):
        token = self._gates()
        if token:
            self._stop_helper()
            if token == "REGISTRATION_APP_EXITED":
                token = "REGISTRATION_PROBE_APP_EXITED"
            if token in ("REGISTRATION_SESSION_LOCK_NOT_OWNED", "REGISTRATION_PROBE_APP_EXITED"):
                self._record_probe(token)
            return token

        def body():
            result = "REGISTRATION_PROBE_FAILED"
            try:
                self._start_helper(["--probe", str(seconds)], subprocess.DEVNULL)
                line, _ = read_line(self.process.stdout.fileno(),
                                    time.monotonic() + seconds + 60, b"", watch=self.pidfd)
                if line in PROBE_TOKENS:
                    result = "REGISTRATION_" + PROBE_TOKENS[line]
                if not self._app_alive():
                    result = "REGISTRATION_PROBE_APP_EXITED"
            except ProtocolError as error:
                if error.args == ("APP_EXITED",):
                    result = "REGISTRATION_PROBE_APP_EXITED"
            except OSError:
                pass
            self._record_probe(result)
            return result
        return self._with_transport_lock(body)

    def _record_probe(self, token):
        lines = [token] + (["REGISTRATION_BOOT_ID=" + self.current_boot] if self.current_boot else [])
        try:
            atomic_status(self.state, PROBE_NAME, lines)
        except (OSError, ValueError):
            pass

def main(argv=None):
    """Production CLI: fixed paths, real provenance, no bypass options."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("action", choices=("submit", "probe", "report", "census"))
    parser.add_argument("--lock-fd", type=int)
    parser.add_argument("--app-pid", type=int)
    parser.add_argument("--generation", type=int, default=1)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--expected-image")
    parent = os.getppid()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        print("REGISTRATION_USAGE")
        return 64
    cancelled = ("REGISTRATION_CANCELLED" if args.action == "submit"
                 else "REGISTRATION_PROBE_CANCELLED")
    if args.action in ("submit", "probe") and not arm_parent_death(parent):
        print(cancelled)        # supervisor already gone: do nothing at all
        return 1
    try:
        if args.action == "report":
            for line in report(STATE):
                print(line)
            return 0
        if args.action == "census":
            facts = boot_provenance().facts(STATE, CONFIG_ROOT)
            for key in sorted(facts):
                print("REGISTRATION_CENSUS_%s=%s" % (key, facts[key]))
            return 0
        transport = Transport(STATE, CREDENTIAL, HELPER, lock_fd=args.lock_fd,
                              app_pid=args.app_pid, generation=args.generation,
                              expected_image=args.expected_image)
        token = transport.run() if args.action == "submit" else transport.probe(args.seconds)
    except Cancelled:           # signal landed outside the guarded body
        token = cancelled
    except Exception:
        token = "REGISTRATION_FAILED" if args.action == "submit" else "REGISTRATION_PROBE_FAILED"
    print(token)
    return 0 if token in ("REGISTRATION_SUBMITTED", "REGISTRATION_SUBMITTED_UNCERTAIN",
                          "REGISTRATION_PROMPT_ABSENT", "REGISTRATION_PROMPT_PRESENT") else 1

if __name__ == "__main__":
    sys.exit(main())
