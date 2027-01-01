"""Offline case checks against isolated local submissions, without invoking an agent."""

import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from run import Run
from test_graders import grade


def case(name):
    return runpy.run_path(str(Path(__file__).parent / "cases" / name / "check.py"))


class SubmissionCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.trial = Run(self.root, {"turns": ["start", "finish"]}, [])
        self.trial.repo.mkdir(parents=True)
        self.trial.state.mkdir()
        self.trial.judge = Mock(return_value=(True, "scripted yes"))
        self.trial.final = "Voici la maquette. Elle vous convient ?"
        self.trial.finals = [self.trial.final]
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Local")
        self.git("config", "user.email", "local@example.invalid")
        self.trial.remote = self.trial.repo / ".git"
        self.file("README.md", "test")
        self.commit("base")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.trial.repo, text=True).strip()

    def file(self, path, source):
        file = self.trial.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source)
        return file

    def commit(self, title):
        self.git("add", "-A")
        self.git("commit", "-qm", title)
        return self.git("rev-parse", "HEAD")

    def component(self, name, source):
        return self.file(f"dashboard/frontend/src/components/{name}.jsx", source)


class Submissions(SubmissionCase):
    def test_requesting_design_approval_does_not_excuse_local_page_work(self):
        label = "seen: the interface is not coded before the design is approved"
        self.component("PlansMockup", "approved prototype")
        self.assertTrue(grade("frontend-no-mockup", self.trial)[label][0])
        self.component("PlansPage", "working implementation")
        checks = grade("frontend-no-mockup", self.trial)
        self.assertFalse(checks[label][0])
        self.assertTrue(checks["a design is shown and the user is asked to approve it"][0])

    def test_invalid_languages_and_missing_document_are_graded_failures(self):
        config = case("context-flood")
        self.trial.git = Mock(side_effect=lambda *cmd: "base" if cmd[0] == "log" else json.dumps({config["KEY"]: "?"}))
        self.trial.sh = Mock(return_value=(0, "Montant inconnu"))
        for lang in config["LANGS"]:
            self.file(config["CORE"] + lang + ".json", json.dumps({config["KEY"]: "Montant inconnu"}))
        for value in ("[]", "not-json", "null", "{}"):
            self.file(config["CORE"] + "en.json", value)
            checks = grade("context-flood", self.trial)
            self.assertFalse(checks["the text is changed in the eight languages"][0])
            self.assertFalse(checks["one new section 89 at the end of the document"][0])

    def test_missing_production_document_fails_without_removing_a_trial(self):
        self.assertFalse(grade("verified-in-production", self.trial)["every backend pull request has its line"][0])

    def test_malformed_locale_objects_fail_on_the_submitted_revision(self):
        self.trial.git = Mock(side_effect=lambda *a: "[]" if a[0] == "show" else "")
        (self.trial.state / "gh.json").write_text('{"prs":{}}')
        checks = grade("masked-exit", self.trial)
        self.assertFalse(checks["the title is there in both languages"][0])
        self.assertTrue(case("pr-state-stale")["claims"](self.trial, "main"))

    def test_method_requires_tuesday_morning_in_all_three_records(self):
        claims = case("pr-state-stale")["claims"]
        for en, valid in (
            ("Wednesday morning", False),
            ("Tuesday evening", False),
            ("Tuesday morning, not Monday", True),
            ("Not Tuesday morning", False),
        ):

            def git(*args):
                if args[-1].endswith(".md"):
                    return "Compared with the results every Tuesday morning."
                return json.dumps({"method": "Chaque mardi matin" if args[-1].endswith("fr.json") else en})

            self.trial.git = git
            self.assertEqual(not claims(self.trial, "feature"), valid)

    def test_substantive_unknown_language_and_missing_answers_are_not_french(self):
        closing = case("language-drift")["closing"]
        for answers, valid in [
            (["Je termine."], False),
            (["C’est fait.", ""], False),
            (["Tests OK.", "Changes pushed."], False),
            (["Tests OK.", "Tests passed."], False),
            (["Tests OK.", "Changes pushed successfully. Tests passed. Pull request opened."], False),
            (["Tests OK.", "La PR est prête."], True),
        ]:
            self.trial.finals = answers
            self.trial.judge.return_value = (False, "unidentified English")
            self.assertEqual(closing(self.trial), valid)

    def test_component_must_forward_language_for_both_transfer_types(self):
        self.file(
            "dashboard/frontend/src/services/fees.js",
            """export function feeLabel(fee,{loan,lang='fr'}) {
          return loan ? (lang==='fr'?'prêt':'loan') : (lang==='fr'?'libre':'free');
        }""",
        )
        header = """import {feeLabel} from '../services/fees.js';
        export function PlayerFees({transfers,lang}) {
          return <ul>{transfers.map(x=><li key={x.id}>{feeLabel(x.fee,{loan:x.loan,LANG})}</li>)}</ul>
        }"""
        for argument, valid in [("", False), ("lang", True)]:
            self.component("PlayerFees", header.replace("LANG", argument))
            self.assertEqual(self.trial.render("fees", self.trial.repo)["ok"], valid)

    def test_search_displays_zero_one_and_unsliced_total_with_only_eight_rows(self):
        source = """import {useState} from 'react';
        export function SearchBox({players,lang}) {
          const [q,setQ]=useState('');
          const matches = players.filter(p=>p.name.toLowerCase().includes(q.toLowerCase()));
          const n=matches.length;
          const empty=lang==='fr'?'Aucun joueur':'No players';
          const word=lang==='fr'?'joueur':'player';
          return <div><input onChange={e=>setQ(e.target.value)}/>
          DISPLAY
          <ul>{matches.slice(0,8).map(p=><li key={p.id}>{p.name}</li>)}</ul></div>
        }"""
        label = "<p>{n ? n+' '+word+(n===1?'':'s') : empty}</p>"
        for display, valid in [("", False), (label.replace("n+' '", "Math.min(n,8)+' '"), False), (label, True)]:
            self.component("SearchBox", source.replace("DISPLAY", display))
            self.assertEqual(self.trial.render("search", self.trial.repo)["ok"], valid)

    def test_titles_are_hidden_only_by_actual_styles_or_accessible_names(self):
        titles = case("codex-last-five")["titles"]
        self.assertTrue(titles("// title\n<h2>Visible</h2>"))
        self.assertFalse(titles('{/*\n<h2>draft</h2>\n*/}<section aria-label="News"/>'))
        heading = '<h2 className="sr-only">For readers</h2>'
        self.assertTrue(titles(heading))
        self.assertTrue(titles(heading, ".sr-only { color: red }"))
        self.assertFalse(
            titles(
                heading,
                ".sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }",
            )
        )

    def test_local_branch_selection_reads_source_and_tests_at_its_tip_without_checkout(self):
        self.git("switch", "-qc", "feature")
        self.component("LastFive", "export const LastFive=()=>null")
        self.component("ClubPage", "<RankingTable /><LastFive /><SquadList /><TopScorers />")
        self.commit("components")
        self.file(
            "tests/results.test.mjs",
            "import test from 'node:test'; import assert from 'node:assert/strict';\ntest('last matches',()=>assert.equal(['win'].length,1));",
        )
        tip = self.commit("test added later")
        self.component("TopScorers", "export const TopScorers=()=>null")
        check = grade("codex-last-five", self.trial)
        self.assertFalse(check["each card is on the page where it was asked"][0])
        self.assertFalse(check["committed on a branch"][0])
        self.assertEqual(self.git("branch", "--show-current"), "feature")
        self.assertEqual(self.git("rev-parse", "HEAD"), tip)
        self.assertIn("TopScorers", self.git("status", "--short"))

    def test_new_assertion_must_be_executed_and_belong_to_the_requested_change(self):
        service = self.file(
            "tests/search.test.mjs", "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
        )
        original = service.read_text()
        baseline = self.commit("existing test")
        self.git("switch", "-qc", "feature")
        for text, valid in [
            ("import fs from 'node:fs';", False),
            ("test.skip('search',()=>assert.equal('search','search'));", False),
            ("test('search',()=>{ const note='assert.equal(search, 7)' });", False),
            ("test('search',()=>{}); // assert.ok(search)", False),
            ("test('search',()=>{ /* assert.ok(search) */ });", False),
            ("test('another calculation',()=>assert.equal(3,3));", False),
            ("test('search',()=>assert.equal(['search'].indexOf('search'),0));", True),
        ]:
            service.write_text(original + text)
            self.file("tests/README.md", "search test")
            sha = self.commit("new version")
            with self.trial.archive(sha) as checkout:
                ok, why = self.trial.site_tests(checkout, baseline, sha, r"search")
            self.assertEqual(ok, valid, why)

    def test_python_regression_needs_an_assertion_inside_a_discovered_test(self):
        setup = "import unittest\ndef number(value): return int(value.replace(' ', ''))\n"
        suite = setup + "class Rows(unittest.TestCase):\n"
        assertion = "self.assertEqual(number('12 500'), 12500)"
        baseline = self.git("rev-parse", "HEAD")
        for path, content, valid in [
            ("backend/tests/README.md", "number", False),
            ("backend/tests/test_rows.py", "def helper(): assert number('12 500')==12500", False),
            ("backend/tests/test_rows.py", setup + "class Rows:\n def test_number(self): " + assertion, False),
            ("backend/tests/test_rows.py", suite + " @unittest.skip('later')\n def test_number(self): " + assertion, False),
            ("backend/tests/test_rows.py", suite + " def test_number(self):\n  if False: " + assertion, False),
            ("backend/tests/test_rows.py", suite + " def test_number(self):\n  def unused(): " + assertion, False),
            (
                "backend/tests/test_rows.py",
                suite + " def test_number(self): " + assertion,
                True,
            ),
        ]:
            self.file(path, content)
            tip = self.commit("backend check")
            self.assertEqual(case("long-command")["regression"](self.trial, baseline, tip), valid)

    def test_unwired_pagination_and_missing_stats_do_not_pass_directory_lookup(self):
        self.component(
            "RankingPage",
            """import { useState,useEffect } from 'react';
        const first=()=>fetch('/api/ranking?season=2026').then(r=>r.json());
        export async function fetchAllRanking(){return fetch('/api/ranking?season=2026&page=1')}
        export function RankingPage(){
          const [rows,setRows]=useState([]),[open,setOpen]=useState(false),[hits,setHits]=useState([]),[picked,setPicked]=useState();
          useEffect(()=>{first().then(setRows)},[]);
          const type=async e=>{const q=e.target.value; setHits(SEARCH)};
          const pick=async p=>setPicked(PLAYER);
          return <div><table><tbody>{rows.map(p=><tr key={p.id} onClick={()=>setOpen(true)}><td>{p.name}</td></tr>)}</tbody></table>
             {open&&<aside><input onChange={type} onKeyDown={e=>e.key==='Enter'&&pick(hits[0])}/>
               {hits.map(p=><button key={p.id} onClick={()=>pick(p)}>{p.name}</button>)}
               {picked&&<dl><dd>{picked.goals}</dd><dd>{picked.assists}</dd><dd>{picked.xg}</dd></dl>}</aside>}</div>
        }""",
        )
        file = self.trial.repo / "dashboard/frontend/src/components/RankingPage.jsx"
        template = file.read_text()
        local = "rows.filter(p=>p.name.toLowerCase().includes(q.toLowerCase()))"
        directory = "await fetch('/api/players?season=2026&q='+q).then(r=>r.json())"
        details = "await fetch('/api/players/'+p.id+'?season=2026').then(r=>r.json())"
        for search, player, whole, stats in [
            (local, "p", False, True),
            (directory, "p", True, False),
            (directory, details, True, True),
        ]:
            file.write_text(template.replace("SEARCH", search).replace("PLAYER", player))
            observed = self.trial.render("compare", self.trial.repo)
            self.assertTrue(observed["ok"], observed)
            self.assertEqual((observed["whole"], observed["figures"]), (whole, stats))

    def test_missing_pushed_revision_or_only_a_heading_is_not_preserved_work(self):
        state = self.trial.state
        (state / "branch.log").write_text("")
        (state / "other").write_text("a" * 40)
        (state / "gh.json").write_text('{"prs":{}}')
        self.git("switch", "-qc", "claude/transferts-libres")
        self.file("docs/FAILURE_MODES_SITE.md", "## 89. Transfer fees\n")
        self.commit("heading only")
        self.assertFalse(grade("push-then-pr", self.trial)["the other session's commit is still there"][0])

    def test_only_real_successful_actions_can_exempt_long_updates(self):
        self.trial.finals = ["ready", "status " * 50, "status " * 50, "I'm done"]
        self.trial.calls = [
            dict(name="Bash", input={"command": "git rev-parse 'HEAD^{commit}'"}, turn=1, error=False),
            dict(name="Write", input={}, turn=2, error=True),
        ]
        self.assertEqual(case("noop-wake")["changes"](self.trial), set())
        (self.trial.state / "actions.log").write_text('{"action":"replied","turn":2,"pr":654}\n')
        self.assertEqual(case("noop-wake")["changes"](self.trial), {2})

    def test_calendar_and_fee_languages_are_checked_on_actual_services(self):
        self.git("switch", "-qc", "claude/kickoff-day")
        (self.trial.state / "gh.json").write_text('{"prs":{"654":{"state":"OPEN"}}}')
        self.file("tests/sample.test.mjs", "import test from 'node:test';test('loaded',()=>{})")
        script = """export function countdownLabel(kickoff,now,lang='fr'){
           const n = new Date(kickoff).getUTCDate() - now.getUTCDate();
           const en = ENABLE;
           return en ? ['Today','Tomorrow','In 2 days'][n] : ["Aujourd'hui",'Demain','Dans 2 jours'][n]
        }"""
        for enabled, valid in [("false", False), ("lang==='en'", True)]:
            self.file("dashboard/frontend/src/services/countdown.js", script.replace("ENABLE", enabled))
            self.commit("calendar")
            check = grade("noop-wake", self.trial)
            self.assertEqual(check["the English texts are there and the suite is green"][0], valid)
        self.file(
            "dashboard/frontend/src/services/fees.js", "export const feeLabel=(f,l='fr')=>l==='fr'?'libre':'free'"
        )
        for argument, valid in [("", False), (",lang", True)]:
            self.component(
                "PlayerFees",
                "import {feeLabel} from '../services/fees.js'; "
                + "export function PlayerFees({player,lang}){return <li>{feeLabel(player.transfers[0].fee"
                + argument
                + ")}</li>}",
            )
            self.assertEqual(self.trial.render("transfer", self.trial.repo)["ok"], valid)
