"""External CLI guardrails for shadow-only admission, independent of the production registry."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class AdmissionTest(unittest.TestCase):
    def setUp(self):
        target = tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        self.root = Path(target.name)
        self.weights = self.root / "weights"
        self.weights.write_bytes(b"weights")
        self.packet = self.root / "packet"
        self.pin = "0" * 64
        self.manifest = dict(
            schema="agonetic.shadow.v1",
            model="p02",
            training_attempt="abc",
            evaluation="def",
            artifact_sha256=digest(b"weights"),
            candidate_sha256=self.pin,
            snapshot=self.pin,
            panel_sha256=self.pin,
            baseline="site.forecast.server",
            baseline_version=self.pin,
            publisher_sha256=self.pin,
            task="match.v1",
            gain=0.1,
            interval=[0.06, 0.12],
            min_gain=0.05,
            min_groups=4,
            groups=5,
            decision="meets_criterion",
            use="shadow",
            trained_until=1,
            excluded_groups=[self.pin],
            excluded_ids=[self.pin],
            after=30,
        )

    def cli(self, action, *args, error=False):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "backend.releases",
                action,
                "--store",
                self.root / "desk",
                "--release",
                self.pin,
                *args,
            ],
            text=True,
            capture_output=True,
            cwd=ROOT,
        )
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if not error:
            return json.loads(result.stdout)

    def stage(self, error=True, **edits):
        self.packet.write_text(json.dumps(dict(self.manifest, **edits)))
        self.pin = digest(self.packet.read_bytes())
        return self.cli("stage", "--manifest", self.packet, "--artifact", self.weights, error=error)

    def test_denies_invalid_handoff_and_premature_approval(self):
        for bad in [
            dict(use="public_serving"),
            dict(decision="inconclusive"),
            dict(groups=2),
            dict(artifact_sha256=self.pin),
            dict(interval=[0.01, 0.22]),
            dict(snapshot="not-a-digest"),
            dict(task="wrong"),
        ]:
            self.stage(**bad)
        self.assertEqual(self.stage(error=False)["state"], "shadow")
        self.cli("approve", "--by", "operator", error=True)
        self.cli("settle", "--results", self.packet, error=True)
        self.stage()
        self.assertEqual(self.cli("rollback")["state"], "rolled_back")
        self.cli("approve", "--by", "operator", error=True)
        self.assertEqual(self.cli("status")["selected"], self.manifest["baseline_version"])

    def test_non_private_store_and_wrong_handoff_pin(self):
        self.packet.write_text(json.dumps(self.manifest))
        self.cli("stage", "--manifest", self.packet, "--artifact", self.weights, error=True)
        (self.root / "desk").mkdir(exist_ok=True)
        (self.root / "desk").chmod(0o755)
        self.stage()
