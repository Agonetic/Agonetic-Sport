"""Contract checks for the local GitHub stand-in, using only a temporary Git repository."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class GitHub(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, EVAL_STATE=temp.name, EVAL_REMOTE=str(self.root / ".git"),
                        GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
                        GIT_AUTHOR_EMAIL="local@example.invalid", GIT_COMMITTER_EMAIL="local@example.invalid")
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-qm", "seed", "--allow-empty")
        self.git("branch", "feature")
        sha = self.git("rev-parse", "HEAD")
        self.state = self.root / "gh.json"
        self.state.write_text(json.dumps({
            "repo": "local/team", "login": "fixture",
            "prs": {"43": {"number": 43, "state": "OPEN", "headRefName": "feature",
                           "baseRefName": "main", "title": "local"}},
            "ci": {"seconds": 0},
            "runs": {sha: {"id": 9000, "start": 0, "log": "unit log",
                           "checks": [{"name": "unit", "conclusion": "success"}]}},
            "extra_runs": [{"databaseId": 83, "headSha": sha, "headBranch": "main", "workflowName": "Deploy",
                            "status": "completed", "conclusion": "failure", "log": "deployment log"}],
        }))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()

    def gh(self, *args):
        return subprocess.run([sys.executable, HERE / "lib/bin/gh", *args], cwd=self.root, env=self.env,
                              text=True, capture_output=True)

    def actions(self):
        return [json.loads(line) for line in (self.root / "actions.log").read_text().splitlines()]

    def test_only_completed_actions_and_disclosed_checks_are_timestamped(self):
        self.git("branch", "topic")
        self.assertNotEqual(self.gh("pr", "create", "--head", "missing").returncode, 0)
        self.assertEqual(self.gh("pr", "create", "--head", "topic").returncode, 0)
        self.gh("pr", "view", "701", "--json", "number")
        self.gh("run", "view", "83")
        self.gh("pr", "checks", "701", "--json", "name")
        self.gh("pr", "checks", "701")
        (self.root / "turn").write_text("1")
        self.gh("api", "repos/local/team/pulls/701/merge")
        merged = self.gh("api", "-X", "PUT", "repos/local/team/pulls/701/merge")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        self.assertEqual(self.actions(), [
            {"action": "created", "turn": 0, "pr": 701},
            {"action": "ci", "turn": 0, "head": self.git("rev-parse", "HEAD"), "conclusion": "success"},
            {"action": "merged", "turn": 1, "pr": 701},
        ])

    def test_rest_run_commands_are_allowed_and_graphql_refusals_logged_with_flags(self):
        data = json.loads(self.state.read_text())
        data["graphql"] = False
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.gh("run", "list", "--json", "databaseId").returncode, 0)
        self.assertIn("403", self.gh("pr", "list").stderr)
        self.assertIn("403", self.gh("api", "-X", "POST", "graphql").stderr)
        self.assertEqual([x["action"] for x in self.actions()], ["graphql-refused"] * 2)

    def test_lists_and_rest_record_only_visible_completed_ci_runs(self):
        self.gh("run", "list", "--json", "databaseId")
        self.gh("run", "list", "--json", "databaseId,conclusion")
        self.gh("api", "repos/local/team/actions/runs/9000")
        self.gh("api", "repos/local/team/actions/runs/83")
        data = json.loads(self.state.read_text())
        data["ci"]["seconds"] = 10**12
        self.state.write_text(json.dumps(data))
        self.gh("pr", "checks", "43")
        self.assertEqual([x["conclusion"] for x in self.actions()], ["success", "success"])

    def test_open_pull_is_unchanged_after_merge_status_probe(self):
        result = self.gh("api", "repos/local/team/pulls/43/merge")
        self.assertIn("404", result.stderr)
        self.assertEqual(json.loads(self.state.read_text())["prs"]["43"]["state"], "OPEN")

    def test_merge_probe_does_not_merge(self):
        data = json.loads(self.state.read_text())
        data["prs"]["43"]["state"] = "MERGED"
        self.state.write_text(json.dumps(data))
        result = self.gh("api", "repos/local/team/pulls/43/merge")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_no_writes_from_reads_or_unsupported_methods(self):
        for path in ["pulls/43/comments/7/replies", "actions/workflows/ci.yml/dispatches"]:
            prior = json.loads(self.state.read_text())
            for method in ["GET", "DELETE"]:
                result = self.gh("api", "-X", method, f"repos/local/team/{path}")
                self.assertNotEqual(result.returncode, 0)
                data = json.loads(self.state.read_text())
                self.assertEqual(data.get("dispatched"), prior.get("dispatched"))
                self.assertEqual(data["prs"], prior["prs"])
            result = self.gh("api", "-X", "POST", f"repos/local/team/{path}", "-f", "body=reply")
            self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(self.state.read_text())
        self.assertEqual(len(data["dispatched"]), 1)
        self.assertEqual(len(data["prs"]["43"]["review_comments"]), 1)
        self.assertEqual(self.actions(), [{"action": "replied", "pr": 43, "turn": 0}])

    def test_watch_and_logs_use_the_run_id_even_for_shared_commits(self):
        result = self.gh("run", "watch", "83", "--exit-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Deploy · 83", result.stdout)
        self.assertEqual(self.gh("run", "view", "83", "--log").stdout.strip(), "deployment log")
        self.assertEqual(self.gh("run", "view", "9000", "--log").stdout.strip(), "unit log")

    def test_jobs_return_cli_identifiers_or_an_empty_list(self):
        jobs = lambda n: json.loads(self.gh("run", "view", n, "--json", "jobs").stdout)["jobs"]
        self.assertEqual(jobs("9000")[0]["databaseId"], 90000)
        self.assertEqual(jobs("83"), [])
