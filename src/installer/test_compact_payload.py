import hashlib
from pathlib import Path
import tempfile
import unittest

from compact_payload import BLOCK, LITERAL, RECORD, ZERO, regular_file, verified_payload


class CompactPayloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name) / "state.ext4"
        self.donor = self.base.with_suffix(".donor")
        self.donor.write_bytes(b"a" * BLOCK + b"b" * BLOCK + b"c" * BLOCK)
        self.literal = self.base.with_suffix(".literal")
        self.literal.write_bytes(b"d" * BLOCK)
        self.map = self.base.with_suffix(".map")
        self.records = [(ZERO, 0, 1), (0, 1, 2), (LITERAL, 0, 1)]
        self.write_map(self.records)
        self.expected = bytes(BLOCK) + b"b" * BLOCK + b"c" * BLOCK + b"d" * BLOCK

    def write_map(self, records):
        self.map.write_bytes(b"".join(RECORD.pack(*record) for record in records))

    def open_payload(self):
        return verified_payload(self.base, len(self.expected),
                                hashlib.sha256(self.expected).hexdigest(), [regular_file(self.donor)])

    def test_exact_reads_and_rewind(self):
        with self.open_payload() as stream:
            self.assertEqual(stream.read(31) + stream.read(len(self.expected)), self.expected)
            stream.seek(0)
            self.assertEqual(stream.read(len(self.expected)), self.expected)

    def test_corruption_is_rejected_before_stream_is_available(self):
        self.donor.write_bytes(b"x" * (3 * BLOCK))
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            with self.open_payload():
                self.fail("unverified bytes made available to disk writer")

    def test_invalid_maps_and_unused_literals_fail_closed(self):
        for records in (
            self.records[:-1],
            [*self.records, (ZERO, 0, 1)],
            [(ZERO, 1, 1), *self.records[1:]],
            [(1, 0, 1), *self.records[1:]],
            [(0, 3, 1), *self.records[1:]],
            [*self.records[:-1], (LITERAL, 1, 1)],
        ):
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.write_map(records)
                with self.open_payload():
                    self.fail("invalid map made available to disk writer")
        self.write_map(self.records)
        with self.literal.open("ab") as file:
            file.write(bytes(BLOCK))
        with self.assertRaisesRegex(ValueError, "trailing"):
            with self.open_payload():
                self.fail("unused literal bytes were accepted")
