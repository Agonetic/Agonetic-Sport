-- vega:online
-- Keep 259's coverage and minute rules. An Opta own goal (F24 key 28)
-- counts as a touch, never a forward's goal, shot or expected goal.
SET LOCAL lock_timeout = '3s';

-- Match shot_trajectory.parse_raw_qualifiers: a JSON key or a delimited
-- identifier. A value of 28, or the identifier 128, is not that flag.
CREATE FUNCTION core.opta_own_goal(flags text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog AS $$
BEGIN
  IF flags IS JSON OBJECT THEN
    RETURN EXISTS (SELECT FROM json_object_keys(flags::json) k WHERE btrim(k)='28');
  END IF;
  RETURN flags ~ '(^|[,;])\s*28\s*([:;,]|$)';
END
$$;
REVOKE ALL ON FUNCTION core.opta_own_goal(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.opta_own_goal(text) TO vega_read, vega_collect, vega_calc;

CREATE OR REPLACE VIEW api.player_half_coverage AS
WITH pitch_h AS (
  SELECT h.season_id, h.player_id, h.period::text AS period, h.minutes_played, h.goals, h.total_shots,
    CASE WHEN h.xg IS NULL THEN CASE WHEN h.total_shots = 0 THEN 0::numeric END
         WHEN h.xg NOT IN ('NaN', 'Infinity', '-Infinity') THEN core.real_decimal(h.xg) END AS xg,
    h.accurate_passes, h.touches, h.duels_won, h.recoveries, h.touches_opp_box, h.dribbles_succeeded, h.tackles
  FROM core.player_match_half_stats h
  JOIN core.matches m ON m.id = h.match_id AND m.season_id = h.season_id AND m.status = 'finished'
  WHERE h.minutes_played > 0
), opta_h AS (
  SELECT s.season_id, s.player_id, oa.period,
    greatest(1, least(45,
      CASE
        WHEN oa.period_count = 1 THEN s.minutes_played
        -- A starter played the first half whole; a substitute who came on before the break, the second.
        WHEN (oa.period = 'first_half') = (lp.is_starter IS NOT FALSE) THEN s.minutes_played
        ELSE s.minutes_played - 45
      END
    ))::integer AS minutes_played,
    oa.goals, oa.total_shots,
    coalesce(os.xg, CASE WHEN oa.total_shots = 0 THEN 0::numeric END) AS xg,
    oa.accurate_passes, oa.touches, oa.duels_won, oa.recoveries, oa.touches_opp_box, oa.dribbles_succeeded, oa.tackles
  FROM core.player_match_stats s
  JOIN core.matches m ON m.id = s.match_id AND m.season_id = s.season_id AND m.status = 'finished'
  LEFT JOIN core.lineup_players lp ON lp.season_id = s.season_id AND lp.match_id = s.match_id AND lp.player_id = s.player_id
  CROSS JOIN LATERAL (
    SELECT CASE a.period_code WHEN 1 THEN 'first_half' WHEN 2 THEN 'second_half' END AS period,
      (count(*) OVER ())::integer AS period_count,
      (count(*) FILTER (WHERE a.type_code = 16 AND core.opta_own_goal(a.qualifiers) IS NOT TRUE))::integer AS goals,
      (count(*) FILTER (WHERE a.type_code IN (13, 14, 15, 16) AND core.opta_own_goal(a.qualifiers) IS NOT TRUE))::integer AS total_shots,
      (count(*) FILTER (WHERE a.type_code = 1 AND a.outcome_code = 1))::integer AS accurate_passes,
      count(*)::integer AS touches,
      NULL::integer AS duels_won,
      (count(*) FILTER (WHERE a.type_code = 49))::integer AS recoveries,
      (count(*) FILTER (WHERE a.x >= 83.0 AND a.y BETWEEN 21.1 AND 78.9))::integer AS touches_opp_box,
      (count(*) FILTER (WHERE a.type_code = 3 AND a.outcome_code = 1))::integer AS dribbles_succeeded,
      (count(*) FILTER (WHERE a.type_code = 7))::integer AS tackles
    FROM core.match_actions a
    WHERE a.season_id = s.season_id AND a.match_id = s.match_id AND a.player_id = s.player_id
      AND a.period_code IN (1, 2)
      AND (a.type_code IS NULL OR a.type_code NOT IN (17, 43))
    GROUP BY a.period_code
  ) oa
  LEFT JOIN LATERAL (
    SELECT sum(core.real_decimal(sh.xg)) AS xg
    FROM core.shots sh
    WHERE sh.season_id = s.season_id AND sh.match_id = s.match_id AND sh.player_id = s.player_id
      AND sh.period::text = oa.period AND sh.is_own_goal IS NOT TRUE
      AND sh.xg IS NOT NULL AND sh.xg NOT IN ('NaN', 'Infinity', '-Infinity')
  ) os ON true
  WHERE s.minutes_played > 0
    AND NOT EXISTS (
      SELECT 1 FROM core.player_match_half_stats h
      WHERE h.season_id = s.season_id AND h.match_id = s.match_id AND h.player_id = s.player_id
    )
), h AS (
  SELECT * FROM pitch_h
  UNION ALL
  SELECT * FROM opta_h
), c AS (
  SELECT h.*,
    (h.touches IS NOT NULL AND h.goals IS NOT NULL AND h.total_shots IS NOT NULL AND h.xg IS NOT NULL
     AND h.accurate_passes IS NOT NULL AND h.duels_won IS NOT NULL AND h.recoveries IS NOT NULL
     AND h.touches_opp_box IS NOT NULL AND h.dribbles_succeeded IS NOT NULL AND h.tackles IS NOT NULL) AS complete
  FROM h
)
SELECT c.season_id, c.player_id AS player_key, c.period,
  count(*)::integer AS matches,
  sum(c.minutes_played)::integer AS minutes,
  (count(*) FILTER (WHERE NOT c.complete))::integer AS excluded_matches,
  coalesce(sum(c.minutes_played) FILTER (WHERE NOT c.complete), 0)::integer AS excluded_minutes,
  sum(c.goals)::integer AS goals_sum, count(c.goals)::integer AS goals_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.goals IS NOT NULL), 0)::integer AS goals_minutes,
  sum(c.total_shots)::integer AS shots_sum, count(c.total_shots)::integer AS shots_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.total_shots IS NOT NULL), 0)::integer AS shots_minutes,
  sum(c.xg) AS xg_sum, count(c.xg)::integer AS xg_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.xg IS NOT NULL), 0)::integer AS xg_minutes,
  sum(c.touches_opp_box)::integer AS touches_box_sum, count(c.touches_opp_box)::integer AS touches_box_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.touches_opp_box IS NOT NULL), 0)::integer AS touches_box_minutes,
  sum(c.dribbles_succeeded)::integer AS dribbles_sum, count(c.dribbles_succeeded)::integer AS dribbles_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.dribbles_succeeded IS NOT NULL), 0)::integer AS dribbles_minutes,
  sum(c.accurate_passes)::integer AS passes_sum, count(c.accurate_passes)::integer AS passes_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.accurate_passes IS NOT NULL), 0)::integer AS passes_minutes,
  sum(c.touches)::integer AS touches_sum, count(c.touches)::integer AS touches_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.touches IS NOT NULL), 0)::integer AS touches_minutes,
  sum(c.duels_won)::integer AS duels_won_sum, count(c.duels_won)::integer AS duels_won_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.duels_won IS NOT NULL), 0)::integer AS duels_won_minutes,
  sum(c.tackles)::integer AS tackles_sum, count(c.tackles)::integer AS tackles_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.tackles IS NOT NULL), 0)::integer AS tackles_minutes,
  sum(c.recoveries)::integer AS recoveries_sum, count(c.recoveries)::integer AS recoveries_count,
  coalesce(sum(c.minutes_played) FILTER (WHERE c.recoveries IS NOT NULL), 0)::integer AS recoveries_minutes
FROM c
GROUP BY c.season_id, c.player_id, c.period;
