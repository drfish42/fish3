import importlib.util
import unittest
from pathlib import Path

from live_install_grub import ENTRY, MODE, POWER_ENTRY, generate, installer_only, theme


class LiveInstallGrubTests(unittest.TestCase):
    def test_keeps_live_default_and_adds_only_explicit_no_persistence_mode(self):
        original = ('set default=0\nmenuentry "Live system" {\n'
                    '    linux /live/vmlinuz boot=live components persistence persistence-media=removable-usb --- quiet\n'
                    '    initrd /live/initrd.img\n}\n')
        result = generate(original)
        self.assertTrue(result.startswith(original))
        added = result[len(original):]
        self.assertIn(f"--id={ENTRY}", added)
        self.assertIn("nopersistence fishtank.action=install --- quiet", added)
        self.assertNotIn("persistence-media", added)
        with self.assertRaisesRegex(ValueError, "already present"):
            generate(result)

    def test_unrecognized_first_menu_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            generate('menuentry "Other system" {\n    chainloader (hd0)+1\n}\n')

    def test_installer_only_accepts_the_fish3_live_menu(self):
        # Since e6e8a0b the source owner image boots the Fish³ Live menu, not
        # live-build's stock one (installer run 47445521895).
        path = Path(__file__).resolve().parents[1] / "live" / "graphics-grub-v4.py"
        spec = importlib.util.spec_from_file_location("graphics_grub_v4", path)
        live = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(live)
        stock = """set default=0
menuentry "Live system (amd64)" {
    linux /live/vmlinuz boot=live components persistence persistence-media=removable-usb username=aquarium findiso=${iso_path}
    initrd /live/initrd.img
}
menuentry "Live system (amd64 fail-safe mode)" {
    linux /live/vmlinuz boot=live components memtest noapic noapm nodma nomce nosmp nosplash vga=788
    initrd /live/initrd.img
}
"""
        menu = installer_only(live.generate(stock, ("item.pf2",)), ("item.pf2",))
        self.assertEqual(menu.count("menuentry "), 2)
        self.assertIn(MODE, menu)
        self.assertNotIn("nomodeset", menu)
        self.assertNotIn("Start the aquarium", menu)
        self.assertNotIn(" persistence ", menu)
        with self.assertRaises(ValueError):
            installer_only(menu)

    def test_installer_only_menu_has_install_default_and_power_off_only(self):
        original = ('set default=0\nmenuentry "Live system" {\n'
                    '    linux /live/vmlinuz boot=live components persistence persistence-media=removable-usb --- quiet splash\n'
                    '    initrd /live/initrd.img\n}\n'
                    'menuentry "Live system (fail-safe mode)" {\n    linux /live/vmlinuz boot=live noapic\n'
                    '    initrd /live/initrd.img\n}\n')
        result = installer_only(original, ("title.pf2",))
        self.assertEqual(result.count("menuentry "), 2)
        first = result.index("menuentry ")
        self.assertIn(f"--id={ENTRY}", result[first:result.index("}", first)])
        self.assertIn(f"--id={POWER_ENTRY}", result)
        self.assertIn("set default=0", result)
        self.assertIn("loadfont /boot/grub/fish3/unicode.pf2\nloadfont /boot/grub/fish3/title.pf2", result)
        self.assertIn(MODE, result)
        self.assertNotIn("persistence-media", result)
        self.assertNotIn(" splash", result)
        self.assertNotIn("Live system", result)
        self.assertIn("    halt", result)
        self.assertNotIn("³", result.split("loadfont", 1)[1])
        with self.assertRaisesRegex(ValueError, "already present"):
            installer_only(result)

    def test_theme_names_fonts_and_logo(self):
        text = theme({"title": "DejaVu Sans Bold 40", "item": "DejaVu Sans Regular 24"})
        self.assertIn('file = "logo.png"', text)
        self.assertIn('file = "title.png"', text)
        self.assertNotIn("³", text)
        self.assertIn('"DejaVu Sans Regular 24"', text)
        self.assertIn('id = "__timeout__"', text)
