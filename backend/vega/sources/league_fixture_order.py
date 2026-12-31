"""Align confirmed home and away sides without changing match or club keys.

The league calendar and the received fixture file must agree. A newer release,
a new owner or a side-dependent fact that cannot be safely moved stops the batch.
"""
from collections import Counter
import json
from pathlib import Path

from . import lock_scope
from .historical_league_results import Conflict, require
from .league_archives import _calendar
from ..match_reports import _CLUBS
from ..models import _is_league
from ..panna.native_identity import _identity_holds
from ..store import Store


def _edition(conn, review, lock):
    digest = conn.execute("""
        SELECT 'sha256:' || asset_sha256 FROM ops.panna_sync_state
        WHERE release_tag='opta-latest' AND asset_name='opta_fixtures.parquet'
          AND status='ok' AND completed_at IS NOT NULL
        """ + (" FOR SHARE" if lock else "")).fetchall()
    require(digest == [(review["source"],)], "fixture release")
    rows = conn.execute("""
        SELECT s.id, coalesce(q.provider_key,'l_v' || lpad(c.id::text,7,'0')), c.kind::text,c.name,c.country_code
        FROM core.competitions c JOIN core.competition_seasons s ON s.competition_id=c.id
        JOIN core.provider_ids p ON p.entity_type='competition' AND p.entity_id=c.id
             AND p.provider='opta' AND p.is_current
        LEFT JOIN core.provider_ids q ON q.entity_type='competition' AND q.entity_id=c.id
             AND q.provider='pitchapi' AND q.is_current
        WHERE p.provider_key=%s AND s.season_id=%s AND s.archive_key IS NULL AND s.cup_key IS NULL
          AND NOT EXISTS (SELECT 1 FROM ops.identity_blocked_entities b
                          WHERE b.entity_type='competition' AND b.entity_id=c.id)
        """ + (" FOR SHARE OF c,s,p" if lock else ""), (review["opta"], review["season"])).fetchall()
    require(len(rows) == 1 and rows[0][1] == review["league"] and _is_league(*rows[0][2:]), "edition")
    return rows[0][0]


def _details(conn, sid, game, played, lock):
    mid, home, away = game["id"], game["h"], game["a"]
    row = conn.execute("""
        SELECT m.home_score_ht,m.away_score_ht
        FROM core.matches m WHERE m.season_id=%s::smallint AND m.id=%s AND m.source='opta'
          AND (m.first_finished_at IS NOT NULL)=%s AND m.leg IS NULL AND NOT coalesce(m.has_playoff,false)
          AND m.home_team_name IS NULL AND m.away_team_name IS NULL
          AND m.home_score_90 IS NULL AND m.away_score_90 IS NULL AND m.home_score_et IS NULL AND m.away_score_et IS NULL
          AND NOT EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id
                          AND (p.provider<>'opta' OR NOT p.is_current))
          AND NOT EXISTS (SELECT 1 FROM core.match_score_selections WHERE match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations WHERE match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.league_match_links WHERE match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_redirects WHERE old_match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.team_side_corrections WHERE match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.market_odds WHERE match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_h2h WHERE season_id=m.season_id AND match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_h2h_meetings WHERE season_id=m.season_id AND match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_odds WHERE season_id=m.season_id AND match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.understat_match_stats WHERE season_id=m.season_id AND match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_actions WHERE season_id=m.season_id AND match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_events e WHERE e.season_id=m.season_id AND e.match_id=m.id
                          AND (e.score_home IS NOT NULL OR e.score_away IS NOT NULL OR m.status<>'finished'
                               OR e.team_id NOT IN (m.home_team_id,m.away_team_id)))
          AND NOT EXISTS (SELECT 1 FROM core.lineups l WHERE l.season_id=m.season_id AND l.match_id=m.id
                          AND (m.status<>'finished' OR l.team_id NOT IN (m.home_team_id,m.away_team_id)))
        """ + (" FOR UPDATE OF m" if lock else ""), (sid, mid, played)).fetchone()
    require(row, f"protected match {mid}")
    # A linked report remains in its provider's order. Both clubs must explain
    # that order independently for the reader to recover the correct actions.
    reports = conn.execute(f"""
        WITH clubs AS NOT MATERIALIZED ({_CLUBS})
        SELECT h.team,a.team,g.home_score,g.away_score
        FROM ops.provider_games g LEFT JOIN clubs h ON h.club=g.home_club LEFT JOIN clubs a ON a.club=g.away_club
        WHERE g.match_id=%s""" + (" FOR SHARE OF g" if lock else ""), (mid,)).fetchall()
    for h, a, hs, gs in reports:
        scores = (game["hs"], game["gs"]) if h == home else (game["gs"], game["hs"])
        require(played and {h, a} == {home, away} and scores == (hs, gs), f"report {mid}")
    return list(row)


