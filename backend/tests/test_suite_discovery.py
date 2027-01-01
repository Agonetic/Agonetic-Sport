"""Discover offline tests without letting missing prerequisites hide a CI failure."""

import os
from pathlib import Path
import subprocess
import sys
import unittest


HERE = Path(__file__).resolve().parent


class SuiteDiscoveryTest(unittest.TestCase):
    def run_python(self, *args, ci=False):
        env = {k: v for k, v in os.environ.items() if not k.endswith("_TEST_DSN")}
        env["PYTHONPATH"] = str(HERE.parent)
        env["CI"] = "true" if ci else "false"
        return subprocess.run([sys.executable, *args], cwd=HERE, env=env, capture_output=True, text=True)

    def test_direct_entry_points_include_the_last_class(self):
        for module, name in (("test_audit_club_aggregates", "ConcededSidesTest"), ("test_team_fit", "PlayersOfTest")):
            with self.subTest(module=module):
                result = self.run_python(f"{module}.py", "-v", name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(name, result.stderr)

    def test_database_prerequisites_are_skips_only_outside_ci(self):
        suites = ("test_final_whistle", "test_read_ahead", "test_stable_sums", "test_worker_dirty_queue")
        for ci in (False, True):
            with self.subTest(ci=ci):
                result = self.run_python("-m", "unittest", "-v", *suites, ci=ci)
                self.assertEqual(result.returncode, int(ci), result.stderr[-1200:])
                if ci:
                    errors = result.stderr.split("ERROR: setUpClass (")[1:]
                    for module in suites:
                        self.assertTrue(any(error.startswith(module + ".") for error in errors), module)
                    for error in errors:
                        self.assertIn("CI=true and a prerequisite is missing", error)
                else:
                    for module in suites:
                        self.assertRegex(result.stderr, rf"\({module}\..+\) \.\.\. skipped")

    def test_missing_optional_packages_do_not_abort_discovery(self):
        suites = ("test_namesake_birth_dates", "test_past_odds", "test_transfermarkt_absences",
                  "test_transfermarkt_history", "test_validated", "test_writer_replays")
        for package in ("psycopg", "numpy"):
            with self.subTest(package=package):
                targets = suites if package == "psycopg" else ("test_past_odds",)
                command = f"import sys, unittest; sys.modules[{package!r}] = None; unittest.main(module=None)"
                result = self.run_python("-c", command, "-v", *targets)
                self.assertEqual(result.returncode, 0, result.stderr[-1200:])
                for module in targets:
                    self.assertRegex(result.stderr, rf"\({module}\..+\) \.\.\. skipped")
                if package == "psycopg":
                    self.assertRegex(result.stderr, r"test_validated\.SeasonRuleTest\..+\) \.\.\. ok")
