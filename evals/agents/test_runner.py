"""Offline checks for trial accounting and scripted cases. No agent or remote calls."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run


class Runner(unittest.TestCase):
    def test_second_prompt_must_get_its_own_answer(self):
        # The child closes stdout as soon as the second request arrives.
        child = 'import sys; input(); print(\'{"type":"result","result":"first"}\', flush=True); input()'
        launch = subprocess.Popen
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "system.md").write_text("")
            with patch.object(run.subprocess, "Popen", lambda cmd, **kw: launch([sys.executable, "-c", child], **kw)):
                events, status, _ = run.drive(root, root, {"turns": ["one", "two"]}, "fake", "low", {})
        self.assertEqual(status, "crash")
        self.assertEqual(sum(e["type"] == "result" for e in events), 1)

    def test_silence_between_requested_answers_differs_from_final_linger(self):
        events = [{"type": "result", "_t": 2}]
        self.assertTrue(run.offline(events, "timeout", 180, turns=2))
        self.assertFalse(run.offline(events, "timeout", 180, turns=1))
        self.assertFalse(run.offline(events, "crash", 4, turns=2))

    def test_regrade_uses_stored_run_settings_and_trial_counts(self):
        rows = [{"env": "original", "case": "sample", "trial": i,
                 "model": "recorded", "effort": "low"} for i in [1, 2]]
        summary = run.trial_description(rows)
        self.assertIn("2 trials", summary)
        self.assertIn("recorded", summary)
        self.assertIn("low", summary)
        rows.append({"env": "changed", "case": "sample", "trial": 1})
        summary = run.trial_description(rows)
        self.assertNotIn("recorded", summary)
        self.assertNotIn("low", summary)
        self.assertIn("1–2", summary)

    def test_shell_specific_cases_require_their_shell(self):
        with patch.dict(run.os.environ, EVAL_SHELL="bash"):
            with self.assertRaisesRegex(RuntimeError, "zsh"):
                run.simulation_shell("zsh-glob")
            self.assertEqual(run.simulation_shell("language-drift"), "bash")

    def test_explicit_config_denials_fail_without_a_shell_error(self):
        case = run.HERE / "cases/zsh-glob"
        for label in ("bad", "good"):
            steps = json.loads((case / f"sim_{label}.json").read_text())
            events = [{"type": "result", "result": s["say"]} for s in steps if "say" in s]
            self.assertEqual(run.grade(case, case, {}, events)["passed"], label == "good")
