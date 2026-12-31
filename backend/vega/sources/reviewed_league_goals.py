"""Attach named goals to existing league results with a separate operator preview.

Keep an Open Matchday fixture under its original key. The report identifies the
observation alone. Never invent a fixture, infer a player or supersede a feed.
"""
from datetime import datetime

from . import lock_scope
from .historical_league_results import Conflict, require
from .league_goals import _apply, _check
from .reviewed_league_results import REVIEWS, _meeting
from .season_results import _digest
from .sportscore import OPTA_LEAGUES
from ..models import _is_league
from ..panna.native_identity import _identity_holds, sealed_candidate_clubs
from ..store import Store


def _plan(conn, review, sheets, sid, lock, matchday):
    league, provider = review["league"], review["provider"]
    code = OPTA_LEAGUES.get(league, league)
    require(provider == ("opta" if league in OPTA_LEAGUES else "pitchapi"), "wrong provider")
    lock_scope(conn, "sportscore", "standings:" + league)
    editions = conn.execute("""
        SELECT e.id,c.id,c.kind::text,c.name,c.country_code
        FROM core.provider_ids p JOIN core.competitions c ON c.id=p.entity_id
        JOIN core.competition_seasons e ON e.competition_id=c.id
        JOIN core.seasons s ON s.id=e.season_id
        WHERE p.entity_type='competition' AND p.provider=%s AND p.provider_key=%s AND p.is_current
          AND s.label=%s AND e.season_id=%s AND e.cup_key IS NULL AND e.archive_key IS NULL
        """ + (" FOR SHARE OF p,c,e" if lock else ""), (provider, code, review["season"], sid)).fetchall()
    require(len(editions) == 1 and _is_league(*editions[0][2:]), "wrong edition")
    ed, cid = editions[0][:2]
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
    competitions = _identity_holds(conn, "competition")
    require(cid not in competitions.blocked_entities and (provider, code) not in competitions.provider_keys,
            "disputed competition")
    clubs = _identity_holds(conn, "team")
    matches = _identity_holds(conn, "match")
    planned, revisions, observations = [], {}, {}
    confirmed = sealed_candidate_clubs(conn) if matchday else set()
    for sheet in sheets:
        day = datetime.fromisoformat(sheet["kickoff"])
        url = sheet["evidence"]
        require(url.startswith("https://") and url not in observations.values(), "invalid or repeated report")
        if matchday:
            from .open_matchday import COPIES_OPTA
            owner, key = "open_matchday", sheet["match"]
            folder, _, ref = key.partition(":")
            require(provider == "opta" and COPIES_OPTA.get(folder) == code and
                    ref.startswith(f"{review['season']}:{day.date()}|"), "different matchday")
        else:
            require(sheet["decision"] in ("missing", "unplayed"), "unreviewed fixture")
            owner, key = "vega", "league-sheet:" + url
        games = conn.execute("""
            SELECT m.id,m.home_team_id,m.away_team_id,m.revision,m.home_score_90,m.away_score_90,
                   m.home_score_ht,m.away_score_ht
            FROM core.provider_ids k JOIN core.matches m ON m.id=k.entity_id
            JOIN core.provider_ids h ON h.entity_type='team' AND h.entity_id=m.home_team_id
            JOIN core.provider_ids a ON a.entity_type='team' AND a.entity_id=m.away_team_id
            JOIN core.team_seasons th ON th.team_id=h.entity_id AND th.competition_season_id=m.competition_season_id
            JOIN core.team_seasons ta ON ta.team_id=a.entity_id AND ta.competition_season_id=m.competition_season_id
            WHERE k.entity_type='match' AND k.provider=%s AND k.provider_key=%s AND k.is_current
              AND m.competition_season_id=%s AND m.season_id=%s AND m.has_playoff IS NOT TRUE
              AND (m.kickoff_at=%s OR (%s AND m.kickoff_at IS NULL))
              AND h.provider=%s AND h.provider_key=%s AND h.is_current
              AND a.provider=%s AND a.provider_key=%s AND a.is_current
              AND m.home_score_et IS NULL AND m.away_score_et IS NULL
              AND NOT EXISTS (SELECT 1 FROM core.match_score_selections z WHERE z.match_id=m.id)
              AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
            """ + (" FOR UPDATE OF m FOR SHARE OF k,h,a,th,ta" if lock else ""),
            (owner, key, ed, sid, day, matchday, provider, sheet["home"], provider, sheet["away"])).fetchall()
        require(len(games) == 1, "changed meeting")
        mid, h, a, revision, h90, a90, *half = games[0]
        require(h != a and mid not in revisions and
                (half == sheet["halftime"] or matchday and half == [None, None]), "changed sides or half-time")
        require(sheet["halftime"] == [sum(g[0] == side and g[1] <= 45 for g in sheet["scorers"]) for side in (0, 1)],
                "inconsistent report at half-time")
        require([h90, a90] in ([None, None], sheet["score"]), "changed regulation score")
        meetings = _meeting(conn, ed, h, a, day.date(), owner, key, lock=lock)
        require(len(meetings) == 1 and meetings[0][0] == mid, "ambiguous calendar")
        for side, tid in (("home", h), ("away", a)):
            if tid in clubs.blocked_entities or (provider, sheet[side]) in clubs.provider_keys:
                # The same sealed Opta owner as the historical calendar. A disputed
                # key of this club (including a retired alias) always blocks it.
                require((sheet[side], tid) in confirmed, "disputed team")
        expected = {(owner, key)}
        if not matchday and sheet["decision"] == "unplayed":
            expected.add((provider, sheet["match"]))
        keys = conn.execute("""
            SELECT provider::text,provider_key FROM core.provider_ids
            WHERE entity_type='match' AND entity_id=%s AND is_current
            """ + (" FOR SHARE" if lock else ""), (mid,)).fetchall()
        require(set(keys) == expected and matches.provider_keys.isdisjoint(expected), "changed match links")
        revisions[mid] = (revision, h90, a90, *half) if matchday else (revision, h90, a90)
        row = [day.date().isoformat(), h, a, *sheet["score"], url]
        change = _check(conn, ed, sid, row, sheet["scorers"], matches, lock, matchday_key=key if matchday else None)
        if matchday:
            observations[mid] = url
            prior = conn.execute("""
                SELECT provider_key,core.reviewed_league_goals(%s::smallint,match_id)
                FROM ops.match_observations WHERE match_id=%s AND family='events' AND provider='vega'
                """ + (" FOR SHARE" if lock else ""), (sid, mid)).fetchall()
            require(prior == ([] if change else [("matchday-sheet:" + url, True)]), "changed report")
        if change:
            require(change[2] == mid, "moved report")
            planned.append(change)
    return planned, observations, _digest([league, sid, ed, sheets, revisions, planned])


