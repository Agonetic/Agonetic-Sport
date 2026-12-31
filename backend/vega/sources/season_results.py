"""Add reviewed results to closed, truncated domestic calendars.

A row is [day, local home, local away, home goals, away goals, sheet, options?].
Local participants are valid only in the exact published calendar (including
match IDs). Never derive an identity from a name, a table or an external link.
The command neither downloads reports nor resolves provider IDs.
"""

from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from . import lock_scope
from .historical_league_results import Conflict, _apply, _confirmed_clubs, require
from .league_archives import _calendar
from .league_reports import _calendar_edition, _scheduled
from ..match_reports import MIN_AGE
from ..panna.native_identity import _identity_holds
from ..store import Store


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _values(day, h, a, options):
    require(
        set(options) <= {"match", "award", "regular", "pens", "playoff"}
        and all(type(n) is int and n >= 0 for n in (h, a)),
        "invalid score",
    )
    award = options.get("award", False)
    require(type(award) is bool and not (award and ("regular" in options or "pens" in options)), "award")
    values = dict(status="awarded" if award else "finished", match_date=day, home_score=h, away_score=a)
    if "playoff" in options:
        require(options["playoff"] is True, "playoff")
        values.update(has_playoff=True)
    if "regular" in options:
        rh, ra = options["regular"]
        require(type(rh) is int and type(ra) is int and 0 <= rh == ra <= min(h, a), "extra time")
        values.update(home_score_90=rh, away_score_90=ra, home_score_et=h, away_score_et=a)
    if "pens" in options:
        hp, ap = options["pens"]
        require(h == a and type(hp) is int and type(ap) is int and min(hp, ap) >= 0 and hp != ap, "shootout")
        values.update(home_penalty_score=hp, away_penalty_score=ap)
    return values


def _sealed_owner(conn, tid, opta):
    """The original current key, with no later contradiction or retirement."""
    return conn.execute(
        """
        SELECT 1 FROM ops.identity_baseline_keys b
        WHERE b.entity_type='team' AND b.provider='opta' AND b.provider_key=%s AND b.entity_id=%s
          AND b.withheld AND b.is_current AND NOT b.redirected
          AND NOT EXISTS (SELECT 1 FROM ops.native_identity_conflicts c
              WHERE c.entity_type='team' AND c.provider='opta' AND c.provider_key=b.provider_key)
          AND NOT EXISTS (SELECT 1 FROM ops.identity_review r WHERE r.entity_type='team'
              AND r.provider='opta' AND r.provider_key=b.provider_key AND r.status='ignored')
          AND NOT EXISTS (SELECT 1 FROM ops.native_identity_candidates c WHERE c.entity_type='team'
              AND c.provider_key=b.provider_key AND c.reason='contradictory_lineup')
          AND NOT EXISTS (SELECT 1 FROM ops.native_identity_additions a WHERE a.entity_type='team'
              AND a.provider='opta' AND a.provider_key=b.provider_key AND a.retired_at IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM ops.identity_corrected_keys k WHERE k.entity_type='team'
              AND k.provider='opta' AND k.provider_key=b.provider_key AND k.entity_id IS NULL)
        """,
        (opta, tid),
    ).fetchone() is not None


def _confirmed_external(conn, tid, pin, lock):
    """Both keys must still belong to the exact club the operator confirmed."""
    opta, provider, key = pin
    if provider not in ("transfermarkt", "uefa") or not _sealed_owner(conn, tid, opta):
        return False
    return conn.execute(
        """
        SELECT 1 FROM ops.identity_review r
        JOIN core.provider_ids p USING(entity_type,provider,provider_key)
        JOIN core.provider_ids o ON o.entity_type=p.entity_type AND o.entity_id=p.entity_id
        WHERE r.entity_type='team' AND r.provider=%s AND r.provider_key=%s
          AND r.status='linked' AND r.resolved_entity_id=%s
          AND p.is_current AND p.entity_id=r.resolved_entity_id
          AND o.provider='opta' AND o.provider_key=%s AND o.is_current
          AND NOT EXISTS (SELECT 1 FROM ops.native_identity_conflicts c WHERE c.entity_type='team'
              AND c.provider=p.provider AND c.provider_key=p.provider_key)
          AND NOT EXISTS (SELECT 1 FROM ops.native_identity_additions a WHERE a.entity_type='team'
              AND a.provider=p.provider AND a.provider_key=p.provider_key AND a.retired_at IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM ops.identity_corrected_keys k WHERE k.entity_type='team'
              AND k.provider=p.provider AND k.provider_key=p.provider_key AND k.entity_id IS NULL)
        """ + (" FOR SHARE OF p,o,r" if lock else ""),
        (provider, key, tid, opta),
    ).fetchone() is not None


