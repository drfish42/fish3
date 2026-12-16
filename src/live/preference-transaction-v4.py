#!/usr/bin/env python3
"""Scoped preference transaction contract. Backend must run with MA3 stopped.

The injected backend reads/writes only exact
allowlisted names, returns typed immutable values or None (absent), and
raises on errors. Never dump registry data or exception payloads.
"""
DWORD_NAMES = frozenset({
    "MouseExit", "AutoPan", "StartWindowed", "AlwaysOnTop", "Vsync",
    "LimitFrameRate", "BubbleSound", "Music", "ShowCrystal", "EtchedDigiClock",
})
BINARY_NAMES = frozenset({"BubbleColumn"})
ALL_NAMES = DWORD_NAMES | BINARY_NAMES | {"FishSetList", "MA3Logolist.lst"}
READ_ONLY = frozenset({"CurrentFishSet", "NumFishSets"})
CLOCK_PLAYLIST = b"DIGITALCLOCK, 10\r\n"
MAX_PLAYLIST = 65536

class TransactionError(Exception):
    pass

class CommitUncertain(TransactionError):
    """Atomic replacement occurred but durability could not be confirmed."""

MAX_FISH_COUNT = 99

def fish_shape_ok(counts, total, random):
    """A consistent single fish set: every per-species count is a real count
    (0..MAX; the demo marks unavailable species with -1, i.e. 0xFFFFFFFF, which is
    rejected), and total = sum(counts) + random. Evidence: the owner's Windows
    random16 (0x28, 16/16) and one_each (1x28, 28/0) samples, and the registered
    default written by MA3 on the t520 (1x14 + 0x14, 14/0; owner log 2026-11-28)."""
    return (all(0 <= c <= MAX_FISH_COUNT for c in counts) and 0 <= random <= MAX_FISH_COUNT
            and total == sum(counts) + random)

def fish_preset(before, current, count, profile):
    """Modify only the counts (52..163) and total/random (252..259) of a single,
    consistent native fish set; every other byte is preserved. Reject anything else
    (several sets, another active set, unavailable species, inconsistent totals)."""
    if current != ("dword", 0) or count != ("dword", 1):
        raise TransactionError("PREF_FISH_LAYOUT")
    if (not isinstance(before, tuple) or len(before) != 2 or
        before[0] != "binary" or type(before[1]) is not bytes or len(before[1]) != 260):
        raise TransactionError("PREF_FISH_LAYOUT")
    raw = before[1]
    counts = tuple(int.from_bytes(raw[i:i+4], "little") for i in range(52, 164, 4))
    total = int.from_bytes(raw[252:256], "little")
    random = int.from_bytes(raw[256:260], "little")
    if not fish_shape_ok(counts, total, random):
        raise TransactionError("PREF_FISH_LAYOUT")
    if profile not in ("random16", "one_each"):
        raise TransactionError("PREF_UNSUPPORTED")
    each, total, random = (0, 16, 16) if profile == "random16" else (1, 28, 0)
    out = bytearray(raw)
    out[52:164] = each.to_bytes(4, "little") * 28
    out[252:260] = total.to_bytes(4, "little") + random.to_bytes(4, "little")
    return ("binary", bytes(out))

def validated(ops):
    result = {}
    for kind, name, value in ops:
        if name in result:
            raise TransactionError("PREF_DUPLICATE")
        if kind == "dword" and name in DWORD_NAMES - {"EtchedDigiClock", "ShowCrystal"}:
            if type(value) is not int or value not in (0, 1):
                raise TransactionError("PREF_VALUE")
            result[name] = ("dword", value)
        elif kind == "binary_le32" and name in BINARY_NAMES:
            if type(value) is not int or value not in (0, 1):
                raise TransactionError("PREF_VALUE")
            result[name] = ("binary", value.to_bytes(4, "little"))
        elif kind == "crystal_profile" and name == "ShowCrystal" and value in ("hidden", "shown"):
            result[name] = ("dword", int(value == "shown"))
        elif kind == "fish_profile" and name == "FishSetList" and value in ("random16", "one_each"):
            result[name] = ("fish_profile", value)
        elif kind == "crystal_profile" and name == "ShowCrystal" and value == "digital_clock":
            if "EtchedDigiClock" in result or "MA3Logolist.lst" in result:
                raise TransactionError("PREF_DUPLICATE")
            result[name] = ("dword", 1)
            result["EtchedDigiClock"] = ("dword", 1)
            result["MA3Logolist.lst"] = ("file", CLOCK_PLAYLIST)
        else:
            raise TransactionError("PREF_UNSUPPORTED")
    return result

