"""rotation= session option and display-mode lock (Claude, 2026-11-27, Rock Pi X owner report).

The HSD088IPW1-B00 bar panel reports itself as 480x1920 portrait, and went black
when MA3 switched the screen mode. rotation turns the X screen after the silent install, before MA3 starts;
the lock stops MA3 from switching modes. Neither ever fails the session.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("lifecycle_display_v4", Path(__file__).with_name("session-lifecycle-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
prefs = m.supervisor.preferences

PORTRAIT = ("Screen 0: minimum 320 x 200, current 480 x 1920, maximum 16384 x 16384\n"
            "HDMI-1 connected primary 480x1920+0+0 (normal left inverted right x axis y axis) 0mm x 0mm\n"
            "   480x1920      60.00*+\n"
            "DP-1 disconnected (normal left inverted right x axis y axis)\n")
LANDSCAPE = PORTRAIT.replace("current 480 x 1920", "current 1920 x 480")

def doc(line):
    return ("[provisioning]\r\naccept_eula=true\r\nregistration=demo\r\n[preferences]\r\n"
            "crystal=digital_clock\r\n" + line).encode()

class FakeRun:
    def __init__(self, rotate_rc=0, raise_on=None):
        self.calls, self.rotated, self.rotate_rc, self.raise_on = [], False, rotate_rc, raise_on

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if self.raise_on and self.raise_on in args:
            raise subprocess.TimeoutExpired(args, 1)
        if "--rotate" in args:
            self.rotated = self.rotate_rc == 0
            return SimpleNamespace(returncode=self.rotate_rc, stdout="")
        return SimpleNamespace(returncode=0, stdout=LANDSCAPE if self.rotated else PORTRAIT)

class Parser(unittest.TestCase):
    def test_accepts_rotations(self):
        for value in ("normal", "left", "right", "inverted", " Left "):
            _, _, _, opts = prefs.parse_document(doc("rotation=" + value + "\r\n"))
            self.assertEqual(opts["rotation"], value.strip().lower())

    def test_other_values_are_skipped(self):
        for bad in ("90", "portrait", "left;rm", ""):
            _, _, _, opts = prefs.parse_document(doc("rotation=" + bad + "\r\n"))
            self.assertNotIn("rotation", opts, bad)
            self.assertEqual(prefs.parse_document.ignored, ("rotation",))

    def test_never_a_registry_operation(self):
        changed, _ = prefs.plan({"rotation": "left", "bubbles": False})
        self.assertNotIn("rotation", repr(prefs.operations(changed)))

class Display(unittest.TestCase):
    def test_rotates_first_connected_output(self):
        run = FakeRun()
        lines = m.display({"rotation": "left"}, run)
        self.assertIn(["xrandr", "--output", "HDMI-1", "--rotate", "left"], run.calls)
        self.assertEqual(lines, ["V4_DISPLAY_ROTATION=left", "V4_DISPLAY_REFRESH=UNCHANGED", "V4_DISPLAY_RESULT=APPLIED",
                                 "V4_DISPLAY_OUTPUT=HDMI-1", "V4_DISPLAY_SIZE=1920x480"])

    def test_not_requested_never_rotates(self):
        run = FakeRun()
        lines = m.display({}, run)
        self.assertFalse(any("--rotate" in c for c in run.calls))
        self.assertIn("V4_DISPLAY_RESULT=NOT_REQUESTED", lines)
        self.assertIn("V4_DISPLAY_SIZE=480x1920", lines)

    def test_failure_is_recorded_not_raised(self):
        self.assertIn("V4_DISPLAY_RESULT=FAILED", m.display({"rotation": "right"}, FakeRun(rotate_rc=1)))
        self.assertEqual(m.display({"rotation": "left"}, FakeRun(raise_on="--query")),
                         ["V4_DISPLAY_ROTATION=left", "V4_DISPLAY_RESULT=UNAVAILABLE"])

    def test_no_connected_output(self):
        run = lambda args, **k: SimpleNamespace(returncode=0, stdout="Screen 0: current 1024 x 768\nVirtual-1 disconnected\n")
        self.assertIn("V4_DISPLAY_RESULT=NO_OUTPUT", m.display({"rotation": "left"}, run))

class Persistence(unittest.TestCase):
    def test_previous_rotation_used_without_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(m.previous_rotation(state), {})
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=left", "V4_DISPLAY_RESULT=APPLIED")
            self.assertEqual(m.previous_rotation(state), {"rotation": "left"})
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=NOT_REQUESTED")
            self.assertEqual(m.previous_rotation(state), {})

class Lock(unittest.TestCase):
    def test_lock_sets_wine_usexrandr_off(self):
        seen = []
        line = m.lock_display_mode({"WINEPREFIX": "/x"}, lambda args, **k: seen.append(args) or SimpleNamespace(returncode=0))
        self.assertEqual(line, "V4_DISPLAY_MODESWITCH=LOCKED")
        self.assertEqual(seen[0][:3], ["wine", "reg", "add"])
        self.assertIn("HKCU\\Software\\Wine\\X11 Driver", seen[0])
        self.assertEqual(seen[0][seen[0].index("/v") + 1], "UseXRandR")
        self.assertEqual(seen[0][seen[0].index("/d") + 1], "N")
        # XVidMode fallback is also off, so MA3 cannot switch modes through it.
        self.assertEqual(seen[1][seen[1].index("/v") + 1], "UseXVidMode")
        self.assertEqual(seen[1][seen[1].index("/d") + 1], "N")

    def test_partial_lock_is_not_reported_locked(self):
        codes = iter([0, 1])
        line = m.lock_display_mode({}, lambda args, **k: SimpleNamespace(returncode=next(codes)))
        self.assertEqual(line, "V4_DISPLAY_MODESWITCH=LOCK_FAILED")

    def test_lock_failure_is_recorded(self):
        def boom(args, **k):
            raise OSError
        self.assertEqual(m.lock_display_mode({}, boom), "V4_DISPLAY_MODESWITCH=LOCK_FAILED")

class LockChoice(unittest.TestCase):
    def test_parser_and_default(self):
        _, _, _, opts = prefs.parse_document(doc("lock_resolution=false\r\n"))
        self.assertIs(opts["lock_resolution"], False)
        self.assertNotIn("lock_resolution", prefs.parse_document(doc("lock_resolution=maybe\r\n"))[3])
        self.assertNotIn("lock_resolution", repr(prefs.operations(prefs.plan({"lock_resolution": False})[0])))
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            # Ordinary monitor (no rotation): MA3 keeps its own mode choice by default.
            self.assertFalse(m.lock_wanted({}, state))
            land = ("V4_DISPLAY_RESULT=APPLIED", "V4_DISPLAY_SIZE=1920x480")
            port = ("V4_DISPLAY_RESULT=APPLIED", "V4_DISPLAY_SIZE=1080x1920")
            # Turned to landscape (bar panel): locked. Turned to portrait (owner NUC
            # projector): left unlocked, because a locked portrait screen breaks MA3.
            self.assertTrue(m.lock_wanted({"rotation": "right"}, state, land))
            self.assertTrue(m.lock_wanted({"rotation": "normal"}, state, ("V4_DISPLAY_SIZE=1280x800",)))
            self.assertFalse(m.lock_wanted({"rotation": "right"}, state, port))
            self.assertTrue(m.lock_wanted({"rotation": "auto"}, state, land))
            self.assertFalse(m.lock_wanted({"rotation": "auto"}, state, ("V4_DISPLAY_RESULT=AUTO_LANDSCAPE", "V4_DISPLAY_SIZE=3440x1440")))
            # A chosen mode on a landscape monitor (t520): locked so MA3 stays there.
            self.assertTrue(m.lock_wanted({"rotation": "auto", "resolution": "2560x1080"}, state,
                                          ("V4_DISPLAY_MODE=APPLIED", "V4_DISPLAY_RESULT=AUTO_LANDSCAPE", "V4_DISPLAY_SIZE=2560x1080")))
            self.assertFalse(m.lock_wanted({"resolution": "2560x1080"}, state,
                                           ("V4_DISPLAY_MODE=UNAVAILABLE", "V4_DISPLAY_SIZE=3440x1440")))
            self.assertFalse(m.lock_wanted({"rotation": "right", "lock_resolution": False}, state))
            self.assertTrue(m.lock_wanted({"lock_resolution": True}, state))
            self.assertFalse(m.lock_wanted(None, state))
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=right", "V4_DISPLAY_MODESWITCH=LOCKED")
            self.assertTrue(m.lock_wanted(None, state))
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=right", "V4_DISPLAY_MODESWITCH=ALLOWED")
            self.assertFalse(m.lock_wanted(None, state))

    def test_unlock_deletes_values(self):
        seen = []
        line = m.lock_display_mode({}, lambda args, **k: seen.append(args) or SimpleNamespace(returncode=1), lock=False)
        self.assertEqual(line, "V4_DISPLAY_MODESWITCH=ALLOWED")
        self.assertEqual([a[2] for a in seen], ["delete", "delete"])
        self.assertEqual(sorted(a[a.index("/v") + 1] for a in seen), ["UseXRandR", "UseXVidMode"])

class Auto(unittest.TestCase):
    def test_portrait_turns_right_and_locks(self):
        run = FakeRun()
        lines = m.display({"rotation": "auto"}, run)
        self.assertIn(["xrandr", "--output", "HDMI-1", "--rotate", "right"], run.calls)
        self.assertEqual(lines, ["V4_DISPLAY_ROTATION=auto", "V4_DISPLAY_REFRESH=UNCHANGED", "V4_DISPLAY_AUTO=right", "V4_DISPLAY_RESULT=APPLIED",
                                 "V4_DISPLAY_OUTPUT=HDMI-1", "V4_DISPLAY_SIZE=1920x480"])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(m.lock_wanted({"rotation": "auto"}, Path(tmp), lines))

    def test_landscape_untouched_and_unlocked(self):
        run = lambda args, **k: SimpleNamespace(returncode=0, stdout=LANDSCAPE)
        seen = []
        def rec(args, **k):
            seen.append(args); return run(args, **k)
        lines = m.display({"rotation": "auto"}, rec)
        self.assertFalse(any("--rotate" in c for c in seen))
        self.assertIn("V4_DISPLAY_AUTO=none", lines)
        self.assertIn("V4_DISPLAY_RESULT=AUTO_LANDSCAPE", lines)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(m.lock_wanted({"rotation": "auto"}, Path(tmp), lines))
            self.assertTrue(m.lock_wanted({"rotation": "auto", "lock_resolution": True}, Path(tmp), lines))

    def test_parser_accepts_auto_and_persists(self):
        _, _, _, opts = prefs.parse_document(doc("rotation=auto\r\n"))
        self.assertEqual(opts["rotation"], "auto")
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=auto", "V4_DISPLAY_AUTO=none")
            self.assertEqual(m.previous_rotation(state), {"rotation": "auto"})

WIDE = ("Screen 0: minimum 320 x 200, current 3440 x 1440, maximum 16384 x 16384\n"
        "DisplayPort-0 connected primary 3440x1440+0+0 (normal left inverted right x axis y axis) 800mm x 335mm\n"
        "   3440x1440     59.97*+  49.99\n"
        "   2560x1080     60.00\n"
        "   1920x1080     60.00    50.00\n"
        "HDMI-A-0 disconnected (normal left inverted right x axis y axis)\n"
        "   1024x768      60.00\n")

class Resolution(unittest.TestCase):
    def run_with(self, applied_size):
        calls = []
        state = {"size": "3440 x 1440"}
        def run(args, **k):
            calls.append(args)
            if "--mode" in args:
                state["size"] = applied_size
                return SimpleNamespace(returncode=0, stdout="")
            return SimpleNamespace(returncode=0, stdout=WIDE.replace("current 3440 x 1440", "current " + state["size"]))
        return calls, run

    def test_listed_mode_is_applied_before_rotation(self):
        calls, run = self.run_with("2560 x 1080")
        lines = m.display({"rotation": "auto", "resolution": "2560x1080"}, run)
        self.assertIn(["xrandr", "--output", "DisplayPort-0", "--mode", "2560x1080"], calls)
        self.assertIn("V4_DISPLAY_MODE_REQUESTED=2560x1080", lines)
        self.assertIn("V4_DISPLAY_MODE=APPLIED", lines)
        self.assertIn("V4_DISPLAY_SIZE=2560x1080", lines)
        self.assertIn("V4_DISPLAY_RESULT=AUTO_LANDSCAPE", lines)

    def test_unlisted_mode_keeps_native(self):
        calls, run = self.run_with("1024 x 768")
        # 1024x768 is listed only under the disconnected output, so it is not applied.
        lines = m.display({"resolution": "1024x768"}, run)
        self.assertFalse(any("--mode" in c for c in calls))
        self.assertIn("V4_DISPLAY_MODE=UNAVAILABLE", lines)
        self.assertIn("V4_DISPLAY_SIZE=3440x1440", lines)

    def test_previous_resolution_kept_without_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            m.record(state, m.DISPLAY_FILE, "V4_DISPLAY_ROTATION=auto", "V4_DISPLAY_MODE_REQUESTED=2560x1080")
            self.assertEqual(m.previous_rotation(state), {"rotation": "auto", "resolution": "2560x1080"})

FAST = ("Screen 0: minimum 320 x 200, current 2560 x 1440, maximum 16384 x 16384\n"
        "DP-3 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 600mm x 340mm\n"
        "   2560x1440    239.96*+ 143.97   120.00    59.95  \n"
        "   1920x1080    240.00   144.00   60.00  \n")

class RefreshCap(unittest.TestCase):
    def run_cap(self, text, rc=0):
        calls = []
        def run(args, **kw):
            calls.append(args)
            return SimpleNamespace(returncode=rc if "--rate" in args else 0, stdout=text)
        return m.limit_refresh("DP-3", run=run), calls

    def test_fast_screen_drops_to_nearest_60(self):
        line, calls = self.run_cap(FAST)
        self.assertEqual(line, "V4_DISPLAY_REFRESH=LIMITED_60")
        self.assertIn(["xrandr", "--output", "DP-3", "--mode", "2560x1440", "--rate", "59.95"], calls)

    def test_no_60hz_rate_or_failure_is_recorded_not_fatal(self):
        only_fast = FAST.replace("59.95", "")
        self.assertEqual(self.run_cap(only_fast)[0], "V4_DISPLAY_REFRESH=NO_60HZ_RATE")
        self.assertEqual(self.run_cap(FAST, rc=1)[0], "V4_DISPLAY_REFRESH=FAILED")
        self.assertEqual(self.run_cap("")[0], "V4_DISPLAY_REFRESH=UNKNOWN")

    def test_option_off_keeps_monitor_rate(self):
        calls = []
        def run(args, **kw):
            calls.append(args); return SimpleNamespace(returncode=0, stdout=FAST)
        lines = m.display({"limit_60hz": False}, run=run)
        self.assertFalse(any("--rate" in c for c in calls))
        self.assertFalse(any(l.startswith("V4_DISPLAY_REFRESH=") for l in lines))

TURNED = ("Screen 0: minimum 320 x 200, current 1920 x 480, maximum 16384 x 16384\n"
          "HDMI-2 connected primary 1920x480+0+0 right (normal left inverted right x axis y axis) 0mm x 0mm\n"
          "   480x1920      60.00*+\n")

class Relaunch(unittest.TestCase):
    def test_already_turned_panel_keeps_rotation_and_lock(self):
        calls = []
        def run(args, **kw):
            calls.append(args); return SimpleNamespace(returncode=0, stdout=TURNED)
        lines = m.display({"rotation": "auto"}, run=run)
        self.assertIn("V4_DISPLAY_AUTO=right", lines)
        self.assertIn("V4_DISPLAY_RESULT=APPLIED", lines)
        self.assertTrue(m.lock_wanted({"rotation": "auto"}, Path("/nonexistent"), lines))

    def test_current_rotation_parse(self):
        self.assertEqual(m._current_rotation(TURNED, "HDMI-2"), "right")
        self.assertEqual(m._current_rotation(FAST, "DP-3"), "normal")
        self.assertIsNone(m._current_rotation(TURNED, "DP-1"))

if __name__ == "__main__":
    unittest.main()
