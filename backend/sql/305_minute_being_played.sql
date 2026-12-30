-- vega:online
-- The minute of an event or a shot as everyone writes it: the one being played (docs/audits/2026-12-30/FAILURE_MODES_GOAL_MINUTES.md).
-- PitchAPI gives it. An Opta file with seconds gives the minute gone by, a goal at 16:27 at 16 where the press writes 17; one
-- without seconds gives the minute being played. The base keeps the file's minute, which the calculations read, and no second:
-- the importer writes here which matches count the minutes gone by, and the views the read API reads add the missing one.
-- Until its first pass the table is empty, and each view gives what it gave.
SET LOCAL lock_timeout = '3s';

CREATE TABLE ops.elapsed_minutes (
  match_id integer NOT NULL,
  family ops.fetch_family NOT NULL CHECK (family IN ('events', 'shots')),
  PRIMARY KEY (match_id, family)
);

COMMENT ON TABLE ops.elapsed_minutes IS
  'The matches whose Opta events or shots are stored at the minute gone by, one less than the minute being played. Written by the PannaData sync from the files'' seconds (backend/vega/panna/clocks.py); read by the api views that give a minute.';

-- No foreign key, so that the table takes no lock on core.matches: the guard of every such reference instead
-- (141_archive_removal_guards.sql).
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON ops.elapsed_minutes FOR EACH ROW
WHEN (NEW.match_id IS NOT NULL) EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');

-- The calculator: a kept match page is due when its match's clock arrives (match_pages.py, STAMPS).
GRANT SELECT ON ops.elapsed_minutes TO vega_calc;

-- The one rule. `elapsed`: this row counts the minutes gone by. A kick of the shoot-out belongs to no minute of the match.
CREATE FUNCTION api.minute_played(minute smallint, period core.period, elapsed boolean) RETURNS smallint
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN elapsed AND period IS DISTINCT FROM 'penalties' THEN (minute + 1)::smallint ELSE minute END
$$;

-- A row is Opta's by itself as well, so that a match read from PitchAPI is never moved: PitchAPI gives each event an added
-- time, 0 included, and names its shots « s_… » where Opta numbers them.
-- The views are replaced in the order the read API's statements name them (the live curve reads match_inplay_events, then
-- match_event_rows; the others read the shots last): the other way round, this migration and a visitor would wait for each other.
CREATE OR REPLACE VIEW api.match_inplay_events AS
WITH raw AS (
  SELECT e.season_id, e.match_id AS match_key, e.seq,
    CASE e.event_type WHEN 'goal' THEN 'goal' ELSE 'red' END AS kind,
    api.minute_played(e.minute, e.period, c.match_id IS NOT NULL AND e.minute_added IS NULL) AS minute, coalesce(e.minute_added, 0) AS minute_added,
    CASE WHEN e.team_id = m.home_team_id THEN 'home' WHEN e.team_id = m.away_team_id THEN 'away' END AS side,
    e.period::text AS period,
    e.team_id, e.player_id, e.event_type::text AS raw_type
  FROM core.match_events e
  JOIN core.matches m ON m.id = e.match_id AND m.season_id = e.season_id
  LEFT JOIN ops.elapsed_minutes c ON c.match_id = e.match_id AND c.family = 'events'
  WHERE e.event_type IN ('goal', 'red_card', 'second_yellow')
    AND e.minute IS NOT NULL
    AND e.period IS DISTINCT FROM 'penalties'
), ranked AS (
  SELECT r.*,
    CASE
      WHEN r.kind = 'goal' THEN 1
      WHEN r.player_id IS NOT NULL THEN row_number() OVER (
        PARTITION BY r.season_id, r.match_key, r.kind, r.team_id, r.player_id
        ORDER BY CASE r.raw_type WHEN 'red_card' THEN 0 ELSE 1 END, r.seq
      )
      ELSE row_number() OVER (
        PARTITION BY r.season_id, r.match_key, r.kind, r.team_id, r.minute, r.minute_added
        ORDER BY CASE r.raw_type WHEN 'red_card' THEN 0 ELSE 1 END, r.seq
      )
    END AS rn
  FROM raw r
)
SELECT season_id, match_key, seq, kind, minute, minute_added, side, period
FROM ranked
WHERE rn = 1;

CREATE OR REPLACE VIEW api.match_event_rows AS
SELECT e.season_id, e.match_id, e.seq, e.event_type::text AS event_type,
  api.minute_played(e.minute, e.period, c.match_id IS NOT NULL AND e.minute_added IS NULL) AS minute, e.minute_added, e.period::text AS period,
  api.public_id('team', e.team_id) AS team_id,
  api.public_id('player', e.player_id) AS player_id, p.name AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', e.related_player_id) AS related_id, r.name AS related_name, ra.source_url AS related_image_url,
  e.score_home, e.score_away, e.is_own_goal, e.is_penalty