def apply(backend, ops, snapshot, commit_snapshot, *, journal=None, flush=None):
    """Read all affected names, mutate, verify, then commit snapshot.

    commit_snapshot must be atomic: on error the old snapshot remains intact.
    Backend must enforce single writer and no active MA3. Optional journal and
    flush hooks permit durable recovery; absent those, rollback is in-process.
    CommitUncertain requires stopping without guessing which state persisted.
    """
    if journal is not None and (not callable(flush) or commit_snapshot != journal.commit):
        raise TransactionError("PREF_JOURNAL_CONTRACT")
    if journal is not None and journal.pending:
        raise TransactionError("PREF_PENDING")
    desired = validated(ops)
    if not desired:
        # Caller invokes only when semantic snapshot needs committing.
        try:
            commit_snapshot(snapshot)
        except CommitUncertain:
            raise TransactionError("PREF_COMMIT_UNCERTAIN") from None
        except Exception:
            raise TransactionError("PREF_SNAPSHOT_FAILED") from None
        return "PREF_NO_WRITES"
    try:
        before = {name: backend.read(name) for name in desired}
        # Refuse unfamiliar existing types/lengths rather than losing data.
        for name, value in before.items():
            if value is None:
                continue
            if not isinstance(value, tuple) or len(value) != 2:
                raise ValueError()
            kind, raw = value
            if name in DWORD_NAMES:
                if kind != "dword" or type(raw) is not int or not 0 <= raw <= 0xffffffff:
                    raise ValueError()
            elif name == "FishSetList":
                if kind != "binary" or type(raw) is not bytes or len(raw) != 260:
                    raise ValueError()
            elif name == "MA3Logolist.lst":
                if kind != "file" or type(raw) is not bytes or len(raw) > MAX_PLAYLIST:
                    raise ValueError()
            elif kind != "binary" or type(raw) is not bytes or len(raw) != 4:
                raise ValueError()
        if "FishSetList" in desired:
            desired["FishSetList"] = fish_preset(before["FishSetList"],
                backend.read("CurrentFishSet"), backend.read("NumFishSets"),
                desired["FishSetList"][1])
    except TransactionError:
        raise
    except Exception:
        raise TransactionError("PREF_READ_FAILED") from None
    if journal is not None:
        try:
            journal.begin(before, desired, snapshot)
        except Exception:
            raise TransactionError("PREF_JOURNAL_FAILED") from None
    attempted = []
    try:
        for name, value in desired.items():
            if before[name] == value:
                continue
            attempted.append(name)
            backend.write(name, value)
        for name, value in desired.items():
            if backend.read(name) != value:
                raise ValueError()
        if flush is not None:
            flush()
        commit_snapshot(snapshot)
    except CommitUncertain:
        # The state file may already describe the new committed values. Do not
        # undo them on an ambiguous fsync; stop and inspect on next boot.
        raise TransactionError("PREF_COMMIT_UNCERTAIN") from None
    except Exception:
        failed = False
        for name in reversed(attempted):
            try:
                if before[name] is None:
                    backend.delete(name)
                else:
                    backend.write(name, before[name])
                if backend.read(name) != before[name]:
                    failed = True
            except Exception:
                failed = True
        if not failed:
            try:
                if flush is not None:
                    flush()
                if journal is not None:
                    journal.abort()
            except Exception:
                failed = True
        raise TransactionError("PREF_ROLLBACK_FAILED" if failed else "PREF_ROLLED_BACK") from None
    return "PREF_APPLIED"

# A single atomically replaced record stores the previous semantic snapshot and
# optional pending rollback state. No registration data or registry dumps.
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile

BOOL_OPTIONS = frozenset(("mouse_exit", "auto_pan", "windowed", "always_on_top",
    "vsync", "limit_frame_rate", "bubbles", "bubble_sound", "music"))
MAX_STATE = 300000

def _snapshot_ok(value):
    if value is None:
        return True
    if type(value) is not dict:
        return False
    return all((key in BOOL_OPTIONS and type(v) is bool)
        or (key == "fish" and v in ("random16", "one_each"))
        or (key == "crystal" and v in ("hidden", "shown", "digital_clock"))
        for key, v in value.items())

def _encode_values(values):
    result = {}
    for name, value in values.items():
        if value is None:
            result[name] = None
        else:
            kind, raw = value
            result[name] = [kind, raw if kind == "dword" else raw.hex()]
    _decode_values(result)
    return result

def _decode_values(values):
    if type(values) is not dict or not values or set(values) - ALL_NAMES:
        raise ValueError()
    result = {}
    for name, value in values.items():
        if value is None:
            result[name] = None
            continue
        if type(value) is not list or len(value) != 2:
            raise ValueError()
        kind, raw = value
        if name in DWORD_NAMES:
            if kind != "dword" or type(raw) is not int or not 0 <= raw <= 0xffffffff:
                raise ValueError()
        else:
            if type(raw) is not str or len(raw) > 2*MAX_PLAYLIST:
                raise ValueError()
            decoded = bytes.fromhex(raw)
            if decoded.hex() != raw:
                raise ValueError()
            if name == "MA3Logolist.lst":
                if kind != "file":
                    raise ValueError()
            elif kind != "binary" or len(decoded) != (260 if name == "FishSetList" else 4):
                raise ValueError()
            raw = decoded
        result[name] = (kind, raw)
    return result

