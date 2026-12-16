"""Reject external exposure even when the VM has no listening services."""
import contextlib
import io
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
check = runpy.run_path(str(HERE / "gut-tux-network-runtime.py"))["check_report"]


class OfflineTest(unittest.TestCase):
    def test_power_readiness(self):
        verify = runpy.run_path(str(HERE / "gut-tux-network-runtime.py"))["check_power"]
        sample = """FISH3_POWER_BEGIN
Id=fish3-power.service
ActiveState=active
SubState=exited
Id=fish3-reboot.path
ActiveState=active
SubState=waiting
Id=fish3-poweroff.path
ActiveState=active
SubState=waiting
owner=aquarium mode=700
FISH3_POWER_END"""
        with contextlib.redirect_stdout(io.StringIO()):
            verify(sample)
            for before, after in [("=active", "=inactive"), ("waiting", "dead"),
                                  ("aquarium", "root"), ("700", "755"),
                                  ("reboot.path", "poweroff.path")]:
                with self.subTest(change=before), self.assertRaises(RuntimeError):
                    verify(sample.replace(before, after, 1))

    def test_audit(self):
        with TemporaryDirectory() as temp:
            subprocess.run(["bash", HERE / "gut-tux-offline.sh", temp], check=True)
            rules = (Path(temp) / "etc/nftables.conf").read_text()
        report = f"""FISH3_NETWORK_LINK
lo UNKNOWN
enp0s3 DOWN 52:54:00:12:34:56
FISH3_ADDRESS
lo UNKNOWN 127.0.0.1/8 ::1/128
enp0s3 DOWN
FISH3_ROUTES
FISH3_ROUTES_END
FISH3_COUNTERS
0
FISH3_FILTER
{rules}FISH3_FILTER_END
FISH3_NETWORK_UNITS
FISH3_NETWORK_SOCKETS
tcp LISTEN 0 10 127.0.0.1:7777 0.0.0.0:*
FISH3_NETWORK_SOCKETS_END"""
        with contextlib.redirect_stdout(io.StringIO()):
            check(report)
            for before, after in [
                ("52:54:00:", "00:00:01:"), ("127.0.0.1/8", ""),
                ("enp0s3 DOWN", "enp0s3 UP"), ("DOWN\n", "DOWN 192.0.2.1/24\n"),
                ("FISH3_ROUTES_END", "default via 192.0.2.254\nFISH3_ROUTES_END"),
                ("\n0\n", "\n1\n"), ("policy drop", "policy accept"),
                ("127.0.0.1:7777", "0.0.0.0:7777"), ("127.0.0.1:7777", "[::]:7777"),
                ('oifname "lo"', 'oifname "eth0"'),
            ]:
                with self.subTest(change=before), self.assertRaises(RuntimeError):
                    check(report.replace(before, after))


if __name__ == "__main__":
    unittest.main()
