"""Offline preflight checks. Only the read clauses of deploy.sh run, with local stubs."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = (Path(__file__).resolve().parents[2] / "infra/aws/deploy.sh").read_text()


def section(start, end):
    return SCRIPT[SCRIPT.index(start):SCRIPT.index(end, SCRIPT.index(start))]


def simulate(code, **values):
    return subprocess.run(["/bin/bash", "-c", "set -euo pipefail\n" + code], env=values,
                          capture_output=True, text=True, timeout=5)


class DeployInputs(unittest.TestCase):
    def test_keep_needs_each_parameter_independently(self):
        read = section("CUR_IMAGE= CUR_COUNT=", "# The repository, and the release bucket")
        choose = section('if [ "$COUNT" = keep ]', '# Track A F12:')
        program = """
WORKER_STACK=exists COMPONENTS=all COUNT=keep STATE_PHASE=idle
call() { AWS_OUT=keys; }
worker_has_param() { return 0; }
worker_param() {
    if [ "$1" = "$FAIL" ]; then exit 1; fi
    case "$1" in
      DesiredCount) printf '%s' "$VALUE" ;;
      BackfillDesiredCount) printf '1' ;;
      *) printf 'dummy' ;;
    esac
}
""" + read + choose + 'printf "apply %s %s" "$COUNT" "$BACKFILL"'
        for key in ("DesiredCount", "BackfillDesiredCount", "ImageTag", "SecretsRevision",
                    "TemplateDigest", "Account", "TaskImageTag", "Panna", "PannaScheduleState"):
            with self.subTest(key):
                result = simulate(program, FAIL=key, VALUE="0")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("apply", result.stdout)
        for value in ("", "None", "2"):
            with self.subTest(value):
                self.assertNotEqual(simulate(program, FAIL="", VALUE=value).returncode, 0)
        self.assertEqual(simulate(program, FAIL="", VALUE="0").stdout, "apply 0 1")

    def test_unavailable_addresses_never_mean_unsubscribe(self):
        start = SCRIPT.index("# --- Alerts (alerts.yaml")
        end = SCRIPT.index("\nfi\n", SCRIPT.index('echo "alerts: no SSM', start))
        read = SCRIPT[start:end + 4]
        program = """
