"""Unit and contract tests for official YouTube match highlights (219_match_highlights.sql, vega/highlights.py)."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
from pathlib import Path
import random
import shutil
import sys
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from prerequisites import required  # noqa: E402
from template_base import fresh  # noqa: E402
from vega import highlights, highlights_catalog  # noqa: E402
from vega.highlights import (  # noqa: E402
    MatchCandidate,
    VideoCandidate,
    extract_scores,
    fetch_channel_videos_api,
    fetch_channel_videos_china,
    fetch_channel_videos_vk,
    is_rejected_video,
    match_videos_to_fixtures,
    parse_iso8601_duration,
    parse_rss_feed,
    score_match,
    team_aliases,
)
from vega.sources import SourceError  # noqa: E402
from vega.store import Store  # noqa: E402
from vega.worker import Worker  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
NOW = datetime(2026, 12, 7, 22, 0, tzinfo=timezone.utc)
KICKOFF = datetime(2026, 12, 7, 19, 45, tzinfo=timezone.utc)


def _video(
    *,
    video_id="dQw4w9WgXcQ",
    title="Real Madrid 2-1 FC Barcelone | Résumé | LALIGA",
    description="Les meilleurs moments du match.",
    published_at=None,
    duration_seconds=310,
    embeddable=True,
    region_allowed=("FR",),
    region_blocked=None,
    source="youtube_api",
    is_short=False,
):
    return VideoCandidate(
        video_id=video_id,
        title=title,
        description=description,
        published_at=published_at or (KICKOFF + timedelta(hours=3)),
        duration_seconds=duration_seconds,
        embeddable=embeddable,
        thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        region_allowed=region_allowed,
        region_blocked=region_blocked,
        source=source,
        is_short=is_short,
    )


def _fixture(
    *,
    match_id=101,
    competition_key=highlights_catalog.LALIGA,
    kickoff_at=KICKOFF,
    home_name="Real Madrid",
    away_name="FC Barcelona",
    home_score=2,
    away_score=1,
    home_penalty_score=None,
    away_penalty_score=None,
    home_extra=(),
    away_extra=(),
):
    return MatchCandidate(
        match_id=match_id,
        competition_key=competition_key,
        kickoff_at=kickoff_at,
        home_name=home_name,
        away_name=away_name,
        home_score=home_score,
        away_score=away_score,
        home_penalty_score=home_penalty_score,
        away_penalty_score=away_penalty_score,
        home_aliases=team_aliases(home_name, home_extra),
        away_aliases=team_aliases(away_name, away_extra),
    )


class CatalogContractTest(unittest.TestCase):
    def test_catalog_keys_handles_and_channel_ids_are_unique_and_valid(self):
        keys = [c.channel_key for c in highlights_catalog.CATALOG]
        self.assertEqual(len(keys), len(set(keys)), "Duplicate channel_key in CATALOG")

        yt_channels = [c for c in highlights_catalog.CATALOG if c.platform == "youtube"]
        non_yt_channels = [c for c in highlights_catalog.CATALOG if c.platform != "youtube"]

        cids = [c.youtube_channel_id for c in yt_channels if c.youtube_channel_id]
        self.assertEqual(len(cids), len(yt_channels), "Every YouTube catalog channel must have a verified UC... id")
        self.assertEqual(len(cids), len(set(cids)), "Duplicate youtube_channel_id in CATALOG")
        for cid in cids:
            self.assertRegex(cid, r"^UC[A-Za-z0-9_-]{22}$")

        handles = [c.youtube_handle.lower() for c in yt_channels if c.youtube_handle]
        self.assertEqual(len(handles), len(set(handles)), "Duplicate youtube_handle in CATALOG")

        pids = [f"{c.platform}:{c.platform_channel_id}" for c in non_yt_channels]
        self.assertEqual(len(pids), len(set(pids)), "Duplicate non-YouTube platform_channel_id in CATALOG")
        for c in non_yt_channels:
            self.assertTrue(c.platform_channel_id, f"{c.channel_key} needs platform_channel_id")

        for c in highlights_catalog.CATALOG:
            self.assertIn(c.platform, ("youtube", "vkvideo", "bilibili", "external"))
            self.assertTrue(c.territories, f"{c.channel_key} needs territories")
            self.assertTrue(c.competitions, f"{c.channel_key} needs competitions")
            for t in c.territories:
                self.assertRegex(t, r"^(?:[A-Z]{2}|GLOBAL)$")

    def test_catalog_covers_top10_plus_uefa_and_major_global_markets(self):
        covered = highlights_catalog.COVERED_COMPETITIONS
        c = highlights_catalog
        for comp in (
            c.PREMIER_LEAGUE, c.LALIGA, c.SERIE_A, c.BUNDESLIGA, c.LIGUE_1, c.LIGA_PORTUGAL, c.EREDIVISIE,
            c.BELGIAN_PRO_LEAGUE, c.SUPER_LIG, c.BRASILEIRAO, *c.UEFA_CUPS,
        ):
            self.assertIn(comp, covered, f"Missing Top10/UEFA competition {comp} in CATALOG")

        all_territories = {t for c in highlights_catalog.CATALOG for t in c.territories}
        for market in (
            "FR", "US", "CA", "GB", "IE", "ES", "DE", "AT", "CH", "IT", "PT",
            "NL", "BE", "PL", "SE", "TR", "UA", "JP", "KR", "SA", "AE", "MA",
            "BR", "MX", "AR", "AU", "IN", "SG", "ZA", "RU", "CN", "GLOBAL",
        ):
            self.assertIn(market, all_territories, f"Missing market {market} in CATALOG")

        # US domestic channels cover Big 5 + UEFA + Eredivisie + Belgian Pro League + Super Lig + Brasileirao.
        us_comps = {comp for c in highlights_catalog.CATALOG if "US" in c.territories for comp in c.competitions}
        for comp in (
            highlights_catalog.PREMIER_LEAGUE,
            highlights_catalog.LALIGA,
            highlights_catalog.SERIE_A,
            highlights_catalog.BUNDESLIGA,
            highlights_catalog.LIGUE_1,
            highlights_catalog.EREDIVISIE,
            highlights_catalog.BELGIAN_PRO_LEAGUE,
            highlights_catalog.SUPER_LIG,
            highlights_catalog.BRASILEIRAO,
            *highlights_catalog.UEFA_CUPS,
        ):
            self.assertIn(comp, us_comps, f"Missing US coverage for {comp}")


class MatcherTest(unittest.TestCase):
    def test_parse_iso8601_duration(self):
        self.assertEqual(parse_iso8601_duration("PT4M32S"), 272)
        self.assertEqual(parse_iso8601_duration("PT1H2M5S"), 3725)
        self.assertEqual(parse_iso8601_duration("PT45S"), 45)
        self.assertIsNone(parse_iso8601_duration("P0D"))
        self.assertIsNone(parse_iso8601_duration(""))

    def test_extract_scores_ignores_seasons_formations_dates_and_u21(self):
        self.assertEqual(extract_scores("Real Madrid 2-1 Barcelona | 2026-27 Highlights"), [(2, 1)])
        self.assertEqual(extract_scores("Resumo: Famalicão 3-1 Académico - 26-27"), [(3, 1)])
        self.assertEqual(extract_scores("Tactical 4-3-3 breakdown | U-21 highlights"), [])
        self.assertEqual(extract_scores("Lazio vs Atalanta | Matchday 14 | 2026-27 Serie A Highlights"), [])
        self.assertEqual(extract_scores("Arsenal vs Chelsea | Highlights | 2026-12-07"), [])
        self.assertEqual(extract_scores("Arsenal vs Chelsea | Highlights | 07-12-2026"), [])
        self.assertEqual(extract_scores("Arsenal 2-1 Chelsea | Highlights | 2026-12-07"), [(2, 1)])

    def test_national_teams_match_world_cup_without_weakening_club_country_guard(self):
        self.assertIn("france", team_aliases("France"))
        self.assertIn("england", team_aliases("England"))
        self.assertNotIn("portugal", team_aliases("Sporting Clube de Portugal"))
        wc = _fixture(
            match_id=801,
            competition_key=highlights_catalog.WORLD_CUP,
            home_name="France",
            away_name="England",
            home_score=2,
            away_score=1,
        )
        self.assertIsNotNone(score_match(_video(title="France 2-1 England | World Cup Highlights | 2026-12-07"), wc))
        self.assertIsNotNone(score_match(_video(title="フランス vs イングランド 2-1 | ハイライト"), wc))

    def test_matches_french_dazn_laliga_highlight_with_shorthand_barca(self):
        fix = _fixture(home_name="Real Madrid", away_name="FC Barcelona", home_score=2, away_score=1)
        vid = _video(title="Real Madrid - Barça (2-1) : Le résumé du Clasico | LALIGA")
        pts = score_match(vid, fix)
        self.assertIsNotNone(pts)
        self.assertGreaterEqual(pts, 1.8)

    def test_matches_serie_a_milan_without_colliding_on_inter_milan(self):
        ac_milan = _fixture(match_id=201, competition_key=highlights_catalog.SERIE_A, home_name="AC Milan", away_name="Parma", home_score=3, away_score=0)
        inter = _fixture(match_id=202, competition_key=highlights_catalog.SERIE_A, home_name="Internazionale", away_name="Parma", home_score=2, away_score=0)

        milan_vid = _video(video_id="vidMilan001", title="Jashari Infiamma San Siro! | MILAN-PARMA 3-0 | HIGHLIGHTS | Serie A")
        inter_vid = _video(video_id="vidInter001", title="Inter Milan vs Parma 2-0 | Extended Highlights | Serie A")

        self.assertIsNotNone(score_match(milan_vid, ac_milan))
        self.assertIsNone(score_match(milan_vid, inter))
        self.assertIsNotNone(score_match(inter_vid, inter))
        self.assertIsNone(score_match(inter_vid, ac_milan))

    def test_matches_real_broadcaster_patterns_and_rejects_b_teams_basketball_and_quoted_interviews(self):
        # DAZN France: full PitchAPI official club names vs French localized titles.
        atleti_betis = _fixture(
            match_id=501,
            competition_key=highlights_catalog.LALIGA,
            home_name="Club Atlético de Madrid",
            away_name="Real Betis Balompié",
            home_score=5,
            away_score=6,
        )
        self.assertIsNotNone(
            score_match(
                _video(title="Résumé Atlético de Madrid - Real Betis | LALIGA 26-27 | DAZN", duration_seconds=889),
                atleti_betis,
            )
        )

        milan_parma = _fixture(
            match_id=502,
            competition_key=highlights_catalog.SERIE_A,
            home_name="AC Milan",
            away_name="Parma Calcio 1913",
            home_score=1,
            away_score=0,
        )
        # DAZN France localized "Parme"
        self.assertIsNotNone(
            score_match(
                _video(title="Résumé AC Milan - Parme | Serie A 26-27 | DAZN", duration_seconds=531),
                milan_parma,
            )
        )
        # DAZN Italia highlight vs quoted post-match interview
        self.assertIsNotNone(
            score_match(
                _video(title="JASHARI in ROVESCIATA fa impazzire San Siro: Milan-Parma 1-0 | Serie A Enilive | DAZN", duration_seconds=251),
                milan_parma,
            )
        )
        self.assertIsNone(
            score_match(
                _video(title='MOREIRA: "Ha segnato alla CR7". JASHARI: "Momento speciale" dopo Milan-Parma 1-0', duration_seconds=201),
                milan_parma,
            )
        )
        # DAZN Fußball Spieltag pattern without "Highlights" word in title
        self.assertIsNotNone(
            score_match(
                _video(title="FALLRÜCKZIEHER! Jashari wird zum Held: AC Milan - Parma | 14. Spieltag | Serie A | DAZN", duration_seconds=382),
                milan_parma,
            )
        )
        # CANAL+ Sport "/" matchup separator
        chelsea_liv = _fixture(
            match_id=503,
            competition_key=highlights_catalog.PREMIER_LEAGUE,
            home_name="Chelsea FC",
            away_name="Liverpool FC",
            home_score=3,
            away_score=0,
        )
        self.assertIsNotNone(
            score_match(
                _video(title="Le résumé de Chelsea / Liverpool - Premier League 2026-27 (J14)", duration_seconds=545, embeddable=False),
                chelsea_liv,
            )
        )
        # Multi-sport channel basketball rejection (Betclic Élite)
        strasbourg_ol = _fixture(
            match_id=504,
            competition_key=highlights_catalog.LIGUE_1,
            home_name="RC Strasbourg Alsace",
            away_name="Olympique Lyonnais",
            home_score=1,
            away_score=1,
        )
        self.assertIsNone(
            score_match(
                _video(title="Résumé Strasbourg - Lyon-Villeurbanne | Betclic Élite 26-27 | DAZN", duration_seconds=595),
                strasbourg_ol,
            )
        )
        # Reserve/B-team rejection for senior club match
        sporting_fix = _fixture(
            match_id=505,
            competition_key=highlights_catalog.LIGA_PORTUGAL,
            home_name="Torreense",
            away_name="Sporting Clube de Portugal",
            home_score=3,
            away_score=2,
        )
        self.assertIsNone(
            score_match(
                _video(title="Resumo: Torreense 3-2 Sporting CP B - Liga Portugal Meu Super | sport tv", duration_seconds=322),
                sporting_fix,
            )
        )

    def test_reserve_suffix_is_preserved_in_mixed_script_titles(self):
        senior = _fixture(home_name="SL Benfica", away_name="FC Porto")
        reserves = _fixture(home_name="SL Benfica B", away_name="FC Porto B")
        for cue in ("Highlights", "ハイライト", "ملخص"):
            with self.subTest(cue=cue):
                video = _video(title=f"Benfica B 2-1 Porto B | {cue}")
                self.assertIsNone(score_match(video, senior))
                self.assertIsNotNone(score_match(video, reserves))
                self.assertIsNone(score_match(_video(title=f"Benfica FC B 2-1 Porto | {cue}"), senior))
        attached = _video(title="ベンフィカＢ 2-1 ポルトＢ | ハイライト")
        self.assertIsNone(score_match(attached, senior))
        reserves = replace(reserves, home_unicode_aliases=("ベンフィカb",), away_unicode_aliases=("ポルトb",))
        self.assertIsNotNone(score_match(attached, reserves))

    def test_matches_bundesliga_description_highlight_when_title_omits_word(self):
        fix = _fixture(
            competition_key=highlights_catalog.BUNDESLIGA,
            home_name="Eintracht Frankfurt",
            away_name="Werder Bremen",
            home_score=2,
            away_score=1,
        )
        vid = _video(
            title="Own Goal Sparks Comeback!! | EINTRACHT FRANKFURT - WERDER BREMEN",
            description="Watch the official Bundesliga highlights from Matchday 14!",
            duration_seconds=210,
        )
        self.assertIsNotNone(score_match(vid, fix))

    def test_matches_polish_and_scandinavian_highlight_keywords(self):
        fix = _fixture(
            competition_key=highlights_catalog.PREMIER_LEAGUE,
            home_name="Arsenal FC",
            away_name="Chelsea FC",
            home_score=2,
            away_score=0,
        )
        self.assertIsNotNone(
            score_match(_video(title="Arsenal - Chelsea 2:0 | Skrót meczu | Premier League"), fix)
        )
        self.assertIsNotNone(
            score_match(_video(title="Höjdpunkter: Arsenal - Chelsea 2-0 | Premier League"), fix)
        )

    def test_matches_japanese_korean_arabic_and_cyrillic_highlights_and_guards_milan_and_clips(self):
        atleti_betis = _fixture(
            match_id=601,
            competition_key=highlights_catalog.LALIGA,
            home_name="Club Atlético de Madrid",
            away_name="Real Betis Balompié",
            home_score=5,
            away_score=6,
        )
        # Japanese U-NEXT
        self.assertIsNotNone(
            score_match(
                _video(title="【壮絶な撃ち合い！｜アトレティコ・デ・マドリー v ベティス｜ハイライト】ラ・リーガ 2026/27 第15節"),
                atleti_betis,
            )
        )
        # Arabic beIN SPORTS MENA (attached conjunction "و" before away team)
        self.assertIsNotNone(
            score_match(
                _video(title="ملخص مباراة أتليتيكو مدريد وريال بيتيس | الدوري الإسباني - الجولة 15"),
                atleti_betis,
            )
        )
        # Korean SPOTV
        juve_udi = _fixture(
            match_id=602,
            competition_key=highlights_catalog.SERIE_A,
            home_name="Juventus FC",
            away_name="Udinese Calcio",
            home_score=2,
            away_score=0,
        )
        self.assertIsNotNone(
            score_match(
                _video(title="[26/27 세리에A] 14R 유벤투스 vs 우디네세 3분 하이라이트｜SPOTV FOOTBALL"),
                juve_udi,
            )
        )
        # Russian / Ukrainian Cyrillic (Okko / Match TV / Setanta UA)
        ars_bvb = _fixture(
            match_id=603,
            competition_key=highlights_catalog.CHAMPIONS_LEAGUE,
            home_name="Arsenal FC",
            away_name="Borussia Dortmund",
            home_score=2,
            away_score=1,
        )
        self.assertIsNotNone(
            score_match(_video(title="Арсенал — Дортмунд 2:1 | Обзор матча Лиги чемпионов"), ars_bvb)
        )
        self.assertIsNotNone(
            score_match(_video(title="Арсенал - Дортмунд 2-1 | Огляд матчу"), ars_bvb)
        )
        # Reject Japanese talk-show clip (切り抜き)
        lille_bayern = _fixture(
            match_id=604,
            competition_key=highlights_catalog.CHAMPIONS_LEAGUE,
            home_name="LOSC Lille",
            away_name="FC Bayern München",
            home_score=0,
            away_score=2,
        )
        self.assertIsNone(
            score_match(_video(title="MD5 リール vs バイエルンふりかえり／ダイジェスト切り抜き【WOWOW】"), lille_bayern)
        )
        # Inter Milan vs AC Milan guard in Arabic & Cyrillic
        ac_milan = _fixture(match_id=605, competition_key=highlights_catalog.SERIE_A, home_name="AC Milan", away_name="Parma", home_score=1, away_score=0)
        inter_ar = _video(title="ملخص مباراة انتر ميلان وبارما | الدوري الإيطالي")
        self.assertIsNone(score_match(inter_ar, ac_milan))

    def test_rejects_contradictory_score_shorts_women_youth_and_pressers(self):
        fix = _fixture(home_name="Real Madrid", away_name="FC Barcelona", home_score=2, away_score=1)
        bad_cases = [
            _video(title="Real Madrid 0-4 Barcelona | Highlights"),
            _video(title="Barcelona 2-1 Real Madrid | Highlights"),
            _video(title="Real Madrid vs Barcelona Highlights #shorts", duration_seconds=45),
            _video(title="Real Madrid vs Barcelona Highlights", is_short=True, duration_seconds=None),
            _video(title="Real Madrid Femenino vs Barcelona Women | Highlights"),
            _video(title="Real Madrid U19 vs Barcelona U19 | UEFA Youth League Highlights"),
            _video(title="Real Madrid U-19 2-1 Barcelona U-19 | Highlights"),
            _video(title="Real Madrid Sub-21 2-1 Barcelona Sub-21 | Highlights"),
            _video(title="Real Madrid vs Barcelona | EA FC 27 Simulation Highlights"),
            _video(title="Real Madrid vs Barcelona | E-Sports Highlights"),
            _video(title="Real Madrid vs Barcelona | Full Match Replay", duration_seconds=5400),
            _video(title="Real Madrid vs Barcelona | Preview", published_at=KICKOFF - timedelta(hours=2)),
        ]
        for vid in bad_cases:
            self.assertIsNone(score_match(vid, fix), f"Expected rejection for {vid.title!r}")
        # Away-first title with matching reversed score (1-2 for Real Madrid 2-1 Barcelona) is still accepted.
        self.assertIsNotNone(score_match(_video(title="Barcelona 1-2 Real Madrid | Highlights"), fix))

    def test_rejects_pre_filter_reasons(self):
        self.assertEqual(is_rejected_video(_video(duration_seconds=30))[1], "too_short")
        self.assertEqual(is_rejected_video(_video(title="Top 10 goals Real Madrid Barcelona"))[1], "excluded_format")

    def test_prefers_extended_highlights_over_short_clip_and_refuses_ambiguity(self):
        fix = _fixture(match_id=301, home_name="Paris Saint-Germain", away_name="Olympique de Marseille", home_score=3, away_score=1)
        mini = _video(video_id="vidMini0001", title="PSG - OM | Résumé", duration_seconds=100)
        ext = _video(video_id="vidExt00001", title="PSG 3-1 OM | Résumé long Extended Highlights", duration_seconds=420)
        matched = match_videos_to_fixtures([mini, ext], [fix])
        self.assertEqual(matched[301][0].video_id, "vidExt00001")

        # Ambiguity: two fixtures between the same teams in 7 days, video without score.
        leg1 = _fixture(match_id=401, kickoff_at=KICKOFF - timedelta(days=3), home_name="Arsenal", away_name="Chelsea", home_score=1, away_score=0)
        leg2 = _fixture(match_id=402, kickoff_at=KICKOFF, home_name="Arsenal", away_name="Chelsea", home_score=2, away_score=2)
        ambiguous = _video(video_id="vidAmbig001", title="Arsenal vs Chelsea | Highlights", published_at=KICKOFF + timedelta(hours=3))
        self.assertEqual(match_videos_to_fixtures([ambiguous], [leg1, leg2]), {})

    def test_a_channel_s_videos_are_each_examined_once(self):
        """Whether a video is rejected, and its title normalised, do not depend on the fixture: worked out once per video, and
        the fixtures get the videos they get when every pair is scored from scratch (score_match called alone)."""
        draw = random.Random(20261224)
        clubs = [("Real Madrid", "レアル・マドリード"), ("FC Barcelona", "バルセロナ"), ("AC Milan", "ميلان"), ("Inter Milan", "إنتر ميلان"),
                 ("Arsenal", "Арсенал"), ("Chelsea", "첼시"), ("Borussia Dortmund", "Дортмунд"), ("Sporting CP", "Sporting CP B"),
                 ("Paris Saint-Germain", "PSG"), ("Atlético Madrid", "ATLETICO MADRID")]
        fixtures = []
        for k in range(24):
            home, away = draw.sample(clubs, 2)
            fixtures.append(_fixture(match_id=200 + k, home_name=home[0], away_name=away[0], home_score=draw.randint(0, 3),
                                     away_score=draw.randint(0, 3), kickoff_at=KICKOFF - timedelta(hours=draw.randint(0, 150))))
        names = {name: other for name, other in clubs}
        cues = ("Highlights", "Résumé", "ハイライト", "ملخص", "Обзор матча", "Matchday 12", "", "Women Highlights", "Press Conference", "#shorts")
        videos = []
        for k in range(120):
            f = draw.choice(fixtures)
            home, away = (draw.choice((n, names[n])) for n in (f.home_name, f.away_name))
            scores = draw.choice(("", f"{f.home_score}-{f.away_score}", f"{draw.randint(0, 4)}-{draw.randint(0, 4)}"))
            videos.append(_video(
                video_id=f"video{k:06d}", title=f"{home} {scores or 'vs'} {away} | {draw.choice(cues)}",
                description=draw.choice(("", "All the goals and highlights of the match.")),
                published_at=f.kickoff_at + timedelta(minutes=draw.choice((60, 79, 80, 200, 2000, 7 * 1440, 7 * 1440 + 1))),
                duration_seconds=draw.choice((None, 40, 100, 300, 1000, 3000)), embeddable=draw.random() < 0.7))
        rejected, score = highlights.is_rejected_video, highlights.score_match
        with (patch.object(highlights, "is_rejected_video", side_effect=lambda video: (False, None)),
              patch.object(highlights, "score_match", side_effect=lambda video, fixture, *_: None if rejected(video)[0] else score(video, fixture))):
            expected = match_videos_to_fixtures(videos, fixtures)
        self.assertGreater(len(expected), 8)
        self.assertGreater(sum(rejected(video)[0] for video in videos), 20)
        with patch.object(highlights, "is_rejected_video", wraps=highlights.is_rejected_video) as examined:
            self.assertEqual(match_videos_to_fixtures(videos, fixtures), expected)
        self.assertEqual([c.args[0].video_id for c in examined.call_args_list], [v.video_id for v in videos])


class FetcherTest(unittest.TestCase):
    def test_a_provisional_video_outside_the_detail_batch_is_not_declared_missing(self):
        channel = next(ch for ch in highlights.CATALOG if ch.channel_key == "global_laliga")
        conn = MagicMock()
        requests = []

        def fixtures(db, now, whole_at, *, pending):
            pending[channel.channel_key] = {i: (f"Video{i:06d}", now - timedelta(minutes=i)) for i in range(51)}
            return ([_fixture(match_id=i) for i in range(51)], {})

        def get(url):
            requests.append(url)
            return {"items": []}

        with (
            patch.object(highlights, "CATALOG", (channel,)),
            patch.object(highlights, "sync_catalog", return_value={}),
            patch.object(highlights, "load_recent_fixtures", side_effect=fixtures),
        ):
            highlights.refresh(conn, get, now=NOW, api_key="fake")
        self.assertEqual(len(requests), 2)
        checked = parse_qs(urlparse(requests[-1]).query)["id"][0].split(",")
        self.assertEqual(set(checked), {f"Video{i:06d}" for i in range(1, 51)})
        deleted = [call.args[1][2] for call in conn.execute.call_args_list if "DELETE FROM" in call.args[0]]
        self.assertCountEqual(deleted, checked)

    def test_provisional_ids_share_one_detail_batch_with_a_full_listing(self):
        ids = [f"Video{i:06d}" for i in range(50)]
        for pending in (["OffListing1"], [ids[1], "OffListing1", "OffListing2"]):
            with self.subTest(pending=pending):
                batches = []

                def get(url):
                    if "/playlistItems?" in url:
                        return {"items": [{"contentDetails": {"videoId": vid, "videoPublishedAt": KICKOFF.isoformat()}}
                                          for vid in ids]}
                    batches.append(parse_qs(urlparse(url).query)["id"][0].split(","))
                    return {"items": []}

                fetch_channel_videos_api(get, "UC1234567890123456789012", "fake", since=KICKOFF, verify=pending)
                self.assertEqual(batches, [list(dict.fromkeys([*pending, *ids]))[:50]])

    def test_parse_rss_feed_marks_shorts_and_extracts_metadata(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <yt:videoId>AbCdEfGhIjK</yt:videoId>
    <title>Resumo: Benfica 2-0 Porto - Liga Portugal</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=AbCdEfGhIjK"/>
    <published>2026-12-07T21:30:00+00:00</published>
    <media:group>
      <media:thumbnail url="https://i2.ytimg.com/vi/AbCdEfGhIjK/hqdefault.jpg"/>
      <media:description>Resumo oficial do jogo.</media:description>
    </media:group>
  </entry>
  <entry>
    <yt:videoId>ZyXwVuTsRqP</yt:videoId>
    <title>Benfica 2-0 Porto | Highlights</title>
    <link rel="alternate" href="https://www.youtube.com/shorts/ZyXwVuTsRqP"/>
    <published>2026-12-07T21:35:00+00:00</published>
    <media:group>
      <media:thumbnail url="https://i2.ytimg.com/vi/ZyXwVuTsRqP/hqdefault.jpg"/>
      <media:description>Short clip</media:description>
    </media:group>
  </entry>
</feed>"""
        videos = parse_rss_feed(xml, since=KICKOFF - timedelta(days=1))
        self.assertEqual(len(videos), 2)
        self.assertFalse(videos[0].is_short)
        self.assertEqual(videos[0].video_id, "AbCdEfGhIjK")
        self.assertEqual(videos[0].source, "youtube_rss")
        self.assertFalse(videos[0].embeddable)
        self.assertTrue(videos[1].is_short)
        self.assertEqual(is_rejected_video(videos[1])[1], "short")

    def test_api_fetcher_reads_playlist_and_batches_video_details(self):
        calls = []

        def fake_get(url, **_kwargs):
            calls.append(url)
            if "/playlistItems?" in url:
                return {
                    "items": [
                        {"contentDetails": {"videoId": "VidApi00001", "videoPublishedAt": "2026-12-07T21:30:00Z"}},
                        {"contentDetails": {"videoId": "VidLive0002", "videoPublishedAt": "2026-12-07T21:35:00Z"}},
                    ]
                }
            if "/videos?" in url:
                return {
                    "items": [
                        {
                            "id": "VidApi00001",
                            "snippet": {
                                "title": "Real Madrid - Barça | Résumé | LALIGA",
                                "description": "Résumé officiel",
                                "publishedAt": "2026-12-07T21:30:00Z",
                                "liveBroadcastContent": "none",
                                "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/VidApi00001/hqdefault.jpg"}},
                            },
                            "contentDetails": {
                                "duration": "PT5M12S",
                                "regionRestriction": {"allowed": ["FR", "MC"]},
                            },
                            "status": {"privacyStatus": "public", "embeddable": False},
                        },
                        {
                            "id": "VidLive0002",
                            "snippet": {
                                "title": "Live post-match",
                                "publishedAt": "2026-12-07T21:35:00Z",
                                "liveBroadcastContent": "live",
                            },
                            "contentDetails": {"duration": "PT0S"},
                            "status": {"privacyStatus": "public", "embeddable": True},
                        },
                    ]
                }
            raise SourceError("UNEXPECTED_URL")

        videos = fetch_channel_videos_api(fake_get, "UC1234567890123456789012", "fake-key", since=KICKOFF)
        self.assertEqual(len(videos), 1)
        v = videos[0]
        self.assertEqual(v.video_id, "VidApi00001")
        self.assertEqual(v.duration_seconds, 312)
        self.assertFalse(v.embeddable)
        self.assertEqual(v.region_allowed, ("FR", "MC"))
        self.assertIsNone(v.region_blocked)
        self.assertTrue(any("playlistId=UU1234567890123456789012" in c for c in calls))

    def test_vk_and_china_fetchers_parse_multi_platform_candidates(self):
        vk_ts = int((KICKOFF + timedelta(hours=2)).timestamp())

        def fake_vk_get(url, **_kwargs):
            self.assertIn("owner_id=-64854490", url)
            self.assertIn("album_id=55588339", url)
            return {
                "response": {
                    "items": [
                        {
                            "id": 456241234,
                            "owner_id": -64854490,
                            "title": "Арсенал — Дортмунд 2:1 | Обзор матча",
                            "description": "Лига чемпионов",
                            "date": vk_ts,
                            "duration": 390,
                            "player": "https://vk.com/video_ext.php?oid=-64854490&id=456241234&hash=abc123",
                            "image": [{"width": 800, "url": "https://i.mycdn.me/videoPreview?id=1"}],
                        }
                    ]
                }
            }

        vk_vids = fetch_channel_videos_vk(fake_vk_get, "-64854490:55588339", "vk-token", since=KICKOFF)
        self.assertEqual(len(vk_vids), 1)
        self.assertEqual(vk_vids[0].platform, "vkvideo")
        self.assertEqual(vk_vids[0].video_id, "-64854490_456241234")
        self.assertEqual(vk_vids[0].embed_url, "https://vkvideo.ru/video_ext.php?oid=-64854490&id=456241234&hash=abc123")
        self.assertEqual(vk_vids[0].watch_url, "https://vkvideo.ru/video-64854490_456241234")
        self.assertEqual(vk_vids[0].source, "vk_api")

        def fake_cn_get(url, headers=None, **_kwargs):
            self.assertEqual(headers.get("Authorization"), "Bearer cn-key")
            return {
                "items": [
                    {
                        "video_id": "migu_12345",
                        "platform": "external",
                        "title": "Arsenal vs Chelsea | Highlights",
                        "published_at": "2026-12-07T22:30:00Z",
                        "duration_seconds": 300,
                        "embeddable": False,
                        "watch_url": "https://www.miguvideo.com/p/detail/12345",
                        "thumbnail_url": "https://i0.hdslb.com/bfs/archive/1.jpg",
                    }
                ]
            }

        cn_vids = fetch_channel_videos_china(
            fake_cn_get, "migu:football", "cn-key", since=KICKOFF, api_base="https://partner.example/api"
        )
        self.assertEqual(len(cn_vids), 1)
        self.assertEqual(cn_vids[0].platform, "external")
        self.assertEqual(cn_vids[0].region_allowed, ("CN",))
        self.assertFalse(cn_vids[0].embeddable)
        self.assertEqual(cn_vids[0].source, "china_api")

    def test_a_video_s_length_only_ever_rules_it_out(self):
        # A pass asks for the lengths of a channel's videos only when a title, without them, is that of a match in need: the
        # matches found with the lengths have to be among those found without.
        rnd = random.Random(26)
        fixtures = [_fixture(), _fixture(match_id=102, kickoff_at=KICKOFF - timedelta(days=4), home_name="FC Barcelona", away_name="Real Madrid"),
                    _fixture(match_id=103, home_name="Sevilla FC", away_name="Valencia CF")]
        titles = ("Real Madrid 2-1 FC Barcelona | Highlights", "Real Madrid vs FC Barcelona | Highlights", "Real Madrid - FC Barcelona",
                  "FC Barcelona vs Real Madrid | Extended Highlights", "Sevilla 2-1 Valencia", "Sevilla FC v Valencia CF | Jornada 17", "Press conference")
        found = 0
        for _ in range(400):
            videos = [_video(video_id=f"Video{i:06d}", title=rnd.choice(titles), description=rnd.choice(("", "Highlights", "#shorts")),
                             published_at=KICKOFF + timedelta(hours=rnd.uniform(-90, 90)), embeddable=rnd.random() < 0.8,
                             duration_seconds=rnd.choice((None, 20, 80, 100, 200, 1300, 2300, 5000))) for i in range(rnd.randint(1, 4))]
            listed = [replace(video, duration_seconds=None, embeddable=True) for video in videos]
            matches = match_videos_to_fixtures(videos, fixtures).keys()
            self.assertLessEqual(matches, match_videos_to_fixtures(listed, fixtures).keys())
            found += len(matches)
        self.assertGreater(found, 100)

    def test_refresh_keeps_covered_fixtures_in_ambiguity_guard_and_honors_time_budget(self):
        earlier = _fixture(
            match_id=701,
            competition_key=highlights_catalog.PREMIER_LEAGUE,
            kickoff_at=KICKOFF - timedelta(days=4),
            home_name="Chelsea FC",
            away_name="Arsenal FC",
            home_score=1,
            away_score=1,
        )
        later = _fixture(
            match_id=702,
            competition_key=highlights_catalog.PREMIER_LEAGUE,
            kickoff_at=KICKOFF,
            home_name="Arsenal FC",
            away_name="Chelsea FC",
            home_score=2,
            away_score=0,
        )
        ambiguous_vid = _video(
            video_id="AmbVid00001",
            title="Arsenal vs Chelsea | Highlights",
            published_at=KICKOFF + timedelta(hours=3),
            region_allowed=("GB",),
        )
        ch = next(c for c in highlights_catalog.CATALOG if c.channel_key == "gb_sky_sports_pl")

        class FakeCursor:
            rowcount = 1
            def fetchone(self):
                return None

        class FakeConn:
            def __init__(self):
                self.inserts = []
            def transaction(self):
                return nullcontext()
            def execute(self, sql, params=None):
                if "INSERT INTO core.match_highlights" in sql:
                    self.inserts.append(params)
                return FakeCursor()

        conn = FakeConn()
        with (
            patch.object(highlights, "CATALOG", (ch,)),
            patch.object(highlights, "sync_catalog", return_value={ch.channel_key: (ch.youtube_channel_id, None)}),
            patch.object(
                highlights,
                "load_recent_fixtures",
                return_value=([earlier, later], {702: {f"{ch.channel_key}:youtube_api"}}),
            ),
            patch.object(highlights, "fetch_channel_videos_api", return_value=[ambiguous_vid]),
        ):
            res = highlights.refresh(conn, lambda *a, **kw: {}, now=NOW, api_key="fake-key")
        self.assertEqual(res["written"], 0)
        self.assertEqual(conn.inserts, [], "Scoreless highlight of already-covered match 702 must NOT misassign to match 701")
        self.assertFalse(res["incomplete"])

        # Per-pass time budget stops cleanly before polling channels when exhausted.
        conn2 = FakeConn()
        ticks = iter([100.0, 200.0])
        with (
            patch.object(highlights, "CATALOG", (ch,)),
            patch.object(highlights, "sync_catalog", return_value={ch.channel_key: (ch.youtube_channel_id, None)}),
            patch.object(highlights, "load_recent_fixtures", return_value=([earlier], {})),
        ):
            budget_res = highlights.refresh(
                conn2, lambda *a, **kw: {}, now=NOW, api_key="fake-key", max_seconds=10.0, monotonic=lambda: next(ticks)
            )
        self.assertEqual(budget_res["channels"], 0)
        self.assertTrue(budget_res["incomplete"])


