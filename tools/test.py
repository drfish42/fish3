"""Run the portable source tests on Linux without building or writing media."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SUITES = {"live": "test-*.py", "installer": "test_*.py"}


def main():
    total = 0
    for folder, pattern in SUITES.items():
        tests = sorted((ROOT / "src" / folder).glob(pattern))
        if not tests:
            raise SystemExit(f"No tests found for {folder}")
        for test in tests:
            with tempfile.TemporaryDirectory() as tmp:
                env = dict(os.environ, HOME=tmp, TMPDIR=tmp, PYTHONDONTWRITEBYTECODE="1")
                # Load siblings in the test directory. Ignore PYTHONPATH and user packages.
                result = subprocess.run(
                    [sys.executable, "-E", "-s", "-B", "-m", "unittest", test.stem],
                    cwd=test.parent, env=env, timeout=90,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                count = re.search(r"^Ran ([0-9]+) tests? in ", result.stdout, re.M)
                if result.returncode or not count or not int(count[1]):
                    print(result.stdout)
                    raise SystemExit(f"Failed or empty suite: {test.name}")
                print(f"{test.name}  {count[1]}")
                total += int(count[1])
    print(f"{total} tests run")


if __name__ == "__main__":
    main()
