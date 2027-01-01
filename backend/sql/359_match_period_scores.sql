-- vega:online
-- Match banners only need the reported scores. api.match_strengths also
-- looks up the teams' last ratings, even when no timeline can be drawn.
SET LOCAL lock_timeout = '3s';

CREATE VIEW api.match_period_scores AS
SELECT m.id AS match_id, m.season_id,
       m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et
FROM core.matches m
WHERE m.status = 'finished';

GRANT SELECT ON api.match_period_scores TO vega_read;
