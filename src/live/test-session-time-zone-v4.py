"""time_zone= session option for the digital clock (Claude, 2026-11-27).

Omitted: MA3 shows the hardware clock as-is. Set: hardware clock is UTC and
Wine/MA3 shows the named IANA zone. Never a registry write; an unresolvable
name falls back to the hardware clock instead of failing the session.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("lifecycle_tz_v4", Path(__file__).with_name("session-lifecycle-v4.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
prefs = m.supervisor.preferences

def doc(line):
    return ("[provisioning]\r\naccept_eula=true\r\nregistration=demo\r\n[preferences]\r\n"
            "crystal=digital_clock\r\n" + line).encode()

class Parser(unittest.TestCase):
    def test_accepts_and_preserves_case(self):
        _, _, _, opts = prefs.parse_document(doc("time_zone = America/New_York\r\n"))
        self.assertEqual(opts["time_zone"], "America/New_York")
        _, _, _, opts = prefs.parse_document(doc("time_zone=UTC\r\n"))
        self.assertEqual(opts["time_zone"], "UTC")

    def test_rejects_bad_names(self):
        for bad in ("../etc/passwd", "/etc/localtime", "America/../../x", "New York",
                    "America/New_York/a/b", "1abc", ""):
            self.assertNotIn("time_zone", prefs.parse_document(doc("time_zone=" + bad + "\r\n"))[3], bad)

    def test_never_a_registry_operation(self):
        changed, _ = prefs.plan({"time_zone": "America/New_York", "bubbles": False})
        ops = prefs.operations(changed)
        self.assertNotIn("time_zone", repr(ops))
        self.assertEqual(len(ops), len(prefs.operations(prefs.plan({"bubbles": False})[0])))

class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.zi = Path(self.tmp.name) / "zoneinfo"
        (self.zi / "America").mkdir(parents=True)
        (self.zi / "America" / "New_York").write_bytes(b"TZif")
        (self.zi / "UTC").write_bytes(b"TZif")

    def tearDown(self):
        self.tmp.cleanup()

    def test_omitted_is_hardware_clock(self):
        self.assertEqual(m.time_zone({}, self.zi), (None, "V4_TIME_ZONE=HARDWARE_CLOCK"))
        self.assertEqual(m.time_zone(None, self.zi), (None, "V4_TIME_ZONE=HARDWARE_CLOCK"))

    def test_known_zone(self):
        self.assertEqual(m.time_zone({"time_zone": "America/New_York"}, self.zi),
                         ("America/New_York", "V4_TIME_ZONE=America/New_York"))

    def test_unknown_zone_falls_back(self):
        self.assertEqual(m.time_zone({"time_zone": "Mars/Olympus"}, self.zi),
                         (None, "V4_TIME_ZONE=UNAVAILABLE"))
        self.assertEqual(m.time_zone({"time_zone": "America"}, self.zi),
                         (None, "V4_TIME_ZONE=UNAVAILABLE"))

    def test_missing_config_reuses_previous_zone(self):
        state = Path(self.tmp.name)
        self.assertEqual(m.previous_time_zone(state), {})
        m.record(state, "v4-time-zone.txt", "V4_TIME_ZONE=America/New_York")
        self.assertEqual(m.previous_time_zone(state), {"time_zone": "America/New_York"})
        m.record(state, "v4-time-zone.txt", "V4_TIME_ZONE=HARDWARE_CLOCK")
        self.assertEqual(m.previous_time_zone(state), {})

class Lifecycle(unittest.TestCase):
    def test_time_zone_not_counted_as_deferred_preference(self):
        class Backend:
            playlist_dir = None
            def __init__(self): self.values = {}
            def read(self, name): return self.values.get(name)
            def write(self, name, value): self.values[name] = value
            def delete(self, name): self.values.pop(name, None)
            def flush(self): pass
        with tempfile.TemporaryDirectory() as d:
            state = Path(d).resolve()
            prepared = SimpleNamespace(options={"bubbles": False, "time_zone": "UTC"})
            m.apply_scalars(SimpleNamespace(state=state), prepared, Backend())
            lines = (state / "v4-preference.txt").read_text().split()
            self.assertIn("V4_PREF_COMPLEX=NOT_REQUESTED", lines)
            self.assertIn("V4_PREF_STATUS=PREF_APPLIED", lines)

if __name__ == "__main__":
    unittest.main()
