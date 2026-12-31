"""Re-import previously reviewed European and Spanish sides while both keys still name Ecuador."""
import unittest

import test_identity_corrections as historical
from vega import archives
from vega.sources import cups, identity, SourceError


class ReviewedSideReplays(historical.Base):
    def setUp(self):
        super().setUp()
        historical.production_state(self.db)
        # The old 1998 duplicates were absorbed. The reviewed 13 sides moved,
        # but the identity job intentionally could not transfer the global keys.
        self.x("DELETE FROM core.matches WHERE id IN (556498,554741)")
        self.assertEqual(identity.correct_sides(self.db)["barcelona-740"], (13, 0, 2))
        self.assertEqual(self.owner_of_key("openfootball", "name:FC Barcelona"), 707)
        self.assertEqual(self.owner_of_key("vega", "archive:europe:fc barcelona"), 707)

    def test_returning_goal_archive_keeps_all_seven_reviewed_sides(self):
        keys = ["2056", "2081", "2095", "2102", "2126", "2133", "2146"]
        rows = [r for r in historical.fifteen() if r["source"] == "worldclub"]
        self.x("INSERT INTO core.teams(id,name) VALUES (5214,'Ferencvárosi TC')")
        self.x("UPDATE core.teams SET merged_into=5214 WHERE id=4554")
        self.x("UPDATE core.matches SET away_team_id=5214 WHERE id=730179")
        self.x("UPDATE core.matches SET home_team_id=5214 WHERE id=728490")
        matches = []
        for r, number in zip(rows, keys, strict=True):
            mid = int(r["match_id"])
            key = f"g:champions-league:{r['date']}:{number}"
            self.x("UPDATE core.matches SET archive_key=%s WHERE id=%s", (key, mid))
            score = [0, 0]
            goals = []
            for side, field in enumerate(("home", "away")):
                tid = int(r[field + "_id"])
                tid = {4554: 5214, 707: 740}.get(tid, tid)
                name = r[field + "_source"]
                if tid != 740:
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('team','vega',%s,%s) ON CONFLICT DO NOTHING""",
                           ("archive:europe:" + archives.normalize(name), tid))
                for _ in range(int(r[field + "_goals"])):
                    seq = len(goals)
                    score[side] += 1
                    goals.append(dict(side=field, player="A", minute=str(10 + seq), score=score.copy()))
                    self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,player_name,
                                 minute,source_minute,score_home,score_away) VALUES(2020,%s,%s,%s,'goal','A',%s,%s,%s,%s)""",
                           (mid, seq, tid, 10 + seq, str(10 + seq), *score))
            matches.append(dict(key=key, competitionId="g:champions-league", competition="Ligue des champions",
                                country="Europe", date=r["date"], team1=r["home_source"], team2=r["away_source"],
                                score=score, notes=[], goals=goals, source=None, round=""))
        data = dict(matches=matches, competitions=[dict(id="g:champions-league", name="Ligue des champions", country="Europe")])
        query = """SELECT m.id,m.home_team_id,m.away_team_id,m.revision,e.seq,e.team_id
                   FROM core.matches m JOIN core.match_events e ON e.match_id=m.id AND e.season_id=m.season_id
                   WHERE m.season_id=2020 AND m.competition_season_id=5248 ORDER BY m.id,e.seq"""
        before = self.x(query).fetchall()
        self.assertEqual(sum(r[5] == 740 for r in before), 17)
        self.as_role("vega_collect")
        with self.db.transaction():
            out = archives._season(self.db, "2020/2021", data, archives.provider_of, {}, {}, write=True)
        self.assertFalse(out["refused"])
        self.assertEqual(self.x(query).fetchall(), before)
        self.assertEqual(out["counts"]["held"], 7)
        self.assertEqual(self.owner_of_key("vega", "archive:europe:fc barcelona"), 707)

    def test_cup_replay_does_not_restore_the_unrelated_club(self):
        # The original round can still be enriched by its source.
        body = historical.copa_body()
        self.as_role("vega_collect")
        with self.db.transaction():
            cups.save(self.db, "open-cups", "copa-del-rey-archive", "2024/2025", body, historical.NOW)
        self.assertEqual(self.x("SELECT count(*) FROM core.matches WHERE competition_season_id=300 AND 740 IN (home_team_id,away_team_id)").fetchone()[0], 6)
        self.assertEqual(self.x("SELECT team_id FROM core.match_events WHERE match_id=2276").fetchone()[0], 740)
        self.assertEqual(self.owner_of_key("openfootball", "name:FC Barcelona"), 707)
        self.assertEqual(self.x("SELECT count(*) FROM core.matches WHERE 707 IN (home_team_id,away_team_id)").fetchone()[0], 3)

    def test_cup_replay_cannot_rely_on_a_decision_whose_target_changed(self):
        self.x("UPDATE core.matches SET away_team_id=475 WHERE id=2250")
        self.as_role("vega_collect")
        with self.assertRaises(SourceError), self.db.transaction():
            cups.save(self.db, "open-cups", "copa-del-rey-archive", "2024/2025", historical.copa_body(), historical.NOW)
        self.assertEqual(self.x("SELECT away_team_id FROM core.matches WHERE id=2250").fetchone()[0], 475)

    def test_reviewed_cup_proof_cannot_be_used_on_another_score(self):
        changed = historical.copa_body()
        self.assertEqual(changed["matches"][0]["team1"], "UD Barbastro")
        changed["matches"][0]["score"] = {"ft": [1, 4]}
        self.as_role("vega_collect")
        with self.assertRaises(SourceError), self.db.transaction():
            cups.save(self.db, "open-cups", "copa-del-rey-archive", "2024/2025", changed, historical.NOW)

    def test_reviewed_cup_proof_cannot_be_used_on_another_opponent(self):
        self.as_role("vega_collect")
        self.x("""UPDATE core.provider_ids SET entity_id=875 WHERE entity_type='team' AND provider='openfootball'
                  AND provider_key='name:UD Barbastro'""")
        with self.assertRaises(SourceError), self.db.transaction():
            cups.save(self.db, "open-cups", "copa-del-rey-archive", "2024/2025", historical.copa_body(), historical.NOW)
        self.assertEqual(self.x("SELECT home_team_id,away_team_id,home_score,away_score FROM core.matches WHERE id=2250").fetchone(),
                         (1759, 740, 0, 4))

    def test_cup_replay_keeps_opta_ownership_and_the_finished_result(self):
        self.x("UPDATE core.matches SET source='opta' WHERE id=2276")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES('match','opta','6zjlje333nq08iqubmsjixr84',2276)""")
        before = self.x("SELECT xmin::text,to_jsonb(m) FROM core.matches m WHERE competition_season_id=300 ORDER BY id").fetchall()
        self.as_role("vega_collect")
        with self.assertRaises(SourceError), self.db.transaction():
            cups.save(self.db, "open-cups", "copa-del-rey-archive", "2024/2025", historical.copa_body(), historical.NOW)
        self.assertEqual(self.x("SELECT xmin::text,to_jsonb(m) FROM core.matches m WHERE competition_season_id=300 ORDER BY id").fetchall(), before)


if __name__ == "__main__":
    unittest.main()
