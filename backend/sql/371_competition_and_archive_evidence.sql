-- vega:online
SET LOCAL lock_timeout = '3s';

-- Keep the published leg counts. If the round requires a return, a single leg
-- (even if recorded twice under that leg number) cannot settle the tie.
-- An unnumbered leg sorts between an explicit first and second. If neither
-- is numbered, use the day even where the exact kickoff is unavailable.
CREATE OR REPLACE VIEW api.cup_ties AS
WITH legs AS (
  SELECT m.competition_season_id, m.round_id, least(m.home_team_id, m.away_team_id) AS team_a,
    greatest(m.home_team_id, m.away_team_id) AS team_b, m.id, m.leg, m.kickoff_at, m.status, r.is_two_legged,
    CASE m.leg WHEN 2 THEN 2 WHEN 1 THEN 0 ELSE 1 END AS leg_order,
    coalesce((m.kickoff_at AT TIME ZONE 'UTC')::date, m.match_date) AS played_on,
    CASE WHEN m.home_team_id < m.away_team_id THEN coalesce(m.home_score_et, m.home_score) ELSE coalesce(m.away_score_et, m.away_score) END AS goals_a,
    CASE WHEN m.home_team_id < m.away_team_id THEN coalesce(m.away_score_et, m.away_score) ELSE coalesce(m.home_score_et, m.home_score) END AS goals_b,
    CASE WHEN m.home_team_id < m.away_team_id THEN m.home_penalty_score ELSE m.away_penalty_score END AS pens_a,
    CASE WHEN m.home_team_id < m.away_team_id THEN m.away_penalty_score ELSE m.home_penalty_score END AS pens_b
  FROM core.matches m
  JOIN core.rounds r ON r.id = m.round_id AND r.stage IN ('knockout', 'final', 'playoff', 'qualifying')
  WHERE m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL
), ties AS (
  SELECT competition_season_id, round_id, team_a, team_b, count(*) AS legs,
    count(*) FILTER (WHERE status = 'finished') AS legs_played,
    sum(goals_a) FILTER (WHERE status = 'finished') AS goals_a, sum(goals_b) FILTER (WHERE status = 'finished') AS goals_b,
    (array_agg(pens_a ORDER BY leg_order DESC, played_on DESC NULLS LAST, kickoff_at DESC NULLS LAST, id DESC))[1] AS pens_a,
    (array_agg(pens_b ORDER BY leg_order DESC, played_on DESC NULLS LAST, kickoff_at DESC NULLS LAST, id DESC))[1] AS pens_b,
    min(kickoff_at) AS first_kickoff, max(kickoff_at) AS last_kickoff,
    count(*) FILTER (WHERE status = 'finished') < count(*) OR
      (bool_or(is_two_legged) AND count(DISTINCT leg) + count(*) FILTER (WHERE leg IS NULL) < 2) AS pending
  FROM legs GROUP BY competition_season_id, round_id, team_a, team_b
)
SELECT competition_season_id, round_id, team_a, team_b, legs, legs_played, goals_a, goals_b, pens_a, pens_b,
  first_kickoff, last_kickoff, api.public_id('team', t.team_a) AS team_a_public_id, api.public_id('team', t.team_b) AS team_b_public_id,
  CASE WHEN t.pending THEN NULL
       WHEN t.goals_a <> t.goals_b THEN CASE WHEN t.goals_a > t.goals_b THEN t.team_a ELSE t.team_b END
       WHEN t.pens_a IS NOT NULL AND t.pens_b IS NOT NULL AND t.pens_a <> t.pens_b
         THEN CASE WHEN t.pens_a > t.pens_b THEN t.team_a ELSE t.team_b END END AS winner_team_id,
  CASE WHEN t.pending THEN 'pending'
       WHEN t.goals_a <> t.goals_b THEN 'score'
       WHEN t.pens_a IS NOT NULL THEN 'penalties' ELSE 'undecided' END AS decided_by
FROM ties t;

-- A shot without a known side proves neither an attempt nor a concession.
CREATE OR REPLACE VIEW api.team_shot_situations AS
WITH attributed AS NOT MATERIALIZED (
  SELECT s.season_id, m.competition_season_id, s.team_id, s.situation, s.xg, s.outcome,
    CASE WHEN s.team_id = m.home_team_id THEN m.away_team_id ELSE m.home_team_id END AS opponent
  FROM core.shots s JOIN core.matches m ON m.id = s.match_id AND m.season_id = s.season_id
  WHERE s.is_own_goal IS NOT TRUE AND s.team_id IN (m.home_team_id, m.away_team_id)
)
SELECT season_id, competition_season_id, team_id, 'for' AS side, situation::text,
  count(*) AS shots, sum(xg) AS xg, count(*) FILTER (WHERE outcome = 'goal') AS goals
FROM attributed GROUP BY season_id, competition_season_id, team_id, situation
UNION ALL
SELECT season_id, competition_season_id, opponent, 'against', situation::text,
  count(*), sum(xg), count(*) FILTER (WHERE outcome = 'goal')
FROM attributed WHERE opponent IS NOT NULL GROUP BY season_id, competition_season_id, opponent, situation;

-- Unlike prices, statistics arrive independently for either side. An explicit
-- zero, including zero booking points, is coverage.
CREATE OR REPLACE VIEW api.archive_detail_coverage AS
SELECT f.division, d.country, d.level, f.season_id,
  count(*)::int AS matches, count(f.match_id)::int AS paired,
  count(*) FILTER (WHERE num_nonnulls(
    f.home_shots, f.away_shots, f.home_shots_on_target, f.away_shots_on_target,
    f.home_woodwork, f.away_woodwork, f.home_corners, f.away_corners, f.home_fouls, f.away_fouls,
    f.home_free_kicks_conceded, f.away_free_kicks_conceded, f.home_offsides, f.away_offsides,
    f.home_yellow_cards, f.away_yellow_cards, f.home_red_cards, f.away_red_cards,
    f.home_booking_points, f.away_booking_points) > 0)::int AS with_stats,
  count(*) FILTER (WHERE num_nonnulls(f.b365_home, f.b365_closing_home, f.pinnacle_home, f.pinnacle_closing_home,
                                      f.market_average_home, f.market_maximum_home) > 0)::int AS with_odds
FROM core.footballdata_matches f
JOIN (VALUES ('E0', 'Angleterre', 1), ('E1', 'Angleterre', 2), ('E2', 'Angleterre', 3), ('E3', 'Angleterre', 4),
             ('SP1', 'Espagne', 1), ('SP2', 'Espagne', 2), ('D1', 'Allemagne', 1), ('D2', 'Allemagne', 2),
             ('I1', 'Italie', 1), ('I2', 'Italie', 2), ('F1', 'France', 1), ('F2', 'France', 2),
             ('P1', 'Portugal', 1), ('N1', 'Pays-Bas', 1)) AS d(division, country, level) USING (division)
GROUP BY f.division, d.country, d.level, f.season_id;
