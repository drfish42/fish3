"""Resolution calibration wiring in the session lifecycle (Claude, 2026-12-03, P3).

The pure search is tested in test-calibration-v4.py. These tests cover the
lifecycle decisions: when calibration runs, trial sequencing across MA3
relaunches, reuse only for the same hardware and requested renderer, a fresh
assessment on different hardware, and never on software GL or manual modes.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("lifecycle_cal_v4", Path(__file__).with_name("session-lifecycle-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

T430_GL = "Accelerated: yes\nOpenGL renderer string: Mesa Intel(R) UHD Graphics 600 (GLK 2)\n"
CHV_GL = "Accelerated: yes\nOpenGL renderer string: Mesa Intel(R) HD Graphics 400 (CHV)\n"
SOFT_GL = "Accelerated: no\nOpenGL renderer string: llvmpipe (LLVM 19.1.7, 128 bits)\n"
XRANDR = ("Screen 0: minimum 320 x 200, current 1920 x 1200, maximum 16384 x 16384\n"
          "DP-1 connected primary 1920x1200+0+0 (normal left inverted right x axis y axis)\n"
          "   1920x1200     59.95*+\n   1680x1050     59.95\n   1440x900      59.89\n"
          "   1280x800      59.81\n   1024x768      60.00\n")

def run(args, **kwargs):
    return SimpleNamespace(returncode=0, stdout=XRANDR)

class Calibration(unittest.TestCase):
    def setUp(self):
        m.CAL = m.CAL_TRIAL = None
        m.CAL_REFERENCE = False
        m.CAL_COMPARE = m.FORCE_ENGINE = None
        self.dir = tempfile.TemporaryDirectory()
        self.state = Path(self.dir.name)
        self.graphics = m.module("fishtank_graphics_v4_life", "graphics-v4.py")

    def tearDown(self):
        m.CAL = m.CAL_TRIAL = None
        m.CAL_REFERENCE = False
        m.CAL_COMPARE = m.FORCE_ENGINE = None
        self.dir.cleanup()

    def override(self, options, gl=T430_GL, devices=frozenset({("0x8086", "i915")})):
        with patch.object(self.graphics, "hardware", return_value=set(devices)), \
             patch.object(self.graphics, "gl_info", return_value=gl), \
             patch.object(m, "module", side_effect=lambda name, f: self.graphics if f == "graphics-v4.py"
                          else load(name, f)):
            return m.calibration_override(options, self.state, run=run)

    def past_reference(self, options=None, fps=None, gl=T430_GL):
        """Step through the reference and comparison launches. fps maps engine
        -> FPS measured at the first mode (None = probe failed)."""
        fps = fps if fps is not None else {"wined3d_gl": 20.0, "dxvk2": 40.0, "dxvk1": 38.0}
        mode, status = self.override(options or {}, gl=gl)
        while status in ("REFERENCE", "COMPARE"):
            if status == "REFERENCE":
                self.assertEqual(m.FORCE_ENGINE, "wined3d_gl")
                m.CAL.reference_tried = True
                m.CAL.reference = (98.0, 630, 45.0, 40.0)
                engine = "wined3d_gl"
            else:
                engine = m.CAL_COMPARE
                self.assertEqual(m.FORCE_ENGINE, engine)
                m.CAL.compare.remove(engine)
                m.CAL.verdicts[engine] = "MATCH"
            if m.CAL.compared:
                value = fps.get(engine)
                m.note_engine(self.state, m.CAL, engine, mode, [value] * 25 if value else [], value is not None)
            mode, status = self.override(options or {}, gl=gl)
        return mode, status

    def test_reference_then_each_candidate(self):
        self.assertEqual(self.override({}), ("1920x1200", "REFERENCE"))
        self.assertEqual((m.CAL.results, m.FORCE_ENGINE), ([], "wined3d_gl"))
        m.CAL.reference_tried = True
        m.note_engine(self.state, m.CAL, "wined3d_gl", "1920x1200", [20.0] * 25, True)
        self.assertEqual(self.override({}), ("1920x1200", "COMPARE"))
        self.assertEqual((m.CAL_COMPARE, m.FORCE_ENGINE), ("dxvk2", "dxvk2"))

    def test_rock_pi_case_wined3d_wins_when_faster(self):
        self.past_reference({}, {"wined3d_gl": 42.0, "dxvk2": None, "dxvk1": 27.0}, gl=CHV_GL)
        self.assertEqual(m.FORCE_ENGINE, "wined3d_gl")
        text = (self.state / m.CAL_TRIALS_FILE).read_text()
        self.assertIn("V4_CALIBRATION_ENGINE_FPS=dxvk2:1920x1200:FAILED:0\n", text)
        self.assertIn("V4_CALIBRATION_ENGINE_FPS=dxvk1:1920x1200:27.00:25\n", text)
        self.assertIn("V4_CALIBRATION_ENGINE_FPS=wined3d_gl:1920x1200:42.00:25\n", text)
        self.assertIn("V4_CALIBRATION_ENGINE_CHOICE=wined3d_gl\n", text)

    def test_speed_choice_report_keeps_provenance(self):
        with patch.object(self.graphics, "hardware", return_value={("0x8086", "i915")}), \
             patch.object(self.graphics, "gl_info", return_value=CHV_GL), \
             patch.object(self.graphics, "pci_ids", return_value=["8086:22b0"]), \
             patch.object(m, "module", side_effect=lambda name, f: self.graphics if f == "graphics-v4.py" else load(name, f)):
            m.speed_choice_report(self.state, "wined3d_gl", False)
        text = (self.state / "v4-renderer.txt").read_text()
        for line in ("V4_RENDERER_EFFECTIVE=wined3d_gl", "V4_RENDERER_STATUS=SPEED_CHOICE",
                     "V4_RENDERER_RULE=intel-cherry-trail-broadwell", "V4_RENDERER_GPU=CHV",
                     "V4_RENDERER_DRIVER=i915", "V4_RENDERER_PCI=8086:22b0"):
            self.assertIn(line, text)
        m.speed_choice_report(self.state, "dxvk2", True)
        self.assertTrue((self.state / "v4-renderer.txt").read_text().endswith("V4_RENDERER_ORIGIN=SPEED_CHOICE\n"))

    def test_no_comparison_when_renderer_is_manual(self):
        self.assertEqual(self.override({"renderer": "wined3d_gl"})[1], "TRIAL")
        self.assertIsNone(m.FORCE_ENGINE)

    def test_manual_resolution_and_off_skip(self):
        self.assertEqual(self.override({"resolution": "1440x900"}), (None, "MANUAL_RESOLUTION"))
        self.assertEqual(self.override({"auto_resolution": False}), (None, "OFF"))
        self.assertEqual(self.override(None), (None, "OFF"))
        self.assertIsNone(m.CAL_TRIAL)

    def test_software_gl_never_calibrates(self):
        self.assertEqual(self.override({}, gl=SOFT_GL, devices=frozenset()), (None, "SOFTWARE_GL"))
        self.assertIsNone(m.CAL)

    def test_trials_then_result_then_reuse(self):
        mode, status = self.past_reference()          # dxvk2 fastest, 40 FPS at 1920x1200
        self.assertEqual(status, "TRIAL")
        self.assertNotEqual(mode, "1920x1200")          # the comparison measured it already
        self.assertEqual(m.FORCE_ENGINE, "dxvk2")
        text = (self.state / m.CAL_TRIALS_FILE).read_text()
        self.assertIn("V4_CALIBRATION_NATIVE=1920x1200\n", text)
        self.assertIn("V4_CALIBRATION_LADDER=1920x1200,1680x1050,1440x900,1280x800\n", text)
        self.assertIn("V4_CALIBRATION_TARGET=56.95\n", text)
        self.assertIn("V4_CALIBRATION_REFRESH=59.95\n", text)
        m.CAL.record(mode, [60.0] * 25)
        self.assertEqual(self.override({}), (mode, "TARGET_MET"))
        result = (self.state / m.CAL_FILE).read_text()
        self.assertIn("V4_CALIBRATION_RENDERER=dxvk2", result)
        self.assertIn("V4_CALIBRATION_ENGINE=dxvk2", result)
        self.assertEqual(self.override({}), (mode, "REUSED"))   # ordinary restart
        self.assertEqual(m.FORCE_ENGINE, "dxvk2")
        self.assertIsNone(m.CAL_TRIAL)

    def test_changing_calibration_round_forces_one_retest(self):
        self.past_reference({}, {"wined3d_gl": 20.0, "dxvk2": 60.0, "dxvk1": 50.0})
        self.assertEqual(self.override({})[1], "REUSED")
        self.assertEqual(self.override({"calibration_round": 1})[1], "REUSED")   # default is 1
        m.CAL = None
        self.assertEqual(self.override({"calibration_round": 2})[1], "REFERENCE")
        self.past_reference({"calibration_round": 2}, {"wined3d_gl": 20.0, "dxvk2": 60.0, "dxvk1": 50.0})
        self.assertEqual(self.override({"calibration_round": 2})[1], "REUSED")   # once per change

    def test_moved_usb_or_new_renderer_request_recalibrates(self):
        self.past_reference({}, {"wined3d_gl": 20.0, "dxvk2": 60.0, "dxvk1": 50.0})
        self.assertEqual(self.override({})[1], "REUSED")
        self.assertEqual(self.override({}, gl=CHV_GL)[1], "REFERENCE")      # different machine
        m.CAL = m.CAL_TRIAL = None
        self.assertEqual(self.override({"renderer": "wined3d_gl"})[1], "TRIAL")

    def test_counter_without_data_keeps_native_and_records_it(self):
        mode, status = self.past_reference({}, {"wined3d_gl": None, "dxvk2": None, "dxvk1": None})
        self.assertEqual((mode, status), ("1920x1200", "TRIAL"))      # WineD3D, nothing measured yet
        m.CAL.record("1920x1200", [])
        self.assertEqual(self.override({}), (None, "CALIBRATION_UNAVAILABLE"))
        self.assertIn("V4_CALIBRATION_MODE=NONE", (self.state / m.CAL_FILE).read_text())

    def test_trial_lines_are_fixed_format(self):
        m.calibration_trial_line(self.state, "1440x900", [58.0, 61.0, 60.0], True, "1440x900")
        m.calibration_trial_line(self.state, "2560x1440", [56.0, 57.0, 57.5, 58.0], True)  # even count
        m.calibration_trial_line(self.state, "1280x800", [], False)
        m.calibration_trial_line(self.state, "1024x768", [30.0], True, "../evil")
        self.assertEqual((self.state / m.CAL_TRIALS_FILE).read_text(),
                         "V4_CALIBRATION_TRIAL=1440x900:60.00:3:1440x900\n"
                         "V4_CALIBRATION_TRIAL=2560x1440:57.25:4:NA\n"
                         "V4_CALIBRATION_TRIAL=1280x800:UNSUPPORTED:0:NA\n"
                         "V4_CALIBRATION_TRIAL=1024x768:30.00:1:NA\n")

    def test_calibration_return_is_handled_like_settings_return(self):
        m.RELAUNCHING = False
        with patch.object(m, "LIB", self.state):
            self.assertEqual(m.keep_running(self.state, lambda: 0, m.CALIBRATION_RETURN), m.CALIBRATION_RETURN)
        self.assertTrue(m.RELAUNCHING)

class FakeApp:
    def __init__(self):
        self.closed = False
    def poll(self):
        return 0 if self.closed else None
    def wait(self, timeout=None):
        return 0

class Trial(unittest.TestCase):
    def setUp(self):
        m.CAL = m.CAL_TRIAL = None
        m.CAL_REFERENCE = False
        m.CAL_COMPARE = m.FORCE_ENGINE = None
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.cal = load("cal_trial", "calibration-v4.py")

    def tearDown(self):
        m.CAL = m.CAL_TRIAL = None
        m.CAL_REFERENCE = False
        m.CAL_COMPARE = m.FORCE_ENGINE = None
        self.dir.cleanup()

    def run_trial(self, samples_at, close_ok=True):
        c = self.cal.Calibration(["1920x1200", "1440x900"], "1920x1200", (1920, 1200), "60")
        c.key = "0123456789abcdef"; c.effective = "wined3d_gl"
        m.CAL, m.CAL_TRIAL = c, c.next_mode()
        app = FakeApp()
        clock = iter(range(0, 10000, 5))
        monitor = SimpleNamespace(fps=__import__("collections").deque(samples_at, maxlen=256),
                                  selection=SimpleNamespace(effective="dxvk2", scr=Path("x.scr")))
        def close(image, env):
            app.closed = close_ok
            return close_ok
        session = SimpleNamespace(state=self.root)
        with patch.object(m, "LIB", self.root), patch.object(m.time, "monotonic", side_effect=lambda: next(clock)), \
             patch.object(m, "request_close", side_effect=close):
            if not close_ok:
                # MA3 keeps running if the close is refused; stop the loop after the trial.
                orig = app.poll
                calls = {"n": 0}
                def poll():
                    calls["n"] += 1
                    return 0 if calls["n"] > 20 else None
                app.poll = poll
            result = m.wait_aquarium(session, app, monitor, Path("x.scr"), {}, {}, True)
        return result, c

    def test_trial_measures_after_warmup_records_and_returns(self):
        # Clock advances 5 s per call; samples stamped before the warm-up are ignored.
        samples = [(5, 10.0)] + [(t, 59.0) for t in range(20, 60)]
        result, c = self.run_trial(samples)
        self.assertEqual(result, m.CALIBRATION_RETURN)
        self.assertEqual(len(c.results), 1)
        mode, fps, applied = c.results[0]
        self.assertEqual((mode, applied, fps), ("1920x1200", True, 59.0))
        self.assertEqual(c.effective, "dxvk2")
        self.assertIn("V4_CALIBRATION_TRIAL=1920x1200:59.00:", (self.root / m.CAL_TRIALS_FILE).read_text())

    def test_trial_with_reference_writes_a_picture_verdict(self):
        c = self.cal.Calibration(["1920x1200", "1440x900"], "1920x1200", (1920, 1200), "60")
        c.reference = (98.0, 630, 45.0, 40.0)
        flat = (95.0, 100, 40.0, 8.0)
        with patch.object(m, "measure_frames", return_value=flat):
            m.CAL, m.CAL_TRIAL = c, c.next_mode()
            app = FakeApp(); clock = iter(range(0, 10000, 5))
            monitor = SimpleNamespace(fps=__import__("collections").deque([(t, 60.0) for t in range(20, 60)]),
                                      selection=SimpleNamespace(effective="dxvk2", scr=Path("x.scr")))
            def close(image, env):
                app.closed = True; return True
            with patch.object(m, "LIB", self.root), patch.object(m.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(m, "request_close", side_effect=close):
                m.wait_aquarium(SimpleNamespace(state=self.root), app, monitor, Path("x.scr"), {}, {}, True)
        text = (self.root / m.CAL_TRIALS_FILE).read_text()
        self.assertIn("V4_CALIBRATION_PICTURE=1920x1200:MISMATCH:0.16:0.20", text)
        self.assertIn("V4_CALIBRATION_FRAME=1920x1200:95.0:100:40.0:8.0", text)

    def test_reference_launch_records_reference_not_a_measurement(self):
        c = self.cal.Calibration(["1920x1200", "1440x900"], "1920x1200", (1920, 1200), "60")
        c.reference_tried = False
        ref = (98.0, 630, 45.0, 40.0)
        with patch.object(m, "measure_frames", return_value=ref):
            m.CAL, m.CAL_TRIAL, m.CAL_REFERENCE = c, "1920x1200", True
            app = FakeApp(); clock = iter(range(0, 10000, 5))
            monitor = SimpleNamespace(fps=__import__("collections").deque(), selection=None)
            def close(image, env):
                app.closed = True; return True
            with patch.object(m, "LIB", self.root), patch.object(m.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(m, "request_close", side_effect=close):
                result = m.wait_aquarium(SimpleNamespace(state=self.root), app, monitor, Path("x.scr"), {}, {}, True)
        self.assertEqual(result, m.CALIBRATION_RETURN)
        self.assertEqual((c.reference, c.reference_tried, c.results), (ref, True, []))
        self.assertIn("V4_CALIBRATION_REFERENCE=1920x1200:98.0:630:45.0:40.0", (self.root / m.CAL_TRIALS_FILE).read_text())

    def compare_launch(self, effective, stats=None, reference=None):
        c = self.cal.Calibration(["1920x1200", "1440x900"], "1920x1200", (1920, 1200), "60")
        c.compare, c.compared, c.reference = ["dxvk2", "dxvk1"], True, reference
        with patch.object(m, "measure_frames", return_value=stats):
            m.CAL, m.CAL_TRIAL, m.CAL_COMPARE = c, "1920x1200", "dxvk2"
            app = FakeApp(); clock = iter(range(0, 10000, 5))
            monitor = SimpleNamespace(fps=__import__("collections").deque([(t, 33.0) for t in range(20, 60)]),
                                      selection=SimpleNamespace(effective=effective, scr=Path("x.scr")))
            def close(image, env):
                app.closed = True; return True
            with patch.object(m, "LIB", self.root), patch.object(m.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(m, "request_close", side_effect=close):
                result = m.wait_aquarium(SimpleNamespace(state=self.root), app, monitor, Path("x.scr"), {}, {}, True)
        return result, c

    def test_compare_launch_records_engine_speed(self):
        result, c = self.compare_launch("dxvk2")
        self.assertEqual(result, m.CALIBRATION_RETURN)
        self.assertEqual((c.compare, c.engine_fps["dxvk2"], c.results), (["dxvk1"], 33.0, []))

    def test_broken_fast_engine_keeps_score_but_cannot_win(self):
        _, c = self.compare_launch("dxvk2", stats=(95, 100, 40, 8), reference=(98, 630, 45, 40))
        self.assertEqual(c.verdicts["dxvk2"], "MISMATCH")
        self.assertEqual(c.engine_fps["dxvk2"], 33.0)
        c.engine_fps["wined3d_gl"] = 20
        self.assertEqual(self.cal.choose_engine(["dxvk2", "wined3d_gl"], c.engine_fps, c.verdicts), "wined3d_gl")

    def test_compare_launch_writes_picture_verdict_for_the_engine(self):
        self.compare_launch("dxvk2", stats=(98.7, 502, 8.0, 18.8), reference=(98.8, 538, 10.4, 18.5))
        self.assertIn("V4_CALIBRATION_PICTURE=dxvk2:MATCH:0.93:1.02", (self.root / m.CAL_TRIALS_FILE).read_text())

    def test_compare_launch_that_fell_back_is_failed_not_credited(self):
        result, c = self.compare_launch("wined3d_gl")
        self.assertIsNone(c.engine_fps["dxvk2"])
        self.assertIn("V4_CALIBRATION_ENGINE_FPS=dxvk2:1920x1200:FAILED:", (self.root / m.CAL_TRIALS_FILE).read_text())

    def test_refused_close_still_records_but_does_not_claim_return(self):
        result, c = self.run_trial([(t, 59.0) for t in range(20, 60)], close_ok=False)
        self.assertNotEqual(result, m.CALIBRATION_RETURN)
        self.assertEqual(len(c.results), 1)

def load(name, filename):
    s = importlib.util.spec_from_file_location(name, m.LIB / filename)
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod

if __name__ == "__main__":
    unittest.main()
