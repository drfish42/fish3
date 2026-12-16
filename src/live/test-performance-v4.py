import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

p=load("performance-v4")
prefs=load("preferences-v4")

class Test(unittest.TestCase):
    def test_fps(self):
        self.assertEqual(p.parse_fps(b"0024:trace:fps:wined3d_cs_exec_present 123 @ approx 35.10fps"),35.1)
        self.assertIsNone(p.parse_fps(b"secret @ approx 35.10fps"))
        self.assertIsNone(p.parse_fps(b"trace:fps:x @ approx 9999fps"))
    def test_modes(self):
        s="Screen 0: minimum 8 x 8, current 3440 x 1440, maximum 8192 x 8192\nDP-0 connected primary\n   3440x1440 59.97*+\n   640x480 60.00\nDP-1 disconnected\n"
        self.assertEqual(p.display(s),("3440x1440","59.97","3440x1440,640x480"))
    def test_delta(self):
        self.assertEqual(p.cpu_delta({"cpu0":(100,20)},{"cpu0":(200,40)}),"80.0")
    def test_csv(self):
        row=["NA"]*len(p.HEADER)
        self.assertTrue(p.validate_csv(p.csv_text([row])))
        row[3]="=cmd"
        self.assertFalse(p.validate_csv(p.csv_text([row])))
        self.assertFalse(p.validate_csv("raw secret"))
    def test_options(self):
        _, opts=prefs.parse(b"[preferences]\nperformance_logging=true\nperformance_repeat=false\nperformance_warmup_seconds=10\nperformance_sample_seconds=30\n")
        self.assertEqual(opts,dict(performance_logging=True,performance_repeat=False,performance_warmup_seconds=10,performance_sample_seconds=30))
        self.assertEqual(prefs.operations(opts),[])
        _, opts=prefs.parse(b"[preferences]\nperformance_sample_seconds=999\n")
        self.assertEqual(opts,{})
        self.assertFalse(p.Monitor(Path("."),{}).enabled)
    def test_disabled_launch_unchanged(self):
        monitor=p.Monitor(Path("."),{})
        with patch.object(p.subprocess,"Popen",return_value=Mock()) as spawn:
            monitor.start_app(Path("app.scr"),{"WINEDEBUG":"-all"})
            monitor.begin()
            monitor.close()
            self.assertEqual(spawn.call_args.kwargs["stderr"],p.subprocess.DEVNULL)
            self.assertEqual(spawn.call_args.kwargs["env"],{"WINEDEBUG":"-all"})
            self.assertIsNone(monitor.reader)
            self.assertIsNone(monitor.worker)
    def test_failed_alternate_start_uses_original_app_and_retains_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            monitor = p.Monitor(state, {"renderer": "dxvk"})
            app, trial = Mock(), Mock()
            original = state / "MarineAquarium3.scr"
            staged = state / "temp" / original.name
            env = {"WINEDEBUG": "-all"}

            def prepare(selection):
                selection.scr = staged
                selection.env = {"WINEDLLOVERRIDES": "d3d9=n"}
                selection.effective = "dxvk"

            stop_app = Mock()
            graphics = load("graphics-v4")
            spec = Mock()
            with patch.object(p.subprocess, "Popen", side_effect=[trial, app]) as spawn, \
                 patch.object(p.importlib.util, "spec_from_file_location", return_value=spec), \
                 patch.object(p.importlib.util, "module_from_spec", return_value=graphics), \
                 patch.object(graphics.Selection, "prepare", prepare):
                self.assertIs(monitor.start_app(original, env, startup_check=Mock(return_value=False),
                                                stop_app=stop_app), app)
            stop_app.assert_called_once_with(trial)
            self.assertEqual(spawn.call_args.args[0], ["wine", str(original), "/R"])
            self.assertEqual(spawn.call_args.kwargs["env"], env)
            self.assertIn("V4_RENDERER_STATUS=APP_START_FAILED", (state / "v4-renderer.txt").read_text())

    def test_gpu_telemetry_uses_render_device_and_labelled_hwmon(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gpu = root / "pci" / "gpu"
            hwmon = gpu / "hwmon" / "hwmon0"
            hwmon.mkdir(parents=True)
            driver = root / "drivers" / "amdgpu"
            driver.mkdir(parents=True)
            (gpu / "driver").symlink_to(driver)
            render = root / "class/drm/renderD128"
            render.mkdir(parents=True)
            (render / "device").symlink_to(gpu)
            (gpu / "gpu_busy_percent").write_text("23")
            (gpu / "pp_dpm_sclk").write_text("0: 350Mhz *")
            (hwmon / "freq2_label").write_text("mclk")
            (hwmon / "freq2_input").write_text("800000000")
            self.assertEqual(p.gpu_sample(root), ("23", "350000", "800000", "NA"))

    def test_missing_sensors(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(all(x=="NA" for x in p.sample(Path(d),Path(d),1)))

def _png(rows):
    import struct, zlib
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in rows)
    def chunk(k, b): return struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))
    w, h = len(rows[0]), len(rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

class FrameCheck(unittest.TestCase):
    def test_bounded_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            scene = [[(9, 80, 120), (1, 2, 3)]]
            p.retain_picture(root, "dxvk1", scene)
            self.assertEqual(p.png_pixels(p.picture_bytes(root, "dxvk1")), scene)
            self.assertEqual(p.picture_bytes(root, "../dxvk1"), b"")
            (root / "fish3-dxvk2.png").symlink_to(root / "fish3-dxvk1.png")
            self.assertEqual(p.picture_bytes(root, "dxvk2"), b"")
            (root / "fish3-dxvk1.png").write_bytes(b"x" * (p.MAX_PICTURE + 1))
            self.assertEqual(p.picture_bytes(root, "dxvk1"), b"")

    def test_decoder_and_stats(self):
        black = [[(0, 0, 0)] * 4] * 3
        scene = [[(10, 80, 200), (240, 200, 30), (0, 0, 0), (60, 60, 60)]] * 3
        self.assertEqual(p.png_pixels(_png(scene)), scene)
        self.assertEqual(p.frame_stats(black, black), (0.0, 1, 0.0))
        lit, colors, changed = p.frame_stats(black, scene)
        self.assertEqual((round(lit), colors, round(changed)), (75, 4, 75))

    def test_detail_and_verdict_detect_flat_scene(self):
        textured = [[(i * 37 % 256, i * 91 % 256, i * 53 % 256) for i in range(16)] for _ in range(4)]
        flat = [[(20, 60, 140)] * 16 for _ in range(4)]
        self.assertGreater(p.frame_detail(textured), 50)
        self.assertEqual(p.frame_detail(flat), 0.0)
        ref = (98.0, 630, 45.0, 40.0)
        self.assertEqual(p.picture_verdict(ref, (97.0, 600, 47.0, 38.0))[0], "MATCH")
        self.assertEqual(p.picture_verdict(ref, (95.0, 120, 40.0, 9.0))[0], "MISMATCH")
        # Fewer colours alone (e.g. darker scene) is not a mismatch.
        self.assertEqual(p.picture_verdict(ref, (90.0, 200, 40.0, 35.0))[0], "MATCH")
        self.assertEqual(p.picture_verdict(None, ref)[0], "UNKNOWN")

    def test_frame_check_uses_thumbnails_and_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            frames = iter([[[(0, 0, 0)] * 2] * 2, [[(200, 100, 50)] * 2] * 2])
            def run(args, **kw):
                Path(args[-1].replace(".png", "-thumb.png")).write_bytes(_png(next(frames)))
            self.assertEqual(p.frame_check(d, {}, run=run, sleep=lambda s: None), "V4_FRAME_CHECK=100.0:1:100.0:0.0")
            self.assertEqual(list(Path(d).iterdir()), [])
            self.assertEqual(p.frame_check(d, {}, run=lambda a, **k: None, sleep=lambda s: None),
                             "V4_FRAME_CHECK=UNAVAILABLE")

if __name__=="__main__": unittest.main()
