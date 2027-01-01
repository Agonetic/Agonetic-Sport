-- vega:online
-- A side's xG on target, as the source gives it for the whole side, leaves its penalties out: on 32 of 33 sides of
-- Rennes's and Monaco's matches with a penalty on target (1 January 2027), it is the sum of the shots without them.
-- The goals against count them. A club's goals prevented (xGOT against minus the goals its keeper let in) then charged
-- each penalty scored to the keeper whole: Rennes read 0.54 goal a match too many let in, for 0.29 by its shots.
--
-- penalty_xgot_<side>: what that side's penalties were worth once hit, the shoot-out left out. 0 is established none;
-- NULL when the shots were not read, one of the side's shots has no situation, or a penalty on target has no xGOT.
-- It does not ask the shots to number the side's statistic, as the attempts do: a penalty the shots name is one.
-- Two columns at the end of two plain views: nothing is stored, and what reads them by name sees no change.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW agg.match_scoring AS
SELECT m.season_id, m.id AS match_id,
  CASE WHEN ev.classified THEN ev.own_home END AS own_goals_for_home,
  CASE WHEN ev.classified THEN ev.own_away END AS own_goals_for_away,
  CASE WHEN ev.classified AND sh.reconciled AND sh.unclassified_home = 0 THEN sh.penalties_home END AS penalties_home,
  CASE WHEN ev.classified AND sh.reconciled AND sh.unclassified_away = 0 THEN sh.penalties_away END AS penalties_away,
  CASE WHEN sh.told AND sh.unclassified_home = 0 AND sh.unmeasured_home = 0 THEN sh.penalty_xgot_home END AS penalty_xgot_home,
  CASE WHEN sh.told AND sh.unclassified_away = 0 AND sh.unmeasured_away = 0 THEN sh.penalty_xgot_away END AS penalty_xgot_away
FROM core.matches m
LEFT JOIN core.match_coverage c ON c.season_id = m.season_id AND c.match_id = m.id
CROSS JOIN LATERAL (
  SELECT g.*,
    (c.events = 'ok' AND g.unflagged = 0 AND g.other_teams = 0
     AND g.home_goals = m.home_score AND g.away_goals = m.away_score) IS TRUE AS classified
  FROM (
    SELECT count(*) FILTER (WHERE e.is_own_goal IS NULL) AS unflagged,
      count(*) FILTER (WHERE e.team_id IS DISTINCT FROM m.home_team_id AND e.team_id IS DISTINCT FROM m.away_team_id) AS other_teams,
      count(*) FILTER (WHERE e.team_id = m.home_team_id) AS home_goals,
      count(*) FILTER (WHERE e.team_id = m.away_team_id) AS away_goals,
      (count(*) FILTER (WHERE e.team_id = m.home_team_id AND e.is_own_goal))::integer AS own_home,
      (count(*) FILTER (WHERE e.team_id = m.away_team_id AND e.is_own_goal))::integer AS own_away
    FROM core.match_events e
    WHERE e.season_id = m.season_id AND e.match_id = m.id AND e.event_type = 'goal'
      AND e.period IS DISTINCT FROM 'penalties'  -- shoot-out kicks are not goals
  ) g
) ev
CROSS JOIN LATERAL (
  SELECT s.penalties_home::integer, s.penalties_away::integer, s.unclassified_home, s.unclassified_away,
    s.penalty_xgot_home, s.penalty_xgot_away, s.unmeasured_home, s.unmeasured_away,
    (c.shots = 'ok' AND s.other_teams = 0) IS TRUE AS told,
    (c.shots = 'ok' AND s.other_teams = 0
     AND s.shots_home = t.total_home AND s.shots_away = t.total_away
     AND s.goals_home = m.home_score AND s.goals_away = m.away_score
     AND s.own_shots_for_home = ev.own_home AND s.own_shots_for_away = ev.own_away) IS TRUE AS reconciled
  FROM (
    SELECT count(*) FILTER (WHERE x.team_id IS DISTINCT FROM m.home_team_id AND x.team_id IS DISTINCT FROM m.away_team_id) AS other_teams,
      count(*) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE) AS shots_home,
      count(*) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE) AS shots_away,
      count(*) FILTER (WHERE x.outcome = 'goal' AND ((x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE)
                                                  OR (x.team_id = m.away_team_id AND x.is_own_goal))) AS goals_home,
      count(*) FILTER (WHERE x.outcome = 'goal' AND ((x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE)
                                                  OR (x.team_id = m.home_team_id AND x.is_own_goal))) AS goals_away,
      count(*) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal) AS own_shots_for_home,
      count(*) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal) AS own_shots_for_away,
      count(*) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty') AS penalties_home,
      count(*) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty') AS penalties_away,
      count(*) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE AND x.situation IS NULL) AS unclassified_home,
      count(*) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE AND x.situation IS NULL) AS unclassified_away,
      coalesce(sum(x.xgot::numeric::double precision) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty'), 0) AS penalty_xgot_home,
      coalesce(sum(x.xgot::numeric::double precision) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty'), 0) AS penalty_xgot_away,
      count(*) FILTER (WHERE x.team_id = m.home_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty'
                         AND (x.outcome = 'goal' OR x.is_on_target) AND x.xgot IS NULL) AS unmeasured_home,
      count(*) FILTER (WHERE x.team_id = m.away_team_id AND x.is_own_goal IS NOT TRUE AND x.situation = 'penalty'
                         AND (x.outcome = 'goal' OR x.is_on_target) AND x.xgot IS NULL) AS unmeasured_away
    FROM core.shots x
    WHERE x.season_id = m.season_id AND x.match_id = m.id AND x.period IS DISTINCT FROM 'penalties'
  ) s
  CROSS JOIN (
    SELECT max(ts.total_shots) FILTER (WHERE ts.team_id = m.home_team_id) AS total_home,
      max(ts.total_shots) FILTER (WHERE ts.team_id = m.away_team_id) AS total_away
    FROM core.team_match_stats ts
    WHERE ts.season_id = m.season_id AND ts.match_id = m.id AND ts.period = 'all'
  ) t
) sh
WHERE m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL;

CREATE OR REPLACE VIEW api.match_scoring AS
SELECT season_id, match_id, own_goals_for_home, own_goals_for_away, penalties_home, penalties_away,
  penalty_xgot_home, penalty_xgot_away
FROM agg.match_scoring;

COMMENT ON VIEW agg.match_scoring IS
  'One scoring per match (VI-23 stage 8): own goals in each side''s score from the goal events (their team is the side credited), penalty attempts per side from the reconciled shot set, and the xGOT of its penalties, which a side''s own xGOT leaves out; NULL when not established.';
