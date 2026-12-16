#!/usr/bin/env python3
"""V4 supervisor preparation. No Wine launch or credential access yet.

Production uses the existing persistent USB state and verified RO config.
The context owns the existing session.lock across preparation and future
installer/MA3/helper lifecycle. V3.2 remains unchanged.
"""
from dataclasses import dataclass
import fcntl
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

def _module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

preferences = _module("fishtank_preferences_v4", "preferences-v4.py")
intent = _module("fishtank_intent_v4", "registration-intent-v4.py")
STATE = Path.home() / ".local/share/fishtank-squared"
CONFIG = Path("/run/fishtank-config")
DEPLOYMENT = Path("/run/fishtank-deployment")
CONFIG_STATUS = Path("/run/fishtank-config-status")
# Held exclusively by the FAT exporter across unmount, writable remount and the
# read-only restore (export-config-log-v4-commercial.sh). Reading configuration
# while an immediate export is in that window saw no settings: run 47082580770's
# second installed settings return lost demo consent (NO_SUBMISSION) and left MA3's
# TESTFISH prompt open. Read configuration under a shared lock instead.
EXPORT_LOCK = Path("/run/fishtank-export.lock")
EXPORT_WAIT = 90.0   # bounded: the exporter's own steps are individually time-limited

CREDENTIAL_MIN = 8   # registration-transport-v4.MIN_CREDENTIAL: shorter is a blank editor save

def credential_present(config):
    """True if license.txt looks like it holds a key. Size only: the supervisor
    never opens or reads the credential; the transport validates it."""
    try:
        info = os.lstat(Path(config) / "license.txt")
    except OSError:
        return False
    import stat
    return stat.S_ISREG(info.st_mode) and info.st_size >= CREDENTIAL_MIN

def resolve_auto(document, config, previous):
    """registration=auto: commercial with a key, demo without. Never downgrades
    an installation that has already recorded commercial intent."""
    consent, _, generation, options = document
    if credential_present(config) or (previous is not None and previous.mode == "commercial"):
        return (consent, "commercial", generation, options)
    return (consent, "demo", None, options)

class _ExportQuiet:
    """Shared flock on the exporter lock for the duration of a configuration read.
    Absent lock file (no export this boot) or an unopenable one: no wait. If the
    exporter is still active after EXPORT_WAIT, proceed and fail closed as before."""
    def __enter__(self):
        self.fd = None
        try:
            self.fd = os.open(EXPORT_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        except OSError:
            return self
        deadline = time.monotonic() + EXPORT_WAIT
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return self
                time.sleep(0.2)
            except OSError:
                return self
    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)

