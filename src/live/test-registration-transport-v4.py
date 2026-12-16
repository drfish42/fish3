#!/usr/bin/env python3
"""Synthetic tests for the commercial registration parent transport.

No real credential, Wine or MA3. A fake helper speaks the native protocol; a
sleeping process stands in for the supervised MA3 child; the test process holds
session.lock and passes its descriptor like the supervisor will. A unique
synthetic canary stands in for a key and is scanned for in every output.
"""
import fcntl
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("transport", HERE / "registration-transport-v4.py")
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)
guard = transport.guard

CANARY = b"SYNTHETIC-CANARY-7Q4Z-NOT-A-KEY"
BOOT = "0123456789abcdef0123456789abcdef"

FAKE_HELPER = r'''
import os, sys, time
mode, record = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
out = sys.stdout.buffer
def say(token, crlf=False):
    out.write(token + (b"\r\n" if crlf else b"\n")); out.flush()
def take():
    data = sys.stdin.buffer.read(200)
    with open(record, "ab") as f:
        f.write(b"RECEIVED:" + data.hex().encode() + b"\n")
    return data
with open(record, "ab") as f:
    f.write(b"PID:%d\n" % os.getpid())
    f.write(b"ARGS:" + " ".join(args).encode() + b"\n")
    for k, v in sorted(os.environ.items()):
        f.write(b"ENV:" + k.encode() + b"=" + v.encode() + b"\n")
if args[:1] == ["--probe"] and mode == "probe_slow":
    time.sleep(300); sys.exit(0)
if args[:1] == ["--probe"]:
    say({"probe_present": b"REGISTRATION_PROBE_DIALOG_PRESENT",
         "probe_absent": b"REGISTRATION_PROBE_DIALOG_ABSENT",
         "probe_noapp": b"REGISTRATION_PROBE_APP_NOT_RUNNING",
         "probe_other": b"REGISTRATION_PROBE_OTHER_MA3_DIALOG"}.get(mode, b"JUNK"))
    sys.exit(0)
if mode == "absent": say(b"REGISTRATION_DIALOG_NOT_FOUND"); sys.exit(2)
if mode == "noapp": say(b"REGISTRATION_APP_NOT_RUNNING"); sys.exit(10)
if mode == "other": say(b"REGISTRATION_OTHER_DIALOG_PRESENT"); sys.exit(9)
if mode == "ambiguous": say(b"REGISTRATION_AMBIGUOUS_DIALOG"); sys.exit(3)
if mode == "garbage": say(b"REGISTRATION_DIALOG_READY_EXTRA"); time.sleep(30); sys.exit(0)
if mode == "flood": out.write(b"R" * 100000); out.flush(); time.sleep(30); sys.exit(0)
if mode in ("silent", "slow"): time.sleep(300); sys.exit(0)
if mode == "die": sys.exit(1)
if mode == "ready_extra": out.write(b"REGISTRATION_DIALOG_READY\nREGISTRATION_SUBMISSION_SENT_ONCE\n"); out.flush(); take(); sys.exit(0)
if mode == "ready_exit": say(b"REGISTRATION_DIALOG_READY"); sys.exit(0)
say(b"REGISTRATION_DIALOG_READY", crlf=(mode == "ready_crlf"))
data = take()
if mode == "ready_hang": time.sleep(300); sys.exit(0)
if mode == "stderr_leak":
    sys.stderr.buffer.write(b"wine: Unhandled page fault; stack dump: " + data); sys.stderr.flush()
if mode == "changed": say(b"REGISTRATION_DIALOG_CHANGED"); sys.exit(4)
if mode == "click_failed": say(b"REGISTRATION_CLICK_FAILED"); sys.exit(6)
if mode == "uncertain": say(b"REGISTRATION_CLICK_OUTCOME_UNCERTAIN"); sys.exit(0)
if mode == "unknown_final": say(b"REGISTRATION_ACCEPTED"); sys.exit(0)
if not data.rstrip(b"\r\n") or len(data) > 130:
    say(b"REGISTRATION_INPUT_REJECTED"); sys.exit(7)
say(b"REGISTRATION_SUBMISSION_SENT_ONCE", crlf=(mode == "ready_crlf"))
'''

class FakeProvenance:
    def __init__(self):
        self.state = None
        self.config = None
        self.calls = []
    def check_state(self, state):
        self.calls.append("state")
        return self.state
    def check_config(self, state, config_root):
        self.calls.append("config")
        return self.config

def sleeper(seconds=600):
    return subprocess.Popen([sys.executable, "-c", "import time;time.sleep(%d)" % seconds])

