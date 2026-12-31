-- vega:brief-lock
-- Price serves only as a necessary condition in the stale example query.
-- Include omitted observations. The normal view still checks their owners
-- and the latest observation before a player can be ranked.
SET LOCAL lock_timeout = '3s';

CREATE INDEX signing_price_range ON core.player_market_values
  ((value_eur::float8), player_id)
  WHERE source='transfermarkt' AND value_eur>=0 AND value_eur::float8>=25000000::float8;
