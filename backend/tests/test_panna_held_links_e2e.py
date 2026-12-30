"""A hold refuses new links and takes nothing back from the matches, on PostgreSQL 18 (backend/vega/panna/FAILURE_MODES.md
section 28). The results and the new matches of a club held back: section 27, test_panna_native_sync_e2e.

Written before the code. The nightly import gives no new link to a club or a player on hold: contested at any source, or
named as a candidate for a key nobody knows. From 21 December 2026 it also forgot their accepted link when it wrote the
matches again, sixty days back. On the 28th the site still had 3 goals in 100 without a scorer since 22 October (none in
1,210 the week-end before) and team totals short of the shots of those players.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55517/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_held_links_e2e
"""

from datetime import date, timedelta
import hashlib
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_panna_halves_e2e import A, H, TODAY, OptaFilesCase, pa, write  # noqa: E402
from test_panna_shoot_outs_e2e import kicks  # noqa: E402
from test_panna_unchanged_files_e2e import FILES, TABLES  # noqa: E402

BATCH = "27897dd9-bfcd-4fe9-9aa4-a956e19041c8"  # the nightly import runs under a batch (identity_guard.require_preserved)
FILES = {**FILES, "aggregates": [("m1", H, "h1", 3.0), ("m1", A, "a1", 1.0)]}
TABLES = (*TABLES, "opta_shot_aggregates")
FIGURES = "ops.opta_goal_figures"
FACTS = (*(f"core.{t}" for t in TABLES), FIGURES)
FIRST = date(2026, 10, 22)  # sixty days before the first night that left them out
CLUB, OTHER, SCORER, BOOKED = ("team", H), ("team", A), ("player", "h1"), ("player", "a1")


