from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from installation import Installation
from test_target_policy import TARGET
import upgrade_console


class UpgradeConsoleTests(unittest.TestCase):
    def test_requires_exact_upgrade_token(self):
        item = Installation(TARGET, "fixture", "release")
        for tokens, expected in (
            ([""], None),
            (["1", "ERASE " + TARGET.persistent_id], None),
            (["1", "UPGRADE 1"], item),
        ):
            with patch("builtins.input", side_effect=tokens), patch("builtins.print"):
                self.assertEqual(upgrade_console.confirm((item,)), expected)

    def test_unmount_failure_does_not_remove_contents(self):
        with (
            patch.object(upgrade_console.tempfile, "mkdtemp", return_value="/run/temporary"),
            patch.object(upgrade_console.subprocess, "run",
                         side_effect=[None, subprocess.CalledProcessError(32, "umount")]),
            patch.object(upgrade_console.os, "rmdir") as remove,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                with upgrade_console.release_mount(Path("/dev/unused"), "rw") as mount:
                    self.assertEqual(mount, Path("/run/temporary"))
            remove.assert_not_called()
