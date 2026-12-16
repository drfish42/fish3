from pathlib import Path
import runpy
import shutil
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1]
check = runpy.run_path(str(SRC / "installer/check-distribution.py"))["check"]


class DistributionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copy(SRC / "live/settings.ini", self.root)
        (self.root / "license.txt").touch()
        shutil.copy(SRC / "live/start-here.txt", self.root / "START HERE.txt")

    def test_guides(self):
        for kind in ("installer", "live"):
            shutil.copy(SRC / kind / "start-here.txt", self.root / "START HERE.txt")
            check(self.root)

    def test_extras(self):
        for name in ("MarineAquarium3.exe", "fishtank.log", "fish3-test.png", ".hidden"):
            (self.root / name).touch()
            with self.assertRaises(ValueError):
                check(self.root)
            (self.root / name).unlink()

    def test_key(self):
        (self.root / "license.txt").write_text("test")
        with self.assertRaises(ValueError):
            check(self.root)

    def test_consent(self):
        ini = self.root / "settings.ini"
        ini.write_text(ini.read_text().replace("accept_eula=false", "accept_eula=true"))
        with self.assertRaises(ValueError):
            check(self.root)
