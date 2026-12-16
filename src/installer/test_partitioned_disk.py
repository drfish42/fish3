import hashlib
import io
from pathlib import Path
import tempfile
import unittest

from partitioned_disk import Payload, write_layout


class PartitionWriterTests(unittest.TestCase):
    def setUp(self):
        disk = tempfile.TemporaryFile()
        self.addCleanup(disk.close)
        disk.write(b"o" * 4096)
        self.target = disk
        self.primary = b"p" * 512
        self.backup = b"b" * 512
        self.data = b"fixture payload" * 32
        self.payload = Payload(Path("unused"), len(self.data), hashlib.sha256(self.data).hexdigest())

    def test_verified_payload_is_written_between_gpt_regions(self):
        write_layout(self.target, 4096, self.primary, self.backup,
                     [(1024, self.payload, io.BytesIO(self.data))])
        self.target.seek(0)
        result = self.target.read()
        self.assertEqual(result[:512], self.primary)
        self.assertEqual(result[1024:1024 + len(self.data)], self.data)
        self.assertEqual(result[-512:], self.backup)

    def test_short_payload_invalidates_gpt_before_install_can_be_discovered(self):
        with self.assertRaisesRegex(OSError, "short disk write"):
            write_layout(self.target, 4096, self.primary, self.backup,
                         [(1024, self.payload, io.BytesIO(b"interrupted"))])
        self.target.seek(0)
        result = self.target.read()
        self.assertEqual(result[:512], bytes(512))
        self.assertEqual(result[-512:], bytes(512))
