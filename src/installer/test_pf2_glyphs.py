import struct
import unittest

from pf2_glyphs import codepoints, font_name


def section(name, body):
    return name + struct.pack(">I", len(body)) + body


class Test(unittest.TestCase):
    def test_reads_chix(self):
        chix = b"".join(struct.pack(">IBI", cp, 0, 0) for cp in (0x41, 0xB3))
        data = section(b"FILE", b"PFF2") + section(b"NAME", b"x\0") + section(b"CHIX", chix)
        self.assertEqual(codepoints(data), {0x41, 0xB3})

    def test_font_name(self):
        data = section(b"FILE", b"PFF2") + section(b"NAME", b"DejaVu Sans Book 26\0")
        self.assertEqual(font_name(data), "DejaVu Sans Book 26")

    def test_no_chix(self):
        with self.assertRaises(ValueError):
            codepoints(section(b"FILE", b"PFF2"))


if __name__ == "__main__":
    unittest.main()
