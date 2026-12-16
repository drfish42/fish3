"""fish=random16|one_each in the V4 lifecycle (Claude, 2026-11-27, Rock Pi X candidate).

Fish is applied only to MA3's own recognised native list; when the list is absent the
launcher asks MA3 for one clean exit (once per state) and the session relaunches.
"""
import importlib.util
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lifecycle_v4", HERE / "session-lifecycle-v4.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
cspec = importlib.util.spec_from_file_location("commercial_v4", HERE / "session-commercial-v4.py")
c = importlib.util.module_from_spec(cspec)
cspec.loader.exec_module(c)

def native_list(profile):
    """Synthetic list with the evidenced fields only; other bytes arbitrary but fixed."""
    raw = bytearray(range(256)) + bytearray(4)
    each, total, random = (1, 28, 0) if profile == "one_each" else (0, 16, 16)
    raw[52:164] = each.to_bytes(4, "little") * 28
    raw[252:260] = total.to_bytes(4, "little") + random.to_bytes(4, "little")
    return ("binary", bytes(raw))

class Backend:
    def __init__(self, fish=None):
        self.playlist_dir = None
        self.values = {"CurrentFishSet": ("dword", 0), "NumFishSets": ("dword", 1)}
        if fish is not None:
            self.values["FishSetList"] = fish
        self.writes = []
    def read(self, name):
        return self.values.get(name)
    def write(self, name, value):
        self.writes.append(name)
        self.values[name] = value
    def delete(self, name):
        self.values.pop(name, None)
    def flush(self):
        pass

def boot(state, backend, **options):
    prepared = SimpleNamespace(options=options)
    m.apply_scalars(SimpleNamespace(state=state), prepared, backend)
    return (state / "v4-preference.txt").read_text().split()

