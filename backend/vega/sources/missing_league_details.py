"""Add credited goals or a public-domain interval score to a bare league result.

The original closed calendar owns identity, final scores and dates. A changed
calendar, coverage or owner cancels the entire preview. Do not attach player
IDs, infer missing events or mark other families complete.
"""
import json
import re
from urllib.parse import urlsplit

from . import league_goals, lock_scope
from .historical_league_results import Conflict, require
from .league_reports import _calendar_edition
from .season_results import _digest
from ..panna.native_identity import _identity_holds
from ..scope import excluded_opta
from ..store import Store


def _validate(sheet, row):
    require(_digest(row) == sheet["fixture"], "changed calendar row")
    options = row[6] if len(row) > 6 else {}
    require(not any(k in options for k in ("award", "pens", "regular")), "unverified periods")
    goals, half = sheet.get("goals"), sheet.get("half")
    require(goals or half, "empty details")
    if half is not None:
        require(re.fullmatch(r"https://github\.com/openfootball/europe/blob/[0-9a-f]{40}/[a-z-]+/[\w-]+\.txt#L[1-9]\d*",
                             sheet.get("interval_source", "")), "uncredited half-time")
        require(isinstance(half, list) and len(half) == 2 and
                all(type(n) is int and 0 <= n <= final for n, final in zip(half, row[3:5])), "wrong half-time")
    if goals is not None:
        check = urlsplit(sheet.get("check", ""))
        require(re.fullmatch(r"https://en\.wikipedia\.org/w/index\.php\?oldid=[1-9]\d*", sheet.get("article", ""))
                and check.scheme == "https" and check.hostname and not check.hostname.endswith("wikipedia.org"),
                "uncredited goals")
        league_goals._events(goals, *row[1:5])
        if half is not None:
            require(half == [sum(g[0] == side and g[1] <= 45 for g in goals) for side in (0, 1)],
                    "inconsistent half-time")


def _match(conn, ed, sid, sheet, row, holds, lock):
    _validate(sheet, row)
    day, home, away, hs, gs, key = row[:6]
    owner = "league-sheet:" + key
    found = conn.execute("""
        SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.home_score, m.away_score,
               m.revision, m.home_score_ht, m.away_score_ht
        FROM core.provider_ids p JOIN core.matches m ON p.entity_id=m.id AND m.season_id=%s
        JOIN core.teams h ON h.id=m.home_team_id AND h.merged_into IS NULL
        JOIN core.teams a ON a.id=m.away_team_id AND a.merged_into IS NULL
        JOIN core.team_seasons th ON th.team_id=h.id AND th.competition_season_id=m.competition_season_id
        JOIN core.team_seasons ta ON ta.team_id=a.id AND ta.competition_season_id=m.competition_season_id
        WHERE p.entity_type='match' AND p.provider='vega' AND p.is_current AND p.provider_key=%s
          AND m.competition_season_id=%s AND m.status='finished' AND m.source='vega' AND m.archive_key IS NULL
          AND m.match_date<CURRENT_DATE AND m.date_unverified IS NOT TRUE AND h.id<>a.id
          AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
          AND m.home_score_et IS NULL AND m.away_score_et IS NULL
          AND NOT EXISTS (SELECT 1 FROM core.match_score_selections z WHERE z.match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
          AND NOT EXISTS (SELECT 1 FROM core.league_match_links l WHERE l.match_id=m.id)
        """ + (" FOR UPDATE OF m FOR SHARE OF p,h,a,th,ta" if lock else ""), (sid, owner, ed)).fetchall()
    require(len(found) == 1, "changed fixture")
    mid, date, h, a, fh, fa, rev, h1, a1 = found[0]
    require((str(date), h, a, fh, fa) == (day, home, away, hs, gs), "changed score or sides")
    require(mid not in holds.blocked_entities and ("vega", owner) not in holds.provider_keys, "held fixture")
    half = sheet.get("half")
    goals = sheet.get("goals")
    events = league_goals._check(conn, ed, sid, row, goals, holds, lock) if goals else None
    if half is not None and [h1, a1] == half:
        require(not events, "existing interval score")
        return None
    require(h1 is None and a1 is None, "existing interval score")
    if goals and not events:
        require(half is None, "existing goals")
        return None
    if lock:
        conn.execute("""SELECT 1 FROM core.match_coverage
                        WHERE season_id=%s AND match_id=%s FOR UPDATE""", (sid, mid))
    require(conn.execute("""
        SELECT 1 FROM ops.league_sheet_scores s WHERE s.season_id=%s::smallint AND s.match_id=%s
        AND NOT EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=s.match_id)
        """, (sid, mid)).fetchone(), "existing details")
    return (sid, ed, mid, home, away, rev, half, events)


def _plan(conn, season, sheets, lock):
    catalog = json.loads((league_goals.DATA / "season_results.json").read_text())
    holds = _identity_holds(conn, "match")
    teams = _identity_holds(conn, "team")
    changes, seen = [], set()
    for code in sorted({s["competition"] for s in sheets}):
        scoped = [c for c in catalog if c["year"] == season and c["competition"] == code]
        require(len(scoped) == 1 and not excluded_opta(code), "unreviewed league")
        calendar = scoped[0]
        lock_scope(conn, "sportscore", "standings:" + calendar["league"])
        ed, sid, _ = _calendar_edition(conn, calendar | {"closing": True}, lock)
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
        reports = {r[5]: r for r in calendar["results"]}
        require(len(reports) == len(calendar["results"]), "ambiguous calendar")
        for sheet in sheets:
            if sheet["competition"] != code:
                continue
            key = sheet["sheet"]
            require(key in reports and key not in seen, "unknown or repeated report")
            seen.add(key)
            row = reports[key]
            require(teams.blocked_entities.isdisjoint(row[1:3]), "disputed club")
            change = _match(conn, ed, sid, sheet, row, holds, lock)
            if change:
                changes.append(change)
    require(len({c[2] for c in changes}) == len(changes), "repeated fixture")
    return changes


def repair(conn, *, season, dry_run, at_most, plan_sha256):
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    data = json.loads((league_goals.DATA / "missing_league_details.json").read_text())
    sheets = [s for s in data if s["year"] == season]
    if not sheets or (not dry_run and not (at_most and 1 <= at_most <= 1000 and plan_sha256)):
        return result | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))").fetchone()[0]:
                return result | {"status": "busy"}
            planned = _plan(conn, season, sheets, not dry_run)
            result.update(matches=len(planned), goals=sum(len(c[-1][-1]) for c in planned if c[-1]),
                          halves=sum(c[-2] is not None for c in planned), plan_sha256=_digest([sheets, planned]))
            if dry_run or not planned:
                return result
            if len(planned) > at_most:
                return result | {"status": "over_limit"}
            if result["plan_sha256"] != plan_sha256:
                return result | {"status": "changed_plan"}
            store = Store(conn)
            for sid, ed, mid, h, a, rev, half, events in planned:
                if half is not None:
                    changed = conn.execute("""
                        UPDATE core.matches SET home_score_ht=%s, away_score_ht=%s, updated_at=now(),
                            revision=revision+%s
                        WHERE season_id=%s AND id=%s AND revision=%s
                          AND home_score_ht IS NULL AND away_score_ht IS NULL
                        """, (*half, 0 if events else 1, sid, mid, rev))
                    require(changed.rowcount == 1, "concurrent interval score")
                if events:
                    league_goals._apply(conn, store, *events)
                else:
                    store._dirty(mid, ed, [(None, h), (None, a)])
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(planned)}
    except Conflict as exc:
        return result | {"status": "conflict", "reason": str(exc)}