def _check(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None

def persistent_ready(state):
    # Existing mounted persistent state, not an ordinary directory or RAM.
    return _check("findmnt", "-rn", "-o", "FSTYPE", "--mountpoint", str(state)) == "ext4" and "rw" in (_check("findmnt", "-rn", "-o", "OPTIONS", "--mountpoint", str(state)) or "").split(",")

def config_ready(config):
    try:
        if CONFIG_STATUS.read_text().strip() != "CONFIG_SAME_USB_READONLY_MOUNT_PASS":
            return False
    except OSError:
        return False
    return "ro" in (_check("findmnt", "-rn", "-o", "OPTIONS", "--mountpoint", str(config)) or "").split(",")

def _preferred_scr(prefix, scrs):
    order = {"windows/syswow64": 0, "windows/system32": 1}
    return min(scrs, key=lambda p: (order.get(p.parent.relative_to(prefix).as_posix().lower(), 2), str(p)))

def installation(state):
    prefix = state / "prefix/drive_c"
    try:
        if not prefix.is_dir() or (state / "wine-prepared.txt").read_text().strip() != "FISHTANK_WINE_PREPARED_V1":
            raise ValueError("SESSION_WINE_NOT_PREPARED")
        scrs = [p for p in prefix.rglob("*") if p.name.lower() == "marineaquarium3.scr" and p.is_file()]
        transaction = state / "install-transaction.txt"
        if not transaction.exists() and not scrs:
            return "FRESH", None
        # The pinned installer writes identical-size copies to both
        # windows/system32 and windows/syswow64 under Wine (run 45887576899).
        # Require every copy non-empty; launch the 32-bit system copy first.
        if transaction.is_file() and transaction.read_text().strip() == "COMPLETE" and scrs and all(p.stat().st_size > 0 for p in scrs):
            return "INSTALLED", _preferred_scr(prefix, scrs)
    except OSError:
        raise ValueError("SESSION_INSTALL_STATE_UNAVAILABLE") from None
    raise ValueError("SESSION_PARTIAL_INSTALL")

@dataclass(frozen=True)
class Preparation:
    stage: str
    scr: Path | None
    config_status: str
    consent: bool
    options: dict | None
    decision: object
    ignored: tuple = ()     # preference names skipped as invalid (never values)

class Session:
    def __init__(self, state=STATE, config=CONFIG, *, verify_state=persistent_ready, verify_config=config_ready):
        # Dependency injection is for local synthetic tests; no CLI bypass.
        self.state = Path(state)
        self.config = Path(config)
        self.verify_state = verify_state
        self.verify_config = verify_config
        self.lock_fd = None

    def __enter__(self):
        if not self.verify_state(self.state):
            raise ValueError("SESSION_STATE_NOT_PERSISTENT")
        try:
            self.lock_fd = os.open(self.state / "session.lock", os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.__exit__(None, None, None)
            raise ValueError("SESSION_LOCK_UNAVAILABLE") from None
        return self

    def __exit__(self, *_):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    def prepare(self, *, native_setup=False):
        if self.lock_fd is None:
            raise ValueError("SESSION_LOCK_REQUIRED")
        stage, scr = installation(self.state)
        document = None
        ignored = ()
        config_status = "CONFIG_UNAVAILABLE"
        with _ExportQuiet():
            if self.verify_config(self.config):
                try:
                    directory = DEPLOYMENT if self.config == CONFIG and DEPLOYMENT.is_dir() else self.config
                    with (directory / "settings.ini").open("rb") as stream:
                        document = preferences.parse_document(stream.read(4097))
                    ignored = tuple(getattr(preferences.parse_document, "ignored", ()))
                    if document[1] == "auto":
                        document = resolve_auto(document, self.config, intent.load_intent(self.state))
                    config_status = "CONFIG_VALID"
                except FileNotFoundError:
                    config_status = "CONFIG_MISSING"
                except (OSError, ValueError):
                    config_status = "CONFIG_INVALID"
            # Missing/invalid configuration on an existing commercial install
            # can launch native MA3, but never submit or apply new preferences.
            # Fresh installs still require explicit EULA consent before installer.
            consent = document is not None and document[0] is True
            if stage == "FRESH" and not consent and not (native_setup and document is not None):
                raise ValueError("SESSION_INSTALL_CONSENT_REQUIRED")
            if native_setup and stage == "INSTALLED" and document is not None:
                try:
                    with (self.state / "native-installer-completed.txt").open("rb") as marker:
                        accepted = marker.read(11) == b"COMPLETED\n"
                except FileNotFoundError:
                    accepted = False
                if (not accepted and not consent and directory == DEPLOYMENT and document[1] == "demo"
                        and intent.load_intent(self.state) == intent.Intent("demo")):
                    # Pre-marker releases required explicit consent before installing.
                    # Only resume an existing demo when its verified installed FAT
                    # still carries that affirmative configuration.
                    try:
                        with (self.config / "settings.ini").open("rb") as previous:
                            consent_before, mode_before, _, _ = preferences.parse_document(previous.read(4097))
                        accepted = consent_before and mode_before == "demo"
                    except (OSError, ValueError):
                        accepted = False
                if accepted:
                    document = (True, *document[1:])
                    consent = True
        decision = intent.prepare_intent(self.state, document, fresh=(stage == "FRESH"))
        options = document[3] if document is not None else None
        if Path(__file__).with_name("appliance-settings-v4.py").is_file():
            try:
                local = _module("fishtank_appliance_settings_v4", "appliance-settings-v4.py").load(self.state)
                if local:
                    options = {**(options or {}), **local}
            except (OSError, ValueError):
                ignored = (*ignored, "local-appliance-settings")
        return Preparation(stage, scr, config_status, consent, options, decision, ignored)
