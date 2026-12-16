from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from source import source_disk
from target_policy import Disk


class SourceTests(unittest.TestCase):
    def test_same_usb_ancestry_and_ambiguity(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            links = root / "dev/block"
            links.mkdir(parents=True)
            media = []
            disks = []
            for i in range(2):
                usb = root / f"devices/usb{i}"
                disk = usb / f"sd{i}"
                partition = disk / f"sd{i}1"
                partition.mkdir(parents=True)
                (partition / "partition").touch()
                (usb / "subsystem").symlink_to(root / "bus/usb")
                (disk / "dev").write_text(f"8:{i * 16}")
                (links / f"8:{i * 16 + 1}").symlink_to(partition)
                mount = root / f"media{i}"
                (mount / "live").mkdir(parents=True)
                (mount / "live/zz-fishtank-demo.squashfs").touch()
                media.append(str(mount))
                disks.append(Disk((8, i * 16), str(disk), "USB", f"source{i}",
                                  1000000, "usb", True, True, True, True))
            def source_mount(args, **kwargs):
                index = media.index(args[-1])
                return SimpleNamespace(returncode=0, stdout=f"8:{index * 16 + 1} iso9660 ro,nodev\n")
            self.assertEqual(source_disk(disks, media[:1], root, source_mount), disks[0])
            self.assertIsNone(source_disk(disks, media, root, source_mount))
            (root / "devices/usb0/subsystem").unlink()
            self.assertIsNone(source_disk(disks, media[:1], root, source_mount))
