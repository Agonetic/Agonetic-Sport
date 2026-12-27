"""PN-111..121. Real sync, Parquet files and PG18 checkpoints, with offline providers.

Native failure modes: an invalid prerequisite must not let downstream loaders
claim identities or checkpoint facts against an old roster. Correct bytes must
resume the untouched work. A new competition alias must neither demote a
current key nor abort unrelated fixtures. Legacy alias imports still work.
An ignored opponent key or competing club must invalidate a schedule claim.
A changed pending file must still evaluate settled appearances for identity,
without rewriting their facts or creating uncorroborated players.
Conflicting copies of one shirt in separate Parquet batches must never
promote a player. A partial Opta lineup must leave independent evidence
available for retry. A complete, corrected file may resolve the claim.
Independent head-to-head results can corroborate an Opta-owned schedule
only with two distinct rivals and a PitchAPI name. Held fixtures cannot vote.
Two direct results cannot use an arbitrary display name, an Opta-only alias,
a missing or retired match key, or one of two conflicting scores or sides.
Identical duplicates are harmless, and rejected claims remain retryable.
The full-file native player comparison must leave PostgreSQL idle outside
a transaction. A write retry must roll back all earlier claims and see a
new veto without re-running inference. A caller-owned transaction stays open.
"""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from template_base import fresh, is_disposable_local_dsn
from test_reep_bridge_e2e import _asset_entry, _write_parquet
from vega.panna import catalog, sync

