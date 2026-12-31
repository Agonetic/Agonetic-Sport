"""Replay reviewed match sheets for closed editions, under the calendar writers' locks.

The sheet identifies a meeting, not merely two clubs. The digest covers every counted
result and tie-break in the edition, including the ones the repair must leave alone.
"""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from psycopg.rows import dict_row

from . import lock_scope, snapshot
from .sportscore import OPTA_LEAGUES
from ..models import _is_league
from ..panna.native_identity import _identity_holds, undisputed_keys
from ..store import Store


class Conflict(Exception):
    """An assertion on the source, fixture or edition no longer holds."""


def require(condition, reason):
    if not condition:
        raise Conflict(reason)


def _edition(conn, review, lock):
    key = review["league"]
    # An Opta calendar can exist independently of the standings subscription.
    # Require both its current provider key and the public league in the review.
    calendar = review.get("opta")
    source = "opta" if calendar or key in OPTA_LEAGUES else "pitchapi"
    rows = conn.execute("""
        SELECT e.id, e.season_id, c.kind::text, c.name, c.country_code, c.id
        FROM core.provider_ids p JOIN core.competitions c ON c.id=p.entity_id
        JOIN core.competition_seasons e ON e.competition_id=c.id
        JOIN core.seasons s ON s.id=e.season_id
        WHERE p.entity_type='competition' AND p.provider=%s AND p.provider_key=%s AND p.is_current
          AND s.label=%s AND e.cup_key IS NULL AND e.archive_key IS NULL
          -- The Opta calendar leaves the flag null even on this year's edition.
          -- A later scheduled edition alone cannot prove this season has closed.
          AND (e.is_current IS FALSE OR (e.is_current IS NULL AND EXISTS (
              SELECT 1 FROM core.competition_seasons later
              JOIN core.matches m ON m.competition_season_id=later.id AND m.season_id=later.season_id
              WHERE later.competition_id=c.id AND later.season_id>e.season_id
                AND later.cup_key IS NULL AND later.archive_key IS NULL
                AND m.status='finished' AND m.match_date<=CURRENT_DATE
                AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
          )))
          AND NOT EXISTS (SELECT 1 FROM ops.identity_blocked_entities b
                          WHERE b.entity_type='competition' AND b.entity_id=c.id)
        """ + (" FOR SHARE OF p,c,e" if lock else ""),
        (source, calendar or OPTA_LEAGUES.get(key, key), review["season"])).fetchall()
    require(len(rows) == 1 and _is_league(*rows[0][2:5]), "edition")
    if calendar:
        require(key == f"l_v{rows[0][5]:07d}", "competition")
    return *rows[0][:2], source


def _schedule(conn, ed, season, source, lock):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("""
            SELECT m.id, m.match_date, m.kickoff_at, m.status::text, m.source::text,
                   m.home_team_id, m.away_team_id, m.home_score, m.away_score, m.home_score_ht, m.away_score_ht,
                   m.home_penalty_score, m.away_penalty_score, m.first_finished_at,
                   m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
                   p.provider_key AS original, v.provider_key AS sheet, r.name AS round_name, r.stage::text,
                   m.leg, m.has_playoff, r.is_two_legged
            FROM core.matches m
            LEFT JOIN core.provider_ids p ON p.entity_type='match' AND p.provider=%s AND p.entity_id=m.id AND p.is_current
            LEFT JOIN core.provider_ids v ON v.entity_type='match' AND v.provider='vega' AND v.entity_id=m.id AND v.is_current
            LEFT JOIN core.rounds r ON r.id=m.round_id
            WHERE m.competition_season_id=%s AND m.season_id=%s ORDER BY m.id
            """ + (" FOR UPDATE OF m" if lock else ""), (source, ed, season)).fetchall()


