import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("clock_screen", Path(__file__).with_name("clock-screen-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Test(unittest.TestCase):
    base = {"day": 31, "month": 1, "year": 2026, "hour": 23, "minute": 59}

    def test_wraps(self):
        self.assertEqual(m.step(self.base, "minute", 1)["minute"], 0)
        self.assertEqual(m.step(self.base, "hour", 1)["hour"], 0)
        self.assertEqual(m.step(self.base, "day", 1)["day"], 1)
        self.assertEqual(m.step(self.base, "month", -1)["month"], 12)

    def test_month_change_clamps_day(self):
        self.assertEqual(m.step(self.base, "month", 1), {**self.base, "month": 2, "day": 28})

    def test_year_bounds(self):
        self.assertEqual(m.step({**self.base, "year": 2099}, "year", 1)["year"], 2099)
        self.assertEqual(m.step({**self.base, "year": 2024}, "year", -1)["year"], 2024)

    def test_entry_text_parses_like_the_wizard(self):
        text = m.entry_text({"day": 4, "month": 12, "year": 2026, "hour": 9, "minute": 5})
        self.assertEqual(text, "2026-12-04 09:05")
        self.assertIsNotNone(m.wizard.parse(text, m.wizard.tzinfo("UTC")))

    def test_round_when_square_or_switched_on(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertEqual(m.circle_for(720, 720, state), (0, 0, 720))
            self.assertIsNone(m.circle_for(1280, 720, state))
            # Settings passes the unsaved circle; the boot screens read the saved one.
            self.assertEqual(m.circle_for(1280, 800, state, ("85", "50", "50")), (300, 60, 680))
            (state / "appliance-preferences-v4.json").write_text(json.dumps(
                {"display_mask": "circle", "display_mask_size": "50", "display_mask_x": "0"}))
            self.assertEqual(m.circle_for(1920, 1200, state), (0, 300, 600))


if __name__ == "__main__":
    unittest.main()
