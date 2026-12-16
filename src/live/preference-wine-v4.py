#!/usr/bin/env python3
"""Typed Win32 bridge. Caller owns prepared-prefix checks and MA3 exclusion.
Only ordinary preferences traverse argv/stdout; never forward subprocess output.
"""
import os
from pathlib import Path
import subprocess
import stat
import tempfile

DWORDS = frozenset(("MouseExit", "AutoPan", "StartWindowed", "AlwaysOnTop",
    "Vsync", "LimitFrameRate", "BubbleSound", "Music", "ShowCrystal",
    "EtchedDigiClock", "CurrentFishSet", "NumFishSets"))
SIZES = {**dict.fromkeys(DWORDS, 4), "BubbleColumn": 4, "FishSetList": 260}
PLAYLIST = "MA3Logolist.lst"
MAX_PLAYLIST = 65536
READONLY = frozenset(("CurrentFishSet", "NumFishSets"))

class RegistryError(Exception):
    pass

class WineRegistry:
    def __init__(self, prefix, helper, *, playlist_dir=None):
        self.prefix = Path(prefix).resolve(strict=True)
        self.helper = Path(helper).resolve(strict=True)
        if not (self.prefix / "drive_c" / "windows" / "syswow64").is_dir():
            raise RegistryError("PREF_PREFIX_UNPREPARED")
        self.playlist_dir = Path(playlist_dir) if playlist_dir is not None else None

    def flush(self):
        """Close the stopped application's dedicated Wine server, then sync.
        Caller must hold the appliance session lock and MA3 must be stopped.
        RegFlushKey is called by the bridge for every write/delete. Use the
        already qualified prefix-scoped kill/wait sequence, not -p1 (which
        was unqualified and may fail if a persistent server already exists).
        Never read or emit registry file contents.
        """
        env = dict(os.environ, WINEPREFIX=str(self.prefix), WINEDEBUG="-all")
        stage = "STOP"
        try:
            result = subprocess.run(("wineserver", "-k"), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30)
            if result.returncode not in (0, 1):
                raise ValueError()
            stage = "WAIT"
            subprocess.run(("wineserver", "-w"), env=env, check=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30)
            stage = "FILE_OPEN"
            fd = os.open(self.prefix / "user.reg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                stage = "FILE_TYPE"
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    raise ValueError()
                stage = "FILE_SYNC"
                os.fsync(fd)
            finally:
                os.close(fd)
            stage = "DIR_SYNC"
            self._sync_parent(self.prefix)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise RegistryError("PREF_WINE_FLUSH_" + stage + "_FAILED") from None

    def _call(self, action, name, payload=None):
        if name not in SIZES or (action != "read" and name in READONLY):
            raise RegistryError("PREF_FIELD_REJECTED")
        env = dict(os.environ, WINEPREFIX=str(self.prefix), WINEDEBUG="-all",
                   WINEDLLOVERRIDES="mscoree,mshtml=")
        args = ["wine", str(self.helper), action, name]
        if payload is not None:
            args.append(payload.hex())
        try:
            result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            raise RegistryError("PREF_BRIDGE_FAILED") from None
        if action == "read" and result.returncode == 3 and not result.stdout:
            return None
        if result.returncode != 0:
            raise RegistryError("PREF_BRIDGE_FAILED")
        if action != "read":
            if result.stdout:
                raise RegistryError("PREF_BRIDGE_PROTOCOL")
            return None
        try:
            raw = result.stdout.rstrip(b"\r\n")
            data = bytes.fromhex(raw.decode("ascii"))
            if len(data) != SIZES[name] or data.hex().encode() != raw:
                raise ValueError()
        except (ValueError, UnicodeError):
            raise RegistryError("PREF_BRIDGE_PROTOCOL") from None
        return ("dword", int.from_bytes(data, "little")) if name in DWORDS else ("binary", data)

    def _playlist_parent(self):
        if self.playlist_dir is None:
            raise RegistryError("PREF_PLAYLIST_UNAVAILABLE")
        # Caller derives this exact APPDATA location, not from a config option.
        try:
            p = self.playlist_dir.absolute()
            parts = p.relative_to(self.prefix / "drive_c" / "users").parts
            if (len(parts) != 4 or parts[1:] != ("AppData", "Roaming", "Marine Aquarium 3")
                    or p.resolve(strict=True) != p or not p.is_dir()):
                raise ValueError()
        except (OSError, ValueError):
            raise RegistryError("PREF_PLAYLIST_PATH") from None
        return p

    def _read_playlist(self):
        try:
            parent = self._playlist_parent()
            try:
                fd = os.open(parent / PLAYLIST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_PLAYLIST:
                    raise ValueError()
                data = stream.read(MAX_PLAYLIST + 1)
                if len(data) > MAX_PLAYLIST:
                    raise ValueError()
            return ("file", data)
        except (OSError, ValueError):
            raise RegistryError("PREF_PLAYLIST_READ") from None

    def _sync_parent(self, parent):
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write_playlist(self, value):
        if (not isinstance(value, tuple) or len(value) != 2 or value[0] != "file"
            or type(value[1]) is not bytes or len(value[1]) > MAX_PLAYLIST):
            raise RegistryError("PREF_PLAYLIST_TYPE")
        parent = self._playlist_parent()
        tmp = None
        try:
            # Refuse nonregular or oversized existing objects before replacement.
            self._read_playlist()
            with tempfile.NamedTemporaryFile(dir=parent, prefix=".fishtank-", delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(value[1])
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, parent / PLAYLIST)
            self._sync_parent(parent)
        except (OSError, ValueError):
            raise RegistryError("PREF_PLAYLIST_WRITE") from None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def read(self, name):
        if name == PLAYLIST:
            return self._read_playlist()
        return self._call("read", name)

    def write(self, name, value):
        if name == PLAYLIST:
            return self._write_playlist(value)
        if name not in SIZES or not isinstance(value, tuple) or len(value) != 2:
            raise RegistryError("PREF_FIELD_REJECTED")
        kind, raw = value
        if name in DWORDS and kind == "dword" and type(raw) is int and 0 <= raw <= 0xffffffff:
            data = raw.to_bytes(4, "little")
        elif name not in DWORDS and kind == "binary" and type(raw) is bytes and len(raw) == SIZES[name]:
            data = raw
        else:
            raise RegistryError("PREF_TYPE_REJECTED")
        self._call("write", name, data)

    def delete(self, name):
        if name == PLAYLIST:
            parent = self._playlist_parent()
            if self._read_playlist() is not None:
                try:
                    (parent / PLAYLIST).unlink()
                    self._sync_parent(parent)
                except OSError:
                    raise RegistryError("PREF_PLAYLIST_DELETE") from None
            return
        self._call("delete", name)
