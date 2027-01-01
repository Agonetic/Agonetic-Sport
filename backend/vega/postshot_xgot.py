"""Agonetic Post-Shot xGOT & Trajectory Finishing Model (strictly POST-SHOT).

P(goal | framed non-blocked shot, start coordinates, goalmouth y/z, body part, situation, post-shot trajectory
qualifiers), scored in SQL with frozen coefficients. The fit and its walk-forward evaluation are in Agonetic-Research.

Why strictly POST-SHOT:
  - Uses Opta post-shot goalmouth placement (`102`/`103`) and ball-flight trajectory flags
    (`120` swerve_left, `121` swerve_right, `122` swerve_moving, `117` lob, `108` volley,
    `110` half_volley, `109` overhead, `133` deflected).
  - Never touches or feeds back into pre-shot xG (`vega.xg`).
  - The refresh of `agg.shot_trajectories` is partition-pruned (`season_id`) and idempotent (`IS DISTINCT FROM`), so
    `api.match_shots` serves the tags and the xGOT without locking `core.shots`.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

MODEL_VERSION = "postshot-xgot-v1"

# Baseline geometric post-shot features (location + goalmouth placement + pre-shot context).
BASE_FEATURES: tuple[str, ...] = (
    "intercept",
    "distance_30",
    "log_distance",
    "goal_angle",
    "abs_y_offset_20",
    "goal_lat_norm",
    "goal_lat_norm_sq",
    "goal_z_norm",
    "goal_z_norm_sq",
    "goal_corner_dist",
    "is_header",
    "is_left_foot",
    "is_other_body",
    "is_fast_break",
    "is_set_piece",
    "is_from_corner",
    "is_free_kick",
)

# Trajectory features added on top of BASE_FEATURES to test post-shot lift.
TRAJECTORY_FEATURES: tuple[str, ...] = (
    "is_swerve_left",
    "is_swerve_right",
    "is_swerve_moving",
    "is_swerve_inward",
    "is_swerve_outward",
    "swerve_x_dist_30",
    "is_volley",
    "is_half_volley",
    "is_overhead",
    "is_lob",
    "is_deflected",
)

FULL_FEATURES: tuple[str, ...] = BASE_FEATURES + TRAJECTORY_FEATURES

# Walk-forward verified coefficients (trained on 114,730 pre-2024 framed shots across
# EPL/Ligue_1/Primeira_Liga/UCL; out-of-sample 2024-2027 Log-Loss 0.4587 vs 0.4674 base).
FROZEN_COEFFICIENTS_V1: dict[str, float] = {
    "intercept": 0.850927,
    "distance_30": -2.145106,
    "log_distance": -0.908356,
    "goal_angle": 1.524119,
    "abs_y_offset_20": -0.897338,
    "goal_lat_norm": 2.077629,
    "goal_lat_norm_sq": 1.576931,
    "goal_z_norm": -2.24918,
    "goal_z_norm_sq": 3.524939,
    "goal_corner_dist": -0.1908,
    "is_header": -1.083051,
    "is_left_foot": -0.020066,
    "is_other_body": -0.801764,
    "is_fast_break": 0.640877,
    "is_set_piece": -0.143727,
    "is_from_corner": -0.260871,
    "is_free_kick": 0.079573,
    "is_swerve_left": 0.28518,
    "is_swerve_right": 0.38015,
    "is_swerve_moving": 1.147793,
    "is_swerve_inward": 0.166092,
    "is_swerve_outward": 0.328425,
    "swerve_x_dist_30": 0.469136,
    "is_volley": -0.175556,
    "is_half_volley": -0.085855,
    "is_overhead": 0.580291,
    "is_lob": 1.325283,
    "is_deflected": 0.659096,
}


# ---------------------------------------------------------------------------
# Guardrail-compliant SQL Refresher for agg.shot_trajectories (W2 + W3)
# ---------------------------------------------------------------------------

# Partition-pruned (`season_id = %(sid)s::smallint`), idempotent (`IS DISTINCT FROM`) upsert
# from Opta `core.match_actions` joined onto `core.shots` by `(season_id, match_id, provider_shot_key)`.
# Computes `agonetic_xgot` with a bounded logit.
# Key-only POSIX regex matching Opta qualifier IDs in both JSON (`{"120": null}`) and
# delimited (`120:1,22:1` / `120,22`) strings while NEVER matching numeric values after `:`
# (such as related event IDs `"55": "120"` or `"233": "120"`).
def _qkey_pattern(qid: str) -> str:
    return f'(^|[{{,;])\\s*"?{qid}"?\\s*([:,;]|$)'


def _qkey_sql(qid: str) -> str:
    return f"(a.qualifiers ~ '{_qkey_pattern(qid)}')"


def _refresh_trajectories_sql(*, changed_only: bool) -> str:
    # Select actions, shots and obsolete predictions from exactly the same
    # matches. A short pass cannot disprove evidence outside that set.
    def scope(alias):
        return f" AND {alias}.match_id = ANY(%(matches)s)" if changed_only else ""

    materialized = "MATERIALIZED " if changed_only else ""
    return f"""