def _validate_state(state):
    if (type(state) is not dict or set(state) != {"version", "snapshot", "pending"}
        or type(state["version"]) is not int or state["version"] != 1
        or not _snapshot_ok(state["snapshot"])):
        raise ValueError()
    pending = state["pending"]
    if pending is not None:
        if (type(pending) is not dict or set(pending) != {"before", "desired", "snapshot"}
            or pending["snapshot"] is None or not _snapshot_ok(pending["snapshot"])):
            raise ValueError()
        before, desired = _decode_values(pending["before"]), _decode_values(pending["desired"])
        if set(before) != set(desired) or any(v is None for v in desired.values()):
            raise ValueError()

def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result

class StateStore:
    """Caller must hold this context from recovery/planning until commit.

    A pending record means MA3 must not launch until rollback succeeds.
    Initial=None is reserved for genuinely fresh provisioning; {} for upgrade.
    The record lives on local persistent ext4, never on the diagnostic FAT.
    """
    def __init__(self, directory, initial):
        self.directory = Path(directory)
        self.path = self.directory / "preferences-v4.json"
        self.lock_path = self.directory / "preferences-v4.lock"
        self.initial = initial
        self.state = None
        self.lock_fd = None

    def __enter__(self):
        try:
            if not _snapshot_ok(self.initial) or self.directory.resolve(strict=True) != self.directory.absolute():
                raise ValueError()
            self.lock_fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            info = os.fstat(self.lock_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise ValueError()
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                self.state = {"version": 1, "snapshot": self.initial, "pending": None}
            else:
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                        info.st_uid != os.getuid() or info.st_mode & 0o077):
                        raise ValueError()
                    raw = stream.read(MAX_STATE + 1)
                if len(raw) > MAX_STATE:
                    raise ValueError()
                self.state = json.loads(raw, object_pairs_hook=_unique_object)
            _validate_state(self.state)
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise TransactionError("PREF_STATE_UNAVAILABLE") from None

    def __exit__(self, *_):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None
        self.state = None

    @property
    def snapshot(self):
        return self.state["snapshot"]

    @property
    def pending(self):
        return self.state["pending"] is not None

    def _save(self, state):
        if self.lock_fd is None:
            raise TransactionError("PREF_STATE_UNLOCKED")
        tmp = None
        replaced = False
        try:
            _validate_state(state)
            raw = json.dumps(state, separators=(",", ":"), sort_keys=True).encode("ascii")
            if len(raw) > MAX_STATE:
                raise ValueError()
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".preferences-v4-", delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
            replaced = True
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            self.state = state
        except Exception:
            if replaced:
                raise CommitUncertain("PREF_STATE_DURABILITY_UNKNOWN") from None
            raise TransactionError("PREF_STATE_WRITE_FAILED") from None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def begin(self, before, desired, snapshot):
        if self.pending:
            raise TransactionError("PREF_PENDING")
        self._save({"version": 1, "snapshot": self.snapshot,
            "pending": {"before": _encode_values(before), "desired": _encode_values(desired),
                        "snapshot": snapshot}})

    def commit(self, snapshot):
        if snapshot is None or (self.pending and self.state["pending"]["snapshot"] != snapshot):
            raise TransactionError("PREF_SNAPSHOT_MISMATCH")
        self._save({"version": 1, "snapshot": snapshot, "pending": None})

    def abort(self):
        if not self.pending:
            raise TransactionError("PREF_NO_PENDING")
        self._save({"version": 1, "snapshot": self.snapshot, "pending": None})

    def recover(self, backend, flush):
        if not self.pending:
            return "PREF_RECOVERY_NOT_NEEDED"
        try:
            pending = self.state["pending"]
            before, desired = _decode_values(pending["before"]), _decode_values(pending["desired"])
            current = {name: backend.read(name) for name in before}
            # Do not overwrite unrelated edits or an unrecognized corrupted value.
            if any(current[n] not in (before[n], desired[n]) for n in before):
                raise ValueError()
            for name in reversed(tuple(before)):
                if current[name] == before[name]:
                    continue
                if before[name] is None:
                    backend.delete(name)
                else:
                    backend.write(name, before[name])
            if any(backend.read(n) != v for n, v in before.items()):
                raise ValueError()
            flush()
            self.abort()
        except Exception:
            raise TransactionError("PREF_RECOVERY_FAILED") from None
        return "PREF_RECOVERED"
