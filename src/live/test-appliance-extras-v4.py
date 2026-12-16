import importlib.util
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("extras", Path(__file__).with_name("appliance-extras-v4.py"))
extras = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extras)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.refresh = extras.DailyRefresh(self.state, "01:30")

    def test_defer_dialog_then_claim_across_dst_fold_and_reboot(self):
        self.assertFalse(self.refresh.observe(datetime(2026, 11, 1, 1, 29)))
        self.assertTrue(self.refresh.observe(datetime(2026, 11, 1, 1, 30)))
        app = SimpleNamespace(poll=lambda: None)
        with patch.object(extras.subprocess, "run", return_value=SimpleNamespace(returncode=9)):
            self.assertFalse(self.refresh.request(app, ["scheduled-close"], {}))
        self.assertTrue(self.refresh.observe(datetime(2026, 11, 1, 1, 36)))
        with patch.object(extras.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
            self.assertTrue(self.refresh.request(app, ["scheduled-close"], {}))
        self.assertFalse(self.refresh.observe(datetime(2026, 11, 1, 1, 29, fold=1)))
        self.assertFalse(self.refresh.observe(datetime(2026, 11, 1, 1, 30, fold=1)))
        after_boot = extras.DailyRefresh(self.state, "01:30")
        self.assertFalse(after_boot.observe(datetime(2026, 11, 1, 1, 29)))
        self.assertFalse(after_boot.observe(datetime(2026, 11, 1, 1, 31)))

    def test_midnight_and_clock_jump(self):
        refresh = extras.DailyRefresh(self.state, "00:00")
        self.assertFalse(refresh.observe(datetime(2026, 11, 28, 23, 59, 49)))
        self.assertTrue(refresh.observe(datetime(2026, 11, 29, 0, 0, 4)))
        self.assertFalse(refresh.observe(datetime(2036, 11, 29, 0, 0, 4)))

    def test_uncertain_helper_preserves_claim_and_does_not_force_app(self):
        app = SimpleNamespace(poll=lambda: None)
        self.refresh.observe(datetime(2026, 11, 1, 1, 29))
        self.assertTrue(self.refresh.observe(datetime(2026, 11, 1, 1, 30)))
        with patch.object(extras.subprocess, "run", side_effect=extras.subprocess.TimeoutExpired("wine", 5)):
            self.assertFalse(self.refresh.request(app, ["scheduled-close"], {}))
        self.assertEqual(self.refresh.path.read_text(), "2026-11-01\n")
        self.assertFalse(self.refresh.observe(datetime(2026, 11, 1, 1, 31)))


if __name__ == "__main__":
    unittest.main()
