#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import unittest

def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

diag = load("preference-diagnostics-v4")
guard = load("filter-preference-diagnostics-v4")

class Backend:
    def __init__(self):
        self.calls = []
        self.values = {}
    def read(self, name):
        self.calls.append(name)
        if name not in diag.FIELDS + ("FishSetList", "MA3Logolist.lst"):
            raise AssertionError("unexpected read")
        value = self.values.get(name)
        if isinstance(value, Exception):
            raise value
        return value

class Tests(unittest.TestCase):
    def setUp(self):
        self.backend = Backend()
    def record(self):
        return diag.render(self.backend, "after_apply")
    def test_empty(self):
        result = self.record()
        self.assertEqual(guard.sanitize(result.encode(), "after_apply"), result)
        self.assertEqual(self.backend.calls, list(diag.FIELDS) + ["FishSetList", "MA3Logolist.lst"])
        self.assertIn("RegCode=REDACTED", result)
    def test_typed(self):
        self.backend.values.update(Music=("dword", 0), BubbleColumn=("binary", b"\x01\0\0\0"),
                                   CurrentFishSet=("dword", 0), NumFishSets=("dword", 1),
                                   MA3Logolist_lst=("file", diag.CLOCK))
        self.backend.values["MA3Logolist.lst"] = ("file", diag.CLOCK)
        result = self.record()
        self.assertIn("PREF_Music=DWORD:0", result)
        self.assertIn("PREF_BubbleColumn=BINARY_LE32:1", result)
        self.assertIn("PREF_PLAYLIST=DIGITAL_CLOCK", result)
        self.assertEqual(guard.sanitize(result.encode(), "after_apply"), result)
    def test_fish_only_known_offsets(self):
        raw = bytearray(b"X"*260)
        raw[52:164] = b"\0"*112
        raw[252:260] = b"\x10\0\0\0"*2
        self.backend.values["FishSetList"] = ("binary", bytes(raw))
        result = self.record()
        self.assertIn("PREF_FISH_TOTAL=16", result)
        self.assertNotIn("XXXX", result)
        self.assertEqual(guard.sanitize(result.encode(), "after_apply"), result)
    def test_no_raw_payload_or_error(self):
        self.backend.values.update(Music=("dword", 123456), FishSetList=("binary", b"PRIVATE"*40),
                                   MouseExit=ValueError("SECRET_FIXTURE"))
        self.backend.values["MA3Logolist.lst"] = ("file", b"SECRET_FIXTURE")
        result = self.record()
        for bad in ("SECRET_FIXTURE", "PRIVATE", "123456"):
            self.assertNotIn(bad, result)
        self.assertEqual(guard.sanitize(result.encode(), "after_apply"), result)
    def test_reject_injected_lines(self):
        base = self.record()
        for invalid in (base.replace("REDACTED", "SECRET_FIXTURE"),
                        base.replace("PREF_Music=ABSENT", "PREF_Music=DWORD:42"),
                        base.replace("PREF_Music=ABSENT", "PREF_Music=ABSENT\nRegCode=SECRET_FIXTURE"),
                        base + "extra\n", base[:30], base.replace("after_apply", "before_apply"),
                        base.replace("PREF_Music=ABSENT", "PREF_Music=ABSENT\x00")):
            with self.subTest(invalid=invalid[:20]):
                with self.assertRaises((ValueError, IndexError)):
                    guard.sanitize(invalid.encode(), "after_apply")
    def test_phase_rejection(self):
        with self.assertRaises(ValueError):
            diag.render(self.backend, "arbitrary")
        self.assertEqual(self.backend.calls, [])

if __name__ == "__main__":
    unittest.main()