def _external_warning(conn, tid, opta, appearances, pin):
    """An outstanding third-party alert only permits a known participant in a sealed calendar."""
    if not pin or appearances < 10 or pin[0] != opta or pin[1] not in ("transfermarkt", "uefa"):
        return False
    if not _sealed_owner(conn, tid, opta):
        return False
    alerts = conn.execute(
        """
        SELECT b.provider,b.provider_key FROM ops.identity_guard_blocks b
        WHERE b.entity_type='team' AND (b.entity_id=%s OR EXISTS (
          SELECT 1 FROM core.provider_ids p WHERE p.entity_type='team' AND p.entity_id=%s
            AND p.provider=b.provider AND p.provider_key=b.provider_key))
        """,
        (tid, tid),
    ).fetchall()
    return set(alerts) == {tuple(pin[1:])}


def _roster(conn, review, ed, appearances, holds, lock):
    rows = conn.execute(
        """
        SELECT t.id,p.provider_key FROM core.team_seasons ts JOIN core.teams t ON t.id=ts.team_id
        JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id AND p.provider='opta' AND p.is_current
        WHERE ts.competition_season_id=%s AND t.merged_into IS NULL ORDER BY t.id
        """
        + (" FOR SHARE OF t,ts,p" if lock else ""),
        (ed,),
    ).fetchall()
    team = dict(rows)
    require(len(team) == len(rows) and len(set(team.values())) == len(team), "ambiguous roster")
    guest = None
    if "guest" in review:
        # Automatic qualifier absent from the regional competition. Its very
        # same registration must be present in both subsequent editions.
        tid, key = review["guest"]
        y = review["year"]
        following = conn.execute(
            """
            SELECT cs.season_id FROM core.competition_seasons s
            JOIN core.competition_seasons cs ON cs.competition_id=s.competition_id
            JOIN core.team_seasons ts ON ts.competition_season_id=cs.id
            JOIN core.teams t ON t.id=ts.team_id AND t.merged_into IS NULL
            JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id AND p.provider='opta' AND p.is_current
            WHERE s.id=%s AND cs.season_id IN (%s,%s) AND cs.cup_key IS NULL AND cs.archive_key IS NULL
              AND ts.team_id=%s AND p.provider_key=%s ORDER BY cs.season_id
            """
            + (" FOR SHARE OF cs,ts,t,p" if lock else ""),
            (ed, y + 1, y + 2, tid, key),
        ).fetchall()
        require(
            following == [(y + 1,), (y + 2,)]
            and tid not in appearances
            and not holds["club"].blocked(key, tid)
            and team.get(tid, key) == key
            and any(tid in r[1:3] for r in review["results"]),
            "unconfirmed guest",
        )
        if tid not in team:
            guest = tid
            team[tid] = key
    for tid in {i for r in review["results"] for i in r[1:3]}:
        key = team.get(tid)
        require(key and (appearances[tid] >= 3 or tid == (review.get("guest") or [None])[0]), "unregistered side")
        resolved = review.get("resolved_external", {}).get(str(tid))
        if resolved:
            require(
                appearances[tid] >= 10 and resolved[0] == key and tid not in holds["club"].blocked_entities
                and _confirmed_external(conn, tid, resolved, lock),
                "unconfirmed side",
            )
        elif holds["club"].blocked(key, tid) and (key, tid) not in holds["confirmed"]:
            pin = review.get("external", {}).get(str(tid))
            require(_external_warning(conn, tid, key, appearances[tid], pin), "unconfirmed side")
    return guest


