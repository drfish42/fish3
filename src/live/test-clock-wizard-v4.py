"""Boot clock wizard (Claude, 2026-11-28): parsing, request format, root-side checks."""
import datetime
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

LIB = Path(__file__).resolve().parent

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, LIB / file)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m

wiz = load("fishtank_clock_wizard_v4", "clock-wizard-v4.py")
app = load("fishtank_clock_apply_v4", "clock-apply-v4.py")
UTC = datetime.timezone.utc

class Wizard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        # Later boot: the install finished earlier, so the clock prompt is offered.
        (self.state / "install-status.txt").write_text("INSTALL_COMPLETE\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_screen_turn(self):
        disp = self.state / "v4-display.txt"
        self.assertIsNone(wiz.screen_turn(self.state))  # no display record
        disp.write_text("V4_DISPLAY_ROTATION=auto\nV4_DISPLAY_AUTO=right\nV4_DISPLAY_RESULT=APPLIED\n"
                        "V4_DISPLAY_OUTPUT=Virtual-1\nV4_DISPLAY_SIZE=1920x480\nV4_DISPLAY_MODESWITCH=LOCKED\n")
        self.assertEqual(wiz.screen_turn(self.state), ("Virtual-1", "right"))
        disp.write_text("V4_DISPLAY_ROTATION=left\nV4_DISPLAY_RESULT=APPLIED\nV4_DISPLAY_OUTPUT=HDMI-1\n")
        self.assertEqual(wiz.screen_turn(self.state), ("HDMI-1", "left"))
        for text in ("V4_DISPLAY_ROTATION=auto\nV4_DISPLAY_AUTO=none\nV4_DISPLAY_RESULT=AUTO_LANDSCAPE\nV4_DISPLAY_OUTPUT=HDMI-1\n",
                     "V4_DISPLAY_ROTATION=normal\nV4_DISPLAY_RESULT=APPLIED\nV4_DISPLAY_OUTPUT=HDMI-1\n",
                     "V4_DISPLAY_ROTATION=right\nV4_DISPLAY_RESULT=FAILED\nV4_DISPLAY_OUTPUT=HDMI-1\n",
                     "V4_DISPLAY_ROTATION=right\nV4_DISPLAY_RESULT=APPLIED\nV4_DISPLAY_OUTPUT=NONE\n",
                     "V4_DISPLAY_ROTATION=right\nV4_DISPLAY_RESULT=APPLIED\nV4_DISPLAY_OUTPUT=a b;rm\n",
                     "V4_DISPLAY_ROTATION=NOT_REQUESTED\nV4_DISPLAY_RESULT=NOT_REQUESTED\nV4_DISPLAY_OUTPUT=HDMI-1\n"):
            disp.write_text(text)
            self.assertIsNone(wiz.screen_turn(self.state), text)
        # First boot (install not finished): never turned, the clock is only shown.
        disp.write_text("V4_DISPLAY_ROTATION=right\nV4_DISPLAY_RESULT=APPLIED\nV4_DISPLAY_OUTPUT=HDMI-1\n")
        (self.state / "install-status.txt").write_text("INSTALL_ORIGINAL_INSTALLER_STARTED\n")
        self.assertIsNone(wiz.screen_turn(self.state))
        (self.state / "install-status.txt").write_text("INSTALL_COMPLETE\n")
        out = subprocess.run([sys.executable, "-I", str(LIB / "clock-wizard-v4.py"), "--screen-turn"],
                             env={**os.environ, "FISHTANK_STATE": str(self.state)}, capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, "HDMI-1 right\n"))

    def test_install_done(self):
        self.assertTrue(wiz.install_done(self.state))
        for line, done in (("INSTALL_EXISTING_PRESERVED\n", True), ("INSTALL_ORIGINAL_INSTALLER_STARTED\n", False),
                           ("INSTALL_FAILED_WINEBOOT_RC_1\n", False), ("", False), ("INSTALL_COMPLETEX\n", False)):
            (self.state / "install-status.txt").write_text(line)
            self.assertEqual(wiz.install_done(self.state), done, line)
        (self.state / "install-status.txt").unlink()
        self.assertFalse(wiz.install_done(self.state))

    def test_first_boot_offers_no_change(self):
        (self.state / "install-status.txt").unlink()
        key = mock.Mock(return_value=True)
        with mock.patch.object(wiz, "key_within", key), mock.patch.object(wiz.time, "sleep"):
            self.assertEqual(wiz.main(self.state), 0)
        key.assert_not_called()
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=FIRST_BOOT_SKIPPED\n")
        self.assertFalse((self.state / "clock-request.txt").exists())

    def test_install_in_progress_offers_no_change(self):
        (self.state / "install-status.txt").write_text("INSTALL_ORIGINAL_INSTALLER_STARTED\n")
        with mock.patch.object(wiz, "key_within", return_value=True), mock.patch.object(wiz.time, "sleep"):
            wiz.main(self.state)
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=FIRST_BOOT_SKIPPED\n")

    def test_parse_utc(self):
        self.assertEqual(wiz.parse("2026-11-28 01:30", UTC), 1795829400)
        self.assertEqual(wiz.parse(" 2026-11-28 1:30\n", UTC), 1795829400)

    def test_parse_zone(self):
        tz = wiz.tzinfo("America/New_York")
        if tz is UTC:
            self.skipTest("no zoneinfo")
        self.assertEqual(wiz.parse("2026-11-28 01:30", tz), 1795829400 + 5 * 3600)

    def test_parse_rejects(self):
        for text in ("", "2026-13-01 00:00", "2026-11-28 25:00", "2026-11-28T01:30",
                     "1999-01-01 00:00", "2100-01-02 00:00", "now", "2026-11-28 01:30; rm"):
            self.assertIsNone(wiz.parse(text, UTC), text)

    def test_zone_from_last_boot(self):
        self.assertEqual(wiz.zone_name(self.state), "UTC")
        (self.state / "v4-time-zone.txt").write_text("V4_TIME_ZONE=HARDWARE_CLOCK\n")
        self.assertEqual(wiz.zone_name(self.state), "UTC")
        (self.state / "v4-time-zone.txt").write_text("V4_TIME_ZONE=../../etc/passwd\n")
        self.assertEqual(wiz.zone_name(self.state), "UTC")
        if Path("/usr/share/zoneinfo/America/New_York").is_file():
            (self.state / "v4-time-zone.txt").write_text("V4_TIME_ZONE=America/New_York\n")
            self.assertEqual(wiz.zone_name(self.state), "America/New_York")

    def test_request_line_and_stale_result_removed(self):
        (self.state / "clock-result.txt").write_text("old\n")
        wiz.write_request(self.state, 1795829400)
        self.assertEqual((self.state / "clock-request.txt").read_text(), "SET 1795829400\n")
        self.assertFalse((self.state / "clock-result.txt").exists())

    def test_no_key_times_out_and_records(self):
        with mock.patch.object(wiz, "key_within", return_value=False):
            self.assertEqual(wiz.main(self.state), 0)
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=TIMEOUT\n")
        self.assertFalse((self.state / "clock-request.txt").exists())

    def test_key_then_empty_line_cancels(self):
        with mock.patch.object(wiz, "key_within", return_value=True), \
             mock.patch.object(wiz, "read_line", return_value="\n"):
            wiz.main(self.state)
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=CANCELLED\n")

    def test_key_then_prompt_timeout_starts_aquarium(self):
        with mock.patch.object(wiz, "key_within", return_value=True), \
             mock.patch.object(wiz, "read_line", return_value=None):
            self.assertEqual(wiz.main(self.state), 0)
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=PROMPT_TIMEOUT\n")

    def test_valid_entry_writes_request(self):
        with mock.patch.object(wiz, "key_within", return_value=True), \
             mock.patch.object(wiz, "read_line", return_value="2026-11-28 01:30\n"), \
             mock.patch.object(wiz, "wait_result", return_value="V4_CLOCK_SET=2026-11-28T01:30Z\n"), \
             mock.patch.object(wiz.time, "sleep"):
            wiz.main(self.state)
        self.assertEqual((self.state / "clock-request.txt").read_text(), "SET 1795829400\n")
        self.assertEqual((self.state / "v4-clock-wizard.txt").read_text(), "V4_CLOCK_WIZARD=REQUESTED\n")