def _calendar(games, keys):
    # One line per meeting. Sorting keeps the proof independent of DB order and local IDs.
    lines = []
    for g in games:
        if g["status"] == "canceled":
            continue
        require(g["status"] in ("finished", "awarded"), "unfinished")
        h, a = keys.get(g["home_team_id"]), keys.get(g["away_team_id"])
        require(h and a and h != a and g["match_date"], "unlinked team")
        row = (g["match_date"], h, a, g["status"], g["home_score"], g["away_score"],
               g["home_penalty_score"], g["away_penalty_score"])
        lines.append(" ".join("-" if x is None else str(x) for x in row))
    return sha256("\n".join(sorted(lines)).encode()).hexdigest()


def _details(s, now):
    decision = s["decision"]
    require(decision in ("finish", "add", "award", "shootout") and s["evidence"].startswith("https://"), "sheet")
    require((decision == "add") == ("match" not in s), "sheet identity")
    h, a = s["score"]
    values = dict(status="awarded" if decision == "award" else "finished", home_score=h, away_score=a)
    if decision in ("add", "finish"):
        kickoff = datetime.fromisoformat(s["kickoff"].replace("Z", "+00:00"))
        ht, at = s["halftime"]
        require(kickoff < now and 0 <= ht <= h and 0 <= at <= a, "score or kickoff")
        values.update(kickoff_at=kickoff, match_date=kickoff.date(), home_score_ht=ht, away_score_ht=at)
    else:
        require(s["previous"][:2] == [s["date"], "finished"], "changed decision")
        if decision == "shootout":
            hp, ap = s["penalties"]
            require(h == a and hp != ap and min(hp, ap) >= 0 and s["previous"][2:] == [h, a], "shootout")
            values.update(home_penalty_score=hp, away_penalty_score=ap)
            # A shootout by itself does not establish that the tie lasted 120 minutes.
            if "after_extra_time" in s:
                rh, ra = s["regular"]
                extra = s["after_extra_time"]
                require(type(extra) is bool and 0 <= rh == ra <= h and (extra or rh == h), "duration")
                values.update(home_score_90=rh, away_score_90=ra,
                              home_score_et=h if extra else None, away_score_et=a if extra else None)
    return values


def _previous(g, s, values, source):
    require(g["source"] == source and g["sheet"] is None, "authority")
    require([str(g["match_date"]), g["status"], g["home_score"], g["away_score"]] == s["previous"], "changed match")
    require(g["home_penalty_score"] is None and g["away_penalty_score"] is None, "existing shootout")
    for column in ("home_score_90", "away_score_90", "home_score_et", "away_score_et"):
        require(g[column] is None or g[column] == values.get(column), "existing period")
    if s["decision"] == "finish":
        require(g["status"] in ("not_started", "postponed") and g["first_finished_at"] is None
                and g["home_score"] is None and g["away_score"] is None, "played")
        if g["status"] != "postponed" and g["match_date"] != values["match_date"]:
            # The original key, both sides and the old date have already matched.
            # Only a date without a kickoff can be brought forward, and only
            # with a separately sourced round report and a sealed calendar.
            report = urlsplit(s.get("report", ""))
            sheet = urlsplit(s["evidence"])
            require(source == "opta" and g["kickoff_at"] is None and g["match_date"] is not None
                    and values["match_date"] < g["match_date"] and report.scheme == "https"
                    and report.hostname and sheet.hostname and report.hostname != sheet.hostname, "changed day")
        for field in ("kickoff_at", "home_score_ht", "away_score_ht"):
            require(g[field] is None or g[field] == values[field], "changed " + field)


