import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prepared_disk
from test_target_policy import SOURCE, TARGET


class PreparedDiskTests(unittest.TestCase):
    def test_copy_verified_and_untouched_sentinels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = root / "template"
            template.write_bytes(b"prepared" * 1024)
            installed = root / "target"
            sentinel = root / "sentinel"
            sentinel.write_bytes(b"unrelated")
            expected = hashlib.sha256(template.read_bytes()).hexdigest()
            with prepared_disk.verified_template(template, 8192, expected) as source, installed.open("w+b") as target:
                prepared_disk.copy_and_verify(source, target, 8192, expected)
            self.assertEqual(installed.read_bytes(), template.read_bytes())
            self.assertEqual(sentinel.read_bytes(), b"unrelated")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                with prepared_disk.verified_template(template, 8192, "0" * 64):
                    self.fail("bad bytes accepted")

    def test_rejects_source_before_opening_any_device(self):
        with patch.object(prepared_disk.os, "open", side_effect=AssertionError("unexpected open")):
            with self.assertRaisesRegex(ValueError, "unsafe target"):
                prepared_disk.install(SOURCE, SOURCE, "unused", "", lambda *args: True)
