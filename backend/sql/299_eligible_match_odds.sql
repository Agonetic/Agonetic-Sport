-- vega:online
-- Only verified, active prices of the fixture as it was quoted. The API
-- checks the earlier kickoff against the request clock, even on a 304.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.match_odds AS
SELECT o.season_id, o.match_id AS match_key, o.bookmaker, o.title, o.home::float8 AS home, o.draw::float8 AS draw, o.away::float8 AS away,
  o.first_home::float8 AS first_home, o.first_draw::float8 AS first_draw, o.first_away::float8 AS first_away,
  (1 / o.home + 1 / o.draw + 1 / o.away)::float8 AS overround,
  ((1 / o.home) / (1 / o.home + 1 / o.draw + 1 / o.away))::float8 AS home_chance,
  ((1 / o.draw) / (1 / o.home + 1 / o.draw + 1 / o.away))::float8 AS draw_chance,
  ((1 / o.away) / (1 / o.home + 1 / o.draw + 1 / o.away))::float8 AS away_chance,
  o.updated_at, o.fetched_at, least(o.source_kickoff_at, m.kickoff_at) AS kickoff_at,
  api.public_id('team', m.home_team_id) AS home_id, api.public_id('team', m.away_team_id) AS away_id,
  m.kickoff_at AS fixture_kickoff_at
FROM core.match_odds o
JOIN core.matches m ON m.id = o.match_id AND m.season_id = o.season_id
 AND m.competition_season_id = o.quoted_edition_id
 AND m.home_team_id = o.quoted_home_id AND m.away_team_id = o.quoted_away_id
 AND m.kickoff_at = o.quoted_kickoff_at
WHERE m.status = 'not_started' AND o.withdrawn_at IS NULL
  AND o.bookmaker IN ('betclic_fr', 'netbet_fr', 'pmu_fr', 'unibet_fr', 'winamax_fr')
  AND o.fetched_at < o.source_kickoff_at AND o.fetched_at < m.kickoff_at
  AND (o.updated_at IS NULL OR o.updated_at <= o.fetched_at);
