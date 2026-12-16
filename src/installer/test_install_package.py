import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid

import install_package


class InstallPackageTests(unittest.TestCase):
    def test_requires_pin_and_fixed_file_roles(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            roles = install_package.FILES
            manifest = {
                "schema": 1,
                "identity": str(uuid.uuid4()),
                "partition_ids": {role: str(uuid.uuid4()) for role in (*roles, "bios")},
                "release_bytes": 4096,
                "files": {role: {"size": 4096, "sha256": "1" * 64} for role in roles},
            }
            path = root / install_package.MANIFEST
            data = json.dumps(manifest).encode()
            path.write_bytes(data)
            pin = hashlib.sha256(data).hexdigest()
            package = install_package.read(root, pin)
            self.assertEqual(package.payloads["efi"].path, root / "esp.fat")
            with self.assertRaisesRegex(ValueError, "manifest checksum"):
                install_package.read(root, "0" * 64)
            manifest["files"]["efi"]["path"] = "/dev/sda"
            data = json.dumps(manifest).encode()
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "file metadata"):
                install_package.read(root, hashlib.sha256(data).hexdigest())