WITH opta_shots AS {materialized}(
  SELECT
    a.season_id,
    a.match_id,
    a.ordinal, a.team_id, a.player_id, a.minute, a.second,
    a.event_id::text AS provider_shot_key,
    a.qualifiers IS NOT NULL AS has_qualifiers,
    CASE a.type_code WHEN 13 THEN 'miss' WHEN 14 THEN 'post' WHEN 15 THEN 'saved' WHEN 16 THEN 'goal' END AS outcome,
    CASE a.period_code WHEN 1 THEN 'first_half' WHEN 2 THEN 'second_half' WHEN 3 THEN 'extra_time'
                       WHEN 4 THEN 'extra_time' WHEN 5 THEN 'penalties' END AS period,
    CASE
      WHEN {_qkey_sql("122")}
        OR ({_qkey_sql("120")} AND {_qkey_sql("121")})
        THEN 'swerve_moving'
      WHEN {_qkey_sql("120")} THEN 'swerve_left'
      WHEN {_qkey_sql("121")} THEN 'swerve_right'
      ELSE 'straight'
    END AS curve_label,
    CASE
      WHEN {_qkey_sql("117")} THEN 'lob'
      WHEN {_qkey_sql("116")} THEN 'dipping'
      WHEN {_qkey_sql("115")} THEN 'rising'
      ELSE 'flat'
    END AS vertical_label,
    CASE
      WHEN {_qkey_sql("109")} THEN 'overhead'
      WHEN {_qkey_sql("111")} THEN 'diving_header'
      WHEN {_qkey_sql("108")} THEN 'volley'
      WHEN {_qkey_sql("110")} THEN 'half_volley'
      ELSE 'standard'
    END AS technique,
    {_qkey_sql("133")} AS is_deflected
  FROM core.match_actions a
  WHERE a.season_id = %(sid)s::smallint{scope("a")}
    AND a.type_code IN (13, 14, 15, 16)
    AND a.event_id IS NOT NULL
),
-- A provider key can recur on either side. Require a unique compatible
-- pairing before copying any evidence, including on an incremental pass.
candidates AS (
  SELECT
    count(*) OVER (PARTITION BY s.match_id, s.shot_no) AS actions,
    count(*) OVER (PARTITION BY o.match_id, o.ordinal) AS shots,
    o.has_qualifiers,
    s.season_id,
    s.match_id,
    s.shot_no,
    o.curve_label,
    o.vertical_label,
    o.technique,
    o.is_deflected,
    s.outcome::text AS outcome,
    s.body_part::text AS body_part,
    s.situation::text AS situation,
    s.period::text AS period,
    s.is_own_goal,
    s.is_blocked,
    s.x::float8 AS x_m,
    s.y::float8 AS y_m,
    s.goal_crossed_y::float8 AS gy_m,
    s.goal_crossed_z::float8 AS gz_m
  FROM core.shots s
  JOIN opta_shots o
    ON o.season_id = s.season_id
   AND o.match_id = s.match_id
   AND o.provider_shot_key = s.provider_shot_key
  WHERE s.season_id = %(sid)s::smallint{scope("s")}
    AND s.provider_shot_key IS NOT NULL
    AND coalesce(s.team_id = o.team_id, true)
    AND coalesce(s.player_id = o.player_id, true)
    AND coalesce(s.minute = o.minute, true)
    AND coalesce(s.second = o.second, true)
    AND coalesce(s.period::text = o.period, true)
    AND coalesce(s.outcome::text = o.outcome, true)
),
matched AS (
  SELECT * FROM candidates WHERE actions = 1 AND shots = 1 AND has_qualifiers
),
features AS (
  SELECT
    m.season_id,
    m.match_id,
    m.shot_no,
    m.curve_label,
    m.vertical_label,
    m.technique,
    m.is_deflected,
    (
      m.outcome IN ('goal', 'saved')
      AND m.is_own_goal IS NOT TRUE
      AND m.is_blocked IS NOT TRUE
      AND m.situation IS DISTINCT FROM 'penalty'
      AND m.period IS DISTINCT FROM 'penalties'
      AND m.x_m BETWEEN 0.0 AND 105.0
      AND m.y_m BETWEEN 0.0 AND 68.0
      AND NOT (m.x_m = 0.0 AND m.y_m = 0.0)
      AND m.gy_m IS NOT NULL
      AND m.gz_m IS NOT NULL
      AND abs(m.gy_m - 34.0) / 3.66 <= 1.25
      AND greatest(0.0::float8, m.gz_m) / 2.44 <= 1.25
    ) AS eligible,
    greatest(0.2::float8, 105.0 - m.x_m) AS dx,
    m.y_m - 34.0 AS dy,
    least(1.35::float8, abs(m.gy_m - 34.0) / 3.66) AS lat_norm,
    least(1.35::float8, greatest(0.0::float8, m.gz_m) / 2.44) AS z_norm,
    m.body_part,
    m.situation
  FROM matched m
),
scored AS (
  SELECT
    f.season_id,
    f.match_id,
    f.shot_no,
    f.curve_label,
    f.vertical_label,
    f.technique,
    f.is_deflected,
    CASE
      WHEN f.eligible IS NOT TRUE THEN NULL::real
      ELSE (
        1.0 / (
          1.0 + exp(
            -greatest(
              -20.0::float8,
              least(
                20.0::float8,
                %(c_intercept)s::float8
                + %(c_distance_30)s::float8 * (sqrt(f.dx * f.dx + f.dy * f.dy) / 30.0)
                + %(c_log_distance)s::float8 * ln(1.0 + sqrt(f.dx * f.dx + f.dy * f.dy))
                + %(c_goal_angle)s::float8 * abs(atan2(3.66 - f.dy, f.dx) - atan2(-3.66 - f.dy, f.dx))
                + %(c_abs_y_offset_20)s::float8 * (abs(f.dy) / 20.0)
                + %(c_goal_lat_norm)s::float8 * f.lat_norm
                + %(c_goal_lat_norm_sq)s::float8 * (f.lat_norm * f.lat_norm)
                + %(c_goal_z_norm)s::float8 * f.z_norm
                + %(c_goal_z_norm_sq)s::float8 * (f.z_norm * f.z_norm)
                + %(c_goal_corner_dist)s::float8 * sqrt(f.lat_norm * f.lat_norm + f.z_norm * f.z_norm)
                + CASE WHEN f.body_part = 'header' THEN %(c_is_header)s::float8 ELSE 0.0 END
                + CASE WHEN f.body_part = 'left_foot' THEN %(c_is_left_foot)s::float8 ELSE 0.0 END
                + CASE WHEN f.body_part = 'other' THEN %(c_is_other_body)s::float8 ELSE 0.0 END
                + CASE WHEN f.situation = 'fast_break' THEN %(c_is_fast_break)s::float8 ELSE 0.0 END
                + CASE WHEN f.situation = 'set_piece' THEN %(c_is_set_piece)s::float8 ELSE 0.0 END
                + CASE WHEN f.situation = 'from_corner' THEN %(c_is_from_corner)s::float8 ELSE 0.0 END
                + CASE WHEN f.situation = 'free_kick' THEN %(c_is_free_kick)s::float8 ELSE 0.0 END
                + CASE WHEN f.curve_label = 'swerve_left' THEN %(c_is_swerve_left)s::float8 ELSE 0.0 END
                + CASE WHEN f.curve_label = 'swerve_right' THEN %(c_is_swerve_right)s::float8 ELSE 0.0 END
                + CASE WHEN f.curve_label = 'swerve_moving' THEN %(c_is_swerve_moving)s::float8 ELSE 0.0 END
                + CASE WHEN (f.body_part = 'right_foot' AND f.curve_label = 'swerve_left')
                         OR (f.body_part = 'left_foot' AND f.curve_label = 'swerve_right')
                       THEN %(c_is_swerve_inward)s::float8 ELSE 0.0 END
                + CASE WHEN (f.body_part = 'right_foot' AND f.curve_label = 'swerve_right')
                         OR (f.body_part = 'left_foot' AND f.curve_label = 'swerve_left')
                       THEN %(c_is_swerve_outward)s::float8 ELSE 0.0 END
                + CASE WHEN f.curve_label IN ('swerve_left', 'swerve_right', 'swerve_moving')
                       THEN %(c_swerve_x_dist_30)s::float8 * (sqrt(f.dx * f.dx + f.dy * f.dy) / 30.0)
                       ELSE 0.0 END
                + CASE WHEN f.technique = 'volley' THEN %(c_is_volley)s::float8 ELSE 0.0 END
                + CASE WHEN f.technique = 'half_volley' THEN %(c_is_half_volley)s::float8 ELSE 0.0 END
                + CASE WHEN f.technique = 'overhead' THEN %(c_is_overhead)s::float8 ELSE 0.0 END
                + CASE WHEN f.vertical_label = 'lob' THEN %(c_is_lob)s::float8 ELSE 0.0 END
                + CASE WHEN f.is_deflected THEN %(c_is_deflected)s::float8 ELSE 0.0 END
              )
            )
          )
        )
      )::real
    END AS agonetic_xgot
  FROM features f
),
-- The same slot may now hold a different shot. Reuse this pass's key
-- matches so the short pass never has to scan a season of actions.
unsupported AS (
  SELECT t.season_id, t.match_id, t.shot_no
  FROM agg.shot_trajectories t
  WHERE t.season_id = %(sid)s::smallint{scope("t")}
    AND t.source = 'opta_qualifiers'
    AND NOT EXISTS (
      SELECT 1 FROM matched m
      WHERE (m.season_id, m.match_id, m.shot_no) = (t.season_id, t.match_id, t.shot_no)
    )
),
discarded AS (
  DELETE FROM agg.shot_trajectories t USING unsupported u
  WHERE (t.season_id, t.match_id, t.shot_no) = (u.season_id, u.match_id, u.shot_no)
    AND t.source = 'opta_qualifiers' AND t.swerve_signed_m IS NULL
  RETURNING 1
),
-- An independent measurement can share a row with generated facts.
cleared AS (
  UPDATE agg.shot_trajectories t
  SET curve_label = NULL, vertical_label = NULL, technique = NULL, is_deflected = false,
      agonetic_xgot = NULL, updated_at = now()
  FROM unsupported u
  WHERE (t.season_id, t.match_id, t.shot_no) = (u.season_id, u.match_id, u.shot_no)
    AND t.source = 'opta_qualifiers' AND t.swerve_signed_m IS NOT NULL
    AND (t.curve_label IS NOT NULL OR t.vertical_label IS NOT NULL OR t.technique IS NOT NULL
         OR t.is_deflected OR t.agonetic_xgot IS NOT NULL)
  RETURNING 1
),
written AS (
  INSERT INTO agg.shot_trajectories (
    season_id, match_id, shot_no, curve_label, vertical_label, technique, is_deflected,
    agonetic_xgot, source, model_version
  )
  SELECT
    sc.season_id, sc.match_id, sc.shot_no,
    sc.curve_label, sc.vertical_label, sc.technique, sc.is_deflected,
    sc.agonetic_xgot, 'opta_qualifiers', %(model_version)s
  FROM scored sc
  ON CONFLICT (season_id, match_id, shot_no) DO UPDATE SET
    curve_label = EXCLUDED.curve_label,
    vertical_label = EXCLUDED.vertical_label,
    technique = EXCLUDED.technique,
    is_deflected = EXCLUDED.is_deflected,
    agonetic_xgot = EXCLUDED.agonetic_xgot,
    source = EXCLUDED.source,
    model_version = EXCLUDED.model_version,
    updated_at = now()
  WHERE agg.shot_trajectories.source = 'opta_qualifiers'
    AND (
      agg.shot_trajectories.curve_label,
      agg.shot_trajectories.vertical_label,
      agg.shot_trajectories.technique,
      agg.shot_trajectories.is_deflected,
      agg.shot_trajectories.agonetic_xgot,
      agg.shot_trajectories.model_version
    ) IS DISTINCT FROM (
      EXCLUDED.curve_label,
      EXCLUDED.vertical_label,
      EXCLUDED.technique,
      EXCLUDED.is_deflected,
      EXCLUDED.agonetic_xgot,
      EXCLUDED.model_version
    )
  RETURNING 1
)
SELECT (SELECT count(*) FROM written) + (SELECT count(*) FROM cleared),
       (SELECT count(*) FROM discarded)