def _confirmed_clubs(conn):
    """A different, unresolved claim can name the club as a candidate (PN-201).

    Only the same Opta key and owner as the sealed registry can still supply results.
    A club that owns any disputed key, including a retired alias, stays out.
    """
    confirmed = undisputed_keys(conn, "team")
    return {(key, tid) for key, tid in conn.execute("""
        SELECT b.provider_key,b.entity_id FROM ops.identity_baseline_keys b
        JOIN core.provider_ids p USING(entity_type,provider,provider_key,entity_id)
        WHERE b.entity_type='team' AND b.provider='opta' AND b.is_current AND p.is_current
          AND b.withheld AND NOT b.redirected
          AND EXISTS (SELECT 1 FROM ops.identity_review r WHERE r.entity_type='team'
                      AND r.status='pending' AND b.entity_id=ANY(r.candidate_entity_ids))
          AND NOT EXISTS (SELECT 1 FROM ops.identity_review r WHERE r.entity_type='team'
                          AND r.status='pending' AND r.resolved_entity_id=b.entity_id)
          AND NOT EXISTS (SELECT 1 FROM core.provider_ids a
                          JOIN ops.identity_guard_blocks g USING(entity_type,provider,provider_key)
                          WHERE a.entity_type='team' AND a.entity_id=b.entity_id)
        """) if key in confirmed}


def _plan(conn, review, edition, holds, now, lock):
    ed, season, source = edition
    games = _schedule(conn, ed, season, source, lock)
    keys = dict(conn.execute("""
        SELECT p.entity_id, p.provider_key FROM core.team_seasons ts JOIN core.provider_ids p ON p.entity_id=ts.team_id
        JOIN core.teams t ON t.id=ts.team_id AND t.merged_into IS NULL
        WHERE ts.competition_season_id=%s AND p.entity_type='team' AND p.provider=%s AND p.is_current
        ORDER BY p.entity_id""" + (" FOR SHARE OF ts,p,t" if lock else ""), (ed, source)).fetchall())
    owners = {key: team for team, key in keys.items()}
    original = {g["original"]: g for g in games if g["original"]}
    reviewed = {g["sheet"]: g for g in games if g["sheet"]}
    seen = set()
    changes = []
    for s in review["sheets"]:
        key = "league-sheet:" + s["evidence"]
        require(key not in seen and ("vega", key) not in holds["match"].provider_keys, "disputed or repeated sheet")
        seen.add(key)
        home, away = owners.get(s["home"]), owners.get(s["away"])
        for tid in (home, away):
            require(tid, "team identity")
            if tid in holds["team"].blocked_entities or (source, keys[tid]) in holds["team"].provider_keys:
                require(source == "opta" and (keys[tid], tid) in holds["confirmed"], "team identity")
        require(home != away, "duplicate club")
        values = _details(s, now)
        g = original.get(s["match"]) if "match" in s else reviewed.get(key)
        if g:
            require((g["home_team_id"], g["away_team_id"]) == (home, away), "sides")
            require(g["id"] not in holds["match"].blocked_entities and
                    (source, g["original"]) not in holds["match"].provider_keys, "match identity")
            if "playoff" not in s and s["decision"] in ("add", "finish", "award"):
                require(not g["has_playoff"] and not g["leg"] and
                        (g["round_name"] is None or g["stage"] == "regular" and g["round_name"].isdigit()),
                        "changed round")
            if g["sheet"] == key:
                require(g["source"] == "vega" and all(g[k] == v for k, v in values.items()), "changed sheet")
                if "playoff" in s:
                    require(g["has_playoff"] and g["is_two_legged"] and
                            (g["round_name"], g["stage"], g["leg"]) == (s["playoff"], "playoff", s["leg"]), "changed round")
                continue
            _previous(g, s, values, source)
        else:
            require(s["decision"] == "add", "missing match")
        require(not conn.execute("""
            SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='vega'
              AND (provider_key=%s OR entity_id=%s)""", (key, g and g["id"])).fetchone(), "prior sheet")
        if g:
            require(not conn.execute("""
                SELECT 1 FROM core.match_score_selections WHERE match_id=%s
                UNION ALL SELECT 1 FROM core.archive_match_attestations WHERE match_id=%s
                UNION ALL SELECT 1 FROM core.match_redirects WHERE old_match_id=%s""", (g["id"],)*3).fetchone(), "protected")
        if "match_date" in values:
            day = values["match_date"]
            require(not any(other is not g and other["match_date"] == day
                            and {home, away}.intersection((other["home_team_id"], other["away_team_id"]))
                            for other in games), "occupied date")
        if "playoff" in s:
            require(not g and s["leg"] in (1, 2), "playoff")
            meta = conn.execute("""SELECT stage::text,is_two_legged FROM core.rounds
                                   WHERE competition_season_id=%s AND name=%s""", (ed, s["playoff"])).fetchone()
            require(meta in (None, ("playoff", True)), "round")
            values.update(has_playoff=True, leg=s["leg"])
        if not g:
            g = dict(id=None, home_team_id=home, away_team_id=away, home_penalty_score=None, away_penalty_score=None)
            games.append(g)
        g.update(values)
        changes.append((key, s, g["id"], home, away, values))
    require(_calendar(games, keys) == review["calendar"], "calendar")
    return changes


