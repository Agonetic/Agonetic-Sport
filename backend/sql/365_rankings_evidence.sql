-- vega:online
SET LOCAL lock_timeout = '3s';

-- As in 112, a scheduled fixture can be evidence for next season. Cancellations
-- count neither as participation nor towards the three-quarter coverage floor.
CREATE OR REPLACE VIEW api.league_team_fates AS
SELECT e.id AS competition_season_id, api.public_id('team', x.team_id) AS team_id,
  CASE
    WHEN eu.cl THEN 'cl' WHEN eu.cl_q THEN 'cl-q' WHEN eu.el THEN 'el' WHEN eu.el_q THEN 'el-q' WHEN eu.ecl THEN 'ecl'
    WHEN nx.tier < l.tier THEN 'promotion'
    WHEN nx.tier > l.tier THEN 'relegation'
    WHEN l.tier = 1 AND nx.tier IS NULL AND NOT st.stayed AND nc.next_clubs >= 0.75 * nc.clubs THEN 'relegation'
  END AS fate
FROM core.competition_seasons e
JOIN core.competitions c ON c.id = e.competition_id
JOIN agg.league_levels l ON l.competition_id = e.competition_id AND l.tier IS NOT NULL
CROSS JOIN LATERAL (
  SELECT count(DISTINCT t.team_id) FILTER (WHERE m.competition_season_id = e.id) AS clubs,
    count(DISTINCT t.team_id) FILTER (WHERE n.season_id = e.season_id + 1) AS next_clubs
  FROM core.competition_seasons n JOIN core.matches m ON m.competition_season_id = n.id AND m.season_id = n.season_id
  CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id)
  WHERE m.status IS DISTINCT FROM 'canceled'
    AND n.competition_id = e.competition_id AND n.season_id IN (e.season_id, e.season_id + 1) AND n.archive_key IS NULL AND n.cup_key IS NULL
) nc
CROSS JOIN LATERAL (
  SELECT DISTINCT t.team_id FROM core.matches m CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id)
  WHERE m.competition_season_id = e.id AND m.season_id = e.season_id AND m.status = 'finished' AND t.team_id IS NOT NULL
) x
CROSS JOIN LATERAL (
  SELECT array_agg(DISTINCT n.competition_season_id) AS editions FROM (
    SELECT m.competition_season_id FROM core.matches m WHERE m.home_team_id = x.team_id AND m.season_id = e.season_id + 1
      AND m.status IS DISTINCT FROM 'canceled'
    UNION SELECT m.competition_season_id FROM core.matches m WHERE m.away_team_id = x.team_id AND m.season_id = e.season_id + 1
      AND m.status IS DISTINCT FROM 'canceled'
  ) n
) played
CROSS JOIN LATERAL (
  SELECT min(l2.tier) AS tier FROM core.competition_seasons cs2
  JOIN core.competitions c2 ON c2.id = cs2.competition_id AND c2.country_code = c.country_code
  JOIN agg.league_levels l2 ON l2.competition_id = cs2.competition_id
  WHERE cs2.id = ANY(played.editions) AND cs2.archive_key IS NULL AND cs2.cup_key IS NULL
) nx
CROSS JOIN LATERAL (
  SELECT EXISTS (SELECT 1 FROM core.competition_seasons cs4 WHERE cs4.id = ANY(played.editions) AND cs4.competition_id = e.competition_id) AS stayed
) st
CROSS JOIN LATERAL (
  SELECT bool_or(c3.name = 'Champions League' AND NOT q.qualifying_only) AS cl, bool_or(c3.name = 'Champions League' AND q.qualifying_only) AS cl_q,
    bool_or(c3.name = 'Europa League' AND NOT q.qualifying_only) AS el, bool_or(c3.name = 'Europa League' AND q.qualifying_only) AS el_q,
    bool_or(c3.name = 'Conference League') AS ecl
  FROM core.competition_seasons cs3
  JOIN core.competitions c3 ON c3.id = cs3.competition_id AND c3.name IN ('Champions League', 'Europa League', 'Conference League')
  CROSS JOIN LATERAL (
    SELECT coalesce(bool_and(r.stage = 'qualifying'), false) AS qualifying_only
    FROM core.matches m LEFT JOIN core.rounds r ON r.id = m.round_id
    WHERE m.competition_season_id = cs3.id AND m.season_id = e.season_id + 1
      AND m.status IS DISTINCT FROM 'canceled' AND x.team_id IN (m.home_team_id, m.away_team_id)
  ) q
  WHERE cs3.id = ANY(played.editions) AND cs3.archive_key IS NULL
) eu
WHERE e.archive_key IS NULL AND e.cup_key IS NULL
  AND EXISTS (SELECT 1 FROM core.competition_seasons n WHERE n.competition_id = e.competition_id AND n.season_id = e.season_id + 1);

