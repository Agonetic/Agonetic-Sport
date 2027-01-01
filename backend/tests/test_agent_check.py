"""Verify the pre-push verdict in a disposable repository."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CHECK = Path(__file__).resolve().parents[2] / "scripts/agent/check"


class LocalCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.git("init", "-q")
        (self.root / "dashboard/node_modules").mkdir(parents=True)
        self.tests = self.root / "tests"
        self.tests.mkdir()
        (self.tests / "old.test.mjs").write_text(
            "import test from 'node:test'; test('shared name', () => { throw Error('old') });"
        )
        (self.tests / "new.test.mjs").write_text(
            "import test from 'node:test'; import {existsSync} from 'node:fs';"
            "if (existsSync('dashboard/broken')) throw Error('load failed');"
            "if (existsSync('dashboard/duplicate')) test('shared name', () => { throw Error('old') });"
        )
        (self.root / "dashboard/README.md").touch()
        self.git("add", "tests", "dashboard")
        self.git("-c", "user.email=check@example.org", "-c", "user.name=Check",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "base")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)

    def check(self):
        return subprocess.run([sys.executable, CHECK, "--quick"], cwd=self.root,
                              env=self.env, text=True, capture_output=True)

    def test_missing_main_cannot_report_success(self):
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("origin/main", result.stderr)
        self.assertNotIn("RESULT: passed", result.stdout)

    def test_an_interrupted_runner_never_counts_as_a_known_failure(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        node = self.root / "node"
        node.write_text("""#!/bin/sh
if [ "$1" = -v ]; then echo test; exit 0; fi
echo 'not ok 1 - shared name'
echo "  location: '$PWD/tests/old.test.mjs:1:1'"
echo '1..1'
echo '# fail 1'
if [ -e dashboard/truncated ]; then exit 1; fi
echo '# duration_ms 110'
if [ -e dashboard/killed ]; then exit 137; fi
exit 1
""")
        node.chmod(0o755)
        self.env["PATH"] = str(self.root) + os.pathsep + self.env["PATH"]
        for case in ("truncated", "killed"):
            with self.subTest(case=case):
                marker = self.root / "dashboard" / case
                marker.touch()
                result = self.check()
                marker.unlink()
                self.assertNotEqual(result.returncode, 0, result.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs the site test runner")
    def test_an_existing_failure_cannot_hide_a_broken_module_or_a_namesake(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.root / "dashboard/notice.md").write_text("site change")
        old = self.check()
        self.assertEqual(old.returncode, 0, old.stdout + old.stderr)
        self.assertIn("already red on main", old.stdout)
        for case in ("broken", "duplicate"):
            with self.subTest(case=case):
                marker = self.root / "dashboard" / case
                marker.touch()
                result = self.check()
                marker.unlink()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("new.test.mjs", result.stdout)