def _apply(conn, store, edition, change, now):
    ed, season, _ = edition
    key, s, mid, home, away, values = change
    if mid is None:
        if "playoff" in s:
            conn.execute("""INSERT INTO core.rounds(competition_season_id,name,stage,is_two_legged)
                            VALUES (%s,%s,'playoff',true) ON CONFLICT DO NOTHING""", (ed, s["playoff"]))
            values["round_id"], = conn.execute("""SELECT id FROM core.rounds WHERE competition_season_id=%s
                        AND name=%s AND stage='playoff' AND is_two_legged FOR SHARE""", (ed, s["playoff"])).fetchone()
        mid, _ = snapshot.write(conn, "vega", key, dict(values, competition_season_id=ed, season_id=season,
                    source="vega", home_team_id=home, away_team_id=away, first_finished_at=now), None)
        conn.execute("INSERT INTO core.match_coverage(season_id,match_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (season, mid))
    else:
        # Column names only come from _details, never from a sheet.
        assign = ", ".join(f"{k}=%s" for k in values)
        conn.execute(f"""UPDATE core.matches SET {assign}, source='vega', first_finished_at=coalesce(first_finished_at,%s),
                         updated_at=now(), revision=revision+1 WHERE id=%s AND competition_season_id=%s""",
                     (*values.values(), now, mid, ed))
        conn.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                        VALUES ('match','vega',%s,%s)""", (key, mid))
    store._dirty(mid, ed, [(None, home), (None, away)])


def repair(conn, *, dry_run, at_most, league, season):
    report = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    if ((league is None) != (season is None) or (not dry_run and at_most is None)
            or at_most is not None and not 1 <= at_most <= 500):
        return report | {"status": "invalid_scope"}
    reviews = json.loads((Path(__file__).parent / "data/historical_league_results.json").read_text())
    if league is not None:
        reviews = [r for r in reviews if r["league"] == league and int(r["season"].split("/")[0]) == season]
    if not reviews:
        return report | {"status": "not_found"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return report | {"status": "busy"}
            for name in sorted({r["league"] for r in reviews}):
                lock_scope(conn, "sportscore", "standings:" + name)
            editions = {}
            for r in reviews:
                edition = _edition(conn, r, not dry_run)
                require(edition not in editions, "repeated edition")
                editions[edition] = r
            for ed, _, _ in sorted(editions):
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
            holds = {kind: _identity_holds(conn, kind) for kind in ("match", "team")}
            holds["confirmed"] = _confirmed_clubs(conn) if any(source == "opta" for _, _, source in editions) else set()
            now = conn.execute("SELECT now()").fetchone()[0]
            plans = []
            for edition, r in sorted(editions.items()):
                changes = _plan(conn, r, edition, holds, now, not dry_run)
                plans.extend((edition, change) for change in changes)
            report.update(matches=len(plans), decisions=dict(Counter(c[1]["decision"] for _, c in plans)))
            if dry_run or not plans:
                return report
            if len(plans) > at_most:
                return report | {"status": "over_limit"}
            store = Store(conn)
            for edition, change in plans:
                _apply(conn, store, edition, change, now)
            store._flush_dirty_scopes()
            store._flush_versions()
            return report | {"updated": len(plans)}
    except Conflict as exc:
        return report | {"status": "conflict", "league": r["league"], "season": r["season"], "reason": str(exc)}
