import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import releases


def fixture(path, contents):
    path.mkdir()
    files = {}
    for name in releases.PAYLOAD:
        data = f"{name} {contents}".encode()
        (path / name).write_bytes(data)
        files[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    data = json.dumps({"schema": 1, "state_abi": releases.STATE_ABI, "files": files}).encode()
    (path / releases.MANIFEST).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.root = directory / "os"
        (self.root / "releases").mkdir(parents=True)
        self.state = directory / "state"
        self.state.write_bytes(b"fixture Wine and MA3 state")
        self.old = directory / "old"
        self.new = directory / "new"
        self.old_id = fixture(self.old, "previous")
        self.new_id = fixture(self.new, "next")
        releases.stage(self.root, self.old, self.old_id)
        releases.select(self.root, "active", self.old_id)

    def test_upgrade_retry_and_rollback_leave_state_untouched(self):
        self.assertEqual(releases.upgrade(self.root, self.new, self.new_id), self.new_id)
        self.assertEqual(releases.upgrade(self.root, self.new, self.new_id), self.new_id)
        self.assertEqual(releases.resolve(self.root, "previous"), self.old_id)
        self.assertEqual(releases.rollback(self.root), self.old_id)
        self.assertEqual(releases.resolve(self.root, "active"), self.old_id)
        self.assertEqual(self.state.read_bytes(), b"fixture Wine and MA3 state")

    def test_partial_staging_does_not_switch_active_release(self):
        (self.new / releases.PAYLOAD[-1]).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            releases.upgrade(self.root, self.new, self.new_id)
        self.assertEqual(releases.resolve(self.root, "active"), self.old_id)
        self.assertFalse((self.root / "previous").exists())
        self.assertEqual(len(list((self.root / "releases").iterdir())), 1)

    def test_rollback_is_available_if_interrupted_at_activation(self):
        select = releases.select
        def interrupted(root, name, release_id):
            if name == "active":
                raise OSError("simulated interrupted activation")
            return select(root, name, release_id)
        with patch.object(releases, "select", interrupted):
            with self.assertRaises(OSError):
                releases.upgrade(self.root, self.new, self.new_id)
        self.assertEqual(releases.resolve(self.root, "active"), self.old_id)
        self.assertEqual(releases.resolve(self.root, "previous"), self.old_id)
        self.assertEqual(releases.upgrade(self.root, self.new, self.new_id), self.new_id)

    def test_boot_configuration_is_local_and_staged_before_selection(self):
        commands = "locally generated boot configuration"
        (self.new / "boot.cfg").write_text("untrusted input")
        releases.upgrade(self.root, self.new, self.new_id, boot_config=commands)
        staged = self.root / "active" / "boot.cfg"
        self.assertEqual(staged.read_text(), commands)
        with self.assertRaisesRegex(ValueError, "boot configuration mismatch"):
            releases.stage(self.root, self.new, self.new_id, boot_config="different")
        staged.write_text("tampered after activation")
        with self.assertRaisesRegex(ValueError, "boot configuration mismatch"):
            releases.upgrade(self.root, self.new, self.new_id, boot_config=commands)

    def test_rollback_accepts_corrupted_active_payload(self):
        releases.upgrade(self.root, self.new, self.new_id)
        (self.root / "active" / "vmlinuz").write_bytes(b"broken")
        self.assertEqual(releases.rollback(self.root), self.old_id)
        self.assertEqual(releases.resolve(self.root, "active"), self.old_id)

    def test_space_and_manifest_mismatch_fail_before_activation(self):
        with self.assertRaisesRegex(ValueError, "space"):
            releases.stage(self.root, self.new, self.new_id, free_bytes=0)
        with self.assertRaisesRegex(ValueError, "manifest checksum"):
            releases.upgrade(self.root, self.new, self.old_id[::-1])
        self.assertEqual(releases.resolve(self.root, "active"), self.old_id)
