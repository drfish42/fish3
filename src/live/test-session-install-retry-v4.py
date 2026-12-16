"""Installer retry on a fresh install (Claude, 2026-11-27).

Run 46097358536 attempt 1: the original installer showed an Error dialog and was
killed; the copied .scr then made every later boot INSTALL_PARTIAL_PREFIX_PRESERVED.
The lifecycle now clears only the installer's outputs and retries once.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest

LIB = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fishtank_lifecycle_v4", LIB / "session-lifecycle-v4.py")
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)

def prepared(state):
    drive = state / "prefix" / "drive_c"
    for d in ("windows/system32", "windows/syswow64", "Program Files (x86)", "users/x"):
        (drive / d).mkdir(parents=True)
    (drive / "windows/system32/kernel32.dll").write_bytes(b"k")
    (state / "wine-prepared.txt").write_text("FISHTANK_WINE_PREPARED_V1\n")
    return drive

def installer_outputs(drive):
    app = drive / "Program Files (x86)" / "SereneScreen" / "Marine Aquarium 3"
    app.mkdir(parents=True)
    (app / "unins000.dat").write_bytes(b"u")
    for d in ("windows/system32", "windows/syswow64"):
        (drive / d / "MarineAquarium3.scr").write_bytes(b"scr")

class Retry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.drive = prepared(self.state)
        self.session = SimpleNamespace(state=self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def fake_provision(self, outcomes):
        calls = []
        def run(session, env):
            calls.append(1)
            status, ok = outcomes[len(calls) - 1]
            installer_outputs(self.drive)
            (self.state / "install-transaction.txt").write_text("COMPLETE\n" if ok else "STARTED\n")
            (self.state / "install-status.txt").write_text(status + "\n")
            if not ok:
                raise ValueError("V4_INSTALL_FAILED")
        return run, calls

    def no_wine(self, *a, **k):
        return None

    def test_dialog_then_success_retries_once_and_installs(self):
        run, calls = self.fake_provision([("INSTALL_FAILED_ORIGINAL_INSTALLER_RC_124", False),
                                          ("INSTALL_COMPLETE", True)])
        cleared = []
        def clear(state, env):
            # The retry must start from what the installer saw on a fresh boot.
            n = m.clear_failed_install(state, env, run=self.no_wine)
            cleared.append(m.supervisor.installation(state))
            return n
        scr = m.install(self.session, {}, run_provision=run, clear=clear)
        self.assertEqual(len(calls), 2)
        self.assertEqual(cleared, [("FRESH", None)])
        self.assertEqual(scr.name, "MarineAquarium3.scr")
        lines = (self.state / m.RETRY_FILE).read_text().splitlines()
        self.assertEqual(lines, ["INSTALL_RETRY_FRESH",
                                 "INSTALL_RETRY_FIRST_STATUS=INSTALL_FAILED_ORIGINAL_INSTALLER_RC_124",
                                 "INSTALL_RETRY_REMOVED=3", "INSTALL_RETRY_PASS"])
        # Prepared Wine untouched.
        self.assertTrue((self.drive / "windows/system32/kernel32.dll").is_file())

    def test_second_failure_is_recorded_and_raised(self):
        run, calls = self.fake_provision([("INSTALL_ORIGINAL_INSTALLER_STARTED", False),
                                          ("INSTALL_FAILED_ORIGINAL_INSTALLER_RC_124", False)])
        with self.assertRaises(ValueError):
            m.install(self.session, {}, run_provision=run,
                      clear=lambda s, e: m.clear_failed_install(s, e, run=self.no_wine))
        self.assertEqual(len(calls), 2)
        lines = (self.state / m.RETRY_FILE).read_text().splitlines()
        self.assertEqual(lines[-1], "INSTALL_RETRY_FAILED=INSTALL_FAILED_ORIGINAL_INSTALLER_RC_124")

    def test_non_installer_failures_are_not_retried(self):
        for status in ("INSTALL_FAILED_INSTALLER_HASH_RC_1", "INSTALL_PARTIAL_PREFIX_PRESERVED",
                       "INSTALL_PREPARED_WINE_MISSING", "INSTALL_FAILED_PREPARED_CORE_RC_1", ""):
            with self.subTest(status=status):
                calls = []
                def run(session, env):
                    calls.append(1)
                    (self.state / "install-status.txt").write_text(status + "\n")
                    raise ValueError("V4_INSTALL_FAILED")
                def clear(state, env):
                    raise AssertionError("must not clear")
                with self.assertRaises(ValueError):
                    m.install(self.session, {}, run_provision=run, clear=clear)
                self.assertEqual(len(calls), 1)
                self.assertFalse((self.state / m.RETRY_FILE).exists())

    def test_clear_removes_only_installer_outputs(self):
        installer_outputs(self.drive)
        other = self.drive / "Program Files (x86)" / "Other"
        other.mkdir()
        (other / "keep.txt").write_text("k")
        (self.state / "install-transaction.txt").write_text("STARTED\n")
        (self.state / "install-status.txt").write_text("INSTALL_FAILED_ORIGINAL_INSTALLER_RC_124\n")
        wine = []
        n = m.clear_failed_install(self.state, {"PATH": "/usr/bin"},
                                   run=lambda args, **k: wine.append((args, k["env"]["WINEPREFIX"])))
        self.assertEqual(n, 3)
        self.assertEqual([a for a, _ in wine], [["wineserver", "-k"], ["wineserver", "-w"]])
        self.assertTrue(all(p == str(self.state / "prefix") for _, p in wine))
        self.assertFalse((self.state / "install-transaction.txt").exists())
        self.assertTrue((other / "keep.txt").is_file())
        self.assertTrue((self.drive / "windows/system32/kernel32.dll").is_file())
        self.assertEqual(m.supervisor.installation(self.state), ("FRESH", None))

if __name__ == "__main__":
    unittest.main()
