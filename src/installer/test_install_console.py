from contextlib import nullcontext
import unittest
from unittest.mock import Mock

from install_console import confirm_and_install
from test_target_policy import SOURCE, TARGET


class InstallConsoleTests(unittest.TestCase):
    def run_console(self, inputs, prepare):
        package = Mock(minimum_capacity=1)
        selected = confirm_and_install(
            package, lambda: (SOURCE, TARGET),
            lambda disks: next(disk for disk in disks if disk is SOURCE),
            Mock(), iter(inputs).__next__, prepare,
        )
        return selected, package

    def test_wrong_token_does_not_prepare_or_write(self):
        prepare = Mock()
        selected, package = self.run_console(["1", "ERASE WRONG"], prepare)
        self.assertIsNone(selected)
        prepare.assert_not_called()
        package.write.assert_not_called()

    def test_exact_token_writes_only_the_configured_package(self):
        configured = Mock()
        prepare = Mock(return_value=nullcontext(configured))
        selected, package = self.run_console(["1", "ERASE 1"], prepare)
        self.assertEqual(selected, TARGET)
        prepare.assert_called_once_with(package, SOURCE)
        package.write.assert_not_called()
        target, source, revalidate = configured.write.call_args.args
        self.assertEqual((target, source), (TARGET, SOURCE))
        self.assertTrue(revalidate(target, source))
