"""Recover a reviewed missing opening round from reports already in the database.

An edition need not be over. Only an unclaimed, completed game preceding its
first native result can be added. Future dates and every result, including
awards, are covered by the same independently checked calendar digest.
"""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path

from . import lock_scope
from .historical_league_results import Conflict, _apply, _confirmed_clubs, require
from .league_archives import _calendar, _digest
from ..match_reports import CODES, CLUB_RESULTS, MIN_AGE
from ..models import _is_league
from ..panna.native_identity import _identity_holds
from ..store import Store


def _edition(conn, review, lock):
    competition = review["competition"]
    require(review["code"] in CODES.get(competition, ()), "competition code")
    matches = conn.execute("""
        SELECT s.id, s.season_id, coalesce(q.provider_key, 'l_v' || lpad(c.id::text,7,'0')),
               c.kind::text,c.name,c.country_code
        FROM core.competitions c JOIN core.competition_seasons s ON s.competition_id=c.id
        JOIN core.provider_ids p ON p.entity_type='competition' AND p.entity_id=c.id
             AND p.provider='opta' AND p.is_current
        LEFT JOIN core.provider_ids q ON q.entity_type='competition' AND q.entity_id=c.id
             AND q.provider='pitchapi' AND q.is_current
        WHERE p.provider_key=%s AND s.season_id=%s
          AND s.archive_key IS NULL AND s.cup_key IS NULL
          AND NOT EXISTS (SELECT 1 FROM ops.identity_blocked_entities b
                          WHERE b.entity_type='competition' AND b.entity_id=c.id)
        """ + (" FOR SHARE OF c,s,p" if lock else ""), (competition, review["year"])).fetchall()
    require(len(matches) == 1 and matches[0][2] == review["league"] and _is_league(*matches[0][3:]), "edition")
    return (*matches[0][:2], "opta")


def _plan(conn, review, edition, lock, today):
    ed, sid, _ = edition
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
    games = _calendar(conn, ed, ed, sid, lock)
    native = {g["id"]: g for g in games if g["opta"] and not g["reviewed"]}
    require(native, "missing calendar")
    team = dict(conn.execute("""
        SELECT t.id,p.provider_key FROM core.team_seasons ts JOIN core.teams t ON t.id=ts.team_id
        JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id AND p.provider='opta' AND p.is_current
        WHERE ts.competition_season_id=%s AND t.merged_into IS NULL
        """ + (" FOR SHARE OF t,ts,p" if lock else ""), (ed,)).fetchall())
    entries, occupied, stored = [], set(), {}
    def record(day, h, a, status, hs, gs):
        require(day and h in team and a in team and h != a, "clubs")
        require((day, h) not in occupied and (day, a) not in occupied, "occupied date")
        occupied.update(((day, h), (day, a)))
        entries.append(" ".join("-" if x is None else str(x) for x in (day, team[h], team[a], status, hs, gs)))

    for game in games:
        require(not game["date_unverified"] and game["home_penalty_score"] is None
                and game["away_penalty_score"] is None and not game["archive_key"], "uncertain calendar")
        record(*(game[k] for k in ("day", "h", "a", "status", "hs", "gs")))
        if game["reviewed"]:
            stored[game["reviewed"]] = game
    first = min(g["day"] for g in native.values())
    reports = conn.execute("""
        SELECT game_key,played_on,home_club,away_club,home_score,away_score,minutes,shoot_out,match_id
        FROM ops.provider_games WHERE competition_code=%s AND season_year=%s
        ORDER BY game_key""" + (" FOR SHARE" if lock else ""), (review["code"], sid)).fetchall()
    by_key, evidence = {}, defaultdict(list)
    for row in reports:
        key, day, h, a, hs, gs, minutes, pens, mid = row
        by_key[key] = row
        if mid not in native:
            continue
        game = native[mid]
        require(game["status"] in ("finished", "awarded") and abs((game["day"] - day).days) <= 1
                and hs is not None and gs is not None and (game["hs"], game["gs"]) == (hs, gs), "report conflict")
        evidence[h].append(game["h"])
        evidence[a].append(game["a"])
    owners = {key: ids[0] for key, ids in evidence.items() if len(ids) >= CLUB_RESULTS and len(set(ids)) == 1}
    require(len(set(owners.values())) == len(owners), "ambiguous club")
    clubs = _identity_holds(conn, "team")
    holds = _identity_holds(conn, "match")
    confirmed = _confirmed_clubs(conn)
    additions = []
    for key in review["reports"]:
        require(key in by_key, "missing report")
        _, day, h, a, hs, gs, minutes, pens, mid = by_key[key]
        require(day < first and day + MIN_AGE <= today and minutes == 90 and not pens and
                None not in (hs, gs) and min(hs, gs) >= 0, "not a settled opening fixture")
        home, away = owners.get(h), owners.get(a)
        for club in (home, away):
            require(club in team and (not clubs.blocked(team[club], club)
                    or (team[club], club) in confirmed), "unconfirmed club")
        sheet = f"league-sheet:report:{key}"
        require(("vega", sheet) not in holds.provider_keys, "disputed report")
        if sheet in stored:
            game = stored[sheet]
            require(mid in (None, game["id"]) and game["id"] not in holds.blocked_entities and
                    (game["day"], game["h"], game["a"], game["status"], game["hs"], game["gs"]) ==
                    (day, home, away, "finished", hs, gs), "reassigned report")
            continue
        require(mid is None and not conn.execute("""SELECT 1 FROM core.provider_ids
            WHERE entity_type='match' AND provider='vega' AND provider_key=%s""", (sheet,)).fetchone(), "prior claim")
        record(day, home, away, "finished", hs, gs)
        values = dict(status="finished", match_date=day, home_score=hs, away_score=gs)
        additions.append((sheet, {}, None, home, away, values))
    require(_digest(entries) == review["calendar"], "calendar")
    return additions


def repair(conn, *, league, season, dry_run, at_most):
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    reviews = json.loads((Path(__file__).parent / "data/league_reports.json").read_text())
    scope = [r for r in reviews if (r["league"], r["year"]) == (league, season)]
    if len(scope) != 1 or (not dry_run and (not at_most or at_most < 1)):
        return result | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return result | {"status": "busy"}
            lock_scope(conn, "sportscore", "standings:" + league)
            edition = _edition(conn, scope[0], not dry_run)
            now = conn.execute("SELECT now()").fetchone()[0]
            plan = _plan(conn, scope[0], edition, not dry_run, now.date())
            result["matches"] = len(plan)
            if dry_run or not plan:
                return result
            if len(plan) > at_most:
                return result | {"status": "over_limit"}
            store = Store(conn)
            for change in plan:
                _apply(conn, store, edition, change, now)
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(plan)}
    except Conflict as exc:
        return result | {"status": "conflict", "reason": str(exc)}
