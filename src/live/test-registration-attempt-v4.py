#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os

spec = importlib.util.spec_from_file_location("guard", Path(__file__).with_name("registration-attempt-v4.py"))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

class AttemptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.calls = []

    def release(self):
        self.assertEqual((self.state / guard.NAME).read_bytes(), guard.TOKEN)
        self.calls.append("release")
        return "SUBMITTED"

    def attempt(self, category="READY", release=None):
        return guard.attempt(self.state, confirm_dialog=lambda: category,
                             release_input=release or self.release)

    def test_first_attempt(self):
        self.assertEqual(self.attempt(), "REGISTRATION_SUBMITTED")
        self.assertEqual(self.calls, ["release"])
        self.assertEqual((self.state / guard.NAME).stat().st_mode & 0o777, 0o600)

    def test_no_dialog(self):
        self.assertEqual(self.attempt("ABSENT"), "REGISTRATION_DIALOG_ABSENT")
        self.assertFalse((self.state / guard.NAME).exists())
        self.assertEqual(self.calls, [])

    def test_ambiguous_or_failed_dialog(self):
        for category in ("AMBIGUOUS", "FAILED"):
            self.assertEqual(self.attempt(category), "REGISTRATION_DIALOG_" + category)
            self.assertFalse((self.state / guard.NAME).exists())
        self.assertEqual(self.calls, [])

    def test_subsequent_attempt_skips_even_dialog_probe(self):
        self.attempt()
        def unexpected():
            self.fail("dialog or input called")
        self.assertEqual(guard.attempt(self.state, confirm_dialog=unexpected,
                         release_input=unexpected), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_rejected_or_changed_or_failed_blocks_retry(self):
        for category in ("REJECTED", "CHANGED", "FAILED"):
            with tempfile.TemporaryDirectory() as directory:
                self.assertEqual(guard.attempt(directory, confirm_dialog=lambda: "READY",
                    release_input=lambda: category), "REGISTRATION_" + category)
                self.assertEqual(guard.attempt(directory, confirm_dialog=lambda: "READY",
                    release_input=lambda: self.fail()), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_interruption_after_claim(self):
        def interrupted():
            raise RuntimeError("synthetic interruption")
        with self.assertRaises(RuntimeError):
            self.attempt(release=interrupted)
        self.assertEqual(self.attempt(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_partial_claim_blocks(self):
        (self.state / guard.NAME).touch()
        self.assertEqual(self.attempt(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_dangling_symlink_blocks(self):
        (self.state / guard.NAME).symlink_to(self.state / "nonexistent")
        self.assertEqual(self.attempt(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_sync_error_never_releases(self):
        with patch.object(guard.os, "fsync", side_effect=OSError("synthetic")):
            with self.assertRaises(guard.AttemptError):
                self.attempt()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.attempt(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_invalid_protocol(self):
        with self.assertRaises(guard.AttemptError):
            self.attempt("UNRECOGNIZED")
        self.assertFalse((self.state / guard.NAME).exists())
        with self.assertRaises(guard.AttemptError):
            self.attempt(release=lambda: "UNRECOGNIZED")
        self.assertEqual(self.attempt(), "REGISTRATION_PREVIOUS_ATTEMPT")

    def test_exclusive_claim(self):
        self.assertTrue(guard.reserve(self.state))
        self.assertFalse(guard.reserve(self.state))

if __name__ == "__main__":
    unittest.main()
