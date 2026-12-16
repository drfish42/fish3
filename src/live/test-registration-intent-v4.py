import importlib.util
import sys
import unittest
from pathlib import Path
spec = importlib.util.spec_from_file_location("intent", Path(__file__).with_name("registration-intent-v4.py"))
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)

class Tests(unittest.TestCase):
    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "INTENT_STATE_MISSING"):
            m.decide(None, None)
        self.assertEqual(m.decide(None, None, fresh=True).action, "NO_SUBMISSION")
        self.assertEqual(m.decide(m.Intent("commercial", 4), None), m.Decision(m.Intent("commercial", 4), "NATIVE_ONLY"))
    def test_generation_alone(self):
        with self.assertRaisesRegex(ValueError, "INTENT_GENERATION_WITHOUT_COMMERCIAL"):
            m.decide(m.Intent("demo"), (True, None, 7, {}))
    def test_consent(self):
        self.assertEqual(m.decide(m.Intent("demo"), (False, "commercial", 7, {})), m.Decision(m.Intent("commercial", 1), "NATIVE_ONLY"))
        self.assertEqual(m.decide(m.Intent("commercial", 4), (False, None, 7, {})), m.Decision(m.Intent("commercial", 4), "NATIVE_ONLY"))
    def test_downgrade(self):
        old = m.Intent("commercial", 4)
        self.assertEqual(m.decide(old, (True, "demo", None, {})), m.Decision(old, "DOWNGRADE_REFUSED"))
        self.assertEqual(m.decide(old, (True, None, 3, {})), m.Decision(old, "GENERATION_REGRESSION"))
    def test_probe(self):
        old = m.Intent("commercial", 4)
        self.assertEqual(m.decide(old, (True, None, None, {})), m.Decision(old, "COMMERCIAL_PROBE"))
        self.assertEqual(m.decide(old, (True, None, 7, {})), m.Decision(m.Intent("commercial", 7), "COMMERCIAL_PROBE"))
    def test_demo(self):
        self.assertEqual(m.decide(None, (True, None, None, {}), fresh=True).action, "DEMO_ALLOWED")
    def test_corrupt(self):
        for old in (m.Intent("demo", 1), m.Intent("commercial", 0), m.Intent("commercial", True)):
            with self.assertRaisesRegex(ValueError, "INTENT_STATE_INVALID"):
                m.decide(old, None)


    def test_persistent_roundtrip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(m.load_intent(directory))
            self.assertEqual(m.prepare_intent(directory, (True, "commercial", 4, {}), fresh=True),
                             m.Decision(m.Intent("commercial", 4), "COMMERCIAL_PROBE"))
            self.assertEqual(m.load_intent(directory), m.Intent("commercial", 4))
            self.assertEqual(m.prepare_intent(directory, None).action, "NATIVE_ONLY")
            self.assertEqual(m.prepare_intent(directory, (True, "demo", None, {})).action, "DOWNGRADE_REFUSED")
            self.assertEqual(m.prepare_intent(directory, (True, None, 2, {})).action, "GENERATION_REGRESSION")
            self.assertEqual(m.load_intent(directory), m.Intent("commercial", 4))
            self.assertEqual(m.prepare_intent(directory, (True, None, 5, {})).intent, m.Intent("commercial", 5))
            self.assertEqual(m.load_intent(directory), m.Intent("commercial", 5))

    def test_missing_and_corrupt_storage(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "INTENT_STATE_MISSING"):
                m.prepare_intent(directory, (True, "demo", None, {}))
            path = Path(directory) / m.INTENT_FILE
            for raw in (b"", b"commercial 00\n", b"commercial 100\n", b"demo 1\n", b"demo 0\nextra", b"x"*100):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "INTENT_STATE_INVALID"):
                    m.prepare_intent(directory, None, fresh=True)
                self.assertEqual(path.read_bytes(), raw)

    def test_atomic_write_failure(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            m.prepare_intent(directory, (True, "commercial", 1, {}), fresh=True)
            with patch.object(m.os, "replace", side_effect=OSError("synthetic")):
                with self.assertRaisesRegex(ValueError, "INTENT_STATE_WRITE_FAILED"):
                    m.prepare_intent(directory, (True, None, 2, {}))
            self.assertEqual(m.load_intent(directory), m.Intent("commercial", 1))
            self.assertEqual(list(Path(directory).iterdir()), [Path(directory) / m.INTENT_FILE])

    def test_no_action_on_uncertain_flush(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            m.prepare_intent(directory, (True, "commercial", 1, {}), fresh=True)
            with patch.object(m.os, "fsync", side_effect=[None, OSError("synthetic directory fsync")]):
                with self.assertRaisesRegex(ValueError, "INTENT_STATE_WRITE_FAILED"):
                    m.prepare_intent(directory, (True, None, 2, {}))
            # Rename already happened; no action returned. Recovery rereads,
            # rather than rolling back to demo or guessing about the write.
            self.assertEqual(m.load_intent(directory), m.Intent("commercial", 2))
            self.assertEqual(m.prepare_intent(directory, None).action, "NATIVE_ONLY")

    def test_unchanged_no_write(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            m.prepare_intent(directory, (True, "commercial", 1, {}), fresh=True)
            with patch.object(m.os, "replace", side_effect=AssertionError("unexpected write")):
                self.assertEqual(m.prepare_intent(directory, None).action, "NATIVE_ONLY")

if __name__ == "__main__":
    unittest.main()
