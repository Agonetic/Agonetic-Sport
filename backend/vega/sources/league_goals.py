"""Publish attributed scorer lists for existing reviewed results in closed leagues.

Each report key must already identify the exact dated fixture. A goal records
the credited side (0 home, 1 away), minute, added time, printed name and flag.
Never create a game, resolve a player by name or replace an existing feed.
"""

import json
from pathlib import Path

from . import historical_league_results as historical, lock_scope
from .historical_league_results import Conflict, require
from .league_reports import _calendar_edition
from .season_results import _confirmed_external, _digest
from ..panna.native_identity import _identity_holds
from ..scope import excluded_opta
from ..store import Store

DATA = Path(__file__).parent / "data"


def _events(goals, home, away, hs, gs):
    score, clock, events = [0, 0], (0, 0), []
    for seq, (side, minute, added, name, flag) in enumerate(goals):
        require(
            type(side) is int and side in (0, 1)
            and type(minute) is int and 1 <= minute <= 90
            and type(added) is int and 0 <= added <= 30
            and (not added or minute in (45, 90))
            and clock < (minute, added)
            and isinstance(name, str) and name.isprintable() and name.strip() == name and name
            and flag in (None, "og", "pen"),
            "invalid scorer",
        )
        clock = (minute, added)
        score[side] += 1
        events.append((seq, (home, away)[side], minute, added or None, name,
                       "first_half" if minute <= 45 else "second_half",
                       *score, flag == "og", flag == "pen"))
    require(events and score == [hs, gs], "wrong score")
    return events


def _check(conn, ed, sid, row, goals, holds, lock, *, matchday_key=None):
    day, home, away, hs, gs, url, *_ = row
    source, key = ("open_matchday", matchday_key) if matchday_key else ("vega", "league-sheet:" + url)
    games = conn.execute("""
        SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.home_score, m.away_score, m.home_score_ht, m.away_score_ht
        FROM core.provider_ids p
        JOIN core.matches m ON m.id=p.entity_id AND m.season_id=%s AND m.competition_season_id=%s
        JOIN core.teams h ON h.id=m.home_team_id AND h.merged_into IS NULL
        JOIN core.teams a ON a.id=m.away_team_id AND a.merged_into IS NULL
        WHERE p.entity_type='match' AND p.provider=%s AND p.provider_key=%s AND p.is_current
          AND m.status='finished' AND m.source=p.provider AND m.archive_key IS NULL
          AND m.match_date < CURRENT_DATE AND m.date_unverified IS NOT TRUE
          AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
          AND NOT EXISTS (SELECT 1 FROM core.league_match_links l WHERE l.match_id=m.id)
        """ + (" FOR UPDATE OF m FOR SHARE OF p,h,a" if lock else ""), (sid, ed, source, key)).fetchall()
    require(len(games) == 1, "missing or changed report")
    mid, date, *values, ht_home, ht_away = games[0]
    require(str(date) == day and values == [home, away, hs, gs], "changed result")
    require(mid not in holds.blocked_entities and (source, key) not in holds.provider_keys,
            "disputed report")
    events = _events(goals, home, away, hs, gs)
    for side, recorded in enumerate((ht_home, ht_away)):
        require(recorded is None or recorded == sum(g[0] == side and g[1] <= 45 for g in goals),
                "wrong half-time score")
    owned = conn.execute("""
        SELECT provider FROM ops.family_provenance WHERE match_id=%s AND family='events'
        """ + (" FOR SHARE" if lock else ""), (mid,)).fetchall()
    coverage = conn.execute("""
        SELECT events FROM core.match_coverage WHERE season_id=%s AND match_id=%s
        """ + (" FOR UPDATE" if lock else ""), (sid, mid)).fetchall()
    previous = conn.execute("""
        SELECT seq,team_id,minute,minute_added,player_name,period,score_home,score_away,
               is_own_goal,is_penalty,event_type,player_id,score_disagreement
        FROM core.match_events WHERE season_id=%s AND match_id=%s ORDER BY seq
        """ + (" FOR SHARE" if lock else ""), (sid, mid)).fetchall()
    if owned or previous:
        require(owned == [("vega",)] and coverage == [("ok",)]
                and [r[:10] for r in previous] == events
                and all(r[10] == "goal" and r[11] is None and not r[12] for r in previous),
                "existing events")
        return None
    require(not coverage or coverage == [("pending",)], "unavailable event slot")
    return sid, ed, mid, home, away, events


