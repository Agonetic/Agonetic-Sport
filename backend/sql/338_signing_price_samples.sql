-- vega:online
-- An old idea list can locate expensive clubs. Only expose their CURRENT
-- eligible prices, never the outdated ranking or a disputed raw observation.
SET LOCAL lock_timeout = '3s';

CREATE VIEW api.signing_price_samples AS
SELECT p.team_key,p.market_value_eur
FROM agg.signing_models m
JOIN agg.signing_runs r ON r.as_of::text=m.payload->'ideas'->>'asOf'
CROSS JOIN LATERAL jsonb_array_elements_text(
  CASE WHEN jsonb_typeof(m.payload->'ideas'->'players')='array'
       THEN m.payload->'ideas'->'players' ELSE '[]'::jsonb END
) k(id)
CROSS JOIN LATERAL (
  SELECT x.team_key,x.market_value_eur FROM api.signing_players x
  WHERE x.player_key=CASE WHEN k.id ~ '^[0-9]{1,9}$' THEN k.id::integer END
    AND NOT x.data->'league' <@ (SELECT jsonb_agg(DISTINCT c.data->'league') FROM api.signing_clubs c)
  OFFSET 0
) p;

GRANT SELECT ON api.signing_price_samples TO vega_read;