DSN = os.getenv("VEGA_V2_PANNADATA_E2E_DSN")


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL 18 Panna database")
class NativeLineupRecovery(unittest.TestCase):
    def setUp(self):
        from test_panna_native_identity_e2e import NativeRoster
        NativeRoster.setUp(self)
        self.mid, _ = NativeRoster.seed(self)
        sql = self.db.execute
        team = sql("SELECT home_team_id FROM core.matches WHERE id=%s", (self.mid,)).fetchone()[0]
        self.player = sql("INSERT INTO core.players(name) VALUES ('Alice New') RETURNING id").fetchone()[0]
        sql("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
               SELECT 'player',id,name,lower(name),'source_spelling','pitchapi'
               FROM core.players WHERE id=%s""", (self.player,))
        sql("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi','p_BBBBBB',%s)",
            (self.player,))
        sql("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,shirt_number) VALUES (%s,%s,%s,%s,8)",
            (self.year,self.mid,team,self.player))
        sql("SET vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")

    def load(self, shirts):
        from vega.panna import ingest
        n = len(shirts) + 1
        path = _write_parquet(self.root, "lineups.parquet", {
            "match_id": ["game"]*n, "team_id": ["north"]*n, "team_position": ["home"]*n,
            "player_id": ["first"]+["new"]*len(shirts), "player_name": ["Alex First"]+["Alice New"]*len(shirts),
            "shirt_number": [7]+shirts, "is_starter": [True]*n,
        })
        with patch.object(ingest, "BATCH_SIZE", 1):
            return ingest.load_lineups(self.db, path, {}, set())

    def test_conflicting_duplicates_abstain_in_both_orders(self):
        for shirts in ([8,9], [9,8], [8]*25+[9]):
            with self.subTest(shirts=shirts), self.db.transaction(force_rollback=True):
                self.load(shirts)
                self.assertIsNone(self.db.execute("SELECT entity_id FROM core.provider_ids WHERE provider_key='new'").fetchone())
                self.assertEqual(self.db.execute("SELECT count(*) FROM ops.native_identity_additions").fetchone()[0],0)

    def test_partial_file_preserves_independent_lineup_for_late_claim(self):
        sql = self.db.execute
        before = sql("SELECT xmin::text,* FROM core.lineup_players ORDER BY player_id").fetchall()
        self.assertEqual(self.load([None]), (2,0))
        self.assertEqual(sql("SELECT xmin::text,* FROM core.lineup_players ORDER BY player_id").fetchall(), before)
        self.assertIsNone(sql("SELECT 1 FROM ops.family_provenance WHERE family='lineups' AND provider='opta'").fetchone())
        self.assertEqual(self.load([8]), (2,2))
        self.assertEqual(sql("SELECT entity_id FROM core.provider_ids WHERE provider_key='new'").fetchall(), [(self.player,)])
        self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_additions").fetchone()[0],1)

    def test_native_inference_outside_transaction_final_claim_and_holds_retry_together(self):
        import psycopg
        from psycopg.pq import TransactionStatus
        from vega.panna import native_identity, reconcile

        sql = self.db.execute
        sql("SET ROLE vega_collect")
        observed, vetoes, writes = [], [], []
        timeouts = "SELECT current_setting('idle_in_transaction_session_timeout'), current_setting('statement_timeout')"
        original = sql(timeouts).fetchone()
        compare = reconcile._native_compatible_spellings
        veto = native_identity.roster_vetoes
        hold = native_identity.hold_candidates

        def comparing(*args):
            observed.append(self.db.info.transaction_status)
            return compare(*args)

        def checking(conn, claims):
            vetoes.append(conn.info.transaction_status)
            self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone()[0], 0)
            return veto(conn, claims)

        def writing(conn, kind, candidates):
            writes.append(conn.info.transaction_status)
            hold(conn, kind, candidates)
            if len(writes) == 1:
                self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone()[0], 1)
                # The owner's independent key enters review after inference.
                # The final ownership check must run again on retry.
                with psycopg.connect(DSN, autocommit=True) as other:
                    other.execute("""INSERT INTO ops.identity_review
                          (entity_type,provider,provider_key,provider_name,reason,status)
                          VALUES ('player','pitchapi','p_BBBBBB','N','AMBIGUOUS','ignored')""")
                raise psycopg.errors.SerializationFailure("retry native writes")

        with patch.object(reconcile, "_native_compatible_spellings", comparing), \
                patch.object(native_identity, "roster_vetoes", checking), \
                patch.object(native_identity, "hold_candidates", writing):
            self.assertEqual(self.load([8]), (2,0))
        self.assertEqual(observed, [TransactionStatus.IDLE])
        self.assertEqual(vetoes, [TransactionStatus.INTRANS]*2)
        self.assertEqual(writes, vetoes)
        self.assertEqual(self.db.info.transaction_status, TransactionStatus.IDLE)
        self.assertEqual(sql(timeouts).fetchone(), original)
        self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone(), (0,))
        self.assertIsNone(sql("SELECT 1 FROM core.provider_ids WHERE provider_key='new'").fetchone())
        self.assertEqual(sql("SELECT reason FROM ops.native_identity_candidates WHERE provider_key='new'").fetchone(),
                         ("unconfirmed_lineup",))

    def test_caller_owned_transaction_keeps_control_of_native_claims(self):
        from psycopg.pq import TransactionStatus

        sql = self.db.execute
        with self.db.transaction(force_rollback=True):
            self.assertEqual(self.load([8]), (2,2))
            self.assertEqual(self.db.info.transaction_status, TransactionStatus.INTRANS)
            self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone(), (1,))
        self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone(), (0,))
        self.assertIsNone(sql("SELECT 1 FROM core.provider_ids WHERE provider_key='new'").fetchone())


@unittest.skipUnless(DSN, "needs a disposable local PostgreSQL 18 database")
class NightlyRecovery(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_pannadata_e2e",), prefixes=("vega_v2_reep_",)):
            raise RuntimeError("local disposable database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.assets = []
        for tag, names in (("opta-latest", catalog.OPTA_CORE_ASSETS), ("fbref-latest", catalog.FBREF_ASSETS),
                           ("understat-latest", catalog.UNDERSTAT_ASSETS)):
            for name in names:
                asset = _asset_entry(tag, _write_parquet(self.root, name, {"test": [1]}))
                self.assets.append(asset)
                sync._set_state(self.db, asset, "ok", checkpoint="complete:reep=legacy")

    def native_catalog(self):
        from datetime import date
        from test_panna_incremental_sync_e2e import _build_catalog
        from vega.panna.identity_guard import baseline_report

        sql = self.db.execute
        sql("SET ROLE vega_collect")
        sql("INSERT INTO core.countries(code) VALUES ('FRA'),('KSA') ON CONFLICT DO NOTHING")
        for kind, key, name in (("team", "opta_t_psg", "Paris Saint-Germain"),
                                ("team", "opta_t_ol", "Olympique Lyonnais"),
                                ("player", "opta_p_1", "Ousmane Dembele")):
            entity = sql(f"INSERT INTO core.{kind}s(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0]
            sql("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES (%s,'opta',%s,%s)",
                (kind, key, entity))
        cid = sql("""INSERT INTO core.competitions(name,country_code,kind)
                     VALUES ('Saudi Pro League','KSA','league') RETURNING id""").fetchone()[0]
        sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
               VALUES ('competition','opta','Saudi_Pro_League',%s)""", (cid,))
        self.assertTrue(baseline_report(self.db, create=True)["ok"])
        assets = {a["name"]: a for a in self.assets}
        sample = _build_catalog(
            self.root / "sample", include_missing_data=True, updated_attendance=46000, v2_values=False,
            dates_by_match={k: date(2025, 11, 25 + i) for i, k in enumerate(
                ("m_hist_loaded", "m_hist_missing", "m_hist_updated", "m_recent"))},
            updated_at="2025-11-28T00:00:00Z",
        )
        assets.update({a["name"]: a for a in sample})
        squad = _write_parquet(self.root, "squads.parquet", {
            "team_id": ["opta_t_psg"], "league": ["Ligue_1"], "player_id": ["opta_p_1"], "season": ["2025-2026"],
        })
        assets[squad.name] = _asset_entry("opta-latest", squad)
        return assets

    def test_native_prerequisite_failure_keeps_downstream_assets_retryable(self):
        assets = self.native_catalog()
        sql = self.db.execute
        # A previous successful snapshot is not authority for the incoming release.
        with redirect_stdout(io.StringIO()):
            prior = sync.run_sync(self.db, assets=list(assets.values()), native_identity=True, replay_squads=True)
        self.assertEqual(prior["errors"], 0)
        assets["squads.parquet"]["updated_at"] = "2026-11-29T14:20:00Z"

        def versions():
            return dict(sql("SELECT asset_name,xmin::text FROM ops.panna_sync_state"))

        def run():
            with redirect_stdout(io.StringIO()):
                return sync.run_sync(self.db, assets=list(assets.values()), native_identity=True)

        ordered = sorted(assets.values(), key=catalog.asset_sort_key)
        empty = _asset_entry("opta-latest", _write_parquet(self.root, "opta_players.parquet", {"player_id": []}))
        for i, asset in enumerate(ordered[:4]):
            with self.subTest(asset=asset["name"]):
                before = versions()
                # Even digest-valid player bytes must contain usable identities.
                invalid = empty if asset["name"] == empty["name"] else {"sha256": "0" * 64}
                with patch.dict(asset, invalid):
                    result = run()
                self.assertEqual((result["status"], result["errors"]), ("partial", 1), result)
                after = versions()
                self.assertEqual(sql("SELECT status FROM ops.panna_sync_state WHERE asset_name=%s",
                                     (asset["name"],)).fetchone(), ("error",))
                for later in ordered[i + 1:]:
                    name = later["name"]
                    self.assertEqual(after.get(name), before.get(name), name)
                self.assertEqual(sql("SELECT count(*) FROM core.opta_lineup_details").fetchone()[0], 0)
        recovered = run()
        self.assertEqual(recovered["errors"], 0, recovered)
        self.assertEqual(sql("SELECT count(*) FROM core.opta_lineup_details").fetchone()[0], 4)
        self.assertEqual(sql("SELECT count(*) FROM core.player_match_stats").fetchone()[0], 4)
        self.assertEqual(run()["assets_processed"], 0)

    def test_native_fixture_alias_held_without_rolling_back_other_editions(self):
        import pyarrow.parquet as pq
        from vega.panna.reconcile import reconcile_competitions

        assets = self.native_catalog()
        sql = self.db.execute
        fixture = assets["opta_fixtures.parquet"]
        rows = pq.read_table(fixture["path"]).to_pydict()
        rows["competition"][0] = "Saudi_League"
        fixture.update(_asset_entry("opta-latest", _write_parquet(self.root, fixture["name"], rows)))
        query = """SELECT provider_key,entity_id,is_current,xmin::text FROM core.provider_ids
                   WHERE entity_type='competition' AND provider='opta' AND provider_key LIKE 'Saudi%'"""
        original = sql(query).fetchall()
        with redirect_stdout(io.StringIO()):
            result = sync.run_sync(self.db, assets=list(assets.values()), native_identity=True)
        self.assertEqual(result["errors"], 0, result)
        self.assertEqual(original, sql(query).fetchall())
        self.assertEqual(sql("SELECT count(*) FROM core.matches").fetchone()[0], 3)
        self.assertEqual(sql("""SELECT count(*) FROM ops.native_identity_conflicts
                                WHERE entity_type='competition' AND provider_key='Saudi_League'""").fetchone()[0], 1)
        # Legacy imports still record historical, non-current aliases.
        legacy = reconcile_competitions(self.db, {"Saudi_League"}, set())
        self.assertEqual(legacy["Saudi_League"], original[0][1])
        self.assertEqual({key: current for key, _, current, _ in sql(query)},
                         {"Saudi_League": False, "Saudi_Pro_League": True})

    def test_historical_result_wakes_waiting_clubs_only_once(self):
        # A fresh historical result can arrive while Opta's digest is unchanged.
        # Duplicate copies or a changed ordering must not pay for another pass.
        from datetime import date
        import sys
        from types import SimpleNamespace

        rows = []
        asset = {"updated_at":"2025-11-29T00:00:00Z"}
        spellings = {}
        def historical_schedule(conn, end, **kwargs):
            if kwargs.get("spellings") is not None:
                kwargs["spellings"].update(spellings)
            return rows
        history = SimpleNamespace(historical_schedule=historical_schedule)
        with patch.dict(sys.modules, {"vega.panna.native_schedule":history}):
            def stamp():
                return sync._native_evidence_checkpoint(self.db, "opta_fixtures", asset)
            before = stamp()
            rows.extend([(date(2025,9,10),1,2,0,1), (date(2025,9,11),1,3,1,1)])
            after = stamp()
            self.assertNotEqual(before, after)
            rows.extend(reversed(rows[:]))
            self.assertEqual(stamp(), after)
            # A spelling that was missing at first can disambiguate a
            # calendar without changing its outcomes or the Opta release.
            spellings[1] = {"North Town", "North"}
            named = stamp()
            self.assertNotEqual(named, after)
            spellings[1] = {"North", "North Town"}
            self.assertEqual(stamp(), named)

    def test_native_schedule_requires_trusted_opponent_and_no_competing_key(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_teams
        from vega.store import Store

        Store(self.db).season("2025/2026")
        sql = self.db.execute
        home, away, west = [row[0] for row in sql(
            "INSERT INTO core.teams(name) VALUES ('North Town'),('South Town'),('West Town') RETURNING id")]
        cid = sql("INSERT INTO core.competitions(name) VALUES ('Premier League') RETURNING id").fetchone()[0]
        eid = sql("INSERT INTO core.competition_seasons(competition_id,season_id) VALUES (%s,2025) RETURNING id",
                  (cid,)).fetchone()[0]
        sql("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,
                   status,source,home_score,away_score) VALUES
                   (%s,2025,'2025-11-25',%s,%s,'finished','pitchapi',2,1),
                   (%s,2025,'2025-11-26',%s,%s,'finished','pitchapi',2,1),
                   (%s,2025,'2025-11-27',%s,%s,'finished','pitchapi',2,1)""",
            (eid, home, away, eid, west, away, eid, home, away))
        sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
               ('team','opta','north',%s),('team','pitchapi','t_AAAAAA',%s),('team','pitchapi','t_BBBBBB',%s),
               ('team','opta','west',%s),('team','pitchapi','t_CCCCCC',%s)""",
            (home, home, away, west, west))
        sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
               SELECT 'match','pitchapi','m_ZZZZ'||to_char(match_date,'DD'),id FROM core.matches""")
        fixture = dict(competition="EPL", match_date=date(2025, 11, 25), home_team_id="north",
                       away_team_id="south", home_team="North Town", away_team="South Town", home_score=2, away_score=1)
        second = dict(fixture, match_date=date(2025, 11, 26), home_team_id="west", home_team="West Town")
        for case in ("ignored", "reep", "retired", "competing", "nameless", "same_opponent", "bad_score", "clean",
                     "display_only", "opta_only", "missing_key", "retired_key", "held_opta_fixture",
                     "direct_score_conflict", "direct_side_conflict", "direct_duplicate", "direct_spelling",
                     "held_fixture", "history", "history_one_rival", "history_unverified_name",
                     "history_competitor", "history_score_conflict", "history_side_conflict",
                     "history_calendar_spelling", "history_calendar_ambiguous"):
            with self.subTest(case=case), self.db.transaction(force_rollback=True):
                fixtures = [fixture, second]
                if not case.startswith("history") and case != "display_only":
                    sql("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                           VALUES ('team',%s,'South Town','south town','official',%s)""",
                        (away, "opta" if case == "opta_only" else "pitchapi"))
                if case in ("direct_spelling","opta_only"):
                    sql("UPDATE core.teams SET name='Different Display' WHERE id=%s", (away,))
                if case == "missing_key":
                    sql("DELETE FROM core.provider_ids WHERE provider_key='m_ZZZZ25'")
                if case == "retired_key":
                    sql("UPDATE core.provider_ids SET is_current=false WHERE provider_key='m_ZZZZ25'")
                if case in ("direct_score_conflict","direct_side_conflict","direct_duplicate"):
                    h,a = (away,home) if case == "direct_side_conflict" else (home,away)
                    extra = sql("""INSERT INTO core.matches(competition_season_id,season_id,match_date,
                                home_team_id,away_team_id,status,source,home_score,away_score)
                                VALUES (%s,2025,'2025-11-25',%s,%s,'finished','pitchapi',2,%s) RETURNING id""",
                                (eid,h,a,0 if case == "direct_score_conflict" else 1)).fetchone()[0]
                    sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                           VALUES ('match','pitchapi','m_DUPL25',%s)""", (extra,))
                if case == "same_opponent":
                    fixtures[1] = dict(fixture, match_date=date(2025, 11, 27))
                if case == "bad_score":
                    fixtures[1] = dict(second, away_score=0)
                if case == "ignored":
                    sql("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                           VALUES ('team','pitchapi','t_AAAAAA','North Town','AMBIGUOUS','ignored')""")
                if case == "reep":
                    sql("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule)
                           VALUES ('team','opta','north',%s,'reep_bridge')""", (home,))
                if case == "retired":
                    sql("UPDATE core.provider_ids SET is_current=false WHERE provider_key='north'")
                if case == "competing":
                    fixtures.append(dict(fixture, away_team_id="another", away_score=None))
                if case in ("nameless","history_competitor"):
                    # A second key with the exact fixture remains a rival even
                    # if the provider omitted its name in this release.
                    fixtures.append(dict(fixture, away_team_id="another", away_team=None))
                if case == "held_fixture":
                    sql("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                           VALUES ('match','pitchapi','m_ZZZZ25','Held','AMBIGUOUS','ignored')""")
                if case == "held_opta_fixture":
                    sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                           SELECT 'match','opta','ignored_match',id FROM core.matches WHERE match_date='2025-11-25';
                           INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                           VALUES ('match','opta','ignored_match','Held','AMBIGUOUS','ignored')""")
                if case.startswith("history"):
                    if case == "history_score_conflict":
                        sql("UPDATE core.matches SET away_score=0 WHERE match_date='2025-11-25'")
                    elif case == "history_side_conflict":
                        sql("""UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id
                               WHERE match_date='2025-11-25'""")
                    else:
                        sql("UPDATE core.matches SET source='opta'")
                    if case.startswith("history_calendar"):
                        # The canonical name can have been overwritten. A raw
                        # calendar spelling still requires a unique claimant.
                        sql("UPDATE core.teams SET name='Other Name' WHERE id=%s", (away,))
                        alternate = sql("INSERT INTO core.teams(name) VALUES ('Other Side') RETURNING id").fetchone()[0]
                        sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                               VALUES ('team','pitchapi','t_DDDDDD',%s)""",(alternate,))
                    elif case != "history_unverified_name":
                        sql("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                               VALUES ('team',%s,'South Town','south town','official','pitchapi')""", (away,))
                    meetings = [(fixture['match_date'],home,away,2,1)]*2
                    if case != "history_one_rival":
                        meetings.append((second['match_date'],west,away,2,1))
                    def historical_schedule(conn, end, **kwargs):
                        if case.startswith("history_calendar") and kwargs.get("spellings") is not None:
                            kwargs["spellings"][away] = {"South Town"}
                            if case == "history_calendar_ambiguous":
                                kwargs["spellings"][alternate] = {"South Town"}
                        return meetings
                    mocked = patch("vega.panna.native_schedule.historical_schedule", side_effect=historical_schedule)
                    mocked.start()
                    self.addCleanup(mocked.stop)
                sql("SET LOCAL ROLE vega_collect")
                sql("SET LOCAL vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
                mapped, _ = reconcile_teams(self.db, fixtures, set())
                accepted = case in ("clean","history","history_calendar_spelling","direct_spelling","direct_duplicate")
                self.assertEqual(mapped.get("south"), away if accepted else None)
                self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone()[0],
                                 int(accepted))
                if case.startswith("history"):
                    mocked.stop()

    def test_native_changed_pending_files_recover_identities_without_replacing_history(self):
        import pyarrow.parquet as pq

        assets = self.native_catalog()
        sql = self.db.execute

        def run():
            with redirect_stdout(io.StringIO()):
                return sync.run_sync(self.db, assets=list(assets.values()), recent_days=60, native_identity=True)

        def versions():
            return [sql(f"SELECT xmin::text,* FROM core.{table} ORDER BY 2,3").fetchall()
                    for table in ("players", "provider_ids", "lineup_players", "opta_lineup_details", "player_match_stats")]

        self.assertEqual(run()["errors"], 0)
        sql("UPDATE core.matches SET updated_at=now()-interval '1 day'")
        before = versions()
        self.assertEqual([len(rows) for rows in before[-3:]], [4, 4, 4])
        for name, player in (("opta_lineups.parquet", "pending-lineup"), ("opta_player_stats.parquet", "pending-stat")):
            sql("UPDATE ops.panna_sync_state SET checkpoint='complete:identity_pending' WHERE asset_name=%s", (name,))
            asset = assets[name]
            rows = pq.read_table(asset["path"]).to_pydict()
            rows["player_id"][0] = player
            asset.update(_asset_entry("opta-latest", _write_parquet(self.root, name, rows)))
        recovered = run()
        self.assertEqual((recovered["errors"], recovered["assets_processed"]), (0, 2), recovered)
        self.assertEqual(versions(), before)
        self.assertEqual(sql("""SELECT provider_key,reason FROM ops.native_identity_candidates
                                WHERE entity_type='player' ORDER BY 1""").fetchall(),
                         [("pending-lineup", "unconfirmed_lineup"), ("pending-stat", "unconfirmed_lineup")])
        self.assertEqual(run()["assets_processed"], 0)
