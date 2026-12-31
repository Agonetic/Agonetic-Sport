"""Publish reviewed archive matches in a closed league without moving their facts.

An Opta match keeps its own id, goals and actions. The complete result list, and
separately the bindings of the provider's games, must reproduce the reviewed
season. An alias here can only affect this league read, never the club registry.
"""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from psycopg.rows import dict_row

from . import lock_scope
from .historical_league_results import Conflict, _apply, _confirmed_clubs, _edition, require
from ..archives import PITCHAPI_COMPETITIONS
from ..panna.native_identity import _identity_holds
from ..store import Store

_LINK = """match_id, season_id, competition_season_id, archive_season_id, home_team_id, away_team_id,
           source_home, source_away, match_date, home_score, away_score, status"""


def _digest(lines):
    return sha256("\n".join(sorted(lines)).encode()).hexdigest()


def _calendar(conn, ed, archive, sid, lock):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("""
            SELECT m.id, m.competition_season_id AS edition, m.match_date AS day, m.status::text,
                   m.home_team_id AS h, m.away_team_id AS a, m.home_score AS hs, m.away_score AS gs,
                   m.archive_key, m.date_unverified, m.home_penalty_score, m.away_penalty_score,
                   m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et,
                   m.source::text AS owner, m.has_playoff,
                   op.provider_key AS opta, v.provider_key AS reviewed
            FROM core.matches m
            LEFT JOIN core.provider_ids op ON op.entity_id=m.id AND op.entity_type='match'
                  AND op.provider='opta' AND op.is_current
            LEFT JOIN core.provider_ids v ON v.entity_id=m.id AND v.entity_type='match'
                  AND v.provider='vega' AND v.is_current
            WHERE m.competition_season_id=ANY(%s) AND m.season_id=%s::smallint
            ORDER BY m.id""" + (" FOR SHARE OF m" if lock else ""), ([ed, archive], sid)).fetchall()


def _sides(conn, matches, review, lock):
    ids = sorted({m[side] for m in matches for side in ("h", "a") if m[side]})
    clubs = conn.execute("""
        SELECT t.id, coalesce(t.merged_into,t.id), t.name
        FROM core.teams t WHERE t.id=ANY(%s) ORDER BY t.id""" + (" FOR SHARE OF t" if lock else ""), (ids,)).fetchall()
    owners = {raw: kept for raw, kept, _ in clubs}
    keyed = conn.execute("""
        SELECT p.entity_id,p.provider_key FROM core.provider_ids p
        JOIN core.teams t ON t.id=p.entity_id AND t.merged_into IS NULL
        WHERE p.entity_type='team' AND p.provider='opta' AND p.is_current AND p.entity_id=ANY(%s)
        ORDER BY p.entity_id""" + (" FOR SHARE OF p,t" if lock else ""), (sorted(set(owners.values())),)).fetchall()
    keys = dict(keyed)
    inverse = {key: team for team, key in keyed}
    require(len(keys) == len(inverse) == len(keyed), "ambiguous club")
    # Apply an exact historical spelling only to an unkeyed side in this archive.
    aliases = {}
    for name, key in review.get("aliases", {}).items():
        candidates = [raw for raw, kept, label in clubs if label == name and kept not in keys]
        require(key in inverse and len(candidates) == 1, "archive alias")
        aliases[candidates[0]] = inverse[key]
    return keys, inverse, owners, aliases


