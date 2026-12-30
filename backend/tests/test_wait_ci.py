"""backend/ci/wait_ci.py: how an agent waits for CI. The real script, with a stand-in `gh` that plays a list of answers.

Failure modes, written before the code (W1 and W2 seen on 25 December 2026 with `gh pr checks --watch`):

- W1 a network error ends the wait, with the exit code of a failed check: the reader believes that CI is red;
- W2 a failed job is only told at the end of the run, or without its log, which `gh run view` refuses meanwhile;
- W3 a pull request whose jobs are all passed or skipped is waited for without end;
- W4 checks not created yet (a push of a second ago) are read as nothing to wait for: green;
- W5 the jobs a first job creates (the matrix) are not there yet when it ends: green too early;
- W6 GitHub out of reach, or a run that never ends, is waited for without end, or told as passed or failed;
- W7 a wrong number or a missing login is tried again as if it were the network;
- W9 a read without an answer between two green ones starts the count again: on a poor network, a finished run is never told;
- W8 a cancelled job, replaced by a newer push, is told as a failure while the newer ones run;
- W10 a cloud session or an older CLI without JSON checks never gets a verdict;
- W11 a green read from the previous push makes the first job of the next push look conclusive.

Exit codes: 0 all passed, 1 a job failed, 2 unknown (never a verdict).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

SCRIPT = Path(__file__).resolve().parents[1] / "ci/wait_ci.py"
NETWORK = {"err": 'Post "https://api.github.com/graphql": net/http: TLS handshake timeout\n', "code": 1}
FAKE = """#!{python}
import json, os, sys
folder = os.environ["FAKE_GH"]
with open(folder + "/calls", "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if any("/logs" in a for a in sys.argv):
    print("2026-12-25T10:00:00.0000000Z setting up\\n2026-12-25T10:00:01.0000000Z FAIL: test_the_broken_one (test_x.X)\\n2026-12-25T10:00:02.0000000Z FAILED (failures=1)")
    sys.exit(0)
answers = json.load(open(folder + "/answers"))
calls = [line for line in open(folder + "/calls") if "/logs" not in line]
heads = sum("/pulls/" in line for line in calls)
if "/pulls/" in calls[-1]:
    revisions = json.loads(os.environ["FAKE_HEADS"])
    print(revisions[min(heads, len(revisions)) - 1])
    sys.exit(0)
seen = len(calls) - heads
answer = answers[min(seen, len(answers)) - 1]
sys.stdout.write(answer.get("out", "")); sys.stderr.write(answer.get("err", ""))
sys.exit(answer.get("code", 0))
"""


def checks(**buckets):
    """gh's answer: {name: bucket}; it exits 8 while a check is pending, and 1 when one failed."""
    rows = [{"name": n, "bucket": b, "link": f"https://github.com/o/r/actions/runs/7/job/{i + 100}"} for i, (n, b) in enumerate(buckets.items())]
    return {"out": json.dumps(rows), "code": 8 if "pending" in buckets.values() else 1 if "fail" in buckets.values() else 0}


class FallbackTest(unittest.TestCase):
    HEAD = "a" * 40

    def snapshot(self, checks, statuses, *, final=None, total=None):
        import importlib.util
        from urllib.parse import parse_qs, urlparse

        spec = importlib.util.spec_from_file_location("wait_ci", SCRIPT)
        ci = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ci)
        self.calls = []
        heads = iter((self.HEAD, final or self.HEAD))

        def api(method, url, *_):
            self.assertEqual(method, "api")
            self.calls.append(url)
            if "/pulls/" in url:
                return next(heads), ""
            self.assertIn(f"/commits/{self.HEAD}/", url)
            page = int(parse_qs(urlparse(url).query).get("page", ["1"])[0])
            self.assertLess(page, 5)
            piece = slice(100 * (page - 1), 100 * page)
            if "/check-runs" in url:
                return json.dumps({"check_runs": checks[piece], "total_count": len(checks) if total is None else total}), ""
            self.assertIn("/statuses", url)
            if statuses is None:
                return "", "status page unavailable"
            return json.dumps(statuses[piece]), ""

        with unittest.mock.patch.object(ci, "gh", api):
            return ci.rest("12")[0]

    def run_row(self, key, name, conclusion="success"):
        return {"head_sha": self.HEAD, "name": name, "app": {"id": 5}, "id": key,
                "status": "in_progress" if conclusion is None else "completed", "conclusion": conclusion}

    def test_paginated_checks_and_statuses_choose_the_latest_attempt_per_context(self):
        for state, expected in (("pending", "pending"), ("failure", "fail"), ("error", "fail"), ("success", "pass")):
            with self.subTest(state=state):
                checks = [self.run_row(i, f"build-{i}") for i in range(100)]
                checks.extend([self.run_row(101, "build-1", "failure"), self.run_row(103, "build-1"), self.run_row(102, "build-1", None)])
                statuses = [{"id": i, "context": f"external-{i}", "state": "success"} for i in range(100)]
                statuses.extend([{"id": 105, "context": "Vercel", "state": state}, {"id": 100, "context": "Vercel", "state": "failure"}])
                rows = self.snapshot(checks, statuses)
                self.assertIn(("Vercel", expected, None), rows)
                self.assertEqual([b for n, b, _ in rows if n == "build-1"], ["pass"])
                self.assertEqual(len(rows), 201)
                self.assertEqual(sum("page=2" in url for url in self.calls), 2)

    def test_the_newest_check_can_still_be_pending_or_failed(self):
        for end, expected in ((None, "pending"), ("failure", "fail")):
            jobs = self.snapshot([self.run_row(9, "build", end), self.run_row(5, "build")], [])
            self.assertEqual(jobs, [("build", expected, None)])

    def test_obsolete_or_incomplete_evidence_has_no_verdict(self):
        good = self.run_row(10, "build")
        for checks, statuses, options in (([good], [], {"final": "b" * 40}), ([good], None, {}),
                ([good], [], {"total": 101}), ([dict(good, head_sha="c" * 40)], [], {}),
                ([good], [{"state": "unexpected", "context": "preview"}], {}), ([{}], [], {})):
            with self.subTest(checks=checks, statuses=statuses, options=options):
                self.assertIsNone(self.snapshot(checks, statuses, **options))


