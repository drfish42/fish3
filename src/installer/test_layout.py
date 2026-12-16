import unittest

from layout import GIB, MIB, plan


class LayoutTests(unittest.TestCase):
    def test_disk_geometry_sector_sizes_and_upgrade_capacity(self):
        for sector in (512, 4096):
            part = plan(8 * GIB, sector, 1700 * MIB, 2 * GIB)
            self.assertEqual([p.role for p in part], ["bios", "efi", "releases", "state", "config"])
            self.assertTrue(all(p.first * sector % MIB == 0 for p in part))
            self.assertTrue(all(a.last < b.first for a, b in zip(part, part[1:])))
            self.assertLess((part[-1].last + 1) * sector, 8 * GIB)
            self.assertGreater((part[2].last - part[2].first + 1) * sector, 3400 * MIB)

    def test_small_or_unsupported_disks_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "too small"):
            plan(4 * GIB, 512, 1700 * MIB, 2 * GIB)
        with self.assertRaisesRegex(ValueError, "sector"):
            plan(8 * GIB, 2048, 1700 * MIB, 2 * GIB)