"""


REFRESH_SEASON_TRAJECTORIES_SQL = _refresh_trajectories_sql(changed_only=False)
REFRESH_MATCHES_TRAJECTORIES_SQL = _refresh_trajectories_sql(changed_only=True)

# A season's actions fill several GB. A pass reads them all when none has in WHOLE_EVERY (ops.daily_steps keeps the date), and
# otherwise only those of the matches changed since that one: every writer of core.shots and core.match_actions dates the match,
# as worker.due_seasons() counts on. OVERLAP covers a write begun before that pass and committed after it.
WHOLE_EVERY = timedelta(days=14)
OVERLAP = timedelta(days=1)

CHANGED_MATCHES_SQL = """
SELECT m.id FROM core.matches m WHERE m.season_id = %(sid)s::smallint AND m.updated_at >= %(since)s
UNION
SELECT m.id FROM ops.resource_versions v JOIN core.matches m ON m.id = v.resource_id AND m.season_id = %(sid)s::smallint
WHERE v.resource_kind = 'match' AND v.updated_at >= %(since)s
"""

PRUNE_SEASON_ORPHAN_TRAJECTORIES_SQL = """
DELETE FROM agg.shot_trajectories t
WHERE t.season_id = %(sid)s::smallint
  AND NOT EXISTS (
    SELECT 1 FROM core.shots s
    WHERE s.season_id = %(sid)s::smallint
      AND s.match_id = t.match_id
      AND s.shot_no = t.shot_no
  );
