from pathlib import Path
import tempfile
import unittest

from initial_config import copy


class InitialConfigTests(unittest.TestCase):
    def test_copies_only_approved_files_and_preserves_existing_install(self):
        with tempfile.TemporaryDirectory() as work:
            source, target = (Path(work) / name for name in ("source", "target"))
            source.mkdir()
            target.mkdir()
            (source / "settings.ini").write_bytes(b"[preferences]\r\n")
            (source / "license.txt").write_bytes(b"OPAQUE-TEST-FIXTURE")
            (source / "unapproved.txt").write_text("ignore")
            copy(source, target)
            self.assertEqual({p.name for p in target.iterdir()}, {"settings.ini", "license.txt"})
            for p in target.iterdir():
                self.assertEqual(p.read_bytes(), (source / p.name).read_bytes())
            (source / "settings.ini").write_text("new defaults")
            with self.assertRaisesRegex(ValueError, "not empty"):
                copy(source, target)
            self.assertEqual((target / "settings.ini").read_bytes(), b"[preferences]\r\n")

    def test_never_follows_credential_symlinks(self):
        with tempfile.TemporaryDirectory() as work:
            source, target = (Path(work) / name for name in ("source", "target"))
            source.mkdir()
            target.mkdir()
            (source / "license.txt").symlink_to("/dev/null")
            with self.assertRaises(OSError):
                copy(source, target)
            self.assertFalse(list(target.iterdir()))