class WaitCiTest(unittest.TestCase):
    def wait(self, *answers, args=("12",), limit="20", mode="", heads=(FallbackTest.HEAD,)):
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp, "gh")
            # The interpreter's path may hold a space, which a shebang cannot: a shell line calls it.
            Path(tmp, "gh.py").write_text(FAKE.replace("#!{python}\n", ""))
            gh.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "{tmp}/gh.py" "$@"\n')
            gh.chmod(0o755)
            Path(tmp, "answers").write_text(json.dumps(answers))
            Path(tmp, "calls").touch()
            done = subprocess.run([sys.executable, str(SCRIPT), *args, "--interval", "0.01", "--limit", limit], capture_output=True, text=True,
                                  timeout=60, env={**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}",
                                                   "FAKE_GH": tmp, "FAKE_HEADS": json.dumps(heads), "GH_GRAPHQL": mode})
            self.assertNotIn("Traceback", done.stderr)
            calls = [json.loads(line) for line in Path(tmp, "calls").read_text().splitlines() if "/pulls/" not in line]
            return done.returncode, done.stdout + done.stderr, calls

    def test_w10_without_graphql_the_verdict_comes_by_rest(self):
        refused = {"err": "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the REST API\n", "code": 1}
        runs = lambda state, end: {"out": json.dumps({"total_count": 1, "check_runs": [{"name": "a", "status": state, "conclusion": end, "details_url": "https://github.com/o/r/actions/runs/7/job/100"}]})}
        statuses = {"out": "[]"}
        code, out, calls = self.wait(refused, runs("in_progress", None), statuses, runs("completed", "failure"), statuses)
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED: a (job 100)", out)
        self.assertEqual(sum("checks" in call for call in calls), 1, "GraphQL is asked once")
        ready = [runs("completed", "success"), statuses] * 2
        code, out, calls = self.wait(*ready, mode="refused")
        self.assertEqual(code, 0, out)
        self.assertEqual(sum("checks" in call for call in calls), 0, "never asked when the session knows")
        code, out, calls = self.wait({"err": "unknown flag: --json", "code": 1}, *ready)
        self.assertEqual(code, 0, out)
        self.assertEqual(sum("checks" in call for call in calls), 1)

    def test_w11_a_push_between_or_during_reads_requires_two_new_confirmations(self):
        a, b = FallbackTest.HEAD, "b" * 40
        for heads in ((a, a, b, b), (a, a, a, b)):
            with self.subTest(heads=heads):
                code, out, _ = self.wait(checks(lint="pass", api="pass"), checks(lint="pass"),
                                         checks(lint="pass", api="fail"), heads=heads)
                self.assertEqual(code, 1, out)
                self.assertIn("FAILED: api", out)

    def test_w2_the_first_failed_job_ends_the_wait_with_its_log(self):
        code, out, calls = self.wait(checks(zones="pass"), checks(zones="pass", b="pending", a="pending"),
                                     checks(zones="pass", b="fail", a="pending"), checks(zones="pass", b="fail", a="pass"))
        self.assertEqual(code, 1, out)
        self.assertIn("test_the_broken_one", out)
        self.assertEqual(len([c for c in calls if "/logs" not in " ".join(c)]), 3, "it did not wait for a")
        self.assertTrue(any("actions/jobs/101/logs" in " ".join(c) for c in calls), calls)

    def test_w4_no_check_yet_is_waited_for(self):
        none = {"err": "no checks reported on the 'x' branch\n", "code": 1}
        ready = checks(a="pass", b="skipping")
        code, out, calls = self.wait(none, {"out": "[]"}, checks(a="pending"), NETWORK,
                                     {"out": "", "err": "unexpected EOF\n", "code": 1}, ready, ready)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(calls), 7, "wait for the jobs and two green reads")

    def test_w9_no_answer_does_not_undo_a_green_read(self):
        code, out, calls = self.wait(checks(a="pass"), NETWORK, checks(a="pass"), NETWORK, NETWORK)
        self.assertEqual((code, len(calls)), (0, 3), out)

    def test_w6_an_unknown_state_has_its_own_code(self):
        for answers in ([NETWORK], [checks(a="pending")]):
            code, out, _ = self.wait(*answers, limit="0.3")
            self.assertEqual(code, 2, out)
            self.assertIn("unknown", out)

    def test_w7_a_wrong_number_or_no_login_stops_at_once(self):
        for err in ("GraphQL: Could not resolve to a PullRequest with the number of 12.\n", "To get started with GitHub CLI, please run:  gh auth login\n"):
            code, out, calls = self.wait({"err": err, "code": 1})
            self.assertEqual((code, len(calls)), (2, 1), out)

    def test_w8_a_cancelled_job_counts_once_nothing_else_runs(self):
        code, out, _ = self.wait(checks(a="cancel", b="pending"), checks(a="pass", b="pass"))
        self.assertEqual(code, 0, out)
        code, out, _ = self.wait(checks(a="cancel", b="pass"))
        self.assertEqual(code, 1, out)

    def test_a_run_is_waited_for_too(self):
        run = lambda status, conclusion, *jobs: {"out": json.dumps({"status": status, "conclusion": conclusion, "jobs": [  # noqa: E731
            {"name": n, "status": s, "conclusion": c, "databaseId": 100 + i} for i, (n, s, c) in enumerate(jobs)]})}
        going = run("in_progress", "", ("deploy", "in_progress", ""))
        self.assertEqual(self.wait(going, NETWORK, run("completed", "success", ("deploy", "completed", "success")), args=("--run", "7"))[0], 0)
        code, out, _ = self.wait(going, run("completed", "failure", ("deploy", "completed", "failure")), args=("--run", "7"))
        self.assertEqual(code, 1, out)
        self.assertIn("test_the_broken_one", out)


if __name__ == "__main__":
    unittest.main()