class HeldLinksTest(OptaFilesCase):
    def base(self, *held, how="link", days=10):
        """A new base with the match « m1 », and these clubs and players on hold."""
        OptaFilesCase.setUp(self)
        self.m1 = self.match("m1", days=days)
        for who in held:
            self.hold(*who, how)

    def hold(self, kind, key, how="link"):
        entity = {"team": self.team, "player": self.player}[kind][key]
        run = self.db.execute
        run("RESET vega.native_identity_batch")  # the import may not write these tables
        review = """INSERT INTO ops.identity_review(entity_type, provider, provider_key, provider_name, reason, status, candidate_entity_ids)
                    VALUES (%s, 'opta', %s, 'N', 'AMBIGUOUS_NAME', %s, %s)"""
        if how in ("link", "sealed"):  # its link with another source is contested
            run("""INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at)
                   VALUES (%s, 'transfermarkt', %s, %s, 'club_name_birth', now())""", (kind, f"tm_{key}", entity))
            if how == "sealed":  # and settled since, after the day the registry was sealed
                from vega.panna.identity_guard import baseline_report
                self.assertTrue(baseline_report(self.db, create=True)["ok"])
                run("DELETE FROM ops.provider_links WHERE provider_key = %s", (f"tm_{key}",))
        elif how == "namesake":  # a key nobody knows may be his
            run(review, (kind, f"new_{key}", "pending", [entity]))
        elif how == "refused":  # a proposal about its own key was refused: the accepted link stays (docs/IDENTITY_CLI.md)
            run(review, (kind, key, "ignored", []))
        elif how == "wrong":  # its own Opta key is quarantined
            run("""INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at)
                   VALUES (%s, 'opta', %s, %s, 'club_name_birth', now())""", (kind, key, entity))
        elif how == "contradicted":  # the line-ups deny it
            run("""INSERT INTO ops.native_identity_candidates(entity_type, provider_key, candidate_ids, reason)
                   VALUES (%s, %s, %s, 'contradictory_lineup')""", (kind, key, [entity]))
        else:
            raise ValueError(how)

    def night(self, batch=BATCH, **files):
        self.db.execute("SELECT set_config('vega.native_identity_batch', %s, false)", (batch,))
        return self.sync(**{k: v for k, v in {**FILES, **files}.items() if v is not None})

    def facts(self, mid):
        return {t: sorted(str(r[0]) for r in self.db.execute(
            f"SELECT to_jsonb(t) - 'updated_at' - 'revision' - 'created_at' FROM {t} t WHERE {'id' if t == 'core.matches' else 'match_id'} = %s", (mid,)))
            for t in FACTS}

    def assert_facts(self, mid, facts):
        got = self.facts(mid)
        for table in FACTS:
            self.assertEqual(got[table], facts[table], table)

    def versions(self, mid):
        """The physical version of the rows; the expected goals have an UPDATE of their own on player_match_stats."""
        return {t: sorted(self.db.execute(
            f"SELECT xmin::text, ctid::text FROM core.{t} WHERE {'id' if t == 'matches' else 'match_id'} = %s", (mid,)).fetchall())
            for t in TABLES if t != "player_match_stats"}

    def links(self):
        return self.db.execute("""SELECT (SELECT count(*) FROM core.players), (SELECT count(*) FROM core.teams), (SELECT count(*) FROM core.matches),
            (SELECT array_agg((entity_type, provider, provider_key, entity_id, is_current)::text ORDER BY 1) FROM core.provider_ids),
            (SELECT array_agg(provider_key ORDER BY 1) FROM ops.native_identity_candidates)""").fetchone()

    def goals(self, mid):
        teams, players = ({v: k for k, v in d.items()} for d in (self.team, self.player))
        return [(teams.get(t), players.get(p)) for t, p in self.db.execute(
            "SELECT team_id, player_id FROM core.match_events WHERE match_id = %s AND event_type = 'goal' ORDER BY seq", (mid,))]

    def test_a_match_says_the_same_whoever_is_on_hold(self):
        """PN-203: every table of the match, whatever the reason of the hold, for the clubs and the players."""
        self.base()
        self.night()
        free = self.facts(self.m1)
        self.assertEqual(self.goals(self.m1), [(H, "h1"), (A, "a2")])
        for held in ((CLUB,), (CLUB, OTHER), (SCORER,), (CLUB, SCORER, BOOKED)):
            for how in ("link", "namesake", "refused", "sealed"):
                if how == "sealed" and len(held) > 1:
                    continue  # the registry is sealed once
                with self.subTest(held=held, how=how):
                    self.base(*held, how=how)
                    self.night()
                    self.assert_facts(self.m1, free)

    def test_who_is_put_on_hold_later_loses_nothing(self):
        """PN-204: the night of 21 December 2026 wrote sixty days of matches again without them."""
        self.base()
        self.night()
        self.night()
        versions, facts = self.versions(self.m1), self.facts(self.m1)
        for who in (CLUB, SCORER):
            self.hold(*who)
        self.night()
        self.assert_facts(self.m1, facts)
        self.assertEqual(self.versions(self.m1), versions)

    def test_a_link_found_wrong_still_names_nobody(self):
        """PN-205: a quarantined Opta key, or one its line-ups deny, keeps out of the facts (PN-61)."""
        for held, how, goals in ((CLUB, "wrong", [(None, "h1"), (A, "a2")]), (SCORER, "wrong", [(H, None), (A, "a2")]),
                                 (SCORER, "contradicted", [(H, None), (A, "a2")])):
            with self.subTest(held=held, how=how):
                self.base(held, how=how)
                self.night()
                self.assertEqual(self.goals(self.m1), goals)

    def test_a_link_an_operator_took_back_names_nobody(self):
        """PN-205: a batch retired by hand, or a wrong key removed, even if the key has come back since (docs/IDENTITY_CLI.md)."""
        for (kind, key), removed, goals in ((SCORER, False, [(H, None), (A, "a2")]), (SCORER, True, [(H, None), (A, "a2")]), (CLUB, True, [(None, "h1"), (A, "a2")])):
            with self.subTest(kind=kind, removed=removed):
                self.base()
                run = self.db.execute
                gone = "DELETE FROM core.provider_ids WHERE entity_type = %s AND provider = 'opta' AND provider_key = %s"
                entity = {"team": self.team, "player": self.player}[kind][key]
                if removed:
                    with self.db.transaction():
                        run("SELECT set_config('vega.identity_correction', 'operator', true)")
                        run(gone, (kind, key))
                    self.key(kind, key, entity)
                else:
                    run(gone, (kind, key))
                    run("SELECT set_config('vega.native_identity_batch', %s, false)", (BATCH,))
                    self.key(kind, key, entity)
                    run("RESET vega.native_identity_batch")
                    self.assertEqual(run("SELECT ops.retire_native_batch(%s)", (BATCH,)).fetchone()[0], 1)
                self.night()
                self.assertEqual(self.goals(self.m1), goals)

    def unconfirmed(self, club, shirt):
        """h1's link comes from Reep and no line-up has confirmed it. In this match the other source gives h1 this club and this
        number; the file of the line-ups says at home, with the number 5."""
        run = self.db.execute
        self.key("player", "pitch_h1", self.player["h1"], provider="pitchapi")
        run("INSERT INTO core.lineups(season_id, match_id, team_id, side, confirmed) VALUES (2026, %s, %s, %s, true)",
            (self.m1, self.team[club], "home" if club == H else "away"))
        run("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (2026, %s, %s, %s, true, %s)",
            (self.m1, self.team[club], self.player["h1"], shirt))
        run("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s, 'lineups', 'pitchapi')", (self.m1,))
        run("""INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id, release_stamp, release_sha256,
                                          direction, anchor_tier, anchor_provider, anchor_key)
               VALUES ('player', 'opta', 'h1', %s, 'r1', 's', repeat('0', 64), 'forward', 'tier0a', 'pitchapi', 'pitch_h1')""", (self.player["h1"],))

    def test_the_lineups_deny_a_link_on_hold_too(self):
        """PN-205: an unconfirmed link is compared with the line-ups of the other source before it names anybody. PN-206: that
        line-up stays while somebody of the match is on hold."""
        for held in ((), (SCORER,), (CLUB,), (SCORER, CLUB)):
            for club, shirt, name in ((H, 30, None), (A, 5, None), (H, 5, "h1")):
                with self.subTest(held=held, club=club, shirt=shirt):
                    self.base(*held)
                    self.unconfirmed(club, shirt)
                    self.night()
                    self.assertEqual(self.goals(self.m1), [(H, name), (A, "a2")])
                    if name:
                        self.assertEqual(self.db.execute("SELECT count(*) FROM core.lineup_players WHERE match_id = %s", (self.m1,)).fetchone()[0], 1 if held else 4)

    def test_a_former_candidate_on_hold_keeps_the_figures_of_the_match(self):
        """PN-204: a key once proposed, then accepted. Nothing of it waits any more."""
        self.base()
        self.night()
        self.night()
        facts = self.facts(self.m1)
        self.hold(*SCORER)
        self.db.execute("""INSERT INTO ops.native_identity_candidates(entity_type, provider_key, candidate_ids, reason)
                           VALUES ('player', 'h1', %s, 'lineup')""", ([self.player["h1"]],))
        self.db.execute("DELETE FROM core.player_match_stats WHERE match_id = %s AND player_id <> %s", (self.m1, self.player["h1"]))
        self.db.execute("UPDATE ops.family_provenance SET provider = 'pitchapi' WHERE match_id = %s AND family = 'player_stats'", (self.m1,))
        self.db.execute("INSERT INTO ops.family_state(match_id, family, status) VALUES (%s, 'player_stats', 'ok')", (self.m1,))
        self.night()
        self.assertEqual(self.facts(self.m1)["core.player_match_stats"], facts["core.player_match_stats"])

    def test_a_hold_still_gives_no_new_link(self):
        """PN-206: nobody new is proposed from the rows of a club on hold. Who is linked or created: test_panna_native_identity_e2e."""
        self.base(CLUB, SCORER)
        before = self.links()
        self.night(lineups=[*FILES["lineups"], ("m1", H, "h9", True, 3, 90)], figures=[*FILES["figures"], ("m1", H, "h9", 0, 0)])
        self.assertEqual(self.links(), before)

    def test_a_lineup_from_another_source_waits_for_the_hold(self):
        """PN-206: it is the evidence that settles the hold. The rest of the match is written."""
        lineup = "SELECT player_id, shirt_number, to_jsonb(p) - 'updated_at' FROM core.lineup_players p WHERE match_id = %s"
        for held, how, players in (((), "link", 4), ((CLUB,), "link", 1), *(((SCORER,), how, 1) for how in ("link", "namesake", "refused", "sealed"))):
            with self.subTest(held=held, how=how):
                self.base(*held, how=how)
                self.key("player", "pitch_h1", self.player["h1"], provider="pitchapi")
                self.db.execute("INSERT INTO core.lineups(season_id, match_id, team_id, side, confirmed) VALUES (2026, %s, %s, 'home', true)", (self.m1, self.team[H]))
                self.db.execute("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                                   VALUES (2026, %s, %s, %s, true, 30)""", (self.m1, self.team[H], self.player["h1"]))
                before = self.db.execute(lineup, (self.m1,)).fetchall()
                self.night()
                after = self.db.execute(lineup, (self.m1,)).fetchall()
                self.assertEqual(len(after), players)
                if held:
                    self.assertEqual(after, before)
                self.assertEqual(self.goals(self.m1), [(H, "h1"), (A, "a2")])

    def figures(self, *players, **options):
        """The figures of these (club, player, minutes, touches, (passes, accurate ones, shots)) of « m1 », as a night reads them."""
        from vega.panna.ingest import load_player_stats

        text, num = pa.string(), pa.float64()
        made = ("totalPass", "accuratePass", "totalScoringAtt")
        path = write(self.dir / "figures.parquet", [
            {"match_id": "m1", "team_id": team, "player_id": player, "player_name": player, "position": "Defender", "minsPlayed": minutes,
             "touches": touches, "competition": "Ligue_1", "season": "2026-2027", **dict(zip(made, figures))}
            for team, player, minutes, touches, figures in players
        ], [("match_id", text), ("team_id", text), ("player_id", text), ("player_name", text), ("position", text), ("minsPlayed", num),
            ("touches", num), ("competition", text), ("season", text), *((c, num) for c in made)])
        self.db.execute("SELECT set_config('vega.native_identity_batch', %s, false)", (BATCH,))
        load_player_stats(self.db, path, {}, set(), **options)

    def totals(self):
        return self.db.execute("""SELECT team_id, passes, accurate_passes, accurate_passes_pct, total_shots
                                  FROM core.team_match_stats WHERE match_id = %s ORDER BY team_id""", (self.m1,)).fetchall()

    def test_the_total_of_a_side_counts_the_player_nobody_knows(self):
        """PN-207: a newcomer waits for a link, the team's figures do not."""
        self.base()
        self.figures((H, "h1", 90.0, 40.0, (30, 20, 2)), (H, "nobody", 90.0, 40.0, (50, 45, 3)), (H, "bench", None, None, (7, 7, 7)), (A, "a1", 90.0, 40.0, (10, 9, 1)))
        self.assertEqual(self.totals(), [(self.team[H], 80, 65, 81.25, 5), (self.team[A], 10, 9, 90.0, 1)])
        self.assertEqual({p for p, in self.db.execute("SELECT player_id FROM core.player_match_stats WHERE match_id = %s", (self.m1,))},
                         {self.player["h1"], self.player["a1"]})

    def test_a_player_listed_twice_counts_once(self):
        """PN-207: known or not, by the last row where they played, as in the player's own figures."""
        whole, less, bench = (90.0, 40.0, (50, 45, 3)), (10.0, 4.0, (10, 9, 1)), (None, None, (7, 7, 7))
        for player in ("nobody", "h2"):
            for rows in ((whole, whole), (less, whole), (whole, bench)):
                with self.subTest(player, rows=rows):
                    self.base()
                    self.figures((H, "h1", 90.0, 40.0, (30, 20, 2)), *((H, player, *row) for row in rows), (A, "a1", 90.0, 40.0, (10, 9, 1)))
                    self.assertEqual(self.totals()[0], (self.team[H], 80, 65, 81.25, 5))

    def test_a_match_whose_players_nobody_knows(self):
        """PN-207: its sides have their figures. The expected goals are those of its shots, and the next night writes nothing."""
        self.base()
        self.figures((H, "new1", 90.0, 40.0, (50, 45, 3)), (A, "new2", 90.0, 40.0, (10, 9, 1)))
        self.assertEqual(self.totals(), [(self.team[H], 50, 45, 90.0, 3), (self.team[A], 10, 9, 90.0, 1)])
        self.base()
        xg = "SELECT xg, xmin::text FROM core.team_match_stats WHERE match_id = %s ORDER BY team_id"
        nights = []
        for _ in range(3):
            self.night(xmetrics=[("m1", H, "new1", 0.9, 0.1), ("m1", A, "new2", 0.8, 0.1)])
            nights.append(self.db.execute(xg, (self.m1,)).fetchall())
        shots = self.db.execute("SELECT sum(xg) FROM core.shots WHERE match_id = %s GROUP BY team_id ORDER BY team_id", (self.m1,)).fetchall()
        self.assertEqual([round(x, 5) for x, _ in nights[1]], [round(x, 5) for x, in shots])
        self.assertEqual(nights[2], nights[1])

    def test_the_expected_goals_of_a_side_count_the_player_nobody_knows(self):
        """PN-207: listed first, last or twice."""
        known, nobody = FILES["xmetrics"], ("m1", H, "nobody", 0.5, 0.1)
        for rows in ([nobody, *known], [*known, nobody], [nobody, *known, nobody]):
            with self.subTest(rows=len(rows), first=rows[0]):
                self.base()
                self.night(xmetrics=rows)
                self.assertAlmostEqual(self.db.execute(
                    "SELECT xg FROM core.team_match_stats WHERE match_id = %s AND team_id = %s", (self.m1, self.team[H])).fetchone()[0], 0.623456789, places=6)

    def test_a_club_on_hold_is_named_in_its_own_matches(self):
        """PN-208: where the key's match is played by two others, its goals, its figures and its line-up are nobody's."""
        self.base(CLUB)
        third = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('ot_c', 'FRA') RETURNING id").fetchone()[0]
        self.db.execute("UPDATE core.matches SET home_team_id = %s WHERE id = %s", (third, self.m1))
        self.night()
        for table in FACTS:
            if table != "core.matches":
                self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table} t WHERE match_id = %s AND to_jsonb(t) ->> 'team_id' = %s",
                                                 (self.m1, str(self.team[H]))).fetchone()[0], 0, table)
        self.assertEqual(self.goals(self.m1), [(None, "h1"), (A, "a2")])

    def test_a_club_absorbed_by_another_keeps_its_matches(self):
        """PN-208: a match may still name the club that its own was merged into."""
        self.base(CLUB)
        self.night()
        facts = self.facts(self.m1)
        old = self.db.execute("INSERT INTO core.teams(name, country_code, merged_into) VALUES ('ot_h (old)', 'FRA', %s) RETURNING id", (self.team[H],)).fetchone()[0]
        self.db.execute("UPDATE core.matches SET home_team_id = %s WHERE id = %s", (old, self.m1))
        self.night()
        got = self.facts(self.m1)
        for table in ("core.match_events", "core.shots", "core.match_actions"):
            self.assertEqual(got[table], facts[table], table)

    def test_a_key_whose_record_was_absorbed_names_the_one_that_stays(self):
        """PN-203: free or on hold, for a club and a player."""
        for held in ((), (CLUB, SCORER)):
            with self.subTest(held=held):
                self.base(*held)
                run = self.db.execute
                club, player = (run(f"INSERT INTO core.{t}(name, country_code) VALUES ('who stays', 'FRA') RETURNING id").fetchone()[0] for t in ("teams", "players"))
                run("UPDATE core.matches SET home_team_id = %s WHERE id = %s", (club, self.m1))
                run("UPDATE core.teams SET merged_into = %s WHERE id = %s", (club, self.team[H]))
                run("UPDATE core.players SET merged_into = %s WHERE id = %s", (player, self.player["h1"]))
                self.night()
                self.assertEqual(run("SELECT team_id, player_id FROM core.match_events WHERE match_id = %s AND event_type = 'goal' ORDER BY seq", (self.m1,)).fetchone(), (club, player))

    def dated(self, days=60, **files):
        """A night with the digests GitHub gives: a file that has not changed is left out. Returns how many were. `days`: how far
        back it looks."""
        from vega.panna import sync

        run = sync.run_sync
        sha = lambda path: "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()  # noqa: E731
        with mock.patch.object(sync, "run_sync", lambda conn, assets, **how: run(conn, assets=[{**a, "sha256": sha(a["path"])} for a in assets], **{**how, "recent_days": days})):
            return self.night(**files)["assets_skipped"]

    def before(self, **files):
        """A night of the version before: no row names who is on hold, and the files say "complete"."""
        from vega.panna import ingest

        links = ingest._opta_links
        with mock.patch.object(ingest, "_opta_links", lambda conn, kind: (links(conn, kind)[0], {})):
            self.night(**files)
        self.db.execute("UPDATE ops.panna_sync_state SET checkpoint = 'complete' WHERE checkpoint LIKE '%%held_links%%'")
        self.db.execute("UPDATE core.matches SET updated_at = now() - interval '9 days'")

    def hurt(self, day, *held, score=(1, 1), other=(), **files):
        """The match of that day as a night of the version before left it, when it was recent. Returns what it said until then.
        `other`: the families that the other source tells."""
        self.base()
        self.db.execute("UPDATE core.matches SET home_score = %s, away_score = %s WHERE id = %s", (*score, self.m1))
        self.night(**files)
        self.night(**files)
        self.db.execute("RESET vega.native_identity_batch")
        self.db.execute("UPDATE ops.family_provenance SET provider = 'pitchapi' WHERE match_id = %s AND family::text = ANY(%s)", (self.m1, list(other)))
        played = "UPDATE core.matches SET match_date = %s WHERE id = %s"
        self.db.execute(played, (day, self.m1))
        facts = self.facts(self.m1)
        for who in held:
            self.hold(*who)
        self.db.execute(played, (TODAY, self.m1))
        self.before(**files)
        if not other:  # nor did the totals count them
            self.db.execute("UPDATE core.team_match_stats SET xg = 0 WHERE match_id = %s AND team_id = %s", (self.m1, self.team[H]))
        self.db.execute(played, (day, self.m1))
        self.assertNotEqual(self.facts(self.m1), facts)
        return facts

    def test_the_matches_already_hurt_come_back_once(self):
        """PN-209: from 22 October on, whenever this version comes, and whether or not a file has changed since."""
        files = {"events": [*FILES["events"], ("m1", "substitution", 60, 0, H, "h2", "h3")]}
        for held in ((CLUB,), (SCORER, ("player", "h3")), (CLUB, SCORER, BOOKED)):
            for day in (FIRST, TODAY - timedelta(days=5)):
                with self.subTest(held=held, day=day):
                    facts = self.hurt(day, *held, **files)
                    self.assertEqual(self.dated(**files), 0)
                    self.assert_facts(self.m1, facts)
                    self.assertEqual(self.dated(**files), len(FILES))

    def test_a_run_without_a_batch_and_other_windows(self):
        """PN-209: a run without a batch holds nobody back, so it reads nothing again, gives no mark and takes none away. The night
        goes back to 22 October, however few days it looks at, and further when it looks further."""
        facts = self.hurt(FIRST, CLUB, SCORER)
        hurt = self.facts(self.m1)
        self.assertEqual(self.dated(batch=""), len(FILES))
        self.assert_facts(self.m1, hurt)
        self.dated(batch="", events=[*FILES["events"], ("m2", "goal", 5, 0, H, "h1", None)])
        self.assertEqual(self.dated(days=7), 0)
        self.assert_facts(self.m1, facts)
        self.assertEqual(self.dated(days=7), len(FILES))
        for minute, days in ((5, 60), (6, None)):
            files = {"events": [*FILES["events"], ("m2", "goal", minute, 0, H, "h1", None)]}
            self.assertEqual(self.dated(batch="", days=days, **files), len(FILES) - 1)
            self.assertEqual(self.dated(**files), len(FILES))
        older = FIRST - timedelta(days=30)
        facts = self.hurt(older, CLUB, SCORER)
        self.dated(days=(TODAY - older).days)
        self.assert_facts(self.m1, facts)

    def test_midnight_passes_before_a_file_is_read(self):
        """PN-209: the night counts its days when it starts, and the base counts them when it reads the file."""
        from vega.panna import sync

        facts = self.hurt(FIRST, CLUB, SCORER)
        with mock.patch.object(sync, "_LEFT_OUT", sync._LEFT_OUT + timedelta(days=1)):  # as many days as if it had started the day before
            self.dated()
        self.assert_facts(self.m1, facts)

    def test_the_shoot_out_that_the_kicks_prove(self):
        """PN-209 with PN-190: in a match that both sources tell, its score comes after the files, from kicks that name their club."""
        files = {"shots": [*FILES["shots"], *kicks("m1", "H+ A- H+ A- H+ A-")]}
        score = "SELECT home_penalty_score, away_penalty_score FROM core.matches WHERE id = %s"
        self.base(CLUB)
        self.key("match", "pitch_m1", self.m1, provider="pitchapi")
        self.before(**files)
        self.db.execute("UPDATE core.matches SET match_date = %s WHERE id = %s", (FIRST, self.m1))
        self.assertEqual(self.db.execute(score, (self.m1,)).fetchone(), (None, None))
        self.dated(**files)
        self.assertEqual(self.db.execute(score, (self.m1,)).fetchone(), (3, 0))

    def test_a_match_first_read_under_the_hold_is_completed(self):
        """PN-209: a row of its line-ups and of its figures was never written, and it may be older than sixty days by then.
        PN-210: nor if the last night before this version did not finish the events."""
        for day, state in ((FIRST, "ok"), (FIRST, "error"), (FIRST, "running"), (TODAY - timedelta(days=5), "ok")):
            with self.subTest(day=day, state=state):
                known = []
                for held in ((), (SCORER, BOOKED)):
                    self.base(*held)
                    for _ in range(2):
                        self.before() if held else self.night()
                    self.db.execute("UPDATE core.matches SET match_date = %s WHERE id = %s", (day, self.m1))
                    known.append(self.facts(self.m1))
                for table in ("core.lineup_players", "core.opta_lineup_details", "core.player_match_stats"):
                    self.assertEqual((len(known[0][table]), len(known[1][table])), (4, 2), table)
                if state != "ok":
                    self.db.execute("UPDATE ops.panna_sync_state SET status = %s, checkpoint = NULL WHERE asset_name = 'opta_events.parquet'", (state,))
                self.dated()
                self.assert_facts(self.m1, known[0])

    def test_the_match_that_another_source_tells_comes_back_too(self):
        """PN-209: the raw actions and the expected goals of each player are Opta's all the same."""
        facts = self.hurt(FIRST, CLUB, SCORER, other=("lineups", "events", "shots", "player_stats", "team_stats"))
        self.dated()
        self.assert_facts(self.m1, facts)

    def test_the_own_goal_that_the_figures_alone_name_comes_back(self):
        """PN-209 with PN-158: no shot of this match, so h2's goal for the visitors is known by the figures. 1-2."""
        files = {**dict.fromkeys(FILES), "events": [("m1", "goal", 20, 0, H, "h1", None), ("m1", "goal", 65, 0, H, "h2", None), ("m1", "goal", 80, 0, A, "a1", None)],
                 "figures": [("m1", H, "h1", 1, 0), ("m1", H, "h2", 0, 1), ("m1", A, "a1", 1, 0)]}
        self.hurt(FIRST, ("player", "h2"), score=(1, 2), **files)
        self.dated(**files)
        self.assertEqual(self.goals(self.m1), [(H, "h1"), (A, "h2"), (A, "a1")])

    def test_a_night_cut_short_or_an_older_version_in_between_loses_nothing(self):
        """PN-210: each file keeps its own mark."""
        facts = self.hurt(FIRST, CLUB, SCORER)
        self.dated(figures=None, raw=None, xmetrics=None)
        self.assertNotEqual(self.facts(self.m1), facts)
        self.dated()
        self.assert_facts(self.m1, facts)
        self.db.execute("UPDATE core.matches SET match_date = %s WHERE id = %s", (TODAY, self.m1))
        self.before()
        self.db.execute("UPDATE core.matches SET match_date = %s WHERE id = %s", (FIRST, self.m1))
        self.assertNotEqual(self.facts(self.m1), facts)
        self.dated()
        self.assert_facts(self.m1, facts)

    def test_what_those_nights_never_wrote_is_left_alone(self):
        """PN-211: a match before 21 October (the figures of the scorers say the whole file each night), and a file that none of
        them read."""
        self.hurt(FIRST - timedelta(days=2), CLUB)
        hurt = self.facts(self.m1)
        self.assertEqual(self.dated(), 0)
        self.assert_facts(self.m1, {**hurt, FIGURES: self.facts(self.m1)[FIGURES]})
        self.db.execute("UPDATE ops.panna_sync_state SET checkpoint = 'complete', completed_at = '2026-12-20 23:00+00' WHERE checkpoint LIKE '%%held_links%%'")
        self.assertEqual(self.dated(), len(FILES))


if __name__ == "__main__":
    unittest.main()
