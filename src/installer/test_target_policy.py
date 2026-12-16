from dataclasses import replace
import unittest

from target_policy import Disk, confirm, eligible


SOURCE = Disk((8, 0), "/sys/devices/source", "Live USB", "LIVE", 16_000_000_000,
              "usb", False, True, True, True)
TARGET = Disk((259, 0), "/sys/devices/target", "Local drive", "DRIVE-01", 64_000_000_000,
              "nvme", False, False, False, True)


class TargetPolicyTests(unittest.TestCase):
    def test_dedicated_internal_transports(self):
        for transport in ("sata", "nvme", "mmc"):
            with self.subTest(transport=transport):
                disk = replace(TARGET, transport=transport)
                self.assertEqual(eligible(SOURCE.device_number, [SOURCE, disk]), (disk,))

    def test_excludes_source_and_unsafe_targets(self):
        for fields in ({"busy": True}, {"topology_complete": False}, {"readonly": True},
                       {"removable": True}, {"transport": "usb"}, {"persistent_id": ""},
                       {"persistent_id": "LIVE"}, {"capacity": 0}):
            with self.subTest(fields=fields):
                self.assertEqual(eligible(SOURCE.device_number, [SOURCE, replace(TARGET, **fields)]), ())

    def test_ambiguous_source_and_topology_fail_closed(self):
        self.assertEqual(eligible((8, 32), [SOURCE, TARGET]), ())
        self.assertEqual(eligible(SOURCE.device_number, [SOURCE, TARGET, TARGET]), ())
        self.assertEqual(eligible(SOURCE.device_number, [replace(SOURCE, topology_complete=False), TARGET]), ())

    def test_confirmation_requires_exact_target_and_unchanged_snapshot(self):
        source = SOURCE
        self.assertTrue(confirm(TARGET, "ERASE DRIVE-01", source, source, [SOURCE, TARGET]))
        for response in ("", "cancel", "ERASE LIVE", "erase DRIVE-01"):
            self.assertFalse(confirm(TARGET, response, source, source, [SOURCE, TARGET]))
        self.assertFalse(confirm(TARGET, "ERASE DRIVE-01", source, replace(SOURCE, persistent_id="SWAPPED"), [SOURCE, TARGET]))
        self.assertFalse(confirm(TARGET, "ERASE DRIVE-01", source, source,
                                 [SOURCE, replace(TARGET, capacity=1)]))


if __name__ == "__main__":
    unittest.main()