def _plan(conn, review, ed, lock):
    sid = review["season"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
    today = conn.execute("SELECT current_date").fetchone()[0]
    games = _calendar(conn, ed, ed, sid, lock)
    occupied = Counter((g["day"], g[side]) for g in games for side in ("h", "a"))
    native = {g["opta"]: g for g in games if g["opta"]}
    clubs = dict(conn.execute("""
        SELECT p.provider_key,t.id FROM core.team_seasons ts JOIN core.teams t ON t.id=ts.team_id
        JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id AND p.provider='opta' AND p.is_current
        WHERE ts.competition_season_id=%s AND t.merged_into IS NULL
        """ + (" FOR SHARE OF t,ts,p" if lock else ""), (ed,)).fetchall())
    match_holds, team_holds = _identity_holds(conn, "match"), _identity_holds(conn, "team")
    seen, changes = set(), []
    for fixture in review["fixtures"]:
        game = native.get(fixture["key"])
        require(game and game["id"] not in seen and not match_holds.blocked(game["opta"], game["id"]), "match key")
        mid = game["id"]
        seen.add(mid)
        require(not game["archive_key"] and not game["reviewed"] and not game["date_unverified"]
                and game["home_penalty_score"] is None and game["away_penalty_score"] is None
                and str(game["day"]) == fixture["day"], f"calendar {mid}")
        for key in (fixture["home"], fixture["away"]):
            require(key in clubs and not team_holds.blocked(key, clubs[key]), f"club {mid}")
            require(occupied[game["day"], clubs[key]] == 1, f"occupied date {mid}")
        home, away = clubs[fixture["home"]], clubs[fixture["away"]]
        require(home != away and {home, away} == {game["h"], game["a"]}, f"pair {mid}")
        played = fixture["score"] is not None
        require((game["status"] == "finished" and game["day"] <= today) if played else
                (game["status"] == "not_started" and game["day"] > today), f"status {mid}")
        half = _details(conn, sid, game, played, lock)
        order = 1 if home == game["h"] else -1
        require([game["hs"], game["gs"]][::order] == (fixture["score"] or [None, None])
                and half[::order] == (fixture["half"] or [None, None]), f"score {mid}")
        if order == -1:
            changes.append((mid, home, away, played))
    return changes


def _align(conn, store, ed, sid, mid, home, away, played):
    conn.execute("""
        UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id,
            home_score=away_score,away_score=home_score,home_score_ht=away_score_ht,away_score_ht=home_score_ht,
            revision=revision+1,updated_at=now() WHERE season_id=%s::smallint AND id=%s
        """, (sid, mid))
    if not played:
        store._dirty(mid, ed, [(None, home), (None, away)], edition_wide=False, kinds=())
        return
    conn.execute("""
        UPDATE core.lineups SET side=CASE WHEN team_id=%s THEN 'home'::core.side ELSE 'away'::core.side END,updated_at=now()
        WHERE season_id=%s::smallint AND match_id=%s AND ((team_id=%s AND side='away') OR (team_id=%s AND side='home'))
        """, (home, sid, mid, home, away))
    players = conn.execute("""
        SELECT player_id,team_id FROM core.lineup_players WHERE season_id=%s::smallint AND match_id=%s
        """, (sid, mid)).fetchall()
    store._dirty(mid, ed, [(None, home), (None, away), *players])


def repair(conn, *, league, season, dry_run, at_most):
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    reviews = json.loads((Path(__file__).parent / "data/league_fixture_order.json").read_text())
    scope = [r for r in reviews if (r["league"], r["season"]) == (league, season)]
    if len(scope) != 1 or (not dry_run and (not at_most or at_most < 1)):
        return result | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return result | {"status": "busy"}
            lock_scope(conn, "sportscore", "standings:" + league)
            ed = _edition(conn, scope[0], not dry_run)
            changes = _plan(conn, scope[0], ed, not dry_run)
            result["matches"] = len(changes)
            if dry_run or not changes:
                return result
            if len(changes) > at_most:
                return result | {"status": "over_limit"}
            store = Store(conn)
            for change in changes:
                _align(conn, store, ed, season, *change)
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(changes)}
    except Conflict as exc:
        return result | {"status": "conflict", "reason": str(exc)}
