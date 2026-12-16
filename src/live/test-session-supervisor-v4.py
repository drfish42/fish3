import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("session_v4", Path(__file__).with_name("session-supervisor-v4.py"))
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


# Pre-2026-12-03 shipped defaults (accept_eula=false, registration=demo). Still
# found on existing USBs and installs, so the native-installer and legacy
# consent paths keep their coverage independent of today's stock file.
LEGACY_STOCK = (b"[provisioning]\r\naccept_eula=false\r\nregistration=demo\r\n"
                b"[preferences]\r\ncrystal=digital_clock\r\nrenderer=auto\r\n")

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.config = Path(self.tmp.name) / "config"
        self.drive = self.state / "prefix/drive_c"
        self.drive.mkdir(parents=True)
        self.config.mkdir()
        (self.state / "wine-prepared.txt").write_text("FISHTANK_WINE_PREPARED_V1\n")
        self.ini = self.config / "settings.ini"

    def session(self, **kw):
        return m.Session(self.state, self.config, verify_state=kw.get("verify_state", lambda _: True),
                         verify_config=kw.get("verify_config", lambda _: True))

    def settings(self, mode="commercial", generation=None):
        self.ini.write_text("[provisioning]\naccept_eula=true\nregistration=" + mode + "\n" +
                            (f"registration_attempt={generation}\n" if generation is not None else "") +
                            "[preferences]\nmusic=true\n")

    def installed(self):
        (self.drive / "MarineAquarium3.scr").write_bytes(b"synthetic")
        (self.state / "install-transaction.txt").write_text("COMPLETE\n")

    def test_fresh_demo_and_lock(self):
        self.settings("demo")
        with self.session() as s:
            self.assertIsNotNone(s.lock_fd)
            with self.assertRaisesRegex(ValueError, "SESSION_LOCK_UNAVAILABLE"):
                with self.session():
                    pass
            p = s.prepare()
            self.assertEqual((p.stage, p.decision.action, p.options), ("FRESH", "DEMO_ALLOWED", {"music": True}))
        self.assertIsNone(s.lock_fd)
        with self.assertRaisesRegex(ValueError, "SESSION_LOCK_REQUIRED"):
            s.prepare()

    def test_native_installer_completion_enables_stock_demo(self):
        self.ini.write_bytes(LEGACY_STOCK)
        with self.session() as session:
            fresh = session.prepare(native_setup=True)
            self.assertFalse(fresh.consent)
            self.assertEqual(fresh.decision.action, "NO_SUBMISSION")
            self.installed()
            self.assertFalse(session.prepare(native_setup=True).consent)
            (self.state / "native-installer-completed.txt").write_text("COMPLETED\n")
            self.assertEqual(session.prepare(native_setup=True).decision.action, "DEMO_ALLOWED")

    def test_current_stock_ini_requires_consent_without_a_key(self):
        self.ini.write_bytes(Path(__file__).with_name("settings.ini").read_bytes())
        with self.session() as session:
            fresh = session.prepare(native_setup=True)
            self.assertFalse(fresh.consent)
            self.assertEqual(fresh.decision.action, "NO_SUBMISSION")
            self.installed()
            (self.state / "native-installer-completed.txt").write_text("COMPLETED\n")
            fresh = session.prepare(native_setup=True)
            self.assertTrue(fresh.consent)
            self.assertEqual(fresh.decision.action, "DEMO_ALLOWED")
            self.assertEqual(m.intent.load_intent(self.state), m.intent.Intent("demo"))

    def test_current_stock_ini_with_a_key_takes_the_commercial_path(self):
        self.ini.write_bytes(Path(__file__).with_name("settings.ini").read_bytes())
        (self.ini.parent / "license.txt").write_bytes(b"SYNTHETIC-KEY-0000\r\n")
        with self.session() as session:
            fresh = session.prepare(native_setup=True)
            self.assertFalse(fresh.consent)
            self.assertEqual(fresh.decision.action, "NATIVE_ONLY")
            self.installed()
            (self.state / "native-installer-completed.txt").write_text("COMPLETED\n")
            self.assertEqual(session.prepare(native_setup=True).decision.action, "COMMERCIAL_PROBE")
        self.assertEqual(m.intent.load_intent(self.state), m.intent.Intent("commercial", 1))

    def stock_demo_installed(self):
        """Fresh stock setup (records demo intent), native installer completed, installed."""
        self.ini.write_bytes(LEGACY_STOCK)
        with self.session() as session:
            session.prepare(native_setup=True)
        self.installed()
        (self.state / "native-installer-completed.txt").write_text("COMPLETED\n")

    def exporter(self, seconds):
        """Stand-in for export-config-log: holds the export lock exclusively while the
        config mount is unavailable (unmounted / remounted writable), then restores it."""
        import subprocess
        lock, flag = Path(self.tmp.name) / "export.lock", Path(self.tmp.name) / "exporting"
        code = ("import fcntl,sys,time,pathlib;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX);"
                "p=pathlib.Path(sys.argv[2]);p.touch();print('L',flush=True);time.sleep(float(sys.argv[3]));"
                "p.unlink()")
        child = subprocess.Popen([sys.executable, "-c", code, str(lock), str(flag), str(seconds)],
                                 stdout=subprocess.PIPE)
        self.addCleanup(lambda: (child.kill(), child.wait(), child.stdout.close()))
        child.stdout.readline()
        return lock, flag

    def test_installed_return_during_export_keeps_demo_consent(self):
        # Run 47082580770: the second installed settings return re-prepared while the
        # scheduled immediate export had the config unmounted, so consent was lost,
        # the decision became NO_SUBMISSION and MA3's TESTFISH prompt stayed open.
        self.stock_demo_installed()
        lock, flag = self.exporter(1.5)
        with patch.object(m, "EXPORT_LOCK", lock):
            with self.session(verify_config=lambda _: not flag.exists()) as session:
                prepared = session.prepare(native_setup=True)
        self.assertEqual((prepared.config_status, prepared.decision.action),
                         ("CONFIG_VALID", "DEMO_ALLOWED"))
        self.assertFalse(flag.exists())

    def test_export_lock_wait_is_bounded(self):
        self.stock_demo_installed()
        lock, flag = self.exporter(30)
        with patch.object(m, "EXPORT_LOCK", lock), patch.object(m, "EXPORT_WAIT", 0.5):
            with self.session(verify_config=lambda _: not flag.exists()) as session:
                prepared = session.prepare(native_setup=True)
        # Unchanged fail-closed behaviour when the exporter never finishes in time.
        self.assertEqual((prepared.config_status, prepared.decision.action),
                         ("CONFIG_UNAVAILABLE", "NO_SUBMISSION"))

    def test_no_export_lock_file_is_not_a_wait(self):
        self.settings("demo")
        with patch.object(m, "EXPORT_LOCK", Path(self.tmp.name) / "absent.lock"):
            with self.session() as session:
                self.assertEqual(session.prepare().decision.action, "DEMO_ALLOWED")

    def test_upgraded_legacy_demo_uses_only_its_previous_local_consent(self):
        self.settings("demo")
        deployment = self.config.parent / "deployment"
        deployment.mkdir()
        (deployment / "settings.ini").write_bytes(LEGACY_STOCK)
        with self.session() as session:
            session.prepare()
            self.installed()
            with patch.object(m, "CONFIG", self.config), patch.object(m, "DEPLOYMENT", deployment):
                self.assertEqual(session.prepare(native_setup=True).decision.action, "DEMO_ALLOWED")
                self.ini.unlink()
                self.assertEqual(session.prepare(native_setup=True).decision.action, "NO_SUBMISSION")

    def test_fresh_commercial_then_native(self):
        self.settings(generation=3)
        with self.session() as s:
            p = s.prepare()
            self.assertEqual(p.decision.action, "COMMERCIAL_PROBE")
            self.assertEqual(m.intent.load_intent(self.state), m.intent.Intent("commercial", 3))
        self.installed()
        self.ini.unlink()
        with self.session() as s:
            p = s.prepare()
            self.assertEqual((p.stage, p.config_status, p.decision.action, p.options),
                             ("INSTALLED", "CONFIG_MISSING", "NATIVE_ONLY", None))
            self.assertEqual(p.scr, self.drive / "MarineAquarium3.scr")

    def test_downgrade_and_bad_config(self):
        self.settings()
        with self.session() as s:
            s.prepare()
        self.installed()
        self.settings("demo")
        with self.session() as s:
            self.assertEqual(s.prepare().decision.action, "DOWNGRADE_REFUSED")
        self.ini.write_text("bad settings")
        with self.session() as s:
            p = s.prepare()
            self.assertEqual((p.config_status, p.decision.action), ("CONFIG_INVALID", "NATIVE_ONLY"))

    def test_unverified_mounts(self):
        self.settings()
        with self.assertRaisesRegex(ValueError, "SESSION_STATE_NOT_PERSISTENT"):
            with self.session(verify_state=lambda _: False):
                pass
        self.assertFalse((self.state / "session.lock").exists())
        with self.session(verify_config=lambda _: False) as s:
            with self.assertRaisesRegex(ValueError, "SESSION_INSTALL_CONSENT_REQUIRED"):
                s.prepare()
        self.assertIsNone(m.intent.load_intent(self.state))

    def test_missing_or_corrupt_established_intent(self):
        self.installed()
        self.settings()
        with self.session() as s:
            with self.assertRaisesRegex(ValueError, "INTENT_STATE_MISSING"):
                s.prepare()
        (self.state / m.intent.INTENT_FILE).write_text("corrupt")
        with self.session() as s:
            with self.assertRaisesRegex(ValueError, "INTENT_STATE_INVALID"):
                s.prepare()

    def test_partial_install_not_fresh(self):
        self.settings()
        (self.state / "install-transaction.txt").write_text("STARTED\n")
        with self.session() as s:
            with self.assertRaisesRegex(ValueError, "SESSION_PARTIAL_INSTALL"):
                s.prepare()
        self.assertIsNone(m.intent.load_intent(self.state))

    def test_write_failure_no_preparation(self):
        self.settings()
        with self.session() as s:
            with patch.object(m.intent.os, "replace", side_effect=OSError("synthetic")):
                with self.assertRaisesRegex(ValueError, "INTENT_STATE_WRITE_FAILED"):
                    s.prepare()
        self.assertIsNone(m.intent.load_intent(self.state))

    def test_installer_two_system_copies(self):
        self.settings("demo")
        with self.session() as s:
            s.prepare()
        (self.state / "install-transaction.txt").write_text("COMPLETE\n")
        for name in ("system32", "syswow64"):
            directory = self.drive / "windows" / name
            directory.mkdir(parents=True)
            (directory / "MarineAquarium3.scr").write_bytes(b"synthetic")
        with self.session() as s:
            self.assertEqual(s.prepare().scr, self.drive / "windows/syswow64/MarineAquarium3.scr")
        (self.drive / "windows/system32/MarineAquarium3.scr").write_bytes(b"")
        with self.session() as s:
            with self.assertRaisesRegex(ValueError, "SESSION_PARTIAL_INSTALL"):
                s.prepare()

if __name__ == "__main__":
    unittest.main()
