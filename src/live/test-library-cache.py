"""Run the boot selector against disposable paths. Never update the host cache."""
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


class Selector(unittest.TestCase):
    def run_case(self, *, cache=b"cache", mode="", installer=False, skip=False, noisy=False):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in ("etc/systemd/system", "proc", "run"):
                (root / path).mkdir(parents=True)
            if installer:
                (root / "etc/systemd/system/fishtank-install.service").touch()
            (root / "proc/cmdline").write_text("boot=live " + mode)
            (root / "etc/fish3-cache.sha256").write_text(
                sha256(b"cache").hexdigest() + "  etc/ld.so.cache\n")
            if cache is not None:
                (root / "etc/ld.so.cache").write_bytes(cache)
            script = Path(__file__).with_name("library-cache.sh").read_text()
            self.assertIn("exec /sbin/ldconfig -X", script)
            # Verify the selected action by its exit status. Some sha256sum
            # implementations print read errors even with --status.
            if noisy:
                script = 'sha256sum() { echo "etc/ld.so.cache: FAILED open or read"; return 1; }\n' + script
            script = script.replace("exec /sbin/ldconfig -X", "exit 42").replace("cd /\n", "")
            for prefix in ("/proc/", "/etc/", "/run/"):
                script = script.replace(prefix, "." + prefix)
            result = subprocess.run(["sh"], input=script, cwd=root, text=True,
                                    check=False, capture_output=True)
            self.assertEqual(result.returncode, 0 if skip else 42, result.stderr)
            if noisy:
                self.assertIn("FAILED open or read", result.stdout)
            self.assertEqual((root / "run/fish3-library-cache-ok").exists(), skip)

    def test_verified_normal(self):
        self.run_case(skip=True)

    def test_noisy_missing_cache(self):
        self.run_case(cache=None, noisy=True)

    def test_fallback(self):
        for case in (dict(cache=None), dict(cache=b"changed"),
                     dict(mode="nomodeset"), dict(installer=True)):
            with self.subTest(case=case):
                self.run_case(**case)


if __name__ == "__main__":
    unittest.main()
