import unittest

import install_checks as c
from target_policy import Disk, eligible


def disk(n, capacity, transport="sata", removable=False):
    return Disk((8, n), f"/sys/block/sd{n}", f"Model {n}", f"id-{n}", capacity, transport,
                False, removable, False, True)


class SettingsTest(unittest.TestCase):
    def test_missing_file_uses_defaults(self):
        self.assertEqual(c.check_settings(None)[0], None)

    def test_shipped_defaults_summary(self):
        data = (c.Path(__file__).parents[1] / "live" / "settings.ini").read_bytes()
        problem, warnings, summary = c.check_settings(data)
        self.assertIsNone(problem)
        self.assertEqual(warnings, ())
        self.assertEqual(summary, "Clock crystal · 16 random fish · licence asked on first start")

    def test_bad_preference_is_warning_with_line(self):
        data = b"[provisioning]\naccept_eula=true\n[preferences]\nfish=random16\ncrystal=digitalclock\n"
        problem, warnings, _ = c.check_settings(data)
        self.assertIsNone(problem)
        self.assertEqual(warnings, ((5, "crystal=digitalclock"),))

    def test_unknown_name_is_warning(self):
        data = b"[preferences]\nfishes=12\n"
        self.assertEqual(c.check_settings(data)[1], ((2, "fishes=12"),))

    def test_strict_provisioning_error_stops(self):
        data = b"[provisioning]\nregistration=maybe\n"
        self.assertIn("registration must be", c.check_settings(data)[0])

    def test_syntax_error_stops(self):
        self.assertIsNotNone(c.check_settings(b"[weird]\na=b\n")[0])

    def test_no_consent_noted(self):
        self.assertIn("licence asked", c.check_settings(b"[provisioning]\naccept_eula=false\n")[2])


class DiskTest(unittest.TestCase):
    def test_key_status_by_size_only(self):
        self.assertIn("Key found", c.key_status(29))
        self.assertIn("demo", c.key_status(0))
        self.assertIn("demo", c.key_status(None))

    def test_choices_split_small_and_exclude_source(self):
        disks = (disk(1, 30_000_000_000), disk(2, 250_000_000_000), disk(3, 4_000_000_000, "mmc"))
        usable, small = c.choices(disks, (8, 1), 10_000_000_000, eligible)
        self.assertEqual([d.model for d in usable], ["Model 2"])
        self.assertEqual([d.model for d in small], ["Model 3"])

    def test_describe(self):
        self.assertEqual(c.describe(disk(1, 250_059_350_016)), "Internal SATA · 250 GB")
        self.assertEqual(c.describe(disk(1, 7_800_000_000, "mmc")), "Built-in eMMC · 7.8 GB")

    def test_secure_boot_value(self):
        self.assertTrue(c.secure_boot(b"\x06\x00\x00\x00\x01"))
        self.assertFalse(c.secure_boot(b"\x06\x00\x00\x00\x00"))
        self.assertFalse(c.secure_boot(None))
        self.assertFalse(c.secure_boot(b""))

    def test_confirm_word(self):
        self.assertTrue(c.confirmed(" erase "))
        self.assertFalse(c.confirmed("ERASE 1"))


if __name__ == "__main__":
    unittest.main()
