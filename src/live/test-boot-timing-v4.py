import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("boot_timing", Path(__file__).with_name("boot-timing-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

SUMMARY = ("Startup finished in 6.123s (firmware) + 2.001s (loader) + 1.9s (kernel) + 1min 34.208s (initrd) "
           "+ 31.5s (userspace) = 2min 15.732s\ngraphical.target reached after 31.4s in userspace.\n")
BLAME = "1min 12.310s live-config.service\n     8.002s systemd-udev-settle.service\n 650ms ifupdown.service\n 9ms x.service\n"


class Test(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(m.seconds("1min 2.345s"), 62.345)
        self.assertEqual(m.seconds("345ms"), 0.345)
        self.assertEqual(m.seconds("1h 2min 3s"), 3723)
        self.assertIsNone(m.seconds("soon"))

    def test_stages_and_slowest(self):
        st = m.stages(SUMMARY)
        self.assertEqual(st["initrd"], 94.208)
        self.assertEqual(st["total"], 135.732)
        self.assertEqual(st["firmware"], 6.123)
        self.assertEqual(m.slowest(BLAME)[0], ("live-config.service", 72.31))
        self.assertEqual(len(m.slowest(BLAME)), 3)

    def test_lines_fit_the_export_pattern(self):
        import re
        pattern = re.compile(r"V4_BOOT_(FIRMWARE|LOADER|KERNEL|INITRD|USERSPACE|TOTAL|SESSION)=[0-9]{1,5}(\.[0-9]{1,3})?"
                             r"|V4_BOOT_SLOW=[A-Za-z0-9@._-]{1,64}:[0-9]{1,5}(\.[0-9]{1,3})?")
        out = m.lines(140.27, SUMMARY, BLAME)
        self.assertEqual(out[0], "V4_BOOT_SESSION=140.3")
        for line in out:
            self.assertRegex(line, pattern)
        self.assertEqual(m.lines(9.0, "", ""), ["V4_BOOT_SESSION=9.0"])


if __name__ == "__main__":
    unittest.main()