@required(DSN and psycopg, "requires a disposable local sources DB (VEGA_V2_SOURCES_TEST_DSN) and psycopg")
class SyncCatalogTest(unittest.TestCase):
    """The catalogue written to core.highlight_channels at every pass (every 30 minutes), under the collector's role."""

    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("dedicated local sources DB required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)

    def sync(self, catalog, now):
        self.db.execute("SET ROLE vega_collect")
        try:
            with patch.object(highlights, "CATALOG", catalog):
                return highlights.sync_catalog(self.db, now)
        finally:
            self.db.execute("RESET ROLE")

    def held(self):
        """{channel: its row}, its version included: equal before and after a pass that does not write it."""
        return {r[0]: r for r in self.db.execute(
            "SELECT c.channel_key, ctid::text, xmin::text, c.* FROM core.highlight_channels c ORDER BY channel_key").fetchall()}

    def test_a_catalogue_already_held_is_not_written_again(self):
        x = self.db.execute
        # A channel the catalogue knows by its handle alone: refresh() finds its id, and only the base keeps it.
        by_handle = replace(highlights.CATALOG[0], youtube_channel_id=None)
        catalog = (by_handle, *highlights.CATALOG[1:])
        first = self.sync(catalog, NOW)
        self.assertEqual(first, {ch.channel_key: (ch.youtube_channel_id, None) for ch in catalog})
        found = "UC" + "x" * 22
        x("""UPDATE core.highlight_channels SET youtube_channel_id = %s, platform_channel_id = 'found', last_checked_at = %s
             WHERE channel_key = %s""", (found, NOW, by_handle.channel_key))
        no_handle = next(ch.channel_key for ch in catalog if ch.youtube_handle is None)
        x("UPDATE core.highlight_channels SET youtube_handle = '@found' WHERE channel_key = %s", (no_handle,))
        held = self.held()
        # The same catalogue half an hour later: no row written, what the catalogue leaves empty kept, every id returned.
        second = self.sync(catalog, NOW + timedelta(minutes=30))
        self.assertEqual(self.held(), held)
        self.assertEqual(second, {**first, by_handle.channel_key: (found, NOW)})
        # A release changes one channel: its row alone is written.
        third = self.sync((replace(by_handle, priority=by_handle.priority + 1), *catalog[1:]), NOW + timedelta(hours=1))
        self.assertEqual({k for k, row in self.held().items() if row != held[k]}, {by_handle.channel_key})
        self.assertEqual(third, second)
        self.assertEqual(
            x("""SELECT youtube_channel_id, platform_channel_id, priority, last_checked_at, updated_at FROM core.highlight_channels
                 WHERE channel_key = %s""", (by_handle.channel_key,)).fetchone(),
            (found, "found", by_handle.priority + 1, NOW, NOW + timedelta(hours=1)))


@required(DSN and psycopg, "requires a disposable local sources DB (VEGA_V2_SOURCES_TEST_DSN) and psycopg")
class LookTest(unittest.TestCase):
    """Between two whole passes, a look every few minutes for the matches just played (Worker.match_highlights), under the
    collector's role; YouTube is simulated, its requests counted."""

    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("dedicated local sources DB required")

    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.uploads, self.requests, self.refused = [], [], False
        self.db.execute("INSERT INTO core.seasons(id, label) VALUES (2026, '2026/2027') ON CONFLICT DO NOTHING")
        self.db.execute("SET ROLE vega_collect")
        environ = patch.dict(os.environ, {"V2_YOUTUBE_API_KEY": "fake"})
        environ.start()
        self.addCleanup(environ.stop)
        self.start = KICKOFF + timedelta(hours=2)
        self.now = self.start
        self.worker = Worker(Store(self.db), None, clock=lambda: self.now, source_get=self.youtube)

    def match(self, league, home, away, kickoff=KICKOFF):
        x = self.db.execute
        held = x("SELECT entity_id FROM core.provider_ids WHERE provider = 'pitchapi' AND entity_type = 'competition' AND provider_key = %s",
                 (league,)).fetchone()
        if held is None:
            held = x("INSERT INTO core.competitions(name) VALUES (%s) RETURNING id", (league,)).fetchone()
            x("INSERT INTO core.provider_ids(provider, entity_type, provider_key, entity_id) VALUES ('pitchapi', 'competition', %s, %s)", (league, *held))
            x("INSERT INTO core.competition_seasons(competition_id, season_id, native_label) VALUES (%s, 2026, '2026/2027')", held)
        teams = [x("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0] for name in (home, away)]
        return x("""INSERT INTO core.matches(season_id, competition_season_id, home_team_id, away_team_id, home_score, away_score, kickoff_at,
                      match_date, status, source)
                    SELECT 2026, id, %s, %s, 2, 1, %s, %s, 'finished', 'pitchapi' FROM core.competition_seasons WHERE competition_id = %s
                    RETURNING id""", (*teams, kickoff, kickoff.date(), *held)).fetchone()[0]

    def youtube(self, url, **_kwargs):
        self.requests.append(url)
        if self.refused:
            raise SourceError("HTTP_403")
        query = parse_qs(urlparse(url).query)
        iso = "%Y-%m-%dT%H:%M:%SZ"
        out = [u for u in sorted(self.uploads, key=lambda u: u[2], reverse=True) if u[2] <= self.now]
        if "/playlistItems?" in url:
            return {"items": [{"snippet": {"title": title}, "contentDetails": {"videoId": video, "videoPublishedAt": at.strftime(iso)}}
                              for channel, video, at, title, _ in out if "UU" + channel[2:] == query["playlistId"][0]]}
        return {"items": [{"id": video, "snippet": {"title": title, "publishedAt": at.strftime(iso)}, "contentDetails": {"duration": f"PT{seconds}S"},
                           "status": {"privacyStatus": "public"}} for _, video, at, title, seconds in out if video in query["id"][0].split(",")]}

    def tick(self, minutes):
        """The media child's turn, so many minutes after the first: the requests it made."""
        self.now, self.requests = self.start + timedelta(minutes=minutes), []
        self.worker.match_highlights()
        return len(self.requests)

    def lists(self, channel):
        """How many times the last turn asked for the channel's videos."""
        return sum("/playlistItems?" in url and "UU" + channel.youtube_channel_id[2:] in url for url in self.requests)

    def among_others(self, channel):
        """The catalogue, reduced to the channel and six others without a match's video: a look may ask what the whole pass
        spares on those."""
        others = [ch for ch in highlights.CATALOG if ch.platform == "youtube" and highlights_catalog.LALIGA in ch.competitions and ch != channel]
        self.uploads += [(ch.youtube_channel_id, f"Press{i:06d}", self.start - timedelta(minutes=30), "Press conference", 300)
                         for i, ch in enumerate(others[:6])]
        return patch.object(highlights, "CATALOG", (channel, *others[:6]))

    def press(self):
        """Every channel has published, and nothing about a match."""
        self.uploads += [(ch.youtube_channel_id, f"Press{i:06d}", self.start - timedelta(minutes=30), "Press conference", 300)
                         for i, ch in enumerate(highlights.CATALOG) if ch.platform == "youtube"]

    def kept(self):
        return self.db.execute("SELECT match_id, video_id FROM core.match_highlights ORDER BY 1, 2").fetchall()

    def test_the_video_of_a_match_just_played_does_not_wait_for_the_next_pass(self):
        channel = next(ch for ch in highlights.CATALOG if ch.channel_key == "global_laliga")
        match = self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona")
        title = "Real Madrid 2-1 FC Barcelona | "
        self.uploads = [(channel.youtube_channel_id, "ShortVideo1", self.start + timedelta(minutes=2), title + "Highlights", 120),
                        (channel.youtube_channel_id, "Interview01", self.start + timedelta(minutes=8), "Press conference", 300),
                        (channel.youtube_channel_id, "LongVideo01", self.start + timedelta(minutes=12), title + "Extended Highlights", 700),
                        (channel.youtube_channel_id, "MadridOther", self.start + timedelta(minutes=50), title + "Highlights", 130)]
        with self.among_others(channel):
            self.tick(0)
            self.assertEqual(self.kept(), [])
            self.tick(5)
            self.assertEqual(self.kept(), [(match, "ShortVideo1")])
            # Found: not asked for again until the whole pass, which chooses among all those out by then, as it would alone.
            self.tick(10)
            self.assertEqual(self.lists(channel), 0)
            checked = "SELECT DISTINCT last_checked_at FROM core.highlight_channels"
            self.assertEqual(self.db.execute(checked).fetchone()[0], self.start)
            self.tick(31)
            self.assertEqual(self.kept(), [(match, "LongVideo01")])
            for minutes in (36, 62):
                self.tick(minutes)
                self.assertEqual(self.lists(channel), 0)
            self.assertEqual(self.kept(), [(match, "LongVideo01")])

    def test_a_video_taken_down_before_the_whole_pass_goes(self):
        channel = next(ch for ch in highlights.CATALOG if ch.channel_key == "global_laliga")
        self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona")
        found = (channel.youtube_channel_id, "TakenDown01", self.start + timedelta(minutes=2), "Real Madrid 2-1 FC Barcelona | Highlights", 300)
        other = (channel.youtube_channel_id, "Interview01", self.start, "Press conference", 300)
        with self.among_others(channel):
            self.uploads.append(other)
            self.tick(0)
            self.uploads.append(found)
            self.tick(5)
            self.assertEqual(len(self.kept()), 1)
            self.uploads.remove(found)
            self.tick(31)
            self.assertEqual(self.kept(), [])

    def _three_channels(self):
        self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona")
        channel = next(ch for ch in highlights.CATALOG if ch.channel_key == "global_laliga")
        others = [ch for ch in highlights.CATALOG if ch.platform == "youtube"
                  and highlights_catalog.LALIGA in ch.competitions and ch != channel]
        patcher = patch.object(highlights, "CATALOG", (channel, *others[:2]))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.press()
        self.uploads.append((channel.youtube_channel_id, "ShortVideo1", self.start + timedelta(minutes=2),
                             "Real Madrid 2-1 FC Barcelona | Highlights", 120))
        return channel

    def _requests_for_look(self, retry):
        from collections import Counter
        from vega.sources.http import json_getter

        self._three_channels()
        sends = Counter()

        class Reply:
            headers = {}

            def __init__(self, status, body=None):
                self.status, self.body = status, body

            def read(self, *args):
                return json.dumps(self.body).encode()

            def close(self):
                pass

            def release_conn(self):
                pass

        def send(verb, url, **kwargs):
            sends[url] += 1
            if retry and self.now > self.start and sends[url] == (1 if "/videos?" in url else 2):
                return Reply(503)
            return Reply(200, self.youtube(url))

        self.worker.source_get = get = json_getter(interval=0, retries=1, timeout=10, sleep=lambda _: None)
        get.pool.request = send
        for channel in highlights.CATALOG:
            fetch_channel_videos_api(get, channel.youtube_channel_id, "fake", since=self.start - timedelta(days=7))
        baseline = sum(sends.values())
        sends.clear()
        self.tick(0)
        first = sum(sends.values())
        room = self.worker._highlights_room
        self.assertEqual((baseline, first, room), (6, 3, 3))
        self.tick(5)
        total = sum(sends.values())
        self.assertEqual(total - first, room - self.worker._highlights_room)
        self.assertLessEqual(total, baseline)
        self.assertEqual((total, len(self.kept())), (6, 0) if retry else (5, 1))
        self.tick(10)
        self.assertEqual(sum(sends.values()), total)

    def test_every_retry_is_charged_before_the_detail_is_sent(self):
        self._requests_for_look(True)

    def test_video_success_still_needs_just_one_list_and_one_detail(self):
        self._requests_for_look(False)

    def test_overlapping_looks_cannot_both_spend_the_same_allowance(self):
        from concurrent.futures import ThreadPoolExecutor

        self._three_channels()
        self.tick(0)
        sent = []

        def overlap(url):
            sent.append(url)
            if len(sent) == 1:
                with ThreadPoolExecutor(1) as pool:
                    pool.submit(self.worker.match_highlights).result(timeout=5)
            return self.youtube(url)

        self.worker.source_get = overlap
        self.tick(5)
        self.assertEqual(len(sent), 2)
        self.assertEqual(self.worker._highlights_room, 1)

    def _served_highlights(self):
        self.db.execute("RESET ROLE")
        try:
            key, = self.db.execute("SELECT api.public_id('match',id) FROM core.matches").fetchone()
        finally:
            self.db.execute("SET ROLE vega_collect")
        query = json.dumps([{"path": f"/api/matches/{key}/highlights"}])
        result = subprocess.run(["node", str(ROOT / "tests" / "read_http.mjs"), DSN, query],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        served, = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual((served["status"], served["conditional"]), (200, 304))
        return [v["video_id"] for v in served["body"]["data"]["highlights"]]

    def test_rechecked_video_can_lose_permission_even_when_its_confidence_falls(self):
        self._three_channels()
        self.tick(0)
        self.tick(5)
        read = "SELECT video_id, embeddable, region_blocked FROM core.match_highlights"
        self.assertEqual(self.db.execute(read).fetchall(), [("ShortVideo1", True, None)])

        def restrict(url):
            body = self.youtube(url)
            if "/videos?" in url:
                for item in body["items"]:
                    item["status"]["embeddable"] = False
                    item["contentDetails"]["regionRestriction"] = {"blocked": ["FR"]}
            return body

        self.worker.source_get = restrict
        self.tick(31)
        self.tick(62)
        self.assertEqual(self.db.execute(read).fetchall(), [("ShortVideo1", False, ["FR"])])

    def test_match_page_stamp_distinguishes_allowed_and_blocked_territories(self):
        from vega.match_pages import stamps

        self._three_channels()
        self.tick(0)
        self.tick(5)
        mid, _ = self.kept()[0]
        self.db.execute("RESET ROLE")
        # Set up a page the keeper can retain after the simulated video clock has finished.
        self.db.execute("SELECT core.ensure_season_partitions(season_id) FROM core.matches WHERE id = %s", (mid,))
        self.db.execute("UPDATE core.matches SET kickoff_at = now() - interval '1 day' WHERE id = %s", (mid,))
        self.db.execute("""INSERT INTO core.match_coverage(season_id, match_id, events)
                           SELECT season_id, id, 'ok' FROM core.matches WHERE id = %s""", (mid,))
        mark = lambda: stamps(self.db, [mid])[mid][3]
        original = mark()
        self.db.execute("UPDATE core.match_highlights SET region_allowed='{FR}'")
        allowed = mark()
        self.db.execute("UPDATE core.match_highlights SET region_allowed=NULL, region_blocked='{FR}'")
        blocked = mark()
        self.assertEqual(len({original, allowed, blocked}), 3)
        self.db.execute("UPDATE core.match_highlights SET fetched_at=fetched_at + interval '1 hour'")
        self.assertEqual(mark(), blocked)

    @required(shutil.which("node") and (ROOT / "api/node_modules/pg").is_dir(), "requires node and backend/api/node_modules")
    def test_empty_list_confirms_with_video_id_and_recovers_after_an_outage(self):
        channel = self._three_channels()
        self.tick(0)
        self.tick(5)
        self.assertEqual(self._served_highlights(), ["ShortVideo1"])
        self.uploads = [u for u in self.uploads if u[0] != channel.youtube_channel_id]

        def outage(url):
            if "/videos?" in url:
                raise SourceError("HTTP_503")
            return self.youtube(url)

        self.worker.source_get = outage
        self.tick(31)
        self.assertEqual(self._served_highlights(), ["ShortVideo1"])
        self.worker = Worker(Store(self.db), None, clock=lambda: self.now, source_get=self.youtube)
        self.tick(62)
        self.assertTrue(any("ShortVideo1" in url for url in self.requests))
        self.assertEqual(self._served_highlights(), [])
        self.tick(93)
        self.assertEqual(self.kept(), [])
        self.assertFalse(any("ShortVideo1" in url for url in self.requests))

    def test_confirmed_uploads_leave_a_full_verification_queue_even_with_the_same_time(self):
        channel = self._three_channels()
        self.match(highlights_catalog.LALIGA, "Sevilla FC", "Valencia CF")
        self.uploads.append((channel.youtube_channel_id, "NewUpload01", self.start + timedelta(minutes=2),
                             "Sevilla FC 2-1 Valencia CF | Highlights", 300))
        self.tick(0)
        self.tick(5)
        self.assertEqual(len(self.kept()), 2)
        with patch.object(highlights, "YOUTUBE_BATCH", 1):
            ids = []
            for minute in (31, 62, 93):
                self.tick(minute)
                ids += [parse_qs(urlparse(url).query)["id"][0] for url in self.requests if "/videos?" in url]
            self.assertCountEqual(ids, ["ShortVideo1", "NewUpload01"])
        self.assertEqual(len(self.kept()), 2)

    def test_listing_omission_alone_does_not_remove_a_public_video(self):
        self._three_channels()
        self.tick(0)
        self.tick(5)
        self.worker.source_get = lambda url: {"items": []} if "/playlistItems?" in url else self.youtube(url)
        self.tick(31)
        self.assertTrue(any("ShortVideo1" in url for url in self.requests))
        self.assertEqual(len(self.kept()), 1)
        self.tick(62)
        self.assertFalse(any("ShortVideo1" in url for url in self.requests))

    def test_a_look_is_bounded_and_stops_when_youtube_refuses(self):
        self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona")
        self.match(highlights_catalog.SERIE_A, "Torino FC", "Cagliari Calcio", KICKOFF - timedelta(hours=20))
        channels = [ch for ch in highlights.CATALOG if ch.platform == "youtube" and highlights_catalog.LALIGA in ch.competitions]
        self.assertGreater(len(channels), highlights.LOOK_CHANNELS)
        self.press()
        self.assertGreater(self.tick(0), highlights.LOOK_CHANNELS * 2)
        # One request a channel, whatever else it published; each look takes the channels the others left.
        asked = []
        for minutes in (5, 10):
            self.assertEqual(self.tick(minutes), highlights.LOOK_CHANNELS)
            asked += [parse_qs(urlparse(url).query)["playlistId"][0] for url in self.requests]
        self.assertEqual(len(set(asked)), min(len(channels), 2 * highlights.LOOK_CHANNELS))
        self.assertLessEqual(set(asked), {"UU" + ch.youtube_channel_id[2:] for ch in channels})
        # The day's allowance spent: one request says so, then none, and the whole pass goes on.
        self.refused, room = True, self.worker._highlights_room
        self.assertEqual(self.tick(15), 1)
        self.assertEqual(self.worker._highlights_room, room - 2)  # one that fails may have been made twice (json_getter)
        self.assertEqual(self.tick(20), 0)
        self.assertGreater(self.tick(31), 1)
        self.refused = False
        self.assertEqual(self.tick(36), 0)
        # Without a key, whole passes alone.
        self.worker._highlights_look = None
        with patch.dict(os.environ, {"V2_YOUTUBE_API_KEY": ""}):
            self.assertEqual(self.tick(41), 0)
        # Long after the match, whole passes alone.
        self.tick(100)
        self.assertEqual(self.tick(105), 0)

    def test_youtube_is_never_asked_more_than_by_whole_passes_alone(self):
        # We do not know how much of the day's allowance is left: at any time of the day the looks and the passes together have
        # asked no more than the passes that asked, each time, for the list of a channel and the lengths of its videos.
        self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona")
        self.match(highlights_catalog.LALIGA, "Sevilla FC", "Valencia CF", KICKOFF + timedelta(hours=2))
        self.press()
        titles = ("Real Madrid 2-1 FC Barcelona | Highlights", "Sevilla FC 2-1 Valencia CF | Highlights")
        laliga = [ch for ch in highlights.CATALOG if ch.platform == "youtube" and highlights_catalog.LALIGA in ch.competitions]
        self.uploads += [(ch.youtube_channel_id, f"Video{i:02d}{j:04d}", self.start + timedelta(minutes=7 * i + 120 * j), title, 300)
                         for i, ch in enumerate(laliga[::2]) for j, title in enumerate(titles)]
        made = alone = looks = 0
        for minutes in range(0, 300, 5):
            whole = self.worker._highlights is None or self.start + timedelta(minutes=minutes) >= self.worker._highlights + highlights.EVERY
            asked = self.tick(minutes)
            made += asked
            alone += 2 * sum("/playlistItems?" in url for url in self.requests) if whole else 0
            looks += 0 if whole else asked
            self.assertLessEqual(made, alone, minutes)
        self.assertGreater(looks, 50)
        self.assertEqual(len(self.kept()), 2 * len(laliga[::2]))

    def test_what_was_spared_is_not_kept_for_the_next_day_nor_by_a_new_process(self):
        self.start = datetime(2026, 12, 8, 7, 40, tzinfo=timezone.utc)  # 20 minutes before the allowance starts again
        self.match(highlights_catalog.LALIGA, "Real Madrid", "FC Barcelona", self.start - timedelta(hours=2))
        self.press()
        self.tick(0)
        self.assertGreater(self.tick(5), 0)
        self.assertEqual(self.tick(21), 0)
        self.tick(31)
        self.assertGreater(self.tick(36), 0)
        again = Worker(Store(self.db), None, clock=lambda: self.now, source_get=self.youtube)
        again._highlights, self.worker = self.worker._highlights, again
        self.assertEqual(self.tick(41), 0)
        for before in (datetime(2026, 7, 10, 6, 59, tzinfo=timezone.utc), datetime(2026, 12, 10, 7, 59, tzinfo=timezone.utc)):
            self.assertNotEqual(highlights.allowance_day(before), highlights.allowance_day(before + timedelta(minutes=1)))
            self.assertEqual(highlights.allowance_day(before - timedelta(minutes=50)), highlights.allowance_day(before))


if __name__ == "__main__":
    unittest.main()
