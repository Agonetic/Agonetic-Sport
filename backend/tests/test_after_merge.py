"""Run the cleanup command against disposable local repositories, with no network or credentials."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

COMMAND = Path(__file__).resolve().parents[2] / "scripts/agent/after-merge"


class AfterMergeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "work"
        self.repo.mkdir()
        self.env = {"PATH": f"{self.root}:{os.environ['PATH']}", "HOME": str(self.root),
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file"}
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("init", "--bare", "-q", str(self.root / "origin"))
        self.git("remote", "add", "origin", str(self.root / "origin"))
        self.git("commit", "-qm", "base", "--allow-empty")
        self.git("switch", "-qc", "candidate")
        self.git("commit", "-qm", "change", "--allow-empty")
        self.head = self.git("rev-parse", "HEAD")
        self.git("branch", "-f", "main", self.head)
        self.git("push", "-q", "origin", "main", "candidate")
        gh = self.root / "gh"
        gh.write_text("""#!/usr/bin/env python3
import json, os, sys
pr = json.loads(os.environ["PR"])
if any("/files" in arg for arg in sys.argv):
    print(os.environ["FILES"])
elif "--jq" in sys.argv:
    print("true candidate", pr["head"]["sha"])
else:
    print(json.dumps(pr))
""")
        gh.chmod(0o755)

    def git(self, *args):
        return subprocess.check_output(["git", *args], env=self.env, cwd=self.repo, text=True).strip()

    def finish(self, path="docs/readme.md", *, fork=False, missing=False):
        pr = {"merged": True, "base": {"repo": {"id": 1}, "ref": "main"}, "changed_files": 1,
              "head": {"repo": {"id": 2 if fork else 1}, "ref": "candidate", "sha": self.head}}
        files = [] if missing else [{"filename": path}]
        return subprocess.check_output([COMMAND, "7"], cwd=self.repo, text=True,
                                       env=dict(self.env, PR=json.dumps(pr), FILES=json.dumps(files)))

    def test_local_commit_keeps_its_branch_and_worktree(self):
        self.git("commit", "-qm", "unpublished", "--allow-empty")
        tip = self.git("rev-parse", "HEAD")
        self.finish()
        self.assertEqual(self.git("branch", "--show-current"), "candidate")
        self.assertEqual(self.git("rev-parse", "candidate"), tip)

    def test_same_name_in_fork_cannot_delete_either_reference(self):
        self.finish(fork=True)
        self.assertEqual(self.git("rev-parse", "candidate"), self.head)
        self.assertTrue(self.git("ls-remote", "origin", "refs/heads/candidate"))

    def test_original_merge_still_needs_deploy_after_main_advanced(self):
        self.git("switch", "-q", "main")
        self.git("commit", "-qm", "later", "--allow-empty")
        self.git("push", "-q", "origin", "main")
        self.assertIn("needs a Deploy", self.finish("infra/aws/worker.yaml"))
        self.assertFalse(self.git("branch", "--list", "candidate"))
        self.assertFalse(self.git("ls-remote", "origin", "refs/heads/candidate"))

    def test_worker_inputs_are_not_site_only(self):
        for path in ("dashboard/frontend/src/services/api-routes.js", "dashboard/shared/league-rules.json"):
            with self.subTest(path=path):
                self.assertIn("needs a Deploy", self.finish(path, fork=True))
        self.assertIn("Site only", self.finish("dashboard/frontend/src/home.jsx", fork=True))

    def test_incomplete_file_list_cannot_certify_release_status(self):
        self.assertIn("unknown", self.finish(missing=True).lower())

    def test_deploy_workflow_and_ordinary_checkout(self):
        self.assertIn("needs a Deploy", self.finish(".github/workflows/deploy.yml"))
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_preserve_dirty_worktree(self):
        work = self.repo / "local"
        work.write_text("pending")
        self.finish()
        self.assertEqual(self.git("branch", "--show-current"), "candidate")
        self.assertEqual(work.read_text(), "pending")

    def test_already_removed_branch_cannot_match_child_ref(self):
        self.git("switch", "-q", "main")
        self.git("branch", "-d", "candidate")
        self.git("branch", "candidate/later")
        self.finish()
        self.assertEqual(self.git("rev-parse", "candidate/later"), self.head)

    def test_separate_push_repository_keeps_both_tips(self):
        self.git("remote", "set-url", "--push", "origin", str(self.root / "different"))
        self.finish()
        self.assertEqual(self.git("branch", "--show-current"), "candidate")
        self.assertTrue(self.git("ls-remote", "origin", "refs/heads/candidate"))
