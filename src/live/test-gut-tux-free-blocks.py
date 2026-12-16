"""Offline tests of the build-only free-space guard."""
from pathlib import Path
import runpy
import tempfile
import unittest

module = runpy.run_path(str(Path(__file__).with_name("gut-tux-free-blocks.py")))
REPORT = """Block count:              16
Free blocks:              6
First block:              0
Block size:               4096
Blocks per group:         8
  Free blocks: 3-5, 7
  Free blocks: 10, 15
"""


class FreeBlocks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.original = Path(folder.name) / "original"
        self.copy = Path(folder.name) / "copy"
        self.data = b"X" * (4096 * 16)
        self.original.write_bytes(self.data)
        self.copy.write_bytes(self.data)

    def test_only_free_ranges(self):
        module["clean"](self.original, self.copy, REPORT)
        self.assertEqual(self.original.read_bytes(), self.data)
        self.assertEqual(self.copy.read_bytes(), b"".join(
            (b"\0" if i in (3, 4, 5, 7, 10, 15) else b"X") * 4096 for i in range(16)))

    def test_reject_metadata_change(self):
        with self.copy.open("r+b") as stream:
            stream.seek(1072)
            stream.write(b"Y")
        with self.assertRaisesRegex(ValueError, "allocated data changed"):
            module["clean"](self.original, self.copy, REPORT)

    def test_invalid_maps_never_write(self):
        for bad in ("0-2, 7", "3-5, 5", "3-5, 8", "3-4, 7", "3x5, 7", "3-5, 7\n  Free blocks: "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                module["clean"](self.original, self.copy, REPORT.replace("3-5, 7", bad))
            self.assertEqual(self.copy.read_bytes(), self.data)

    def test_reject_source_alias(self):
        with self.assertRaises(ValueError):
            module["clean"](self.original, self.original, REPORT)

    def test_free_data_must_be_zero(self):
        with self.assertRaisesRegex(ValueError, "free data remains"):
            module["verify"](self.data, self.data, [(4096, 8192)])


if __name__ == "__main__":
    unittest.main()
