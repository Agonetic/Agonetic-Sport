-- vega:online
SET LOCAL lock_timeout = '3s';

-- The collector must use the exact same definition of an empty report as
-- the site. Leave the existing view and the reader's schema boundary intact.
CREATE VIEW ops.league_sheet_scores AS
SELECT s.season_id, s.match_id,
       CASE WHEN m.home_score_ht BETWEEN 0 AND m.home_score
                  AND m.away_score_ht BETWEEN 0 AND m.away_score
            THEN ARRAY[m.home_score_ht, m.away_score_ht] END AS half_time
FROM api.league_score_sheets s
JOIN core.matches m ON m.id=s.match_id AND m.season_id=s.season_id;

REVOKE ALL ON ops.league_sheet_scores FROM vega_collect;
GRANT SELECT ON ops.league_sheet_scores TO vega_collect;

CREATE VIEW api.league_sheet_scores AS
SELECT season_id, match_id, half_time FROM ops.league_sheet_scores;

GRANT SELECT ON api.league_sheet_scores TO vega_read;
