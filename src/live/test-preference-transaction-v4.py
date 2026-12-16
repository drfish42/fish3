#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import unittest
import tempfile

spec = importlib.util.spec_from_file_location("tx", Path(__file__).with_name("preference-transaction-v4.py"))
tx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tx)

class Backend:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.writes = []
        self.fail = None
        self.corrupt = None
    def read(self, name):
        assert name in tx.ALL_NAMES | tx.READ_ONLY
        return self.values.get(name)
    def write(self, name, value):
        assert name in tx.ALL_NAMES
        self.writes.append(name)
        self.values[name] = value
        if self.corrupt == name:
            self.values[name] = ("dword", 99)
            self.corrupt = None
        if self.fail == name:
            self.fail = None
            raise RuntimeError("synthetic private detail")
    def delete(self, name):
        assert name in tx.ALL_NAMES
        self.values.pop(name, None)

class Tests(unittest.TestCase):
    def setUp(self):
        self.snapshots = []
        self.backend = Backend({"Music": ("dword", 0), "RegCode": ("opaque", b"synthetic"),
                                "FishSetList": ("binary", b"custom")})
        self.before = self.backend.values.copy()
    def apply(self, ops, commit=None):
        return tx.apply(self.backend, ops, {"music": True}, commit or self.snapshots.append)
    def test_scoped_write(self):
        self.assertEqual(self.apply([("dword","Music",1),("binary_le32","BubbleColumn",1)]),"PREF_APPLIED")
        self.assertEqual(self.backend.values["Music"],("dword",1))
        self.assertEqual(self.backend.values["BubbleColumn"],("binary",b"\x01\x00\x00\x00"))
        for key in ("RegCode","FishSetList"):
            self.assertEqual(self.backend.values[key],self.before[key])
        self.assertEqual(self.snapshots,[{"music":True}])
    def test_noop(self):
        self.assertEqual(self.apply([]),"PREF_NO_WRITES")
        self.assertEqual(self.backend.writes,[])
        self.assertEqual(self.backend.values,self.before)
    def test_equal_value(self):
        self.apply([("dword","Music",0)])
        self.assertEqual(self.backend.writes,[])
    def test_hidden_crystal(self):
        self.apply([("crystal_profile","ShowCrystal","hidden")])
        self.assertEqual(self.backend.values["ShowCrystal"],("dword",0))
    def test_crystal_visibility_reversible_and_preserves_profile(self):
        self.backend.values.update({"ShowCrystal": ("dword", 1),
                                    "EtchedDigiClock": ("dword", 1),
                                    "MA3Logolist.lst": ("file", b"DIGITALCLOCK, 10\r\n")})
        with tempfile.TemporaryDirectory() as d:
            with tx.StateStore(Path(d), {}) as store:
                for mode, value in (("hidden", 0), ("shown", 1)):
                    snapshot = {"crystal": mode}
                    self.assertEqual(tx.apply(self.backend, [("crystal_profile", "ShowCrystal", mode)],
                                              snapshot, store.commit, journal=store, flush=lambda: None), "PREF_APPLIED")
                    self.assertEqual(store.snapshot, snapshot)
                    self.assertEqual(self.backend.values["ShowCrystal"], ("dword", value))
                self.assertEqual(self.backend.writes, ["ShowCrystal", "ShowCrystal"])
                self.assertEqual(self.backend.values["EtchedDigiClock"], ("dword", 1))
                self.assertEqual(self.backend.values["MA3Logolist.lst"], ("file", b"DIGITALCLOCK, 10\r\n"))

    def test_reject_before_mutation(self):
        for bad in (("dword","RegCode",1),("dword","Music",2),
                    ("dword","Music",True),("fish_profile","FishSetList","random16"),
                    ("crystal_profile","ShowCrystal","analog")):
            with self.assertRaises(tx.TransactionError):
                self.apply([("dword","Music",1),bad])
        self.assertEqual(self.backend.writes,[])
        self.assertEqual(self.snapshots,[])
    def test_write_failure_after_mutation(self):
        self.backend.fail = "BubbleColumn"
        with self.assertRaisesRegex(tx.TransactionError,"^PREF_ROLLED_BACK$"):
            self.apply([("dword","Music",1),("binary_le32","BubbleColumn",1)])
        self.assertEqual(self.backend.values,self.before)
        self.assertEqual(self.snapshots,[])
    def test_readback_mismatch(self):
        self.backend.corrupt = "Music"
        with self.assertRaisesRegex(tx.TransactionError,"^PREF_ROLLED_BACK$"):
            self.apply([("dword","Music",1)])
        self.assertEqual(self.backend.values,self.before)
        self.assertEqual(self.snapshots,[])
    def test_snapshot_failure(self):
        def reject(_):
            raise RuntimeError("private")
        with self.assertRaisesRegex(tx.TransactionError,"^PREF_ROLLED_BACK$"):
            self.apply([("dword","Music",1)],reject)
        self.assertEqual(self.backend.values,self.before)
    def test_unknown_type(self):
        self.backend.values["Music"] = ("string","unknown")
        with self.assertRaisesRegex(tx.TransactionError,"^PREF_READ_FAILED$"):
            self.apply([("dword","Music",1)])
        self.assertEqual(self.backend.writes,[])
    def test_rollback_failure(self):
        original = self.backend.write
        def fail_rollback(name,value):
            if value == ("dword",0):
                raise RuntimeError("private")
            original(name,value)
        self.backend.write = fail_rollback
        self.backend.fail = "Music"
        with self.assertRaisesRegex(tx.TransactionError,"^PREF_ROLLBACK_FAILED$"):
            self.apply([("dword","Music",1)])
        self.assertEqual(self.snapshots,[])

    def fish_fixture(self):
        raw = bytearray((i*17 % 256 for i in range(260)))
        raw[52:164] = b"\0"*112
        raw[252:260] = b"\x10\0\0\0"*2
        self.backend.values.update({"FishSetList": ("binary", bytes(raw)),
            "CurrentFishSet": ("dword", 0), "NumFishSets": ("dword", 1)})
        return bytes(raw)

    def test_fish_patch_preserves_unknown_fields(self):
        original = self.fish_fixture()
        self.apply([("fish_profile", "FishSetList", "one_each")])
        changed = self.backend.values["FishSetList"][1]
        self.assertEqual(changed[:52], original[:52])
        self.assertEqual(changed[164:252], original[164:252])
        self.assertEqual(changed[52:164], b"\x01\0\0\0"*28)
        self.assertEqual(changed[252:260], b"\x1c\0\0\0\0\0\0\0")
        self.apply([("fish_profile", "FishSetList", "random16")])
        self.assertEqual(self.backend.values["FishSetList"], ("binary", original))

    def test_fish_rejects_custom_or_multiple_sets_before_mutation(self):
        original = self.fish_fixture()
        self.backend.values["NumFishSets"] = ("dword", 2)
        with self.assertRaisesRegex(tx.TransactionError, "^PREF_FISH_LAYOUT$"):
            self.apply([("dword", "Music", 1), ("fish_profile", "FishSetList", "one_each")])
        self.backend.values["NumFishSets"] = ("dword", 1)
        custom = bytearray(original)
        custom[52] = 2
        self.backend.values["FishSetList"] = ("binary", bytes(custom))
        with self.assertRaisesRegex(tx.TransactionError, "^PREF_FISH_LAYOUT$"):
            self.apply([("fish_profile", "FishSetList", "one_each")])
        self.assertEqual(self.backend.writes, [])
        self.assertEqual(self.snapshots, [])

    def test_digital_clock_then_hidden_preserves_playlist(self):
        self.backend.values["MA3Logolist.lst"] = ("file", b"custom fixture\r\n")
        self.apply([("crystal_profile", "ShowCrystal", "digital_clock")])
        self.assertEqual(self.backend.values["ShowCrystal"], ("dword", 1))
        self.assertEqual(self.backend.values["EtchedDigiClock"], ("dword", 1))
        self.assertEqual(self.backend.values["MA3Logolist.lst"], ("file", b"DIGITALCLOCK, 10\r\n"))
        self.backend.values["MA3Logolist.lst"] = ("file", b"native edit")
        self.apply([("crystal_profile", "ShowCrystal", "hidden")])
        self.assertEqual(self.backend.values["ShowCrystal"], ("dword", 0))
        self.assertEqual(self.backend.values["MA3Logolist.lst"], ("file", b"native edit"))

    def test_clock_group_rollback(self):
        self.backend.values["MA3Logolist.lst"] = ("file", b"custom fixture\r\n")
        before = self.backend.values.copy()
        self.backend.fail = "MA3Logolist.lst"
        with self.assertRaisesRegex(tx.TransactionError, "^PREF_ROLLED_BACK$"):
            self.apply([("crystal_profile", "ShowCrystal", "digital_clock")])
        self.assertEqual(self.backend.values, before)
        self.assertEqual(self.snapshots, [])

    def test_journal_commit_and_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            with tx.StateStore(directory, {}) as store:
                self.assertEqual(store.snapshot, {})
                self.assertEqual(tx.apply(self.backend, [("dword", "Music", 1)],
                    {"music": True}, store.commit, journal=store, flush=lambda: None), "PREF_APPLIED")
                self.assertFalse(store.pending)
            with tx.StateStore(directory, None) as store:
                self.assertEqual(store.snapshot, {"music": True})
                self.assertFalse(store.pending)
                self.assertEqual(store.recover(self.backend, lambda: None), "PREF_RECOVERY_NOT_NEEDED")

    def test_journal_interrupted_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            with tx.StateStore(directory, {"music": False}) as store:
                store.begin({"Music": ("dword", 0), "BubbleColumn": None},
                    {"Music": ("dword", 1), "BubbleColumn": ("binary", b"\1\0\0\0")}, {"music": True})
                self.backend.write("Music", ("dword", 1))
                self.backend.write("BubbleColumn", ("binary", b"\1\0\0\0"))
            with tx.StateStore(directory, None) as store:
                self.assertTrue(store.pending)
                with self.assertRaisesRegex(tx.TransactionError, "^PREF_PENDING$"):
                    tx.apply(self.backend, [], {}, store.commit, journal=store, flush=lambda: None)
                self.assertEqual(store.recover(self.backend, lambda: None), "PREF_RECOVERED")
                self.assertFalse(store.pending)
                self.assertEqual(store.snapshot, {"music": False})
                self.assertEqual(self.backend.values, self.before)

    def test_journal_refuses_unrecognized_state(self):
        with tempfile.TemporaryDirectory() as directory:
            with tx.StateStore(directory, {}) as store:
                store.begin({"Music": ("dword", 0)}, {"Music": ("dword", 1)}, {"music": True})
                self.backend.values["Music"] = ("dword", 99)
                with self.assertRaisesRegex(tx.TransactionError, "^PREF_RECOVERY_FAILED$"):
                    store.recover(self.backend, lambda: None)
                self.assertTrue(store.pending)
                self.assertEqual(self.backend.values["Music"], ("dword", 99))
                self.assertEqual(self.backend.writes, [])

    def test_journal_rollback_and_flush(self):
        with tempfile.TemporaryDirectory() as directory:
            with tx.StateStore(directory, {}) as store:
                self.backend.fail = "BubbleColumn"
                calls = []
                with self.assertRaisesRegex(tx.TransactionError, "^PREF_ROLLED_BACK$"):
                    tx.apply(self.backend, [("dword", "Music", 1), ("binary_le32", "BubbleColumn", 1)],
                        {"music": True}, store.commit, journal=store, flush=lambda: calls.append(True))
                self.assertEqual(calls, [True])
                self.assertFalse(store.pending)
                self.assertEqual(store.snapshot, {})
                self.assertEqual(self.backend.values, self.before)

    def test_journal_single_writer_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as directory:
            with tx.StateStore(directory, {}) as store:
                with self.assertRaisesRegex(tx.TransactionError, "^PREF_STATE_UNAVAILABLE$"):
                    with tx.StateStore(directory, {}):
                        self.fail()
                store.commit({})
            path = Path(directory) / "preferences-v4.json"
            path.write_text('{"version":1,"snapshot":{},"pending":null,"pending":null}')
            with self.assertRaisesRegex(tx.TransactionError, "^PREF_STATE_UNAVAILABLE$"):
                with tx.StateStore(directory, {}):
                    self.fail()

    def test_commit_uncertainty_does_not_undo_verified_writes(self):
        def uncertain(_):
            raise tx.CommitUncertain("synthetic fsync failure")
        with self.assertRaisesRegex(tx.TransactionError, "^PREF_COMMIT_UNCERTAIN$"):
            self.apply([("dword", "Music", 1)], uncertain)
        self.assertEqual(self.backend.values["Music"], ("dword", 1))

if __name__ == "__main__":
    unittest.main()
