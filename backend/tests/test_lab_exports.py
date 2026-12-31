"""Offline export from the real engines. No credentials, storage or research imports."""

import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def capture(method="forecast", engine="server"):
    params = {"home": [0.24, 0.6], "away": [0.12, 0.54], "rho": -0.07}
    inputs = {"elo_home": 1590, "elo_away": 1532, "neutral": False, "terms": [-0.05, 0.85, 1.07]}
    if method == "inplay":
        params = dict(version="inplay-v3", profile=[0.14] * 6 + [0.16], up=1.2, down=0.73, ahead=0.9, behind=1.11)
        inputs = dict(rates=[1.54, 1.12], minute=94, state=[1, 0, 0, 1])
    return dict(
        kind="refit",
        method=method,
        engine=engine,
        parameters=params,
        trained_until=1,
        fit_groups=["prior"],
        rows=[dict(id="m1", group="round1", as_of=3, at=4, cutoff=5, inputs=inputs)],
    )


class ExportTest(unittest.TestCase):
    def setUp(self):
        target = tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        self.root = Path(target.name)
        self.out = self.root / "sealed.json"

    def cli(self, *args, error=False):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "backend.exports", *args],
            cwd=ROOT,
            capture_output=True,
            env=dict(os.environ, VEGA_SHARED_DIR=str(self.root)),
            text=True,
        )
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        if error:
            self.assertFalse("Traceback" in result.stderr, result.stderr)
            return result.stderr
        return json.loads(result.stdout)

    def seal(self, sample, error=False):
        path = self.root / "capture.json"
        path.write_text(json.dumps(sample))
        return self.cli("seal", path, self.out, error=error)

    def test_exact_source_fit_engine_and_publication(self):
        source = capture()
        first = self.seal(source)
        self.assertEqual(first["version"], "forecast-v4")
        self.assertEqual(first["sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertEqual(self.out.stat().st_mode & 0o077, 0)
        self.assertEqual(self.cli("verify", self.out, "--sha256", first["sha256"]), first)
        raw = json.loads(self.out.read_bytes())
        self.assertAlmostEqual(sum(raw["rows"][0]["p"]), 1)
        self.seal(source, error=True)  # never overwrite a seal
        self.out.unlink()
        source["kind"] = "published"
        self.seal(source, error=True)  # both raw and displayed observations required
        source["rows"] = raw["rows"]
        second = self.seal(source)
        self.assertEqual(second["version_sha256"], first["version_sha256"])
        self.assertNotEqual(second["sha256"], first["sha256"])
        self.cli("verify", self.out, "--sha256", first["sha256"], error=True)
        for key in ["p", "displayed"]:
            value = json.loads(self.out.read_text())
            value["rows"][0][key].reverse()
            path = self.root / "modified"
            path.write_text(json.dumps(value))
            self.cli("verify", path, "--sha256", hashlib.sha256(path.read_bytes()).hexdigest(), error=True)
        source = capture()
        source["parameters"]["rho"] -= 0.02
        self.out.unlink()
        self.assertNotEqual(self.seal(source)["version_sha256"], first["version_sha256"])

    def test_browser_and_server_inplay_are_independent(self):
        ids, forecasts = [], []
        for engine in ("server", "browser"):
            sample = capture("inplay", engine)
            sample["parameters"]["rho"] = -0.08  # present in the browser manifest
            ids.append(self.seal(sample)["version_sha256"])
            forecasts.append(json.loads(self.out.read_text())["rows"][0]["p"])
            self.out.unlink()
            sample["parameters"]["version"] = "inplay-v2"
            self.seal(sample, error=True)
        self.assertNotEqual(*ids)
        for a, b in zip(*forecasts, strict=True):
            self.assertAlmostEqual(a, b, places=11)

    def test_fail_closed(self):
        for edit in [{"y": 2}, {"as_of": 6}, {"at": 0}, {"group": "prior"}, {"inputs": {}}, {"at": True}]:
            source = capture()
            source["rows"][0].update(edit)
            self.seal(source, error=True)
        source = capture()
        source["rows"] *= 2
        self.seal(source, error=True)
        self.seal(capture(engine="browser"), error=True)
        self.assertFalse(self.out.exists())

    def test_inventory_and_shots(self):
        entries = self.cli("inventory")
        self.assertIn("site.inplay.browser", {r["id"] for r in entries})
        self.assertIn("site.power.server", {r["id"] for r in entries})
        self.assertEqual(next(r for r in entries if r["id"] == "site.award.server")["version"], "vega-award-v3.1")
        sample = capture("xg")
        sample["parameters"] = {"coefficients": [-2.0, 1.0]}
        sample["rows"][0]["inputs"] = {"terms": [1, 0.5]}
        self.seal(sample, error=True)
        sample["parameters"] = {"coefficients": [-2.0, 1.0] + [0] * 13, "penalty": 0.76}
        sample["rows"][0]["inputs"] = dict(penalty=False, situation="open_play", body="foot", distance=12, angle=0.5)
        self.seal(sample)
        self.assertAlmostEqual(json.loads(self.out.read_text())["rows"][0]["p"], 0.1824255238)
        self.out.unlink()
        sample["rows"][0]["inputs"] = {"penalty": True}
        self.seal(sample)
        self.assertEqual(json.loads(self.out.read_text())["rows"][0]["p"], 0.76)
        self.out.unlink()
        sample["parameters"]["coefficients"][2] = 10
        self.seal(sample, error=True)
        sample["rows"][0]["inputs"] = {"terms": [1]}
        self.seal(sample, error=True)

    def test_published_postgres_real_preserves_recorded_precision_only(self):
        sample = capture("xg")
        sample.update(kind="published", storage="real", parameters=dict(penalty=0.76, coefficients=[0] * 15))
        row = sample["rows"][0]
        row.update(inputs={"penalty": True}, p=0.7599999904632568, displayed=0.76)
        record = self.seal(sample)
        self.assertEqual(self.cli("verify", self.out, "--sha256", record["sha256"]), record)
        self.out.unlink()
        sample["storage"] = "native"
        self.seal(sample, error=True)
        sample["storage"] = "real"
        row["p"] += 1e-8
        self.seal(sample, error=True)
        match = capture()
        self.seal(match)
        exact = json.loads(self.out.read_text())["rows"][0]
        self.out.unlink()
        p = [struct.unpack("!f", struct.pack("!f", x))[0] for x in exact["p"]]
        match.update(kind="published", storage="real")
        match["rows"][0].update(p=p, displayed=exact["displayed"])
        receipt = self.seal(match)
        self.assertEqual(self.cli("verify", self.out, "--sha256", receipt["sha256"]), receipt)
