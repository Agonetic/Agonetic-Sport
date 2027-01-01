"""Exercise the translation command in a disposable repository."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

COMMAND = Path(__file__).resolve().parents[2] / "scripts/agent/i18n"


class TranslationEdit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.base = self.root / "dashboard/frontend/public/i18n"
        for folder in ("core", "tools"):
            (self.base / folder).mkdir(parents=True)
        self.source = self.base / "core/fr.json"
        self.source.write_text('{"menu":{"open":"Ouvrir"},"title":"Accueil"}\n')
        self.target = self.base / "core/en.json"
        self.target.write_text('{"menu":{"close":"Close"}}\n')
        (self.base / "core/it.json").write_text('{"menu.openLong":"Aprire"}')
        self.other = self.base / "tools/en.json"
        self.other.write_text('{"title":"Charts"}')

    def command(self, *args):
        return subprocess.run([COMMAND, *args], cwd=self.root, capture_output=True, text=True)

    def test_fill_a_translation_in_the_only_owning_bundle(self):
        result = self.command("set", "menu.open", "en=Open")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.other.read_text(), '{"title":"Charts"}')
        self.assertEqual(self.target.read_text(), '{"menu":{"close":"Close","open":"Open"}}\n')
        self.assertEqual(result.stdout.splitlines()[-1], "Still without this text: it")

    def test_new_and_ambiguous_edits_need_a_directory(self):
        before = {p: p.read_bytes() for p in self.base.rglob("*.json")}
        for args in [("set", "new", "en=New"), ("set", "title", "en=Home"), ("rm", "title")]:
            with self.subTest(args=args):
                result = self.command(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--dir", result.stderr)
                self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*.json")})

    def test_edit_uses_the_path_found_by_get(self):
        self.target.write_text('{"menu":{"open.now":"Today","days":["Mon","Tue"]}}')
        self.assertEqual(self.command("set", "menu.days.1", "en=Tuesday").returncode, 0)
        self.assertEqual(self.command("rm", "menu.open.now").returncode, 0)
        self.assertEqual(json.loads(self.target.read_text()), {"menu": {"days": ["Mon", "Tuesday"]}})

    def test_explicit_folder_and_read_only_search(self):
        self.assertEqual(len(self.command("get", "title").stdout.splitlines()), 2)
        self.assertEqual(self.command("set", "title", "en=Home", "--dir", "core").returncode, 0)
        self.assertEqual(json.loads(self.target.read_text())["title"], "Home")
        self.assertEqual(self.command("rm", "title", "--dir", "core").returncode, 0)
        self.assertNotIn("title", json.loads(self.source.read_text()))
        self.assertNotIn("title", json.loads(self.target.read_text()))
        self.assertEqual(self.command("find", "title").stdout.splitlines(), [
            "dashboard/frontend/public/i18n/tools/en.json  title  Charts",
        ])
