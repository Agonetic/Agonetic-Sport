-- vega:online
-- A ninth eligible club establishes a lower bound for the nine examples.
-- Limit the indexed history before joining identity records. Disputed or
-- stale observations may cause an early fallback, but can never rank anyone.
SET LOCAL lock_timeout = '3s';

CREATE VIEW api.signing_price_candidates WITH (security_barrier = true) AS
WITH floor_price AS (
  SELECT max(market_value_eur) AS price FROM api.signing_price_samples
  GROUP BY team_key ORDER BY price DESC NULLS LAST OFFSET 8 LIMIT 1
), prices AS (
  SELECT v.player_id FROM core.player_market_values v
  WHERE (SELECT price FROM floor_price) >= 25000000::float8
    AND v.source='transfermarkt' AND v.value_eur>=0
    AND v.value_eur::float8 >= 25000000::float8 AND v.value_eur::float8 >= (SELECT price FROM floor_price)
  ORDER BY v.value_eur::float8 DESC, v.player_id DESC LIMIT 8193
), pool AS (
  SELECT DISTINCT player_id FROM prices WHERE (SELECT count(*) FROM prices)<=8192 LIMIT 2049
), checked AS (
  SELECT p.player_key, p.team_key, p.market_value_eur, p.elo
  FROM pool k
  CROSS JOIN LATERAL (
    SELECT r.player_key, r.team_key, r.market_value_eur, r.data->>'elo' AS elo
    FROM api.signing_players r WHERE r.player_key=k.player_id
      AND r.market_value_eur >= (SELECT price FROM floor_price)
      AND NOT r.data->'league' <@ (SELECT jsonb_agg(DISTINCT c.data->'league') FROM api.signing_clubs c)
    OFFSET 0
  ) p WHERE (SELECT count(*) FROM pool) BETWEEN 9 AND 2048
)
-- Return nothing on overflow or insufficient proof. The caller then ranks
-- the whole market in the same statement, including all ties.
SELECT * FROM checked WHERE (SELECT count(DISTINCT team_key) FROM checked)>=9;

GRANT SELECT ON api.signing_price_candidates TO vega_read;