def _plan(conn, review, edition, holds, lock, today):
    ed, sid, _ = edition
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",))
    require(
        not conn.execute(
            """SELECT 1 FROM core.league_match_links
                   WHERE competition_season_id=%s AND season_id=%s LIMIT 1""",
            (ed, sid),
        ).fetchone(),
        "archive overlap",
    )
    games = _calendar(conn, ed, ed, sid, lock)
    booked = {"league-sheet:" + r[5] for r in review["results"] if len(r) == 7 and "match" in r[6]}
    scheduled, stored, original = {}, {}, []
    occupied, appearances = set(), Counter()

    def book(day, h, a):
        require(h != a and (day, h) not in occupied and (day, a) not in occupied, "double booking")
        occupied.update(((day, h), (day, a)))

    for game in games:
        require(not game["archive_key"] and not game["date_unverified"], "unverified date")
        mid, key, sheet = game["id"], game["opta"], game["reviewed"]
        day, h, a = game["day"], game["h"], game["a"]
        if sheet:
            require(sheet not in stored, "duplicate sheet")
            stored[sheet] = game
            # A later provider release may confirm an addition with its
            # own key. Only the original blank bookings belong in the seal.
            require(game["owner"] == "vega" and not holds["match"].blocked(key, mid), "changed owner")
            if sheet not in booked:
                continue
        require(key and day, "unknown native match")
        row = [
            mid,
            str(day),
            game["status"],
            h,
            a,
            game["hs"],
            game["gs"],
            game["home_penalty_score"],
            game["away_penalty_score"],
        ]
        if sheet or game["status"] == "not_started":
            require(key not in scheduled, "duplicate fixture")
            scheduled[key] = game
            if sheet:
                # The only native records this command finishes are blank bookings.
                row = [mid, str(day), "not_started", h, a, None, None, None, None]
        elif game["status"] != "canceled":
            require(game["status"] in ("finished", "awarded") and None not in row[:7], "unfinished")
            book(day, h, a)
            appearances.update((h, a))
        original.append(row)
    require(_digest(original) == review["native"], "changed native calendar")
    guest = _roster(conn, review, ed, appearances, holds, lock)
    changes, seen = [], set()
    for raw, home, away, hs, gs, url, *more in review["results"]:
        day = date.fromisoformat(raw)
        options = more[0] if more else {}
        require(
            len(more) <= 1
            and sid <= day.year <= sid + 1
            and day + MIN_AGE <= today
            and urlsplit(url).scheme == "https"
            and urlsplit(url).hostname,
            "date or report",
        )
        values = _values(day, hs, gs, options)
        book(day, home, away)
        sheet = "league-sheet:" + url
        require(sheet not in seen and ("vega", sheet) not in holds["match"].provider_keys, "disputed or repeated sheet")
        seen.add(sheet)
        previous = options.get("match")
        booking = scheduled.pop(previous, None)
        require(not previous or booking, "unverified booking")
        if sheet in stored:
            g = stored.pop(sheet)
            require(
                (not previous or (g["opta"] == previous and booking == g))
                and bool(g["has_playoff"]) == values.get("has_playoff", False)
                and (g["day"], g["h"], g["a"], g["hs"], g["gs"], g["status"])
                == (day, home, away, hs, gs, values["status"])
                and all(
                    g[f] == values.get(f)
                    for f in (
                        "home_penalty_score",
                        "away_penalty_score",
                        "home_score_90",
                        "away_score_90",
                        "home_score_et",
                        "away_score_et",
                    )
                ),
                "changed sheet",
            )
            continue
        mid = _scheduled(conn, sid, booking, [previous, raw], day, home, away, holds["match"]) if previous else None
        changes.append((sheet, {}, mid, home, away, values))
    require(not stored and not scheduled and (not guest or changes), "unresolved fixture")
    require(
        not conn.execute(
            """SELECT 1 FROM core.provider_ids WHERE entity_type='match'
                  AND provider='vega' AND provider_key=ANY(%s::text[]) LIMIT 1""",
            ([change[0] for change in changes],),
        ).fetchone(),
        "prior claim",
    )
    return guest, changes


def repair(conn, *, season, dry_run, at_most, plan_sha256):
    result = dict(status="ok", dry_run=dry_run, matches=0, updated=0)
    reviews = json.loads((Path(__file__).parent / "data/season_results.json").read_text())
    scope = [r for r in reviews if r["year"] == season]
    if (
        not scope
        or len({r["league"] for r in scope}) != len(scope)
        or (not dry_run and not (at_most and 1 <= at_most <= 1000 and plan_sha256))
    ):
        return result | {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='3s'")
            if not conn.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))"
            ).fetchone()[0]:
                return result | {"status": "busy"}
            holds = dict(
                club=_identity_holds(conn, "team"),
                match=_identity_holds(conn, "match"),
                confirmed=_confirmed_clubs(conn),
            )
            now = conn.execute("SELECT now()").fetchone()[0]
            plans = []
            for review in sorted(scope, key=lambda r: r["league"]):
                lock_scope(conn, "sportscore", "standings:" + review["league"])
                edition = _calendar_edition(conn, review | {"closing": True}, not dry_run)
                guest, changes = _plan(conn, review, edition, holds, not dry_run, now.date())
                plans.append((edition, guest, changes))
            keys = [c[0] for _, _, changes in plans for c in changes]
            require(len(keys) == len(set(keys)), "repeated report")
            result.update(
                matches=len(keys),
                editions=len(plans),
                plan_sha256=_digest([scope, [[ed, guest, [c[0] for c in changes]] for ed, guest, changes in plans]]),
            )
            if dry_run or not keys:
                return result
            if len(keys) > at_most:
                return result | {"status": "over_limit"}
            if result["plan_sha256"] != plan_sha256:
                return result | {"status": "changed_plan"}
            store = Store(conn)
            for edition, guest, changes in plans:
                if guest:
                    conn.execute(
                        "INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)",
                        (guest, edition[0]),
                    )
                for change in changes:
                    _apply(conn, store, edition, change, now)
            store._flush_dirty_scopes()
            store._flush_versions()
            return result | {"updated": len(keys)}
    except Conflict as exc:
        return result | {"status": "conflict", "league": review["league"], "reason": str(exc)}
