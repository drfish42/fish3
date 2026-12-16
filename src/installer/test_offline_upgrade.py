import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid

import installation
import offline_upgrade
import releases
from publish_deployment import publish
from test_releases import fixture
from test_target_policy import TARGET


class OfflineUpgradeTests(unittest.TestCase):
    def test_release_switch_requires_confirmed_layout_and_recovers_from_active_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "volume"
            (root / "releases").mkdir(parents=True)
            old = Path(temp) / "old"
            first = fixture(old, "existing")
            releases.stage(root, old, first)
            releases.select(root, "active", first)
            ids = {role: str(uuid.uuid4()) for role in installation.ROLES}
            observed = {number: ids[role] for role, number in installation.ROLES.items()}
            layout = {"schema": 1, "state_abi": releases.STATE_ABI,
                      "identity": str(uuid.uuid4()), "partitions": ids}
            (root / "fishtank-install.json").write_text(json.dumps(layout))
            selected = installation.recognize(TARGET, root, observed)

            settings = b"[preferences]\ntime_zone=Etc/UTC\n"
            incoming = Path(temp) / "incoming"
            missing_overlay = fixture(incoming, "upgrade")
            with self.assertRaisesRegex(ValueError, "authenticated installed release"):
                offline_upgrade.activate(root, selected, observed, incoming, missing_overlay, settings)

            overlay = b"installed runtime"
            (incoming / releases.INSTALLED_OVERLAY).write_bytes(overlay)
            manifest = incoming / releases.MANIFEST
            metadata = json.loads(manifest.read_bytes())
            metadata["files"][releases.INSTALLED_OVERLAY] = {
                "size": len(overlay), "sha256": hashlib.sha256(overlay).hexdigest()
            }
            manifest.write_text(json.dumps(metadata))
            second = hashlib.sha256(manifest.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "target changed"):
                offline_upgrade.activate(root, selected, {**observed, 4: str(uuid.uuid4())}, incoming, second, settings)

            with self.assertRaises(ValueError):
                offline_upgrade.activate(root, selected, observed, incoming, second, b"[preferences]\nfish=bad")
            self.assertEqual(releases.resolve(root, "active"), first)
            deployed = offline_upgrade.activate(root, selected, observed, incoming, second, settings)
            self.assertNotEqual(deployed, second)
            self.assertEqual(releases.resolve(root, "previous"), first)
            commands = (root / "active" / "boot.cfg").read_text()
            self.assertIn(f"live-media-path=/releases/{deployed}", commands)
            self.assertIn(f"fishtank.state={ids['state']}", commands)
            self.assertIn(f"fishtank.config={ids['config']}", commands)
            runtime = Path(temp) / "runtime"
            publish((root / "active").resolve(), runtime)
            self.assertEqual((runtime / "settings.ini").read_bytes(), settings)
            publish((root / "active").resolve(), runtime)  # export remount
            self.assertEqual((runtime / "generation").read_text().strip(), deployed)
            current = installation.recognize(TARGET, root, observed)
            self.assertEqual(offline_upgrade.activate(root, current, observed, incoming, second, settings), deployed)
            self.assertEqual(releases.resolve(root, "previous"), first)
            # Identical OS, different configuration. Recovery must restore the first INI.
            newer = offline_upgrade.activate(root, current, observed, incoming, second,
                                             b"[preferences]\nrenderer=auto\n")
            self.assertNotEqual(deployed, newer)
            self.assertEqual(releases.resolve(root, "previous"), deployed)
            (root / "active" / "settings.ini").write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                publish((root / "active").resolve(), Path(temp) / "bad")
            self.assertFalse((Path(temp) / "bad").exists())
            self.assertIsNone(installation.recognize(TARGET, root, observed))
            previous = installation.recognize(TARGET, root, observed, selector="previous")
            self.assertEqual(offline_upgrade.recover(root, previous, observed), deployed)
            self.assertEqual(releases.resolve(root, "active"), deployed)
            self.assertEqual((root / "active/settings.ini").read_bytes(), settings)


    def test_usb_settings_read_is_bounded_strict_and_regular(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)
            with self.assertRaises(FileNotFoundError):
                offline_upgrade.read_settings(source)
            path = source / "settings.ini"
            for data in (b"", b"x" * 4097, b"[preferences]\nno_such_key=yes",
                         b"[preferences]\nrenderer=typo", b"[provisioning]\nregistration=typo"):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    offline_upgrade.read_settings(source)
            valid = (Path(__file__).parents[1] / "live/settings.ini").read_bytes()
            path.write_bytes(valid)
            self.assertEqual(offline_upgrade.read_settings(source), valid)
            path.unlink()
            path.symlink_to("license.txt")
            with self.assertRaises(OSError):
                offline_upgrade.read_settings(source)
