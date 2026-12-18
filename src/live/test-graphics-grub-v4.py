import importlib.util
from pathlib import Path
import unittest
import re
spec = importlib.util.spec_from_file_location("grub_graphics", Path(__file__).with_name("graphics-grub-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
BASE = '''set default=0
menuentry "Live system (amd64)" {
    linux /live/vmlinuz boot=live components persistence persistence-media=removable-usb username=aquarium quiet ---
    initrd /live/initrd.img
}
menuentry "Live system (amd64 fail-safe mode)" {
    linux /live/vmlinuz boot=live components memtest noapic noapm nodma nomce nolapic nosmp vga=788
    initrd /live/initrd.img
}
menuentry "Utilities..." {
    linux /live/memtest
}
'''


class Test(unittest.TestCase):
    def test_three_entries_start_safe_power(self):
        out = m.generate(BASE, ("item.pf2",))
        self.assertEqual(out.count("menuentry "), 3)
        titles = [line.split('"')[1] for line in out.splitlines() if line.startswith("menuentry ")]
        self.assertEqual(titles, ["Start the aquarium", "Safe mode (basic graphics)", "Power off"])
        self.assertIn("set default=0\nset timeout=5", out)
        self.assertIn("loadfont /boot/grub/fish3/unicode.pf2\nloadfont /boot/grub/fish3/item.pf2", out)
        self.assertIn("persistence persistence-media=removable-usb username=aquarium quiet loglevel=3 systemd.show_status=false ---", out)
        self.assertIn("components noapic noapm nodma nomce nolapic nosmp vga=788 nomodeset", out)
        for gone in ("Utilities", "memtest", "AMDGPU", "cik_support", "Live system", "amdgpu.enable"):
            self.assertNotIn(gone, out.split("loadfont", 1)[1])

    def test_safe_mode_without_failsafe_entry(self):
        base = BASE.split('menuentry "Live system (amd64 fail-safe')[0]
        out = m.generate(base)
        self.assertIn("username=aquarium quiet nomodeset ---", out)

    def test_bios_menu_matches(self):
        bios = m.isolinux(m.generate(BASE))
        self.assertEqual(bios.count("loglevel=3"), 1)
        self.assertIn("MENU LABEL Start the aquarium", bios)
        self.assertIn("APPEND initrd=/live/initrd.img boot=live components persistence", bios)
        self.assertIn("MENU LABEL Safe mode (basic graphics)", bios)
        self.assertIn("COM32 poweroff.c32", bios)
        self.assertEqual(bios.count("LABEL "), 6)

    def test_bios_menu_drops_grub_only_tokens(self):
        grub = m.generate(BASE.replace("quiet ---", "quiet findiso=${iso_path} ---"), ())
        bios = m.isolinux(grub)
        self.assertIn("findiso=${iso_path}", grub)
        self.assertNotIn("findiso", bios)
        self.assertNotIn("$", bios)
        self.assertIn("persistence-media=removable-usb", bios)

    def test_bad_input(self):
        for invalid in ("", BASE.replace(" persistence ", " "), BASE.replace("boot=live", "boot=install"),
                        BASE + "# amdgpu.cik_support=1\n", m.generate(BASE)):
            with self.subTest(invalid=invalid[:40]):
                with self.assertRaises(ValueError):
                    m.generate(invalid)

    def test_theme_for_live(self):
        text = m._installer_theme()({"item": "DejaVu Sans Regular 26"}, m.LIVE_TIMEOUT, items=3)
        self.assertIn("Nothing on this computer", text)

    def test_menu_and_footer_clearance(self):
        theme = m._installer_theme()
        for count, text in [(2, theme({})), (3, theme({}, m.LIVE_TIMEOUT, items=3))]:
            blocks = [dict(re.findall(r"^ +([a-z_]+) = (.+)$", part, re.M))
                      for part in text.split("\n+ ")[1:]]
            self.assertEqual(len(blocks), 5)
            menu = blocks[2]
            row = int(menu["item_height"])
            gap = int(menu["item_spacing"])
            padding = int(menu["item_padding"])
            self.assertGreaterEqual(int(menu["height"]), count * row + (count - 1) * gap + 2 * padding)
            for height in (480, 600, 720, 768, 800, 900, 1024, 1080, 1200, 1920, 2160):
                with self.subTest(items=count, height=height):
                    bottom = 0
                    for block in blocks:
                        percentage, offset = block["top"].split("%")
                        top = height * int(percentage) // 100 + int(offset or 0)
                        self.assertGreaterEqual(top - bottom, 5, block)
                        bottom = top + int(block["height"])
                    self.assertLessEqual(bottom, height)


if __name__ == "__main__":
    unittest.main()
