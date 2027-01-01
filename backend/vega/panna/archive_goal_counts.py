"""Refresh one published season's goal counters after a reviewed archive repair."""
import hashlib
import re

import psycopg

from .archive_plans import canonical


# The goals half of agg.refresh_archive_seasons (189), pruned to one season.
# A match in the results archive can also have goals.
COUNTS = """
SELECT count(DISTINCT cs.archive_key)::integer, count(*)::integer,
       sum(e.goals)::integer, sum(e.disagreements)::integer, max(m.match_date)
FROM (
  SELECT match_id, count(*) AS goals, count(*) FILTER (WHERE score_disagreement) AS disagreements
  FROM core.match_events
  WHERE season_id = %(season)s::smallint AND event_type = 'goal'
  GROUP BY match_id
) e
JOIN core.matches m ON m.season_id = %(season)s::smallint AND m.id = e.match_id
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
WHERE m.archive_key IS NOT NULL
HAVING count(*) > 0
"""
FIELDS = ("goal_competitions", "goal_matches", "goal_events", "score_disagreements", "latest_goal_match")


def _values(row):
    return dict(zip(FIELDS, (*row[:-1], row[-1].isoformat() if row[-1] else None), strict=True))


def refresh(conn, *, season, dry_run, at_most, plan_sha256):
    if not season or not 1 <= season <= 32767:
        return {"status": "invalid_scope"}
    if dry_run:
        if at_most is not None or plan_sha256 is not None:
            return {"status": "invalid_scope"}
    elif at_most != 1 or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""):
        return {"status": "invalid_scope"}

    try:
        with conn.transaction():
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif not conn.execute("""
                SELECT pg_try_advisory_xact_lock(92003, 0)
                   AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))
            """).fetchone()[0]:
                return {"status": "locked"}
            conn.execute("SET LOCAL statement_timeout = '6s'")
            conn.execute("SET LOCAL lock_timeout = '1s'")
            # A repair bumps this same version before committing. Keep it
            # stable while publishing, without blocking a preview or a reader.
            revision = conn.execute("""
                SELECT version FROM ops.resource_versions
                WHERE resource_kind='archive_season' AND resource_id=%s
                """ + ("" if dry_run else "FOR SHARE NOWAIT"), (season,)).fetchone()
            if revision is None:
                return {"status": "unavailable"}
            old = conn.execute("""
                SELECT goal_competitions,goal_matches,goal_events,score_disagreements,latest_goal_match
                FROM agg.archive_seasons WHERE season_id=%s
                """ + ("" if dry_run else "FOR UPDATE NOWAIT"), (season,)).fetchone()
            if old is None:
                return {"status": "unavailable"}
            new = conn.execute(COUNTS, {"season": season}).fetchone()
            if new is None:
                return {"status": "unavailable"}
            plan = dict(season=season, version=revision[0], before=_values(old), after=_values(new))
            digest = hashlib.sha256(canonical(plan).encode()).hexdigest()
            if not dry_run and plan_sha256 != digest:
                return {"status": "plan_changed"}
            changed = int(old != new)
            if not dry_run and changed:
                saved = conn.execute("""
                    UPDATE agg.archive_seasons SET goal_competitions=%s, goal_matches=%s, goal_events=%s,
                        score_disagreements=%s, latest_goal_match=%s
                    WHERE season_id=%s
                    RETURNING goal_competitions,goal_matches,goal_events,score_disagreements,latest_goal_match
                    """, (*new, season)).fetchone()
                if saved != new:
                    raise RuntimeError("archive goal counters did not match the reviewed totals")
            return dict(plan, status="ok", dry_run=dry_run, plan_sha256=digest,
                        changes=changed, updated=0 if dry_run else changed)
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
