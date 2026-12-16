#!/usr/bin/env python3
"""Local-only commercial registration attempt guard; no key input or hashes.

Caller must hold the existing appliance session lock for the entire launch /
registration sequence. The native helper must first confirm its exact dialog
and block before reading stdin. The durable claim precedes releasing that gate.
A claim is evidence of a possible attempt, NEVER of successful registration.

Generations (Claude, 2026-11-26): a claim is never cleared automatically. The
owner may deliberately authorize ONE further attempt by raising an explicit
generation number in the provisioning settings on a PC (proposed settings.ini
key ``registration_attempt``; schema owned jointly with the preference parser).
Generation 1 uses the original claim name for compatibility. Any claim for the
requested generation or a later one, or any unrecognised object with the claim
prefix, blocks the attempt (fail closed; lowering the number never re-enables).
"""
import os
from pathlib import Path
import re

NAME = "registration-attempt-v4"
TOKEN = b"COMMERCIAL_ATTEMPT_RESERVED_V1\n"
MAX_GENERATION = 99
_GENERATION_NAME = re.compile(re.escape(NAME) + r"\.g([2-9]|[1-9][0-9])")

class AttemptError(Exception):
    pass

def _check_generation(generation):
    if type(generation) is not int or not 1 <= generation <= MAX_GENERATION:
        raise AttemptError("REGISTRATION_GENERATION_INVALID")

def claim_name(generation=1):
    _check_generation(generation)
    return NAME if generation == 1 else "%s.g%d" % (NAME, generation)

def blocked(state, generation=1):
    """True if a claim for this or a later generation (or anything unparseable
    that starts with the claim prefix) exists. Unreadable state also blocks."""
    _check_generation(generation)
    try:
        names = os.listdir(state)
    except OSError:
        raise AttemptError("REGISTRATION_STATE_FAILED") from None
    for name in names:
        if not name.startswith(NAME):
            continue
        if name == NAME:
            found = 1
        else:
            match = _GENERATION_NAME.fullmatch(name)
            if not match:
                return True
            found = int(match.group(1))
        if found >= generation:
            return True
    return False

def reserve(state, generation=1):
    """True only for the first durable claim; any existing object blocks retry.

    Exclusive creation avoids check/create races. If any operation after create
    fails, leave the object in place: a partial claim is also a stop condition.
    A crash before the claim is durable cannot have released the input gate.
    """
    name = claim_name(generation)
    directory = Path(state)
    fd = None
    claim = None
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(fd)
        if info.st_uid != os.getuid():
            raise AttemptError("REGISTRATION_STATE_OWNER")
        try:
            claim = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                            os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=fd)
        except FileExistsError:
            return False
        if os.write(claim, TOKEN) != len(TOKEN):
            raise AttemptError("REGISTRATION_STATE_WRITE")
        os.fsync(claim)
        os.fsync(fd)
        return True
    except OSError:
        raise AttemptError("REGISTRATION_STATE_FAILED") from None
    finally:
        if claim is not None:
            os.close(claim)
        if fd is not None:
            os.close(fd)

def attempt(state, *, confirm_dialog, release_input, generation=1):
    """Callbacks return fixed categories; never return credential material.

    No dialog is not proof of acceptance. release_input is called at most once
    and only after the durable local claim. Never clear the claim automatically.
    """
    if blocked(state, generation):
        return "REGISTRATION_PREVIOUS_ATTEMPT"
    category = confirm_dialog()
    if category not in ("READY", "ABSENT", "AMBIGUOUS", "FAILED", "BLOCKED_BY_OTHER",
                        "APP_NOT_RUNNING", "APP_EXITED"):
        raise AttemptError("REGISTRATION_DIALOG_PROTOCOL")
    if category != "READY":
        return "REGISTRATION_DIALOG_" + category
    # Re-check after the (possibly long) dialog wait, then claim exclusively.
    if blocked(state, generation) or not reserve(state, generation):
        return "REGISTRATION_PREVIOUS_ATTEMPT"
    result = release_input()
    if result not in ("SUBMITTED", "SUBMITTED_UNCERTAIN", "REJECTED", "CHANGED", "FAILED",
                      "APP_EXITED"):
        raise AttemptError("REGISTRATION_RESULT_PROTOCOL")
    return "REGISTRATION_" + result
