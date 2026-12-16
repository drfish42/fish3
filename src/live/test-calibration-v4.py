import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("cal", Path(__file__).with_name("calibration-v4.py"))
cal = importlib.util.module_from_spec(spec); spec.loader.exec_module(cal)

MODES = ["1920x1200", "1920x1080", "1680x1050", "1600x1200", "1440x900", "1280x800",
         "1280x1024", "1024x768", "800x600", "2560x1600", "bogus"]

def run(c, fps_for, unsupported=()):
    while True:
        m = c.next_mode()
        if m is None:
            return c.outcome()
        c.record(m, [fps_for(m)] * 20, applied=m not in unsupported)

class Calibration(unittest.TestCase):
    def test_ladder_caps_prefers_native_aspect_and_sorts(self):
        self.assertEqual(cal.ladder(MODES, "1920x1200", (1920, 1200)),
                         ["1920x1200", "1680x1050", "1440x900", "1280x800"])
        # Above native is allowed when the display accepts it (projector case),
        # same shape only: a 720p projector that accepts 1080p tries 1080p first.
        self.assertEqual(cal.ladder(["1920x1080", "1280x720", "1024x768"], "1280x720", (3840, 2160)),
                         ["1920x1080", "1280x720"])
        self.assertEqual(cal.ladder(MODES, "1280x1024", (1920, 1200))[0], "1280x1024")
        self.assertEqual(cal.ladder(["1366x768", "1024x768"], "1366x768", (1366, 768)), ["1366x768"])
        self.assertEqual(cal.ladder([], "1920x1080", (1920, 1080)), [])

    def test_single_candidate_shape_means_no_trial(self):
        # Bar panel that also advertises standard modes of other shapes.
        c = cal.Calibration(["480x1920", "1024x768", "800x600"], "480x1920", (3840, 2160), 60)
        self.assertIsNone(c.next_mode())
        self.assertEqual(c.outcome(), (None, None, "SINGLE_MODE"))
        c = cal.Calibration(["1366x768"], "1366x768", (3840, 2160), 60)
        self.assertEqual(c.outcome(), (None, None, "SINGLE_MODE"))

    def test_target_met_at_start_stops_immediately(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        self.assertEqual(run(c, lambda m: 60.0), ("1920x1200", 60.0, "TARGET_MET"))
        self.assertEqual(len(c.results), 1)

    def test_predictive_step_down_is_bounded(self):
        # Fill-rate bound: fps inversely proportional to pixels (t430-like).
        fps = lambda m: 23.26 * (900 * 1440) / cal.pixels(m)
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        mode, value, status = run(c, fps)
        # 13.1 FPS at 1920x1200 predicts ~0.53 MP; the ladder bottoms at
        # 1280x800 (29.4 FPS), so two trials, not one per mode.
        self.assertEqual(len(c.results), 2)
        self.assertEqual((mode, status), ("1280x800", "BELOW_FLOOR"))
        self.assertAlmostEqual(value, 29.44, places=2)

    def test_target_met_after_step(self):
        fps = lambda m: 60.0 if cal.pixels(m) <= 1440 * 900 else 40.0
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        self.assertEqual(run(c, fps)[0::2], ("1440x900", "TARGET_MET"))

    def test_low_refresh_display_targets_its_refresh(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), "50")
        self.assertEqual(run(c, lambda m: 48.0)[2], "TARGET_MET")

    def test_unsupported_mode_is_skipped(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        self.assertEqual(run(c, lambda m: 60.0, unsupported={"1920x1200"})[0], "1680x1050")

    def test_no_counter_means_unavailable_not_guessed(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        m = c.next_mode(); c.record(m, [55.0] * 3)
        self.assertIsNone(c.next_mode())
        self.assertEqual(c.outcome(), (None, None, "CALIBRATION_UNAVAILABLE"))

    def test_below_floor_keeps_best(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        self.assertEqual(run(c, lambda m: 12.0)[2], "BELOW_FLOOR")

    def test_57_fps_is_enough_even_uncapped(self):
        # Owner: a GPU at ~57 keeps the higher mode rather than dropping a step.
        c = cal.Calibration(["2560x1440", "1920x1080"], "2560x1440", (3840, 2160), "239.96")
        c.record("2560x1440", [57.2] * 20)
        self.assertEqual(c.outcome()[0::2], ("2560x1440", "TARGET_MET"))
        c = cal.Calibration(["2560x1440", "1920x1080"], "2560x1440", (3840, 2160), "60")
        c.record("2560x1440", [55.0] * 20)
        self.assertEqual(c.next_mode(), "1920x1080")

    def test_fastest_verified_wins_even_with_small_lead(self):
        order = ["gallium_nine", "dxvk2", "dxvk1", "wined3d_gl"]
        scores = dict(zip(order, [85.4, 50, 52, 27.9]))
        verdicts = {"gallium_nine": "MISMATCH", "dxvk2": "MATCH", "dxvk1": "MATCH"}
        self.assertEqual(cal.choose_engine(order, scores, verdicts), "dxvk1")
        scores["dxvk1"] = 50
        self.assertEqual(cal.choose_engine(order, scores, verdicts), "dxvk2")
        self.assertEqual(cal.choose_engine(order, scores, {}), "wined3d_gl")
        self.assertEqual(cal.choose_engine(order, {}, verdicts), "wined3d_gl")

    def test_display_change(self):
        def key(serial, connector="DP-1", native="1920x1200"):
            report = connector + " connected\n"
            if serial:
                report += "  EDID:\n" + ("    " + serial * 32 + "\n") * 8
            return cal.display_key(report, native, [native])
        self.assertNotEqual(key("a"), key("b"))
        self.assertEqual(key("a"), key("a", "DP-2"))
        self.assertNotEqual(key(None), key(None, "DP-2"))
        self.assertNotEqual(key("a"), key("a", native="1920x1080"))

    def test_result_with_and_without_engine(self):
        t = cal.result_text("0123456789abcdef", "wined3d_gl", None, None, "SINGLE_MODE", engine="wined3d_gl")
        self.assertEqual(cal.parse_result(t)["engine"], "wined3d_gl")
        self.assertNotIn("engine", cal.parse_result(cal.result_text("0123456789abcdef", "dxvk2", "1440x900", 60.0, "TARGET_MET")))

    def test_order_enforced(self):
        c = cal.Calibration(MODES, "1920x1200", (1920, 1200), 60)
        with self.assertRaises(ValueError):
            c.record("800x600", [60.0] * 20)

    def test_result_roundtrip_and_reuse_rules(self):
        text = cal.result_text("0123456789abcdef", "dxvk2", "1440x900", 59.5, "TARGET_MET")
        self.assertEqual(cal.parse_result(text)["mode"], "1440x900")
        self.assertIsNotNone(cal.reusable(text, "0123456789abcdef", "dxvk2"))
        self.assertIsNone(cal.reusable(text, "fedcba9876543210", "dxvk2"))   # moved USB
        self.assertIsNone(cal.reusable(text, "0123456789abcdef", "wined3d_gl"))
        self.assertIsNone(cal.parse_result(text.replace("1440x900", "../../x")))
        self.assertIsNone(cal.parse_result("V4_CALIBRATION_MODE=1440x900\n"))

XRANDR = """Screen 0: minimum 320 x 200, current 900 x 1440, maximum 16384 x 16384
DP-1 connected primary 900x1440+0+0 right (normal left inverted right x axis y axis) 518mm x 324mm
   1440x900      59.89 +  74.98*
   1280x1024     75.02    60.02
   1280x800      59.81
   1024x768      75.03    60.00
HDMI-1 disconnected (normal left inverted right x axis y axis)
   1920x1080     60.00
"""

class Xrandr(unittest.TestCase):
    def test_first_connected_output_preferred_and_refresh(self):
        listed, preferred, refresh = cal.xrandr_facts(XRANDR)
        self.assertEqual(listed, ["1440x900", "1280x1024", "1280x800", "1024x768"])
        self.assertEqual((preferred, refresh), ("1440x900", "74.98"))
        self.assertEqual(cal.xrandr_facts(""), ([], None, None))

    def test_realistic_xrandr_layouts(self):
        tv = ("Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384\n"
              "HDMI-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 1600mm x 900mm\n"
              "   3840x2160     30.00    25.00    24.00    29.97    23.98  \n"
              "   1920x1080     60.00 +  50.00    59.94*   30.00    24.00  \n"
              "   1920x1080i    60.00    50.00    59.94  \n"
              "   1280x720      60.00    50.00    59.94  \n"
              "   1920x1080_60.00  59.96  \n"
              "DP-1 connected 1280x1024+1920+0 (normal left inverted right x axis y axis) 376mm x 301mm\n"
              "   1280x1024     60.02*+\n")
        listed, preferred, refresh = cal.xrandr_facts(tv)
        # Interlaced and custom-named modes are never candidates; second output ignored.
        # 4K@30 only (TV input limit) is dropped as well.
        self.assertEqual(listed, ["1920x1080", "1280x720"])
        self.assertEqual((preferred, refresh), ("1920x1080", "59.94"))
        self.assertEqual(cal.ladder(listed, preferred, (3840, 2160))[0], "1920x1080")

    def test_key_separates_requested_renderer(self):
        self.assertNotEqual(cal.key("0123456789abcdef", "auto"), cal.key("0123456789abcdef", "wined3d_gl"))
        self.assertRegex(cal.key("0123456789abcdef", "auto"), "^[0-9a-f]{16}$")

if __name__ == "__main__":
    unittest.main()
