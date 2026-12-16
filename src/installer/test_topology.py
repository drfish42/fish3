import json
from pathlib import Path
import tempfile
import unittest

from topology import inventory


class TopologyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sysroot = Path(self.temp.name)
        self.links = self.sysroot / "dev/block"
        self.links.mkdir(parents=True)
        self.disk = self.sysroot / "devices/nvme0n1"
        self.partition = self.disk / "nvme0n1p1"
        for number, path in (("259:0", self.disk), ("259:1", self.partition)):
            (path / "holders").mkdir(parents=True)
            (self.links / number).symlink_to(path)
        (self.partition / "partition").touch()
        self.part = {"type": "part", "maj:min": "259:1", "mountpoints": [None]}
        self.node = {"type": "disk", "maj:min": "259:0", "tran": "nvme", "ro": False,
                     "rm": False, "size": 64_000_000_000, "model": "Test drive",
                     "serial": "TEST-ID", "wwn": None, "mountpoints": [None],
                     "children": [self.part]}

    def run_inventory(self):
        return inventory(json.dumps({"blockdevices": [self.node]}), self.sysroot)

    def test_stable_partition_observation(self):
        self.node.update(model="Test drive  ", serial="TEST-ID    ", wwn="  ")
        disk, = self.run_inventory()
        self.assertEqual(disk.persistent_id, "TEST-ID")
        self.assertFalse(disk.busy)

    def test_mount_swap_or_holders_exclude_target(self):
        for value in ("/mnt/data", "[SWAP]"):
            self.part["mountpoints"] = [value]
            self.assertTrue(self.run_inventory()[0].busy)
        self.part["mountpoints"] = [None]
        (self.partition / "holders/dm-0").touch()
        self.assertTrue(self.run_inventory()[0].busy)

    def test_emmc_uses_kernel_cid_and_excludes_auxiliary_regions(self):
        path = self.sysroot / "devices/mmcblk0"
        (path / "holders").mkdir(parents=True)
        (path / "device").mkdir()
        for name, value in (("type", "MMC"), ("name", "Builtin eMMC"), ("cid", "ab" * 16)):
            (path / "device" / name).write_text(value)
        (self.links / "179:0").symlink_to(path)
        self.node.update({"maj:min": "179:0", "model": None, "serial": None, "tran": None, "children": []})
        disk, = self.run_inventory()
        self.assertEqual((disk.transport, disk.model, disk.persistent_id), ("mmc", "Builtin eMMC", "ab" * 16))
        (path / "device/cid").write_text("0" * 32)
        self.assertEqual(self.run_inventory(), ())
        aux = self.sysroot / "devices/mmcblk0boot0"
        (aux / "holders").mkdir(parents=True)
        (self.links / "179:8").symlink_to(aux)
        self.node["maj:min"] = "179:8"
        disk, = self.run_inventory()
        self.assertEqual(disk.transport, "")

    def test_incomplete_mount_or_partition_observation_fails_closed(self):
        self.part["mountpoints"] = None
        self.assertEqual(self.run_inventory(), ())
        self.node["children"] = []
        self.assertEqual(self.run_inventory(), ())


if __name__ == "__main__":
    unittest.main()
