import unittest
import uuid

from installed_grub import generation, menu


class InstalledGrubTests(unittest.TestCase):
    def test_generation_keeps_kernel_initramfs_and_live_root_paired(self):
        ids = {role: str(uuid.uuid4()) for role in ("releases", "state", "config")}
        release = "a" * 64
        boot = generation(release, ids, "ft-aabbccdd")
        self.assertEqual(boot.count("/releases/" + release), 3)
        self.assertIn(f"fishtank.state={ids['state']}", boot)
        self.assertNotIn("/active", boot)
        self.assertIn("source /previous/boot.cfg", menu(ids["releases"]))

    def test_rejects_untrusted_menu_values(self):
        with self.assertRaises(ValueError):
            menu("invalid\nhalt")
        partitions = {role: str(uuid.uuid4()) for role in ("releases", "state", "config")}
        with self.assertRaises(ValueError):
            generation("a" * 64, partitions, "bad label")