class FishPreferences(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state = Path(d.name).resolve()

    def test_absent_list_defers_without_failing_scalars_and_requests_bootstrap(self):
        b = Backend()
        lines = boot(self.state, b, fish="random16", bubbles=False)
        self.assertIn("V4_PREF_FISH=DEFERRED_NO_NATIVE_LIST", lines)
        self.assertIn("V4_PREF_BUBBLES=0", lines)
        self.assertIn("V4_PREF_STATUS=PREF_APPLIED", lines)
        self.assertNotIn("FishSetList", b.writes)
        self.assertTrue(m.NEED_NATIVE_LIST)

    def test_native_list_then_random16_then_one_each(self):
        b = Backend()
        boot(self.state, b, fish="random16", bubbles=False)
        b.values["FishSetList"] = native_list("one_each")   # MA3's own clean exit
        before = b.values["FishSetList"][1]
        lines = boot(self.state, b, fish="random16", bubbles=False)
        self.assertIn("V4_PREF_FISH=RANDOM16", lines)
        self.assertFalse(m.NEED_NATIVE_LIST)
        after = b.values["FishSetList"][1]
        # Only the evidenced fields changed; every other byte preserved.
        self.assertEqual(after[:52], before[:52])
        self.assertEqual(after[164:252], before[164:252])
        self.assertEqual(m.fish_status(b), "RANDOM16")
        lines = boot(self.state, b, fish="one_each", bubbles=False)
        self.assertIn("V4_PREF_FISH=ONE_EACH", lines)
        self.assertEqual(b.values["FishSetList"][1], before)
        self.assertIn("V4_PREF_STATUS=PREF_UNCHANGED", boot(self.state, b, fish="one_each", bubbles=False))

    def test_unsupported_layout_defers_and_never_bootstraps(self):
        demo = bytearray(native_list("one_each")[1])
        demo[52:56] = (5).to_bytes(4, "little")
        b = Backend(("binary", bytes(demo)))
        lines = boot(self.state, b, fish="one_each", bubbles=True)
        self.assertIn("V4_PREF_FISH=DEFERRED_UNSUPPORTED_LAYOUT", lines)
        self.assertNotIn("FishSetList", b.writes)
        self.assertFalse(m.NEED_NATIVE_LIST)
        self.assertIn("V4_PREF_BUBBLES=1", lines)

    def test_no_fish_requested_no_bootstrap(self):
        boot(self.state, Backend(), bubbles=False)
        self.assertFalse(m.NEED_NATIVE_LIST)

class NativeListBootstrap(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.session = SimpleNamespace(state=Path(d.name).resolve())
        self.app = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(120)"],
                                    start_new_session=True)
        self.addCleanup(lambda: (self.app.poll() is None and self.app.kill(), self.app.wait()))
        m.NEED_NATIVE_LIST = True
        self.addCleanup(setattr, m, "NEED_NATIVE_LIST", False)
        m.BOOTSTRAP_ATTEMPTED = False   # each test is a fresh boot
        self.addCleanup(setattr, m, "BOOTSTRAP_ATTEMPTED", False)

    def helper(self, outputs, exit_on=None):
        calls = []
        def run(args, **kw):
            calls.append(args)
            token = outputs[len(calls) - 1]
            if exit_on is not None and len(calls) == exit_on:
                self.app.kill()
                self.app.wait()   # MA3 has exited by the time the supervisor looks
            return SimpleNamespace(stdout=token + b"\r\n")
        return calls, run

    def marker(self):
        # The marker keeps the attempt history; the outcome is the last line.
        return (self.session.state / m.NATIVE_LIST).read_text().split()[-1:]

    def test_escape_exit_once_then_never_again(self):
        calls, run = self.helper([b"CLEAN_EXIT_INPUT_SENT"], exit_on=1)
        with mock.patch.object(m.subprocess, "run", side_effect=run):
            self.assertTrue(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        self.assertEqual(self.marker(), ["V4_NATIVE_LIST=BOOTSTRAP_EXITED_INPUT"])
        self.assertEqual(calls[0][-1], "--clean-exit")
        app2 = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"])
        self.addCleanup(lambda: (app2.kill(), app2.wait()))
        with mock.patch.object(m.subprocess, "run", side_effect=AssertionError("second exit")):
            self.assertFalse(m.native_list_bootstrap(self.session, app2, {}, settle=0))

    def test_dialog_present_never_sends_input(self):
        calls, run = self.helper([b"CLEAN_EXIT_DIALOG_PRESENT"])
        with mock.patch.object(m.subprocess, "run", side_effect=run):
            self.assertFalse(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        self.assertEqual(self.marker(), ["V4_NATIVE_LIST=BOOTSTRAP_SKIPPED_DIALOG"])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(self.app.poll())

    def test_close_fallback_then_forced_never_headless(self):
        calls, run = self.helper([b"CLEAN_EXIT_INPUT_SENT", b"CLEAN_EXIT_CLOSE_SENT"], exit_on=2)
        with mock.patch.object(m.subprocess, "run", side_effect=run), \
             mock.patch.object(m.time, "monotonic", side_effect=iter(range(0, 10**6, 50))):
            self.assertTrue(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        self.assertEqual(self.marker(), ["V4_NATIVE_LIST=BOOTSTRAP_EXITED_CLOSE"])
        self.assertEqual(calls[1][-2:], ["--clean-exit", "close"])

    def test_ineffective_requests_stop_app_and_relaunch(self):
        calls, run = self.helper([b"CLEAN_EXIT_INPUT_SENT", b"CLEAN_EXIT_CLOSE_SENT"])
        with mock.patch.object(m.subprocess, "run", side_effect=run), \
             mock.patch.object(m.time, "monotonic", side_effect=iter(range(0, 10**6, 50))):
            self.assertTrue(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        self.assertEqual(self.marker(), ["V4_NATIVE_LIST=BOOTSTRAP_FORCED"])
        self.assertIsNotNone(self.app.poll())

    def test_forced_is_retried_on_later_boots_at_most_three_times(self):
        for attempt in range(m.BOOTSTRAP_TRIES):
            m.BOOTSTRAP_ATTEMPTED = False   # a later boot
            app = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
            self.addCleanup(lambda a=app: (a.poll() is None and a.kill(), a.wait()))
            calls, run = self.helper([b"CLEAN_EXIT_INPUT_SENT", b"CLEAN_EXIT_CLOSE_SENT"])
            with mock.patch.object(m.subprocess, "run", side_effect=run), \
                 mock.patch.object(m.time, "monotonic", side_effect=iter(range(0, 10**6, 50))):
                self.assertTrue(m.native_list_bootstrap(self.session, app, {}, settle=0), attempt)
            self.assertEqual(self.marker(), ["V4_NATIVE_LIST=BOOTSTRAP_FORCED"])
        m.BOOTSTRAP_ATTEMPTED = False
        with mock.patch.object(m.subprocess, "run", side_effect=AssertionError("fourth attempt")):
            self.assertFalse(m.native_list_bootstrap(self.session, self.app, {}, settle=0))

    def test_one_attempt_per_boot(self):
        calls, run = self.helper([b"CLEAN_EXIT_INPUT_SENT", b"CLEAN_EXIT_CLOSE_SENT"])
        with mock.patch.object(m.subprocess, "run", side_effect=run), \
             mock.patch.object(m.time, "monotonic", side_effect=iter(range(0, 10**6, 50))):
            self.assertTrue(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        app2 = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"])
        self.addCleanup(lambda: (app2.kill(), app2.wait()))
        with mock.patch.object(m.subprocess, "run", side_effect=AssertionError("same-boot retry")):
            self.assertFalse(m.native_list_bootstrap(self.session, app2, {}, settle=0))

    def test_crash_mid_attempt_counts_and_clean_exit_is_final(self):
        marker = self.session.state / m.NATIVE_LIST
        marker.write_text("V4_NATIVE_LIST=BOOTSTRAP_STARTED\n")
        self.assertTrue(m.bootstrap_allowed(marker))
        marker.write_text("V4_NATIVE_LIST=BOOTSTRAP_STARTED\n" * 3)
        self.assertFalse(m.bootstrap_allowed(marker))
        marker.write_text("V4_NATIVE_LIST=BOOTSTRAP_STARTED\nV4_NATIVE_LIST=BOOTSTRAP_EXITED_INPUT\n")
        self.assertFalse(m.bootstrap_allowed(marker))
        marker.write_text("V4_NATIVE_LIST=BOOTSTRAP_STARTED\nV4_NATIVE_LIST=BOOTSTRAP_SKIPPED_DIALOG\n")
        self.assertTrue(m.bootstrap_allowed(marker))

    def test_not_needed_is_noop(self):
        m.NEED_NATIVE_LIST = False
        with mock.patch.object(m.subprocess, "run", side_effect=AssertionError("ran")):
            self.assertFalse(m.native_list_bootstrap(self.session, self.app, {}, settle=0))
        self.assertFalse((self.session.state / m.NATIVE_LIST).exists())

class CommercialGate(unittest.TestCase):
    def test_prompt_absent_only_for_this_boot(self):
        with tempfile.TemporaryDirectory() as d:
            state, boot = Path(d), Path(d) / "boot_id"
            boot.write_text("01234567-89ab-cdef-0123-456789abcdef\n")
            current = "0123456789abcdef0123456789abcdef"
            probe = state / "registration-probe-v4.txt"
            self.assertFalse(c.prompt_absent_this_boot(state, boot))
            probe.write_text("REGISTRATION_PROMPT_ABSENT\nREGISTRATION_BOOT_ID=" + current + "\n")
            self.assertTrue(c.prompt_absent_this_boot(state, boot))
            probe.write_text("REGISTRATION_PROMPT_PRESENT\nREGISTRATION_BOOT_ID=" + current + "\n")
            self.assertFalse(c.prompt_absent_this_boot(state, boot))
            probe.write_text("REGISTRATION_PROMPT_ABSENT\nREGISTRATION_BOOT_ID=" + "f" * 32 + "\n")
            self.assertFalse(c.prompt_absent_this_boot(state, boot))

class FishStructure(unittest.TestCase):
    """Owner t520 log 2026-11-28: registered list unsupported; describe it, fixed fields only."""
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state = Path(d.name).resolve()

    def test_known_layout_fields_and_no_name_or_unknown_bytes(self):
        lines = m.fish_structure(Backend(fish=native_list("random16")))
        self.assertEqual(lines, ["V4_FISH_LIST_BYTES=260", "V4_FISH_SETS=1", "V4_FISH_CURRENT=0",
                                 "V4_FISH_COUNTS=" + ",".join(["0"] * 28), "V4_FISH_TOTAL=16",
                                 "V4_FISH_RANDOM=16"])
        # The fixture's name and unknown regions hold bytes 0..255; none may leak.
        text = "\n".join(lines)
        self.assertNotIn("51", text.split("COUNTS=")[0])

    def test_unsupported_registered_shape_is_recorded_on_boot(self):
        raw = bytearray(native_list("one_each")[1]); raw[52:56] = (3).to_bytes(4, "little")
        b = Backend(fish=("binary", bytes(raw)))
        b.values["NumFishSets"] = ("dword", 2)
        lines = boot(self.state, b, fish="random16")
        self.assertIn("V4_PREF_FISH=DEFERRED_UNSUPPORTED_LAYOUT", lines)
        rec = (self.state / m.FISH_STRUCTURE).read_text().split()
        self.assertIn("V4_FISH_SETS=2", rec)
        self.assertIn("V4_FISH_COUNTS=3," + ",".join(["1"] * 27), rec)

    def test_absent_and_unreadable(self):
        self.assertEqual(m.fish_structure(Backend()), ["V4_FISH_STRUCTURE=ABSENT"])
        class Broken(Backend):
            def read(self, name):
                raise RuntimeError("x")
        self.assertEqual(m.fish_structure(Broken()), ["V4_FISH_STRUCTURE=UNREADABLE"])
        boot(self.state, Backend(), fish="random16")
        self.assertFalse((self.state / m.FISH_STRUCTURE).exists())

def registered_default():
    """Exact shape from the owner's t520 log (2026-11-28): 1x14 + 0x14, total 14, random 0."""
    raw = bytearray(range(256)) + bytearray(4)
    raw[52:164] = (1).to_bytes(4, "little") * 14 + (0).to_bytes(4, "little") * 14
    raw[252:260] = (14).to_bytes(4, "little") + (0).to_bytes(4, "little")
    return ("binary", bytes(raw))

def demo_list():
    """VM demo list (run 46180484376): 3,3,2,2,2,2 then -1x22, total 14, random 0."""
    raw = bytearray(range(256)) + bytearray(4)
    vals = [3, 3, 2, 2, 2, 2] + [-1] * 22
    raw[52:164] = b"".join(v.to_bytes(4, "little", signed=True) for v in vals)
    raw[252:260] = (14).to_bytes(4, "little") + (0).to_bytes(4, "little")
    return ("binary", bytes(raw))

class RegisteredFish(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state = Path(d.name).resolve()

    def test_registered_default_is_custom_and_both_presets_apply(self):
        self.assertEqual(m.fish_status(Backend(fish=registered_default())), "CUSTOM")
        for profile, token in (("one_each", "ONE_EACH"), ("random16", "RANDOM16")):
            b = Backend(fish=registered_default())
            lines = boot(Path(tempfile.mkdtemp(dir=self.state)), b, fish=profile)
            self.assertIn("V4_PREF_FISH=" + token, lines)
            out = b.values["FishSetList"][1]
            src = registered_default()[1]
            # Only counts and total/random change; name and unknown bytes are preserved.
            self.assertEqual(out[:52], src[:52])
            self.assertEqual(out[164:252], src[164:252])

    def test_demo_unavailable_species_still_rejected(self):
        self.assertEqual(m.fish_status(Backend(fish=demo_list())), "UNSUPPORTED")
        self.assertIn("V4_PREF_FISH=DEFERRED_UNSUPPORTED_LAYOUT",
                      boot(self.state, Backend(fish=demo_list()), fish="one_each"))

    def test_inconsistent_totals_rejected(self):
        raw = bytearray(registered_default()[1]); raw[252:256] = (15).to_bytes(4, "little")
        self.assertEqual(m.fish_status(Backend(fish=("binary", bytes(raw)))), "UNSUPPORTED")

if __name__ == "__main__":
    unittest.main()
