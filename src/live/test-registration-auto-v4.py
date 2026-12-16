"""registration=auto (owner request 2026-12-03): key in license.txt means the
commercial path, otherwise TESTFISH. Decided from the file size only."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

sup = load("sup_auto", "session-supervisor-v4.py")
prefs = sup.preferences
Intent = sup.intent.Intent

class Auto(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.config = Path(self.dir.name)
        self.doc = (True, "auto", None, {})

    def tearDown(self):
        self.dir.cleanup()

    def test_parser_accepts_auto_with_optional_attempt(self):
        self.assertEqual(prefs.parse_document(b"[provisioning]\naccept_eula=true\nregistration=auto\n")[1], "auto")
        self.assertEqual(prefs.parse_document(b"[provisioning]\nregistration=auto\nregistration_attempt=2\n")[2], 2)
        with self.assertRaises(ValueError):
            prefs.parse_document(b"[provisioning]\nregistration=automatic\n")

    def test_empty_or_blank_saved_file_is_demo(self):
        self.assertEqual(sup.resolve_auto(self.doc, self.config, None)[1], "demo")      # absent
        for blank in (b"", b"\r\n", b"\xef\xbb\xbf\r\n"):
            (self.config / "license.txt").write_bytes(blank)
            self.assertEqual(sup.resolve_auto(self.doc, self.config, None)[1], "demo")

    def test_key_means_commercial_and_keeps_attempt(self):
        (self.config / "license.txt").write_bytes(b"SYNTHETIC-KEY-0000\r\n")
        self.assertEqual(sup.resolve_auto((True, "auto", 3, {}), self.config, Intent("demo")),
                         (True, "commercial", 3, {}))

    def test_demo_resolution_drops_attempt_so_policy_stays_valid(self):
        self.assertEqual(sup.resolve_auto((True, "auto", 3, {}), self.config, None), (True, "demo", None, {}))
        decision = sup.intent.decide(Intent("demo"), sup.resolve_auto((True, "auto", 3, {}), self.config, None))
        self.assertEqual(decision.action, "DEMO_ALLOWED")

    def test_never_downgrades_commercial_install(self):
        self.assertEqual(sup.resolve_auto(self.doc, self.config, Intent("commercial", 1))[1], "commercial")

    def test_symlinked_credential_is_not_trusted(self):
        target = self.config / "elsewhere.txt"
        target.write_bytes(b"SYNTHETIC-KEY-0000\r\n")
        os.symlink(target, self.config / "license.txt")
        self.assertFalse(sup.credential_present(self.config))

    def test_presence_check_never_reads_the_credential(self):
        key = self.config / "license.txt"
        key.write_bytes(b"SYNTHETIC-KEY-0000\r\n")
        key.chmod(0)          # unreadable: lstat still works, open would fail
        try:
            self.assertTrue(sup.credential_present(self.config))
        finally:
            key.chmod(0o600)

if __name__ == "__main__":
    unittest.main()
