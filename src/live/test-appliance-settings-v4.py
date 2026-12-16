import importlib.util
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "settings", Path(__file__).with_name("appliance-settings-v4.py"))
settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings)


class ApplianceSettingsTests(unittest.TestCase):
    def test_validated_local_settings_without_native_or_license_access(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertEqual(settings.load(state), {})
            settings.save(state, {"bubbles": "false", "renderer": "wined3d_gl"})
            self.assertEqual(settings.load(state), {"renderer": "wined3d_gl"})
            self.assertEqual(list(state.iterdir()), [state / settings.FILENAME])
            settings.save(state, {"renderer": "unknown"})
            with self.assertRaises(ValueError):
                settings.load(state)

    def test_preview_retains_native_mode_of_rotated_panel(self):
        query = "HDMI-1 connected primary 1920x480+0+0 right (normal left inverted right x axis y axis)"
        with patch.object(settings.subprocess, "check_output", return_value=query):
            self.assertEqual(settings.display_target({"rotation": "auto"}),
                             ("HDMI-1", "480x1920", "right", "480x1920", "right"))


    def test_verified_display_geometry(self):
        for turn, expected in (("right", (720, 1280)), ("left", (720, 1280)),
                               ("normal", (1280, 720)), ("inverted", (1280, 720))):
            with patch.object(settings, "display_target", return_value=("HDMI-1", "1280x720", turn)):
                self.assertEqual(settings.verified_geometry("HDMI-1", "1280x720", turn), expected)
                with self.assertRaises(ValueError):
                    settings.verified_geometry("HDMI-1", "1920x1080", turn)

    def test_watchdog_after_preview_ready(self):
        for final, restores in (("", True), ("restore-complete\n", False)):
            with patch.object(settings.select, "select", return_value=([1], [], [])), \
                 patch.object(settings.sys, "stdin", StringIO("preview-ready\n" + final)), \
                 patch.object(settings, "restore_display") as restore:
                settings.preview_watchdog("Fixture", "1280x720", "normal")
                self.assertEqual(restore.called, restores)

    def test_display_watchdog_restores_on_timeout_or_window_exit(self):
        for ready, response in (([], ""), ([1], "")):
            with self.subTest(ready=bool(ready)):
                with patch.object(settings.select, "select", return_value=(ready, [], [])), \
                     patch.object(settings.sys, "stdin", StringIO(response)), \
                     patch.object(settings, "restore_display") as restore:
                    settings.preview_watchdog("Virtual-1", "1280x480", "normal")
                restore.assert_called_once_with("Virtual-1", "1280x480", "normal")

    def test_display_watchdog_accepts_acknowledged_restore(self):
        with patch.object(settings.select, "select", return_value=([1], [], [])), \
             patch.object(settings.sys, "stdin", StringIO("restore-complete\n")), \
             patch.object(settings, "restore_display") as restore:
            settings.preview_watchdog("Virtual-1", "1280x480", "normal")
        restore.assert_not_called()

    def test_choices_equal_to_settings_ini_are_not_overrides(self):
        deployment = {"rotation": "auto", "limit_60hz": True, "renderer": "auto"}
        selected = {"rotation": "right", "limit_60hz": "true", "renderer": "auto", "time_zone": ""}
        self.assertEqual(settings.merged_overrides(selected, {"renderer": "dxvk1"}, deployment), {"rotation": "right"})
        self.assertEqual(settings.effective("limit_60hz", {}, deployment), "true")
        self.assertEqual(settings.effective("rotation", {"rotation": "left"}, deployment), "left")
        with self.assertRaises(ValueError):
            settings.merged_overrides({"daily_restart_time": "25:99"}, {}, {})

    def test_fixed_power_requests(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as d:
            folder, run = Path(d), Mock()
            for action in ("reboot", "poweroff"):
                settings.request_power(action, folder, run)
                self.assertEqual((folder / action).read_bytes(), b"")
                self.assertEqual(run.call_args.args[0][-1], f"fish3-{action}.path")
            with self.assertRaises(ValueError):
                settings.request_power("../restart", folder, run)
            run.side_effect = OSError
            (folder / "poweroff").unlink()
            with self.assertRaises(OSError):
                settings.request_power("poweroff", folder, run)
            self.assertFalse((folder / "poweroff").exists())

    def test_oriented_results_and_reasons(self):
        self.assertEqual(settings.oriented_mode("480x1920", "auto"), "1920x480")
        self.assertEqual(settings.oriented_mode("1920x1200", "left"), "1200x1920")
        self.assertEqual(settings.oriented_mode("480x1920", "normal"), "480x1920")
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / "v4-calibration-trials.txt").write_text(
                "V4_CALIBRATION_ENGINE_FPS=gallium_nine:1920x1200:85.4:30\n"
                "V4_CALIBRATION_PICTURE=gallium_nine:MISMATCH:0.1:0.2\n"
                "V4_CALIBRATION_ENGINE_FPS=dxvk2:1920x1200:FAILED:0\n"
                "V4_CALIBRATION_ENGINE_FPS=dxvk1:1920x1200:25.0:30\n"
                "V4_CALIBRATION_ENGINE_CHOICE=wined3d_gl\n")
            notes = " ".join(settings.result_notes(state))
            for token in ("Rendering Artifacts Detected", "Probe failed", "Picture unverified", "safe fallback"):
                self.assertIn(token, notes)
            self.assertEqual(settings.engine_results(state)[0][0], ("gallium_nine", 85.4, False))

    def test_engine_results_from_calibration(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / "v4-calibration-trials.txt").write_text(
                "V4_CALIBRATION_ENGINE_CHOICE=dxvk2\nV4_CALIBRATION_ENGINE_FPS=dxvk1:1920x1200:49.58:30\n"
                "V4_CALIBRATION_ENGINE_FPS=dxvk2:1920x1200:48.15:30\nV4_CALIBRATION_ENGINE_FPS=wined3d_gl:1920x1200:28.87:40\n")
            rows, mode = settings.engine_results(state)
        self.assertEqual(mode, "1920x1200")
        self.assertEqual(rows[0], ("dxvk1", 49.58, False))
        self.assertIn(("dxvk2", 48.15, True), rows)

    def test_pages_only_hold_fish3_options(self):
        keys = {field[0] for fields in settings.PAGES.values() for field in fields
                if not field[0].startswith("@")}
        self.assertTrue(keys <= settings.ALLOWED)
        self.assertTrue(keys <= set(settings.DEFAULTS))
        self.assertEqual(keys, settings.LIVE_KEYS | settings.RESTART_KEYS)
        self.assertFalse(keys & settings.LEGACY_AQUARIUM)
        self.assertNotIn("resolution", keys)

    def test_layout_modes(self):
        self.assertEqual(settings.layout_mode(1920, 1200, False), "normal")
        self.assertEqual(settings.layout_mode(1024, 768, False), "normal")
        self.assertEqual(settings.layout_mode(720, 720, False), "round")
        self.assertEqual(settings.layout_mode(1920, 1200, True), "round")
        self.assertEqual(settings.layout_mode(1920, 480, False), "bar")
        self.assertEqual(settings.layout_mode(480, 1920, False), "tall")

    def test_round_circle_matches_the_mask(self):
        # mask.c: d = min(w*s/100, h*s/100); x = (w-d)*xpos/100.
        self.assertEqual(settings.round_circle(720, 720, False), (0, 0, 720))
        self.assertEqual(settings.round_circle(1920, 1200, False), (360, 0, 1200))
        self.assertEqual(settings.round_circle(1280, 800, True, 85, 50, 50), (300, 60, 680))
        self.assertEqual(settings.round_circle(1920, 1200, True, "100", "0", "100"), (0, 0, 1200))

    def test_save_effect(self):
        before = dict(settings.DEFAULTS)
        self.assertEqual(settings.save_effect(before, dict(before, display_mask="circle")), "live")
        self.assertEqual(settings.save_effect(before, dict(before, daily_restart_time="03:00")), "live")
        self.assertEqual(settings.save_effect(before, dict(before, display_mask="circle", renderer="dxvk2")),
                         "restart")
        self.assertEqual(settings.save_effect(before, dict(before, time_zone="Europe/London")), "restart")
        self.assertEqual(settings.save_effect(before, before), "none")

    def test_chunk_rows(self):
        self.assertEqual(settings.chunk_rows([50, 50, 50], 120), [[(0, 0), (1, 0)], [(2, 0)]])
        # Bar panel: rows spread over the three columns.
        self.assertEqual(settings.chunk_rows([50, 50, 50], 300, columns=3), [[(0, 0), (1, 1), (2, 2)]])
        self.assertEqual(settings.chunk_rows([50, 50, 50, 50], 100, columns=3),
                         [[(0, 0), (1, 0), (2, 1), (3, 1)]])
        self.assertEqual(len(settings.chunk_rows([60] * 7, 100, columns=3)), 3)
        self.assertEqual(settings.chunk_rows([200], 100), [[(0, 0)]])
        self.assertEqual(settings.chunk_rows([], 100), [[]])

    def test_step_values(self):
        times = settings.step_values("daily_restart_time", "07:10")
        self.assertEqual(times[0], ("00:00", "00:00"))
        self.assertIn(("07:10", "07:10"), times)
        self.assertLess(times.index(("07:00", "07:00")), times.index(("07:10", "07:10")))
        self.assertEqual(settings.step_values("display_mask_size", "85")[-1], ("100", "100 %"))
        self.assertIn(("0", "0 %"), settings.step_values("display_mask_x", "50"))

    def test_actions_are_never_overrides(self):
        self.assertEqual(settings.merged_overrides({"@clock": "x", "display_mask_size": "80"}, {}, {}),
                         {"display_mask_size": "80"})
        with self.assertRaises(ValueError):
            settings.merged_overrides({"display_mask": "ellipse"}, {}, {})


if __name__ == "__main__":
    unittest.main()
