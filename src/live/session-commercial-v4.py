#!/usr/bin/env python3
"""Separate V4 commercial-capable entry, not installed in the demo preview.

The existing Session context owns the lock through this callback. Only
Claude's transport can open the removable credential, and only for explicit
COMMERCIAL_PROBE. No key passes through this supervisor. No demo fallback.
"""
import importlib.util
from pathlib import Path
import subprocess
import sys
import time
import os

LIB = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fishtank_lifecycle_v4", LIB / "session-lifecycle-v4.py")
life = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = life
spec.loader.exec_module(life)

def command(session, prepared, pid, action):
    if session.lock_fd is None or prepared.decision.intent.mode != "commercial":
        raise ValueError("V4_COMMERCIAL_SESSION_REQUIRED")
    if action not in ("submit", "probe"):
        raise ValueError("V4_COMMERCIAL_ACTION_INVALID")
    if action == "submit" and prepared.decision.action != "COMMERCIAL_PROBE":
        raise ValueError("V4_COMMERCIAL_CONSENT_REQUIRED")
    generation = prepared.decision.intent.generation
    args = [sys.executable, "-I", str(LIB / "registration-transport-v4.py"), action,
            "--lock-fd", str(session.lock_fd), "--app-pid", str(pid),
            "--generation", str(generation)]
    if action == "probe":
        args += ["--seconds", "30"]
    return args

def launch_transport(session, prepared, app, action, env):
    """Bounded transport; terminate and join before any app cleanup/unlock.

    Transport handles its own Wine-helper cancellation; stdout and stderr
    are intentionally discarded. Its fixed-token persistent report is the
    registration evidence, not a zero exit code as proof of acceptance.
    """
    if app.poll() is not None:
        return False
    helper = None
    try:
        helper = subprocess.Popen(command(session, prepared, app.pid, action),
            env=env, pass_fds=(session.lock_fd,), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        deadline = time.monotonic() + (330 if action == "submit" else 105)
        while helper.poll() is None and app.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
        return helper.poll() == 0 and app.poll() is None
    finally:
        # Transport's SIGTERM handler reaps its own Wine helper. Give it time
        # to finish cancellation before the supervisor stops the application.
        if helper is not None and helper.poll() is None:
            try:
                os.killpg(helper.pid, 15)
                helper.wait(timeout=25)
            except subprocess.TimeoutExpired:
                life.stop(helper)
            except ProcessLookupError:
                helper.wait()

def prompt_absent_this_boot(state, boot_id_path="/proc/sys/kernel/random/boot_id"):
    """True only if THIS boot's probe saw MA3 running with no registration prompt.

    Gate for the native fish-list exit: never send Escape while the original
    registration dialog (or any stale/unknown state) might be on screen."""
    try:
        lines = (state / "registration-probe-v4.txt").read_text(encoding="ascii").split()
        current = Path(boot_id_path).read_text(encoding="ascii").strip().replace("-", "")
    except (OSError, UnicodeError):
        return False
    return (lines[:1] == ["REGISTRATION_PROMPT_ABSENT"]
            and "REGISTRATION_BOOT_ID=" + current in lines)

# One key submission per boot. The one-time native-list relaunch calls launch()
# again; a second submit only found its own claim and overwrote the status line
# with REGISTRATION_PREVIOUS_ATTEMPT (owner t520 logs, 2026-11-28).
SUBMITTED_THIS_BOOT = False

def launch(session, scr, prepared, env):
    global SUBMITTED_THIS_BOOT
    if session.lock_fd is None or prepared.decision.intent.mode != "commercial":
        raise ValueError("V4_COMMERCIAL_SESSION_REQUIRED")
    app = None
    monitor = life.performance.Monitor(session.state, prepared.options)
    try:
        app = life.start_rendered_app(session, monitor, scr, env)
        life.record(session.state, "v4-launch.txt", "V4_NATIVE_LAUNCH_STARTED")
        life.record(session.state, "demo-submission.txt", "DEMO_SUBMISSION_SKIPPED")
        # Automatic relaunches (life.keep_running) only probe: one submit per boot.
        if (prepared.decision.action == "COMMERCIAL_PROBE" and not life.RELAUNCHING
                and not SUBMITTED_THIS_BOOT):
            SUBMITTED_THIS_BOOT = True
            # The transport's claim guard decides if this generation is still
            # eligible, and its READY handshake checks the original dialog.
            # No credential access on the supervisor side.
            launch_transport(session, prepared, app, "submit", env)
        if app.poll() is None:
            # Native launch/probe works even if the license/config is removed.
            # Prompt absence is only consistent with acceptance, not proof.
            launch_transport(session, prepared, app, "probe", env)
        # Fish needs MA3's own native list, written only on a clean exit: ask
        # once, only when no registration prompt is showing, then relaunch.
        if prompt_absent_this_boot(session.state) and life.native_list_bootstrap(session, app, env):
            return life.RELAUNCH
        if prompt_absent_this_boot(session.state):
            monitor.begin()
            return life.wait_aquarium(session, app, monitor, scr, prepared.options, env,
                                       getattr(prepared, "config_status", None) == "CONFIG_VALID")
        return app.wait()
    finally:
        life.stop(app)
        monitor.close()
        try:
            subprocess.run(["wineserver", "-k"], env=env, timeout=15,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["wineserver", "-w"], env=env, timeout=30,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass

if __name__ == "__main__":
    sys.exit(life.main(commercial_launch=launch))