hold_state() { :; }
aws() {
    if [ "$FAIL" ]; then
        echo "An error occurred ($FAIL) when calling the GetParameter operation: suppressed" >&2
        return 1
    fi
    printf '%s' "$VALUE"
}
""" + section("call() {", "sha256() {") + read + 'printf "apply %s %s" "$alert_email" "$alert_email2"'
        for code in ("AccessDeniedException", "ThrottlingException", "Unknown"):
            with self.subTest(code):
                result = simulate(program, FAIL=code, VALUE="")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("apply", result.stdout)
                self.assertNotIn("suppressed", result.stderr)
        self.assertNotEqual(simulate(program, FAIL="", VALUE="None").returncode, 0)
        for code, value, output in (("ParameterNotFound", "", "apply  "), ("", "", "apply  "),
                                    ("", "a@example.org, b@example.org", "apply a@example.org b@example.org")):
            result = simulate(program, FAIL=code, VALUE=value)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.endswith(output), result.stdout)

    def test_reads_before_changes(self):
        self.assertLess(SCRIPT.index("--name /vega/v2/alert-email"), SCRIPT.index('set_state deployed.alerts=dirty'))
        self.assertLess(SCRIPT.index("--name /vega/v2/alert-email"), SCRIPT.index('echo "== 1. Database'))
        self.assertLess(SCRIPT.index("CUR_COUNT=$(worker_param"), SCRIPT.index('echo "== 1. Database'))

class ManualImportSmoke(unittest.TestCase):
    """Run the actual script with no cloud binaries and a local API double."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "python3").symlink_to(sys.executable)
        for name, body in {"curl": "exit 0", "aws": """
case "$1 $2" in
  'sts get-caller-identity') echo 361769570630 ;;
  'cloudformation describe-stacks') echo 'https://read.invalid' ;;
  'ecs run-task')
    case "$*" in *backfill*) task=backfill ;; *archives*) task=archives ;; *) exit 88 ;; esac
    echo "$task" >> launched
    if [[ $FAIL == no-task ]]; then echo None; else echo "mock-arn-$task"; fi ;;
  'ecs describe-tasks')
    if [[ $FAIL == describe ]]; then exit 70; fi
    if [[ $* == *lastStatus* ]]; then echo STOPPED; exit; fi
    if [[ $FAIL == missing ]]; then echo None
    elif [[ $* == *"mock-arn-$FAIL"* && -n $FAIL ]]; then echo 23
    else echo 0; fi ;;
  *) exit 87 ;;
esac
"""}.items():
            script = self.folder / name
            script.write_text("#!/bin/bash\n" + body)
            script.chmod(0o700)
        (self.folder / "sitecustomize.py").write_text("""
import io, json, os, urllib.error, urllib.request, urllib.parse
def fake(url, timeout):
    path = urllib.parse.urlsplit(url).path
    fail = os.environ["FAIL"]
    if path == fail or (fail == "delayed" and path.endswith(("/level", "/power"))):
        raise urllib.error.HTTPError(url, 404 if fail == "delayed" else 503, "failed", {}, None)
    if path.startswith("/api/matches/"):
        data = {"data": None if fail == "null" else {"id": "m_first"}}
    else:
        chunk = [] if fail == "edition" else [{"leagueId":"l_test","meta":{}}]
        data = {
            "/api/dashboard/manifest":{"seasons":[{"id":"2030/2031","chunks":chunk}]},
            "/api/fixtures":{"data":{"matches":[{"id":"m_first"}]}},
            "/api/seasons/partition":{"data":{"fixtures":[1],"appearances":[1]}},
            "/api/read/clubs":{"data":{"clubs":[1]}},
            "/api/standings":{"tables":[{"rows":[1]}]},
            "/api/rankings/level":{"rows":[]},
            "/api/rankings/power":{"rows":[]},
            "/api/read/archive":{"data":{"summary":{"matches":1}}},
        }[path]
    return io.BytesIO(json.dumps(data).encode())
urllib.request.urlopen = fake
""")

    def smoke(self, fail):
        script = Path(__file__).resolve().parents[2] / "infra/aws/import-test.sh"
        (self.folder / "launched").write_text("")
        return subprocess.run(["/bin/bash", str(script)], cwd=self.folder, capture_output=True, timeout=5, text=True,
                              env={"PATH": str(self.folder), "PYTHONPATH": str(self.folder), "FAIL": fail,
                                   "LEAGUE": "l_test", "SEASON": "2030"})

    def test_task_failure_prevents_all_later_work(self):
        for fail, reason in (("backfill", "23"), ("archives", "23"), ("no-task", "backfill"),
                             ("missing", "backfill"), ("describe", "backfill")):
            with self.subTest(fail=fail):
                result = self.smoke(fail)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertNotIn("done", result.stdout)
                if fail != "archives":
                    self.assertEqual((self.folder / "launched").read_text().splitlines(), ["backfill"])

    def test_missing_edition_or_failed_family_cannot_end_with_done(self):
        for fail, reason in (("/api/matches/m_first/shots", "/shots"), ("/api/matches/m_first/players/halves", "/halves"),
                             ("null", "m_first"), ("edition", "edition"), ("/api/rankings/level", "players"), ("/api/rankings/power", "clubs")):
            with self.subTest(fail=fail):
                result = self.smoke(fail)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertNotIn("done", result.stdout)

    def test_complete_run_and_daily_ranking_not_published_yet(self):
        for fail in ("", "delayed"):
            with self.subTest(fail=fail):
                result = self.smoke(fail)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.folder / "launched").read_text().splitlines(), ["backfill", "archives"])
                self.assertEqual(result.stdout.count(": ok,"), 13)
                self.assertTrue(result.stdout.endswith("done\n"))