def repair(conn, *, league, season, dry_run, at_most, plan_sha256, matchday=False):
    review = REVIEWS.get((league, f"{season}/{season+1}"))
    section = "matchday_goals" if matchday else "sheets"
    sheets = [v for v in (review or {}).get(section, ()) if "scorers" in v]
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    if not sheets or (not dry_run and not (at_most and 1 <= at_most <= 1000 and plan_sha256)):
        return result | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return result | {"status": "busy"}
            if matchday:
                # The calendar writer serializes each folder/season, including
                # fixtures which didn't exist when we previewed the repair.
                for folder in sorted({s["match"].partition(":")[0] for s in sheets}):
                    if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
                                        (f"open-matchday:{folder}:{review['season']}",)).fetchone()[0]:
                        return result | {"status": "busy"}
            changes, observations, digest = _plan(conn, review, sheets, season, not dry_run, matchday)
            result.update(matches=len(changes), goals=sum(len(x[-1]) for x in changes), plan_sha256=digest)
            if dry_run or not changes:
                return result
            if len(changes) > at_most:
                return result | {"status": "over_limit"}
            if digest != plan_sha256:
                return result | {"status": "changed_plan"}
            store = Store(conn)
            for change in changes:
                _apply(conn, store, *change)
                if matchday:
                    mid = change[2]
                    key = "matchday-sheet:" + observations[mid]
                    conn.execute("""
                        INSERT INTO ops.match_observations(match_id,provider,family,provider_key,checked_at,
                                                           outcome,good_at,fingerprint)
                        VALUES (%s,'vega','events',%s,now(),'ok',now(),
                                core.matchday_report_fingerprint(%s::smallint,%s,%s))
                        """, (mid, key, season, mid, key))
                    require(conn.execute("SELECT core.reviewed_league_goals(%s::smallint,%s)",
                                         (season, mid)).fetchone()[0], "report unavailable")
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(changes)}
    except Conflict as exc:
        return result | {"status": "conflict", "reason": str(exc)}
