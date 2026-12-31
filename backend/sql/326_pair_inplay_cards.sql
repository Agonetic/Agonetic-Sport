-- vega:online
SET LOCAL lock_timeout = '3s';

-- Resolve complete player pairs first. An anonymous card can then account for
-- one opposite card at the same clock, without merging two straight reds.
CREATE OR REPLACE VIEW api.match_inplay_events AS
WITH raw AS (
  SELECT e.season_id, e.match_id AS match_key, e.seq,
    CASE e.event_type WHEN 'goal' THEN 'goal' ELSE 'red' END AS kind,
    e.minute, coalesce(e.minute_added, 0) AS minute_added,
    CASE WHEN e.team_id=m.home_team_id THEN 'home' WHEN e.team_id=m.away_team_id THEN 'away' END AS side,
    e.period::text AS period, e.team_id, e.player_id, e.event_type::text AS card,
    CASE WHEN e.period='first_half' AND e.minute>45 THEN 45
         WHEN e.period='second_half' AND e.minute>90 THEN 90
         WHEN e.period='second_half' AND e.minute=45 THEN 46
         WHEN e.period='extra_time' AND e.minute=90 THEN 91 ELSE e.minute END AS clock_minute,
    coalesce(e.minute_added,0) + CASE WHEN e.period='first_half' THEN greatest(e.minute-45,0)
                                    WHEN e.period='second_half' THEN greatest(e.minute-90,0) ELSE 0 END AS clock_added
  FROM core.match_events e
  JOIN core.matches m ON m.id=e.match_id AND m.season_id=e.season_id
  WHERE e.event_type IN ('goal','red_card','second_yellow') AND e.minute IS NOT NULL
    AND e.period IS DISTINCT FROM 'penalties'
), players AS (
  SELECT raw.*,
         row_number() OVER (player ORDER BY seq) AS player_event,
         min(card) OVER player = max(card) OVER player AS unpaired
  FROM raw
  WINDOW player AS (PARTITION BY season_id, match_key, kind, team_id, player_id)
), cards AS (
  SELECT players.*,
    count(*) FILTER (WHERE player_id IS NULL) OVER (slot ORDER BY seq) AS anonymous_event,
    count(*) FILTER (WHERE player_id IS NULL AND card='red_card') OVER slot
      - count(*) FILTER (WHERE player_id IS NOT NULL AND unpaired AND card='second_yellow') OVER slot AS reds,
    count(*) FILTER (WHERE player_id IS NULL AND card='second_yellow') OVER slot
      - count(*) FILTER (WHERE player_id IS NOT NULL AND unpaired AND card='red_card') OVER slot AS yellows
  FROM players
  WHERE kind='goal' OR player_id IS NULL OR player_event=1
  WINDOW slot AS (PARTITION BY season_id, match_key, kind, team_id, clock_minute, clock_added)
)
SELECT season_id, match_key, seq, kind, minute, minute_added, side, period
FROM cards
WHERE kind='goal' OR player_id IS NOT NULL OR anonymous_event <= greatest(reds,yellows);
