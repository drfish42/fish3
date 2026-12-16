"""Guard for crystal=digital_clock in the V4 lifecycle (Claude, 2026-11-27).

Clock is applied only into MA3's existing %APPDATA% folder, never created;
otherwise it is deferred and retried on the next boot (bisect C, run 45919827838).
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("lifecycle_v4", Path(__file__).with_name("session-lifecycle-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class Backend:
    def __init__(self, playlist_dir):
        self.playlist_dir = playlist_dir
        self.values = {"ShowCrystal": ("dword", 1), "EtchedDigiClock": ("dword", 0)}
    def read(self, name):
        return self.values.get(name)
    def write(self, name, value):
        if name == m.registry.PLAYLIST and (self.playlist_dir is None or not self.playlist_dir.is_dir()):
            raise AssertionError("playlist written without MA3 folder")
        self.values[name] = value
    def delete(self, name):
        self.values.pop(name, None)
    def flush(self):
        pass

def boot(state, backend):
    prepared = SimpleNamespace(options={"crystal": "digital_clock", "bubbles": False})
    session = SimpleNamespace(state=state)
    m.apply_scalars(session, prepared, backend)
    return (state / "v4-preference.txt").read_text().split()

class ClockGuard(unittest.TestCase):
    def test_deferred_without_folder_then_applied_when_ma3_created_it(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d).resolve()
            folder = state / "Marine Aquarium 3"
            backend = Backend(None)
            lines = boot(state, backend)
            self.assertIn("V4_PREF_CRYSTAL=DEFERRED_NO_MA3_FOLDER", lines)
            self.assertIn("V4_PREF_COMPLEX=DEFERRED", lines)
            self.assertFalse(folder.exists())
            self.assertNotIn(m.registry.PLAYLIST, backend.values)
            folder.mkdir()  # as MA3 itself would
            backend.playlist_dir = folder
            lines = boot(state, backend)
            self.assertIn("V4_PREF_CRYSTAL=DIGITAL_CLOCK", lines)
            self.assertEqual(backend.values[m.registry.PLAYLIST], ("file", m.tx.CLOCK_PLAYLIST))
            self.assertEqual(backend.values["EtchedDigiClock"], ("dword", 1))
            self.assertIn("V4_PREF_STATUS=PREF_UNCHANGED", boot(state, backend))

if __name__ == "__main__":
    unittest.main()
