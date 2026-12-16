"""Static guards for the FAT log exporter (Claude, 2026-12-03).

A 4096-byte summary cap silently discarded every export once calibration
records grew (T430 owner run): never again fail the whole export on size."""
from pathlib import Path
import re
import unittest

SCRIPT = (Path(__file__).with_name("export-config-log-v4-commercial.sh")).read_text()

class Limits(unittest.TestCase):
    def test_summary_limit_is_generous_and_truncates_instead_of_failing(self):
        self.assertNotRegex(SCRIPT, r'\[\[ \$\(stat -c %s "\$tmp"\) -le 4096 \]\]')
        limit = int(re.search(r'stat -c %s "\$tmp"\) > ([0-9]+)', SCRIPT).group(1))
        self.assertGreaterEqual(limit, 16384)
        self.assertIn("FISHTANK_EXPORT_TRUNCATED", SCRIPT)

    def test_free_space_gate_covers_the_limit(self):
        need = int(re.search(r"available \* blocksize >= ([0-9]+)", SCRIPT).group(1))
        self.assertGreater(need, 16384)

    def test_per_record_read_limit(self):
        self.assertIn('head -c 4096 -- "$1"', SCRIPT)

if __name__ == "__main__":
    unittest.main()
