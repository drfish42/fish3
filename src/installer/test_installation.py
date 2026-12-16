from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
import uuid

import installation
import releases
from test_releases import fixture
from test_target_policy import TARGET


class InstalledIdentityTests(unittest.TestCase):
    def test_recognizes_pinned_roles_and_rejects_clones_and_wrong_state(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "releases").mkdir()
            incoming = Path(work) / "incoming"
            release = fixture(incoming, "existing")
            releases.stage(root, incoming, release)
            releases.select(root, "active", release)
            by_role = {role: str(uuid.uuid4()) for role in installation.ROLES}
            observed = {number: by_role[role] for role, number in installation.ROLES.items()}
            metadata = {"schema": 1, "state_abi": releases.STATE_ABI, "identity": str(uuid.uuid4()),
                        "partitions": by_role}
            marker = root / "fishtank-install.json"
            marker.write_text(json.dumps(metadata))
            candidate = installation.recognize(TARGET, root, observed)
            self.assertEqual(candidate.active, release)
            self.assertIsNone(installation.recognize(TARGET, root, {**observed, 4: str(uuid.uuid4())}))
            self.assertEqual(installation.unique([candidate, replace(candidate, disk=replace(TARGET, device_number=(259, 1)))]), ())
            marker.write_text(json.dumps({**metadata, "schema": 2}))
            self.assertIsNone(installation.recognize(TARGET, root, observed))