-- Retain 323's match-specific pre-match ratings. For an unrated match use only
-- earlier kickoffs. A date without a time cannot establish same-day ordering.
CREATE OR REPLACE VIEW api.match_strengths AS
SELECT m.id AS match_key, m.season_id, m.status::text AS status, coalesce(m.is_neutral, false) AS neutral,
  m.home_score, m.away_score,
  coalesce(eh.elo_before, lh.elo_after)::float8 AS home_elo, coalesce(ea.elo_before, la.elo_after)::float8 AS away_elo,
  m.home_score_et, m.away_score_et, m.home_penalty_score, m.away_penalty_score,
  m.home_score_90, m.away_score_90
FROM core.matches m
LEFT JOIN agg.team_elo eh ON eh.match_id = m.id AND eh.team_id = m.home_team_id
LEFT JOIN agg.team_elo ea ON ea.match_id = m.id AND ea.team_id = m.away_team_id
LEFT JOIN LATERAL (
  SELECT e.elo_after FROM agg.team_elo e
  WHERE e.team_id = m.home_team_id AND eh.match_id IS NULL
    AND e.kickoff_at < coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC')
  ORDER BY e.kickoff_at DESC NULLS LAST, e.match_id DESC LIMIT 1
) lh ON true
LEFT JOIN LATERAL (
  SELECT e.elo_after FROM agg.team_elo e
  WHERE e.team_id = m.away_team_id AND ea.match_id IS NULL
    AND e.kickoff_at < coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC')
  ORDER BY e.kickoff_at DESC NULLS LAST, e.match_id DESC LIMIT 1
) la ON true;

-- As in power.round_of, read "1/8 - Final" as "1/8" before testing for a final.
CREATE OR REPLACE FUNCTION api.home_round_v2(stage text, name text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $$
  SELECT CASE
    WHEN stage = 'regular' THEN NULL
    WHEN n = '1/2' OR EXISTS (SELECT 1 FROM unnest(
      -- semi words (power._SEMI_WORDS)
      ARRAY['semi', 'halbfinal', 'demi']) w WHERE strpos(n, w) > 0) THEN 'semi_final'
    WHEN n IN ('1/4', '1/8', '1/16') OR EXISTS (SELECT 1 FROM unnest(
      -- knockout words (power._KNOCKOUT_WORDS)
      ARRAY['quarter', 'viertelfinal', 'achtelfinal', 'quarts de finale', 'huitièmes', 'huitiemes', 'seizièmes', 'seiziemes',
            'round of 16', 'round of 32', 'last 16', 'last 32']) w WHERE strpos(n, w) > 0) THEN 'knockout'
    WHEN n IN ('final', 'finale', 'finals', 'the final') OR right(n, 8) = ' - final' THEN 'final'
  END
  FROM (SELECT regexp_replace(lower(btrim(coalesce(name, ''), E' \t\n\r\f\v')),
    '^(1/[0-9]+)[[:space:]]*(-[[:space:]]*|de[[:space:]]+)?final(e|s)?$', E'\\1') AS n) x
$$;
