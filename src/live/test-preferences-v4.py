#!/usr/bin/env python3
"""No Wine, files, registry, real keys or hardware needed."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("prefs", Path(__file__).with_name("preferences-v4.py"))
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

class PreferencesTests(unittest.TestCase):
    def test_shipping_document_covers_parser_and_factory_defaults(self):
        text = Path(__file__).with_name("settings.ini").read_text()
        consent, mode, generation, values = p.parse_document(text.encode())
        self.assertEqual((consent, mode, generation), (False, "auto", None))
        self.assertEqual(p.parse_document.ignored, ())
        for name in p.KNOWN | {"registration_attempt", "registration", "accept_eula"}:
            self.assertRegex(text, rf"(?m)^(?:# )?{name}=")
        self.assertEqual(values["crystal"], "digital_clock")
        self.assertTrue(values["daily_restart"])
        self.assertFalse(values["performance_logging"])
        changes, snapshot = p.plan(values)
        self.assertEqual(p.plan(values, snapshot)[0], {})

    def test_factory(self):
        consent, opts = p.parse(b"[provisioning]\r\naccept_eula=true\r\n")
        self.assertTrue(consent)
        changes, snapshot = p.plan(opts)
        self.assertEqual(changes, p.DEFAULTS)
        self.assertEqual(snapshot, {})
        self.assertIn(("binary_le32", "BubbleColumn", 1), p.operations(changes))
        self.assertIn(("fish_profile", "FishSetList", "random16"), p.operations(changes))

    def test_sparse_factory_and_native_edits(self):
        changes, snapshot = p.plan({"music": True})
        self.assertEqual(changes, p.DEFAULTS | {"music": True})
        self.assertEqual(snapshot, {"music": True})
        self.assertEqual(p.plan({"music": True}, snapshot), ({}, snapshot))
        self.assertEqual(p.plan({"music": False}, snapshot)[0], {"music": False})

    def test_missing_and_reset(self):
        old = {"music": True}
        self.assertEqual(p.plan(None, old), ({}, old))
        self.assertEqual(p.plan({}, old, reset=True), (p.DEFAULTS, {}))
        with self.assertRaises(ValueError):
            p.plan(None)
        with self.assertRaises(ValueError):
            p.plan(None, old, reset=True)

    def test_strict_lines(self):
        for raw in (b"[DEFAULT]\n", b"[provisioning]\naccept_eula=",
                    b"[preferences]\nmusic=true\n  false",
                    b"[preferences]\nmusic:true", b"[preferences]\nmusic=true\x00",
                    b"[preferences]\nmusic=true\rvsync=false"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                p.parse(raw)

    def test_semantic_noop(self):
        _, a = p.parse(b"[preferences]\nvsync=true\nmusic=false\n")
        _, b = p.parse(b"\xef\xbb\xbf# Comment\r\n[preferences]\r\nmusic = FALSE ; comment\r\nVSYNC = TRUE\r\n")
        self.assertEqual(a, b)
        self.assertEqual(p.plan(b, a), ({}, a))

    def test_preserve_unrelated(self):
        old = {"music":False, "fish":"one_each", "crystal":"digital_clock"}
        new = old | {"music":True}
        changes, snapshot = p.plan(new, old)
        self.assertEqual(p.operations(changes), [("dword", "Music", 1)])
        self.assertEqual(snapshot, new)

    def test_removed_and_readded(self):
        self.assertEqual(p.plan({}, {"music":True}), ({}, {}))
        self.assertEqual(p.plan({"music":True}, {}), ({"music":True}, {"music":True}))

    def test_upgrade_is_not_factory(self):
        self.assertEqual(p.plan({}, {}), ({}, {}))

    def test_explicit_consent(self):
        for raw in (b"", b"[preferences]\nmusic=true", b"[provisioning]\naccept_eula=false"):
            self.assertFalse(p.parse(raw)[0])

    def test_crystal_visibility_is_explicit(self):
        _, options = p.parse(b"[preferences]\ncrystal=shown\n")
        changes, snapshot = p.plan(options, {"crystal": "hidden"})
        self.assertEqual(p.operations(changes), [("crystal_profile", "ShowCrystal", "shown")])
        self.assertEqual(p.plan(options, snapshot), ({}, snapshot))
        self.assertEqual(p.plan({}, snapshot), ({}, {}))

    def test_reject(self):
        for raw in (b"[preferences]\nmusic=true\nmusic=false",
                    b"[preferences]\nMUSIC=true\nmusic=false",
                    b"[provisioning]\naccept_eula=maybe",
                    b"[provisioning]\naccept_eula=true\ncommand=anything",
                    b"[DEFAULT]\nmusic=true",
                    b"[unknown]\nx=true",
                    b"\xff", b"x"*4097):
            with self.subTest(raw=raw[:32]), self.assertRaises(ValueError):
                p.parse(raw)

    def test_registration_document(self):
        self.assertEqual(p.parse_document(b"[provisioning]\naccept_eula=true\nregistration=commercial\nregistration_attempt=99\n[preferences]\nmusic=true"), (True, "commercial", 99, {"music": True}))
        self.assertEqual(p.parse_document(b"[provisioning]\naccept_eula=true"), (True, None, None, {}))
        self.assertEqual(p.parse_document(b"[provisioning]\nregistration=demo"), (False, "demo", None, {}))
        self.assertEqual(p.parse_document(b"[provisioning]\nregistration_attempt=2"), (False, None, 2, {}))

    def test_registration_rejects_noncanonical_input(self):
        for value in ("0", "00", "01", "+1", "-1", "100", "1.0", "١", "1 2", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                p.parse_document(("[provisioning]\nregistration=commercial\nregistration_attempt=" + value).encode())
        for raw in (b"[provisioning]\nregistration=automatic", b"[provisioning]\nregistration=demo\nregistration_attempt=2",
                    b"[provisioning]\nregistration=commercial\nregistration=demo",
                    b"[provisioning]\nregistration_attempt=1\nREGISTRATION_ATTEMPT=2",
                    b"[provisioning]\nlicense=CANARY"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                p.parse_document(raw)

    def test_bad_preference_lines_are_skipped_not_fatal(self):
        """Owner 2026-11-28: one mistyped preference must not throw away settings.ini."""
        doc = (b"[provisioning]\naccept_eula=true\nregistration=commercial\n[preferences]\n"
               b"music=yes\nfish=arbitrary\ncrystal=analog\nbubbles=false\nRegCode=anything\n"
               b"registration=commercial\nmusic2=%(other)s\n")
        self.assertEqual(p.parse_document(doc), (True, "commercial", None, {"bubbles": False}))
        self.assertEqual(p.parse_document.ignored, ("music", "fish", "crystal", "unknown"))
        self.assertEqual(p.parse_document(b"[preferences]\nbubbles=true\n")[3], {"bubbles": True})
        self.assertEqual(p.parse_document.ignored, ())

    def test_crystal_aliases(self):
        self.assertEqual(p.parse(b"[preferences]\ncrystal=off\n")[1], {"crystal": "hidden"})
        self.assertEqual(p.parse(b"[preferences]\ncrystal=ON\n")[1], {"crystal": "shown"})

    def test_resolution_option(self):
        self.assertEqual(p.parse(b"[preferences]\nresolution=2560x1080\n")[1], {"resolution": "2560x1080"})
        for bad in ("2560", "x1080", "0x0", "2560x1080x2", "99x99"):
            p.parse(("[preferences]\nresolution=" + bad + "\n").encode())
            self.assertEqual(p.parse_document.ignored, ("resolution",), bad)
        self.assertNotIn("resolution", repr(p.operations(p.plan({"resolution": "1920x1080"})[0])))
    def test_fish3_section_names_and_compatibility(self):
        new = b"[setup]\naccept_eula=true\nregistration=auto\n[ma3]\nfish=random16\n[fish3]\nrenderer=auto\n"
        self.assertEqual(p.parse_document(new), (True, "auto", None, {"fish": "random16", "renderer": "auto"}))
        old = b"[provisioning]\naccept_eula=true\n[preferences]\nfish=random16\nrenderer=auto\n"
        self.assertEqual(p.parse_document(old)[3], {"fish": "random16", "renderer": "auto"})
        mixed = b"[setup]\naccept_eula=true\n[preferences]\nfish=random16\n[fish3]\nrenderer=auto\n"
        self.assertEqual(p.parse_document(mixed)[3], {"fish": "random16", "renderer": "auto"})
        for bad, code in ((b"[setup]\naccept_eula=true\n[provisioning]\nregistration=auto\n", "CONFIG_SECTION"),
                          (b"[ma3]\nfish=random16\n[fish3]\nfish=one_each\n", "CONFIG_SYNTAX"),
                          (b"[MA3]\nfish=random16\n[ma3]\nmusic=false\n", "CONFIG_SECTION")):
            with self.assertRaisesRegex(ValueError, code):
                p.parse_document(bad)


if __name__ == "__main__":
    unittest.main()
