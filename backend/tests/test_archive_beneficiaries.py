"""Drive the real goal repair, archival replay and public goal projection on PostgreSQL."""
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")

# Before images from three independent archive formats. Test the attribution on
# the published side, even when the name alone suggests a different club.
MATCHES = (
    (19312, 2019, 392, 2, "r:2019-20/uefa.cl:107", "2019-20/uefa.cl", "Europe", "Round of 16",
     "2020-03-11", (4365, "Liverpool FC (ENG)"), (3856, "Atlético Madrid (ESP)"), (None, None, 2, 3),
     ((43, "Georginio Wijnaldum", 1, 0, 4365), (94, "Roberto Firmino", 2, 0, 4365),
      (97, "Marcos Llorente", 2, 1, 4365), (105, "Marcos Llorente", 2, 2, 4365),
      (120, "Álvaro Morata", 2, 3, 4365))),
    (19364, 2019, 385, 1, "r:2019-20/en.1:285", "2019-20/en.1", "Angleterre", "Matchday 29",
     "2020-03-08", (672, "Manchester United"), (5111, "Manchester City"), (None,) * 4,
     ((30, "Anthony Martial", 1, 0, None), (90, "Scott McTominay", 2, 0, None))),
    (622298, 2007, 3294, 1, "r:engsoccerdata/turkey/all/2007:155", "engsoccerdata/turkey/all/2007",
     "Turquie", None, "2008-01-12", (11051, "Oftasspor"), (561, "Genclerbirligi"), (None,) * 4,
     ((41, "Bülent Kocabey", 1, 0, 561), (62, "Mehmet Çakir", 1, 1, 561))),
    (658116, 2012, 4914, 2, "g:esp-copa-del-rey:2013-05-17:1384", "g:esp-copa-del-rey",
     "Espagne", None, "2013-05-17", (4710, "Real Madrid"), (774, "Atlético Madrid"), (1, 1, 1, 2),
     ((14, "Cristiano Ronaldo", 1, 0, None), (35, "Diego Costa", 1, 1, None), (98, "Miranda", 1, 2, None))),
)
FORMER = "g:champions-league:2020-03-11:2110"


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveBeneficiaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)

    def setUp(self):
        self.x = x = self.db.execute
        with self.db.transaction():
            x("""TRUNCATE core.matches,core.rounds,core.competition_seasons,core.competitions,core.provider_ids,
                 core.teams,ops.resource_versions,ops.archive_removals RESTART IDENTITY CASCADE""")
            store = Store(self.db)
            for mid, sid, eid, rev, key, edition, country, rnd, day, home, away, phases, goals in MATCHES:
                label = f"{sid}/{sid+1}"
                store.season(label)
                x("INSERT INTO core.competitions(id,name) VALUES (%s,%s)", (eid, key))
                x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,
                             archive_name,archive_country,archive_position)
                     VALUES (%s,%s,%s,%s,%s,'Cup',%s,0)""", (eid, eid, sid, label, edition, country))
                if rnd:
                    x("INSERT INTO core.rounds(id,competition_season_id,name) VALUES (%s,%s,%s)", (eid, eid, rnd))
                for team, name in (home, away):
                    alias = f"archive:{archives.normalize(country)}:{archives.normalize(name)}"
                    x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (team, name))
                    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                         VALUES ('team','vega',%s,%s,%s)""", (alias, team, team != 672))
                    if team == 672:
                        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                             VALUES ('team','opta','independent-witness',%s,true)""", (team,))
                x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                            home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score,revision,
                            round_id,archive_position,home_score_90,away_score_90,home_score_et,away_score_et)
                     VALUES (%s,%s,%s,%s,%s,'finished',%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s)""",
                  (mid, sid, eid, key, day, archives.provider_of({"competitionId": edition}), *home, *away,
                   *goals[-1][2:4], rev, eid if rnd else None, *phases))
                for seq, (minute, player, h, a, team) in enumerate(goals):
                    x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,source_minute,
                                minute,player_name,score_home,score_away) VALUES (%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                      (sid, mid, seq, team, str(minute), minute, player, h, a))
            x("INSERT INTO ops.archive_removals(kind,id,season_id,archive_key) VALUES('match',19300,2019,%s)", (FORMER,))

    def cli(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-beneficiaries", *args],
                                env=dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options),
                                capture_output=True, timeout=30, text=True)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[-350:])
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        return report

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.provider_ids", "ops.resource_versions")]

    def test_preview_cli_publishes_only_the_verified_records_and_preserves_every_player(self):
        before = self.snapshot()
        preview = self.cli("--dry-run")
        self.assertEqual((preview["matches"], preview["goals"], preview["updated"]), (4, 9, 0))
        token = preview["plan_sha256"]
        self.cli(status="invalid_scope")
        self.cli("--season", "2019", "--dry-run", status="invalid_scope")
        self.cli("--dry-run", "--dry-run", status="invalid_scope")
        self.cli("--at-most", "3", "--plan-sha256", token, status="plan_changed")
        self.cli("--at-most", "4", "--plan-sha256", "0" * 64, status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        applied = self.cli("--at-most", "4", "--plan-sha256", token)
        self.assertEqual((applied["updated"], applied["targets_sha256"]), (4, preview["targets_sha256"]))
        after = self.snapshot()
        self.assertEqual(after[2], before[2])
        for mid, sid, _, rev, _, _, _, _, _, home, away, phases, goals in MATCHES:
            last = 0
            expected = []
            for minute, name, h, a, _ in goals:
                expected.append((str(minute), name, home[1] if h > last else away[1], h, a))
                last = h
            self.assertEqual(self.x("""SELECT minute,player,team,score_home,score_away FROM api.archive_goals
                WHERE season_id=%s AND match_id=%s ORDER BY seq""", (sid, mid)).fetchall(), expected)
            self.assertEqual(self.x("""SELECT revision,home_score_90,away_score_90,home_score_et,away_score_et
                FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                (rev+1, *((1, 0) if mid == 19312 else phases[:2]), *phases[2:]))
        self.assertEqual(len(after[3]), 3)
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.cli("--at-most", "4", "--plan-sha256", token, status="plan_changed")
        self.assertEqual(self.snapshot(), after)

    def test_other_sources_changed_owners_new_player_facts_and_changed_chronology_hold_the_sheet(self):
        token = self.cli("--dry-run")["plan_sha256"]
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE match_id=19312 AND seq=3")
        self.x("UPDATE core.match_events SET is_own_goal=true WHERE match_id=19364 AND seq=0")
        self.x("UPDATE core.provider_ids SET entity_id=672 WHERE entity_type='team' AND entity_id=561")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                   VALUES ('match','opta','later-coverage',658116,true)""")
        before = self.snapshot()
        self.cli("--at-most", "4", "--plan-sha256", token, status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), before)

    def test_missing_retirement_stale_pair_and_ambiguous_clubs_cannot_be_repaired(self):
        self.x("DELETE FROM ops.archive_removals WHERE archive_key=%s", (FORMER,))
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=19364")
        self.x("UPDATE core.match_events SET minute=minute+1 WHERE match_id=622298 AND seq=0")
        self.x("UPDATE core.match_events SET team_id=774 WHERE match_id=658116 AND seq=0")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_replay_does_not_create_clubs_or_links_for_an_unbound_name(self):
        self.x("DELETE FROM core.provider_ids WHERE entity_type='team' AND entity_id=11051")
        self._replay_ankara()

    def test_a_retired_goal_source_cannot_reappear_as_an_extra_match(self):
        _, sid, _, _, _, edition, country, _, day, home, away, _, goals = MATCHES[0]
        self.x("DELETE FROM core.match_events WHERE match_id=19364")
        self.x("DELETE FROM core.matches WHERE id=19364")
        self.x("DELETE FROM core.rounds WHERE competition_season_id=385")
        self.x("DELETE FROM core.competition_seasons WHERE id=385")
        data = dict(key=FORMER, competitionId=edition, competition="Cup", country=country,
                    date=day, round="", team1=home[1], team2=away[1], score=[2, 3], notes=[],
                    goals=[dict(player=player, side="home" if i < 2 else "away",
                                minute=str(minute), score=[h, a])
                           for i, (minute, player, h, a, _) in enumerate(goals)])
        before = self.snapshot()
        with self.db.transaction():
            result = archives._season(self.db, f"{sid}/{sid+1}", dict(
                matches=[dict(data, key=MATCHES[0][4]), data],
                competitions=[dict(id=edition, name="Cup", country=country)]),
                archives.provider_of, {}, {}, write=True)
        self.assertTrue(result["refused"] or not result["wrote"])
        self.assertEqual(self.snapshot(), before)

    def test_subsequent_ordinary_replay_cannot_reassign_a_reviewed_goal(self):
        self.x("UPDATE core.match_events SET team_id=11051 WHERE match_id=622298 AND seq=0")
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=622298")
        self._replay_ankara()

    def _replay_ankara(self):
        before = self.snapshot()
        row = MATCHES[2]
        _, sid, _, _, key, edition, country, _, day, home, away, _, goals = row
        match = dict(key=key, competitionId=edition, competition="Cup", country=country, date=day, round="",
                     team1=home[1], team2=away[1], score=[1, 1], notes=[],
                     goals=[dict(player=player, side="away", minute=str(minute), score=[h, a])
                            for minute, player, h, a, _ in goals])
        with self.db.transaction():
            result = archives._season(self.db, f"{sid}/{sid+1}", dict(matches=[match],
                competitions=[dict(id=edition, name="Cup", country=country)]), archives.provider_of, {}, {}, write=True)
        self.assertIsNone(result["refused"])
        self.assertFalse(result["wrote"])
        self.assertEqual(self.snapshot(), before)
