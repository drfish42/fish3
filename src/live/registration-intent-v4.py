"""Pure supervisor policy; no credential access or registration transport.

Caller must load verified persistent state under session lock and durably
commit returned intent BEFORE launching any registration helper. Missing
state on an established installation is not equivalent to a fresh install.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class Intent:
    mode: str
    generation: int = 0

@dataclass(frozen=True)
class Decision:
    intent: Intent
    action: str

def decide(previous, document, *, fresh=False):
    if previous is None:
        if not fresh:
            raise ValueError("INTENT_STATE_MISSING")
        previous = Intent("demo")
    if (previous.mode not in ("demo", "commercial") or
        type(previous.generation) is not int or
        (previous.mode == "demo" and previous.generation != 0) or
        (previous.mode == "commercial" and not 1 <= previous.generation <= 99)):
        raise ValueError("INTENT_STATE_INVALID")
    if document is None:
        return Decision(previous, "NATIVE_ONLY" if previous.mode == "commercial" else "NO_SUBMISSION")
    consent, mode, generation, _ = document
    if mode not in (None, "demo", "commercial"):
        raise ValueError("INTENT_MODE_INVALID")
    if generation is not None and (type(generation) is not int or not 1 <= generation <= 99):
        raise ValueError("INTENT_GENERATION_INVALID")
    if previous.mode == "commercial" and mode == "demo":
        return Decision(previous, "DOWNGRADE_REFUSED")
    commercial = previous.mode == "commercial" or mode == "commercial"
    if not commercial:
        if generation is not None:
            raise ValueError("INTENT_GENERATION_WITHOUT_COMMERCIAL")
        return Decision(previous, "DEMO_ALLOWED" if consent is True else "NO_SUBMISSION")
    target = generation if generation is not None else max(1, previous.generation)
    if target < previous.generation:
        return Decision(previous, "GENERATION_REGRESSION")
    # Record commercial intent even when consent is absent, preventing fallback.
    # Do not advance an existing generation without explicit consent.
    if consent is not True:
        return Decision(Intent("commercial", max(1, previous.generation)), "NATIVE_ONLY")
    return Decision(Intent("commercial", target), "COMMERCIAL_PROBE")

# Store only the mode and generation, not a key or registry value.
# Caller holds the existing session lock and has verified persistent storage.
import os
from pathlib import Path
import re
import tempfile

INTENT_FILE = "registration-intent-v4.txt"

def load_intent(directory):
    try:
        with (Path(directory) / INTENT_FILE).open("rb") as stream:
            raw = stream.read(65)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("INTENT_STATE_READ_FAILED") from None
    if raw == b"demo 0\n":
        return Intent("demo")
    match = re.fullmatch(rb"commercial ([1-9][0-9]?)\n", raw)
    if match:
        return Intent("commercial", int(match[1]))
    raise ValueError("INTENT_STATE_INVALID")

def prepare_intent(directory, document, *, fresh=False):
    """Make policy durable before returning a launch/submission decision.

    Fresh must be established by the supervisor, never inferred from a
    missing intent file. Call once while holding the existing session lock.
    A failed write/fsync returns no action; next boot rereads disk.
    """
    directory = Path(directory)
    previous = load_intent(directory)
    decision = decide(previous, document, fresh=fresh)
    if previous == decision.intent:
        return decision
    raw = f"{decision.intent.mode} {decision.intent.generation}\n".encode("ascii")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".intent-v4-", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, directory / INTENT_FILE)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        raise ValueError("INTENT_STATE_WRITE_FAILED") from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return decision
