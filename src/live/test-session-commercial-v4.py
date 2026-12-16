import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
spec = importlib.util.spec_from_file_location("commercial_v4", Path(__file__).with_name("session-commercial-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class CommercialTests(unittest.TestCase):
    def setUp(self):
        self.session = SimpleNamespace(lock_fd=9, state=Path("/unused"))
        self.app = Mock(pid=1234)
        self.app.poll.return_value = None
        self.app.wait.return_value = 0
        m.SUBMITTED_THIS_BOOT = False   # each test is a fresh boot

    def prep(self, action, mode="commercial"):
        return SimpleNamespace(options={}, decision=SimpleNamespace(
            intent=SimpleNamespace(mode=mode, generation=4), action=action))

    def test_transport_interface(self):
        args = m.command(self.session, self.prep("COMMERCIAL_PROBE"), 1234, "submit")
        self.assertEqual(args[-7:], ["submit", "--lock-fd", "9", "--app-pid", "1234", "--generation", "4"])
        self.assertEqual(m.command(self.session, self.prep("NATIVE_ONLY"), 1234, "probe")[-2:], ["--seconds", "30"])
        for action in ("NATIVE_ONLY", "DOWNGRADE_REFUSED", "GENERATION_REGRESSION"):
            with self.assertRaisesRegex(ValueError, "V4_COMMERCIAL_CONSENT_REQUIRED"):
                m.command(self.session, self.prep(action), 1234, "submit")

    def test_native_only_never_submits(self):
        with patch.object(m.subprocess, "Popen", return_value=self.app) as spawn, \
             patch.object(m, "launch_transport") as transport, \
             patch.object(m.life, "record"), patch.object(m.life, "stop"), \
             patch.object(m.subprocess, "run"):
            for action in ("NATIVE_ONLY", "DOWNGRADE_REFUSED", "GENERATION_REGRESSION"):
                transport.reset_mock()
                m.launch(self.session, Path("/unused.scr"), self.prep(action), {})
                transport.assert_called_once_with(self.session, unittest.mock.ANY, self.app, "probe", {})
            transport.reset_mock()
            m.launch(self.session, Path("/unused.scr"), self.prep("COMMERCIAL_PROBE"), {})
            self.assertEqual([c.args[3] for c in transport.call_args_list], ["submit", "probe"])
            self.assertEqual(spawn.call_args.args[0], ["wine", "/unused.scr", "/R"])

    def test_one_submit_per_boot_across_native_list_relaunch(self):
        """Owner t520 logs: the relaunch's second submit overwrote SUBMITTED with
        PREVIOUS_ATTEMPT. The second launch in the same boot only probes."""
        with patch.object(m.subprocess, "Popen", return_value=self.app), \
             patch.object(m, "launch_transport") as transport, \
             patch.object(m.life, "record"), patch.object(m.life, "stop"), \
             patch.object(m.subprocess, "run"):
            m.launch(self.session, Path("/unused.scr"), self.prep("COMMERCIAL_PROBE"), {})
            m.launch(self.session, Path("/unused.scr"), self.prep("COMMERCIAL_PROBE"), {})
            self.assertEqual([c.args[3] for c in transport.call_args_list], ["submit", "probe", "probe"])

    def test_demo_and_missing_lock_rejected(self):
        with self.assertRaisesRegex(ValueError, "V4_COMMERCIAL_SESSION_REQUIRED"):
            m.command(self.session, self.prep("DEMO_ALLOWED", "demo"), 1234, "submit")
        self.session.lock_fd = None
        with self.assertRaisesRegex(ValueError, "V4_COMMERCIAL_SESSION_REQUIRED"):
            m.command(self.session, self.prep("COMMERCIAL_PROBE"), 1234, "submit")

    def test_transport_inherits_lock_and_discards_output(self):
        helper = Mock()
        helper.poll.return_value = 0
        with patch.object(m.subprocess, "Popen", return_value=helper) as spawn:
            self.assertTrue(m.launch_transport(self.session, self.prep("COMMERCIAL_PROBE"), self.app, "submit", {}))
            self.assertEqual(spawn.call_args.kwargs["pass_fds"], (9,))
            self.assertEqual(spawn.call_args.kwargs["stdin"], m.subprocess.DEVNULL)
            self.assertEqual(spawn.call_args.kwargs["stdout"], m.subprocess.DEVNULL)
            self.assertEqual(spawn.call_args.kwargs["stderr"], m.subprocess.DEVNULL)

    def test_cancel_when_app_exits(self):
        self.app.poll.side_effect = [None, 0]
        helper = Mock(pid=5678)
        helper.poll.return_value = None
        with patch.object(m.subprocess, "Popen", return_value=helper), patch.object(m.os, "killpg") as kill:
            self.assertFalse(m.launch_transport(self.session, self.prep("COMMERCIAL_PROBE"), self.app, "submit", {}))
            kill.assert_called_once_with(5678, 15)
            helper.wait.assert_called_once_with(timeout=25)

if __name__ == "__main__":
    unittest.main()