def _apply(conn, store, sid, ed, mid, home, away, events):
    conn.execute("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'events','vega')", (mid,))
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO core.match_events(season_id,match_id,event_type,seq,team_id,minute,minute_added,player_name,
                                          period,score_home,score_away,is_own_goal,is_penalty)
            VALUES (%s,%s,'goal',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", [(sid, mid, *v) for v in events])
    coverage = conn.execute("""
        INSERT INTO core.match_coverage AS mc(season_id,match_id,events) VALUES (%s,%s,'ok')
        ON CONFLICT (season_id,match_id) DO UPDATE SET events='ok' WHERE mc.events='pending'
        """, (sid, mid))
    require(coverage.rowcount == 1, "concurrent collection")
    conn.execute("UPDATE core.matches SET updated_at=now(),revision=revision+1 WHERE season_id=%s AND id=%s", (sid, mid))
    store._dirty(mid, ed, [(None, home), (None, away)])


def _historical_rows(conn, scope, ed, sid, review, holds, lock):
    """Reuse the original calendar check before crediting an individually restored match."""
    catalog = json.loads((DATA / "historical_league_results.json").read_text())
    matches = [r for r in catalog if r["league"] == scope["league"]
               and r["season"] == f"{sid}/{sid + 1}" and r.get("reference") == review["source"]]
    require(len(matches) == 1, "unreviewed calendar")
    original = matches[0]
    edition = historical._edition(conn, original, lock)
    require(edition == (ed, sid, "pitchapi"), "different calendar")
    # The result repair must be a no-op, including the reviewed sides, kickoff,
    # half-time score and the digest of all the other fixtures in this edition.
    now = conn.execute("SELECT now()").fetchone()[0]
    require(not historical._plan(conn, original, edition, holds, now, lock), "pending result repair")
    keys = {"league-sheet:" + s["evidence"]: s["evidence"]
            for s in original["sheets"] if s["decision"] == "add"}
    return [(str(g["match_date"]), g["home_team_id"], g["away_team_id"],
             g["home_score"], g["away_score"], keys[g["sheet"]])
            for g in historical._schedule(conn, *edition, False) if g["sheet"] in keys]


def repair(conn, *, season, dry_run, at_most, plan_sha256):
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    reviews = [v for v in json.loads((DATA / "league_goals.json").read_text()) if v["year"] == season]
    if not reviews or (not dry_run and not (at_most and 1 <= at_most <= 1000 and plan_sha256)):
        return result | {"status": "invalid_scope"}
    catalog = json.loads((DATA / "season_results.json").read_text())
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return result | {"status": "busy"}
            holds = _identity_holds(conn, "match")
            team_holds = _identity_holds(conn, "team")
            planned, seen = [], set()
            for review in reviews:
                code = review["competition"]
                require(code == "Icelandic_Premier" and not excluded_opta(code)
                        and review["credit"] == "Denis Polsinelli et RSSSF"
                        and review["source"] == f"https://www.rsssf.org/tablesi/ijs{season}.html"
                        and review["sheets"], "unreviewed source")
                candidates = [s for s in catalog if s["competition"] == code and s["year"] == season]
                if "historical_league" in review:
                    require(not candidates, "overlapping calendars")
                    result_set = dict(competition=code, year=season, league=review["historical_league"])
                else:
                    require(len(candidates) == 1, "unreviewed competition")
                    result_set = candidates[0]
                lock_scope(conn, "sportscore", "standings:" + result_set["league"])
                ed, sid, _ = _calendar_edition(conn, result_set | {"closing": True}, not dry_run)
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
                require(conn.execute("""
                    SELECT 1 FROM core.competitions c JOIN core.competition_seasons s ON s.competition_id=c.id
                    WHERE s.id=%s AND c.country_code='ISL' AND NOT c.is_international""", (ed,)).fetchone(),
                        "wrong country")
                if "historical_league" in review:
                    rows = _historical_rows(conn, result_set, ed, sid, review,
                                            {"match": holds, "team": team_holds}, not dry_run)
                else:
                    rows = result_set["results"]
                reports = {row[5]: row for row in rows}
                require(len(reports) == len(rows), "duplicate report")
                participants = {team for row in reports.values() if row[5] in review["sheets"] for team in row[1:3]}
                for team, pin in result_set.get("resolved_external", {}).items():
                    if int(team) in participants:
                        require(_confirmed_external(conn, int(team), pin, not dry_run), "unconfirmed side")
                for key, goals in sorted(review["sheets"].items()):
                    require(key in reports and key not in seen, "unknown or repeated report")
                    seen.add(key)
                    row = reports[key]
                    require(team_holds.blocked_entities.isdisjoint(row[1:3]), "disputed team")
                    change = _check(conn, ed, sid, row, goals, holds, not dry_run)
                    if change:
                        planned.append(change)
            require(len({c[2] for c in planned}) == len(planned), "repeated match")
            result.update(matches=len(planned), goals=sum(len(c[-1]) for c in planned),
                          editions=len(reviews), plan_sha256=_digest([reviews, planned]))
            if dry_run or not planned:
                return result
            if len(planned) > at_most:
                return result | {"status": "over_limit"}
            if result["plan_sha256"] != plan_sha256:
                return result | {"status": "changed_plan"}
            store = Store(conn)
            for change in planned:
                _apply(conn, store, *change)
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(planned)}
    except Conflict as exc:
        return result | {"status": "conflict", "reason": str(exc)}
