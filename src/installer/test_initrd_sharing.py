"""Exercise the production shell guards with synthetic ISO reports and archives."""
import gzip
from pathlib import Path
import subprocess
import tempfile
import unittest


class SharedInitrd(unittest.TestCase):
    def test_guards(self):
        source = Path(__file__).with_name("build-install-media.sh").read_text()
        before = source[source.index("# Installer only. Both boot"):source.index("graphics_overlay=()")]
        after = source[source.index("    initrd_extent="):source.index("    stat --printf='INSTALL_COMPACT_COMPONENT")]
        script = """set -Eeuo pipefail
source_image=original
output=final
GUT_TUX_INSTALLER=1
shared_release=()
xorriso() {
    test "$5" = -extract
    if [[ "$4" == original ]]; then cp original "$7"; else cp bundle/release/initrd.img "$7"; fi
}
""" + before + after
        for fault in ("ok", "prefix", "gzip", "mode", "extent", "missing"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "bundle/release").mkdir(parents=True)
                (root / "original").write_bytes(b"abc")
                head = b"xyz" if fault == "prefix" else b"abc"
                tail = b"bad" if fault == "gzip" else gzip.compress(b"AMD")
                (root / "bundle/release/initrd.img").write_bytes(head + tail)
                mode = "a/b" if fault == "mode" else "6.12.118+deb13-amd64"
                (root / "install.cfg").write_text(f"initrd /live/initrd.img-{mode}\n")
                names = ["/fishtank-install/release/initrd.img", "/live/initrd.img",
                         "/live/initrd.img-6.12.118+deb13-amd64"]
                if fault == "missing":
                    names.pop()
                (root / "file-extents.txt").write_text("".join(
                    f"File data lba: 0 , {2 if fault == 'extent' and i == 1 else 1} , 1 , 25 , '{name}'\n"
                    for i, name in enumerate(names)))
                run = subprocess.run(["bash"], input=script, text=True, capture_output=True, cwd=root)
                self.assertEqual(run.returncode == 0, fault == "ok", run.stderr + run.stdout)


if __name__ == "__main__":
    unittest.main()