class Apply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def req(self, data):
        (self.state / "clock-request.txt").write_bytes(data)
        return app.read_request(self.state)

    def test_request_grammar(self):
        self.assertEqual(self.req(b"SET 1795829400\n"), 1795829400)
        self.assertFalse((self.state / "clock-request.txt").exists())
        for bad in (b"SET 1795829400 x\n", b"SET 999\n", b"SET 0000000000\n", b"SET 9999999999\n",
                    b"set 1795829400\n", b"SET 1795829400\n\n", b"SET @1795829400\n"):
            self.assertIsNone(self.req(bad), bad)

    def test_absent_request_leaves_result(self):
        self.assertEqual(app.read_request(self.state), "ABSENT")

    def test_symlink_request_not_followed(self):
        target = self.state / "target"
        target.write_bytes(b"SET 1795829400\n")
        os.symlink(target, self.state / "clock-request.txt")
        self.assertIsNone(app.read_request(self.state))

    def test_fixed_commands(self):
        calls = []
        def run(args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0)
        hw = self.state / "hwclock"
        hw.write_text("")
        lines = app.apply(1795829400, run, hwclock=str(hw))
        self.assertEqual(calls, [["/usr/bin/date", "-u", "-s", "@1795829400"], [str(hw), "-w"]])
        self.assertEqual(lines, ["V4_CLOCK_SET=2026-11-28T01:30Z", "V4_RTC_WRITE=PASS"])

    def test_missing_hwclock_and_date_failure(self):
        ok = lambda a, **k: subprocess.CompletedProcess(a, 0)
        self.assertEqual(app.apply(1795829400, ok, hwclock="/nonexistent")[-1], "V4_RTC_WRITE=UNAVAILABLE")
        bad = lambda a, **k: subprocess.CompletedProcess(a, 1)
        self.assertEqual(app.apply(1795829400, bad), ["V4_CLOCK_SET=FAILED"])

    def test_result_replaces_planted_link(self):
        victim = self.state / "victim"
        victim.write_text("keep\n")
        os.symlink(victim, self.state / "clock-result.txt")
        app.write_result(self.state, ["V4_CLOCK_SET=REJECTED"])
        self.assertEqual(victim.read_text(), "keep\n")
        self.assertEqual((self.state / "clock-result.txt").read_text(), "V4_CLOCK_SET=REJECTED\n")

if __name__ == "__main__":
    unittest.main()
