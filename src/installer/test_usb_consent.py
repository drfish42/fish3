"""Exercise the documented pre-boot edit with temporary directories only."""
from pathlib import Path
import runpy
import tempfile
import unittest

import initial_config
import install_checks

LIVE = Path(__file__).resolve().parents[1] / "live"


class UsbConsentTest(unittest.TestCase):
    def test_first_boot_choice_survives_install_independently_of_key(self):
        supervisor = runpy.run_path(str(LIVE / "session-supervisor-v4.py"))
        stock = (LIVE / "settings.ini").read_bytes()
        self.assertEqual(stock.count(b"accept_eula=false"), 1)
        for consent in (False, True):
            raw = stock.replace(b"accept_eula=false", b"accept_eula=true") if consent else stock
            for key in (b"", b"TEST-FIXTURE-ONLY"):
                with self.subTest(consent=consent, populated=bool(key)), tempfile.TemporaryDirectory() as tmp:
                    usb, disk = Path(tmp) / "usb", Path(tmp) / "disk"
                    usb.mkdir()
                    disk.mkdir()
                    (usb / "settings.ini").write_bytes(raw)
                    (usb / "license.txt").write_bytes(key)
                    self.assertEqual(install_checks.preferences.parse_document(raw)[:2], (consent, "auto"))
                    initial_config.copy(usb, disk)
                    for root in (usb, disk):
                        doc = supervisor["preferences"].parse_document((root / "settings.ini").read_bytes())
                        resolved = supervisor["resolve_auto"](doc, root, None)
                        self.assertEqual(resolved[:2], (consent, "commercial" if key else "demo"))

    def test_consent_is_not_an_erase_confirmation(self):
        for phrase in ("", "true", "accept_eula=true"):
            self.assertFalse(install_checks.confirmed(phrase))
        self.assertTrue(install_checks.confirmed("ERASE"))