FROM core.match_events e
LEFT JOIN ops.elapsed_minutes c ON c.match_id = e.match_id AND c.family = 'events'
LEFT JOIN core.players p ON p.id = e.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players r ON r.id = e.related_player_id LEFT JOIN core.assets ra ON ra.id = r.photo_asset_id;

CREATE OR REPLACE VIEW api.match_goals AS
SELECT e.season_id, e.match_id, e.seq, api.minute_played(e.minute, e.period, c.match_id IS NOT NULL AND e.minute_added IS NULL) AS minute, e.minute_added, e.period::text AS period, e.team_id,
  e.player_id, api.public_id('player', e.player_id) AS player_public_id, coalesce(p.name, e.player_name) AS scorer,
  e.is_own_goal, e.is_penalty, e.score_home, e.score_away
FROM core.match_events e
LEFT JOIN ops.elapsed_minutes c ON c.match_id = e.match_id AND c.family = 'events'
LEFT JOIN core.players p ON p.id = e.player_id
WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties';

CREATE OR REPLACE VIEW api.player_cards AS
SELECT e.season_id, e.match_id, e.seq, e.player_id, e.event_type::text AS event_type,
  api.minute_played(e.minute, e.period, c.match_id IS NOT NULL AND e.minute_added IS NULL) AS minute, e.minute_added, e.period::text AS period
FROM core.match_events e
LEFT JOIN ops.elapsed_minutes c ON c.match_id = e.match_id AND c.family = 'events'
WHERE e.player_id IS NOT NULL AND e.event_type::text IN ('yellow_card', 'second_yellow', 'red_card');

CREATE OR REPLACE VIEW api.match_shot_rows AS
SELECT s.season_id, s.match_id, s.shot_no, s.provider_shot_key AS id, s.period::text AS period,
  api.minute_played(s.minute, s.period, c.match_id IS NOT NULL AND s.minute_added IS NULL AND s.provider_shot_key ~ '^[0-9]') AS minute, s.minute_added,
  api.public_id('team', s.team_id) AS team_id,
  api.public_id('player', s.player_id) AS player_id, p.name AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', s.keeper_id) AS keeper_id, k.name AS keeper_name, ka.source_url AS keeper_image_url,
  s.x, s.y, s.xg, s.xgot, s.is_on_target, s.goal_crossed_y, s.goal_crossed_z, s.is_inside_box,
  s.outcome::text AS outcome, s.situation::text AS situation, s.body_part::text AS body_part,
  s.is_blocked, s.blocked_x, s.blocked_y, s.is_own_goal, s.is_saved_off_line, v.xg AS vega_xg,
  st.curve_label,
  st.vertical_label,
  st.technique AS shot_technique,
  st.is_deflected,
  st.swerve_signed_m::numeric::float8 AS swerve_signed_m,
  st.agonetic_xgot::numeric::float8 AS agonetic_xgot
FROM core.shots s
LEFT JOIN ops.elapsed_minutes c ON c.match_id = s.match_id AND c.family = 'shots'
LEFT JOIN agg.shot_xg v ON v.season_id = s.season_id AND v.match_id = s.match_id AND v.shot_no = s.shot_no
LEFT JOIN core.players p ON p.id = s.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players k ON k.id = s.keeper_id LEFT JOIN core.assets ka ON ka.id = k.photo_asset_id
LEFT JOIN agg.shot_trajectories st
  ON st.season_id = s.season_id AND st.match_id = s.match_id AND st.shot_no = s.shot_no;

CREATE OR REPLACE VIEW api.match_shots AS
SELECT s.season_id, s.match_id, s.shot_no, coalesce(s.provider_shot_key, s.shot_no::text) AS id,
  s.team_id, s.player_id, p.name AS player_name, s.keeper_id, k.name AS keeper_name,
  s.outcome::text AS type, s.body_part::text AS shot_type, s.situation::text AS situation,
  s.period::text AS period, s.x::numeric::float8 AS x, s.y::numeric::float8 AS y,
  s.xg::numeric::float8 AS xg, s.xgot::numeric::float8 AS xgot,
  api.minute_played(s.minute, s.period, c.match_id IS NOT NULL AND s.minute_added IS NULL AND s.provider_shot_key ~ '^[0-9]')::float8 AS minute, s.minute_added::float8 AS minute_added,
  s.goal_crossed_y::numeric::float8 AS goal_crossed_y, s.goal_crossed_z::numeric::float8 AS goal_crossed_z,
  s.blocked_x::numeric::float8 AS blocked_x, s.blocked_y::numeric::float8 AS blocked_y,
  (s.outcome = 'goal') AS is_goal, s.is_own_goal, s.is_on_target, s.is_blocked, s.is_inside_box AS inside_box,
  CASE WHEN s.team_id IS NOT NULL THEN coalesce(
    (SELECT tk.provider_key FROM core.provider_ids tk
      WHERE tk.entity_type = 'team' AND tk.entity_id = s.team_id AND tk.provider = 'pitchapi' AND tk.is_current),
    't_v' || lpad(s.team_id::text, 7, '0')) END AS team_public_id,
  CASE WHEN s.player_id IS NOT NULL THEN coalesce(
    (SELECT pk.provider_key FROM core.provider_ids pk
      WHERE pk.entity_type = 'player' AND pk.entity_id = s.player_id AND pk.provider = 'pitchapi' AND pk.is_current),
    'p_v' || lpad(s.player_id::text, 7, '0')) END AS player_public_id,
  CASE WHEN s.keeper_id IS NOT NULL THEN coalesce(
    (SELECT kk.provider_key FROM core.provider_ids kk
      WHERE kk.entity_type = 'player' AND kk.entity_id = s.keeper_id AND kk.provider = 'pitchapi' AND kk.is_current),
    'p_v' || lpad(s.keeper_id::text, 7, '0')) END AS keeper_public_id,
  st.curve_label,
  st.vertical_label,
  st.technique AS shot_technique,
  st.is_deflected,
  st.swerve_signed_m::numeric::float8 AS swerve_signed_m,
  st.agonetic_xgot::numeric::float8 AS agonetic_xgot
