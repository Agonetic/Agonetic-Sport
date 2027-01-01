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
    def test_only_absent_provider_parameters_can_disable_a_source(self):
        helpers = section("call() {", "sha256()") + section("ssm_optional() {", "# GH203")
        providers = section("ODDS=$(", "TZ=UTC secrets_revision")
        program = helpers + """
aws() {
    [[ $* == *'--query Parameter.Name'* && $* != *--with-decryption* ]] || exit 81
    if [ "$4" = "/vega/v2/$BAD" ]; then
        if [ "$FAULT" = empty ]; then echo None; return; fi
        echo "An error occurred ($FAULT) when calling GetParameter: sensitive" >&2
        return 1
    fi
    echo "$4"
}
""" + providers + 'printf "%s\\n" "$ODDS" "$YOUTUBE" "$VK" "$CHINA_HL" "$CHINA_HL_BASE"'
        names = ["odds-api-key", "youtube-api-key", "vk-api-token", "china-highlights-api-key", "china-highlights-api-base"]
        for fault in ("ThrottlingException", "AccessDeniedException", "empty", "ParameterNotFound"):
            for name in names:
                with self.subTest(fault=fault, name=name):
                    result = simulate(program, BAD=name, FAULT=fault)
                    self.assertNotIn("sensitive", result.stderr)
                    if fault == "ParameterNotFound":
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.splitlines(), ["" if k == name else "/vega/v2/" + k for k in names])
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(name, result.stderr)

    def test_a_kept_disabled_schedule_turns_off_an_existing_alert_on_retry(self):
        watch = section("watch_worker=true", "dist_id=$(output")
        apply = section("stack vega-v2-alerts alerts.yaml", '\n) >"$wave2_dir')
        program = """
COUNT=1 BACKFILL=0 alert_email= alert_email2=
stack() { printf '%s\\n' "$@"; }
""" + watch + apply
        for state, enabled in (("ENABLED", "true"), ("DISABLED", "false")):
            with self.subTest(state=state):
                result = simulate(program, PANNA_SCHEDULE=state, CUR_PANNA_SCHEDULE=state)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("WatchPannaSync=" + enabled, result.stdout.splitlines())

    def test_archive_launch_needs_a_task(self):
        run = section("run_task() {", "ssm_value()")
        program = """
SUBNETS=local
output() { echo local; }
aws() { echo "$TASK"; }
""" + run + 'run_task vega-v2-archives'
        for task in ("None", "", "arn:aws:ecs:us-east-2:123456789012:task/test/abc"):
            result = simulate(program, TASK=task)
            self.assertEqual(result.returncode == 0, task.startswith("arn:"), result.stderr)

    def test_a_failed_origin_read_never_clears_an_existing_map(self):
        program = section("output() {", "# A stack's operation") + """
key=local url=local ops=local API_COPIES=2 web_acl=local PAYWALL_KEYS= AWS_REGION=local COMPONENTS=all
hold_state() { :; }
stack_status() { STATUS=$PRIOR; }
aws() {
    if [[ $* == *ApiOrigin* ]]; then
        if [ "$ORIGIN" = failure ]; then return 1; fi
        if [ "$ORIGIN" = partial ]; then echo "https://incomplete"; return 1; fi
        echo "$ORIGIN"
    else echo local; fi
}
stack() { for entry in "$@"; do [[ $entry != MediaBaseUrl=* ]] || echo "$entry"; done; }
""" + section('  echo "== 8. Read API stack', '  echo "read API: $media"')
        for prior in ("", "UPDATE_COMPLETE"):
            for origin in ("failure", "partial", "None", "", "https://example.cloudfront.net"):
                with self.subTest(prior=prior, origin=origin):
                    result = simulate(program, PRIOR=prior, ORIGIN=origin)
                    wanted = [] if prior else ["MediaBaseUrl="]
                    if origin.startswith("https"):
                        wanted.append("MediaBaseUrl=" + origin + "/")
                    self.assertEqual(result.returncode == 0, origin.startswith("https"), result.stderr)
                    self.assertEqual(result.stdout.splitlines()[1:], wanted)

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
        for name, body in {"curl": "exit 0", "sleep": "exit 0", "aws": """
case "$1 $2" in
  'sts get-caller-identity') echo 361769570630 ;;
  'cloudformation describe-stacks') echo 'https://read.invalid' ;;
  'ecs run-task')
    case "$*" in *backfill*) task=backfill ;; *archives*) task=archives ;; *) exit 88 ;; esac
    echo "$task" >> launched
    if [[ $task == backfill ]]; then
      while [[ $1 && $1 != --overrides ]]; do shift; done
      echo "$2" > backfill
    fi
    if [[ $FAIL == no-task ]]; then echo None; else echo "mock-arn-$task"; fi ;;
  'ecs describe-tasks')
    if [[ $FAIL == describe ]]; then exit 70; fi
    if [[ $* == *lastStatus* ]]; then
      if [[ $FAIL == invisible || ( $FAIL == late && ! -f seen ) ]]; then
        echo yes >> seen
        echo None
      else echo STOPPED; fi
      exit
    fi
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

    def test_wait_for_an_acknowledged_import_without_resubmitting_it(self):
        result = self.smoke("late")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.folder / "launched").read_text().splitlines(), ["backfill", "archives"])

    def test_missing_import_status_has_a_limit(self):
        result = self.smoke("invisible")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mock-arn-backfill", result.stderr)
        self.assertEqual((self.folder / "launched").read_text().splitlines(), ["backfill"])

    def test_backfill_keeps_the_calculator_off_like_the_deployed_task(self):
        import json
        result = self.smoke("")
        self.assertEqual(result.returncode, 0, result.stderr)
        command = json.loads((self.folder / "backfill").read_text())["containerOverrides"][0]["command"]
        self.assertIn("--calc-work", command)
        self.assertEqual(command[command.index("--calc-work") + 1], "off")


class ManualSourceRead(unittest.TestCase):
    """Drive the command with no AWS or GitHub executable on PATH."""

    def command(self, case=""):
        import json
        with tempfile.TemporaryDirectory() as path:
            d = Path(path)
            body = r'''
import json, os, sys
from pathlib import Path
case, args = os.environ["CASE"], sys.argv[1:]
def flag(name):
    return args[args.index(name) + 1] if name in args else None
def reply(data):
    print(json.dumps(data))
    sys.exit(0)
if Path(sys.argv[0]).name == "gh":
    status = flag("--status")
    if status:
        if case == "old_cli" and status == "pending":
            sys.exit(1)
        if case == "transition":
            active = "in_progress" if Path("seen").exists() else "queued"
            Path("seen").touch()
        else:
            active = "in_progress" if case == "deploy" else None
        print(int(active == status))
    else:
        assert "api" in args and any("/workflows/deploy.yml/runs" in a for a in args)
        if case == "empty":
            sys.exit(0)
        print("completed")
        if case == "transition":
            print("queued")
        if "--paginate" in args and case == "deploy":
            print("in_progress")
    sys.exit(1 if case == "unreadable" else 0)
if "list-tasks" in args:
    reply({"taskArns": ["task/running"] if case == "daily" else []})
if "describe-services" in args:
    service = {"taskDefinition": "worker:7", "deployments": [{"rolloutState": "IN_PROGRESS" if case == "rollout" else "COMPLETED"}]}
    reply({"services": [service], "failures": []})
if "describe-task-definition" in args:
    daily = "vega-v2-daily:12" if flag("--task-definition") == "worker:7" else "vega-v2-daily:13"
    env = {"VEGA_DAILY_SUBNETS": "a,b", "VEGA_DAILY_SECURITY_GROUPS": "g", "VEGA_DAILY_TASK_DEFINITION": daily}
    reply({"taskDefinition": {"containerDefinitions": [{"name": "worker", "environment": [{"name": k, "value": v} for k,v in env.items()]}]}})
if "run-task" in args:
    with open("launches","a") as out:
        print(json.dumps([flag("--task-definition"),json.loads(flag("--overrides"))["containerOverrides"][0]["command"]]), file=out)
    reply({"tasks": [{"taskArn": "task/one"}],"failures":[]})
if "describe-tasks" in args:
    if case == "delayed" and not Path("visible").exists():
        Path("visible").touch()
        reply({"tasks":[],"failures":[{"reason":"MISSING"}]})
    reported = 1 if case in ("error", "error_no_logs") else 0
    reply({"tasks":[{"lastStatus":"STOPPED","containers":[{"name":"helper","exitCode":0},{"name":"daily","exitCode":reported}]}]})
if "get-log-events" in args:
    if case == "malformed_logs":
        reply({"events":None})
    if case == "long_logs" and "--no-start-from-head" not in args:
        reply({"events":[{"message":"an old progress record"}]})
    if case in ("log_failure", "error_no_logs"):
        sys.exit(1)
    if case == "empty_logs":
        reply({"events":[]})
    if case == "late_logs" and not Path("logged").exists():
        Path("logged").touch()
        reply({"events":[{"message":"starting"}]})
    reply({"events":[{"message":json.dumps({"event":"source_read","source":"vega","status":"error" if case=="error" else "ok"})}]})
sys.exit("unexpected command")
'''
            for program in ("gh", "aws"):
                exe = d / program
                exe.write_text("#!" + sys.executable + "\n" + body)
                exe.chmod(0o700)
            target = Path(__file__).resolve().parents[2] / "scripts/agent/read-source"
            result = subprocess.run([sys.executable, "-c",
                                     "import runpy,sys,time; time.sleep=lambda t:None; sys.argv.pop(0); runpy.run_path(sys.argv[0],run_name='__main__')",
                                     str(target), "vega:editorial_lists"], cwd=d, capture_output=True, timeout=15, text=True,
                                    env={"PATH": path, "CASE": case})
            started = d / "launches"
            return result, [json.loads(line) for line in started.read_text().splitlines()] if started.exists() else []

    def test_running_deploy_and_failed_lookup_do_not_start_an_import(self):
        for case in ("deploy", "unreadable", "daily", "rollout", "transition", "empty"):
            with self.subTest(case=case):
                done, launches = self.command(case)
                self.assertEqual(launches, [])
                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn("Traceback", done.stderr)

    def test_one_launch_uses_the_deployed_workers_definition_and_daily_result(self):
        for case in ("", "delayed", "error", "old_cli", "late_logs", "long_logs"):
            with self.subTest(case=case):
                done, launches = self.command(case)
                self.assertEqual(launches, [["vega-v2-daily:12", ["--read-source", "vega:editorial_lists"]]], done.stderr)
                self.assertEqual(done.returncode, int(case == "error"), done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertIn("source_read", done.stdout)

    def test_missing_logs_do_not_change_the_daily_result(self):
        for case in ("log_failure", "empty_logs", "malformed_logs", "error_no_logs"):
            with self.subTest(case=case):
                done, launches = self.command(case)
                self.assertEqual(len(launches), 1)
                self.assertEqual(done.returncode, int(case == "error_no_logs"), done.stderr)
                self.assertIn("source_read", done.stderr)
                self.assertIn("one", done.stderr)
                self.assertNotIn("Traceback", done.stderr)
