"""Reviewed FA Cup replays, from real original goals to the public archive."""
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
PREFIX = "engsoccerdata/facup/all/"
CLUBS = {8371: "Hereford Town", 5980: "Hereford United", 5939: "Woking", 8530: "Dagenham & Redbridge",
         978: "Oxford United", 5195: "Swansea City", 5112: "Nottingham Forest", 6188: "Aylesbury United"}
# Archive competition season, public day, raw side identities, score and round.
SHEETS = {
    519635: (1991, 2862, 101, "1992-01-04", 5939, 8371, 0, 0, "3"),
    519514: (1991, 2862, 109, "1992-01-14", 8371, 5939, 2, 1, "3"),
    631601: (2008, 3315, 21, "2008-11-08", 8371, 8530, 0, 0, "1"),
    631244: (2008, 3315, 44, "2008-11-18", 8530, 8371, 2, 1, "1"),
    524402: (1992, 2877, 104, "1993-01-12", 978, 5195, 2, 2, "3"),
    520077: (1991, 2862, 54, "1991-12-07", 6188, 5980, 2, 3, "2"),
    519355: (1991, 2862, 125, "1992-01-26", 5112, 5980, 2, 0, "4"),
}
GOALS = {
    519514: [(8371, "Jon Narbett", 0, 1, 0), (8371, "Simon Brain", 0, 2, 0),
             (5939, "Bradley Pratt", 0, 2, 1)],
    631244: [(8530, "Paul Benson", 17, 1, 0), (8530, "Solomon Taiwo", 33, 2, 0),
             (8371, "Kris Taylor", 34, 2, 1)],
    524402: [(978, "Jim Magilton", 0, 1, 0), (978, "Joey Beauchamp", 0, 2, 0),
             (5195, "John Cornforth", 0, 2, 1), (5195, "Andy Legg", 0, 2, 2)],
}


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveCupTies(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        with self.db.transaction():
            for sid, eid in [(1991, 2862), (1992, 2877), (2008, 3315)]:
                Store(self.db).season(f"{sid}/{sid+1}")
                self.x("INSERT INTO core.competitions(id,name) VALUES (%s,'FA Cup')", (eid,))
                self.x("""INSERT INTO core.competition_seasons
                    (id,competition_id,season_id,native_label,archive_key,archive_country,archive_name,archive_position)
                    VALUES(%s,%s,%s,%s,%s,'Angleterre','FA Cup',0)""",
                       (eid, eid, sid, f"{sid}/{sid+1}", PREFIX + str(sid)))
            for tid, name in CLUBS.items():
                label = {978: "Oxford United FC", 5195: "Swansea City AFC", 8530: "Dagenham & Redbridge FC"}.get(tid, name)
                self.x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (tid, label))
                self.alias(tid, archives.normalize(name))
            # The inactive Oxford Utd key is not selected by the normal archive
            # loader. This correction still needs it on its reviewed owner.
            for tid, provider, key, current in (
                (978, "pitchapi", "t_2Z7uep", True),
                (978, "openfootball", "name:Oxford United", True),
                (978, "open_matchday", "name:Oxford United", True),
                (978, "open_matchday", "name:Oxford Utd", False),
                (978, "vega", "archive:angleterre:oxford united fc", False),
                (978, "transfermarkt", "988", True),
                (978, "opta", "ahm0t06rup1bkd9z0mxl2lmph", True),
                (978, "fbref", "604617a2", True),
                (5195, "pitchapi", "t_2SNuEh", True),
                (5195, "openfootball", "name:Swansea City", True),
                (5195, "open_matchday", "name:Swansea City", True),
                (5195, "vega", "archive:angleterre:swansea city afc", False),
                (5195, "vega", "archive:europe:swansea city", False),
                (5195, "transfermarkt", "2288", True),
                (5195, "opta", "410jti6axb01yhvbc0axsp8li", True),
                (5195, "fbref", "fb10988f", True),
                (8530, "opta", "ce3g99hhljq78zcbpb0vatiyk", True),
                (8530, "fbref", "4db00b00", True),
            ):
                self.link(tid, provider, key, current)
            for mid, (sid, eid, index, day, h, a, fh, fa, round_name) in SHEETS.items():
                rid = self.x("""INSERT INTO core.rounds(competition_season_id,name) VALUES (%s,%s)
                              ON CONFLICT (competition_season_id,name) DO UPDATE SET name=EXCLUDED.name RETURNING id""",
                             (eid, round_name)).fetchone()[0]
                extra = (fh, fa) if mid in (519514, 524402) else (None, None)
                kicks = (4, 5) if mid == 524402 else (None, None)
                self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,archive_position,
                        round_id,match_date,home_team_id,away_team_id,home_team_name,away_team_name,home_score,away_score,
                        home_score_et,away_score_et,home_penalty_score,away_penalty_score,status,source)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'finished','engsoccerdata')""",
                       (mid, sid, eid, f"r:{PREFIX}{sid}:{index}", index, rid, day, h, a, CLUBS[h], CLUBS[a],
                        fh, fa, *extra, *kicks))
                for seq, (tid, who, minute, x, y) in enumerate(GOALS.get(mid, ())):
                    self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,player_name,
                       minute,source_minute,score_home,score_away) VALUES (%s,%s,%s,%s,'goal',%s,%s,%s,%s,%s)""",
                           (sid, mid, seq, tid, who, minute, str(minute), x, y))

    def alias(self, tid, label, active=True):
        self.link(tid, "vega", "archive:angleterre:" + label, active)

    def link(self, tid, provider, key, active):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('team',%s,%s,%s,%s)""", (provider, key, tid, active))
        self.x("""INSERT INTO ops.identity_baseline_keys VALUES('team',%s,%s,%s,%s,false,false)""",
               (provider, key, tid, active))
        if provider == "transfermarkt":
            self.x("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule)
                      VALUES ('team',%s,%s,%s,'reviewed')""", (provider, key, tid))

    def command(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-cup-ties", *args],
                                env=dict(os.environ, V2_DATABASE_URL=DSN+"?options="+options),
                                text=True, capture_output=True, timeout=30)
        self.assertNotIn(DSN, result.stdout+result.stderr)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[-700:])
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status)
        return report

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.team_side_corrections",
                              "ops.resource_versions", "core.provider_ids", "core.teams", "ops.identity_baseline_keys")]

    def _apply(self, token, **kw):
        return self.command("--at-most","5","--plan-sha256",token,**kw)

    def test_preview_applies_the_four_identity_fixes_and_two_splits_once(self):
        before = self.snapshot()
        preview = self.command("--dry-run")
        self.assertEqual((preview["matches"], preview["updated"], preview["held"], preview["absent"]), (5,0,{},0))
        token = preview["plan_sha256"]
        self.command(status="invalid_scope")
        self.command("--season","1992","--dry-run",status="invalid_scope")
        self.command("--dry-run","--dry-run",status="invalid_scope")
        self.command("--at-most","6","--plan-sha256",token,status="invalid_scope")
        self.command("--at-most","4","--plan-sha256",token,status="plan_changed")
        self._apply("0"*64,status="plan_changed")
        self.assertEqual(before, self.snapshot())
        self.x("""CREATE TEMP VIEW keep AS
            SELECT 'witness' k,xmin::text x,to_jsonb(m) v FROM core.matches m WHERE id IN (520077,519355)
            UNION ALL SELECT 'match',NULL,to_jsonb(m)-ARRAY['home_team_name','away_team_name','home_team_id',
                        'away_team_id','home_score_90','away_score_90','revision','updated_at'] FROM core.matches m
            UNION ALL SELECT 'untouched_goal',xmin::text,to_jsonb(e) FROM core.match_events e
                WHERE match_id=524402 OR match_id=631244 AND seq<2
            UNION ALL SELECT 'goal',NULL,to_jsonb(e)-ARRAY['minute','source_minute','team_id','seq',
                    'score_home','score_away','updated_at'] FROM core.match_events e""")
        self.x("CREATE TEMP TABLE saved AS TABLE keep")
        done = self._apply(token)
        self.assertEqual((done["updated"],done["targets_sha256"]), (5,preview["targets_sha256"]))
        self.assertFalse(self.x("(TABLE saved EXCEPT ALL TABLE keep) UNION ALL (TABLE keep EXCEPT ALL TABLE saved)").fetchall())
        self.assertEqual(before[4:], self.snapshot()[4:])
        self.assertEqual(self.x("""SELECT match_id,side,from_team,to_team,from_key,to_key
                    FROM core.team_side_corrections ORDER BY match_id""").fetchall(),
                         [(mid,side,8371,5980,'archive:angleterre:hereford town','archive:angleterre:hereford united')
                          for mid,side in [(519514,'home'),(519635,'away'),(631244,'away'),(631601,'home')]])
        self.assertEqual(self.x("""SELECT match_id,team1,team2,home_score_90,away_score_90,home_score_et,away_score_et,
                    home_penalty_score,away_penalty_score FROM api.archive_matches WHERE match_id NOT IN (520077,519355)
                    ORDER BY match_id""").fetchall(), [
            (519514,"Hereford United","Woking",1,1,2,1,None,None),
            (519635,"Woking","Hereford United",None,None,None,None,None,None),
            (524402,"Oxford United","Swansea City",2,2,2,2,4,5),
            (631244,"Dagenham & Redbridge","Hereford United",None,None,None,None,None,None),
            (631601,"Hereford United","Dagenham & Redbridge",None,None,None,None,None,None)])
        self.assertEqual(self.x("""SELECT seq,team_id,player_name,minute,source_minute,score_home,score_away
            FROM core.match_events WHERE match_id=519514 ORDER BY seq""").fetchall(),[
            (0,5980,"Jon Narbett",42,"42",1,0),(1,5939,"Bradley Pratt",82,"82",1,1),
            (2,5980,"Simon Brain",101,"101",2,1)])
        self.assertEqual(self.x("""SELECT seq,team_id,player_name,minute,score_home,score_away
            FROM core.match_events WHERE match_id=631244 ORDER BY seq""").fetchall(),[
            (0,8530,"Paul Benson",17,1,0),(1,8530,"Solomon Taiwo",33,2,0),(2,5980,"Kris Taylor",34,2,1)])
        self.assertEqual(self.x("SELECT team,minute FROM api.archive_goals WHERE match_id=519514 ORDER BY seq").fetchall(),
                         [("Hereford United","42"),("Woking","82"),("Hereford United","101")])
        self.assertEqual(self.x("""SELECT resource_id FROM ops.resource_versions WHERE resource_kind='archive_season'
                                  ORDER BY 1""").fetchall(),[(1991,),(1992,),(2008,)])
        after = self.snapshot()
        self._apply(token,status="plan_changed")
        replay = self.command("--dry-run")
        self.assertEqual((replay["known"], replay["matches"], replay["held"]), (5,0,{}))
        self.assertEqual(self._apply(replay["plan_sha256"])["updated"],0)
        self.assertEqual(after, self.snapshot())

    def test_reload_cannot_disable_the_review_or_create_a_replacement_club(self):
        self._apply(self.command("--dry-run")["plan_sha256"])
        before = self.snapshot()
        for mid in (519635,519514,631601,631244,524402):
            sid,eid,index,day,h,a,fh,fa,round_name = SHEETS[mid]
            edition = PREFIX + str(sid)
            matches = []
            for other,(year,_,pos,date,home,away,x,y,rnd) in SHEETS.items():
                if year != sid:
                    continue
                notes = ["après prolongation"] if other in (519514,524402) else []
                if other == 524402:
                    notes.append("tirs au but 4 – 5")
                goals = [dict(player=name, side="home" if team==home else "away", minute=str(clock),score=[u,v])
                         for team,name,clock,u,v in GOALS.get(other,())]
                matches.append(dict(key=f"r:{edition}:{pos}", competitionId=edition, country="Angleterre",
                                    date=date,round=rnd,team1=CLUBS[home],team2=CLUBS[away],score=[x,y],notes=notes,
                                    source={"et":[x,y] if notes else None,"p":[4,5] if other==524402 else None},
                                    goals=goals, held="control" if other in (520077,519355) else None))
            data = dict(competitions=[dict(id=edition,name="FA Cup",country="Angleterre")],matches=matches)
            for stale in (False, True):
                if stale:
                    target = next(item for item in matches if item["key"]==f"r:{edition}:{index}")
                    target["team1"] = "Unverified replacement"
                    target["goals"] = []
                with self.db.transaction():
                    self.x("SET LOCAL ROLE vega_collect")
                    result = archives._season(self.db, f"{sid}/{sid+1}", data, archives.provider_of, {}, {}, write=True)
                self.assertFalse(result["refused"],result)
                self.assertEqual(next(r["class"] for r in result["matches"] if r.get("id")==mid),"held")
                self.assertEqual(self.snapshot(),before)
        manifest=archives.code_manifest()
        self.assertIn("vega/panna/archive_cup_ties.py",manifest)
        self.assertIn("vega/sources/data/reviewed_archive_cup_ties.json",manifest)

    def test_drifted_witness_or_disputed_alias_blocks_even_an_approved_plan(self):
        token=self.command("--dry-run")["plan_sha256"]
        self.x("UPDATE core.matches SET away_team_id=5939 WHERE id=519355")
        before=self.snapshot()
        self._apply(token,status="plan_changed")
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.command("--dry-run")["matches"],1)
        self.x("""INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                  VALUES('team','vega','archive:angleterre:swansea city afc',999,'another_owner')""")
        self.assertEqual(self.command("--dry-run")["matches"],0)

    def test_changed_goal_and_modern_sheet_do_not_qualify(self):
        self.x("UPDATE core.match_events SET player_name='Someone else' WHERE match_id=524402 AND seq=3")
        self.x("INSERT INTO core.shots(season_id,match_id,shot_no,team_id) VALUES(2008,631601,1,8371)")
        before=self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"],0)
        self.assertEqual(before,self.snapshot())

    def test_redirected_or_unsealed_identity_and_same_day_competitor_are_held(self):
        self.x("UPDATE ops.identity_baseline_keys SET redirected=true WHERE entity_id=8371")
        self.x("DELETE FROM ops.identity_baseline_keys WHERE entity_id=978")
        self.assertEqual(self.command("--dry-run")["matches"],0)
        self.x("UPDATE ops.identity_baseline_keys SET redirected=false WHERE entity_id=8371")
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,match_date,home_team_id,away_team_id,
                  home_score,away_score,status,source,archive_key)
                  VALUES(672970,2008,3315,'2008-11-18',5980,8530,1,2,'finished','engsoccerdata','another')""")
        self.assertEqual(self.command("--dry-run")["matches"],0)

    def test_new_fixture_on_legacy_identity_and_old_modern_provider_key_block(self):
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,match_date,home_team_id,away_team_id,
                  home_score,away_score,status,source,archive_key)
                  VALUES(672970,2008,3315,'2008-11-19',8371,8530,1,2,'finished','engsoccerdata','another')""")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('match','opta','superseded',524402,false)""")
        self.assertEqual(self.command("--dry-run")["matches"],0)

    def test_wrong_kicks_and_unreviewed_goal_are_never_overwritten(self):
        self.x("UPDATE core.matches SET away_penalty_score=6 WHERE id=524402")
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute)
                  VALUES(1991,519635,0,5939,'goal',75)""")
        self.assertEqual(self.command("--dry-run")["matches"],0)

    def test_no_partial_identity_repair_when_another_fixture_changes(self):
        self.x("UPDATE core.match_events SET minute=12 WHERE match_id=631244 AND seq=0")
        preview=self.command("--dry-run")
        self.assertEqual(preview["matches"],1)
        self.assertEqual(self._apply(preview["plan_sha256"])["updated"],1)
        self.assertEqual(self.x("SELECT id FROM core.matches WHERE revision>1").fetchall(),[(524402,)])
        self.assertEqual(self.x("SELECT count(*) FROM core.team_side_corrections").fetchone()[0],0)

    def test_archive_writer_lock_and_post_write_drift_roll_back_every_sheet(self):
        token=self.command("--dry-run")["plan_sha256"]
        before=self.snapshot()
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtext('vega.archives.apply'))")
            self._apply(token,status="locked")
        # A non-FK change that occurs during the write must prevent publication.
        self.x("""CREATE FUNCTION pg_temp.drift() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (NEW.id,'events','opta');
                  RETURN NEW;
                END $$""")
        self.x("""CREATE TRIGGER drift AFTER UPDATE ON core.matches FOR EACH ROW
                  WHEN (NEW.id=631601) EXECUTE FUNCTION pg_temp.drift()""")
        self._apply(token,status="plan_changed")
        self.assertEqual(before,self.snapshot())
        self.assertFalse(self.x("SELECT 1 FROM ops.family_provenance WHERE match_id=631601").fetchall())

    def test_previously_corrected_sheet_is_not_rewritten_by_its_original_spelling(self):
        self.x("""UPDATE core.matches SET away_team_id=5980,away_team_name='Hereford United',
                  revision=2,archive_position=0 WHERE id=631244""")
        self.x("UPDATE core.match_events SET team_id=5980 WHERE match_id=631244 AND seq=2")
        self.x("""INSERT INTO core.team_side_corrections(match_id,season_id,side,from_team,to_team,from_key,to_key,
                  correction,proof_sha256) VALUES (631244,2008,'away',8371,5980,'archive:angleterre:hereford town',
                  'archive:angleterre:hereford united','previous-review',repeat('c',64))""")
        edition = PREFIX + "2008"
        data = dict(competitions=[dict(id=edition,name="FA Cup",country="Angleterre")],matches=[
            dict(key=f"r:{edition}:44",competitionId=edition,country="Angleterre",date="2008-11-18",
                 team1=CLUBS[8530],team2=CLUBS[8371],score=[2,1],round="1",
                 goals=[dict(player=n,minute=str(m),side="home" if tid==8530 else "away",score=[h,a])
                        for tid,n,m,h,a in GOALS[631244]]),
            dict(key=f"r:{edition}:21",competitionId=edition,country="Angleterre",date="2008-11-08",
                 team1=CLUBS[8371],team2=CLUBS[8530],score=[0,0],round="1",held="control")])
        before=self.snapshot()
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            result=archives._season(self.db,"2008/2009",data,archives.provider_of,{}, {},write=True)
        self.assertFalse(result["refused"],result)
        self.assertEqual(next(row["class"] for row in result["matches"] if row.get("id")==631244),"held")
        self.assertEqual(before,self.snapshot())

    def test_goal_enrichment_and_pending_key_review_are_never_bypassed(self):
        self.x("UPDATE core.match_events SET is_penalty=true WHERE match_id=519514 AND seq=0")
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES ('team','vega','archive:angleterre:oxford united','Oxford United',ARRAY[978],'pending')""")
        self.assertEqual(self.command("--dry-run")["matches"],0)

    def test_inactive_external_alias_and_secondary_provenance_must_still_agree(self):
        token = self.command("--dry-run")["plan_sha256"]
        self.x("""UPDATE core.provider_ids SET entity_id=5939 WHERE entity_type='team'
                  AND provider='open_matchday' AND provider_key='name:Oxford Utd' AND NOT is_current""")
        before = self.snapshot()
        self._apply(token, status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_absence_of_a_secondary_verified_owner_does_not_count_as_agreement(self):
        self.x("DELETE FROM ops.provider_links WHERE provider='transfermarkt' AND entity_id=5195")
        self.assertEqual(self.command("--dry-run")["matches"], 4)

    def test_witness_changed_late_rolls_back_even_an_otherwise_complete_postimage(self):
        token = self.command("--dry-run")["plan_sha256"]
        before = self.snapshot()
        self.x("""CREATE FUNCTION pg_temp.drift_witness() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  UPDATE core.matches SET away_score=1 WHERE id=519355;
                  RETURN NEW;
                END $$""")
        self.x("""CREATE TRIGGER drift_witness AFTER UPDATE ON core.matches FOR EACH ROW
                  WHEN (NEW.id=631601) EXECUTE FUNCTION pg_temp.drift_witness()""")
        self._apply(token, status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_oxford_fixture_held_in_either_orientation(self):
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,match_date,home_team_id,away_team_id,
                  home_score,away_score,status,source,archive_key)
                  VALUES(672970,1992,2877,'1993-01-12',5195,978,2,2,'finished','engsoccerdata','another')""")
        self.assertEqual(self.command("--dry-run")["matches"], 4)

    def test_conflicting_round_on_a_supporting_sheet_cannot_approve_the_four_transfers(self):
        self.x("""UPDATE core.matches SET round_id=(SELECT round_id FROM core.matches WHERE id=519514)
                  WHERE id=519355""")
        before = self.snapshot()
        dry = self.command("--dry-run")
        self.assertEqual((dry["matches"], dry["sides"]), (1, 0))
        self.assertEqual(before, self.snapshot())

    def test_new_modern_fact_on_a_supporting_sheet_rejects_the_approved_plan(self):
        token = self.command("--dry-run")["plan_sha256"]
        self.x("INSERT INTO core.shots(season_id,match_id,shot_no,team_id) VALUES(1991,520077,1,5980)")
        before = self.snapshot()
        self._apply(token, status="plan_changed")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.command("--dry-run")["matches"], 1)