FROM core.shots s
LEFT JOIN ops.elapsed_minutes c ON c.match_id = s.match_id AND c.family = 'shots'
LEFT JOIN core.players p ON p.id = s.player_id
LEFT JOIN core.players k ON k.id = s.keeper_id
LEFT JOIN agg.shot_trajectories st
  ON st.season_id = s.season_id AND st.match_id = s.match_id AND st.shot_no = s.shot_no;

-- The first change of a club, one look a match at its clock. Its added time is not in match_events_change_cover (218): a club's read
-- takes twice the pages it took, about 120, which the index with that column would spare.
CREATE OR REPLACE VIEW api.team_change_matches AS
SELECT m.season_id, m.home_team_id AS team_key, m.id AS match_key, m.competition_season_id,
  ev.change_minute,
  ev.scored_then::smallint AS goals_for_then, ev.conceded_then::smallint AS goals_against_then,
  m.home_score AS goals_for, m.away_score AS goals_against,
  ev.scored_total = m.home_score AND ev.conceded_total = m.away_score AS complete
FROM core.matches m
JOIN LATERAL (
  WITH e AS (
    SELECT seq, team_id, event_type, minute, minute_added, period
    FROM core.match_events
    WHERE season_id = m.season_id AND match_id = m.id
      AND event_type IN ('goal', 'substitution')
      AND (event_type = 'goal' OR team_id = m.home_team_id)
  ), f AS (
    SELECT seq, CASE WHEN period = 'first_half' THEN least(played, 45::smallint) ELSE played END AS minute
    FROM (SELECT seq, period, api.minute_played(minute, period,
            minute_added IS NULL AND EXISTS (SELECT FROM ops.elapsed_minutes c WHERE c.match_id = m.id AND c.family = 'events')) AS played
          FROM e WHERE event_type = 'substitution' ORDER BY seq LIMIT 1) first
  )
  SELECT f.minute AS change_minute,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.home_team_id) AS scored_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.away_team_id) AS conceded_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.home_team_id) AS scored_total,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.away_team_id) AS conceded_total
  FROM f LEFT JOIN e ON true
  GROUP BY f.seq, f.minute
) ev ON true
WHERE m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
UNION ALL
SELECT m.season_id, m.away_team_id AS team_key, m.id AS match_key, m.competition_season_id,
  ev.change_minute,
  ev.scored_then::smallint AS goals_for_then, ev.conceded_then::smallint AS goals_against_then,
  m.away_score AS goals_for, m.home_score AS goals_against,
  ev.scored_total = m.away_score AND ev.conceded_total = m.home_score AS complete
FROM core.matches m
JOIN LATERAL (
  WITH e AS (
    SELECT seq, team_id, event_type, minute, minute_added, period
    FROM core.match_events
    WHERE season_id = m.season_id AND match_id = m.id
      AND event_type IN ('goal', 'substitution')
      AND (event_type = 'goal' OR team_id = m.away_team_id)
  ), f AS (
    SELECT seq, CASE WHEN period = 'first_half' THEN least(played, 45::smallint) ELSE played END AS minute
    FROM (SELECT seq, period, api.minute_played(minute, period,
            minute_added IS NULL AND EXISTS (SELECT FROM ops.elapsed_minutes c WHERE c.match_id = m.id AND c.family = 'events')) AS played
          FROM e WHERE event_type = 'substitution' ORDER BY seq LIMIT 1) first
  )
  SELECT f.minute AS change_minute,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.away_team_id) AS scored_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.home_team_id) AS conceded_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.away_team_id) AS scored_total,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.home_team_id) AS conceded_total
  FROM f LEFT JOIN e ON true
  GROUP BY f.seq, f.minute
) ev ON true
WHERE m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL;