"""


def sql_params_for_season(
    season: int,
    *,
    coefficients: dict[str, float] | None = None,
    model_version: str = MODEL_VERSION,
) -> dict[str, Any]:
    """Build SQL parameter dict for `REFRESH_SEASON_TRAJECTORIES_SQL`."""
    coeff = coefficients or FROZEN_COEFFICIENTS_V1
    params: dict[str, Any] = {"sid": int(season), "model_version": model_version}
    for name in FULL_FEATURES:
        params[f"c_{name}"] = float(coeff[name])
    return params


def refresh_season_trajectories(
    conn,
    season: int,
    *,
    coefficients: dict[str, float] | None = None,
) -> tuple[int, int]:
    """Populate `agg.shot_trajectories` and prune season orphans in one atomic transaction.

    Returns `(rows_changed, rows_pruned)`. Other coefficients than the model's read the whole season and leave no date.
    """
    params = sql_params_for_season(season, coefficients=coefficients)
    if coefficients:
        params["model_version"] = f"{MODEL_VERSION}-study"
    step = f"shot trajectories {MODEL_VERSION} {int(season)}"
    with conn.transaction():
        whole = None if coefficients else conn.execute(
            "SELECT last_success_at FROM ops.daily_steps WHERE step = %s AND last_success_at > now() - %s", (step, WHOLE_EVERY)
        ).fetchone()
        if whole:
            since = {"sid": int(season), "since": whole[0] - OVERLAP}
            params["matches"] = [match for (match,) in conn.execute(CHANGED_MATCHES_SQL, since).fetchall()]
        changed, pruned = conn.execute(REFRESH_MATCHES_TRAJECTORIES_SQL if whole else REFRESH_SEASON_TRAJECTORIES_SQL, params).fetchone()
        pruned += conn.execute(PRUNE_SEASON_ORPHAN_TRAJECTORIES_SQL, {"sid": int(season)}).rowcount
        if coefficients:
            # The next published pass must replace every study prediction even
            # when no underlying match has changed. Roll back both on failure.
            conn.execute("DELETE FROM ops.daily_steps WHERE step = %s", (step,))
        elif not whole:
            conn.execute(
                """INSERT INTO ops.daily_steps(step, last_success_on, last_success_at) VALUES (%s, (now() AT TIME ZONE 'UTC')::date, now())
                   ON CONFLICT (step) DO UPDATE SET last_success_on = EXCLUDED.last_success_on,
                     last_success_at = EXCLUDED.last_success_at, updated_at = now()""",
                (step,),
            )
    return int(changed), int(pruned)


def refresh(conn, season: int) -> tuple[int, int]:
    """Worker/models daily hook alias matching `xg.refresh(conn, season)`."""
    return refresh_season_trajectories(conn, season)
