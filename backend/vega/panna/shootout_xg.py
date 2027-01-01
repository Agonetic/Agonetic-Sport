"""Rebuild missing in-game xG after an older shoot-out correction purged the entire fixture."""

from collections import Counter, defaultdict
import re

import psycopg

from .. import xg
from .halves import _by_season
from .ingest import _lock_and_verify_current_opta_matches
from .kick_periods import _digest, _owners
from .missing_shot_periods import _LOCK, _can_refresh_shot_xg, _pending


_DECIDED = """m.status='finished' AND m.computed_shootout IS NULL
              AND m.home_penalty_score <> m.away_penalty_score"""
CANDIDATES = f"""
SELECT m.id, m.revision, m.home_penalty_score, m.away_penalty_score, q.shot_no, q.xg::real, q.shot_version
FROM ({xg.MATCH_SCORES}) q(season_id, match_id, shot_no, xg, model_id, shot_version)
JOIN core.matches m ON m.id=q.match_id AND m.season_id=q.season_id
WHERE {_DECIDED}
  AND EXISTS (SELECT 1 FROM core.shots k WHERE k.season_id=%(season)s::smallint
              AND k.match_id=ANY(%(matches)s::integer[]) AND k.match_id=m.id AND k.period='penalties')
  AND NOT EXISTS (SELECT 1 FROM agg.shot_xg a WHERE a.season_id=%(season)s::smallint
                  AND a.match_id=ANY(%(matches)s::integer[]) AND a.match_id=m.id)
ORDER BY m.id, q.shot_no"""


def _plan(conn, calc, model, scope, *, lock=False):
    owners = {(sid, mid): owner[0] for sid, mid, owner in _owners(conn, scope, lock=lock)}
    for sid, mids in _by_season(owners).items():
        # Even two shots at the same coordinates can change keys. Bind the
        # preview to all attempts, including the kicks omitted by the model.
        sheets = defaultdict(list)
        for mid, *shot in conn.execute(
            """SELECT match_id,shot_no,provider_shot_key,period,team_id,player_id,minute,second,
                      body_part,situation,outcome,x,y,is_own_goal
               FROM core.shots WHERE season_id=%s AND match_id=ANY(%s) ORDER BY match_id,shot_no"""
            + (" FOR SHARE" if lock else ""), (sid, mids)):
            sheets[mid].append(shot)
        digests = {mid: _digest(sheet) for mid, sheet in sheets.items()}
        args = dict(season=sid, matches=mids, model=model[0], penalty=model[2], **dict(zip(xg.TERMS, model[3:])))
        for mid, revision, home, away, no, score, version in calc.execute(CANDIDATES, args):
            yield sid, mid, owners[sid, mid], revision, home, away, digests[mid], no, score, version


def _restore(conn, calc, model, planned):
    scope = _by_season((sid, mid) for sid, mid, *_ in planned)
    pairs = {(key, mid) for _, mid, key, *_ in planned}
    with conn.transaction(), calc.transaction():
        conn.execute("SET LOCAL lock_timeout='2s'")
        calc.execute("SET LOCAL lock_timeout='2s'")
        if _lock_and_verify_current_opta_matches(conn, pairs) != pairs:
            return "changed"
        calc.execute("SELECT id FROM agg.xg_models WHERE id=%s FOR SHARE", (model[0],))
        if (_pending(conn) or xg._latest(calc) != model
                or list(_plan(conn, calc, model, scope, lock=True)) != planned):
            return "changed"
        # Recompute no other fixture, and never update an existing calculation.
        # A concurrent publication aborts the transaction instead of replacing it.
        values = [(sid, mid, no, score, version) for sid, mid, *_, no, score, version in planned]
        calc.execute("""WITH filled AS (
              INSERT INTO agg.shot_xg(season_id,match_id,shot_no,xg,model_id,shot_version)
              SELECT sid,mid,no,value,%s,version FROM unnest(%s::smallint[],%s::integer[],%s::smallint[],%s::real[],%s::uuid[])
                AS v(sid,mid,no,value,version) ORDER BY sid,mid,no RETURNING match_id
            )
            INSERT INTO ops.resource_versions(resource_kind, resource_id)
            SELECT 'match',match_id FROM filled GROUP BY match_id ORDER BY match_id
            ON CONFLICT (resource_kind,resource_id) DO UPDATE
              SET version=ops.resource_versions.version+1, updated_at=now()""",
                     (model[0], *map(list, zip(*values))))
    return "ok"


def repair(conn, *, calc_conn=None, dry_run=False, at_most=None, plan_sha256=None):
    report = dict(status="ok", dry_run=dry_run, shots=0, matches=0, updated=0)
    if (dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= 10000
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return report | {"status": "locked"}
    try:
        if _pending(conn):
            return report | {"status": "pending_calculations"}
        calc = calc_conn or conn
        if not _can_refresh_shot_xg(calc) or not calc.execute(
            """SELECT has_table_privilege(current_user, to_regclass('core.matches'), 'SELECT')
                  AND has_any_column_privilege(current_user, to_regclass('agg.xg_models'), 'UPDATE')"""
        ).fetchone()[0]:
            return report | {"status": "calculation_access_required"}
        model = xg._latest(calc)
        if model is None:
            return report | {"status": "model_unavailable"}
        scope = _by_season(conn.execute(f"SELECT m.season_id,m.id FROM core.matches m WHERE {_DECIDED}"))
        planned = list(_plan(conn, calc, model, scope))
        counts = Counter((sid, mid) for sid, mid, *_ in planned)
        report.update(plan=_digest([model, planned]), matches=len(counts), shots=len(planned),
                      targets_sha256=_digest(sorted((s, m, n) for (s, m), n in counts.items())))
        if dry_run:
            return report
        if len(planned) > at_most:
            return report | {"status": "too_many"}
        if report["plan"] != plan_sha256:
            return report | {"status": "changed"}
        if planned:
            try:
                status = _restore(conn, calc, model, planned)
            except psycopg.errors.LockNotAvailable:
                return report | {"status": "locked"}
            except psycopg.errors.UniqueViolation:
                return report | {"status": "changed"}
            if status != "ok":
                return report | {"status": status}
            report["updated"] = len(planned)
        return report
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")