class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.state = root / "state"
        self.config = root / "config"
        self.outside = root / "outside"
        for d in (self.state, self.config, self.outside):
            d.mkdir(mode=0o700)
        self.credential = self.config / "license.txt"
        self.credential.write_bytes(CANARY + b"\r\n")
        self.helper = self.outside / "fake-helper.py"
        self.helper.write_text(FAKE_HELPER)
        self.record = self.outside / "record.txt"
        # This process plays the supervisor: it holds session.lock and passes the fd.
        self.lock_fd = os.open(self.state / "session.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.lock_fd, fcntl.LOCK_EX)
        self.addCleanup(self._close_lock)
        self.app = sleeper()
        self.addCleanup(lambda: self._kill(self.app))
        self.provenance = FakeProvenance()

    def _close_lock(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    @staticmethod
    def _kill(process):
        if process.poll() is None:
            process.kill()
        process.wait()

    def make(self, mode, **kw):
        options = dict(lock_fd=self.lock_fd, app_pid=self.app.pid, config_root=self.config,
                       provenance=self.provenance,
                       current_boot=BOOT, ready_timeout=5.0, result_timeout=5.0)
        options.update(kw)
        return transport.Transport(self.state, self.credential,
                                   [sys.executable, str(self.helper), mode, str(self.record)],
                                   **options)

    def received(self):
        if not self.record.exists():
            return []
        return [b"RECEIVED:" + bytes.fromhex(l[9:].decode())
                for l in self.record.read_bytes().splitlines() if l.startswith(b"RECEIVED:")]

    def nothing_sent(self):
        return all(r == b"RECEIVED:" for r in self.received())

    def helper_ran(self):
        return self.record.exists()

    def assert_no_canary_leak(self, *extra):
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(CANARY, path.read_bytes(), path.name)
        for item in extra:
            self.assertNotIn(CANARY, item if isinstance(item, bytes) else str(item).encode())

    def status(self):
        return (self.state / transport.STATUS_NAME).read_text().splitlines()

class TransportTests(Base):
    # --- happy path and protocol ------------------------------------------------
    def test_submission_streams_exact_bytes_once(self):
        outcome = self.make("ready").run()
        self.assertEqual(outcome, "REGISTRATION_SUBMITTED")
        self.assertEqual(self.received(), [b"RECEIVED:" + CANARY + b"\r\n"])
        self.assertEqual(self.status(), ["REGISTRATION_SUBMITTED", "REGISTRATION_GENERATION=1",
                                         "REGISTRATION_CLAIM_PRESENT",
                                         "REGISTRATION_BOOT_ID=" + BOOT])
        self.assertTrue((self.state / guard.NAME).exists())
        self.assert_no_canary_leak(outcome)

    def test_crlf_tokens_accepted(self):
        self.assertEqual(self.make("ready_crlf").run(), "REGISTRATION_SUBMITTED")

    def test_click_outcome_uncertain_is_distinct(self):
        self.assertEqual(self.make("uncertain").run(), "REGISTRATION_SUBMITTED_UNCERTAIN")
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_credential_not_in_argv_or_env_and_expected_image_passed(self):
        self.make("ready", expected_image=r"C:\Program Files\MA3\MarineAquarium3.scr").run()
        meta = [l for l in self.record.read_bytes().splitlines()
                if l.startswith((b"ARGS:", b"ENV:"))]
        self.assertFalse(any(CANARY in l for l in meta))
        self.assertIn(b"ARGS:--commercial-handshake C:\\Program Files\\MA3\\MarineAquarium3.scr", meta)
        self.assertIn(b"ENV:WINEDEBUG=-all", meta)

    def test_helper_stderr_discarded(self):
        outcome = self.make("stderr_leak").run()
        self.assertEqual(outcome, "REGISTRATION_SUBMITTED")
        self.assert_no_canary_leak(outcome)

    def test_lock_still_owned_after_transport(self):
        self.make("ready").run()
        self.assertTrue(self.make("probe_absent")._lock_owned())

    def test_core_dumps_disabled_for_children(self):
        code = "import resource;print(resource.getrlimit(resource.RLIMIT_CORE))"
        result = subprocess.run([sys.executable, "-c",
            "import importlib.util,subprocess,sys;"
            "s=importlib.util.spec_from_file_location('t',sys.argv[1]);m=importlib.util.module_from_spec(s);"
            "s.loader.exec_module(m);m.no_core_dumps();"
            "print(subprocess.run([sys.executable,'-c',sys.argv[2]],capture_output=True,text=True).stdout)",
            str(HERE / "registration-transport-v4.py"), code], capture_output=True, text=True)
        self.assertIn("(0, 0)", result.stdout)

    # --- no credential access unless READY and claimed ---------------------------
    def assert_not_opened(self, mode, expected, **kw):
        t = self.make(mode, **kw)
        with patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
            self.assertEqual(t.run(), expected)
        self.assertFalse((self.state / guard.NAME).exists())
        self.assertTrue(self.nothing_sent())

    def test_absent_dialog_no_claim_no_open(self):
        self.assert_not_opened("absent", "REGISTRATION_DIALOG_ABSENT")

    def test_app_not_running_distinct_from_absent(self):
        self.assert_not_opened("noapp", "REGISTRATION_DIALOG_APP_NOT_RUNNING")

    def test_other_dialog_beside_prompt_blocks(self):
        self.assert_not_opened("other", "REGISTRATION_DIALOG_BLOCKED_BY_OTHER")

    def test_ambiguous_dialog_no_claim_no_open(self):
        self.assert_not_opened("ambiguous", "REGISTRATION_DIALOG_AMBIGUOUS")

    def test_malformed_token_no_open(self):
        self.assert_not_opened("garbage", "REGISTRATION_DIALOG_FAILED")

    def test_flooded_stdout_bounded(self):
        start = time.monotonic()
        self.assert_not_opened("flood", "REGISTRATION_DIALOG_FAILED")
        self.assertLess(time.monotonic() - start, 20)

    def test_silent_helper_times_out_and_is_killed(self):
        start = time.monotonic()
        self.assert_not_opened("silent", "REGISTRATION_DIALOG_FAILED", ready_timeout=1.0)
        self.assertLess(time.monotonic() - start, 20)

    def test_helper_dies_before_ready(self):
        self.assert_not_opened("die", "REGISTRATION_DIALOG_FAILED")

    def test_bytes_after_ready_are_protocol_violation(self):
        self.assert_not_opened("ready_extra", "REGISTRATION_DIALOG_FAILED")

    def test_open_happens_only_after_durable_claim(self):
        t = self.make("ready")
        original = t._open_credential
        seen = []
        def spy():
            claim = self.state / guard.NAME
            seen.append(claim.exists() and claim.read_bytes() == guard.TOKEN)
            return original()
        with patch.object(t, "_open_credential", side_effect=spy):
            self.assertEqual(t.run(), "REGISTRATION_SUBMITTED")
        self.assertEqual(seen, [True])

    def test_claim_failure_never_opens(self):
        t = self.make("ready")
        with patch.object(guard.os, "fsync", side_effect=OSError("synthetic")), \
             patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
            self.assertEqual(t.run(), "REGISTRATION_STATE_FAILED")
        self.assertTrue(self.nothing_sent())
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    # --- lifecycle: lock ownership ------------------------------------------------------
    def test_missing_lock_fd_refused(self):
        self.assertEqual(self.make("ready", lock_fd=None).run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")
        self.assertFalse(self.helper_ran())

    def test_unrelated_holder_refused(self):
        self._close_lock()
        holder = subprocess.Popen(
            [sys.executable, "-c", "import fcntl,sys,time;f=open(sys.argv[1],'w');"
             "fcntl.flock(f,fcntl.LOCK_EX);print('L',flush=True);time.sleep(600)",
             str(self.state / "session.lock")], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (self._kill(holder), holder.stdout.close()))
        holder.stdout.readline()
        mine = os.open(self.state / "session.lock", os.O_RDWR)
        self.addCleanup(os.close, mine)
        self.assertEqual(self.make("ready", lock_fd=mine).run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")
        self.assertFalse(self.helper_ran())

    def test_unlocked_descriptor_refused(self):
        self._close_lock()
        mine = os.open(self.state / "session.lock", os.O_RDWR)
        self.addCleanup(os.close, mine)
        self.assertEqual(self.make("ready", lock_fd=mine).run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")

    def test_wrong_file_descriptor_refused(self):
        fd = os.open(self.state / "other.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(self.make("ready", lock_fd=fd).run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")

    def test_stale_descriptor_number_refused(self):
        fd = os.open(self.outside / "x", os.O_RDWR | os.O_CREAT, 0o600)
        os.close(fd)
        self.assertEqual(self.make("ready", lock_fd=fd).run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")

    def test_lock_lost_after_claim_sends_nothing(self):
        t = self.make("ready")
        original = t._lock_owned
        calls = []
        def flaky():
            calls.append(1)
            return original() if len(calls) == 1 else False
        with patch.object(t, "_lock_owned", side_effect=flaky):
            self.assertEqual(t.run(), "REGISTRATION_SESSION_LOCK_NOT_OWNED")
        self.assertTrue(self.nothing_sent())
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    # --- decision 0001: non-dumpable is a best-effort default, never a gate ------------
    def _assert_guard_not_a_gate(self, guard_fn):
        outcome = self.make("ready", dumpable_guard=guard_fn).run()
        self.assertEqual(outcome, "REGISTRATION_SUBMITTED")
        self.assertFalse(self.nothing_sent())
        self.assert_no_canary_leak(outcome)

    def test_dumpable_guard_false_does_not_block(self):
        self._assert_guard_not_a_gate(lambda: False)

    def test_dumpable_guard_raising_does_not_block(self):
        def boom():
            raise OSError("synthetic")
        self._assert_guard_not_a_gate(boom)

    def test_real_non_dumpable_verifies_effect(self):
        child = subprocess.run([sys.executable, "-c",
            "import importlib.util,sys;"
            "s=importlib.util.spec_from_file_location('t',sys.argv[1]);m=importlib.util.module_from_spec(s);"
            "s.loader.exec_module(m);ok=m.non_dumpable();"
            "import ctypes;print(ok, ctypes.CDLL(None).prctl(3,0,0,0,0))",
            str(Path(transport.__file__))], capture_output=True, text=True, timeout=30)
        self.assertEqual(child.stdout.split(), ["True", "0"], child.stderr)

    def test_obsolete_crash_gate_removed(self):
        self.assertFalse(hasattr(transport, "crash_gate"))
        for token in ("REGISTRATION_CORE_HANDLER_PRESENT", "REGISTRATION_SWAP_ACTIVE",
                      "REGISTRATION_CRASH_GATE_UNVERIFIED", "REGISTRATION_CRASH_GATE_DUMPABLE"):
            self.assertNotIn(token, transport.OUTCOMES)

    # --- lifecycle: app liveness ------------------------------------------------------------
    def test_app_already_exited_refused(self):
        self._kill(self.app)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_APP_EXITED")
        self.assertFalse(self.helper_ran())

    def test_app_exits_during_ready_wait_no_claim(self):
        t = self.make("slow", ready_timeout=30.0)
        killer = subprocess.Popen([sys.executable, "-c",
            "import os,time,signal,sys;time.sleep(1);os.kill(int(sys.argv[1]),signal.SIGKILL)",
            str(self.app.pid)])
        self.addCleanup(lambda: self._kill(killer))
        start = time.monotonic()
        with patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
            self.assertEqual(t.run(), "REGISTRATION_DIALOG_APP_EXITED")
        self.assertLess(time.monotonic() - start, 15)
        self.assertFalse((self.state / guard.NAME).exists())

    def test_app_exits_after_claim_sends_nothing(self):
        t = self.make("ready")
        original = guard.reserve
        def reserve_then_kill(*a, **k):
            ok = original(*a, **k)
            self._kill(self.app)
            return ok
        with patch.object(guard, "reserve", side_effect=reserve_then_kill), \
             patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
            self.assertEqual(t.run(), "REGISTRATION_APP_EXITED_AFTER_CLAIM")
        self.assertTrue(self.nothing_sent())
        self.app = sleeper()
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    # --- provenance and crash gates ----------------------------------------------------------
    def test_state_provenance_failure_no_helper_no_status(self):
        for token in ("REGISTRATION_STATE_NOT_PERSISTENT", "REGISTRATION_BOOT_MEDIUM_UNVERIFIED"):
            self.provenance.state = token
            self.assertEqual(self.make("ready").run(), token)
        self.assertFalse(self.helper_ran())
        self.assertFalse((self.state / transport.STATUS_NAME).exists())

    def test_config_provenance_failure_before_claim(self):
        self.provenance.config = "REGISTRATION_CONFIG_PROVENANCE_REJECTED"
        self.assertEqual(self.make("ready").run(), "REGISTRATION_CONFIG_PROVENANCE_REJECTED")
        self.assertFalse(self.helper_ran())

    def test_config_provenance_changes_after_claim(self):
        t = self.make("ready")
        original = guard.reserve
        def reserve_then_remount(*a, **k):
            ok = original(*a, **k)
            self.provenance.config = "REGISTRATION_CONFIG_PROVENANCE_REJECTED"
            return ok
        with patch.object(guard, "reserve", side_effect=reserve_then_remount), \
             patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
            self.assertEqual(t.run(), "REGISTRATION_CONFIG_PROVENANCE_REJECTED")
        self.assertTrue(self.nothing_sent())

    # --- credential preconditions ----------------------------------------------------------------
    def test_previous_attempt_never_launches_helper(self):
        (self.state / guard.NAME).write_bytes(guard.TOKEN)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")
        self.assertFalse(self.helper_ran())

    def test_previous_attempt_does_not_need_license(self):
        (self.state / guard.NAME).write_bytes(guard.TOKEN)
        self.credential.unlink()
        self.provenance.config = "REGISTRATION_CONFIG_PROVENANCE_REJECTED"
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_missing_or_empty_credential_burns_no_claim(self):
        self.credential.unlink()
        self.assertEqual(self.make("ready").run(), "REGISTRATION_CREDENTIAL_MISSING")
        self.credential.write_bytes(b"")
        self.assertEqual(self.make("ready").run(), "REGISTRATION_CREDENTIAL_MISSING")
        # The shipped empty license.txt saved "blank" by an editor (BOM, CRLF, spaces).
        for blank in (b"\xef\xbb\xbf", b"\r\n", b"\xef\xbb\xbf\r\n", b"   \r\n"):
            self.credential.write_bytes(blank)
            self.assertEqual(self.make("ready").run(), "REGISTRATION_CREDENTIAL_MISSING", blank)
        self.assertFalse(self.helper_ran())
        self.assertFalse((self.state / guard.NAME).exists())

    def test_oversize_credential_burns_no_claim(self):
        self.credential.write_bytes(b"A" * 131)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_CREDENTIAL_OVERSIZE")
        self.assertFalse(self.helper_ran())

    def test_symlinked_or_foreign_credential_rejected(self):
        real = self.outside / "elsewhere.txt"
        real.write_bytes(CANARY)
        self.credential.unlink()
        self.credential.symlink_to(real)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_CREDENTIAL_SOURCE_REJECTED")
        t = transport.Transport(self.state, real, [sys.executable, str(self.helper), "ready",
                                str(self.record)], lock_fd=self.lock_fd, app_pid=self.app.pid,
                                config_root=self.config, provenance=self.provenance,
                                current_boot=BOOT)
        self.assertEqual(t.run(), "REGISTRATION_CREDENTIAL_SOURCE_REJECTED")
        self.assertFalse(self.helper_ran())

    def test_concurrent_transport_busy(self):
        fd = os.open(self.state / transport.TRANSPORT_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_BUSY")
        self.assertEqual(self.make("probe_absent").probe(1), "REGISTRATION_BUSY")
        self.assertFalse(self.helper_ran())

    # --- outcomes after claim: never retried automatically ---------------------------------------
    def test_post_claim_outcomes_block_retry(self):
        for mode, expected in (("changed", "REGISTRATION_CHANGED"),
                               ("click_failed", "REGISTRATION_FAILED"),
                               ("unknown_final", "REGISTRATION_FAILED"),
                               ("ready_exit", "REGISTRATION_FAILED")):
            with self.subTest(mode=mode):
                for p in self.state.glob(guard.NAME + "*"):
                    p.unlink()
                self.assertEqual(self.make(mode).run(), expected)
                self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_helper_hangs_after_input(self):
        start = time.monotonic()
        self.assertEqual(self.make("ready_hang", result_timeout=1.0).run(), "REGISTRATION_FAILED")
        self.assertLess(time.monotonic() - start, 20)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_credential_oversize_after_claim_sends_nothing(self):
        t = self.make("ready")
        original = t._open_credential
        def grow():
            self.credential.write_bytes(CANARY * 10)
            return original()
        with patch.object(t, "_open_credential", side_effect=grow):
            outcome = t.run()
        self.assertEqual(outcome, "REGISTRATION_CREDENTIAL_OVERSIZE")
        self.assertTrue(self.nothing_sent())
        self.assert_no_canary_leak(outcome)

    def test_credential_replaced_after_precheck(self):
        t = self.make("ready")
        original = t._open_credential
        def swap():
            self.credential.rename(self.outside / "old-license.txt")
            self.credential.write_bytes(b"OTHER-SYNTHETIC")
            return original()
        with patch.object(t, "_open_credential", side_effect=swap):
            self.assertEqual(t.run(), "REGISTRATION_CREDENTIAL_CHANGED")
        self.assertTrue(self.nothing_sent())

    def test_interruption_after_claim(self):
        t = self.make("ready")
        with patch.object(t, "_open_credential", side_effect=RuntimeError("synthetic")):
            self.assertEqual(t.run(), "REGISTRATION_INTERRUPTED_AFTER_CLAIM")
        self.assertIsNone(t.process)
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    # --- deliberate generation retry ---------------------------------------------------------------
    def test_generation_retry_is_explicit_and_single(self):
        self.assertEqual(self.make("ready").run(), "REGISTRATION_SUBMITTED")
        self.assertEqual(self.make("ready", generation=1).run(), "REGISTRATION_PREVIOUS_ATTEMPT")
        self.assertEqual(self.make("ready", generation=2).run(), "REGISTRATION_SUBMITTED")
        self.assertEqual(self.make("ready", generation=2).run(), "REGISTRATION_PREVIOUS_ATTEMPT")
        self.assertEqual(self.make("ready", generation=1).run(), "REGISTRATION_PREVIOUS_ATTEMPT")
        self.assertEqual(len(self.received()), 2)

    def test_absent_dialog_does_not_consume_generation(self):
        self.assertEqual(self.make("absent", generation=3).run(), "REGISTRATION_DIALOG_ABSENT")
        self.assertEqual(self.make("ready", generation=3).run(), "REGISTRATION_SUBMITTED")

    def test_invalid_generation(self):
        for value in (0, 100, -1):
            self.assertEqual(self.make("ready", generation=value).run(),
                             "REGISTRATION_GENERATION_INVALID")
        self.assertFalse(self.helper_ran())

    def test_unrecognised_claim_object_blocks_all_generations(self):
        (self.state / (guard.NAME + ".g02")).write_bytes(b"")
        self.assertEqual(self.make("ready", generation=50).run(), "REGISTRATION_PREVIOUS_ATTEMPT")

class ProbeAndReportTests(Base):
    def test_probe_tokens_and_no_input(self):
        for mode, expected in (("probe_present", "REGISTRATION_PROMPT_PRESENT"),
                               ("probe_absent", "REGISTRATION_PROMPT_ABSENT"),
                               ("probe_noapp", "REGISTRATION_PROBE_APP_NOT_RUNNING"),
                               ("probe_other", "REGISTRATION_OTHER_MA3_DIALOG"),
                               ("probe_junk", "REGISTRATION_PROBE_FAILED")):
            with self.subTest(mode=mode):
                t = self.make(mode)
                with patch.object(t, "_open_credential", side_effect=AssertionError("opened")):
                    self.assertEqual(t.probe(1), expected)
                self.assertEqual((self.state / transport.PROBE_NAME).read_text().splitlines(),
                                 [expected, "REGISTRATION_BOOT_ID=" + BOOT])
        self.assertEqual(self.received(), [])
        self.assertNotIn("config", self.provenance.calls)   # probe never needs the license mount

    def test_probe_requires_lock_and_live_app(self):
        self.assertEqual(self.make("probe_absent", lock_fd=None).probe(1),
                         "REGISTRATION_SESSION_LOCK_NOT_OWNED")
        self._kill(self.app)
        self.assertEqual(self.make("probe_absent").probe(1), "REGISTRATION_PROBE_APP_EXITED")
        self.assertFalse(self.helper_ran())

    def test_probe_requires_state_provenance(self):
        self.provenance.state = "REGISTRATION_STATE_NOT_PERSISTENT"
        self.assertEqual(self.make("probe_absent").probe(1), "REGISTRATION_STATE_NOT_PERSISTENT")
        self.assertFalse(self.helper_ran())

    def test_report_distinguishes_current_and_stale(self):
        self.assertEqual(transport.report(self.state, BOOT),
                         ["REGISTRATION_LAST_ATTEMPT=NONE", "REGISTRATION_LAST_ATTEMPT_BOOT=NONE",
                          "REGISTRATION_PROBE=NOT_RUN_THIS_BOOT", "REGISTRATION_CLAIM_ABSENT"])
        self.make("ready").run()
        self.make("probe_absent").probe(1)
        current = transport.report(self.state, BOOT)
        self.assertEqual(current, ["REGISTRATION_LAST_ATTEMPT=REGISTRATION_SUBMITTED",
                                   "REGISTRATION_LAST_ATTEMPT_BOOT=CURRENT",
                                   "REGISTRATION_GENERATION=1",
                                   "REGISTRATION_PROBE=REGISTRATION_PROMPT_ABSENT",
                                   "REGISTRATION_CLAIM_PRESENT"])
        later = transport.report(self.state, "f" * 32)
        self.assertIn("REGISTRATION_LAST_ATTEMPT_BOOT=PREVIOUS", later)
        self.assertIn("REGISTRATION_PROBE=NOT_RUN_THIS_BOOT", later)
        for line in current + later:
            self.assertRegex(line, "^(?:" + transport.EXPORT_PATTERN + ")$")

    def test_report_rejects_tampered_status(self):
        (self.state / transport.STATUS_NAME).write_bytes(CANARY + b"\n")
        (self.state / transport.PROBE_NAME).write_bytes(b"REGISTRATION_PROMPT_ABSENT\nextra\n")
        lines = transport.report(self.state, BOOT)
        self.assertIn("REGISTRATION_LAST_ATTEMPT=UNREADABLE", lines)
        self.assertIn("REGISTRATION_PROBE=UNREADABLE", lines)
        self.assertFalse(any(CANARY.decode() in l for l in lines))

    def test_status_grammar_exact(self):
        for bad in ("REGISTRATION_GENERATION=0", "REGISTRATION_GENERATION=100",
                    "REGISTRATION_GENERATION=1x", "REGISTRATION_ACCEPTED", CANARY.decode(),
                    "REGISTRATION_BOOT_ID=xyz"):
            with self.assertRaises(ValueError):
                transport.atomic_status(self.state, "x.txt", [bad])
        for bad in ("REGISTRATION_LAST_ATTEMPT=REGISTRATION_ACCEPTED",
                    "REGISTRATION_BOOT_ID=" + BOOT, CANARY.decode()):
            self.assertIsNone(re.fullmatch(transport.EXPORT_PATTERN, bad))

    def test_cli_has_no_bypass_and_prints_only_tokens(self):
        result = subprocess.run(
            [sys.executable, str(HERE / "registration-transport-v4.py"), "submit",
             "--lock-fd", str(self.lock_fd), "--app-pid", str(self.app.pid)],
            capture_output=True, timeout=60, pass_fds=(self.lock_fd,))
        # Fixed production paths are not mounted here: refused before any helper.
        self.assertIn(result.stdout, (b"REGISTRATION_BOOT_MEDIUM_UNVERIFIED\n",
                                      b"REGISTRATION_STATE_FAILED\n",
                                      b"REGISTRATION_STATE_NOT_PERSISTENT\n"))
        self.assertEqual(result.stderr, b"")
        bad = subprocess.run([sys.executable, str(HERE / "registration-transport-v4.py"),
                              "submit", "--no-persistence-check"], capture_output=True, timeout=60)
        self.assertEqual(bad.stdout, b"REGISTRATION_USAGE\n")
        self.assertFalse(self.helper_ran())

# Out-of-process transport for signal tests: same injected fakes as Base.make().
RUNNER = r"""
import importlib.util, json, sys
cfg = json.loads(sys.argv[1])
spec = importlib.util.spec_from_file_location("t", cfg["module"])
t = importlib.util.module_from_spec(spec); spec.loader.exec_module(t)
class P:
    def check_state(self, s): return None
    def check_config(self, s, c): return None
if cfg["arm"] and not t.arm_parent_death(cfg["arm"]):
    print("ARM_FAILED", flush=True); sys.exit(3)
tr = t.Transport(cfg["state"], cfg["credential"], cfg["helper"], lock_fd=cfg["lock_fd"],
                 app_pid=cfg["app_pid"], config_root=cfg["config"], provenance=P(),
                 current_boot=cfg["boot"],
                 ready_timeout=120.0, result_timeout=120.0)
print(tr.probe(250) if cfg["probe"] else tr.run(), flush=True)
"""

class CancellationTests(Base):
    """Supervisor cancellation (SIGTERM to the transport PID) and supervisor death."""

    def runner_config(self, mode, probe=False, arm=0):
        script = self.outside / "runner.py"
        script.write_text(RUNNER)
        cfg = dict(module=str(HERE / "registration-transport-v4.py"), state=str(self.state),
                   credential=str(self.credential), config=str(self.config),
                   helper=[sys.executable, str(self.helper), mode, str(self.record)],
                   lock_fd=self.lock_fd, app_pid=self.app.pid, boot=BOOT, probe=probe, arm=arm)
        return [sys.executable, str(script), __import__("json").dumps(cfg)]

    def wait_for_record(self, marker, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.record.exists() and marker in self.record.read_bytes():
                return
            time.sleep(0.05)
        self.fail("helper never reached " + marker.decode())

    def helper_pid(self):
        for line in self.record.read_bytes().splitlines():
            if line.startswith(b"PID:"):
                return int(line[4:])
        self.fail("no helper pid")

    def assert_gone(self, pid):
        status = Path("/proc/%d/status" % pid)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                text = status.read_text()
            except FileNotFoundError:
                return
            if "\nState:\tZ" in text:
                return
            time.sleep(0.05)
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
        self.fail("helper %d survived cancellation" % pid)

    def signal_runner(self, mode, marker, probe=False):
        child = subprocess.Popen(self.runner_config(mode, probe), pass_fds=[self.lock_fd],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: self._kill(child))
        self.wait_for_record(marker)
        pid = self.helper_pid()
        child.send_signal(__import__("signal").SIGTERM)
        out, err = child.communicate(timeout=20)
        self.assert_gone(pid)
        self.assert_no_canary_leak(out, err)
        self.assertEqual(err, b"")
        return out.decode().strip(), child.returncode

    def test_sigterm_before_ready_reaps_helper_and_burns_no_claim(self):
        token, rc = self.signal_runner("silent", b"ARGS:")
        self.assertEqual(token, "REGISTRATION_CANCELLED")
        self.assertEqual(rc, 0)       # the runner printed; main() maps CANCELLED to 1
        self.assertFalse(guard.blocked(self.state))
        self.assertEqual(self.status()[0], "REGISTRATION_CANCELLED")
        self.assertIn("REGISTRATION_CLAIM_ABSENT", self.status())
        self.assertTrue(self.nothing_sent())
        self.assertEqual(self.make("ready").run(), "REGISTRATION_SUBMITTED")  # retry allowed

    def test_sigterm_after_input_is_interrupted_after_claim(self):
        token, _ = self.signal_runner("ready_hang", b"RECEIVED:")
        self.assertEqual(token, "REGISTRATION_INTERRUPTED_AFTER_CLAIM")
        self.assertTrue(guard.blocked(self.state))
        self.assertIn("REGISTRATION_CLAIM_PRESENT", self.status())
        self.assertEqual(self.make("ready").run(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_sigterm_during_probe_records_cancelled(self):
        token, _ = self.signal_runner("probe_slow", b"ARGS:--probe", probe=True)
        self.assertEqual(token, "REGISTRATION_PROBE_CANCELLED")
        probe = (self.state / transport.PROBE_NAME).read_text().splitlines()
        self.assertEqual(probe[0], "REGISTRATION_PROBE_CANCELLED")
        self.assertIn("REGISTRATION_PROBE=REGISTRATION_PROBE_CANCELLED", transport.report(self.state, BOOT))
        self.assertTrue(self.nothing_sent())

    def test_cancel_between_bytes_and_eof_kills_before_eof(self):
        """The dangerous window: bytes written, stdin not yet closed. EOF here
        would let the helper submit; the transport must SIGKILL first."""
        t = self.make("ready", result_timeout=5.0)
        real_write = os.write
        def write(fd, data):
            n = real_write(fd, data)
            import stat as st
            if st.S_ISFIFO(os.fstat(fd).st_mode) and t.claimed:
                t._on_signal(15, None)          # as if SIGTERM landed right here
            return n
        with patch.object(transport.os, "write", write):
            self.assertEqual(t.run(), "REGISTRATION_INTERRUPTED_AFTER_CLAIM")
        pid = self.helper_pid()
        self.assert_gone(pid)
        # The helper was killed while still blocked reading stdin: it never saw EOF,
        # so it never recorded the bytes and never reported a submission.
        self.assertEqual(self.received(), [])
        self.assertTrue(guard.blocked(self.state))
        self.assert_no_canary_leak()

    def test_handlers_restored_after_run(self):
        import signal as sg
        before = [sg.getsignal(s) for s in transport.CANCEL_SIGNALS]
        self.make("absent").run()
        self.assertEqual(before, [sg.getsignal(s) for s in transport.CANCEL_SIGNALS])

    def test_supervisor_death_cancels_via_pdeathsig_and_bash_inherits_lock_fd(self):
        """bash plays the supervisor: it inherits the held lock fd, starts the
        transport in the background, then dies. PDEATHSIG must cancel it."""
        command = self.runner_config("silent", arm=-1)
        # arm=<bash pid>: substituted by bash itself via $$.
        shell = ('cfg=$(printf %s "$1" | sed "s/\\"arm\\": -1/\\"arm\\": $$/"); '
                 '"$0" "$2" "$cfg" > "$3" 2>&1 & echo started; wait')
        out_file = self.outside / "runner.out"
        bash = subprocess.Popen(["bash", "-c", shell, command[0], command[2], command[1],
                                 str(out_file)], pass_fds=[self.lock_fd],
                                stdout=subprocess.PIPE)
        self.addCleanup(lambda: self._kill(bash))
        self.wait_for_record(b"ARGS:")
        pid = self.helper_pid()
        bash.kill()
        bash.wait()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and b"\n" not in (
                out_file.read_bytes() if out_file.exists() else b""):
            time.sleep(0.05)
        self.assertEqual(out_file.read_text().strip(), "REGISTRATION_CANCELLED")
        self.assert_gone(pid)
        self.assertFalse(guard.blocked(self.state))

    def test_cli_cancelled_exit_code_is_nonzero(self):
        with patch.object(transport, "arm_parent_death", lambda parent: False), \
                patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
            self.assertEqual(transport.main(["submit", "--lock-fd", "9", "--app-pid", "2"]), 1)
        self.assertEqual(out.getvalue(), "REGISTRATION_CANCELLED\n")

class ProvenanceTests(unittest.TestCase):
    """Real Provenance against a synthetic mountinfo + sysfs tree."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sys_root = self.root / "sys"
        devices = sys_root / "devices" / "usb1" / "block"
        for disk, parts in (("sdb", (1, 3, 4)), ("sdc", (3, 4))):
            (devices / disk).mkdir(parents=True)
            for p in parts:
                d = devices / disk / ("%s%d" % (disk, p))
                d.mkdir()
                (d / "partition").write_text("%d\n" % p)
        links = sys_root / "dev" / "block"
        links.mkdir(parents=True)
        for majmin, target in (("8:16", "sdb"), ("8:17", "sdb/sdb1"), ("8:19", "sdb/sdb3"),
                               ("8:20", "sdb/sdb4"), ("8:32", "sdc"), ("8:35", "sdc/sdc3"),
                               ("8:36", "sdc/sdc4")):
            (links / majmin).symlink_to(devices / target)
        self.sys = sys_root
        self.status = self.root / "status"
        self.status.write_text("CONFIG_SAME_USB_READONLY_MOUNT_PASS\n")
        self.state = "/home/aquarium/.local/share/fishtank-squared"
        self.config = "/run/fishtank-config"

    def lines(self, state=("8:19", "ext4", "rw"), config=("8:20", "vfat", "ro"),
              boot=("8:17", "iso9660", "ro"), extra=()):
        rows = ["22 1 0:21 / / rw,relatime - overlay overlay rw"]
        if boot:
            rows.append("30 22 %s / /run/live/medium %s,noatime - %s /dev/sdb1 ro" % (boot[0], boot[2], boot[1]))
        if state:
            rows.append("40 22 %s /home/aquarium/.local/share/fishtank-squared "
                        "/home/aquarium/.local/share/fishtank-squared %s,noatime - %s /dev/sdb3 rw"
                        % (state[0], state[2], state[1]))
        if config:
            rows.append("50 22 %s / /run/fishtank-config %s,nosuid,nodev,noexec - %s /dev/sdb4 ro"
                        % (config[0], config[2], config[1]))
        rows += list(extra)
        path = self.root / "mountinfo"
        path.write_text("\n".join(rows) + "\n")
        return transport.Provenance(mountinfo=path, sysfs=self.sys, config_status=self.status,
                                    status_owner=os.getuid())

    def test_expected_topology_passes(self):
        p = self.lines()
        self.assertIsNone(p.check_state(self.state))
        self.assertIsNone(p.check_config(self.state, self.config))
        facts = p.facts(self.state, self.config)
        self.assertEqual((facts["STATE_PARTITION"], facts["CONFIG_PARTITION"]), (3, 4))

    def test_tmpfs_or_absent_state_rejected(self):
        # 0:45 has no sysfs block node (tmpfs): unverifiable, refused.
        self.assertIsNotNone(self.lines(state=("0:45", "tmpfs", "rw")).check_state(self.state))
        self.assertEqual(self.lines(state=None).check_state(self.state),
                         "REGISTRATION_STATE_NOT_PERSISTENT")

    def test_ancestor_mount_is_not_exact(self):
        p = self.lines(state=None, extra=["41 22 8:19 / /home rw - ext4 /dev/sdb3 rw"])
        self.assertEqual(p.check_state(self.state), "REGISTRATION_STATE_NOT_PERSISTENT")

    def test_readonly_or_wrong_partition_or_wrong_disk_state(self):
        for state in (("8:19", "ext4", "ro"), ("8:20", "ext4", "rw"), ("8:35", "ext4", "rw"),
                      ("8:19", "vfat", "rw")):
            with self.subTest(state=state):
                self.assertEqual(self.lines(state=state).check_state(self.state),
                                 "REGISTRATION_STATE_NOT_PERSISTENT")

    def test_topmost_mount_wins(self):
        over = "60 40 8:35 / /home/aquarium/.local/share/fishtank-squared rw - ext4 /dev/sdc3 rw"
        self.assertEqual(self.lines(extra=[over]).check_state(self.state),
                         "REGISTRATION_STATE_NOT_PERSISTENT")

    def test_config_must_be_ro_vfat_partition4_same_disk_with_root_status(self):
        for config in (("8:20", "vfat", "rw"), ("8:36", "vfat", "ro"), ("8:19", "vfat", "ro"),
                       ("8:20", "ext4", "ro")):
            with self.subTest(config=config):
                self.assertEqual(self.lines(config=config).check_config(self.state, self.config),
                                 "REGISTRATION_CONFIG_PROVENANCE_REJECTED")
        p = self.lines()
        self.status.write_text("CONFIG_FAILED_LIVE_MEDIUM\n")
        self.assertEqual(p.check_config(self.state, self.config), "REGISTRATION_CONFIG_PROVENANCE_REJECTED")
        self.status.write_text("CONFIG_SAME_USB_READONLY_MOUNT_PASS\n")
        p.status_owner = os.getuid() + 1
        self.assertEqual(p.check_config(self.state, self.config), "REGISTRATION_CONFIG_PROVENANCE_REJECTED")

    def test_missing_or_conflicting_boot_medium(self):
        self.assertEqual(self.lines(boot=None).check_state(self.state),
                         "REGISTRATION_BOOT_MEDIUM_UNVERIFIED")
        p = self.lines(extra=["31 22 8:32 / /lib/live/mount/medium ro - iso9660 /dev/sdc ro"])
        self.assertEqual(p.check_state(self.state), "REGISTRATION_BOOT_MEDIUM_UNVERIFIED")

    def test_installed_requires_readonly_release_and_distinct_bound_partitions(self):
        from unittest.mock import patch

        disk = self.sys / "devices/usb1/block/sdb"
        (disk / "removable").write_text("0\n")
        config = disk / "sdb5"
        config.mkdir()
        (config / "partition").write_text("5\n")
        (self.sys / "dev/block/8:21").symlink_to(config)
        self.status.write_text(transport.INSTALLED_STATUS_PASS + "\n")
        arguments = [
            "fishtank.installed=11111111-2222-3333-4444-555555555555",
            "fishtank.state=22222222-3333-4444-5555-666666666666",
            "fishtank.config=33333333-4444-5555-6666-777777777777",
        ]

        def installed(boot_mode="ro", args=arguments):
            self.lines(boot=("8:19", "ext4", boot_mode), state=("8:20", "ext4", "rw"),
                       config=("8:21", "vfat", "ro"))
            return transport.InstalledProvenance(
                args, mountinfo=self.root / "mountinfo", sysfs=self.sys,
                config_status=self.status, status_owner=os.getuid())

        devices = {"RELEASE": "8:19", "STATE": "8:20", "CONFIG": "8:21"}

        def matches(provenance, role, entry):
            return role in provenance.ids and devices[role] == entry["majmin"]

        with patch.object(transport.InstalledProvenance, "_partition_matches", matches):
            probe = installed()
            self.assertIsNone(probe.check_state(self.state))
            self.assertIsNone(probe.check_config(self.state, self.config))
            self.assertIsNotNone(installed("rw").check_state(self.state))
            self.assertIsNotNone(installed(args=arguments + arguments[:1]).check_state(self.state))
            devices["CONFIG"] = "8:36"
            self.assertIsNotNone(installed().check_config(self.state, self.config))

    def test_escaped_mount_paths(self):
        entries = transport.parse_mountinfo("1 0 8:1 / /mnt/with\\040space rw - ext4 /dev/sda1 rw\n")
        self.assertEqual(entries[0]["target"], "/mnt/with space")

if __name__ == "__main__":
    unittest.main()