def _plan(conn, review, edition, history, lock, holds):
    ed, sid, _ = edition
    matches = _calendar(conn, ed, history, sid, lock)
    keys, inverse, owners, aliases = _sides(conn, matches, review, lock)
    results, bindings, additions, links = [], [], [], {}
    slots, registered, sheets = set(), set(), set()

    def confirmed(team):
        key = keys.get(team)
        return key is not None and (not holds["team"].blocked(key, team) or (key, team) in holds["confirmed"])

    def record(day, home, away, hs, gs, status, opta=None):
        require(home != away and home in keys and away in keys, "unlinked team")
        require(day and day < date.today() and status in ("finished", "awarded") and None not in (hs, gs), "unfinished")
        require((day, home) not in slots and (day, away) not in slots, "occupied date")
        slots.update(((day, home), (day, away)))
        line = f"{day} {keys[home]} {keys[away]} {status} {hs} {gs}"
        results.append(line)
        if opta:
            bindings.append(opta + " " + line)

    # First the ordinary edition, then Opta's existing archive links. Never
    # let a second, reversed or differently named archive entry displace one.
    def priority(m):
        return 0 if m["edition"] == ed else 1 if m["opta"] else 2

    for m in sorted(matches, key=priority):
        shared = m["edition"] == history
        h, a, day = m["h"], m["a"], m["day"]
        home, away = owners.get(h), owners.get(a)
        if priority(m) == 2:
            home, away = aliases.get(h, home), aliases.get(a, away)
            if home not in registered or away not in registered or (day, home) in slots or (day, away) in slots:
                continue
        else:
            registered.update((home, away))
        require(not m["date_unverified"] and m["home_penalty_score"] is None and m["away_penalty_score"] is None,
                "unverified or knockout game")
        record(day, home, away, m["hs"], m["gs"], m["status"], m["opta"])
        if shared:
            require(m["archive_key"] and m["id"] not in links, "unverified archive")
            require(not holds["match"].blocked(m["opta"], m["id"]), "disputed archive match")
            for raw, kept in ((h, home), (a, away)):
                require(confirmed(kept) and (raw == kept or raw not in holds["team"].blocked_entities),
                        "disputed archive side")
            links[m["id"]] = (m["id"], sid, ed, history, home, away, h, a, day, m["hs"], m["gs"], m["status"])
        elif m["reviewed"]:
            sheets.add(m["reviewed"])

    for raw, h, a, hs, gs in review.get("missing", []):
        day = date.fromisoformat(raw)
        home, away = inverse.get(h), inverse.get(a)
        key = f"league-sheet:{review['league']}:{day}:{h}:{a}"
        if key in sheets:
            continue
        require(home in registered and away in registered, "unknown participant")
        require(confirmed(home) and confirmed(away)
                and ("vega", key) not in holds["match"].provider_keys, "disputed addition")
        require(not conn.execute("""SELECT 1 FROM core.provider_ids WHERE entity_type='match'
                                    AND provider='vega' AND provider_key=%s""", (key,)).fetchone(), "prior sheet")
        record(day, home, away, hs, gs, "finished")
        values = dict(status="finished", match_date=day, home_score=hs, away_score=gs)
        additions.append((key, {}, None, home, away, values))

    require(_digest(results) == review["calendar"], "calendar")
    if "opta" in review:
        require(_digest(bindings) == review["opta"], "opta bindings")
    # Append-only, with both editions already locked. A row lock would
    # require update rights, which this command never needs.
    previous = conn.execute(f"""SELECT {_LINK} FROM core.league_match_links
                             WHERE competition_season_id=%s OR archive_season_id=%s
                             ORDER BY match_id""", (ed, history)).fetchall()
    for row in previous:
        require(links.pop(row[0], None) == row, "changed link")
    return list(links.values()), additions


def repair(conn, *, dry_run, at_most):
    report = dict(status="ok", dry_run=dry_run, links=0, missing=0, written=0)
    if (at_most is None and not dry_run) or (at_most is not None and at_most < 1):
        return report | {"status": "invalid_scope"}
    reviews = json.loads((Path(__file__).parent / "data/league_archives.json").read_text())
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return report | {"status": "busy"}
            for league in sorted({r["league"] for r in reviews}):
                lock_scope(conn, "sportscore", "standings:" + league)
            pairs = {}
            for r in reviews:
                # In archive reviews "opta" pins match ownership, not a calendar
                # identifier. Verify that digest separately in _plan.
                edition = _edition(conn, {"league": r["league"], "season": r["season"]}, not dry_run)
                names = [name for name, league in PITCHAPI_COMPETITIONS.items() if league == r["league"]]
                history = conn.execute("""
                    SELECT id FROM core.competition_seasons WHERE archive_key=ANY(%s) AND season_id=%s AND cup_key IS NULL"""
                    + (" FOR SHARE" if not dry_run else ""), (names, edition[1])).fetchall()
                require(len(history) == 1 and edition not in pairs, "archive edition")
                pairs[edition] = (r, history[0][0])
            for eid in sorted([e[0] for e in pairs] + [history for _, history in pairs.values()]):
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{eid}",))
            holds = {kind: _identity_holds(conn, kind) for kind in ("match", "team")}
            holds["confirmed"] = _confirmed_clubs(conn)
            planned, adds = [], []
            for edition, (r, archive) in pairs.items():
                rows, new = _plan(conn, r, edition, archive, not dry_run, holds)
                planned.extend(rows)
                adds.extend((edition, item) for item in new)
            report.update(links=len(planned), missing=len(adds))
            count = len(planned) + len(adds)
            if dry_run or not count:
                return report
            if count > at_most:
                return report | {"status": "over_limit"}
            store = Store(conn)
            now = conn.execute("SELECT now()").fetchone()[0]
            for edition, change in adds:
                _apply(conn, store, edition, change, now)
            if planned:
                with conn.cursor() as cur:
                    cur.executemany(f"INSERT INTO core.league_match_links({_LINK}) VALUES ({','.join(['%s']*12)})", planned)
                    clubs = sorted({(club, row[2]) for row in planned for club in row[4:6]})
                    cur.executemany("""INSERT INTO core.team_seasons(team_id,competition_season_id)
                                       VALUES (%s,%s) ON CONFLICT DO NOTHING""", clubs)
                for mid, _, ed, _, home, away, *_ in planned:
                    for kind, uid in (("match", mid), ("competition_season", ed), ("team", home), ("team", away)):
                        store._bump(kind, uid)
            # Shared results do not update core.matches. Publish the entirety
            # of each affected season and its club directory in this transaction.
            affected = {row[2] for row in planned} | {edition[0] for edition, _ in adds}
            for ed in sorted(affected):
                conn.execute("SELECT ops.refresh_editions(%s::integer[])", ([ed],))
            store._bump("home", 1)
            store._flush_dirty_scopes()
            store._flush_versions()
            return report | {"written": count}
    except Conflict as exc:
        return report | {"status": "conflict", "league": r["league"], "season": r["season"], "reason": str(exc)}
