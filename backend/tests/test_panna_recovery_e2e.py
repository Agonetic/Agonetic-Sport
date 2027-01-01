"""PN-111..121. Real sync, CLI, Parquet verifier and PG18 checkpoints, with offline providers.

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
from contextlib import contextmanager, redirect_stdout, redirect_stderr
import io
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from template_base import fresh, is_disposable_local_dsn
from test_reep_bridge_e2e import _asset_entry, _build_reep_release_dir, _write_parquet
from vega.panna import __main__ as cli, catalog, reep, sync

DSN = os.getenv("VEGA_V2_PANNADATA_E2E_DSN")
FLAG = "--report-identity-separately"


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

    def lineups(self, rows, bios=None):
        from vega.panna import ingest
        games, teams, players, shirts = zip(*rows)
        path = _write_parquet(self.root, "lineups.parquet", {
            "match_id": games, "team_id": teams, "team_position": ["home" if team == "north" else "away" for team in teams],
            "player_id": players, "player_name": ["Alex First" if key == "first" else "Alice New" for key in players],
            "shirt_number": shirts, "is_starter": [True]*len(rows),
        })
        with patch.object(ingest, "BATCH_SIZE", 1):
            return ingest.load_lineups(self.db, path, bios or {}, set())

    def load(self, shirts):
        return self.lineups([("game","north","first",7)] + [("game","north","new",shirt) for shirt in shirts])

    def test_prelinked_player_disputes_keep_the_independent_lineup(self):
        sql = self.db.execute
        sql("RESET vega.native_identity_batch")
        first = sql("SELECT entity_id FROM core.provider_ids WHERE provider_key='first'").fetchone()[0]
        sql("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','opta','new',%s)",
            (self.player,))
        lineup = "SELECT xmin::text,* FROM core.lineup_players ORDER BY player_id"
        original = sql(lineup).fetchall()
        for bridge in (False, True):
            with self.subTest(bridge=bridge), self.db.transaction(force_rollback=True):
                if bridge:
                    sql("""INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                                release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                           VALUES ('player','opta','first',%s,'R_FIRST','2026-11-23.1',%s,'forward','tier0a',
                                   'transfermarkt','222','active')""", (first, "0"*64))
                sql("SET LOCAL vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
                self.assertEqual(self.lineups([("game","north","new",8), ("game","north","first",99)]), (2,0))
                self.assertEqual(sql(lineup).fetchall(), original)
                self.assertEqual(sql("SELECT provider_key,reason FROM ops.native_identity_candidates").fetchall(),
                                 [("first","contradictory_lineup")])
                self.assertEqual(sql("SELECT entity_id FROM core.provider_ids WHERE provider_key='first'").fetchone(), (first,))
                self.assertIsNone(sql("SELECT 1 FROM ops.family_provenance WHERE family='lineups' AND provider='opta'").fetchone())

    def test_first_appearance_cannot_override_a_bio_link_or_an_opposing_pitch_player(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_players_from_bios_chunked

        sql = self.db.execute
        sql("RESET vega.native_identity_batch")
        sql("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) SELECT 'team','opta','south',away_team_id FROM core.matches")
        sql("UPDATE core.players SET birth_date='1999-02-01' WHERE id=%s", (self.player,))
        bio = dict(player_id="new", player_name="Alice New", full_name="Alice New", dob=date(1999,2,1))
        for prelinked, team, shirt in ((True, "north", 99), (True, "south", 8), (False, "south", 8)):
            with self.subTest(prelinked=prelinked, team=team), self.db.transaction(force_rollback=True):
                if prelinked:
                    reconcile_players_from_bios_chunked(self.db, [bio], set())
                    self.assertEqual(sql("SELECT entity_id FROM core.provider_ids WHERE provider_key='new'").fetchone(), (self.player,))
                self.lineups([("game",team,"new",shirt)], {"new":bio})
                self.assertIsNone(sql("SELECT 1 FROM core.provider_ids WHERE provider_key='new' AND entity_id=%s",
                                      (self.player,)).fetchone())
                self.assertIsNone(sql("SELECT 1 FROM core.opta_lineup_details WHERE player_id=%s", (self.player,)).fetchone())

    def test_a_late_shirt_or_opposing_side_disputes_the_whole_claim(self):
        sql = self.db.execute
        sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
               SELECT 'team',src::core.provider,k,away_team_id FROM core.matches
               CROSS JOIN (VALUES ('opta','south'),('pitchapi','t_BBBBBB')) t(src,k)""")
        games = ["game"]
        for i in range(1,26):
            mid = sql("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,
                             status,source,home_score,away_score)
                         SELECT competition_season_id,season_id,match_date-%s,home_team_id,away_team_id,status,source,2,1
                         FROM core.matches WHERE id=%s RETURNING id""", (3*i,self.mid)).fetchone()[0]
            games.append(f"game{i}")
            sql("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                   VALUES ('match','opta',%s,%s), ('match','pitchapi',%s,%s)""", (games[-1],mid,f"m_TTTT{i:02}",mid))
            sql("INSERT INTO ops.family_state(match_id,family,status) VALUES (%s,'lineups','ok')", (mid,))
            sql("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,shirt_number)
                   SELECT season_id,%s,team_id,player_id,shirt_number FROM core.lineup_players WHERE match_id=%s AND player_id=%s""",
                (mid,self.mid,self.player))
        for n, team, shirt in ((26,"north",9), (6,"south",8)):
            with self.subTest(n=n), self.db.transaction(force_rollback=True):
                rows = [(game,"north","new",8) for game in games[:n-1]]
                self.lineups(rows + [(games[n-1],team,"new",shirt)])
                self.assertIsNone(sql("SELECT 1 FROM core.provider_ids WHERE provider_key='new'").fetchone())
                self.assertIsNone(sql("SELECT 1 FROM ops.native_identity_evidence").fetchone())
        self.assertEqual(self.lineups([(game,"north","new",8) for game in games]), (26,26))
        self.assertEqual(sql("SELECT observations FROM ops.native_identity_evidence").fetchall(), [(26,)])

    def test_conflicting_duplicates_abstain_in_both_orders(self):
        for shirts in ([8,9], [9,8], [8]*25+[9]):
            with self.subTest(shirts=shirts), self.db.transaction(force_rollback=True):
                self.load(shirts)
                self.assertIsNone(self.db.execute("SELECT entity_id FROM core.provider_ids WHERE provider_key='new'").fetchone())
                self.assertEqual(self.db.execute("SELECT count(*) FROM ops.native_identity_additions").fetchone()[0],0)
        self.db.execute("RESET vega.native_identity_batch")
        for shirts in ([8,9], [9,8]):
            with self.subTest(legacy=shirts), self.db.transaction(force_rollback=True):
                self.load(shirts)
                self.assertIsNone(self.db.execute("SELECT entity_id FROM core.provider_ids WHERE provider_key='new'").fetchone())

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

        def checking(conn, claims, *, bio_map):
            vetoes.append(conn.info.transaction_status)
            self.assertEqual(sql("SELECT count(*) FROM ops.native_identity_evidence").fetchone()[0], 0)
            return veto(conn, claims, bio_map=bio_map)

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


class ReepDownloadRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source, self.digest = _build_reep_release_dir(
            self.root / "source", entities=[("T", "team", "Test", None, None)],
            bridges=[("T", "opta", "team", "opta11111111111111111111", "team")],
        )
        self.requests = []

    def fetch(self, url, timeout):
        name = url.rsplit("/", 1)[-1]
        self.requests.append(name)
        return io.BytesIO((self.source / name).read_bytes())

    def prepare(self, scratch, *, fetch=None, min_free=1):
        return reep.verify_and_prepare_reep_dir(
            scratch_dir=scratch, expected_release_sha256=self.digest,
            fetcher=fetch or self.fetch, min_free_bytes=min_free,
        )

    def test_archived_reep_manifest_or_file_stops_immediately(self):
        from urllib.error import HTTPError

        with patch("time.sleep"):
            for missing, expected in (("release.json", 1), ("redirects.parquet", 2), (None, 6)):
                self.requests.clear()

                def fetch(url, timeout):
                    data = self.fetch(url, timeout)
                    if self.requests[-1] == missing:
                        raise HTTPError(url, 404, "archived", {}, None)
                    if missing is None and len(self.requests) == 1:
                        raise HTTPError(url, 504, "timeout", {}, None)
                    return data

                with self.subTest(missing=missing):
                    scratch = self.root / str(expected)
                    if missing:
                        with self.assertRaisesRegex(reep.ReepError, "404"):
                            self.prepare(scratch, fetch=fetch)
                    else:
                        self.assertTrue(self.prepare(scratch, fetch=fetch).verified_pin)
                    self.assertEqual(len(self.requests), expected)
                    self.assertEqual(list(scratch.rglob("*.part")), [])

    def test_optional_cli_index_failure_cleans_only_downloaded_files(self):
        for local in (True, False):
            with self.subTest(local=local):
                release = (reep.verify_and_prepare_reep_dir(reep_dir=self.source, expected_release_sha256=self.digest)
                           if local else self.prepare(self.root / "scratch"))
                with patch.object(cli.psycopg, "connect"), \
                     patch.object(cli, "verify_and_prepare_reep_dir", return_value=release), \
                     patch.object(cli, "build_reep_index", side_effect=ValueError("invalid index")), \
                     patch.object(cli, "repair_player_ownership", return_value={"status": "ok"}) as repair:
                    code = cli.main(["--mode", "repair-player-ownership", "--dry-run", "--with-reep",
                                     "--database-url", "postgresql://unused.invalid/test"])
                self.assertEqual(code, 0)
                self.assertIsNone(repair.call_args.kwargs["reep_index"])
                self.assertEqual(release.directory.exists(), local)

    def test_a_second_preparation_cannot_remove_a_pending_release(self):
        for use_default in (False, True):
            root = self.root / ("default" if use_default else "explicit")
            scratch = None if use_default else root

            def path(value):
                return root if value == "/tmp/panna-scratch" else Path(value)

            with self.subTest(default=use_default), patch.object(reep, "Path", side_effect=path):
                first = self.prepare(scratch)
                self.assertEqual(first.directory.parent, root)
                self.assertTrue(first.is_ephemeral)
                with self.assertRaises(reep.ReepDiskSpaceError):
                    self.prepare(scratch, min_free=10**30)
                self.assertEqual(list(root.iterdir()), [first.directory])
                second = self.prepare(scratch)
                self.assertNotEqual(first.directory, second.directory)
                shutil.rmtree(second.directory)
                self.assertEqual(first.files["bridges.parquet"].read_bytes(),
                                 (self.source / "bridges.parquet").read_bytes())

    def test_verified_scratch_files_are_reusable_but_not_ours_to_remove_or_replace(self):
        shared = self.root / "reep"
        shutil.copytree(self.source, shared)
        local = reep.verify_and_prepare_reep_dir(reep_dir=shared, expected_release_sha256=self.digest, fetcher=self.fetch)
        self.assertFalse(local.is_ephemeral)
        self.assertEqual(self.requests, [])
        stale = shared / "entities.parquet"
        stale.write_bytes(b"x" * stale.stat().st_size)
        remote = self.prepare(self.root)
        self.assertEqual(self.requests, ["release.json", stale.name])
        self.assertNotEqual(remote.directory, shared)
        self.assertNotEqual(stale.read_bytes(), remote.files[stale.name].read_bytes())
        (shared / "bridges.parquet").write_bytes(b"replaced")
        self.assertEqual(remote.files["bridges.parquet"].read_bytes(),
                         (self.source / "bridges.parquet").read_bytes())
        shutil.rmtree(remote.directory)
        self.assertTrue(stale.is_file())

    def test_premature_http_eof_retries_only_the_incomplete_response(self):
        from http.client import HTTPResponse

        for target in ("release.json", "bridges.parquet"):
            with self.subTest(target=target), patch("time.sleep"):
                self.requests.clear()

                def fetch(url, timeout):
                    body = self.fetch(url, timeout).read()
                    first = url.endswith(target) and self.requests.count(target) == 1

                    class Socket:
                        def makefile(self, mode):
                            header = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode()
                            return io.BytesIO(header + (body[:-1] if first else body))

                    response = HTTPResponse(Socket())
                    response.begin()
                    return response

                result = self.prepare(self.root / target, fetch=fetch)
                self.assertTrue(result.verified_pin)
                self.assertEqual(self.requests.count(target), 2)
                self.assertEqual(len(self.requests), 2 + len(reep.REEP_REQUIRED_FILES))
                self.assertEqual(list(result.directory.glob("*.part")), [])

    def test_cancelled_download_leaves_no_partial_files(self):
        def cancel(url, timeout):
            if url.endswith("bridges.parquet"):
                raise KeyboardInterrupt
            return self.fetch(url, timeout)

        scratch = self.root / "scratch"
        with self.assertRaises(KeyboardInterrupt):
            self.prepare(scratch, fetch=cancel)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_complete_but_wrong_content_stays_terminal(self):
        def fetch(url, timeout):
            result = self.fetch(url, timeout)
            if url.endswith("bridges.parquet"):
                result.write(b"BAD")
                result.seek(0)
            return result
        scratch = self.root / "scratch"
        with self.assertRaisesRegex(reep.ReepIntegrityError, "SHA-256 mismatch"):
            self.prepare(scratch, fetch=fetch)
        self.assertEqual(self.requests.count("bridges.parquet"), 1)
        self.assertEqual(list(scratch.iterdir()), [])


@unittest.skipUnless(DSN, "needs a disposable local PostgreSQL 18 database")
class CompetitionRecovery(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local disposable database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.db.execute("SET ROLE vega_collect")
        self.db.execute("INSERT INTO core.countries(code) VALUES ('ENG'),('JPN') ON CONFLICT DO NOTHING")

    def test_native_fixtures_respect_key_and_candidate_holds_without_hiding_uncontested_keys(self):
        from datetime import date
        from vega.panna import ingest
        from vega.panna.identity_guard import baseline_report, require_preserved

        x = self.db.execute
        x("""INSERT INTO core.competitions(id, name, country_code, kind) VALUES
             (91,'Premier League','ENG','league'),(92,'Unrelated','ENG','league'),
             (93,'Pending','ENG','league'),(94,'Ignored','ENG','league'),(95,'Free','ENG','league')""")
        x("INSERT INTO core.teams(id, name) VALUES (51,'North'),(52,'West')")
        x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES
             ('competition','pitchapi','l_AAAAAA',91),('competition','opta','Unrelated',92),
             ('competition','opta','Pending',93),('competition','opta','Ignored',94),
             ('team','opta','north',51),('team','opta','west',52)""")
        x("""INSERT INTO ops.identity_review(entity_type, provider, provider_key, provider_name,
                                              candidate_entity_ids, reason, status) VALUES
             ('competition','opta','other','Other',ARRAY[91,92],'COMPETITION_ALIAS','pending'),
             ('competition','opta','Pending','Pending',ARRAY[93],'COMPETITION_ALIAS','pending'),
             ('competition','opta','Ignored','Ignored',ARRAY[94,95],'COMPETITION_ALIAS','ignored')""")
        self.assertTrue(baseline_report(self.db, create=True)["ok"])
        require_preserved(self.db)
        codes = ["EPL", "Pending", "Ignored", "Unrelated", "Free"]
        n = len(codes)
        with tempfile.TemporaryDirectory() as root:
            path = _write_parquet(Path(root), "fixtures.parquet", {
                "match_id": [f"match_{code}" for code in codes], "competition": codes,
                "season": ["2025/2026"]*n, "match_status": ["Played"]*n,
                "match_date": [date(2025,9,i+1) for i in range(n)],
                "home_team_id": ["north"]*n, "away_team_id": ["west"]*n,
                "home_team": ["North"]*n, "away_team": ["West"]*n,
                "home_score": [2]*n, "away_score": [1]*n,
            })
            for attempt in range(2):
                ingest.load_fixtures(self.db, path, set(), set())
                with self.subTest(attempt=attempt):
                    self.assertEqual(x("""SELECT cs.competition_id FROM core.matches m JOIN core.competition_seasons cs
                                         ON cs.id=m.competition_season_id ORDER BY 1""").fetchall(), [(92,), (95,)])
                    self.assertEqual(x("SELECT count(*) FROM core.competitions").fetchone()[0], 5)
                    self.assertIsNone(x("SELECT 1 FROM core.provider_ids WHERE provider_key='EPL'").fetchone())
                    self.assertTrue(require_preserved(self.db)["ok"])

    def test_competition_import_keeps_exact_non_latin_evidence_and_respects_women_metadata(self):
        from vega.panna.reconcile import reconcile_competitions

        x = self.db.execute
        x("""INSERT INTO core.competitions(id, name, country_code, kind, is_women) VALUES
             (91,'東京大学','JPN','league',false),(92,'大阪工業','JPN','league',false),
             (93,'Premier League','ENG','league',true),(94,'Premier League','ENG','league',false)""")
        codes = {"大阪工業", "京都大学", "EPL"}
        linked = reconcile_competitions(self.db, codes, set())
        with self.subTest("exact spelling"):
            self.assertEqual(linked["大阪工業"], 92)
        with self.subTest("distinct name"):
            self.assertEqual(x("SELECT name FROM core.competitions WHERE id=%s", (linked["京都大学"],)).fetchone(),
                             ("京都大学",))
        with self.subTest("women flag"):
            self.assertEqual(linked["EPL"], 94)
        self.assertEqual(reconcile_competitions(self.db, codes, set()), linked)

    def test_new_competitions_keep_international_and_women_flags_on_retry(self):
        from vega.panna.reconcile import reconcile_competitions

        flags = {"EPL": (False, False, "men"), "WSL": (False, True, "women"),
                 "FA_Cup": (False, False, "men"), "UCL": (True, False, "men"),
                 "World_Cup": (True, False, "men")}
        for attempt in range(2):
            reconcile_competitions(self.db, set(flags), set())
            actual = {key: (international, women, gender) for key, international, women, gender in self.db.execute(
                """SELECT p.provider_key, c.is_international, c.is_women, c.gender
                   FROM core.provider_ids p JOIN core.competitions c ON c.id=p.entity_id
                   WHERE p.entity_type='competition' AND p.provider='opta'"""
            )}
            with self.subTest(attempt=attempt):
                self.assertEqual(actual, flags)

    @contextmanager
    def competing_claims(self, kind, owners):
        import psycopg
        execute = type(self.db).execute
        with psycopg.connect(DSN, autocommit=True) as operator:
            operator.execute("SET ROLE vega_collect")
            operator.execute("SET statement_timeout = '2s'")

            def interleave(conn, query, params=None, **kw):
                if conn is self.db and "INSERT INTO core.provider_ids" in str(query):
                    for key, owner in owners.items():
                        if key in params:
                            operator.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                                                VALUES (%s,'opta',%s,%s)""", (kind, key, owner))
                return execute(conn, query, params, **kw)

            with patch.object(type(self.db), "execute", interleave):
                yield

    def test_competition_losing_a_key_cannot_supply_fixtures_or_leave_an_orphan(self):
        from vega.panna.reconcile import reconcile_competitions

        x = self.db.execute
        x("INSERT INTO core.competitions(id, name) VALUES (91,'Premier League'), (92,'Owner'), (93,'Other owner')")
        owners = {"EPL": 92, "UCL": 93}
        with self.competing_claims("competition", owners):
            linked = reconcile_competitions(self.db, set(owners), set())
        self.assertEqual(linked, {})
        self.assertEqual(x("SELECT count(*) FROM core.competitions").fetchone()[0], 3)
        self.assertEqual(reconcile_competitions(self.db, set(owners), set()), owners)

    def test_lost_team_claim_rolls_back_only_the_unconfirmed_club(self):
        from vega.panna.reconcile import reconcile_teams

        x = self.db.execute
        x("INSERT INTO core.teams(id, name) VALUES (91,'Owner')")
        games = [dict(competition="EPL", match_date=None, home_score=None, away_score=None,
                      home_team_id="east", home_team="East Town", away_team_id="west", away_team="West City")]
        self.assertEqual(reconcile_teams(self.db, games, set(), dry_run=True)[1]["auto_created"], 2)
        with self.db.transaction(), self.competing_claims("team", {"west": 91}):
            linked, stats = reconcile_teams(self.db, games, set())
        self.assertEqual(set(linked), {"east"})
        self.assertEqual((stats["auto_created"], stats["ambiguous"]), (1, 1))
        self.assertEqual(dict(x("SELECT id,name FROM core.teams")), {91: "Owner", linked["east"]: "East Town"})
        retry, stats = reconcile_teams(self.db, games, set())
        self.assertEqual(retry, {**linked, "west": 91})
        self.assertEqual(stats["auto_created"], 0)

    def test_lost_fixture_claims_leave_no_orphans_or_cached_proposals(self):
        from vega.panna.reconcile import _resolve_referee, _resolve_venue

        x = self.db.execute
        x("INSERT INTO core.venues(id, name) VALUES (91,'Ground')")
        x("INSERT INTO core.referees(id, name) VALUES (92,'Official')")
        for kind, owner, resolve in (
            ("venue", 91, lambda cache: _resolve_venue(self.db, "key", "Stadium", 40, 7, cache)),
            ("referee", 92, lambda cache: _resolve_referee(self.db, "key", "Alex Smith", cache)),
        ):
            with self.subTest(kind=kind):
                cache = {}
                with self.competing_claims(kind, {"key": owner}):
                    self.assertIsNone(resolve(cache))
                self.assertEqual(cache, {})
                self.assertEqual(resolve(cache), owner)
        self.assertEqual(x("SELECT id,latitude,longitude FROM core.venues").fetchall(), [(91, None, None)])
        self.assertEqual(x("SELECT id FROM core.referees").fetchall(), [(92,)])

    def test_only_a_current_ground_with_compatible_evidence_gains_coordinates(self):
        from vega.panna.reconcile import _resolve_venue

        x = self.db.execute
        x("""INSERT INTO core.venues(id, name, latitude) VALUES
             (91,'Park',45.25), (92,'Park',NULL), (93,'Park',NULL), (94,'Vale',NULL)""")
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES
             ('venue','opta','north',91,true),('venue','opta','south',92,true),('venue','opta','old',93,false),
             ('venue','opta','west',94,true)""")
        cache = {"north": 91, "missing": 93, "west": 94}

        def locations():
            return x("SELECT latitude,longitude,xmin::text FROM core.venues ORDER BY id").fetchall()

        before = locations()
        for key, lat, lon in (("north", 44, 7), ("south", 41, None), ("south", 100, 5),
                              ("missing", 40, 6), ("old", 40, 7), ("west", 40, 7)):
            _resolve_venue(self.db, key, "Park", lat, lon, cache)
        self.assertEqual(locations(), before)
        self.assertEqual(_resolve_venue(self.db, "north", "PARK", 45.25, 7, cache), 91)
        self.assertEqual(_resolve_venue(self.db, "south", "Park", 41, 5, {}), 92)
        enriched = locations()
        self.assertEqual([row[:2] for row in enriched], [(45.25, 7), (41, 5), (None, None), (None, None)])
        self.assertEqual(_resolve_venue(self.db, "south", "Park", 41, 5, cache), 92)
        self.assertEqual(_resolve_venue(self.db, "north", "Park", 35, 8, cache), 91)
        self.assertEqual(locations(), enriched)

    def test_invalid_location_cannot_abort_a_new_ground_or_conflate_a_namesake(self):
        from vega.panna.reconcile import _resolve_venue

        x = self.db.execute
        x("INSERT INTO core.venues(name, latitude, longitude) VALUES ('Park', 52, 1)")
        self.assertIsNone(_resolve_venue(self.db, "other", "Park", 95, 1, {}))
        for key, lat, lon in (("Main", 95, 1), ("South", 14, -201)):
            with self.subTest(key=key):
                ident = _resolve_venue(self.db, key, key, lat, lon, {})
                self.assertEqual(x("SELECT latitude,longitude FROM core.venues WHERE id=%s", (ident,)).fetchone(),
                                 (None, None))
                self.assertEqual(_resolve_venue(self.db, key, key, 44, -3, {}), ident)
                self.assertEqual(x("SELECT latitude,longitude FROM core.venues WHERE id=%s", (ident,)).fetchone(),
                                 (44, -3))

    def test_reloaded_fixture_supplies_a_ground_location_once(self):
        from datetime import date
        from vega.panna.ingest import load_fixtures

        def reload(directory, **location):
            path = _write_parquet(directory, "fixtures.parquet", {
                "match_id": ["match"], "competition": ["EPL"], "season": ["2025/2026"],
                "match_date": [date(2025, 9, 1)], "match_status": ["Played"],
                "home_team_id": ["north"], "away_team_id": ["west"], "home_team": ["North"], "away_team": ["West"],
                "home_score": [2], "away_score": [1], "venue_id": ["park"], "venue_name": ["City Oval"], **location,
            })
            load_fixtures(self.db, path, set(), set())
            return self.db.execute("SELECT id,latitude,longitude,xmin::text FROM core.venues").fetchall()

        with tempfile.TemporaryDirectory() as root:
            initial, = reload(Path(root))
            self.assertEqual(initial[1:3], (None, None))
            coords = dict(venue_latitude=[41.0], venue_longitude=[7.0])
            located, = reload(Path(root), **coords)
            self.assertEqual(located[:3], (initial[0], 41.0, 7.0))
            self.assertEqual(reload(Path(root), **coords), [located])

    def test_competition_repair_rejects_empty_name_matches_and_cross_gender_merges(self):
        from vega.panna.reconcile import repair_duplicate_entities

        x = self.db.execute
        x("""INSERT INTO core.competitions(id, name, country_code, kind, gender) VALUES
             (91,'東京大学','JPN','league','men'),(92,'大阪工業','JPN','league','men'),
             (93,'Super League','ENG','league','women'),(94,'Super League','ENG','league','men'),
             (95,'Open League','ENG','league','men'),(96,'Open League','ENG','league','men'),
             (97,'Top Division','ENG','league','women'),(98,'Top Division','ENG','league','men')""")
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
             ('competition','opta','東京大学',91),('competition','pitchapi','l_AAAAAA',92),
             ('competition','opta','Super_League',93),('competition','pitchapi','l_BBBBBB',94),
             ('competition','opta','Open_League',95),('competition','pitchapi','l_CCCCCC',96),
             ('competition','pitchapi','l_DDDDDD',97),('competition','opta','Top_Division',98)""")
        report = repair_duplicate_entities(self.db, dry_run=True)
        self.assertEqual([(r["dup_cid"], r["canon_cid"]) for r in report["sample_competitions"]], [(95,96)])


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
                sync._set_state(self.db, asset, "ok", checkpoint=f"complete:reep={reep.REEP_RELEASE_STAMP}")

    def snapshot(self, *, no_opta=False, omit_opta=None):
        rows = [("P", "player", "person", "transfermarkt", "spieler"),
                ("T", "team", "team", "transfermarkt", "verein"),
                ("M", "match", "match", "understat", "match")]
        return _build_reep_release_dir(
            self.root / "release",
            entities=[(rid, et, rid, None, None) for rid, et, *_ in rows],
            bridges=[(rid, prov, namespace, str(i + 100), et)
                     for i, (rid, et, _, prov, namespace) in enumerate(rows)]
            + [(rid, "opta", ns, "opta" + rid.lower() + "1" * 20, et)
               for rid, et, ns, *_ in rows if not no_opta and et != omit_opta],
        )

    def native_catalog(self):
        from datetime import date
        from test_panna_incremental_sync_e2e import _build_catalog
        from vega.panna.identity_guard import baseline_report

        self.enterContext(patch.dict(os.environ, {"VEGA_REEP_ENABLED": "", "VEGA_REEP_DIR": ""}))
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
                return sync.run_sync(self.db, assets=list(assets.values()), native_identity=True, scheduled=True)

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
            result = sync.run_sync(self.db, assets=list(assets.values()), native_identity=True, scheduled=True)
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
                return sync.run_sync(self.db, assets=list(assets.values()), scheduled=True,
                                     recent_days=60, native_identity=True)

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

    def invoke(self, *args):
        buf = io.StringIO()
        with patch.object(sync, "discover_github_assets", return_value=self.assets), \
                redirect_stdout(buf), redirect_stderr(io.StringIO()):
            rc = cli.main(["--mode", "sync", "--with-reep", "--database-url", DSN,
                           "--scratch", str(self.root / "scratch"), "--reep-dir", str(self.root / "release"), *args])
        self.events = [json.loads(line) for line in buf.getvalue().splitlines() if line.startswith("{")]
        return rc, [r for r in self.events if r.get("event") == "scheduled_sync_complete"]

    def test_isolated_outage_and_asset_failure(self):
        self.assertEqual(self.invoke(), (1, []))  # strict operator contract
        rc, events = self.invoke(FLAG)
        self.assertEqual((rc, len(events)), (0, 1))
        self.assertEqual((events[0]["status"], events[0]["reep_status"], events[0]["errors"]),
                         ("degraded", "degraded", 0))
        self.assertEqual((events[0]["identity_source"], events[0]["identity_status"]), ("reep", "degraded"))
        self.assets[0]["sha256"] = "0" * 64
        rc, events = self.invoke(FLAG)
        self.assertEqual(rc, 1)
        self.assertFalse(any(e["errors"] == 0 for e in events))

    def test_unavailable_cached_player_file_blocks_lineup_completion(self):
        from datetime import date
        from test_panna_incremental_sync_e2e import _build_catalog

        sample = _build_catalog(
            self.root / "sample", include_missing_data=True, updated_attendance=46000, v2_values=False,
            dates_by_match={k: date(2025, 11, 25) for k in ("m_hist_loaded", "m_hist_missing", "m_hist_updated", "m_recent")},
            updated_at="2025-11-26T00:00:00Z",
        )
        lineup = next(a for a in sample if a["name"] == "opta_lineups.parquet")
        self.assets = [lineup if a["name"] == lineup["name"] else a for a in self.assets]
        players = next(a for a in self.assets if a["name"] == "opta_players.parquet")
        players["path"] = str(self.root / "missing.parquet")  # Checkpoint is still current.
        self.assertEqual(self.invoke(FLAG), (1, []))
        self.assertEqual(self.db.execute(
            "SELECT status FROM ops.panna_sync_state WHERE asset_name='opta_lineups.parquet'"
        ).fetchone(), ("error",))

    def test_no_false_completion_from_incomplete_or_manual_runs(self):
        for args in (["--only", "opta-latest"], ["--dry-run"], ["--force"], ["--no-reverse-tm"]):
            self.assertEqual(self.invoke(FLAG, *args), (1, []))
        self.db.execute("SELECT pg_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))")
        self.assertEqual(self.invoke(FLAG)[1], [])
        self.db.execute("SELECT pg_advisory_unlock_all()")
        for tag in ("opta-latest", "fbref-latest", "understat-latest"):
            asset = next(a for a in self.assets if a["release_tag"] == tag)
            self.assets.remove(asset)
            self.assertEqual(self.invoke(FLAG), (1, []))
            self.assets.append(asset)

    def test_incomplete_external_catalog_deferred_by_release_and_resumed(self):
        # Change one real file per release. Each successful loader should advance just its own checkpoint.
        changed = {"opta_players.parquet": "player_id", "metadata.parquet": "fbref_id",
                   "understat_metadata.parquet": "understat_id"}
        for asset in self.assets:
            if asset["name"] in changed:
                path = _write_parquet(self.root, asset["name"], {changed[asset["name"]]: ["new-id"]})
                asset.update(_asset_entry(asset["release_tag"], path))
        complete = self.assets

        def loaded():
            return {name for name, in self.db.execute(
                "SELECT asset_name FROM ops.panna_sync_state WHERE status='ok' AND rows_processed=1"
            )}

        for missing, expected in (
            ({"opta_fixtures.parquet"}, set()),
            ({"passing.parquet", "understat_roster.parquet"}, {"opta_players.parquet"}),
            ({"passing.parquet"}, {"opta_players.parquet", "understat_metadata.parquet"}),
        ):
            self.assets = [a for a in complete if a["name"] not in missing]
            self.assertEqual(self.invoke(FLAG), (1, []))
            self.assertEqual(loaded(), expected, missing)
            summary = self.events[-1]
            self.assertEqual((summary["status"], summary["errors"]), ("partial", len(missing)))

        self.assets = complete
        rc, markers = self.invoke(FLAG)
        self.assertEqual((rc, len(markers)), (0, 1))
        self.assertEqual(loaded(), set(changed))
        self.assertEqual([r["asset"] for r in self.events if r.get("event") == "asset_done"], ["metadata.parquet"])

    def test_scheduled_recovery_from_legacy_outage(self):
        path, digest = self.snapshot()
        for asset in self.assets:
            if asset["name"] in ("opta_fixtures.parquet", "metadata.parquet", "opta_events.parquet"):
                sync._set_state(self.db, asset, "ok", checkpoint="complete")
        files = reep.verify_and_prepare_reep_dir(reep_dir=path, expected_release_sha256=digest)
        with patch.object(sync, "verify_and_prepare_reep_dir", return_value=files), \
                patch.object(sync, "load_fixtures", return_value=(1, 0, {})) as fixtures, \
                patch.object(sync, "load_fbref_asset", return_value=(1, 0)) as fbref, \
                patch.object(sync, "load_events", side_effect=AssertionError("unexpected event replay")):
            for _ in range(2):
                rc, events = self.invoke(FLAG)
                self.assertEqual(rc, 0)
                self.assertEqual([e["reep_status"] for e in events], ["ok"])
            self.assertEqual((fixtures.call_count, fbref.call_count), (1, 1))

    def test_zero_opta_rejected_before_attribution(self):
        path, digest = self.snapshot(no_opta=True)
        result = sync.run_sync(self.db, assets=self.assets, reep_dir=path, reep_expected_sha256=digest)
        self.assertEqual(result["status"], "degraded")
        self.assertIn("opta", result["reep_error"].lower())
        self.assertIsNone(self.db.execute("SELECT 1 FROM core.source_revisions WHERE source='reep'").fetchone())

    def test_recovery_requires_all_three_scopes_and_reverse_stage(self):
        for omitted, fail_reverse, expected in [("team", False, "degraded"), ("player", False, "degraded"),
                                               ("match", False, "degraded"), (None, True, "degraded"),
                                               (None, False, "ok")]:
            path, digest = self.snapshot(omit_opta=omitted)
            files = reep.verify_and_prepare_reep_dir(reep_dir=path, expected_release_sha256=digest)
            with patch.object(sync, "verify_and_prepare_reep_dir", return_value=files), \
                    patch.object(sync, "stage_reverse_transfermarkt_reads",
                                 side_effect=RuntimeError("test reverse failure") if fail_reverse else None,
                                 return_value={}):
                rc, events = self.invoke(FLAG)
            self.assertEqual(rc, 0)
            self.assertEqual([e["reep_status"] for e in events], [expected])

    def test_operator_bridge_requires_player_and_team_links_only(self):
        for omitted in ("player", "team", "match"):
            path, digest = self.snapshot(omit_opta=omitted)
            files = reep.verify_and_prepare_reep_dir(reep_dir=path, expected_release_sha256=digest)
            output = io.StringIO()
            with patch.object(cli, "verify_and_prepare_reep_dir", return_value=files), \
                    redirect_stdout(output), redirect_stderr(io.StringIO()):
                rc = cli.main(["--mode", "reep-bridge", "--database-url", DSN, "--reep-dir", str(path)])
            result = json.loads(output.getvalue())
            attributed = self.db.execute("SELECT 1 FROM core.source_revisions WHERE source='reep'").fetchone()
            if omitted == "match":
                self.assertEqual((rc, result["status"]), (0, "ok"), result)
                self.assertIsNotNone(attributed)
            else:
                self.assertEqual((rc, result["status"]), (1, "degraded"), result)
                self.assertIn(f"missing_opta_coverage:{omitted}", result["error"])
                self.assertIsNone(attributed)

    def test_deferred_reconciliation_sees_settled_history_without_rewriting_facts(self):
        from datetime import date, timedelta
        from test_panna_incremental_sync_e2e import _build_catalog
        from vega.panna import ingest

        self.db.execute("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        historical = {k: date.today() - timedelta(days=200 + i) for i, k in enumerate(
            ("m_hist_loaded", "m_hist_missing", "m_hist_updated", "m_recent"))}
        sample = _build_catalog(self.root / "sample", include_missing_data=True, updated_attendance=46000,
                                v2_values=False, dates_by_match=historical, updated_at="2025-11-26T00:00:00Z")
        assets = {a["name"]: a for a in self.assets}
        assets.update({a["name"]: a for a in sample})

        def run(path, digest):
            return sync.run_sync(self.db, assets=list(assets.values()), scheduled=True, recent_days=60,
                                 reep_dir=path, reep_expected_sha256=digest, reep_reverse_tm=True)

        def versions():
            return [self.db.execute(f"SELECT match_id,xmin::text FROM core.{tbl} ORDER BY 1,2").fetchall()
                    for tbl in ("opta_lineup_details", "player_match_stats")]

        self.assertEqual(run(self.root / "missing", "0" * 64)["status"], "degraded")
        self.db.execute("UPDATE core.matches SET updated_at = now() - interval '1 day'")
        before = versions()
        self.assertEqual([len(rows) for rows in before], [4, 4])
        path, digest = self.snapshot()
        with patch.object(ingest, "_reconcile_players_two_pass", wraps=ingest._reconcile_players_two_pass) as reconcile:
            self.assertEqual(run(path, digest)["status"], "ok")
            self.assertEqual([set(call.args[2]) for call in reconcile.call_args_list], [set(historical)] * 2)
            self.assertEqual(versions(), before)
            self.assertEqual(run(path, digest)["assets_processed"], 0)
            self.assertEqual(reconcile.call_count, 2)

    def test_deferred_replay_exactly_once(self):
        missing = self.root / "not-found"
        fx = _asset_entry("opta-latest", _write_parquet(self.root, "opta_lineups.parquet", {"stub": [42]}))
        other = _asset_entry("opta-latest", _write_parquet(self.root, "opta_events.parquet", {"stub": [42]}))
        def run(path, digest):
            return sync.run_sync(self.db, assets=[fx, other], reep_dir=path, reep_expected_sha256=digest)
        with patch.object(sync, "load_lineups", return_value=(1, 1)) as lineups, \
                patch.object(sync, "load_events", return_value=(1, 1)) as events:
            self.assertEqual(run(missing, "0" * 64)["assets_processed"], 2)
            self.assertEqual(run(missing, "0" * 64)["assets_processed"], 0)
            path, digest = self.snapshot()
            self.assertEqual(run(path, digest)["assets_processed"], 1)
            self.assertEqual(run(path, digest)["assets_processed"], 0)
            self.assertEqual((lineups.call_count, events.call_count), (2, 1))
            self.assertIsNotNone(lineups.call_args.kwargs["reep_index"])
