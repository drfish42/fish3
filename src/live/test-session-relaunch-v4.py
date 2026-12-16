"""Automatic MA3 relaunch after an exit (Claude, 2026-11-27, owner request).

MA3 /R quits on a stray key press. The session relaunches it under the same lock,
with a crash backoff, without repeating registration submit or the fish-list exit.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

LIB = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fishtank_lifecycle_v4", LIB / "session-lifecycle-v4.py")
m = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = m
spec.loader.exec_module(m)

class Clock:
    def __init__(self):
        self.t = 0.0
    def __call__(self):
        return self.t
    def sleep(self, s):
        self.t += s

def lines(state):
    return (state / m.RELAUNCH_FILE).read_text(encoding="ascii").splitlines()

class KeepRunning(unittest.TestCase):
    def setUp(self):
        m.RELAUNCHING = False
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        m.RELAUNCHING = False
        self.tmp.cleanup()

    def test_rapid_crashes_stop_at_limit(self):
        clock, calls = Clock(), []
        def again():
            calls.append(m.RELAUNCHING)
            clock.t += 1  # dies after 1 s
            return 1
        result = m.keep_running(self.state, again, 0, clock=clock, sleep=clock.sleep)
        self.assertEqual(result, 1)
        self.assertEqual(len(calls), m.RELAUNCH_LIMIT)
        self.assertTrue(all(calls))  # launchers saw RELAUNCHING on every relaunch
        self.assertEqual(lines(self.state), ["V4_RELAUNCH_COUNT=%d" % m.RELAUNCH_LIMIT,
                                             "V4_RELAUNCH_LAST_EXIT=NONZERO", "V4_RELAUNCH_LIMIT"])

    def test_occasional_key_presses_never_hit_limit(self):
        clock, calls = Clock(), []
        def again():
            calls.append(1)
            clock.t += m.RELAUNCH_WINDOW / 2  # a key press every five minutes
            if len(calls) == 20:
                raise SystemExit(143)  # shutdown ends the loop
            return 0
        with self.assertRaises(SystemExit):
            m.keep_running(self.state, again, 0, clock=clock, sleep=clock.sleep)
        self.assertEqual(len(calls), 20)
        self.assertEqual(lines(self.state), ["V4_RELAUNCH_COUNT=20", "V4_RELAUNCH_LAST_EXIT=CLEAN"])

    def test_fish_exit_not_repeated_on_relaunch(self):
        m.NEED_NATIVE_LIST, m.RELAUNCHING = True, True
        app = SimpleNamespace(poll=lambda: None)
        session = SimpleNamespace(state=self.state)
        self.assertFalse(m.native_list_bootstrap(session, app, {}, settle=0))
        self.assertFalse((self.state / m.NATIVE_LIST).exists())
        m.NEED_NATIVE_LIST = False

class CommercialRelaunch(unittest.TestCase):
    def test_relaunch_probes_without_submit(self):
        cspec = importlib.util.spec_from_file_location("commercial_relaunch_v4", LIB / "session-commercial-v4.py")
        c = importlib.util.module_from_spec(cspec)
        cspec.loader.exec_module(c)
        actions = []
        class App:
            pid = 4242
            def poll(self): return None
            def wait(self): return 0
        c.subprocess = SimpleNamespace(Popen=lambda *a, **k: App(), run=lambda *a, **k: None, DEVNULL=-3,
                                       TimeoutExpired=TimeoutError)
        c.life.performance.subprocess = c.subprocess
        c.launch_transport = lambda session, prepared, app, action, env: actions.append(action)
        c.life.stop = lambda child: None
        c.life.record = lambda *a: None
        c.prompt_absent_this_boot = lambda state: False
        prepared = SimpleNamespace(options={}, decision=SimpleNamespace(action="COMMERCIAL_PROBE",
                                   intent=SimpleNamespace(mode="commercial", generation=1)))
        session = SimpleNamespace(lock_fd=5, state=Path("/nonexistent"))
        try:
            c.life.RELAUNCHING = False
            c.launch(session, "MA3.scr", prepared, {})
            self.assertEqual(actions, ["submit", "probe"])
            actions.clear()
            c.life.RELAUNCHING = True
            c.launch(session, "MA3.scr", prepared, {})
            self.assertEqual(actions, ["probe"])
        finally:
            c.life.RELAUNCHING = False

if __name__ == "__main__":
    unittest.main()
