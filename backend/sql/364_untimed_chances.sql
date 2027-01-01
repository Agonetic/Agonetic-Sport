-- vega:online
-- Two shots without a clock need not be rebounds. Keep each one by its number in the match.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE FUNCTION agg.match_xpts_v3(
  season_key smallint,
  match_key integer,
  team_key integer,
  opp_key integer,
  xg_for double precision,
  xg_against double precision
) RETURNS agg.xpts_result
LANGUAGE plpgsql STABLE PARALLEL SAFE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  p_for double precision[];
  p_against double precision[];
  n_for integer := 0;
  n_against integer := 0;
BEGIN
  IF xg_for IS NULL OR xg_against IS NULL THEN
    RETURN NULL;
  END IF;
  -- Collapse same-team same-minute rebound shots via 1 - prod(1 - p_i). Minute 48 exists in both halves.
  WITH match_shots AS (
    SELECT s.team_id, s.period,
      s.minute, CASE WHEN s.minute IS NULL THEN s.shot_no END AS untimed_shot,
      coalesce(s.minute_added, 0) AS minute_added,
      greatest(0::double precision, least(1::double precision, s.xg::double precision)) AS p
    FROM core.shots s
    WHERE s.season_id = season_key
      AND s.match_id = match_key
      AND s.team_id IN (team_key, opp_key)
      AND s.period IS DISTINCT FROM 'penalties'
      AND s.is_own_goal IS NOT TRUE
      AND s.xg IS NOT NULL
  ),
  collapsed AS (
    SELECT team_id,
      1.0 - exp(sum(ln(greatest(1e-9::double precision, 1.0 - p)))) AS p_seq
    FROM match_shots
    GROUP BY team_id, period, minute, minute_added, untimed_shot
  )
  SELECT
    coalesce(array_agg(p_seq) FILTER (WHERE team_id = team_key), ARRAY[]::double precision[]),
    coalesce(array_agg(p_seq) FILTER (WHERE team_id = opp_key), ARRAY[]::double precision[]),
    count(*) FILTER (WHERE team_id = team_key),
    count(*) FILTER (WHERE team_id = opp_key)
  INTO p_for, p_against, n_for, n_against
  FROM collapsed;

  -- Use shot-by-shot Poisson-Binomial whenever shot coverage matches both sides (allowing true 0-shot sides).
  IF (n_for > 0 OR n_against > 0)
     AND (n_for > 0 OR xg_for = 0)
     AND (n_against > 0 OR xg_against = 0) THEN
    RETURN agg.xpts_shots(p_for, p_against);
  END IF;
  RETURN agg.xpts_v3(xg_for, xg_against);
END
$$;
REVOKE ALL ON FUNCTION agg.match_xpts_v3(smallint, integer, integer, integer, double precision, double precision) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agg.match_xpts_v3(smallint, integer, integer, integer, double precision, double precision) TO vega_calc, vega_read;
